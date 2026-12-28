"""Local guidance for agents. A clarification coordinates a question, never a file lock."""

from __future__ import annotations

import json
import os
import re
import time

from .analysis import DISPUTES, dispute
from .intent import contrast
from .origins import recheck_input, source
from .privacy import digest, encode, public_note
from .state import DAY

LEASE = 600
CLIENT = {"codex": "Codex", "claude": "Claude", "antigravity": "Antigravity", "cli": "CLI", "mcp": "MCP"}
REVIEW_ONLY = {
    "source-review",
    "joint-check",
    "key-review",
    "consumer-review",
    "wording-review",
    "intent-clue",
}
# Only reproducible findings among current sessions can start a discussion.
TOPIC = {
    "intent-review": "Posible diferencia de intención entre dos planes",
    "proposal": "Las propuestas o decisiones sobre el mismo tema difieren",
    "contract-recheck": "Revisar el contrato tras cambios de rama o código",
    "contract-mismatch": "Versiones de contrato distintas",
    "decision-mismatch": "Decisiones contradictorias",
    "delete-in-progress": "Una eliminación coincide con otra tarea",
    "same-file": "Dos tareas coinciden en el mismo archivo",
    "same-path": "Dos tareas coinciden en una ruta en copias distintas",
    "directory-overlap": "Una tarea coincide con la carpeta prevista por otra sesión",
    "same-logic": "Posible implementación duplicada",
    "parallel-route": "Posible ruta duplicada",
    "parallel-schema": "Posibles migraciones incompatibles",
    "api-field-removed": "Un consumidor podría perder un campo",
    "api-route-removed": "Un consumidor podría perder una ruta",
    "export-removed": "Una importación podría quedar rota",
    "dependency-divergence": "Versiones de dependencia distintas",
    "schema-consumer": "Un cambio de esquema puede afectar a otra tarea",
}


def alias_for(value=None):
    """A per-session hint only. Ignore a malformed shell default without breaking hooks."""
    source = value if value is not None else os.environ.get("WORKMESH_ALIAS")
    if not source:
        return {}
    try:
        source = public_note(source, 24)
        if not re.fullmatch(r"[^\W\d_][\w.-]{0,23}", source):
            raise ValueError("Use a short alias without spaces")
        return {"alias": source}
    except ValueError:
        if value is not None:
            raise
        return {}


def _family(node):
    info = node["details"]
    return info.get("family") or info.get("lineage") or node["id"]


OVERLAPS = {"same-file", "same-path", "delete-in-progress"}


def _topic(item):
    if item["confidence"] == "declared":
        return "shared-key"
    return "overlap" if item["code"] in OVERLAPS else item["code"]


def _participants(item, a, b, sessions, references):
    """Group a path across trees, a product choice, or conflicting claims on one key."""
    code, subject = item["code"], item["evidence"]
    if code in OVERLAPS:
        return [
            n for n in sessions if subject in n["files"] and n["files"][subject]["mode"] != "committed"
        ]
    if code == "intent-review":
        return [
            n
            for n in sessions
            if n["id"] in (a["id"], b["id"])
            or any(contrast(n["title"], peer["title"]) == item["subject"] for peer in (a, b))
        ]
    if item["confidence"] == "declared":
        # Join only actors actually in disagreement. An already compatible consumer
        # should not receive a copy of another session's answer.
        claims = [
            (n["id"], c)
            for n in [*sessions, *references]
            for c in n["claims"]
            if c["name"] == subject and c["validity"] in ("current", "head-changed")
        ]
        involved = {
            actor
            for actor, claim in claims
            if any(actor != other and dispute(claim, theirs) for other, theirs in claims)
        }
        return [n for n in sessions if n["id"] in involved]
    return [a, b]


def _identity(node, alert):
    claims = sorted(
        (c["kind"], c["value"], c["source"], c["stamp"])
        for c in node["claims"]
        if alert["confidence"] == "declared"
        and c["name"] == alert["evidence"]
        and c["validity"] in ("current", "head-changed")
    )
    if alert["code"] == "intent-review":
        claims = [digest(node["title"])]
    files = []
    for path in sorted(set(alert["files"]) & node["files"].keys()):
        touch = node["files"][path]
        meta = touch["meta"]
        stamp = touch.get("current") or meta.get("stamp") or meta.get("read_stamp")
        if not stamp:
            return None
        files.append((path, stamp, touch["mode"] == "delete"))
    return node["id"], node.get("details", {}).get("epoch", 0), claims, files


