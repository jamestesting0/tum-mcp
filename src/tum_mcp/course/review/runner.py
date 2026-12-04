"""A fresh checker for hosts without subagents: an installed agent CLI run headless.

The checker gets read-only tools and answers on standard output, so it can read the packet
and the course but write nothing; its answers are recorded as fresh. The launch also turns
off the hooks, plugins, skills, MCP servers and Codex execpolicy rules the user or project
configured, since those run commands outside the model's tools or its sandbox. What an
administrator enforces cannot be turned off by a user process: Claude managed settings and
the hooks of managed plugins, and Codex managed hooks and exec policy in requirements.toml.
Only an OS-level read-only sandbox around the whole process would bind those too.
"""

import json
import re
import shlex
import subprocess
from pathlib import Path

from filelock import FileLock, Timeout
from pydantic import JsonValue

from tum_mcp.course.checks.plans import plan_packet, record_gate
from tum_mcp.course.project.store import confined, private_name
from tum_mcp.course.review import loop
from tum_mcp.errors import CampusError, Code

# --allowedTools alone only preapproves tools, so a host whose settings also allow writes,
# shell or MCP servers would hand them to the checker. --tools sets the built-in tools that
# exist at all, --strict-mcp-config without --mcp-config loads no MCP server, and dontAsk
# denies anything not preapproved instead of following a configured bypass mode. Command
# hooks run outside those tools: disableAllHooks drops every hook outside managed policy
# (by hand on 2.1.326, a project's SessionStart and UserPromptSubmit hooks wrote no marker
# with it, both without), and --disable-slash-commands loads no skill, whose frontmatter can
# carry hooks too. --restricted is not used: it also skips the user's settings, where a
# checker's provider endpoint or token may be configured, so the checker could not log in.
CLAUDE_TOOLS = "Read,Grep,Glob"
# 0.29.1's launch, which every supported CLI version accepts.
HOSTS = {
    "claude": ["claude", "-p", "{prompt}", "--allowedTools", CLAUDE_TOOLS],
    "codex": ["codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check", "{prompt}"],
}
# The read-only flags, each with its value: a flag joins the launch after the host's first
# arguments only when the installed CLI lists it, and its value when that is a choice or a
# feature, so an older CLI still starts 0.29.1's checker.
#
# --sandbox read-only confines only Codex's shell; MCP servers, plugins, connected apps and
# hooks run outside it, so the checker loads none of them. --ignore-user-config skips
# config.toml (and with it the project trust that loads .codex/ config), but hooks.json
# files in other layers still load, so hooks are disabled as a feature. --ignore-rules
# skips the user and project execpolicy .rules files: a command an allow rule matches
# runs outside the sandbox, so a rule allowing `mkdir -p` or `curl` would let the
# checker write. Skipping config.toml also skips its model choice: the checker runs
# Codex's default model.
HARDENING: dict[str, tuple[tuple[str, ...], ...]] = {
    "claude": (
        ("--settings", '{"disableAllHooks": true}'),
        ("--disable-slash-commands",),
        ("--tools", CLAUDE_TOOLS),
        ("--strict-mcp-config",),
        ("--permission-mode", "dontAsk"),
    ),
    "codex": (
        ("--ignore-user-config",),
        ("--ignore-rules",),
        ("--disable", "hooks"),
        ("--disable", "plugins"),
        ("--disable", "apps"),
    ),
}
# Where each host lists its flags, and, for Codex, the features --disable takes.
HELP = {"claude": ["--help"], "codex": ["exec", "--help"]}
FEATURES = {"codex": ["features", "list"]}
_SUPPORTED: dict[str, tuple[tuple[str, ...], ...]] = {}


def _output(binary: str, arguments: list[str]) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - the host CLI's own help
            [binary, *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return f"{done.stdout}\n{done.stderr}"


def _supported(host: str, binary: str) -> tuple[tuple[str, ...], ...]:
    """The read-only flags the installed CLI accepts, read from its own help once: a flag it
    lists, with a permission mode among its listed choices or a feature it names."""
    if binary not in _SUPPORTED:
        text = _output(binary, HELP[host])
        features = (
            {
                line.split()[0]
                for line in _output(binary, FEATURES[host]).splitlines()
                if line.split()
            }
            if host in FEATURES
            else set()
        )

        def listed(word: str) -> bool:
            return re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text) is not None

        def accepted(pair: tuple[str, ...]) -> bool:
            if not listed(pair[0]):
                return False
            if pair[0] == "--disable":
                return pair[1] in features
            return pair[0] != "--permission-mode" or f'"{pair[1]}"' in text

        _SUPPORTED[binary] = tuple(pair for pair in HARDENING[host] if accepted(pair))
    return _SUPPORTED[binary]


