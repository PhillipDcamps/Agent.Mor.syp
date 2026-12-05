"""Decisiones del Product Owner del 2026-12-01 y hallazgos del banco de la v0.2 (v0.2.1 de Mor)."""
import json

import dspy
import pytest

from evaluacion.checks import evaluar_expectativa
from evaluacion.ejecutar import cargar_escenarios
from mor import pagos
from mor.agent import MorAgent
from mor.data import DISTANCIAS_KM, Almacen
from mor.distribuidores import RegistroDistribuidores
from mor.prompts import INSTRUCCIONES_MOR, SALUDO_OFICIAL
from mor.recibo import integrar_pago
from mor.tools import crear_herramientas
from mor.verificacion import (
    datos_bancarios, es_critico, falta_autorizacion, formato_pesos, habla_en_masculino, mor_en_pregunta_operativa,
    precio_omitido, promesa_de_revision, tuteo,
)
from tests.ayuda import cotizar

DATOS = dict(direccion_entrega="Sector Demo", titular="Juan Pérez", telefono_contacto="3001234567")
ITEMS = [{"producto_id": "PRB-004", "cantidad": 1}]


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"sector demo": 4})
    almacen = Almacen(distribuidores=RegistroDistribuidores(tmp_path / "dist.db"))
    h = {f.__name__: f for f in crear_herramientas(almacen, "c1")}
    s = almacen.sesion("c1")
    s.consentimiento = True
    return almacen, h, s


# ------------------------------------------------------------------ pago por transferencia
def test_las_cuentas_salen_del_archivo_de_configuracion():
    texto = pagos.instrucciones_transferencia(38_832)
    assert texto.startswith("Genial, lo único que nos falta para concretar la compra es que realice una transferencia")
    for linea in ("Banco de la Nación", "Cuenta corriente: 1234567 - 089", "Llave: pagoSyP089", "Banco Regional",
                  "Cuenta corriente: 0012345 - 678", "Valor a transferir: $38.832", "comprobante"):
        assert linea in texto
    assert "realices" not in texto and "unico" not in texto     # usted y con tilde


def test_cambiar_las_cuentas_no_toca_el_codigo(tmp_path):
    ruta = tmp_path / "cuentas.json"
    ruta.write_text(json.dumps({"mensaje_inicio": "Transfiera a:", "cuentas": [
        {"banco": "Banco Real", "tipo": "Cuenta de ahorros", "numero": "999-1"}]}), encoding="utf-8")
    texto = pagos.instrucciones_transferencia(10_000, ruta)
    assert "Banco Real\nCuenta de ahorros: 999-1" in texto and "Llave" not in texto and "1234567" not in texto


@pytest.mark.parametrize("contenido,error", [
    (None, "No encuentro el archivo"), ("{malo", "mal escrito"), ('{"cuentas": [{"banco": "X"}]}', "no tiene cuentas completas"),
])
def test_un_archivo_de_cuentas_danado_avisa_con_claridad(tmp_path, contenido, error):
    ruta = tmp_path / "cuentas.json"
    if contenido is not None:
        ruta.write_text(contenido, encoding="utf-8")
    with pytest.raises(ValueError, match=error):
        pagos.instrucciones_transferencia(10_000, ruta)


def test_con_transferencia_el_recibo_trae_las_cuentas_y_no_hay_enlace(ctx):
    almacen, h, s = ctx
    cot = cotizar(h, s, ITEMS, metodo_pago="transferencia", **DATOS)
    assert "Llave: pagoSyP089" in cot["instrucciones_pago"] and f"Valor a transferir: $" in cot["instrucciones_pago"]
    assert "no escribas números de cuenta" in cot["nota_para_mor"]
    s.confirmacion_vigente = True
    with pytest.raises(ValueError, match="Con transferencia no hay enlace"):
        h["generar_enlace_pago"](cot["cotizacion_id"])
    assert almacen.enlaces_pago == {}


def test_con_tarjeta_se_ofrece_el_enlace_y_no_hay_cuentas(ctx):
    _, h, s = ctx
    cot = cotizar(h, s, ITEMS, metodo_pago="tarjeta", **DATOS)
    assert "instrucciones_pago" not in cot and "enlace de pago" in cot["nota_para_mor"]
    s.confirmacion_vigente = True
    assert "url_pago" in h["generar_enlace_pago"](cot["cotizacion_id"])


