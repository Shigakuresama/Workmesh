"""One service boundary for the CLI, MCP and lifecycle events."""

from __future__ import annotations

import re
import time

from .analysis import LIVE, evaluate, source_alert
from .coordination import advise, alias_for, coordinate
from .git import GitError, Repo, valid_ref
from .intent import branch_notes, references, topic_terms
from .origins import source as input_source
from .privacy import current_stamp, digest, label, public_note, safe_path
from .question import asked, delivered, order, reserve_delivery, review, settle, told
from .snapshot import _ref_node, describe, snapshot
from .state import KINDS, actor_id


def paths_in(db, paths, *, cwd=None, strict=True):
    if (
        not isinstance(paths, (list, tuple))
        or len(paths) > 64
        or not all(isinstance(p, str) for p in paths)
    ):
        raise ValueError("Expected up to 64 local file paths")
    names = [safe_path(db.repo.root, p, cwd) for p in paths]
    allowed = db.repo.allowed([p for p in names if p and db.visible(p)])
    if strict and set(allowed) != set(names):
        raise ValueError("A path is ignored, sensitive, outside this repository or excluded")
    return allowed


def publish(
    db,
    client,
    session,
    *,
    actor=None,
    title=None,
    alias=None,
    paths=(),
    status=None,
    provide=None,
    use=None,
    propose=None,
    decide=None,
    source="",
    pr=None,
    needs=None,
    avoids=None,
    expected=None,
    replace=False,
):
    """A plan is a declaration, never evidence that its author wrote a diff."""
    if actor:
        row = db.own(actor)
        if not row:
            raise ValueError("Unknown session for this worktree and branch")
        client = row["client"]
    else:
        actor = actor_id(db.repo, client, session)
    selected = paths_in(db, paths)
    declarations = []
    for kind, entries in zip(KINDS, (provide, use, decide, propose)):
        if entries is None:
            continue
        if not isinstance(entries, dict) or len(entries) > 24:
            raise ValueError("Expected up to 24 declarations per kind")
        for name, value in entries.items():
            declarations.append((kind, name, value, source))
    details = alias_for(alias) if alias is not None or not db.get(actor) else {}
    if pr is not None:
        if type(pr) is not int or pr < 1:
            raise ValueError("Expected a positive pull request number")
        details["pr"] = pr
    if needs is not None:
        if (
            not isinstance(needs, list)
            or len(needs) > 20
            or any(not isinstance(s, str) or s == actor or not db.get(s) for s in needs)
        ):
            raise ValueError("Use other session ids from this project")
        details["needs"] = sorted(set(needs))
    if avoids is not None:
        if not isinstance(avoids, list) or len(avoids) > 24:
            raise ValueError("Expected a list of package names to avoid")
        details["avoids"] = sorted({public_note(n, 90) for n in avoids})
    if status == "active" and expected is not None and not replace:
        prior = db.own(actor)
        if prior and prior["status"] in ("done", "abandoned", "integrated", "superseded"):
            raise ValueError("Use a new plan to reopen completed work")
    files = describe(db, selected, "plan") if selected else {}
    return db.update(
        actor,
        client,
        title=title,
        status=status,
        files=files,
        declarations=declarations,
        details=details,
        expected=expected,
        replace=replace,
    )


def import_pulls(db, rows):
    if not isinstance(rows, list) or len(rows) > 200:
        raise ValueError("Expected a snapshot of up to 200 PRs")
    pulls = {}
    for row in rows:
        if not isinstance(row, dict) or not row:
            raise ValueError("Invalid PR snapshot")
        if str(row.get("state", "open")).lower() != "open":
            continue
        branch = row.get("headBranch", row.get("headRefName"))
        base = row.get("baseBranch", row.get("baseRefName"))
        sha = row.get("head", row.get("headRefOid")) or ""
        num = row.get("number")
        if (
            type(num) is not int
            or num <= 0
            or not valid_ref(branch)
            or not valid_ref(base)
            or not isinstance(sha, str)
            or (sha and not re.fullmatch("[0-9a-f]{40,64}", sha))
        ):
            raise ValueError("Expected PR number, headBranch, baseBranch and optional full head SHA")
        pulls[num] = {
            "number": num,
            "branch": label(branch),
            "base": label(base),
            "head": sha,
            "draft": bool(row.get("isDraft", False)),
        }
    result = {"at": int(time.time()), "items": list(pulls.values())}
    db.cache("pulls", result)
    return len(pulls)


