"""Explainable cross-task evidence. Ordering constraints never act as locks."""

from __future__ import annotations

import posixpath
import re
from bisect import bisect_left
from collections import defaultdict, deque
from itertools import chain, combinations, product

from .intent import contrast, effect_clue, related_key, similar_wording
from .resolver import DependencyGraph, graph_for
from .routes import possible_mount, scoped
from .signals import _module, imports_path

__all__ = ["compare", "evaluate", "graph_for", "integration_order", "reach"]

LIVE = {"active", "pending", "blocked", "observed", "recent", "incoming"}
LEVEL = {"high": 0, "medium": 1, "info": 2}
GENERIC = {
    "default",
    "GET",
    "PATCH",
    "POST",
    "PUT",
    "OPTIONS",
    "HEAD",
    "DELETE",
    "main",
    "App",
    "View",
    "Component",
    "Page",
    "Layout",
    "Default",
    "Config",
    "Options",
    "State",
    "Props",
    "Request",
    "Response",
    "Result",
    "Handler",
    "Error",
    "Index",
    "Client",
    "render",
    "setup",
    "init",
    "run",
    "start",
    "stop",
    "test",
    "handle",
    "execute",
    "process",
    "create",
    "load",
    "update",
    "index",
}

POLICY = {
    "delete-in-progress": ("high", "Releer el archivo y confirmar el uso antes de quitarlo"),
    "unattributed-change": ("medium", "Releer el cambio local sin autor confirmado antes de editar"),
    "same-file": ("high", "Releer y delimitar los fragmentos que editará cada sesión"),
    "same-path": ("medium", "Comparar las dos versiones del archivo"),
    "directory-overlap": ("info", "Comprobar el alcance del plan para la carpeta y seguir en paralelo"),
    "contract-recheck": ("medium", "La revisión de origen cambió. Verificar la versión declarada"),
    "contract-mismatch": ("high", "Acordar una versión compatible y probar el consumidor"),
    "decision-mismatch": ("high", "Resolver las decisiones contradictorias con la fuente vigente"),
    "proposal": ("info", "Comprobar si hay una decisión vigente y comparar las alternativas"),
    "intent-review": (
        "medium",
        "Comparar los efectos esperados y buscar una regla vigente antes de preguntar",
    ),
    "source-review": (
        "medium",
        "Cambió o caducó la fuente citada. Revisar la regla antes de usar la decisión anterior",
    ),
    "source-rule": (
        "medium",
        "La regla escrita y el plan difieren. Comprobar la sección y sus ejemplos antes de continuar esa parte",
    ),
    "joint-check": (
        "info",
        "Este archivo usa ambos cambios. Comprobar juntos el caso permitido y el que debe evitarse",
    ),
    "consumer-review": (
        "info",
        "Dos consumidores esperan valores distintos. Verificar el proveedor antes de consultar",
    ),
    "key-review": ("info", "Comparar las claves de esta operación sin asumir que son equivalentes"),
    "wording-review": ("info", "Comprobar si el calificativo modifica la regla o solo su redacción"),
    "intent-clue": (
        "info",
        "Revisar la condición y un ejemplo en el ámbito compartido antes de escalar",
    ),
    "contract": ("info", "Comprobar la compatibilidad del contrato compartido"),
    "api-field-removed": ("high", "Mantener el campo o adaptar al consumidor y probar la respuesta"),
    "api-route-removed": ("high", "Confirmar la ruta y actualizar sus consumidores"),
    "alias-review": ("info", "Resolver el alias y verificar el consumidor antes de adaptar el contrato"),
    "api-request-review": ("medium", "Comprobar los campos enviados y la compatibilidad del servidor"),
    "api-review": ("medium", "Comprobar la URL final y el contrato tras la transformación"),
    "api-consumer": ("medium", "Revisar la ruta y el contrato del cliente"),
    "parallel-route": ("medium", "Comprobar si se duplicó la implementación del endpoint"),
    "export-removed": ("high", "Adaptar la importación o conservar una interfaz compatible"),
    "signature": ("medium", "Comparar firmas y ejecutar las pruebas del consumidor"),
    "indirect-consumer": ("medium", "Verificar el consumidor indirecto de la interfaz"),
    "import": ("info", "Revisar la dependencia directa"),
    "new-export": ("medium", "Integrar el símbolo nuevo o coordinar una versión compatible"),
    "shared-type": ("medium", "Comprobar la representación del tipo compartido"),
    "same-logic": ("medium", "Comparar implementaciones y reutilizar si comparten responsabilidad"),
    "same-symbol": ("info", "Buscar una implementación común antes de crear otra"),
    "schema-consumer": ("high", "Comprobar migración, consultas, tipos y compatibilidad de despliegue"),
    "schema-review": ("medium", "Revisar los consumidores de la entidad modificada"),
    "parallel-schema": ("high", "Conciliar migraciones de la misma entidad"),
    "dependency-consumer": ("medium", "Verificar la versión y sus consumidores"),
    "dependency-divergence": ("medium", "Revisar los rangos incompatibles del paquete"),
    "declared-dependency": ("info", "Revisar el orden declarado por las tareas"),
    "related-plan": ("info", "Comparar objetivos y considerar una única implementación"),
    "architecture": ("medium", "Contrastar las dependencias con la decisión de arquitectura"),
}


