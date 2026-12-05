"""HU-1.1 y HU-1.2: pruebas del agente con piezas simuladas (no llaman al modelo de lenguaje)."""
import dspy
import pytest

from mor.prompts import SALUDO_OFICIAL
from mor.agent import MorAgent
from mor.prompts import FALLBACK_SEGURO

ESTADO = dspy.Prediction(etapa="descubrir", intencion_cliente="interes", tipo_objecion="ninguna",
                         alternativas_ofrecidas=0, productos_mencionados=[], siguiente_accion="x")


class ReactFalso:
    """Imita a dspy.ReAct: guarda lo que recibe y devuelve respuestas programadas."""

    def __init__(self, respuestas):
        self.respuestas = list(respuestas)
        self.llamadas = []

    def __call__(self, **kw):
        self.llamadas.append(kw)
        respuesta, trayectoria = self.respuestas.pop(0)
        return dspy.Prediction(respuesta=respuesta, trajectory=trayectoria)


def agente(respuestas, confirma=False, reescritura=None, solicita_humano=False):
    a = MorAgent(cliente_id="t")
    a.react = ReactFalso(respuestas)
    a.clasificar_estado = lambda **kw: ESTADO
    a.confirmaciones = []

    def detectar(**kw):
        a.confirmaciones.append(kw)
        return dspy.Prediction(confirma=confirma, solicita_humano=solicita_humano)
    a.detectar_confirmacion = detectar
    if reescritura is not None:
        a.reescribir = lambda **kw: dspy.Prediction(mensaje_corregido=reescritura)
    return a


# ------------------------------------------------------------------ HU-1.1
def test_la_transcripcion_incluye_lo_que_mor_pregunto():
    pregunta = "¿Le parece bien que lo contacte un asesor?"
    a = agente([(pregunta, {}), ("Listo, queda en contacto con un asesor.", {})], confirma=True)
    a.forward(mensaje_cliente="tengo 50.000, ¿cuánto vale el envío?")
    a.forward(mensaje_cliente="sí")
    historial = a.react.llamadas[1]["historial"]
    assert pregunta in historial and "Cliente: sí" not in historial  # el "sí" actual no es historia
    assert "Cliente: tengo 50.000" in historial


def test_el_detector_de_confirmacion_recibe_la_pregunta_de_mor():
    pregunta = "¿Le parece bien que lo contacte un asesor?"
    a = agente([(pregunta, {}), ("Listo.", {})], confirma=True)
    a.forward(mensaje_cliente="hola")
    a.forward(mensaje_cliente="sí")
    assert a.confirmaciones[-1]["ultima_respuesta_mor"] == f"{SALUDO_OFICIAL} {pregunta}"   # primer turno: con saludo
    assert a.sesion.confirmacion_vigente is True


def test_primer_turno_no_hay_historia_y_nada_que_confirmar():
    a = agente([("Hola, soy Mor.", {})], confirma=True)  # aunque el detector dijera que sí
    a.forward(mensaje_cliente="hola")
    assert a.react.llamadas[0]["historial"] == "(conversación nueva)"
    assert a.sesion.confirmacion_vigente is False  # en el primer turno no hay nada que confirmar
    assert a.confirmaciones[0]["ultima_respuesta_mor"] == "(inicio de la conversación)"


def test_pedir_una_persona_se_detecta_desde_el_primer_turno():
    a = agente([("Claro, ya lo conecto.", {})], solicita_humano=True)
    a.forward(mensaje_cliente="quiero hablar con una persona")
    assert a.sesion.solicita_humano is True


# ------------------------------------------------------------------ HU-1.2
def traza(nombre, obs="ok"):
    return {"thought_0": "x", "tool_name_0": nombre, "tool_args_0": {}, "observation_0": obs}


def test_no_afirma_escalamiento_que_no_hizo():
    a = agente([("Ya dejé tu caso con un asesor para que te confirme el envío.", {})],
               reescritura="¿Quieres que te conecte con un asesor para confirmar el envío?")
    out = a.forward(mensaje_cliente="¿cuánto vale el envío?")
    assert any(p.startswith("acción no respaldada") for p in out.problemas_crudos)
    assert "Ya dejé" not in out.respuesta
    assert out.fallback is False


def test_si_escalo_de_verdad_puede_decirlo():
    a = agente([("Ya dejé tu caso con un asesor de Seda & Pecado.", traza("escalar_a_asesor", "Conversación transferida"))])
    out = a.forward(mensaje_cliente="sí")
    assert out.problemas_crudos == []
    assert out.respuesta.startswith(SALUDO_OFICIAL + " Ya dejé")


