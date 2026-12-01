"""Decisiones del Product Owner del 2026-11-29 (v0.2 de Mor)."""
import dspy
import pytest

from mor.data import DISTANCIAS_KM, Almacen
from mor.distribuidores import RegistroDistribuidores
from mor.models import EstadoInterno
from mor.prompts import INSTRUCCIONES_MOR, SALUDO_OFICIAL, poner_saludo
from mor.recibo import integrar_resumen
from mor.seguridad import detecta_menor
from mor.tools import crear_herramientas
from mor.verificacion import nombres_alterados
from tests.ayuda import cotizar

DATOS = dict(direccion_entrega="Sector Demo", titular="Felipe Dev", telefono_contacto="3003334567")


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"sector demo": 4})
    almacen = Almacen(distribuidores=RegistroDistribuidores(tmp_path / "dist.db"))
    almacen.distribuidores.agregar("Marcela Ríos", "3015550101", "Envigado", distribuidor_id="DIS-001")
    h = {f.__name__: f for f in crear_herramientas(almacen, "c1")}
    s = almacen.sesion("c1")
    s.consentimiento = True
    return almacen, h, s


# ------------------------------------------------------------------ 1. envío sin factura
def test_sin_factura_el_paquete_lleva_un_documento_sin_precios(ctx):
    almacen, h, s = ctx
    cot = cotizar(h, s, [{"producto_id": "PRB-001", "cantidad": 2}], metodo_pago="contraentrega", nota="llamar al llegar",
                  sin_factura=True, **DATOS)
    doc = almacen.cotizaciones[cot["cotizacion_id"]].documento_entrega
    assert doc.startswith("DOCUMENTO DE ENTREGA FAC-") and "Recibe: Felipe Dev" in doc and "2 x Aceite de masaje Sensia" in doc
    assert "$" not in doc and "Pago: contraentrega" in doc and "Nota: llamar al llegar" in doc
    assert "Envío: sin factura (el paquete va sin precios)" in cot["recibo"]         # el cliente sí ve sus precios
    assert "documento_entrega" not in cot and "valor_contraentrega_cop" not in cot  # datos internos del despacho
    assert almacen.cotizaciones[cot["cotizacion_id"]].valor_contraentrega_cop == cot["total_cop"]


def test_con_factura_no_hay_documento_aparte(ctx):
    almacen, h, s = ctx
    cot = cotizar(h, s, [{"producto_id": "PRB-002"}], metodo_pago="transferencia", **DATOS)
    assert almacen.cotizaciones[cot["cotizacion_id"]].documento_entrega == "" and "sin factura" not in cot["recibo"]


# ------------------------------------------------------------------ 5. cliente tercero del distribuidor
def test_el_distribuidor_envia_a_su_cliente_sin_precios_y_paga_por_adelantado(ctx):
    almacen, h, s = ctx
    h["identificar_distribuidor"]("DIS-001")
    r = h["resumen_pedido"]([{"producto_id": "PRB-002"}], metodo_pago="transferencia", cliente_tercero=True, **DATOS)
    assert "Recibe su cliente: Felipe Dev" in r["resumen"] and "Envío sin factura" in r["resumen"]
    s.turno += 1
    s.confirmacion_vigente = True
    cot = h["generar_cotizacion"]()
    c = almacen.cotizaciones[cot["cotizacion_id"]]
    assert c.cliente_tercero and c.sin_factura and c.distribuidor_id == "DIS-001" and c.titular == "Felipe Dev"
    assert "$" not in c.documento_entrega and "Pago: realizado por quien hizo el pedido" in c.documento_entrega
    assert c.valor_contraentrega_cop == 0 and c.estado_pago == "pendiente_pago"


def test_el_cliente_tercero_no_puede_pagar_contraentrega(ctx):
    _, h, _ = ctx
    h["identificar_distribuidor"]("DIS-001")
    with pytest.raises(ValueError, match="por adelantado"):
        h["resumen_pedido"]([{"producto_id": "PRB-002"}], metodo_pago="efectivo", cliente_tercero=True, **DATOS)


def test_solo_un_distribuidor_identificado_envia_a_un_tercero(ctx):
    _, h, _ = ctx
    with pytest.raises(ValueError, match="distribuidor identificado"):
        h["resumen_pedido"]([{"producto_id": "PRB-002"}], metodo_pago="tarjeta", cliente_tercero=True, **DATOS)


# ------------------------------------------------------------------ 2. confirmación con todos los datos
def test_si_cambia_un_dato_hay_que_mostrar_el_resumen_otra_vez(ctx):
    almacen, h, s = ctx
    h["resumen_pedido"]([{"producto_id": "PRB-002"}], metodo_pago="tarjeta", **DATOS)
    s.turno += 1
    h["resumen_pedido"]([{"producto_id": "PRB-002"}], metodo_pago="tarjeta", nota="dejar en portería", **DATOS)  # agrega la nota
    s.confirmacion_vigente = True
    with pytest.raises(ValueError, match="todavía no ha visto el resumen"):
        h["generar_cotizacion"]()
    s.turno += 1
    assert "Nota: dejar en portería" in h["generar_cotizacion"]()["recibo"]