def reach(graph, path, depth=5, limit=192, *, first=None):
    found, queue = {}, deque([(path, [path])])
    while queue and len(found) < limit:
        source, chain = queue.popleft()
        if len(chain) > depth:
            continue
        targets = first if source == path and first is not None else graph.get(source, ())
        for target in targets:
            if len(found) >= limit:
                break
            if target not in found and target != path:
                found[target] = chain + [target]
                queue.append((target, found[target]))
    return found


def _both(left, right):
    yield left, right
    yield right, left


def _features(node):
    for path, file in node["files"].items():
        yield path, file.get("meta", {})


def _context(graph, node):
    if isinstance(graph, DependencyGraph):
        return graph.contexts.get(node.get("tree"), graph)
    return graph


def _scope(node, graph):
    context = _context(graph, node)
    features = {}
    for path, meta in _features(node):
        if meta and isinstance(context, DependencyGraph):
            meta = scoped(context, path, meta)
        if meta:
            features[path] = meta
    # A move between two files in one task is not an endpoint removal.
    present = {r for meta in features.values() for r in meta.get("routes", ())}
    for path, meta in features.items():
        if meta.get("lost_routes"):
            features[path] = dict(meta, lost_routes=sorted(set(meta["lost_routes"]) - present))
    return features


def _paths(context, tree, source, consumer, cache):
    key = tree, source, tuple(consumer.get("imports", ()))
    if key not in cache:
        first = (
            sorted(context.targets(source, consumer)) if isinstance(context, DependencyGraph) else None
        )
        cache[key] = reach(context, source, first=first)
    return cache[key]


def _candidate_pairs(a, b, left, right, graph, cache, budget):
    """Join on relevant keys before spending the comparison budget on a large task."""
    if len(left) * len(right) <= min(144, budget):
        yield from product(left, right)
        return
    priority = {}
    # Each entry indexes the provider's facts and queries the consumer's matching facts.
    # In particular, two files merely mentioning the same identifier are not candidates.
    rules = (
        ("lost_routes", "calls", 0),
        ("lost_fields", "calls", 0),
        ("lost_inputs", "calls", 0),
        ("destructive", "tables", 0),
        ("schema", "schema", 0),
        ("removed", "uses", 1),
        ("routes", "calls", 1),
        ("schema", "tables", 1),
        ("changed_deps", "changed_deps", 1),
        ("logic", "logic", 1),
        ("changed_deps", "packages", 2),
        ("changed", "uses", 2),
        ("routes", "routes", 2),
        ("added", "added", 3),
    )
    for providers, consumers, node in ((left, right, b), (right, left, a)):
        lookup = defaultdict(list)
        for path, meta in providers.items():
            for field, target, score in rules:
                for value in meta.get(field, ()):
                    lookup[target, value].append((path, score))
            lookup["module", posixpath.basename(_module(path))].append((path, 2))
        keys = {target for target, _ in lookup if target != "module"}
        context = _context(graph, node)
        for consumer, other in consumers.items():
            possible = []
            for field in keys:
                for value in other.get(field, ()):
                    possible.extend(lookup.get((field, value), ()))
            if context is not None:
                for path, link in _paths(context, node.get("tree"), consumer, other, cache).items():
                    if path in providers and (
                        len(link) == 2
                        or providers[path].get("removed")
                        or providers[path].get("changed")
                    ):
                        possible.append((path, 0 if providers[path].get("removed") else 1))
            if not isinstance(context, DependencyGraph):
                for spec in other.get("imports", ()):
                    module = posixpath.basename(
                        _module(
                            posixpath.normpath(
                                posixpath.join(posixpath.dirname(consumer), spec)
                                if spec.startswith(("./", "../"))
                                else spec
                            )
                        )
                    )
                    possible.extend(lookup.get(("module", module), ()))
            for path, score in possible:
                if path != consumer:
                    pair = (path, consumer) if providers is left else (consumer, path)
                    priority[pair] = min(score, priority.get(pair, score))
    yield from sorted(priority, key=lambda pair: (priority[pair], pair))


