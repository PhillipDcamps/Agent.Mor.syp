"""Reglas de tarifas y comisiones editables (épica E2, HU-2.1).

Las reglas viven en un libro de Excel que el equipo comercial puede editar sin tocar código:

    hoja               qué define
    -----------------  ---------------------------------------------------------------
    zonas              tarifa total de domicilio por rango de km  (km_desde, km_hasta]. La zona sin km_hasta y con
                       tarifa_km_adicional_cop cobra ese valor por cada km que pase de km_desde (zona D)
    tiendas_domicilio  aporte de la tienda por zona. Con umbral_ticket_cop y rampa_pct el aporte entra gradual
                       según el valor del pedido de esa tienda (sin rampa_pct: todo el aporte desde el umbral)
    comisiones         una regla de comisión por tienda (tipo, porcentaje, mínimo, máximo)
    tramos             escalones de las reglas de tipo "escalonado"
    descuentos         condiciones de la "escalera por comportamiento" (cumple = 1 o 0)
    recargos           recargos publicados (lluvia, hora pico, domingo y festivo, espera, efectivo, segunda parada)
    distancias         km verificados entre la tienda y cada sector

Todas las hojas con `vigente_desde` / `vigente_hasta` (AAAA-MM-DD, opcionales) permiten programar cambios:
la regla que aplica es la vigente en la fecha de la cotización.

Los porcentajes se escriben de 0 a 100 (9 significa 9 %). Los valores en pesos van sin puntos.

El agente NUNCA lee el borrador: solo el archivo publicado (`ReglasPublicadas`). Publicar valida, guarda copia
y deja constancia de quién cambió qué (ver `reglas_admin.py`).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Optional

from .texto import normalizar

TIPOS_COMISION = ("porcentaje_fijo", "escalonado", "valor_fijo", "exito_con_limites", "escalera_comportamiento")
CONDICIONES_RECARGO = ("lluvia", "hora_pico", "domingo_festivo", "espera_en_tienda", "recaudo_efectivo", "segunda_parada")
MODOS_ESCALONADO = ("tramo", "marginal")

HOJAS: dict[str, list[str]] = {
    "zonas": ["zona", "km_desde", "km_hasta", "tarifa_total_cop", "tarifa_km_adicional_cop", "pago_domiciliario_cop",
              "pago_km_adicional_cop", "vigente_desde", "vigente_hasta"],
    "tiendas_domicilio": ["tienda_id", "zona", "aporte_cop", "umbral_ticket_cop", "rampa_pct", "vigente_desde", "vigente_hasta"],
    "comisiones": ["regla_id", "tienda_id", "tipo", "porcentaje", "piso_pct", "valor_fijo_cop", "minimo_cop",
                   "maximo_cop", "modo", "vigente_desde", "vigente_hasta", "nota"],
    "tramos": ["regla_id", "hasta_cop", "porcentaje"],
    "descuentos": ["regla_id", "condicion", "descuento_pp", "cumple"],
    "recargos": ["recargo_id", "nombre", "condicion", "valor_cop", "lo_paga", "pago_domiciliario_cop", "umbral_cop",
                 "vigente_desde", "vigente_hasta"],
    "distancias": ["tienda_id", "sector", "km"],
}
# Lo que se agregó en v0.3.1: un libro de la versión anterior sigue pudiéndose leer (queda vacío o con valores por defecto).
HOJAS_OPCIONALES = {"descuentos", "recargos"}
COLUMNAS_OPCIONALES = {"tarifa_km_adicional_cop", "pago_domiciliario_cop", "pago_km_adicional_cop", "umbral_ticket_cop",
                       "rampa_pct", "piso_pct"}


# ---------------------------------------------------------------- modelos
@dataclass(frozen=True)
class Zona:
    zona: str
    km_desde: Decimal
    km_hasta: Optional[Decimal]          # None = sin límite (solo si tiene tarifa por km adicional)
    tarifa_total_cop: int
    desde: Optional[date] = None
    hasta: Optional[date] = None
    tarifa_km_adicional_cop: int = 0     # por cada km (o fracción) que pase de km_desde
    pago_domiciliario_cop: Optional[int] = None   # INTERNO: lo que se le paga al domiciliario
    pago_km_adicional_cop: int = 0

    def contiene(self, km: Decimal) -> bool:
        return (self.km_desde < km and (self.km_hasta is None or km <= self.km_hasta)) or (km == 0 and self.km_desde == 0)

    def km_extra(self, km: Decimal) -> int:
        if self.tarifa_km_adicional_cop <= 0 or km <= self.km_desde:
            return 0
        return int((km - self.km_desde).to_integral_value(rounding=ROUND_CEILING))

    def tarifa_para_km(self, km: Decimal) -> int:
        return self.tarifa_total_cop + self.km_extra(km) * self.tarifa_km_adicional_cop

    def pago_para_km(self, km: Decimal) -> Optional[int]:
        if self.pago_domiciliario_cop is None:
            return None
        return self.pago_domiciliario_cop + self.km_extra(km) * self.pago_km_adicional_cop


@dataclass(frozen=True)
class AporteZona:
    tienda_id: str
    zona: str
    aporte_cop: int                      # aporte máximo de la tienda
    desde: Optional[date] = None
    hasta: Optional[date] = None
    umbral_ticket_cop: int = 0           # por debajo de este valor del pedido la tienda no aporta
    rampa_pct: Optional[Decimal] = None  # % del excedente sobre el umbral que se aporta; None = todo el aporte desde el umbral


def aporte_para_ticket(a: AporteZona, ticket_cop: int) -> int:
    """Aporte de la tienda según el valor de SU pedido: 0 bajo el umbral y luego entra gradual hasta el máximo."""
    if ticket_cop < a.umbral_ticket_cop:
        return 0
    if a.rampa_pct is None:
        return a.aporte_cop
    return min(a.aporte_cop, a_pesos(Decimal(ticket_cop - a.umbral_ticket_cop) * a.rampa_pct / 100))


@dataclass(frozen=True)
class Tramo:
    hasta_cop: Optional[int]  # None = sin límite superior
    porcentaje: Decimal


@dataclass(frozen=True)
class Descuento:
    condicion: str
    descuento_pp: Decimal                # puntos porcentuales que baja la comisión si se cumple
    cumple: bool


@dataclass(frozen=True)
class Recargo:
    recargo_id: str
    nombre: str
    condicion: str
    valor_cop: int
    lo_paga: str                         # "cliente" o "tienda"
    pago_domiciliario_cop: int           # INTERNO: parte que va al domiciliario
    umbral_cop: Optional[int] = None     # solo recaudo_efectivo: aplica si el efectivo a recaudar supera este valor
    desde: Optional[date] = None
    hasta: Optional[date] = None


@dataclass(frozen=True)
class ReglaComision:
    regla_id: str
    tienda_id: str
    tipo: str
    porcentaje: Optional[Decimal] = None
    valor_fijo_cop: Optional[int] = None
    minimo_cop: Optional[int] = None
    maximo_cop: Optional[int] = None
    modo: str = "tramo"
    tramos: tuple = ()
    desde: Optional[date] = None
    hasta: Optional[date] = None
    nota: str = ""
    piso_pct: Optional[Decimal] = None   # solo escalera_comportamiento: la comisión nunca baja de este %
    descuentos: tuple = ()


@dataclass(frozen=True)
class Distancia:
    tienda_id: str
    sector: str
    km: Decimal


# ---------------------------------------------------------------- utilidades
def a_pesos(valor: Decimal) -> int:
    """Redondeo comercial a pesos enteros (0,5 sube)."""
    return int(valor.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def vigente(desde: Optional[date], hasta: Optional[date], fecha: date) -> bool:
    return (desde is None or desde <= fecha) and (hasta is None or fecha <= hasta)


def _solapan(a_desde, a_hasta, b_desde, b_hasta) -> bool:
    return ((a_hasta is None or b_desde is None or b_desde <= a_hasta)
            and (b_hasta is None or a_desde is None or a_desde <= b_hasta))


def _vacio(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


# ---------------------------------------------------------------- validación
def validar(tablas: dict[str, list[dict]], tiendas_validas: Optional[set[str]] = None):
    """Valida todas las hojas. Devuelve (errores, advertencias, datos).

    Si hay errores NO se puede publicar. Cada mensaje dice hoja y fila para que el equipo lo encuentre en Excel.
    `datos` contiene los objetos ya convertidos (solo útil si no hubo errores).
    """
    errores: list[str] = []
    avisos: list[str] = []

    def err(hoja, fila, msg):
        errores.append(f"Hoja '{hoja}', fila {fila}: {msg}")

    def num(hoja, fila, campo, valor, *, obligatorio=True, minimo=None, maximo=None, entero=False):
        if _vacio(valor):
            if obligatorio:
                err(hoja, fila, f"falta '{campo}'.")
            return None
        try:
            d = Decimal(str(valor).strip().replace(",", ".")) if not isinstance(valor, (int, float, Decimal)) else Decimal(str(valor))
        except Exception:
            err(hoja, fila, f"'{campo}' debe ser un número (llegó '{valor}').")
            return None
        if entero and d != d.to_integral_value():
            err(hoja, fila, f"'{campo}' debe ser un valor entero en pesos (llegó {valor}).")
            return None
        if minimo is not None and d < minimo:
            err(hoja, fila, f"'{campo}' no puede ser menor que {minimo} (llegó {valor}).")
            return None
        if maximo is not None and d > maximo:
            err(hoja, fila, f"'{campo}' no puede ser mayor que {maximo} (llegó {valor}).")
            return None
        return d

    def fecha(hoja, fila, campo, valor):
        if _vacio(valor):
            return None
        if isinstance(valor, datetime):
            return valor.date()
        if isinstance(valor, date):
            return valor
        try:
            return date.fromisoformat(str(valor).strip()[:10])
        except ValueError:
            err(hoja, fila, f"'{campo}' debe tener formato AAAA-MM-DD (llegó '{valor}').")
            return None

    def vigencia(hoja, fila, r):
        d, h = fecha(hoja, fila, "vigente_desde", r.get("vigente_desde")), fecha(hoja, fila, "vigente_hasta", r.get("vigente_hasta"))
        if d and h and d > h:
            err(hoja, fila, "'vigente_desde' no puede ser posterior a 'vigente_hasta'.")
        return d, h

    def tienda_ok(hoja, fila, tienda_id):
        if _vacio(tienda_id):
            err(hoja, fila, "falta 'tienda_id'.")
            return None
        tienda_id = str(tienda_id).strip()
        if tiendas_validas is not None and tienda_id not in tiendas_validas:
            err(hoja, fila, f"la tienda '{tienda_id}' no existe (válidos: {', '.join(sorted(tiendas_validas))}).")
            return None
        return tienda_id

    filas = lambda hoja: tablas.get(hoja, [])

    # ---- zonas
    zonas: list[tuple[int, Zona]] = []
    for r in filas("zonas"):
        n = r["_fila"]
        nombre = None if _vacio(r.get("zona")) else str(r["zona"]).strip().upper()
        if nombre is None:
            err("zonas", n, "falta el nombre de la zona.")
        kd = num("zonas", n, "km_desde", r.get("km_desde"), minimo=Decimal(0))
        adicional = num("zonas", n, "tarifa_km_adicional_cop", r.get("tarifa_km_adicional_cop"), obligatorio=False,
                        minimo=Decimal(0), entero=True)
        abierta = _vacio(r.get("km_hasta"))
        kh = None
        if abierta:
            if not adicional:
                err("zonas", n, "falta 'km_hasta' (solo la zona con 'tarifa_km_adicional_cop' puede quedar sin límite).")
        else:
            kh = num("zonas", n, "km_hasta", r.get("km_hasta"), minimo=Decimal(0))
        tarifa = num("zonas", n, "tarifa_total_cop", r.get("tarifa_total_cop"), minimo=Decimal(1), entero=True)
        pago = num("zonas", n, "pago_domiciliario_cop", r.get("pago_domiciliario_cop"), obligatorio=False,
                   minimo=Decimal(0), entero=True)
        pago_km = num("zonas", n, "pago_km_adicional_cop", r.get("pago_km_adicional_cop"), obligatorio=False,
                      minimo=Decimal(0), entero=True)
        d, h = vigencia("zonas", n, r)
        if kd is not None and kh is not None and kd >= kh:
            err("zonas", n, f"km_desde ({kd}) debe ser menor que km_hasta ({kh}).")
            continue
        if pago is not None and tarifa is not None and pago > tarifa:
            avisos.append(f"Hoja 'zonas', fila {n}: el pago al domiciliario ({pago}) supera la tarifa total ({tarifa}); la zona daría pérdida.")
        if pago is None:
            avisos.append(f"Hoja 'zonas', fila {n}: sin 'pago_domiciliario_cop' el margen del domicilio no se puede calcular.")
        if nombre and kd is not None and tarifa is not None and (kh is not None or (abierta and adicional)):
            zonas.append((n, Zona(nombre, kd, kh, int(tarifa), d, h, int(adicional or 0),
                                  int(pago) if pago is not None else None, int(pago_km or 0))))
    INF = Decimal("Infinity")
    for i, (n1, a) in enumerate(zonas):
        for n2, b in zonas[i + 1:]:
            if not _solapan(a.desde, a.hasta, b.desde, b.hasta):
                continue
            if a.zona == b.zona:
                err("zonas", n2, f"la zona {b.zona} está repetida (también en la fila {n1}) con vigencias que se cruzan.")
            elif a.km_desde < (b.km_hasta if b.km_hasta is not None else INF) and b.km_desde < (a.km_hasta if a.km_hasta is not None else INF):
                err("zonas", n2, f"las zonas {a.zona} ({a.km_desde}-{a.km_hasta if a.km_hasta is not None else 'sin límite'} km, fila {n1}) "
                                 f"y {b.zona} ({b.km_desde}-{b.km_hasta if b.km_hasta is not None else 'sin límite'} km) se traslapan.")
    # huecos entre zonas vigentes hoy (solo advertencia)
    hoy = date.today()
    activas = sorted((z for _, z in zonas if vigente(z.desde, z.hasta, hoy)), key=lambda z: z.km_desde)
    for a, b in zip(activas, activas[1:]):
        if a.km_hasta is not None and a.km_hasta < b.km_desde:
            avisos.append(f"Hoja 'zonas': entre {a.km_hasta} y {b.km_desde} km no hay ninguna zona; esos envíos no tendrían tarifa.")
    nombres_zona = {z.zona for _, z in zonas}

    # ---- tiendas_domicilio
    aportes: list[tuple[int, AporteZona]] = []
    for r in filas("tiendas_domicilio"):
        n = r["_fila"]
        aid = tienda_ok("tiendas_domicilio", n, r.get("tienda_id"))
        z = None if _vacio(r.get("zona")) else str(r["zona"]).strip().upper()
        if z is None:
            err("tiendas_domicilio", n, "falta 'zona'.")
        elif z not in nombres_zona:
            err("tiendas_domicilio", n, f"la zona '{z}' no existe en la hoja 'zonas'.")
            z = None
        ap = num("tiendas_domicilio", n, "aporte_cop", r.get("aporte_cop"), minimo=Decimal(0), entero=True)
        umbral = num("tiendas_domicilio", n, "umbral_ticket_cop", r.get("umbral_ticket_cop"), obligatorio=False,
                     minimo=Decimal(0), entero=True)
        rampa = num("tiendas_domicilio", n, "rampa_pct", r.get("rampa_pct"), obligatorio=False,
                    minimo=Decimal(0), maximo=Decimal(100))
        if rampa is not None and not umbral:
            avisos.append(f"Hoja 'tiendas_domicilio', fila {n}: hay rampa pero no umbral; la rampa se aplicará desde $0 del pedido.")
        d, h = vigencia("tiendas_domicilio", n, r)
        if aid and z and ap is not None:
            aportes.append((n, AporteZona(aid, z, int(ap), d, h, int(umbral or 0), rampa)))
    for i, (n1, a) in enumerate(aportes):
        for n2, b in aportes[i + 1:]:
            if a.tienda_id == b.tienda_id and a.zona == b.zona and _solapan(a.desde, a.hasta, b.desde, b.hasta):
                err("tiendas_domicilio", n2, f"{b.tienda_id} tiene la zona {b.zona} repetida (también en la fila {n1}) con vigencias que se cruzan.")
    tarifas_por_zona = {z.zona: z.tarifa_total_cop for _, z in zonas}
    for n, a in aportes:
        if a.aporte_cop > tarifas_por_zona.get(a.zona, 10**12):
            avisos.append(f"Hoja 'tiendas_domicilio', fila {n}: el aporte ({a.aporte_cop}) supera la tarifa de la zona {a.zona}; el cliente pagaría 0.")

    # ---- tramos (agrupados por regla)
    tramos_por_regla: dict[str, list[tuple[int, Tramo]]] = {}
    for r in filas("tramos"):
        n = r["_fila"]
        if _vacio(r.get("regla_id")):
            err("tramos", n, "falta 'regla_id'.")
            continue
        hasta = num("tramos", n, "hasta_cop", r.get("hasta_cop"), obligatorio=False, minimo=Decimal(1), entero=True)
        pct = num("tramos", n, "porcentaje", r.get("porcentaje"), minimo=Decimal(0), maximo=Decimal(100))
        if pct is not None:
            tramos_por_regla.setdefault(str(r["regla_id"]).strip(), []).append(
                (n, Tramo(int(hasta) if hasta is not None else None, pct)))

    # ---- descuentos de la escalera (agrupados por regla)
    desc_por_regla: dict[str, list[tuple[int, Descuento]]] = {}
    for r in filas("descuentos"):
        n = r["_fila"]
        if _vacio(r.get("regla_id")):
            err("descuentos", n, "falta 'regla_id'.")
            continue
        if _vacio(r.get("condicion")):
            err("descuentos", n, "falta 'condicion'.")
            continue
        pp = num("descuentos", n, "descuento_pp", r.get("descuento_pp"), minimo=Decimal(0), maximo=Decimal(100))
        bruto = str(r.get("cumple")).strip().lower() if not _vacio(r.get("cumple")) else ""
        if bruto in ("1", "1.0", "si", "sí", "true", "verdadero"):
            cumple = True
        elif bruto in ("0", "0.0", "no", "false", "falso"):
            cumple = False
        else:
            err("descuentos", n, f"'cumple' debe ser 1 o 0 (llegó '{r.get('cumple')}').")
            continue
        rid = str(r["regla_id"]).strip()
        cond = str(r["condicion"]).strip()
        if any(d.condicion == cond for _, d in desc_por_regla.get(rid, [])):
            err("descuentos", n, f"la condición '{cond}' está repetida en la regla '{rid}'.")
            continue
        if pp is not None:
            desc_por_regla.setdefault(rid, []).append((n, Descuento(cond, pp, cumple)))

    # ---- comisiones
    reglas: list[tuple[int, ReglaComision]] = []
    ids_vistos: dict[str, int] = {}
    for r in filas("comisiones"):
        n = r["_fila"]
        rid = None if _vacio(r.get("regla_id")) else str(r["regla_id"]).strip()
        if rid is None:
            err("comisiones", n, "falta 'regla_id'.")
            continue
        if rid in ids_vistos:
            err("comisiones", n, f"el regla_id '{rid}' está repetido (también en la fila {ids_vistos[rid]}).")
            continue
        ids_vistos[rid] = n
        aid = tienda_ok("comisiones", n, r.get("tienda_id"))
        tipo = None if _vacio(r.get("tipo")) else str(r["tipo"]).strip()
        if tipo not in TIPOS_COMISION:
            err("comisiones", n, f"tipo '{tipo}' no válido (usa: {', '.join(TIPOS_COMISION)}).")
            continue
        pct = num("comisiones", n, "porcentaje", r.get("porcentaje"),
                  obligatorio=tipo in ("porcentaje_fijo", "exito_con_limites", "escalera_comportamiento"),
                  minimo=Decimal(0), maximo=Decimal(100))
        piso = num("comisiones", n, "piso_pct", r.get("piso_pct"), obligatorio=tipo == "escalera_comportamiento",
                   minimo=Decimal(0), maximo=Decimal(100))
        if piso is not None and pct is not None and piso > pct:
            err("comisiones", n, f"el piso ({piso} %) no puede ser mayor que el porcentaje base ({pct} %).")
        fijo = num("comisiones", n, "valor_fijo_cop", r.get("valor_fijo_cop"), obligatorio=tipo == "valor_fijo",
                   minimo=Decimal(0), entero=True)
        mn = num("comisiones", n, "minimo_cop", r.get("minimo_cop"), obligatorio=tipo == "exito_con_limites", minimo=Decimal(0), entero=True)
        mx = num("comisiones", n, "maximo_cop", r.get("maximo_cop"), obligatorio=tipo == "exito_con_limites", minimo=Decimal(0), entero=True)
        if mn is not None and mx is not None and mn > mx:
            err("comisiones", n, f"el mínimo ({mn}) no puede ser mayor que el máximo ({mx}).")
        modo = "tramo" if _vacio(r.get("modo")) else str(r["modo"]).strip()
        if tipo == "escalonado" and modo not in MODOS_ESCALONADO:
            err("comisiones", n, f"modo '{modo}' no válido (usa: {', '.join(MODOS_ESCALONADO)}).")
        d, h = vigencia("comisiones", n, r)
        tr = ()
        if tipo == "escalonado":
            lista = tramos_por_regla.get(rid, [])
            if not lista:
                err("comisiones", n, f"la regla '{rid}' es escalonada pero no tiene filas en la hoja 'tramos'.")
            else:
                ordenados = sorted(lista, key=lambda t: (t[1].hasta_cop is None, t[1].hasta_cop or 0))
                limites = [t.hasta_cop for _, t in ordenados]
                if limites.count(None) != 1 or limites[-1] is not None:
                    err("tramos", ordenados[-1][0], f"la regla '{rid}' debe terminar con exactamente un tramo sin 'hasta_cop' (el último, sin límite).")
                finitos = [x for x in limites if x is not None]
                if len(set(finitos)) != len(finitos):
                    err("tramos", ordenados[0][0], f"la regla '{rid}' tiene dos tramos con el mismo 'hasta_cop'.")
                tr = tuple(t for _, t in ordenados)
        ds = ()
        if tipo == "escalera_comportamiento":
            ds = tuple(x for _, x in desc_por_regla.get(rid, []))
        if aid:
            reglas.append((n, ReglaComision(rid, aid, tipo, pct, int(fijo) if fijo is not None else None,
                                            int(mn) if mn is not None else None, int(mx) if mx is not None else None,
                                            modo, tr, d, h, "" if _vacio(r.get("nota")) else str(r["nota"]).strip(),
                                            piso, ds)))
    tipos_por_regla = {r.regla_id: r.tipo for _, r in reglas}
    for rid, lista in desc_por_regla.items():
        if rid not in ids_vistos:
            err("descuentos", lista[0][0], f"la regla '{rid}' no existe en la hoja 'comisiones'.")
        elif tipos_por_regla.get(rid) not in (None, "escalera_comportamiento"):
            err("descuentos", lista[0][0], f"la regla '{rid}' no es de tipo escalera_comportamiento; sus descuentos no se usarían.")
    for rid in tramos_por_regla:
        if rid not in ids_vistos:
            n = tramos_por_regla[rid][0][0]
            err("tramos", n, f"la regla '{rid}' no existe en la hoja 'comisiones'.")
    for i, (n1, a) in enumerate(reglas):
        for n2, b in reglas[i + 1:]:
            if a.tienda_id == b.tienda_id and _solapan(a.desde, a.hasta, b.desde, b.hasta):
                err("comisiones", n2, f"{b.tienda_id} tiene dos reglas de comisión con vigencias que se cruzan "
                                      f"('{a.regla_id}' fila {n1} y '{b.regla_id}'). Cierra la anterior con 'vigente_hasta'.")

    # ---- recargos
    recargos: list[tuple[int, Recargo]] = []
    for r in filas("recargos"):
        n = r["_fila"]
        rid = None if _vacio(r.get("recargo_id")) else str(r["recargo_id"]).strip()
        if rid is None:
            err("recargos", n, "falta 'recargo_id'.")
            continue
        cond = None if _vacio(r.get("condicion")) else str(r["condicion"]).strip()
        if cond not in CONDICIONES_RECARGO:
            err("recargos", n, f"condición '{cond}' no válida (usa: {', '.join(CONDICIONES_RECARGO)}).")
            continue
        valor = num("recargos", n, "valor_cop", r.get("valor_cop"), minimo=Decimal(1), entero=True)
        paga = None if _vacio(r.get("lo_paga")) else str(r["lo_paga"]).strip().lower()
        if paga not in ("cliente", "tienda"):
            err("recargos", n, f"'lo_paga' debe ser cliente o tienda (llegó '{r.get('lo_paga')}').")
        pago_dom = num("recargos", n, "pago_domiciliario_cop", r.get("pago_domiciliario_cop"), obligatorio=False,
                       minimo=Decimal(0), entero=True)
        if pago_dom is not None and valor is not None and pago_dom > valor:
            err("recargos", n, f"el pago al domiciliario ({pago_dom}) no puede superar el valor del recargo ({valor}).")
        umbral = num("recargos", n, "umbral_cop", r.get("umbral_cop"), obligatorio=cond == "recaudo_efectivo",
                     minimo=Decimal(0), entero=True)
        d, h = vigencia("recargos", n, r)
        nombre = str(r.get("nombre") or cond).strip()
        if valor is not None and paga in ("cliente", "tienda"):
            recargos.append((n, Recargo(rid, nombre, cond, int(valor), paga,
                                        int(pago_dom) if pago_dom is not None else int(valor),
                                        int(umbral) if umbral is not None else None, d, h)))
    for i, (n1, a) in enumerate(recargos):
        for n2, b in recargos[i + 1:]:
            if a.recargo_id == b.recargo_id:
                err("recargos", n2, f"el recargo_id '{b.recargo_id}' está repetido (también en la fila {n1}).")
            elif a.condicion == b.condicion and _solapan(a.desde, a.hasta, b.desde, b.hasta):
                err("recargos", n2, f"la condición '{b.condicion}' tiene dos recargos con vigencias que se cruzan (fila {n1}).")

    # ---- distancias
    distancias: list[Distancia] = []
    vistas: dict[tuple, int] = {}
    for r in filas("distancias"):
        n = r["_fila"]
        aid = tienda_ok("distancias", n, r.get("tienda_id"))
        if _vacio(r.get("sector")):
            err("distancias", n, "falta 'sector'.")
            continue
        km = num("distancias", n, "km", r.get("km"), minimo=Decimal(0))
        clave = (aid, normalizar(str(r["sector"])).strip())
        if clave in vistas:
            err("distancias", n, f"el sector '{r['sector']}' está repetido para {aid} (también en la fila {vistas[clave]}).")
            continue
        vistas[clave] = n
        if aid and km is not None:
            distancias.append(Distancia(aid, str(r["sector"]).strip(), km))

    datos = {"zonas": [z for _, z in zonas], "aportes": [a for _, a in aportes],
             "reglas": [r for _, r in reglas], "distancias": distancias, "recargos": [x for _, x in recargos]}
    return errores, avisos, datos


# ---------------------------------------------------------------- repositorio de consulta
class ReglasRepo:
    """Consultas sobre reglas ya validadas. Todas aceptan `fecha` (por defecto hoy)."""

    def __init__(self, datos: dict, origen: str = "semilla", version: str = ""):
        self.zonas: list[Zona] = datos["zonas"]
        self.aportes: list[AporteZona] = datos["aportes"]
        self.reglas: list[ReglaComision] = datos["reglas"]
        self.distancias: list[Distancia] = datos["distancias"]
        self.recargos: list[Recargo] = datos.get("recargos", [])
        self.origen = origen
        self.version = version

    def zonas_en(self, fecha: Optional[date] = None) -> list[Zona]:
        fecha = fecha or date.today()
        return sorted((z for z in self.zonas if vigente(z.desde, z.hasta, fecha)), key=lambda z: z.km_desde)

    def zona_para_km(self, km, fecha: Optional[date] = None) -> Optional[Zona]:
        km = Decimal(str(km))
        for z in self.zonas_en(fecha):
            if z.contiene(km):
                return z
        return None

    def aporte_zona(self, tienda_id: str, zona: str, fecha: Optional[date] = None) -> Optional[AporteZona]:
        """Condiciones del aporte de la tienda para esa zona; None si no la cubre (o no tiene domicilio configurado)."""
        fecha = fecha or date.today()
        for a in self.aportes:
            if a.tienda_id == tienda_id and a.zona == zona and vigente(a.desde, a.hasta, fecha):
                return a
        return None

    def aporte(self, tienda_id: str, zona: str, fecha: Optional[date] = None) -> Optional[int]:
        """Aporte MÁXIMO de la tienda para esa zona; None si no la cubre. El aporte real depende del valor del pedido."""
        a = self.aporte_zona(tienda_id, zona, fecha)
        return a.aporte_cop if a else None

    def recargo(self, condicion: str, fecha: Optional[date] = None) -> Optional[Recargo]:
        fecha = fecha or date.today()
        for r in self.recargos:
            if r.condicion == condicion and vigente(r.desde, r.hasta, fecha):
                return r
        return None

    def tiene_domicilio(self, tienda_id: str, fecha: Optional[date] = None) -> bool:
        fecha = fecha or date.today()
        return any(a.tienda_id == tienda_id and vigente(a.desde, a.hasta, fecha) for a in self.aportes)

    def regla_comision(self, tienda_id: str, fecha: Optional[date] = None) -> Optional[ReglaComision]:
        fecha = fecha or date.today()
        for r in self.reglas:
            if r.tienda_id == tienda_id and vigente(r.desde, r.hasta, fecha):
                return r
        return None

    def distancia_km(self, tienda_id: str, sector: str) -> Optional[Decimal]:
        buscado = normalizar(sector).strip()
        for d in self.distancias:
            if d.tienda_id == tienda_id and normalizar(d.sector).strip() == buscado:
                return d.km
        return None

    @classmethod
    def desde_tablas(cls, tablas: dict[str, list[dict]], tiendas_validas: Optional[set[str]] = None,
                     origen: str = "tablas", version: str = "") -> "ReglasRepo":
        errores, _, datos = validar(tablas, tiendas_validas)
        if errores:
            raise ValueError("Las reglas no son válidas:\n" + "\n".join(errores))
        return cls(datos, origen, version)


# ---------------------------------------------------------------- semilla (propuestas vigentes)
def tablas_semilla() -> dict[str, list[dict]]:
    """Valores PROVISIONALES para Seda & Pecado. Las tarifas de envío y las comisiones están POR DEFINIR: mientras tanto
    se usan como punto de partida las tarifas por zona heredadas del desarrollo de Lexa, para que el flujo de compra se
    pueda probar de punta a punta. No hay reglas de comisión: la de los distribuidores se define aparte
    (mor/distribuidores.py). Se reemplazan publicando un libro de reglas, sin tocar código."""
    umbral = {"umbral_ticket_cop": 35_000, "rampa_pct": 30}
    t = {
        "zonas": [
            {"zona": "A", "km_desde": 0, "km_hasta": 3, "tarifa_total_cop": 7_900, "pago_domiciliario_cop": 5_500},
            {"zona": "B", "km_desde": 3, "km_hasta": 5, "tarifa_total_cop": 10_500, "pago_domiciliario_cop": 7_400},
            {"zona": "C", "km_desde": 5, "km_hasta": 8, "tarifa_total_cop": 13_900, "pago_domiciliario_cop": 9_800},
            # Zona D: desde los 8 km se cobra la tarifa de la zona C más $1.400 por cada km adicional (al domiciliario, $1.000).
            {"zona": "D", "km_desde": 8, "km_hasta": None, "tarifa_total_cop": 13_900, "tarifa_km_adicional_cop": 1_400,
             "pago_domiciliario_cop": 9_800, "pago_km_adicional_cop": 1_000},
        ],
        # PROVISIONAL: aporte de Seda & Pecado al domicilio (hasta $4.500 desde pedidos de $35.000, con rampa del 30 %).
        "tiendas_domicilio": [
            {"tienda_id": "seda_pecado", "zona": z, "aporte_cop": 4_500, **umbral} for z in "ABCD"
        ],
        "comisiones": [],
        "tramos": [],
        "descuentos": [],
        "recargos": [
            {"recargo_id": "REC-LLUVIA", "nombre": "Lluvia", "condicion": "lluvia", "valor_cop": 1_500, "lo_paga": "cliente",
             "pago_domiciliario_cop": 1_500},
            {"recargo_id": "REC-PICO", "nombre": "Hora pico (12-14 h y 19-21 h)", "condicion": "hora_pico", "valor_cop": 1_500,
             "lo_paga": "cliente", "pago_domiciliario_cop": 1_500},
            {"recargo_id": "REC-FESTIVO", "nombre": "Domingo y festivo", "condicion": "domingo_festivo", "valor_cop": 2_000,
             "lo_paga": "cliente", "pago_domiciliario_cop": 2_000},
            {"recargo_id": "REC-ESPERA", "nombre": "Espera en tienda de más de 10 minutos", "condicion": "espera_en_tienda",
             "valor_cop": 1_500, "lo_paga": "tienda", "pago_domiciliario_cop": 1_500},
            {"recargo_id": "REC-EFECTIVO", "nombre": "Recaudo en efectivo de más de $150.000", "condicion": "recaudo_efectivo",
             "valor_cop": 2_000, "lo_paga": "cliente", "pago_domiciliario_cop": 1_000, "umbral_cop": 150_000},
            {"recargo_id": "REC-PARADA", "nombre": "Segunda parada en la misma ruta", "condicion": "segunda_parada",
             "valor_cop": 3_500, "lo_paga": "cliente", "pago_domiciliario_cop": 2_500},
        ],
        "distancias": [],
    }
    return numerar(t)


def numerar(tablas: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """Agrega `_fila` (número de fila en Excel, la 1 es el encabezado) a cada registro que no la traiga."""
    for filas in tablas.values():
        for i, r in enumerate(filas, start=2):
            r.setdefault("_fila", i)
    return tablas


# ---------------------------------------------------------------- Excel
def leer_excel(ruta) -> dict[str, list[dict]]:
    import openpyxl

    wb = openpyxl.load_workbook(ruta, data_only=True, read_only=True)
    faltan = [h for h in HOJAS if h not in wb.sheetnames and h not in HOJAS_OPCIONALES]
    if faltan:
        raise ValueError(f"Al archivo le faltan las hojas: {', '.join(faltan)}.")
    tablas: dict[str, list[dict]] = {}
    for hoja, columnas in HOJAS.items():
        if hoja not in wb.sheetnames:  # libro de la versión anterior
            tablas[hoja] = []
            continue
        filas = list(wb[hoja].iter_rows(values_only=True))
        if not filas:
            raise ValueError(f"La hoja '{hoja}' está vacía (falta el encabezado).")
        encabezado = [str(c).strip() if c is not None else "" for c in filas[0]]
        falt = [c for c in columnas if c not in encabezado and c not in COLUMNAS_OPCIONALES]
        if falt:
            raise ValueError(f"Hoja '{hoja}': faltan las columnas {', '.join(falt)}.")
        registros = []
        for n, fila in enumerate(filas[1:], start=2):
            reg = {encabezado[i]: v for i, v in enumerate(fila) if i < len(encabezado) and encabezado[i]}
            if all(_vacio(v) for v in reg.values()):
                continue
            reg["_fila"] = n
            registros.append(reg)
        tablas[hoja] = registros
    wb.close()
    return tablas


def escribir_excel(tablas: dict[str, list[dict]], ruta) -> None:
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for hoja, columnas in HOJAS.items():
        ws = wb.create_sheet(hoja)
        ws.append(columnas)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1F3A5F")
        for r in tablas.get(hoja, []):
            ws.append([r.get(c) for c in columnas])
        for i, c in enumerate(columnas, start=1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = max(14, len(c) + 4)
        ws.freeze_panes = "A2"
    ayuda = wb.create_sheet("LEEME")
    for linea in __doc__.strip().splitlines():
        ayuda.append([linea])
    ayuda.column_dimensions["A"].width = 120
    Path(ruta).parent.mkdir(parents=True, exist_ok=True)
    wb.save(ruta)


# ---------------------------------------------------------------- reglas publicadas (lo que lee el agente)
RAIZ_DATOS = Path(os.getenv("MOR_DATOS", "datos")) / "reglas"


class ReglasPublicadas:
    """Entrega el `ReglasRepo` vigente. Recarga el archivo publicado si cambió (por fecha de modificación),
    así una publicación aplica en la siguiente cotización sin reiniciar ni desplegar nada.
    Si no hay reglas publicadas (o están dañadas) usa la semilla y deja una advertencia visible."""

    def __init__(self, ruta=None, tiendas_validas: Optional[set[str]] = None, solo_semilla: bool = False):
        self.ruta = Path(ruta) if ruta else RAIZ_DATOS / "actual.xlsx"
        self.tiendas_validas = tiendas_validas
        self.solo_semilla = solo_semilla  # el banco de pruebas lo usa para que el resultado no dependa de archivos locales
        self._repo: Optional[ReglasRepo] = None
        self._mtime: Optional[float] = None
        self.advertencia: str = ""

    def _semilla(self, motivo: str) -> ReglasRepo:
        self.advertencia = motivo
        return ReglasRepo.desde_tablas(tablas_semilla(), self.tiendas_validas, origen="semilla", version="semilla")

    def repo(self) -> ReglasRepo:
        if self.solo_semilla:
            if self._repo is None:
                self._repo = ReglasRepo.desde_tablas(tablas_semilla(), self.tiendas_validas, origen="semilla", version="semilla")
            return self._repo
        try:
            mtime = self.ruta.stat().st_mtime
        except FileNotFoundError:
            if self._repo is None or self._repo.origen != "semilla":
                self._repo = self._semilla(f"No hay reglas publicadas en {self.ruta}; se usan los valores de las propuestas.")
                self._mtime = None
            return self._repo
        if self._repo is None or mtime != self._mtime:
            try:
                self._repo = ReglasRepo.desde_tablas(leer_excel(self.ruta), self.tiendas_validas, origen=str(self.ruta),
                                                     version=datetime.fromtimestamp(mtime).strftime("%Y%m%d-%H%M%S"))
                self.advertencia = ""
            except Exception as e:  # archivo dañado o inválido: no se cae la venta
                if self._repo is None or self._repo.origen == "semilla":
                    self._repo = self._semilla(f"Las reglas publicadas no se pudieron leer ({e}); se usan los valores de las propuestas.")
                else:
                    self.advertencia = f"El archivo publicado cambió pero no es válido ({e}); se mantiene la versión anterior."
            self._mtime = mtime
        return self._repo
