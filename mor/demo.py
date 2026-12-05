"""Almacén de demostración: los 3 productos de Seda & Pecado, mapa simulado (sin internet) y el distribuidor DIS-001.

Lo usan `python main.py --demo` y la API con MOR_DEMO=1. Todo se guarda en carpetas temporales: nada toca `datos/`.
Direcciones que el mapa simulado conoce: Laureles, La América, Las Vegas (Envigado), Sabaneta centro, Calle 12 Sur y
Carrera 43A # 1 Sur-50 (El Poblado); Rionegro queda fuera del Valle de Aburrá.
"""
import tempfile
from pathlib import Path

from . import data
from .catalogo import Catalogo
from .distribuidores import RegistroDistribuidores
from .ubicacion import ServicioDistancia

RAIZ = Path(__file__).resolve().parent.parent


def crear_almacen_demo() -> data.Almacen:
    from evaluacion.osm_falso import OSMFalso

    almacen = data.Almacen()
    almacen.catalogo = Catalogo(Path(tempfile.mkdtemp()) / "demo.db", set(data.TIENDAS), data.PRODUCTOS_FIJOS,
                                data.PREFIJOS_PRODUCTO)
    almacen.catalogo.cargar_json(RAIZ / "evaluacion" / "catalogo_demo.json")
    almacen.ubicacion = ServicioDistancia(Path(tempfile.mkdtemp()) / "ubicacion_demo.db", http=OSMFalso(),
                                          espera=lambda s: None, tiendas_validas=set(data.TIENDAS))
    almacen.ubicacion.guardar_punto_tienda("seda_pecado", "Calle 50 # 70-10", "Medellín", "Laureles", usuario="demo")
    almacen.distribuidores = RegistroDistribuidores(Path(tempfile.mkdtemp()) / "distribuidores_demo.db")
    almacen.distribuidores.agregar("Marcela Ríos", municipio="Envigado", usuario="demo", distribuidor_id="DIS-001")
    return almacen
