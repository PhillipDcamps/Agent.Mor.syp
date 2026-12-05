"""Recibo de compra: datos del titular, método de pago, nota y el texto oficial del recibo.

El recibo lo arma el CÓDIGO, no el modelo de lenguaje: así el formato es siempre el mismo y las cifras son las de la
herramienta. El modelo solo escribe la marca [RECIBO] y `integrar_recibo` pone el texto oficial en su lugar.

    RECIBO DE COMPRA FAC-A1B2C30B
    ==========================================

    Cliente: Juan Pérez
    Contacto: 300 123 4567
    Fecha: 21/11/2026 16:24
    Vigencia: 24 horas

    Aceite corporal para masajes y aromaterapia de 25 ml en $28.332
    domicilio $10.500
    total de $38.490
    con entrega en: Calle 50 #77B - 11, Laureles, Medellín
    Nota: dejar en portería

    El método de pago: Contraentrega en efectivo (se paga al recibir)
    ==========================================

v0.2: el resumen del pedido (lo que el cliente confirma) y el documento de entrega SIN precios (lo que va en el
paquete cuando el envío es sin factura) también los arma el código.
"""
import re
from datetime import datetime
from typing import Iterable, Optional

from .texto import normalizar

METODOS_PAGO = ("efectivo", "transferencia", "tarjeta")
_ETIQUETA_METODO = {"efectivo": "Contraentrega en efectivo (se paga al recibir)", "transferencia": "Transferencia",
                    "tarjeta": "Tarjeta"}
