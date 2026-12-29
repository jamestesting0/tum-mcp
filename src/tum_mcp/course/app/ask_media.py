"""Ask edits for one revision of one local track. Providers supply values, never paths."""

import hashlib
import json
import os
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from filelock import FileLock, Timeout
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from tum_mcp.course.app.ask_context import MediaContext
from tum_mcp.course.project.store import confined, private_path, read_bytes
from tum_mcp.errors import CampusError, Code
from tum_mcp.moodle.config import private_write

STALE = "The recording or its source changed. Select the moment again."
BUSY = "Another author is working on this course. Keep the current recording and retry later."
LIMIT = 4 * 1024**3


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    target: str
    replacement: str | FiniteFloat
    review: str = Field(min_length=30, max_length=3000)


def _require(ok: object, reason: str = STALE) -> None:
    if not ok:
        raise CampusError(Code.WORKSPACE_CONFLICT, reason)


def _read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def _save(path: Path, value: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    private_write(path, json.dumps(value, ensure_ascii=False, indent=2).encode())


def _hash(path: Path) -> str | None:
    if not path.is_file():
        return None
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def revision(receipt: dict) -> str:
    return hashlib.sha256(json.dumps(receipt, sort_keys=True).encode()).hexdigest()


def _receipts(root: Path, folder: str) -> dict:
    raw = read_bytes(confined(root, f"{folder}/manifest.json"))
    if not raw:
        return {}
    key = "categories" if folder == "audio" else "videos"
    try:
        return {entry["stem"]: entry for entry in json.loads(raw)[key].values()}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}


def _source(folder: str, stem: str) -> str:
    return (
        f"audio/categories/{stem}.json" if folder == "audio" else f"videos/storyboards/{stem}.json"
    )


def check_revision(root: Path, media: MediaContext) -> None:
    if media.revision:
        folder = "audio" if media.kind == "audio" else "videos"
        current = _receipts(root, folder).get(media.stem)
        _require(
            current and revision(current) == media.revision,
            "This player has an older recording. Replay the change or reload before asking.",
        )


def targets(root: Path, media: MediaContext) -> dict:
    """Only unambiguous spans from the version the student actually played are editable."""
    if not media.revision:
        return {}
    folder = "audio" if media.kind == "audio" else "videos"
    stem = media.stem
    receipt = _receipts(root, folder).get(stem)
    if not receipt or revision(receipt) != media.revision:
        return {}
    path = confined(root, _source(folder, stem))
    if not path.is_file() or media.time_s > receipt["duration"]:
        return {}
    raw = path.read_bytes()
    source = json.loads(raw)
    if source.get("rules") != 2 or source.get("stem", source.get("video")) != stem:
        return {}
    options = {}

    def add(name: str, parts: list, value: object, at: float) -> None:
        options[name] = {"parts": parts, "old": value, "at": at}

    if folder == "audio":
        from tum_mcp.course.media.audio import AudioReceipt
        from tum_mcp.course.media.audio_project import read_verified_timeline

        lines = read_verified_timeline(root, AudioReceipt.model_validate(receipt))["sentences"]
        spans = [
            (i, j, c["key"], t)
            for i, c in enumerate(source["chapters"])
            for j, t in enumerate(c["sentences"])
        ]
        if [(c, t) for _, _, c, t in spans] != [(x["chapter"], x["text"]) for x in lines]:
            return {}
        for (i, j, _, _), line in zip(spans, lines, strict=True):
            metadata = source["chapters"][i]
            pause = next((p for p in metadata.get("pauses", []) if p["after"] == j + 1), None)
            expected = (
                {"kind": pause.get("kind", "equation"), "seconds": pause["seconds"]}
                if pause
                else None
            )
            if expected != line.get("pause_after"):
                return {}
            if any(
                p["sentence"] == j + 1 and p["pace"] != line.get("pace")
                for p in metadata.get("pacing", [])
            ):
                return {}
        index = media.sentence_index
        if index is None:
            index = next(
                (i for i, line in enumerate(lines) if line["start"] <= media.time_s < line["end"]),
                None,
            )
        if index is None or index >= len(lines):
            return {}
        i, j, _, text = spans[index]
        if media.sentence_index is not None and abs(media.time_s - lines[index]["start"]) > 0.05:
            return {}
        chapter = source["chapters"][i]
        at = lines[index]["start"]
        add("sentence", ["chapters", i, "sentences", j], text, at)
        for field, attr, position in (
            ("pacing", "pace", "sentence"),
            ("pauses", "seconds", "after"),
        ):
            if attr == "seconds" and j + 1 == len(chapter["sentences"]):
                continue
            item = next((x for x in chapter.get(field, []) if x[position] == j + 1), {})
            add(attr, ["chapters", i, field, position, j + 1], item.get(attr), at)
    else:
        if (
            not receipt["narrated"]
            or hashlib.sha256(raw).hexdigest() != receipt["inputs"]["storyboard"]
        ):
            return {}
        beat = next(
            (
                b
                for b in receipt.get("beats", [])
                if b["start"] <= media.time_s < b["start"] + b["duration"]
            ),
            None,
        )
        if not beat:
            return {}
        for i, chapter in enumerate(source["chapters"]):
            if chapter["key"] != beat["chapter"]:
                continue
            for j, b in enumerate(chapter["beats"]):
                if b["key"] != beat["key"]:
                    continue
                prefix = ["chapters", i, "beats", j]
                for n, cue in enumerate(beat["cues"]):
                    if (
                        cue["start"] <= media.time_s < cue["end"]
                        and b["narration"][n] == cue["text"]
                    ):
                        add("sentence", [*prefix, "narration", n], cue["text"], cue["start"])
                add("pause_s", [*prefix, "pause_s"], b.get("pause_s"), beat["start"])
                for n, item in enumerate(b.get("on_screen", [])):
                    cue_number = item.get("cue") or 1
                    if (
                        cue_number > len(beat["cues"])
                        or beat["cues"][cue_number - 1]["start"] > media.time_s
                    ):
                        continue
                    attr = {"label": "text", "number": "value"}.get(item["kind"])
                    if attr:
                        add(
                            "screen/" + item["key"],
                            [*prefix, "on_screen", n, attr],
                            item[attr],
                            beat["cues"][cue_number - 1]["start"],
                        )
    return (
        {
            "folder": folder,
            "stem": stem,
            "revision": media.revision,
            "source": hashlib.sha256(raw).hexdigest(),
            "options": options,
        }
        if options
        else {}
    )


