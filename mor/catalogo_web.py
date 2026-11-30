"""Formulario web sencillo para que la tienda cargue y mantenga sus productos y su punto de despacho (sin saber de
programación).

    python -m mor.catalogo_admin web --tienda seda_pecado

Tiene dos páginas: «Productos» (/) y «Punto de despacho» (/despacho), donde la tienda registra desde qué dirección
despacha para que Mor pueda calcular la distancia a cada cliente. Se abre en http://127.0.0.1:8080. Pide un nombre (para el historial) y el código de acceso de la tienda, que se define con
la variable MOR_CLAVE_SEDA_PECADO; si no existe, se genera uno y se imprime al arrancar.

Seguridad: usa solo la librería estándar. Por defecto escucha únicamente en este computador (127.0.0.1). Si se publica en
internet debe ir detrás de HTTPS (por ejemplo un proxy), porque el código de acceso viaja en cada petición.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import os
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .catalogo import Catalogo, ErrorCatalogo
from .cobros import calcular_domicilio_tienda
from .data import TIENDAS
from .reglas import ReglasPublicadas
from .ubicacion import MUNICIPIOS_VALLE, ErrorUbicacion, ServicioDistancia, mensaje_para_tienda

CSS = """body{font-family:system-ui,sans-serif;margin:0;background:#f4f7fb;color:#12263f}
header{background:#0b2a4a;color:#fff;padding:16px 24px}main{max-width:980px;margin:0 auto;padding:16px 24px}
h1{margin:0;font-size:1.3rem}h2{font-size:1.1rem;margin-top:28px}
form.nuevo,table{background:#fff;border:1px solid #d5e0ee;border-radius:8px}
form.nuevo{padding:16px;display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}
label{display:flex;flex-direction:column;font-size:.85rem;gap:4px}
input,textarea,select{padding:8px;border:1px solid #9fb4cf;border-radius:6px;font:inherit}
button{background:#1e66c1;color:#fff;border:0;border-radius:6px;padding:8px 14px;font:inherit;cursor:pointer}
button.sec{background:#fff;color:#1e66c1;border:1px solid #1e66c1}
table{width:100%;border-collapse:collapse}th,td{padding:8px 10px;border-bottom:1px solid #e3ebf5;text-align:left;font-size:.9rem}
tr.oculto td{color:#7a8aa0;background:#f0f3f8}.ok{background:#e4f5ea;border:1px solid #9ad3ae;padding:10px;border-radius:6px}
.err{background:#fdeaea;border:1px solid #e3a3a3;padding:10px;border-radius:6px}small{color:#546a88}
.ancho{grid-column:1/-1}.aviso{color:#a15c00;font-weight:600}nav a{color:#cfe0f5;margin-right:16px}"""


def _fmt(n: int) -> str:
    return "$" + f"{n:,}".replace(",", ".")


class Aplicacion:
    def __init__(self, catalogo: Catalogo, tienda_id: str, clave: str, ubicacion: ServicioDistancia | None = None,
                 reglas: ReglasPublicadas | None = None):
        self.cat, self.tienda, self.clave = catalogo, tienda_id, clave
        self.ubicacion = ubicacion or ServicioDistancia(tiendas_validas=set(TIENDAS))
        self.reglas = reglas or ReglasPublicadas(tiendas_validas=set(TIENDAS))
        self.secreto = secrets.token_bytes(16)

    def token(self, usuario: str) -> str:
        return hmac.new(self.secreto, usuario.encode(), hashlib.sha256).hexdigest()[:24]

    def autenticar(self, cabecera: str):
        try:
            usuario, _, clave = base64.b64decode(cabecera.split(" ", 1)[1]).decode().partition(":")
        except Exception:
            return None
        usuario = usuario.strip()[:60]
        if usuario and hmac.compare_digest(clave.encode(), self.clave.encode()):
            return usuario
        return None

    # ------------------------------------------------------------ páginas
    def pagina(self, usuario: str, mensaje: str = "", error: str = "", editar: str = "") -> str:
        e = html.escape
        nombre = e(TIENDAS[self.tienda].nombre if self.tienda in TIENDAS else self.tienda)
        productos = self.cat.productos(self.tienda, incluir_ocultos=True)
        tok = self.token(usuario)
        filas = []
        for p in productos:
            visible = self.cat.estado(p.producto_id)
            accion = "ocultar" if visible else "mostrar"
            falta = "" if (p.descripcion or p.beneficios) else "<br><small class='aviso'>Falta la descripción</small>"
            filas.append(
                f"<tr class='{'' if visible else 'oculto'}'><td>{e(p.producto_id)}</td><td><b>{e(p.nombre)}</b><br>"
                f"<small>{e(p.marca)} {e(p.unidad)} {e(p.categoria)}</small>{falta}</td><td>{_fmt(p.precio_cop)}</td>"
                f"<td>{'Mor lo ofrece' if visible else 'Oculto (no se ofrece)'}</td><td>"
                f"<a href='/?editar={e(p.producto_id)}'><button class='sec' type='button'>Editar</button></a> "
                f"<form method='post' action='/visibilidad' style='display:inline'>"
                f"<input type='hidden' name='t' value='{tok}'><input type='hidden' name='id' value='{e(p.producto_id)}'>"
                f"<input type='hidden' name='accion' value='{accion}'><button class='sec'>{accion.capitalize()}</button></form>"
                f"</td></tr>")
        actual = next((p for p in productos if p.producto_id == editar), None)
        v = (lambda c: e(str(getattr(actual, c, "") or "")) if actual else "")
        ben = e("; ".join(actual.beneficios)) if actual else ""
        destino = "/editar" if actual else "/agregar"
        titulo = f"Editar {e(actual.producto_id)}" if actual else "Agregar un producto"
        oculto_id = f"<input type='hidden' name='id' value='{e(actual.producto_id)}'>" if actual else ""
        cuerpo = f"""<h2>{titulo}</h2>
<form class='nuevo' method='post' action='{destino}'><input type='hidden' name='t' value='{tok}'>{oculto_id}
<label>Nombre del producto *<input name='nombre' required maxlength='120' value='{v("nombre")}'></label>
<label>Precio en pesos *<input name='precio_cop' required inputmode='numeric' placeholder='Ej: 12500' value='{v("precio_cop")}'></label>
<label>Marca<input name='marca' maxlength='60' placeholder='Ej: Seda & Pecado' value='{v("marca")}'></label>
<label>Grupo (la necesidad que cubre)<input name='grupo' maxlength='80' placeholder='Ej: aceite de masaje 25 ml' value='{v("grupo")}'>
<small>Los productos con el mismo grupo son alternativas entre sí.</small></label>
<label>Presentación<input name='unidad' maxlength='60' placeholder='Ej: 125 ml, 30 ml' value='{v("unidad")}'></label>
<label>Categoría<input name='categoria' maxlength='60' placeholder='Ej: lubricantes, cuidado corporal' value='{v("categoria")}'></label>
<label class='ancho'>Descripción * <small>(Mor la usa para defender el precio: qué es y por qué conviene)</small><textarea name='descripcion' required maxlength='500' rows='2'>{v("descripcion")}</textarea></label>
<label class='ancho'>Ventajas (sepáralas con punto y coma)<input name='beneficios' value='{ben}' placeholder='Ej: rinde más; marca reconocida'></label>
<label class='ancho'>Condiciones<input name='condiciones' maxlength='300' placeholder='Ej: pedido mínimo, marcas disponibles' value='{v("condiciones")}'></label>
<div class='ancho'><button>{'Guardar cambios' if actual else 'Agregar producto'}</button>
{"<a href='/'><button class='sec' type='button'>Cancelar</button></a>" if actual else ""}</div></form>
<h2>Productos ({len(productos)})</h2>
<table><tr><th>Código</th><th>Producto</th><th>Precio</th><th>Estado</th><th></th></tr>{''.join(filas) or "<tr><td colspan=5>Aún no hay productos. Agrega el primero arriba.</td></tr>"}</table>
<p><small>«Ocultar» sirve cuando un producto se agota: Mor deja de ofrecerlo y puedes volver a mostrarlo cuando quieras.
Los cambios se ven en Mor de inmediato.</small></p>"""
        return self._marco(usuario, f"Catálogo de {nombre}", cuerpo, mensaje, error, "productos")

    def _marco(self, usuario: str, titulo: str, cuerpo: str, mensaje: str, error: str, activa: str) -> str:
        e = html.escape
        nombre = e(TIENDAS[self.tienda].nombre if self.tienda in TIENDAS else self.tienda)
        def enlace(destino, texto, clave):
            estilo = " style='font-weight:700;text-decoration:underline'" if activa == clave else ""
            return f"<a href='{destino}'{estilo}>{texto}</a>"
        return f"""<!doctype html><html lang='es'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>{e(titulo)}</title><style>{CSS}</style></head><body>
<header><h1>{nombre}</h1><nav>{enlace("/", "Productos", "productos")}{enlace("/despacho", "Punto de despacho", "despacho")}</nav>
<small style='color:#cfe0f5'>Quien ingresa: {e(usuario)}</small></header><main>
{f"<p class='ok'>{e(mensaje)}</p>" if mensaje else ""}{f"<p class='err'>{e(error)}</p>" if error else ""}
{cuerpo}</main></body></html>"""

    def pagina_despacho(self, usuario: str, mensaje: str = "", error: str = "", prueba: str = "", destino: str = "") -> str:
        e = html.escape
        tok = self.token(usuario)
        p = self.ubicacion.punto_tienda(self.tienda)
        v = (lambda c: e(str(getattr(p, c, "") or "")) if p else "")
        opciones = "".join(f"<option{' selected' if p and p.municipio.lower() == m.title().lower() else ''}>{e(m.title())}</option>"
                           for m in MUNICIPIOS_VALLE)
        actual = ""
        if p:
            mapa = f"https://www.openstreetmap.org/?mlat={p.lat}&amp;mlon={p.lon}#map=17/{p.lat}/{p.lon}"
            aviso = (" <span class='aviso'>Ubicación aproximada: confírmala en el mapa o ingresa las coordenadas.</span>"
                     if p.precision in ("barrio", "calle") and p.fuente == "geocodificado" else "")
            actual = (f"<p class='ok'>Despachas desde <b>{e(p.direccion)}</b>, {e(p.barrio)} {e(p.municipio)}. "
                      f"Ubicación {e(p.fuente)} ({p.lat}, {p.lon}) · <a href='{mapa}'>ver en el mapa</a>{aviso}</p>")
        else:
            actual = "<p class='err'>Aún no has registrado tu punto de despacho: sin él, Mor no puede calcular el costo de los domicilios.</p>"
        cuerpo = f"""<h2>Punto de despacho</h2>{actual}
<form class='nuevo' method='post' action='/despacho'><input type='hidden' name='t' value='{tok}'>
<label class='ancho'>Dirección desde donde despachas *<input name='direccion' required maxlength='200' placeholder='Ej: Calle 50 # 70-10' value='{v("direccion")}'></label>
<label>Barrio<input name='barrio' maxlength='80' placeholder='Ej: Laureles' value='{v("barrio")}'></label>
<label>Municipio *<select name='municipio' required>{opciones}</select></label>
<label>Latitud <small>(solo si el mapa no encuentra la dirección)</small><input name='lat' inputmode='decimal' placeholder='Ej: 6.2640'></label>
<label>Longitud<input name='lon' inputmode='decimal' placeholder='Ej: -75.5930'></label>
<div class='ancho'><button>Guardar y ubicar en el mapa</button></div></form>
<p><small>La dirección se ubica con OpenStreetMap. Si no la encuentra, en Google Maps haz clic derecho sobre tu local y copia los dos números de coordenadas.</small></p>
<h2>Probar una dirección de cliente</h2>
<form class='nuevo' method='post' action='/despacho/probar'><input type='hidden' name='t' value='{tok}'>
<label class='ancho'>Dirección o barrio del cliente<input name='destino' maxlength='200' placeholder='Ej: Carrera 43A # 1 Sur-50, El Poblado' value='{e(destino)}'></label>
<div class='ancho'><button class='sec'>Calcular distancia y domicilio</button></div></form>
{f"<p class='ok'>{e(prueba)}</p>" if prueba else ""}"""
        return self._marco(usuario, f"Punto de despacho · {TIENDAS[self.tienda].nombre}", cuerpo, mensaje, error, "despacho")

    # ------------------------------------------------------------ acciones
    def procesar(self, ruta: str, f: dict, usuario: str) -> tuple[str, str]:
        """Devuelve (mensaje, error)."""
        if not hmac.compare_digest(f.get("t", ""), self.token(usuario)):
            return "", "La sesión expiró. Recarga la página e inténtalo de nuevo."
        if ruta == "/despacho":
            try:
                p = self.ubicacion.guardar_punto_tienda(self.tienda, f.get("direccion", ""), f.get("municipio", ""),
                                                        f.get("barrio", ""), f.get("lat") or None, f.get("lon") or None,
                                                        usuario)
            except ErrorUbicacion as e:
                return "", mensaje_para_tienda(e)
            return f"Listo: despachas desde {p.direccion}, {p.municipio} (ubicación {p.fuente}).", ""
        if ruta == "/despacho/probar":
            return self.probar_distancia(f.get("destino", ""))
        campos = {k: f.get(k, "") for k in ("nombre", "precio_cop", "marca", "grupo", "unidad", "categoria", "descripcion", "beneficios",
                                            "condiciones")}
        if ruta in ("/agregar", "/editar") and not campos["descripcion"].strip():
            return "", "Escribe una descripción del producto: es lo que Mor usa para explicar por qué vale su precio."
        try:
            if ruta == "/agregar":
                p = self.cat.agregar(self.tienda, usuario=usuario, **campos)
                return f"Listo: {p.nombre} quedó con el código {p.producto_id}.", ""
            if ruta == "/editar":
                p = self.cat.actualizar(f.get("id", ""), usuario=usuario, **campos)
                return f"Cambios guardados en {p.nombre}.", ""
            if ruta == "/visibilidad":
                (self.cat.ocultar if f.get("accion") == "ocultar" else self.cat.mostrar)(f.get("id", ""), usuario)
                return ("Producto oculto: Mor ya no lo ofrece." if f.get("accion") == "ocultar" else "Producto visible de nuevo."), ""
        except ErrorCatalogo as e:
            return "", str(e)
        return "", "Acción no válida."


    def probar_distancia(self, destino: str) -> tuple[str, str]:
        """Calcula, con los mismos pasos que usa Mor, la distancia y la tarifa de domicilio a una dirección de prueba.
        Solo muestra lo que ve el cliente: no hay comisiones ni pagos a domiciliarios."""
        if not destino.strip():
            return "", "Escribe la dirección o el barrio que quieres probar."
        try:
            d = calcular_domicilio_tienda(self.reglas.repo(), self.tienda, destino, resolver_km=self.ubicacion.distancia_km)
        except ValueError as e:
            return "", "No se pudo calcular. " + mensaje_para_tienda(e)
        aprox = " (aproximada: con la dirección completa es más exacta)" if d["distancia"].get("aproximada") else ""
        cop = lambda n: _fmt(n)
        return (f"A {d['km']} km{aprox}: zona {d['zona']}, tarifa total de domicilio {cop(d['tarifa_total_cop'])}. "
                f"La tienda aporta hasta {cop(d['aporte_maximo_tienda_cop'])}, según el valor del pedido."), ""


def crear_servidor(catalogo: Catalogo, tienda_id: str, clave: str, host: str = "127.0.0.1", puerto: int = 8080,
                   ubicacion: ServicioDistancia | None = None, reglas: ReglasPublicadas | None = None) -> ThreadingHTTPServer:
    app = Aplicacion(catalogo, tienda_id, clave, ubicacion, reglas)

    class Manejador(BaseHTTPRequestHandler):
        def log_message(self, *a):  # sin ruido en la consola
            pass

        def _usuario(self):
            u = app.autenticar(self.headers.get("Authorization", ""))
            if u is None:
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="Catalogo", charset="UTF-8"')
                self.end_headers()
            return u

        def _enviar(self, cuerpo: str, codigo: int = 200):
            datos = cuerpo.encode("utf-8")
            self.send_response(codigo)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")
            self.end_headers()
            self.wfile.write(datos)

        def do_GET(self):
            u = self._usuario()
            if u is None:
                return
            q = parse_qs(urlparse(self.path).query)
            if urlparse(self.path).path == "/despacho":
                return self._enviar(app.pagina_despacho(u))
            self._enviar(app.pagina(u, mensaje=q.get("ok", [""])[0][:200], editar=q.get("editar", [""])[0]))

        def do_POST(self):
            u = self._usuario()
            if u is None:
                return
            largo = min(int(self.headers.get("Content-Length") or 0), 20_000)
            f = {k: v[0] for k, v in parse_qs(self.rfile.read(largo).decode("utf-8", "replace")).items()}
            ruta = urlparse(self.path).path
            mensaje, error = app.procesar(ruta, f, u)
            if ruta.startswith("/despacho"):
                pagina = app.pagina_despacho(u, mensaje if ruta == "/despacho" else "", error, mensaje if ruta != "/despacho" else "",
                                             f.get("destino", ""))
            else:
                pagina = app.pagina(u, mensaje, error, editar=f.get("id", "") if error and ruta == "/editar" else "")
            self._enviar(pagina, 400 if error else 200)

    return ThreadingHTTPServer((host, puerto), Manejador)


def servir(catalogo: Catalogo, tienda_id: str, host: str = "127.0.0.1", puerto: int = 8080) -> None:
    var = "MOR_CLAVE_" + tienda_id.upper()
    clave = os.getenv(var)
    if not clave:
        clave = secrets.token_urlsafe(6)
        print(f"No hay {var}; código de acceso de esta sesión: {clave}")
    srv = crear_servidor(catalogo, tienda_id, clave, host, puerto)
    print(f"Catálogo de {tienda_id} en http://{host}:{srv.server_address[1]}  (Ctrl+C para cerrar)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