def _launch(host: str) -> list[str]:
    """The host's 0.29.1 launch with every read-only flag its installed CLI accepts."""
    base = HOSTS[host]
    flags = [part for pair in _supported(host, base[0]) for part in pair]
    at = 3 if host == "claude" else 2
    return [*base[:at], *flags, *base[at:]]


# What each host's checker can run, stated in its brief: in the FAI round about 390 of 850
# failed Claude checker calls were python, jq or compound shell the host never allows.
# `tum-mcp study text` stays out: it writes the extracted text cache into the project.
TOOLS = {
    "claude": "Your only tools are Read, Grep and Glob. There is no shell: python, jq, "
    "piped commands and tum-mcp do not run. Your working directory is the project: use paths "
    "relative to it, such as app/study/units/X.json or .tum-mcp/review/passages/study/X/HASH.txt. "
    "Read a cited PDF's pages with Read. ",
    "codex": "You have a read-only shell; read and search files with it (sed -n, grep -n). ",
}
VISUAL_GUIDANCE = (
    "For requested visuals, open the item's current desktop captures (phone only when asked) under "
    "`visual_sheets` before scoring. Use all six criteria with integer scores of 1, 2 or 3 "
    "when supported by the evidence. Never guess a score for a capture you could not inspect."
)
PROMPT = (
    "You are a fresh course reviewer. You did not write this content. Read the review packet "
    "at {packet} and the course files it names. {tools}Each item's `passages` names a text "
    "file with one passage per line: its path, a tab, then its text, each escaped as in a "
    "JSON string, so \\n is a line break. Read it a page of lines at a time, or find a passage "
    "by searching its words or its path (escape [ and ]). Copy quotes and "
    "locations from that file into your answer unchanged. An older packet lists `passages` "
    "inline instead, each with its path and text; use them the same way. For cited PDF "
    "pages, look up the source path and revision in .tum-mcp/state.json. If the revisions "
    "match, open any existing "
    ".tum-mcp/cache/pages/<sha256>/<page>.png with your image tool before trying to render "
    "the PDF again. The project is read-only. Report limits on the evidence you could inspect. "
    "Before judging, apply the packet's `guidance` for its `profile` when interpreting the "
    "shared checks. Audit source coverage using each item's preparation.demands and the "
    "packet's scope_dispositions, reading .tum-mcp/coverage.json and the source pages when "
    "needed. Do not regenerate coverage reports or browser receipts in this read-only "
    "session; the packet already contains current deterministic results. "
    f"{loop.REPAIR_GUIDANCE} "
    "For lecture-selection, read the full compact transcript in the item's "
    "`evidence`, check every selection and omission, and inspect the comparison materials. "
    "For every item, answer every check in its "
    "`needs`, verify every finding in its `verify` and score every visual in its `visuals`, "
    "exactly in the packet's `answer` format. "
    f"{VISUAL_GUIDANCE} "
    "Rule on every `report` flag marked "
    "`needs_ruling` in `flags`. Every pass with `default_fail: true` needs its own `evidence` "
    "field. For intuition.concepts_instanced, put every planned concept name and its instance's "
    "block in that field, not only in `reason`. For coverage.examples_selected, compare each "
    "planned `example`, regardless of concept kind, with its `example_block`, the source "
    "pages and current rendered captures. Compare the block's representation with the source "
    "picture, not just its text or result. Name the concept and planned block in evidence. "
    "Explain whether that block "
    "preserves the inputs, natural representation, decisive tests and working, and endpoint "
    "or comparison. A concept mention, correct total or different example cannot stand in "
    "for this teaching. Judge the meaning; do not count steps or require a template. A useful "
    "continuation beyond the lecture is valid. For representation.process_shown, compare each "
    "step's actions and resulting state with the cited pages. Require one operation per step "
    "at source granularity or finer, preserving every intermediate state in one walkthrough. "
    "One atomic action affecting several items stays one step. Judge operations and states, "
    "not sentence or step counts. Resolve a finding only by quoting the rewritten "
    "passage, and only when "
    "it reads well on its own. Hunt for failures: for each check inspect the passages most "
    "likely to fail it. File each defect once under the owner check from the rubric's "
    "'One owner per problem' table; list other asked checks it fails in the finding's `also`. "
    "Pass when those passages pass. Pass as not applicable only when the subject is legitimately "
    "outside the item's profile and assigned demands. Missing required teaching, guidance or "
    "practice is a gap, not an inapplicable subject. "
    "Uncertain requires a non-empty missing field naming the specific artifact or source "
    "page that cannot be opened and why. Incomplete sampling or 'not independently verified' "
    "is not unavailable evidence: a sampled check whose likeliest failures pass is a pass. For "
    "correctness.recomputed and correctness.answer_key, inspect the key script's inputs against "
    "the sources and spot-check: a passing key proves agreement, not correctness. "
    "Quote word for word from the passage at its location. "
    "Reply with only the answers JSON object."
)
REPAIR_PROMPT = (
    "You are the course reviewer whose answers at {answer} for the packet at {packet} were "
    "refused: {problems} {tools}Reply with only a partial answers JSON object containing the "
    "refused entries. To replace a finding, include `_index` with its zero-based index from the "
    "problem; omit it to append a new finding. Never substitute a blanket pass: use "
    "uncertain only with a missing field naming the specific artifact or source page that "
    "cannot be opened and why. 'Not independently verified' or 'did not inspect every' is "
    "not unavailable evidence: a sampled check whose likeliest failures pass is a pass. "
    "Answer only the listed missing or invalid entries; preserve all other answers. "
    f"{VISUAL_GUIDANCE}"
)
PLAN_PROMPT = (
    "You are a fresh plan checker. You did not write these plans. Read the plan packet at "
    "{packet}, the digests in .tum-mcp/digests/ and, where a digest does not settle it, the "
    "source pages they cite. Answer the packet's `ask` for every plan. On the first check, "
    "find every blocker in one pass. On later checks, verify every earlier reason first; "
    "raise a new blocker only for a change or a break caused by it. An instance that only "
    "restates its concept is no case at all. Give other improvements as `advice`. "
    "Reply with only the answers JSON object."
)