def instruction(target: dict) -> str:
    if not target:
        return "\nNo verified edit target. Answer only or ask for an exact selection."
    choices = {k: v["old"] for k, v in target["options"].items()}
    return (
        "\nVerified media fields at the selected moment: "
        + json.dumps(choices, ensure_ascii=False)
        + "\nOnly for an explicit request to change the recording, propose exactly one field. "
        'Return only JSON {"target":"sentence","replacement":"new spoken text","review":"..."} '
        "using a listed target. Give the teaching reason, source and checks on surrounding "
        "meaning in review (30 to 3000 characters). "
        "pace accepts brisk, steady or measured. seconds is the pause after this sentence. "
        "Numbers are JSON numbers. Preserve language, voice, sense and notation. "
        "A pause_s is after the entire video beat. For an ambiguous reference, ask which excerpt "
        "or label. Answer questions normally. A playback command is not an edit. "
        "Never change page files as a substitute. For edits spanning multiple fields or "
        "requiring a new drawing, explain the limitation. Never claim a change is installed."
    )


def patch(source: dict, target: dict, proposal: Proposal) -> None:
    _require(proposal.target in target["options"], "Choose a field at the selected moment.")
    option = target["options"][proposal.target]
    parts = option["parts"]
    value = proposal.replacement
    if isinstance(value, str):
        _require(
            value.strip() and len(value) <= 5000 and "\n" not in value,
            "Use one nonempty sentence or label.",
        )
    _require(value != option["old"], "That value is already in the recording.")
    current = source
    if proposal.target in ("seconds", "pace"):
        chapter = source["chapters"][parts[1]]
        field, position, index = parts[2:]
        items = chapter.setdefault(field, [])
        current = next((x for x in items if x[position] == index), None)
        if current is None:
            current = {position: index}
            items.append(current)
            items.sort(key=lambda x: x[position])
        key = proposal.target
        if key == "seconds":
            _require(
                isinstance(value, float) and 0.5 <= value <= 8,
                "Use a pause between 0.5 and 8 seconds.",
            )
            current.setdefault("kind", "equation")
        else:
            _require(value in ("brisk", "steady", "measured"), "Choose brisk, steady or measured.")
    else:
        for index in parts[:-1]:
            current = current[index]
        key = parts[-1]
        _require(isinstance(value, str) == isinstance(option["old"], str))
        if key == "pause_s":
            _require(
                isinstance(value, float) and 0 <= value <= 10, "Use a pause up to ten seconds."
            )
    _require((current.get(key) if isinstance(current, dict) else current[key]) == option["old"])
    current[key] = value


