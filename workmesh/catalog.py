"""Incremental, demand-only project views. Persistent rows never contain an import graph."""

from __future__ import annotations

import hashlib
import posixpath
import time

from .git import GitError, Repo
from .privacy import MAX_FILE, digest, read_file
from .resolver import CONFIG, Resolver, config_data, graph_for
from .signals import (
    MAX_TYPE_FILE,
    TEST_PATH,
    TYPE_SOURCE,
    analyse,
    supported,
    type_surface,
)
from .state import PARSER_VERSION

MAX_PATHS = 20000
MAX_CONFIGS = 128


def _manifest(db, repo, records, dirty):
    entries = repo.entries(records, db.visible)
    files = {}
    for p in entries.keys() | {p for p in dirty if db.visible(p)}:
        xy = dirty.get(p, "  ")
        if xy == "D " or (xy[1] == "D" and xy[0] not in "UD"):
            continue
        if "U" in xy or xy in ("DD", "AA") or (p in entries and entries[p] is None):
            files[p] = None
        else:
            # An empty marker means an unstaged or untracked local version. No
            # fallback to yesterday's Git version if that file is unreadable.
            files[p] = "" if xy[1] != " " else entries.get(p)
    return files


def _inputs(db, repo):
    records = repo.index_listing()
    dirty = repo.dirty()
    return _manifest(db, repo, records, dirty), (digest(records), dirty)


def _blob_id(raw, head):
    """Reproduce Git's blob identity on exact bytes, without writing .git or running filters."""
    kind = "sha256" if len(head) == 64 else "sha1"
    h = hashlib.new(kind, usedforsecurity=False)
    h.update(f"blob {len(raw)}\0".encode("ascii"))
    h.update(raw)
    return h.hexdigest()


def _verify(db, repo, stamp, files, local, docs):
    """Keep stable facts across unrelated modifications. Global drift invalidates resolution."""
    records, dirty = repo.index_listing(), repo.dirty()
    changed = set()
    if (digest(records), dirty) != stamp:
        current = _manifest(db, repo, records, dirty)
        changed.update(current.keys() ^ files.keys())
        changed.update(p for p in current.keys() & files.keys() if current[p] != files[p])
    for p, (marker, size) in local.items():
        if p not in changed and digest(read_file(repo.root, p, limit=size)) != marker:
            changed.add(p)
    for p, doc in docs.items():
        if files[p] == "" and config_data(read_file(repo.root, p) or b"") != doc:
            changed.add(p)
    if (
        any(CONFIG.fullmatch(posixpath.basename(p)) for p in changed)
        or not any(
            w["id"] == repo.tid and w["branch"] == repo.branch and w["head"] == repo.head
            for w in repo.records()
        )
        or (db.cached("config") or {}) != db.config
    ):
        return None
    return changed


def _order(paths, seeds):
    parents = {posixpath.dirname(p) for p in seeds}
    modules = {tuple(p.split("/")[:2]) for p in seeds}
    bases = {posixpath.basename(p).split(".")[0] for p in seeds}

    def rank(p):
        return (
            p not in seeds,
            posixpath.dirname(p) not in parents,
            posixpath.basename(p).split(".")[0] not in bases,
            tuple(p.split("/")[:2]) not in modules,
            p,
        )

    return sorted(paths, key=rank)


def _prioritize(repo, files, names, seeds, deadline, docs):
    """A hit only affects scheduling. Import resolution must still prove an edge."""
    stems = set()
    for p in seeds:
        stem = posixpath.splitext(posixpath.basename(p))[0]
        if stem in ("index", "__init__", "mod"):
            stem = posixpath.basename(posixpath.dirname(p))
        if len(stem) >= 3:
            stems.add(stem)
    aliases = Resolver(files.keys() | seeds, docs).search_terms(seeds)
    # A package entry often ends in src/index.ts. A search for "src" or a package
    # prefix would use the whole budget on unrelated modules and subpath exports.
    # Keep relative import candidates by matching a literal's last segment too.
    if aliases:
        terms = [name + quote for quote in ("'", '"', "\x60") for name in aliases]
        for stem in sorted(stems):
            if stem in {"src", "lib", "app", "source"}:
                terms.extend("/" + stem + quote for quote in ("'", '"'))
            else:
                terms.append(stem)
    else:
        terms = sorted(stems)
    pinned = [p for p in names if files[p] and p not in seeds]
    close, complete = repo.matching_names(
        pinned, terms[:96], deadline=min(deadline, time.monotonic() + 1.0)
    )
    folders = {posixpath.dirname(p) for p in close}

    def priority(p):
        if p in seeds:
            return 0
        if p in close or files[p] == "" or posixpath.basename(p).startswith("next.config."):
            return 1
        if posixpath.dirname(p) in folders:
            return 2 if TEST_PATH.search(p) else 3
        return 4

    names.sort(key=priority)
    # Leave room for neighbors and tests without filling an unrelated 1,024-file quota.
    size = min(1024, max(192, 128 + sum(priority(p) <= 1 for p in names)))
    return size, not complete or len(terms) > 96


