"""HU-2.2 (tipos de regla) y HU-2.3 (cálculo único, trazable y sin comisión visible), con el tarifario acordado."""
import copy
import json
import os
from datetime import date
from decimal import Decimal

import pytest

from mor import reglas as R
from mor.cobros import calcular_cobro, calcular_comision, condiciones_por_fecha
from mor.data import DISTANCIAS_KM, Almacen
from mor.tools import crear_herramientas

from tests.reglas_prueba import TIENDAS_PRUEBA as TIENDAS, repo_prueba, tablas_prueba
from tests.ayuda import cotizar


@pytest.fixture
def repo():
    return repo_prueba()


@pytest.fixture
def catalogo():
    return Almacen().catalogo


def regla(repo, tienda):
    return repo.regla_comision(tienda)


# ---------------- HU-2.2: tipos de regla
def test_porcentaje_fijo_nueve_por_ciento_con_minimo_y_tope_del_modelo(repo):
    f = lambda v: calcular_comision(regla(repo, "tienda_fija"), v).comision_cop
    assert f(100_000) == 9_000
    assert f(20_000) == 3_000          # 9 % = 1.800 → sube al mínimo de $3.000
    assert f(10_000_000) == 30_000     # tope de $30.000


@pytest.mark.parametrize("comision_arriendo,cerrado,esperado", [
    (1_000_000, True, 300_000),    # 15 % = 150.000 → sube al mínimo
    (4_000_000, True, 600_000),    # 15 %
    (20_000_000, True, 1_500_000), # 15 % = 3.000.000 → baja al máximo
    (4_000_000, False, 0),         # sin cierre no se cobra
])
def test_exito_cobro_por_exito_con_minimo_y_maximo(repo, comision_arriendo, cerrado, esperado):
    assert calcular_comision(regla(repo, "tienda_exito"), comision_arriendo, cerrado).comision_cop == esperado


def _escalera(repo, cumplen):
    t = copy.deepcopy(tablas_prueba())
    for d in t["descuentos"]:
        d["cumple"] = 1 if d["condicion"] in cumplen else 0
    return R.ReglasRepo.desde_tablas(t, TIENDAS).regla_comision("seda_pecado")


def test_escalera_sin_condiciones_cumplidas_arranca_en_10(repo):
    assert calcular_comision(regla(repo, "seda_pecado"), 65_000).comision_cop == 6_500


def test_escalera_baja_por_cada_condicion_cumplida(repo):
    # Ejemplo de la hoja Linea2_Comision: exclusividad (1,5) + preparación (1) + punto único (0,5) = 3 pp → 7 %
    r = _escalera(repo, {"exclusividad", "preparacion_menor_10_min", "punto_unico_despacho_zona_a_o_b"})
    c = calcular_comision(r, 65_000)
    assert c.comision_cop == 4_550 and "= 7%" in c.pasos[0]
    r = _escalera(repo, {"exclusividad"})
    assert calcular_comision(r, 100_000).comision_cop == 8_500


def test_escalera_nunca_baja_del_piso(repo):
    todas = {d.condicion for d in regla(repo, "seda_pecado").descuentos}   # 4 pp de descuento: 10 - 4 = 6 → piso 7
    c = calcular_comision(_escalera(repo, todas), 65_000)
    assert c.comision_cop == 4_550 and "piso 7% aplicado" in c.pasos[0]


def test_escalera_respeta_minimo_y_tope(repo):
    r = regla(repo, "seda_pecado")
    assert calcular_comision(r, 20_000).comision_cop == 3_000       # 10 % = 2.000 → mínimo
    c = calcular_comision(r, 500_000)
    assert c.comision_cop == 30_000 and any("Tope máximo 30.000" in p for p in c.pasos)