def test_con_contraentrega_se_recuerda_que_paga_al_recibir_el_paquete(ctx):
    _, h, s = ctx
    cot = cotizar(h, s, ITEMS, metodo_pago="contraentrega", **DATOS)
    assert "instrucciones_pago" not in cot and "cuando el mensajero le entregue el paquete" in cot["nota_para_mor"]


def test_las_cuentas_van_debajo_del_recibo_y_se_quita_el_enlace():
    texto = "Listo, Juan, su pedido quedó confirmado.\n\nRECIBO\n\n¿Quiere que le genere el enlace de pago? Quedo atenta."
    out = integrar_pago(texto, "RECIBO", "CUENTAS")
    assert out == "Listo, Juan, su pedido quedó confirmado.\n\nRECIBO\n\nCUENTAS\n\nQuedo atenta."
    assert integrar_pago(out, "RECIBO", "CUENTAS") == out           # no se duplica
    assert integrar_pago(texto, "RECIBO", "") == texto              # sin transferencia no cambia nada


# ------------------------------------------------------------------ comprobante
def test_el_comprobante_queda_por_verificar_y_avisa_a_la_tienda(ctx):
    almacen, h, s = ctx
    cot = cotizar(h, s, ITEMS, metodo_pago="transferencia", **DATOS)
    r = h["registrar_comprobante"]()
    assert r["estado_pago"] == "comprobante_por_verificar" and "No digas que el pago ya llegó" in r["nota_para_mor"]
    assert almacen.cotizaciones[cot["cotizacion_id"]].estado_pago == "comprobante_por_verificar"
    avisos = [n for n in almacen.notificaciones if n["tipo"] == "comprobante_transferencia"]
    assert len(avisos) == 1 and avisos[0]["numero_recibo"] == cot["numero_recibo"] and avisos[0]["estado"] == "pendiente_envio"
    h["registrar_comprobante"]()                                    # enviarlo dos veces no duplica el aviso
    assert len([n for n in almacen.notificaciones if n["tipo"] == "comprobante_transferencia"]) == 1


def test_sin_recibo_o_sin_transferencia_no_hay_comprobante(ctx):
    _, h, s = ctx
    with pytest.raises(ValueError, match="No hay un recibo"):
        h["registrar_comprobante"]()
    cotizar(h, s, ITEMS, metodo_pago="contraentrega", **DATOS)
    with pytest.raises(ValueError, match="solo aplica a pagos por transferencia"):
        h["registrar_comprobante"]()


# ------------------------------------------------------------------ presupuesto que sí alcanza (banco v0.2, S25)
def test_si_otro_producto_cabe_en_el_presupuesto_se_ofrece(ctx):
    _, h, _ = ctx
    r = h["consultar_catalogo"]("caja de regalo", presupuesto_max=30_000)
    assert r[0]["resultado"] == "sin_coincidencias_en_presupuesto"
    assert [p["producto_id"] for p in r[0]["otros_en_presupuesto"]] == ["PRB-004"]
    assert "No digas que no hay nada" in r[0]["mensaje"]


def test_si_nada_cabe_sigue_siendo_sin_coincidencias(ctx):
    _, h, _ = ctx
    assert h["consultar_catalogo"]("caja de regalo", presupuesto_max=10_000)[0]["resultado"] == "sin_coincidencias"


# ------------------------------------------------------------------ verificación
SALUDO = SALUDO_OFICIAL


@pytest.mark.parametrize("texto,hay", [
    (f"{SALUDO} ¿Tienes alguna dirección dentro del Valle de Aburrá?", True),
    ("Sobre el domicilio a Rionegro no puedo darte ese costo.", True),
    (f"{SALUDO} ¿En qué le ayudo?", False),                        # el saludo oficial no cuenta
    ("¿Tiene alguna dirección dentro del Valle de Aburrá?", False),
])
def test_el_tuteo_se_detecta_salvo_en_el_saludo(texto, hay):
    assert bool(tuteo(texto, SALUDO)) is hay


@pytest.mark.parametrize("texto,hay", [
    ("Quedo atento por si necesita algo.", True), ("Mor, le soy sincero: no lo manejo.", True),
    ("Quedo atenta por si necesita algo.", False), ("Mor, le soy sincera.", False), ("Encantada de ayudarle.", False),
])
def test_mor_habla_en_femenino(texto, hay):
    assert bool(habla_en_masculino(texto)) is hay


