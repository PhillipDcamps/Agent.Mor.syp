"""Administración del registro interno de distribuidores (línea de comandos).

    python -m mor.distribuidor_admin agregar --nombre "Ana Gómez" --telefono 3001234567 --municipio Envigado [--comision 10]
    python -m mor.distribuidor_admin listar [--todos]
    python -m mor.distribuidor_admin ver DIS-001
    python -m mor.distribuidor_admin editar DIS-001 --comision 12
    python -m mor.distribuidor_admin desactivar DIS-001          # deja de identificarse ante Mor
    python -m mor.distribuidor_admin activar DIS-001
    python -m mor.distribuidor_admin historial [DIS-001]

La comisión es un porcentaje de 0 a 100 (10 = 10 %). Si se deja vacía queda «por definir». Es un dato interno: Mor no
la conoce ni la menciona. El ID (DIS-001) es el que el distribuidor le da a Mor por WhatsApp para identificarse.
"""
from __future__ import annotations

import argparse
import getpass
import os
from typing import Optional

from .distribuidores import ErrorDistribuidor, RegistroDistribuidores


def _comision(d) -> str:
    return "por definir" if d.comision_pct is None else f"{d.comision_pct:g} %"


def main(argv: Optional[list[str]] = None, registro: Optional[RegistroDistribuidores] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mor.distribuidor_admin", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    usuario = os.getenv("MOR_USUARIO") or getpass.getuser()
    p = sub.add_parser("agregar")
    p.add_argument("--nombre", required=True)
    for c in ("telefono", "municipio", "barrio", "notas", "comision", "id"):
        p.add_argument(f"--{c}", default="")
    p = sub.add_parser("listar"); p.add_argument("--todos", action="store_true", help="incluye los desactivados")
    sub.add_parser("ver").add_argument("distribuidor_id")
    p = sub.add_parser("editar"); p.add_argument("distribuidor_id")
    for c in ("nombre", "telefono", "municipio", "barrio", "notas", "comision"):
        p.add_argument(f"--{c}")
    sub.add_parser("desactivar").add_argument("distribuidor_id")
    sub.add_parser("activar").add_argument("distribuidor_id")
    sub.add_parser("historial").add_argument("distribuidor_id", nargs="?")
    a = ap.parse_args(argv)
    reg = registro or RegistroDistribuidores()
    try:
        if a.cmd == "agregar":
            d = reg.agregar(a.nombre, a.telefono, a.municipio, a.barrio, a.comision or None, a.notas, usuario,
                            distribuidor_id=a.id or None)
            print(f"Agregado {d.distribuidor_id} · {d.nombre} · comisión {_comision(d)}")
        elif a.cmd == "listar":
            for d in reg.listar(a.todos):
                estado = "" if d.activo else " (desactivado)"
                print(f"{d.distribuidor_id}  {d.nombre}  {d.municipio}  comisión {_comision(d)}{estado}")
        elif a.cmd == "ver":
            d = reg.obtener(a.distribuidor_id, incluir_inactivos=True)
            if d is None:
                print("No existe ese distribuidor."); return 1
            print(d.model_dump_json(indent=2))
        elif a.cmd == "editar":
            cambios = {k: v for k, v in (("nombre", a.nombre), ("telefono", a.telefono), ("municipio", a.municipio),
                                         ("barrio", a.barrio), ("notas", a.notas), ("comision_pct", a.comision))
                       if v is not None}
            d = reg.actualizar(a.distribuidor_id, usuario, **cambios)
            print(f"Actualizado {d.distribuidor_id} · comisión {_comision(d)}")
        elif a.cmd in ("desactivar", "activar"):
            d = reg.cambiar_estado(a.distribuidor_id, a.cmd == "activar", usuario)
            print(f"{d.distribuidor_id} {'activado' if d.activo else 'desactivado'}")
        else:
            for h in reg.historial(a.distribuidor_id):
                print(f"{h['fecha']}  {h['usuario']}  {h['distribuidor_id']}  {h['accion']}  {h['detalle']}")
    except ErrorDistribuidor as e:
        print(f"Error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