def _copy(source: Path, dest: Path) -> None:
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    shutil.copyfile(source, dest)


def _inputs(root: Path, folder: str, stem: str) -> Iterator[str]:
    from tum_mcp.course.project.store import load_state

    receipt = _receipts(root, folder)[stem]
    references = {ref["key"] for ref in receipt["source_references"]}
    for item in load_state(root).resources:
        if item.resource.key in references and item.path:
            yield item.path
    for path in (
        ".tum-mcp/state.json",
        ".tum-mcp/coverage.json",
        "app/terms.json",
        f"{folder}/voice.json",
        f"{folder}/plan.json",
        _source(folder, stem),
    ):
        if confined(root, path).is_file():
            yield path
    for name in ("app/study", "app/exercises", "app/exam", "app/lectures"):
        for file in confined(root, name).rglob("*.json"):
            yield file.relative_to(root).as_posix()
    if folder == "videos":
        yield f"videos/scenes/{stem}/chapters.py"
        if confined(root, "videos/style.json").exists():
            yield "videos/style.json"
        for asset in confined(root, "videos/assets").rglob("*"):
            if asset.is_file():
                yield asset.relative_to(root).as_posix()


def _base(root: Path, folder: str, stem: str) -> dict:
    return {p: _hash(confined(root, p)) for p in _inputs(root, folder, stem)}


def _outputs(root: Path, folder: str, stem: str, receipt: dict) -> set[str]:
    names = {_source(folder, stem), f"{folder}/manifest.json"}
    build = f"{folder}/.build/{stem}"
    if folder == "audio":
        names.update("audio/" + receipt[k]["path"] for k in ("track", "script", "chapters"))
        names.update(
            f"{build}/{name}"
            for name in (
                "probe.json",
                "decode.json",
                "loudness.json",
                "validation.json",
                "teaching-review.md",
                "timeline.json",
            )
        )
        names.update(("audio/plan.json", "audio/playlist.m3u"))
        item = "audio-" + receipt["key"]
    else:
        names.update("videos/" + file["path"] for file in receipt["files"].values())
        names.update(
            (
                "videos/" + receipt["teaching_review"],
                f"{build}/timing.json",
                f"{build}/runs/{receipt['run']}/fresh-review.json",
            )
        )
        item = "video-" + stem
    names.update(
        f".tum-mcp/media-review/{item}-listening{suffix}" for suffix in (".json", ".receipt.json")
    )
    return names


def _stage(root: Path, work: Path, target: dict, proposal: Proposal) -> dict:
    folder, stem = target["folder"], target["stem"]
    receipt = _receipts(root, folder)[stem]
    _require(revision(receipt) == target["revision"])
    files = (
        receipt["files"].values()
        if folder == "videos"
        else (receipt[k] for k in ("track", "script", "chapters"))
    )
    for file in files:
        _require(_hash(confined(root, f"{folder}/{file['path']}")) == file["sha256"])
    base = _base(root, folder, stem)
    _require(base == target["inputs"])
    name = _source(folder, stem)
    _require(base[name] == target["source"])
    if folder == "videos":
        from tum_mcp.course.media import video_project
        from tum_mcp.course.media.video_style import staged_bytes

        scene = f"videos/scenes/{stem}/chapters.py"
        _require(base[scene] == receipt["inputs"]["scene"])
        style = staged_bytes(video_project.load_style(root))
        _require(hashlib.sha256(style).hexdigest() == receipt["inputs"]["style"])
        if receipt.get("assets_sha256"):
            _require(
                video_project._asset_digest(root, (root / scene).read_text(encoding="utf-8"))
                == receipt["assets_sha256"]
            )
    before = {p: _hash(confined(root, p)) for p in _outputs(root, folder, stem, receipt)}
    for path in [*base, f"{folder}/manifest.json"]:
        _copy(confined(root, path), confined(work, path))
    _require(
        _base(work, folder, stem) == base
        and _hash(work / folder / "manifest.json") == before[f"{folder}/manifest.json"]
    )
    for directory in ["chunks"] if folder == "audio" else ["audio", "cache"]:
        src = confined(root, f"{folder}/.build/{stem}/{directory}")
        for file in src.rglob("*"):
            if file.is_file() and file.suffix in {".wav", ".mp3", ".m4a", ".mp4", ".json"}:
                relative = file.relative_to(root).as_posix()
                _copy(confined(root, relative), confined(work, relative))
    source = _read(work / name)
    if folder == "audio":
        lines = [source["title"], ""]
        for c in source["chapters"]:
            lines.extend([c["title"], *c["sentences"], ""])
        _require(
            "\n".join(lines).strip()
            == confined(root, "audio/" + receipt["script"]["path"])
            .read_text(encoding="utf-8")
            .strip()
        )
    patch(source, target, proposal)
    _save(work / name, source)
    return {"base": base, "before": before}