def _pulls(db):
    snap = db.cached("pulls")
    if not snap:
        return {"source": "unknown", "items": [], "stale": True}
    return dict(snap, source="snapshot", stale=not 0 <= time.time() - snap["at"] < 3600)


def _threads(db, sessions):
    """The open T3 conversations of this repository, each with its latest session here."""
    from .threads import open_threads

    known = {}
    for row in sessions:
        known.setdefault(row["details"].get("lineage"), row["id"])
    return [
        {"thread": t["thread"], "title": t["title"], "age": t["age"], "session": known.get(t["lineage"])}
        for t in open_threads(db.repo)
    ]


def _lifetime(mode, ttl):
    return min(120, ttl) if mode == "intent" else ttl


def _retire_clean_overlaps(db, nodes):
    """Keep integrated edits for branch analysis. Plans, removals and unproven work stay live."""
    for tree in db.repo.worktrees:
        head = tree["head"]
        relevant = [n for n in nodes if n["tree"] == tree["id"]]
        seen, shared = set(), set()
        for node in relevant:
            shared.update(seen.intersection(node["files"]))
            seen.update(node["files"])
        touches = [(n["id"], p, n["files"][p]) for n in relevant for p in shared & n["files"].keys()]
        if not any(
            t["mode"] in ("edit", "recheck") and t.get("observed_head", head) != head
            for _, _, t in touches
        ):
            continue
        # A later save turns any touch into "recheck". Only the ledger still tells an edit from a plan.
        saved = {actor: db.touches(actor) for actor in {a for a, _, _ in touches}}
        rows = [(a, p, t, saved[a][p]) for a, p, t in touches if p in saved[a]]
        # Whoever worked on a removed file has to hear about it, even after both commits.
        removed = {p for _, p, _, row in rows if row["mode"] == "delete"}
        edits = {}
        for actor, path, touch, row in rows:
            since, stamp = row["meta"].get("observed_head", head), row["meta"].get("stamp")
            if row["mode"] == "edit" and since != head and path not in removed:
                proof = "ref:" + digest("settled", actor, path, since, stamp, row["seen"])
                edits.setdefault(since, []).append((path, stamp, proof, touch))
        unproven = []
        try:
            for since, group in list(edits.items())[:8]:
                paths = sorted({path for path, *_ in group})[:64]
                key = "ref:" + digest("committed-ancestry", since, head, *paths)
                versions = db.cached(key)
                if versions is None:
                    versions = db.repo.committed(since, head, paths)
                    db.cache(key, versions)
                for path, stamp, proof, touch in group:
                    taken = versions.get(path)
                    if taken and (stamp in taken or db.cached(proof) == head):
                        touch["mode"] = "committed"
                    elif taken and taken[0] != "missing":
                        unproven.append((path, proof, touch))
            if not unproven:
                continue
            # A peer or a commit hook may have changed the content on its way in. Then only
            # a clean checkout shows that the commit left nothing out.
            repo = db.repo if db.repo.tid == tree["id"] else Repo(tree["root"])
            if repo.head != head or repo.tid != tree["id"]:
                continue
            dirty = repo.dirty(paths=sorted({path for path, *_ in unproven}), timeout=0.3)
            for path, proof, touch in unproven:
                if path not in dirty:
                    touch["mode"] = "committed"
                    # Once the file changes again, nothing else tells whose work is pending.
                    db.cache(proof, head)
        except (OSError, GitError, db.db.Error):
            continue


