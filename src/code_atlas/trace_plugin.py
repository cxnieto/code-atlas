"""pytest plugin that records which project functions really call which, and which ones each test runs.

Used to check the static map: `CODE_ATLAS_TRACE=out.json python -m pytest -p code_atlas.trace_plugin`.
"""

import json
import os
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(os.environ.get("CODE_ATLAS_ROOT", os.getcwd())).resolve()
SKIP = (os.sep + ".venv", os.sep + "site-packages")
edges: set[tuple[str, int, str, int]] = set()
by_test: dict[str, set[tuple[str, int]]] = {}
_current: set[tuple[str, int]] | None = None


def _mine(code) -> bool:
    f = code.co_filename
    return f.startswith(str(ROOT)) and not any(s in f for s in SKIP)


def _outer(frame):
    """Nested functions count as their enclosing top-level function, like the static map."""
    while frame and frame.f_back and frame.f_code.co_qualname.count("<locals>") and _mine(frame.f_back.f_code):
        frame = frame.f_back
    return frame


def _profile(frame, event, arg):
    if event != "call" or not _mine(frame.f_code):
        return
    me = _outer(frame)
    if _current is not None:
        _current.add((me.f_code.co_filename, me.f_code.co_firstlineno))
    caller = frame.f_back
    while caller is not None and not _mine(caller.f_code):
        caller = caller.f_back
    if caller is not None:
        caller = _outer(caller)
        a = (caller.f_code.co_filename, caller.f_code.co_firstlineno)
        b = (me.f_code.co_filename, me.f_code.co_firstlineno)
        if a != b:
            edges.add((*a, *b))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    global _current
    _current = by_test.setdefault(item.nodeid, set())
    sys.setprofile(_profile)
    threading.setprofile(_profile)
    try:
        yield
    finally:
        sys.setprofile(None)
        threading.setprofile(None)
        _current = None


def pytest_sessionfinish(session):
    out = os.environ.get("CODE_ATLAS_TRACE")
    if out:
        data = {"edges": sorted(edges), "tests": {k: sorted(v) for k, v in by_test.items()}}
        Path(out).write_text(json.dumps(data))