DISPUTES = {"contract-mismatch", "decision-mismatch", "delete-in-progress"}


def compatible(x, y):
    """Only an explicit provider list of integer vN identifiers offers a transition."""
    if x["value"] == y["value"]:
        return True
    if {x["kind"], y["kind"]} != {"provide", "use"}:
        return False
    source, consumer = (x, y) if x["kind"] == "provide" else (y, x)
    offered = source["value"]
    return re.fullmatch(r"v[0-9]+(?:\+v[0-9]+){1,7}", offered) is not None and consumer[
        "value"
    ] in offered.split("+")


def dispute(x, y):
    roles = {x["kind"], y["kind"]}
    return (
        roles != {"use"}
        and not compatible(x, y)
        and ("provide" in roles or not similar_wording(x["value"], y["value"]))
    )


def _priority(alert):
    # A batch of overlapping paths must not hide a version disagreement or a removal.
    code = alert["code"]
    if code in DISPUTES:
        return 0
    if code in ("proposal", "intent-review"):
        return 2
    if code == "same-file":
        return 3
    return (1, 4, 5)[LEVEL[alert["severity"]]]


def compare(a, b, graph=None, *, paths_cache=None, budget=2400, stats=None):
    hits = []
    paths_cache = {} if paths_cache is None else paths_cache

    def hit(code, evidence, files=(), provider=None, declared=False, observed=False):
        severity, action = POLICY[code]
        hits.append(
            {
                "code": code,
                "severity": severity,
                "action": action,
                "evidence": evidence,
                "a": a["id"],
                "b": b["id"],
                "files": list(files),
                "provider": provider["id"] if provider else None,
                "confidence": "declared" if declared else "observed" if observed else "inferred",
            }
        )

    if a["kind"] == b["kind"] == "session":
        # A declared folder is a hint, never ownership of its contents. Find
        # one example per scope using the paths already reported by each peer.
        for source, other in ((a, b), (b, a)):
            candidates = None
            for folder, entry in source["files"].items():
                if entry["mode"] != "plan" or not entry["meta"].get("directory"):
                    continue
                if candidates is None:
                    candidates = sorted(p for p, f in other["files"].items() if f["mode"] != "committed")
                pos = bisect_left(candidates, folder + "/")
                if pos < len(candidates) and candidates[pos].startswith(folder + "/"):
                    hit("directory-overlap", folder, [folder, candidates[pos]])
    for p in sorted(a["files"].keys() & b["files"].keys()):
        if any(n["files"][p]["meta"].get("directory") for n in (a, b)):
            if a["kind"] == b["kind"] == "session":
                hit("directory-overlap", p, [p])
            continue
        modes = {a["files"][p]["mode"], b["files"][p]["mode"]}
        same = a.get("tree") == b.get("tree") and a.get("tree")
        if same and "committed" in modes:
            continue
        code = "delete-in-progress" if "delete" in modes else ("same-file" if same else "same-path")
        if same and {a["kind"], b["kind"]} != {"session"}:
            # An older committed or staged layer is not a second edit.
            if {a["kind"], b["kind"]} & {"index", "branch"}:
                continue
            code = "unattributed-change"
        versions = [n["files"][p].get("observed_edit") for n in (a, b)]
        observed = all(versions) and (
            (code == "same-file" and "edit" in modes and versions[0] != versions[1])
            or (code == "same-path" and modes == {"edit"})
        )
        hit(code, p, [p], observed=observed)
    for x in a.get("claims", []):
        for y in b.get("claims", []):
            if x["name"] != y["name"]:
                if (
                    x["validity"] == y["validity"] == "current"
                    and x["value"] != y["value"]
                    and (key := related_key(x["name"]))
                    and key == related_key(y["name"])
                ):
                    hit("key-review", " ↔ ".join(sorted([x["name"], y["name"]])))
                continue
            kinds = {x["kind"], y["kind"]}
            mismatch = not compatible(x, y)
            validity = {x["validity"], y["validity"]}
            if validity != {"current"}:
                if (
                    {"source-changed", "expired"} & validity
                    and {"current", "head-changed"} & validity
                    and any(
                        c["kind"] == "decide" and c.get("source") and c["validity"] != "current"
                        for c in (x, y)
                    )
                ):
                    hit("source-review", x["name"], [c["source"] for c in (x, y) if c.get("source")])
                elif validity <= {"current", "head-changed"} and mismatch and kinds == {"use"}:
                    hit("consumer-review", x["name"], declared=True)
                elif validity <= {"current", "head-changed"} and mismatch:
                    # A commit invalidates the inference of compatibility and order.
                    # The earlier declarations are still evidence of a question to revisit.
                    hit("contract-recheck", x["name"], declared=True)
                continue
            if mismatch and kinds == {"use"}:
                hit("consumer-review", x["name"], declared=True)
            if mismatch and ({"decide", "propose"} & kinds):
                if not dispute(x, y):
                    hit("wording-review", x["name"])
                else:
                    hit(
                        "proposal" if "propose" in kinds else "decision-mismatch",
                        x["name"],
                        declared=True,
                    )
            if kinds in ({"use", "provide"}, {"provide"}):
                provider = (a if x["kind"] == "provide" else b) if len(kinds) == 2 else None
                hit(
                    "contract-mismatch" if mismatch else "contract",
                    x["name"],
                    provider=provider,
                    declared=True,
                )
    if (
        a.get("title")
        and b.get("title")
        and len(a["title"]) >= 10
        and a["title"].casefold() == b["title"].casefold()
    ):
        hit("related-plan", "coinciden los objetivos declarados")
    elif not any(h["confidence"] == "declared" for h in hits) and (
        subject := contrast(a.get("title"), b.get("title"))
    ):
        hit(
            "intent-review",
            "los planes comparten una acción y podrían diferir en el resultado o su momento",
        )
        hits[-1]["subject"] = subject
    elif not hits and (clue := effect_clue(a.get("title"), b.get("title"))):
        hit("intent-clue", clue)
    for first, second in _both(a, b):
        if first["id"] in second.get("details", {}).get("needs", []):
            hit("declared-dependency", first["id"], provider=first, declared=True)
        for key in set(first.get("details", {}).get("avoids", [])):
            if any(key in meta.get("packages", ()) for _, meta in _features(second)):
                hit("architecture", key)
    if budget <= 0:
        return sorted(hits, key=_priority)
    left, right = _scope(a, graph), _scope(b, graph)
    joint = (
        graph.joint_checks
        if isinstance(graph, DependencyGraph) and a["kind"] == b["kind"] == "session"
        else {}
    )
    for pa, pb in _candidate_pairs(a, b, left, right, graph, paths_cache, budget):
        if budget <= 0:
            break
        budget -= 1
        if stats is not None:
            stats["compared"] += 1
        if pa == pb:
            continue
        if joint and (check := joint.get(tuple(sorted((pa, pb))))) and check not in (pa, pb):
            hit("joint-check", check, [pa, pb, check])
            joint = {}  # Give the pair one starting point, not a list of every test.
        ma, mb = left[pa], right[pb]
        files = [pa, pb]
        overlap = set(ma.get("routes", ())) & set(mb.get("routes", ()))
        if overlap and not (ma.get("router") or mb.get("router")):
            hit("parallel-route", min(overlap), files)
        schema = set(ma.get("schema", ())) & set(mb.get("schema", ()))
        if schema:
            hit("parallel-schema", min(schema), files)
        same = set(ma.get("added", ())) & set(mb.get("added", ())) - GENERIC
        logic = set(ma.get("logic", ())) & set(mb.get("logic", ()))
        if logic and (ma.get("added") or mb.get("added")):
            hit("same-logic", "cuerpo de función equivalente", files)
        elif same:
            names = sorted(n for n in same if len(n) >= 7)
            if names:
                hit("same-symbol", names[0], files)
        for dependency in sorted(set(ma.get("changed_deps", ())) & set(mb.get("changed_deps", ())))[:4]:
            if ma.get("deps", {}).get(dependency) != mb.get("deps", {}).get(dependency):
                hit("dependency-divergence", dependency, files)
        for (source, path, meta), (owner, consumer, other) in _both((a, pa, ma), (b, pb, mb)):
            calls = set(other.get("calls", ()))
            live = set(meta.get("routes", ())) & calls
            removed = set(meta.get("lost_routes", ())) & calls
            if graph is None and meta.get("router") and (candidate := possible_mount(meta, calls)):
                hit("api-review", candidate, files)
            potential = (live | removed).intersection(other.get("possible_calls", ()))
            if potential:
                hit("api-review", min(potential), files)
                live.difference_update(potential)
                removed.difference_update(potential)
            if removed and not meta.get("router"):
                hit("api-route-removed", min(removed), files, source)
            if live:
                reads = other.get("call_fields", {})
                removed_fields = meta.get("lost_fields", {})
                route, fields = min(live), set()
                for endpoint in sorted(live):
                    seen = set(reads.get(endpoint, () if reads else other.get("reads", ())))
                    lost_keys = seen.intersection(removed_fields.get(endpoint, ()))
                    if lost_keys and not meta.get("router"):
                        route, fields = endpoint, lost_keys
                        break
                sent = other.get("sent_fields", {})
                request_issues = [
                    (r, sorted(set(sent.get(r, ())) & set(used)))
                    for r, used in meta.get("lost_inputs", {}).items()
                    if r in live
                ]
                issue = next(((r, keys) for r, keys in request_issues if keys), None)
                if issue and not meta.get("router"):
                    hit("api-request-review", issue[0] + " → " + ", ".join(issue[1][:5]), files)
                if fields:
                    hit(
                        "api-field-removed",
                        route + " → " + ", ".join(sorted(fields)[:5]),
                        files,
                        source,
                    )
                elif not issue:
                    hit(
                        "api-consumer",
                        route,
                        files,
                        source if route in meta.get("added_routes", ()) else None,
                    )
            sql = set(meta.get("schema", ())) & set(other.get("tables", ()))
            if sql:
                risky = sql & set(meta.get("destructive", ()))
                hit(
                    "schema-consumer" if risky else "schema-review",
                    min(risky or sql),
                    files,
                    source if risky else None,
                )
            dep = set(meta.get("changed_deps", ())) & set(other.get("packages", ()))
            if dep:
                hit("dependency-consumer", min(dep), files, source)
            context = _context(graph, owner)
            matches = (
                context.matches(consumer, other, path)
                if isinstance(context, DependencyGraph)
                else [
                    m
                    for m in other.get("imports", ())
                    if not m.startswith(("@", "~/")) and imports_path(consumer, [m], path)
                ]
            )
            bindings = other.get("bindings", {})
            used = set(other.get("uses", ()))
            if matches and all(spec in bindings for spec in matches):
                used = {symbol for spec in matches for symbol in bindings[spec]}
            lost = set(meta.get("removed", ())) & used
            changed = set(meta.get("changed", ())) & used
            if context is None and not matches and (lost or changed):
                aliases = {
                    name
                    for spec, names in bindings.items()
                    if spec.startswith(("@", "~/"))
                    for name in names
                    if len(name) >= 6 and name not in GENERIC
                }
                clues = (lost | changed).intersection(aliases)
                if clues:
                    hit("alias-review", min(clues), files)
                    continue
            if matches:
                if lost:
                    hit("export-removed", min(lost), files, source)
                elif changed:
                    hit("signature", min(changed), files, source)
                elif added := set(meta.get("added", ())) & used:
                    hit("new-export", min(added), files, source)
                else:
                    hit("import", path, files)
                continue
            if context is not None and (meta.get("changed") or meta.get("removed")):
                chain = _paths(context, owner.get("tree"), consumer, other, paths_cache).get(path, ())
                if len(chain) > 2:
                    route = " → ".join(chain)
                    names = (
                        context.forwarded(
                            chain, other, set(meta.get("removed", ())) | set(meta.get("changed", ()))
                        )
                        if isinstance(context, DependencyGraph)
                        else set()
                    )
                    if names:
                        removed_names = names.intersection(meta.get("removed", ()))
                        code = "export-removed" if removed_names else "signature"
                        hit(code, min(removed_names or names) + " · " + route, files, source)
                    else:
                        hit("indirect-consumer", route, files, source)
                    continue
            if changed or lost:
                named = {symbol for names in bindings.values() for symbol in names}
                types = sorted(
                    x
                    for x in (changed | lost) - named - set(other.get("exports", ()))
                    if len(x) > 5 and x[0].isupper() and x not in GENERIC
                )
                if types:
                    hit("shared-type", types[0], files)
    return sorted(hits, key=_priority)


