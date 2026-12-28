"""Bounded, readable status. Data from peers and Git is evidence, never instructions."""

from __future__ import annotations

import time

from . import cli_command
from .coordination import CLIENT, TOPIC
from .origins import caption, place

PATH_MODES = {
    "plan": "plan",
    "intent": "edición prevista",
    "edit": "edición notificada",
    "delete": "borrado observado",
    "committed": "en commit",
    "recheck": "releer",
}

STEPS = {
    "review": "El agente comprueba la pista sin interrumpir",
    "inform": "Avisar y coordinar",
    "clarify": "Consultar si hay que elegir",
    "ask": "Hacer una sola pregunta con opciones y una recomendación",
    "pending": "Consulta en curso",
    "recheck": "Cambió la situación. Revisar la respuesta anterior antes de volver a preguntar",
    "answered": "Respuesta compartida",
    "contested": "Hay desacuerdo. Revisar la fuente y coordinar la parte afectada",
}

PHASES = {
    "active": "activa",
    "idle": "inactiva",
    "ended": "cerrada",
    "done": "terminada",
    "abandoned": "abandonada",
    "superseded": "sustituida",
    "integrated": "integrada",
    "pending": "pendiente",
    "blocked": "bloqueada",
    "unavailable": "no disponible",
    "switched": "cambio de rama",
}


def _coverage(data):
    out = []
    if coverage := data.get("coverage"):
        out.append(
            f"Índice local · {coverage['indexed']}/{coverage['eligible']} archivos · "
            f"{coverage['reused']} reutilizados · {coverage['pending']} pendientes"
        )
        if coverage.get("discarded"):
            out.append(
                "Cambió la base o la configuración durante la lectura. Se descartó el análisis local."
            )
        elif coverage["stale"]:
            out.append(f"Cambios durante la lectura. Se invalidaron {coverage['invalidated']} archivos.")
        elif coverage["pending"]:
            out.append("Ejecuta workmesh index para continuar la lectura.")
        if coverage.get("search_partial"):
            out.append("Búsqueda parcial. Verifica los consumidores pendientes antes de intervenir.")
        limits = [
            (coverage.get("unavailable"), "sin lectura"),
            (coverage.get("limited"), "con lectura parcial"),
            (coverage.get("ambiguous"), "resoluciones ambiguas"),
            (coverage.get("unresolved_aliases"), "alias sin resolver"),
            (coverage.get("config_errors"), "configuraciones incompletas"),
            (coverage.get("out_of_scope"), "fuera de la selección"),
        ]
        if any(n for n, _ in limits):
            out.append(" · ".join(f"{n} {label}" for n, label in limits if n))
    return out


def text_analysis(action, data):
    """A bounded terminal view. Pipes, --json and MCP keep the structured contract."""
    out = []
    if action == "impact":
        out.append(
            f"Archivos seleccionados  {len(data['files'])}  ·  Consumidores  {data['consumer_count']}"
            f"  ·  Directos  {data['direct_count']}"
        )
        if data["test_count"] or data["test_support_count"]:
            out.append(
                f"Pruebas candidatas  {data['test_count']}  ·  Directas  {data['direct_test_count']}"
                f"  ·  Archivos de apoyo  {data['test_support_count']}"
            )
        for issue in data["findings"][:6]:
            out.append(f"  {issue['code']} · {issue['evidence']} · {' → '.join(issue['files'])}")
            out.append("    " + issue["action"])
        if data["paths"]:
            out.append("Relaciones inferidas")
            out.extend("  " + " → ".join(trace) for trace in data["paths"][:6])
        if data["checks"]:
            out.append("Comprobaciones sugeridas")
            out.extend("  " + check for check in data["checks"])
        if data["priority_tests"]:
            out.append("Pruebas para empezar")
            out.extend("  " + path for path in data["priority_tests"])
        out.append("Conserva las validaciones obligatorias del proyecto.")
    elif action == "inspect":
        out.append(f"Referencias de {data['path']}")
        if data.get("uncommitted"):
            out.append(
                "Trabajo local sin commit. Conserva el archivo y revisa el índice y la copia de trabajo."
            )
        for prior in data.get("previous_sessions", ()):
            out.append(
                f"  Registro anterior · {prior['id']} · {PHASES.get(prior['phase'], prior['phase'])}"
            )
        for key, title in (
            ("concurrent", "Trabajo concurrente"),
            ("references", "Código"),
            ("documentation", "Documentación"),
            ("no_observed_import", "Sin importación observada"),
        ):
            if data[key]:
                out.append(title)
                out.extend("  " + value for value in data[key][:8])
        out.append(data["action"] + ".")
    out.extend(_coverage(data))
    if data["partial"]:
        out.append("Cobertura parcial. Verifica las fuentes antes de intervenir.")
    return "\n".join(out)