def _reviewer(job: dict) -> Callable[[Path, str], dict]:
    """Run a fresh read-only review under the same Ask account and model."""
    from tum_mcp.course.app import ask_runtime
    from tum_mcp.course.review.runner import _ask

    provider, profile = job["provider"], job["profile"]
    _require(
        profile in {"codex-subscription", "codex-key", "claude-subscription"}
        and profile.startswith(provider + "-"),
        "This Ask profile cannot review video frames.",
    )
    args = ["--model", job["model"]] if job["model"] else []
    if provider == "codex":
        env = {**os.environ, "CODEX_HOME": str(ask_runtime.home(ask_runtime.CODEX_HOMES[profile]))}
        if job["effort"]:
            args.extend(["-c", f"model_reasoning_effort={json.dumps(job['effort'])}"])
    else:
        env = ask_runtime._claude_env()
        if job["effort"]:
            args.extend(["--effort", job["effort"]])

    def review(work: Path, prompt: str) -> dict:
        return _ask(
            work,
            prompt + " In summary, describe the specific visual evidence and "
            "how each concept is introduced, in at least 100 characters.",
            provider,
            None,
            env=env,
            options=args,
        )

    return review


def _render(work: Path, job: dict, phase: Callable[[str], None]) -> None:
    from tum_mcp.course.media import audio_project, audio_tts, listening, video_project
    from tum_mcp.course.review.runner import HOSTS

    stem = job["stem"]
    review = work / "review.md"
    receipt = _receipts(work, job["folder"])[stem]
    if job["folder"] == "audio":
        script = audio_project.load_script(work, stem)
        voice = audio_project._voice(work, script.voice)
        _require(
            voice.model_dump(mode="json")
            == audio_project.AudioReceipt.model_validate(receipt).voice.model_dump(mode="json"),
            "The original voice profile changed.",
        )
        report = audio_project.check(work, stem)
        _require(
            not report["errors"],
            "The revised script needs review. " + " ".join(report["errors"][:1]),
        )
        private_write(review, job["proposal"]["review"].encode())
        phase("Recording")
        audio_tts.synthesize(work, [stem])
        phase("Assembling")
        audio_project.publish(work, stem, review)
        phase("Listening")
        listening.listen_audio(work, stem)
    else:
        from tum_mcp.course.media.video_content import VoiceProfile

        provider = job["provider"]
        _require(
            provider in HOSTS,
            "This account has no fresh video reviewer. The original is unchanged.",
        )
        reviewer = _reviewer(job)
        _require(
            not video_project.check(work, stem).errors,
            "The storyboard or its lesson changed. Review the source and timing before editing.",
        )
        key = receipt["voice_profile_key"]
        profile = video_project.load_voice(work).profiles[key]
        _require(
            profile == VoiceProfile.model_validate(receipt["voice_profile"]),
            "The original voice profile changed.",
        )
        phase("Recording")
        audio_tts.synthesize_video(work, stem, key, profile)
        video_project.timing(work, stem, profile=key, silent=False)
        phase("Rendering")
        result = video_project.render(work, stem, quality="final", jobs=2, max_minutes=30, run=None)
        _require(result["ok"], "The video did not pass its final render checks.")
        run = result["run"]
        phase("Reviewing frames")
        checked = video_project.fresh_review(work, stem, run, host=provider, reviewer=reviewer)
        _require(
            not checked["sentences_not_shown"] and not checked["newcomer_gaps"],
            "The new video needs further visual or teaching review.",
        )
        findings = _read(work / checked["review"])
        _require(
            findings["judged"] and len(findings["summary"].strip()) >= 80,
            "The video reviewer did not supply a complete assessment.",
        )
        private_write(
            review,
            (
                f"Run {run}\n# Pause test\n"
                f"The reviewer checked {findings['judged']} working sentences against their "
                "frames and reported no missing operations. See the saved frame review.\n"
                f"# First-time viewer\n{findings['summary']}\n"
                f"# Change\n{job['proposal']['review']}\n"
            ).encode(),
        )
        video_project.publish(work, stem, run, teaching_review=review, visual_review="performed")
        phase("Listening")
        listening.listen_video(work, stem)

    from tum_mcp.course.app.build import read_content
    from tum_mcp.course.content.store import present
    from tum_mcp.course.media.inventory import discover
    from tum_mcp.course.project.store import load_state

    course = read_content(work) if present(work, "study") else None
    item = discover(work, load_state(work), course).requested(
        f"{'audio' if job['folder'] == 'audio' else 'video'}/{stem}"
    )
    if isinstance(item, str):
        raise CampusError(Code.STALE_RESULT, item)
    listening.verify_listening(work, item)