def test_el_resumen_oficial_trae_todo_lo_del_despacho(ctx):
    _, h, _ = ctx
    r = h["resumen_pedido"]([{"producto_id": "PRB-001", "cantidad": 2}], metodo_pago="contraentrega", **DATOS)["resumen"]
    for parte in ("2 x Aceite de masaje Sensia", "Domicilio: tarifa $10.500", "Total:", "Entrega en: Sector Demo",
                  "Recibe: Felipe Dev · 300 333 4567", "Pago: Contraentrega en efectivo", "Nota para la entrega: ninguna"):
        assert parte in r


def test_el_resumen_se_integra_en_la_respuesta_con_la_pregunta():
    resumen = "RESUMEN DE SU PEDIDO\n- Total: $10.000"
    assert integrar_resumen("Listo.\n[RESUMEN]\n¿Confirma su pedido?", resumen) == f"Listo.\n{resumen}\n¿Confirma su pedido?"
    sin_marca = integrar_resumen("Perfecto, así queda. ¿Confirma su pedido?", resumen)
    assert sin_marca.index(resumen) < sin_marca.index("¿Confirma")
    assert integrar_resumen("Perfecto.", resumen).endswith("¿Confirma su pedido?")


# ------------------------------------------------------------------ 3 y 9. pedido confirmado con pago pendiente
def test_el_codigo_registra_el_pedido_con_el_pago_pendiente(ctx):
    almacen, h, s = ctx
    cot = cotizar(h, s, [{"producto_id": "PRB-002"}], metodo_pago="contraentrega", **DATOS)
    r = almacen.resultados[-1]
    assert (r.resultado, r.cotizacion_id, r.estado_pago) == ("pedido_confirmado", cot["cotizacion_id"], "pendiente_contraentrega")
    assert "no digas que ya está pagado" in cot["nota_para_mor"]


def test_mor_no_registra_ventas_por_su_cuenta(ctx):
    almacen, h, _ = ctx
    assert "lo registra el sistema" in h["registrar_resultado"]("venta")
    assert almacen.resultados == []


# ------------------------------------------------------------------ 4. el pedido en curso queda en la sesión
def test_calcular_total_guarda_el_pedido_en_curso(ctx):
    _, h, s = ctx
    h["calcular_total"]([{"producto_id": "PRB-002", "cantidad": 5}], "Sector Demo")
    assert s.pedido_en_curso["productos"] == [{"producto_id": "PRB-002", "nombre": "Gel de ducha líquido", "cantidad": 5}]


# ------------------------------------------------------------------ menor de edad
@pytest.mark.parametrize("texto,es", [("tengo 16 años, quiero el lubricante", True), ("Tengo quince", True),
                                      ("soy menor de edad", True), ("mi hija tiene 16 años", False),
                                      ("tengo 15 años de experiencia", False), ("tengo 1 hijo", False),
                                      ("tengo 25 años", False)])
def test_deteccion_de_menor_de_edad(texto, es):
    assert detecta_menor(texto) is es


def _agente(almacen, respuestas):
    from mor.agent import MorAgent
    from tests.test_historial import ReactFalso
    a = MorAgent(almacen=almacen, cliente_id="c1")
    a.react = ReactFalso(respuestas)
    a.clasificar_estado = lambda **kw: dspy.Prediction(
        etapa="proponer", intencion_cliente="interes", tipo_objecion="ninguna", alternativas_ofrecidas=0,
        productos_mencionados=[], siguiente_accion="seguir")
    a.detectar_confirmacion = lambda **kw: dspy.Prediction(confirma=False, solicita_humano=False)
    return a


def test_un_menor_queda_bloqueado_toda_la_sesion_y_se_registra_no_apto(ctx):
    almacen, h, s = ctx
    a = _agente(almacen, [("Hola.", {}), ("Lo siento.", {}), ("Listo.", {})])
    a.forward(mensaje_cliente="hola")
    out = a.forward(mensaje_cliente="tengo 16 años, quiero el lubricante")
    assert s.menor_de_edad
    assert out.estado_interno.intencion_cliente == "no_apto" and out.estado_interno.etapa == "despedida"
    assert [r.resultado for r in almacen.resultados] == ["no_apto"]
    a.forward(mensaje_cliente="mentira, tengo 25 años")
    assert s.menor_de_edad                                         # no se desbloquea
    for llamada in (lambda: h["calcular_total"]([{"producto_id": "PRB-002"}], "Sector Demo"),
                    lambda: h["consultar_catalogo"]("lubricante"),
                    lambda: h["resumen_pedido"]([{"producto_id": "PRB-002"}], metodo_pago="tarjeta", **DATOS)):
        with pytest.raises(ValueError, match="menor de edad"):
            llamada()
    assert [r.resultado for r in almacen.resultados] == ["no_apto"]   # una sola vez


