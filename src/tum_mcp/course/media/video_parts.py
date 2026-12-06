"""The renderer's symbol matching, loaded from its file: the render runtime ships it without
this package, and the package cannot import the runtime, which needs Manim."""

import importlib.util
from pathlib import Path

_PATH = Path(__file__).resolve().parents[2] / "bundled" / "video_runtime" / "vnotes" / "parts.py"
_spec = importlib.util.spec_from_file_location("tum_mcp_vnotes_parts", _PATH)
if _spec is None or _spec.loader is None:
    raise ImportError(f"Video Notes symbol matching is missing at {_PATH}.")
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)

occurs = _module.occurs
wrap = _module.wrap
