"""Literal HTTP contracts and Express mounts. Endpoints are hints, never requests."""

from __future__ import annotations

import re
from collections import defaultdict

from . import contract
from .privacy import SECRET

METHODS = r"get|post|put|delete|patch|head|options"
_PATH = r"""['"\x60](/[^'"\x60\n]{0,200})(?=['"\x60])"""
_SERVER = re.compile(
    r"\b(app|router|server|api|fastify|blueprint|bp|Route|[a-z_$][\w$]{0,63}Router)"
    r"(?:\.|::)(" + METHODS + r")\s*\(\s*" + _PATH,
    re.IGNORECASE,
)
_FETCH = re.compile(
    r"\b(?:(?:api|http)(" + METHODS + r")|"
    r"(?:fetch|(?-i:fetch[A-Z][\w$]{0,48})|[\w$]{1,40}Fetch|axios|requests|client|apiClient|httpClient|http|ky|api)(?:\.("
    + METHODS
    + r"))?)\s*(?:<[^();]{1,220}>)?\s*\(\s*(?:([\w$]{1,64}\s*\()\s*)?(?:"
    + _PATH
    + r"|([\w$]{1,64})(?=\s*[,)]))",
    re.IGNORECASE,
)
_URL = re.compile(r"\bconst\s+([\w$]{1,64})\s*=\s*(?:[\w$]{1,64}\s*\(\s*)?" + _PATH)
_CONFIG = re.compile(r"(?:^|/)next\.config\.[cm]?[jt]s$")
_REWRITE = re.compile(
    r"""\bsource\s*:\s*['"\x60](/[\w/-]{1,120})/:(\w{1,32})\*['"\x60]\s*,\s*"""
    r"""destination\s*:\s*['"\x60](?:\$\{[\w$.]+\})?(/[\w/-]{1,120})?/:\2\*['"\x60]"""
)
_MOUNT = re.compile(r"""\b(?:app|server)\.use\(\s*['"](/[\w/-]*)['"]\s*,\s*([\w$]{1,80})\s*\)""")
_BINDING = re.compile(
    r"(?:let|const|var)\s+([\w$]{1,80}|\{[^{};]{1,240}\})\s*=\s*(?:\(?\s*await\s+){0,2}$"
)
_FIELD = re.compile(r"\b([a-zA-Z_$]\w{0,74})\??\.([a-zA-Z_$]\w{0,74})")
_JSON_VALUE = re.compile(r"\b([a-zA-Z_$]\w{0,74})\.json\s*\(\s*\)(?:\s*\)\s*\??\.([a-zA-Z_$]\w{0,74}))?")
_NEXT = re.compile(r"/route\.[jt]sx?$")


def normalized_route(path):
    path = path.split("?", 1)[0].split("#", 1)[0].rstrip("/") or "/"
    parts = []
    for value in path.split("/")[1:]:
        if not value:
            continue
        if (
            value.startswith((":", "{", "$" + "{", "[", "<"))
            or value.isdigit()
            or re.fullmatch(r"[0-9a-fA-F-]{12,}", value)
        ):
            value = "{}"
        if (
            not re.fullmatch(r"[\w._~-]{1,44}|\{\}", value)
            or SECRET.search(value)
            or re.search(r"[a-zA-Z0-9]{28,}", value)
        ):
            return ""
        parts.append(value)
    return "/" + "/".join(parts)


def _client_api(code, start):
    return re.search(r"(?:\bawait|\breturn|=)\s*$", code[max(0, start - 36) : start]) is not None


def _bind(body, key, reads, bindings):
    if body.startswith("{"):
        for item in body[1:-1].split(","):
            source, _, target = item.partition(":")
            source = source.strip()
            if source == "data":
                _bind(target.strip() or source, key, reads, bindings)
            elif re.fullmatch(r"[a-zA-Z_]\w{0,63}", source):
                reads[key].add(source)
    else:
        # The same local variable name can refer to different HTTP calls in
        # distinct functions. Do not attribute all of those reads to the last one.
        bindings[body] = key if bindings.get(body, key) == key else None