def test_valor_fijo_y_escalonado():
    fijo = R.ReglaComision("F", "x", "valor_fijo", valor_fijo_cop=5_000)
    assert calcular_comision(fijo, 1).comision_cop == 5_000 == calcular_comision(fijo, 9_999_999).comision_cop
    tramo = R.ReglaComision("T", "x", "escalonado", modo="tramo", maximo_cop=30_000, tramos=(
        R.Tramo(150_000, Decimal(9)), R.Tramo(500_000, Decimal(5)), R.Tramo(None, Decimal(4))))
    assert [calcular_comision(tramo, v).comision_cop for v in (94_000, 150_000, 150_001, 700_000, 2_000_000)] == \
        [8_460, 13_500, 7_500, 28_000, 30_000]
    marg = R.ReglaComision("M", "x", "escalonado", modo="marginal", tramos=(
        R.Tramo(100_000, Decimal(10)), R.Tramo(None, Decimal(5))))
    assert calcular_comision(marg, 150_000).comision_cop == 12_500     # 100.000 al 10 % + 50.000 al 5 %
    assert calcular_comision(marg, 80_000).comision_cop == 8_000


def test_redondeo_a_pesos_medio_hacia_arriba():
    r = R.ReglaComision("P", "x", "porcentaje_fijo", porcentaje=Decimal("9"))
    assert calcular_comision(r, 5_556).comision_cop == 500  # 500,04
    assert calcular_comision(r, 5_500).comision_cop == 495
    r2 = R.ReglaComision("P", "x", "porcentaje_fijo", porcentaje=Decimal("0.5"))
    assert calcular_comision(r2, 1_100).comision_cop == 6   # 5,5 → 6


# ---------------- HU-2.3: cálculo único
def test_pedido_de_dos_aceites_a_6_km(repo, catalogo):
    c = calcular_cobro(repo, catalogo, [{"producto_id": "PRB-001", "cantidad": 2}], km=6)
    assert c.subtotal_cop == 120_000
    assert (c.domicilio_tarifa_total_cop, c.domicilio_paga_cliente_cop) == (13_900, 9_400)
    assert c.comision_interna_cop == 12_000       # 10 % de 120.000
    assert c.domicilio_pago_domiciliario_cop == 9_800
    assert c.total_cliente_cop == 129_400


def test_pedido_chico_paga_el_domicilio_completo(repo, catalogo, monkeypatch):
    from mor.models import Producto
    monkeypatch.setattr(type(catalogo), "obtener", lambda self, pid, incluir_ocultos=False: Producto(
        producto_id=pid, nombre="Barato", tienda_id="seda_pecado", categoria="", perfil_ideal="ambos", beneficios=[], precio_cop=20_000))
    c = calcular_cobro(repo, catalogo, [{"producto_id": "PRB-001"}], km=2)
    assert c.domicilio_paga_cliente_cop == 7_900 and c.total_cliente_cop == 27_900


def test_mismo_pedido_mismo_resultado(repo, catalogo):
    pedido = [{"producto_id": "PRB-001", "cantidad": 3}, {"producto_id": "PRB-003", "cantidad": 1}]
    a = calcular_cobro(repo, catalogo, pedido, km=2, fecha=date(2026, 11, 1)).traza_interna()
    b = calcular_cobro(repo, catalogo, pedido, km=2, fecha=date(2026, 11, 1)).traza_interna()
    assert a == b and a["subtotal_cop"] == 430_000 and a["comision_interna_cop"] == 30_000  # 10 % = 43.000, tope 30.000


def test_sin_sector_el_total_no_incluye_domicilio_y_lo_dice(repo, catalogo):
    v = calcular_cobro(repo, catalogo, [{"producto_id": "PRB-001", "cantidad": 1}]).vista_cliente()
    assert v["total_cliente_cop"] == 60_000 and "NO incluye domicilio" in v["nota"] and "domicilio" not in v


def test_sector_sin_distancia_no_da_total(repo, catalogo):
    v = calcular_cobro(repo, catalogo, [{"producto_id": "PRB-001"}], "Sector inventado").vista_cliente()
    assert v["total_cliente_cop"] is None and "No estimes" in v["domicilio_pendiente"]


