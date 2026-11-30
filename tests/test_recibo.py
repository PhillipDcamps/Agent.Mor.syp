"""v0.3.3: recibo de compra (formato fijo), titular y contacto, método de pago, nota y sin remitir valores al asesor."""
from datetime import datetime

import dspy
import pytest

from mor.data import DISTANCIAS_KM, Almacen
from mor.recibo import (
    armar_recibo, integrar_recibo, limpiar_nota, normalizar_metodo, validar_telefono, validar_titular,
)
from mor.tools import crear_herramientas
from mor.verificacion import _montos_envio, contradicciones_envio

from .test_historial import agente, traza

ESPERADO = """\
RECIBO DE COMPRA FAC-A1B2C30B
==========================================

Cliente: Juan Pérez
Contacto: 300 123 4567
Fecha: 21/11/2026 16:24
Vigencia: 24 horas

Aceite de masaje Brisa de 3 litros en $27.990
domicilio $10.500
total de $38.490
con entrega en: Calle 50 #77B - 11, Laureles, Medellín
Nota: dejar en portería

El método de pago: Efectivo (se paga al recibir)
=========================================="""

LINEA = {"cantidad": 1, "nombre": "Aceite de masaje Brisa", "unidad": "3 litros", "subtotal_cop": 27_990}


def recibo_base(**cambios):
    datos = dict(numero="FAC-A1B2C30B", titular="Juan Pérez", telefono="300 123 4567", fecha=datetime(2026, 11, 21, 16, 24),
                 lineas=[LINEA], domicilio_cop=10_500, recargos=[], total_cop=38_490,
                 direccion="Calle 50 #77B - 11, Laureles, Medellín", nota="dejar en portería", metodo="efectivo")
    datos.update(cambios)
    return armar_recibo(**datos)


# ------------------------------------------------------------------ formato
def test_el_recibo_tiene_el_formato_pedido_por_el_product_owner():
    assert recibo_base() == ESPERADO


def test_la_presentacion_se_une_al_nombre_sin_repetirse():
    assert "Aceite de masaje Brisa de 3 litros en $27.990" in recibo_base()
    r = recibo_base(lineas=[{"cantidad": 1, "nombre": "Arroz blanco", "unidad": "paquete x 24", "subtotal_cop": 50_000},
                            {"cantidad": 1, "nombre": "Aceite de 3 litros", "unidad": "3 litros", "subtotal_cop": 30_000}])
    assert "Arroz blanco (paquete x 24) en $50.000" in r and "Aceite de 3 litros en $30.000" in r


def test_sin_nota_no_aparece_la_linea_de_nota():
    assert "Nota" not in recibo_base(nota="")


def test_varias_unidades_y_recargos_se_muestran():
    r = recibo_base(lineas=[{"cantidad": 2, "nombre": "Gel de ducha", "subtotal_cop": 80_000}],
                    recargos=[{"nombre": "Recargo por lluvia", "valor_cop": 1_500}], metodo="tarjeta")
    assert "2 x Gel de ducha en $80.000" in r and "Recargo por lluvia $1.500" in r and "El método de pago: Tarjeta" in r


@pytest.mark.parametrize("metodo,esperado", [("efectivo", "efectivo"), ("Efectivo al recibir", "efectivo"),
                                             ("transferencia bancaria", "transferencia"), ("TARJETA de crédito", "tarjeta")])
def test_los_tres_metodos_de_pago(metodo, esperado):
    assert normalizar_metodo(metodo) == esperado


@pytest.mark.parametrize("malo", ["PSE", "nequi", "contraentrega", "", None])
def test_otros_metodos_se_rechazan(malo):
    with pytest.raises(ValueError, match="efectivo, transferencia o tarjeta"):
        normalizar_metodo(malo)


# ------------------------------------------------------------------ datos del titular
def test_el_titular_debe_tener_nombre_y_apellido():
    assert validar_titular("  juan   perez ") == "Juan Perez"
    assert validar_titular("María de los Ángeles Gómez") == "María de los Ángeles Gómez"
    for malo in ("Juan", "", None, "J P", "12345 678", "Juan <script>"):
        with pytest.raises(ValueError, match="nombre completo"):
            validar_titular(malo)


@pytest.mark.parametrize("entrada,esperado", [("3001234567", "300 123 4567"), ("+57 300-123-4567", "300 123 4567"),
                                              ("(604) 444 5566", "604 444 5566")])
