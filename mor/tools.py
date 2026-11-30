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
    armar_recibo, direccion_literal, limpiar_nota, normalizar_metodo, validar_telefono, validar_titular,
)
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
        el precio. Si devuelve 'sin_coincidencias', no inventes: dilo y ofrece un asesor humano."""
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
        """Pagar en efectivo al recibir activa el recargo de recaudo (si el valor supera el umbral de las reglas)."""
        out = list(condiciones or [])
        if metodo_pago and normalizar_metodo(metodo_pago) == "efectivo" and "recaudo_efectivo" not in out:
            out.append("recaudo_efectivo")
        return out

    def calcular_total(
        productos: list[ItemCotizacion], sector_cliente: Optional[str] = None,
        condiciones: Optional[list[str]] = None, fecha_hora_entrega: Optional[str] = None,
        metodo_pago: Optional[str] = None,
    ) -> dict:
        """Calcula el total del pedido ANTES de comprar: subtotal de uno o varios productos, domicilio (si das la
        dirección o el barrio del cliente), recargos y total que paga el cliente. Úsala siempre que el
        cliente pida un total, y no sumes tú. Si no hay distancia verificada devuelve un error: no estimes.
        `condiciones` solo con lo que el cliente haya dicho: lluvia, domingo_festivo (si dice que es festivo),
        recaudo_efectivo (si pagará en efectivo al recibir) o segunda_parada. Si sabes cuándo se entrega, pasa
        `fecha_hora_entrega` (AAAA-MM-DDTHH:MM) y el domingo y la hora pico se detectan solos. Si el cliente ya eligió
        cómo pagará, pasa `metodo_pago` (efectivo, transferencia o tarjeta): el efectivo puede sumar un recargo y el
        total debe incluirlo."""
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
        if not sesion.consentimiento:
            raise ValueError("Falta la autorización de tratamiento de datos. Pídela y usa registrar_consentimiento.")
        almacen.leads[cliente_id] = Lead(
            cliente_id=cliente_id, nombre=nombre, contacto=contacto, tipo_cliente=tipo_cliente,
            necesidad=necesidad, productos_interes=productos_interes, etapa=etapa, notas=notas)
        return "Cliente potencial guardado."

    # ------------------------------------------------------------ acciones [REQUIERE_CONFIRMACION]
    def generar_cotizacion(
        productos: list[ItemCotizacion], sector_cliente: Optional[str] = None,
        condiciones: Optional[list[str]] = None, fecha_hora_entrega: Optional[str] = None,
        direccion_entrega: Optional[str] = None, titular: Optional[str] = None,
        telefono_contacto: Optional[str] = None, metodo_pago: Optional[str] = None, nota: Optional[str] = None,
    ) -> dict:
        """[REQUIERE_CONFIRMACION] Genera el RECIBO DE COMPRA con precios, domicilio y total oficiales. Datos obligatorios:
        `productos` (id y cantidad), `direccion_entrega` (completa, tal como la escribió el cliente: calle o carrera con número, barrio y municipio),
        `titular` (nombre completo de quien recibe), `telefono_contacto` y `metodo_pago` (efectivo, transferencia o
        tarjeta). `nota` es opcional ("dejar en portería", "llamar al llegar"). El cliente ya debe haber autorizado el
        tratamiento de sus datos. Si ya usaste `condiciones` o `fecha_hora_entrega` en calcular_total, pásalas igual.
        Devuelve `recibo`: el texto oficial, que el sistema pone en tu respuesta donde escribas [RECIBO]."""
        _exigir_confirmacion("generar el recibo de compra")
        items = [i if isinstance(i, ItemCotizacion) else ItemCotizacion(**i) for i in productos]
        if not items:
            raise ValueError("Indica al menos un producto con su id y cantidad.")
        direccion = " ".join((direccion_entrega or "").split())
        if direccion:
            direccion = direccion_literal(direccion, sesion.mensajes_cliente)
        faltan = [n for n, v in (("dirección de entrega completa", direccion), ("nombre completo del titular", titular),
                                 ("teléfono de contacto", telefono_contacto), ("método de pago", metodo_pago)) if not v]
        if faltan:
            raise ValueError("Faltan datos para el recibo: " + ", ".join(faltan) + ". Pídeselos al cliente (la nota es "
                             "opcional) y vuelve a llamar esta herramienta cuando los tengas.")
        titular_ok, telefono_ok = validar_titular(titular), validar_telefono(telefono_contacto)
        metodo_ok, nota_ok = normalizar_metodo(metodo_pago), limpiar_nota(nota)
        if not sesion.consentimiento:
            raise ValueError("Falta la autorización de tratamiento de datos (nombre y teléfono). Pídela, espera la "
                             "respuesta y usa registrar_consentimiento.")
        cobro = calcular_cobro(almacen.reglas.repo(), almacen.catalogo, items, sector_cliente or direccion,
                               condiciones=_condiciones_pago(_condiciones(condiciones, fecha_hora_entrega), metodo_ok),
                               resolver_km=_km_por_mapa)
        if cobro.total_cliente_cop is None:
            raise ValueError(cobro.domicilio_pendiente)
        if cobro.domicilios:
            sesion.acciones_ejecutadas.add("calcular_domicilio")
        condiciones_prod = {almacen.catalogo.obtener(i.producto_id).condiciones for i in items
                            if almacen.catalogo.obtener(i.producto_id).condiciones}
        cot_id = nuevo_id("COT")
        numero = "FAC-" + cot_id.split("-", 1)[1].upper()
        ahora = datetime.now()
        recargos = [r for r in cobro.recargos if r["lo_paga"] == "cliente"]
        recibo = armar_recibo(numero, titular_ok, telefono_ok, ahora, cobro.lineas, cobro.domicilio_paga_cliente_cop,
                              recargos, cobro.total_cliente_cop, direccion, nota_ok, metodo_ok,
                              distribuidor=sesion.distribuidor_id)
        cot = Cotizacion(
            cotizacion_id=cot_id, cliente_id=cliente_id, items=items,
            subtotal_cop=cobro.subtotal_cop, domicilio_cop=cobro.domicilio_paga_cliente_cop,
            recargos_cop=cobro.recargos_cliente_cop,
            total_cop=cobro.total_cliente_cop, condiciones=" ".join(sorted(condiciones_prod)),
            vigencia=(ahora + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M"),
            numero_recibo=numero, titular=titular_ok, telefono_contacto=telefono_ok, direccion_entrega=direccion,
            metodo_pago=metodo_ok, nota=nota_ok, fecha_compra=ahora.strftime("%Y-%m-%dT%H:%M"), recibo=recibo,
            distribuidor_id=sesion.distribuidor_id)
        almacen.cotizaciones[cot.cotizacion_id] = cot
        # La comisión interna se guarda aparte, con su desglose. No viaja en la respuesta.
        traza = {"cotizacion_id": cot.cotizacion_id, "cliente_id": cliente_id, **cobro.traza_interna()}
        if sesion.distribuidor_id:
            # Comisión del distribuidor: porcentaje POR DEFINIR (None) hasta que Seda & Pecado lo fije en el registro.
            dist = almacen.distribuidores.obtener(sesion.distribuidor_id, incluir_inactivos=True)
            traza["distribuidor"] = {"distribuidor_id": sesion.distribuidor_id,
                                     "comision_pct": dist.comision_pct if dist else None,
                                     "estado": "por_definir" if not dist or dist.comision_pct is None else "definida"}
        almacen.comisiones.append(traza)
        return cot.model_dump()

    def generar_enlace_pago(cotizacion_id: str, medio_pago: Optional[str] = None) -> dict:
        """[REQUIERE_CONFIRMACION] Genera un enlace de pago seguro para un recibo ya creado cuyo método de pago es
        transferencia o tarjeta. Con efectivo no hay enlace: el cliente paga al recibir.
        SIMULADO en esta versión: conectar a la pasarela de pagos real."""
        _exigir_confirmacion("generar el enlace de pago")
        if cotizacion_id not in almacen.cotizaciones:
            raise ValueError("No encuentro ese recibo. Genera primero el recibo de compra.")
        metodo = almacen.cotizaciones[cotizacion_id].metodo_pago or normalizar_metodo(medio_pago)
        if metodo == "efectivo":
            raise ValueError("El cliente eligió pagar en efectivo al recibir: no hay enlace de pago. Recuérdaselo.")
        enlace = {"url_pago": f"https://pagos.sedaypecado.example/{nuevo_id('PAGO')}",
                  "fecha_expiracion": (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
                  "medio_pago": metodo}
        almacen.enlaces_pago[cotizacion_id] = enlace
        return enlace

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
        resultado: Literal["venta", "cita", "seguimiento", "rechazo", "sin_ajuste"],
        alternativas_ofrecidas: int = 0, motivo_rechazo: Optional[str] = None,
        fecha_seguimiento: Optional[str] = None,
    ) -> str:
        """Registra el cierre de la conversación para analítica y seguimiento. Úsala solo al despedirte,
        una vez por resultado."""
        if any(r.cliente_id == cliente_id and r.resultado == resultado for r in almacen.resultados):
            return "Ese resultado ya estaba registrado."
        almacen.resultados.append(Resultado(
            cliente_id=cliente_id, resultado=resultado, motivo_rechazo=motivo_rechazo,
            alternativas_ofrecidas=sesion.alternativas_ofrecidas, fecha_seguimiento=fecha_seguimiento))
        if resultado in ("rechazo", "sin_ajuste"):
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
        gestionar_lead, generar_cotizacion, generar_enlace_pago, agendar_cita,
        enviar_propuesta, escalar_a_asesor, registrar_resultado, programar_seguimiento,
    ]
