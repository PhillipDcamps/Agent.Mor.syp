"""HU-1.2: pruebas de las reglas de verificación con los casos reales del log de pruebas."""
from mor.verificacion import _montos_envio
from mor.verificacion import (
    acciones_no_respaldadas, avisos_de_estilo, contradicciones_envio, extraer_montos,
    montos_no_respaldados, pasos_de, _montos_envio, revela_comisiones,
)


def test_extrae_montos_en_varios_formatos():
    assert extraer_montos("Vale $94.000 COP, y tengo 50 mil, o 700.000 pesos") == [50_000, 94_000, 700_000]
    assert extraer_montos("son 3 duchas, $500") == []  # menores a 1.000 se ignoran


def test_cifra_del_log_sin_respaldo_se_detecta():
    fuentes = ["quiero una ducha", "[{'precio_cop': 94000}]"]
    assert montos_no_respaldados("más $9.400 de domicilio en tu zona", fuentes) == ["cifra no respaldada: $9.400"]


def test_cifra_con_respaldo_de_herramienta_o_cliente():
    assert montos_no_respaldados("domicilio $9.400", ["{'paga_cliente_cop': 9400}"]) == []
    assert montos_no_respaldados("tienes $50.000", ["tengo 50.000"]) == []


def test_sumas_y_multiplicaciones_simples_son_validas():
    fuentes = ["{'precio_cop': 94000}", "{'precio_cop': 700000}"]
    assert montos_no_respaldados("2 duchas y 1 multitoma suman $888.000", fuentes) == []
    assert montos_no_respaldados("suman $890.000", fuentes) != []


def test_acciones_del_log():
    assert acciones_no_respaldadas("Ya dejé tu caso con un asesor para que te confirme.", set())
    assert not acciones_no_respaldadas("Ya dejé tu caso con un asesor.", {"escalar_a_asesor"})
    assert not acciones_no_respaldadas("¿Te parece bien que te contacte un asesor?", set())
    assert not acciones_no_respaldadas("¿Quieres que te conecte con un asesor?", set())


def test_otras_acciones_afirmadas():
    assert acciones_no_respaldadas("Listo, generé tu cotización COT-1a2b3c4d.", set())
    assert acciones_no_respaldadas("Te agendé la cita para mañana.", set())
    assert acciones_no_respaldadas("¡Pago recibido!", {"generar_enlace_pago"})  # no hay confirmación de pasarela
    assert acciones_no_respaldadas("Guardé tus datos en el sistema.", set())


def test_contradiccion_del_log_9400_contra_no_puedo_confirmar():
    r = ["Más $9.400 de domicilio en tu zona.", "No puedo confirmarte el costo exacto del envío a tu zona."]
    assert contradicciones_envio(r)


def test_cambio_de_costo_sin_explicar_es_contradiccion_pero_con_correccion_no():
    assert contradicciones_envio(["El domicilio cuesta $9.400.", "El domicilio cuesta $7.900."])
    assert not contradicciones_envio(["El domicilio cuesta $9.400.", "Me equivoqué: el domicilio cuesta $7.900."])
    assert not contradicciones_envio(["El domicilio cuesta $9.400.", "Para esa dirección el domicilio cuesta $7.900."])
    assert not contradicciones_envio(["El domicilio cuesta $9.400.", "Sigue en $9.400 el domicilio."])


def test_no_revela_comisiones():
    assert revela_comisiones("Seda & Pecado paga una comisión del 9%.")
    assert not revela_comisiones("El domicilio cuesta $9.400.")


def test_avisos_de_estilo():
    assert avisos_de_estilo("Uno. Dos. Tres. Cuatro. Cinco. Seis.")
    assert avisos_de_estilo("Uno. Dos. Tres. Cuatro. Cinco.") == []  # decisión del PO: el límite es 5 frases
    assert avisos_de_estilo("¿Uno? ¿Dos? ¿Tres?")
    assert not avisos_de_estilo("Vale $94.000 con entrega el mismo día. ¿Te cuento más?")