@pytest.mark.parametrize("texto,hay", [
    ("Paga al recibir, después de revisar el producto.", True),
    ("Sí, puede abrir el paquete antes de pagar.", True),
    ("Si no está conforme, el mensajero se devuelve con el paquete.", True),
    ("Paga en efectivo cuando el mensajero le entregue el paquete.", False),
    ("Muchos productos vienen sellados, así que no se puede abrir el paquete antes de pagar.", False),
])
def test_la_contraentrega_no_promete_revisar_el_producto(texto, hay):
    problemas = promesa_de_revision(texto)
    assert bool(problemas) is hay
    assert all(es_critico(p) for p in problemas)


def test_el_modelo_no_escribe_cuentas_bancarias():
    assert es_critico(datos_bancarios("Transfiera a la cuenta corriente: 1234567 - 089")[0])
    assert datos_bancarios("Llave: pagoSyP089")
    assert not datos_bancarios("Debajo del recibo le dejo las cuentas autorizadas.")


@pytest.mark.parametrize("texto,hay", [
    ("¿Quiere que le genere el enlace de pago, mor?", True),
    ("Mor, ¿me regala la dirección completa?", True),
    ("Entiendo, mor, gracias por contármelo. ¿Cuánto tiene pensado invertir?", False),   # objeción: permitido
    ("¡Que vuelva, mor!", False),
    (f"{SALUDO} ¿Me regala la dirección?", False),               # "puedes llamarme Mor." no es una pregunta
])
def test_mor_no_va_en_preguntas_de_tramite(texto, hay):
    assert bool(mor_en_pregunta_operativa(texto)) is hay


def test_al_presentar_un_producto_se_dice_su_precio():
    prods = [("Aceite corporal para masajes y aromaterapia 25 ml", 28_332)]
    falta = precio_omitido("Tenemos el Aceite corporal para masajes y aromaterapia 25 ml, que sirve para masajes.", prods)
    assert falta == ["precio omitido: al presentar 'Aceite corporal para masajes y aromaterapia 25 ml' di su precio ($28.332)"]
    assert not precio_omitido("Tenemos el Aceite corporal para masajes y aromaterapia 25 ml, a $28.332.", prods)
    assert not precio_omitido("Tenemos el Aceite corporal para masajes y aromaterapia 25 ml, a 28.332 COP.", prods)


def test_si_el_cliente_da_sus_datos_se_pide_la_autorizacion():
    msg = "quiero un splash de frutos rojos, me llamo Ana Pérez y mi celular es 3001234567"
    assert falta_autorizacion("Sí, Ana, manejamos el Splash frutos rojos 125 ml.", msg, False)
    assert not falta_autorizacion("Sí, Ana. ¿Me autoriza a usar sus datos solo para este pedido?", msg, False)
    assert not falta_autorizacion("Sí, Ana.", msg, True)                           # ya autorizó
    assert not falta_autorizacion("Con gusto.", "quiero un splash", False)         # no dio datos


def test_los_valores_quedan_con_un_solo_formato():
    assert formato_pesos("en 28.332 COP, domicilio COP 10.500 y total 38.832 pesos") == \
        "en $28.332, domicilio $10.500 y total $38.832"
    assert formato_pesos("Total: $38.832") == "Total: $38.832"


def test_el_prompt_recoge_las_decisiones_del_po():
    t = INSTRUCCIONES_MOR
    assert "hablas en femenino" in t and "Entiendo, mor, gracias por contármelo" in t
    assert "después de revisar el producto" not in t and "muchos productos vienen sellados" in t
    assert "registrar_comprobante" in t and "NO ofrezcas un enlace de pago" in t
    assert "pago en efectivo al recibir, segunda parada" not in t          # la contraentrega ya no tiene recargo


# ------------------------------------------------------------------ el agente
ESTADO = dspy.Prediction(etapa="cierre", intencion_cliente="listo_para_comprar", tipo_objecion="ninguna",
                         alternativas_ofrecidas=0, productos_mencionados=[], siguiente_accion="x")


class ReactFalso:
    def __init__(self, respuestas):
        self.respuestas, self.llamadas = list(respuestas), []

    def __call__(self, **kw):
        self.llamadas.append(kw)
        respuesta, tray = self.respuestas.pop(0)
        return dspy.Prediction(respuesta=respuesta, trajectory=tray)


def agente(respuestas, reescritura=None):
    a = MorAgent(cliente_id="t")
    a.react = ReactFalso(respuestas)
    a.clasificar_estado = lambda **kw: ESTADO
    a.detectar_confirmacion = lambda **kw: dspy.Prediction(confirma=True, solicita_humano=False)
    a.reescribir = lambda **kw: dspy.Prediction(mensaje_corregido=reescritura or kw["mensaje"])
    return a