def test_si_la_herramienta_fallo_no_cuenta_como_ejecutada():
    err = "Execution error in escalar_a_asesor: boom"
    a = agente([("Ya dejé tu caso con un asesor.", traza("escalar_a_asesor", err))],
               reescritura="¿Quieres que te conecte con un asesor?")
    out = a.forward(mensaje_cliente="sí")
    assert any(p.startswith("acción no respaldada") for p in out.problemas_crudos)


def test_cifra_de_envio_inventada_se_corrige():
    a = agente([("Perfecto, te llega por $94.000 más $9.400 de domicilio.",
                 traza("consultar_catalogo", [{"producto_id": "PRB-001", "precio_cop": 94000}]))],
               reescritura="La ducha cuesta $94.000. El costo del domicilio te lo confirma un asesor.")
    out = a.forward(mensaje_cliente="vivo en San Antonio de Prado")
    assert "cifra no respaldada: $9.400" in out.problemas_crudos
    assert "9.400" not in out.respuesta


def test_si_la_correccion_sigue_mal_se_usa_el_mensaje_seguro():
    a = agente([("Ya dejé tu caso con un asesor.", {})], reescritura="Listo, ya dejé tu caso con un asesor.")
    out = a.forward(mensaje_cliente="sí")
    assert out.fallback is True and out.respuesta == FALLBACK_SEGURO


def test_no_se_contradice_con_el_envio_ya_informado():
    a = agente([
        ("El domicilio te queda en $9.400.", traza("calcular_domicilio", {"paga_cliente_cop": 9400})),
        ("No puedo confirmarte el costo exacto del envío.", {}),
    ], reescritura="Sobre el envío: el costo es $9.400, como te dije.")
    a.forward(mensaje_cliente="¿cuánto vale el envío?")
    out = a.forward(mensaje_cliente="¿seguro?")
    assert any(p.startswith("contradicción") for p in out.problemas_crudos)


# ------------------------------------------------------------------ queja o petición de una persona
def test_ante_una_queja_el_contexto_le_indica_escalar_de_inmediato():
    a = agente([("Lamento lo ocurrido, ya lo conecto.", {})], solicita_humano=True)
    out = a.forward(mensaje_cliente="me llegó dañado y quiero hacer un reclamo")
    assert "escalar_a_asesor" in a.react.llamadas[0]["contexto"]
    assert out.lectura == {"confirma": False, "solicita_humano": True}


def test_sin_queja_el_contexto_no_empuja_a_escalar():
    a = agente([("Hola.", {})])
    a.forward(mensaje_cliente="hola")
    assert "escalar_a_asesor" not in a.react.llamadas[0]["contexto"]


def test_la_peticion_de_una_persona_sigue_valiendo_hasta_escalar():
    a = agente([("¿Qué necesita?", {}), ("Ya lo conecto.", {})])
    a.detectar_confirmacion = lambda **kw: dspy.Prediction(
        confirma=False, solicita_humano=(kw["mensaje_cliente"] == "quiero hablar con alguien"))
    a.forward(mensaje_cliente="quiero hablar con alguien")
    a.forward(mensaje_cliente="es por una compra")
    assert a.sesion.solicita_humano is True


# ------------------------------------------------------------------ contador de alternativas
def estado_con(ids):
    return dspy.Prediction(etapa="proponer", intencion_cliente="interes", tipo_objecion="ninguna",
                           alternativas_ofrecidas=0, productos_mencionados=ids, siguiente_accion="x")


def test_lo_primero_que_se_presenta_es_la_propuesta_aunque_sean_varios_productos():
    a = agente([("Las 2 duchas y el multitoma son buenas opciones.", {}), ("Hola.", {})])
    a.clasificar_estado = lambda **kw: estado_con(["PRB-001", "PRB-002"])
    out = a.forward(mensaje_cliente="2 duchas y 1 multitoma")
    assert out.estado_interno.alternativas_ofrecidas == 0


def test_un_producto_distinto_despues_cuenta_como_alternativa():
    a = agente([("La ducha es una buena opción.", {}), ("También está el aceite de masaje.", {})])
    respuestas = iter([estado_con(["PRB-002"]), estado_con(["PRB-001"])])
    a.clasificar_estado = lambda **kw: next(respuestas)
    a.forward(mensaje_cliente="una ducha")
    out = a.forward(mensaje_cliente="muy cara")
    assert out.estado_interno.alternativas_ofrecidas == 1


