"""Conservative clues from voluntarily shared titles. No prompt parsing or remote index."""

from __future__ import annotations

import re
import time

from .git import GitError
from .privacy import digest, read_file
from .rules import DOC, historical, rules, sections, unique

_NEGATIVE = {
    "no",
    "sin",
    "nunca",
    "jamás",
    "evitar",
    "impedir",
    "not",
    "without",
    "never",
    "avoid",
    "prevent",
    "cannot",
}
_STOP = {
    "una",
    "del",
    "las",
    "los",
    "para",
    "con",
    "que",
    "por",
    "como",
    "desde",
    "solo",
    "debe",
    "deben",
    "siempre",
    "automáticamente",
    "the",
    "and",
    "with",
    "from",
    "for",
    "should",
    "only",
    "always",
    "when",
    "must",
    "automatically",
}
# A small cross-language vocabulary for effects and their timing. Preserve unknown
# words so an invoice and a profile don't become one task just because both save.
_MEANING = {
    "conservar": "keep",
    "preservar": "keep",
    "preserve": "keep",
    "keeping": "keep",
    "retain": "keep",
    "guardar": "save",
    "saving": "save",
    "enviar": "send",
    "sending": "send",
    "submit": "send",
    "submitting": "send",
    "borrador": "draft",
    "publicar": "publish",
    "publishing": "publish",
    "borrar": "delete",
    "eliminar": "delete",
    "deleting": "delete",
    "confirmar": "confirm",
    "antes": "before",
    "después": "after",
    "despues": "after",
    "cerrar": "close",
    "closing": "close",
}
_TIMES = {"before", "after", "close"}


def _words(title):
    negative, words, timing = set(), set(), set()
    negate = False
    for word in re.findall(r"[^\W_]+", title.casefold()):
        if word in _NEGATIVE:
            negate = True
            continue
        if len(word) < 3 or word in _STOP:
            continue
        term = _MEANING.get(word, word)
        if term in _TIMES:
            timing.add(term)
        else:
            words.add(term)
        if negate:
            negative.add(term)
            negate = False
    return negative, words, timing


_ACTIONS = {"keep", "delete", "send", "save", "confirm", "publish", "buscar", "listar", "search", "list"}
_CHECKS = {
    "check",
    "inspect",
    "verify",
    "test",
    "validar",
    "verificar",
    "inspeccionar",
    "comprobar",
    "probar",
}
_EFFECTS = {
    "ask": "ask pedir solicitar preguntar request",
    "missing": "missing absent falta faltan ausente",
    "present": "present exists existing consta constan existe existen presente",
    "even": "even incluso aunque",
    "only": "only solo únicamente",
    "retry": "retry repeat repetir reintentar reenviar",
    "check": "check verify consultar comprobar verificar",
    "wait": "wait esperar",
    "min": "minimize minimise minimizar",
    "max": "maximize maximise maximizar",
}
_EFFECT = {word: code for code, words in _EFFECTS.items() for word in words.split()}
_SKIP = _STOP | {
    "del",
    "una",
    "que",
    "primero",
    "first",
    "then",
    "incluso",
    "already",
    "criterio",
    "criterios",
    "target",
    "goal",
}


def _effects(title):
    effects, objects = set(), set()
    for word in re.findall(r"[^\W_]+", title.casefold()):
        if word in _NEGATIVE:
            return set(), set()
        if word in _EFFECT:
            effects.add(_EFFECT[word])
        elif len(word) > 2 and word not in _SKIP:
            objects.add(word)
    return effects, objects


def effect_clue(left, right):
    """Only suggest a check. Different priorities and retries may be compatible."""
    if not (left and right):
        return None
    a, x = _effects(left)
    b, y = _effects(right)
    if not x & y or not a or not b:
        return None
    for p, q in ((a, b), (b, a)):
        if x == y and {"ask", "only", "missing"} <= p and {"ask", "even", "present"} <= q:
            return "condiciones para volver a pedir un dato"
        if (
            "retry" in p - q
            and {"check", "wait"} <= q - p
            and (x == y or len(x & y) >= 2 and (x <= y or y <= x))
        ):
            return "reintento o comprobación previa de una operación"
        if "min" in p - q and "max" in q - p and (x == y or (x - y and y - x)):
            return "prioridades de optimización potencialmente distintas"
    return None


