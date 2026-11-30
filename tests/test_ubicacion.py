"""Distancia por mapa (OpenStreetMap simulado): punto de despacho de la tienda, caché, errores y reglas de privacidad."""
from decimal import Decimal

import pytest

from evaluacion.osm_falso import OSMFalso
from mor import ubicacion as U
from mor.cobros import calcular_cobro, calcular_domicilio_tienda
from mor.data import TIENDAS, Almacen
from mor.ubicacion import ErrorUbicacion, ServicioDistancia

DESPACHO = "Calle 50 # 70-10"


@pytest.fixture
def osm():
    return OSMFalso()


@pytest.fixture
def servicio(tmp_path, osm):
    esperas = []
    s = ServicioDistancia(tmp_path / "u.db", http=osm, espera=esperas.append, tiendas_validas=set(TIENDAS))
    s.esperas = esperas
    return s


@pytest.fixture
def con_despacho(servicio):
    servicio.guardar_punto_tienda("seda_pecado", DESPACHO, "Medellín", "Laureles", usuario="Ana")
    return servicio


# ---------------------------------------------------------------- punto de despacho
def test_el_tienda_registra_su_punto_de_despacho_con_la_direccion(servicio):
    p = servicio.guardar_punto_tienda("seda_pecado", DESPACHO, "medellín", "Laureles", usuario="Ana")
    assert (p.municipio, p.fuente, p.precision, p.usuario) == ("Medellín", "geocodificado", "exacta", "Ana")
    assert 6.0 < p.lat < 6.5 and -75.8 < p.lon < -75.2
    assert servicio.punto_tienda("seda_pecado") == p
    assert servicio.punto_tienda("otra_tienda") is None


def test_si_el_mapa_no_la_encuentra_el_tienda_puede_dar_las_coordenadas(servicio):
    with pytest.raises(ErrorUbicacion, match="solo encontró el municipio"):
        servicio.guardar_punto_tienda("seda_pecado", "Carrera 99 # 99-99 inventada", "Medellín")
    p = servicio.guardar_punto_tienda("seda_pecado", "Carrera 99 # 99-99 inventada", "Medellín", lat="6,2500", lon="-75.5800")
    assert (p.fuente, p.lat, p.lon) == ("manual", 6.25, -75.58)


@pytest.mark.parametrize("campos,mensaje", [
    (dict(direccion="x", municipio="Medellín"), "dirección completa"),
    (dict(direccion=DESPACHO, municipio="Rionegro"), "Valle de Aburrá"),
    (dict(direccion=DESPACHO, municipio="Medellín", lat="6.2"), "latitud y longitud"),
    (dict(direccion=DESPACHO, municipio="Medellín", lat="abc", lon="-75.5"), "números"),
    (dict(direccion=DESPACHO, municipio="Medellín", lat="4.6", lon="-74.1"), "fuera del Valle"),
    (dict(direccion="Parque principal de Rionegro", municipio="Medellín"), "fuera del Valle"),
])
def test_rechaza_datos_invalidos_del_punto_de_despacho(servicio, campos, mensaje):
    with pytest.raises(ErrorUbicacion, match=mensaje):
        servicio.guardar_punto_tienda("seda_pecado", **campos)


def test_tienda_inexistente_y_historial_de_cambios(servicio):
    with pytest.raises(ErrorUbicacion, match="no existe"):
        servicio.guardar_punto_tienda("tienda_inexistente", DESPACHO, "Medellín")
    servicio.guardar_punto_tienda("seda_pecado", DESPACHO, "Medellín", "Laureles", usuario="Ana")
    servicio.guardar_punto_tienda("seda_pecado", "Carrera 43A # 1 Sur-50", "Medellín", "El Poblado", usuario="Luis")
    h = servicio.historial_puntos("seda_pecado")
    assert [x["usuario"] for x in h] == ["Luis", "Ana"] and "antes" in h[0]["detalle"]


