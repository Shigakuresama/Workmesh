"""Render the paired hook measurements as a compact, self-contained comparison."""

import json
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"

PAGE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Workmesh · detección de discrepancias y tiempos de edición</title>
<style>
:root{color-scheme:light dark;--dim:color-mix(in srgb,currentColor 74%,transparent);
--rule:color-mix(in srgb,currentColor 18%,transparent);
--old:color-mix(in srgb,currentColor 54%,transparent);
--new:var(--chart-2,#0d9488)}
body{margin:0;font:14px/1.45 var(--font-sans,system-ui,sans-serif);color:var(--foreground,CanvasText)}
*{box-sizing:border-box}p{margin:0}strong{font-weight:630}
.legend,.measure{display:flex;align-items:center;gap:8px 18px;flex-wrap:wrap}
.legend{font-size:13px;padding:3px 0 12px}.legend p{color:var(--dim);margin-right:auto}
.legend span{display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
.legend i{display:inline-block;height:9px;width:16px;border-radius:2px}
.old{background-color:var(--old)}.new{background-color:var(--new)}
.measure{padding:14px 0 6px;border-top:1px solid var(--rule);justify-content:space-between}
.controls{display:inline-flex;gap:2px;background:color-mix(in srgb,currentColor 6%,transparent);border-radius:8px;padding:3px}
button{border:1px solid transparent;background:transparent;font:inherit;font-size:12px;color:inherit;border-radius:6px;padding:6px 10px;cursor:pointer}
button[aria-pressed=true]{background:var(--card,Canvas);border-color:var(--rule);font-weight:600}
button:focus-visible{outline:2px solid var(--new);outline-offset:1px}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:12px 28px;padding:3px 0 16px}
.row{display:grid;grid-template-columns:1fr auto;gap:5px 10px;align-items:center;margin-top:8px}
.row b{display:block;height:9px;border-radius:0 3px 3px 0}
.row span{text-align:right;min-width:23px;font:13px var(--font-mono,monospace);font-variant-numeric:tabular-nums}
.track{border-left:1px solid var(--rule);background:color-mix(in srgb,currentColor 5%,transparent)}
small{display:block;color:var(--dim);font-size:12px;line-height:1.45}
@media(max-width:470px){.pair{grid-template-columns:1fr}.legend{gap:7px 13px}.measure{padding:12px 0 8px}.legend p{flex-basis:100%}}
</style></head><body>
<div class="legend"><p>16 pares de tareas · Solo a partir del título</p>
<span><i class="old"></i>1.2.0</span><span><i class="new"></i>1.3.0</span></div>
<section class="pair" id="counts" aria-label="Pistas que recibió el agente"></section>
<small>En la versión 1.3, tres detecciones piden una comprobación silenciosa. Dos discrepancias quedaron sin detectar. Las pistas no prueban un conflicto.</small>
<div class="measure"><strong>Tiempo por evento de edición</strong>
<div class="controls" aria-label="Estadística de tiempo" role="group">
<button data-mode="median" aria-pressed="true">Mediana</button>
<button data-mode="max" aria-pressed="false">Máximo</button></div></div>
<section class="pair" id="times" aria-live="polite"></section>
<small>ROUNDS rondas por versión en macOS, con un proceso nuevo por evento. En las ediciones del mismo archivo, cada versión preparó un único aviso. El tiempo excluye la consulta de T3 al enviar un mensaje.</small>
<script>
const sample=DATA;
const versions=[["previous","old","1.2.0"],["current","new","1.3.0"]];
const fmt=x=>x.toLocaleString("es-ES",{maximumFractionDigits:1});
function render(group,rows,max,unit=""){
 const el=document.getElementById(group);
 el.replaceChildren();
 for(const [label,key] of rows){
  const box=document.createElement('div');
  const title=document.createElement('p');title.textContent=label;box.append(title);
  const chart=document.createElement('div');chart.className="row";
  for(const [v,cls,name] of versions){
   const x=sample[v][key];
   const track=document.createElement('div');track.className='track';track.setAttribute('aria-hidden','true');
   const bar=document.createElement('b');bar.className=cls;bar.style.width=(100*x/max)+"%";track.append(bar);
   const value=document.createElement('span');value.textContent=fmt(x)+unit;
   value.setAttribute('aria-label',"Versión "+name+", "+value.textContent);
   chart.append(track,value);
  }
  box.append(chart);el.append(box);
 }
}
function draw(mode){
 const rows=[["Archivo sin coincidencias","fresh_"+mode+"_ms"],["Archivo compartido","shared_"+mode+"_ms"]];
 const max=Math.max(1,...rows.flatMap(([,key])=>versions.map(([v])=>sample[v][key])));
 render("times",rows,max," ms");
 for(const b of document.querySelectorAll("button"))b.setAttribute("aria-pressed",String(b.dataset.mode===mode));
}
render("counts",[["Discrepancias detectadas de 8","detected"],["Falsas alarmas de 8 pares compatibles","unrelated"]],8);
draw("median");
for(const b of document.querySelectorAll("button"))b.onclick=()=>draw(b.dataset.mode);
</script></body></html>
"""


def main():
    data = json.loads((DOCS / "coordination-benchmark.json").read_text(encoding="utf-8"))
    for name, version in (("previous", "1.2.0"), ("current", "1.3.0")):
        result = data[name]
        if result["version"] != version or len(result["cases"]) != 16 or result["user_notices"] != 1:
            raise ValueError("Verify paired measurements before regenerating the chart")
    if (data["current"]["detected"], data["current"]["private_clues"]) != (6, 3):
        raise ValueError("Update the interpretation with the measurements")
    data.pop("git_comparison", None)
    contents = PAGE.replace("ROUNDS", str(int(data["rounds"]))).replace(
        "DATA", json.dumps(data, allow_nan=False).replace("<", "\\u003c")
    )
    (DOCS / "coordination-performance.html").write_text(contents, encoding="utf-8")


if __name__ == "__main__":
    main()