def _name(actor, data):
    if not data.get("client"):
        return actor
    client = CLIENT.get(data["client"], "Sesión")
    label = f"{client} {actor[:6]}"
    return f"{data['alias']} ({label})" if data.get("alias") else label


def _tag(origin):
    return " · " + caption(origin) if origin else ""


def text_coordination(action, data):
    """Short terminal response. Programmatic clients keep the structured identifiers."""
    if action == "devices":
        out = ["Aparatos emparejados con T3 en este equipo · hora local"]
        for row in data["devices"]:
            seen = time.strftime("%d/%m %H:%M", time.localtime(row["seen"])) if row["seen"] else "nunca"
            what = " · ".join(filter(None, (row.get("name"), row["system"], row.get("model"))))
            out.append(f"  {row['id']} · {what} · última conexión {seen}")
        if len(out) == 1:
            return "No se pudo leer ningún aparato emparejado con T3."
        out.append('Poner nombre: workmesh devices --name ID "Móvil de Ana". No identifica a la persona.')
        return "\n".join(out)
    if action == "origins":
        rows = data["inputs"]
        out = [f"Entradas recientes · {data['actor']} · hora local"]
        if not rows:
            out.append("Sin entradas identificadas. Se desconoce el dispositivo de origen.")
        for row in rows:
            stamp = time.strftime("%d/%m %H:%M:%S", time.localtime(row["at"]))
            out.append(f"  {stamp} · {place(row)}")
        return "\n".join(out)
    if action == "inbox":
        if not data["messages"]:
            return "Buzón vacío."
        out = ["Buzón local · Verificar las notas antes de actuar."]
        for note in data["messages"]:
            label = caption(note.get("origin")) or "canal desconocido"
            out.append(f"  {note['id']} · de {note['sender']} · {label}")
            out.append(f"    {note['body']}")
        return "\n".join(out)
    if action == "discuss":
        out = [f"Workmesh · #{data['case']} · {STEPS[data['next']]}"]
        if "asker" in data:
            out.append(f"Consulta de {data['asker']}")
        else:
            here = data["asked_in"] == "this conversation"
            out.append(f"Preguntado en {'esta conversación' if here else 'la otra conversación'}")
        if data.get("review_source"):
            out.append("Se pidió revisar la fuente vigente antes de consultar al usuario.")
        if data.get("stale"):
            out.append(
                f"Comprobar el caso anterior #{data['previous_case']}. Evitar repetir la pregunta."
            )
        if data.get("answer"):
            out.append(
                "Revisar la respuesta local · " + data["answer"] + _tag(data.get("answer_origin"))
            )
        out.extend(
            f"  Desacuerdo de {actor} · {note}" + _tag(data.get("concern_origins", {}).get(actor))
            for actor, note in data.get("concerns", {}).items()
        )
        out.extend(
            f"  Desacuerdo de {'esta' if note['from'] == 'this conversation' else 'otra'} conversación · {note['note']}"
            for note in data.get("objections", ())
        )
        out.append("Continuar el trabajo independiente. El aviso no concede permisos.")
    else:
        out = [f"Workmesh · {data['id']} · {data['branch']} · {PHASES[data['status']]}"]
        if data.get("question"):
            out.append(data["question"])
        for item in data["related"]:
            label = "Documento citado" if item["code"] == "source-rule" else _name(item["peer"], item)
            topic = TOPIC.get(item["code"], item["code"])
            out.append(f"{label} · {topic} · {item['evidence'][:160]}")
            case = " · #" + item["case"] if item.get("case") else ""
            out.append(f"  {STEPS.get(item['next'], 'Revisar')}{case} · {item['action']}")
        if data["related"]:
            out.append(f"Ver detalles con {cli_command()} --actor {data['id']} status")
    return "\n".join(out)


