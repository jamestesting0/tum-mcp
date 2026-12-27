"""Blind judging: anonymized outputs, cited sources and the rubric, scored by a pinned model."""

import hashlib
import json
import random
import re
import shutil
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from skill_lab import LabError, hosts, models, paths, rounds
from skill_lab.models import ModelSpec
from skill_lab.runs import inventory_hash

DIMENSIONS = (
    "correctness",
    "coverage",
    "clarity",
    "cohesion",
    "cognitive_load",
    "representation",
    "practice",
    "intuition",
)
SHEET_DIMENSIONS = (
    "correctness",
    "coverage",
    "clarity",
    "representation",
    "organization",
    "redundancy",
)
JSON_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)
# The judge compares only workspaces both runs built; the others are named, not judged.
WORKSPACE_FOLDERS = {
    "study": "Study",
    "exercises": "Exercises",
    "exam": "Exam",
    "lectures": "Lecture",
}


def find_run(round_id: str, reference: str) -> dict | None:
    """A run of this round by id, or of an earlier round as ROUND/RUN."""
    source, run_id = reference.split("/", 1) if "/" in reference else (round_id, reference)
    return next((run for run in rounds.runs_of(source) if run["id"] == run_id), None)


def default_pairs(round_id: str) -> list[list[str]]:
    """Each baseline against this round's newest completed run by the same author."""
    config = rounds.load(round_id)
    pairs = []
    for reference in config.get("baselines") or []:
        baseline = find_run(round_id, reference)
        if baseline is None:
            raise LabError(f"Baseline {reference} does not exist.")
        latest = [
            run
            for run in rounds.runs_of(round_id)
            if rounds.author_identity(run["author"]) == rounds.author_identity(baseline["author"])
            and rounds.comparable(baseline, run)
        ]
        if not latest:
            raise LabError(
                f"No completed run by {baseline['author']} to judge against {reference}."
            )
        pairs.append([reference, max(latest, key=lambda run: run["started"])["id"]])
    if not pairs:
        raise LabError("The round names no baselines; give --pairs left:right or set baselines.")
    return pairs


def rubric_references(run: dict) -> Path:
    repo = paths.round_dir(run["round"]) / "variants" / run["variant"] / "repo"
    return repo / "src/tum_mcp/bundled/skills/review-course/references"


def copy_sources(run: dict, destination: Path) -> str | None:
    """Copy available materials and verify the inventory of the copied bytes."""
    workspace = paths.round_dir(run["round"]) / "runs" / run["id"] / "workspace"
    destination.mkdir(parents=True)
    return inventory_hash(workspace, copy_to=destination)


def assign_ids(pair_key: str) -> dict[str, str]:
    seed = int(hashlib.sha256(pair_key.encode()).hexdigest()[:12], 16)
    order = ["left", "right"]
    random.Random(seed).shuffle(order)  # noqa: S311 - reproducible shuffle, not security
    return {"A": order[0], "B": order[1]}


def pick_run(
    round_id: str, reference: str, *, confirm: bool, author: str, scenario: str | None
) -> dict:
    runs = rounds.runs_of(round_id)
    named = find_run(round_id, reference)
    if named:
        if named["status"] != "completed":
            raise LabError(f"Run {reference} is {named['status']}, not completed.")
        return named
    candidates = [
        run
        for run in runs
        if run["variant"] == reference
        and rounds.eligible(run)
        and bool(run.get("confirm")) == confirm
        and rounds.author_identity(run["author"]) == rounds.author_identity(author)
        and (scenario is None or run["scenario"] == scenario)
    ]
    if not candidates:
        raise LabError(
            f"No completed {'confirmation ' if confirm else ''}run of {reference} by {author}"
            + (f" on {scenario}" if scenario else "")
            + "; name runs directly, for example base-2:dom-1."
        )
    return max(candidates, key=lambda run: run["started"])


def copy_candidate(run: dict, destination: Path) -> None:
    run_dir = paths.round_dir(run["round"]) / "runs" / run["id"]
    project = run_dir / "workspace" / run["project"] if run.get("project") else None
    destination.mkdir(parents=True)
    if project is None:
        (destination / "NO_PROJECT.txt").write_text("This run produced no course project.\n")
        return
    for folder in WORKSPACE_FOLDERS:
        source = project / "app" / folder
        for path in source.rglob("*.json"):
            target = destination / path.relative_to(project)
            target.parent.mkdir(parents=True, exist_ok=True)
            if path.is_symlink():
                raise LabError("Linked authored content cannot enter a judge packet.")
            shutil.copyfile(path, target)