def test_la_vista_del_cliente_no_contiene_comisiones_ni_pagos_internos(repo, catalogo):
    c = calcular_cobro(repo, catalogo, [{"producto_id": "PRB-003", "cantidad": 1}], km=4, condiciones=["lluvia"])
    texto = json.dumps(c.vista_cliente(), ensure_ascii=False).lower()
    for prohibido in ("comision", "comisión", "pago_domiciliario", "margen"):
        assert prohibido not in texto, prohibido
    assert c.traza_interna()["comision_interna_cop"] == 25_000


def test_producto_sin_precio_inexistente_o_cantidad_invalida(repo, catalogo):
    for pedido, msg in (([{"producto_id": "NO"}], "no existe"),
                        ([{"producto_id": "PRB-001", "cantidad": 0}], "al menos 1")):
        with pytest.raises(ValueError, match=msg):
            calcular_cobro(repo, catalogo, pedido)


def test_un_producto_oculto_no_se_cotiza(repo, catalogo):
    catalogo.ocultar("PRB-002", "ana")
    with pytest.raises(ValueError, match="no existe"):
        calcular_cobro(repo, catalogo, [{"producto_id": "PRB-002"}])
    catalogo.mostrar("PRB-002", "ana")
    assert calcular_cobro(repo, catalogo, [{"producto_id": "PRB-002"}]).subtotal_cop == 40_000


def test_pedido_con_dos_tiendas_aporta_cada_uno_segun_su_parte(repo, catalogo, monkeypatch):
    # Hoy hay una sola tienda; el motor conserva el reparto por tienda. Se prueba con una tienda ficticia.
    from mor import data
    from mor.models import Producto, Tienda
    monkeypatch.setitem(data.TIENDAS, "tienda_fija", Tienda(tienda_id="tienda_fija", nombre="Tienda de prueba", sector="prueba",
                                                             servicios=[], requisitos="", cobertura=""))
    original = type(catalogo).obtener
    optica = Producto(producto_id="PRI-001", nombre="Gafas demo", categoria="óptica", tienda_id="tienda_fija",
                      perfil_ideal="ambos", beneficios=[], precio_cop=100_000)
    monkeypatch.setattr(type(catalogo), "obtener",
                        lambda self, pid, incluir_ocultos=False: optica if pid == "PRI-001" else original(self, pid, incluir_ocultos))
    c = calcular_cobro(repo, catalogo, [{"producto_id": "PRB-002"}, {"producto_id": "PRI-001"}], km=2)
    # Gel de ducha $40.000 → aporta $1.500 (rampa); gafas $100.000 → aporta el máximo $4.500
    assert c.domicilio_paga_cliente_cop == (7_900 - 1_500) + (7_900 - 4_500) and c.comision_interna_cop == 4_000 + 9_000
    assert len(c.vista_cliente()["domicilio"]["detalle"]) == 2


# ---------------- zona D y recargos
def test_zona_d_en_el_cobro(repo, catalogo):
    c = calcular_cobro(repo, catalogo, [{"producto_id": "PRB-001"}], km=10)   # 2 km adicionales
    assert c.domicilios[0]["zona"] == "D" and c.domicilio_tarifa_total_cop == 16_700
    assert c.domicilio_paga_cliente_cop == 12_200 and c.domicilio_pago_domiciliario_cop == 11_800


@pytest.mark.parametrize("fecha_hora,esperadas", [
    ("2026-11-04T11:59", set()), ("2026-11-04T12:00", {"hora_pico"}), ("2026-11-04T13:59", {"hora_pico"}),
    ("2026-11-04T14:00", set()), ("2026-11-04T19:30", {"hora_pico"}), ("2026-11-04T21:00", set()),
    ("2026-11-08T10:00", {"domingo_festivo"}), ("2026-11-08T20:00", {"domingo_festivo", "hora_pico"}),
])
def test_domingo_y_hora_pico_se_deducen_de_la_fecha(fecha_hora, esperadas):
    assert condiciones_por_fecha(fecha_hora) == esperadas


