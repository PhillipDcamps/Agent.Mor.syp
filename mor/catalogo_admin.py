"""Administración del catálogo de una tienda (línea de comandos).

    python -m mor.catalogo_admin web      --tienda seda_pecado            # formulario web para la tienda
    python -m mor.catalogo_admin agregar  --tienda seda_pecado --nombre "Splash frutos rojos 125 ml" --precio 16660 --unidad "125 ml"
    python -m mor.catalogo_admin listar   --tienda seda_pecado
    python -m mor.catalogo_admin editar   SYP-001 --precio 62000
    python -m mor.catalogo_admin ocultar  SYP-001                        # se agotó: Mor deja de ofrecerlo
    python -m mor.catalogo_admin mostrar  SYP-001
    python -m mor.catalogo_admin importar --tienda seda_pecado --archivo productos.xlsx   # o .csv
    python -m mor.catalogo_admin exportar --tienda seda_pecado --archivo respaldo.csv
    python -m mor.catalogo_admin historial [SYP-001]

El archivo a importar necesita las columnas `nombre` y `precio_cop`; las demás son opcionales:
marca, grupo, categoria, unidad, descripcion, beneficios (separados por «;»), condiciones, perfil_ideal.
`grupo` es la necesidad que cubre el producto (por ejemplo «aceite de masaje 25 ml»): los productos con el mismo grupo
son alternativas entre sí, y Mor ofrece la más económica cuando el cliente encuentra caro el precio.
Si un nombre ya existe, se actualiza ese producto en lugar de duplicarlo.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from typing import Optional

from .catalogo import Catalogo, ErrorCatalogo
from .data import TIENDAS, PREFIJOS_PRODUCTO, PRODUCTOS_FIJOS


def _catalogo() -> Catalogo:
    return Catalogo(tiendas_validas=set(TIENDAS), fijos=PRODUCTOS_FIJOS, prefijos=PREFIJOS_PRODUCTO)


def _cop(n: int) -> str:
    return "$" + f"{n:,}".replace(",", ".")


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mor.catalogo_admin", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    usuario = os.getenv("MOR_USUARIO") or getpass.getuser()

    def con_tienda(p, obligatorio=True):
        p.add_argument("--tienda", required=obligatorio, choices=sorted(TIENDAS))
        return p

    p = con_tienda(sub.add_parser("web", help="formulario web")); p.add_argument("--puerto", type=int, default=8080)
    p.add_argument("--host", default="127.0.0.1")
    p = con_tienda(sub.add_parser("agregar"))
    p.add_argument("--nombre", required=True); p.add_argument("--precio", required=True)
    for c in ("marca", "grupo", "unidad", "categoria", "descripcion", "beneficios", "condiciones"):
        p.add_argument(f"--{c}", default="")
    p.add_argument("--perfil", default="ambos")
    p = sub.add_parser("editar"); p.add_argument("producto_id"); p.add_argument("--nombre"); p.add_argument("--precio")
    for c in ("marca", "grupo", "unidad", "categoria", "descripcion", "beneficios", "condiciones"):
        p.add_argument(f"--{c}")
    sub.add_parser("ocultar").add_argument("producto_id")
    sub.add_parser("mostrar").add_argument("producto_id")
    p = con_tienda(sub.add_parser("listar"), False); p.add_argument("--todos", action="store_true", help="incluye los ocultos")
    p = con_tienda(sub.add_parser("importar")); p.add_argument("--archivo", required=True)
    p = con_tienda(sub.add_parser("exportar"), False); p.add_argument("--archivo", required=True)
    sub.add_parser("historial").add_argument("producto_id", nargs="?")
    a = ap.parse_args(argv)
    cat = _catalogo()
    try:
        if a.cmd == "web":
            from .catalogo_web import servir
            servir(cat, a.tienda, a.host, a.puerto)
        elif a.cmd == "agregar":
            pr = cat.agregar(a.tienda, a.nombre, a.precio, categoria=a.categoria, unidad=a.unidad, descripcion=a.descripcion,
                             beneficios=a.beneficios, condiciones=a.condiciones, perfil_ideal=a.perfil, usuario=usuario,
                             marca=a.marca, grupo=a.grupo)
            print(f"Agregado {pr.producto_id}: {pr.nombre} · {_cop(pr.precio_cop)}")
            if not pr.descripcion and not pr.beneficios:
                print("AVISO: sin descripción ni ventajas. Agrégalas con 'editar --descripcion ...': así Mor puede defender el precio.")
        elif a.cmd == "editar":
            cambios = {k: v for k, v in {"nombre": a.nombre, "precio_cop": a.precio, "marca": a.marca, "grupo": a.grupo,
                                         "unidad": a.unidad, "categoria": a.categoria, "descripcion": a.descripcion,
                                         "beneficios": a.beneficios, "condiciones": a.condiciones}.items() if v is not None}
            if not cambios:
                print("Indica qué cambiar (por ejemplo --precio 62000)."); return 1
            pr = cat.actualizar(a.producto_id, usuario, **cambios)
            print(f"Actualizado {pr.producto_id}: {pr.nombre} · {_cop(pr.precio_cop)}")
        elif a.cmd in ("ocultar", "mostrar"):
            getattr(cat, a.cmd)(a.producto_id, usuario)
            print(("Oculto" if a.cmd == "ocultar" else "Visible") + f": {a.producto_id}")
        elif a.cmd == "listar":
            productos = [p for p in cat.productos(a.tienda, incluir_ocultos=a.todos) if p.producto_id not in PRODUCTOS_FIJOS]
            for p in productos:
                oculto = "" if cat.estado(p.producto_id) else "  [oculto]"
                falta = "  [sin descripción]" if not p.descripcion and not p.beneficios else ""
                alt = f"  [grupo: {p.grupo}]" if p.grupo else ""
                print(f"{p.producto_id:9} {_cop(p.precio_cop):>12}  {p.nombre} {p.unidad}{alt}{oculto}{falta}")
            print(f"{len(productos)} producto(s).")
        elif a.cmd == "importar":
            r = cat.importar_archivo(a.tienda, a.archivo, usuario)
            print(f"Agregados: {r['agregados']} · actualizados: {r['actualizados']} · sin cambios: {r['sin_cambios']}")
            for e in r["errores"]:
                print("ERROR  ", e)
            return 1 if r["errores"] else 0
        elif a.cmd == "exportar":
            print(f"{cat.exportar(a.archivo, a.tienda)} producto(s) guardados en {a.archivo}")
        elif a.cmd == "historial":
            for h in cat.historial(a.producto_id):
                print(f"{h['fecha']} · {h['usuario']} · {h['producto_id']} · {h['accion']} {h['detalle']}")
    except ErrorCatalogo as e:
        print(e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