def session_nodes(db, *, verify=True):
    sessions = db.sessions()
    claims = db.declarations()
    nodes, recheck, renewals = [], [], []
    now = int(time.time())
    stamps = {}
    roots = {w["id"]: w["root"] for w in db.repo.worktrees}
    for row in sessions:
        actor = row["id"]
        touches = db.touches(actor)
        row["paths"] = {p: f["mode"] for p, f in touches.items()}
        row["alias"] = row["details"].get("alias")
        row["input"] = input_source(row["details"], now=now)
        row["details"].pop("inputs", None)
        row["details"].pop("input_turn", None)
        if not row["input"]:
            row["details"].pop("input", None)
        row["activity"] = "confirmed" if row["phase"] in ("active", "blocked", "pending") else "unknown"
        if row["details"].get("via_child") and row["phase"] in LIVE:
            row["activity"] = "via-child"
        if row["phase"] not in LIVE:
            continue
        for touch in touches.values():
            renewal = touch["meta"].pop("renewal", None)
            if (
                renewal
                and renewal["actor"] == actor
                and 0 <= now - renewal["at"] <= _lifetime(renewal["mode"], db.ttl)
            ):
                touch["seen"] = renewal["at"]
                renewals.append((touch, renewal))
        # Plans expire, except while T3 keeps the conversation open. A still-active session may own a
        # longer-running verified edit. Recheck its stamp before suppressing the corresponding Git layer.
        kept = db.is_open(row["details"].get("lineage"))
        touches = {
            p: f
            for p, f in touches.items()
            if 0 <= now - f["seen"] <= _lifetime(f["mode"], db.ttl)
            or (kept and f["mode"] == "plan")
            or (verify and f["mode"] == "edit" and f["meta"].get("stamp") and f["seen"] <= now)
        }
        if verify:
            for path, f in touches.items():
                if "observed_head" in f["meta"]:
                    f["observed_head"] = f["meta"]["observed_head"]
                stamp = f["meta"].get("stamp") or f["meta"].get("read_stamp")
                if not stamp:
                    continue
                if f["mode"] == "edit" and f["meta"].get("differs_from_head"):
                    # A subsequent save invalidates semantic details, but two
                    # different observed versions still establish an overlap.
                    f["observed_edit"] = stamp
                key = (row["tree"], path)
                if key not in stamps:
                    stamps[key] = current_stamp(roots[row["tree"]], path)
                if stamps[key] != stamp:
                    f.update(mode="recheck", meta={}, current=stamps[key])
                    recheck.append({"id": actor, "path": path, "reason": "source-changed"})
        nodes.append(
            {
                "id": actor,
                "type": row["client"],
                "kind": "session",
                "tree": row["tree"],
                "branch": row["branch"],
                "phase": row["phase"],
                "files": touches,
                "title": row["title"],
                "details": row["details"],
                "pr": row["details"].get("pr"),
                "attribution": "declared-or-hook",
                "claims": [c for c in claims if c["actor"] == actor],
            }
        )
    families = {}
    for node in nodes:
        if lineage := node["details"].get("lineage"):
            families.setdefault(lineage, {})[node["tree"]] = node["id"]
    for node in nodes:
        contacts = families.get(node["details"].get("family"), {})
        # A child may be routed to a linked checkout. Only use a unique
        # parent across trees when no exact match exists.
        parent = contacts.get(node["tree"])
        if not parent and len(contacts) == 1:
            parent = next(iter(contacts.values()))
        if parent and parent != node["id"]:
            node["parent"] = parent
    if verify:
        _retire_clean_overlaps(db, nodes)
        for touch, renewal in renewals:
            if touch["mode"] == "committed":
                touch.update(mode=renewal["mode"], seen=renewal["at"])
        # The public session and work summaries must agree after expiry,
        # external edits and retirement of changes already integrated.
        by_actor = {node["id"]: node["files"] for node in nodes}
        for row in sessions:
            if row["id"] in by_actor:
                row["paths"] = {p: f["mode"] for p, f in by_actor[row["id"]].items()}
    active = {node["id"] for node in nodes}
    names = {
        claim["name"]
        for node in nodes
        for claim in node["claims"]
        if claim["validity"] in ("current", "head-changed")
    }
    archived = {}
    for c in claims:
        if (
            c["actor"] in active
            or c["kind"] != "decide"
            or c["validity"] not in ("current", "source-changed", "expired")
            or c["name"] not in names
        ):
            continue
        ref = archived.setdefault(
            c["actor"],
            {
                "id": "decision-" + c["actor"],
                "kind": "decision",
                "branch": c["branch"],
                "tree": c["tree"],
                "phase": "reference",
                "files": {},
                "attribution": "declared",
                "claims": [],
            },
        )
        ref["claims"].append(c)
    return sessions, nodes + list(archived.values()), claims, recheck