def candidate_files(run: dict, destination: Path) -> dict:
    from tum_mcp.course.app.browser_evidence import current_sheets
    from tum_mcp.course.content.figures import FIGURE_IMAGE, figure_bytes, figure_images
    from tum_mcp.course.project.store import confined

    app = destination / "app"
    workspaces = {
        name: [str(path.relative_to(destination)) for path in sorted((app / name).rglob("*.json"))]
        for name in WORKSPACE_FOLDERS
        if (app / name).is_dir()
    }
    captures = {}
    figures = set()
    if workspaces and run.get("project"):
        project = paths.round_dir(run["round"]) / "runs" / run["id"] / "workspace" / run["project"]
        # Only figures referenced by retained workspaces belong in the blind packet.
        for files in workspaces.values():
            for relative in files:
                content = json.loads((destination / relative).read_bytes())
                for image in figure_images(content):
                    if FIGURE_IMAGE.fullmatch(image):
                        figures.add("app/" + image)
        for name in sorted(figures):
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(figure_bytes(confined(project, name)))
        for item, widths in current_sheets(project).items():
            owner = item.partition("/")[0]
            if ("lectures" if owner == "lecture" else owner) not in workspaces:
                continue
            for width, names in widths.items():
                for name in names:
                    source = confined(project, name)
                    target = destination / source.relative_to(project / ".tum-mcp")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
                    captures.setdefault(item, {}).setdefault(width, []).append(
                        str(target.relative_to(destination))
                    )
    return {"workspaces": workspaces, "figures": sorted(figures), "verified_captures": captures}


