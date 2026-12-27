"""Resolve local modules against a finite manifest. Never load project plugins or scripts."""

from __future__ import annotations

import json
import posixpath as path
import re
from collections import defaultdict
from itertools import combinations

from .routes import mount_map, rewrite_map
from .signals import TEST_FILE, _module

_JSONC_TOKEN = re.compile(
    r'"(?:[^"\\]|\\.)*(?:"|$)|(?P<comment>/\*.*?(?:\*/|$)|//[^\r\n]*)',
    re.DOTALL,
)
JS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte")
PY = (".py", ".pyi")
CONFIG = re.compile(r"(?:[jt]sconfig(?:\.[\w.-]+)?|package)\.json$")
_JS_EXT = {
    ".js": (".ts", ".tsx", ".d.ts", ".js", ".jsx"),
    ".jsx": (".tsx", ".d.ts", ".jsx"),
    ".mjs": (".mts", ".d.mts", ".mjs"),
    ".cjs": (".cts", ".d.cts", ".cjs"),
}


def config_data(raw):
    """Allow line/block comments and trailing commas only outside JSON strings."""
    source = raw.decode("utf-8-sig")
    chunks, end = [], 0
    for token in _JSONC_TOKEN.finditer(source):
        chunks.append(source[end : token.start()])
        chunks.append(" " if token["comment"] else token[0])
        end = token.end()
    chunks.append(source[end:])
    source = re.sub(
        r'"(?:[^"\\]|\\.)*"|,\s*(?=[}\]])', lambda m: m[0] if m[0][0] == '"' else "", "".join(chunks)
    )
    result = json.loads(source)
    if not isinstance(result, dict):
        raise TypeError("Invalid configuration")
    return result


def _join(root, value):
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 500
        or value.startswith("/")
        or "\\" in value
    ):
        return None
    target = path.normpath(path.join(root, value))
    if target == ".." or target.startswith("../"):
        return None
    return "" if target == "." else target


def _mapping(table, name):
    """Exact matches win, then the longest prefix before a single wildcard."""
    if name in table:
        return table[name], ""
    best, winner = (-1, -1), (None, "")
    for pattern, candidate in table.items():
        if pattern.count("*") != 1:
            continue
        prefix, suffix = pattern.split("*")
        if len(name) < len(pattern) - 1 or not name.startswith(prefix) or not name.endswith(suffix):
            continue
        weight = (len(prefix), len(suffix))
        if weight > best:
            best, winner = weight, (candidate, name[len(prefix) : len(name) - len(suffix)])
    return winner


def _destinations(value, depth=0):
    """Static export targets. Distinct conditional destinations remain ambiguous."""
    if depth > 5:
        return
    if isinstance(value, str) and value.startswith("./"):
        yield value
    elif isinstance(value, (dict, list)):
        items = value.values() if isinstance(value, dict) else value
        for item in items:
            yield from _destinations(item, depth + 1)