def _slot(item, by_id):
    # A new participant or a save invalidates the evidence, not the turn to ask.
    code = _topic(item)
    trees = (
        []
        if code in ("shared-key", "intent-review", "overlap")
        else sorted({by_id[actor]["tree"] for actor in item["participants"]})
    )
    subject = item.get("subject", item["evidence"])
    if code == "api-field-removed":
        # A second removed field changes the case, not the turn for this
        # endpoint and pair of files. Different routes remain independent.
        subject = subject.partition(" → ")[0]
    return "discussion:" + digest(code, subject, trees, sorted(item["files"]))


def _contract_stamp(db, item, by_id):
    # A pending question stays with the same person across a commit. An
    # answer, in contrast, depends on the revisions that were checked.
    if item["code"] != "contract-recheck":
        return None
    active = {by_id[actor]["tree"] for actor in item["participants"]}
    return digest(
        sorted((tree["id"], tree["head"]) for tree in db.repo.worktrees if tree["id"] in active)
    )


def _task_epoch(node):
    details = node["details"]
    return details.get("task_epoch", details.get("epoch", 0))


def _current(db, item, by_id):
    row = db.cached(_slot(item, by_id), DAY)
    if row and row.get("review_source") and time.time() >= row["expires"]:
        item["review_expired"] = True
    if not row:
        return None
    departed = row.get("asker") not in item["participants"]
    if departed and not (
        row.get("concerns") and set(row.get("turns", {})).intersection(item["participants"])
    ):
        return None
    expired = time.time() >= row["expires"]
    if expired and "answer" not in row:
        return None
    replaced = departed or row["epoch"] != _task_epoch(by_id[row["asker"]])
    if replaced:
        if not row.get("concerns"):
            return None
        # Reusing a terminal for a different task retains its inbox, but the
        # old objection needs at least one original plan to remain in scope.
        epochs = row.get("epochs")
        if epochs and not any(
            epochs.get(actor) == _task_epoch(by_id[actor]) for actor in item["participants"]
        ):
            return None
    if row.get("review_source") and row["asker"] != item.get("verify_with"):
        return None
    changed = row.get("contract_stamp") != _contract_stamp(db, item, by_id)
    if "answer" in row and (replaced or changed or expired or row["case"] != item["case"]):
        # Mark a prior answer without disclosing it to new participants. A
        # previous objection survives a save until the plans are reconciled.
        return {
            "asker": row["asker"],
            "expires": row["expires"],
            "stale": True,
            "previous_case": row["case"],
            "had_concerns": bool(row.get("concerns")),
        }
    return {
        k: row[k]
        for k in (
            "asker",
            "answer",
            "expires",
            "concerns",
            "answer_origin",
            "concern_origins",
            "review_source",
        )
        if k in row
    }


