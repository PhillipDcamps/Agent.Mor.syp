"""Pruebas de las herramientas (no llaman al modelo de lenguaje). Las pruebas con el modelo se definirán después."""
import pytest

from mor.data import Almacen, DISTANCIAS_KM
from mor.prompts import detectar_violaciones
from mor.tools import crear_herramientas
from tests.ayuda import cotizar


@pytest.fixture
def ctx():
    almacen = Almacen()
    herramientas = {f.__name__: f for f in crear_herramientas(almacen, "c1")}
    return almacen, herramientas, almacen.sesion("c1")


def test_catalogo_filtra_por_presupuesto_y_ignora_tildes(ctx):
    _, h, _ = ctx
    assert any(p.get("producto_id") == "PRB-001" for p in h["consultar_catalogo"]("aceite de masaje"))
    assert any(p.get("producto_id") == "PRB-001" for p in h["consultar_catalogo"]("ACEITE  de girasól"))
    vacio = h["consultar_catalogo"]("aceite de masaje", presupuesto_max=20_000)
    assert all("producto_id" not in p for p in vacio)
    assert vacio[0]["resultado"] == "sin_coincidencias"


def test_catalogo_sin_producto_dice_sin_coincidencias(ctx):
    _, h, _ = ctx
    assert h["consultar_catalogo"]("cables")[0]["resultado"] == "sin_coincidencias"


def test_lead_exige_consentimiento(ctx):
    _, h, _ = ctx
    args = dict(nombre="Ana", contacto="300", tipo_cliente="persona", necesidad="arriendo",
                productos_interes=["LIV-001"], etapa="descubrir")
    with pytest.raises(ValueError):
        h["gestionar_lead"](**args)
    h["registrar_consentimiento"](True)
    assert "guardado" in h["gestionar_lead"](**args)


DATOS = dict(titular="Ana Pérez", telefono_contacto="300 123 4567", metodo_pago="transferencia")


def test_el_recibo_exige_resumen_previo_y_confirmacion_en_otro_turno(ctx, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"sector demo": 6})
    almacen, h, sesion = ctx
    items = [{"producto_id": "PRB-001", "cantidad": 2}]
    with pytest.raises(ValueError, match="No hay un resumen"):
        h["generar_cotizacion"]()
    sesion.consentimiento = True
    r = h["resumen_pedido"](items, direccion_entrega="Sector Demo", **DATOS)
    assert r["resumen"].startswith("RESUMEN DE SU PEDIDO") and "2 x Aceite de masaje Sensia" in r["resumen"]
    sesion.confirmacion_vigente = True
    with pytest.raises(ValueError, match="todavía no ha visto el resumen"):   # mismo turno: no ha podido confirmar
        h["generar_cotizacion"]()
    sesion.turno += 1
    sesion.confirmacion_vigente = False
    with pytest.raises(ValueError, match="REQUIERE_CONFIRMACION"):
        h["generar_cotizacion"]()
    sesion.confirmacion_vigente = True
    cot = h["generar_cotizacion"]()
    assert cot["subtotal_cop"] == 120_000 and cot["total_cop"] == 120_000 + cot["domicilio_cop"]
    assert sesion.resumen_pendiente == {}                         # un resumen se confirma una sola vez
    with pytest.raises(ValueError, match="Con transferencia no hay enlace"):   # v0.2.1: transferencia = cuentas
        h["generar_enlace_pago"](cot["cotizacion_id"])
    assert "pagoSyP089" in cot["instrucciones_pago"]


def test_si_falta_un_dato_no_hay_resumen_para_confirmar(ctx):
    _, h, sesion = ctx
    sesion.consentimiento = True
    with pytest.raises(ValueError, match="Faltan datos para el despacho: teléfono de contacto"):
        h["resumen_pedido"]([{"producto_id": "PRB-001"}], direccion_entrega="Sector Demo", titular="Ana Pérez",
                            metodo_pago="tarjeta")
    assert sesion.resumen_pendiente == {}


def test_un_producto_inexistente_se_rechaza(ctx):
    _, h, sesion = ctx
    sesion.consentimiento = True
    with pytest.raises(ValueError):
        cotizar(h, sesion, [{"producto_id": "NO-EXISTE"}], direccion_entrega="Sector Demo", **DATOS)


def test_domicilio_segun_el_tarifario(ctx, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"cerca": 2, "medio": 6, "muy lejos": 9.2})
    _, h, _ = ctx
    assert h["calcular_domicilio"]("seda_pecado", "cerca", 94_000)["paga_cliente_cop"] == 3_400
    assert h["calcular_domicilio"]("seda_pecado", "medio", 120_000)["paga_cliente_cop"] == 9_400
    with pytest.raises(ValueError):
        h["calcular_domicilio"]("seda_pecado", "sector desconocido")


