"""Read only narrow documentary evidence. Documents never contain executable instructions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from .privacy import digest

DOC = re.compile(r"\.(?:mdx?|rst|adoc|txt)$", re.IGNORECASE)
COPY = re.compile(r"(^|/)(?:i18n|locales|translations|l10n|messages)/|\.(?:po|strings|arb)$")
_ASSIGN = re.compile(
    r" {0,3}(?:[-*]\s+)?\x60?([\w./:@-]{1,90})\s*=\s*([\w./:@+-]{1,100})\x60?"
    r"(?:\s+@until\s+([^\s\x60]{1,32})\x60?)?\s*"
)
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*)|$)")
_RETIRED = re.compile(
    r"(?:(?:(?:reglas?|decisi[oó]n|decisiones|contratos?)\s+)?"
    r"(?:sustituid[ao]s?|reemplazad[ao]s?|anulad[ao]s?|obsolet[ao]s?|caducad[ao]s?|vencid[ao]s?|hist[oó]ric[ao]s?)"
    r"|(?:superseded|obsolete|replaced|retired|expired|historical|archived)(?:\s+(?:rules?|decisions?|contracts?))?"
    r"|history|historial|examples?|ejemplos?|archive)(?=$|[\s:/(\u2013\u2014-])",
    re.IGNORECASE,
)
_PROPOSED = re.compile(
    r"(?:(?:reglas? )?propuestas?|(?:proposed|draft)(?: rules?)?|proposals?|borrador(?:es)?)(?=$|[\s:/(\u2013\u2014-])",
    re.IGNORECASE,
)
_FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)")


@dataclass(frozen=True)
class Rule:
    line: int
    value: str
    status: str
    stamp: str
    expires: int | None


def historical(path):
    return bool(
        set(path.casefold().split("/")[:-1])
        & {"archive", "archives", "history", "examples", "archivo", "historial", "ejemplos"}
    )


def _sections(raw):
    """Separate evidence lines from the whole section whose meaning may change."""
    stack, lines, original = [], [], []
    fence = None
    comment = False
    for line, text in enumerate(raw.decode("utf-8-sig", "replace").splitlines(), 1):
        original.append(text)
        marker = _FENCE.match(text)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = None
            continue
        if not comment and marker:
            # Backtick characters in an info string preclude a fenced block.
            if not (marker[1][0] == chr(96) and chr(96) in marker[2]):
                fence = marker[1]
            continue
        if comment or "<!--" in text:
            # Never construct an assignment by joining fragments around a comment.
            prefix = "" if comment else text.partition("<!--")[0].rstrip()
            comment = text.rfind("<!--") > text.rfind("-->") if "-->" in text else True
            if not _HEADING.match(prefix):
                continue
            text = prefix
        if len(text) > 1024 or text.startswith(("    ", "\t")):
            continue
        heading = _HEADING.match(text)
        if heading:
            if lines:
                yield stack, lines, original[:-1]
            lines, original = [], [text]
            level, title = len(heading[1]), (heading[2] or "").strip(" #:*")
            stack = [x for x in stack if x[0] < level]
            parent = stack[-1][2] if stack else "current"
            status = (
                "retired"
                if _RETIRED.match(title)
                else ("proposed" if parent == "current" and _PROPOSED.match(title) else parent)
            )
            stack.append((level, title, status))
        lines.append((line, text))
    if lines:
        yield stack, lines, original


def sections(raw):
    for stack, lines, _ in _sections(raw):
        yield stack, lines


def _expiry(date):
    if date is None:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            return int(datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp())
    except (ValueError, OverflowError, OSError):
        pass
    return 0


def rules(raw):
    result = {}
    today = datetime.now(timezone.utc).timestamp()
    for stack, lines, original in _sections(raw):
        stamp = None
        state = stack[-1][2] if stack else "current"
        for line, text in lines:
            m = _ASSIGN.fullmatch(text)
            if not m or text.count(chr(96)) not in (0, 2):
                continue
            name, value, until = m.groups()
            expiry = _expiry(until)
            status = "expired" if expiry is not None and expiry <= today else state
            if stamp is None:
                stamp = "rule:" + digest(stack, "\n".join(original))
            result.setdefault(name, []).append(Rule(line, value, status, stamp, expiry))
    return result


def unique(entries):
    available = [r for r in entries if r.status == "current"]
    return available[0] if len(available) == 1 else None


def record_stamp(path, data, key, kind, value):
    rows = rules(data).get(key, []) if DOC.search(path) else []
    selected = unique(rows)
    if kind == "decide" and rows and (historical(path) or not selected or selected.value != value):
        raise ValueError(
            "The cited key is ambiguous, inactive or different. Check the source or record a proposal."
        )
    return selected.stamp if selected else digest(data)


def verify_source(row, data, parsed):
    if data is None:
        return False
    if not row["stamp"].startswith("rule:"):
        return digest(data) == row["stamp"]
    entries = parsed.get(row["name"], [])
    match = unique(entries)
    if not match or match.stamp != row["stamp"]:
        if any(rule.stamp == row["stamp"] and rule.status == "expired" for rule in entries):
            row["expired"] = True
        return False
    row["line"] = match.line
    if match.expires:
        row["expires"] = match.expires
    if match.value != row["value"]:
        row["rule_differs"] = True
    return True