def feedback(db, actor):
    """A small immediate response for published plans. No workspace or branch scan."""
    _, actors, _, _ = session_nodes(db)
    evaluated = evaluate(actors, actor, limit=4, budget=1400, focused_only=True)
    by_id = {n["id"]: n for n in actors}
    return [
        {
            "peer": event["b"],
            "client": by_id[event["b"]].get("type"),
            "alias": by_id[event["b"]].get("details", {}).get("alias"),
            **{
                k: event[k]
                for k in (
                    "code",
                    "action",
                    "next",
                    "case",
                    "asker",
                    "verify_with",
                    "review_source",
                    "stale",
                    "previous_case",
                    "had_concerns",
                    "confidence",
                    "evidence",
                    "line",
                    "files",
                    "sources",
                )
                if k in event
            },
        }
        for event in told(db, advise(db, evaluated["alerts"], actors), by_id)
        if event["code"] != "import"
    ]


def question(db, actor):
    """The box that this plan makes necessary, ready for the agent's own question tool."""
    _, actors, _, _ = session_nodes(db)
    by_id = {n["id"]: n for n in actors}
    if actor not in by_id:
        return {}
    # Paths and declarations are enough here. The semantic scan never opens a box.
    alerts = advise(db, evaluate(actors, actor, limit=48, budget=0, focused_only=True)["alerts"], actors)
    entry = next((e for e in review(db, actor, alerts, by_id) if e["state"] == "ask"), None)
    if not entry or not reserve_delivery(db, entry["id"]):
        return {}
    text = order(db, actor, by_id[actor]["type"], entry)
    with db.transaction():
        delivered(db, entry["id"])
    return {"question": text}


def discuss(db, actor, case, answer=None, concern=None, channel=None, speaker=None, *, reopen=False):
    """Only current participants can coordinate. Do not block SQLite while reading Git."""
    if settled := settle(db, actor, case, answer, concern, channel, speaker, reopen=reopen):
        return settled
    if not db.config.get("enabled", True) or not db.own(actor):
        raise ValueError("Use a current session in an enabled project")
    sessions, actors, _, _ = session_nodes(db)

    def matching(graph=None):
        events = evaluate(actors, actor, graph, focused_only=True)["alerts"]
        return next(
            (item for item in advise(db, events, actors) if case and item.get("case") == case), None
        )

    item = matching()
    # A resolved alias or re-export may only exist in an expanded report.
    # Reconstruct its evidence on demand, never on every hook or basic discussion.
    if (
        not item
        and isinstance(case, str)
        and re.fullmatch(r"[a-f0-9]{16}", case)
        and sum(bool(n["files"]) for n in actors) >= 2
    ):
        from .catalog import project_graphs

        view = project_graphs(db, actors)
        if not view["coverage"]["discarded"]:
            item = matching(view["graph"])
    box = item and asked(db, item, {n["id"]: n for n in actors})
    if box and (settled := settle(db, actor, box[0], answer, concern, channel, speaker, reopen=reopen)):
        return settled
    if item:
        return coordinate(
            db, actor, case, item, sessions, answer, concern, channel, speaker, reopen=reopen
        )
    raise ValueError("No current matching discussion. Check the latest evidence and your actor.")