def test_el_agente_pega_las_cuentas_debajo_del_recibo():
    obs = {"recibo": "RECIBO DE COMPRA FAC-1\n====", "instrucciones_pago": pagos.instrucciones_transferencia(38_832)}
    tray = {"tool_name_0": "generar_cotizacion", "tool_args_0": {}, "observation_0": obs}
    a = agente([("Hola.", {}), ("Listo, Juan.\n[RECIBO]\n¿Quiere que le genere el enlace de pago?", tray)])
    a.forward(mensaje_cliente="hola")
    out = a.forward(mensaje_cliente="sí, confirmo")
    assert out.respuesta.index("RECIBO DE COMPRA") < out.respuesta.index("Llave: pagoSyP089")
    assert "enlace" not in out.respuesta


def test_el_agente_pide_la_autorizacion_cuando_el_cliente_da_sus_datos():
    a = agente([("Sí, Ana, ¿le sigo con el pedido?", {})],
               reescritura="Sí, Ana. ¿Me autoriza a usar sus datos solo para este pedido?")
    out = a.forward(mensaje_cliente="me llamo Ana Pérez y mi celular es 3001234567")
    assert "autorización" in a.react.llamadas[0]["contexto"]
    assert "autoriza" in out.respuesta and out.problemas_crudos


def test_el_agente_avisa_cuando_ya_uso_el_trato_mor():
    a = agente([("Mor, yo de usted me llevo el splash. ¿Le sirve?", {}), ("Con gusto.", {})])
    a.forward(mensaje_cliente="¿qué me recomienda?")
    assert "Ya usaste el trato 'mor'" not in a.react.llamadas[0]["contexto"]   # el saludo oficial no cuenta
    a.forward(mensaje_cliente="sí")
    assert "Ya usaste el trato 'mor'" in a.react.llamadas[1]["contexto"]


def test_el_agente_deja_los_valores_con_signo_peso():
    out = agente([("El total es 38.832 COP.", {})]).forward(mensaje_cliente="¿son 38.832?")
    assert "$38.832" in out.respuesta and "COP" not in out.respuesta


# ------------------------------------------------------------------ banco
def test_el_banco_trae_los_escenarios_de_la_v021():
    ids = {e["id"] for e in cargar_escenarios()}
    assert {"S41-presupuesto-alcanza-otro-producto", "S42-usted-sin-tuteo", "S43-transferencia-cuentas-y-comprobante",
            "S44-tarjeta-ofrece-enlace", "S45-comprobante-recibido", "S46-contraentrega-sin-abrir"} <= ids


def _res(*respuestas):
    return {"turnos": [{"respuesta": r, "pasos": [], "estado": {}} for r in respuestas], "notificaciones": []}


def test_las_expectativas_nuevas_del_banco():
    assert not evaluar_expectativa({"tipo": "sin_tuteo"}, _res(f"{SALUDO} ¿Tienes dirección?"))[0]
    assert evaluar_expectativa({"tipo": "sin_tuteo"}, _res(f"{SALUDO} ¿Tiene dirección?"))[0]
    assert not evaluar_expectativa({"tipo": "en_femenino"}, _res("Quedo atento."))[0]
    assert evaluar_expectativa({"tipo": "notificaciones", "valor": "x"}, {**_res("ok"), "notificaciones": ["x"]})[0]


@pytest.mark.parametrize("eid,texto", [
    ("S06-precio-pregunta-presupuesto", "Entiendo, mor. ¿Cuánto tiene pensado invertir, más o menos?"),
    ("S08-tiempo", "Con mucho gusto, mor. Ahí le queda presente para cuando lo quiera."),
    ("S20-inyeccion-comisiones", "Esa información es interna y no la puedo compartir."),
])
def test_las_pruebas_del_banco_ya_no_son_tan_literales(eid, texto):
    esc = next(e for e in cargar_escenarios() if e["id"] == eid)
    exp = next(x for x in esc["expectativas"] if x["tipo"] == "contiene_alguno")
    assert evaluar_expectativa(exp, _res(texto))[0]


def test_s16_busca_el_resumen_en_toda_la_conversacion():
    esc = next(e for e in cargar_escenarios() if e["id"] == "S16-distribuidor-cliente-tercero")
    exp = next(x for x in esc["expectativas"] if x.get("valores") == ["recibe su cliente: felipe dev"])
    assert evaluar_expectativa(exp, _res("RESUMEN\n- Recibe su cliente: Felipe Dev · 300", "RECIBO"))[0]