def http(path, code, exports, routes, calls, *, testing):
    """Read the argument of this call, and keep independent response shapes separate."""
    spans, next_path = [], ""
    facts = {}
    routers = set()
    if _CONFIG.search(path) and re.search(r"\brewrites\s*\(", code):
        rules = []
        for origin, _, dest in _REWRITE.findall(code):
            target = normalized_route(dest or "/")
            if normalized_route(origin) and target:
                rules.append([origin.rstrip("/"), target.rstrip("/")])
        # A conditional rewrite is evidence to check, never proof of a live proxy.
        if rules:
            facts["rewrites"] = rules[:32]
    for m in _SERVER.finditer(code):
        owner, method, raw = m.groups()
        if owner == "api" and _client_api(code, m.start()):
            continue
        route = normalized_route(raw)
        if route:
            endpoint = method.upper() + " " + route
            routes.add(endpoint)
            routers.add(owner)
            start = code.index("(", m.start(), m.end())
            stop = contract.close(code, start)
            if stop:
                spans.append((start, stop, endpoint))
    if _NEXT.search(path) and "/app/" in "/" + path:
        parts = ("/" + path).rsplit("/app/", 1)[1].split("/")[:-1]
        next_path = normalized_route(
            "/" + "/".join(p for p in parts if not re.fullmatch(r"\([^/]*\)", p))
        )
        if next_path:
            routes.update(
                name + " " + next_path for name in exports if name.lower() in METHODS.split("|")
            )
    if not testing:
        if len(routers) == 1:
            router = next(iter(routers))
            if router.lower().endswith("router") and not SECRET.search(router):
                facts["router"] = router
        mounts = [
            [child, prefix]
            for base, child in _MOUNT.findall(code)
            if (prefix := normalized_route(base)) and not SECRET.search(child)
        ]
        if mounts:
            facts["mounts"] = mounts[:64]
    reads = defaultdict(set)
    payloads = defaultdict(set)
    bindings = {}
    urls = None
    direct = set()
    for m in _FETCH.finditer(code):
        if m[0].lower().startswith("api.") and not _client_api(code, m.start()):
            continue
        raw = m[4]
        end = m.end()
        if m[5]:
            if urls is None:
                urls = defaultdict(set)
                for var, url in _URL.findall(code):
                    urls[var].add(url)
            if len(urls[m[5]]) != 1:
                continue
            raw = next(iter(urls[m[5]]))
            end -= 1
        if m[3]:
            end = contract.close(code, m.end(3) - 1)
            if end is None:
                continue
        if not m[5] and re.match(r"\s*\+", code[m.end() + 1 : m.end() + 25]):
            if not raw.endswith("/"):
                continue
            raw += "{}"
        route = normalized_route(raw)
        if not route:
            continue
        method = (m[1] or m[2] or contract.method_at(code, end)).upper()
        if method.lower() not in METHODS.split("|"):
            continue
        key = method + " " + route
        calls.add(key)
        if method in {"POST", "PATCH", "PUT", "DELETE"}:
            fields = contract.payload_keys(code, end, direct=bool(m[1] or m[2]))
            if fields:
                payloads[key].update(fields)
        if not (m[3] or m[5] or re.match(r"fetch[A-Z]", m[0])):
            direct.add(key)
        reads.setdefault(key, set())
        binding = _BINDING.search(code[max(0, m.start() - 260) : m.start()])
        if binding:
            _bind(binding[1], key, reads, bindings)
    if calls - direct:
        facts["possible_calls"] = sorted(calls - direct)[:80]
    if bindings:
        for match in _JSON_VALUE.finditer(code):
            key = bindings.get(match[1])
            if key and match[2]:
                reads[key].add(match[2])
            elif key and (binding := _BINDING.search(code[max(0, match.start() - 260) : match.start()])):
                _bind(binding[1], key, reads, bindings)
        for alias, field in _FIELD.findall(code):
            if bindings.get(alias) and field not in {"json", "then", "catch"}:
                reads[bindings[alias]].add(field)
    if reads:
        facts["call_fields"] = {
            k: sorted(f for f in fields if not SECRET.search(f))[:64]
            for k, fields in list(reads.items())[:80]
        }
    shapes = contract.response_shapes(code, routes, spans, next_path)
    if payloads:
        facts["sent_fields"] = {k: sorted(v)[:64] for k, v in list(payloads.items())[:80]}
    if routes and (requests := contract.request_reads(code, spans)):
        facts["request_reads"] = requests
    return facts, shapes


