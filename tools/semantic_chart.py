"""Build the offline coverage and latency comparison from measured data."""

import json
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
STYLE = """
:root{color-scheme:light dark;--quiet:color-mix(in srgb,currentColor 73%,transparent);
--line:color-mix(in srgb,currentColor 15%,transparent);
--old:color-mix(in srgb,currentColor 53%,transparent);
--fast:var(--chart-1,light-dark(#126e86,#65ccdf));--deep:var(--chart-2,light-dark(#2e8156,#81d3a4))}
*{box-sizing:border-box}
body{margin:0;color:var(--foreground,light-dark(#182635,#eff3fa));font:14px/1.45 var(--font-sans,system-ui,sans-serif);
font-variant-numeric:tabular-nums}
main{display:grid;grid-template-columns:auto auto 1fr;gap:12px 3px;align-items:center}
section,footer{grid-column:1/-1}
input{position:absolute;opacity:0;width:1px;height:1px}
label{border-radius:var(--radius,7px);color:var(--quiet);font-weight:550;padding:6px 10px;font-size:13px;cursor:pointer}
input:focus-visible+label{outline:2px solid var(--ring,currentColor);outline-offset:1px}
label:hover{color:inherit}
input:checked+label{color:inherit;background:var(--secondary,color-mix(in srgb,currentColor 10%,transparent))}
section{display:none}
#pilot:checked~.pilot,#fixture:checked~.fixture,#imports:checked~.imports{display:grid;gap:12px}
label{justify-self:start}
.imports .measure{grid-template-columns:7.4em minmax(2em,1fr) 6em}
.imports strong{display:block}
.imports h2{margin:0;font-weight:600;font-size:16px}
header, .measure, .stats, footer{display:grid;gap:12px}
header,.measure{grid-template-columns:8.2em 1fr 6em 5.4em 5.1em;align-items:center}
header,small,p{font-size:12px;color:var(--quiet)}
header>span,.measure>span{text-align:right}
header>span:first-child{text-align:left;grid-column:1/3}
b{font-weight:600}
.measure span:nth-child(3){font-weight:650}
.track{height:11px;background:color-mix(in srgb,currentColor 9%,transparent);border-radius:4px;overflow:hidden}
.track div{height:11px;background:var(--tone);border-radius:4px}
.stats{grid-template-columns:repeat(2,1fr);border-block:1px solid var(--line);padding:12px 0;margin-top:4px}
.stats div{display:grid;gap:2px;align-content:start}
strong{letter-spacing:-.5px;font-size:22px;line-height:1.2}
p{margin:0}
footer{grid-template-columns:repeat(2,1fr);row-gap:4px}
footer small{grid-column:1/-1}
footer b{display:block;font-size:13px}
footer span{font-size:14px;white-space:nowrap}
@media(max-width:500px){
main{gap:10px 2px}header,.measure{grid-template-columns:7.8em 1fr 5.2em 4.8em;gap:7px;font-size:12px}
header span:last-child,.measure span:nth-child(5){display:none}
label{font-size:12px;padding:6px 8px}.stats{gap:9px}strong{font-size:19px}
footer b,footer span{font-size:12px}
}
@media(max-width:330px){header,.measure{grid-template-columns:6.3em 1fr 4.8em 4em;gap:4px}label{font-size:11px;padding-inline:5px}}
"""


def number(n):
    return f"{int(n):,}".replace(",", "\u202f")


def unit(n, divisor=1):
    return f"{float(n) / divisor:.2f}".replace(".", ",")


def panel(data, case):
    samples = data[case]
    rows = []
    for key, tone, title in (
        ("before", "old", "1.0 · Original"),
        ("fast", "fast", "1.1 · Rápida"),
        ("deep", "deep", "1.1 · Ampliada"),
    ):
        row = samples[key]
        count, total = int(row["matched"]), int(row["literal_imports"])
        if not 0 <= count <= total or not total:
            raise ValueError("Invalid reference set")
        width = 100 * count / total
        rows.append(
            f'<div class="measure" style="--tone:var(--{tone})"><b>{title}</b>'
            f'<div class="track" aria-hidden="true"><div style="width:{width:.3f}%"></div></div>'
            f"<span>{count} / {total}</span><span>{unit(row['cold_ms'], 1000)} s</span>"
            f"<span>{number(row['first_indexed'])}</span></div>"
        )
    deep = samples["deep"]
    coverage = deep["final_coverage"]
    if case == "pilot":
        context = (
            "Referencias literales a <b>@sce/db-types</b> en TypeScript del piloto. "
            "Es una comprobación de un módulo concreto. La cobertura global sigue siendo parcial."
        )
        value = f"{number(coverage['reused'])} / {number(coverage['eligible'])}"
        note = "Archivos reutilizados en la última lectura amplia"
    else:
        value = number(deep["one_edit_parsed"])
        misses = int(deep["false_positives"])
        note = "Archivos que requirieron análisis tras una edición"
        context = (
            f"Seis consumidores conocidos entre {number(coverage['eligible'])} archivos de prueba. "
            f"La consulta ampliada produjo {misses} falsos positivos en {int(deep['controls'])} controles."
        )
    return f"""<section class="{case}">
<header><span>Importadores directos detectados</span><span>Hallados</span><span>En frío</span><span>Fuentes</span></header>
{"".join(rows)}
<div class="stats">
<div><strong>{unit(deep["warm_median_ms"], 1000)} s</strong><small>Mediana al repetir la consulta ampliada ({int(data["warm_runs"])} veces)</small></div>
<div><strong>{value}</strong><small>{note}</small></div>
</div><p>{context}</p></section>"""


