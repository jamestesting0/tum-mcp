"""Static checks for agent-written chapter scenes. A guard against mistakes, not a sandbox."""

import ast
from dataclasses import dataclass

from tum_mcp.course.media.video_content import ExerciseStoryboard, PatternStoryboard, Storyboard

ALLOWED_IMPORTS = {"manim", "numpy", "math", "vnotes"}
FORBIDDEN_NAMES = {
    "open",
    "exec",
    "eval",
    "compile",
    "__import__",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
    "input",
    "breakpoint",
    "exit",
    "quit",
    "os",
    "sys",
    "subprocess",
    "socket",
    "pathlib",
    "Path",
    "shutil",
    "importlib",
    "ctypes",
    "builtins",
    "__builtins__",
    "config",
    "tempconfig",
}
TEXT_CONSTRUCTORS = {
    "Text",
    "MarkupText",
    "Paragraph",
    "Tex",
    "MathTex",
    "SingleStringMathTex",
    "Typst",
    "MathTypst",
    "Code",
    "DecimalNumber",
    "Integer",
    "Variable",
    "Title",
    "BulletedList",
    "MathTable",
    "Table",
    "DecimalTable",
    "IntegerTable",
    "MobjectTable",
    "BraceLabel",
    "BraceText",
    "LabeledDot",
    "LabeledLine",
    "LabeledArrow",
    "ImageMobject",
    "SVGMobject",
}
KNOWN_BAD = {
    "ShowCreation": "ManimGL name; use Create",
    "TexMobject": "removed API; use self.math(...)",
    "TextMobject": "removed API; use self.label(...)",
    "ShowCreationThenDestruction": "ManimGL name; use ShowPassingFlash",
    "manimlib": "ManimGL import; this runtime is Manim Community",
    "CONFIG": "ManimGL class configuration is not supported",
    "embed": "interactive embedding is not available while rendering",
    "add_sound": "narration is mixed by the pipeline from measured audio",
    "add_subcaption": "captions are generated from timing.json",
}
FILE_ATTRIBUTES = {
    "load",
    "save",
    "savez",
    "savez_compressed",
    "savetxt",
    "loadtxt",
    "genfromtxt",
    "fromfile",
    "tofile",
    "memmap",
    "DataSource",
    "lib",
    "ctypeslib",
    "renderer",
    "manager",
}
HELPERS = {"label": "label", "math": "math", "number": "number", "value": "number", "code": "code"}


@dataclass(frozen=True)
class LintReport:
    errors: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.errors


