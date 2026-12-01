"""Catálogo que la tienda alimenta a mano: validaciones, historial, visibilidad, importación y formulario web."""
import threading
import urllib.error
import urllib.parse
import urllib.request
from base64 import b64encode

import pytest

from mor import catalogo_admin
from mor.catalogo import Catalogo, ErrorCatalogo
from mor.catalogo_web import crear_servidor
from mor.data import TIENDAS, PREFIJOS_PRODUCTO, PRODUCTOS_FIJOS, Almacen
from mor.tools import crear_herramientas
from tests.ayuda import cotizar


@pytest.fixture
def vacio(tmp_path):
    """Un catálogo sin productos: así empieza Seda & Pecado."""
    return Catalogo(tmp_path / "nuevo.db", set(TIENDAS), PRODUCTOS_FIJOS, PREFIJOS_PRODUCTO)


def test_el_catalogo_nace_vacio(vacio):
    assert vacio.productos() == []
    assert vacio.productos("seda_pecado") == []


def test_agregar_asigna_codigo_por_tienda_y_guarda_historial(vacio):
    a = vacio.agregar("seda_pecado", "Arroz", "$4.500", unidad="500 g", usuario="Ana")
    b = vacio.agregar("seda_pecado", "Panela", 3_800, usuario="Ana")
    assert (a.producto_id, b.producto_id) == ("SYP-001", "SYP-002") and a.precio_cop == 4_500
    h = vacio.historial()
    assert h[0]["accion"] == "agregado" and h[0]["usuario"] == "Ana" and "Panela" in h[0]["detalle"]


@pytest.mark.parametrize("campos,mensaje", [
    ({"nombre": "", "precio_cop": 100}, "Falta el campo 'nombre'"),
    ({"nombre": "x", "precio_cop": 100}, "muy corto"),
    ({"nombre": "Arroz", "precio_cop": ""}, "Falta el precio"),
    ({"nombre": "Arroz", "precio_cop": "mucho"}, "no es un número"),
    ({"nombre": "Arroz", "precio_cop": 0}, "debe estar entre"),
    ({"nombre": "Arroz", "precio_cop": -5}, "debe estar entre"),
    ({"nombre": "Arroz", "precio_cop": 12.5}, "sin centavos"),
    ({"nombre": "Arroz", "precio_cop": 100, "perfil_ideal": "mayorista"}, "perfil_ideal"),
    ({"nombre": "A" * 130, "precio_cop": 100}, "muy largo"),
])
def test_datos_invalidos_se_rechazan_con_mensaje_claro(vacio, campos, mensaje):
    with pytest.raises(ErrorCatalogo, match=mensaje):
        vacio.agregar("seda_pecado", **campos)
    assert vacio.productos("seda_pecado") == []


def test_tienda_inexistente_o_retirado(vacio):
    with pytest.raises(ErrorCatalogo, match="no existe"):
        vacio.agregar("tienda_inexistente", "Cable", 5_000)


def test_no_permite_duplicar_el_nombre_aunque_cambien_tildes_o_mayusculas(vacio):
    vacio.agregar("seda_pecado", "Café molido", 9_000)
    with pytest.raises(ErrorCatalogo, match="Ya existe"):
        vacio.agregar("seda_pecado", "CAFE  MOLIDO", 9_500)


def test_el_precio_acepta_formatos_colombianos(vacio):
    assert vacio.agregar("seda_pecado", "Uno", "12.500").precio_cop == 12_500
    assert vacio.agregar("seda_pecado", "Dos", "$ 1.200.000").precio_cop == 1_200_000
    assert vacio.agregar("seda_pecado", "Tres", 7_000.0).precio_cop == 7_000


def test_editar_registra_que_cambio_y_valida(vacio):
    p = vacio.agregar("seda_pecado", "Arroz", 4_500, usuario="Ana")
    p2 = vacio.actualizar(p.producto_id, "Luis", precio_cop="4.800", unidad="1 kg")
    assert (p2.precio_cop, p2.unidad) == (4_800, "1 kg")
    h = vacio.historial(p.producto_id)[0]
    assert h["usuario"] == "Luis" and "4500 → 4800" in h["detalle"]
    with pytest.raises(ErrorCatalogo):
        vacio.actualizar(p.producto_id, "Luis", precio_cop=-1)
    with pytest.raises(ErrorCatalogo, match="No se puede cambiar"):
        vacio.actualizar(p.producto_id, "Luis", tienda_id="otra_tienda")
    assert vacio.obtener(p.producto_id).precio_cop == 4_800


def test_editar_sin_cambios_no_ensucia_el_historial(vacio):
    p = vacio.agregar("seda_pecado", "Arroz", 4_500)
    antes = len(vacio.historial())
    vacio.actualizar(p.producto_id, "Ana", precio_cop=4_500)
    assert len(vacio.historial()) == antes


