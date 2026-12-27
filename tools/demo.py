"""Show one reproducible coordination exchange in two disposable worktrees."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from support import Project, put
from test_concurrency import launch
from test_evaluations import fixture, read
from test_hooks import event

from workmesh.origins import caption


def same_client():
    project = Project()
    project.setUp()
    try:
        root = project.root
        a = launch(root, "codex", event(root, "codex", "west", "PreToolUse", "common.ts"))
        b = launch(root, "codex", event(root, "codex", "east", "PreToolUse", "common.ts"))
        assert "systemMessage" not in a
        print("DOS SESIONES DE CODEX  ·  MISMO DIRECTORIO  ·  EVENTOS DE EJEMPLO")
        print(b["systemMessage"])
        sessions = read(root, "status")["sessions"]
        assert len(sessions) == 2
        first, second = [s["id"] for s in sessions]
        read(root, "plan", actor=first, alias="API", provide={"orders": "v2"})
        related = read(root, "plan", actor=second, alias="Móvil", use={"orders": "v1"})["related"]
        case = related[0]["case"]
        assert related[0]["code"] == "contract-mismatch"
        assert read(root, "discuss", actor=first, case=case)["next"] == "ask"
        assert read(root, "discuss", actor=second, case=case)["next"] == "pending"
        print(
            "Una consulta · El móvil usa v1 y la API propone v2. ¿Conservamos las dos versiones durante la transición?"
        )
        reply = "Conservar v1 hasta migrar el móvil."
        read(root, "discuss", actor=first, case=case, answer=reply, channel="mobile", speaker="Ana")
        received = read(root, "status", actor=second)["alerts"][0]
        assert received["answer"] == reply and received["answer_origin"]["channel"] == "mobile"
        print(caption(received["answer_origin"]) + " · " + reply)
        reason = "El cliente antiguo aún necesita el campo que se quiere retirar."
        dispute = read(root, "discuss", actor=second, case=case, concern=reason, channel="web")
        assert dispute["next"] == "contested" and "speaker" not in dispute["concern_origins"][second]
        print(caption(dispute["concern_origins"][second]) + " · " + reason)
        print("Hay desacuerdo. Comprobar los consumidores y aplazar solo la retirada del campo.")
    finally:
        project.doCleanups()


def verify_effect(root, other, actor):
    """Exercise both sides of the disposable example. External files preclude receipt reuse."""
    check = """import runpy, sys
save = runpy.run_path('ui/form.py')['save']
dispatch = runpy.run_path(sys.argv[1])['dispatch']
outcomes = [dispatch(save(choice)) for choice in (False, True)]
sys.exit(0 if outcomes == ['draft', 'sent'] else 1)
"""
    result = subprocess.run(
        [
            sys.executable,
            "-IBS",
            ROOT / "run.py",
            "--json",
            "--actor",
            actor,
            "verify",
            "--tag",
            "save-and-confirm",
            "--",
            sys.executable,
            "-IBS",
            "-c",
            check,
            other / "jobs/queue.py",
        ],
        cwd=root,
        check=False,  # The first test deliberately exercises the incompatible pair.
        capture_output=True,
        text=True,
        timeout=8,
    )
    if result.stderr or result.returncode not in (0, 1):
        raise AssertionError(result.stderr[:150])
    row = json.loads(result.stdout)
    assert row["returncode"] == result.returncode and not row["shareable"]
    return row["outcome"]


def effects():
    project = Project()
    project.setUp()
    try:
        root = project.root
        other = project.tree()
        print("MISMA ACCIÓN · ARCHIVOS Y RAMAS DISTINTOS")
        left = read(root, "plan", title="Guardar sin enviar", paths=["ui/form.py"])
        right = read(other, "plan", title="Enviar al guardar", paths=["jobs/queue.py"])
        hint = right["related"][0]
        assert (hint["code"], hint["confidence"], hint["next"]) == (
            "intent-review",
            "inferred",
            "inform",
        )
        print("Dos planes · Guardar sin enviar / Enviar al guardar")
        print("Posible discrepancia · " + hint["action"])
        put(root, "docs/rules.md", "# Envío de pedidos\nUn envío requiere confirmación aparte.\n")
        location = read(root, "status", actor=left["id"], topic="Envío de pedidos")["references"][
            "matches"
        ][0]
        assert location == {"path": "docs/rules.md", "line": 1}
        print(
            f"Regla de ejemplo en {location['path']}:{location['line']} · Solo se envía tras confirmar."
        )
        read(
            root, "plan", actor=left["id"], decide={"order.submit": "explicit"}, source=location["path"]
        )
        change = read(other, "plan", actor=right["id"], propose={"order.submit": "on-save"})
        assert change["related"][0]["code"] == "proposal"
        assert change["related"][0]["sources"] == ["docs/rules.md"]
        print("La sesión que propuso el envío automático recibe la referencia para comprobar la regla.")
        put(root, "ui/form.py", "def save(confirmed): return {'confirmed': confirmed}\n")
        put(other, "jobs/queue.py", "def dispatch(order): return 'sent'\n")
        aligned = read(
            other,
            "plan",
            actor=right["id"],
            title="Enviar tras confirmar",
            propose={"order.submit": "explicit"},
        )
        assert not any(a["code"] == "proposal" for a in aligned["related"])
        assert verify_effect(root, other, left["id"]) == "failed"
        print(
            "Los planes coinciden, pero la prueba conjunta detecta que guardar todavía envía el pedido."
        )
        put(
            other,
            "jobs/queue.py",
            "def dispatch(order): return 'sent' if order['confirmed'] else 'draft'\n",
        )
        assert verify_effect(root, other, left["id"]) == "passed"
        print(
            "Comprobado con ambas implementaciones · Guardar conserva el borrador y confirmar lo envía."
        )
    finally:
        project.doCleanups()


def demo():
    project = Project()
    project.setUp()
    try:
        provider, consumer = fixture(project)
        root = project.root
        status = read(root, "status", actor=consumer)
        alerts = {h["code"]: h for h in status["alerts"]}
        print("DOS WORKTREES  ·  API y móvil")
        print("1.  " + alerts["contract-mismatch"]["action"])
        print("2.  Campo retirado en " + alerts["api-field-removed"]["evidence"])
        message = read(root, "inbox", actor=consumer)["messages"][0]
        assert message["sender"] == provider
        print("3.  Buzón local · " + message["body"])
        read(root, "ack", actor=consumer, message_id=message["id"])
        put(root, "mobile/Card.ts", "const data=fetch('/api/orders/42'); show(data.total)")
        read(root, "plan", actor=consumer, paths=["mobile/Card.ts"], use={"orders": "v2"})
        after = read(root, "status", actor=consumer)
        critical = [h["code"] for h in after["alerts"] if h["severity"] == "high"]
        assert not critical and after["unread"] == 0
        print(f"4.  Cliente adaptado a total y v2 · {len(critical)} avisos altos")
        print("5.  Pruebas de Order · " + json.dumps(read(root, "impact", paths=["common.ts"])["tests"]))
    finally:
        project.doCleanups()


if __name__ == "__main__":
    same_client()
    effects()
    demo()
