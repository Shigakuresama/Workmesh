"""Bounded snapshots of independent worktrees and local refs. No Git writes."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

from .git import DETACHED, GitError, Repo
from .privacy import MAX_FILE, MAX_WATCHED, digest, encode, read_file, safe_path
from .signals import analyse, delta, supported
from .state import PARSER_VERSION

QUICK_FILES = 16
DEEP_FILES = 56
MAX_TREES = 16


def tree_state(records):
    return sorted((t["id"], t["branch"], t["head"], t["index_stamp"]) for t in records)


def features(db, name, data, *, durable=True):
    if not data or not supported(name):
        return {}
    if b"\0" in data:
        return {"partial": True}
    key = "sig:" + digest(PARSER_VERSION, name, data)
    cached = db.cached(key)
    if cached is not None:
        return cached
    result = analyse(name, data)
    if durable:
        db.cache(key, result)
    return result


def describe(db, paths, mode="edit"):
    """Recheck the actual file, even if an edit hook reported it as successful."""
    repo = db.repo
    files = {}
    # Both callers already checked ignored and private paths in one batch via paths_in.
    allowed = [p for p in paths if db.visible(p)]
    external = mode in ("plan", "intent")
    # A commit during the task must not erase the removed names seen by other branches.
    baseline = "" if external else (repo.fork() or repo.head)
    before = repo.blobs(
        baseline, [p for p in allowed if supported(p) or (not external and baseline == repo.head)]
    )
    at_head = before if baseline == repo.head else {}
    if not external:
        # Larger tracked files still have a bounded content witness. Never
        # pass those extra bytes to the semantic parser or its cache.
        missing = [name for name in allowed if name not in at_head]
        if missing:
            at_head = {**at_head, **repo.blobs(repo.head, missing, limit=MAX_WATCHED)}
    for name in allowed:
        raw = read_file(repo.root, name, limit=MAX_WATCHED)
        previous = features(db, name, before.get(name))
        if raw is None and (repo.root / name).exists():
            meta = {"partial": True}
            if mode == "plan" and (repo.root / name).is_dir():
                meta["directory"] = True
            files[name] = (mode, meta)
            continue
        if (raw is not None and len(raw) > MAX_FILE) or (supported(name) and name not in before):
            meta = {"partial": True}
        elif external:
            # Reading dependencies of a planned file gives context, never authorship.
            view = features(db, name, raw, durable=False)
            meta = {
                k: view[k]
                for k in (
                    "uses",
                    "imports",
                    "bindings",
                    "forwards",
                    "calls",
                    "possible_calls",
                    "call_fields",
                    "sent_fields",
                    "reads",
                    "tables",
                    "packages",
                    "partial",
                )
                if k in view
            }
        else:
            meta = delta(features(db, name, raw, durable=False), previous)
        meta["read_stamp" if external else "stamp"] = digest(raw) if raw is not None else "missing"
        if not external and raw is not None and name in at_head and raw != at_head[name]:
            meta["differs_from_head"] = True
        files[name] = (mode, meta)
    return files


def _changes(repo, head, base, visible, cap):
    if not head or not base or head == base:
        return {}, False
    changed = [p for p in repo.changes(base, head) if visible(p)]
    changed.sort(key=lambda p: not supported(p))
    names = changed[:cap]
    code = [p for p in names if supported(p)]
    prev, now = repo.blobs(base, code), repo.blobs(head, code)
    missing = set(code) - (prev.keys() & now.keys())
    result = {
        name: ("unavailable" if name in missing else "commit", now.get(name), prev.get(name))
        for name in names
    }
    return result, bool(missing) or len(changed) > cap


def _read_tree(db, row, quick):
    repo = db.repo if row["id"] == db.repo.tid else Repo(row["root"])
    if repo is not db.repo and db.config.get("base") and repo.base != db.repo.base:
        repo.set_base(db.config["base"], tolerate_missing=True)
    if (
        repo.key != db.repo.key
        or repo.tid != row["id"]
        or repo.head != row["head"]
        or (
            repo.branch != row["branch"]
            and not (row["branch"] == DETACHED and repo.branch.startswith(DETACHED + " "))
        )
    ):
        raise GitError("Worktree moved during discovery")
    cap = QUICK_FILES if quick else DEEP_FILES
    dirty = repo.dirty(timeout=0.65 if quick else 2)
    paths = [p for p in dirty if db.visible(p) and safe_path(repo.root, p)]
    paths.sort(key=lambda p: not supported(p))
    partial = len(paths) > cap or row.get("context_unknown", False)
    paths = paths[:cap]
    code = [p for p in paths if supported(p)]
    old = repo.blobs((repo.fork() or repo.head) if code else "", code)
    double = [p for p in paths if dirty[p][0] not in "? " and dirty[p][1] != " "]
    index = repo.blobs(":", [p for p in double if supported(p)])
    live, staged = {}, {}
    for p in paths:
        status = dirty[p]
        # Hooks need a bounded fingerprint for other files too. Never feed
        # documentation, styles or unknown formats to the code index.
        # D? is a staged removal plus a separate working file at the same path.
        inspect = quick or p in code or status == "D?"
        data = read_file(repo.root, p) if inspect else None
        conflict = "U" in status or status in ("AA", "DD")
        if (
            conflict
            or (p in code and p not in old)
            or (inspect and data is None and (repo.root / p).exists())
        ):
            partial = True
            live[p] = ("unavailable", None, None)
        else:
            live[p] = ("delete" if "D" in status and data is None else "dirty", data, old.get(p))
        if p in double:
            if conflict or (p in code and (p not in old or p not in index)):
                partial = True
                staged[p] = ("unavailable", None, None)
            else:
                staged[p] = ("staged", index.get(p), old.get(p))
    public = {k: row[k] for k in ("id", "head", "branch", "index_stamp")}
    public["dirty"] = {p: dirty[p] for p in paths}
    public["dirty_count"] = len([p for p in dirty if db.visible(p)])
    public["partial"] = partial
    return public, live, staged


def _read_safe(db, row, quick):
    try:
        return _read_tree(db, row, quick)
    except (OSError, GitError, ValueError):
        return (
            {
                "id": row["id"],
                "branch": row["branch"],
                "head": row["head"],
                "dirty": {},
                "dirty_count": None,
                "partial": True,
                "unavailable": True,
            },
            {},
            {},
        )


def _summarize(db, files):
    summary = {}
    for path, (mode, raw, original) in files.items():
        meta = {}
        if supported(path):
            if mode == "unavailable" or (not raw and not original and mode == "commit"):
                meta = {"partial": True}
            else:
                meta = delta(
                    features(db, path, raw, durable=mode in ("commit", "staged")),
                    features(db, path, original),
                )
                meta["stamp"] = digest(raw) if raw is not None else "missing"
        elif mode == "dirty" and raw is not None:
            meta["stamp"] = digest(raw)
        elif mode == "delete":
            meta["stamp"] = "missing"
        summary[path] = {"mode": mode, "meta": meta}
    return summary


def _ref_node(db, kind, branch, head, base, cap, tree="", pr=None):
    if not head or not base or head == base:
        return None
    key = "ref:" + digest(PARSER_VERSION, head, base, cap, encode(db.config))
    row = db.cached(key)
    if row is None:
        files, partial = _changes(db.repo, head, base, db.visible, cap)
        row = {"files": _summarize(db, files), "partial": partial}
        db.cache(key, row)
    if not row["files"]:
        return None
    return dict(
        row,
        id=kind + "-" + head[:12],
        kind=kind,
        head=head,
        tree=tree,
        branch=branch,
        phase="incoming" if kind == "base" else "recent",
        attribution="unknown",
        pr=pr.get("number") if pr else None,
        draft=bool(pr and pr.get("draft")),
    )


def _branches(db, trees, count, pulls, peers=()):
    repo, nodes, skipped = db.repo, [], False
    by_name = {p["branch"]: p for p in pulls}
    known = {repo.base_oid, ""}
    since = int(time.time()) - 14 * 86400
    selected = list(dict.fromkeys([*peers, *by_name]))
    refs = repo.refs(extra=selected) if selected else []
    refs.extend(repo.refs(max(12, count * 3)))
    tree_for = {t["head"]: t["id"] for t in trees}
    candidates = [r for r in refs if r[0] in peers]
    candidates.extend(r for r in refs if r[0] in by_name)
    candidates.extend((t["branch"], t["head"], since, "checkout") for t in trees if t["id"] == repo.tid)
    candidates.extend(refs)
    checked = 0
    for short, sha, date, source in candidates:
        pr = by_name.get(short)
        if sha in known or (date < since and not pr and short not in peers):
            continue
        if pr and pr.get("head") and pr["head"] != sha:
            skipped = True
            continue
        if len(nodes) >= count or checked >= count * 3 + 3:
            skipped = True
            break
        known.add(sha)
        checked += 1
        fork = repo.fork(sha)
        if not fork or fork == sha:
            continue
        # An equivalent squash is common even when branch ancestry is unrelated.
        node = _ref_node(db, "branch", short, sha, fork, DEEP_FILES, tree_for.get(sha, ""), pr)
        if node:
            node["ref_source"] = source
            node["committed_at"] = date if source != "checkout" else None
            remaining = set(repo.changes(repo.base_oid, sha))
            node["files"] = {p: f for p, f in node["files"].items() if p in remaining}
            if node["files"]:
                nodes.append(node)
    return nodes, skipped


def snapshot(db, *, quick=False, max_age=0, branches=0, pulls=(), peer_branches=()):
    """A cached hook view is labelled; CLI reads default to a fresh view."""
    repo = db.repo
    records = sorted(repo.worktrees, key=lambda t: t["id"] != repo.tid)
    version = digest(PARSER_VERSION, encode(db.config), repo.base_oid, tree_state(records))
    cache_key = "quick:" + repo.tid
    if quick and max_age:
        cached = db.cached(cache_key, max_age)
        if cached and cached["version"] == version:
            cached["cached"] = True
            return cached
    limit = min(MAX_TREES, 10 if quick else MAX_TREES)
    partial = len(records) > limit or repo.base_unavailable
    trees, nodes = [], []
    with ThreadPoolExecutor(max_workers=min(4, len(records))) as pool:
        for tree, live, staged in pool.map(lambda r: _read_safe(db, r, quick), records[:limit]):
            trees.append(tree)
            partial |= tree["partial"]
            for kind, raw in (("local", live), ("index", staged)):
                if raw:
                    nodes.append(
                        {
                            "id": kind + "-" + tree["id"],
                            "kind": kind,
                            "branch": tree["branch"],
                            "tree": tree["id"],
                            "phase": "observed",
                            "attribution": "unknown",
                            "files": _summarize(db, raw),
                        }
                    )
    base = {
        "name": repo.base,
        "oid": repo.base_oid,
        "behind": False,
        "source": "local-ref",
        "unavailable": repo.base_unavailable,
    }
    try:
        fork = repo.fork()
        if fork and fork != repo.base_oid:
            base["behind"] = True
            current = _ref_node(
                db, "base", repo.base, repo.base_oid, fork, QUICK_FILES if quick else DEEP_FILES
            )
            if current:
                nodes.append(current)
        elif not fork and repo.head and repo.base_oid:
            base["unrelated"] = True
            partial = True
        if branches and not quick and not repo.base_unavailable:
            more, skipped = _branches(db, trees, branches, pulls, peer_branches)
            partial |= skipped
            nodes.extend(more)
    except GitError:
        partial = True
    partial |= any(
        node.get("partial") or any(f["meta"].get("partial") for f in node["files"].values())
        for node in nodes
    )

    moved = tree_state(repo.records()) != tree_state(records)
    result = {
        "trees": trees,
        "nodes": nodes,
        "base": base,
        "at": int(time.time()),
        "version": version,
        "parser": PARSER_VERSION,
        "cached": False,
        "partial": bool(partial or moved),
        "moved": moved,
    }
    if quick and not moved and len(encode(result)) <= 1500000:
        db.cache(cache_key, result)
    return result