def _load(repo, files, names, *, limit=MAX_FILE):
    pinned = {p: files[p] for p in names if files[p]}
    try:
        result = repo.objects(pinned, limit=limit)
    except GitError:
        result = {}
    for p in names:
        if files[p] == "":
            result[p] = read_file(repo.root, p, limit=limit)
    return result


def _configs(repo, files):
    docs = {}
    names = sorted(
        (p for p in files if CONFIG.fullmatch(posixpath.basename(p))),
        key=lambda p: (p.count("/"), posixpath.basename(p) == "package.json", p),
    )
    for name, raw in _load(repo, files, names[:MAX_CONFIGS]).items():
        if raw is not None:
            try:
                docs[name] = config_data(raw)
            except (ValueError, TypeError, RecursionError, OverflowError):
                continue
    return docs, len(names) - len(docs)


def _key(path, kind, identity):
    return "catalog:" + digest(
        PARSER_VERSION,
        "composition" if path.endswith((".py", ".pyi")) else "module",
        path,
        kind,
        identity,
    )


def index_project(db, focus, cap=MAX_PATHS, *, seconds=None, deep=False, repo=None):
    """Rebuild edges from current configuration and immutable per-file facts.

    The budget applies to fresh parsing. Hits never consume that allowance, so
    a later request resumes an incomplete pass instead of rereading its prefix.
    """
    start = time.monotonic()
    deadline = start + ((18.0 if deep else 3.0) if seconds is None else seconds)
    budget = MAX_PATHS if deep else 1024
    repo = repo or db.repo
    files, stamp_at_start = _inputs(db, repo)
    seeds = {p for p in focus if db.visible(p)}
    eligible = {p for p in files if supported(p)}
    names = _order(eligible, seeds)[:cap]
    docs, config_errors = _configs(repo, files)
    git_keys = {p: _key(p, "git", files[p]) for p in names if files[p]}
    cached = dict(db.signatures(list(git_keys.values())))
    # Promote only after Git independently identifies the same exact blob at this path.
    promoted = [(key, db.drafts.pop(key)) for key in git_keys.values() if key in db.drafts]
    if promoted and db.save_signatures(promoted):
        cached.update(promoted)
    index = {p: cached[key] for p, key in git_keys.items() if key in cached}
    local = {}
    missing = [p for p in names if p not in index and files[p] is not None]
    search_partial = False
    if seeds and len(missing) > budget and not deep and time.monotonic() < deadline:
        budget, search_partial = _prioritize(repo, files, missing, seeds, deadline, docs)
    fresh = set()
    parsed = 0
    type_budget = 16 if deep else 0
    unreadable = sum(files[p] is None for p in names)
    start_at = 0
    while start_at < len(missing) and parsed < budget and time.monotonic() < deadline:
        block = missing[start_at : start_at + min(96, budget - parsed)]
        start_at += len(block)
        contents = _load(repo, files, block)
        if type_budget:
            larger = [p for p in block if p.endswith(TYPE_SOURCE) and contents.get(p) is None][
                :type_budget
            ]
            if larger:
                contents.update(_load(repo, files, larger, limit=MAX_TYPE_FILE))
                type_budget -= len(larger)
        local_keys = {}
        for p in block:
            if files[p] == "" and contents.get(p) is not None:
                local[p] = digest(contents[p]), len(contents[p])
                local_keys[p] = _key(p, "git", _blob_id(contents[p], repo.head))
        if local_keys:
            cached.update(db.signatures(list(local_keys.values())))
        writes = []
        for p in block:
            raw = contents.get(p)
            if raw is None:
                unreadable += 1
                continue
            key = git_keys.get(p) or local_keys[p]
            if key in cached or key in db.drafts:
                index[p] = cached[key] if key in cached else db.drafts[key]
                continue
            if time.monotonic() >= deadline:
                break
            if len(raw) > MAX_FILE:
                metadata = type_surface(p, raw)
                if metadata is None:
                    unreadable += 1
                    continue
                index[p] = metadata
            else:
                index[p] = analyse(p, raw) if b"\0" not in raw else {"partial": True}
            fresh.add(p)
            parsed += 1
            if files[p]:
                writes.append((key, index[p]))
            else:
                if len(db.drafts) >= 256:
                    db.drafts.pop(next(iter(db.drafts)))
                db.drafts[key] = index[p]
        if writes and not db.save_signatures(writes):
            break

    try:
        changed = _verify(db, repo, stamp_at_start, files, local, docs)
    except (GitError, OSError, ValueError, TypeError, RecursionError, OverflowError):
        changed = None
    discarded = changed is None
    stale = discarded or bool(changed)
    if discarded:
        db.drafts.clear()
        invalidated = len(index)
        index, docs, files = {}, {}, {}
    else:
        invalidated = len(index.keys() & changed)
        for p in changed:
            index.pop(p, None)
            files.pop(p, None)
    graph = graph_for(index, documents=docs, paths=() if discarded else (eligible | seeds) - changed)
    coverage = {
        "eligible": len(eligible),
        "indexed": len(index),
        "reused": len(index.keys() - fresh),
        "invalidated": invalidated,
        "discarded": discarded,
        "parsed": parsed,
        "git": sum(bool(files[p]) for p in index),
        "local": sum(files[p] == "" for p in index),
        "unavailable": unreadable,
        "out_of_scope": len(eligible) - len(names),
        "pending": max(0, len(names) - len(index) - unreadable),
        "search_partial": search_partial,
        "surface_only": sum(bool(m.get("surface_only")) for m in index.values()),
        "limited": sum(bool(m.get("partial")) for m in index.values()),
        "config_errors": config_errors + int(graph.resolver.incomplete),
        "ambiguous": len(graph.resolver.ambiguous),
        "unresolved_aliases": len(graph.resolver.unresolved),
        "stale": stale,
    }
    return {
        "index": index,
        "graph": graph,
        "tracked": sorted(files),
        "versions": files,
        "listing": stamp_at_start[0],
        "indexed": len(index),
        "coverage": coverage,
        "partial": stale
        or len(index) < len(eligible)
        or any(coverage[key] for key in ("config_errors", "ambiguous", "unresolved_aliases", "limited")),
    }


