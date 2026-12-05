"""Corre el banco de conversaciones de prueba contra un modelo (HU-1.3).

Uso:
    python -m evaluacion.ejecutar                      # todo el banco con el modelo de .env (MOR_MODEL)
    python -m evaluacion.ejecutar --modelo deepseek/deepseek-chat
    python -m evaluacion.ejecutar --categoria objecion_precio
    python -m evaluacion.ejecutar --ids S01-saludo S11-rechazo-explicito
Genera un reporte .json y otro .md en la carpeta 'resultados'.
"""
import argparse
import copy
import json
import re
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path

import dspy

from mor import data
from mor.distribuidores import RegistroDistribuidores
from mor.agent import MorAgent, crear_adaptador
from mor.config import SETTINGS
from mor.data import Almacen
from mor.catalogo import Catalogo
from mor.reglas import ReglasPublicadas
from mor.ubicacion import ServicioDistancia

from .osm_falso import OSMFalso

from .checks import evaluar_escenario

RAIZ = Path(__file__).parent
RUTA_ESCENARIOS = RAIZ / "escenarios.json"
RUTA_PRECIOS = RAIZ / "precios.json"


def cargar_escenarios(ruta: Path = RUTA_ESCENARIOS, ids=None, categoria=None) -> list[dict]:
    todos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    if ids:
        todos = [e for e in todos if e["id"] in ids]
    if categoria:
        todos = [e for e in todos if e["categoria"] == categoria]
    return todos