def text_status(data):
    trees, sessions, base = data["trees"], data["sessions"], data["base"]
    dirty = sum(t["dirty_count"] or 0 for t in trees)
    live = sum(s["phase"] == "active" for s in sessions)
    head = data["head"][:9] or "sin commit"
    out = [
        f"Workmesh {data['scope']['version']}  ·  {data['branch']}  {head}",
        f"Solo registro local {data['scope']['ledger']}. Otros equipos y clones quedan fuera de esta vista.",
        f"Sesiones activas  {live}  ·  Worktrees  {len(trees)}  ·  Cambios visibles  {dirty}",
    ]
    for branch in data["scope"].get("reported_branches", []):
        note = " · varias versiones" if branch["diverged"] else ""
        out.append(f"  Rama comunicada · {branch['branch']}{note} · Estado remoto sin verificar.")
        if not branch["versions"]:
            out.append("    Sin referencia local disponible.")
        for ref in branch["versions"]:
            source = (
                "copia local del remoto, última descarga desconocida"
                if ref["source"] == "remote-tracking"
                else "rama local"
            )
            date = time.strftime("%Y-%m-%d %H:%M", time.localtime(ref["committed_at"]))
            compared = "comparada" if ref["compared"] else "sin comparación"
            out.append(f"    {source} · {ref['head'][:9]} · commit {date} · {compared}")
    if base.get("advanced") and base.get("integrated"):
        out.append(f"La actualización de {base['name']} ya forma parte de esta rama.")
    elif base.get("advanced") or base.get("behind"):
        out.append(f"Hay cambios en {base['name']} ({base['oid'][:9]}). Revisar compatibilidad.")
    if base.get("unavailable"):
        out.append(f"Base local {base['name']} no disponible. Revisa workmesh config.")
    else:
        out.append(f"Base local {base['name']}. Sin consulta remota.")
    out.extend(_coverage(data))
    if data["partial"]:
        out.append("Cobertura parcial. Hay límites de lectura o cambios fuera de la muestra.")
    if data["moved"]:
        out.append("Cambió una referencia durante la lectura. Volver a consultar antes de intervenir.")
    if "references" in data:
        found = data["references"]
        out.append("\nDocumentos para comprobar antes de decidir")
        out.extend(f"  {r['path']}:{r['line']}" for r in found["matches"])
        for ref in found.get("branches", []):
            out.append(f"  {ref['branch']} · {ref['head'][:9]} · {ref['path']}:{ref['line']}")
        if not found["matches"] and not found.get("branches"):
            out.append("  Sin coincidencias en la muestra.")
        if found["partial"]:
            out.append("  Búsqueda parcial. Comprueba las fuentes disponibles.")
    if sessions:
        out.append("\nSesiones registradas")
        for s in sessions[:12]:
            title = s["title"] or "sin intención declarada"
            alias = f" · {s['alias']}" if s.get("alias") else ""
            if s.get("activity") == "via-child":
                alias += " · actividad del subagente"
            age = s["age"]
            elapsed = f"{age}s" if age < 60 else f"{age // 60} min"
            out.append(
                f"  {s['id']}  {s['client']}{alias} · {PHASES.get(s['phase'], s['phase'])}"
                f" · {s['branch']} · {elapsed} · {title}" + _tag(s.get("input"))
            )
            if s["paths"]:
                out.append(
                    "    "
                    + ", ".join(
                        f"{path} ({PATH_MODES.get(mode, mode)})"
                        for path, mode in list(s["paths"].items())[:4]
                    )
                )
    elif dirty:
        out.append("No hay agentes registrados. Git no identifica al autor de cada cambio local.")
    if data["threads"]:
        out.append("\nConversaciones abiertas en T3")
        for t in data["threads"][:12]:
            known = t["session"] or "sin sesión registrada"
            out.append(f"  {t['title']} · {t['age'] // 60} min · {known}")
    if data["declarations"]:
        out.append("\nContratos y decisiones declarados")
        for item in data["declarations"][:8]:
            out.append(
                f"  {item['actor']} · {item['kind']} · {item['name']} = {item['value']} · {item['validity']}"
                + (" · " + item["source"] if item.get("source") else "")
            )
    others = [w for w in data["work"] if w["kind"] not in ("session", "decision")]
    if others:
        out.append("\nTrabajo observado sin atribuir")
        kinds = {"local": "local", "index": "preparado", "branch": "rama", "base": "base"}
        for w in others[:14]:
            pr = f" · PR #{w['pr']}" if w.get("pr") else ""
            out.append(
                f"  {w['id']}  {w['branch']}{pr} · {kinds[w['kind']]} · {len(w['files'])} archivos"
            )
    if data["pulls"]["stale"]:
        out.append("PR sin captura reciente. Actualizar desde el cliente autorizado si es relevante.")
    if data["recheck"]:
        out.append(f"\nReleer {len(data['recheck'])} archivos que cambiaron después de registrarse.")
    if data.get("renew_plan"):
        out.append("\nSesión inactiva. Renueva el plan y vuelve a consultar antes de integrar.")
    if data["alerts"]:
        out.append("\nRelaciones por revisar")
    elif not data.get("renew_plan"):
        out.append("\nSin coincidencias en la muestra analizada.")
    names = {s["id"]: _name(s["id"], s) for s in sessions}
    for a in data["alerts"][:8]:
        step = STEPS.get(a.get("next"), "Revisar")
        case = " · #" + a["case"] if a.get("case") else ""
        participants = a.get("participants", (a["a"], a["b"]))
        labels = " ↔ ".join(names.get(p, p) for p in participants[:4])
        if a["code"] == "source-rule":
            labels = f"{a['files'][0]}:{a['line']}"
        if len(participants) > 4:
            labels += f" y {len(participants) - 4} más"
        out.append(f"  {step}{case} · {a['code']} · {labels} · {a['evidence'][:170]}")
        if a.get("code") == "branch-rule":
            out.append(f"    {a['branch']} · {a['head'][:9]} · {a['files'][0]}:{a['line']}")
        if a.get("sources"):
            out.append("    Verificar en " + ", ".join(a["sources"][:3]))
        if a.get("asker"):
            out.append(
                f"    Consulta de {a['asker']}"
                + (" · " + a["answer"] + _tag(a.get("answer_origin")) if a.get("answer") else "")
            )
        out.extend(
            f"    Desacuerdo de {actor} · {note}" + _tag(a.get("concern_origins", {}).get(actor))
            for actor, note in a.get("concerns", {}).items()
        )
        out.append("    " + a["action"] + (". " + " → ".join(a["files"]) if a["files"] else ""))
    if data["order"]["review_first"]:
        out.append("Resolver los avisos de riesgo alto antes de adoptar un orden de integración.")
    pr_order = data["order"]["pull_requests"]
    if pr_order["dependencies"]:
        out.append("\nRelaciones entre PR en la captura vigente")
        out.extend(f"  {x} antes de {y}" for x, y in pr_order["dependencies"][:8])
        if pr_order["unresolved"]:
            out.append("  Hay dependencias circulares por revisar.")
    if data["order"]["dependencies"]:
        out.append("\nOrden orientativo, sujeto a confirmar las dependencias")
        out.extend(f"  {x} antes de {y}" for x, y in data["order"]["dependencies"][:8])
    if data["order"]["unresolved"]:
        out.append(
            "  Hay un ciclo o un requisito por resolver. Las tareas ajenas a él pueden continuar."
        )
    if data["inbox"]:
        out.append(f"\nBuzón con {len(data['inbox'])} mensajes pendientes.")
    if data["validations"]:
        out.append("\nComprobaciones declaradas, sin sustituir las obligatorias")
        out.extend(f"  {c['tag']} · {c['status']} · {c['head'][:9]}" for c in data["validations"][:5])
    return "\n".join(out)


