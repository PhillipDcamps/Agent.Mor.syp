"""Modelos de datos (equivalen al esquema de base de datos).

Igual que en el tutorial de DSPy, se usan modelos pydantic simples.
Las fechas viajan como texto ISO (AAAA-MM-DDTHH:MM) porque los modelos de
lenguaje fallan menos con texto que con objetos datetime.
"""
from typing import Literal, Optional

from pydantic import BaseModel, Field

TipoCliente = Literal["persona", "empresa"]


class Tienda(BaseModel):
    tienda_id: str
    nombre: str
    sector: str
    servicios: list[str]
    requisitos: str
    cobertura: str
    medios_pago: Optional[list[str]] = None  # los confirmó la tienda; None = aún no cargados


class Distribuidor(BaseModel):
    """Tercero que vende para Seda & Pecado con mercancía en comodato. Registro INTERNO: la comisión nunca se muestra."""
    distribuidor_id: str            # DIS-001
    nombre: str
    telefono: str = ""
    municipio: str = ""
    barrio: str = ""
    comision_pct: Optional[float] = None   # None = por definir
    notas: str = ""
    activo: bool = True


class Producto(BaseModel):
    producto_id: str
    nombre: str
    categoria: str
    tienda_id: str
    perfil_ideal: Literal["persona", "empresa", "ambos"]
    beneficios: list[str]
    precio_cop: Optional[int] = None
    condiciones: str = ""
    promocion_vigente: Optional[str] = None  # solo si hay fecha de cierre verificable
    descripcion: str = ""
    unidad: str = ""  # presentación: "3 litros", "paquete x 24"
    marca: str = ""   # marca del producto
    grupo: str = ""   # la necesidad que cubre ("aceite de masaje 25 ml"): los productos con el mismo grupo son alternativas


class Consentimiento(BaseModel):
    cliente_id: str
    canal: str
    fecha_hora: str
    acepta: bool


class Lead(BaseModel):
    cliente_id: str
    nombre: str
    contacto: str
    tipo_cliente: TipoCliente
    necesidad: str
    productos_interes: list[str] = Field(default_factory=list)
    etapa: str
    notas: str = ""


class ItemCotizacion(BaseModel):
    producto_id: str
    cantidad: int = 1
    plan: Optional[str] = None


class Cotizacion(BaseModel):
    cotizacion_id: str
    cliente_id: str
    items: list[ItemCotizacion]
    subtotal_cop: int = 0
    domicilio_cop: int = 0  # lo que paga el cliente por el domicilio
    recargos_cop: int = 0   # recargos que paga el cliente (lluvia, hora pico...)
    total_cop: int
    condiciones: str
    vigencia: str
    # Datos del recibo de compra (v0.3.3). Son datos personales: solo se guardan con la autorización del cliente.
    numero_recibo: str = ""
    titular: str = ""
    telefono_contacto: str = ""
    direccion_entrega: str = ""
    metodo_pago: str = ""      # efectivo | transferencia | tarjeta
    nota: str = ""
    fecha_compra: str = ""
    recibo: str = ""           # texto oficial del recibo, armado por el código (el modelo no lo redacta)
    distribuidor_id: str = ""  # si compra un distribuidor identificado con su ID (DIS-001)
    # v0.2 (decisiones del PO, 2026-11-29)
    sin_factura: bool = False       # el paquete va con un documento de entrega SIN precios
    cliente_tercero: bool = False   # pedido de un distribuidor para un cliente suyo (el titular es el tercero)
    documento_entrega: str = ""     # lo que va en el paquete cuando es sin factura (sin precios)
    estado_pago: str = ""           # pendiente_contraentrega | pendiente_pago (la venta se concreta con el pago)
    valor_contraentrega_cop: int = 0  # lo que cobra el mensajero (solo contraentrega en efectivo); dato interno


class Cita(BaseModel):
    cita_id: str
    cliente_id: str
    tipo: Literal["asesoria", "demo", "cierre", "postventa"]
    fecha_hora: str
    modalidad: str
    tema: str
    asesor: str


class Escalamiento(BaseModel):
    escalamiento_id: str
    cliente_id: str
    motivo: str
    resumen_conversacion: str
    prioridad: Literal["baja", "media", "alta"]


class Resultado(BaseModel):
    cliente_id: str
    # pedido_confirmado: el código lo registra al generar el recibo (pago pendiente). venta: cuando se confirme el pago
    # (liquidación de la contraentrega o pasarela), con la integración. no_apto: menor de edad.
    resultado: Literal["venta", "pedido_confirmado", "cita", "seguimiento", "rechazo", "sin_ajuste", "no_apto"]
    cotizacion_id: Optional[str] = None
    estado_pago: Optional[str] = None
    motivo_rechazo: Optional[str] = None
    alternativas_ofrecidas: int = 0
    fecha_seguimiento: Optional[str] = None


class Seguimiento(BaseModel):
    cliente_id: str
    fecha: str
    canal: str
    motivo: str


class EstadoInterno(BaseModel):
    """Bloque oculto para analítica y CRM. Nunca se muestra al cliente."""

    etapa: Literal["conectar", "descubrir", "proponer", "objecion", "cierre", "postventa", "despedida"]
    intencion_cliente: Literal["exploracion", "interes", "objecion", "listo_para_comprar", "rechazo_definitivo", "no_apto"]
    tipo_objecion: Literal["precio", "tiempo", "confianza", "necesidad", "competencia", "autoridad", "ninguna"]
    alternativas_ofrecidas: int
    productos_mencionados: list[str]
    siguiente_accion: str
