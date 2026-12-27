"""On-demand affected tests and before-removal evidence, never an automatic cleanup."""

from __future__ import annotations

import json
import posixpath
import re
import time
from collections import defaultdict, deque

from .analysis import LEVEL, LIVE, compare
from .catalog import index_project
from .git import GitError
from .privacy import digest, read_file
from .routes import scoped
from .rules import DOC
from .service import paths_in
from .signals import (
    MANIFESTS,
    MAX_TYPE_FILE,
    TEST_FILE,
    TEST_PATH,
    TYPE_SOURCE,
    delta,
    supported,
    type_surface,
)
from .snapshot import features, snapshot

CHECKS = {
    "docs": ["Revisar enlaces y ejemplos afectados"],
    "copy": ["Comprobar claves, idiomas y variables de los textos cambiados"],
    "visual": ["Inspeccionar las pantallas y tamaños afectados"],
    "component": ["Probar el componente, la interacción y su accesibilidad"],
    "logic": ["Ejecutar las pruebas unitarias relacionadas y la integración afectada"],
    "api": ["Comprobar contratos, versiones y consumidores directos e indirectos"],
    "schema": ["Validar integridad, migración, tipos, reversión y compatibilidad"],
    "security": ["Comprobar autenticación, aislamiento, permisos y casos denegados"],
    "cross-cutting": ["Ampliar las comprobaciones a los módulos y herramientas dependientes"],
}
WORDS = re.compile(
    r"(?i)(?:^|[/_.-])(?:auth(?:entication|orization)?|login|permissions?|roles?|"
    r"acl|oauth|rls|security|polic(?:y|ies)|sessions?|jwt)(?:[/_.-]|$)"
)


def classify(path):
    base = posixpath.basename(path)
    p = path.lower()
    if base in MANIFESTS or re.search(
        r"(?:^|/)(?:\.github/workflows/|.*(?:\.lock|lock\.json|"
        r"lock\.yaml|\.config\.[a-z]+)$|tsconfig[^/]*\.json|"
        r"dockerfile|\.(?:nvmrc|tool-versions)|go\.sum|makefile|pom\.xml|"
        r"build\.gradle)",
        p,
    ):
        return "cross-cutting"
    if DOC.search(p):
        return "docs"
    if WORDS.search(p):
        return "security"
    if re.search(r"migrations?/|\.(?:sql|prisma)$", p):
        return "schema"
    if re.search(r"(^|/)(?:i18n|locales|translations|l10n|messages)/|\.(?:po|strings|arb)$", p):
        return "copy"
    if p.endswith((".css", ".scss", ".sass", ".less", ".styl", ".svg")):
        return "visual"
    if re.search(
        r"(?:^|[/_.-])(?:apis?|routes?|contracts?|openapi|schemas?|types?|dto|graphql)"
        r"(?:[/_.-]|$)|\.(?:proto|gql)$",
        p,
    ):
        return "api"
    if p.endswith((".tsx", ".jsx", ".vue", ".svelte")) or "/components/" in "/" + p:
        return "component"
    return "logic"


def _reverse(graph):
    reverse = defaultdict(set)
    for path, targets in graph.items():
        for target in targets:
            reverse[target].add(path)
    return reverse


MAX_HOPS = 7


def _consumers(reverse, sources, limit=4096, depth=MAX_HOPS):
    """One breadth-first pass for all changed files, including API and data edges."""
    paths, visited = {}, set(sources)
    queue = deque([[source] for source in sorted(visited)])
    limited = False
    while queue:
        path = queue.popleft()
        for consumer in sorted(reverse.get(path[-1], ())):
            if consumer in visited:
                continue
            if len(paths) >= limit:
                return paths, True
            if len(path) > depth:
                limited = True
                continue
            visited.add(consumer)
            paths[consumer] = [*path, consumer]
            queue.append(paths[consumer])
    return paths, limited


def _test_base(p):
    return re.sub(
        r"^(?i:test_)|[._-](?i:test|spec)$|(?:Tests?|Spec)$",
        "",
        posixpath.splitext(posixpath.basename(p))[0],
    ).lower()


_TEST_DATA = re.compile(
    r"(?i)(?:^|/)(?:fixtures?|mocks?|__mocks__|__fixtures__|testdata)/|[._-](?:fixture|mock)\.[^/]+$"
)


def _test_key(path):
    """Allow mirrored test folders, keeping homonyms in separate components apart."""
    folder, name = posixpath.split(path)
    base = _test_base(name)
    if len(base) < 3:
        return None
    scope = tuple(
        p
        for p in folder.split("/")
        if p and p not in {"__tests__", "test", "tests", "spec", "specs", "src"}
    )
    lang = name.rsplit(".", 1)[-1]
    if lang in {"js", "jsx", "mjs", "cjs", "ts", "mts", "cts", "tsx"}:
        lang = "js"
    return scope, base, lang


