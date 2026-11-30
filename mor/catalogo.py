"""Catálogo de productos de las tiendas, alimentado a mano por el propia tienda.

Seda & Pecado no tiene una base de datos de la cual partir, así que el catálogo nace vacío y la tienda lo va
llenando (formulario web, línea de comandos o archivo CSV/Excel). Mor consulta esta base en vivo: un producto
agregado, cambiado u ocultado se refleja en la siguiente consulta, sin reiniciar nada.

Almacenamiento: SQLite (un solo archivo, `datos/catalogo.db`). Cada cambio queda en un historial con quién y cuándo.
Los productos nunca se borran: se ocultan (así no se pierde el historial ni las cotizaciones ya hechas).
"""
from __future__ import annotations

import csv
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

from . import reglas as _reglas
from .models import Producto
from .texto import normalizar

PERFILES = ("persona", "empresa", "ambos")
COLUMNAS_IMPORTAR = ["nombre", "precio_cop", "marca", "grupo", "categoria", "unidad", "descripcion", "beneficios",
                     "condiciones", "perfil_ideal"]
LIMITES = {"nombre": 120, "marca": 60, "grupo": 80, "categoria": 60, "unidad": 60, "descripcion": 500, "condiciones": 300,
           "beneficio": 120}
# Columnas agregadas después de la primera versión: se añaden solas a las bases de datos que ya existen.
_COLUMNAS_NUEVAS = {"marca": "TEXT NOT NULL DEFAULT ''", "grupo": "TEXT NOT NULL DEFAULT ''"}
PRECIO_MAX = 100_000_000
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS productos (
    producto_id TEXT PRIMARY KEY,
    tienda_id   TEXT NOT NULL,
    nombre      TEXT NOT NULL,
    categoria   TEXT NOT NULL DEFAULT '',
    marca       TEXT NOT NULL DEFAULT '',
    grupo       TEXT NOT NULL DEFAULT '',
    unidad      TEXT NOT NULL DEFAULT '',
    descripcion TEXT NOT NULL DEFAULT '',
    beneficios  TEXT NOT NULL DEFAULT '[]',
    condiciones TEXT NOT NULL DEFAULT '',
    perfil_ideal TEXT NOT NULL DEFAULT 'ambos',
    precio_cop  INTEGER NOT NULL,
    activo      INTEGER NOT NULL DEFAULT 1,
    creado      TEXT NOT NULL,
    actualizado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS historial (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha       TEXT NOT NULL,
    usuario     TEXT NOT NULL,
    producto_id TEXT NOT NULL,
    accion      TEXT NOT NULL,
    detalle     TEXT NOT NULL
);
"""


class ErrorCatalogo(ValueError):
    """Dato inválido al cargar un producto. El mensaje está pensado para mostrárselo a la tienda."""


def ruta_por_defecto() -> Path:
    return _reglas.RAIZ_DATOS.parent / "catalogo.db"


def _limpiar(texto, campo: str, obligatorio: bool = False) -> str:
    t = _CONTROL.sub("", "" if texto is None else str(texto)).strip()
    t = re.sub(r"\s+", " ", t)
    if obligatorio and not t:
        raise ErrorCatalogo(f"Falta el campo '{campo}'.")
    limite = LIMITES.get(campo, 500)
    if len(t) > limite:
        raise ErrorCatalogo(f"'{campo}' es muy largo ({len(t)} letras; el máximo es {limite}).")
    return t


def _precio(valor) -> int:
    if valor is None or str(valor).strip() == "":
        raise ErrorCatalogo("Falta el precio.")
    if isinstance(valor, str):
        valor = re.sub(r"[\s$.]", "", valor).replace(",", ".")  # "12.500" y "$12.500" son pesos, no decimales
    try:
        d = float(valor)
    except ValueError:
        raise ErrorCatalogo(f"El precio '{valor}' no es un número.")
    if d != int(d):
        raise ErrorCatalogo("El precio debe ser en pesos enteros, sin centavos.")
    if not 1 <= int(d) <= PRECIO_MAX:
        raise ErrorCatalogo(f"El precio debe estar entre $1 y ${PRECIO_MAX:,}.".replace(",", "."))
    return int(d)


def _beneficios(valor) -> list[str]:
    if valor is None:
        return []
    items = valor if isinstance(valor, (list, tuple)) else re.split(r"[;\n|]", str(valor))
    return [_limpiar(b, "beneficio") for b in items if str(b).strip()][:6]


def _ahora() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


class Catalogo:
    """Productos de las tiendas. `fijos` son productos definidos en el código (hoy ninguno)."""

    def __init__(self, ruta=None, tiendas_validas: Optional[set[str]] = None, fijos: Optional[dict[str, Producto]] = None,
                 prefijos: Optional[dict[str, str]] = None):
        self.ruta = Path(ruta) if ruta else None
        self.tiendas_validas = tiendas_validas
        self.fijos = fijos or {}
        self.prefijos = prefijos or {}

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
            con.executescript(_ESQUEMA)
            existentes = {f["name"] for f in con.execute("PRAGMA table_info(productos)")}
            for columna, definicion in _COLUMNAS_NUEVAS.items():
                if columna not in existentes:
                    con.execute(f"ALTER TABLE productos ADD COLUMN {columna} {definicion}")
            with con:
                yield con
        finally:
            con.close()

    @staticmethod
    def _producto(f: sqlite3.Row) -> Producto:
        return Producto(
            producto_id=f["producto_id"], nombre=f["nombre"], categoria=f["categoria"], tienda_id=f["tienda_id"],
            perfil_ideal=f["perfil_ideal"], beneficios=json.loads(f["beneficios"]), precio_cop=f["precio_cop"],
            condiciones=f["condiciones"], descripcion=f["descripcion"], unidad=f["unidad"], marca=f["marca"],
            grupo=f["grupo"])

    def _verificar_tienda(self, tienda_id: str) -> None:
        if self.tiendas_validas is not None and tienda_id not in self.tiendas_validas:
            raise ErrorCatalogo(f"La tienda '{tienda_id}' no existe (válidos: {', '.join(sorted(self.tiendas_validas))}).")

    @staticmethod
    def _registrar(con, usuario: str, producto_id: str, accion: str, detalle: str) -> None:
        con.execute("INSERT INTO historial (fecha, usuario, producto_id, accion, detalle) VALUES (?,?,?,?,?)",
                    (_ahora(), (usuario or "").strip() or "sin nombre", producto_id, accion, detalle))

    # ------------------------------------------------------------ consulta (lo que usa Mor)
    def obtener(self, producto_id: str, incluir_ocultos: bool = False) -> Optional[Producto]:
        if producto_id in self.fijos:
            return self.fijos[producto_id]
        with self._con() as con:
            f = con.execute("SELECT * FROM productos WHERE producto_id = ?", (producto_id,)).fetchone()
        if f is None or (not f["activo"] and not incluir_ocultos):
            return None
        return self._producto(f)

    def productos(self, tienda_id: Optional[str] = None, incluir_ocultos: bool = False) -> list[Producto]:
        sql, args = "SELECT * FROM productos", []
        cond = []
        if tienda_id:
            cond.append("tienda_id = ?"); args.append(tienda_id)
        if not incluir_ocultos:
            cond.append("activo = 1")
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        with self._con() as con:
            filas = con.execute(sql + " ORDER BY producto_id", args).fetchall()
        fijos = [p for p in self.fijos.values() if not tienda_id or p.tienda_id == tienda_id]
        return fijos + [self._producto(f) for f in filas]

    def alternativas(self, producto: Producto) -> list[Producto]:
        """Otros productos visibles del misma tienda que cubren la misma necesidad (mismo `grupo`), de menor a mayor
        precio. Sirven para ofrecer una opción más económica cuando el cliente objeta el precio."""
        g = normalizar(producto.grupo or "").strip()
        if not g:
            return []
        otros = [p for p in self.productos(producto.tienda_id)
                 if p.producto_id != producto.producto_id and normalizar(p.grupo or "").strip() == g]
        return sorted(otros, key=lambda p: (p.precio_cop or 0, p.producto_id))

    def sin_descripcion(self, tienda_id: Optional[str] = None) -> list[Producto]:
        """Productos visibles que aún no tienen descripción ni ventajas: Mor no tendría con qué defender el precio."""
        return [p for p in self.productos(tienda_id)
                if p.producto_id not in self.fijos and not p.descripcion and not p.beneficios]

    def estado(self, producto_id: str) -> Optional[bool]:
        """True si está visible para Mor, False si está oculto, None si no existe."""
        with self._con() as con:
            f = con.execute("SELECT activo FROM productos WHERE producto_id = ?", (producto_id,)).fetchone()
        return None if f is None else bool(f["activo"])

    # ------------------------------------------------------------ escritura (lo que usa la tienda)
    def _nuevo_id(self, con, tienda_id: str) -> str:
        pref = self.prefijos.get(tienda_id) or re.sub(r"[^A-Z]", "", tienda_id.upper())[:3] or "PRD"
        mayor = 0
        for (pid,) in con.execute("SELECT producto_id FROM productos WHERE producto_id LIKE ?", (pref + "-%",)):
            m = re.fullmatch(re.escape(pref) + r"-(\d+)", pid)
            if m:
                mayor = max(mayor, int(m.group(1)))
        return f"{pref}-{mayor + 1:03d}"

    def agregar(self, tienda_id: str, nombre, precio_cop, categoria="", unidad="", descripcion="", beneficios=None,
                condiciones="", perfil_ideal="ambos", usuario="", producto_id: Optional[str] = None, marca="",
                grupo="") -> Producto:
        self._verificar_tienda(tienda_id)
        nombre = _limpiar(nombre, "nombre", True)
        if len(nombre) < 2:
            raise ErrorCatalogo("El nombre es muy corto.")
        precio = _precio(precio_cop)
        perfil = _limpiar(perfil_ideal or "ambos", "perfil_ideal").lower() or "ambos"
        if perfil not in PERFILES:
            raise ErrorCatalogo(f"'perfil_ideal' debe ser uno de: {', '.join(PERFILES)}.")
        campos = (_limpiar(categoria, "categoria"), _limpiar(unidad, "unidad"), _limpiar(descripcion, "descripcion"),
                  _limpiar(condiciones, "condiciones"), _limpiar(marca, "marca"), _limpiar(grupo, "grupo"))
        ben = _beneficios(beneficios)
        with self._con() as con:
            for f in con.execute("SELECT producto_id, nombre FROM productos WHERE tienda_id = ? AND activo = 1", (tienda_id,)):
                if normalizar(f["nombre"]) == normalizar(nombre):
                    raise ErrorCatalogo(f"Ya existe un producto llamado '{f['nombre']}' ({f['producto_id']}). "
                                        "Edítalo en lugar de crear otro.")
            pid = _limpiar(producto_id, "producto_id") if producto_id else self._nuevo_id(con, tienda_id)
            if pid in self.fijos or con.execute("SELECT 1 FROM productos WHERE producto_id = ?", (pid,)).fetchone():
                raise ErrorCatalogo(f"El código {pid} ya existe.")
            ahora = _ahora()
            con.execute(
                "INSERT INTO productos (producto_id, tienda_id, nombre, categoria, unidad, descripcion, beneficios,"
                " condiciones, perfil_ideal, precio_cop, marca, grupo, activo, creado, actualizado)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
                (pid, tienda_id, nombre, campos[0], campos[1], campos[2], json.dumps(ben, ensure_ascii=False),
                 campos[3], perfil, precio, campos[4], campos[5], ahora, ahora))
            self._registrar(con, usuario, pid, "agregado", f"{nombre} · ${precio:,}".replace(",", "."))
        return self.obtener(pid, incluir_ocultos=True)

    def actualizar(self, producto_id: str, usuario: str = "", **cambios) -> Producto:
        permitidos = {"nombre", "precio_cop", "marca", "grupo", "categoria", "unidad", "descripcion", "beneficios", "condiciones",
                      "perfil_ideal"}
        raros = set(cambios) - permitidos
        if raros:
            raise ErrorCatalogo(f"No se puede cambiar: {', '.join(sorted(raros))}.")
        with self._con() as con:
            f = con.execute("SELECT * FROM productos WHERE producto_id = ?", (producto_id,)).fetchone()
            if f is None:
                raise ErrorCatalogo(f"No existe el producto {producto_id}.")
            actual, nuevo, dif = dict(f), {}, []
            for campo, valor in cambios.items():
                if campo == "nombre":
                    v = _limpiar(valor, "nombre", True)
                    if normalizar(v) != normalizar(actual["nombre"]):
                        for g in con.execute("SELECT producto_id, nombre FROM productos WHERE tienda_id = ? AND activo = 1 "
                                             "AND producto_id <> ?", (actual["tienda_id"], producto_id)):
                            if normalizar(g["nombre"]) == normalizar(v):
                                raise ErrorCatalogo(f"Ya existe un producto llamado '{g['nombre']}' ({g['producto_id']}).")
                elif campo == "precio_cop":
                    v = _precio(valor)
                elif campo == "beneficios":
                    v = json.dumps(_beneficios(valor), ensure_ascii=False)
                elif campo == "perfil_ideal":
                    v = _limpiar(valor, "perfil_ideal").lower()
                    if v not in PERFILES:
                        raise ErrorCatalogo(f"'perfil_ideal' debe ser uno de: {', '.join(PERFILES)}.")
                else:
                    v = _limpiar(valor, campo)
                if v != actual[campo]:
                    nuevo[campo] = v
                    dif.append(f"{campo}: {actual[campo]} → {v}")
            if nuevo:
                sets = ", ".join(f"{c} = ?" for c in nuevo)
                con.execute(f"UPDATE productos SET {sets}, actualizado = ? WHERE producto_id = ?",
                            (*nuevo.values(), _ahora(), producto_id))
                self._registrar(con, usuario, producto_id, "editado", "; ".join(dif))
        return self.obtener(producto_id, incluir_ocultos=True)

    def _visibilidad(self, producto_id: str, activo: bool, usuario: str) -> None:
        with self._con() as con:
            f = con.execute("SELECT activo FROM productos WHERE producto_id = ?", (producto_id,)).fetchone()
            if f is None:
                raise ErrorCatalogo(f"No existe el producto {producto_id}.")
            if bool(f["activo"]) != activo:
                con.execute("UPDATE productos SET activo = ?, actualizado = ? WHERE producto_id = ?",
                            (int(activo), _ahora(), producto_id))
                self._registrar(con, usuario, producto_id, "mostrado" if activo else "ocultado", "")

    def ocultar(self, producto_id: str, usuario: str = "") -> None:
        """Mor deja de ofrecerlo (por ejemplo, se agotó). Se puede volver a mostrar."""
        self._visibilidad(producto_id, False, usuario)

    def mostrar(self, producto_id: str, usuario: str = "") -> None:
        self._visibilidad(producto_id, True, usuario)

    def historial(self, producto_id: Optional[str] = None, limite: int = 50) -> list[dict]:
        sql, args = "SELECT fecha, usuario, producto_id, accion, detalle FROM historial", []
        if producto_id:
            sql += " WHERE producto_id = ?"; args.append(producto_id)
        with self._con() as con:
            return [dict(f) for f in con.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limite))]

    # ------------------------------------------------------------ cargas masivas
    def importar(self, tienda_id: str, filas: Iterable[dict], usuario: str = "") -> dict:
        """Agrega los productos nuevos y actualiza los que ya existen con el mismo nombre. Devuelve un resumen y los
        errores por fila (la fila 1 del archivo es el encabezado, así que los datos empiezan en la 2)."""
        res = {"agregados": 0, "actualizados": 0, "sin_cambios": 0, "errores": []}
        for n, f in enumerate(filas, start=2):
            f = {k.strip().lower(): v for k, v in f.items() if k}
            if all(v is None or str(v).strip() == "" for v in f.values()):
                continue
            try:
                existente = next((p for p in self.productos(tienda_id)
                                  if normalizar(p.nombre) == normalizar(str(f.get("nombre") or ""))), None)
                datos = {c: f.get(c) for c in COLUMNAS_IMPORTAR if f.get(c) not in (None, "")}
                if existente and existente.producto_id not in self.fijos:
                    antes = self.obtener(existente.producto_id)
                    despues = self.actualizar(existente.producto_id, usuario, **{k: v for k, v in datos.items() if k != "nombre"})
                    res["actualizados" if despues != antes else "sin_cambios"] += 1
                else:
                    self.agregar(tienda_id, usuario=usuario, **{"nombre": None, "precio_cop": None, **datos})
                    res["agregados"] += 1
            except ErrorCatalogo as e:
                res["errores"].append(f"Fila {n}: {e}")
        return res

    def importar_archivo(self, tienda_id: str, ruta, usuario: str = "") -> dict:
        ruta = Path(ruta)
        if ruta.suffix.lower() in (".xlsx", ".xlsm"):
            import openpyxl
            ws = openpyxl.load_workbook(ruta, data_only=True, read_only=True).worksheets[0]
            filas = list(ws.iter_rows(values_only=True))
            if not filas:
                raise ErrorCatalogo("El archivo está vacío.")
            enc = [str(c).strip().lower() if c is not None else "" for c in filas[0]]
            registros = [dict(zip(enc, r)) for r in filas[1:]]
        elif ruta.suffix.lower() in (".csv", ".txt"):
            texto = ruta.read_text(encoding="utf-8-sig")
            try:
                dialecto = csv.Sniffer().sniff(texto.splitlines()[0], delimiters=",;\t")
            except (csv.Error, IndexError):
                dialecto = csv.excel
            registros = list(csv.DictReader(texto.splitlines(), dialect=dialecto))
        else:
            raise ErrorCatalogo("Usa un archivo .csv o .xlsx.")
        if not registros:
            raise ErrorCatalogo("El archivo no tiene productos.")
        faltan = [c for c in ("nombre", "precio_cop") if c not in {k.strip().lower() for k in registros[0] if k}]
        if faltan:
            raise ErrorCatalogo(f"Al archivo le faltan las columnas: {', '.join(faltan)}. Columnas posibles: {', '.join(COLUMNAS_IMPORTAR)}.")
        return self.importar(tienda_id, registros, usuario)

    def exportar(self, ruta, tienda_id: Optional[str] = None) -> int:
        productos = [p for p in self.productos(tienda_id, incluir_ocultos=True) if p.producto_id not in self.fijos]
        with open(ruta, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["producto_id", "visible"] + COLUMNAS_IMPORTAR)
            for p in productos:
                w.writerow([p.producto_id, "si" if self.estado(p.producto_id) else "no", p.nombre, p.precio_cop, p.marca,
                            p.grupo, p.categoria, p.unidad, p.descripcion, "; ".join(p.beneficios), p.condiciones,
                            p.perfil_ideal])
        return len(productos)

    def cargar_json(self, ruta, usuario: str = "carga inicial") -> int:
        """Carga productos desde un JSON (lista de objetos con tienda_id y los campos de `agregar`). Lo usan el banco
        de pruebas y las demostraciones."""
        lista = json.loads(Path(ruta).read_text(encoding="utf-8"))
        for d in lista:
            self.agregar(usuario=usuario, **d)
        return len(lista)
