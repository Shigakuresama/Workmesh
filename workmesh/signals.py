"""Conservative structural hints. The original text is never a return value."""

from __future__ import annotations

import json
import posixpath as posix
import re
from collections import defaultdict

from . import contract
from .lexer import lex
from .privacy import MAX_FILE, SECRET, digest
from .routes import http, normalized_route

__all__ = ["analyse", "delta", "imports_path", "normalized_route", "supported", "type_surface"]

SOURCE = frozenset(
    [
        "ts",
        "tsx",
        "mts",
        "cts",
        "js",
        "jsx",
        "mjs",
        "cjs",
        "py",
        "pyi",
        "rb",
        "rs",
        "go",
        "java",
        "cs",
        "kt",
        "kts",
        "swift",
        "sql",
        "php",
        "c",
        "h",
        "cc",
        "cpp",
        "hpp",
        "dart",
        "scala",
        "proto",
        "graphql",
        "gql",
        "vue",
        "svelte",
        "ex",
        "exs",
    ]
)
MANIFESTS = {"package.json", "go.mod", "Cargo.toml", "pyproject.toml", "requirements.txt", "Gemfile"}
WORDS = re.compile(r"\b[a-zA-Z_]\w{2,67}\b")
NAME = r"[A-Za-z_$][\w$]{0,79}"
DECL = re.compile(
    r"(?m)^[ \t]*(?:(?:export|default|public|protected|internal|final|static|declare|open|data|"
    r"pub|async|abstract|sealed|private|readonly)\s+)*"
    r"(function|class|interface|struct|enum|type|func|fn|fun|def|trait|record|message|protocol|"
    r"const|let|var|module)\s+(?:\([^()\n]{1,100}\)\s+)?(" + NAME + r")"
)
IMPORT = re.compile(
    r"""(?:\bfrom\s*|\b(?:import|require)\s*\(?\s*|\bexport\s+\*\s+from\s*)['"]([./@~\w-]{1,180})['"]"""
)
# Only identifiers tied to a concrete specifier may justify a broken import.
# The lexical pass has already removed comments and string contents other than
# short module/route arguments. Bounded groups avoid scanning an incomplete file.
_NAMED = re.compile(
    r"\b(import|export)\s+(?:type\s+)?(?:" + NAME + r"\s*,\s*)?"
    r"\{([^{};]{1,4096})\}\s*from\s*['\"]([./@~\w-]{1,180})['\"]"
)
_STAR = re.compile(
    r"\b(import|export)\s+(?:type\s+)?\*\s*(?:as\s+(" + NAME + r")\s+)?"
    r"from\s*['\"]([./@~\w-]{1,180})['\"]"
)
_DEFAULT = re.compile(
    r"""\bimport\s+(?:type\s+)?(?!from\b)[\w$]+\s*(?:,\s*\{[^{};]{1,4096}\}\s*)?"""
    r"""from\s*['"]([./@~\w-]{1,180})['"]"""
)
_BINDING = re.compile(r"(?:type\s+)?(" + NAME + r")(?:\s+as\s+(" + NAME + r"))?")
_MEMBER = re.compile(r"\b(" + NAME + r")\s*\??\.\s*(" + NAME + r")")
SQL = re.compile(
    r"(?i)\b(create(?:\s+or\s+replace)?|alter|drop)\s+(?:table|function|view|type|(?:unique\s+)?index)\s+"
    r"(?:concurrently\s+)?(?:only\s+)?"
    r'(?:if\s+(?:not\s+)?exists\s+)?(?:["\x60]?\w+["\x60]?\.)?["\x60]?(\w{2,64})'
)
TABLE = re.compile(
    r"""(?i)(?:\b(?:select\b[^;\n]{1,128}\bfrom|join|update|insert\s+into|delete\s+from)\s+|"""
    r"""\b(?:\w*(?:db|supabase|client|knex)|trx|tx)\.(?:from|table|rpc)\(\s*['"])(?:\w+\.)?["\x60]?(\w{2,64})"""
)
CALL_WORD = re.compile(r"\b([a-zA-Z_]\w{2,67})\s*\(")


COMMON = {
    "return",
    "async",
    "function",
    "const",
    "default",
    "public",
    "private",
    "static",
    "import",
    "export",
    "class",
    "extends",
    "string",
    "boolean",
    "number",
    "undefined",
    "response",
    "result",
    "data",
    "this",
    "await",
    "false",
    "true",
    "from",
    "null",
    "type",
    "interface",
    "None",
    "self",
    "void",
    "useState",
    "get",
    "set",
}