def reconcile(nodes, observations):
    """Do not invent a second agent for the same working copy. Keep staged divergences."""
    captured = {
        (n["tree"], p): f.get("meta", {}).get("stamp")
        for n in nodes
        for p, f in n["files"].items()
        if f["mode"] in ("edit", "delete") and f.get("meta", {}).get("stamp")
    }
    merged = list(nodes)
    for n in observations:
        if n["kind"] == "local":
            remaining = {
                p: f
                for p, f in n["files"].items()
                if (n["tree"], p) not in captured
                or (f["meta"].get("stamp") and captured[(n["tree"], p)] != f["meta"]["stamp"])
            }
            if not remaining:
                continue
            n = dict(n, files=remaining)
        if n["kind"] == "branch":
            # Only a verified matching edit can stand in for a commit. Plans cannot hide it.
            n = dict(
                n,
                files={
                    p: f
                    for p, f in n["files"].items()
                    if (n["tree"], p) not in captured
                    or captured[(n["tree"], p)] != f["meta"].get("stamp")
                },
            )
            if not n["files"]:
                continue
        merged.append(n)
    return merged


def _public(node):
    return {
        **{k: v for k, v in node.items() if k not in ("files", "claims", "details")},
        "files": {p: f["mode"] for p, f in node["files"].items()},
    }


def _reported_refs(db, peers, snap):
    """Recheck branch tips after analysis. A commit date never dates a fetch or a session."""
    try:
        refs = db.repo.refs(extra=peers)
    except GitError:
        refs = []
    observed = {(n["branch"], n["head"]) for n in snap["nodes"] if n["kind"] == "branch"}
    result = []
    for name in peers:
        versions = [
            {
                "source": source,
                "head": tip,
                "committed_at": stamp,
                "fetched_at": None,
                "compared": (name, tip) in observed,
            }
            for short, tip, stamp, source in refs
            if name == short
        ]
        tips = {r["head"] for r in versions}
        if any(branch == name and sha not in tips for branch, sha in observed):
            snap["moved"] = True
        result.append(
            {
                "branch": name,
                "evidence": "local-ref" if versions else "unknown",
                "versions": versions,
                "diverged": len(tips) > 1,
            }
        )
    return result


