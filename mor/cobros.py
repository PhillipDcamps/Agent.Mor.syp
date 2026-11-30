"""Cálculo único de cobros (épica E2, HU-2.2 y HU-2.3).

Una sola función (`calcular_cobro`) produce subtotal, domicilio, recargos, comisión interna y total del cliente.
Mismo pedido + mismas reglas + misma fecha = mismo resultado, siempre, con el desglose paso a paso.

La comisión interna, el pago al domiciliario y el reparto de los recargos viven en `Cobro.comisiones` /
`traza_interna()`. Lo que ve el cliente y el modelo de lenguaje es `vista_cliente()`, que no los contiene.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Callable, Iterable, Optional

from . import data
from .reglas import CONDICIONES_RECARGO, ReglaComision, ReglasRepo, a_pesos, aporte_para_ticket
from .texto import normalizar

# Horas pico publicadas: 12-14 h y 19-21 h (la hora de fin no entra).
HORAS_PICO = ((12, 14), (19, 21))
CONDICIONES_PEDIBLES = tuple(c for c in CONDICIONES_RECARGO if c != "espera_en_tienda")  # la espera la paga la tienda, no el cliente


def _cop(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def _pct(d: Decimal) -> str:
    return format(d.normalize(), "f").replace(".", ",")


def condiciones_por_fecha(fecha_hora: str) -> set[str]:
    """Condiciones de recargo que se deducen de la fecha y hora de entrega (AAAA-MM-DDTHH:MM): domingo y hora pico.
    Los festivos no se deducen: los informa el cliente."""
    f = datetime.fromisoformat(fecha_hora)
    out = set()
    if f.weekday() == 6:
        out.add("domingo_festivo")
    if any(a <= f.hour < b for a, b in HORAS_PICO):
        out.add("hora_pico")
    return out


# ---------------------------------------------------------------- comisiones (HU-2.2)
@dataclass
class Comision:
    tienda_id: str
    regla_id: str
    tipo: str
    base_cop: int
    comision_cop: int
    pasos: list[str] = field(default_factory=list)


def calcular_comision(regla: ReglaComision, base_cop: int, cerrado: bool = True) -> Comision:
    """Aplica una regla a una base en pesos. Para 'exito_con_limites' la base es la comisión de arriendo del
    tienda y solo se cobra si el negocio se cerró (`cerrado=True`); si no, es $0."""
    base = Decimal(base_cop)
    pasos: list[str] = []
    if regla.tipo == "porcentaje_fijo":
        valor = base * regla.porcentaje / 100
        pasos.append(f"{_pct(regla.porcentaje)}% de {_cop(base_cop)} = {_cop(a_pesos(valor))}")
    elif regla.tipo == "valor_fijo":
        valor = Decimal(regla.valor_fijo_cop)
        pasos.append(f"Valor fijo {_cop(regla.valor_fijo_cop)}")
    elif regla.tipo == "escalonado":
        if regla.modo == "marginal":
            valor, anterior = Decimal(0), 0
            for t in regla.tramos:
                techo = t.hasta_cop if t.hasta_cop is not None else base_cop
                parte = max(min(base_cop, techo) - anterior, 0)
                if parte:
                    valor += Decimal(parte) * t.porcentaje / 100
                    pasos.append(f"Tramo {_cop(anterior)}–{_cop(techo) if t.hasta_cop is not None else 'sin límite'}: "
                                 f"{_cop(parte)} al {_pct(t.porcentaje)}%")
                anterior = techo
                if base_cop <= techo:
                    break
        else:  # modo "tramo": todo el valor al porcentaje del tramo en que cae
            t = next((t for t in regla.tramos if t.hasta_cop is None or base_cop <= t.hasta_cop), regla.tramos[-1])
            valor = base * t.porcentaje / 100
            limite = f"hasta {_cop(t.hasta_cop)}" if t.hasta_cop is not None else "sin límite superior"
            pasos.append(f"Tramo {limite}: {_pct(t.porcentaje)}% de {_cop(base_cop)} = {_cop(a_pesos(valor))}")
    elif regla.tipo == "exito_con_limites":
        if not cerrado:
            return Comision(regla.tienda_id, regla.regla_id, regla.tipo, base_cop, 0,
                            ["Cobro por éxito: el negocio no se cerró, $0"])
        valor = base * regla.porcentaje / 100
        pasos.append(f"{_pct(regla.porcentaje)}% de {_cop(base_cop)} = {_cop(a_pesos(valor))}")
    elif regla.tipo == "escalera_comportamiento":
        cumplidos = [d for d in regla.descuentos if d.cumple]
        bajada = sum((d.descuento_pp for d in cumplidos), Decimal(0))
        tasa = max(regla.piso_pct, regla.porcentaje - bajada)
        detalle = " ".join(f"− {_pct(d.descuento_pp)} ({d.condicion})" for d in cumplidos) or "sin descuentos cumplidos"
        pasos.append(f"Escalera: {_pct(regla.porcentaje)}% {detalle} = {_pct(regla.porcentaje - bajada)}%"
                     + (f"; piso {_pct(regla.piso_pct)}% aplicado" if regla.porcentaje - bajada < regla.piso_pct else ""))
        valor = base * tasa / 100
        pasos.append(f"{_pct(tasa)}% de {_cop(base_cop)} = {_cop(a_pesos(valor))}")
    else:  # no debería ocurrir: validar() ya lo rechaza
        raise ValueError(f"Tipo de regla desconocido: {regla.tipo}")

    resultado = a_pesos(valor)
    if regla.minimo_cop is not None and resultado < regla.minimo_cop:
        pasos.append(f"Mínimo {_cop(regla.minimo_cop)} aplicado")
        resultado = regla.minimo_cop
    if regla.maximo_cop is not None and resultado > regla.maximo_cop:
        pasos.append(f"Tope máximo {_cop(regla.maximo_cop)} aplicado")
        resultado = regla.maximo_cop
    return Comision(regla.tienda_id, regla.regla_id, regla.tipo, base_cop, resultado, pasos)


# ---------------------------------------------------------------- domicilio
def distancia_km(repo: ReglasRepo, tienda_id: str, sector: str) -> Optional[Decimal]:
    """Km verificados: primero la hoja 'distancias' de las reglas publicadas; luego data.DISTANCIAS_KM
    (tabla local de ajustes, la usan las pruebas)."""
    km = repo.distancia_km(tienda_id, sector)
    if km is not None:
        return km
    buscado = normalizar(sector).strip()
    for k, v in data.DISTANCIAS_KM.get(tienda_id, {}).items():
        if normalizar(k).strip() == buscado:
            return Decimal(str(v))
    return None


MSG_SIN_DISTANCIA = ("No tengo verificada la distancia a ese sector, así que no puedo dar el costo del domicilio. "
                     "Pídele al cliente la dirección completa (calle o carrera con número, barrio y municipio). "
                     "No estimes distancias.")
MSG_SIN_COBERTURA = ("Esa distancia queda fuera de la cobertura de esta tienda. Dile al cliente que la entrega que manejas "
                     "es dentro del Valle de Aburrá y no des costos.")


def calcular_domicilio_tienda(repo: ReglasRepo, tienda_id: str, sector: Optional[str] = None, km=None,
                              fecha: Optional[date] = None, ticket_cop: Optional[int] = None,
                              resolver_km: Optional[Callable] = None) -> dict:
    """Tarifa de domicilio y lo que paga el cliente. Lanza ValueError con el mensaje que Mor debe seguir.

    `ticket_cop` es el valor del pedido de ESE tienda: el aporte de la tienda depende de él (umbral y rampa). Si no se
    conoce, `aporte_tienda_cop` y `paga_cliente_cop` quedan en None y se informa el aporte máximo.
    `resolver_km(tienda_id, sector)` calcula los km (por ejemplo con el mapa) cuando el sector no está en la tabla de
    distancias verificadas; devuelve un objeto con `.km`, `.precision` y `.aproximada`, o lanza ValueError.
    """
    fecha = fecha or date.today()
    if not repo.tiene_domicilio(tienda_id, fecha):
        raise ValueError("Esta tienda no tiene domicilio local configurado.")
    distancia = {"metodo": "forzada" if km is not None else "tabla"}
    if km is None:
        km = distancia_km(repo, tienda_id, sector or "")
        if km is None:
            if resolver_km is None or not (sector or "").strip():
                raise ValueError(MSG_SIN_DISTANCIA)
            calculada = resolver_km(tienda_id, sector)       # puede lanzar ValueError con el mensaje que Mor debe seguir
            km = calculada.km
            distancia = {"metodo": "calculada", "precision": calculada.precision, "aproximada": calculada.aproximada}
    km = Decimal(str(km))
    zona = repo.zona_para_km(km, fecha)
    if zona is None:
        raise ValueError("Esa distancia queda fuera de la cobertura de domicilios. Dile al cliente que la entrega que manejas es "
                         "dentro del Valle de Aburrá y no des costos.")
    ap = repo.aporte_zona(tienda_id, zona.zona, fecha)
    if ap is None:
        raise ValueError(MSG_SIN_COBERTURA)
    tarifa = zona.tarifa_para_km(km)
    aporte = aporte_para_ticket(ap, ticket_cop) if ticket_cop is not None else None
    pago = zona.pago_para_km(km)
    return {"zona": zona.zona, "km": float(km), "distancia": distancia, "km_adicionales": zona.km_extra(km),
            "tarifa_total_cop": tarifa,
            "aporte_maximo_tienda_cop": ap.aporte_cop, "aporte_tienda_cop": aporte,
            "paga_cliente_cop": max(tarifa - aporte, 0) if aporte is not None else None,
            "pago_domiciliario_cop": pago}


# ---------------------------------------------------------------- cobro completo (HU-2.3)
@dataclass
class Cobro:
    fecha: date
    version_reglas: str
    lineas: list[dict]
    subtotal_cop: int
    domicilios: list[dict]            # uno por tienda con entrega calculada
    domicilio_pendiente: str          # texto si no se pudo calcular; "" si todo bien o no se pidió
    domicilio_solicitado: bool
    comisiones: list[Comision]        # INTERNO
    recargos: list[dict] = field(default_factory=list)   # todos los aplicados; "lo_paga" dice quién los asume
    condiciones_sin_domicilio: list[str] = field(default_factory=list)

    @property
    def domicilio_tarifa_total_cop(self) -> int:
        return sum(d["tarifa_total_cop"] for d in self.domicilios)

    @property
    def domicilio_paga_cliente_cop(self) -> int:
        return sum(d["paga_cliente_cop"] for d in self.domicilios)

    @property
    def domicilio_pago_domiciliario_cop(self) -> int:
        return sum(d["pago_domiciliario_cop"] or 0 for d in self.domicilios)

    @property
    def recargos_cliente_cop(self) -> int:
        return sum(r["valor_cop"] for r in self.recargos if r["lo_paga"] == "cliente")

    @property
    def comision_interna_cop(self) -> int:
        return sum(c.comision_cop for c in self.comisiones)

    @property
    def total_cliente_cop(self) -> Optional[int]:
        """Lo que paga el cliente. None si pidió domicilio y aún no se pudo calcular (no hay total confiable)."""
        if self.domicilio_solicitado and self.domicilio_pendiente:
            return None
        return self.subtotal_cop + self.domicilio_paga_cliente_cop + self.recargos_cliente_cop

    def vista_cliente(self) -> dict:
        """Lo único que se entrega al modelo de lenguaje y al cliente. Sin comisiones, sin pagos internos."""
        v: dict = {"lineas": self.lineas, "subtotal_cop": self.subtotal_cop}
        if self.domicilios:
            v["domicilio"] = {
                "tarifa_total_cop": self.domicilio_tarifa_total_cop,
                "paga_cliente_cop": self.domicilio_paga_cliente_cop,
                "detalle": [{"tienda": d["tienda_nombre"], "zona": d["zona"], "distancia_km": d["km"],
                             **({"distancia_aproximada": ("Calculada con el barrio (con direcciones de calle y número el mapa a veces solo ubica el barrio). Si el cliente ya "
                                             "dio la dirección completa, no se la vuelvas a pedir: usa este valor como final. Si solo dio el barrio, "
                                             "pídele la dirección completa y vuelve a calcular.")} if d["distancia"].get("aproximada") else {}),
                             "tarifa_total_cop": d["tarifa_total_cop"],
                             "aporte_tienda_cop": d["aporte_tienda_cop"], "paga_cliente_cop": d["paga_cliente_cop"]}
                            for d in self.domicilios],
            }
        recargos = [{"nombre": r["nombre"], "valor_cop": r["valor_cop"]} for r in self.recargos if r["lo_paga"] == "cliente"]
        if recargos:
            v["recargos"] = recargos
        if self.domicilio_pendiente:
            v["domicilio_pendiente"] = self.domicilio_pendiente
        v["total_cliente_cop"] = self.total_cliente_cop
        if not self.domicilio_solicitado:
            v["nota"] = "El total NO incluye domicilio. Pide el barrio o municipio y vuelve a calcular para dar el total final."
        elif self.domicilio_pendiente:
            v["nota"] = "No hay total final porque falta el costo del domicilio. No sumes ni estimes."
        elif self.condiciones_sin_domicilio:
            v["nota"] = "Los recargos solo se calculan junto con el domicilio."
        return v

    def traza_interna(self) -> dict:
        """Desglose completo para auditoría. NUNCA se muestra al cliente ni al modelo."""
        return {
            "fecha": self.fecha.isoformat(), "version_reglas": self.version_reglas,
            "subtotal_cop": self.subtotal_cop,
            "domicilio_tarifa_total_cop": self.domicilio_tarifa_total_cop,
            "domicilio_paga_cliente_cop": self.domicilio_paga_cliente_cop,
            "domicilio_pago_domiciliario_cop": self.domicilio_pago_domiciliario_cop,
            "recargos_cliente_cop": self.recargos_cliente_cop,
            "comision_interna_cop": self.comision_interna_cop,
            "total_cliente_cop": self.total_cliente_cop,
            "comisiones": [{"tienda_id": c.tienda_id, "regla_id": c.regla_id, "tipo": c.tipo, "base_cop": c.base_cop,
                            "comision_cop": c.comision_cop, "pasos": c.pasos} for c in self.comisiones],
            "domicilios": self.domicilios, "recargos": self.recargos,
        }


def calcular_cobro(repo: ReglasRepo, catalogo, items: Iterable, sector_cliente: Optional[str] = None,
                   fecha: Optional[date] = None, km: Optional[float] = None, condiciones: Iterable[str] = (),
                   resolver_km: Optional[Callable] = None) -> Cobro:
    """Calcula el cobro de un pedido (uno o varios productos, de uno o varias tiendas).

    catalogo: objeto con `obtener(producto_id)` (ver mor/catalogo.py).
    items: objetos o dicts con `producto_id` y `cantidad`. Los productos sin precio no entran
    al subtotal: su cobro es por éxito y se calcula con `calcular_comision`.
    sector_cliente / km: si se da alguno, se calcula el domicilio de cada tienda con entrega. El aporte de cada
    tienda depende del valor de SU parte del pedido.
    condiciones: recargos que aplican (lluvia, hora_pico, domingo_festivo, recaudo_efectivo, segunda_parada).
    resolver_km: ver `calcular_domicilio_tienda`; se usa para sectores o direcciones que no están en la tabla.
    """
    fecha = fecha or date.today()
    condiciones = list(dict.fromkeys(condiciones))
    malas = [c for c in condiciones if c not in CONDICIONES_PEDIBLES]
    if malas:
        raise ValueError(f"Condición de recargo no válida: {', '.join(malas)}. Usa: {', '.join(CONDICIONES_PEDIBLES)}.")
    lineas, por_tienda = [], {}
    for it in items:
        pid = it["producto_id"] if isinstance(it, dict) else it.producto_id
        bruto = it.get("cantidad") if isinstance(it, dict) else it.cantidad
        cant = int(1 if bruto is None else bruto)
        if cant < 1:
            raise ValueError("La cantidad debe ser al menos 1.")
        prod = catalogo.obtener(pid)
        if prod is None:
            raise ValueError(f"El producto {pid} no existe o no está disponible para ofrecer.")
        if prod.precio_cop is None:
            raise ValueError(f"{prod.nombre} no tiene precio fijo: no puedes darle un total. Dile que por ahora no manejas ese producto con precio.")
        sub = prod.precio_cop * cant
        lineas.append({"producto_id": pid, "nombre": prod.nombre, "unidad": prod.unidad, "cantidad": cant,
                       "precio_unitario_cop": prod.precio_cop, "subtotal_cop": sub})
        por_tienda[prod.tienda_id] = por_tienda.get(prod.tienda_id, 0) + sub

    comisiones = []
    for aid, base in por_tienda.items():
        regla = repo.regla_comision(aid, fecha)
        if regla is not None:
            comisiones.append(calcular_comision(regla, base))

    solicitado = bool(sector_cliente) or km is not None
    domicilios, pendiente = [], ""
    if solicitado:
        for aid, base in por_tienda.items():
            if not repo.tiene_domicilio(aid, fecha):
                continue
            try:
                d = calcular_domicilio_tienda(repo, aid, sector_cliente, km, fecha, ticket_cop=base, resolver_km=resolver_km)
            except ValueError as e:
                pendiente = str(e)
                domicilios = []
                break
            domicilios.append({"tienda_id": aid, "tienda_nombre": data.TIENDAS[aid].nombre, "valor_pedido_cop": base, **d})

    recargos, sin_domicilio = [], []
    if domicilios:
        efectivo = sum(l["subtotal_cop"] for l in lineas) + sum(d["paga_cliente_cop"] for d in domicilios)
        for cond in condiciones:
            r = repo.recargo(cond, fecha)
            if r is None:
                continue
            if cond == "recaudo_efectivo" and r.umbral_cop is not None and efectivo <= r.umbral_cop:
                continue  # solo aplica cuando el efectivo a recaudar supera el umbral
            recargos.append({"recargo_id": r.recargo_id, "nombre": r.nombre, "condicion": cond, "valor_cop": r.valor_cop,
                             "lo_paga": r.lo_paga, "pago_domiciliario_cop": r.pago_domiciliario_cop})
    else:
        sin_domicilio = condiciones

    return Cobro(fecha, repo.version, lineas, sum(l["subtotal_cop"] for l in lineas), domicilios,
                 pendiente, solicitado, comisiones, recargos, sin_domicilio)
