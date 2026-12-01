"""Registro interno de distribuidores: ID, comisión por definir y uso desde Mor."""
import json

import pytest

from mor import distribuidor_admin
from mor.data import DISTANCIAS_KM, Almacen
from mor.distribuidores import ErrorDistribuidor, RegistroDistribuidores, normalizar_id
from mor.tools import crear_herramientas
from tests.ayuda import cotizar


@pytest.fixture
def registro(tmp_path):
    return RegistroDistribuidores(tmp_path / "dist.db")


@pytest.mark.parametrize("texto,esperado", [("DIS-001", "DIS-001"), ("dis 1", "DIS-001"), ("DIS007", "DIS-007"),
                                            ("dis-012", "DIS-012"), ("12", "DIS-012"), ("ABC", ""), ("", "")])
def test_el_id_se_normaliza(texto, esperado):
    assert normalizar_id(texto) == esperado


def test_agregar_asigna_id_y_la_comision_queda_por_definir(registro):
    a = registro.agregar("Ana Gómez", "3001234567", "Envigado", usuario="Luis")
    b = registro.agregar("Carlos Ruiz", comision_pct="12,5")
    assert (a.distribuidor_id, b.distribuidor_id) == ("DIS-001", "DIS-002")
    assert a.comision_pct is None and b.comision_pct == 12.5
    assert registro.historial("DIS-001")[0]["usuario"] == "Luis"


def test_datos_invalidos_se_rechazan(registro):
    with pytest.raises(ErrorDistribuidor, match="nombre"):
        registro.agregar("")
    with pytest.raises(ErrorDistribuidor, match="entre 0 y 100"):
        registro.agregar("Ana", comision_pct=150)
    registro.agregar("Ana", distribuidor_id="DIS-005")
    with pytest.raises(ErrorDistribuidor, match="ya existe"):
        registro.agregar("Otra", distribuidor_id="dis 5")


def test_editar_registra_el_cambio_y_desactivar_lo_oculta(registro):
    registro.agregar("Ana Gómez")
    d = registro.actualizar("dis 1", "Luis", comision_pct=10)
    assert d.comision_pct == 10 and "comisión" in registro.historial("DIS-001")[0]["detalle"]
    registro.cambiar_estado("DIS-001", False, "Luis")
    assert registro.obtener("DIS-001") is None and registro.obtener("DIS-001", incluir_inactivos=True) is not None
    assert registro.listar() == [] and len(registro.listar(incluir_inactivos=True)) == 1


@pytest.fixture
def ctx(tmp_path):
    almacen = Almacen(distribuidores=RegistroDistribuidores(tmp_path / "dist.db"))
    almacen.distribuidores.agregar("Ana Gómez", "3001234567", "Envigado", comision_pct=10)
    h = {f.__name__: f for f in crear_herramientas(almacen, "c1")}
    return almacen, h, almacen.sesion("c1")


def test_mor_identifica_al_distribuidor_sin_revelar_su_comision(ctx):
    _, h, sesion = ctx
    r = h["identificar_distribuidor"]("dis 001")
    assert r["distribuidor_id"] == "DIS-001" and sesion.distribuidor_id == "DIS-001"
    assert "comision" not in json.dumps(r).lower() and "3001234567" not in json.dumps(r)


def test_un_id_desconocido_o_desactivado_no_se_acepta(ctx):
    almacen, h, sesion = ctx
    with pytest.raises(ValueError, match="atiéndelo como cliente"):
        h["identificar_distribuidor"]("DIS-999")
    almacen.distribuidores.cambiar_estado("DIS-001", False)
    with pytest.raises(ValueError):
        h["identificar_distribuidor"]("DIS-001")
    assert sesion.distribuidor_id == ""


def test_la_compra_de_un_distribuidor_queda_con_su_id_y_la_comision_aparte(ctx, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"sector demo": 2})
    almacen, h, sesion = ctx
    h["identificar_distribuidor"]("DIS-001")
    sesion.confirmacion_vigente = sesion.consentimiento = True
    cot = cotizar(h, sesion, [{"producto_id": "PRB-002"}], "Sector Demo", direccion_entrega="Sector Demo",
                                  titular="Ana Gómez", telefono_contacto="3001234567", metodo_pago="transferencia")
    assert cot["distribuidor_id"] == "DIS-001" and "Distribuidor: DIS-001" in cot["recibo"]
    assert "comision" not in cot["recibo"].lower()
    assert almacen.comisiones[0]["distribuidor"] == {"distribuidor_id": "DIS-001", "comision_pct": 10.0, "estado": "definida"}


def test_la_compra_de_un_cliente_no_lleva_distribuidor(ctx, monkeypatch):
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"sector demo": 2})
    almacen, h, sesion = ctx
    sesion.confirmacion_vigente = sesion.consentimiento = True
    cot = cotizar(h, sesion, [{"producto_id": "PRB-002"}], "Sector Demo", direccion_entrega="Sector Demo",
                                  titular="Pedro Pérez", telefono_contacto="3007654321", metodo_pago="efectivo")
    assert cot["distribuidor_id"] == "" and "Distribuidor" not in cot["recibo"]
    assert "distribuidor" not in almacen.comisiones[0]


def test_cli_agregar_listar_editar(registro, capsys):
    assert distribuidor_admin.main(["agregar", "--nombre", "Ana Gómez", "--municipio", "Bello"], registro) == 0
    assert "DIS-001" in capsys.readouterr().out
    assert distribuidor_admin.main(["editar", "DIS-001", "--comision", "8"], registro) == 0
    assert distribuidor_admin.main(["listar"], registro) == 0
    assert "8 %" in capsys.readouterr().out
    assert distribuidor_admin.main(["editar", "DIS-001", "--comision", "mucho"], registro) == 1
    assert distribuidor_admin.main(["ver", "DIS-404"], registro) == 1
