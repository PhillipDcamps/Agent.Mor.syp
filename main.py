"""Chat de consola para probar a Mor.   python main.py [--debug] [--demo]

Mor usa el catálogo real (datos/catalogo.db) que carga la tienda. Mientras esté vacío no habrá productos que ofrecer:
con --demo se usa un catálogo temporal con productos de ejemplo y un mapa simulado (sin internet) para probar la
conversación. Direcciones que el mapa simulado conoce: Laureles, La América, Las Vegas (Envigado), Sabaneta centro,
Calle 12 Sur y Carrera 43A # 1 Sur-50 (El Poblado); Rionegro queda fuera del Valle de Aburrá.
Sin --demo, las distancias se calculan con OpenStreetMap: hace falta internet y que la tienda haya registrado su punto
de despacho (python -m mor.tienda_admin despacho ...).
"""
import argparse
import tempfile
from pathlib import Path

import dspy

from mor import data
from mor.agent import MorAgent, configurar_lm
from mor.catalogo import Catalogo
from mor.ubicacion import ServicioDistancia


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--debug", action="store_true", help="muestra el estado interno y las herramientas usadas")
    ap.add_argument("--demo", action="store_true", help="usa productos de ejemplo en lugar del catálogo real")
    args = ap.parse_args()

    configurar_lm()
    almacen = data.Almacen()
    if args.demo:
        almacen.catalogo = Catalogo(Path(tempfile.mkdtemp()) / "demo.db", set(data.TIENDAS), data.PRODUCTOS_FIJOS, data.PREFIJOS_PRODUCTO)
        almacen.catalogo.cargar_json(Path(__file__).parent / "evaluacion" / "catalogo_demo.json")
        from evaluacion.osm_falso import OSMFalso
        almacen.ubicacion = ServicioDistancia(Path(tempfile.mkdtemp()) / "ubicacion_demo.db", http=OSMFalso(),
                                              espera=lambda s: None, tiendas_validas=set(data.TIENDAS))
        almacen.ubicacion.guardar_punto_tienda("seda_pecado", "Calle 50 # 70-10", "Medellín", "Laureles", usuario="demo")
        from mor.distribuidores import RegistroDistribuidores
        almacen.distribuidores = RegistroDistribuidores(Path(tempfile.mkdtemp()) / "distribuidores_demo.db")
        almacen.distribuidores.agregar("Marcela Ríos", municipio="Envigado", usuario="demo", distribuidor_id="DIS-001")
        print("(demostración: 3 productos, mapa simulado que despacha desde Laureles y el distribuidor DIS-001)")
    mor = MorAgent(almacen=almacen, cliente_id="cliente-consola", canal="consola")
    print("Mor lista. Escribe 'salir' para terminar.\n")
    while True:
        texto = input("Tú: ").strip()
        if texto.lower() in {"salir", "exit"}:
            break
        if not texto:
            continue
        out = mor(mensaje_cliente=texto)
        print(f"\nMor: {out.respuesta}\n")
        if args.debug:
            print("[estado_interno]", out.estado_interno.model_dump_json(indent=2))
            dspy.inspect_history(n=6)


if __name__ == "__main__":
    main()
