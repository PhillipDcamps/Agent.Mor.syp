"""Datos de la tienda para calcular distancias (línea de comandos). El formulario web hace lo mismo con botones:
`python -m mor.catalogo_admin web --tienda seda_pecado` y abrir «Punto de despacho».

    python -m mor.tienda_admin despacho --tienda seda_pecado --direccion "Calle 50 # 70-10" --barrio Laureles --municipio Medellín
    python -m mor.tienda_admin despacho --tienda seda_pecado --direccion "Vereda X" --municipio Bello --lat 6.33 --lon -75.56
    python -m mor.tienda_admin ver      --tienda seda_pecado
    python -m mor.tienda_admin probar   --tienda seda_pecado --destino "Laureles"
    python -m mor.tienda_admin historial [--tienda seda_pecado]

El punto de despacho se ubica con OpenStreetMap (hace falta internet). Si no encuentra la dirección, da las coordenadas
(en Google Maps: clic derecho sobre el punto y copiar la latitud y la longitud).
`probar` calcula lo mismo que haría Mor con la dirección de un cliente: kilómetros por calles, zona y tarifa del domicilio.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from typing import Optional

from .cobros import calcular_domicilio_tienda
from .data import TIENDAS
from .reglas import ReglasPublicadas
from .ubicacion import ErrorUbicacion, ServicioDistancia, mensaje_para_tienda


def _cop(n: int) -> str:
    return "$" + f"{n:,}".replace(",", ".")


def main(argv: Optional[list[str]] = None, servicio: Optional[ServicioDistancia] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mor.tienda_admin", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    usuario = os.getenv("MOR_USUARIO") or getpass.getuser()

    def con_tienda(p, obligatorio=True):
        p.add_argument("--tienda", required=obligatorio, choices=sorted(TIENDAS))
        return p

    p = con_tienda(sub.add_parser("despacho", help="registra o cambia el punto de despacho"))
    p.add_argument("--direccion", required=True); p.add_argument("--municipio", required=True)
    p.add_argument("--barrio", default=""); p.add_argument("--lat"); p.add_argument("--lon")
    con_tienda(sub.add_parser("ver", help="muestra el punto de despacho"))
    p = con_tienda(sub.add_parser("probar", help="calcula distancia y domicilio a una dirección")); p.add_argument("--destino", required=True)
    con_tienda(sub.add_parser("historial"), False)
    a = ap.parse_args(argv)
    srv = servicio or ServicioDistancia(tiendas_validas=set(TIENDAS))
    try:
        if a.cmd == "despacho":
            pt = srv.guardar_punto_tienda(a.tienda, a.direccion, a.municipio, a.barrio, a.lat, a.lon, usuario)
            print(f"Despacho de {a.tienda}: {pt.direccion}, {pt.barrio} {pt.municipio} · {pt.fuente} ({pt.lat}, {pt.lon})")
            if pt.fuente == "geocodificado" and pt.precision != "exacta":
                print("AVISO: el mapa ubicó la dirección de forma aproximada. Revísala o ingresa las coordenadas con --lat y --lon.")
        elif a.cmd == "ver":
            pt = srv.punto_tienda(a.tienda)
            if pt is None:
                print("Esta tienda aún no registra su punto de despacho (usa 'despacho')."); return 1
            print(f"{pt.direccion}, {pt.barrio} {pt.municipio} · {pt.fuente}/{pt.precision} ({pt.lat}, {pt.lon})"
                  f" · cambió {pt.usuario} el {pt.actualizado}")
        elif a.cmd == "probar":
            d = calcular_domicilio_tienda(ReglasPublicadas(tiendas_validas=set(TIENDAS)).repo(), a.tienda, a.destino,
                                          resolver_km=srv.distancia_km)
            aprox = " (aproximada)" if d["distancia"].get("aproximada") else ""
            print(f"{d['km']} km{aprox} · zona {d['zona']} · tarifa total {_cop(d['tarifa_total_cop'])}"
                  f" · la tienda aporta hasta {_cop(d['aporte_maximo_tienda_cop'])} según el valor del pedido")
        elif a.cmd == "historial":
            for h in srv.historial_puntos(a.tienda):
                print(f"{h['fecha']} · {h['usuario']} · {h['tienda_id']} · {h['detalle']}")
    except ErrorUbicacion as e:
        print(mensaje_para_tienda(e)); return 1
    except ValueError as e:
        print(mensaje_para_tienda(e)); return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