def answers_from(output: str) -> dict:
    start, end = output.find("{"), output.rfind("}")
    if start < 0 or end <= start:
        raise CampusError(Code.INVALID_RESPONSE, "The checker replied without answers JSON.")
    try:
        value = json.loads(output[start : end + 1])
    except json.JSONDecodeError:
        raise CampusError(Code.INVALID_RESPONSE, "The checker's answers are not JSON.") from None
    if not isinstance(value, dict):
        raise CampusError(Code.INVALID_RESPONSE, "The checker's answers are not an object.")
    return value


def run(
    project: Path,
    packet: str | None,
    host: str,
    command: str | None = None,
    *,
    plans: bool = False,
    batch: str | None = None,
) -> dict[str, JsonValue]:
    root = project.expanduser().resolve()
    if plans:
        from tum_mcp.course.review.items import digest

        waiting = plan_packet(root, batch=batch)
        if not waiting["plans"]:
            return {"recorded": [], "next": "No plan waits for the gate."}
        name = private_name(Path("."), f"review/packets/plans-{digest(waiting)}.json")
        path = confined(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(waiting, indent=2), encoding="utf-8")
        answers = _ask(root, PLAN_PROMPT.format(packet=name), host, command)
        expected = {entry["item"]: entry["fingerprint"] for entry in waiting["plans"]}
        returned = answers.get("items")
        if (
            not isinstance(returned, list)
            or len(returned) != len(expected)
            or not all(
                isinstance(row, dict)
                and isinstance(row.get("item"), str)
                and isinstance(row.get("fingerprint"), str)
                for row in returned
            )
            or {row["item"]: row["fingerprint"] for row in returned} != expected
        ):
            raise CampusError(
                Code.INVALID_RESPONSE,
                "The checker must return exactly one verdict for every submitted plan fingerprint. "
                "The plan check remains pending.",
            )
        selected = waiting.get("batch")
        return record_gate(
            root, returned, "fresh", batch=selected if isinstance(selected, str) else None
        )
    name = private_name(Path("."), f"review/packets/{packet}.json")
    if not confined(root, name).is_file():
        raise CampusError(Code.ACTION_REQUIRED, f"No packet {packet}; run tum-mcp review next.")
    try:
        with FileLock(str(confined(root, name).with_suffix(".lock")), timeout=0):
            return _run_packet(root, name, packet, host, command)
    except Timeout:
        raise CampusError(
            Code.ACTION_REQUIRED,
            f"Packet {packet} is already being checked. Wait for its existing run; "
            "use review status rather than starting another checker.",
        ) from None