def test_ocultar_saca_el_producto_de_mor_y_mostrar_lo_devuelve(vacio):
    p = vacio.agregar("seda_pecado", "Arroz", 4_500)
    vacio.ocultar(p.producto_id, "Ana")
    assert vacio.obtener(p.producto_id) is None and vacio.productos("seda_pecado") == []
    assert vacio.obtener(p.producto_id, incluir_ocultos=True) is not None
    vacio.mostrar(p.producto_id, "Ana")
    assert [x.producto_id for x in vacio.productos("seda_pecado")] == [p.producto_id]


def test_los_textos_se_limpian_de_caracteres_de_control(vacio):
    p = vacio.agregar("seda_pecado", "Arroz\x00\x07  extra", 4_500, descripcion="línea1\n\n  línea2\x1b")
    assert p.nombre == "Arroz extra" and p.descripcion == "línea1 línea2"


# ---------------- importación
def test_importar_csv_agrega_actualiza_y_reporta_errores_por_fila(vacio, tmp_path):
    vacio.agregar("seda_pecado", "Arroz", 4_500)
    f = tmp_path / "productos.csv"
    f.write_text("nombre;precio_cop;unidad;beneficios\nArroz;4.900;500 g;rinde mucho\nPanela;3800;1 unidad;\n;100;;\nSal;mucho;;\n",
                 encoding="utf-8")
    r = vacio.importar_archivo("seda_pecado", f, "Ana")
    assert (r["agregados"], r["actualizados"]) == (1, 1)
    assert len(r["errores"]) == 2 and r["errores"][0].startswith("Fila 4") and r["errores"][1].startswith("Fila 5")
    assert {p.nombre: p.precio_cop for p in vacio.productos("seda_pecado")} == {"Arroz": 4_900, "Panela": 3_800}


def test_importar_excel_y_columnas_faltantes(vacio, tmp_path):
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["Nombre", "Precio_COP", "Categoria"]); ws.append(["Jabón de barra", 2500, "aseo"]); ws.append([None, None, None])
    wb.save(tmp_path / "p.xlsx")
    assert vacio.importar_archivo("seda_pecado", tmp_path / "p.xlsx")["agregados"] == 1
    (tmp_path / "malo.csv").write_text("producto,valor\nA,1\n", encoding="utf-8")
    with pytest.raises(ErrorCatalogo, match="faltan las columnas"):
        vacio.importar_archivo("seda_pecado", tmp_path / "malo.csv")
    with pytest.raises(ErrorCatalogo, match="csv o .xlsx"):
        vacio.importar_archivo("seda_pecado", tmp_path / "x.pdf")


def test_exportar_guarda_los_ocultos_tambien(vacio, tmp_path):
    a = vacio.agregar("seda_pecado", "Arroz", 4_500); vacio.agregar("seda_pecado", "Panela", 3_800)
    vacio.ocultar(a.producto_id)
    assert vacio.exportar(tmp_path / "r.csv", "seda_pecado") == 2
    texto = (tmp_path / "r.csv").read_text(encoding="utf-8-sig")
    assert "SYP-001,no" in texto and "SYP-002,si" in texto


# ---------------- Mor lee lo que la tienda carga, en vivo
def test_mor_ve_los_cambios_del_tienda_sin_reiniciar(vacio):
    almacen = Almacen(catalogo=vacio)
    h = {f.__name__: f for f in crear_herramientas(almacen, "c1")}
    assert h["consultar_catalogo"]("arroz")[0]["resultado"] == "sin_coincidencias"
    p = vacio.agregar("seda_pecado", "Arroz blanco", 4_500, unidad="500 g")
    r = h["consultar_catalogo"]("arroz")
    assert r[0]["producto_id"] == p.producto_id and r[0]["precio_cop"] == 4_500 and r[0]["tienda"] == "Seda & Pecado"
    vacio.actualizar(p.producto_id, "Ana", precio_cop=5_000)
    assert h["consultar_catalogo"]("arroz")[0]["precio_cop"] == 5_000
    vacio.ocultar(p.producto_id, "Ana")
    assert h["consultar_catalogo"]("arroz")[0]["resultado"] == "sin_coincidencias"