def related_key(name):
    """Suggest a spelling check for the same action. Never merge declarations."""
    prefix, sep, leaf = name.rpartition(".")
    if prefix and sep:
        effect = _MEANING.get(leaf, leaf)
        if effect in {"keep", "delete", "send", "save", "confirm", "publish"}:
            # Only one trailing plural marker, preserving all other scope components.
            if (
                len(prefix.rsplit(".", 1)[-1]) >= 5
                and prefix.endswith("s")
                and not prefix.endswith(("ss", "us", "is"))
            ):
                prefix = prefix[:-1]
            return prefix, effect
    return None


def similar_wording(x, y):
    """A qualifier may matter. Don't apply this to machine-facing version contracts."""
    for value, other in ((x, y), (y, x)):
        if value in ("draft", "borrador") and other in (
            "solo-" + value,
            "only-" + value,
            value + "-only",
        ):
            return True
    return False


_SKIP_TARGET = (
    _TIMES
    | _NEGATIVE
    | _STOP
    | _ACTIONS
    | {"como", "then", "without", "after", "before", "from", "with", "into", "when", "draft"}
)


def _targets(title):
    """Conservative check for distinct objects in otherwise similar titles."""
    words = [
        _MEANING.get(w, w)
        for w in re.findall(r"[^\W_]+", title.casefold())
        if w not in {"el", "la", "los", "las", "una", "un", "a", "the", "an"}
    ]
    return {
        verb: obj
        for verb, obj in zip(words, words[1:])
        if verb in _ACTIONS and len(obj) >= 3 and obj not in _SKIP_TARGET
    }


def contrast(left, right):
    """Require an opposed effect or timing and a shared subject or trigger."""
    if not left or not right:
        return None
    neg_a, a, t_a = _words(left)
    neg_b, b, t_b = _words(right)
    common = a & b
    if (
        common
        and not (neg_a | neg_b)
        and t_a == t_b
        and ((a - b == {"keep"} and b - a == {"delete"}) or (a - b == {"delete"} and b - a == {"keep"}))
        and not common & _ACTIONS
    ):
        return digest("retention", *sorted(common))[:16]
    if len(common) < 2:
        return None
    if bool(neg_a) != bool(neg_b) and (neg_a | neg_b) & common:
        clue = "negation"
    elif (
        "save" in common
        and not (neg_a | neg_b)
        and any("draft" in x - y and (y - x) & {"send", "publish"} for x, y in ((a, b), (b, a)))
    ):
        clue = "draft"
        a, b = a - {"draft", "send", "publish"}, b - {"draft", "send", "publish"}
        common = a & b
    elif not (neg_a | neg_b) and any(
        x == {"before"} and y in ({"after"}, {"close"}) for x, y in ((t_a, t_b), (t_b, t_a))
    ):
        clue = "timing"
    else:
        return None
    if len(common) < 2 or (len(common) == 2 and a - b and b - a) or 2 * len(common) < len(a | b):
        return None
    if clue == "timing" and common & _CHECKS:
        return None
    if clue == "negation" and a - b - _ACTIONS and b - a - _ACTIONS:
        return None
    if common & _ACTIONS:
        subjects, other = _targets(left), _targets(right)
        if any(subjects[k] != other[k] for k in subjects.keys() & other.keys()):
            return None
    return digest(clue, *sorted(common))[:16]


def topic_terms(term):
    """Literal query plus a small set of identifier spellings for short topics."""
    terms = [term.casefold()]
    words = re.findall(r"[^\W_]+", terms[0])
    if 2 <= len(words) <= 5 and all(len(w) >= 2 for w in words):
        parts = [{"submission": "submit", "envío": "enviar"}.get(w, w) for w in words]
        for group in (words, parts):
            terms.extend(mark.join(group) for mark in (".", "_", "-"))
    return tuple(dict.fromkeys(terms))