def test_el_aporte_del_tienda_depende_del_valor_del_pedido(ctx, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"cerca": 2})
    _, h, _ = ctx
    # Hoja Linea2_Comision del simulador: bajo $35.000 no aporta; luego entra el 30 % del excedente hasta $4.500
    assert h["calcular_domicilio"]("seda_pecado", "cerca", 20_000)["paga_cliente_cop"] == 7_900
    assert h["calcular_domicilio"]("seda_pecado", "cerca", 45_000)["paga_cliente_cop"] == 4_900
    assert h["calcular_domicilio"]("seda_pecado", "cerca", 65_000)["paga_cliente_cop"] == 3_400


def test_domicilio_sin_valor_de_pedido_no_inventa_lo_que_paga_el_cliente(ctx, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"cerca": 2})
    _, h, _ = ctx
    r = h["calcular_domicilio"]("seda_pecado", "cerca")
    assert r["tarifa_total_cop"] == 7_900 and "paga_cliente_cop" not in r and "calcular_total" in r["nota"]


def test_zona_d_cobra_por_kilometro_adicional(ctx, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"a 8": 8, "a 8,2": 8.2, "a 10": 10})
    _, h, _ = ctx
    assert h["calcular_domicilio"]("seda_pecado", "a 8", 100_000)["tarifa_total_cop"] == 13_900      # el km 8 aún es zona C
    assert h["calcular_domicilio"]("seda_pecado", "a 8,2", 100_000)["tarifa_total_cop"] == 15_300    # fracción de km = km completo
    assert h["calcular_domicilio"]("seda_pecado", "a 10", 100_000)["tarifa_total_cop"] == 16_700


def test_domicilio_no_estima_si_no_hay_tabla(ctx):
    _, h, _ = ctx
    with pytest.raises(ValueError, match="No estimes"):
        h["calcular_domicilio"]("seda_pecado", "San Antonio de Prado")


def test_escalar_y_resultado(ctx):
    almacen, h, sesion = ctx
    sesion.solicita_humano = True
    h["escalar_a_asesor"]("queja", "resumen")
    assert len(almacen.escalamientos) == 1
    h["registrar_resultado"]("sin_ajuste", alternativas_ofrecidas=2)
    assert sesion.despedida


def test_revision_de_respuesta():
    assert "presión comercial" in detectar_violaciones("¡Última oportunidad, no te lo pierdas!")
    assert detectar_violaciones("Con gusto te cuento cómo funciona.") == []


def test_la_categoria_nunca_esconde_un_producto_que_existe(ctx):
    _, h, _ = ctx
    for categoria in (None, "aceite", "regalos", "hogar", "aseo del hogar"):
        ids = [p.get("producto_id") for p in h["consultar_catalogo"]("aceite de masaje", categoria=categoria)]
        assert "PRB-001" in ids, f"categoria={categoria!r} escondió el aceite"


def test_el_resultado_usa_el_contador_de_la_sesion_y_no_el_del_modelo(ctx):
    almacen, h, sesion = ctx
    sesion.alternativas_ofrecidas = 2
    h["registrar_resultado"]("seguimiento", alternativas_ofrecidas=7)
    assert almacen.resultados[-1].alternativas_ofrecidas == 2


# --- Escalamiento con consentimiento (caso del banco 20261021-1756: escaló en los turnos 3, 5 y 6)
def test_no_escala_sin_que_el_cliente_acepte(ctx):
    almacen, h, _ = ctx
    with pytest.raises(ValueError, match="REQUIERE_CONFIRMACION"):
        h["escalar_a_asesor"]("sin dato de domicilio", "resumen")
    assert len(almacen.escalamientos) == 0


def test_escala_cuando_el_cliente_acepta_o_pide_una_persona(ctx):
    almacen, h, sesion = ctx
    sesion.confirmacion_vigente = True
    assert "transferida" in h["escalar_a_asesor"]("x", "resumen")
    almacen2 = Almacen()
    h2 = {f.__name__: f for f in crear_herramientas(almacen2, "c2")}
    almacen2.sesion("c2").solicita_humano = True
    assert "transferida" in h2["escalar_a_asesor"]("queja", "resumen")


def test_solo_se_escala_una_vez_por_conversacion(ctx):
    almacen, h, sesion = ctx
    sesion.confirmacion_vigente = True
    h["escalar_a_asesor"]("x", "resumen")
    segunda = h["escalar_a_asesor"]("x", "resumen")
    assert "ya fue transferida" in segunda
    assert len(almacen.escalamientos) == 1


def test_el_mismo_resultado_no_se_registra_dos_veces(ctx):
    almacen, h, _ = ctx
    h["registrar_resultado"]("seguimiento")
    assert "ya estaba registrado" in h["registrar_resultado"]("seguimiento")
    assert len(almacen.resultados) == 1


