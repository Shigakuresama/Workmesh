"""Integration suggestions from local ancestry, live consumer edges and expiring PR snapshots."""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations

from .analysis import integration_order
from .git import GitError


def _ancestry(repo, branches):
    for a, b in combinations(branches[:6], 2):
        if a["head"] == b["head"]:
            continue
        shared = repo.common_ancestor(a["head"], b["head"])
        if shared == a["head"]:
            yield a, b
        elif shared == b["head"]:
            yield b, a


def integration(repo, nodes, sessions, pulls, evaluation, quick):
    """Never rewrite an agent's chosen phase or equate a PR name with a verified commit."""
    worktrees = {w["id"]: w for w in repo.worktrees}
    known = defaultdict(list)
    current = [] if pulls["stale"] else pulls["items"]
    partial = False
    for pr in current:
        known[pr["branch"]].append(pr)
    by_id = {n["id"]: n for n in nodes if n["kind"] != "decision"}
    for node in nodes:
        if node["kind"] in ("base", "decision"):
            continue
        branch = node["branch"]
        tree = worktrees.get(node["tree"], {})
        head = node.get("head") or tree.get("head")
        if node["kind"] == "session" and node.get("pr"):
            node["pr_evidence"] = "declared"
            continue
        node.pop("pr", None)
        if len(known[branch]) != 1:
            partial |= len(known[branch]) > 1
            continue
        pr = known[branch][0]
        if pr["head"] and pr["head"] != head:
            partial = True
            continue
        node.update(
            pr=pr["number"],
            draft=pr["draft"],
            pr_evidence="matching-head" if pr["head"] else "branch-name",
        )
    sections = [n for n in nodes if n["kind"] == "branch"]
    partial |= len(sections) > 6
    history = []
    edges = {tuple(pair) for pair in evaluation["order"]["dependencies"]}
    try:
        for a, b in _ancestry(repo, sections):
            history.append([a["branch"], b["branch"]])
            edges.add((a["id"], b["id"]))
    except GitError:
        partial = True
    resolved = {}
    for row in sessions:
        row["integration"] = "unknown"
        head = row["head"]
        if quick or not head or not repo.base_oid or row["phase"] not in ("done", "ended", "integrated"):
            continue
        if head not in resolved and len(resolved) < 10:
            try:
                resolved[head] = repo.fork(head) == head
            except GitError:
                partial = True
        if resolved.get(head):
            row["integration"] = "head-in-base"
    links = set()
    pr_ids = {"#" + str(pr["number"]) for pr in current}
    for pr in current:
        parents = known[pr["base"]]
        if len(parents) == 1 and parents[0]["number"] != pr["number"]:
            links.add(("#" + str(parents[0]["number"]), "#" + str(pr["number"])))
    for first, second in edges:
        src, dst = by_id[first].get("pr"), by_id[second].get("pr")
        if src and dst and src != dst:
            pair = ("#" + str(src), "#" + str(dst))
            if set(pair) <= pr_ids:
                links.add(pair)
    evaluation["order"] = {
        **integration_order(by_id, edges),
        "ancestry": sorted(history),
        "pull_requests": integration_order(pr_ids, links),
        "review_first": sorted(
            {hit["code"] for hit in evaluation["alerts"] if hit["severity"] == "high"}
        ),
    }
    evaluation["partial"] |= partial
