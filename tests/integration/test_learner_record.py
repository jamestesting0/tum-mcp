import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from documents import content_file
from relations_fixture import fidelity_project
from typer.testing import CliRunner

from tum_mcp.cli import app
from tum_mcp.course.learner import record
from tum_mcp.errors import CampusError

BLOCK = "study/unit/observer/block/observer-definition"
PRACTICE = "exercises/set/sheet-1/exercise/observer-practice"
NOTE = "Registers observers after the first notification"


@pytest.fixture
def course(tmp_path: Path, lecture_extension: Path) -> Path:
    root = fidelity_project(tmp_path)
    return root


def on(course: Path) -> Path:
    record.set_consent(course, "on", "setup")
    return course


def days(n: int) -> date:
    return date.today() - timedelta(days=n)


def test_a_course_without_a_setup_answer_records_nothing(course: Path):
    assert record.brief(course) == {"learner": "off"}
    with pytest.raises(CampusError):
        record.record(course, "attempt", item="observer-practice", outcome="wrong")
    assert not (course / ".tum-mcp/learner/events.jsonl").exists()


def test_writes_need_no_confirmation_when_on_and_resolve_unique_suffixes(course: Path):
    result = record.record(on(course), "attempt", item="observer-practice", outcome="hint")
    assert result["recorded"]
    assert record.events(course)[0].item == PRACTICE
    with pytest.raises(CampusError, match="No single course item"):
        record.record(course, "attempt", item="no-such-item", outcome="hint")
    with pytest.raises(CampusError, match="future"):
        record.record(course, "attempt", item=PRACTICE, outcome="hint", on=days(-1))


def test_the_same_event_on_the_same_day_is_recorded_once(course: Path):
    first = record.record(on(course), "attempt", item=PRACTICE, outcome="wrong")
    again = record.record(course, "attempt", item=PRACTICE, outcome="wrong")
    assert again == {"id": first["id"], "recorded": False}
    assert len(record.events(course)) == 1


def test_brief_lists_open_mistakes_with_prerequisite_review_and_drops_resolved(course: Path):
    on(course)
    kept = record.record(course, "mistake", item=PRACTICE, note=NOTE, source="exam-ws23")
    gone = record.record(course, "mistake", item="exam/concept/observer", note="Old confusion")
    record.record(course, "resolved", ref=gone["id"])
    result = record.brief(course)
    assert [row["id"] for row in result["open_mistakes"]] == [kept["id"]]
    assert result["open_mistakes"][0]["review"][0]["item"] == BLOCK
    with pytest.raises(CampusError, match="Unknown course source"):
        record.record(course, "mistake", item=PRACTICE, note="x", source="nowhere")


def test_items_come_back_after_a_miss_and_later_successes_push_them_out(course: Path):
    on(course)
    record.record(course, "attempt", item=PRACTICE, outcome="wrong", on=days(5))
    record.record(course, "attempt", item=PRACTICE, outcome="solved", on=days(4))
    assert [row["due"] for row in record.brief(course)["due"]] == [days(1).isoformat()]
    record.record(course, "attempt", item=PRACTICE, outcome="solved", on=days(1))
    assert record.brief(course)["due"] == []
    assert record.due(record.events(course), days(-6)) == {PRACTICE: (days(-6), "solved")}


def test_a_numeric_practice_question_is_an_item_its_attempts_are_recorded_on(course: Path):
    # F4: a practice question that asks for a computed value must be a course item like a
    # choice question, so a wrong attempt on it comes back for review.
    path = content_file(course, "study")
    study = json.loads(path.read_bytes())
    question = study["units"][0]["questions"][0]
    del question["options"], question["correct"]
    question["answer"] = {"kind": "numeric", "answer": 3, "feedback": "Count every observer."}
    path.write_text(json.dumps(study), encoding="utf-8")
    item = "study/unit/observer/question/q1"
    record.record(on(course), "attempt", item=item, outcome="wrong", on=days(1))
    assert [(row.item, row.outcome) for row in record.events(course)] == [(item, "wrong")]
    assert [row["item"] for row in record.brief(course)["due"]] == [item]


def test_items_solved_at_the_first_try_are_never_scheduled(course: Path):
    record.record(on(course), "attempt", item=PRACTICE, outcome="solved", on=days(30))
    assert record.brief(course)["due"] == []


def test_brief_stays_within_its_byte_cap_by_cutting_the_least_useful_sections(course: Path):
    on(course)
    for index in range(12):
        record.record(course, "mistake", item=PRACTICE, note=f"{NOTE} {index}" * 3, on=days(index))
        record.record(course, "attempt", item=PRACTICE, outcome="wrong", on=days(index))
    result = record.brief(course)
    assert len(json.dumps(result, ensure_ascii=False)) <= record.BRIEF_BYTES
    assert result["open_mistakes"] and result["last_14_days"] is None