def report(
    db, focus=None, *, quick=False, branches=4, deep=False, max_age=0, topic=None, peer_branches=()
):
    if (
        not isinstance(peer_branches, (tuple, list))
        or len(peer_branches) > 8
        or any(not valid_ref(p) or label(p) != p for p in peer_branches)
    ):
        raise ValueError("Use up to eight non-sensitive branch names")
    peers = list(dict.fromkeys(peer_branches))
    if topic is not None:
        topic = public_note(topic, 80)
        if len(topic) < 3:
            raise ValueError("Use a specific non-sensitive term of at least three characters")
    if focus and not db.own(focus):
        raise ValueError("No such session on this branch")
    pulls = _pulls(db)
    snap = snapshot(
        db,
        quick=quick,
        max_age=max_age,
        branches=branches,
        pulls=[] if pulls["stale"] else pulls["items"],
        peer_branches=peers,
    )
    scope = db.scope
    if peers:
        # A report from another tool is not proof of the current remote ref or dirty tree.
        scope["reported_branches"] = _reported_refs(db, peers, snap)
        snap["partial"] = True
    sessions, actors, claims, recheck = session_nodes(db)
    nodes = reconcile(actors, snap["nodes"])
    base = dict(snap["base"], advanced=False)
    own = db.own(focus) if focus else None
    renew_plan = bool(own and db.phase(own, int(time.time())) not in LIVE)
    if own and db.repo.base_oid and own["base_oid"] and own["base_oid"] != db.repo.base_oid:
        base["advanced"] = True
        base["integrated"] = not base["behind"] and not base.get("unrelated") and not base["unavailable"]
        if not base["integrated"] and not any(n["kind"] == "base" for n in nodes):
            try:
                update = _ref_node(db, "base", db.repo.base, db.repo.base_oid, own["base_oid"], 56)
                if update:
                    nodes.append(update)
            except GitError:
                snap["partial"] = True
    graph = None
    if deep:
        from .catalog import project_graphs

        index = project_graphs(db, nodes)
        graph = index["graph"]
        snap["partial"] |= index["partial"]
    evaluation = evaluate(nodes, focus, graph)
    told(db, advise(db, evaluation["alerts"], nodes), {n["id"]: n for n in nodes})
    # Keep an unfocused dashboard limited to state. Only a participating
    # session needs the human reply or the reason for an objection.
    for item in evaluation["alerts"]:
        if focus not in item.get("participants", ()):
            item.pop("answer", None)
            item.pop("concerns", None)
            item.pop("answer_origin", None)
            item.pop("concern_origins", None)
    from .integration import integration

    integration(db.repo, nodes, sessions, pulls, evaluation, quick)
    if focus:
        # Keep the requester and its evidence visible even in a tiny MCP response.
        ranked = [focus, *(a["b"] for a in evaluation["alerts"])]
        rank = {actor: i for i, actor in enumerate(dict.fromkeys(ranked))}
        sessions.sort(key=lambda s: rank.get(s["id"], len(rank)))
        nodes.sort(key=lambda n: rank.get(n["id"], len(rank)))
        claims.sort(key=lambda d: rank.get(d["actor"], len(rank)))
        recheck.sort(key=lambda r: rank.get(r["id"], len(rank)))
    extra = {}
    if topic is not None:
        needles = topic_terms(topic)
        claims.sort(
            key=lambda c: (
                not any(term in c["name"].casefold() for term in needles),
                c["validity"] != "current",
                c["kind"] != "decide",
                not c["source"],
            )
        )
    expectations = {}
    if focus and (topic or deep):
        for c in claims:
            if c["actor"] == focus and c["validity"] == "current" and (topic or len(c["name"]) >= 3):
                expectations.setdefault(c["name"], set()).add(c["value"])
    if topic or expectations:
        local = {
            p
            for n in nodes
            if n.get("tree") == db.repo.tid and n["kind"] in ("local", "session")
            for p in n["files"]
        }
        extra["references"] = references(db, topic, local, expectations=expectations)
        for entry in extra["references"].pop("discrepancies", []):
            if not any(
                a["code"] == "source-rule"
                and entry["path"] in a["files"]
                and a["evidence"] == entry["key"]
                for a in evaluation["alerts"]
            ):
                alerts = evaluation["alerts"]
                index_at = next(
                    (i for i, x in enumerate(alerts) if x["severity"] == "info"), len(alerts)
                )
                alerts.insert(index_at, source_alert(focus, entry["key"], entry["path"], entry["line"]))
        extra["references"]["partial"] |= snap["partial"] or snap["moved"]
    if peers and not snap["moved"]:
        citations, discrepancies = branch_notes(db, nodes, peers, focus, topic)
        if topic:
            extra["references"]["branches"] = citations
        if discrepancies:
            items = evaluation["alerts"]
            first = next((i for i, h in enumerate(items) if h["severity"] != "high"), len(items))
            items[first:first] = discrepancies
    incomplete = any(f["meta"].get("partial") for node in actors for f in node["files"].values())
    return {
        **extra,
        "scope": scope,
        "project": db.repo.key[:12],
        "tree": db.repo.tid,
        "branch": db.repo.branch,
        "head": db.repo.head,
        "base": base,
        "as_of": snap["at"],
        "coverage": index["coverage"] if deep else None,
        "cached": snap["cached"],
        "renew_plan": renew_plan,
        "partial": renew_plan
        or snap["partial"]
        or evaluation["partial"]
        or incomplete
        or len(sessions) >= 128
        or len(claims) >= 256,
        "moved": snap["moved"],
        "sessions": sessions,
        "threads": _threads(db, sessions),
        "trees": snap["trees"],
        "work": [_public(n) for n in nodes],
        "alerts": evaluation["alerts"],
        "order": evaluation["order"],
        "declarations": claims,
        "pulls": pulls,
        "recheck": recheck,
        "inbox": db.inbox(focus) if focus else [],
        "validations": [
            dict(x)
            for x in db.db.execute(
                "SELECT actor,tag,head,status,started,ended FROM receipts ORDER BY started DESC LIMIT 10"
            )
        ],
    }