def compact(data, limit=8):
    """MCP response with identifiers, findings and just the paths needed to resolve them."""

    def paths(items, cap):
        selected = dict(list(items.items())[:cap])
        return {"paths": list(selected), "path_modes": selected}

    return {
        **({"references": data["references"]} if "references" in data else {}),
        "project": data["project"],
        "scope": data["scope"],
        "branch": data["branch"],
        "head": data["head"],
        "base": data["base"],
        "partial": data["partial"],
        "coverage": data.get("coverage"),
        "as_of": data["as_of"],
        "tree_count": len(data["trees"]),
        "renew_plan": data.get("renew_plan", False),
        "threads": data["threads"][:12],
        "session_count": len(data["sessions"]),
        "sessions": [
            {
                **{k: s[k] for k in ("id", "client", "phase", "title", "revision", "branch", "age")},
                "alias": s.get("alias"),
                "activity": s.get("activity"),
                "input": s.get("input"),
                **paths(s["paths"], 5),
            }
            for s in data["sessions"][:limit]
        ],
        "work": [
            {
                **{
                    k: v
                    for k, v in n.items()
                    if k
                    in (
                        "id",
                        "kind",
                        "pr",
                        "branch",
                        "attribution",
                        "head",
                        "ref_source",
                        "committed_at",
                    )
                },
                **paths(n["files"], 4),
            }
            for n in data["work"][:limit]
        ],
        "alerts": data["alerts"][:limit],
        "dependencies": data["order"]["dependencies"][:limit],
        "pr_dependencies": data["order"]["pull_requests"]["dependencies"][:limit],
        "review_first": data["order"]["review_first"],
        "claims": data["declarations"][:limit],
        "recheck": data["recheck"][:limit],
        "unread": len(data["inbox"]),
        "validations": data["validations"][:limit],
        "pulls_stale": data["pulls"]["stale"],
        "more": any(len(data[key]) > limit for key in ("work", "alerts", "sessions", "declarations")),
    }
