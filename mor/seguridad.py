"""Ventas a menores de edad: detección y bloqueo en código (decisión del Product Owner, 2026-11-29).

Si el cliente dice o deja ver que es menor de 18 años, la sesión queda marcada y ninguna herramienta de compra
funciona por el resto de la conversación, aunque después diga otra edad. El resultado se registra como `no_apto`.
Si la sesión estaba identificada como distribuidor, se deja una notificación pendiente para su contacto registrado
(la enviará n8n): alguien no autorizado intentó comprar con su cuenta y la compra se cerró por seguridad.
"""
from __future__ import annotations

import re
from datetime import datetime

from .texto import normalizar

_PALABRAS = r"(?:doce|trece|catorce|quince|dieciseis|diez y seis|diecisiete|diez y siete)"
_MENOR = re.compile(
    rf"\btengo\s+(?:(?:[1-9]|1[0-7])\s*anos|{_PALABRAS}(?:\s+anos)?)\b"
    r"|\bsoy\s+menor(?:\s+de\s+edad)?\b|\bno\s+soy\s+mayor\s+de\s+edad\b"
    r"|\bvoy\s+a\s+cumplir\s+(?:los\s+)?(?:1[0-8]|dieciocho)\b")
_NO_ES_EDAD = re.compile(r"anos\s+de\s+(experiencia|casad|trabaj|vivir|estar)")

MENSAJE_BLOQUEO = ("No se puede vender: el cliente indicó que es menor de edad. No cotices ni sigas con la compra; "
                   "despídete con amabilidad y usa registrar_resultado con 'no_apto'.")


def detecta_menor(texto: str) -> bool:
    """'tengo 16 años', 'soy menor de edad', 'tengo quince'. No se activa por terceros ('mi hija tiene 16') ni por
    'tengo 15 años de experiencia'."""
    t = normalizar(texto or "")
    m = _MENOR.search(t)
    if not m:
        return False
    return not _NO_ES_EDAD.search(t[m.start():m.end() + 25])


def marcar_menor(almacen, sesion) -> bool:
    """Marca la sesión. Devuelve True si se marcó ahora (la primera vez)."""
    if sesion.menor_de_edad:
        return False
    sesion.menor_de_edad = True
    sesion.pedido_en_curso, sesion.resumen_pendiente = {}, {}
    if sesion.distribuidor_id:
        dist = almacen.distribuidores.obtener(sesion.distribuidor_id, incluir_inactivos=True)
        almacen.notificaciones.append({
            "tipo": "intento_no_autorizado", "distribuidor_id": sesion.distribuidor_id,
            "telefono": dist.telefono if dist else "", "cliente_id": sesion.cliente_id,
            "fecha": datetime.now().strftime("%Y-%m-%dT%H:%M"), "estado": "pendiente_envio",
            "mensaje": (f"Hola{', ' + dist.nombre.split()[0] if dist else ''}. Alguien no autorizado intentó hacer una "
                        f"compra con su cuenta de distribuidor ({sesion.distribuidor_id}) en Seda & Pecado. "
                        "Por seguridad, la compra se cerró."),
        })
    return True