# ---------------------------------------------------------------- distancia
def test_calcula_los_km_por_calles_y_los_redondea_a_un_decimal(con_despacho):
    d = con_despacho.distancia_km("seda_pecado", "Laureles")
    assert d.km == Decimal("4.2") and d.precision == "barrio" and d.aproximada
    exacta = con_despacho.distancia_km("seda_pecado", "Carrera 43A # 1 Sur-50, El Poblado")
    assert exacta.km == Decimal("9.7") and exacta.precision == "exacta" and not exacta.aproximada


def test_un_numero_de_placa_que_el_mapa_no_conoce_se_resuelve_por_la_calle(con_despacho):
    d = con_despacho.distancia_km("seda_pecado", "Calle 12 Sur # 38-45")
    assert d.precision == "calle" and d.km > 0


def test_sin_punto_de_despacho_no_hay_distancia(servicio):
    with pytest.raises(ErrorUbicacion, match="punto de despacho"):
        servicio.distancia_km("seda_pecado", "Laureles")


@pytest.mark.parametrize("destino,mensaje", [
    ("Rionegro", "fuera del Valle de Aburrá"),
    ("Medellín", "Solo se ubicó el municipio"),
    ("una dirección que no existe", "No pude ubicar"),
    ("  ", "No pude ubicar"),
])
def test_destinos_que_no_se_pueden_usar_dan_un_mensaje_para_mor(con_despacho, destino, mensaje):
    with pytest.raises(ErrorUbicacion, match=mensaje):
        con_despacho.distancia_km("seda_pecado", destino)


def test_si_openstreetmap_no_responde_no_se_estima(con_despacho, osm):
    osm.caido = True
    with pytest.raises(ErrorUbicacion, match="No pude calcular la distancia"):
        con_despacho.distancia_km("seda_pecado", "Las Vegas, Envigado")


def test_el_mapa_responde_basura_no_rompe_nada(tmp_path):
    s = ServicioDistancia(tmp_path / "u.db", http=lambda url: {"inesperado": True}, espera=lambda x: None)
    s.guardar_punto_tienda("seda_pecado", DESPACHO, "Medellín", lat=6.26, lon=-75.59)
    with pytest.raises(ErrorUbicacion):
        s.distancia_km("seda_pecado", "Laureles")


# ---------------------------------------------------------------- caché, ritmo y privacidad
def test_la_misma_direccion_no_se_vuelve_a_consultar(con_despacho, osm):
    con_despacho.distancia_km("seda_pecado", "Laureles")
    antes = len(osm.consultas)
    for texto in ("Laureles", "  LAURELES ", "laureles"):
        assert con_despacho.distancia_km("seda_pecado", texto).km == Decimal("4.2")
    assert len(osm.consultas) == antes


def test_tambien_se_recuerda_lo_que_no_se_encontro_o_queda_fuera(con_despacho, osm):
    for _ in range(2):
        with pytest.raises(ErrorUbicacion):
            con_despacho.distancia_km("seda_pecado", "Rionegro")
    consultas_rionegro = [u for u in osm.consultas if "ionegro" in u]
    assert len(consultas_rionegro) == 1


def test_respeta_una_consulta_por_segundo_a_openstreetmap(tmp_path, osm):
    t = [100.0]
    esperas = []
    s = ServicioDistancia(tmp_path / "u.db", http=osm, espera=lambda x: (esperas.append(x), t.__setitem__(0, t[0] + x)),
                          reloj=lambda: t[0])
    s.guardar_punto_tienda("seda_pecado", DESPACHO, "Medellín", "Laureles")
    s.distancia_km("seda_pecado", "Laureles")
    assert esperas and all(0 < x <= 1.1 for x in esperas)


def test_la_direccion_del_cliente_no_queda_guardada_en_claro(con_despacho, tmp_path):
    con_despacho.distancia_km("seda_pecado", "Carrera 43A # 1 Sur-50, El Poblado")
    contenido = (tmp_path / "u.db").read_bytes().lower()
    # (se buscan palabras que no pueden salir de un hash hexadecimal: "43a" sí podía, y la prueba fallaba al azar)
    assert b"poblado" not in contenido and b"carrera" not in contenido and b"sur-50" not in contenido
    import sqlite3
    filas = sqlite3.connect(tmp_path / "u.db").execute("SELECT clave, lat, lon FROM cache_geo").fetchall()
    assert filas and all(len(c) == 64 and round(la, 3) == la and round(lo, 3) == lo for c, la, lo in filas)


