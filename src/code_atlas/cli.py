import argparse
import json
import sys
from pathlib import Path

from .analysis import impact, tour
from .report import page
from .scan import scan


def _find(proj, name: str) -> str | None:
    if name in proj.funcs:
        return name
    hits = [k for k, f in proj.funcs.items() if f.name == name or k.endswith(f":{name}") or k.endswith(f".{name}")]
    if len(hits) > 1:
        print("ambiguous, pick one:\n  " + "\n  ".join(hits), file=sys.stderr)
    return hits[0] if len(hits) == 1 else None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="code-atlas", description="Map a Python codebase.")
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("map", help="write an interactive HTML map")
    m.add_argument("path")
    m.add_argument("-o", "--out", default="atlas.html")
    m.add_argument("--explain", metavar="MODEL", help="add tour notes from a local Ollama model")
    i = sub.add_parser("impact", help="what can break, and which tests to run, if a function changes")
    i.add_argument("path")
    i.add_argument("function")
    i.add_argument("--json", action="store_true")
    t = sub.add_parser("tour", help="where to start reading")
    t.add_argument("path")
    s = sub.add_parser("serve", help="answer a coding agent over MCP")
    s.add_argument("path", nargs="?", default=".")
    a = p.parse_args(argv)
    if a.cmd == "serve":
        try:
            from .server import home, mcp
        except ModuleNotFoundError:
            print('the server needs one more package: pip install "code-atlas[mcp]"', file=sys.stderr)
            return 2
        home[0] = Path(a.path)
        mcp.run()
        return 0
    proj = scan(a.path)
    if not proj.funcs:
        print(f"no Python functions found under {a.path}", file=sys.stderr)
        return 2
    if a.cmd == "map":
        notes = {}
        if a.explain:
            from .llm import explain

            for key, _ in tour(proj):
                try:
                    result = explain(proj, key, a.explain)
                except OSError as e:
                    print(f"explanations skipped: {e}", file=sys.stderr)
                    break
                if result["text"]:
                    notes[key] = result["text"]
                else:
                    print(f"note for {key} dropped, unknown names: {result['unknown']}", file=sys.stderr)
        Path(a.out).write_text(page(proj, notes), encoding="utf-8")
        print(f"{len(proj.funcs)} functions, {len(proj.edges)} calls → {a.out}")
    elif a.cmd == "impact":
        key = _find(proj, a.function)
        if not key:
            print(f"function not found: {a.function}", file=sys.stderr)
            return 2
        hit = impact(proj, key)
        if a.json:
            print(json.dumps({"function": key, **hit}, indent=1))
        else:
            print(f"{key}\n  {len(hit['code'])} functions depend on it\n  run these {len(hit['tests'])} tests:")
            print("\n".join(f"    {t}" for t in hit["tests"]) or "    (no test reaches it)")
    else:
        for n, (key, why) in enumerate(tour(proj), 1):
            f = proj.funcs[key]
            print(f"{n:2}. {key}  ({why})  {Path(f.path).relative_to(proj.root)}:{f.line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
