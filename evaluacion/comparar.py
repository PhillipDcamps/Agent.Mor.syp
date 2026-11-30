"""Compara varios modelos con el mismo banco de conversaciones (HU-1.4).

Uso:
    python -m evaluacion.comparar deepseek/deepseek-chat anthropic/claude-sonnet-5-5
    python -m evaluacion.comparar deepseek/deepseek-chat anthropic/claude-sonnet-5-5 --categoria objecion_precio
Cada proveedor necesita su clave en el entorno (DEEPSEEK_API_KEY, ANTHROPIC_API_KEY, OPENAI_API_KEY...).
Si un modelo no se puede ejecutar (por ejemplo, falta la clave), aparece en la tabla con el motivo y se sigue con los demás.
"""
import argparse
from datetime import datetime
from pathlib import Path

from .ejecutar import cargar_escenarios, correr_banco, guardar


def tabla_md(resultados: list[dict]) -> str:
    L = ["| Modelo | Pasan | Con fallas | Avisos | Correcciones | Mensajes seguros | Tokens/conv | Costo/conv (US$) | Seg/conv |",
         "|---|---|---|---|---|---|---|---|---|"]
    for r in resultados:
        if r.get("error"):
            L.append(f"| {r['modelo']} | no se pudo ejecutar: {r['error']} | | | | | | | |")
            continue
        s = r["resumen"]
        costo = s["costo_usd_por_conversacion"] if s["costo_usd_por_conversacion"] is not None else "n/d"
        L.append(f"| {r['modelo']} | {s['pasan']}/{s['escenarios']} | {s['con_fallas']} | {s['avisos']} | {s['correcciones']} "
                 f"| {s['mensajes_seguros']} | {s['tokens_por_conversacion']} | {costo} | {s['segundos_por_conversacion']} |")
    return "\n".join(L)


def por_escenario_md(resultados: list[dict]) -> str:
    ok = [r for r in resultados if not r.get("error")]
    if not ok:
        return ""
    L = ["| Escenario | " + " | ".join(r["modelo"] for r in ok) + " |", "|---|" + "---|" * len(ok)]
    for i, d in enumerate(ok[0]["detalle"]):
        celdas = []
        for r in ok:
            ev = r["detalle"][i]["evaluacion"]
            celdas.append("OK" if ev["ok"] else f"FALLA ({len(ev['fallas'])})")
        L.append(f"| {d['evaluacion']['id']} | " + " | ".join(celdas) + " |")
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description="Comparar modelos con el banco de conversaciones")
    ap.add_argument("modelos", nargs="+")
    ap.add_argument("--ids", nargs="*")
    ap.add_argument("--categoria")
    ap.add_argument("--temperatura", type=float, default=0.0)
    ap.add_argument("--salida", default="resultados")
    a = ap.parse_args()
    escenarios = cargar_escenarios(ids=a.ids, categoria=a.categoria)
    resultados = []
    for modelo in a.modelos:
        print(f"\n=== {modelo} ===")
        try:
            r = correr_banco(modelo, escenarios, a.temperatura)
            guardar(r, Path(a.salida))
        except Exception as e:
            r = {"modelo": modelo, "error": f"{type(e).__name__}: {e}"}
        resultados.append(r)
    texto = (f"# Comparación de modelos · {datetime.now():%Y-%m-%d %H:%M}\n\n"
             f"Mismo banco ({len(escenarios)} escenarios), temperatura {a.temperatura}.\n\n"
             f"{tabla_md(resultados)}\n\n## Por escenario\n\n{por_escenario_md(resultados)}\n")
    carpeta = Path(a.salida)
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / f"comparacion_{datetime.now():%Y%m%d-%H%M}.md"
    ruta.write_text(texto, encoding="utf-8")
    print("\n" + tabla_md(resultados) + f"\n\nReporte: {ruta}")


if __name__ == "__main__":
    main()