def test_la_consulta_a_openstreetmap_lleva_solo_la_direccion_y_se_identifica(con_despacho, osm, monkeypatch):
    monkeypatch.setenv("MOR_OSM_CONTACTO", "equipo@sedaypecado.example")
    assert "equipo@sedaypecado.example" in U._cabeceras()["User-Agent"] and "SedaPecado-Mor" in U._cabeceras()["User-Agent"]
    con_despacho.distancia_km("seda_pecado", "Las Vegas, Envigado")
    ultima = [u for u in osm.consultas if "nominatim" in u][-1]
    assert "countrycodes=co" in ultima and "q=Las+Vegas" in ultima


def test_se_puede_apuntar_a_servidores_propios(con_despacho, osm, monkeypatch):
    monkeypatch.setenv("MOR_NOMINATIM_URL", "http://nominatim.interno/search")
    monkeypatch.setenv("MOR_OSRM_URL", "http://osrm.interno/route/v1/driving")
    con_despacho.distancia_km("seda_pecado", "La América")
    assert any(u.startswith("http://nominatim.interno/search") for u in osm.consultas)
    assert any(u.startswith("http://osrm.interno/route/v1/driving/") for u in osm.consultas)


# ---------------------------------------------------------------- integración con tarifas y herramientas
def test_los_km_calculados_entran_a_la_zona_y_a_la_tarifa(con_despacho):
    repo = Almacen().reglas.repo()
    d = calcular_domicilio_tienda(repo, "seda_pecado", "Laureles", ticket_cop=60_000, resolver_km=con_despacho.distancia_km)
    assert (d["zona"], d["km"], d["tarifa_total_cop"]) == ("B", 4.2, 10_500)
    assert d["distancia"] == {"metodo": "calculada", "precision": "barrio", "aproximada": True}
    lejos = calcular_domicilio_tienda(repo, "seda_pecado", "Carrera 43A # 1 Sur-50", ticket_cop=60_000,
                                      resolver_km=con_despacho.distancia_km)
    assert (lejos["zona"], lejos["km"], lejos["tarifa_total_cop"]) == ("D", 9.7, 13_900 + 2 * 1_400)  # 2 km adicionales


def test_la_tabla_de_distancias_verificadas_tiene_prioridad_sobre_el_mapa(con_despacho, osm):
    from mor import data
    data.DISTANCIAS_KM["seda_pecado"]["Laureles"] = 2.0
    try:
        d = calcular_domicilio_tienda(Almacen().reglas.repo(), "seda_pecado", "Laureles", ticket_cop=60_000,
                                      resolver_km=con_despacho.distancia_km)
    finally:
        data.DISTANCIAS_KM["seda_pecado"].pop("Laureles")
    assert (d["zona"], d["km"], d["distancia"]["metodo"]) == ("A", 2.0, "tabla")
    assert not [u for u in osm.consultas if "route" in u and "Laureles" in u]


def test_sin_resolver_el_comportamiento_anterior_se_mantiene():
    with pytest.raises(ValueError, match="(?i)no tengo verificada"):
        calcular_domicilio_tienda(Almacen().reglas.repo(), "seda_pecado", "Laureles", ticket_cop=60_000)


def test_el_cobro_marca_pendiente_si_la_direccion_esta_fuera_del_valle(con_despacho):
    a = Almacen()
    c = calcular_cobro(a.reglas.repo(), a.catalogo, [{"producto_id": "PRB-001"}], "Rionegro", resolver_km=con_despacho.distancia_km)
    assert "fuera del Valle de Aburrá" in c.domicilio_pendiente and c.total_cliente_cop is None


