"""Distancia entre el punto de despacho de la tienda y la dirección de entrega del cliente.

Cómo funciona
  1. Cada tienda registra UNA vez su punto de despacho (dirección, barrio y municipio; o sus coordenadas si OpenStreetMap
     no encuentra la dirección). Se hace desde el formulario web de la tienda o con `python -m mor.tienda_admin`.
  2. Cuando el cliente da su dirección o barrio, Mor la ubica con Nominatim (OpenStreetMap) y calcula los kilómetros por
     calles con OSRM. Esos km entran a la tabla de zonas A-D del motor de tarifas (mor/cobros.py).
  3. Si el sector ya está en la hoja `distancias` de las reglas (distancia verificada por la tienda), esa tabla manda y no se
     consulta ningún servicio externo.

Reglas de uso de los servicios públicos de OpenStreetMap (por eso este módulo se comporta así):
  - Nominatim: como máximo una consulta por segundo, una cabecera User-Agent que identifique la aplicación y guardar las
    respuestas para no repetirlas. Define MOR_OSM_CONTACTO (un correo o sitio de contacto del proyecto) en el entorno.
  - OSRM público (router.project-osrm.org): es un servidor de demostración, sin garantías y solo para volumen bajo. Para
    producción conviene alojar uno propio y apuntar a él con MOR_OSRM_URL (y MOR_NOMINATIM_URL para Nominatim).

Privacidad (Ley 1581 de 2012): la dirección del cliente sale hacia esos servicios, sin nombre ni teléfono. En el caché solo
queda una huella de la dirección (hash) y coordenadas redondeadas a ~100 m; el texto de la dirección no se guarda.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Callable, Optional

from . import reglas as _reglas
from .texto import normalizar

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OSRM_URL = "https://router.project-osrm.org/route/v1/driving"

MUNICIPIOS_VALLE = ("medellin", "bello", "itagui", "envigado", "sabaneta", "la estrella", "caldas", "copacabana",
                    "girardota", "barbosa")
# Rectángulo que contiene el Valle de Aburrá (con sus corregimientos). Solo es una validación de cordura de las
# coordenadas: la pertenencia al Valle la decide el municipio que devuelve OpenStreetMap.
LAT_MIN, LAT_MAX, LON_MIN, LON_MAX = 6.05, 6.50, -75.75, -75.28
VIEWBOX = f"{LON_MIN},{LAT_MAX},{LON_MAX},{LAT_MIN}"   # izquierda, arriba, derecha, abajo

TTL_GEO = 90 * 86400
TTL_RUTA = 30 * 86400
TTL_NO_ENCONTRADA = 86400     # el mapa puede completarse: lo que no se halló se vuelve a intentar al día siguiente
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_NUMERO_PLACA = re.compile(r"(#|no\.?|n°|nro\.?|numero)\s*\d+\s*[a-z]?\s*(bis)?\s*[-–]\s*\d+\s*[a-z]?", re.I)

MSG_SIN_PUNTO = ("Esta tienda aún no tiene cargado su punto de despacho, así que no puedo calcular la distancia. Dile al "
                 "cliente que no pudiste calcular el domicilio en este momento y ofrécele conectarlo con un asesor para "
                 "completar el pedido; no escales hasta que acepte. No estimes distancias.")
MSG_NO_UBICADA = ("No pude ubicar esa dirección. Pídele al cliente la dirección completa (calle o carrera con número, "
                  "barrio y municipio) o, al menos, el barrio y el municipio, o un punto de referencia cercano. Si ya te "
                  "los dio dos veces, ofrécele conectarlo con un asesor para completar el pedido. No estimes la distancia.")
MSG_MUY_GENERAL = ("Solo se ubicó el municipio, y con eso no se puede calcular el domicilio. Pídele al cliente el barrio o la "
                   "dirección de entrega. No estimes la distancia.")
MSG_FUERA_VALLE = ("Esa dirección queda fuera del Valle de Aburrá. Dile al cliente que la entrega que manejas es dentro del "
                   "Valle de Aburrá y no des costos de domicilio.")
MSG_NO_DISPONIBLE = ("No pude calcular la distancia en este momento. Pídele al cliente que te repita la dirección para "
                     "intentarlo de nuevo; si sigue fallando, ofrécele conectarlo con un asesor para completar el pedido. "
                     "No estimes la distancia.")


_PARA_ALIADO = {
    MSG_SIN_PUNTO: "Primero registra tu punto de despacho.",
    MSG_NO_UBICADA: "No se pudo ubicar esa dirección. Mor le pediría al cliente más datos (barrio y municipio).",
    MSG_MUY_GENERAL: "Solo se ubicó el municipio. Mor le pediría al cliente el barrio o la dirección.",
    MSG_FUERA_VALLE: "Esa dirección queda fuera del Valle de Aburrá. Mor le diría que la entrega es dentro del Valle.",
    MSG_NO_DISPONIBLE: "El servicio de mapas no respondió. Inténtalo de nuevo en unos minutos.",
}


class ErrorUbicacion(ValueError):
    """Mensaje pensado para Mor (cuando falla un cálculo) o para la tienda (cuando guarda su punto de despacho)."""


def mensaje_para_tienda(error: Exception) -> str:
    """Los errores de este módulo están escritos como instrucciones para Mor; esto los explica a quien administra."""
    return _PARA_ALIADO.get(str(error), str(error))


@dataclass(frozen=True)
class Lugar:
    lat: float
    lon: float
    municipio: str
    precision: str          # exacta | calle | barrio | municipio


@dataclass(frozen=True)
class PuntoTienda:
    tienda_id: str
    direccion: str
    barrio: str
    municipio: str
    lat: float
    lon: float
    fuente: str             # geocodificado | manual
    precision: str
    usuario: str
    actualizado: str


@dataclass(frozen=True)
class DistanciaCalculada:
    km: Decimal
    precision: str          # precisión con que se ubicó el destino
    aproximada: bool        # True si el destino es una calle o un barrio (no un número exacto)
    metodo: str = "calculada"


# ---------------------------------------------------------------- acceso a la red
def _cabeceras() -> dict:
    contacto = os.getenv("MOR_OSM_CONTACTO", "").strip()
    return {"User-Agent": "SedaPecado-Mor/0.1" + (f" ({contacto})" if contacto else ""), "Accept-Language": "es"}


def _http_get(url: str) -> object:
    """GET que devuelve el JSON. Las pruebas lo reemplazan: nunca deben salir a internet."""
    req = urllib.request.Request(url, headers=_cabeceras())
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read().decode("utf-8"))


def ruta_por_defecto() -> Path:
    return _reglas.RAIZ_DATOS.parent / "ubicacion.db"


def _ahora() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _limpiar(texto, limite: int = 200) -> str:
    t = re.sub(r"\s+", " ", _CONTROL.sub(" ", "" if texto is None else str(texto))).strip()
    return t[:limite]


def _huella(texto: str) -> str:
    return hashlib.sha256(normalizar(texto).strip().encode("utf-8")).hexdigest()


def _redondear_km(metros: float) -> Decimal:
    return (Decimal(str(metros)) / 1000).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


_EXACTA = {"house", "building", "house_number", "apartments", "commercial", "retail", "shop", "office", "amenity",
           "tourism", "leisure", "craft", "industrial", "residential_building"}
_CALLE = {"road", "street", "highway", "pedestrian", "footway", "path", "cycleway", "service", "track", "motorway",
          "trunk", "primary", "secondary", "tertiary", "unclassified", "living_street"}
_BARRIO = {"suburb", "neighbourhood", "neighborhood", "quarter", "city_district", "borough", "district", "hamlet",
           "locality", "isolated_dwelling", "croft", "allotments"}


def _precision(r: dict) -> str:
    """Qué tan exacto es el resultado: exacta (un número o sitio), calle, barrio o municipio (muy general)."""
    a = r.get("address") or {}
    tipo = str(r.get("addresstype") or r.get("type") or "").lower()
    if a.get("house_number") or tipo in _EXACTA:
        return "exacta"
    if tipo in _CALLE or str(r.get("category") or r.get("class") or "") == "highway":
        return "calle"
    if tipo in _BARRIO or str(r.get("type") or "").lower() in _BARRIO:
        return "barrio"
    if str(r.get("category") or r.get("class") or "") in ("building", "shop", "amenity", "office", "tourism", "leisure"):
        return "exacta"
    return "municipio"


def _municipio_del_valle(r: dict) -> Optional[str]:
    """Nombre del municipio del Valle de Aburrá donde está el resultado, o None si queda fuera."""
    a = r.get("address") or {}
    estado = normalizar(a.get("state", "") or "")
    if estado and "antioquia" not in estado:
        return None
    claves = ("city", "town", "village", "municipality", "county", "state_district")
    for clave in claves:
        v = normalizar(a.get(clave, "") or "")
        for m in MUNICIPIOS_VALLE:
            if v == m or v.endswith(" " + m) or v.startswith(m + " ") or f"municipio de {m}" in v or f"distrito de {m}" in v:
                return m.title() if m != "medellin" else "Medellín"
    if any(a.get(k) for k in claves):
        return None          # la respuesta sí dice en qué municipio queda, y no es del Valle
    # Sin dato de municipio en la respuesta: se acepta solo si el nombre mostrado nombra un municipio del Valle.
    nombre = normalizar(r.get("display_name", "") or "")
    for m in MUNICIPIOS_VALLE:
        if re.search(rf"\b{m}\b", nombre) and "antioquia" in nombre and "rionegro" not in nombre:
            return m.title() if m != "medellin" else "Medellín"
    return None


class ServicioDistancia:
    """Punto de despacho de cada tienda + cálculo de km por calles (con caché). `http` y `espera` son inyectables."""

    def __init__(self, ruta=None, http: Optional[Callable[[str], object]] = None, espera: Callable[[float], None] = time.sleep,
                 reloj: Callable[[], float] = time.time, tiendas_validas: Optional[set[str]] = None):
        self.ruta = Path(ruta) if ruta else None
        self._http_propio = http
        self._espera, self._reloj = espera, reloj
        self.tiendas_validas = tiendas_validas
        self._candado = threading.Lock()
        self._ultima_consulta = 0.0

    # ------------------------------------------------------------ base de datos
    def _ruta(self) -> Path:
        return self.ruta or ruta_por_defecto()

    @contextmanager
    def _con(self):
        ruta = self._ruta()
        ruta.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(ruta, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            con.executescript("""
            CREATE TABLE IF NOT EXISTS puntos_tienda (tienda_id TEXT PRIMARY KEY, direccion TEXT NOT NULL, barrio TEXT NOT NULL,
                municipio TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, fuente TEXT NOT NULL, precision TEXT NOT NULL,
                usuario TEXT NOT NULL, actualizado TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS historial_puntos (id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT NOT NULL,
                usuario TEXT NOT NULL, tienda_id TEXT NOT NULL, detalle TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS cache_geo (clave TEXT PRIMARY KEY, lat REAL, lon REAL, municipio TEXT, precision TEXT,
                estado TEXT NOT NULL, ts REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS cache_ruta (clave TEXT PRIMARY KEY, km REAL NOT NULL, ts REAL NOT NULL);""")
            with con:
                yield con
        finally:
            con.close()

    # ------------------------------------------------------------ red (con límite de 1 consulta por segundo)
    def _consultar(self, url: str):
        http = self._http_propio or _http_get
        with self._candado:
            falta = 1.1 - (self._reloj() - self._ultima_consulta)
            if falta > 0 and self._ultima_consulta:
                self._espera(falta)
            self._ultima_consulta = self._reloj()
            try:
                return http(url)
            except Exception as e:  # sin internet, tiempo agotado, servicio caído, JSON inválido...
                raise ErrorUbicacion(MSG_NO_DISPONIBLE) from e

    def _buscar_nominatim(self, consulta: str, acotado: bool = True) -> list[dict]:
        """`acotado`: solo resultados dentro del rectángulo del Valle (evita que un barrio con nombre repetido, como
        «Laureles», se resuelva en otra ciudad)."""
        base = os.getenv("MOR_NOMINATIM_URL", NOMINATIM_URL)
        params = {"q": consulta, "format": "jsonv2", "addressdetails": 1, "limit": 5, "countrycodes": "co",
                  "viewbox": VIEWBOX, "bounded": int(acotado), "accept-language": "es"}
        datos = self._consultar(base + "?" + urllib.parse.urlencode(params))
        return datos if isinstance(datos, list) else []

    # ------------------------------------------------------------ ubicar un texto
    def ubicar(self, texto: str, contexto: str = "") -> Lugar:
        """Ubica una dirección, barrio o sitio. `contexto` se añade a la consulta (por ejemplo el municipio)."""
        texto = _limpiar(texto)
        if len(texto) < 3:
            raise ErrorUbicacion(MSG_NO_UBICADA)
        clave = _huella(texto + "|" + contexto)
        with self._con() as con:
            f = con.execute("SELECT * FROM cache_geo WHERE clave = ?", (clave,)).fetchone()
        if f and self._reloj() - f["ts"] < (TTL_GEO if f["estado"] != "no_encontrada" else TTL_NO_ENCONTRADA):
            if f["estado"] == "fuera":
                raise ErrorUbicacion(MSG_FUERA_VALLE)
            if f["estado"] == "no_encontrada":
                raise ErrorUbicacion(MSG_NO_UBICADA)
            if f["estado"] == "ok":
                return Lugar(f["lat"], f["lon"], f["municipio"], f["precision"])

        # Intento 1: tal cual. Intento 2: sin el número de placa colombiano ("# 43D-20"), que Nominatim casi nunca conoce.
        intentos = [f"{texto}, {contexto}" if contexto else texto]
        sin_placa = _limpiar(_NUMERO_PLACA.sub("", texto), 200).strip(" ,")
        if sin_placa and sin_placa != texto and len(sin_placa) >= 3:
            intentos.append(f"{sin_placa}, {contexto}" if contexto else sin_placa)
        consultas = [q if re.search(r"antioquia|colombia", normalizar(q)) else q + ", Antioquia, Colombia" for q in intentos]
        resultados: list[dict] = []
        for q in consultas:
            resultados = self._buscar_nominatim(q, acotado=True)
            if resultados:
                break
        if not resultados:     # nada dentro del Valle: ¿existe fuera de él, o simplemente no se encuentra?
            resultados = self._buscar_nominatim(consultas[0], acotado=False)
        if not resultados:
            self._guardar_geo(clave, "no_encontrada")
            raise ErrorUbicacion(MSG_NO_UBICADA)

        en_valle = [(r, _municipio_del_valle(r)) for r in resultados]
        en_valle = [(r, m) for r, m in en_valle if m]
        if not en_valle:
            self._guardar_geo(clave, "fuera")
            raise ErrorUbicacion(MSG_FUERA_VALLE)
        r, municipio = en_valle[0]
        try:
            lat, lon = float(r["lat"]), float(r["lon"])
        except (KeyError, TypeError, ValueError):
            raise ErrorUbicacion(MSG_NO_UBICADA)
        if not (LAT_MIN <= lat <= LAT_MAX and LON_MIN <= lon <= LON_MAX):
            self._guardar_geo(clave, "fuera")
            raise ErrorUbicacion(MSG_FUERA_VALLE)
        lugar = Lugar(round(lat, 3), round(lon, 3), municipio, _precision(r))   # ~100 m: no se guarda el punto exacto
        self._guardar_geo(clave, "ok", lugar)
        return lugar

    def _guardar_geo(self, clave: str, estado: str, lugar: Optional[Lugar] = None) -> None:
        with self._con() as con:
            con.execute("INSERT OR REPLACE INTO cache_geo VALUES (?,?,?,?,?,?,?)",
                        (clave, lugar.lat if lugar else None, lugar.lon if lugar else None,
                         lugar.municipio if lugar else None, lugar.precision if lugar else None, estado, self._reloj()))

    # ------------------------------------------------------------ ruta por calles
    def _km_por_calles(self, a: tuple[float, float], b: tuple[float, float]) -> Decimal:
        clave = f"{a[0]:.4f},{a[1]:.4f}>{b[0]:.3f},{b[1]:.3f}"
        with self._con() as con:
            f = con.execute("SELECT km, ts FROM cache_ruta WHERE clave = ?", (clave,)).fetchone()
        if f and self._reloj() - f["ts"] < TTL_RUTA:
            return _redondear_km(f["km"] * 1000)
        base = os.getenv("MOR_OSRM_URL", OSRM_URL).rstrip("/")
        datos = self._consultar(f"{base}/{a[1]},{a[0]};{b[1]},{b[0]}?overview=false&alternatives=false")
        try:
            metros = float(datos["routes"][0]["distance"])
            ok = datos.get("code") == "Ok" and metros >= 0
        except (KeyError, IndexError, TypeError, ValueError):
            ok = False
        if not ok:
            raise ErrorUbicacion(MSG_NO_DISPONIBLE)
        with self._con() as con:
            con.execute("INSERT OR REPLACE INTO cache_ruta VALUES (?,?,?)", (clave, metros / 1000, self._reloj()))
        return _redondear_km(metros)

    # ------------------------------------------------------------ punto de despacho de la tienda
    def punto_tienda(self, tienda_id: str) -> Optional[PuntoTienda]:
        with self._con() as con:
            f = con.execute("SELECT * FROM puntos_tienda WHERE tienda_id = ?", (tienda_id,)).fetchone()
        return PuntoTienda(**dict(f)) if f else None

    def guardar_punto_tienda(self, tienda_id: str, direccion: str, municipio: str, barrio: str = "",
                             lat=None, lon=None, usuario: str = "") -> PuntoTienda:
        """Registra o cambia el punto de despacho. Sin coordenadas, ubica la dirección en OpenStreetMap; con ellas
        (cuando el mapa no encuentra la dirección) usa las que dio la tienda."""
        if self.tiendas_validas is not None and tienda_id not in self.tiendas_validas:
            raise ErrorUbicacion(f"La tienda '{tienda_id}' no existe.")
        direccion, barrio, municipio = _limpiar(direccion), _limpiar(barrio, 80), _limpiar(municipio, 60)
        if len(direccion) < 5:
            raise ErrorUbicacion("Escribe la dirección completa del punto de despacho (por ejemplo: Calle 10 # 43D-20).")
        if normalizar(municipio).strip() not in MUNICIPIOS_VALLE:
            raise ErrorUbicacion("El municipio debe ser uno del Valle de Aburrá: "
                                 + ", ".join(m.title() for m in MUNICIPIOS_VALLE) + ".")
        if (lat in (None, "")) != (lon in (None, "")):
            raise ErrorUbicacion("Para usar coordenadas escribe latitud y longitud.")
        if lat not in (None, ""):
            try:
                lat, lon = float(str(lat).replace(",", ".")), float(str(lon).replace(",", "."))
            except ValueError:
                raise ErrorUbicacion("La latitud y la longitud deben ser números (por ejemplo 6.2088 y -75.5700).")
            if not (LAT_MIN <= lat <= LAT_MAX and LON_MIN <= lon <= LON_MAX):
                raise ErrorUbicacion("Esas coordenadas quedan fuera del Valle de Aburrá. Revisa que la latitud sea cercana a "
                                     "6.2 y la longitud cercana a -75.6.")
            fuente, precision = "manual", "exacta"
        else:
            contexto = ", ".join(x for x in (barrio, municipio) if x)
            try:
                lugar = self.ubicar(direccion, contexto)
            except ErrorUbicacion as e:
                if str(e) in (MSG_NO_UBICADA, MSG_MUY_GENERAL):
                    raise ErrorUbicacion("No encontré esa dirección en el mapa. Revisa cómo está escrita o ingresa la "
                                         "latitud y la longitud (en Google Maps: clic derecho sobre el punto y copia los "
                                         "números).")
                if str(e) == MSG_FUERA_VALLE:
                    raise ErrorUbicacion("Esa dirección quedó fuera del Valle de Aburrá. Revisa el municipio y la dirección.")
                raise ErrorUbicacion("No pude consultar el mapa ahora. Inténtalo de nuevo en unos minutos, o ingresa la "
                                     "latitud y la longitud.")
            if lugar.precision == "municipio":   # el mapa solo halló el municipio: no sirve como punto de despacho
                raise ErrorUbicacion("El mapa solo encontró el municipio, no la dirección. Revisa cómo está escrita o ingresa "
                                     "la latitud y la longitud (en Google Maps: clic derecho sobre el punto y copia los "
                                     "números).")
            lat, lon, fuente, precision = lugar.lat, lugar.lon, "geocodificado", lugar.precision
        punto = PuntoTienda(tienda_id, direccion, barrio, municipio.title(), round(lat, 6), round(lon, 6), fuente, precision,
                            (usuario or "").strip() or "sin nombre", _ahora())
        with self._con() as con:
            antes = con.execute("SELECT direccion, municipio FROM puntos_tienda WHERE tienda_id = ?", (tienda_id,)).fetchone()
            con.execute("INSERT OR REPLACE INTO puntos_tienda VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (punto.tienda_id, punto.direccion, punto.barrio, punto.municipio, punto.lat, punto.lon, punto.fuente,
                         punto.precision, punto.usuario, punto.actualizado))
            detalle = (f"{punto.direccion}, {punto.barrio}, {punto.municipio} ({punto.fuente}, {punto.precision})"
                       + (f" · antes: {antes['direccion']}, {antes['municipio']}" if antes else ""))
            con.execute("INSERT INTO historial_puntos (fecha, usuario, tienda_id, detalle) VALUES (?,?,?,?)",
                        (_ahora(), punto.usuario, tienda_id, detalle))
        return punto

    def historial_puntos(self, tienda_id: Optional[str] = None, limite: int = 20) -> list[dict]:
        sql, args = "SELECT fecha, usuario, tienda_id, detalle FROM historial_puntos", []
        if tienda_id:
            sql += " WHERE tienda_id = ?"; args.append(tienda_id)
        with self._con() as con:
            return [dict(f) for f in con.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limite))]

    # ------------------------------------------------------------ lo que usa Mor
    def distancia_km(self, tienda_id: str, destino: str) -> DistanciaCalculada:
        """Km por calles entre el punto de despacho de la tienda y el destino del cliente. Lanza ErrorUbicacion (con el
        mensaje que Mor debe seguir) si no se puede calcular."""
        punto = self.punto_tienda(tienda_id)
        if punto is None:
            raise ErrorUbicacion(MSG_SIN_PUNTO)
        lugar = self.ubicar(destino)
        if lugar.precision == "municipio":
            raise ErrorUbicacion(MSG_MUY_GENERAL)
        km = self._km_por_calles((punto.lat, punto.lon), (lugar.lat, lugar.lon))
        return DistanciaCalculada(km=km, precision=lugar.precision, aproximada=lugar.precision != "exacta")