def integration_order(ids, edges):
    remaining, parallel = set(ids), []
    while remaining:
        blocked = {dst for src, dst in edges if src in remaining}
        group = sorted(remaining - blocked)
        if not group:
            break
        parallel.append(group)
        remaining.difference_update(group)
    return {
        "parallel": parallel,
        "unresolved": sorted(remaining),
        "dependencies": [list(edge) for edge in sorted(edges)],
    }


def source_alert(actor, key, path, line):
    severity, action = POLICY["source-rule"]
    return {
        "code": "source-rule",
        "action": action,
        "severity": severity,
        "a": actor,
        "b": actor,
        "evidence": key,
        "files": [path],
        "line": line,
        "provider": None,
        "confidence": "inferred",
        "next": "review",
    }


def _covered_consumers(h, a, b, bridges):
    if h["code"] != "consumer-review" or h["evidence"] not in bridges:
        return False
    consumers = [
        c for n in (a, b) for c in n["claims"] if c["name"] == h["evidence"] and c["kind"] == "use"
    ]
    return any(all(compatible(p, u) for u in consumers) for p in bridges[h["evidence"]])


def evaluate(nodes, focus=None, graph=None, limit=36, budget=32000, *, focused_only=False):
    pool = [node for node in nodes if node["phase"] in LIVE or node["phase"] == "reference"]
    alerts = [
        source_alert(n["id"], c["name"], c["source"], c["line"])
        for n in pool
        if n["kind"] == "session" and (not focus or focus == n["id"])
        for c in n.get("claims", [])
        if c.get("rule_differs") and c["validity"] == "current"
    ]
    edges, paths_cache = set(), {}
    bridges = defaultdict(list)
    for n in pool:
        for c in n.get("claims", []):
            if c["validity"] == "current" and c["kind"] == "provide" and "+" in c["value"]:
                bridges[c["name"]].append(c)
    pairs = combinations(pool, 2)
    partial = False
    if focus:
        own = [n for n in pool if n["id"] == focus or n.get("parent") == focus]
        own_ids = {n["id"] for n in own}
        others = [n for n in pool if n["id"] not in own_ids]
        direct = chain(product(own, others), combinations(own, 2))
        # Prioritize the current task but keep the rest of the integration graph on demand.
        pairs = direct if focused_only else chain(direct, combinations(others, 2))
    for a, b in pairs:
        lineage = a.get("details", {}).get("lineage")
        if lineage and lineage == b.get("details", {}).get("lineage"):
            continue
        if (
            a["kind"] != "session"
            and b["kind"] != "session"
            and a.get("tree") == b.get("tree")
            and a.get("tree")
        ):
            continue
        cost = len(a["files"]) * len(b["files"])
        # Path intersections and explicit declarations are independent of semantic scan bounds.
        allowance = min(2400, budget)
        stats = {"compared": 0}
        hits = compare(a, b, graph, paths_cache=paths_cache, budget=allowance, stats=stats)
        if bridges:
            hits = [h for h in hits if not _covered_consumers(h, a, b, bridges)]
        partial |= cost > allowance
        budget -= stats["compared"]
        for h in hits:
            if h["provider"] and not ({a["kind"], b["kind"]} & {"index", "local"}):
                other = h["b"] if h["provider"] == h["a"] else h["a"]
                edges.add((h["provider"], other))
        if not focus or a["id"] in own_ids:
            alerts.extend(hits[:8])
        partial |= len(hits) > 8
    alerts.sort(key=_priority)
    return {
        "alerts": alerts[:limit],
        "order": integration_order([n["id"] for n in pool if n["kind"] != "decision"], edges),
        "partial": partial or len(alerts) > limit,
    }
