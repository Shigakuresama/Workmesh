"""Small, bounded structural readers for already tokenized source."""

from __future__ import annotations

import re

from .privacy import SECRET

_PAIRS = {"(": ")", "[": "]", "{": "}"}
_MARKS = re.compile(r"""['"\x60()\[\]{},]""")
_RETURN = re.compile(
    r"\b(?:res|reply|response|Response|NextResponse)(?:\.status\([^()]{1,96}\))?\.(?:json|send)\s*\(\s*"
)
_KEY = re.compile(r"""^\s*['"]?([A-Za-z_]\w{0,62})['"]?\s*(?::|$)""")
_HANDLER = re.compile(r"\bfunction\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s*\(")


def close(code, start, *, stop=None, commas=None):
    """Find a matching closer, ignoring literal arguments and nested separators."""
    if start >= len(code) or code[start] not in _PAIRS:
        return None
    pending = [_PAIRS[code[start]]]
    quote = ""
    for m in _MARKS.finditer(code, start + 1, min(stop or len(code), start + 16384)):
        mark = m[0]
        if quote:
            if mark == quote:
                quote = ""
        elif mark in {"'", '"', "\x60"}:
            quote = mark
        elif mark in _PAIRS:
            pending.append(_PAIRS[mark])
        elif mark == ",":
            if len(pending) == 1 and commas is not None:
                commas.append(m.start())
        elif mark != pending.pop():
            return None
        elif not pending:
            return m.start()
    return None


def _class_header(tail):
    """Hash member signatures and ignore the implementation inside each method."""
    start = tail.find("{", 0, 220)
    if start < 0:
        return tail.split("\n", 1)[0]
    parts = [tail[:start]]
    pos = start + 1
    for _ in range(80):
        match = re.search(r"[;{}(]", tail[pos:])
        if not match or match[0] == "}":
            break
        boundary = pos + match.start()
        if match[0] == ";":
            pos = boundary + 1
            continue
        end = close(tail, boundary)
        if end is None:
            break
        if match[0] == "(":
            name_start = max(pos, tail.rfind("\n", pos, boundary) + 1)
            signature = tail[name_start : end + 1]
            if not re.search(r"\bprivate\b|#\w+|=", tail[name_start:boundary]):
                parts.append(signature)
                parts.append(re.split(r"[;{\n}]", tail[end + 1 :], maxsplit=1)[0])
        pos = end + 1
    return "|".join(parts)


def header(kind, tail):
    """Fingerprint parameters across newlines without incorporating the function body."""
    if kind == "class":
        return _class_header(tail)
    line = tail.split("\n", 1)[0]
    if kind in {"interface", "type", "enum", "struct", "message", "record"}:
        start = tail.find("{", 0, 220)
        if start != -1 and not re.search(r";|\n\s*(?:export|const|function)\b", tail[:start]):
            end = close(tail, start)
            if end is not None:
                return tail[: end + 1]
        return line.split(";", 1)[0]
    if kind in {"function", "fn", "fun", "func", "def", "const"}:
        start = tail.find("(", 0, 180)
        if start != -1 and not re.search(r"[;{\n]|=>", tail[:start]):
            end = close(tail, start)
            if end is not None:
                return tail[: end + 1] + re.split(r"=>|[{\n;]", tail[end + 1 :], maxsplit=1)[0]
    return re.split(r"=>|[{\n;]", line, maxsplit=1)[0]


def _object_keys(code, start):
    marks = []
    end = close(code, start, commas=marks)
    if end is None or code[start] != "{":
        return None
    keys = set()
    pos = start + 1
    for mark in [*marks, end]:
        field = code[pos:mark].strip()
        pos = mark + 1
        if field:
            match = _KEY.match(field)
            if not match:  # computed property, spread, or an incomplete object
                return None
            if not SECRET.search(match[1]):
                keys.add(match[1])
    return keys


def _handler_body(code, end):
    """Find the opening brace after arguments, skipping generic return types."""
    depth = 0
    for token in re.compile(r"<|(?<!=)>|[{;]").finditer(code, end + 1, end + 512):
        if token[0] == "<":
            depth += 1
        elif token[0] == ">":
            depth = max(0, depth - 1)
        elif not depth:
            return token.start() if token[0] == "{" else -1
    return -1


def response_shapes(code, routes, spans, next_path):
    """Associate negative evidence only with fully understood response literals."""
    if not routes:
        return {}
    if next_path:
        for match in _HANDLER.finditer(code):
            end = close(code, match.end() - 1)
            if end is None:
                continue
            start = _handler_body(code, end)
            if start >= 0 and (stop := close(code, start)) is not None:
                spans.append((start, stop, match[1] + " " + next_path))
    shapes, unknown = {}, set()
    for response in _RETURN.finditer(code):
        route = next((r for a, b, r in spans if a < response.start() < b), None)
        if not route and not next_path and len(routes) == 1:
            route = next(iter(routes))
        if not route or route not in routes:
            continue
        fields = _object_keys(code, response.end())
        if fields is None:
            unknown.add(route)
        else:
            shapes.setdefault(route, set()).update(fields)
    return {r: sorted(v) for r, v in shapes.items() if r not in unknown and len(v) <= 80}


_REQUEST = re.compile(r"\b(?:req|request)\.body\??\.([A-Za-z_]\w{0,62})")
_PAYLOAD = re.compile(r"\bbody\s*:\s*(?:JSON\.stringify\s*\(\s*)?(?=\{)")


def request_reads(code, spans):
    """Read literal body accesses only inside the relevant handler."""
    found = {}
    for start, end, route in spans[:80]:
        if route.startswith(("POST ", "PATCH ", "PUT ", "DELETE ")):
            keys = {m[1] for m in _REQUEST.finditer(code, start, end) if not SECRET.search(m[1])}
            if 0 < len(keys) <= 64:
                found[route] = sorted(keys)
    return found


def payload_keys(code, end, direct):
    """Top-level keys of the literal argument or fetch body. Never include field values."""
    option = re.match(r"\s*,\s*\{", code[end + 1 : end + 129])
    if not option:
        return set()
    start = end + option.end()
    if not direct:
        stop = close(code, start)
        match = _PAYLOAD.search(code, start, stop) if stop else None
        if not match:
            return set()
        start = match.end()
    return _object_keys(code, start) or set()


def method_at(code, end):
    """An options literal belongs to this call only. Never borrow the following method."""
    rest = code[end + 1 : end + 1025]
    option = re.match(r"\s*,\s*\{", rest)
    if option:
        stop = close(rest, option.end() - 1)
        if stop is not None:
            match = re.search(r"""\bmethod\s*:\s*['"]([A-Za-z]+)['"]""", rest[:stop])
            if match:
                return match[1].upper()
            if re.search(r"\bmethod\b|\.\.\.", rest[:stop]):
                return ""
        else:
            return ""
    return "GET"