# A nested "fixtures" or "mock" directory can be a production feature. Match
# reserved test folders, explicit filenames and top-level test data instead.
TEST_FILE = re.compile(
    r"(?:^|/)(?i:test_)[^/]+\.|(?:[._-](?i:test)|[._](?i:spec))\.[^/]+$|(?:Tests?|Spec)\.(?:java|swift|kt|cs)$"
)
_TEST_DECLARATION = re.compile(
    # At each line start, consume horizontal indentation only. A run of
    # whitespace across lines would be rescanned in full at every newline.
    r"(?m)(?:^|[;{}])[ \t]*(?:(?:describe|it|test|suite|specify)(?:\.(?:concurrent|each|only|skip))*[ \t]*\("
    r"|@Test\b|\[(?:Test|Fact|Theory)\]|func\s+Test[A-Z])"
)
TEST_PATH = re.compile(
    r"(?i:(?:^|/)(?:__tests__|tests?|specs?|__fixtures__|__mocks__|testdata)/|"
    r"^(?:fixtures?|mocks?)/|[._-](?:fixture|mock)\.[^/]+$)|" + TEST_FILE.pattern
)


def supported(path):
    return posix.basename(path) in MANIFESTS or path.rsplit(".", 1)[-1].lower() in SOURCE


def _module(path):
    root, ext = posix.splitext(path)
    if ext.lstrip(".") in SOURCE:
        path = root
    return re.sub(r"/(?:index|__init__|mod)$", "", path)


def imports_path(source, imports, target):
    module = _module(target)
    for name in imports:
        if name.startswith(("./", "../")):
            if _module(posix.normpath(posix.join(posix.dirname(source), name))) == module:
                return True
        elif name.startswith(("@/", "~/")):
            if module == _module(name[2:]) or module.endswith("/" + _module(name[2:])):
                return True
        elif module == _module(name) or ("/" in name and module.endswith("/" + _module(name))):
            return True
    return False


def _bindings(code, plain, bindings, forwards):
    namespaces = {}
    for spec in _DEFAULT.findall(code):
        bindings[spec].add("default")
    for kind, names, spec in _NAMED.findall(code):
        for token in names.split(","):
            match = _BINDING.fullmatch(token.strip())
            if match:
                bindings[spec].add(match[1])
                if kind == "export":
                    forwards[spec][match[1]] = match[2] or match[1]
    for kind, alias, spec in _STAR.findall(code):
        if kind == "export" and not alias:
            forwards[spec]["*"] = "*"
        elif kind == "import" and alias:
            namespaces[alias] = spec
            bindings[spec]  # A namespace import alone does not use every export.
    if namespaces:
        for alias, field in _MEMBER.findall(plain):
            if alias in namespaces:
                bindings[namespaces[alias]].add(field)


def _packages(path, code):
    deps = {}
    partial = False
    if posix.basename(path) == "package.json":
        try:
            doc = json.loads(code)
        except (ValueError, RecursionError):
            return {}, True
        if not isinstance(doc, dict):
            return {}, True
        if doc:
            for category in (
                "dependencies",
                "devDependencies",
                "peerDependencies",
                "optionalDependencies",
            ):
                entries = doc.get(category, {})
                if not isinstance(entries, dict):
                    partial = True
                    continue
                for name, value in entries.items():
                    if re.fullmatch(r"[@\w./-]{1,100}", name) and not SECRET.search(name):
                        deps[name] = digest(value)[:16]
    else:
        for name, version in re.findall(
            r"""(?m)^\s*['"]?([\w./-]{2,100})\s*(?:[=<>~!^]+|\s+v)\s*['"]?([\d.][\w.*-]*)""", code
        ):
            if not SECRET.search(name):
                deps[name] = digest(version)[:16]
    return dict(list(deps.items())[:384]), partial or len(deps) > 384