class Resolver:
    def __init__(self, files, documents=None):
        self.files = set(files)
        self.docs = documents or {}
        self.options = {}
        self.packages = defaultdict(list)
        self.incomplete = False
        self.ambiguous = set()
        self._resolved = {}
        self._by_folder = {}
        self.unresolved = set()
        self.suffixes = defaultdict(list)
        for name in self.files:
            if name.endswith(JS + PY):
                self.suffixes[path.basename(_module(name))].append(name)
        for p, data in self.docs.items():
            if path.basename(p) == "package.json":
                package = data.get("name")
                if isinstance(package, str) and re.fullmatch(r"(?:@[\w.-]+/)?[\w.-]+", package):
                    self.packages[package].append((path.dirname(p), data))
        for p in self.docs:
            if path.basename(p) in ("tsconfig.json", "jsconfig.json"):
                self._options(p)

    def _options(self, name, stack=()):
        if name in self.options:
            return self.options[name]
        if name in stack or len(stack) >= 8:
            self.incomplete = True
            return {}
        settings = self.docs[name]
        root = path.dirname(name)
        result = {}
        parents = settings.get("extends", [])
        if not isinstance(parents, list):
            parents = [parents]
        if len(parents) > 8:
            self.incomplete = True
        for parent in parents[:8]:
            target = _join(root, parent)
            if target is not None and parent.startswith("."):
                for candidate in (target, target + ".json", path.join(target, "tsconfig.json")):
                    if candidate in self.docs and path.basename(candidate) != "package.json":
                        result.update(self._options(candidate, stack + (name,)))
                        break
                else:
                    self.incomplete = True
            else:
                self.incomplete = True
        options = settings.get("compilerOptions", {})
        if not isinstance(options, dict):
            self.incomplete, options = True, {}
        for key in ("rootDir", "outDir", "baseUrl"):
            if key in options:
                resolved = _join(root, options[key])
                if resolved is not None:
                    result[key] = resolved
                else:
                    self.incomplete = True
        if "paths" in options:
            aliases = options["paths"]
            if isinstance(aliases, dict) and len(aliases) <= 256:
                result["paths"] = aliases
                result["origin"] = root
            else:
                self.incomplete = True
        self.options[name] = result
        return result

    def _nearest(self, folder):
        while True:
            for config in ("tsconfig.json", "jsconfig.json"):
                p = path.join(folder, config)
                if p in self.options:
                    return self.options[p]
            if not folder:
                return {}
            folder = path.dirname(folder)

    def _find(self, name, python=False):
        if name is None:
            return None
        base, ext = path.splitext(name)
        if not python and ext in _JS_EXT:
            for suffix in _JS_EXT[ext]:
                if base + suffix in self.files:
                    return base + suffix
        if name in self.files and name.endswith(PY if python else JS):
            return name
        for stem in (name, path.join(name, "__init__" if python else "index")):
            for suffix in PY if python else JS:
                if stem + suffix in self.files:
                    return stem + suffix
        return None

    def _unique(self, candidates, folder, spec):
        matches = set(candidates) - {None}
        if len(matches) == 1:
            return next(iter(matches))
        if len(matches) > 1:
            self.ambiguous.add((folder, spec))
        return None

    def _package(self, folder, spec, matches, subpath):
        if len(matches) != 1:
            self.ambiguous.add((folder, spec))
            return None
        root, doc = matches[0]
        if "exports" in doc:
            table = doc["exports"]
            if not isinstance(table, dict) or not any(key.startswith(".") for key in table):
                table = {".": table}
            exports, capture = _mapping(table, "./" + subpath if subpath else ".")
        else:
            entry = doc.get("module") or doc.get("main") or doc.get("types") or "index"
            if not isinstance(entry, str):
                self.incomplete = True
                return None
            exports, capture = "./" + (subpath or entry), ""
        options = self.options.get(path.join(root, "tsconfig.json"), {})
        out, src = options.get("outDir"), options.get("rootDir")
        candidates = set()
        for pattern in _destinations(exports):
            target = _join(root, pattern.replace("*", capture))
            if not target or (root and not target.startswith(root + "/")):
                continue
            candidates.add(self._find(target))
            if out and src is not None and target.startswith(out + "/"):
                rel = re.sub(r"\.d\.(m?ts|cts)$", r".\1", target[len(out) + 1 :])
                candidates.add(self._find(path.join(src, rel)))
        return self._unique(candidates, folder, spec)

    def _lookup(self, folder, spec, python):
        if spec.startswith(("./", "../")):
            return self._find(_join(folder, spec), python)
        if spec.startswith("/"):
            return None
        if not python:
            if folder not in self._by_folder:
                self._by_folder[folder] = self._nearest(folder)
            options = self._by_folder[folder]
            targets, cap = _mapping(options.get("paths", {}), spec)
            if targets is not None:
                if not isinstance(targets, list) or len(targets) > 32:
                    self.incomplete = True
                    return None
                for target in targets:
                    if not isinstance(target, str) or target.count("*") > 1:
                        self.incomplete = True
                        continue
                    origin = options.get("baseUrl", options["origin"])
                    found = self._find(_join(origin, target.replace("*", cap)))
                    if found:
                        return found
                # Never guess by basename when a configured alias failed.
                self.unresolved.add((folder, spec))
                return None
            if "baseUrl" in options:
                found = self._find(_join(options["baseUrl"], spec))
                if found:
                    return found
            parts = spec.split("/")
            width = 2 if spec.startswith("@") else 1
            package = "/".join(parts[:width])
            if package in self.packages:
                return self._package(folder, spec, self.packages[package], "/".join(parts[width:]))
            if not spec.startswith(("@/", "~/")):
                return None
            spec = spec[2:]
        direct = self._find(spec, python)
        if direct:
            return direct
        if python and "/" not in spec:
            # An unqualified import is absolute. A same-named sibling under a
            # random package (e.g. pkg/logging.py) is not an import root.
            return self._find(path.join("src", spec), True)
        tail = _module(spec)
        return self._unique(
            (
                p
                for p in self.suffixes.get(path.basename(tail), ())
                if p.endswith(PY if python else JS) and _module(p).endswith("/" + tail)
            ),
            folder,
            spec,
        )

    def search_terms(self, seeds):
        """Reverse exact entry points for scheduling. A textual hit is never an edge."""
        terms = set()
        for name, packages in self.packages.items():
            if self._package("", name, packages, "") in seeds:
                terms.add(name)
        for name, options in self.options.items():
            for spec in options.get("paths", {}):
                if "*" not in spec and self.resolve(name, spec) in seeds:
                    terms.add(spec)
        return sorted(t for t in terms if 2 <= len(t) <= 180 and re.fullmatch(r"[@~./\w-]+", t))

    def resolve(self, source, spec):
        key = (path.dirname(source), spec, source.endswith(PY))
        if key not in self._resolved:
            self._resolved[key] = self._lookup(*key)
        return self._resolved[key]


