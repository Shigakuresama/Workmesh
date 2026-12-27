"""Render a self-contained comparison from the recorded measurements."""

import json
import math
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
STYLE = """
:root {color-scheme:light dark}
body {margin:0; font: 14px/1.45 var(--font-sans,system-ui,sans-serif); color:var(--foreground,light-dark(#172033,#eef3fa))}
section {margin:4px 0 10px; display:grid;gap:16px}
.top {display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
strong {font-size:15px;letter-spacing:-.2px}
.key,.detail {font-size:12px;color:color-mix(in srgb, currentColor 82%, transparent)}
.key {display:flex;gap:16px}
.key span {display:inline-flex;align-items:center;gap:6px}
i {width:10px;height:10px;display:inline-block;border-radius:3px}
.before {background-color:var(--chart-3,#7789a7)}
.after {background-color:var(--chart-1,#148679)}
.grid {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px 28px}
.plot {display:grid;gap:7px;align-content:start;min-width:0}
.plot h3 {margin:0 0 2px;font-weight:550;font-size:13px;display:flex;justify-content:space-between;gap:8px}
.line {display:grid;grid-template-columns:minmax(0,1fr) 5em;gap:10px;align-items:center}
.rail {background:var(--secondary,light-dark(#ecf0f5,#293344));height:11px;border-radius:2px;overflow:hidden}
.bar {height:100%;border-radius:2px}
.value {font-variant-numeric:tabular-nums;text-align:right;font-size:13px}
.delta {font:12px var(--font-mono,monospace);color:color-mix(in srgb, currentColor 82%, transparent);white-space:nowrap}
.bottom {padding-top:11px;border-top:1px solid var(--border, light-dark(#d8dee8,#405069));display:flex;flex-wrap:wrap;gap:10px 26px}
.bottom b {font-size:16px;font-weight:600;font-variant-numeric:tabular-nums}
.bottom div {display:grid;gap:1px}
@media (max-width:560px) {.grid{grid-template-columns:1fr;gap:14px}.bottom {gap:8px 16px}.bottom b{font-size:14px}}
"""


def label(n):
    return f"{n:.2f}".replace(".", ",")


def chart(data):
    runs = data["git_runs"]
    top = math.ceil(max(src["p95"] for k in runs.values() for src in k.values()) / 5) * 5
    n = runs["commit"]["before"]["n"]
    plots = []
    for key, title in [("commit", "Commit"), ("merge_ff", "Merge rápido")]:
        bars = []
        for variant, badge in (("before", "Antes"), ("after", "Con Workmesh")):
            ms = runs[key][variant]["p50"]
            bars.append(
                f'<div class="line" aria-label="{badge}, {label(ms)} milisegundos">'
                f'<div class="rail"><div class="bar {variant}" style="width:{100 * ms / top:.3f}%"></div></div>'
                f'<div class="value">{label(ms)} ms</div></div>'
            )
        diff = runs[key]["after"]["p50"] - runs[key]["before"]["p50"]
        delta = ("+" if diff > 0 else "−" if diff < 0 else "") + label(abs(diff))
        plots.append(
            f'<div class="plot"><h3>{title}<span class="delta">{delta} ms</span></h3>{"".join(bars)}</div>'
        )
    events = data["events"]
    tasks = data["optional_executions"]
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Workmesh · mediciones locales</title><style>{STYLE}</style></head><body>
<section aria-label="Medianas de las operaciones Git">
<div class="top"><strong>Tiempo de Git · mediana</strong>
<div class="key"><span><i class="before"></i>Antes</span><span><i class="after"></i>Con Workmesh</span></div></div>
<div class="grid">{"".join(plots)}</div>
<div class="detail">{n} muestras por operación y perfil. Escala de 0 a {top} ms. Repositorios temporales locales sin validaciones del producto. Las diferencias caben en la variación observada.</div>
<div class="bottom">
<div><b>{label(events["edit_pre"]["p50"])} ms</b><span class="detail">Antes de editar</span></div>
<div><b>{label(events["edit_post"]["p50"])} ms</b><span class="detail">Después de editar</span></div>
<div><b>{data["empty_hot_edit_responses"]} de {data["hot_edit_responses"]}</b><span class="detail">Eventos sin aviso repetido</span></div>
<div><b>{tasks["before"]} → {tasks["after"]}</b><span class="detail">Ejecuciones de la prueba opcional</span></div>
</div></section></body></html>
"""


if __name__ == "__main__":
    (DOCS / "performance.html").write_text(
        chart(json.loads((DOCS / "benchmark.json").read_bytes())), encoding="utf-8"
    )