def _definitions(code, exports, logic, path):
    js = path.endswith((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte"))
    module = js and bool(re.search(r"\b(?:import|export)\s", code))
    if js and (anonymous := re.search(r"\bexport\s+default\s+(class|function)\s*(?=[{(])", code)):
        kind = anonymous[1]
        header = contract.header(kind, code[anonymous.end() : anonymous.end() + 1400])
        exports["default"] = digest(kind, re.sub(r"\s+", "", header))[:16]
    for found in DECL.finditer(code):
        kind, name = found[1], found[2]
        if name in COMMON or SECRET.search(name):
            continue
        tail = code[found.end() : found.end() + 1400]
        if kind in ("const", "let", "var") and not (
            "export" in found[0] or "=>" in tail.split("\n", 1)[0] or "function" in tail[:55]
        ):
            continue
        header = contract.header(kind, tail)
        if not js or "export" in found[0].split() or (not module and not found[0][0].isspace()):
            public_name = "default" if "default" in found[0].split() else name
            exports[public_name] = digest(kind, re.sub(r"\s+", "", header))[:16]
        body = re.search(r"\{([^{}]{25,1200})\}", tail)
        if (
            body
            and kind in ("function", "fn", "fun", "func", "const")
            and body.start() <= len(header) + 8
        ):
            tokens = re.findall(r"\w+|[^\s\w]", body[1])
            if len(tokens) >= 11:
                logic.add(digest(" ".join(tokens))[:20])


MAX_TYPE_FILE = 1 << 20
TYPE_SOURCE = (".ts", ".mts", ".cts")
_TYPE_START = re.compile(
    r"(?m)^[ \t]*((?:export\s+)?(?:declare\s+)?(?:type|interface|enum|const|let|class|function|import|namespace))\b(?=\s)"
)
_PUBLIC_TYPE = re.compile(r"export\s+(?:declare\s+)?(type|interface|enum)\s+(" + NAME + r")\b")


def type_surface(path, data):
    """Deep queries only. Fingerprint large exported TS declarations; absence is never proof."""
    if not (path.endswith(TYPE_SOURCE) and MAX_FILE < len(data) <= MAX_TYPE_FILE) or b"\0" in data:
        return None
    plain, _, incomplete = lex(data.decode("utf-8", "replace"), path)
    if incomplete:
        return None
    starts = [m.start(1) for m in _TYPE_START.finditer(plain)]
    exports = {}
    for start, end in zip(starts, starts[1:] + [len(plain)]):
        m = _PUBLIC_TYPE.match(plain, start)
        if not m or SECRET.search(m[2]):
            continue
        chunk = plain[start:end]
        if any(chunk.count(a) != chunk.count(b) for a, b in (("{", "}"), ("[", "]"), ("(", ")"))):
            continue
        exports[m[2]] = digest(re.sub(r"\s+", "", chunk))[:16]
        if len(exports) == 384:
            break
    if exports:
        return {"exports": exports, "partial": True, "surface_only": True, "stamp": digest(data)}
    return None


def analyse(path, data):
    if not data or len(data) > MAX_FILE or b"\0" in data or not supported(path):
        return {}
    code = data.decode("utf-8", "replace")
    exports, logic, uses, imports, calls, routes = {}, set(), set(), set(), set(), set()
    responses, deps, packages, reads, tables, schema = set(), {}, set(), set(), set(), set()
    destructive = set()
    shapes, route_info = {}, {}
    bindings, forwards = defaultdict(set), defaultdict(dict)
    composed = set()
    partial = test_declaration = False
    if posix.basename(path) in MANIFESTS:
        deps, partial = _packages(path, code)
    else:
        if path.endswith((".py", ".pyi")):
            from .python_source import parse

            parsed = parse(code, path)
            if parsed is None:
                partial = True
            else:
                exports, imports, uses, logic, bindings, forwards, contracts, composed = parsed
                uses.difference_update(COMMON)
                routes, calls, tables, shapes, fields = contracts
                responses.update(key for keys in shapes.values() for key in keys)
                if fields:
                    route_info["call_fields"] = fields
                    reads.update(field for keys in fields.values() for field in keys)
            code = plain = ""
        else:
            plain, code, incomplete = lex(code, path)
            partial |= incomplete
            _definitions(plain, exports, logic, path)
            imports.update(IMPORT.findall(code))
            _bindings(code, plain, bindings, forwards)
            called = set(CALL_WORD.findall(plain))
            uses.update(
                x
                for x in WORDS.findall(plain)
                if x not in COMMON and (any(ch.isupper() for ch in x) or "_" in x or x in called)
            )
        for symbols in bindings.values():
            uses.update(symbols)
        for name in imports:
            if not name.startswith((".", "/", "~/", "@/")):
                packages.add("/".join(name.split("/")[: 2 if name.startswith("@") else 1]))
        if code:
            route_info, shapes = http(
                path, code, exports, routes, calls, testing=bool(TEST_PATH.search(path))
            )
            responses.update(key for fields in shapes.values() for key in fields)
        reads.update(
            re.findall(
                r"\b(?:data|response|result|json|item|body|order|payload)\??\.(" + NAME + ")", plain
            )
        )
        if not TEST_PATH.search(path) and (path.endswith(".sql") or "migrat" in path.lower()):
            for match in SQL.finditer(code):
                table = match[2].lower()
                statement = code[match.end() : match.end() + 700].split(";", 1)[0]
                if re.search(r"\bindex\s", match[0], re.IGNORECASE):
                    target = re.match(
                        r"\s+on\s+(?:only\s+)?(?:\w+\.)?(\w{2,64})", statement, re.IGNORECASE
                    )
                    if target:
                        schema.add(target[1].lower())
                    continue
                schema.add(table)
                if match[1].lower() == "drop" or (
                    match[1].lower() == "alter"
                    and re.search(
                        r"\b(?:drop(?!\s+not\s+null)|rename|alter\s+(?:column\s+)?\w+\s+(?:set\s+not\s+null|type))\b",
                        statement,
                        re.IGNORECASE,
                    )
                ):
                    destructive.add(table)
        if TEST_PATH.search(path):
            if not TEST_FILE.search(path):
                test_declaration = bool(_TEST_DECLARATION.search(plain)) or (
                    path.endswith(".py") and any(name.startswith(("test_", "Test")) for name in exports)
                )
            routes.clear()
            logic.clear()
        tables.update(x.lower() for x in TABLE.findall(code))
    sets = {
        "logic": logic,
        "imports": imports,
        "packages": packages,
        "uses": uses,
        "routes": routes,
        "calls": calls,
        "responses": responses,
        "reads": reads,
        "schema": schema,
        "tables": tables,
        "destructive": destructive,
    }
    output = {
        "stamp": digest(data),
        "exports": dict(
            sorted((k, v) for k, v in exports.items() if len(k) <= 80 and not SECRET.search(k))[:128]
        ),
        "deps": deps,
    }
    if test_declaration:
        output["test_declaration"] = True
    mentions_limited = False
    for name, group in sets.items():
        cap = 250 if name == "uses" else 80
        output[name] = sorted(x for x in group if 0 < len(x) <= 190 and not SECRET.search(x))[:cap]
        if name == "uses":
            mentions_limited = len(group) > cap
        else:
            partial |= len(group) > cap
    output.update(route_info)
    if shapes:
        output["shapes"] = {r: shapes[r] for r in output["routes"] if r in shapes}
    for field, collection in (("bindings", bindings), ("forwards", forwards)):
        rows = {}
        remaining = 384
        for spec in output["imports"]:
            if spec not in collection:
                continue
            symbols = collection[spec]
            if len(symbols) > remaining:
                partial = True
                continue
            remaining -= len(symbols)
            safe = sorted(s for s in symbols if len(s) <= 80 and not SECRET.search(s))
            rows[spec] = (
                safe
                if field == "bindings"
                else {
                    s: symbols[s]
                    for s in safe
                    if len(symbols[s]) <= 80 and not SECRET.search(symbols[s])
                }
            )
        if rows:
            output[field] = rows
    if composed:
        # Indices refer only to already sanitized, bounded module paths.
        by_name = {name: i for i, name in enumerate(output["imports"])}
        pairs = [[by_name[a], by_name[b]] for a, b in sorted(composed) if a in by_name and b in by_name]
        if pairs:
            output["composed"] = pairs[:32]
    if mentions_limited and not partial and len(exports) <= 128:
        output["only_mentions_limited"] = True
    output["partial"] = partial or mentions_limited or len(exports) > 128
    return output


def delta(current, original):
    """Only signatures, route patterns and field identifiers survive the diff."""
    result = dict(current)
    incomplete = any(
        m.get("partial") and not m.get("only_mentions_limited") for m in (current, original)
    )
    if incomplete:
        # A missing name in a truncated index or an unfinished parse is not negative evidence.
        result["partial"] = True
    before, after = original.get("exports", {}), current.get("exports", {})
    result["changed"] = sorted(n for n in before.keys() & after.keys() if before[n] != after[n])
    forwarded = {n for mapping in current.get("forwards", {}).values() for n in mapping.values()}
    result["removed"] = sorted(before.keys() - after.keys() - forwarded)
    if original.get("router") and not current.get("router"):
        result["router"] = original["router"]
    result["added"] = sorted(after.keys() - before.keys())
    for field in ("responses", "routes"):
        result["lost_" + field] = sorted(set(original.get(field, [])) - set(current.get(field, [])))
    if not incomplete:
        for shape, difference in (("shapes", "lost_fields"), ("request_reads", "lost_inputs")):
            now = current.get(shape, {})
            result[difference] = {
                route: sorted(set(fields) - set(now[route]))
                for route, fields in original.get(shape, {}).items()
                if route in now and set(fields) - set(now[route])
            }
    result["added_routes"] = sorted(set(current.get("routes", ())) - set(original.get("routes", ())))
    old, new = original.get("deps", {}), current.get("deps", {})
    result["changed_deps"] = sorted(n for n in old.keys() | new.keys() if old.get(n) != new.get(n))
    result["removed_deps"] = sorted(old.keys() - new.keys())
    if incomplete:
        for key in ("removed", "added", "lost_responses", "lost_routes", "added_routes", "removed_deps"):
            result[key] = []
        result["changed_deps"] = sorted(n for n in old.keys() & new.keys() if old[n] != new[n])
    return result