def test_recargos_que_paga_el_cliente_suben_el_total(repo, catalogo):
    c = calcular_cobro(repo, catalogo, [{"producto_id": "PRB-001", "cantidad": 2}], km=6, condiciones=["lluvia", "hora_pico"])
    assert c.recargos_cliente_cop == 3_000 and c.total_cliente_cop == 132_400
    assert [r["nombre"] for r in c.vista_cliente()["recargos"]] == ["Lluvia", "Hora pico (12-14 h y 19-21 h)"]


def test_el_recargo_de_efectivo_solo_aplica_sobre_150_mil(repo, catalogo):
    bajo = calcular_cobro(repo, catalogo, [{"producto_id": "PRB-001", "cantidad": 2}], km=2, condiciones=["recaudo_efectivo"])
    assert bajo.recargos == [] and bajo.total_cliente_cop == 123_400
    alto = calcular_cobro(repo, catalogo, [{"producto_id": "PRB-003"}], km=2, condiciones=["recaudo_efectivo"])
    assert alto.recargos_cliente_cop == 2_000 and alto.recargos[0]["pago_domiciliario_cop"] == 1_000  # 50 % y 50 %
    assert alto.total_cliente_cop == 255_400


def test_segunda_parada_deja_1000_de_margen(repo, catalogo):
    c = calcular_cobro(repo, catalogo, [{"producto_id": "PRB-001"}], km=2, condiciones=["segunda_parada"])
    r = c.recargos[0]
    assert r["valor_cop"] == 3_500 and r["pago_domiciliario_cop"] == 2_500


def test_condicion_invalida_o_la_espera_que_paga_la_tienda(repo, catalogo):
    for mala in ("granizo", "espera_en_tienda"):
        with pytest.raises(ValueError, match="Condición de recargo no válida"):
            calcular_cobro(repo, catalogo, [{"producto_id": "PRB-001"}], km=2, condiciones=[mala])


def test_el_recargo_que_paga_el_tienda_no_llega_al_cliente(repo, catalogo):
    t = copy.deepcopy(tablas_prueba())
    t["recargos"][0].update(lo_paga="tienda")   # la lluvia la asume la tienda
    r2 = R.ReglasRepo.desde_tablas(t, TIENDAS)
    c = calcular_cobro(r2, catalogo, [{"producto_id": "PRB-001"}], km=2, condiciones=["lluvia"])
    assert c.total_cliente_cop == 60_000 + 3_400 and "recargos" not in c.vista_cliente() and len(c.traza_interna()["recargos"]) == 1


def test_recargos_sin_domicilio_se_avisa(repo, catalogo):
    v = calcular_cobro(repo, catalogo, [{"producto_id": "PRB-001"}], condiciones=["lluvia"]).vista_cliente()
    assert "recargos" not in v and v["total_cliente_cop"] == 60_000


# ---------------- herramientas
@pytest.fixture
def ctx():
    almacen = Almacen()
    h = {f.__name__: f for f in crear_herramientas(almacen, "c1")}
    return almacen, h, almacen.sesion("c1")


def test_calcular_total_no_pide_confirmacion_ni_guarda_comision(ctx, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"sector demo": 6})
    almacen, h, _ = ctx
    r = h["calcular_total"]([{"producto_id": "PRB-001", "cantidad": 2}], "Sector Demo")
    assert r["total_cliente_cop"] == 129_400 and almacen.comisiones == []
    assert "comision" not in json.dumps(r).lower()


def test_calcular_total_detecta_el_recargo_por_la_fecha_de_entrega(ctx, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"sector demo": 6})
    _, h, _ = ctx
    r = h["calcular_total"]([{"producto_id": "PRB-001", "cantidad": 2}], "Sector Demo", ["lluvia"], "2026-11-08T19:30")
    assert sorted(x["valor_cop"] for x in r["recargos"]) == [1_500, 1_500, 2_000]   # lluvia, hora pico y domingo
    assert r["total_cliente_cop"] == 129_400 + 5_000