def _test_plan(index, names, traces, findings, reverse):
    """Offer a few starting points, keeping the full affected counts separate."""
    selected = set(names)
    own = {_test_key(p) for p in selected if not TEST_PATH.search(p)} - {None}
    keys = own | ({_test_key(p) for p in traces} - {None})
    support, tests = set(), []
    for p, facts in index.items():
        if not TEST_PATH.search(p):
            continue
        if p not in selected and p not in traces and _test_key(p) not in keys:
            continue
        if TEST_FILE.search(p) or (facts.get("test_declaration") and not _TEST_DATA.search(p)):
            tests.append(p)
        else:
            support.add(p)
    # The shortest import can bypass a broken consumer. Preserve the direct
    # counts, but prefer an evidence path through that consumer for triage.
    issues = [f["files"] for f in findings if f["code"] != "same-logic"]
    implicated = {files[-1] for files in issues}
    sources = {files[0] for files in issues}
    evidence = {}
    cut = False
    if implicated and tests:
        via, cut = _consumers(reverse, implicated)
        for test in tests:
            if test not in via:
                continue
            through = via[test]
            source = through[0]
            if source in traces:
                through = traces[source] + through[1:]
            elif source not in names:
                continue
            if len(through) <= MAX_HOPS + 1 and len(through) == len(set(through)):
                evidence[test] = through

    def rank(p):
        path = evidence.get(p, traces.get(p, ()))
        if p in implicated or implicated.intersection(path):
            return 0, len(path), p
        if p in selected:
            return 1, 0, p
        if _test_key(p) in own:
            return 2, len(path) or MAX_HOPS + 2, p
        return (3 if path else 4), len(path), p

    ranked = sorted(rank(p) for p in tests)
    tests = [p for _, _, p in ranked]
    # Reserve a place for a broken consumer, an edited test and the module's
    # own suite before filling the remaining slots with distinct consumers.
    first = {}
    for row in ranked:
        group = row[0]
        if group < 3:
            first.setdefault(group, row)
    priority, branches = [], set()
    for group, _, p in [*first.values(), *ranked]:
        path = evidence.get(p, traces.get(p))
        # A finding narrows incidental tests of its own module, never another changed module.
        if 0 in first and group >= 3 and (not path or path[0] in sources):
            continue
        # A package can expose many independent consumers via one index file.
        branch = path[-2] if path and len(path) > 2 else p
        if branch not in branches:
            branches.add(branch)
            priority.append(p)
        if len(priority) == 6:
            break
    # Put the starting points first so the display cap never hides one.
    return priority + [p for p in tests if p not in priority], priority, support, evidence, cut


def _existing_findings(path, change, candidates, graph):
    """Reuse the cross-task rules without inventing an author for old project code."""
    groups = [
        {"id": role, "kind": "file", "files": {name: {"meta": meta} for name, meta in group.items()}}
        for role, group in (("change", {path: change}), ("existing", candidates))
    ]
    for result in compare(*groups, graph=graph):
        if result["code"] in {
            "api-review",
            "api-request-review",
            "api-field-removed",
            "api-route-removed",
            "export-removed",
            "signature",
            "schema-consumer",
            "dependency-consumer",
            "same-logic",
        }:
            yield {
                k: result[k] for k in ("code", "confidence", "severity", "action", "files", "evidence")
            }


def _require_files(db, names, changes=()):
    for name in names:
        if (db.repo.root / name).is_dir() or any(p.startswith(name + "/") for p in changes):
            raise ValueError("Choose individual files inside the directory.")


