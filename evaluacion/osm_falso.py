"""Respuesta de OpenStreetMap simulada, para pruebas y para el banco de escenarios.

Sirve para que las pruebas no dependan de internet ni del humor de un servicio público: devuelve lugares fijos del Valle
de Aburrá (y uno fuera de él) con la misma forma de respuesta que Nominatim y OSRM.

    osm = OSMFalso()
    servicio = ServicioDistancia(ruta, http=osm, espera=lambda s: None)
"""
from __future__ import annotations

import math
import urllib.parse

from mor.texto import normalizar

# nombre buscado -> (lat, lon, addresstype, municipio, otros campos de address)
LUGARES = {
    "calle 50 # 70-10": (6.2640, -75.5930, "house", "Medellín", {"house_number": "70-10", "suburb": "Laureles"}),   # despacho
    "carrera 43a # 1 sur-50": (6.2086, -75.5659, "house", "Medellín", {"house_number": "1 Sur-50", "suburb": "El Poblado"}),
    "laureles": (6.2447, -75.5902, "suburb", "Medellín", {"suburb": "Laureles"}),
    "las vegas": (6.1700, -75.5750, "suburb", "Envigado", {"suburb": "Las Vegas"}),
    "la america": (6.2570, -75.6080, "suburb", "Medellín", {"suburb": "La América"}),
    "sabaneta centro": (6.1515, -75.6166, "suburb", "Sabaneta", {"suburb": "Centro"}),
    "calle 12 sur": (6.1980, -75.5750, "road", "Medellín", {"road": "Calle 12 Sur"}),
    "medellin": (6.2442, -75.5812, "city", "Medellín", {}),
    "rionegro": (6.1550, -75.3740, "suburb", "Rionegro", {"suburb": "Centro"}),
    "cerca de la plaza": (6.2300, -75.5700, "suburb", "Medellín", {"suburb": "Centro"}),
}
# Kilómetros por calles desde el despacho hasta cada lugar (si no está aquí: línea recta x 1,3)
KM_FIJOS = {"laureles": 4.2, "la america": 3.0, "carrera 43a # 1 sur-50": 9.7}


def _haversine_km(a, b) -> float:
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


class OSMFalso:
    """Se usa como `http` de ServicioDistancia: recibe la URL y devuelve el JSON."""

    def __init__(self, lugares: dict | None = None, km_fijos: dict | None = None):
        self.lugares = {normalizar(k): v for k, v in (LUGARES if lugares is None else lugares).items()}
        self.km_fijos = {normalizar(k): v for k, v in (KM_FIJOS if km_fijos is None else km_fijos).items()}
        self.consultas: list[str] = []
        self.caido = False

    def _resultado(self, clave: str) -> dict:
        lat, lon, tipo, municipio, extra = self.lugares[clave]
        address = {"city": municipio, "state": "Antioquia", "country": "Colombia", **extra}
        return {"lat": str(lat), "lon": str(lon), "addresstype": tipo, "type": tipo,
                "display_name": f"{clave}, {municipio}, Antioquia, Colombia", "address": address}

    def __call__(self, url: str):
        self.consultas.append(url)
        if self.caido:
            raise OSError("sin conexión")
        partes = urllib.parse.urlparse(url)
        if "/route/v1/" in partes.path:
            # urlparse separa lo que va después de ";" en `params`: se vuelve a unir para leer las dos coordenadas
            pares = (partes.path + (";" + partes.params if partes.params else "")).rsplit("/", 1)[1].split(";")
            (lon1, lat1), (lon2, lat2) = [tuple(map(float, p.split(","))) for p in pares]
            for clave, v in self.lugares.items():            # ¿el destino es un lugar con kilómetros fijos?
                if clave in self.km_fijos and abs(v[0] - lat2) < 0.0006 and abs(v[1] - lon2) < 0.0006:
                    return {"code": "Ok", "routes": [{"distance": self.km_fijos[clave] * 1000}]}
            return {"code": "Ok", "routes": [{"distance": _haversine_km((lat1, lon1), (lat2, lon2)) * 1300}]}
        q = normalizar(urllib.parse.parse_qs(partes.query)["q"][0])
        halladas = [(q.find(k), -len(k), k) for k in self.lugares if k in q]    # el que aparece primero en la consulta
        return [self._resultado(min(halladas)[2])] if halladas else []
