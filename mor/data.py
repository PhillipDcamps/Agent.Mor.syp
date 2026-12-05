"""Almacén en memoria con datos de demostración.

IMPORTANTE: los productos los carga Seda & Pecado a mano en el catálogo (mor/catalogo.py). Las tarifas de envío y las
comisiones de los distribuidores están POR DEFINIR (ver mor/reglas.py y mor/distribuidores.py).
"""
import uuid
from dataclasses import dataclass, field

from .catalogo import Catalogo
from .distribuidores import RegistroDistribuidores
from .reglas import ReglasPublicadas
from .ubicacion import ServicioDistancia
from .models import (
    Tienda, Cita, Consentimiento, Cotizacion, Escalamiento, Lead,
    Producto, Resultado, Seguimiento,
)


def nuevo_id(prefijo: str, largo: int = 8) -> str:
    return f"{prefijo}-{uuid.uuid4().hex[:largo]}"


# ---------------------------------------------------------------- tienda
# Mor vende solo el inventario de Seda & Pecado. La estructura admite más de una tienda (código heredado de Lexa), pero
# en esta versión hay una sola. Los distribuidores NO son tiendas: son un registro interno (mor/distribuidores.py).
TIENDA_PRINCIPAL = "seda_pecado"
TIENDAS: dict[str, Tienda] = {
    "seda_pecado": Tienda(
        tienda_id="seda_pecado",
        nombre="Seda & Pecado",
        sector="Cosmética sensual y lencería",
        servicios=["Venta de cosmética sensual y lencería", "Domicilio en el Valle de Aburrá con tarifa por distancia"],
        requisitos="Entrega con tarifa por distancia desde su punto de despacho; el valor se calcula con la distancia al sector del cliente.",
        cobertura="Valle de Aburrá, según la distancia desde el punto de despacho",
    ),
}

# Decisión del Product Owner (2026-11-21): el cliente elige entre efectivo, transferencia o tarjeta en el flujo de compra.
POLITICA_PAGOS = "Métodos de pago: efectivo (se paga al recibir), transferencia o tarjeta. El cliente elige uno al comprar."

# ---------------------------------------------------------------- catálogo
# Los productos NO están en el código: Seda & Pecado los carga en el catálogo (mor/catalogo.py). No hay servicios fijos.
PRODUCTOS_FIJOS: dict[str, Producto] = {}
# Prefijo de los códigos de producto (SYP-001, SYP-002...).
PREFIJOS_PRODUCTO = {"seda_pecado": "SYP"}

# ---------------------------------------------------------------- tarifas y comisiones
# Ya NO están aquí: viven en el libro de reglas (mor/reglas.py, datos/reglas/actual.xlsx) que edita el equipo
# comercial y se publica con `python -m mor.reglas_admin publicar`. Los valores iniciales salen de las propuestas.

# Ajuste local de distancias en km (tienda -> sector -> km). Las distancias oficiales van en la hoja 'distancias'
# de las reglas; esta tabla solo sirve para pruebas y ajustes puntuales. Si el sector no aparece en ninguna de las
# dos, Mor NO da costos de domicilio: ofrece un asesor.
DISTANCIAS_KM: dict[str, dict[str, float]] = {
    "seda_pecado": {},
}


# ---------------------------------------------------------------- sesión y almacén
@dataclass
class Sesion:
    cliente_id: str
    canal: str
    consentimiento: bool = False
    confirmacion_vigente: bool = False  # la decide el agente, no el modelo de lenguaje
    alternativas_ofrecidas: int = 0
    despedida: bool = False
    solicita_humano: bool = False        # el cliente pidió una persona o presentó una queja (lo decide el agente)
    escalamiento_id: str = ""            # id del escalamiento ya hecho en esta sesión
    productos_ofrecidos: set = field(default_factory=set)   # ids de producto que Mor ya presentó al cliente
    principales: set = field(default_factory=set)           # lo primero que presentó (la propuesta, no alternativas)
    acciones_ejecutadas: set = field(default_factory=set)   # herramientas que se ejecutaron con éxito
    fuentes: list = field(default_factory=list)             # textos que respaldan las cifras (cliente y herramientas)
    mensajes_cliente: list = field(default_factory=list)    # solo lo que escribió el cliente (para dejar su dirección literal)
    distribuidor_id: str = ""            # distribuidor identificado con su ID (lo verifica identificar_distribuidor)
    # v0.2
    turno: int = 0                       # número de turno (lo lleva el agente): el resumen se confirma en un turno posterior
    pedido_en_curso: dict = field(default_factory=dict)   # último pedido calculado (productos y entrega)
    resumen_pendiente: dict = field(default_factory=dict) # resumen oficial que el cliente debe confirmar
    menor_de_edad: bool = False          # el cliente dijo o dejó ver que es menor: no se le vende (bloqueo en código)
    # v0.2.1
    ultima_cotizacion_id: str = ""     # último recibo generado (para registrar el comprobante de la transferencia)


@dataclass
class Almacen:
    consentimientos: dict[str, Consentimiento] = field(default_factory=dict)
    leads: dict[str, Lead] = field(default_factory=dict)
    cotizaciones: dict[str, Cotizacion] = field(default_factory=dict)
    enlaces_pago: dict[str, dict] = field(default_factory=dict)
    citas: dict[str, Cita] = field(default_factory=dict)
    escalamientos: dict[str, Escalamiento] = field(default_factory=dict)
    resultados: list[Resultado] = field(default_factory=list)
    seguimientos: list[Seguimiento] = field(default_factory=list)
    sesiones: dict[str, Sesion] = field(default_factory=dict)
    comisiones: list[dict] = field(default_factory=list)   # INTERNO: comisión de cada cotización generada. Nunca se muestra.
    notificaciones: list[dict] = field(default_factory=list)  # avisos pendientes de envío (los enviará n8n)
    reglas: ReglasPublicadas = field(default_factory=lambda: ReglasPublicadas(tiendas_validas=set(TIENDAS)))
    catalogo: Catalogo = field(default_factory=lambda: Catalogo(
        tiendas_validas=set(TIENDAS), fijos=PRODUCTOS_FIJOS, prefijos=PREFIJOS_PRODUCTO))
    distribuidores: RegistroDistribuidores = field(default_factory=RegistroDistribuidores)
    ubicacion: ServicioDistancia = field(default_factory=lambda: ServicioDistancia(tiendas_validas=set(TIENDAS)))

    def sesion(self, cliente_id: str, canal: str = "whatsapp") -> Sesion:
        if cliente_id not in self.sesiones:
            self.sesiones[cliente_id] = Sesion(cliente_id=cliente_id, canal=canal)
        return self.sesiones[cliente_id]
