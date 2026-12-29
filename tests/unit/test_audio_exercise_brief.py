"""Unit tests for Exercise audio brief projection, part-grouped outlines, walkthrough plans,
and walkthrough pacing density warnings."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tum_mcp.course.content.store import document_writes
from tum_mcp.course.media import audio_brief, outline
from tum_mcp.course.project.store import apply
from tum_mcp.course.project.sync import read_snapshot, sync
from tum_mcp.errors import CampusError

EXAMPLE = Path(__file__).resolve().parents[2] / "src/tum_mcp/bundled/course_app/example"


def _make_exercise_project(root: Path, exercise_doc: dict) -> None:
    snapshot = EXAMPLE / "snapshot.json"
    sync(root, snapshot, course_input=read_snapshot(snapshot).course.title)
    apply(root, tuple(document_writes(root, "exercises", exercise_doc)))


def _rich_exercise_doc() -> dict:
    src = [{"key": "sheet-1", "sha256": "a" * 64}]
    return {
        "schema_version": 1,
        "course_key": "test-course",
        "sets": [
            {
                "key": "s1",
                "title": "Sheet 1",
                "exercises": [
                    {
                        "key": "ex-full",
                        "label": "Exercise 1.1",
                        "title": "Full check & block exercise",
                        "sources": src,
                        "objectives": ["Solve multi-part problem with formulas, code, and trace."],
                        "prerequisites": [
                            {
                                "unit": "intro",
                                "block": "b1",
                                "explanation": "Basic graph traversal.",
                            }
                        ],
                        "parts": ["(a)", "(b)", "(c)"],
                        "part_blocks": {"(a)": "pa", "(b)": "pb", "(c)": "pc"},
                        "statement": [
                            {
                                "kind": "text",
                                "key": "setup",
                                "sources": ["sheet-1"],
                                "paragraphs": ["Shared problem setup."],
                            },
                            {
                                "kind": "files",
                                "key": "proj",
                                "sources": ["sheet-1"],
                                "description": "Starter project",
                                "files": [
                                    {
                                        "path": "main.c",
                                        "language": "c",
                                        "editable": True,
                                        "code": "int read_val(void) {\n  // TODO\n  return 0;\n}\n",
                                        "solution": (
                                            "int read_val(void) {\n  return adc_read() * 2;\n}\n"
                                        ),
                                    },
                                    {
                                        "path": "boilerplate.h",
                                        "language": "c",
                                        "editable": False,
                                        "code": "#pragma once\nint unused(void);\n",
                                    },
                                ],
                            },
                            {
                                "kind": "text",
                                "key": "pa",
                                "title": "(a)",
                                "sources": ["sheet-1"],
                                "paragraphs": ["Sketch and choose."],
                            },
                            {
                                "kind": "formula",
                                "sources": ["sheet-1"],
                                "latex": r"y = 2x + 1",
                                "plain": "Linear scaling rule.",
                                "symbols": [{"symbol": "x", "meaning": "input"}],
                            },
                            {
                                "kind": "text",
                                "key": "pb",
                                "title": "(b)",
                                "sources": ["sheet-1"],
                                "paragraphs": ["Trace and plot."],
                            },
                            {
                                "kind": "text",
                                "key": "pc",
                                "title": "(c)",
                                "sources": ["sheet-1"],
                                "paragraphs": ["Implement read_val."],
                            },
                        ],
                        "steps": [
                            {
                                "key": "st-choice",
                                "part": "(a)",
                                "purpose": "Choose the right rule.",
                                "prompt": "Which property holds?",
                                "hints": ["Check linearity first."],
                                "check": {
                                    "kind": "choice",
                                    "correct": "a",
                                    "options": [
                                        {"key": "a", "text": "Linear", "feedback": "Correct."},
                                        {"key": "b", "text": "Quadratic", "feedback": "Too fast."},
                                        {"key": "c", "text": "Constant", "feedback": "Slope is 2."},
                                        {"key": "d", "text": "Periodic", "feedback": "Monotonic."},
                                    ],
                                },
                                "explanation": "Because the slope is constant.",
                            },
                            {
                                "key": "st-svg",
                                "part": "(a)",
                                "purpose": "Draw diagram.",
                                "prompt": "Sketch the block diagram.",
                                "check": {
                                    "kind": "self_check",
                                    "format": "text",
                                    "rubric": ["Shows input and output."],
                                    "model_answer": [
                                        {
                                            "kind": "figure",
                                            "sources": ["sheet-1"],
                                            "alt": "Input feeds multiplier then output.",
                                            "caption": "Signal path.",
                                            "svg": (
                                                '<svg viewBox="0 0 240 120" '
                                                'xmlns="http://www.w3.org/2000/svg">'
                                                '<rect width="50" height="50"/></svg>'
                                            ),
                                        }
                                    ],
                                },
                                "explanation": [
                                    {
                                        "kind": "derivation",
                                        "sources": ["sheet-1"],
                                        "groups": [
                                            {
                                                "lines": [
                                                    {"latex": "y = 2x + 1", "reason": "Given"},
                                                ]
                                            }
                                        ],
                                    }
                                ],
                            },
                            {
                                "key": "st-graph",
                                "part": "(b)",
                                "purpose": "Pick path and trace.",
                                "prompt": "Pick shortest path from A to B.",
                                "check": {
                                    "kind": "graph",
                                    "mode": "path",
                                    "answers": [["a", "b"]],
                                    "feedback": "Direct edge wins.",
                                    "graph": {
                                        "kind": "diagram",
                                        "description": "Two-node directed graph",
                                        "sources": ["sheet-1"],
                                        "nodes": [
                                            {"key": "a", "label": "A", "row": 0, "col": 0},
                                            {"key": "b", "label": "B", "row": 0, "col": 1},
                                        ],
                                        "edges": [
                                            {
                                                "start": "a",
                                                "end": "b",
                                                "directed": True,
                                                "label": "1",
                                            }
                                        ],
                                        "frames": [{"caption": "Start at A"}],
                                    },
                                },
                                "explanation": [
                                    {
                                        "kind": "walkthrough",
                                        "sources": ["sheet-1"],
                                        "title": "Two-step search trace",
                                        "steps": [
                                            {
                                                "action": "Start at A",
                                                "why": "Initial state",
                                                "state": [{"label": "cur", "value": "A"}],
                                            },
                                            {
                                                "action": "Move to B",
                                                "why": "Reach goal via edge 1",
                                                "state": [{"label": "cur", "value": "B"}],
                                            },
                                        ],
                                    }
                                ],
                            },
                            {
                                "key": "st-plot",
                                "part": "(b)",
                                "purpose": "Place points.",
                                "prompt": "Plot y at x = 0 and x = 1.",
                                "check": {
                                    "kind": "plot",
                                    "x_values": [0.0, 1.0],
                                    "answer": [1.0, 3.0],
                                    "tolerance": 0.1,
                                    "feedback": "Check y(0)=1.",
                                    "plot": {
                                        "kind": "plot",
                                        "description": "Linear function y = 2x + 1",
                                        "sources": ["sheet-1"],
                                        "x_label": "x",
                                        "y_label": "y",
                                        "x_min": 0.0,
                                        "x_max": 2.0,
                                        "y_min": 0.0,
                                        "y_max": 5.0,
                                        "series": [
                                            {
                                                "key": "s",
                                                "label": "y(x)",
                                                "points": [
                                                    {"x": 0.0, "y": 1.0},
                                                    {"x": 1.0, "y": 3.0},
                                                ],
                                            }
                                        ],
                                    },
                                },
                                "explanation": "Substitute x=0 and x=1.",
                            },
                            {
                                "key": "st-code",
                                "part": "(c)",
                                "purpose": "Implement helper.",
                                "prompt": "Return doubled ADC reading.",
                                "code": [{"path": "main.c", "lines": "1-4"}],
                                "check": {
                                    "kind": "self_check",
                                    "format": "code",
                                    "language": "c",
                                    "file": "main.c",
                                    "rubric": ["Doubles adc_read()."],
                                    "solution_code": [{"path": "main.c", "lines": "1-3"}],
                                },
                                "explanation": "Multiply the raw reading by two.",
                            },
                        ],
                        "solution": {
                            "origin": "authored",
                            "answers": [
                                {
                                    "label": "(a)",
                                    "blocks": [
                                        {
                                            "kind": "text",
                                            "sources": ["sheet-1"],
                                            "paragraphs": ["Linear, with signal diagram."],
                                        }
                                    ],
                                },
                                {
                                    "label": "(b)",
                                    "blocks": [
                                        {
                                            "kind": "text",
                                            "sources": ["sheet-1"],
                                            "paragraphs": [
                                                "Path A to B; points (0, 1) and (1, 3)."
                                            ],
                                        }
                                    ],
                                },
                                {
                                    "label": "(c)",
                                    "code": [{"path": "main.c", "lines": "1-3"}],
                                },
                            ],
                        },
                    },
                    {
                        "key": "ex-single",
                        "label": "Exercise 1.2",
                        "title": "Single part numeric exercise",
                        "sources": src,
                        "objectives": ["Compute one value."],
                        "statement": [
                            {
                                "kind": "text",
                                "sources": ["sheet-1"],
                                "paragraphs": ["Compute 6 times 7."],
                            }
                        ],
                        "steps": [
                            {
                                "key": "mul",
                                "purpose": "Multiply.",
                                "prompt": "Multiply 6 and 7.",
                                "check": {
                                    "kind": "numeric",
                                    "answer": 42,
                                    "feedback": "Six sevens are forty-two.",
                                },
                                "explanation": "Direct multiplication.",
                            }
                        ],
                        "solution": {
                            "origin": "authored",
                            "answers": [
                                {
                                    "blocks": [
                                        {
                                            "kind": "text",
                                            "sources": ["sheet-1"],
                                            "paragraphs": ["42"],
                                        }
                                    ]
                                }
                            ],
                        },
                    },
                ],
            }
        ],
    }


def test_exercise_brief_strips_svg_compacts_files_builds_eq_prep_and_validates_walkthrough(
    tmp_path: Path,
) -> None:
    root = tmp_path / "course"
    _make_exercise_project(root, _rich_exercise_doc())

    b = audio_brief.brief(root, sources=["exercise:s1/ex-full"], mode="walkthrough")
    raw = json.dumps(b)
    assert "<svg" not in raw
    assert b["mode"] == "walkthrough"
    assert len(b["equation_prep"]) == 2  # formula in statement + derivation in step explanation

    ex = b["sources"][0]
    assert ex["label"] == "Exercise 1.1"
    assert ex["parts"] == ["(a)", "(b)", "(c)"]
    assert ex["objectives"] == ["Solve multi-part problem with formulas, code, and trace."]
    assert ex["prerequisites"][0]["unit"] == "intro"

    # FilesBlock omits unreferenced boilerplate.h and preserves changed hunks for main.c
    files_blk = next(sb for sb in ex["statement"] if sb["kind"] == "files")
    assert [f["path"] for f in files_blk["files"]] == ["main.c"]
    assert files_blk["omitted_unreferenced_files"] == ["boilerplate.h"]
    assert files_blk["files"][0]["changed_hunks"]

    # Step checks & inline code slices are projected cleanly
    by_ref = {st["ref"]: st for st in ex["steps"]}
    assert by_ref["st-choice"]["hints"] == ["Check linearity first."]
    assert by_ref["st-choice"]["check"]["kind"] == "choice"
    assert (
        by_ref["st-svg"]["check"]["model_answer"][0]["alt"] == "Input feeds multiplier then output."
    )
    assert by_ref["st-graph"]["check"]["kind"] == "graph"
    assert by_ref["st-graph"]["explanation"][0]["id"] == "step:st-graph/explanation[0]"
    assert by_ref["st-graph"]["explanation"][0]["cover_with"] == "step:st-graph"
    assert "walkthrough_skeleton" in by_ref["st-graph"]["explanation"][0]
    assert by_ref["st-plot"]["check"]["kind"] == "plot"
    assert by_ref["st-code"]["code"][0]["starter_lines"]
    assert by_ref["st-code"]["check"]["solution_code"][0]["solved_lines"]
    assert ex["answers"][2]["code"][0]["solved_lines"]

    # Compact draft accepts Exercise step walkthrough_plan and enforces step completeness
    draft_path = tmp_path / "draft.json"
    draft_obj = {
        "stem": "01_ex-full",
        "mode": "walkthrough",
        "title": "Exercise 1.1 Walkthrough",
        "sources": ["exercise:s1/ex-full"],
        "source_hashes": b["source_hashes"],
        "chapters": [
            {
                "key": "setup-a",
                "title": "Setup and Part (a)",
                "covers": ["s0", "s1", "s2", "s3", "step:st-choice", "step:st-svg", "a0"],
                "sentences": [
                    "Exercise one point one asks for a linear signal diagram and rule.",
                    "Because the slope is constant at two, the relation is linear.",
                ],
            },
            {
                "key": "part-b",
                "title": "Part (b) Trace and Plot",
                "covers": ["s4", "step:st-graph", "step:st-plot", "a1"],
                "walkthrough_plan": [
                    {
                        "block": "step:st-graph/explanation[0]",
                        "ranges": [
                            {"steps": [1, 2], "treatment": "explicit", "note": "Walked both steps."}
                        ],
                    }
                ],
                "sentences": [
                    "In part b, start at vertex A and cross edge one directly to vertex B.",
                    {
                        "say": "At x equals zero y is one, and at x equals one y is three.",
                        "pause": ["equation", 1.2],
                    },
                ],
            },
            {
                "key": "part-c",
                "title": "Part (c) Implementation",
                "covers": ["s5", "step:st-code", "a2"],
                "sentences": [
                    "In part c, read the raw converter sample and multiply it by two.",
                    "Returning twice the converter reading completes the helper cleanly.",
                ],
            },
        ],
    }
    draft_path.write_text(json.dumps(draft_obj), encoding="utf-8")
    compiled = audio_brief.compile_draft(root, draft_path)
    assert compiled["walkthrough_plans"] == 1
    assert compiled["errors"] == []
    updated = audio_brief.brief(root, stem="01_ex-full", sources=["exercise:s1/ex-full"])
    assert updated["mode"] == "walkthrough"
    assert updated["sources"] == b["sources"]
    draft_obj.pop("mode")
    draft_path.write_text(json.dumps(draft_obj), encoding="utf-8")
    assert audio_brief.compile_draft(root, draft_path)["mode"] == "walkthrough"

    # Missing step in Exercise walkthrough_plan is rejected
    bad_draft = json.loads(json.dumps(draft_obj))
    bad_draft["chapters"][1]["walkthrough_plan"][0]["ranges"][0]["steps"] = [1, 1]
    bad_path = tmp_path / "bad.json"
    bad_path.write_text(json.dumps(bad_draft), encoding="utf-8")
    with pytest.raises(CampusError, match="omits steps: 2"):
        audio_brief.compile_draft(root, bad_path)


def test_exercise_outline_groups_by_parts_and_handles_single_part(tmp_path: Path) -> None:
    root = tmp_path / "course"
    _make_exercise_project(root, _rich_exercise_doc())

    multi = outline.audio(root, "01_multi", ["exercise:s1/ex-full"], mode="walkthrough")
    assert multi["chapters"] == 4  # Setup + (a) + (b) + (c)
    multi_script = json.loads((root / "audio/categories/01_multi.json").read_text(encoding="utf-8"))
    titles = [ch["title"] for ch in multi_script["chapters"]]
    assert titles[0].endswith("Setup")
    assert "(a)" in titles[1] and "(b)" in titles[2] and "(c)" in titles[3]

    single = outline.audio(root, "02_single", ["exercise:s1/ex-single"], mode="walkthrough")
    assert single["chapters"] == 1


def test_walkthrough_density_warning_fires_on_unpaused_dense_calculation(tmp_path: Path) -> None:
    root = tmp_path / "course"
    _make_exercise_project(root, _rich_exercise_doc())
    b = audio_brief.brief(root, sources=["exercise:s1/ex-single"], mode="walkthrough")
    dense_sentences = [
        f"Step {i} multiplies value {i} by two and divides by three to get percent {i * 10}."
        for i in range(1, 8)
    ]
    draft_path = tmp_path / "dense.json"
    draft_path.write_text(
        json.dumps(
            {
                "stem": "03_dense",
                "mode": "walkthrough",
                "title": "Dense Walkthrough",
                "sources": ["exercise:s1/ex-single"],
                "source_hashes": b["source_hashes"],
                "chapters": [
                    {
                        "key": "main",
                        "title": "Dense Calculation",
                        "covers": ["s0", "step:mul", "a0"],
                        "sentences": dense_sentences,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    compiled = audio_brief.compile_draft(root, draft_path)
    assert any("pacing.dense_stretch" in w for w in compiled["warnings"])


def test_preview_distinguishes_ordinary_counts_from_dense_steps(tmp_path: Path) -> None:
    root = tmp_path / "course"
    _make_exercise_project(root, _rich_exercise_doc())
    sources = ["exercise:s1/ex-full"]
    brief = audio_brief.brief(root, sources=sources)
    chapter = {
        "key": "setup",
        "title": "Reading records",
        "covers": [s["id"] for s in brief["sources"][0]["statement"]],
    }
    draft = {
        "stem": "01_records",
        "sources": sources,
        "source_hashes": brief["source_hashes"],
        "chapters": [chapter],
    }
    path = tmp_path / "draft.json"

    def density(sentences: list[str]) -> bool:
        path.write_text(json.dumps({**draft, "chapters": [{**chapter, "sentences": sentences}]}))
        report = audio_brief.compile_draft(root, path)
        assert not report["errors"]
        return any(w.startswith("pacing.dense_stretch") for w in report["warnings"])

    assert not density(
        [
            "Choose one play.",
            "Look for two accounts.",
            "What can you point to in the letter?",
            "Which one describes the performance?",
            "Did the two actors agree?",
            "Write down one remaining question.",
        ]
    )
    assert density(["Compare one and two."] * 6)
    assert density(["Multiply the result by the current factor."] * 6)


def test_matrix_roles_are_not_dictated_entries() -> None:
    from tum_mcp.course.media.speech import spoken

    _, warnings = spoken(
        "gate",
        (
            "The top row makes the new top coefficient. The bottom row makes the other.",
            "The top row gives the first output and the bottom row gives the second.",
            "The top row is one, zero. The bottom row is zero, one.",
            "The top row gives the first output. The bottom row is zero, one.",
            "The top row gives the first output and the bottom row gives the second. "
            "Top row one zero, bottom row zero one.",
        ),
        opens=True,
    )
    assert [w.split(":")[0] for w in warnings if w.startswith("speech.matrix_dictation")] == [
        "speech.matrix_dictation gate/3",
        "speech.matrix_dictation gate/4",
        "speech.matrix_dictation gate/5",
    ]


def test_exercise_speech_checks_and_kokoro_kp4_pronunciation_patches() -> None:
    from tum_mcp.course.media import audio_tts, speech
    from tum_mcp.course.media.video_content import VoiceProfile

    errors, warnings = speech.spoken(
        "part-a",
        (
            "In CMakeLists.txt on line ten, link the driver.",
            "Open task two dot c to inspect the code.",
            "The matrix has top row cosine theta and bottom row minus sine theta.",
            "Alice rotates by theta x and Bob rotates by tau y.",
            "The slope is zero point zero zero one seven two one volts.",
        ),
        opens=True,
    )
    assert errors == []
    joined = "\n".join(warnings)
    assert "speech.screen_line_ref" in joined
    assert "speech.raw_filename" in joined
    assert "speech.matrix_dictation" in joined
    assert "speech.subscript_jargon" in joined
    assert "speech.four_decimal_noise" in joined

    prof = VoiceProfile(provider="kokoro", route="local_kokoro", voice="af_heart", language="en-us")
    for term in ("printf", "scanf", "modulo", "EPR", "ADC", "ALU", "preprocessing", "preprocessed"):
        assert audio_tts.chunk_tts_revision(f"Use {term} here.", prof) == (
            audio_tts.KOKORO_PRONUNCIATION_VERSION
        )
    assert (
        audio_tts._kokoro_lang(
            VoiceProfile(provider="kokoro", route="local_kokoro", voice="af_heart", language="en")
        )
        == "en-us"
    )
    assert (
        audio_tts._kokoro_lang(
            VoiceProfile(provider="kokoro", route="local_kokoro", voice="bm_george", language="en")
        )
        == "en-gb"
    )

    from tum_mcp.course.media import listening

    assert listening.tokens("Running AC-3 preprocessing") == [
        "running",
        "ac",
        "three",
        "preprocessing",
    ]
    assert listening.tokens("value -3") == ["value", "minus", "three"]


def test_preview_keeps_the_distinction_taught_only_in_a_lesson_table() -> None:
    from tum_mcp.course.content.study import TableBlock

    block = TableBlock(
        kind="table",
        sources=("lecture",),
        columns=("Property", "Question"),
        rows=(("Resolution", "How small is one tick?"), ("Accuracy", "How close to true time?")),
        caption="Two properties of a clock",
    )
    lesson = audio_brief._preview_block(3, block, exercise=False)
    assert lesson["rows"] == [list(row) for row in block.rows]


def test_preview_can_name_a_diagram_landmark_without_revealing_the_trace() -> None:
    from tum_mcp.course.content.study import DiagramBlock

    diagram = DiagramBlock.model_validate(
        {
            "kind": "diagram",
            "description": "A workshop",
            "sources": ["sheet"],
            "nodes": [{"key": "cam", "label": "Inspection", "shape": "box", "row": 0, "col": 0}],
            "edges": [],
            "frames": [{"caption": "Check the camera first."}],
        }
    )
    setup = audio_brief._preview_block(1, diagram, exercise=True)
    assert setup["node_labels"] == ["Inspection"]
    assert "Check the camera" not in json.dumps(setup)


def test_preview_preserves_lesson_reasoning_without_leaking_exercise_work() -> None:
    from tum_mcp.course.content.study import CodeBlock, ExampleBlock, WalkthroughBlock

    code = CodeBlock(
        kind="code",
        sources=("lecture",),
        language="Python",
        code="seen.add(item)",
        explanation="Remember a value so later copies do not count twice.",
    )
    trace = WalkthroughBlock.model_validate(
        {
            "kind": "walkthrough",
            "sources": ["lecture"],
            "steps": [
                {"action": "Count the first item.", "why": "It is new."},
                {"action": "Skip the next item.", "why": "It repeats the first."},
            ],
        }
    )
    example = ExampleBlock(
        kind="example",
        sources=("lecture",),
        given=("Two equal entries.",),
        steps=("Count each value once.",),
        result="Only one value contributes.",
    )
    for block, reason in [
        (code, code.explanation),
        (trace, trace.steps[-1].why),
        (example, example.result),
    ]:
        lesson = json.dumps(audio_brief._preview_block(0, block, exercise=False))
        exercise = json.dumps(audio_brief._preview_block(0, block, exercise=True))
        assert reason in lesson and reason not in exercise
        assert code.code not in lesson and code.code not in exercise


def test_preview_preserves_problem_inputs_and_skips_standalone_hints(tmp_path: Path) -> None:
    root = tmp_path / "course"
    doc = _rich_exercise_doc()
    statement = doc["sets"][0]["exercises"][0]["statement"]
    statement[1:1] = [
        {"kind": "text", "sources": ["sheet-1"], "paragraphs": ["Hint: substitute zero."]},
        {"kind": "text", "sources": ["sheet-1"], "title": "Hint", "paragraphs": ["Try zero."]},
        {"kind": "callout", "sources": ["sheet-1"], "tone": "note", "text": "Hinweis: null."},
        {
            "kind": "table",
            "sources": ["sheet-1"],
            "columns": ["Input", "Unit"],
            "rows": [["Supply", "Volts"], ["Current", "Amperes"]],
            "caption": "Given quantities",
        },
    ]
    _make_exercise_project(root, doc)
    sources = ["exercise:s1/ex-full"]
    brief = audio_brief.brief(root, sources=sources)
    blocks = brief["sources"][0]["statement"]
    assert [b["id"] for b in blocks[:2]] == ["s0", "s4"]
    assert blocks[1]["rows"] == statement[4]["rows"]
    full = audio_brief.brief(root, sources=sources, mode="walkthrough")
    assert "Try zero." in json.dumps(full) and "Hinweis: null." in json.dumps(full)
    outlined = outline.audio(root, "01_setup", sources)
    payload = json.loads((root / outlined["script"]).read_text())
    refs = [c["locator"]["ref"] for ch in payload["chapters"] for c in ch["covers"]]
    assert refs == [b["ref"] for b in blocks]
    # A draft that guesses the missing alias must not count the printed hint as teaching.
    draft = {
        "stem": "02_attempt",
        "sources": sources,
        "source_hashes": brief["source_hashes"],
        "chapters": [
            {
                "key": "prepare",
                "title": "Inputs",
                "covers": [b["id"] for b in blocks] + ["s1"],
                "sentences": ["Find the input and its unit in the table."],
            }
        ],
    }
    path = tmp_path / "attempt.json"
    path.write_text(json.dumps(draft))
    result = audio_brief.compile_draft(root, path)
    assert any("coverage.hidden_hint" in error for error in result["errors"])


def test_preview_repair_preserves_the_selected_pace_profile(tmp_path: Path) -> None:
    root = tmp_path / "course"
    _make_exercise_project(root, _rich_exercise_doc())
    sources = ["exercise:s1/ex-full"]
    brief = audio_brief.brief(root, sources=sources)
    voice = {"provider": "kokoro", "route": "local", "voice": "af_heart", "language": "en-us"}
    profiles = {"study": {**voice, "settings": {"speed": 0.91}}, "before": voice}
    (root / "audio").mkdir(exist_ok=True)
    voice_path = root / "audio/voice.json"
    voice_path.write_text(json.dumps({"profiles": profiles}))
    draft = {
        "stem": "01_signal",
        "sources": sources,
        "source_hashes": brief["source_hashes"],
        "chapters": [
            {
                "key": "setup",
                "title": "Signal",
                "covers": [s["id"] for s in brief["sources"][0]["statement"]],
                "sentences": ["Think of a signal passing through a device."],
            }
        ],
    }
    path = tmp_path / "draft.json"
    for override, expected in [
        ({"voice": "before"}, "before"),
        ({}, "before"),
        ({"voice": "study"}, "study"),
    ]:
        path.write_text(json.dumps({**draft, **override}))
        report = audio_brief.compile_draft(root, path)
        assert report["errors"] == []
        assert json.loads((root / report["compiled"]).read_text())["voice"] == expected
    assert json.loads(voice_path.read_text()) == {"profiles": profiles}


def test_exercise_preview_withholds_working_and_solution_files(tmp_path: Path) -> None:
    root = tmp_path / "course"
    doc = _rich_exercise_doc()
    setup = doc["sets"][0]["exercises"][0]["statement"][0]
    setup["paragraphs"] = ["Find the output. Hint: the result vanishes.", "Explain your choice."]
    setup["points"] = [
        "  Hint: substitute zero.",
        "Hint: try the origin.\n\nUse the given units.",
        "Check the sign. (Hint: try f(0).) Explain why.",
    ]
    _make_exercise_project(root, doc)
    sources = ["exercise:s1/ex-full"]
    brief = audio_brief.brief(root, sources=sources)
    assert brief["mode"] == "preview"
    source = brief["sources"][0]
    assert source["statement"][0]["paragraphs"] == ["Find the output.", "Explain your choice."]
    assert source["statement"][0]["points"] == [
        "Use the given units.",
        "Check the sign. Explain why.",
    ]
    full = audio_brief.brief(root, sources=sources, mode="walkthrough")
    assert "the result vanishes" in json.dumps(full)
    assert source["parts"] == ["(a)", "(b)", "(c)"]
    assert not ({"steps", "answers", "objectives"} & source.keys())
    assert "solution" not in json.dumps(source["statement"])
    assert "adc_read" not in json.dumps(brief)
    assert "Check linearity first" not in json.dumps(brief)
    assert "Basic graph traversal." not in json.dumps(brief)
    assert brief["equation_prep"] == []
    covers = [s["id"] for s in source["statement"]]
    assert covers == [f"s{i}" for i in range(6)]
    chapter = {
        "key": "setup",
        "title": "Start the exercise",
        "covers": covers,
        "sentences": [
            "Think of a signal passing through a device.",
            "Which quantity enters the device and which leaves it?",
        ],
    }
    draft = {
        "stem": "01_signal",
        "sources": sources,
        "source_hashes": brief["source_hashes"],
        "chapters": [chapter],
    }
    path = tmp_path / "draft.json"
    path.write_text(json.dumps(draft))
    report = audio_brief.compile_draft(root, path)
    assert report["errors"] == []
    assert report["mode"] == "preview"
    assert not any(w.startswith("speech.preview_formula") for w in report["warnings"])
    chapter["sentences"].extend(
        [
            "Two plus three gives five minutes for the whole trip.",
            "Copy the numbers, a equals three plus four i, and b equals two minus i.",
            "Square the size of the top entry to get the chance of this reading.",
            "Add the zero and one states and divide the whole sum by the square root of two.",
        ]
    )
    path.write_text(json.dumps(draft))
    revised = audio_brief.compile_draft(root, path)
    assert revised["errors"] == []
    formula = [w for w in revised["warnings"] if w.startswith("speech.preview_formula")]
    assert [w.split(":")[0] for w in formula] == [
        "speech.preview_formula setup/4",
        "speech.preview_formula setup/6",
    ]
    original = (root / report["compiled"]).read_bytes()
    path.write_text(json.dumps({**draft, "mode": "walkthrough"}))
    with pytest.raises(CampusError, match="distinct stem"):
        audio_brief.compile_draft(root, path)
    assert (root / report["compiled"]).read_bytes() == original
    covers.append("a0")
    path.write_text(json.dumps(draft))
    with pytest.raises(CampusError, match="preview"):
        audio_brief.compile_draft(root, path)
    outlined = outline.audio(root, "02_before", sources)
    assert outlined["mode"] == "preview"
    assert outlined["chapters"] == 1
    payload = json.loads((root / outlined["script"]).read_text())
    assert {cover["locator"]["kind"] for ch in payload["chapters"] for cover in ch["covers"]} == {
        "statement"
    }