# --- Caso del banco 20261024-1227, S22: un plural ("aceites") debe encontrar el producto en singular
def test_el_catalogo_entiende_plurales(ctx):
    _, h, _ = ctx
    assert "PRB-001" in [p.get("producto_id") for p in h["consultar_catalogo"]("aceites de masaje")]
    assert "PRB-003" in [p.get("producto_id") for p in h["consultar_catalogo"]("combos de regalos")]
    assert h["consultar_catalogo"]("cables")[0]["resultado"] == "sin_coincidencias"


# --- Caso del banco, S25 turno 3: el modelo pasó el nombre de la tienda en lugar de su id
def test_el_domicilio_acepta_el_nombre_o_el_id_del_tienda(ctx, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"medio": 6})
    _, h, _ = ctx
    por_id = h["calcular_domicilio"]("seda_pecado", "medio", 120_000)
    por_nombre = h["calcular_domicilio"]("Seda & Pecado", "medio", 120_000)
    assert por_id == por_nombre and por_id["paga_cliente_cop"] == 9_400


# --- Banco 20261024-1249, S04: una palabra genérica no debe traer productos que no tienen que ver
def test_una_palabra_generica_no_basta_para_mostrar_un_producto(ctx):
    _, h, _ = ctx
    assert h["consultar_catalogo"]("cables electricos")[0]["resultado"] == "sin_coincidencias"
    assert h["consultar_catalogo"]("cables eléctricos", categoria="cables")[0]["resultado"] == "sin_coincidencias"


def test_buscar_por_categoria_o_por_tienda_sigue_funcionando(ctx):
    _, h, _ = ctx
    ids = lambda q: {p.get("producto_id") for p in h["consultar_catalogo"](q)}
    assert {"PRB-001", "PRB-002", "PRB-003"} <= ids("Seda & Pecado")
    assert {"PRB-003"} <= ids("regalos")
    assert {"PRB-001", "PRB-002"} <= ids("aceite de masaje y gel de ducha liquido")


# --- Errores de herramienta sin traza de Python
def test_los_rechazos_llegan_al_modelo_como_mensaje_corto():
    from mor.tools import proteger_herramientas
    almacen = Almacen()
    h = {f.__name__: f for f in proteger_herramientas(crear_herramientas(almacen, "c9"))}
    r = h["escalar_a_asesor"]("x", "resumen")
    assert r.startswith("ERROR: REQUIERE_CONFIRMACION") and "Traceback" not in r
    assert h["calcular_domicilio"]("seda_pecado", "Prado").startswith("ERROR:")
    assert h["consultar_catalogo"].__name__ == "consultar_catalogo"  # conserva nombre y documentación
    assert h["consultar_catalogo"].__doc__


# --- Decisiones del Product Owner (2026-10-25)
def test_consultar_tienda_entrega_la_politica_de_pagos(ctx):
    _, h, _ = ctx
    a = h["consultar_tienda"]("Seda & Pecado")
    assert all(m in a["politica_pagos"].lower() for m in ("efectivo", "transferencia", "tarjeta"))
    assert a["medios_pago"] is None  # ningún tienda tiene medios confirmados cargados todavía


def test_consultar_catalogo_trae_alternativas_con_el_ahorro_ya_calculado(ctx):
    _, h, _ = ctx
    res = {p["producto_id"]: p for p in h["consultar_catalogo"]("aceite de masaje")}
    alt = res["PRB-001"]["alternativas"][0]
    assert (alt["producto_id"], alt["marca"], alt["precio_cop"], alt["ahorro_cop"]) == ("PRB-004", "Brisa", 27_990, 32_010)
    assert alt["descripcion"] and alt["beneficios"]
    assert res["PRB-004"]["alternativas"][0]["mas_caro_cop"] == 32_010 and "ahorro_cop" not in res["PRB-004"]["alternativas"][0]
    assert "grupo" not in res["PRB-001"]                 # etiqueta interna de organización
    assert "alternativas" not in h["consultar_catalogo"]("gel de ducha")[0]   # sin grupo no hay alternativas


@pytest.mark.parametrize("texto", ["Hola mor, ¡qué linda! ¿En qué te ayudo?", "Mor, estás de bella hoy", "Te ves muy guapo, mor"])
def test_un_comentario_sobre_la_apariencia_es_una_violacion(texto):
    assert "comentario sobre la apariencia" in detectar_violaciones(texto)


def test_el_trato_mor_sin_comentarios_sobre_la_apariencia_esta_bien():
    assert detectar_violaciones("Hola, mor, ¿en qué te ayudo hoy?") == []
    assert detectar_violaciones("Con gusto, mor. El aceite para masajes viene en presentación de 25 ml.") == []


def test_el_prompt_trae_las_reglas_de_tono_de_mor():
    from mor.prompts import INSTRUCCIONES_MOR as p
    assert "Eres Mor" in p and "Seda & Pecado" in p and "Nexa no vende" not in p
    assert "Nunca comentes ni elogies la apariencia" in p and "identificar_distribuidor" in p
    assert "menor de 18" in p and "viene de parte de Lexa" in p
