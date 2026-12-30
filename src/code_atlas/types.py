"""Works out which class an expression is, from annotations, constructors and what functions return.

A type is ("one", class), ("many", type) for what gives a type when you go through it, or None when it is not known.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

DEEP = 12
SAME = {"sorted", "list", "tuple", "set", "frozenset", "reversed"}
MANY = SAME | {"Iterable", "Iterator", "Sequence", "Collection", "Generator", "List", "Tuple", "Set", "deque", "type"}
DICTS = {"dict", "Dict", "Mapping", "MutableMapping", "defaultdict", "OrderedDict"}
PLAIN = {"str", "int", "float", "bool", "bytes", "object", "None", "complex"}
OTHER = ("other", None)
# On a value of unknown type these are nearly always the methods of a list, a dictionary or a text.
COMMON = {
    n for kind in (str, bytes, list, dict, set, tuple, int) for n in dir(kind) if n not in dir(object) or n == "get"
}


@dataclass
class Scope:
    """What a function knows: the names it gives values to, and the class it belongs to."""

    module: str
    cls: str | None = None
    names: dict[str, list[tuple[str, ast.AST]]] = field(default_factory=dict)
    returns: ast.AST | None = None
    results: list[ast.AST] = field(default_factory=list)
    is_property: bool = False
    is_fixture: bool = False
    is_test: bool = False
    arguments: set[str] = field(default_factory=set)
    own: list[tuple[str, str, ast.AST]] = field(default_factory=list)  # what it writes in self

    def learn(self, target: ast.AST, how: str, node: ast.AST) -> None:
        if isinstance(target, ast.Name):
            self.names.setdefault(target.id, []).append((how, node))
        elif isinstance(target, ast.Attribute) and ast.unparse(target.value) == "self":
            self.own.append((target.attr, how, node))
        elif isinstance(target, ast.Tuple) and how == "value" and isinstance(node, ast.Tuple):
            for one, source in zip(target.elts, node.elts, strict=False):
                self.learn(one, how, source)
        elif isinstance(target, ast.Tuple) and how == "each" and isinstance(node, ast.Call):
            called = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
            if called == "enumerate" and node.args and len(target.elts) == 2:
                self.learn(target.elts[1], "each", node.args[0])
            elif called == "items" and len(target.elts) == 2:
                self.learn(target.elts[1], "each", ast.Call(ast.Attribute(node.func.value, "values"), [], []))
            elif called == "zip" and len(target.elts) == len(node.args):
                for one, source in zip(target.elts, node.args, strict=True):
                    self.learn(one, "each", source)


def read_scope(node: ast.FunctionDef | ast.AsyncFunctionDef, module: str, cls: str | None) -> Scope:
    scope = Scope(module, cls, returns=node.returns)
    scope.arguments = {a.arg for a in [*node.args.args, *node.args.kwonlyargs]}
    marks = [ast.unparse(d) for d in node.decorator_list]
    scope.is_property = any(m in ("property", "cached_property", "functools.cached_property") for m in marks)
    scope.is_fixture = any(m.split("(")[0] in ("pytest.fixture", "fixture") for m in marks)
    for part in ast.walk(node):
        if isinstance(part, ast.arg) and part.annotation:
            scope.names.setdefault(part.arg, []).append(("note", part.annotation))
        elif isinstance(part, ast.Assign):
            for target in part.targets:
                scope.learn(target, "value", part.value)
        elif isinstance(part, ast.AnnAssign):
            scope.learn(part.target, "note", part.annotation)
        elif isinstance(part, ast.NamedExpr):
            scope.learn(part.target, "value", part.value)
        elif isinstance(part, ast.For | ast.AsyncFor | ast.comprehension):
            scope.learn(part.target, "each", part.iter)
        elif isinstance(part, ast.withitem) and part.optional_vars:
            scope.learn(part.optional_vars, "enter", part.context_expr)
        elif isinstance(part, ast.Return | ast.Yield) and part.value:
            scope.results.append(part.value)
    return scope


class Types:
    """`find(module, dotted)` says what a name of a module is: ("func", key), ("class", key) or None."""

    def __init__(self, scopes: dict[str, Scope], classes: dict[str, ast.ClassDef], find, method, fixture):
        self.scopes, self.classes, self.find, self.method, self.fixture = scopes, classes, find, method, fixture
        self._attributes: dict[tuple[str, str], list[tuple[str, ast.AST, Scope]]] = {}
        for key, node in classes.items():
            where = Scope(key.split(":")[0], key)
            for part in node.body:
                if isinstance(part, ast.AnnAssign) and isinstance(part.target, ast.Name):
                    self._attributes.setdefault((key, part.target.id), []).append(("note", part.annotation, where))
        for scope in scopes.values():
            for name, how, node in scope.own:
                self._attributes.setdefault((scope.cls, name), []).append((how, node, scope))

    def note(self, node: ast.AST | None, scope: Scope):
        """The type that an annotation says."""
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, str):
                return None
            try:
                return self.note(ast.parse(node.value, mode="eval").body, scope)
            except SyntaxError:
                return None
        if isinstance(node, ast.BinOp):
            return self.note(node.left, scope) or self.note(node.right, scope)
        if isinstance(node, ast.Subscript):
            name = ast.unparse(node.value).split(".")[-1]
            inside = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            if name in ("Optional", "Union", "Annotated"):
                return self.note(inside[0], scope)
            if name in DICTS:
                return ("dict", self.note(inside[-1], scope))
            return ("many", self.note(inside[0], scope)) if name in MANY else OTHER
        if isinstance(node, ast.Name | ast.Attribute):
            name = ast.unparse(node)
            if name in PLAIN | MANY | DICTS:
                return OTHER
            if name == "Self":
                return ("one", scope.cls)
            found = self.find(scope.module, name)
            return ("one", found[1]) if found and found[0] == "class" else None
        return None

    def of(self, node: ast.AST, scope: Scope, deep: int = 0):
        """The type of an expression."""
        if deep > DEEP:
            return None
        if isinstance(node, ast.Name):
            return self._name(node.id, scope, deep + 1)
        if isinstance(node, ast.Attribute):
            owner = self.of(node.value, scope, deep + 1)
            return self._attribute(owner[1], node.attr, deep + 1) if owner and owner[0] == "one" else None
        if isinstance(node, ast.Call):
            return self._call(node, scope, deep + 1)
        if isinstance(node, ast.Await | ast.Starred):
            return self.of(node.value, scope, deep + 1)
        if isinstance(node, ast.Subscript):
            owner = self.of(node.value, scope, deep + 1)
            if not owner or owner[0] not in ("many", "dict"):
                return None
            return owner if isinstance(node.slice, ast.Slice) else owner[1]
        if isinstance(node, ast.BoolOp):
            return next((t for v in node.values if (t := self.of(v, scope, deep + 1))), None)
        if isinstance(node, ast.IfExp):
            return self.of(node.body, scope, deep + 1) or self.of(node.orelse, scope, deep + 1)
        if isinstance(node, ast.List | ast.Tuple | ast.Set):
            return ("many", self.of(node.elts[0], scope, deep + 1) if node.elts else None)
        if isinstance(node, ast.ListComp | ast.SetComp | ast.GeneratorExp):
            return ("many", self.of(node.elt, scope, deep + 1))
        if isinstance(node, ast.DictComp):
            return ("dict", self.of(node.value, scope, deep + 1))
        if isinstance(node, ast.Dict):
            return ("dict", self.of(node.values[0], scope, deep + 1) if node.values else None)
        return OTHER if isinstance(node, ast.Constant | ast.JoinedStr | ast.Compare) else None

    def _name(self, name: str, scope: Scope, deep: int):
        if name in ("self", "cls") and scope.cls:
            return ("one", scope.cls)
        for how, node in scope.names.get(name, []):
            found = self._learned(how, node, scope, deep)
            if found:
                return found
        if (key := self.fixture(scope, name)) and key in self.scopes:
            return self.result(key, deep)
        return None

    def _learned(self, how: str, node: ast.AST, scope: Scope, deep: int):
        if how == "note":
            return self.note(node, scope)
        found = self.of(node, scope, deep)
        if how == "each":
            return found[1] if found and found[0] == "many" else None
        if how == "enter" and found and found[0] == "one" and (key := self.method(found[1], "__enter__")):
            return self.result(key, deep) or found
        return found

    def _attribute(self, cls: str, name: str, deep: int):
        for how, node, scope in self._attributes.get((cls, name), []):
            if deep <= DEEP and (found := self._learned(how, node, scope, deep)):
                return found
        key = self.method(cls, name)
        if key and self.scopes[key].is_property:
            return self.result(key, deep)
        for base in self.classes[cls].bases if cls in self.classes and deep <= DEEP else []:
            parent = self.find(cls.split(":")[0], ast.unparse(base))
            if parent and parent[0] == "class" and (found := self._attribute(parent[1], name, deep + 1)):
                return found
        return None

    def result(self, key: str, deep: int = 0):
        scope = self.scopes[key]
        if scope.returns is not None:
            found = self.note(scope.returns, scope)
            return found[1] if found and found[0] == "many" and scope.is_fixture else found
        if deep > DEEP:
            return None
        return next((t for node in scope.results if (t := self.of(node, scope, deep + 1))), None)

    def target(self, node: ast.AST, scope: Scope, deep: int = 0) -> tuple[str, str] | None:
        """What a call runs: ("func", key), ("class", key), ("no", "") if it is surely not of this project."""
        if isinstance(node, ast.Name):
            if node.id == "cls" and scope.cls:
                return ("class", scope.cls)
            if found := self.find(scope.module, node.id):
                return found
        elif isinstance(node, ast.Attribute):
            if found := self.find(scope.module, ast.unparse(node)):
                return found
            if isinstance(node.value, ast.Call) and ast.unparse(node.value.func) == "super" and scope.cls:
                bases = self.classes[scope.cls].bases if scope.cls in self.classes else []
                parents = [self.find(scope.module, ast.unparse(b)) for b in bases]
                keys = [self.method(p[1], node.attr) for p in parents if p and p[0] == "class"]
                return next((("func", k) for k in keys if k), ("no", ""))
            owner = self.of(node.value, scope, deep + 1)
            if owner and owner[0] == "one":
                if key := self.method(owner[1], node.attr):
                    if not self.scopes[key].is_property:
                        return ("func", key)
                    owner = self.result(key, deep + 1)
                else:
                    owner = self._attribute(owner[1], node.attr, deep + 1)
                called = self.method(owner[1], "__call__") if owner and owner[0] == "one" else None
                return ("func", called) if called else ("no", "") if owner else None
            return ("no", "") if owner else None
        owner = self.of(node, scope, deep + 1)
        if owner and owner[0] == "one" and (key := self.method(owner[1], "__call__")):
            return ("func", key)
        return None

    def _call(self, node: ast.Call, scope: Scope, deep: int):
        name = node.func.id if isinstance(node.func, ast.Name) else ""
        found = self.target(node.func, scope, deep)
        if found and found[0] == "class":
            return ("one", found[1])
        if found and found[0] == "func":
            return self.result(found[1], deep)
        first = self.of(node.args[0], scope, deep) if node.args else None
        if name in SAME:
            return first if first and first[0] == "many" else ("many", None)
        if name in ("next", "min", "max"):
            return first[1] if first and first[0] == "many" else None
        if name in ("str", "int", "float", "bool", "len", "repr", "open", "sum", "round"):
            return OTHER
        if isinstance(node.func, ast.Attribute) and (owner := self.of(node.func.value, scope, deep)):
            if owner[0] == "dict":
                return ("many", owner[1]) if node.func.attr == "values" else owner[1]
            if owner[0] == "many" and node.func.attr in ("pop", "popleft"):
                return owner[1]
        return None
