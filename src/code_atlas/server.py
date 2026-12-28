"""The same questions, answered to a coding agent over MCP: what breaks if I change this, and where do I start."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .analysis import impact, tour
from .scan import Func, Project, scan

mcp = MCPServer(
    "code-atlas",
    instructions=(
        "Reads the calls of a Python project. Before changing a function call what_breaks, and afterwards run the "
        "tests it lists. In a project you do not know, call where_to_start. It cannot see calls through getattr, "
        "callbacks or objects of unknown type, so run the whole suite before merging."
    ),
)
home: list[Path] = [Path(".")]


def _project(path: str | None) -> Project:
    proj = scan(path or home[0])
    if not proj.funcs:
        raise ToolError(f"No Python functions found under {path or home[0].resolve()}.")
    return proj


def _find(proj: Project, name: str) -> str:
    hits = [name] if name in proj.funcs else [k for k, f in proj.funcs.items() if k.endswith((f":{name}", f".{name}"))]
    if len(hits) != 1:
        raise ToolError(f"{len(hits)} functions are called {name}. " + (f"Pick one: {', '.join(hits)}" if hits else ""))
    return hits[0]


def _place(proj: Project, f: Func) -> str:
    return f"{Path(f.path).relative_to(proj.root).as_posix()}:{f.line}"


@mcp.tool()
def what_breaks(function: str, project_path: str | None = None) -> dict[str, Any]:
    """What can break if this function changes, and the tests to run. The name can be "Store.review"."""
    proj = _project(project_path)
    key = _find(proj, function)
    hit = impact(proj, key)
    return {"function": key, "at": _place(proj, proj.funcs[key]), "code": hit["code"], "tests": hit["tests"]}


@mcp.tool()
def where_to_start(project_path: str | None = None) -> list[dict[str, str]]:
    """A reading order for a project you do not know: where it starts, and what the rest depends on most."""
    proj = _project(project_path)
    return [{"function": k, "why": why, "at": _place(proj, proj.funcs[k])} for k, why in tour(proj)]


@mcp.tool()
def read_function(function: str, project_path: str | None = None) -> dict[str, Any]:
    """The code of one function, who calls it and what it calls, without reading the whole file."""
    proj = _project(project_path)
    key = _find(proj, function)
    f = proj.funcs[key]
    lines = Path(f.path).read_text(encoding="utf-8", errors="replace").splitlines()
    return {
        "function": key,
        "at": _place(proj, f),
        "code": "\n".join(lines[f.line - 1 : f.end]),
        "called_by": proj.callers(key),
        "calls": proj.callees(key),
    }
