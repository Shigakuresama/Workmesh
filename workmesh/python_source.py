"""Parse Python syntax only, without importing the project or evaluating expressions."""

from __future__ import annotations

import ast
import posixpath as posix
import re
import warnings
from collections import defaultdict

from .privacy import SECRET, digest
from .routes import METHODS, normalized_route

_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
_VERBS = METHODS.split("|")


def _literal(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return ""


def _identifier(name):
    return name and re.fullmatch(r"[a-zA-Z_]\w{0,63}", name) and not SECRET.search(name)


def _endpoint(call, server):
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute) or not call.args:
        return []
    owner = getattr(call.func.value, "id", None)
    allowed = (
        {"app", "router", "server", "api", "blueprint", "bp"}
        if server
        else {"requests", "client", "http", "httpx"}
    )
    raw = _literal(call.args[0])
    if owner not in allowed or not raw.startswith("/"):
        return []
    route = normalized_route(raw)
    names = [call.func.attr.lower()]
    if server and names == ["route"]:
        methods = next((kw.value for kw in call.keywords if kw.arg == "methods"), None)
        if methods is None:
            names = ["get"]
        else:
            names = [_literal(item).lower() for item in getattr(methods, "elts", ())]
    return [method.upper() + " " + route for method in names if method in _VERBS and route]


def _fields(node):
    if isinstance(node, ast.Tuple) and node.elts:
        node = node.elts[0]
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") in {"jsonify", "JSONResponse"}:
        if node.args:
            node = node.args[0]
        elif node.func.id == "jsonify" and all(_identifier(k.arg) for k in node.keywords):
            return {k.arg for k in node.keywords}
        else:
            node = next((k.value for k in node.keywords if k.arg == "content"), None)
    if isinstance(node, ast.Dict) and all(_identifier(_literal(k)) for k in node.keys):
        return {_literal(k) for k in node.keys}
    return None


def _source(node, aliases):
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "json":
        node = node.func.value
    if isinstance(node, ast.Name):
        return aliases.get(node.id)
    endpoints = _endpoint(node, False)
    return endpoints[0] if endpoints else None


def _http(tree):
    routes, calls, tables = set(), set(), set()
    shapes, reads = defaultdict(set), defaultdict(set)
    unknown = set()
    scopes = [tree]
    while scopes:
        scope = scopes.pop()
        endpoints = set()
        for decorator in getattr(scope, "decorator_list", ()):
            endpoints.update(_endpoint(decorator, True))
        routes.update(endpoints)
        queue = list(reversed(scope.body))
        aliases = {}
        while queue:
            node = queue.pop()
            if isinstance(node, (*_FUNCTION, ast.ClassDef)):
                scopes.append(node)
                continue
            if isinstance(node, ast.Return) and endpoints:
                fields = _fields(node.value)
                for key in endpoints:
                    if fields is None:
                        unknown.add(key)
                    else:
                        shapes[key].update(fields)
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name):
                        aliases[target.id] = _source(node.value, aliases)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
                calls.update(_endpoint(node, False))
                arg = _literal(node.args[0])
                if node.func.attr in ("table", "from_", "rpc") and _identifier(arg):
                    tables.add(arg.lower())
                if (
                    node.func.attr == "get"
                    and _identifier(arg)
                    and (key := _source(node.func.value, aliases))
                ):
                    reads[key].add(arg)
            if isinstance(node, ast.Subscript):
                field = _literal(node.slice)
                if _identifier(field) and (key := _source(node.value, aliases)):
                    reads[key].add(field)
            if (
                isinstance(node, ast.Attribute)
                and _identifier(node.attr)
                and node.attr != "json"
                and (key := _source(node.value, aliases))
            ):
                reads[key].add(node.attr)
            queue.extend(reversed(list(ast.iter_child_nodes(node))))
    shapes = {
        key: sorted(names) for key, names in shapes.items() if key not in unknown and len(names) <= 80
    }
    fields = {key: sorted(reads[key])[:64] for key in sorted(calls)[:80]}
    return routes, calls, tables, shapes, fields


def parse(code, path):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        return None
    exports, imports, uses, logic = {}, set(), set(), set()
    bindings, forwards = defaultdict(set), defaultdict(dict)
    modules = {}
    from_names = {}
    public = set(tree.body)
    package = path.endswith(("__init__.py", "__init__.pyi"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            rel = (("../" * (node.level - 1)) or "./") if node.level else ""
            spec = rel + (node.module or "").replace(".", "/")
            imports.add(spec)
            for item in node.names:
                if node in public and package and node.module:
                    forwards[spec][item.name] = item.asname or item.name
                if item.name == "*":
                    continue
                bindings[spec].add(item.name)
                uses.add(item.name)
                sub = posix.join(spec, item.name)
                local = item.asname or item.name
                modules[local] = sub
                from_names[local] = (spec, item.name)
                if not node.module:
                    imports.add(sub)
                    if node in public and package:
                        # A package can expose a namespace without re-exporting any bare member.
                        forwards[sub]["*as"] = local
        elif isinstance(node, ast.Import):
            for item in node.names:
                spec = item.name.replace(".", "/")
                imports.add(spec)
                modules[item.asname or item.name] = spec

    def imported_call(node):
        if isinstance(node, ast.Await):
            node = node.value
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                return from_names.get(node.func.id, (None,))[0]
            if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                return modules.get(node.func.value.id)
        return None

    composed = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and len(composed) < 32 and (outer := imported_call(node)):
            for arg in node.args[:8]:
                if (inner := imported_call(arg)) and inner != outer:
                    composed.add((inner, outer))
        if node in public and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            exports[node.name] = digest(
                ast.dump(node.args), ast.dump(node.returns) if node.returns else ""
            )[:16]
            # Compare nontrivial bodies, excluding the function's name, location and docstring.
            body = node.body[1:] if ast.get_docstring(node) is not None else node.body
            if body and (node.end_lineno or node.lineno) - node.lineno <= 50:
                tree_body = ast.Module(body=body, type_ignores=[])
                if sum(1 for _ in ast.walk(tree_body)) >= 12:
                    logic.add(digest(ast.dump(tree_body))[:20])
        elif node in public and isinstance(node, ast.ClassDef):
            fields = [ast.dump(f) for f in node.body if isinstance(f, ast.AnnAssign)]
            methods = [
                (f.name, ast.dump(f.args))
                for f in node.body
                if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and not f.name.startswith("_")
            ]
            exports[node.name] = digest(*fields, methods)[:16]
        elif isinstance(node, ast.Name):
            uses.add(node.id)
        elif isinstance(node, ast.Attribute):
            base, attrs = node.value, []
            while isinstance(base, ast.Attribute) and len(attrs) < 12:
                attrs.append(base.attr)
                base = base.value
            if isinstance(base, ast.Name):
                # Track a qualified member separately from an unqualified import.
                # Both "from pkg import api as a" and "import pkg as p" may use api.f.
                if not attrs and base.id in from_names:
                    parent, symbol = from_names[base.id]
                    bindings[parent].add(symbol + "." + node.attr)
                elif len(attrs) == 1 and base.id in modules:
                    bindings[modules[base.id]].add(attrs[0] + "." + node.attr)
                spec = modules.get(".".join([base.id, *reversed(attrs)]))
                if spec:
                    imports.add(spec)
                    bindings[spec].add(node.attr)

    return exports, imports, uses, logic, bindings, forwards, _http(tree), composed