MARCA_RESUMEN = "[RESUMEN]"
PREGUNTA_CONFIRMACION = "¿Confirma su pedido?"
VIGENCIA = "24 horas"
MARCA_RECIBO = "[RECIBO]"
RAYA = "=" * 42
MAX_NOTA = 200
_SIN_NOTA = {"", "no", "ninguna", "ninguno", "nada", "sin nota", "no gracias", "no, gracias", "n/a", "na"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_NOMBRE = re.compile(r"[a-záéíóúüñ'.\- ]+", re.I)


def cop(valor: int) -> str:
    return f"${valor:,}".replace(",", ".")


def normalizar_metodo(texto: Optional[str]) -> str:
    """'Efectivo', 'tarjeta de crédito', 'transferencia bancaria'... -> efectivo | transferencia | tarjeta."""
    t = normalizar(texto or "")
    # Contraentrega: se paga en efectivo cuando el mensajero entrega el paquete (decisiones del PO, 2026-11-29 y
    # 2026-12-01: muchos productos vienen sellados, así que no se ofrece abrirlos ni revisarlos antes de pagar).
    if "efectivo" in t or "contraentrega" in t.replace(" ", "") or "al recibir" in t:
        return "efectivo"
    if "transfer" in t:
        return "transferencia"
    if "tarjeta" in t:
        return "tarjeta"
    raise ValueError("Método de pago no válido. Los únicos métodos son: efectivo, transferencia o tarjeta. "
                     "Pregúntale al cliente cuál prefiere.")


def validar_titular(nombre: Optional[str]) -> str:
    """Nombre completo de quien recibe (nombre y apellido): debe coincidir al entregar."""
    limpio = re.sub(r"\s+", " ", _CONTROL.sub(" ", nombre or "")).strip()
    palabras = [p for p in re.split(r"\s+", limpio) if p]
    if len(palabras) < 2 or not _NOMBRE.fullmatch(limpio) or any(len(re.sub(r"[^a-záéíóúüñ]", "", p, flags=re.I)) < 2
                                                                 for p in palabras if p.lower() not in ("de", "del", "la", "y")):
        raise ValueError("Falta el nombre completo del titular (nombre y apellido): debe coincidir con quien recibe. "
                         "Pídeselo al cliente.")
    return limpio.title() if limpio.islower() or limpio.isupper() else limpio


def validar_telefono(telefono: Optional[str]) -> str:
    """Celular colombiano (10 dígitos que empiezan por 3) o fijo con indicativo (604...). Devuelve '300 123 4567'."""
    d = re.sub(r"\D", "", telefono or "")
    if len(d) == 12 and d.startswith("57"):
        d = d[2:]
    if len(d) != 10 or not (d.startswith("3") or d.startswith("60")):
        raise ValueError("El teléfono de contacto no parece válido: pide un celular de 10 dígitos (por ejemplo "
                         "300 123 4567) o un fijo con indicativo.")
    return f"{d[:3]} {d[3:6]} {d[6:]}"


def limpiar_nota(nota: Optional[str]) -> str:
    """Nota opcional para la entrega ("dejar en portería", "llamar al llegar", "tocar el timbre")."""
    t = re.sub(r"\s+", " ", _CONTROL.sub(" ", nota or "")).strip()
    if normalizar(t).strip(" .!") in _SIN_NOTA:
        return ""
    return t[:MAX_NOTA]


def _alfanumerico(texto: str) -> tuple[str, list[int]]:
    """Solo letras y números (sin tildes ni mayúsculas) y la posición que cada uno tenía en el texto original."""
    letras, pos = [], []
    for i, ch in enumerate(texto):
        for c in normalizar(ch):
            if c.isalnum():
                letras.append(c)
                pos.append(i)
    return "".join(letras), pos


def direccion_literal(direccion: str, mensajes_cliente: Iterable[str]) -> str:
    """La dirección del recibo es la que escribió el cliente, no una versión reescrita por el modelo.

    - Si lo que pasó el modelo está dentro de un mensaje del cliente (ignorando espacios, signos y tildes), se usa el texto
      del cliente tal cual ("#77B - 11" no pasa a ser "#77B-11").
    - Si el modelo juntó datos de varios mensajes, se deja su versión, pero cada número que tenga (calle, casa, torre,
      apartamento) debe haberlo dicho el cliente: un número inventado haría ir al domiciliario a otro sitio.
    - Sin mensajes del cliente registrados (pruebas de herramientas sueltas) no hay con qué comparar y se deja igual.
    """
    direccion = " ".join((direccion or "").split())
    mensajes = [m for m in mensajes_cliente if m]
    if not mensajes:
        return direccion
    buscada, _ = _alfanumerico(direccion)
    for m in reversed(mensajes):
        plano, pos = _alfanumerico(m)
        i = plano.find(buscada) if buscada else -1
        if i >= 0:
            return " ".join(m[pos[i]:pos[i + len(buscada) - 1] + 1].split())
    dichos = set()
    for m in mensajes:
        dichos |= set(re.findall(r"[a-z0-9]+", normalizar(m)))
    inventados = [t for t in re.findall(r"[a-z0-9]+", normalizar(direccion)) if any(c.isdigit() for c in t) and t not in dichos]
    if inventados:
        raise ValueError("La dirección de entrega tiene datos que el cliente no dio (" + ", ".join(inventados) + "). "
                         "Usa exactamente la dirección que escribió, o pídele que la confirme.")
    return direccion


def _nombre_con_presentacion(linea: dict) -> str:
    """'Splash frutos rojos' + '125 ml' -> 'Splash frutos rojos de 125 ml'."""
    unidad = (linea.get("unidad") or "").strip()
    if not unidad or normalizar(unidad) in normalizar(linea["nombre"]):
        return linea["nombre"]
    return f"{linea['nombre']} de {unidad}" if unidad[0].isdigit() else f"{linea['nombre']} ({unidad})"


def armar_recibo(numero: str, titular: str, telefono: str, fecha: datetime, lineas: Iterable[dict],
                 domicilio_cop: int, recargos: Iterable[dict], total_cop: int, direccion: str, nota: str,
                 metodo: str, distribuidor: str = "", sin_factura: bool = False) -> str:
    out = [f"RECIBO DE COMPRA {numero}", RAYA, "", f"Cliente: {titular}"]
    if distribuidor:
        out.append(f"Distribuidor: {distribuidor}")
    out += [f"Contacto: {telefono}", f"Fecha: {fecha.strftime('%d/%m/%Y %H:%M')}", f"Vigencia: {VIGENCIA}", ""]
    for l in lineas:
        cantidad = f"{l['cantidad']} x " if l["cantidad"] > 1 else ""
        out.append(f"{cantidad}{_nombre_con_presentacion(l)} en {cop(l['subtotal_cop'])}")
    out.append(f"domicilio {cop(domicilio_cop)}" if domicilio_cop else "domicilio sin costo")
    for r in recargos:
        out.append(f"{r['nombre']} {cop(r['valor_cop'])}")
    out += [f"total de {cop(total_cop)}", f"con entrega en: {direccion}"]
    if nota:
        out.append(f"Nota: {nota}")
    if sin_factura:
        out.append("Envío: sin factura (el paquete va sin precios)")
    out += ["", f"El método de pago: {_ETIQUETA_METODO.get(metodo, 'POR DEFINIR')}", RAYA]
    return "\n".join(out)


def armar_documento_entrega(numero: str, titular: str, telefono: str, lineas: Iterable[dict], direccion: str,
                            nota: str, metodo: str) -> str:
    """Lo que va en el paquete cuando el envío es SIN FACTURA: solo los datos necesarios para entregar, sin ningún
    precio (decisión del PO, 2026-11-29). En la contraentrega el mensajero sabe cuánto cobrar por la orden interna."""
    out = [f"DOCUMENTO DE ENTREGA {numero}", RAYA, "", f"Recibe: {titular}", f"Contacto: {telefono}",
           f"Entrega en: {direccion}"]
    if nota:
        out.append(f"Nota: {nota}")
    out.append("")
    for l in lineas:
        out.append(f"{l['cantidad']} x {_nombre_con_presentacion(l)}")
    out += ["", "Pago: contraentrega" if metodo == "efectivo" else "Pago: realizado por quien hizo el pedido", RAYA]
    return "\n".join(out)


def armar_resumen(lineas: Iterable[dict], tarifa_total_cop: Optional[int], domicilio_cop: int, recargos: Iterable[dict],
                  total_cop: int, direccion: str, titular: str, telefono: str, metodo: str, nota: str,
                  sin_factura: bool, cliente_tercero: bool) -> str:
    """Resumen oficial que el cliente confirma antes del recibo: todos los datos del despacho, escritos por el código."""
    out = ["RESUMEN DE SU PEDIDO"]
    for l in lineas:
        out.append(f"- {l['cantidad']} x {_nombre_con_presentacion(l)}: {cop(l['subtotal_cop'])}")
    if tarifa_total_cop:
        aporte = tarifa_total_cop - domicilio_cop
        detalle = f" (usted paga {cop(domicilio_cop)}; la tienda aporta {cop(aporte)})" if aporte > 0 else ""
        out.append(f"- Domicilio: tarifa {cop(tarifa_total_cop)}{detalle}")
    for r in recargos:
        out.append(f"- {r['nombre']}: {cop(r['valor_cop'])}")
    out.append(f"- Total: {cop(total_cop)}")
    out.append(f"- Entrega en: {direccion}")
    out.append(f"- {'Recibe su cliente' if cliente_tercero else 'Recibe'}: {titular} · {telefono}")
    out.append(f"- Pago: {_ETIQUETA_METODO.get(metodo, 'POR DEFINIR')}")
    out.append(f"- Nota para la entrega: {nota}" if nota else "- Nota para la entrega: ninguna")
    if sin_factura or cliente_tercero:
        out.append("- Envío sin factura: el paquete va sin precios, solo con los datos de la entrega")
    return "\n".join(out)


_MARCA_RESUMEN = re.compile(r"\[\s*resumen\s*\]", re.I)


def integrar_resumen(texto: str, resumen: str) -> str:
    """Pone el resumen oficial en la respuesta (donde esté [RESUMEN], o antes de la pregunta) y asegura la pregunta
    de confirmación. Si el modelo escribió su propio resumen, se deja el oficial."""
    if resumen not in texto:
        if _MARCA_RESUMEN.search(texto):
            texto = _MARCA_RESUMEN.sub(lambda _: resumen, texto, count=1)
        else:
            i = texto.find("¿")
            texto = (texto[:i].rstrip() + "\n\n" + resumen + "\n\n" + texto[i:]) if i >= 0 else (texto.rstrip() + "\n\n" + resumen)
    if "confirma" not in normalizar(texto[texto.find(resumen) + len(resumen):]):
        texto = texto.rstrip() + "\n\n" + PREGUNTA_CONFIRMACION
    return texto


_MARCA = re.compile(r"\[\s*recibo\s*\]", re.I)


def integrar_recibo(texto: str, recibo: str, mensaje_seguro: bool = False) -> str:
    """Pone el recibo oficial en la respuesta, pase lo que pase con lo que escribió el modelo.

    - Si el modelo escribió la marca [RECIBO], se reemplaza.
    - Si copió el recibo exacto, se deja igual. Si escribió su propia versión ("RECIBO DE COMPRA ..."), se cambia por la
      oficial. Si no puso nada, el recibo va al final.
    - Si la respuesta fue reemplazada por el mensaje seguro, el cliente igual recibe su recibo.
    """
    if mensaje_seguro:
        return "¡Listo! Este es el recibo de su compra:\n\n" + recibo
    if recibo in texto:
        return texto
    if _MARCA.search(texto):
        return _MARCA.sub(lambda _: recibo, texto, count=1)
    i = texto.find("RECIBO DE COMPRA")
    if i >= 0:
        rayas = list(re.finditer(r"={5,}", texto[i:]))
        fin = i + rayas[-1].end() if len(rayas) >= 2 else len(texto)
        cola = texto[fin:].strip()
        return texto[:i].rstrip() + ("\n\n" if texto[:i].strip() else "") + recibo + (f"\n\n{cola}" if cola else "")
    return texto.rstrip() + "\n\n" + recibo


_FRASES = re.compile(r"[^.!?\n]*[.!?]?")


def integrar_pago(texto: str, recibo: str, instrucciones: str) -> str:
    """v0.2.1: pone los datos de las cuentas para transferencia justo debajo del recibo. Lo que el modelo haya escrito
    sobre un "enlace de pago" se quita: con transferencia no hay enlace (decisión del PO, 2026-12-01)."""
    if not instrucciones or instrucciones in texto:
        return texto
    i = texto.find(recibo) if recibo else -1
    antes, despues = (texto[:i + len(recibo)], texto[i + len(recibo):]) if i >= 0 else (texto.rstrip(), "")
    despues = "".join(f for f in _FRASES.findall(despues) if "enlace" not in normalizar(f))
    despues = re.sub(r"\n{3,}", "\n\n", despues).strip()
    return antes.rstrip() + "\n\n" + instrucciones + (f"\n\n{despues}" if despues else "")
