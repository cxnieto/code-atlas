"""Checks the static map against what really runs: traces each project's own test suite and compares."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from code_atlas.analysis import impact  # noqa: E402
from code_atlas.scan import scan  # noqa: E402


def trace(repo: Path, out: Path) -> dict:
    env = {**os.environ, "CODE_ATLAS_TRACE": str(out), "CODE_ATLAS_ROOT": str(repo), "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "code_atlas.trace_plugin", "-p", "no:cacheprovider"],
        cwd=repo, env=env, capture_output=True, timeout=900,
    )  # fmt: skip
    return json.loads(out.read_text())


def test_key(proj, nodeid: str) -> str | None:
    path, _, rest = nodeid.partition("::")
    name = rest.split("[")[0].replace("::", ".")
    for key, f in proj.funcs.items():
        if f.is_test and f.path.endswith(path) and f.name == name:
            return key
    return None


def evaluate(repo: Path, tmp: Path) -> dict:
    proj = scan(repo)
    at = {(f.path, f.line): k for k, f in proj.funcs.items()}
    data = trace(repo, tmp / f"{repo.name}.json")
    real = {(at.get((a, la)), at.get((b, lb))) for a, la, b, lb in data["edges"]}
    unknown = sum(1 for a, b in real if a is None or b is None)
    real = {(a, b) for a, b in real if a and b}
    ran = {at[(f, line)] for runs in data["tests"].values() for f, line in map(tuple, runs) if (f, line) in at}
    ran |= {k for e in real for k in e}
    static = set(proj.edges)
    static_ran = {e for e in static if e[0] in ran and e[1] in ran}
    found = static & real
    hits = total = predicted = actual = 0
    for f in sorted(ran):
        if proj.funcs[f].is_test:
            continue
        truth = {test_key(proj, t) for t, runs in data["tests"].items() if any(at.get(tuple(r)) == f for r in runs)}
        truth.discard(None)
        if not truth:
            continue
        guess = set(impact(proj, f)["tests"])
        hits += len(truth & guess)
        total += len(truth)
        predicted += len(guess)
        actual += len(truth)
    return {
        "repo": repo.name,
        "functions": len(proj.funcs),
        "real_calls": len(real),
        "calls_found": len(found),
        "recall": round(len(found) / max(len(real), 1), 3),
        "precision_on_code_that_ran": round(len(static_ran & real) / max(len(static_ran), 1), 3),
        "guess_edges": sum(1 for v in proj.edges.values() if v == "guess"),
        "tests_that_run_a_function_found": round(hits / max(total, 1), 3),
        "tests_named_per_test_needed": round(predicted / max(actual, 1), 2),
        "frames_outside_map": unknown,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("repos", nargs="+")
    p.add_argument("--out", default=str(Path(__file__).with_name("results.json")))
    a = p.parse_args()
    tmp = Path(os.environ.get("TMPDIR", "/tmp"))
    rows = []
    for r in a.repos:
        row = evaluate(Path(r).resolve(), tmp)
        print(json.dumps(row), flush=True)
        rows.append(row)
    real = sum(r["real_calls"] for r in rows)
    found = sum(r["calls_found"] for r in rows)
    summary = {"repos": len(rows), "real_calls": real, "calls_found": found, "recall": round(found / max(real, 1), 3)}
    print(json.dumps(summary))
    Path(a.out).write_text(json.dumps({"summary": summary, "repos": rows}, indent=1) + "\n")