def test_una_cotizacion_usa_el_precio_vigente_del_catalogo(vacio, monkeypatch):
    from mor.data import DISTANCIAS_KM
    monkeypatch.setitem(DISTANCIAS_KM, "seda_pecado", {"sector demo": 3})
    almacen = Almacen(catalogo=vacio)
    h = {f.__name__: f for f in crear_herramientas(almacen, "c1")}
    p = vacio.agregar("seda_pecado", "Arroz blanco", 4_500)
    ses = almacen.sesion("c1")
    ses.confirmacion_vigente = ses.consentimiento = True
    cot = cotizar(h, ses, [{"producto_id": p.producto_id, "cantidad": 3}], direccion_entrega="Sector Demo",
                                  titular="Ana Pérez", telefono_contacto="3001234567", metodo_pago="transferencia")
    assert cot["subtotal_cop"] == 13_500


# ---------------- línea de comandos
def test_cli_agregar_listar_editar_ocultar(vacio, monkeypatch, capsys):
    monkeypatch.setattr(catalogo_admin, "_catalogo", lambda: vacio)
    assert catalogo_admin.main(["agregar", "--tienda", "seda_pecado", "--nombre", "Arroz", "--precio", "4500"]) == 0
    assert catalogo_admin.main(["editar", "SYP-001", "--precio", "4800"]) == 0
    assert catalogo_admin.main(["editar", "SYP-001", "--precio", "gratis"]) == 1
    assert catalogo_admin.main(["ocultar", "SYP-001"]) == 0
    capsys.readouterr()
    assert catalogo_admin.main(["listar", "--tienda", "seda_pecado", "--todos"]) == 0
    out = capsys.readouterr().out
    assert "$4.800" in out and "[oculto]" in out and "1 producto(s)" in out


# ---------------- formulario web
@pytest.fixture
def servidor(vacio):
    srv = crear_servidor(vacio, "seda_pecado", "clave123", puerto=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", vacio
    srv.shutdown(); srv.server_close()


def _pedir(url, datos=None, usuario="Ana", clave="clave123"):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(datos).encode() if datos is not None else None)
    if usuario is not None:
        req.add_header("Authorization", "Basic " + b64encode(f"{usuario}:{clave}".encode()).decode())
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def _token(url):
    import re
    return re.search(r"name='t' value='([0-9a-f]+)'", _pedir(url)[1]).group(1)


def test_web_exige_nombre_y_codigo_de_acceso(servidor):
    url, _ = servidor
    assert _pedir(url, usuario=None)[0] == 401
    assert _pedir(url, clave="otra")[0] == 401
    assert _pedir(url)[0] == 200


def test_web_el_tienda_agrega_un_producto_y_queda_su_nombre_en_el_historial(servidor):
    url, cat = servidor
    codigo, pagina = _pedir(url + "/agregar", {"t": _token(url), "nombre": "Arroz blanco", "precio_cop": "4500", "unidad": "500 g", "descripcion": "Arroz de grano largo", "marca": "Doña Pepa", "grupo": "arroz 500 g"})
    assert codigo == 200 and "SYP-001" in pagina and "Arroz blanco" in pagina
    assert cat.obtener("SYP-001").precio_cop == 4_500 and cat.historial()[0]["usuario"] == "Ana"
    assert (cat.obtener("SYP-001").marca, cat.obtener("SYP-001").grupo) == ("Doña Pepa", "arroz 500 g")


def test_web_exige_descripcion_para_que_mor_pueda_defender_el_precio(servidor):
    url, cat = servidor
    codigo, pagina = _pedir(url + "/agregar", {"t": _token(url), "nombre": "Arroz", "precio_cop": "4500"})
    assert codigo == 400 and "descripción" in pagina and cat.productos("seda_pecado") == []


def test_web_muestra_el_error_en_claro_y_no_guarda(servidor):
    url, cat = servidor
    codigo, pagina = _pedir(url + "/agregar", {"t": _token(url), "nombre": "Arroz", "precio_cop": "gratis", "descripcion": "Arroz de grano largo"})
    assert codigo == 400 and "no es un número" in pagina and cat.productos("seda_pecado") == []


def test_web_rechaza_un_formulario_sin_el_token_de_seguridad(servidor):
    url, cat = servidor
    codigo, _ = _pedir(url + "/agregar", {"t": "falso", "nombre": "Arroz", "precio_cop": "4500"})
    assert codigo == 400 and cat.productos("seda_pecado") == []


def test_web_editar_ocultar_y_mostrar(servidor):
    url, cat = servidor
    t = _token(url)
    _pedir(url + "/agregar", {"t": t, "nombre": "Arroz", "precio_cop": "4500", "descripcion": "Arroz de grano largo"})
    _pedir(url + "/editar", {"t": t, "id": "SYP-001", "nombre": "Arroz", "precio_cop": "4900", "descripcion": "Arroz de grano largo"})
    assert cat.obtener("SYP-001").precio_cop == 4_900
    _pedir(url + "/visibilidad", {"t": t, "id": "SYP-001", "accion": "ocultar"})
    assert cat.obtener("SYP-001") is None
    _pedir(url + "/visibilidad", {"t": t, "id": "SYP-001", "accion": "mostrar"})
    assert cat.obtener("SYP-001") is not None


