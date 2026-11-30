"""Cada prueba trabaja en una carpeta de datos propia y con un catálogo de PRUEBA (tests/catalogo_pruebas.json),
para no depender (ni dañar) los archivos reales de `datos/`."""
from pathlib import Path

import pytest

from mor import reglas as R
from mor import ubicacion
from mor.catalogo import Catalogo
from mor.data import TIENDAS, PRODUCTOS_FIJOS, PREFIJOS_PRODUCTO

DEMO = Path(__file__).resolve().parent / "catalogo_pruebas.json"  # solo para pruebas del motor; no es el catálogo real


@pytest.fixture(autouse=True)
def datos_aislados(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "RAIZ_DATOS", tmp_path / "datos" / "reglas")

    def sin_internet(url):
        raise AssertionError("Las pruebas no deben consultar OpenStreetMap: inyecta un `http` falso en ServicioDistancia.")
    monkeypatch.setattr(ubicacion, "_http_get", sin_internet)
    Catalogo(tiendas_validas=set(TIENDAS), fijos=PRODUCTOS_FIJOS, prefijos=PREFIJOS_PRODUCTO).cargar_json(DEMO)
    yield
