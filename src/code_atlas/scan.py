"""Static map of a Python project from its syntax tree: definitions, imports and calls."""

import ast
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

SKIP_DIRS = {".git", ".venv", "venv", "env", "build", "dist", "node_modules", "__pycache__", ".tox", "site-packages"}


@dataclass
class Func:
    name: str
    module: str
    path: str
    line: int
    end: int
    doc: str
    is_test: bool
    calls: list[tuple[str, int]] = field(default_factory=list)
    routes: list[tuple[str, str]] = field(default_factory=list)
    requests: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Project:
    root: Path
    funcs: dict[str, Func] = field(default_factory=dict)
    edges: dict[tuple[str, str], str] = field(default_factory=dict)
    module_imports: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    modules: dict[str, str] = field(default_factory=dict)

    def callees(self, name: str) -> list[str]:
        return sorted(b for a, b in self.edges if a == name)

    def callers(self, name: str) -> list[str]:
        return sorted(a for a, b in self.edges if b == name)


def module_name(root: Path, path: Path) -> str:
    rel = path.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    if parts[0] == "src" and len(parts) > 1:
        parts = parts[1:]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) or path.stem


def python_files(root: Path) -> list[Path]:
    out = []
    for p in sorted(root.rglob("*.py")):
        if not any(part in SKIP_DIRS or part.startswith(".") for part in p.relative_to(root).parts[:-1]):
            out.append(p)
    return out


HTTP = {"get", "post", "put", "patch", "delete", "route", "api_route"}


def _route(node) -> tuple[str, str] | None:
    """`@app.get("/x")`, `app.post("/x")` or `client.get("/x")` -> ("get", "/x")."""
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in HTTP
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, str)
        and node.args[0].value.startswith("/")
    ):
        return node.func.attr, node.args[0].value
    return None


def _matches(template: str, path: str) -> bool:
    parts = re.split(r"(\{[^}/]+\}|<[^>/]+>)", template)
    pattern = "".join("[^/]+" if p[:1] in "{<" and p else re.escape(p) for p in parts)
    return re.fullmatch(pattern, path.split("?")[0]) is not None


class _Collector(ast.NodeVisitor):
    def __init__(self, module: str, path: str, is_test_file: bool):
        self.module, self.path, self.is_test_file = module, path, is_test_file
        self.funcs: list[Func] = []
        self.classes: dict[str, list[str]] = {}
        self.imports: dict[str, str] = {}
        self.stack: list[str] = []
        self.current: Func | None = None

    def _resolve_from(self, node: ast.ImportFrom) -> str:
        if not node.level:
            return node.module or ""
        base = self.module.split(".")
        if not self.path.endswith("__init__.py"):
            base = base[:-1]
        base = base[: len(base) - node.level + 1] if node.level > 1 else base
        return ".".join(base + ([node.module] if node.module else []))

    def visit_Import(self, node):
        for a in node.names:
            self.imports[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]

    def visit_ImportFrom(self, node):
        mod = self._resolve_from(node)
        for a in node.names:
            self.imports[a.asname or a.name] = f"{mod}.{a.name}"

    def visit_ClassDef(self, node):
        bases = [ast.unparse(b) for b in node.bases]
        self.classes[".".join(self.stack + [node.name])] = bases
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def _func(self, node):
        if self.current is not None:
            return self.generic_visit(node)
        qual = ".".join(self.stack + [node.name])
        is_test = self.is_test_file and (
            node.name.startswith("test") or (self.stack and self.stack[0].startswith("Test"))
        )
        first = min([node.lineno] + [d.lineno for d in node.decorator_list])
        f = Func(
            qual, self.module, self.path, first, node.end_lineno or node.lineno, ast.get_docstring(node) or "", is_test
        )
        for d in node.decorator_list:
            route = _route(d)
            if route:
                f.routes.append(route)
        self.funcs.append(f)
        self.current = f
        self.generic_visit(node)
        self.current = None

    visit_FunctionDef = visit_AsyncFunctionDef = _func

    def visit_Call(self, node):
        if self.current is not None:
            self.current.calls.append((ast.unparse(node.func), node.lineno))
            route = _route(node)
            if route and self.current.is_test:
                self.current.requests.append(route)
            elif route:
                self.current.routes.append(route)
        self.generic_visit(node)


