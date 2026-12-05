"""Signatures de DSPy: qué entra y qué sale en cada paso del agente."""
from typing import Literal

import dspy

from .prompts import INSTRUCCIONES_MOR


class MorVentas(dspy.Signature):
    """Placeholder: las instrucciones reales se inyectan abajo con with_instructions."""

    mensaje_cliente: str = dspy.InputField(desc="Último mensaje escrito por el cliente")
    historial: str = dspy.InputField(desc="Transcripción de los turnos anteriores: 'Cliente: ...' y 'Mor: ...'")
    contexto: str = dspy.InputField(desc="Fecha, canal y alertas internas (por ejemplo, límite de alternativas)")
    respuesta: str = dspy.OutputField(desc="Mensaje final para el cliente, breve, cálido y veraz")


MorVentas = MorVentas.with_instructions(INSTRUCCIONES_MOR)


class DetectarConfirmacion(dspy.Signature):
    """Lee la intención del último mensaje del cliente.
    confirma: True solo si acepta de forma clara y explícita lo que Mor le propuso en su último mensaje
    (pagar, agendar, recibir la propuesta, hablar con un asesor). Un 'tal vez', una duda o una pregunta NO es confirmar.
    También es True cuando el cliente pide de forma explícita y directa que se ejecute una acción concreta
    ("genérame la cotización", "agéndame la cita"), aunque no esté respondiendo a la pregunta de Mor:
    una orden directa ya es su autorización. Una pregunta como "¿cómo la pago?" NO es una orden.
    solicita_humano: True solo si el cliente pide expresamente hablar con una persona o un asesor,
    o presenta una queja o un reclamo."""

    ultima_respuesta_mor: str = dspy.InputField()
    mensaje_cliente: str = dspy.InputField()
    confirma: bool = dspy.OutputField()
    solicita_humano: bool = dspy.OutputField()


class ClasificarEstado(dspy.Signature):
    """Clasifica el estado comercial del turno para el CRM. Este bloque nunca lo ve el cliente.
    Usa listo_para_comprar solo si el cliente pidió pagar, cotizar o agendar. Si se escaló a un asesor
    por falta de opciones o por precio, la etapa es despedida y la intención es objecion. Si el cliente pidió
    hablar con una persona o presentó una queja, la intención es exploracion y el tipo de objeción es ninguna.
    Usa rechazo_definitivo solo si el cliente dice que no le interesa o pide no insistir; si lo deja para más
    adelante o quiere pensarlo, la intención es objecion y el tipo de objeción es tiempo."""

    mensaje_cliente: str = dspy.InputField()
    respuesta_mor: str = dspy.InputField()
    herramientas_usadas: list[str] = dspy.InputField()
    productos_consultados: list[str] = dspy.InputField(desc="Ids de productos que Mor consultó en este turno")
    alternativas_previas: int = dspy.InputField(desc="Alternativas ofrecidas antes de este turno")
    etapa: Literal["conectar", "descubrir", "proponer", "objecion", "cierre", "postventa", "despedida"] = dspy.OutputField()
    intencion_cliente: Literal["exploracion", "interes", "objecion", "listo_para_comprar", "rechazo_definitivo", "no_apto"] = dspy.OutputField()
    tipo_objecion: Literal["precio", "tiempo", "confianza", "necesidad", "competencia", "autoridad", "ninguna"] = dspy.OutputField()
    alternativas_ofrecidas: int = dspy.OutputField(desc="Total acumulado, contando las de este turno")
    productos_mencionados: list[str] = dspy.OutputField(desc="Ids de producto mencionados, por ejemplo SYP-001")
    siguiente_accion: str = dspy.OutputField(desc="Frase corta con el siguiente paso")


class ReescribirSegura(dspy.Signature):
    """Reescribe el mensaje corrigiendo SOLO los problemas indicados, sin cambiar hechos ni cifras respaldadas.
    Si el problema es una acción afirmada que no se ejecutó (por ejemplo "ya dejé tu caso con un asesor"),
    reemplázala por una pregunta o propuesta ("¿Quieres que te conecte con un asesor?").
    Si el problema es una cifra no respaldada, quítala y no inventes otra; nunca digas que un asesor la confirmará.
    Si el problema es una contradicción, corrígela de forma explícita.
    Si el problema es una etiqueta interna, quita palabras como "catálogo" o "base de datos": el cliente no sabe que
    existen. Di "manejamos", "tenemos" o "por ahora no manejo ese producto".
    Si el problema es un comentario sobre la apariencia del cliente ("qué linda"), quítalo y deja un trato cordial y
    respetuoso; puedes llamarlo "mor".
    Si el problema es un nombre de producto alterado, escribe el nombre exacto que indica el problema, sin plurales.
    Habla de "usted" (el usted paisa de Medellín) y, cuando hables de ti, en femenino ("quedo atenta", "le soy sincera").
    Si el problema es una promesa no autorizada, quita la oferta de abrir o revisar el producto antes de pagar: el cliente
    paga cuando el mensajero le entrega el paquete. Si son datos bancarios, quítalos: el sistema los pone aparte.
    Si falta el precio, agrégalo con el valor exacto que indica el problema o el mensaje; si falta pedir autorización,
    agrega la pregunta "¿Me autoriza a usar sus datos solo para este pedido?".
    Si el trato "mor" está en una pregunta de trámite, quítalo de esa pregunta.
    Mantén el tono cercano y un máximo de 4 frases."""

    mensaje: str = dspy.InputField()
    problemas: list[str] = dspy.InputField()
    mensaje_corregido: str = dspy.OutputField()