def test_forget_removes_by_id_item_set_or_everything_and_closes_dangling_resolutions(course: Path):
    on(course)
    mistake = record.record(course, "mistake", item=PRACTICE, note=NOTE)
    record.record(course, "resolved", ref=mistake["id"])
    record.record(course, "attempt", item="exam/concept/observer", outcome="hint")
    assert record.forget(course, event=mistake["id"]) == {"forgotten": 2, "kept": 1}
    record.record(course, "attempt", item=PRACTICE, outcome="hint")
    assert record.forget(course, item="sheet-1")["forgotten"] == 1
    assert record.forget(course, everything=True) == {"forgotten": 1, "kept": 0}


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_record_files_are_private_to_the_owner(course: Path):
    record.record(on(course), "attempt", item=PRACTICE, outcome="hint")
    for name in ("consent.json", "events.jsonl"):
        assert os.stat(course / ".tum-mcp/learner" / name).st_mode & 0o077 == 0


def test_cli_records_and_shows_what_the_student_asks_about(course: Path):
    runner = CliRunner()
    base = ["study", "learner"]
    assert runner.invoke(app, [*base, "enable", str(course)]).exit_code == 0
    step = [*base, "note", str(course), "--item", PRACTICE, "--outcome", "hint"]
    assert json.loads(runner.invoke(app, step).output)["recorded"]
    shown = json.loads(runner.invoke(app, [*base, "show", str(course)]).output)
    assert shown["learner"] == "on" and shown["events"][0]["item"] == PRACTICE
    assert runner.invoke(app, [*base, "forget", str(course)]).exit_code != 0


def init_command(root: Path) -> list[str]:
    example = Path(__file__).parents[1] / "fixtures/course_app"
    command = ["study", "init", str(root), "--course", "Algorithms & Graphs"]
    return [*command, "--snapshot", str(example / "snapshot.json")]


def test_study_init_without_an_answer_binds_with_the_record_off_until_the_student_asks(
    tmp_path: Path,
):
    # F8: init used to demand a setup answer, and an agent answered "on" by inference.
    root = tmp_path / "new"
    result = CliRunner().invoke(app, init_command(root))
    assert result.exit_code == 0, result.output
    assert record.decided(root) and record.consent(root) == "off"
    inspected = json.loads(CliRunner().invoke(app, ["study", "inspect", str(root)]).output)
    assert inspected["learner"] == "off" and "course_memory" not in inspected
    assert CliRunner().invoke(app, ["study", "learner", "enable", str(root)]).exit_code == 0
    assert record.consent(root) == "on"


def test_a_decided_record_survives_later_init_and_sync_without_an_answer(tmp_path: Path):
    root = tmp_path / "new"
    command = init_command(root)
    assert CliRunner().invoke(app, [*command, "--learner", "on"]).exit_code == 0
    assert CliRunner().invoke(app, command).exit_code == 0
    assert CliRunner().invoke(app, ["study", "sync", str(root), *command[-2:]]).exit_code == 0
    assert record.consent(root) == "on"
    assert CliRunner().invoke(app, [*command, "--learner", "off"]).exit_code == 0
    assert record.consent(root) == "off"


def test_the_setup_default_never_replaces_a_choice_made_meanwhile(
    course: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Gate review: setup checked for a choice, then wrote "off"; a `learner enable` between the
    # two was overwritten. The default is linked into place, which fails once a choice exists.
    real_link = os.link

    def enable_first(source: str, target: str) -> None:
        record.set_consent(course, "on", "command")
        real_link(source, target)

    monkeypatch.setattr(os, "link", enable_first)
    record.default_consent(course)
    assert record.consent(course) == "on"
    monkeypatch.setattr(os, "link", real_link)
    record.default_consent(course)
    assert record.consent(course) == "on"


def test_the_setup_default_leaves_a_recorded_choice_untouched(
    course: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Gate review: setup wrote a temporary file even beside an existing choice, so a read-only
    # learner folder failed setup that 0.29.1 completed.
    record.set_consent(course, "on", "setup")
    monkeypatch.setattr(record.tempfile, "mkstemp", lambda **_: pytest.fail("wrote a file"))
    record.default_consent(course)
    assert record.consent(course) == "on"


def test_the_setup_default_is_written_where_files_cannot_be_linked(
    course: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Gate review: on an ExFAT volume os.link is not supported and setup failed after writing
    # the course inventory; the default is then created only if no choice exists.
    def unsupported(_source: str, _target: str) -> None:
        raise OSError(45, "Operation not supported")

    monkeypatch.setattr(os, "link", unsupported)
    record.default_consent(course)
    assert record.consent(course) == "off" and record.decided(course)


def test_a_failed_default_write_leaves_no_partial_choice(
    course: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Gate review: where files cannot be linked, a write that failed midway left a truncated
    # consent.json that broke `study inspect` and was kept by every later setup.
    def unsupported(_source: str, _target: str) -> None:
        raise OSError(45, "Operation not supported")

    real_fsync = os.fsync
    calls = []

    def fsync(descriptor: int) -> None:
        calls.append(descriptor)
        if len(calls) == 2:  # the consent file itself, after the temporary copy
            raise OSError(27, "File too large")
        real_fsync(descriptor)

    monkeypatch.setattr(os, "link", unsupported)
    monkeypatch.setattr(os, "fsync", fsync)
    with pytest.raises(OSError, match="too large"):
        record.default_consent(course)
    assert not record.decided(course)