def test_telefonos_validos(entrada, esperado):
    assert validar_telefono(entrada) == esperado


@pytest.mark.parametrize("malo", ["123", "", None, "1234567890", "300123456"])
def test_telefonos_invalidos(malo):
    with pytest.raises(ValueError, match="teléfono"):
        validar_telefono(malo)


def test_la_nota_es_opcional_y_se_limpia():
    assert limpiar_nota("  dejar en   portería \n") == "dejar en portería"
    assert limpiar_nota("No") == limpiar_nota("ninguna") == limpiar_nota(None) == ""
    assert len(limpiar_nota("x" * 500)) == 200


# ------------------------------------------------------------------ herramienta
DATOS = dict(direccion_entrega="Sector Demo", titular="Ana Pérez", telefono_contacto="3001234567",
             metodo_pago="transferencia")


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"sector demo": 6})
    almacen = Almacen()
    h = {f.__name__: f for f in crear_herramientas(almacen, "c1")}
    s = almacen.sesion("c1")
    s.confirmacion_vigente = True
    return almacen, h, s


ITEMS = [{"producto_id": "PRB-001", "cantidad": 1}]


def test_el_recibo_sale_de_la_herramienta_con_todos_los_datos(ctx):
    almacen, h, s = ctx
    s.consentimiento = True
    cot = h["generar_cotizacion"](ITEMS, nota="llamar al llegar", **DATOS)
    r = cot["recibo"]
    assert r.startswith("RECIBO DE COMPRA FAC-") and cot["numero_recibo"] in r
    assert "Cliente: Ana Pérez" in r and "Contacto: 300 123 4567" in r and "Vigencia: 24 horas" in r
    assert "con entrega en: Sector Demo" in r and "Nota: llamar al llegar" in r
    assert "El método de pago: Transferencia" in r
    assert f"total de ${cot['total_cop']:,}".replace(",", ".") in r
    assert "comision" not in r.lower()
    assert almacen.cotizaciones[cot["cotizacion_id"]].titular == "Ana Pérez"


def test_la_vigencia_es_de_24_horas(ctx):
    _, h, s = ctx
    s.consentimiento = True
    cot = h["generar_cotizacion"](ITEMS, **DATOS)
    dif = datetime.fromisoformat(cot["vigencia"]) - datetime.fromisoformat(cot["fecha_compra"])
    assert dif.total_seconds() == 24 * 3600


@pytest.mark.parametrize("quitar,texto", [("direccion_entrega", "dirección de entrega"), ("titular", "titular"),
                                          ("telefono_contacto", "teléfono"), ("metodo_pago", "método de pago")])
def test_sin_un_dato_obligatorio_no_hay_recibo(ctx, quitar, texto):
    almacen, h, s = ctx
    s.consentimiento = True
    datos = {k: v for k, v in DATOS.items() if k != quitar}
    with pytest.raises(ValueError, match=texto):
        h["generar_cotizacion"](ITEMS, **datos)
    assert almacen.cotizaciones == {}


def test_sin_autorizacion_de_datos_no_hay_recibo(ctx):
    almacen, h, _ = ctx
    with pytest.raises(ValueError, match="autorización"):
        h["generar_cotizacion"](ITEMS, **DATOS)
    assert almacen.cotizaciones == {}


def test_titular_con_un_solo_nombre_se_rechaza(ctx):
    _, h, s = ctx
    s.consentimiento = True
    with pytest.raises(ValueError, match="nombre completo"):
        h["generar_cotizacion"](ITEMS, **{**DATOS, "titular": "Ana"})


def test_efectivo_suma_el_recargo_de_recaudo_cuando_supera_el_umbral(ctx):
    _, h, s = ctx
    s.consentimiento = True
    grande = [{"producto_id": "PRB-003", "cantidad": 1}]            # $250.000: supera el umbral de $150.000
    efectivo = h["generar_cotizacion"](grande, **{**DATOS, "metodo_pago": "efectivo"})
    tarjeta = h["generar_cotizacion"](grande, **{**DATOS, "metodo_pago": "tarjeta"})
    assert efectivo["recargos_cop"] > 0 == tarjeta["recargos_cop"]
    assert efectivo["total_cop"] == tarjeta["total_cop"] + efectivo["recargos_cop"]
    assert "Recaudo en efectivo" in efectivo["recibo"]
    # calcular_total da lo mismo cuando se le pasa el método de pago
    assert h["calcular_total"](grande, "Sector Demo", metodo_pago="efectivo")["total_cliente_cop"] == efectivo["total_cop"]
    assert h["calcular_total"](grande, "Sector Demo")["total_cliente_cop"] == tarjeta["total_cop"]


