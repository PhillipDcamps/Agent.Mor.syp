"""Datos para pagar por transferencia (v0.2.1, decisión del PO del 2026-12-01).

Las cuentas NO están en el código ni en el prompt: viven en config/cuentas_pago.json (o en la ruta de la variable
MOR_CUENTAS_PAGO) para cambiarlas sin tocar el código. El texto lo arma el código y se pega debajo del recibo: el
modelo de lenguaje nunca escribe un número de cuenta, así no puede equivocarse ni ser manipulado para cambiarlo.

    Genial, lo único que nos falta para concretar la compra es que realice una transferencia por el valor del pedido
    a una de nuestras cuentas autorizadas:

    Banco de la Nación
    Cuenta corriente: 1234567 - 089
    Llave: pagoSyP089

    Banco Regional
    Cuenta corriente: 0012345 - 678

    Valor a transferir: $38.832

    Cuando la realice, me comparte por aquí el pantallazo del comprobante, por favor.
"""
import json
import os
from pathlib import Path
from typing import Optional

from .recibo import cop

RUTA_CUENTAS = Path(os.getenv("MOR_CUENTAS_PAGO", Path(__file__).resolve().parent.parent / "config" / "cuentas_pago.json"))


def cargar_cuentas(ruta: Optional[Path] = None) -> dict:
    """Lee y valida el archivo de cuentas. Un error aquí debe verse: sin cuentas no se puede cobrar por transferencia."""
    ruta = Path(ruta or RUTA_CUENTAS)
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"No encuentro el archivo de cuentas para transferencia ({ruta.name}). Dile al cliente que en "
                         "este momento no puedes darle los datos de pago y ofrécele un asesor.")
    except json.JSONDecodeError as e:
        raise ValueError(f"El archivo de cuentas para transferencia está mal escrito (línea {e.lineno}). Dile al cliente "
                         "que en este momento no puedes darle los datos de pago y ofrécele un asesor.")
    cuentas = datos.get("cuentas") or []
    if not cuentas or any(not str(c.get(k, "")).strip() for c in cuentas for k in ("banco", "tipo", "numero")):
        raise ValueError("El archivo de cuentas para transferencia no tiene cuentas completas (banco, tipo y número). "
                         "Dile al cliente que en este momento no puedes darle los datos de pago y ofrécele un asesor.")
    return datos


def instrucciones_transferencia(total_cop: int, ruta: Optional[Path] = None) -> str:
    datos = cargar_cuentas(ruta)
    out = [datos.get("mensaje_inicio", "").strip(), ""]
    for c in datos["cuentas"]:
        out += [c["banco"].strip(), f"{c['tipo'].strip()}: {c['numero'].strip()}"]
        if str(c.get("llave", "")).strip():
            out.append(f"Llave: {c['llave'].strip()}")
        out.append("")
    out.append(f"Valor a transferir: {cop(total_cop)}")
    if datos.get("mensaje_comprobante", "").strip():
        out += ["", datos["mensaje_comprobante"].strip()]
    return "\n".join(x for i, x in enumerate(out) if x or (i and out[i - 1])).strip()