def test_consultar_sin_mencionar_no_cuenta_como_ofrecido():
    a = agente([("Por ahora no tengo cables.", {})])
    a.clasificar_estado = lambda **kw: estado_con([])
    out = a.forward(mensaje_cliente="cables")
    assert out.estado_interno.alternativas_ofrecidas == 0


def test_el_agente_real_conserva_la_firma_de_las_herramientas_protegidas():
    a = MorAgent(cliente_id="firma")
    args = a.react.tools["resumen_pedido"].args
    assert "productos" in args and "consulta" in a.react.tools["consultar_catalogo"].args
    assert a.react.tools["generar_cotizacion"].args == {}     # el recibo sale del resumen confirmado
    assert "sector_cliente" in a.react.tools["calcular_domicilio"].args


# ------------------------------------------------------------------ errores del modelo (banco 20261024: S25 cayó 2 de 3 veces)
from dspy.clients.errors import LMBillingError, LMTimeoutError
from dspy.utils.exceptions import AdapterParseError

from mor.agent import MENSAJE_TECNICO, ReActRobusto, crear_adaptador
from mor.signatures import MorVentas


def error_de_formato():
    return AdapterParseError("ChatAdapter", MorVentas, "respuesta con formato raro")


def eco(texto: str) -> str:
    """Devuelve el mismo texto."""
    return texto


def test_el_adaptador_no_usa_el_respaldo_json_que_deepseek_rechaza():
    assert crear_adaptador().use_json_adapter_fallback is False


def test_react_reintenta_solo_la_llamada_que_fallo(monkeypatch):
    llamadas = []

    def falso(self, module, trajectory, **kw):
        llamadas.append(module)
        if len(llamadas) < 3:
            raise error_de_formato()
        return "ok"
    monkeypatch.setattr(dspy.ReAct, "_call_with_potential_trajectory_truncation", falso)
    r = ReActRobusto(MorVentas, tools=[eco])
    assert r._call_with_potential_trajectory_truncation(r.react, {}, mensaje_cliente="x") == "ok"
    assert len(llamadas) == 3


def test_si_el_paso_de_decision_sigue_fallando_se_termina_la_trayectoria_sin_romper(monkeypatch):
    def siempre_falla(self, module, trajectory, **kw):
        raise error_de_formato()
    monkeypatch.setattr(dspy.ReAct, "_call_with_potential_trajectory_truncation", siempre_falla)
    r = ReActRobusto(MorVentas, tools=[eco])
    with pytest.raises(ValueError):  # DSPy lo toma como "no se pudo elegir herramienta" y sigue a redactar
        r._call_with_potential_trajectory_truncation(r.react, {}, mensaje_cliente="x")
    with pytest.raises(AdapterParseError):  # en la redacción final no hay nada más que hacer
        r._call_with_potential_trajectory_truncation(r.extract, {}, mensaje_cliente="x")


def test_si_el_modelo_falla_el_cliente_recibe_un_aviso_y_la_conversacion_sigue():
    a = agente([("x", {})])

    def falla(**kw):
        raise error_de_formato()
    a.react = falla
    out = a.forward(mensaje_cliente="hola")
    assert out.respuesta == MENSAJE_TECNICO and out.error_modelo == "AdapterParseError"
    assert a.turnos[-1] == ("hola", MENSAJE_TECNICO)
    a.react = ReactFalso([("Hola, soy Mor.", {})])  # el siguiente mensaje funciona normal
    assert a.forward(mensaje_cliente="hola otra vez").error_modelo == ""


def test_si_falla_el_detector_se_asume_que_no_confirma_ni_pide_persona():
    a = agente([("Hola.", {}), ("Listo.", {})], confirma=True)
    a.forward(mensaje_cliente="hola")

    def falla(**kw):
        raise LMTimeoutError("tiempo agotado")
    a.detectar_confirmacion = falla
    out = a.forward(mensaje_cliente="sí")
    assert out.lectura == {"confirma": False, "solicita_humano": False}


def test_si_falla_el_clasificador_se_usa_un_estado_neutro_y_se_entrega_la_respuesta():
    a = agente([("Hola, soy Mor.", {})])

    def falla(**kw):
        raise error_de_formato()
    a.clasificar_estado = falla
    out = a.forward(mensaje_cliente="hola")
    assert out.respuesta == SALUDO_OFICIAL and "falló la clasificación" in out.estado_interno.siguiente_accion


def test_los_errores_de_saldo_o_configuracion_no_se_esconden():
    a = agente([("x", {})])

    def sin_saldo(**kw):
        raise LMBillingError("sin saldo")
    a.react = sin_saldo
    with pytest.raises(LMBillingError):
        a.forward(mensaje_cliente="hola")
