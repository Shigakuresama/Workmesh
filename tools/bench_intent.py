"""Measure title-only leads in a fresh interpreter against a trusted local release.

No embeddings, model, Git metadata, files or user histories participate in this probe.
These are synthetic tasks, including ambiguous language that can defeat a rule.
"""

import argparse
import json
import sys
from pathlib import Path

# True means a human should compare effects. It does not mean the program may block.
PAIRS = (
    (True, "Publicar resumen al confirmar", "No publicar resumen al confirmar"),
    (True, "Delete audit snapshots", "Keep audit snapshots"),
    (True, "Generar recibos antes del cobro", "Generar recibos después del cobro"),
    (True, "Pedir licencia solo si falta", "Pedir licencia incluso si existe"),
    (True, "Retry invoice sync", "Check invoice sync then wait"),
    (True, "Minimizar latencia", "Maximizar latencia"),
    (True, "Parar el lote si falta la tarifa", "Continuar el lote aunque no haya tarifa"),
    (True, "Guardar notas únicamente en el equipo", "Sincronizar las notas al guardarlas"),
    (False, "Publicar resumen al confirmar", "No publicar factura al confirmar"),
    (False, "Keep audit snapshots", "Delete session tokens"),
    (False, "Verificar recibos antes del cobro", "Verificar recibos después del cobro"),
    (False, "Comprobar el código del producto", "Pedir licencia solo si falta"),
    (False, "Retry invoice sync", "Check photo sync then wait"),
    (False, "Minimizar latencia", "Maximizar precisión"),
    (False, "Mostrar saldo disponible", "Mostrar saldo disponible"),
    (False, "No eliminar la sesión de edición", "Conservar la sesión de edición"),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runner", type=Path, help="Trusted copy of run.py")
    args = parser.parse_args()
    sys.path.insert(0, str(args.runner.resolve(strict=True).parent))
    from workmesh import __version__
    from workmesh.analysis import compare

    def node(key, title):
        return {
            "id": key,
            "kind": "session",
            "phase": "active",
            "title": title,
            "claims": [],
            "files": {},
        }

    def result(a, b):
        return next(
            (h["code"] for h in compare(a, b) if h["code"] in ("intent-review", "intent-clue")), None
        )

    hits = []
    for i, (related, first, second) in enumerate(PAIRS, 1):
        a, b = node("a", first), node("b", second)
        code = result(a, b)
        if code != result(b, a):
            raise AssertionError(f"Pair {i} is order-dependent")
        hits.append({"id": i, "expected": related, "signal": code})
    print(
        json.dumps(
            {
                "version": __version__,
                "cases": hits,
                "detected": sum(r["expected"] and bool(r["signal"]) for r in hits),
                "unrelated": sum(not r["expected"] and bool(r["signal"]) for r in hits),
                "private_clues": sum(r["signal"] == "intent-clue" for r in hits),
            }
        )
    )


if __name__ == "__main__":
    main()