def test_con_efectivo_no_hay_enlace_de_pago_y_con_tarjeta_si(ctx):
    almacen, h, s = ctx
    s.consentimiento = True
    efectivo = h["generar_cotizacion"](ITEMS, **{**DATOS, "metodo_pago": "efectivo"})
    with pytest.raises(ValueError, match="efectivo"):
        h["generar_enlace_pago"](efectivo["cotizacion_id"])
    tarjeta = h["generar_cotizacion"](ITEMS, **{**DATOS, "metodo_pago": "tarjeta"})
    assert h["generar_enlace_pago"](tarjeta["cotizacion_id"])["medio_pago"] == "tarjeta"
    assert almacen.enlaces_pago.keys() == {tarjeta["cotizacion_id"]}


# ------------------------------------------------------------------ integrar el recibo en la respuesta
def test_la_marca_se_reemplaza_por_el_recibo_oficial():
    r = integrar_recibo("¡Listo! Aquí está:\n[RECIBO]\n¿Te genero el enlace de pago?", ESPERADO)
    assert ESPERADO in r and "[RECIBO]" not in r and r.endswith("¿Te genero el enlace de pago?")


def test_si_el_modelo_copia_el_recibo_exacto_no_se_duplica():
    assert integrar_recibo(f"Listo:\n{ESPERADO}\nGracias", ESPERADO).count("RECIBO DE COMPRA") == 1


def test_si_el_modelo_escribe_su_propio_recibo_se_cambia_por_el_oficial():
    suyo = ("Listo:\nRECIBO DE COMPRA FAC-ZZZ\n=====\nCliente: Juan\ntotal de $1\n=====\n¿Te genero el enlace?")
    r = integrar_recibo(suyo, ESPERADO)
    assert ESPERADO in r and "FAC-ZZZ" not in r and r.endswith("¿Te genero el enlace?")


def test_si_el_modelo_no_pone_nada_el_recibo_va_al_final():
    assert integrar_recibo("Todo listo.", ESPERADO) == "Todo listo.\n\n" + ESPERADO


def test_si_la_respuesta_fue_reemplazada_por_el_mensaje_seguro_el_cliente_igual_recibe_su_recibo():
    r = integrar_recibo("Prefiero no darte un dato...", ESPERADO, mensaje_seguro=True)
    assert ESPERADO in r and "Prefiero" not in r


# ------------------------------------------------------------------ en el agente
def test_el_agente_entrega_el_recibo_oficial_aunque_el_modelo_lo_reescriba():
    oficial = ESPERADO
    tray = traza("generar_cotizacion", {"recibo": oficial, "total_cop": 38_490})
    a = agente([("¡Listo! Tu recibo quedó así:\nRECIBO DE COMPRA FAC-X\n=====\ntotal 38.490\n=====", tray)])
    out = a.forward(mensaje_cliente="sí")
    assert oficial in out.respuesta and "FAC-X" not in out.respuesta
    assert a.turnos[-1][1] == out.respuesta          # el historial guarda lo que vio el cliente


def test_el_agente_con_la_marca():
    tray = traza("generar_cotizacion", {"recibo": ESPERADO, "total_cop": 38_490})
    a = agente([("Listo, aquí tienes tu recibo:\n[RECIBO]\nPuedes pagar al recibir.", tray)])
    out = a.forward(mensaje_cliente="sí")
    assert ESPERADO in out.respuesta and out.respuesta.endswith("Puedes pagar al recibir.")
    assert out.problemas_finales == []


def test_afirmar_el_recibo_sin_generarlo_es_una_accion_no_respaldada():
    from mor.verificacion import acciones_no_respaldadas
    assert acciones_no_respaldadas("¡Listo! Tu recibo quedó así.", set())
    assert acciones_no_respaldadas("Ya generé el recibo FAC-A1B2C30B.", set())
    assert not acciones_no_respaldadas("Ya generé el recibo.", {"generar_cotizacion"})
    assert not acciones_no_respaldadas("¿Confirmas tu pedido para generar el recibo?", set())


