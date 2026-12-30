"""Static map of a Python project from its syntax tree: definitions, imports and calls."""

import ast
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .types import COMMON, Scope, Types, read_scope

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
        self.classes: dict[str, ast.ClassDef] = {}
        self.nodes: list[tuple[Func, ast.AST]] = []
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
        if self.current is None:
            self.classes[".".join(self.stack + [node.name])] = node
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
        self.nodes.append((f, node))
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
        c = _Collector(
            mod,
            str(path),
            name.startswith("test_") or name.endswith("_test.py") or "tests" in path.relative_to(root).parts,
        )
        c.visit(tree)
        proj.modules[mod] = rel
        collectors.append(c)
        for f in c.funcs:
            proj.funcs[f"{mod}:{f.name}"] = f
    _link(proj, collectors)
    return proj


def _link(proj: Project, collectors: list[_Collector]) -> None:
    by_module = {c.module: c for c in collectors}
    by_short, by_end = defaultdict(list), defaultdict(list)
    for key, f in proj.funcs.items():
        by_short[f.name.split(".")[-1]].append(key)
    for module in proj.modules:
        by_end[module.rpartition(".")[2]].append(module)
    classes = {f"{c.module}:{name}": node for c in collectors for name, node in c.classes.items()}

    def member(module: str, name: str, deep: int = 0) -> tuple[str, str] | None:
        """What `name` is in a module, following the modules that only import it from another one."""
        if (key := f"{module}:{name}") in classes:
            return ("class", key)
        if key in proj.funcs:
            return ("func", key)
        head, _, rest = name.partition(".")
        imported = by_module[module].imports.get(head)
        return dotted(f"{imported}.{rest}" if rest else imported, deep + 1) if imported and deep < 8 else None

    def dotted(path: str, deep: int = 0) -> tuple[str, str] | None:
        """'pkg.mod.func' to what it is. A module that a script put on its path is found by its last name."""
        module, _, name = path.rpartition(".")
        while module:
            if module in proj.modules:
                return member(module, name, deep)
            if "." not in module and len(by_end[module]) == 1:
                return member(by_end[module][0], name, deep)
            module, _, head = module.rpartition(".")
            name = f"{head}.{name}"
        return None

    def method(cls: str, name: str, deep: int = 0) -> str | None:
        if f"{cls}.{name}" in proj.funcs:
            return f"{cls}.{name}"
        for base in classes[cls].bases if cls in classes and deep < 5 else []:
            parent = member(cls.split(":")[0], ast.unparse(base))
            if parent and parent[0] == "class" and (found := method(parent[1], name, deep + 1)):
                return found
        return None

    scopes: dict[str, Scope] = {}
    for c in collectors:
        for f, node in c.nodes:
            cls = f"{c.module}:{f.name.rpartition('.')[0]}"
            scope = read_scope(node, c.module, cls if cls in classes else None)
            scope.is_test = f.is_test
            scopes[f"{c.module}:{f.name}"] = scope

    def fixture(scope: Scope, name: str) -> str | None:
        """pytest gives a test what the function with the name of the argument returns."""
        if not (scope.is_test or scope.is_fixture) or name not in scope.arguments:
            return None
        folder = scope.module.rpartition(".")[0]
        places = [scope.module, f"{folder}.conftest" if folder else "conftest", "conftest"]
        keys = (f"{m}:{name}" for m in places)
        return next((k for k in keys if k in scopes and scopes[k].is_fixture), None)

    types = Types(scopes, classes, member, method, fixture)

    def link(source: str, target: str, how: str) -> None:
        if target != source:
            proj.edges.setdefault((source, target), how)
            proj.module_imports[source.split(":")[0]].add(target.split(":")[0])

    for c in collectors:
        for f, node in c.nodes:
            source = f"{c.module}:{f.name}"
            scope = scopes[source]
            for part in ast.walk(node):
                if isinstance(part, ast.Attribute) and isinstance(part.ctx, ast.Load):
                    owner = types.of(part.value, scope)
                    key = method(owner[1], part.attr) if owner and owner[0] == "one" else None
                    if key and scopes[key].is_property:
                        link(source, key, "exact")
                if not isinstance(part, ast.Call):
                    continue
                found = types.target(part.func, scope)
                if found and found[0] == "class":
                    if key := method(found[1], "__init__"):
                        link(source, key, "exact")
                elif found and found[0] == "func":
                    link(source, found[1], "exact")
                elif found is None and isinstance(part.func, ast.Attribute):
                    short = part.func.attr
                    named = [k for k in by_short[short] if "." in proj.funcs[k].name]
                    if len(named) == 1 and not short.startswith("__") and short not in COMMON:
                        link(source, named[0], "guess")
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