def advise(db, alerts, nodes):
    """Enrich the existing ranking. Reading a report never elects someone to ask."""
    by_id = {n["id"]: n for n in nodes}
    sessions = [n for n in nodes if n["kind"] == "session"]
    references = [n for n in nodes if n["kind"] == "decision"]
    for item in alerts:
        code = item["code"]
        a, b = by_id[item["a"]], by_id[item["b"]]
        if code == "source-rule":
            item["next"] = "inform"
            continue
        if code == "directory-overlap":
            item["next"] = "continue" if _family(a) == _family(b) else "inform"
            continue
        item["next"] = "review" if code in REVIEW_ONLY else "continue"
        if code not in TOPIC:
            continue
        if item["confidence"] == "declared":
            item["sources"] = sorted(
                {
                    c["source"]
                    for n in (a, b)
                    for c in n["claims"]
                    if c["name"] == item["evidence"] and c["source"] and c["validity"] == "current"
                }
            )
        historical = "decision" in (a["kind"], b["kind"])
        if any(n["kind"] not in ("session", "decision") for n in (a, b)):
            if item["severity"] == "high" or code == "proposal":
                item["next"] = "inform"
            continue
        if historical and item["confidence"] != "declared":
            continue
        if code in OVERLAPS and any(n["files"][item["evidence"]]["mode"] == "committed" for n in (a, b)):
            item["next"] = "inform"
            continue
        if code in {"same-file", "same-path"} and _family(a) == _family(b):
            continue
        item["next"] = "clarify" if code in DISPUTES and not historical else "inform"
        participants = _participants(item, a, b, sessions, references)
        identities = [_identity(n, item) for n in participants]
        if item["confidence"] == "declared":
            identities.extend(
                _identity(n, item)
                for n in references
                if any(c["name"] == item["evidence"] for c in n["claims"])
            )
        if None in identities:
            continue
        contacts = sorted({n.get("parent", n["id"]) for n in participants})
        if len(contacts) < 2:
            item["next"] = "inform" if historical else "continue"
            continue
        item["participants"] = contacts
        if item["confidence"] == "declared":
            # The only session citing a current decision is a good first contact
            # for checking the source. It has no special decision-making power.
            cited = {
                n.get("parent", n["id"])
                for n in participants
                if n["phase"] == "active"
                for c in n["claims"]
                if c["kind"] == "decide"
                and c["source"]
                and c["name"] == item["evidence"]
                and c["validity"] == "current"
            }
            if len(cited) == 1:
                item["verify_with"] = next(iter(cited))
        epochs = [(c, by_id[c]["details"].get("epoch", 0)) for c in contacts]
        item["case"] = digest(
            db.repo.key, _topic(item), item["evidence"], epochs, encode(sorted(identities))
        )[:16]
        row = _current(db, item, by_id)
        if row:
            step = "pending"
            if row.get("concerns") or row.get("had_concerns"):
                step = "contested"
            elif row.get("stale"):
                step = "recheck"
                item["action"] = (
                    "Comprobar la respuesta anterior ante los cambios. Evitar repetir la pregunta"
                )
            elif "answer" in row:
                step = "answered"
            elif row.get("review_source") and a.get("parent", a["id"]) == row["asker"]:
                step = "clarify"
                item["action"] = "Otra sesión pide comprobar la decisión anterior antes de preguntar"
            item.update(row, next=step)
    return alerts


def _changed_group(db, item, by_id):
    """Catch a late participant even if neither original actor changed.

    Only check the shared topic inside the transaction. Other sessions can
    publish freely. Never run Git or read files while holding this lock.
    """
    key = item["evidence"]
    active = (
        "SELECT id,revision FROM sessions WHERE status IN ('active','blocked','pending') "
        "AND seen>=? AND id IN "
    )
    cutoff = int(time.time()) - db.ttl
    if item["confidence"] == "declared":
        rows = db.db.execute(active + "(SELECT actor FROM declarations WHERE name=?)", (cutoff, key))
    elif item["code"] in OVERLAPS:
        rows = db.db.execute(active + "(SELECT actor FROM touches WHERE path=?)", (cutoff, key))
    elif item["code"] == "intent-review":
        titles = [by_id[item[k]]["title"] for k in ("a", "b")]
        rows = (
            (actor, rev)
            for actor, rev, title in db.db.execute(
                "SELECT id,revision,title FROM sessions ORDER BY seen DESC,revision DESC LIMIT 128"
            )
            if by_id.get(actor, {}).get("revision") != rev
            and any(contrast(title, peer) == item["subject"] for peer in titles)
        )
    else:
        return False
    return any(by_id.get(actor, {}).get("revision") != revision for actor, revision in rows)