def packet_manifest(packet: Path, runs: dict[str, dict], reference: dict) -> dict:
    candidates = {
        key: candidate_files(run, packet / "candidates" / key) for key, run in runs.items()
    }
    references = rubric_references(reference)
    guides = []
    for source in sorted(references.rglob("*")):
        if source.is_file() and not source.is_symlink():
            target = packet / "rubric" / source.relative_to(references)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            guides.append(str(target.relative_to(packet)))
    common = set.intersection(*(set(data["workspaces"]) for data in candidates.values()))
    dimensions = DIMENSIONS
    if common == {"exam"}:
        # A sheet by itself has a distinct rubric. An exam with practice also
        # needs the comparison dimensions covering solutions and guidance.
        practice = False
        for key in runs:
            index = packet / "candidates" / key / "app/exam/exam.json"
            if index.exists():
                exam = json.loads(index.read_bytes())
                practice |= bool(exam.get("patterns") or exam.get("mocks"))
        if not practice:
            dimensions = SHEET_DIMENSIONS
    manifest = {
        "candidates": candidates,
        "guides": guides,
        "dimensions": list(dimensions),
        "score_keys": sorted("lessons" if key == "study" else key for key in common),
    }
    (packet / "packet.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def instructions(packet: Path, template: str) -> tuple[str, dict]:
    manifest = json.loads((packet / "packet.json").read_bytes())
    if not manifest["score_keys"] or "rubric/rubric.md" not in manifest["guides"]:
        raise LabError("No shared authored workspace or reference rubric to judge.")
    prompt = (paths.PROMPTS / template).read_text(encoding="utf-8")
    prompt = prompt.replace("{dimensions}", ", ".join(manifest["dimensions"]))
    return prompt.replace("{score_keys}", ", ".join(manifest["score_keys"])), manifest


def build_packet(pair_key: str, left: dict, right: dict, packet: Path) -> dict:
    ids = assign_ids(pair_key)
    if packet.exists():
        shutil.rmtree(packet)
    runs = {"left": left, "right": right}
    inventories = {}
    for letter, side in ids.items():
        copy_candidate(runs[side], packet / "candidates" / letter)
        inventories[letter] = copy_sources(runs[side], packet / "sources" / letter)
    apps = {letter: packet / "candidates" / letter / "app" for letter in ids}
    unjudged = {}
    for name, workspace in WORKSPACE_FOLDERS.items():
        built = [letter for letter, app in apps.items() if (app / name).is_dir()]
        if len(built) == 1:
            unjudged[workspace] = runs[ids[built[0]]]["id"]
            shutil.rmtree(apps[built[0]] / name)
    same_materials = None if None in inventories.values() else inventories["A"] == inventories["B"]
    packet_manifest(packet, {key: runs[side] for key, side in ids.items()}, left)
    return {
        "ids": ids,
        "unjudged": unjudged,
        "same_materials": same_materials,
        "available_source_inventories": inventories,
    }


def parse_verdict(text: str, dimensions: tuple[str, ...] = DIMENSIONS) -> dict:
    blocks = JSON_BLOCK.findall(text)
    if not blocks:
        raise LabError("The judge did not return a ```json verdict block.")
    verdict = json.loads(blocks[-1])
    if not isinstance(verdict, dict):
        raise LabError("The judge verdict must be an object.")
    for key in ("scores", "preference", "overall"):
        if key not in verdict:
            raise LabError(f"The judge verdict lacks {key!r}.")
    choices = ("A", "B", "tie")
    if verdict["overall"] not in choices:
        raise LabError("The judge verdict's overall must be A, B or tie.")
    scores, preferences = verdict["scores"], verdict["preference"]
    if not isinstance(scores, dict) or set(scores) != {"A", "B"}:
        raise LabError("Provide separate scores for A and B.")
    for row in scores.values():
        if (
            not isinstance(row, dict)
            or set(row) != set(dimensions)
            or any(type(value) is not int or value not in (1, 2, 3) for value in row.values())
        ):
            raise LabError("Score every requested dimension from 1 to 3.")
    if (
        not isinstance(preferences, dict)
        or set(preferences) != set(dimensions)
        or any(choice not in choices for choice in preferences.values())
    ):
        raise LabError("Give a valid preference for every requested dimension.")
    if not isinstance(verdict.get("why"), str) or not verdict["why"].strip():
        raise LabError("Provide evidence for the verdict.")
    return verdict


def unblind(verdict: dict, ids: dict[str, str], names: dict[str, str]) -> dict:
    def name(letter: str) -> str:
        return names[ids[letter]] if letter in ids else letter

    return {
        "overall": name(verdict["overall"]),
        "preference": {dim: name(str(v)) for dim, v in verdict["preference"].items()},
        "scores": {name(letter): scores for letter, scores in verdict["scores"].items()},
        "why": verdict.get("why", ""),
    }


def _run_judges(judges: list[ModelSpec], runner: Callable[[ModelSpec], dict]) -> list[dict]:
    if len(judges) > 1 and len({spec.host for spec in judges}) == len(judges):
        with ThreadPoolExecutor(max_workers=len(judges)) as pool:
            return list(pool.map(runner, judges))
    return [runner(spec) for spec in judges]


def judge_pair(
    round_id: str,
    left_variant: str,
    right_variant: str,
    *,
    confirm: bool = False,
    judges: list[ModelSpec] | None = None,
) -> dict:
    config = rounds.load(round_id)
    if judges is None:
        judges = (
            [ModelSpec.from_dict(item) for item in config["confirm_judges"]]
            if confirm
            else [ModelSpec.from_dict(config["roles"]["judge"])]
        )
    for spec in judges:
        models.validate(spec, role="judge", profile_home=paths.profile_home(spec.host))
    rounds.check_budget(round_id, "judge_sessions", len(judges))
    author = str(ModelSpec.from_dict(config["roles"]["author"]))
    left = pick_run(round_id, left_variant, confirm=confirm, author=author, scenario=None)
    right = pick_run(round_id, right_variant, confirm=confirm, author=left["author"], scenario=None)
    if rounds.author_identity(left["author"]) != rounds.author_identity(right["author"]):
        raise LabError("Judged runs must share the author model.")
    if not rounds.comparable(left, right):
        raise LabError("Require completed runs of the same scenario, scope and stage.")

    def label(run: dict) -> str:
        return f"{run['round']}/{run['id']}" if run["round"] != round_id else run["id"]

    left_id, right_id = label(left), label(right)
    if left_id == right_id:
        raise LabError("Cannot compare a run with itself.")
    left_variant, right_variant = left["variant"], right["variant"]
    if left_variant == right_variant or left["round"] != right["round"]:
        left_variant, right_variant = left_id, right_id
    pair_key = f"{round_id}|{left_id}|{right_id}|{int(confirm)}"
    pair_id = f"{'confirm-' if confirm else ''}{left_id}-vs-{right_id}".replace("/", "-")
    directory = rounds.attempt_directory(round_id, "judge", pair_id)
    packet = directory / "packet"
    built = build_packet(pair_key, left, right, packet)
    ids = built["ids"]
    names = {"left": left_variant, "right": right_variant}
    prompt, manifest = instructions(packet, "judge.md")
    prompt += (
        "\nUse `sources/A/` for candidate A and `sources/B/` for candidate B. "
        "These directories hold available materials for each candidate, with each project's "
        "relative root preserved. Availability does not establish that the author read a file.\n"
    )
    timeout = int(config["budget"]["turn_timeout_min"]) * 60

    def run_judge(spec: ModelSpec) -> dict:
        home = paths.profile_home(spec.host)
        environment = hosts.clean_environment({}, home, None, spec.host)
        result = hosts.run_turn(
            spec,
            prompt,
            workspace=packet,
            environment=environment,
            session=None,
            timeout=timeout,
            raw=rounds.reserve_session(round_id, directory, spec),
            judge=True,
        )
        entry: dict = {
            "judge": str(spec),
            "model_reported": result.model_reported,
            "matches": models.reported_matches(spec, result.model_reported),
        }
        if result.is_error:
            entry["error"] = result.error
        else:
            try:
                verdict = parse_verdict(result.text, tuple(manifest["dimensions"]))
                entry["verdict"] = unblind(verdict, ids, names)
                entry["choice"] = ids.get(verdict["overall"], "tie")
            except (LabError, ValueError) as error:
                entry["error"] = str(error)
        return entry

    sessions = _run_judges(judges, run_judge)
    valid = bool(sessions) and all(s.get("matches") is True and "choice" in s for s in sessions)
    outcome = {
        "pair": pair_id,
        "confirm": confirm,
        "left": {"variant": left_variant, "run": left_id, "scenario": left["scenario"]},
        "right": {
            "variant": right_variant,
            "run": right_id,
            "scenario": right["scenario"],
        },
        "author": left["author"],
        "authors": {"left": left["author"], "right": right["author"]},
        "unjudged": built["unjudged"],
        "same_materials": built["same_materials"],
        "available_source_inventories": built["available_source_inventories"],
        "ids": ids,
        "sessions": sessions,
        "conclusive": valid and built["same_materials"] is True,
        "all_prefer_right": valid
        and built["same_materials"] is True
        and all(s["choice"] == "right" for s in sessions),
    }
    (directory / "result.json").write_text(json.dumps(outcome, indent=2), encoding="utf-8")
    return outcome


def parse_review(text: str, manifest: dict | None = None) -> dict:
    blocks = JSON_BLOCK.findall(text)
    if not blocks:
        raise LabError("The reviewer did not return a ```json block.")
    review = json.loads(blocks[-1])
    for key in ("scores", "findings"):
        if key not in review:
            raise LabError(f"The review lacks {key!r}.")
    if manifest:
        scores = review["scores"]
        if not isinstance(scores, dict) or set(scores) != set(manifest["score_keys"]):
            raise LabError("Score every workspace listed in packet.json.")
        for row in scores.values():
            if (
                not isinstance(row, dict)
                or set(row) != set(manifest["dimensions"])
                or any(type(v) is not int or v not in (1, 2, 3) for v in row.values())
            ):
                raise LabError("Score the requested rubric dimensions from 1 to 3.")
        if not isinstance(review["findings"], list):
            raise LabError("Give findings as a list.")
    return review


def other_host_reviewer(config: dict, author_host: str) -> ModelSpec:
    for item in config.get("confirm_judges") or []:
        spec = ModelSpec.from_dict(item)
        if spec.host != author_host:
            return spec
    raise LabError("The round has no confirmation judge on the other host; pass --judge.")


def review_run(round_id: str, run_id: str, *, judges: list[ModelSpec] | None = None) -> dict:
    config = rounds.load(round_id)
    run = pick_run(round_id, run_id, confirm=False, author="", scenario=None)
    if judges is None:
        judges = [other_host_reviewer(config, run["author"].split(":", 1)[0])]
    for spec in judges:
        models.validate(spec, role="judge", profile_home=paths.profile_home(spec.host))
    rounds.check_budget(round_id, "judge_sessions", len(judges))
    directory = rounds.attempt_directory(round_id, "judge", f"review-{run_id}".replace("/", "-"))
    packet = directory / "packet"
    if packet.exists():
        shutil.rmtree(packet)
    copy_candidate(run, packet / "candidates" / "A")
    copy_sources(run, packet / "sources")
    packet_manifest(packet, {"A": run}, run)
    prompt, manifest = instructions(packet, "review.md")
    prompt += "\nThe sources directory contains available materials. Reads are unverified.\n"
    timeout = int(config["budget"]["turn_timeout_min"]) * 60

    def run_reviewer(spec: ModelSpec) -> dict:
        result = hosts.run_turn(
            spec,
            prompt,
            workspace=packet,
            environment=hosts.clean_environment({}, paths.profile_home(spec.host), None, spec.host),
            session=None,
            timeout=timeout,
            raw=rounds.reserve_session(round_id, directory, spec),
            judge=True,
        )
        entry: dict = {
            "judge": str(spec),
            "model_reported": result.model_reported,
            "matches": models.reported_matches(spec, result.model_reported),
        }
        if result.is_error:
            entry["error"] = result.error
        else:
            try:
                entry["review"] = parse_review(result.text, manifest)
            except (LabError, ValueError) as error:
                entry["error"] = str(error)
        return entry

    sessions = _run_judges(judges, run_reviewer)
    outcome = {"review": run_id, "author": run["author"], "sessions": sessions}
    (directory / "result.json").write_text(json.dumps(outcome, indent=2), encoding="utf-8")
    return outcome