def _home(root: Path) -> Path:
    return private_path(root, "agent/media")


def _job(root: Path, key: str) -> Path:
    return private_path(root, f"agent/media/{UUID(key).hex}")


def _status(job: Path, phase: str, error: str = "") -> None:
    _save(job / "state.json", {"phase": phase, "error": error})


def _install(source: Path, dest: Path, digest: str | None) -> None:
    if digest is None:
        dest.unlink(missing_ok=True)
        return
    _require(_hash(source) == digest, "The saved media revision is incomplete.")
    temp = dest.with_name(f".ask-{uuid4().hex}")
    try:
        _copy(source, temp)
        temp.replace(dest)
    finally:
        temp.unlink(missing_ok=True)


def _recover(root: Path) -> None:
    marker = _home(root) / "switch.json"
    if not marker.exists():
        return
    record = _read(marker)
    job = _job(root, record["id"])
    if _read(job / "state.json")["phase"] != record["to"]:
        for name, digest in record["old"].items():
            live = confined(root, name)
            if _hash(live) == digest:
                continue
            _require(
                _hash(live) == record["new"][name],
                "A file changed during recovery. The backup has been retained.",
            )
            _install(confined(job, "rollback/" + name), live, digest)
    marker.unlink()


@contextmanager
def _guard(root: Path) -> Iterator[None]:
    try:
        with FileLock(str(private_path(root, "agent/media.lock")), timeout=8):
            marker = _home(root) / "switch.json"
            if marker.exists():
                with _writers(root, _read(marker)["folder"]):
                    _recover(root)
            yield
    except Timeout as err:
        raise CampusError(Code.WORKSPACE_CONFLICT, BUSY) from err


def _idle(root: Path) -> None:
    from tum_mcp.course.workflow.tasks import read_task

    task = read_task(root)
    _require(not task or task.phase not in ("pending", "ready"), BUSY)


def _switch(root: Path, job: Path, details: dict, dest: str) -> None:
    """Version both sides before the first replacement. Commit by recording the new phase."""
    folder, stem = details["folder"], details["stem"]
    with _guard(root), _writers(root, folder):
        _switch_locked(root, job, details, dest, folder, stem)


@contextmanager
def _writers(root: Path, folder: str) -> Iterator[None]:
    # The switch and crash recovery take the same locks, in this order, inside _guard.
    from tum_mcp.course.media.audio_project import _audio_lock
    from tum_mcp.course.media.video_project import locked

    lock = _audio_lock if folder == "audio" else locked
    with (
        FileLock(str(private_path(root, "update.lock")), timeout=5),
        FileLock(str(private_path(root, "task.lock")), timeout=5),
        lock(root),
    ):
        yield


