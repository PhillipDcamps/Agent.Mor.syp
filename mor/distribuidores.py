"""Registro INTERNO de distribuidores de Seda & Pecado.

Los distribuidores son terceros que venden para Seda & Pecado: tienen mercancía en comodato, que los representantes de
la marca actualizan en visitas periódicas, y ganan una comisión por producto vendido (porcentajes POR DEFINIR).

- No son tiendas: Mor no vende su mercancía ni remite clientes a ellos. Solo vende el inventario de Seda & Pecado.
- Un distribuidor también puede comprar por WhatsApp. Se identifica con su ID (DIS-001) y Mor lo atiende como tal.
- La comisión es interna: nunca llega al modelo de lenguaje ni al cliente.

Almacenamiento: SQLite (`datos/distribuidores.db`), con historial de quién cambió qué. Administración:
`python -m mor.distribuidor_admin`.
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional

from . import reglas as _reglas
from .models import Distribuidor

PREFIJO = "DIS"
LIMITES = {"nombre": 120, "telefono": 30, "municipio": 60, "barrio": 60, "notas": 300}
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS distribuidores (
    distribuidor_id TEXT PRIMARY KEY,
    nombre          TEXT NOT NULL,
    telefono        TEXT NOT NULL DEFAULT '',
    municipio       TEXT NOT NULL DEFAULT '',
    barrio          TEXT NOT NULL DEFAULT '',
    comision_pct    TEXT,
    notas           TEXT NOT NULL DEFAULT '',
    activo          INTEGER NOT NULL DEFAULT 1,
    creado          TEXT NOT NULL,
    actualizado     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS historial (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha           TEXT NOT NULL,
    usuario         TEXT NOT NULL,
    distribuidor_id TEXT NOT NULL,
    accion          TEXT NOT NULL,
    detalle         TEXT NOT NULL
);
"""


class ErrorDistribuidor(ValueError):
    pass


def ruta_por_defecto() -> Path:
    return _reglas.RAIZ_DATOS.parent / "distribuidores.db"


def normalizar_id(texto: str) -> str:
    """'dis 7', 'DIS007', 'Dis-007' y '007' son el mismo ID: DIS-007."""
    t = re.sub(r"[\s_.-]", "", str(texto or "")).upper()
    if t.startswith(PREFIJO):
        t = t[len(PREFIJO):]
    if not t.isdigit():
        return ""
    return f"{PREFIJO}-{int(t):03d}"


def _limpiar(valor, campo: str, obligatorio: bool = False) -> str:
    t = " ".join(_CONTROL.sub(" ", str(valor or "")).split())
    if obligatorio and not t:
        raise ErrorDistribuidor(f"Falta el campo '{campo}'.")
    if len(t) > LIMITES[campo]:
        raise ErrorDistribuidor(f"'{campo}' es muy largo (máximo {LIMITES[campo]} caracteres).")
    return t


def _comision(valor) -> Optional[Decimal]:
    """Porcentaje de 0 a 100 (10 = 10 %). Vacío = por definir."""
    if valor is None or str(valor).strip() == "":
        return None
    try:
        v = Decimal(str(valor).replace("%", "").replace(",", ".").strip())
    except InvalidOperation:
        raise ErrorDistribuidor(f"La comisión '{valor}' no es un número (escribe 10 para 10 %).")
    if not Decimal(0) <= v <= Decimal(100):
        raise ErrorDistribuidor("La comisión debe estar entre 0 y 100.")
    return v


def _ahora() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


