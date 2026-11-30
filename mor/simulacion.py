"""Simulador de cambios de tarifa (HU-2.4): ¿qué habría pasado con los pedidos históricos si las reglas nuevas
hubieran estado vigentes? No cambia nada: compara dos juegos de reglas.

Archivo de pedidos (JSON), una lista de objetos:
    [{"id": "P-001", "items": [{"producto_id": "SYP-001", "cantidad": 2}], "sector": "Sector Demo"},
     {"id": "P-002", "items": [{"producto_id": "SYP-003"}], "km": 6.5, "condiciones": ["lluvia"]}]
`sector` se busca en la tabla de distancias; `km` fuerza la distancia. Sin ninguno, el pedido se calcula sin domicilio.
`condiciones` son los recargos que aplicaron (lluvia, hora_pico, domingo_festivo, recaudo_efectivo, segunda_parada).

Ingreso estimado = comisión interna + margen del domicilio (tarifa total − pago al domiciliario), como en el
Estado de resultados del Simulador de Tarifas. No resta la estructura fija ni la seguridad social.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Optional

from .cobros import calcular_cobro
from .reglas import ReglasRepo


def cargar_pedidos(ruta) -> list[dict]:
    pedidos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    if not isinstance(pedidos, list) or not pedidos:
        raise ValueError("El archivo de pedidos debe ser una lista con al menos un pedido.")
    return pedidos


def _resumen(c) -> dict:
    margen = c.domicilio_tarifa_total_cop - c.domicilio_pago_domiciliario_cop
    return {"subtotal": c.subtotal_cop, "domicilio_tarifa_total": c.domicilio_tarifa_total_cop,
            "domicilio_cliente": c.domicilio_paga_cliente_cop, "pago_domiciliario": c.domicilio_pago_domiciliario_cop,
            "margen_domicilio": margen, "recargos_cliente": c.recargos_cliente_cop, "comision": c.comision_interna_cop,
            "total_cliente": c.total_cliente_cop, "domicilio_pendiente": c.domicilio_pendiente}


def simular(actual: ReglasRepo, nuevo: ReglasRepo, pedidos: list[dict], catalogo, fecha: Optional[date] = None) -> dict:
    fecha = fecha or date.today()
    detalle, omitidos = [], []
    for i, p in enumerate(pedidos, start=1):
        pid = p.get("id") or f"pedido-{i}"
        try:
            args = (catalogo, p["items"], p.get("sector"), fecha, p.get("km"), p.get("condiciones") or ())
            a = calcular_cobro(actual, *args)
            n = calcular_cobro(nuevo, *args)
        except (ValueError, KeyError) as e:
            omitidos.append({"id": pid, "motivo": str(e)})
            continue
        ra, rn = _resumen(a), _resumen(n)
        detalle.append({"id": pid, "antes": ra, "despues": rn,
                        "cambia_precio_cliente": ra["total_cliente"] != rn["total_cliente"],
                        "cambia_comision": ra["comision"] != rn["comision"],
                        "pasa_a_sin_domicilio": not ra["domicilio_pendiente"] and bool(rn["domicilio_pendiente"])})

    def suma(lado, campo):
        return sum(d[lado][campo] or 0 for d in detalle)

    total = {}
    for campo in ("subtotal", "domicilio_tarifa_total", "domicilio_cliente", "recargos_cliente", "pago_domiciliario",
                  "margen_domicilio", "comision", "total_cliente"):
        total[campo] = {"antes": suma("antes", campo), "despues": suma("despues", campo)}
        total[campo]["diferencia"] = total[campo]["despues"] - total[campo]["antes"]
    ing_a = total["comision"]["antes"] + total["margen_domicilio"]["antes"]
    ing_n = total["comision"]["despues"] + total["margen_domicilio"]["despues"]
    total["ingreso_estimado"] = {"antes": ing_a, "despues": ing_n, "diferencia": ing_n - ing_a}
    return {"fecha": fecha.isoformat(), "pedidos_simulados": len(detalle), "pedidos_omitidos": omitidos,
            "pedidos_con_precio_distinto": sum(d["cambia_precio_cliente"] for d in detalle),
            "pedidos_sin_domicilio_calculable": sum(d["pasa_a_sin_domicilio"] for d in detalle),
            "totales": total, "detalle": detalle}


def _cop(n) -> str:
    return f"${n:,.0f}".replace(",", ".")


def formatear_md(r: dict) -> str:
    L = [f"# Simulación de cambio de tarifas · {r['fecha']}", "",
         f"Pedidos simulados: {r['pedidos_simulados']} · con precio distinto para el cliente: {r['pedidos_con_precio_distinto']}"
         f" · que perderían el cálculo de domicilio: {r['pedidos_sin_domicilio_calculable']}", "",
         "| Concepto | Antes | Después | Diferencia |", "|---|---|---|---|"]
    nombres = {"subtotal": "Subtotal productos", "domicilio_tarifa_total": "Tarifa total de domicilio",
               "domicilio_cliente": "Domicilio que paga el cliente", "recargos_cliente": "Recargos que paga el cliente",
               "pago_domiciliario": "Pago a domiciliarios", "margen_domicilio": "Margen del domicilio",
               "comision": "Comisión interna", "total_cliente": "Total que paga el cliente",
               "ingreso_estimado": "Ingreso estimado (comisión + margen de domicilio)"}
    for k, nom in nombres.items():
        t = r["totales"][k]
        L.append(f"| {nom} | {_cop(t['antes'])} | {_cop(t['despues'])} | {_cop(t['diferencia'])} |")
    cambios = [d for d in r["detalle"] if d["cambia_precio_cliente"] or d["cambia_comision"]]
    if cambios:
        L += ["", "## Pedidos que cambian", "", "| Pedido | Total cliente antes → después | Comisión antes → después |", "|---|---|---|"]
        for d in cambios:
            ta, tn = d["antes"]["total_cliente"], d["despues"]["total_cliente"]
            L.append(f"| {d['id']} | {_cop(ta) if ta is not None else 'sin total'} → {_cop(tn) if tn is not None else 'sin total'} "
                     f"| {_cop(d['antes']['comision'])} → {_cop(d['despues']['comision'])} |")
    if r["pedidos_omitidos"]:
        L += ["", "## Pedidos omitidos", ""] + [f"- {o['id']}: {o['motivo']}" for o in r["pedidos_omitidos"]]
    return "\n".join(L) + "\n"