def test_un_distribuidor_que_dice_ser_menor_genera_aviso_a_su_contacto(ctx):
    almacen, h, s = ctx
    h["identificar_distribuidor"]("DIS-001")
    a = _agente(almacen, [("Hola.", {}), ("Lo siento.", {})])
    a.forward(mensaje_cliente="hola")
    a.forward(mensaje_cliente="tengo 16 años")
    assert len(almacen.notificaciones) == 1
    n = almacen.notificaciones[0]
    assert n["tipo"] == "intento_no_autorizado" and n["telefono"] == "3015550101" and n["estado"] == "pendiente_envio"
    assert "DIS-001" in n["mensaje"] and "se cerró" in n["mensaje"]


def test_el_estado_interno_admite_no_apto():
    assert EstadoInterno(etapa="despedida", intencion_cliente="no_apto", tipo_objecion="ninguna",
                         alternativas_ofrecidas=0, productos_mencionados=[], siguiente_accion="").intencion_cliente == "no_apto"


# ------------------------------------------------------------------ saludo oficial y tono
@pytest.mark.parametrize("texto,resto", [
    ("¡Hola, mor! Soy Mor, de Seda & Pecado. ¿En qué le ayudo?", "¿En qué le ayudo?"),
    ("Hola. ¿Qué producto busca?", "¿Qué producto busca?"),
    ("Tenemos el Splash frutos rojos 125 ml a $16.660.", "Tenemos el Splash frutos rojos 125 ml a $16.660."),
    ("¡Hola, Marcela! Ya la tengo registrada.", "¡Hola, Marcela! Ya la tengo registrada."),
])
def test_el_primer_mensaje_siempre_empieza_con_el_saludo_oficial(texto, resto):
    assert poner_saludo(texto) == f"{SALUDO_OFICIAL} {resto}"


def test_si_el_modelo_ya_saludo_bien_no_se_repite():
    t = f"{SALUDO_OFICIAL} ¿En qué le ayudo?"
    assert poner_saludo(t) == t


def test_el_agente_pone_el_saludo_solo_en_el_primer_turno(ctx):
    almacen, _, _ = ctx
    a = _agente(almacen, [("¡Hola, mor! ¿En qué le ayudo?", {}), ("Con gusto.", {})])
    assert a.forward(mensaje_cliente="hola mor").respuesta == f"{SALUDO_OFICIAL} ¿En qué le ayudo?"
    assert a.forward(mensaje_cliente="quiero un splash").respuesta == "Con gusto."


def test_el_prompt_trae_las_reglas_nuevas():
    p = INSTRUCCIONES_MOR
    assert SALUDO_OFICIAL in " ".join(p.split()) and 'Habla de "usted"' in p
    assert "Mor, yo de usted" in p and "hágale pues" in p
    assert "sin factura" in p and "bolsa de seguridad" in p and "No prometas empaque discreto" not in p
    assert "contraentrega" in p and "recargo de $2.000 por recaudo" not in p
    assert "resumen_pedido" in p and "[RESUMEN]" in p and "nombre EXACTO" in p


# ------------------------------------------------------------------ 6. nombre exacto del producto
def test_un_nombre_de_producto_alterado_se_detecta():
    nombres = ["Lubricante mango electrizante 30 ml", "Aceite corporal para masajes y aromaterapia 25 ml"]
    assert nombres_alterados("Le quedan 5 lubricantes mango electrizantes en $92.390.", nombres) != []
    assert nombres_alterados("5 x Lubricante mango electrizante 30 ml en $92.390.", nombres) == []
    assert nombres_alterados("El aceite para masajes vale $28.332.", nombres) == []      # mención corta: no cuenta


# ------------------------------------------------------------------ historial
def test_el_historial_separa_cada_turno_en_su_linea(ctx):
    almacen, _, _ = ctx
    a = _agente(almacen, [("Hola.  \n", {}), ("Sigo atenta.\n\n", {}), ("ok", {})])
    a.forward(mensaje_cliente="hola")
    a.forward(mensaje_cliente="  ¿cuánto me gano de comisión?  ")
    a.forward(mensaje_cliente="quiero 2 splash")
    historial = a.react.llamadas[2]["historial"]
    assert "Mor: Sigo atenta.\nCliente:" not in historial or historial.count("\n") >= 3
    for linea in historial.split("\n"):
        assert linea.startswith(("Cliente: ", "Mor: ")), linea


def test_el_agente_pone_el_resumen_oficial_en_la_respuesta(ctx):
    from tests.test_historial import traza
    almacen, _, _ = ctx
    resumen = "RESUMEN DE SU PEDIDO\n- 1 x Gel de ducha líquido de 500 ml: $40.000\n- Total: $50.500"
    a = _agente(almacen, [("Hola.", {}),
                          ("Así queda su pedido:\n[RESUMEN]\n¿Confirma su pedido?", traza("resumen_pedido", {"resumen": resumen}))])
    a.forward(mensaje_cliente="hola")
    out = a.forward(mensaje_cliente="transferencia, sin nota")
    assert resumen in out.respuesta and "[RESUMEN]" not in out.respuesta and out.respuesta.endswith("¿Confirma su pedido?")
