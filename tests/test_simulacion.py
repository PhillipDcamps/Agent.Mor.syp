"""HU-2.4: simular un cambio de reglas con pedidos históricos antes de publicarlo."""
import copy
import json

import pytest

from mor import reglas as R
from mor.data import Almacen
from mor.simulacion import cargar_pedidos, formatear_md, simular

from tests.reglas_prueba import TIENDAS_PRUEBA as TIENDAS, tablas_prueba
PEDIDOS = [
    {"id": "P1", "items": [{"producto_id": "PRB-001", "cantidad": 2}], "km": 6},
    {"id": "P2", "items": [{"producto_id": "PRB-003", "cantidad": 1}], "km": 2},
    {"id": "P3", "items": [{"producto_id": "PRB-001", "cantidad": 1}]},
    {"id": "P4", "items": [{"producto_id": "NO-EXISTE"}]},
]


@pytest.fixture
def catalogo():
    return Almacen().catalogo


def repos(mutar):
    t = copy.deepcopy(tablas_prueba())
    mutar(t)
    return R.ReglasRepo.desde_tablas(tablas_prueba(), TIENDAS), R.ReglasRepo.desde_tablas(t, TIENDAS)


def test_sin_cambios_no_hay_diferencias(catalogo):
    a, n = repos(lambda t: None)
    r = simular(a, n, PEDIDOS, catalogo)
    assert r["pedidos_simulados"] == 3 and r["pedidos_con_precio_distinto"] == 0
    assert all(v["diferencia"] == 0 for v in r["totales"].values())


def test_subir_la_zona_c_afecta_solo_los_pedidos_de_zona_c(catalogo):
    a, n = repos(lambda t: t["zonas"][2].update(tarifa_total_cop=15_000))
    r = simular(a, n, PEDIDOS, catalogo)
    assert r["pedidos_con_precio_distinto"] == 1
    assert r["totales"]["domicilio_cliente"]["diferencia"] == 1_100
    assert r["totales"]["total_cliente"]["diferencia"] == 1_100
    assert r["totales"]["comision"]["diferencia"] == 0
    assert r["totales"]["margen_domicilio"]["diferencia"] == 1_100   # el pago al domiciliario no cambió


def test_cambiar_el_porcentaje_cambia_la_comision_no_el_precio_del_cliente(catalogo):
    a, n = repos(lambda t: t["comisiones"][1].update(porcentaje=8))   # escalera de Seda & Pecado: base de 10 % a 8 %
    r = simular(a, n, PEDIDOS, catalogo)
    # P1: 12.000 → 9.600 · P2: 25.000 → 20.000 · P3 (60.000): 6.000 → 4.800
    assert r["totales"]["comision"]["diferencia"] == -(2_400 + 5_000 + 1_200)
    assert r["pedidos_con_precio_distinto"] == 0
    assert r["totales"]["ingreso_estimado"]["diferencia"] == -8_600


def test_pedido_invalido_se_omite_con_motivo(catalogo):
    a, n = repos(lambda t: None)
    r = simular(a, n, PEDIDOS, catalogo)
    assert r["pedidos_omitidos"][0]["id"] == "P4" and "no existe" in r["pedidos_omitidos"][0]["motivo"]


def test_los_recargos_del_pedido_entran_en_la_simulacion(catalogo):
    a, n = repos(lambda t: t["recargos"][0].update(valor_cop=2_500, pago_domiciliario_cop=2_500))   # lluvia sube $1.000
    pedidos = [{"id": "L", "items": [{"producto_id": "PRB-001"}], "km": 2, "condiciones": ["lluvia"]}]
    assert simular(a, n, pedidos, catalogo)["totales"]["total_cliente"]["diferencia"] == 1_000


def test_reporte_markdown_y_carga_de_archivo(tmp_path, catalogo):
    a, n = repos(lambda t: t["zonas"][2].update(tarifa_total_cop=15_000))
    ruta = tmp_path / "p.json"; ruta.write_text(json.dumps(PEDIDOS), encoding="utf-8")
    md = formatear_md(simular(a, n, cargar_pedidos(ruta), catalogo))
    assert "Total que paga el cliente" in md and "| P1 |" in md and "P4" in md and "Margen del domicilio" in md
    ruta.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        cargar_pedidos(ruta)