def impact(db, paths, *, deep=False):
    # Automatic discovery can include thousands of files. Classify all visible
    # paths but concentrate detailed analysis on the highest-risk changes.
    if paths is None:
        all_names = [p for p in db.repo.dirty() if db.visible(p)]
        risk = {key: i for i, key in enumerate(CHECKS)}
        candidates = sorted(all_names, key=lambda p: -risk[classify(p)])[:64]
        names = paths_in(db, candidates, strict=False)
    else:
        all_names = names = paths_in(db, paths)
        # A deleted directory can still have tracked children pending in Git.
        missing = [p for p in names if not (db.repo.root / p).exists()]
        _require_files(db, names, db.repo.dirty(paths=missing) if missing else ())
    kinds = {classify(p) for p in all_names}
    partial = len(names) != len(all_names)
    indexed = 0
    coverage = None
    index = {}
    traces = {}
    reverse = {}
    findings, remaining = [], 1200
    if kinds - {"docs", "copy", "visual"}:
        view = index_project(db, names, deep=deep)
        coverage = view["coverage"]
        partial |= view["partial"]
        indexed = view["indexed"]
        code = [p for p in names if supported(p)]
        reference = db.repo.fork() or db.repo.head
        base = db.repo.blobs(reference, code)
        if deep or coverage["surface_only"]:
            large = [p for p in code if p.endswith(TYPE_SOURCE) and p not in base][:16]
            if large:
                base.update(db.repo.blobs(reference, large, limit=MAX_TYPE_FILE))
        partial |= len(base) != len(code) or db.repo.base_unavailable
        graph = view["graph"]
        reverse = _reverse(graph)
        changed, duplicates = {}, defaultdict(set)
        providers = defaultdict(set)
        for source, candidate in view["index"].items():
            if candidate.get("routes"):
                for endpoint in scoped(graph, source, candidate)["routes"]:
                    providers[endpoint].add(source)
        for p in names:
            meta = scoped(view["graph"], p, view["index"].get(p, {}))
            old = features(db, p, base.get(p))
            if not old and base.get(p):
                old = type_surface(p, base[p]) or {"partial": True}
            old = scoped(view["graph"], p, old)
            partial |= old.get("partial", False)
            routes = set(meta.get("routes", ())) | set(old.get("routes", ()))
            schema = set(meta.get("schema", ())) | set(old.get("schema", ()))
            if routes or meta.get("calls") or old.get("calls"):
                kinds.add("api")
            if schema:
                kinds.add("schema")
            # A file missing from the selective index may simply have exceeded a read budget.
            readable = (
                not coverage["stale"]
                and p in base
                and (p in view["index"] or not (db.repo.root / p).exists())
            )
            change = delta(meta, old) if readable and meta != old else {}
            logic = set(change.get("logic", ())) - set(old.get("logic", ()))
            dependencies = set(change.get("changed_deps", ()))
            if change:
                change["logic"] = sorted(logic)
                if change.get("lost_routes"):
                    change["lost_routes"] = [r for r in change["lost_routes"] if not providers.get(r)]
                changed[p] = change
            if not (routes or schema or dependencies or logic):
                continue
            for consumer, m in view["index"].items():
                if consumer == p:
                    continue
                if routes:
                    m = scoped(graph, consumer, m)
                if (
                    routes.intersection(m.get("calls", ()))
                    or schema.intersection(m.get("tables", ()))
                    or dependencies.intersection(m.get("packages", ()))
                ):
                    reverse[p].add(consumer)
                if logic.intersection(m.get("logic", ())):
                    duplicates[p].add(consumer)

        traces, cut = _consumers(reverse, names)
        partial |= cut
        for p, change in changed.items():
            direct = reverse[p] | duplicates[p]
            candidates = [c for c in sorted(direct) if c in view["index"]]
            if change.get("removed") or change.get("changed"):
                candidates.extend(
                    c
                    for c in traces
                    if c not in direct and any(t in graph.barrels for t in graph.get(c, ()))
                )
            if candidates:
                partial |= len(candidates) > remaining
                sample = {c: view["index"][c] for c in candidates[:remaining]}
                remaining -= len(sample)
                findings.extend(_existing_findings(p, change, sample, graph))
        index = view["index"]
        if len({p.split("/")[0] for p in traces}) > 3:
            kinds.add("cross-cutting")
    if any(WORDS.search(p) and classify(p) != "docs" for p in names):
        kinds.add("security")
    levels = [k for k in CHECKS if k in kinds]
    findings.sort(key=lambda f: LEVEL[f["severity"]])

    tests, priority, support, evidence, cut = _test_plan(index, names, traces, findings, reverse)
    partial |= cut
    consumers = sorted(traces.keys() - set(tests) - support, key=lambda p: (len(traces[p]), p))
    partial |= len(findings) > 16
    return {
        "files": names,
        "levels": levels,
        "findings": findings[:16],
        "checks": [c for k in levels for c in CHECKS[k]],
        "tests": tests[:60],
        "priority_tests": priority,
        "test_support": sorted(support)[:20],
        "test_support_count": len(support),
        "direct_test_count": sum(
            any(p != src and p in reverse.get(src, ()) for src in names) for p in tests
        ),
        "consumers": consumers[:80],
        "test_count": len(tests),
        "consumer_count": len(consumers),
        "direct_count": sum(len(traces[p]) == 2 for p in consumers),
        "paths": [
            evidence.get(p) or traces[p]
            for p in consumers[:5] + tests[:6]
            if p in traces or p in evidence
        ],
        "indexed": indexed,
        "coverage": coverage,
        "partial": partial or len(tests) > 60 or len(consumers) > 80 or len(support) > 20,
        "automatic": False,
        "preserve_gates": True,
    }