def coordinate(
    db, who, case, item, sessions, answer=None, concern=None, channel=None, speaker=None, *, reopen=False
):
    """Recheck participant versions before a short atomic claim or a single local reply."""
    participants = item["participants"]
    if who not in participants or len(participants) < 2:
        raise ValueError("Check the current participants")
    if sum((answer is not None, concern is not None, reopen)) > 1:
        raise ValueError("Choose a single action.")
    if answer is not None:
        answer = public_note(answer, 180)
    if concern is not None:
        concern = public_note(concern, 180)
    by_id = {s["id"]: s for s in sessions}
    key = _slot(item, by_id)
    verified = None
    if (
        (answer is not None or concern is not None)
        and channel is None
        and by_id[who]["client"] == "antigravity"
    ):
        # T3 lookup, when needed, must stay outside the ledger write transaction.
        prior_turns = (db.cached(key, DAY) or {}).get("turns", {})
        row = db.get(who)
        if row and row["revision"] == by_id[who]["revision"]:
            details = json.loads(row["details"])
            if who in prior_turns and details.get("input_turn") != prior_turns[who]:
                verified = recheck_input(details)
    with db.transaction():
        now = int(time.time())
        if (db.cached("config") or {}) != db.config:
            raise ValueError("Project settings changed. Check status again.")
        turns = {}
        for actor in set(participants) | ({item["a"], item["b"]} & by_id.keys()):
            current = db.get(actor)
            if (
                not current
                or current["revision"] != by_id[actor]["revision"]
                or db.phase(current, now) not in ("active", "pending", "blocked")
            ):
                raise ValueError("The sessions changed. Check status again.")
            turns[actor] = json.loads(current["details"]).get("input_turn")
        if _changed_group(db, item, by_id):
            raise ValueError("The participants may have changed. Check status again.")
        prior = _current(db, item, by_id)
        # A turn observed before the question (or before the answer for objections)
        # cannot tell us where a subsequent human response came from.
        saved = db.cached(key, DAY) or {}
        baseline = saved.get("turns", {})
        newer = who in baseline and turns.get(who) and turns[who] != baseline[who]
        observed = {"input": verified} if verified else by_id[who]["details"]
        origin = source(observed if newer else {}, channel, speaker, now=now)
        binding = {"case": case, "epoch": _task_epoch(by_id[who]), "turns": turns}
        if stamp := _contract_stamp(db, item, by_id):
            binding["contract_stamp"] = stamp
        if reopen:
            if (
                not prior
                or not prior.get("stale")
                or prior.get("had_concerns")
                or (who != prior["asker"] and now < prior["expires"])
            ):
                raise ValueError(
                    "Review a changed, uncontested choice. Respect the current question holder."
                )
            record = {"asker": who, "expires": now + min(LEASE, db.ttl)}
            db.cache(key, {**binding, **record})
            step = "ask"
        elif prior and prior.get("stale") and concern is None:
            if answer is not None:
                raise ValueError("The evidence changed. Recheck the earlier guidance before proceeding.")
            step, record = ("contested" if prior["had_concerns"] else "recheck"), prior
        elif concern is not None:
            # A save can invalidate a reply without removing an original
            # participant's ability to object. Never rebind the stale answer.
            if not prior or "answer" not in saved or who not in baseline:
                raise ValueError("Check the current shared reply before raising a concern.")
            if prior.get("stale") and saved.get("epochs", {}).get(who) != binding["epoch"]:
                raise ValueError("Only a participant in the earlier reply may contest it.")
            concerns = saved.setdefault("concerns", {})
            if who in concerns and concerns[who] != concern:
                raise ValueError("A concern already exists. Compare current plans and sources.")
            if who not in concerns:
                for peer in participants:
                    if prior.get("stale") and saved["epochs"].get(peer) != _task_epoch(by_id[peer]):
                        continue
                    if who != peer and peer in baseline:
                        db.enqueue(
                            who, peer, f"Workmesh #{case} · En desacuerdo · {concern}", now, origin
                        )
                concerns[who] = concern
                if origin:
                    saved.setdefault("concern_origins", {})[who] = origin
                db.cache(key, saved)
            step, record = "contested", _current(db, item, by_id)
        elif prior and prior.get("concerns"):
            if answer is not None:
                raise ValueError(
                    "There is conflicting guidance. Reconcile the plans with a verified source."
                )
            step, record = "contested", prior
        elif prior and "answer" in prior:
            if answer is not None and (who != prior["asker"] or prior["answer"] != answer):
                raise ValueError("A reply already exists. Reconcile the plans before proceeding.")
            step, record = "answered", prior
        elif answer is not None:
            if not prior or prior.get("review_source") or prior["asker"] != who:
                raise ValueError("Only the current question holder may record a reply. Check status.")
            for peer in participants:
                if who != peer:
                    db.enqueue(who, peer, f"Workmesh #{case} · {answer}", now, origin)
            record = {"asker": who, "answer": answer, "expires": now + db.ttl}
            binding["epochs"] = {p: _task_epoch(by_id[p]) for p in participants}
            if origin:
                record["answer_origin"] = origin
            db.cache(key, {**binding, **record})
            step = "answered"
        elif prior and not (prior.get("review_source") and prior["asker"] == who):
            step, record = "pending", prior
        elif (
            item.get("verify_with")
            and item["verify_with"] != who
            and not (db.cached(key, db.ttl) or {}).get("review_source")
        ):
            contact = item["verify_with"]
            record = {"asker": contact, "review_source": True, "expires": now + min(60, db.ttl)}
            db.enqueue(
                who,
                contact,
                f"Workmesh #{case} · Revisar la fuente de la decisión antes de preguntar.",
                now,
            )
            binding["epoch"] = _task_epoch(by_id[contact])
            db.cache(key, {**binding, **record})
            step = "pending"
        else:
            record = {"asker": who, "expires": now + min(LEASE, db.ttl)}
            db.cache(key, {**binding, **record})
            step = "ask"
    return {"case": case, "next": step, "participants": participants, **record}