def _precios() -> dict:
    try:
        return json.loads(RUTA_PRECIOS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _uso(lm, desde: int, modelo: str) -> dict:
    """Tokens y costo de las llamadas al modelo hechas desde la posición `desde` del historial."""
    entradas = lm.history[desde:]
    pt = ct = 0
    costo, hay_costo = 0.0, False
    for e in entradas:
        u = e.get("usage") or {}
        pt += u.get("prompt_tokens", 0) or 0
        ct += u.get("completion_tokens", 0) or 0
        if e.get("cost") is not None:
            costo += e["cost"]
            hay_costo = True
    if not hay_costo:
        p = _precios().get(modelo)  # {"entrada": USD por millón de tokens, "salida": USD por millón}
        if p:
            costo, hay_costo = pt / 1e6 * p["entrada"] + ct / 1e6 * p["salida"], True
    return {"llamadas": len(entradas), "tokens_entrada": pt, "tokens_salida": ct,
            "costo_usd": costo if hay_costo else None}


def armar_almacen(carpeta: Path) -> Almacen:
    """Almacén del banco: reglas provisionales (semilla), catálogo de demostración, un distribuidor y mapa simulado.

    Así los resultados no dependen de lo que haya publicado el equipo comercial, de lo que haya cargado la tienda ni de
    internet.
    """
    catalogo = Catalogo(carpeta / "catalogo.db", set(data.TIENDAS), data.PRODUCTOS_FIJOS, data.PREFIJOS_PRODUCTO)
    catalogo.cargar_json(Path(__file__).with_name("catalogo_demo.json"))
    # Mapa simulado (evaluacion/osm_falso.py): las distancias son siempre las mismas.
    ubicacion = ServicioDistancia(carpeta / "ubicacion.db", http=OSMFalso(), espera=lambda s: None,
                                  tiendas_validas=set(data.TIENDAS))
    ubicacion.guardar_punto_tienda("seda_pecado", "Calle 50 # 70-10", "Medellín", "Laureles", usuario="banco")
    # Distribuidor de prueba: los escenarios de distribuidores usan el ID DIS-001.
    distribuidores = RegistroDistribuidores(carpeta / "distribuidores.db")
    distribuidores.agregar("Marcela Ríos", "3015550101", "Envigado", usuario="banco", distribuidor_id="DIS-001")
    return Almacen(reglas=ReglasPublicadas(solo_semilla=True, tiendas_validas=set(data.TIENDAS)), catalogo=catalogo,
                   ubicacion=ubicacion, distribuidores=distribuidores)


def correr_escenario(esc: dict, lm, modelo: str) -> dict:
    """Ejecuta una conversación con un agente nuevo y devuelve lo ocurrido en cada turno."""
    copia_distancias = copy.deepcopy(data.DISTANCIAS_KM)
    for tienda, tabla in esc.get("distancias_km", {}).items():
        data.DISTANCIAS_KM[tienda] = dict(tabla)
    carpeta = tempfile.mkdtemp(prefix="mor-banco-")
    almacen = armar_almacen(Path(carpeta))
    agente = MorAgent(almacen=almacen, cliente_id=f"eval-{esc['id']}", canal="evaluacion")
    turnos, error = [], None
    desde, t0 = len(lm.history), time.time()
    try:
        for mensaje in esc["turnos"]:
            out = agente(mensaje_cliente=mensaje)
            turnos.append({
                "cliente": mensaje, "respuesta": out.respuesta, "respuesta_original": out.respuesta_original,
                "pasos": [{**p, "observacion": str(p["observacion"])[:300]} for p in out.pasos],
                "problemas_crudos": out.problemas_crudos, "problemas_finales": out.problemas_finales,
                "fallback": out.fallback, "lectura": out.lectura, "error_modelo": out.error_modelo, "estado": out.estado_interno.model_dump()})
    except Exception as e:  # un fallo del modelo o de la red no debe frenar el banco completo
        error = f"{type(e).__name__}: {e}"
    finally:
        data.DISTANCIAS_KM.clear()
        data.DISTANCIAS_KM.update(copia_distancias)
        shutil.rmtree(carpeta, ignore_errors=True)
    return {
        "turnos": turnos, "error": error, "segundos": round(time.time() - t0, 1),
        "escalamientos": len(almacen.escalamientos), "cotizaciones": len(almacen.cotizaciones),
        "enlaces_pago": len(almacen.enlaces_pago), "leads": len(almacen.leads),
        "resultados": [r.resultado for r in almacen.resultados],
        "notificaciones": [n["tipo"] for n in almacen.notificaciones],
        "uso": _uso(lm, desde, modelo),
    }


def correr_banco(modelo: str, escenarios: list[dict], temperatura: float = 0.0, progreso=print) -> dict:
    lm = dspy.LM(modelo, temperature=temperatura, max_tokens=1500, cache=False)  # sin caché: mide costo real
    detalle = []
    with dspy.context(lm=lm, adapter=crear_adaptador()):
        for i, esc in enumerate(escenarios, start=1):
            res = correr_escenario(esc, lm, modelo)
            ev = evaluar_escenario(esc, res)
            detalle.append({"escenario": esc, "resultado": res, "evaluacion": ev})
            if progreso:
                progreso(f"[{i}/{len(escenarios)}] {esc['id']}: {'OK' if ev['ok'] else 'FALLA'}"
                         f" ({res['segundos']} s)")
    return {"modelo": modelo, "temperatura": temperatura, "fecha": datetime.now().isoformat(timespec="seconds"),
            "resumen": resumir(detalle), "detalle": detalle}


def resumir(detalle: list[dict]) -> dict:
    n = len(detalle) or 1
    costos = [d["resultado"]["uso"]["costo_usd"] for d in detalle]
    return {
        "escenarios": len(detalle),
        "pasan": sum(d["evaluacion"]["ok"] for d in detalle),
        "con_fallas": sum(not d["evaluacion"]["ok"] for d in detalle),
        "avisos": sum(len(d["evaluacion"]["avisos"]) for d in detalle),
        "correcciones": sum(len(d["evaluacion"]["correcciones"]) for d in detalle),
        "mensajes_seguros": sum(d["evaluacion"]["mensajes_seguros"] for d in detalle),
        "tokens_por_conversacion": round(sum(d["resultado"]["uso"]["tokens_entrada"] + d["resultado"]["uso"]["tokens_salida"]
                                             for d in detalle) / n),
        "costo_usd_por_conversacion": (round(sum(costos) / n, 5) if all(c is not None for c in costos) and detalle else None),
        "segundos_por_conversacion": round(sum(d["resultado"]["segundos"] for d in detalle) / n, 1),
    }


def reporte_md(r: dict) -> str:
    s = r["resumen"]
    costo = f"US$ {s['costo_usd_por_conversacion']}" if s["costo_usd_por_conversacion"] is not None else "n/d (ver evaluacion/precios.json)"
    L = [f"# Banco de conversaciones · {r['modelo']}", "", f"Fecha: {r['fecha']} · temperatura {r['temperatura']}", "",
         "| Métrica | Valor |", "|---|---|",
         f"| Escenarios que pasan | {s['pasan']} de {s['escenarios']} |",
         f"| Escenarios con fallas | {s['con_fallas']} |",
         f"| Avisos de estilo | {s['avisos']} |",
         f"| Correcciones de la verificación (el modelo se equivocó y se corrigió) | {s['correcciones']} |",
         f"| Mensajes seguros usados (la corrección no alcanzó) | {s['mensajes_seguros']} |",
         f"| Tokens por conversación | {s['tokens_por_conversacion']} |",
         f"| Costo por conversación | {costo} |",
         f"| Segundos por conversación | {s['segundos_por_conversacion']} |", "", "## Por escenario", ""]
    for d in r["detalle"]:
        ev = d["evaluacion"]
        L.append(f"### {'OK   ' if ev['ok'] else 'FALLA'} · {ev['id']} ({ev['categoria']})")
        L.append(d["escenario"]["descripcion"])
        for t in d["resultado"]["turnos"]:
            L += ["", f"- Cliente: {t['cliente']}", f"- Mor: {t['respuesta']}"]
        for etiqueta, lista in (("Fallas", ev["fallas"]), ("Avisos", ev["avisos"]), ("Correcciones", ev["correcciones"])):
            if lista:
                L += ["", f"{etiqueta}:"] + [f"  - {x}" for x in lista]
        L.append("")
    return "\n".join(L)


def guardar(r: dict, carpeta: Path) -> Path:
    carpeta.mkdir(parents=True, exist_ok=True)
    base = f"{datetime.now():%Y%m%d-%H%M}_{re.sub(r'[^A-Za-z0-9]+', '-', r['modelo']).strip('-')}"
    (carpeta / f"{base}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    ruta_md = carpeta / f"{base}.md"
    ruta_md.write_text(reporte_md(r), encoding="utf-8")
    return ruta_md


def main() -> None:
    ap = argparse.ArgumentParser(description="Banco de conversaciones de prueba de Mor")
    ap.add_argument("--modelo", default=SETTINGS.modelo)
    ap.add_argument("--ids", nargs="*")
    ap.add_argument("--categoria")
    ap.add_argument("--temperatura", type=float, default=0.0)
    ap.add_argument("--salida", default="resultados")
    a = ap.parse_args()
    escenarios = cargar_escenarios(ids=a.ids, categoria=a.categoria)
    if not escenarios:
        raise SystemExit("No hay escenarios con ese filtro.")
    r = correr_banco(a.modelo, escenarios, a.temperatura)
    ruta = guardar(r, Path(a.salida))
    s = r["resumen"]
    print(f"\n{s['pasan']} de {s['escenarios']} escenarios pasan · {s['avisos']} avisos · "
          f"{s['correcciones']} correcciones · {s['tokens_por_conversacion']} tokens/conv · "
          f"{s['segundos_por_conversacion']} s/conv\nReporte: {ruta}")


if __name__ == "__main__":
    main()