def possible_mount(meta, calls):
    """Before resolving app.use, only suggest inspecting a matching named segment."""
    owner = meta.get("router", "")
    stem = owner[:-6].lower().replace("_", "")
    if len(stem) < 3 or not calls:
        return None
    for raw in sorted(set(meta.get("routes", ())) | set(meta.get("lost_routes", ()))):
        method, local = raw.split(" ", 1)
        for call in sorted(calls):
            verb, path = call.split(" ", 1)
            if verb != method or not path.endswith(local.rstrip("/")):
                continue
            prefix = path[: len(path) - len(local.rstrip("/"))]
            segment = prefix.rsplit("/", 1)[-1].lower().replace("-", "").replace("_", "")
            if segment == stem:
                return call
    return None


def mount_map(graph, index):
    """Require an actual import edge as well as the registered router name."""
    mounted = defaultdict(set)
    for path, meta in index.items():
        for name, prefix in meta.get("mounts", ()):
            for spec, names in meta.get("bindings", {}).items():
                target = graph.resolver.resolve(path, spec)
                if target and name in names:
                    mounted[target, name].add(prefix)
            if meta.get("router") == name:
                mounted[path, name].add(prefix)
    return mounted


def rewrite_map(index):
    return {
        path.rpartition("/")[0]: meta["rewrites"] for path, meta in index.items() if meta.get("rewrites")
    }


def _through_proxy(graph, path, meta):
    if not graph.rewrites or not meta.get("calls"):
        return meta
    folder = path.rpartition("/")[0]
    while folder and folder not in graph.rewrites:
        folder = folder.rpartition("/")[0]
    rules = graph.rewrites.get(folder, ())
    possible = set()
    for call in meta["calls"]:
        method, url = call.split(" ", 1)
        for prefix, dest in rules:
            if url == prefix or url.startswith(prefix + "/"):
                target = dest + url[len(prefix) :] or "/"
                possible.add(method + " " + target)
    possible.difference_update(meta["calls"])
    if not possible:
        return meta
    possible = sorted(possible)[:80]
    return dict(
        meta,
        calls=meta["calls"] + possible,
        possible_calls=sorted(set(possible).union(meta.get("possible_calls", ()))),
    )


def scoped(graph, path, meta):
    """Bind relative routes at query time. Never persist another checkout's prefix."""
    meta = _through_proxy(graph, path, meta)
    router = meta.get("router")
    prefixes = graph.mounts.get((path, router)) if router else None
    if not prefixes:
        return meta

    def expand(raw):
        method, local = raw.split(" ", 1)
        for prefix in sorted(prefixes):
            full = (prefix.rstrip("/") + local).rstrip("/") or "/"
            yield method + " " + full

    result = dict(meta)
    for key in ("routes", "added_routes", "lost_routes"):
        if key in meta:
            result[key] = sorted({endpoint for raw in meta[key] for endpoint in expand(raw)})[:80]
    for key in ("shapes", "lost_fields", "request_reads", "lost_inputs"):
        if key in meta:
            result[key] = {
                endpoint: fields
                for raw, fields in meta[key].items()
                for endpoint in expand(raw)
                if endpoint in result.get("routes", ())
            }
    result.pop("router", None)
    return result