def test_mor_calcula_la_distancia_desde_las_herramientas(con_despacho):
    from mor.tools import crear_herramientas
    a = Almacen(ubicacion=con_despacho)
    h = {f.__name__: f for f in crear_herramientas(a, "c1")}
    r = h["calcular_domicilio"]("seda_pecado", "Laureles", 60_000)
    assert (r["zona"], r["distancia_km"], r["tarifa_total_cop"]) == ("B", 4.2, 10_500) and "distancia_aproximada" in r
    t = h["calcular_total"]([{"producto_id": "PRB-001", "cantidad": 1}], "Carrera 43A # 1 Sur-50, El Poblado")
    det = t["domicilio"]["detalle"][0]
    assert (det["zona"], det["distancia_km"]) == ("D", 9.7) and "distancia_aproximada" not in det
    assert t["total_cliente_cop"] == 60_000 + t["domicilio"]["paga_cliente_cop"]
    with pytest.raises(ValueError, match="fuera del Valle"):
        h["calcular_total"]([{"producto_id": "PRB-001"}], "Rionegro")


def test_el_total_con_un_barrio_calculado_pide_la_direccion_completa(con_despacho):
    from mor.tools import crear_herramientas
    h = {f.__name__: f for f in crear_herramientas(Almacen(ubicacion=con_despacho), "c1")}
    det = h["calcular_total"]([{"producto_id": "PRB-001"}], "Laureles")["domicilio"]["detalle"][0]
    assert det["distancia_km"] == 4.2 and "dirección completa" in det["distancia_aproximada"]


# ---------------------------------------------------------------- línea de comandos y formulario web
def test_cli_registra_y_prueba_el_despacho(con_despacho, capsys):
    from mor import tienda_admin
    assert tienda_admin.main(["ver", "--tienda", "seda_pecado"], con_despacho) == 0
    assert "Calle 50 # 70-10" in capsys.readouterr().out
    assert tienda_admin.main(["probar", "--tienda", "seda_pecado", "--destino", "Laureles"], con_despacho) == 0
    salida = capsys.readouterr().out
    assert "4.2 km (aproximada)" in salida and "zona B" in salida and "$10.500" in salida
    assert tienda_admin.main(["probar", "--tienda", "seda_pecado", "--destino", "Rionegro"], con_despacho) == 1
    assert "fuera del Valle de Aburrá" in capsys.readouterr().out
    assert tienda_admin.main(["historial", "--tienda", "seda_pecado"], con_despacho) == 0
    assert "Ana" in capsys.readouterr().out


def test_cli_despacho_y_errores_claros(servicio, capsys):
    from mor import tienda_admin
    assert tienda_admin.main(["ver", "--tienda", "seda_pecado"], servicio) == 1
    assert tienda_admin.main(["probar", "--tienda", "seda_pecado", "--destino", "Laureles"], servicio) == 1
    assert "punto de despacho" in capsys.readouterr().out
    assert tienda_admin.main(["despacho", "--tienda", "seda_pecado", "--direccion", DESPACHO, "--municipio", "Bogotá"], servicio) == 1
    assert "Valle de Aburrá" in capsys.readouterr().out
    assert tienda_admin.main(["despacho", "--tienda", "seda_pecado", "--direccion", DESPACHO, "--municipio", "Medellín",
                              "--barrio", "Laureles"], servicio) == 0


@pytest.fixture
def servidor_web(con_despacho):
    import threading
    from mor.catalogo import Catalogo
    from mor.catalogo_web import crear_servidor
    from mor.data import PREFIJOS_PRODUCTO, PRODUCTOS_FIJOS
    cat = Catalogo(tiendas_validas=set(TIENDAS), fijos=PRODUCTOS_FIJOS, prefijos=PREFIJOS_PRODUCTO)
    srv = crear_servidor(cat, "seda_pecado", "clave123", puerto=0, ubicacion=con_despacho)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", con_despacho
    srv.shutdown(); srv.server_close()


def _pedir(url, datos=None):
    import urllib.error, urllib.parse, urllib.request
    from base64 import b64encode
    req = urllib.request.Request(url, data=urllib.parse.urlencode(datos).encode() if datos is not None else None)
    req.add_header("Authorization", "Basic " + b64encode(b"Ana:clave123").decode())
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def _token(url):
    import re
    return re.search(r"name='t' value='([0-9a-f]+)'", _pedir(url + "/despacho")[1]).group(1)