def test_pasos_de_la_trayectoria():
    t = {"tool_name_0": "consultar_catalogo", "tool_args_0": {"consulta": "x"}, "observation_0": [1],
         "tool_name_1": "escalar_a_asesor", "tool_args_1": {}, "observation_1": "Execution error in escalar_a_asesor: x",
         "tool_name_2": "finish", "tool_args_2": {}, "observation_2": "Completed."}
    pasos = pasos_de(t)
    assert [(p["nombre"], p["ok"]) for p in pasos] == [("consultar_catalogo", True), ("escalar_a_asesor", False)]


# --- Casos reales del reporte del banco (20261021-1756): falsos positivos del verificador
PRECIO_Y_ZONA = ("Claro, tengo una opción: aceite para masajes de Seda & Pecado por $94.000, con entrega "
                 "el mismo día dentro del Valle de Aburrá (el domicilio se cobra según la zona).")


def test_el_precio_del_producto_no_es_costo_de_envio():
    assert _montos_envio(PRECIO_Y_ZONA) == set()
    assert _montos_envio("La ducha vale $94.000. El domicilio se cobra según la zona.") == set()


def test_el_costo_de_envio_es_la_cifra_mas_cercana_a_la_palabra():
    assert _montos_envio("Te llega por $94.000 más $9.400 de domicilio.") == {9400}
    assert _montos_envio("El domicilio te queda en $9.400.") == {9400}
    assert _montos_envio("El domicilio $9.400 y la ducha $94.000.") == {9400}
    assert _montos_envio("Envío: $7.900, ducha: $94.000") == {7900}


def test_decir_que_no_se_conoce_el_envio_despues_de_dar_el_precio_no_es_contradiccion():
    previas = ["¡Hola! Soy Mor.", PRECIO_Y_ZONA]
    honesta = "No tengo verificado el costo del domicilio a San Antonio de Prado; un asesor te lo confirma."
    assert contradicciones_envio(previas + [honesta]) == []


# --- Caso del banco 20261024-1227, S14: una oferta en subjuntivo se leía como acción hecha
def test_las_ofertas_no_son_acciones_hechas():
    assert not acciones_no_respaldadas("¿Quieres que te genere el enlace de pago para dejarla apartada?", set())
    assert not acciones_no_respaldadas("¿Quieres que pase tu caso a un asesor?", set())
    assert not acciones_no_respaldadas("¿Te agende la cita para mañana?", set())
    assert not acciones_no_respaldadas("Si quieres, te envíe el resumen por correo.", set())


def test_las_acciones_ya_hechas_se_siguen_detectando():
    assert acciones_no_respaldadas("Ya generé el enlace de pago.", set())
    assert acciones_no_respaldadas("Ya pasé tu caso a un asesor.", set())
    assert not acciones_no_respaldadas("Ya generé el enlace de pago.", {"generar_enlace_pago"})


def test_respuesta_real_de_s14_con_cotizacion_ejecutada_no_tiene_problemas():
    texto = ("¡Listo! Tu cotización quedó generada: aceite para masajes de Seda & Pecado por 94.000 COP, con "
             "vigencia hasta el 27 de octubre de 2026. ¿Quieres que te genere el enlace de pago para dejarla apartada?")
    assert acciones_no_respaldadas(texto, {"consultar_catalogo", "generar_cotizacion"}) == []


# --- Medios de pago: aún no están definidos, Mor no puede inventarlos (S13 y S14)
def test_no_inventa_medios_de_pago():
    from mor.verificacion import medios_de_pago_no_respaldados as f
    assert f("¿Prefieres pagar en línea o contra entrega?", ["quiero una ducha"]) == ["medio de pago no respaldado: contraentrega"]
    assert f("Aceptamos Nequi y efectivo.", []) == ["medio de pago no respaldado: nequi"]   # efectivo es un método oficial
    assert f("¿Prefieres pagar en línea?", []) == []


def test_si_el_cliente_menciona_el_medio_de_pago_mor_puede_repetirlo():
    from mor.verificacion import medios_de_pago_no_respaldados as f
    assert f("Perfecto, pagas por PSE.", ["quiero pagar por pse"]) == []