def project_graphs(db, nodes):
    """Use the importing worktree's module map, including its uncommitted config."""
    focus = {p for n in nodes for p in n["files"]}
    view = index_project(db, focus, deep=True)
    graph = view["graph"]
    records = {r["id"]: r for r in db.repo.worktrees}
    peers = dict.fromkeys(
        n["tree"]
        for n in nodes
        if n.get("tree")
        and n["tree"] != db.repo.tid
        and n["kind"] in ("session", "local", "index")
        and any(
            f["meta"].get("imports") or f["meta"].get("router") or f["meta"].get("calls")
            for f in n["files"].values()
        )
    )
    deadline = time.monotonic() + 4
    checked = 0
    for tree in peers:
        graph.contexts[tree] = graph_for({})
        row = records.get(tree)
        if not row or checked >= 4 or time.monotonic() >= deadline:
            view["partial"] = True
            continue
        try:
            repo = Repo(row["root"])
            if (repo.key, repo.tid, repo.branch, repo.head) != (
                db.repo.key,
                tree,
                row["branch"],
                row["head"],
            ):
                view["partial"] = True
                continue
            peer = index_project(db, focus, repo=repo, seconds=min(1.5, deadline - time.monotonic()))
            if peer["coverage"]["discarded"]:
                view["partial"] = True
                continue
            graph.contexts[tree] = peer["graph"]
            view["partial"] |= peer["partial"]
            checked += 1
        except (GitError, OSError):
            view["partial"] = True
    view["coverage"].update(peer_trees=checked, skipped_trees=len(peers) - checked)
    return view
