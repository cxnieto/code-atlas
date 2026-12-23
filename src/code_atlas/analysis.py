"""Questions people ask a codebase: what breaks if I change this, and where do I start reading."""

from collections import deque

from .scan import Project


def impact(proj: Project, target: str, include_guesses: bool = True) -> dict[str, list[str]]:
    """Everything that can reach `target` through calls, split into tests and code."""
    reverse: dict[str, list[str]] = {}
    for (a, b), how in proj.edges.items():
        if include_guesses or how == "exact":
            reverse.setdefault(b, []).append(a)
    seen, queue = {target}, deque([target])
    while queue:
        for caller in reverse.get(queue.popleft(), []):
            if caller not in seen:
                seen.add(caller)
                queue.append(caller)
    seen.discard(target)
    tests = sorted(k for k in seen if proj.funcs[k].is_test)
    return {"tests": tests, "code": sorted(k for k in seen if not proj.funcs[k].is_test)}


def pagerank(proj: Project, damping: float = 0.85, rounds: int = 50) -> dict[str, float]:
    """Functions many others depend on rank high. Tests are left out so they do not dominate."""
    nodes = [k for k, f in proj.funcs.items() if not f.is_test]
    out = {n: [b for (a, b) in proj.edges if a == n and b in proj.funcs and not proj.funcs[b].is_test] for n in nodes}
    rank = dict.fromkeys(nodes, 1 / max(len(nodes), 1))
    for _ in range(rounds):
        new = dict.fromkeys(nodes, (1 - damping) / max(len(nodes), 1))
        for n in nodes:
            targets = out[n] or nodes
            share = damping * rank[n] / len(targets)
            for t in targets:
                new[t] += share
        rank = new
    return rank


ENTRY_NAMES = {"main", "cli", "app", "create_app", "run", "serve"}
SIDE_DIRS = {"tests", "test", "evals", "examples", "scripts", "docs", "bench", "benchmarks"}


def core(proj: Project, key: str) -> bool:
    """Part of the product: not a test, benchmark, example or script."""
    f = proj.funcs[key]
    return not f.is_test and f.module.split(".")[0] not in SIDE_DIRS


def entry_points(proj: Project) -> list[str]:
    """Where execution starts: main/cli/app functions, HTTP routes, else functions no product code calls."""
    called = {b for a, b in proj.edges if core(proj, a)}
    named = {k for k in proj.funcs if core(proj, k) and proj.funcs[k].name.split(".")[-1] in ENTRY_NAMES}
    named |= {k for k, f in proj.funcs.items() if core(proj, k) and f.routes and k not in called}
    return sorted(named) or sorted(k for k in proj.funcs if core(proj, k) and k not in called)[:10]


def tour(proj: Project, size: int = 12) -> list[tuple[str, str]]:
    """A reading order: entry points first, then the most depended-on functions, each with why."""
    rank = pagerank(proj)
    order: list[tuple[str, str]] = [(e, "entry point") for e in entry_points(proj)]
    seen = {e for e, _ in order}
    public = [k for k in rank if core(proj, k) and not proj.funcs[k].name.split(".")[-1].startswith("_")]
    for k in sorted(public, key=rank.get, reverse=True):
        if len(order) >= size:
            break
        if k not in seen:
            n = len(proj.callers(k))
            order.append((k, f"used by {n} functions" if n != 1 else "used by 1 function"))
            seen.add(k)
    return order[:size]