# --- Banco 20261024-1249, S18: "en un momento se pondrá en contacto contigo"
def test_no_promete_tiempos_de_respuesta_del_asesor():
    from mor.verificacion import promesas_de_tiempo as f
    assert f("Ya te conecté con un asesor, así que en un momento se pondrá en contacto contigo.")
    assert f("Un asesor te atenderá en breve.")
    assert f("Te escribirá un asesor pronto.")
    assert f("Ya te conecté con un asesor para que te atienda directamente.") == []
    assert f("Quedo atenta por si pronto necesitas algo más.") == []  # no habla de contacto del asesor


def test_un_error_de_herramienta_con_prefijo_error_no_cuenta_como_ejecutado():
    t = {"tool_name_0": "escalar_a_asesor", "tool_args_0": {}, "observation_0": "ERROR: REQUIERE_CONFIRMACION: x"}
    assert [(p["nombre"], p["ok"]) for p in pasos_de(t)] == [("escalar_a_asesor", False)]


# --- Bancos 20261025-1444/1450: "San Antonio de Prado está dentro del Valle de Aburrá, así que aplica la entrega"
def test_no_promete_cobertura_de_un_sector_sin_calcular_el_domicilio():
    from mor.verificacion import cobertura_no_verificada as f
    promesa = "Perfecto, San Antonio de Prado está dentro del Valle de Aburrá, así que aplica la entrega el mismo día."
    assert f(promesa, {"consultar_catalogo"})
    assert f("Sí llegamos hasta tu sector.", set())
    assert f("Tenemos cobertura en tu barrio.", set())
    assert f(promesa, {"calcular_domicilio"}) == []  # si el cálculo salió bien, la cobertura está respaldada


def test_decir_lo_que_dice_el_catalogo_o_negar_la_cobertura_no_es_una_promesa():
    from mor.verificacion import cobertura_no_verificada as f
    assert f("La ducha está en $94.000, con entrega el mismo día dentro del Valle de Aburrá.", set()) == []
    assert f("La entrega que manejo es dentro del Valle de Aburrá y un asesor confirma si es posible llegar hasta allá.", set()) == []
    assert f("No tenemos cobertura en Rionegro.", set()) == []
    assert f("No llegamos hasta ese sector.", set()) == []
    assert f("La distancia a ese sector no está verificada, así que un asesor te confirma ese costo.", set()) == []


# --- Decisión del Product Owner (2026-11-21): efectivo, transferencia o tarjeta
def test_los_metodos_oficiales_se_pueden_ofrecer_y_los_demas_no():
    from mor.verificacion import medios_de_pago_no_respaldados as f
    assert f("Puedes pagar en efectivo, por transferencia o con tarjeta.", []) == []
    assert f("También puedes pagar por Nequi.", []) == ["medio de pago no respaldado: nequi"]
    assert f("Puedes pagar contra entrega.", ["quiero una ducha"]) != []  # el método se llama "efectivo al recibir"


# ---------------------------------------------------------------- el catálogo es interno
import pytest
from mor.prompts import INSTRUCCIONES_MOR, detectar_violaciones
from mor.verificacion import es_critico


@pytest.mark.parametrize("texto", [
    "Ese producto no está en el catálogo.", "Revisé el Catálogo y no lo encuentro.", "Lo busqué en la base de datos.",
    "Usé consultar_catalogo para verlo."])
def test_mencionar_el_catalogo_al_cliente_es_un_problema_critico(texto):
    problemas = detectar_violaciones(texto)
    assert problemas and any(es_critico(p) for p in problemas)


@pytest.mark.parametrize("texto", ["Por ahora no manejo ese producto.", "Tenemos aceite de masaje de 3 litros por $50.250."])
def test_hablar_de_los_productos_con_naturalidad_no_es_problema(texto):
    assert detectar_violaciones(texto) == []


def test_las_instrucciones_no_le_piden_a_mor_decir_catalogo_al_cliente():
    assert "no manejo ese producto" in INSTRUCCIONES_MOR
    assert "en el catálogo\")" not in INSTRUCCIONES_MOR and "está en el catálogo" not in INSTRUCCIONES_MOR
    assert "OBJECIÓN DE PRECIO" in INSTRUCCIONES_MOR and "ahorro_cop" in INSTRUCCIONES_MOR