def inspect_removal(db, name, symbol=None, *, deep=False):
    (name,) = paths_in(db, [name])
    _require_files(db, [name])
    if symbol and not re.fullmatch(r"[\w$]{1,80}", symbol):
        raise ValueError("Use a single identifier")
    view = index_project(db, [name], deep=deep)
    selected = view["index"].get(name, {})
    terms = [symbol] if symbol else list(selected.get("exports", {}))[:12]
    terms.append(posixpath.basename(name))
    pattern = re.compile(
        rb"(?<![\w$])(?:" + b"|".join(re.escape(t.encode()) for t in terms) + rb")(?![\w$])"
    )
    traces, cut = _consumers(_reverse(view["graph"]), [name])
    refs, docs = set(traces), set()
    partial = view["partial"] or cut or (not symbol and len(selected.get("exports", {})) > 12)
    doc_paths = [p for p in view["tracked"] if DOC.search(p) and db.visible(p)]
    doc_cap = 600 if deep else 180
    partial |= len(doc_paths) > doc_cap
    versions = view["versions"]
    files = (view["index"].keys() | set(doc_paths[:doc_cap])) - {name}
    pinned = sorted(p for p in files if versions.get(p))
    try:
        matches, complete = db.repo.matching_names(
            pinned, terms, words=True, deadline=time.monotonic() + (4 if deep else 1.5)
        )
        partial |= not complete
        view["coverage"]["search_partial"] |= not complete
        if digest(db.repo.index_listing()) != view["listing"]:
            partial = True
        else:
            docs.update(p for p in matches if DOC.search(p))
            refs.update(matches - docs)
    except GitError:
        partial = True
    for path in files.difference(pinned):
        raw = read_file(db.repo.root, path) if versions.get(path) == "" else None
        if raw is None:
            partial = True
        elif pattern.search(raw):
            (docs if DOC.search(path) else refs).add(path)
    snap = snapshot(db, branches=6)
    # The selected path may fall outside the bounded snapshot. Check it
    # directly, including changes left behind by an interrupted session.
    try:
        changes = db.repo.dirty(paths=[name])
        _require_files(db, [name], changes)
        dirty = changes.get(name)
    except GitError:
        dirty = None
        partial = True
    paths = [name]
    while parent := posixpath.dirname(paths[-1]):
        paths.append(parent)
    marks = ",".join("?" for _ in paths)
    touched, planned = set(), set()
    for actor, path, mode, meta in db.db.execute(
        f"SELECT actor,path,mode,meta FROM touches WHERE path IN ({marks})", paths
    ):
        if path == name:
            touched.add(actor)
        elif mode == "plan" and json.loads(meta).get("directory"):
            planned.add(actor)
    relevant = touched | planned
    sessions = [s for s in db.sessions() if s["id"] in relevant]
    concurrent = {s["id"] for s in sessions if s["phase"] in LIVE}
    previous = []
    if dirty:
        concurrent.add("local-" + db.repo.tid)
        previous = [
            {"id": s["id"], "phase": s["phase"]}
            for s in sessions
            if s["id"] in touched and s["tree"] == db.repo.tid and s["phase"] not in LIVE
        ]
    partial |= len(previous) > 8 or len(sessions) < len(relevant)
    for node in snap["nodes"]:
        if node.get("tree") == db.repo.tid and node["kind"] == "local":
            continue
        if name in node["files"] or any(
            set(terms) & set(f["meta"].get("uses", ())) for f in node["files"].values()
        ):
            concurrent.add(node["id"])
    if (db.cached("config") or {}) != db.config:
        raise ValueError("Visibility changed during inspection. Repeat with current settings.")
    packages = {pkg for m in view["index"].values() for pkg in m.get("packages", ())}
    unobserved = set(selected.get("deps", {})) - packages
    return {
        "path": name,
        "symbol": symbol,
        "references": sorted(refs)[:80],
        "coverage": view["coverage"],
        "documentation": sorted(docs)[:30],
        "concurrent": sorted(concurrent),
        "uncommitted": dirty,
        "previous_sessions": previous[:8],
        "no_observed_import": sorted(unobserved)[:40],
        "external": "unknown",
        "partial": bool(partial or snap["partial"] or len(refs) > 80 or len(docs) > 30),
        "automatic_delete": False,
        "action": "Conservar hasta verificar usos externos, carga dinámica y trabajo vigente",
    }