# ------------------------------------------------------------------ la verificación de envío ya no confunde el precio del producto
@pytest.mark.parametrize("texto,esperado", [
    ("el Aceite en $27.990 y el domicilio en $10.500 (esa es la tarifa) para un total de $38.490", {10_500}),
    ("Aceite en $27.990\ndomicilio $10.500\ntotal de $38.490", {10_500}),
    ("$94.000 más $9.400 de domicilio", {9_400}),
    ("$10.500 de domicilio y $38.490 de total", {10_500}),
    ("domicilio sin costo", set()),
])
def test_el_costo_de_envio_es_el_que_acompana_a_la_palabra(texto, esperado):
    assert _montos_envio(texto) == esperado


def test_repetir_el_mismo_domicilio_en_el_recibo_no_es_una_contradiccion():
    # Bug visto en la demo del 2026-11-21: Mor "corregía" un domicilio que no había cambiado.
    previas = ["Queda así: el aceite en $27.990 y el domicilio en $10.500 (esa es la tarifa), para un total de $38.490.",
               "¿Estás de acuerdo?", ESPERADO]
    assert contradicciones_envio(previas) == []


# ------------------------------------------------------------------ nunca se remite al asesor para confirmar un valor
def test_los_mensajes_a_mor_no_mandan_a_confirmar_valores_con_un_asesor():
    from mor import cobros, ubicacion
    from mor.prompts import INSTRUCCIONES_MOR
    for msg in (cobros.MSG_SIN_DISTANCIA, cobros.MSG_SIN_COBERTURA, ubicacion.MSG_MUY_GENERAL, ubicacion.MSG_FUERA_VALLE):
        assert "asesor" not in msg.lower()
    assert "un asesor la confirma" not in INSTRUCCIONES_MOR and "un asesor confirma" not in INSTRUCCIONES_MOR
    assert "Nunca le digas al cliente que un asesor" in INSTRUCCIONES_MOR


def test_el_prompt_describe_el_flujo_de_compra_completo():
    from mor.prompts import INSTRUCCIONES_MOR as p
    for clave in ("COMPRA Y RECIBO", "nombre completo", "teléfono de contacto", "efectivo, transferencia o tarjeta",
                  "nota", "portería", "[RECIBO]", "una sola vez"):
        assert clave in p


def test_el_agente_real_expone_a_dspy_los_datos_nuevos_del_recibo():
    from mor.agent import MorAgent
    a = MorAgent(cliente_id="firma-recibo")
    assert {"direccion_entrega", "titular", "telefono_contacto", "metodo_pago", "nota"} <= set(a.react.tools["generar_cotizacion"].args)
    assert "metodo_pago" in a.react.tools["calcular_total"].args


def test_un_recargo_por_efectivo_no_se_toma_como_cambio_del_domicilio():
    # Bug visto en el banco (S37): al elegir efectivo, Mor mencionó el recargo de $2.000 junto a "domicilio" y la
    # verificación lo tomó por un costo de envío distinto; la corrección falló y el cliente terminó escalado a un asesor.
    previas = ["Queda así: 3 aceites por $180.000 y el domicilio tiene una tarifa de $10.500, de la cual pagas $6.000. "
               "El total es $186.000."]
    for actual in ("Con efectivo el domicilio sigue en $6.000, más un recargo de $2.000 por recaudo en efectivo. Total: $188.000.",
                   "El recargo por recaudo en efectivo del domicilio es de $2.000, y el total queda en $188.000."):
        assert contradicciones_envio(previas + [actual]) == []


def test_el_mensaje_seguro_no_ofrece_un_asesor_ni_puede_leerse_como_una_escalacion():
    from mor.prompts import FALLBACK_SEGURO
    assert "asesor" not in FALLBACK_SEGURO.lower() and "conecte" not in FALLBACK_SEGURO.lower()


def test_dar_la_tarifa_y_lo_que_paga_el_cliente_permite_citar_cualquiera_de_las_dos_despues():
    # S37: "tarifa de $10.500, de la cual pagas $6.000" y luego "domicilio $6.000" no es una contradicción.
    previas = ["3 aceites Sensia por $180.000, y el domicilio tiene una tarifa de $10.500, de la cual pagas $6.000. "
               "El total es $186.000."]
    assert contradicciones_envio(previas + ["El domicilio queda en $6.000 y el total en $186.000."]) == []
    assert contradicciones_envio(previas + ["El domicilio queda en $10.500."]) == []
    assert contradicciones_envio(previas + ["El domicilio queda en $8.900."]) != []     # un cambio real sí se detecta