def _switch_locked(root: Path, job: Path, details: dict, dest: str, folder: str, stem: str) -> None:
    _idle(root)
    state = _read(job / "state.json")["phase"]
    _require(state in (("Installing", "Undone") if dest == "Ready" else ("Ready",)))
    _require(not (job / "cancel").exists(), "Cancelled")
    if state == "Installing":
        _require(
            sum(p.stat().st_size for p in _home(root).rglob("*") if p.is_file()) < LIMIT,
            "The saved recordings and candidate exceed the local storage limit.",
        )
        work = job / "work"
        _require(_base(root, folder, stem) == details["base"])
        receipt = _receipts(work, folder)[stem]
        names = _outputs(work, folder, stem, receipt)
        before = details["before"]
        after = {}
        for name in sorted(names):
            old = confined(root, name)
            new = confined(work, name)
            if name == f"{folder}/manifest.json":
                _require(revision(_receipts(root, folder)[stem]) == details["revision"])
                before[name] = _hash(old)
            _require(_hash(old) == before.get(name))
            if not new.is_file():
                continue
            after[name] = _hash(new)
            if (
                name in {"audio/playlist.m3u", "audio/plan.json"}
                and before.get(name) == after[name]
            ):
                del after[name]
                continue
            if old.is_file():
                _copy(old, confined(job, "before/" + name))
            _copy(new, confined(job, "after/" + name))
        _save(
            job / "versions.json",
            {
                "before": {p: before.get(p) for p in after},
                "after": after,
                "old": details["revision"],
                "new": revision(receipt),
            },
        )
    versions = _read(job / "versions.json")
    old, new = ("before", "after") if dest == "Ready" else ("after", "before")
    for path, digest in details["base"].items():
        if path not in versions[old]:
            _require(_hash(confined(root, path)) == digest)
    saved, desired = {}, {}
    for name, expected in versions[old].items():
        live = confined(root, name)
        saved[name] = _hash(live)
        desired[name] = versions[new][name]
        if saved[name] is not None:
            _copy(live, confined(job, "rollback/" + name))
        if name == f"{folder}/manifest.json":
            # Preserve intervening changes to other recordings.
            field = "categories" if folder == "audio" else "videos"
            data = _read(live)
            previous = _read(job / old / name)
            key = next(k for k, r in previous[field].items() if r["stem"] == stem)
            _require(data[field].get(key) == previous[field][key])
            data[field][key] = _read(job / new / name)[field][key]
            _save(job / "manifest.json", data)
            desired[name] = _hash(job / "manifest.json")
        else:
            _require(saved[name] == expected)
    marker = _home(root) / "switch.json"
    # Leave space for rollback even if the largest target is written last.
    largest = max((confined(root, p).stat().st_size for p in saved if saved[p]), default=0)
    _require(
        shutil.disk_usage(root).free > largest * 2 + 64 * 1024**2,
        "Free disk space before switching recordings.",
    )
    _save(marker, {"id": job.name, "folder": folder, "old": saved, "new": desired, "to": dest})
    try:
        manifest = f"{folder}/manifest.json"
        for name in sorted(desired, key=lambda p: p == manifest):
            if saved[name] == desired[name]:
                continue
            live = confined(root, name)
            _require(_hash(live) == saved[name])
            file = job / "manifest.json" if name == manifest else confined(job, new + "/" + name)
            _install(file, live, desired[name])
        _status(job, dest)
    finally:
        _recover(root)
    shutil.rmtree(job / "rollback", ignore_errors=True)


def _run(root: Path, job: Path) -> None:
    def phase(name: str) -> None:
        if (job / "cancel").exists():
            raise CampusError(Code.WORKSPACE_CONFLICT, "Cancelled")
        _status(job, name)

    work = job / "work"
    try:
        with FileLock(str(job / "running.lock"), timeout=0):
            details = _read(job / "request.json")
            phase("Preparing")
            _idle(root)
            used = sum(p.stat().st_size for p in _home(root).rglob("*") if p.is_file())
            _require(
                used < LIMIT and shutil.disk_usage(root).free > 1024**3,
                "Not enough space to preserve the original and render this edit.",
            )
            details.update(
                _stage(root, work, details, Proposal.model_validate(details["proposal"]))
            )
            _save(job / "request.json", details)
            _render(work, details, phase)
            phase("Installing")
            _switch(root, job, details, "Ready")
    except Exception as exc:
        # Worker failures must remain visible after a tab reconnects.
        reason = (
            exc.message
            if isinstance(exc, CampusError)
            else "The candidate could not be verified. The original was kept."
        )
        if _read(job / "state.json")["phase"] != "Ready":
            _status(job, "Cancelled" if (job / "cancel").exists() else "Failed", reason[:350])
    finally:
        shutil.rmtree(work, ignore_errors=True)


