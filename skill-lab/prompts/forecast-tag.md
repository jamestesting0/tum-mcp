You tag the parts of one mock exam. Read `mock.json` (the exam's questions: statement,
parts, points and model solution) and `vocabulary.json` (the allowed tags per topic).
Read nothing else and change nothing.

For each question:

1. Split it into its parts. A part is one thing the student must produce: one answer,
   one computation, one choice item or one drawing. A question without listed parts is
   one part unless its statement asks for several separate things.
2. Give each part a `topic` and a `tag` from `vocabulary.json`. Pick the tag that names
   what the student must do, not the story around it. If no tag fits, use `"other"`.
3. Give each part its points. They add up to the question's points; split evenly when
   the question does not say.
4. Re-solve the question from its statement alone. Set `correct` to false when any part
   of the model solution is wrong or uses a fact the statement does not give, and say why
   in `issues`.
5. For a single-choice item, set `choice_ok` to false when not exactly one option is
   correct; otherwise true. Use null when the question has no choice item.

Return only one ```json block:

```json
{"questions": [{"number": "1", "parts": [{"topic": "search", "tag": "expansion-order",
  "points": 1.5}], "correct": true, "issues": [], "choice_ok": null}]}
```
