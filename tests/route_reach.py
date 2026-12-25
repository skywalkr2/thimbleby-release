"""Which routes wait on something outside the app: read from the source, by following each route's calls to the
functions that open a mailbox, ask an AI service, reach the web or read a document. Used by `tests/test_long_calls.py`.

A call is followed by its name through the imports, to the module function or the class method it names, so a call the
source hides (a function passed as a value) is not seen; a route found is always one that can wait."""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
#: The functions that wait on something outside, and the calls on an object that do.
OUTSIDE = {
    "engine.connectors.mailbox:_open",
    "engine.channels:call_channel",
    "engine.net:WebClient.__init__",
    "engine.ai.smoke:smoke_test",
    "engine.handed_file:read_whole",
    "engine.pack_install:download",
}
OUTSIDE_CALLS = ("imaplib.IMAP4_SSL", "smtplib.SMTP", "smtplib.SMTP_SSL", ".connector_context", ".sign_in_token")
#: What the names the routes are built with stand for.
KNOWN = {"worker": "engine.worker:Worker"}


class Reach:
    def __init__(self) -> None:
        self.functions: dict[str, ast.AST] = {}
        self.imports: dict[str, dict[str, tuple[str, str | None]]] = {}
        for path in [*ROOT.glob("engine/**/*.py"), *ROOT.glob("api/**/*.py")]:
            module = ".".join(path.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__")
            tree = ast.parse(path.read_text("utf-8"))
            self.imports[module] = self._imports(tree)
            self._index(module, tree, "")
        self.outside = self._outside()

    @staticmethod
    def _imports(tree: ast.AST) -> dict[str, tuple[str, str | None]]:
        found: dict[str, tuple[str, str | None]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                found.update({a.asname or a.name: (node.module, a.name) for a in node.names})
        return found

    def _index(self, module: str, node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, FUNCTIONS):
                self.functions[f"{module}:{prefix}{child.name}"] = child
            if isinstance(child, (*FUNCTIONS, ast.ClassDef)):
                self._index(module, child, f"{prefix}{child.name}.")
            elif not isinstance(child, ast.expr):
                self._index(module, child, prefix)

    def _named(self, module: str, name: str) -> str | None:
        """The function or class an imported name is, through a module that only passes it on."""
        for _ in range(4):
            for found in (f"{module}:{name}", f"{module}:{name}.__init__"):
                if found in self.functions:
                    return found
            if name not in self.imports.get(module, {}):
                return None
            module, passed = self.imports[module][name]
            name = passed or ""
        return None

    def _target(self, module: str, scope: str, call: ast.Call, made: dict[str, str]) -> str | None:
        func = call.func
        if isinstance(func, ast.Name):
            parts = scope.split(".")
            for depth in range(len(parts), -1, -1):
                found = f"{module}:{'.'.join([*parts[:depth], func.id])}"
                if found in self.functions:
                    return found
            return self._named(module, func.id)
        if not isinstance(func, ast.Attribute):
            return None
        owner: str | None = None
        if isinstance(func.value, ast.Name):
            name = func.value.id
            if name == "self":
                owner = f"{module}:{scope.split('.')[0]}"
            elif name in made or name in KNOWN:
                owner = made.get(name) or KNOWN[name]
            elif name in self.imports[module]:
                source, inner = self.imports[module][name]
                return self._named(f"{source}.{inner}", func.attr)
        elif isinstance(func.value, ast.Call):
            built = self._target(module, scope, func.value, made)
            owner = built.removesuffix(".__init__") if built and built.endswith(".__init__") else None
        found = f"{owner}.{func.attr}"
        return found if owner and found in self.functions else None

    def _outside(self) -> set[str]:
        missing = OUTSIDE - set(self.functions)
        assert not missing, f"renamed or gone, so nothing is found through them: {missing}"
        callers: dict[str, set[str]] = defaultdict(set)
        found = set(OUTSIDE)
        for name, node in self.functions.items():
            module, scope = name.split(":")
            own, look = [], list(ast.iter_child_nodes(node))
            while look:
                one = look.pop()
                if not isinstance(one, (*FUNCTIONS, ast.ClassDef)):
                    own.append(one)
                    look.extend(ast.iter_child_nodes(one))
            made: dict[str, str] = {}
            for one in own:
                if (
                    isinstance(one, ast.Assign)
                    and isinstance(one.value, ast.Call)
                    and isinstance(one.targets[0], ast.Name)
                ):
                    built = self._target(module, scope, one.value, {})
                    if built and built.endswith(".__init__"):
                        made[one.targets[0].id] = built.removesuffix(".__init__")
            for one in own:
                if isinstance(one, ast.Call):
                    if target := self._target(module, scope, one, made):
                        callers[target].add(name)
                    elif ast.unparse(one.func).endswith(OUTSIDE_CALLS):
                        found.add(name)
        look_at = list(found)
        while look_at:
            for caller in callers[look_at.pop()] - found:
                found.add(caller)
                look_at.append(caller)
        return found


def routes(reach: Reach) -> dict[tuple[str, str], tuple[bool, bool]]:
    """Each route by its method and its path (`acts/{}/send`): whether it reaches something outside, and whether it is
    marked `waits_outside`."""
    found = {}
    for name, node in reach.functions.items():
        if not name.startswith("api."):
            continue
        marked = any(isinstance(d, ast.Name) and d.id == "waits_outside" for d in node.decorator_list)
        for d in node.decorator_list:
            if (
                isinstance(d, ast.Call)
                and isinstance(d.func, ast.Attribute)
                and d.func.attr in ("get", "post", "put", "delete")
                and d.args
                and isinstance(d.args[0], ast.Constant)
            ):
                path = "/".join("{}" if p.startswith("{") else p for p in str(d.args[0].value).strip("/").split("/"))
                found[(d.func.attr.upper(), path)] = (name in reach.outside, marked)
    return found