def test_web_muestra_el_punto_de_despacho_y_enlaza_las_dos_paginas(servidor_web):
    url, _ = servidor_web
    codigo, pagina = _pedir(url + "/despacho")
    assert codigo == 200 and "Calle 50 # 70-10" in pagina and "openstreetmap.org" in pagina
    assert "href='/despacho'" in pagina and "href='/'" in pagina


def test_web_el_tienda_cambia_su_punto_y_se_registra_quien_lo_hizo(servidor_web):
    url, srv = servidor_web
    codigo, pagina = _pedir(url + "/despacho", {"t": _token(url), "direccion": "Carrera 43A # 1 Sur-50", "barrio": "El Poblado",
                                               "municipio": "Medellín"})
    assert codigo == 200 and "Listo: despachas desde Carrera 43A" in pagina
    assert srv.punto_tienda("seda_pecado").direccion == "Carrera 43A # 1 Sur-50" and srv.historial_puntos()[0]["usuario"] == "Ana"


def test_web_explica_en_claro_si_la_direccion_no_se_encuentra(servidor_web):
    url, srv = servidor_web
    codigo, pagina = _pedir(url + "/despacho", {"t": _token(url), "direccion": "Dirección que no existe 123", "barrio": "",
                                               "municipio": "Bello"})
    assert codigo == 400 and ("No encontré esa dirección" in pagina or "solo encontró el municipio" in pagina)
    assert srv.punto_tienda("seda_pecado").direccion == DESPACHO       # no se pierde el punto anterior


def test_web_prueba_una_direccion_sin_mostrar_pagos_internos(servidor_web):
    url, _ = servidor_web
    codigo, pagina = _pedir(url + "/despacho/probar", {"t": _token(url), "destino": "Laureles"})
    assert codigo == 200 and "A 4.2 km" in pagina and "zona B" in pagina and "$10.500" in pagina
    assert "domiciliario" not in pagina.lower() and "comisi" not in pagina.lower()
    codigo, pagina = _pedir(url + "/despacho/probar", {"t": _token(url), "destino": "Rionegro"})
    assert codigo == 400 and "fuera del Valle de Aburrá" in pagina


def test_web_despacho_exige_token_y_escapa_html(servidor_web):
    url, _ = servidor_web
    assert _pedir(url + "/despacho", {"t": "falso", "direccion": "x" * 10, "municipio": "Medellín"})[0] == 400
    _, pagina = _pedir(url + "/despacho/probar", {"t": _token(url), "destino": "<script>alert(1)</script>"})
    assert "<script>alert(1)" not in pagina


def test_primero_busca_dentro_del_valle_y_solo_despues_fuera_de_el(con_despacho, osm):
    con_despacho.distancia_km("seda_pecado", "Laureles")
    assert "bounded=1" in osm.consultas[-2]                    # búsqueda acotada al Valle
    with pytest.raises(ErrorUbicacion, match="No pude ubicar"):
        con_despacho.distancia_km("seda_pecado", "una calle inventada")
    ultimas = [u for u in osm.consultas if "inventada" in u]
    assert [("bounded=1" in u) for u in ultimas] == [True, False]   # acotada y luego sin acotar


def test_lo_que_no_se_encontro_se_vuelve_a_intentar_al_dia_siguiente(tmp_path, osm):
    t = [1000.0]
    s = ServicioDistancia(tmp_path / "u.db", http=osm, espera=lambda x: None, reloj=lambda: t[0])
    s.guardar_punto_tienda("seda_pecado", DESPACHO, "Medellín", lat=6.264, lon=-75.593)
    with pytest.raises(ErrorUbicacion):
        s.distancia_km("seda_pecado", "barrio nuevo")
    antes = len(osm.consultas)
    with pytest.raises(ErrorUbicacion):
        s.distancia_km("seda_pecado", "barrio nuevo")
    assert len(osm.consultas) == antes                          # mismo día: no insiste
    t[0] += 86400 + 1
    osm.lugares["barrio nuevo"] = (6.25, -75.58, "suburb", "Medellín", {"suburb": "Barrio Nuevo"})
    assert s.distancia_km("seda_pecado", "barrio nuevo").km > 0  # al día siguiente ya lo encuentra