def test_web_escapa_el_html_que_escriba_el_usuario(servidor):
    url, _ = servidor
    _, pagina = _pedir(url + "/agregar", {"t": _token(url), "nombre": "<script>alert(1)</script>", "precio_cop": "1000", "descripcion": "Arroz de grano largo"})
    assert "<script>alert(1)" not in pagina and "&lt;script&gt;" in pagina


# ---------------------------------------------------------------- alternativas (mismo grupo) y migración
def _con_aceites(vacio):
    vacio.agregar("seda_pecado", "Aceite Sensia", 50_250, marca="Sensia", grupo="Aceite de masaje 3 L", unidad="3 litros")
    vacio.agregar("seda_pecado", "Aceite Brisa", 27_990, marca="Brisa", grupo="aceite de masaje 3 l", unidad="3 litros")
    vacio.agregar("seda_pecado", "Aceite Premium", 61_000, marca="Premium", grupo="aceite de masaje 3 L")
    vacio.agregar("seda_pecado", "Arroz", 4_500, grupo="arroz")
    return vacio


def test_alternativas_son_los_productos_del_mismo_grupo_de_menor_a_mayor_precio(vacio):
    cat = _con_aceites(vacio)
    base = cat.obtener("SYP-001")
    assert [a.marca for a in cat.alternativas(base)] == ["Brisa", "Premium"]   # ignora mayúsculas del grupo
    assert cat.alternativas(cat.obtener("SYP-004")) == []                        # el arroz está solo en su grupo


def test_un_producto_oculto_no_se_ofrece_como_alternativa(vacio):
    cat = _con_aceites(vacio)
    cat.ocultar("SYP-002")
    assert [a.marca for a in cat.alternativas(cat.obtener("SYP-001"))] == ["Premium"]


def test_sin_grupo_no_hay_alternativas(vacio):
    vacio.agregar("seda_pecado", "Jabón", 3_000)
    vacio.agregar("seda_pecado", "Jabón de barra", 2_000)
    assert vacio.alternativas(vacio.obtener("SYP-001")) == []


def test_lista_los_productos_que_no_tienen_descripcion(vacio):
    vacio.agregar("seda_pecado", "Jabón", 3_000)
    vacio.agregar("seda_pecado", "Arroz", 4_500, descripcion="Grano largo")
    assert [p.nombre for p in vacio.sin_descripcion("seda_pecado")] == ["Jabón"]


def test_una_base_de_la_version_anterior_se_actualiza_sola(tmp_path):
    import sqlite3
    ruta = tmp_path / "vieja.db"
    con = sqlite3.connect(ruta)
    con.executescript("""CREATE TABLE productos (producto_id TEXT PRIMARY KEY, tienda_id TEXT NOT NULL, nombre TEXT NOT NULL,
        categoria TEXT NOT NULL DEFAULT '', unidad TEXT NOT NULL DEFAULT '', descripcion TEXT NOT NULL DEFAULT '',
        beneficios TEXT NOT NULL DEFAULT '[]', condiciones TEXT NOT NULL DEFAULT '', perfil_ideal TEXT NOT NULL DEFAULT 'ambos',
        precio_cop INTEGER NOT NULL, activo INTEGER NOT NULL DEFAULT 1, creado TEXT NOT NULL, actualizado TEXT NOT NULL);
        INSERT INTO productos VALUES ('SYP-001','seda_pecado','Arroz','','','','[]','','ambos',4500,1,'2026-01-01','2026-01-01');""")
    con.commit(); con.close()
    cat = Catalogo(ruta=ruta, tiendas_validas=set(TIENDAS), prefijos=PREFIJOS_PRODUCTO)
    p = cat.obtener("SYP-001")
    assert (p.nombre, p.marca, p.grupo) == ("Arroz", "", "")
    cat.actualizar("SYP-001", "Ana", marca="Doña Pepa", grupo="arroz")
    assert cat.obtener("SYP-001").grupo == "arroz"


def test_importar_acepta_marca_y_grupo(vacio, tmp_path):
    f = tmp_path / "p.csv"
    f.write_text("nombre,precio_cop,marca,grupo,descripcion\nAceite Sensia,50.250,Sensia,aceite 3 L,Marca conocida\n"
                 "Aceite Brisa,27.990,Brisa,aceite 3 L,Económico\n", encoding="utf-8")
    r = vacio.importar_archivo("seda_pecado", f, "Ana")
    assert r["agregados"] == 2 and r["errores"] == []
    assert [a.marca for a in vacio.alternativas(vacio.obtener("SYP-001"))] == ["Brisa"]
