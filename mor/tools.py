"""Herramientas de Mor (las del prompt v0.1), listas para dspy.ReAct.

Reglas de dspy.ReAct que se respetan aquí (tutorial customer_service_agent):
  1. Cada función tiene docstring que explica qué hace.
  2. Cada argumento tiene tipo, para que el modelo genere bien los parámetros.
  3. Los errores se lanzan con ValueError y un mensaje claro: ReAct se lo
     devuelve al modelo como observación para que se corrija o escale.

Decisiones propias:
  - `cliente_id` y `canal` NO los decide el modelo: se enlazan por sesión
    con una fábrica (closure). Menos parámetros, menos errores.
  - Las herramientas [REQUIERE_CONFIRMACION] no confían en el modelo: leen
    `sesion.confirmacion_vigente`, que el agente calcula con el mensaje real
    del cliente.
"""
import functools
from datetime import datetime, timedelta
from typing import Callable, Literal, Optional

from .config import SETTINGS
from .cobros import calcular_cobro, calcular_domicilio_tienda, condiciones_por_fecha
from .data import TIENDAS, POLITICA_PAGOS, Almacen, nuevo_id
from .recibo import (
    armar_documento_entrega, armar_recibo, armar_resumen, direccion_literal, limpiar_nota, normalizar_metodo,
    validar_telefono, validar_titular,
)
from .pagos import instrucciones_transferencia
from .seguridad import MENSAJE_BLOQUEO, marcar_menor
from .texto import normalizar as _normalizar
from .models import (
    Cita, Consentimiento, Cotizacion, Escalamiento, ItemCotizacion, Lead,
    Resultado, Seguimiento,
)

_ASESOR_DEMO = "Asesor Seda & Pecado (por asignar)"  # DEMO: reemplazar por agenda real


def _ahora() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M")


def _validar_fecha(fecha: str) -> str:
    try:
        return datetime.fromisoformat(fecha).strftime("%Y-%m-%dT%H:%M")
    except ValueError:
        raise ValueError("Fecha inválida. Usa el formato AAAA-MM-DDTHH:MM, por ejemplo 2026-10-16T09:00.")


def _variantes(palabra: str) -> list[str]:
    """La palabra y su posible singular, para que 'aceites' encuentre 'aceite' y 'jabones' encuentre 'jabon'."""
    v = [palabra]
    if palabra.endswith("es") and len(palabra) - 2 >= 4:
        v.append(palabra[:-2])
    if palabra.endswith("s") and len(palabra) - 1 >= 4:
        v.append(palabra[:-1])
    return v


def _resolver_tienda_id(tienda: str) -> str:
    """Acepta el id ('seda_pecado') o el nombre ('Seda & Pecado') de una tienda."""
    buscado = _normalizar(tienda).strip()
    for a in TIENDAS.values():
        if buscado in (a.tienda_id, _normalizar(a.nombre)):
            return a.tienda_id
    return tienda


def proteger_herramientas(herramientas: list[Callable]) -> list[Callable]:
    """Envuelve cada herramienta para que un rechazo llegue al modelo como un mensaje corto ("ERROR: ...")
    y no como una traza completa de Python (que incluye rutas del computador y gasta tokens)."""
    protegidas = []
    for f in herramientas:
        @functools.wraps(f)
        def envoltura(*args, _f=f, **kwargs):
            try:
                return _f(*args, **kwargs)
            except ValueError as e:
                return f"ERROR: {e}"
            except Exception as e:  # argumentos mal formados por el modelo, etc.
                return f"ERROR: la herramienta no pudo ejecutarse ({type(e).__name__}). Revisa los argumentos."
        protegidas.append(envoltura)
    return protegidas