def test_cotizacion_con_domicilio_guarda_comision_aparte(ctx, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"sector demo": 6})
    almacen, h, sesion = ctx
    sesion.confirmacion_vigente = True
    sesion.consentimiento = True
    cot = cotizar(h, sesion, [{"producto_id": "PRB-001", "cantidad": 2}], "Sector Demo", ["lluvia"],
                                  direccion_entrega="Sector Demo", titular="Ana Pérez", telefono_contacto="300 123 4567",
                                  metodo_pago="transferencia")
    assert (cot["subtotal_cop"], cot["domicilio_cop"], cot["recargos_cop"], cot["total_cop"]) == (120_000, 9_400, 1_500, 130_900)
    assert "comision" not in json.dumps(cot).lower()
    assert almacen.comisiones[0]["cotizacion_id"] == cot["cotizacion_id"] and almacen.comisiones[0]["comision_interna_cop"] == 0  # comisiones por definir: la semilla no trae reglas


def test_cotizacion_sin_direccion_se_rechaza_y_pide_los_datos(ctx):
    _, h, sesion = ctx
    sesion.confirmacion_vigente = True
    with pytest.raises(ValueError, match="dirección de entrega completa"):
        cotizar(h, sesion, [{"producto_id": "PRB-003", "cantidad": 1}])


def test_cotizacion_con_sector_sin_distancia_se_rechaza(ctx):
    _, h, sesion = ctx
    sesion.confirmacion_vigente = sesion.consentimiento = True
    with pytest.raises(ValueError, match="No estimes"):
        cotizar(h, sesion, [{"producto_id": "PRB-001"}], direccion_entrega="Sector inventado", titular="Ana Pérez",
                               telefono_contacto="3001234567", metodo_pago="tarjeta")


def test_calcular_total_con_sector_sin_distancia_falla_como_calcular_domicilio(ctx):
    _, h, sesion = ctx
    with pytest.raises(ValueError, match="No estimes"):
        h["calcular_total"]([{"producto_id": "PRB-001"}], "Sector inventado")
    assert "calcular_domicilio" not in sesion.acciones_ejecutadas


def test_calcular_total_con_domicilio_verifica_la_cobertura(ctx, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"sector demo": 6})
    _, h, sesion = ctx
    h["calcular_total"]([{"producto_id": "PRB-001"}])           # sin sector: no verifica cobertura
    assert "calcular_domicilio" not in sesion.acciones_ejecutadas
    h["calcular_total"]([{"producto_id": "PRB-001"}], "Sector Demo")
    assert "calcular_domicilio" in sesion.acciones_ejecutadas


def test_cambiar_las_reglas_publicadas_cambia_la_siguiente_cotizacion(ctx, tmp_path, monkeypatch):
    """HU-2.1: un cambio publicado aplica a la siguiente cotización, sin reiniciar."""
    almacen, h, _ = ctx
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"sector demo": 6})
    almacen.reglas = R.ReglasPublicadas(tmp_path / "actual.xlsx", TIENDAS)
    pedido = [{"producto_id": "PRB-001", "cantidad": 2}]
    assert h["calcular_total"](pedido, "Sector Demo")["domicilio"]["paga_cliente_cop"] == 9_400
    t = copy.deepcopy(tablas_prueba()); t["zonas"][2]["tarifa_total_cop"] = 15_000
    R.escribir_excel(t, tmp_path / "actual.xlsx")
    os.utime(tmp_path / "actual.xlsx", (1, os.stat(tmp_path / "actual.xlsx").st_mtime + 5))
    assert h["calcular_total"](pedido, "Sector Demo")["domicilio"]["paga_cliente_cop"] == 10_500