def notice_key(item, by_id):
    """Group repeated overlap warnings. A new declaration or a reply gets its own notice."""
    code, step = item["code"], item["next"]
    if code == "directory-overlap":
        return digest(code, item["b"], _task_epoch(by_id[item["b"]]), item["evidence"])
    if code in ("same-file", "same-path") and step == "inform":
        a, b = by_id[item["a"]], by_id[item["b"]]
        shared = sorted(a["files"].keys() & b["files"].keys())
        return digest(code, b["id"], b["details"].get("epoch", 0), shared)
    if item.get("stale"):
        return digest(step, "stale", item["previous_case"])
    if step == "contested":
        return digest(step, item["case"], sorted(item["concerns"]))
    if step == "pending" and item["asker"] == by_id[item["a"]].get("parent", item["a"]):
        return digest(step, item["case"], item["expires"])
    if step in ("pending", "answered"):
        return digest(step, code, item["evidence"], item["asker"], item["expires"])
    if item.get("case") and code in DISPUTES | {"proposal", "intent-review"}:
        return digest(
            "review" if item.get("review_source") else "case", item["case"], item.get("review_expired")
        )
    peer = by_id[item["b"]]["files"]
    versions = [peer[path].get("meta", {}).get("stamp") for path in item["files"] if path in peer]
    return digest(code, item["b"], item["evidence"], sorted(item["files"]), versions)


def banner(item, by_id, titles):
    """Constants, and the title that T3 shows for each conversation, or its identifier without one."""

    def session(actor):
        node = by_id[actor]
        if node["kind"] != "session":
            return "otra referencia del proyecto"
        title = titles.get(node["details"].get("lineage"))
        return f"«{title}»" if title else CLIENT.get(node["type"], "Sesión") + " " + actor[:6]

    advice = {
        "inform": "Revisar y continuar con los cambios compatibles.",
        "clarify": "Si hace falta elegir, consultar antes de cambiar esa parte.",
        "pending": "Ya hay una consulta en curso. El resto puede continuar.",
        "answered": "Hay una respuesta compartida. Comprobarla antes de seguir.",
        "recheck": "Cambió la información. Comprobar la respuesta anterior antes de seguir.",
        "contested": "Hay desacuerdo sobre la respuesta. Revisar la decisión antes de aplicar esa parte.",
    }
    if item["code"] == "source-rule":
        return "Workmesh · El plan difiere de la regla citada. Verificar la sección antes de actuar."
    topic = TOPIC[item["code"]]
    if item["code"] == "proposal" and item.get("sources"):
        topic = "Una propuesta difiere de una declaración con fuente"
    return f"Workmesh · {session(item['a'])} ↔ {session(item['b'])} · {topic}. {advice[item['next']]}"