class DependencyGraph(dict):
    """The local graph plus a per-consumer override for edits observed in another tree."""

    def __init__(self, resolver, index):
        super().__init__()
        self.resolver = resolver
        self.contexts = {}
        self.barrels = {p: meta for p, meta in index.items() if meta.get("forwards")}
        self.surfaces = {
            p: meta.get("exports", {}).keys() for p, meta in index.items() if not meta.get("partial")
        }
        self.joint_checks = {}
        for p, meta in index.items():
            edges = self.targets(p, meta)
            if edges:
                self[p] = sorted(edges)
            if len(edges) < 2 or meta.get("partial"):
                continue
            # One candidate per pair. Prefer a focused test to ordinary composition.
            if (TEST_FILE.search(p) or meta.get("test_declaration")) and len(edges) <= 6:
                for pair in combinations(sorted(edges), 2):
                    self.joint_checks[pair] = p
            else:
                specs = meta.get("imports", ())
                for i, j in meta.get("composed", ()):
                    if not (0 <= i < len(specs) and 0 <= j < len(specs)):
                        continue
                    a, b = (self.resolver.resolve(p, specs[k]) for k in (i, j))
                    if a in edges and b in edges and a != b:
                        self.joint_checks.setdefault(tuple(sorted((a, b))), p)
        self.mounts = mount_map(self, index)
        self.rewrites = rewrite_map(index)

    def targets(self, source, meta):
        return {
            target
            for spec in meta.get("imports", ())
            if (target := self.resolver.resolve(source, spec)) and target != source
        }

    def _star_is_unique(self, path, rules, spec, name):
        """A second star is safe only when its surface is known and disjoint."""
        for other, mapping in rules.items():
            if name in mapping.values():
                return False
            if other == spec or "*" not in mapping:
                continue
            target = self.resolver.resolve(path, other)
            if target not in self.surfaces or name in self.surfaces[target]:
                return False
            forwarded = self.barrels.get(target, {}).get("forwards", {})
            if any("*" in m or name in m.values() for m in forwarded.values()):
                return False
        return True

    def forwarded(self, chain, consumer, symbols):
        """Follow original → external names, requiring a named final import."""
        exposed = {name: name for name in symbols}
        for i in range(len(chain) - 2, 0, -1):
            path, target = chain[i], chain[i + 1]
            module = self.barrels.get(path, {})
            rules = module.get("forwards", {})
            next_names = {}
            for spec in self.matches(path, module, target):
                rule = rules.get(spec, {})
                for name, original in exposed.items():
                    if "*as" in rule:
                        alias = rule["*as"]
                        if alias not in module.get("exports", {}) and not any(
                            alias in m.values() for s, m in rules.items() if s != spec
                        ):
                            next_names[alias + "." + name] = original
                    elif name in rule:
                        next_names[rule[name]] = original
                    elif (
                        "*" in rule
                        and name != "default"
                        and name not in module.get("exports", {})
                        and self._star_is_unique(path, rules, spec, name)
                    ):
                        next_names[name] = original
            if not next_names:
                return set()
            exposed = next_names
        return {
            exposed[name]
            for spec in self.matches(chain[0], consumer, chain[1])
            for name in consumer.get("bindings", {}).get(spec, ())
            if name in exposed
        }

    def matches(self, source, meta, target):
        return [s for s in meta.get("imports", ()) if self.resolver.resolve(source, s) == target]


def graph_for(index, *, documents=None, paths=()):
    return DependencyGraph(Resolver(set(paths) | set(index), documents), index)