def test_una_direccion_completa_ubicada_solo_hasta_el_barrio_no_se_vuelve_a_pedir_ni_manda_al_asesor():
    # S37: con "Calle 50 #77B - 11, Laureles" el mapa ubica el barrio; Mor pedía un punto de referencia y ofrecía un asesor.
    from mor.prompts import INSTRUCCIONES_MOR
    from mor.tools import crear_herramientas
    almacen = Almacen()
    assert "No ofrezcas un asesor por iniciativa propia" in INSTRUCCIONES_MOR
    import mor.cobros as C
    import inspect
    fuente = inspect.getsource(C) + inspect.getsource(crear_herramientas)
    assert "no se la vuelvas a pedir" in fuente


# ------------------------------------------------------------------ v0.3.6: dirección literal y nombre completo a tiempo
from mor.recibo import direccion_literal  # noqa: E402


def test_la_direccion_del_recibo_es_la_que_escribio_el_cliente():
    cliente = ["quiero aceite", "Calle 50 #77B - 11, Laureles, Medellín"]
    assert direccion_literal("Calle 50 #77B-11, Laureles, Medellín", cliente) == "Calle 50 #77B - 11, Laureles, Medellín"
    assert direccion_literal("calle 50 # 77b - 11 laureles medellin", cliente) == "Calle 50 #77B - 11, Laureles, Medellín"


def test_si_el_cliente_escribio_mas_se_respeta_lo_que_escribio():
    cliente = ["Vivo en la Carrera 70 # 44-10, torre 2 apto 304, Laureles. Gracias"]
    assert direccion_literal("Carrera 70 # 44-10, torre 2 apto 304, Laureles", cliente) == \
        "Carrera 70 # 44-10, torre 2 apto 304, Laureles"


def test_una_direccion_armada_con_varios_mensajes_se_acepta_si_los_numeros_son_del_cliente():
    cliente = ["Carrera 70 # 44-10, Laureles", "es la torre 2 apto 304"]
    assert direccion_literal("Carrera 70 # 44-10, Laureles, torre 2 apto 304", cliente).endswith("torre 2 apto 304")


def test_un_numero_inventado_en_la_direccion_se_rechaza():
    with pytest.raises(ValueError, match="no dio"):
        direccion_literal("Carrera 70 # 44-10, torre 9 apto 999, Laureles", ["Carrera 70 # 44-10, Laureles"])


def test_sin_mensajes_del_cliente_no_se_toca_la_direccion():
    assert direccion_literal("  Calle  1  ", []) == "Calle 1"


def test_el_recibo_de_la_herramienta_usa_la_direccion_literal_del_cliente(ctx):
    _, h, s = ctx
    s.consentimiento = True
    s.mensajes_cliente.append("Sector Demo, torre 2")
    cot = h["generar_cotizacion"](ITEMS, "Sector Demo", **{**DATOS, "direccion_entrega": "sector demo torre 2"})
    assert "con entrega en: Sector Demo, torre 2" in cot["recibo"]
    assert cot["direccion_entrega"] == "Sector Demo, torre 2"


def test_el_recibo_rechaza_una_direccion_con_numeros_inventados(ctx):
    almacen, h, s = ctx
    s.consentimiento = True
    s.mensajes_cliente.append("Sector Demo")
    with pytest.raises(ValueError, match="no dio"):
        h["generar_cotizacion"](ITEMS, **{**DATOS, "direccion_entrega": "Sector Demo apto 501"})
    assert almacen.cotizaciones == {}


def test_el_agente_guarda_lo_que_escribe_el_cliente():
    a = agente([("Hola", [])])
    a.forward(mensaje_cliente="Calle 50 #77B - 11, Laureles")
    assert a.almacen.sesion("t").mensajes_cliente[-1] == "Calle 50 #77B - 11, Laureles"


def test_el_prompt_pide_el_apellido_a_tiempo_y_la_direccion_tal_cual():
    from mor.prompts import INSTRUCCIONES_MOR as p
    assert "pide el apellido en ese momento" in p and "exactamente como la escribió el cliente" in p