def import_panel(quick, deep):
    """Keep the smaller, time-bounded round visible alongside the expanded run."""
    if not deep.get("deep") or any(
        quick[k] != deep[k] for k in ("head", "typescript", "candidates", "unreadable")
    ):
        raise ValueError("The compiler samples must describe the same checkout and inputs")
    counts = {row["specifier"]: row["ast"] for row in quick["targets"]}
    if counts != {row["specifier"]: row["ast"] for row in deep["targets"]}:
        raise ValueError("Different TypeScript reference sets")
    total = sum(counts.values())
    rows = []
    series = [(quick, "fast", "Rápida")]
    if repeat := quick.get("repeat"):
        if repeat["head"] != quick["head"] or counts != {
            row["specifier"]: row["ast"] for row in repeat["targets"]
        }:
            raise ValueError("The repeated lookup uses a different reference set")
        series = [(quick, "fast", "Rápida A"), (repeat, "fast", "Rápida B")]
    for source, tone, name in [*series, (deep, "deep", "Ampliada")]:
        hits = sum(row["matched"] for row in source["targets"])
        if not 0 <= hits <= total or not total:
            raise ValueError("Invalid importer count")
        rows.append(
            f'<div class="measure" style="--tone:var(--{tone})"><b>{name}</b>'
            f'<div class="track" aria-hidden="true"><div style="width:{100 * hits / total:.3f}%"></div></div>'
            f"<span>{number(hits)} / {number(total)}</span></div>"
        )
    coverage = deep["coverage"]
    return f"""<section class="imports"><h2>Importaciones detectadas en SCEAutomation</h2>
{"".join(rows)}
<p>Referencia de TypeScript para {number(len(counts))} módulos. Cada consulta comenzó sin caché.
La rápida puede omitir archivos por su límite de tiempo. Usa la ampliada si cambia un contrato.</p>
<div class="stats">
<div><strong>{number(coverage["indexed"])} / {number(coverage["eligible"])}</strong><small>Archivos examinados en el proyecto</small></div>
<div><strong>{number(coverage["unresolved_aliases"])}</strong><small>Alias sin resolver en el proyecto</small></div>
</div><p>La cobertura del proyecto sigue siendo parcial. La comparación mide relaciones conocidas de la muestra.</p>
</section>"""


def chart(semantic, timings, quick, deep):
    git = timings["git_runs"]
    measures = []
    for key, name in (("commit", "Commit"), ("merge_ff", "Merge rápido")):
        before, after = (unit(git[key][k]["p50"]) for k in ("before", "after"))
        measures.append(f"<div><b>{name}</b><span>{before} → {after} ms</span></div>")
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Workmesh · cobertura y tiempo de análisis</title><style>{STYLE}</style></head>
<body><main aria-label="Cobertura y tiempos locales">
<input type="radio" id="imports" name="scenario" checked><label for="imports">4 módulos</label>
<input type="radio" id="pilot" name="scenario"><label for="pilot">Antes y ahora</label>
<input type="radio" id="fixture" name="scenario"><label for="fixture">Simulación</label>
{import_panel(quick, deep)}{panel(semantic, "pilot")}{panel(semantic, "fixture")}
<footer>{"".join(measures)}
<small>Sin instalar → con Workmesh 1.1 · Medianas de {int(git["commit"]["before"]["n"])} rondas por entorno en repositorios temporales.</small>
</footer></main></body></html>
"""


if __name__ == "__main__":
    values = [
        json.loads((DOCS / name).read_bytes())
        for name in (
            "semantic-benchmark.json",
            "benchmark.json",
            "import-check.json",
            "import-deep.json",
        )
    ]
    (DOCS / "semantic-performance.html").write_text(chart(*values), encoding="utf-8")
