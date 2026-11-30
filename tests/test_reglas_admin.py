"""HU-2.1: borrador → validar → publicar, con historial de quién cambió qué."""
import pytest

from mor import reglas as R
from tests.reglas_prueba import TIENDAS_PRUEBA
from mor import reglas_admin as A


@pytest.fixture
def raiz(tmp_path):
    return tmp_path / "reglas"


def editar(raiz, fn):
    t = R.leer_excel(raiz / "borrador.xlsx")
    fn(t)
    R.escribir_excel(t, raiz / "borrador.xlsx")


def test_inicializar_crea_borrador_y_no_pisa_uno_existente(raiz):
    ruta = A.inicializar(raiz)
    assert ruta.exists()
    with pytest.raises(FileExistsError):
        A.inicializar(raiz)
    A.inicializar(raiz, forzar=True)


def test_publicar_deja_actual_copia_y_auditoria(raiz):
    A.inicializar(raiz)
    editar(raiz, lambda t: t["zonas"][2].update(tarifa_total_cop=15_000))
    reg = A.publicar("ana", "Sube zona C", raiz=raiz)
    assert (raiz / "actual.xlsx").exists() and (raiz / "historial" / reg["copia"]).exists()
    assert reg["usuario"] == "ana" and reg["motivo"] == "Sube zona C"
    assert reg["cambios"] == ["[zonas] MODIFICADO C: tarifa_total_cop: 13900 → 15000"]
    hist = A.leer_auditoria(raiz)
    assert len(hist) == 1 and hist[0]["usuario"] == "ana"
    assert R.ReglasPublicadas(raiz / "actual.xlsx", TIENDAS_PRUEBA).repo().zonas_en()[2].tarifa_total_cop == 15_000


def test_un_borrador_invalido_no_se_publica_y_no_cambia_nada(raiz):
    A.inicializar(raiz)
    editar(raiz, lambda t: t["tiendas_domicilio"][0].update(aporte_cop=-5))
    with pytest.raises(ValueError, match="Hoja 'tiendas_domicilio', fila 2"):
        A.publicar("ana", raiz=raiz)
    assert not (raiz / "actual.xlsx").exists() and A.leer_auditoria(raiz) == []


def test_sin_cambios_o_sin_usuario_no_publica(raiz):
    A.inicializar(raiz)
    with pytest.raises(ValueError, match="No hay cambios"):
        A.publicar("ana", raiz=raiz)
    editar(raiz, lambda t: t["zonas"][0].update(tarifa_total_cop=8_000))
    with pytest.raises(ValueError, match="quién publica"):
        A.publicar("  ", raiz=raiz)


def test_el_historial_acumula_publicaciones_y_muestra_agregados_y_eliminados(raiz):
    A.inicializar(raiz)
    editar(raiz, lambda t: t["zonas"][0].update(tarifa_total_cop=8_000))
    A.publicar("ana", raiz=raiz)
    import time; time.sleep(1.1)  # el nombre de la copia lleva segundos
    def cambio(t):
        t["distancias"].append({"tienda_id": "seda_pecado", "sector": "Laureles", "km": 2.5})
        t["tiendas_domicilio"] = [r for r in t["tiendas_domicilio"] if not (r["tienda_id"] == "seda_pecado" and r["zona"] == "D")]
    editar(raiz, cambio)
    reg = A.publicar("luis", "Laureles y sin zona D", raiz=raiz)
    assert any(c.startswith("[distancias] AGREGADO") and "Laureles" in c for c in reg["cambios"])
    assert any(c.startswith("[tiendas_domicilio] ELIMINADO") for c in reg["cambios"])
    assert [h["usuario"] for h in A.leer_auditoria(raiz)] == ["ana", "luis"]


def test_validar_archivo_reporta_errores_legibles(raiz):
    A.inicializar(raiz)
    editar(raiz, lambda t: t["zonas"][0].update(km_desde=9))
    errores, _ = A.validar_archivo(raiz / "borrador.xlsx")
    assert errores and errores[0].startswith("Hoja 'zonas', fila 2")


def test_cli_validar_y_publicar(raiz, monkeypatch, capsys):
    monkeypatch.setattr(R, "RAIZ_DATOS", raiz)
    assert A.main(["inicializar"]) == 0
    assert A.main(["validar"]) == 0
    editar(raiz, lambda t: t["zonas"][0].update(tarifa_total_cop=8_000))
    assert A.main(["publicar", "--usuario", "ana", "--motivo", "prueba"]) == 0
    assert A.main(["historial"]) == 0
    assert "ana" in capsys.readouterr().out