class RegistroDistribuidores:
    def __init__(self, ruta=None):
        self.ruta = Path(ruta) if ruta else None

    @contextmanager
    def _con(self):
        ruta = self.ruta or ruta_por_defecto()
        ruta.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(ruta, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            con.executescript(_ESQUEMA)
            with con:
                yield con
        finally:
            con.close()

    @staticmethod
    def _registrar(con, usuario: str, did: str, accion: str, detalle: str) -> None:
        con.execute("INSERT INTO historial (fecha, usuario, distribuidor_id, accion, detalle) VALUES (?,?,?,?,?)",
                    (_ahora(), usuario or "sin nombre", did, accion, detalle))

    @staticmethod
    def _modelo(f) -> Distribuidor:
        d = dict(f)
        d["comision_pct"] = float(d["comision_pct"]) if d["comision_pct"] not in (None, "") else None
        d["activo"] = bool(d["activo"])
        d.pop("creado", None); d.pop("actualizado", None)
        return Distribuidor(**d)

    def agregar(self, nombre, telefono="", municipio="", barrio="", comision_pct=None, notas="", usuario="",
                distribuidor_id: Optional[str] = None) -> Distribuidor:
        nombre = _limpiar(nombre, "nombre", True)
        campos = (_limpiar(telefono, "telefono"), _limpiar(municipio, "municipio"), _limpiar(barrio, "barrio"),
                  _limpiar(notas, "notas"))
        com = _comision(comision_pct)
        with self._con() as con:
            if distribuidor_id:
                did = normalizar_id(distribuidor_id)
                if not did:
                    raise ErrorDistribuidor(f"El ID '{distribuidor_id}' no es válido (ejemplo: DIS-001).")
            else:
                n = con.execute("SELECT COUNT(*) FROM distribuidores").fetchone()[0] + 1
                did = f"{PREFIJO}-{n:03d}"
                while con.execute("SELECT 1 FROM distribuidores WHERE distribuidor_id = ?", (did,)).fetchone():
                    n += 1; did = f"{PREFIJO}-{n:03d}"
            if con.execute("SELECT 1 FROM distribuidores WHERE distribuidor_id = ?", (did,)).fetchone():
                raise ErrorDistribuidor(f"El ID {did} ya existe.")
            ahora = _ahora()
            con.execute("INSERT INTO distribuidores (distribuidor_id, nombre, telefono, municipio, barrio, comision_pct, notas,"
                        " activo, creado, actualizado) VALUES (?,?,?,?,?,?,?,1,?,?)",
                        (did, nombre, *campos[:3], None if com is None else str(com), campos[3], ahora, ahora))
            self._registrar(con, usuario, did, "agregado",
                            f"{nombre} · comisión {'por definir' if com is None else f'{com} %'}")
        return self.obtener(did, incluir_inactivos=True)

    def obtener(self, distribuidor_id: str, incluir_inactivos: bool = False) -> Optional[Distribuidor]:
        did = normalizar_id(distribuidor_id)
        if not did:
            return None
        with self._con() as con:
            f = con.execute("SELECT * FROM distribuidores WHERE distribuidor_id = ?", (did,)).fetchone()
        if f is None or (not incluir_inactivos and not f["activo"]):
            return None
        return self._modelo(f)

    def listar(self, incluir_inactivos: bool = False) -> list[Distribuidor]:
        with self._con() as con:
            filas = con.execute("SELECT * FROM distribuidores ORDER BY distribuidor_id").fetchall()
        return [self._modelo(f) for f in filas if incluir_inactivos or f["activo"]]

    def actualizar(self, distribuidor_id: str, usuario: str = "", **cambios) -> Distribuidor:
        permitidos = {"nombre", "telefono", "municipio", "barrio", "comision_pct", "notas"}
        raros = set(cambios) - permitidos
        if raros:
            raise ErrorDistribuidor(f"No se puede cambiar: {', '.join(sorted(raros))}.")
        actual = self.obtener(distribuidor_id, incluir_inactivos=True)
        if actual is None:
            raise ErrorDistribuidor(f"No existe el distribuidor {distribuidor_id}.")
        nuevos, dif = {}, []
        for campo, valor in cambios.items():
            if campo == "comision_pct":
                v = _comision(valor)
                guardado = None if v is None else str(v)
                antes = actual.comision_pct
                if (v is None and antes is None) or (v is not None and antes is not None and float(v) == antes):
                    continue
                dif.append(f"comisión: {'por definir' if antes is None else antes} → {'por definir' if v is None else v}")
                nuevos[campo] = guardado
            else:
                v = _limpiar(valor, campo, campo == "nombre")
                if v != getattr(actual, campo):
                    dif.append(f"{campo}: {getattr(actual, campo)} → {v}")
                    nuevos[campo] = v
        if nuevos:
            with self._con() as con:
                sets = ", ".join(f"{c} = ?" for c in nuevos)
                con.execute(f"UPDATE distribuidores SET {sets}, actualizado = ? WHERE distribuidor_id = ?",
                            (*nuevos.values(), _ahora(), actual.distribuidor_id))
                self._registrar(con, usuario, actual.distribuidor_id, "editado", "; ".join(dif))
        return self.obtener(actual.distribuidor_id, incluir_inactivos=True)

    def cambiar_estado(self, distribuidor_id: str, activo: bool, usuario: str = "") -> Distribuidor:
        actual = self.obtener(distribuidor_id, incluir_inactivos=True)
        if actual is None:
            raise ErrorDistribuidor(f"No existe el distribuidor {distribuidor_id}.")
        with self._con() as con:
            con.execute("UPDATE distribuidores SET activo = ?, actualizado = ? WHERE distribuidor_id = ?",
                        (1 if activo else 0, _ahora(), actual.distribuidor_id))
            self._registrar(con, usuario, actual.distribuidor_id, "activado" if activo else "desactivado", actual.nombre)
        return self.obtener(actual.distribuidor_id, incluir_inactivos=True)

    def historial(self, distribuidor_id: Optional[str] = None) -> list[dict]:
        with self._con() as con:
            if distribuidor_id:
                filas = con.execute("SELECT * FROM historial WHERE distribuidor_id = ? ORDER BY id DESC",
                                    (normalizar_id(distribuidor_id),)).fetchall()
            else:
                filas = con.execute("SELECT * FROM historial ORDER BY id DESC").fetchall()
        return [dict(f) for f in filas]