def propose(
    root: Path,
    chat: UUID,
    provider: str,
    target: dict,
    text: str,
    *,
    profile: str = "",
    settings: dict | None = None,
) -> str:
    proposal = Proposal.model_validate_json(text)
    _require(
        proposal.target in target.get("options", {}), "Select the exact sentence or label first."
    )
    inputs = _base(root, target["folder"], target["stem"])
    name = _source(target["folder"], target["stem"])
    _require(inputs.get(name) == target["source"])
    source = _read(confined(root, name))
    patch(source, target, proposal)
    job = _job(root, uuid4().hex)
    _save(
        job / "request.json",
        {
            **target,
            "inputs": inputs,
            "chat": str(chat),
            "provider": provider,
            "proposal": proposal.model_dump(),
            "profile": profile,
            "model": (settings or {}).get("model", ""),
            "effort": (settings or {}).get("effort", ""),
        },
    )
    _status(job, "Proposed")
    return job.name


def action(
    root: Path, chat: UUID, key: str, verb: Literal["status", "apply", "cancel", "undo", "redo"]
) -> dict:
    job = _job(root, key)
    with _guard(root):
        _require((job / "request.json").is_file())
        details = _read(job / "request.json")
        _require(details["chat"] == str(chat))
        state = _read(job / "state.json")
        if state["phase"] not in {"Proposed", "Ready", "Undone", "Cancelled", "Failed"} and (
            time.time() - (job / "state.json").stat().st_mtime > 5
        ):
            try:
                with FileLock(str(job / "running.lock"), timeout=0):
                    _status(
                        job,
                        "Failed",
                        "The preview stopped during this edit. Select the moment again.",
                    )
            except Timeout:
                pass  # The worker is still running in this or another preview.
        if verb == "apply" and state["phase"] == "Proposed":
            _status(job, "Queued")
            threading.Thread(target=_run, args=(root, job), daemon=True).start()
        elif verb == "cancel" and state["phase"] not in ("Ready", "Undone", "Failed"):
            (job / "cancel").touch()
            _status(job, "Cancelled")
    if verb in ("undo", "redo"):
        _switch(root, job, details, "Undone" if verb == "undo" else "Ready")
    option = details["options"][details["proposal"]["target"]]
    state = _read(job / "state.json")
    return {
        **state,
        "revision": (
            _read(job / "versions.json")["new"]
            if state["phase"] == "Ready"
            else details["revision"]
        ),
        "id": key,
        "stem": details["stem"],
        "kind": "audio" if details["folder"] == "audio" else "video",
        "at": option["at"],
        "field": details["proposal"]["target"],
        "before": option["old"],
        "after": details["proposal"]["replacement"],
    }


def index(root: Path, folder: str, load: Callable[[Path], dict]) -> dict:
    """Pin only the local preview. Published indexes and downloads keep their public paths."""

    def add(value: object) -> None:
        if isinstance(value, dict):
            if "track" in value and value.get("stem") in receipts:
                value["mediaRevision"] = revision(receipts[value["stem"]])
            for child in value.values():
                add(child)
        elif isinstance(value, list):
            for item in value:
                add(item)

    with _guard(root):
        result = load(root)
        if not any(result.values()):
            return result
        receipts = _receipts(root, folder)
        add(result)
        return result


def open_version(root: Path, name: str, version: str):
    """Open the stream under the switch lock, never fall through to a newer file."""
    folder, _, filename = name.split("/")
    stem = filename.rsplit(".", 1)[0]
    with _guard(root):
        current = _receipts(root, folder).get(stem)
        if current and revision(current) == version:
            return confined(root, name).open("rb")
        for path in _home(root).glob("*/versions.json"):
            versions = _read(path)
            side = (
                "before"
                if versions["old"] == version
                else "after"
                if versions["new"] == version
                else ""
            )
            if side and versions[side].get(name):
                return confined(path.parent, side + "/" + name).open("rb")
    raise CampusError(Code.STALE_RESULT, STALE)
