"""A single HTML file: search every function, see its callers, callees and the tests a change would hit."""

import json
from importlib.resources import files
from pathlib import Path

from .analysis import SIDE_DIRS, impact, tour
from .scan import Project


def module_layers(proj: Project) -> list[list[str]]:
    """Modules ordered so that a module sits right of what it imports (cycles are cut)."""
    mods = [m for m in proj.modules if m.split(".")[0] not in SIDE_DIRS]
    deps = {m: {d for d in proj.module_imports.get(m, set()) if d in mods and d != m} for m in mods}
    depth: dict[str, int] = {}

    def visit(m: str, path: frozenset) -> int:
        if m in depth:
            return depth[m]
        if m in path:
            return 0
        depth[m] = 1 + max((visit(d, path | {m}) for d in deps[m]), default=-1)
        return depth[m]

    for m in sorted(mods):
        visit(m, frozenset())
    layers: list[list[str]] = [[] for _ in range(max(depth.values(), default=0) + 1)]
    for m, d in sorted(depth.items()):
        layers[d].append(m)
    return layers


def data(proj: Project, explanations: dict[str, str] | None = None) -> dict:
    funcs = {}
    for key, f in proj.funcs.items():
        hit = impact(proj, key)
        funcs[key] = {
            "name": f.name,
            "module": f.module,
            "file": str(Path(f.path).relative_to(proj.root)),
            "line": f.line,
            "doc": f.doc.split("\n\n")[0][:300],
            "test": f.is_test,
            "callers": proj.callers(key),
            "callees": proj.callees(key),
            "guess": [b for (a, b), how in proj.edges.items() if a == key and how == "guess"],
            "tests": hit["tests"],
            "affects": len(hit["code"]),
        }
    return {
        "name": proj.root.name,
        "funcs": funcs,
        "tour": [{"key": k, "why": why, "note": (explanations or {}).get(k, "")} for k, why in tour(proj)],
        "layers": module_layers(proj),
        "imports": {m: sorted(d for d in v if d in proj.modules) for m, v in proj.module_imports.items()},
    }


def page(proj: Project, explanations: dict[str, str] | None = None) -> str:
    template = files(__package__).joinpath("atlas.html").read_text(encoding="utf-8")
    payload = json.dumps(data(proj, explanations)).replace("</", "<\\/")
    return template.replace("__TITLE__", proj.root.name).replace("__DATA__", payload)