def _literal(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def lint(
    source: str,
    storyboard: Storyboard | ExerciseStoryboard | PatternStoryboard,
    worked: frozenset[str] = frozenset(),
) -> LintReport:
    errors: list[str] = []
    warnings: list[str] = []
    try:
        tree = ast.parse(source, filename="chapters.py")
    except SyntaxError as error:
        return LintReport((f"syntax line {error.lineno}: {error.msg}",), ())
    screen = storyboard.screen()
    symbols = {symbol.name for symbol in storyboard.symbols}
    used: set[str] = set()
    beats_by_chapter = {c.key: [b.key for b in c.beats] for c in storyboard.chapters}
    classes: dict[str, list[str]] = {}
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}

    def where(node: ast.AST) -> str:
        return f"line {getattr(node, 'lineno', '?')}"

    def enclosing(node: ast.AST) -> str | None:
        """The beat key of the `with self.beat(...)` block around a call."""
        parent = parents.get(node)
        while parent is not None:
            if isinstance(parent, ast.With):
                for item in parent.items:
                    call = item.context_expr
                    if (
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id == "self"
                        and call.func.attr == "beat"
                        and call.args
                    ):
                        return _literal(call.args[0])
            parent = parents.get(parent)
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in ALLOWED_IMPORTS:
                    errors.append(f"import {where(node)}: {alias.name} is not allowed")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if node.level or root not in ALLOWED_IMPORTS:
                errors.append(f"import {where(node)}: from {node.module} is not allowed")
            for alias in node.names:
                # An alias would hide a blocked name from the checks on later uses.
                if {alias.name, alias.asname} & (FORBIDDEN_NAMES | TEXT_CONSTRUCTORS):
                    errors.append(f"import {where(node)}: {alias.name} is not allowed")
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES:
                errors.append(f"forbidden {where(node)}: {node.id}")
            if node.id in TEXT_CONSTRUCTORS:
                errors.append(
                    f"text {where(node)}: {node.id} is not allowed; use self.label/math/"
                    "number/code with storyboard keys"
                )
            if node.id in KNOWN_BAD:
                errors.append(f"api {where(node)}: {node.id}: {KNOWN_BAD[node.id]}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                errors.append(f"forbidden {where(node)}: dunder attribute {node.attr}")
            if node.attr in KNOWN_BAD:
                errors.append(f"api {where(node)}: {node.attr}: {KNOWN_BAD[node.attr]}")
            if node.attr in TEXT_CONSTRUCTORS:
                errors.append(f"text {where(node)}: {node.attr} is not allowed")
            if node.attr in FILE_ATTRIBUTES:
                errors.append(f"forbidden {where(node)}: .{node.attr} can touch files")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            name = node.func.attr
            owner = node.func.value
            is_self = isinstance(owner, ast.Name) and owner.id == "self"
            if is_self and name == "cue":
                index = (
                    node.args[0].value
                    if node.args and isinstance(node.args[0], ast.Constant)
                    else None
                )
                inside = enclosing(node)
                beat = next((b for b in storyboard.beats() if b.key == inside), None)
                if beat is None:
                    errors.append(f"cue {where(node)}: self.cue() needs an enclosing beat")
                elif type(index) is not int or not 1 <= index <= len(beat.narration):
                    errors.append(
                        f"cue {where(node)}: use a literal sentence index 1-{len(beat.narration)}"
                    )
            if is_self and name in HELPERS:
                key = _literal(node.args[0]) if node.args else None
                if key is None:
                    errors.append(f"key {where(node)}: self.{name}() needs a literal key")
                elif key not in screen:
                    errors.append(f"key {where(node)}: no on-screen item '{key}'")
                elif screen[key].kind != HELPERS[name]:
                    errors.append(
                        f"key {where(node)}: '{key}' is a {screen[key].kind}, not {HELPERS[name]}"
                    )
                else:
                    used.add(key)
            if is_self and name in {"name", "part", "legend"}:
                given = node.args[1:] if name in {"name", "part"} else node.args
                if not given:
                    errors.append(f"symbol {where(node)}: self.{name}() needs a symbol name")
                for argument in given[:1] if name in {"name", "part"} else given:
                    symbol = _literal(argument)
                    if symbol is None:
                        errors.append(f"symbol {where(node)}: self.{name}() takes literal names")
                    elif symbol not in symbols:
                        errors.append(
                            f"symbol {where(node)}: '{symbol}' is not in the storyboard's symbols"
                        )
            if not is_self and name == "step" and storyboard.rules >= 2:
                key = _literal(node.args[0]) if node.args else None
                why = next((_literal(k.value) for k in node.keywords if k.arg == "why"), None)
                if key is None:
                    errors.append(f"key {where(node)}: board.step() needs a literal math key")
                elif key not in screen or screen[key].kind != "math":
                    errors.append(f"key {where(node)}: board.step('{key}') needs a math item")
                else:
                    used.add(key)
                if any(k.arg == "why" for k in node.keywords):
                    if (
                        why is None
                        or why not in screen
                        or screen[why].kind not in {"label", "math"}
                    ):
                        errors.append(f"key {where(node)}: step(why=...) needs a label or math key")
                    else:
                        used.add(why)
            # Text set at fixed coordinates lands on whatever is drawn there: a lab author put
            # every legend at [4.25, -0.83, 0], on the Bloch sphere. self.place finds free space.
            if (
                name in {"move_to", "shift"}
                and storyboard.rules >= 2
                and isinstance(owner, ast.Call)
                and isinstance(owner.func, ast.Attribute)
                and isinstance(owner.func.value, ast.Name)
                and owner.func.value.id == "self"
                and owner.func.attr in {"legend", "label", "number"}
                and node.args
                and isinstance(node.args[0], ast.List | ast.Tuple)
            ):
                errors.append(
                    f"layout {where(node)}: self.{owner.func.attr}(...).{name}([...]) sets text at "
                    "fixed coordinates, where a drawing may be; use self.place(item, near=target) "
                    "or self.place(item, region=...) to put it in free space"
                )
            if is_self and name == "grid":
                rows = node.args[0] if node.args else None
                cells = (
                    [cell for row in rows.elts if isinstance(row, ast.List) for cell in row.elts]
                    if isinstance(rows, ast.List)
                    and all(isinstance(row, ast.List) for row in rows.elts)
                    else None
                )
                if cells is None:
                    errors.append(f"key {where(node)}: self.grid() needs a literal list of rows")
                for cell in cells or ():
                    if isinstance(cell, ast.Constant) and cell.value is None:
                        continue
                    key = _literal(cell)
                    if key is None:
                        errors.append(f"key {where(node)}: grid cells are literal keys or None")
                    elif key not in screen:
                        errors.append(f"key {where(node)}: no on-screen item '{key}'")
                    elif screen[key].kind not in {"label", "math", "number"}:
                        errors.append(f"key {where(node)}: grid cell '{key}' is code")
                    else:
                        used.add(key)
            if (
                is_self
                and name in {"color", "beat", "asset"}
                and (not node.args or _literal(node.args[0]) is None)
            ):
                errors.append(f"key {where(node)}: self.{name}() needs a literal argument")
            if name == "set_value" and not (
                node.args
                and isinstance(node.args[0], ast.Call)
                and isinstance(node.args[0].func, ast.Attribute)
                and node.args[0].func.attr == "value"
            ):
                errors.append(f"value {where(node)}: set_value() targets must be self.value('key')")
        elif isinstance(node, ast.Assign | ast.AugAssign | ast.AnnAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                    if target.value.id in {"config", "manim"}:
                        errors.append(f"config {where(node)}: render settings are fixed")
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            beats = [
                _literal(call.args[0])
                for call in ast.walk(node)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "beat"
                and call.args
            ]
            classes[node.name] = [beat for beat in beats if beat]
            bases = {base.id for base in node.bases if isinstance(base, ast.Name)}
            if "NotesScene" not in bases:
                errors.append(f"class {node.name}: chapter scenes extend NotesScene")
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        elif not isinstance(node, ast.Import | ast.ImportFrom | ast.Assign | ast.Expr):
            errors.append(f"module line {node.lineno}: only imports, constants and classes")
    for chapter, beats in beats_by_chapter.items():
        name = chapter.upper()
        if name not in classes:
            errors.append(f"chapter {chapter}: class {name}(NotesScene) is missing")
        elif classes[name] != beats:
            errors.append(
                f"chapter {chapter}: beats appear as {classes[name]}, storyboard has {beats}"
            )
    extra = sorted(set(classes) - {key.upper() for key in beats_by_chapter})
    if extra:
        errors.append("classes without a storyboard chapter: " + ", ".join(extra))
    # A worked line is a board step inside the beat that lists it; a layout waiver excuses
    # layout, never missing working.
    stepped = {
        (_literal(call.args[0]), enclosing(call))
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "step"
        and call.args
    }
    owner = {item.key: beat.key for beat in storyboard.beats() for item in beat.on_screen}
    for key in sorted(worked):
        if (key, owner.get(key)) not in stepped:
            errors.append(
                f"working.board: '{key}' is a worked line of the source; show it with "
                f"board.step('{key}') inside self.beat('{owner.get(key)}') so the derivation "
                "stays in order on screen"
            )
    unused = sorted(set(screen) - used)
    if unused:
        warnings.append("on-screen items never shown: " + ", ".join(unused))
    return LintReport(tuple(dict.fromkeys(errors)), tuple(warnings))