def crear_herramientas(almacen: Almacen, cliente_id: str, canal: str = "whatsapp") -> list[Callable]:
    sesion = almacen.sesion(cliente_id, canal)

    def _exigir_confirmacion(accion: str) -> None:
        if not sesion.confirmacion_vigente:
            raise ValueError(
                f"REQUIERE_CONFIRMACION: el cliente aún no ha confirmado '{accion}'. "
                "Resume lo que vas a hacer, pregúntale si está de acuerdo y termina el turno. "
                "No vuelvas a llamar esta herramienta hasta que él confirme."
            )

    def _exigir_mayor_de_edad() -> None:
        """Bloqueo en código (v0.2): si el cliente dijo que es menor de edad, nada de compra en toda la sesión."""
        if sesion.menor_de_edad:
            raise ValueError(MENSAJE_BLOQUEO)

    # ------------------------------------------------------------ conocimiento
    def _sin_interno(d: dict) -> dict:
        d.pop("grupo", None)  # etiqueta de organización de la tienda; el cliente no la necesita
        return d

    def _alternativas(p) -> dict:
        """Otras opciones para la misma necesidad, con la diferencia de precio YA calculada (el modelo no resta)."""
        out = []
        for a in almacen.catalogo.alternativas(p):
            if p.perfil_ideal != "ambos" and a.perfil_ideal not in ("ambos", p.perfil_ideal):
                continue
            dif = (a.precio_cop or 0) - (p.precio_cop or 0)
            fila = {"producto_id": a.producto_id, "nombre": a.nombre, "marca": a.marca, "unidad": a.unidad,
                    "precio_cop": a.precio_cop, "descripcion": a.descripcion, "beneficios": a.beneficios}
            fila["ahorro_cop" if dif < 0 else "mas_caro_cop"] = abs(dif)
            out.append(fila)
        return {"alternativas": out} if out else {}

    def consultar_catalogo(
        consulta: str,
        tipo_cliente: Literal["persona", "empresa"] = "persona",
        presupuesto_max: Optional[int] = None,
        categoria: Optional[str] = None,
    ) -> list[dict]:
        """Busca productos de Seda & Pecado según la necesidad, el tipo de cliente
        y el presupuesto máximo en pesos. Devuelve id, nombre, tienda, beneficios, precio y
        condiciones. Cada producto puede traer `alternativas`: otras marcas o presentaciones que cubren la misma
        necesidad, con `ahorro_cop` (cuánto se ahorra el cliente) o `mas_caro_cop`. Úsalas cuando el cliente objete
        el precio. Si el cliente dio un presupuesto, pásalo en `presupuesto_max`: si nada de lo que busca cabe pero otro
        producto sí, llega en `otros_en_presupuesto`. Si devuelve 'sin_coincidencias', no inventes: dilo y ofrece un
        asesor humano."""
        _exigir_mayor_de_edad()
        palabras = [_normalizar(p) for p in consulta.split() if len(p) > 2]
        resultados = []
        for p in almacen.catalogo.productos():
            if p.perfil_ideal not in ("ambos", tipo_cliente):
                continue
            if presupuesto_max is not None and p.precio_cop is not None and p.precio_cop > presupuesto_max:
                continue
            nombre = _normalizar(p.nombre)
            texto = _normalizar(" ".join([p.nombre, p.categoria, TIENDAS[p.tienda_id].nombre, *p.beneficios]))
            en_nombre = sum(1 for w in palabras if any(v in nombre for v in _variantes(w)))
            en_texto = sum(1 for w in palabras if any(v in texto for v in _variantes(w)))
            # Un producto solo cuenta si coincide con su nombre o con al menos dos palabras de la consulta.
            # Una sola palabra genérica ("liquido", "hogar") no basta: evita mostrar productos que no tienen que ver.
            relevante = (not palabras) or en_nombre >= 1 or en_texto >= 2 or (len(palabras) == 1 and en_texto == 1)
            # La categoría solo ayuda a ordenar: nunca descarta productos (el modelo suele poner ahí el nombre del producto).
            bonus = 1 if categoria and _normalizar(categoria) in _normalizar(p.categoria) else 0
            if relevante:
                resultados.append((3 * en_nombre + en_texto + bonus, p))
        resultados.sort(key=lambda t: -t[0])
        if not resultados and presupuesto_max is not None:
            # v0.2.1 (banco, S25): "tengo 20.000" no es "no hay nada": si otro producto cabe, se ofrece.
            otros = [p for p in almacen.catalogo.productos() if p.perfil_ideal in ("ambos", tipo_cliente)
                     and p.precio_cop is not None and p.precio_cop <= presupuesto_max]
            if otros:
                return [{"resultado": "sin_coincidencias_en_presupuesto",
                         "mensaje": "Lo que busca no cabe en ese presupuesto, pero estos productos sí. Ofrécele UNO con su "
                                    "nombre exacto y su precio, aclara que es otro producto y pregúntale si le interesa. "
                                    "No digas que no hay nada en su presupuesto.",
                         "otros_en_presupuesto": [{**_sin_interno(p.model_dump()), "tienda": TIENDAS[p.tienda_id].nombre}
                                                  for p in sorted(otros, key=lambda x: x.precio_cop)[:3]]}]
        if not resultados:
            return [{"resultado": "sin_coincidencias",
                     "mensaje": "No hay productos que cumplan esos filtros (producto, presupuesto o tipo de cliente). "
                                "Díselo al cliente con claridad y ofrece un asesor."}]
        return [
            {**_sin_interno(p.model_dump()), "tienda": TIENDAS[p.tienda_id].nombre, **_alternativas(p)}
            for _, p in resultados[:5]
        ]

    def consultar_tienda(tienda: str) -> dict:
        """Obtiene sector, servicios, requisitos, cobertura y política de medios de pago de la tienda (Seda & Pecado).
        Recibe el identificador o el nombre de la tienda."""
        buscado = tienda.lower().strip()
        for a in TIENDAS.values():
            if buscado in (a.tienda_id, a.nombre.lower()) or buscado in a.nombre.lower():
                return {**a.model_dump(), "politica_pagos": POLITICA_PAGOS}
        raise ValueError("No encontré esa tienda. Revisa el nombre o escala a un asesor.")

    def identificar_distribuidor(distribuidor_id: str) -> dict:
        """Verifica el ID de un distribuidor de Seda & Pecado (por ejemplo DIS-001) cuando la persona dice que es
        distribuidor. Si el ID es válido, Mor lo atiende como distribuidor y sus compras quedan registradas con ese ID.
        No devuelve comisiones ni datos internos: nunca hables de comisiones con nadie."""
        d = almacen.distribuidores.obtener(distribuidor_id)
        if d is None:
            raise ValueError("No encuentro un distribuidor activo con ese ID. Pídele con amabilidad que lo revise (tiene la "
                             "forma DIS-001). Si no lo tiene a mano, atiéndelo como cliente: puede comprar igual.")
        sesion.distribuidor_id = d.distribuidor_id
        return {"distribuidor_id": d.distribuidor_id, "nombre": d.nombre, "estado": "activo",
                "nota": "Atiéndelo como distribuidor de Seda & Pecado. Los precios son los mismos que para cualquier "
                        "cliente mientras no se definan otros."}

    def _km_por_mapa(tienda_id: str, destino: str):
        """Km por calles desde el punto de despacho de la tienda hasta la dirección del cliente (solo si el sector no
        está en la tabla de distancias verificadas)."""
        return almacen.ubicacion.distancia_km(tienda_id, destino)

    def calcular_domicilio(tienda_id: str, sector_cliente: str, valor_pedido_cop: Optional[int] = None) -> dict:
        """Calcula la tarifa de domicilio local según la tienda y la dirección o el barrio del cliente (mientras más
        exacta la dirección, más exacta la distancia: pide calle o carrera con número y barrio, o al menos el barrio).
        Cuánto paga el cliente depende del valor del pedido (la tienda aporta más cuando el pedido es mayor): si
        no lo das, solo obtienes la tarifa total y el aporte máximo de la tienda. Para un total exacto usa
        calcular_total. La distancia la calcula la herramienta (puede traer `distancia_km`); si no se puede calcular, NO
        estimes: sigue lo que diga el error."""
        tienda_id = _resolver_tienda_id(tienda_id)
        d = calcular_domicilio_tienda(almacen.reglas.repo(), tienda_id, sector_cliente, ticket_cop=valor_pedido_cop,
                                      resolver_km=_km_por_mapa)
        extra = {"distancia_km": d["km"]}
        if d["distancia"].get("aproximada"):
            extra["distancia_aproximada"] = ("Calculada con el barrio (con direcciones de calle y número el mapa a veces solo ubica el barrio). Si el cliente ya "
                                             "dio la dirección completa, no se la vuelvas a pedir: usa este valor como final. Si solo dio el barrio, "
                                             "pídele la dirección completa y vuelve a calcular.")
        if d["paga_cliente_cop"] is None:
            return {"zona": d["zona"], **extra, "tarifa_total_cop": d["tarifa_total_cop"],
                    "aporte_maximo_tienda_cop": d["aporte_maximo_tienda_cop"],
                    "nota": "Lo que paga el cliente depende del valor del pedido. Usa calcular_total para el valor exacto."}
        return {"zona": d["zona"], **extra, "tarifa_total_cop": d["tarifa_total_cop"],
                "aporte_tienda_cop": d["aporte_tienda_cop"], "paga_cliente_cop": d["paga_cliente_cop"]}

    def _condiciones(condiciones: Optional[list[str]], fecha_hora_entrega: Optional[str]) -> list[str]:
        out = list(condiciones or [])
        if fecha_hora_entrega:
            out += sorted(condiciones_por_fecha(_validar_fecha(fecha_hora_entrega)))
        return out

    def _condiciones_pago(condiciones: Optional[list[str]], metodo_pago: Optional[str]) -> list[str]:
        """Decisión del PO (2026-11-29): pagar contraentrega en efectivo NO cuesta más. Se quita cualquier
        'recaudo_efectivo' que llegue; el resto de condiciones se mantiene."""
        if metodo_pago:
            normalizar_metodo(metodo_pago)  # valida el método
        return [c for c in (condiciones or []) if c != "recaudo_efectivo"]

    def calcular_total(
        productos: list[ItemCotizacion], sector_cliente: Optional[str] = None,
        condiciones: Optional[list[str]] = None, fecha_hora_entrega: Optional[str] = None,
        metodo_pago: Optional[str] = None,
    ) -> dict:
        """Calcula el total del pedido ANTES de comprar: subtotal de uno o varios productos, domicilio (si das la
        dirección o el barrio del cliente), recargos y total que paga el cliente. Úsala siempre que el
        cliente pida un total, y no sumes tú. Si no hay distancia verificada devuelve un error: no estimes.
        `condiciones` solo con lo que el cliente haya dicho: lluvia, domingo_festivo (si dice que es festivo) o
        segunda_parada. Si sabes cuándo se entrega, pasa `fecha_hora_entrega` (AAAA-MM-DDTHH:MM) y el domingo y la hora
        pico se detectan solos. Pagar contraentrega en efectivo no tiene recargo."""
        _exigir_mayor_de_edad()
        items = [i if isinstance(i, ItemCotizacion) else ItemCotizacion(**i) for i in productos]
        if not items:
            raise ValueError("Indica al menos un producto con su id y cantidad.")
        cobro = calcular_cobro(almacen.reglas.repo(), almacen.catalogo, items, sector_cliente,
                               condiciones=_condiciones_pago(_condiciones(condiciones, fecha_hora_entrega), metodo_pago),
                               resolver_km=_km_por_mapa)
        if cobro.domicilio_pendiente:
            raise ValueError(cobro.domicilio_pendiente)  # mismas reglas que calcular_domicilio: nada de estimar
        if cobro.domicilios:
            sesion.acciones_ejecutadas.add("calcular_domicilio")  # el cálculo verificó la cobertura de ese sector
        # El pedido queda en la sesión: así Mor conserva los códigos de producto entre turnos (v0.2).
        sesion.pedido_en_curso = {"productos": [{"producto_id": l["producto_id"], "nombre": l["nombre"],
                                                 "cantidad": l["cantidad"]} for l in cobro.lineas],
                                  "sector_cliente": sector_cliente or "", "condiciones": list(condiciones or [])}
        return cobro.vista_cliente()

    # ------------------------------------------------------------ datos personales
    def registrar_consentimiento(acepta: bool) -> str:
        """Registra si el cliente autorizó el tratamiento de sus datos personales (Ley 1581 de 2012).
        Llámala solo después de haberle pedido la autorización y de que haya respondido."""
        almacen.consentimientos[cliente_id] = Consentimiento(
            cliente_id=cliente_id, canal=sesion.canal, fecha_hora=_ahora(), acepta=acepta)
        sesion.consentimiento = acepta
        return "Autorización registrada." if acepta else "El cliente no autorizó; no guardes sus datos."

    def gestionar_lead(
        nombre: str, contacto: str, tipo_cliente: Literal["persona", "empresa"],
        necesidad: str, productos_interes: list[str], etapa: str, notas: str = "",
    ) -> str:
        """Crea o actualiza el registro del cliente potencial en el CRM. Requiere que el cliente
        ya haya autorizado el tratamiento de sus datos."""
        _exigir_mayor_de_edad()
        if not sesion.consentimiento:
            raise ValueError("Falta la autorización de tratamiento de datos. Pídela y usa registrar_consentimiento.")
        almacen.leads[cliente_id] = Lead(
            cliente_id=cliente_id, nombre=nombre, contacto=contacto, tipo_cliente=tipo_cliente,
            necesidad=necesidad, productos_interes=productos_interes, etapa=etapa, notas=notas)
        return "Cliente potencial guardado."

    # ------------------------------------------------------------ resumen y recibo
    def _armar_pedido(datos: dict) -> dict:
        """Valida TODOS los datos del despacho y calcula el cobro. Lo usan resumen_pedido y generar_cotizacion."""
        items = [i if isinstance(i, ItemCotizacion) else ItemCotizacion(**i) for i in (datos.get("productos") or [])]
        if not items:
            raise ValueError("Indica al menos un producto con su id y cantidad.")
        direccion = " ".join((datos.get("direccion_entrega") or "").split())
        if direccion:
            direccion = direccion_literal(direccion, sesion.mensajes_cliente)
        faltan = [n for n, v in (("dirección de entrega completa", direccion),
                                 ("nombre completo de quien recibe", datos.get("titular")),
                                 ("teléfono de contacto", datos.get("telefono_contacto")),
                                 ("método de pago", datos.get("metodo_pago"))) if not v]
        if faltan:
            raise ValueError("Faltan datos para el despacho: " + ", ".join(faltan) + ". Pídeselos al cliente (la nota es "
                             "opcional) y no pidas la confirmación hasta tenerlos todos.")
        titular_ok, telefono_ok = validar_titular(datos.get("titular")), validar_telefono(datos.get("telefono_contacto"))
        metodo_ok, nota_ok = normalizar_metodo(datos.get("metodo_pago")), limpiar_nota(datos.get("nota"))
        tercero = bool(datos.get("cliente_tercero"))
        if tercero and not sesion.distribuidor_id:
            raise ValueError("Solo un distribuidor identificado puede enviar un pedido a un cliente suyo. Si la persona es "
                             "distribuidora, pídele su ID y usa identificar_distribuidor.")
        if tercero and metodo_ok == "efectivo":
            raise ValueError("Los pedidos para un cliente del distribuidor se pagan por adelantado: transferencia o "
                             "tarjeta. No hay contraentrega en estos envíos. Pregúntale cómo prefiere pagar.")
        if not sesion.consentimiento:
            raise ValueError("Falta la autorización de tratamiento de datos (nombre y teléfono de quien recibe). Pídela, "
                             "espera la respuesta y usa registrar_consentimiento.")
        condiciones = _condiciones_pago(_condiciones(datos.get("condiciones"), datos.get("fecha_hora_entrega")), metodo_ok)
        cobro = calcular_cobro(almacen.reglas.repo(), almacen.catalogo, items, datos.get("sector_cliente") or direccion,
                               condiciones=condiciones, resolver_km=_km_por_mapa)
        if cobro.total_cliente_cop is None:
            raise ValueError(cobro.domicilio_pendiente)
        if cobro.domicilios:
            sesion.acciones_ejecutadas.add("calcular_domicilio")
        return {"items": items, "direccion": direccion, "titular": titular_ok, "telefono": telefono_ok,
                "metodo": metodo_ok, "nota": nota_ok, "cobro": cobro, "cliente_tercero": tercero,
                "sin_factura": bool(datos.get("sin_factura")) or tercero}

    def resumen_pedido(
        productos: list[ItemCotizacion], direccion_entrega: Optional[str] = None, titular: Optional[str] = None,
        telefono_contacto: Optional[str] = None, metodo_pago: Optional[str] = None, nota: Optional[str] = None, sin_factura: bool = False, cliente_tercero: bool = False,
        condiciones: Optional[list[str]] = None, fecha_hora_entrega: Optional[str] = None,
        sector_cliente: Optional[str] = None,
    ) -> dict:
        """Arma el RESUMEN OFICIAL del pedido para que el cliente lo confirme. Úsala solo cuando tengas TODOS los datos
        del despacho: productos (id y cantidad), `direccion_entrega` tal como la escribió el cliente, `titular` (nombre
        completo de quien recibe), `telefono_contacto`, `metodo_pago` (efectivo contraentrega, transferencia o tarjeta)
        y la nota si la dio. `sin_factura`: el cliente pidió discreción o que vaya sin factura (el paquete va sin
        precios). `cliente_tercero`: un distribuidor identificado envía el pedido a un cliente suyo (el titular es ese
        cliente; se paga por adelantado). En tu respuesta escribe una frase corta, la marca [RESUMEN] sola en una línea
        y la pregunta "¿Confirma su pedido?". Si cambia cualquier dato, vuelve a llamarla."""
        _exigir_mayor_de_edad()
        datos = {"productos": [i.model_dump() if isinstance(i, ItemCotizacion) else dict(i) for i in productos],
                 "direccion_entrega": direccion_entrega, "titular": titular, "telefono_contacto": telefono_contacto,
                 "metodo_pago": metodo_pago, "nota": nota, "sin_factura": sin_factura, "cliente_tercero": cliente_tercero,
                 "condiciones": condiciones, "fecha_hora_entrega": fecha_hora_entrega, "sector_cliente": sector_cliente}
        ped = _armar_pedido(datos)
        cobro = ped["cobro"]
        recargos = [r for r in cobro.recargos if r["lo_paga"] == "cliente"]
        texto = armar_resumen(cobro.lineas, cobro.domicilio_tarifa_total_cop if cobro.domicilios else None,
                              cobro.domicilio_paga_cliente_cop, recargos, cobro.total_cliente_cop, ped["direccion"],
                              ped["titular"], ped["telefono"], ped["metodo"], ped["nota"], ped["sin_factura"],
                              ped["cliente_tercero"])
        sesion.resumen_pendiente = {"datos": datos, "turno": sesion.turno, "texto": texto}
        sesion.pedido_en_curso = {"productos": [{"producto_id": l["producto_id"], "nombre": l["nombre"],
                                                 "cantidad": l["cantidad"]} for l in cobro.lineas],
                                  "sector_cliente": ped["direccion"], "condiciones": list(condiciones or [])}
        return {"resumen": texto, "total_cliente_cop": cobro.total_cliente_cop,
                "siguiente_paso": "Muestra el resumen con [RESUMEN] y pregunta '¿Confirma su pedido?'. No generes el "
                                  "recibo hasta que el cliente confirme en su próximo mensaje."}

    # ------------------------------------------------------------ acciones [REQUIERE_CONFIRMACION]
    def generar_cotizacion() -> dict:
        """[REQUIERE_CONFIRMACION] Genera el RECIBO DE COMPRA del resumen que el cliente acaba de confirmar (no necesita
        datos: usa los del último resumen_pedido). Si no hay resumen confirmado, primero llama resumen_pedido.
        Devuelve `recibo`: el texto oficial, que el sistema pone en tu respuesta donde escribas [RECIBO]."""
        _exigir_mayor_de_edad()
        pend = sesion.resumen_pendiente
        if not pend:
            raise ValueError("No hay un resumen del pedido para confirmar. Cuando tengas todos los datos, llama "
                             "resumen_pedido, muéstralo con [RESUMEN] y pregunta '¿Confirma su pedido?'.")
        if pend["turno"] >= sesion.turno:
            raise ValueError("El cliente todavía no ha visto el resumen. Muéstralo con [RESUMEN], pregunta '¿Confirma su "
                             "pedido?' y termina el turno.")
        _exigir_confirmacion("generar el recibo de compra")
        ped = _armar_pedido(pend["datos"])
        cobro = ped["cobro"]
        condiciones_prod = {almacen.catalogo.obtener(i.producto_id).condiciones for i in ped["items"]
                            if almacen.catalogo.obtener(i.producto_id).condiciones}
        cot_id = nuevo_id("COT")
        numero = "FAC-" + cot_id.split("-", 1)[1].upper()
        ahora = datetime.now()
        recargos = [r for r in cobro.recargos if r["lo_paga"] == "cliente"]
        recibo = armar_recibo(numero, ped["titular"], ped["telefono"], ahora, cobro.lineas, cobro.domicilio_paga_cliente_cop,
                              recargos, cobro.total_cliente_cop, ped["direccion"], ped["nota"], ped["metodo"],
                              distribuidor=sesion.distribuidor_id, sin_factura=ped["sin_factura"])
        documento = (armar_documento_entrega(numero, ped["titular"], ped["telefono"], cobro.lineas, ped["direccion"],
                                             ped["nota"], ped["metodo"]) if ped["sin_factura"] else "")
        estado_pago = "pendiente_contraentrega" if ped["metodo"] == "efectivo" else "pendiente_pago"
        cot = Cotizacion(
            cotizacion_id=cot_id, cliente_id=cliente_id, items=ped["items"],
            subtotal_cop=cobro.subtotal_cop, domicilio_cop=cobro.domicilio_paga_cliente_cop,
            recargos_cop=cobro.recargos_cliente_cop,
            total_cop=cobro.total_cliente_cop, condiciones=" ".join(sorted(condiciones_prod)),
            vigencia=(ahora + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M"),
            numero_recibo=numero, titular=ped["titular"], telefono_contacto=ped["telefono"],
            direccion_entrega=ped["direccion"], metodo_pago=ped["metodo"], nota=ped["nota"],
            fecha_compra=ahora.strftime("%Y-%m-%dT%H:%M"), recibo=recibo, distribuidor_id=sesion.distribuidor_id,
            sin_factura=ped["sin_factura"], cliente_tercero=ped["cliente_tercero"], documento_entrega=documento,
            estado_pago=estado_pago,
            valor_contraentrega_cop=cobro.total_cliente_cop if ped["metodo"] == "efectivo" else 0)
        almacen.cotizaciones[cot.cotizacion_id] = cot
        sesion.resumen_pendiente = {}
        sesion.ultima_cotizacion_id = cot.cotizacion_id
        # Decisión del PO (2026-11-29): el código registra el pedido confirmado con el pago pendiente. Pasa a "venta"
        # cuando se confirme el pago (liquidación de la contraentrega o pasarela), con la integración.
        almacen.resultados.append(Resultado(
            cliente_id=cliente_id, resultado="pedido_confirmado", cotizacion_id=cot.cotizacion_id,
            estado_pago=estado_pago, alternativas_ofrecidas=sesion.alternativas_ofrecidas))
        # La comisión interna se guarda aparte, con su desglose. No viaja en la respuesta.
        traza = {"cotizacion_id": cot.cotizacion_id, "cliente_id": cliente_id, **cobro.traza_interna()}
        if sesion.distribuidor_id:
            # Comisión del distribuidor: porcentaje POR DEFINIR (None) hasta que Seda & Pecado lo fije en el registro.
            dist = almacen.distribuidores.obtener(sesion.distribuidor_id, incluir_inactivos=True)
            traza["distribuidor"] = {"distribuidor_id": sesion.distribuidor_id,
                                     "comision_pct": dist.comision_pct if dist else None,
                                     "estado": "por_definir" if not dist or dist.comision_pct is None else "definida"}
        almacen.comisiones.append(traza)
        vista = cot.model_dump(exclude={"documento_entrega", "valor_contraentrega_cop"})
        nota = ("El pedido quedó confirmado con el pago pendiente: no digas que ya está pagado. "
                + ("El paquete va sin precios. " if ped["sin_factura"] else ""))
        if ped["metodo"] == "transferencia":
            # v0.2.1: el código pega los datos de las cuentas debajo del recibo (config/cuentas_pago.json).
            vista["instrucciones_pago"] = instrucciones_transferencia(cobro.total_cliente_cop)
            nota += ("El sistema pone los datos de las cuentas y la solicitud del comprobante debajo del recibo: no "
                     "escribas números de cuenta ni ofrezcas un enlace de pago.")
        elif ped["metodo"] == "tarjeta":
            nota += "Pregúntale si quiere que le genere el enlace de pago."
        else:
            nota += "Recuérdale que paga en efectivo cuando el mensajero le entregue el paquete."
        vista["nota_para_mor"] = nota
        return vista

    def generar_enlace_pago(cotizacion_id: str, medio_pago: Optional[str] = None) -> dict:
        """[REQUIERE_CONFIRMACION] Genera un enlace de pago seguro para un recibo ya creado cuyo método de pago es
        TARJETA. Con transferencia no hay enlace (el cliente ya tiene las cuentas debajo del recibo) y con efectivo
        tampoco (paga al recibir).
        SIMULADO en esta versión: conectar a la pasarela de pagos real."""
        _exigir_mayor_de_edad()
        _exigir_confirmacion("generar el enlace de pago")
        if cotizacion_id not in almacen.cotizaciones:
            raise ValueError("No encuentro ese recibo. Genera primero el recibo de compra.")
        metodo = almacen.cotizaciones[cotizacion_id].metodo_pago or normalizar_metodo(medio_pago)
        if metodo == "efectivo":
            raise ValueError("El cliente eligió pagar en efectivo al recibir: no hay enlace de pago. Recuérdaselo.")
        if metodo == "transferencia":
            raise ValueError("Con transferencia no hay enlace de pago: el cliente ya tiene los datos de las cuentas debajo "
                             "del recibo. Pídele que comparta por aquí el pantallazo del comprobante.")
        enlace = {"url_pago": f"https://pagos.sedaypecado.example/{nuevo_id('PAGO')}",
                  "fecha_expiracion": (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
                  "medio_pago": metodo}
        almacen.enlaces_pago[cotizacion_id] = enlace
        return enlace

    def registrar_comprobante() -> dict:
        """Úsala cuando el cliente diga que ya hizo la transferencia o comparta el comprobante (pantallazo) del pago
        del último recibo. NO confirma el pago: lo deja pendiente de verificación por la tienda."""
        _exigir_mayor_de_edad()
        cot = almacen.cotizaciones.get(sesion.ultima_cotizacion_id)
        if not cot:
            raise ValueError("No hay un recibo en esta conversación. Primero se arma el pedido y se genera el recibo.")
        if cot.metodo_pago != "transferencia":
            raise ValueError("El comprobante solo aplica a pagos por transferencia; este recibo es "
                             + ("contraentrega en efectivo." if cot.metodo_pago == "efectivo" else "con tarjeta."))
        if cot.estado_pago != "comprobante_por_verificar":
            cot.estado_pago = "comprobante_por_verificar"
            almacen.notificaciones.append({
                "tipo": "comprobante_transferencia", "cotizacion_id": cot.cotizacion_id,
                "numero_recibo": cot.numero_recibo, "total_cop": cot.total_cop, "cliente_id": cliente_id,
                "distribuidor_id": sesion.distribuidor_id, "fecha": _ahora(), "estado": "pendiente_envio",
                "mensaje": f"El cliente compartió el comprobante de la transferencia del recibo {cot.numero_recibo}. "
                           "Verifique el pago para despachar."})
        return {"estado_pago": "comprobante_por_verificar",
                "nota_para_mor": "Agradécele el comprobante y dile que la tienda verifica el pago para despachar su "
                                 "pedido. No digas que el pago ya llegó, que quedó aprobado ni cuándo se despacha."}

    def agendar_cita(
        tipo: Literal["asesoria", "demo", "cierre", "postventa"],
        fecha_hora_preferida: str, modalidad: str, tema: str,
    ) -> dict:
        """[REQUIERE_CONFIRMACION] Agenda una reunión con un asesor humano o una tienda.
        La fecha va en formato AAAA-MM-DDTHH:MM."""
        _exigir_confirmacion("agendar la cita")
        cita = Cita(cita_id=nuevo_id("CITA"), cliente_id=cliente_id, tipo=tipo,
                    fecha_hora=_validar_fecha(fecha_hora_preferida), modalidad=modalidad,
                    tema=tema, asesor=_ASESOR_DEMO)
        almacen.citas[cita.cita_id] = cita
        return cita.model_dump()

    def enviar_propuesta(canal_envio: Literal["correo", "whatsapp"], mensaje_personalizado: str,
                         cotizacion_id: Optional[str] = None) -> str:
        """[REQUIERE_CONFIRMACION] Envía al cliente un resumen o propuesta por correo o WhatsApp.
        SIMULADO en esta versión: conectar a Gmail / WhatsApp."""
        _exigir_confirmacion("enviar la propuesta")
        if cotizacion_id and cotizacion_id not in almacen.cotizaciones:
            raise ValueError("No encuentro esa cotización.")
        return f"Propuesta enviada por {canal_envio}."

    # ------------------------------------------------------------ cierre y escalamiento
    def escalar_a_asesor(motivo: str, resumen_conversacion: str,
                         prioridad: Literal["baja", "media", "alta"] = "media") -> str:
        """Transfiere la conversación a un asesor humano con el contexto completo. Úsala si el cliente
        lo pide, si hay una queja o un tema legal o financiero, si se necesita un descuento fuera de
        política o si no tienes la información para responder con certeza.
        Salvo que el cliente pida una persona o presente una queja, primero pregúntale si quiere que lo
        conectes y solo la usas cuando acepte. Solo se puede escalar una vez por conversación."""
        if sesion.escalamiento_id:
            return f"Esta conversación ya fue transferida a un asesor ({sesion.escalamiento_id}). No la transfieras de nuevo."
        if not (sesion.confirmacion_vigente or sesion.solicita_humano):
            raise ValueError(
                "REQUIERE_CONFIRMACION: el cliente aún no aceptó que lo conectes con un asesor. Pregúntale "
                "'¿Quieres que te conecte con un asesor?' y termina el turno. No vuelvas a llamar esta herramienta "
                "hasta que acepte.")
        esc = Escalamiento(escalamiento_id=nuevo_id("ESC"), cliente_id=cliente_id, motivo=motivo,
                           resumen_conversacion=resumen_conversacion, prioridad=prioridad)
        almacen.escalamientos[esc.escalamiento_id] = esc
        sesion.escalamiento_id = esc.escalamiento_id
        return f"Conversación transferida a un asesor ({esc.escalamiento_id})."

    def registrar_resultado(
        resultado: Literal["cita", "seguimiento", "rechazo", "sin_ajuste", "no_apto"],
        alternativas_ofrecidas: int = 0, motivo_rechazo: Optional[str] = None,
        fecha_seguimiento: Optional[str] = None,
    ) -> str:
        """Registra el cierre de la conversación para analítica y seguimiento. Úsala solo al despedirte,
        una vez por resultado. "no_apto": el cliente es menor de edad. Los pedidos con recibo los registra el
        sistema solo (no uses esta herramienta para eso)."""
        if resultado == "venta":
            return "El pedido ya lo registra el sistema al generar el recibo; la venta se confirma con el pago."
        if resultado == "no_apto":
            marcar_menor(almacen, sesion)
        if any(r.cliente_id == cliente_id and r.resultado == resultado for r in almacen.resultados):
            return "Ese resultado ya estaba registrado."
        almacen.resultados.append(Resultado(
            cliente_id=cliente_id, resultado=resultado, motivo_rechazo=motivo_rechazo,
            alternativas_ofrecidas=sesion.alternativas_ofrecidas, fecha_seguimiento=fecha_seguimiento))
        if resultado in ("rechazo", "sin_ajuste", "no_apto"):
            sesion.despedida = True
        return "Resultado registrado."

    def programar_seguimiento(fecha: str, canal_contacto: str, motivo: str, autorizado_por_cliente: bool) -> str:
        """Programa un recordatorio de contacto futuro. Solo si el cliente lo autorizó expresamente."""
        if not autorizado_por_cliente:
            raise ValueError("No programes seguimientos sin autorización del cliente.")
        almacen.seguimientos.append(Seguimiento(
            cliente_id=cliente_id, fecha=_validar_fecha(fecha), canal=canal_contacto, motivo=motivo))
        return "Seguimiento programado."

    return [
        consultar_catalogo, consultar_tienda, identificar_distribuidor, calcular_domicilio, calcular_total, registrar_consentimiento,
        gestionar_lead, resumen_pedido, generar_cotizacion, generar_enlace_pago, registrar_comprobante, agendar_cita,
        enviar_propuesta, escalar_a_asesor, registrar_resultado, programar_seguimiento,
    ]