def references(db, term, local, *, expectations=None, check_index=False):
    """Opt-in literal search, returning locations only. Prefer the working version over Git."""
    repo = db.repo
    stop = time.monotonic() + 1.5
    result = {"matches": [], "partial": False}
    needles = topic_terms(term) if term else [name.casefold() for name in expectations]
    if not needles:
        return result
    try:
        listing = repo.index_listing()
        entries = repo.entries(listing, db.visible)
        docs = [p for p, oid in entries.items() if oid and DOC.search(p)]
        matches, complete = repo.matching_names(docs, needles, deadline=stop, ignore_case=True)
    except GitError:
        return {"matches": [], "partial": True}
    # Include recently observed local edits without walking the entire working tree.
    matches.update(p for p in local if db.visible(p) and DOC.search(p))

    # Rank by stable policy locations and a matching filename before opening any
    # working files. An older plan mentioning a term is a lead, never a verdict.
    words = _words(term or " ".join(needles))[1]

    def priority(path):
        current = path.startswith(("docs/current/", "docs/decisions/")) or path == "AGENTS.md"
        related = words & _words(path.rsplit("/", 1)[-1])[1]
        return (not current, not related, not path.startswith("docs/"), -len(related), path)

    candidates = sorted(matches, key=priority)
    ranked = []
    discrepancies = []
    result["partial"] = (
        not complete
        or len(candidates) > 40
        or any(not oid and DOC.search(p) for p, oid in entries.items())
    )
    # An explicit relay comparison must not certify agreement from live files
    # alone. Keep the ordinary topic lookup free of extra object reads.
    if check_index:
        indexed = repo.objects({p: entries[p] for p in candidates[:40] if entries.get(p)})
    for path in candidates[:40]:
        if time.monotonic() >= stop:
            result["partial"] = True
            break
        raw = read_file(repo.root, path)
        if raw is None:
            result["partial"] = True
            continue
        if check_index and not historical(path):
            staged = indexed.get(path)
            if staged is None or staged.replace(b"\r\n", b"\n") != raw.replace(b"\r\n", b"\n"):
                result["partial"] = True
        if expectations and len(discrepancies) < 6 and not historical(path):
            for key, rows in rules(raw).items():
                if key not in expectations or not any(n in key.casefold() for n in needles):
                    continue
                active = unique(rows)
                if check_index and not active and any(r.status == "current" for r in rows):
                    result["partial"] = True
                if active and active.value not in expectations[key]:
                    discrepancies.append({"path": path, "line": active.line, "key": key})
                    break
        first = None
        visible = (
            entry
            for stack, lines in sections(raw)
            if not stack or stack[-1][2] != "retired"
            for entry in lines
        )
        for number, text in visible:
            folded = text.casefold()
            if not any(needle in folded for needle in needles):
                continue
            first = first or number
            if re.match(r"^#{1,6}\s", text):
                ranked.append((0, priority(path), number, path))
                break
        else:
            if first:
                ranked.append((1, priority(path), first, path))
    result["partial"] |= len(ranked) > 10
    if check_index and repo.index_listing() != listing:
        result["partial"] = True
    if discrepancies:
        result["discrepancies"] = discrepancies
    result["matches"] = [{"path": path, "line": line} for _, _, line, path in sorted(ranked)[:10]]
    return result


def branch_notes(db, nodes, peers, focus, topic):
    """Consult a bounded set of changed docs from explicitly reported local refs."""
    actor = next((n for n in nodes if n["id"] == focus and n["kind"] == "session"), None)
    claims = {}
    for claim in actor["claims"] if actor else ():
        if claim["validity"] == "current":
            claims.setdefault(claim["name"], set()).add(claim["value"])
    if not (topic or claims):
        return [], []
    terms = topic_terms(topic) if topic else ()
    found, alerts = [], []
    budget = 16
    for node in nodes:
        if node["kind"] != "branch" or node["branch"] not in peers:
            continue
        paths = [p for p in node["files"] if DOC.search(p) and db.visible(p)][:budget]
        if not paths:
            continue
        budget -= len(paths)
        try:
            blobs = db.repo.blobs(node["head"], paths, limit=128 * 1024)
        except (GitError, OSError):
            # Reports about other hosts are always marked partial.
            continue
        for path in paths:
            data = blobs.get(path)
            if not data or b"\x00" in data:
                continue
            location = {"path": path, "branch": node["branch"], "head": node["head"]}
            cited = False
            for stack, lines in sections(data):
                if stack and stack[-1][2] == "retired":
                    continue
                if terms and not cited and len(found) < 10:
                    for line, text in lines:
                        if any(t in text.casefold() for t in terms):
                            found.append({**location, "line": line})
                            cited = True
                            break
            if historical(path):
                continue
            for key, entries in rules(data).items():
                if key not in claims or len(alerts) >= 6:
                    continue
                active = unique(entries)
                if active and active.value not in claims[key]:
                    line = active.line
                    alerts.append(
                        {
                            "code": "branch-rule",
                            "a": focus,
                            "b": node["id"],
                            "evidence": key,
                            "files": [path],
                            "line": line,
                            "head": node["head"],
                            "branch": node["branch"],
                            "provider": None,
                            "severity": "medium",
                            "action": "Contrastar el valor declarado con el documento de la rama antes de integrar",
                            "next": "inform",
                            "confidence": "inferred",
                        }
                    )
                    break
        if not budget:
            break
    return found, alerts