def scan(root: str | Path) -> Project:
    root = Path(root).resolve()
    proj = Project(root)
    collectors = []
    for path in python_files(root):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"), str(path))
        except SyntaxError:
            continue
        mod = module_name(root, path)
        rel = str(path.relative_to(root))
        name = path.name
        c = _Collector(mod, str(path), name.startswith("test_") or name.endswith("_test.py") or "tests" in path.parts)
        c.visit(tree)
        proj.modules[mod] = rel
        collectors.append(c)
        for f in c.funcs:
            proj.funcs[f"{mod}:{f.name}"] = f
    _link(proj, collectors)
    return proj


def _link(proj: Project, collectors: list[_Collector]) -> None:
    by_short = defaultdict(list)
    for key, f in proj.funcs.items():
        by_short[f.name.split(".")[-1]].append(key)
    classes = {f"{c.module}:{cls}": bases for c in collectors for cls, bases in c.classes.items()}

    def lookup(dotted: str) -> str | None:
        """'pkg.mod.func' or 'pkg.mod.Class' -> a known function key."""
        mod, _, attr = dotted.rpartition(".")
        while mod:
            if mod in proj.modules:
                for cand in (f"{mod}:{attr}", f"{mod}:{attr}.__init__"):
                    if cand in proj.funcs:
                        return cand
                return None
            mod, _, head = mod.rpartition(".")
            attr = f"{head}.{attr}"
        return None

    def method(cls_key: str, meth: str, depth: int = 0) -> str | None:
        if f"{cls_key}.{meth}" in proj.funcs:
            return f"{cls_key}.{meth}"
        mod = cls_key.split(":")[0]
        for base in classes.get(cls_key, []) if depth < 5 else []:
            for cand in (f"{mod}:{base}", lookup(base) or ""):
                if cand in classes:
                    found = method(cand, meth, depth + 1)
                    if found:
                        return found
        return None

    for c in collectors:
        for f in c.funcs:
            src = f"{c.module}:{f.name}"
            cls = f.name.rsplit(".", 1)[0] if "." in f.name else None
            for call, _ in f.calls:
                target, how = None, "exact"
                head, _, rest = call.partition(".")
                if not rest:
                    if f"{c.module}:{call}" in proj.funcs:
                        target = f"{c.module}:{call}"
                    elif f"{c.module}:{call}.__init__" in proj.funcs:
                        target = f"{c.module}:{call}.__init__"
                    elif call in c.imports:
                        target = lookup(c.imports[call])
                elif head in ("self", "cls") and cls and "." not in rest:
                    target = method(f"{c.module}:{cls}", rest)
                elif head in c.imports:
                    target = lookup(f"{c.imports[head]}.{rest}")
                elif f"{c.module}:{head}" in classes and "." not in rest:
                    target = method(f"{c.module}:{head}", rest)
                if target is None and rest:
                    short = call.rsplit(".", 1)[-1]
                    cands = [k for k in by_short.get(short, []) if "." in proj.funcs[k].name]
                    if len(cands) == 1 and not short.startswith("__"):
                        target, how = cands[0], "guess"
                if target and target != src:
                    proj.edges.setdefault((src, target), how)
                    proj.module_imports[c.module].add(proj.funcs[target].module)
        for f in c.funcs:
            for verb, path in f.requests:
                for key, handler in proj.funcs.items():
                    if any(v in (verb, "route", "api_route") and _matches(t, path) for v, t in handler.routes):
                        proj.edges.setdefault((f"{c.module}:{f.name}", key), "route")
        for imported in c.imports.values():
            mod = imported
            while mod and mod not in proj.modules:
                mod = mod.rpartition(".")[0]
            if mod and mod != c.module:
                proj.module_imports[c.module].add(mod)