def _run_packet(root: Path, name: str, packet: str, host: str, command: str | None) -> dict:
    tools = "" if command else TOOLS[host]
    answers = _ask(root, PROMPT.format(packet=name, tools=tools), host, command)
    answers["packet"] = packet
    saved = private_name(Path("."), f"review/packets/{packet}.answer.json")
    path = confined(root, saved)
    for attempt in range(3):
        path.write_text(json.dumps(answers, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            return _record(root, answers, partial=attempt == 2)
        except loop.AnswerError as error:
            if attempt == 2:
                raise
            repaired = _ask(
                root,
                REPAIR_PROMPT.format(
                    packet=name, answer=saved, problems=json.dumps(error.problems), tools=tools
                ),
                host,
                command,
            )
            answers = merge_answers(answers, repaired)
    raise AssertionError("unreachable")


def merge_answers(original: dict, repair: dict) -> dict:
    merged = json.loads(json.dumps(original))
    items = {item["item"]: item for item in merged.get("items", [])}
    for correction in repair.get("items", []):
        key = correction["item"]
        if key not in items:
            merged.setdefault("items", []).append(correction)
            items[key] = correction
            continue
        item = items[key]
        item.setdefault("checks", {}).update(correction.get("checks", {}))
        for field, identity in (("verify", "finding"), ("flags", "key"), ("visuals", "visual")):
            entries = item.setdefault(field, [])
            for changed in correction.get(field, []):
                existing = next(
                    (i for i, entry in enumerate(entries) if entry[identity] == changed[identity]),
                    None,
                )
                if existing is None:
                    entries.append(changed)
                else:
                    entries[existing] = changed
        findings = item.setdefault("findings", [])
        for changed in correction.get("findings", []):
            changed = dict(changed)
            index = changed.pop("_index", None)
            if index is None:
                findings.append(changed)
            elif isinstance(index, int) and 0 <= index < len(findings):
                findings[index] = changed
            else:
                raise CampusError(Code.INVALID_RESPONSE, "The repaired finding index is invalid.")
    return merged


def _record(root: Path, answers: dict, *, partial: bool = False) -> dict[str, JsonValue]:
    """Record, retrying when another checker of the round wrote the records first."""
    for attempt in range(3):
        try:
            return loop.record(root, answers, "fresh", partial=partial)
        except CampusError as error:
            if error.code != Code.WORKSPACE_CONFLICT or attempt == 2:
                raise
    raise AssertionError("unreachable")


def _ask(root: Path, prompt: str, host: str, command: str | None) -> dict:
    # The read-only launch first; if it fails, 0.29.1's launch, so a setup the read-only flags
    # cannot serve (a provider set in skipped config, an option a CLI rejects) still runs
    # as it did. A caller's own command runs as given.
    templates = [shlex.split(command)] if command else [_launch(host), HOSTS[host]]
    failed = 0
    for template in dict.fromkeys(map(tuple, templates)):
        argv = [part.replace("{prompt}", prompt) for part in template]
        try:
            # No stdin for the built-in hosts: codex exec appends a piped stdin to the prompt
            # and waits for it to close. A caller's command keeps the runner's stdin, as in
            # 0.29.1.
            done = subprocess.run(  # noqa: S603 - a fixed host CLI or the caller's template
                argv,
                cwd=root,
                stdin=None if command else subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=1800,
                check=False,
            )
        except FileNotFoundError:
            raise CampusError(
                Code.ACTION_REQUIRED, f"{argv[0]} is not installed; use a subagent or another host."
            ) from None
        except subprocess.TimeoutExpired:
            raise CampusError(Code.ACTION_REQUIRED, "The checker ran out of time.") from None
        if done.returncode == 0:
            return answers_from(done.stdout)
        failed = done.returncode
    raise CampusError(Code.ACTION_REQUIRED, f"The checker failed with code {failed}.")
