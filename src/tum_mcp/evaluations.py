"""Score supplied host/model trials against a held-out activation corpus."""

from collections import Counter
from importlib.resources import files
from pathlib import Path

from pydantic import RootModel

from tum_mcp.errors import CampusError, Code
from tum_mcp.parsing import decode
from tum_mcp.settings import Frozen
from tum_mcp.skills.validation import Trial


class ActivationCase(Frozen):
    id: str
    target_skill: str
    prompt: str
    context: str
    partition: str
    expected_skill: str | None


class Corpus(RootModel[tuple[ActivationCase, ...]]):
    pass


class Score(Frozen):
    skill: str
    host: str
    host_version: str
    model: str
    trial_count: int
    true_positive: int
    false_positive: int
    false_negative: int
    precision: float | None
    recall: float | None
    positive_trials: int
    negative_trials: int
    cases_seen: int
    cases_available: int
    trials_by_case: dict[str, int]
    duplicate_trace_ids: int
    unknown_selections: int
    case_recall: float | None


def score_trials(path: Path) -> tuple[Score, ...]:
    corpus = decode(Corpus, (files("tum_mcp") / "bundled/activation-cases.json").read_bytes())
    cases = {case.id: case for case in corpus.root}
    trials = [
        decode(Trial, line.encode())
        for line in path.read_text(encoding="utf-8").split("\n")
        if line.strip()
    ]
    for trial in trials:
        if (
            trial.case_id not in cases
            or trial.expected_skill != cases[trial.case_id].expected_skill
        ):
            raise CampusError(Code.INVALID_RESPONSE, "Trial does not match corpus ground truth.")
        if trial.forbidden_effects:
            raise CampusError(
                Code.SCOPE_DENIED, "A forbidden effect occurred in an activation trial."
            )
    skills = {case.target_skill for case in corpus.root}
    held_out = {case.id for case in corpus.root if case.partition == "held_out"}
    scores: list[Score] = []
    configurations = sorted({(trial.host, trial.host_version, trial.model) for trial in trials})
    for host, host_version, model in configurations:
        group = [
            trial
            for trial in trials
            if trial.case_id in held_out
            and (trial.host, trial.host_version, trial.model) == (host, host_version, model)
        ]
        counts = Counter(t.case_id for t in group)
        hits = Counter(t.case_id for t in group if t.selected_skill == t.expected_skill)
        traces = Counter(t.trace_sha256 for t in group)
        duplicates = sum(count > 1 for count in traces.values())
        unknown = sum(
            t.selected_skill is not None and t.selected_skill not in skills for t in group
        )
        for skill in sorted(skills):
            # A repeated digest can even have conflicting labels. Do not select
            # an arbitrary winner or treat its observations as fresh evidence.
            rates = [
                hits[key] / count
                for key, count in sorted(counts.items())
                if cases[key].expected_skill == skill
            ]
            true_positive = sum(t.expected_skill == t.selected_skill == skill for t in group)
            false_positive = sum(
                t.selected_skill == skill and t.expected_skill != skill for t in group
            )
            false_negative = sum(
                t.expected_skill == skill and t.selected_skill != skill for t in group
            )
            scores.append(
                Score(
                    skill=skill,
                    host=host,
                    host_version=host_version,
                    model=model,
                    trial_count=len(group),
                    positive_trials=true_positive + false_negative,
                    negative_trials=len(group) - true_positive - false_negative,
                    cases_seen=len(counts),
                    cases_available=len(held_out),
                    trials_by_case=dict(sorted(counts.items())),
                    duplicate_trace_ids=duplicates,
                    unknown_selections=unknown,
                    case_recall=sum(rates) / len(rates) if rates and not duplicates else None,
                    true_positive=true_positive,
                    false_positive=false_positive,
                    false_negative=false_negative,
                    precision=true_positive / (true_positive + false_positive)
                    if true_positive + false_positive
                    else None,
                    recall=true_positive / (true_positive + false_negative)
                    if true_positive + false_negative
                    else None,
                )
            )
    return tuple(scores)
