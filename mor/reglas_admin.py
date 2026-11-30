"""Administración de reglas de tarifas y comisiones (HU-2.1). Para el equipo comercial, no para el agente.

Flujo de trabajo:
    1. python -m mor.reglas_admin inicializar            crea datos/reglas/borrador.xlsx (copia de lo publicado o de las propuestas)
    2. editar borrador.xlsx en Excel
    3. python -m mor.reglas_admin validar                dice, hoja por hoja y fila por fila, qué corregir
    4. python -m mor.reglas_admin simular --pedidos datos/pedidos.json    (opcional, HU-2.4) impacto antes de publicar
    5. python -m mor.reglas_admin publicar --usuario ana --motivo "Nueva tarifa zona C"
    6. python -m mor.reglas_admin historial              quién cambió qué y cuándo

Publicar guarda una copia en datos/reglas/historial/ y una línea en datos/reglas/auditoria.jsonl.
El agente recarga el archivo publicado solo: la siguiente cotización ya usa las reglas nuevas, sin despliegue.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Optional

from . import reglas as R
from .data import TIENDAS

CLAVES = {  # columnas que identifican una fila en cada hoja (para decir "modificado" y no "borrado + agregado")
    "zonas": ("zona", "vigente_desde"),
    "tiendas_domicilio": ("tienda_id", "zona", "vigente_desde"),
    "comisiones": ("regla_id",),
    "tramos": ("regla_id", "hasta_cop"),
    "descuentos": ("regla_id", "condicion"),
    "recargos": ("recargo_id",),
    "distancias": ("tienda_id", "sector"),
}


def _rutas(raiz=None) -> dict[str, Path]:
    raiz = Path(raiz) if raiz else R.RAIZ_DATOS
    return {"raiz": raiz, "borrador": raiz / "borrador.xlsx", "actual": raiz / "actual.xlsx",
            "historial": raiz / "historial", "auditoria": raiz / "auditoria.jsonl"}


def _norm(v) -> str:
    if v is None or (isinstance(v, str) and not v.strip()):
        return ""
    if isinstance(v, (datetime, date)):
        return (v.date() if isinstance(v, datetime) else v).isoformat()
    if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool):
        d = Decimal(str(v))
        return format(d.normalize(), "f")
    return str(v).strip()


def diff_tablas(antes: dict[str, list[dict]], despues: dict[str, list[dict]]) -> list[str]:
    """Lista legible de cambios entre dos juegos de reglas."""
    cambios: list[str] = []
    for hoja, columnas in R.HOJAS.items():
        clave = CLAVES[hoja]

        def indexar(filas):
            return {tuple(_norm(r.get(c)) for c in clave): {c: _norm(r.get(c)) for c in columnas} for r in filas}

        a, b = indexar(antes.get(hoja, [])), indexar(despues.get(hoja, []))
        for k in b.keys() - a.keys():
            vals = ", ".join(f"{c}={v}" for c, v in b[k].items() if v != "")
            cambios.append(f"[{hoja}] AGREGADO: {vals}")
        for k in a.keys() - b.keys():
            vals = ", ".join(f"{c}={v}" for c, v in a[k].items() if v != "")
            cambios.append(f"[{hoja}] ELIMINADO: {vals}")
        for k in a.keys() & b.keys():
            dif = [f"{c}: {a[k][c] or '(vacío)'} → {b[k][c] or '(vacío)'}" for c in columnas if a[k][c] != b[k][c]]
            if dif:
                cambios.append(f"[{hoja}] MODIFICADO {'/'.join(x for x in k if x)}: " + "; ".join(dif))
    return sorted(cambios)


# ---------------------------------------------------------------- operaciones
def inicializar(raiz=None, forzar: bool = False) -> Path:
    r = _rutas(raiz)
    if r["borrador"].exists() and not forzar:
        raise FileExistsError(f"Ya existe {r['borrador']}. Usa --forzar para reemplazarlo (se pierden sus cambios).")
    tablas = R.leer_excel(r["actual"]) if r["actual"].exists() else R.tablas_semilla()
    R.escribir_excel(tablas, r["borrador"])
    return r["borrador"]


def validar_archivo(ruta) -> tuple[list[str], list[str]]:
    try:
        tablas = R.leer_excel(ruta)
    except Exception as e:
        return [str(e)], []
    errores, avisos, _ = R.validar(tablas, set(TIENDAS))
    return errores, avisos


def publicar(usuario: str, motivo: str = "", raiz=None, borrador=None) -> dict:
    """Valida el borrador y lo publica. Lanza ValueError con la lista de errores si no es válido."""
    r = _rutas(raiz)
    origen = Path(borrador) if borrador else r["borrador"]
    if not origen.exists():
        raise FileNotFoundError(f"No encuentro {origen}. Crea el borrador con 'inicializar'.")
    if not usuario.strip():
        raise ValueError("Indica quién publica (--usuario) para dejar constancia.")
    nuevas = R.leer_excel(origen)
    errores, avisos, _ = R.validar(nuevas, set(TIENDAS))
    if errores:
        raise ValueError("No se publicó. Corrige estos errores:\n- " + "\n- ".join(errores))
    anteriores = R.leer_excel(r["actual"]) if r["actual"].exists() else R.tablas_semilla()
    cambios = diff_tablas(anteriores, nuevas)
    if not cambios:
        raise ValueError("No hay cambios respecto a las reglas vigentes; no se publicó nada.")
    ahora = datetime.now()
    r["historial"].mkdir(parents=True, exist_ok=True)
    copia = r["historial"] / f"reglas_{ahora:%Y%m%d-%H%M%S}.xlsx"
    shutil.copyfile(origen, copia)
    temporal = r["actual"].with_suffix(".tmp")
    shutil.copyfile(origen, temporal)
    os.replace(temporal, r["actual"])  # reemplazo atómico: el agente nunca lee un archivo a medias
    registro = {"fecha": ahora.isoformat(timespec="seconds"), "usuario": usuario.strip(), "motivo": motivo.strip(),
                "copia": copia.name, "cambios": cambios, "advertencias": avisos}
    with open(r["auditoria"], "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return registro


def leer_auditoria(raiz=None) -> list[dict]:
    ruta = _rutas(raiz)["auditoria"]
    if not ruta.exists():
        return []
    return [json.loads(l) for l in ruta.read_text(encoding="utf-8").splitlines() if l.strip()]


# ---------------------------------------------------------------- línea de comandos
def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mor.reglas_admin", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inicializar", help="crea el borrador"); p.add_argument("--forzar", action="store_true")
    p = sub.add_parser("validar", help="revisa un archivo sin publicar"); p.add_argument("archivo", nargs="?")
    p = sub.add_parser("publicar", help="valida y publica el borrador")
    p.add_argument("--usuario", default=os.getenv("MOR_USUARIO") or getpass.getuser())
    p.add_argument("--motivo", default=""); p.add_argument("--archivo")
    p = sub.add_parser("historial", help="quién cambió qué"); p.add_argument("-n", type=int, default=10)
    p = sub.add_parser("simular", help="impacto de un borrador sobre pedidos históricos")
    p.add_argument("--pedidos", required=True); p.add_argument("--archivo"); p.add_argument("--salida")
    a = ap.parse_args(argv)
    r = _rutas()

    if a.cmd == "inicializar":
        try:
            print(f"Borrador creado: {inicializar(forzar=a.forzar)}")
        except FileExistsError as e:
            print(e); return 1
    elif a.cmd == "validar":
        ruta = Path(a.archivo) if a.archivo else r["borrador"]
        if not ruta.exists():
            print(f"No encuentro {ruta}."); return 1
        errores, avisos = validar_archivo(ruta)
        for m in errores: print("ERROR  ", m)
        for m in avisos: print("AVISO  ", m)
        print("Válido: se puede publicar." if not errores else f"{len(errores)} error(es): no se puede publicar.")
        return 1 if errores else 0
    elif a.cmd == "publicar":
        try:
            reg = publicar(a.usuario, a.motivo, borrador=a.archivo)
        except (ValueError, FileNotFoundError) as e:
            print(e); return 1
        print(f"Publicado por {reg['usuario']} ({reg['fecha']}). Cambios:")
        for c in reg["cambios"]: print("  -", c)
        for m in reg["advertencias"]: print("AVISO  ", m)
        print(f"Copia: {r['historial'] / reg['copia']}\nLa siguiente cotización ya usa estas reglas.")
    elif a.cmd == "historial":
        regs = leer_auditoria()[-a.n:]
        if not regs: print("Aún no hay publicaciones.")
        for g in reversed(regs):
            print(f"\n{g['fecha']} · {g['usuario']}" + (f" · {g['motivo']}" if g["motivo"] else ""))
            for c in g["cambios"]: print("  -", c)
    elif a.cmd == "simular":
        from .simulacion import cargar_pedidos, formatear_md, simular
        nuevo = Path(a.archivo) if a.archivo else r["borrador"]
        errores, _ = validar_archivo(nuevo)
        if errores:
            print("El archivo a simular no es válido:\n- " + "\n- ".join(errores)); return 1
        actual = R.ReglasPublicadas(r["actual"], set(TIENDAS)).repo()
        candidato = R.ReglasRepo.desde_tablas(R.leer_excel(nuevo), set(TIENDAS), origen=str(nuevo), version="simulado")
        from .catalogo import Catalogo
        from .data import PRODUCTOS_FIJOS
        catalogo = Catalogo(tiendas_validas=set(TIENDAS), fijos=PRODUCTOS_FIJOS)
        texto = formatear_md(simular(actual, candidato, cargar_pedidos(a.pedidos), catalogo))
        if a.salida:
            Path(a.salida).write_text(texto, encoding="utf-8"); print(f"Reporte: {a.salida}")
        print(texto)
    return 0


if __name__ == "__main__":
    sys.exit(main())
