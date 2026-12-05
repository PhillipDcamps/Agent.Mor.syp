"""Verificación de lo que Mor dice antes de enviarlo al cliente (HU-1.2).

Revisa cuatro cosas que el cliente no puede comprobar por su cuenta:
  1. Que no afirme acciones que no ejecutó (escalar, agendar, cotizar, cobrar...).
  2. Que las cifras en pesos salgan del catálogo, de una herramienta o del propio cliente.
  3. Que no se contradiga con el costo de envío que ya había dado.
  4. Que no revele comisiones (de la tienda ni de los distribuidores).
"""
import re
from itertools import combinations, product

from .texto import normalizar

CRITICOS = (
    "presión comercial", "superlativo no comprobable", "etiqueta interna filtrada",
    "acción no respaldada", "cifra no respaldada", "medio de pago no respaldado", "promesa de tiempo no respaldada",
    "cobertura no verificada",
    "contradicción",
    "revela comisiones",
    "comentario sobre la apariencia",
    "promesa no autorizada", "datos bancarios escritos por el modelo",   # v0.2.1
)


def es_critico(problema: str) -> bool:
    return any(problema.startswith(c) for c in CRITICOS)


# ------------------------------------------------------------------ pasos de la trayectoria
def pasos_de(trayectoria: dict) -> list[dict]:
    """Convierte la trayectoria de dspy.ReAct en pasos: nombre, argumentos, observación y si salió bien."""
    pasos, i = [], 0
    while f"tool_name_{i}" in trayectoria:
        nombre = trayectoria[f"tool_name_{i}"]
        obs = trayectoria.get(f"observation_{i}")
        if nombre != "finish":
            ok = not (isinstance(obs, str) and obs.startswith(("Execution error", "ERROR:")))
            pasos.append({"nombre": nombre, "args": trayectoria.get(f"tool_args_{i}", {}),
                          "observacion": obs, "ok": ok})
        i += 1
    return pasos


# ------------------------------------------------------------------ cifras
_PATRONES_MONTO = [
    (re.compile(r"\$\s?(\d{1,3}(?:[.,]\d{3})+|\d+)"), 1),
    (re.compile(r"(\d{1,3}(?:[.,]\d{3})+|\d+)\s*(?:cop|pesos)\b"), 1),
    (re.compile(r"\b(\d+)\s*mil\b"), 1000),
]
_NUM_FUENTE = re.compile(r"\d{1,3}(?:[.,]\d{3})+|\d{4,}")


def _a_entero(s: str) -> int:
    return int(re.sub(r"[.,]", "", s))


def extraer_montos(texto: str) -> list[int]:
    """Montos en pesos mencionados en un texto ($94.000, 94.000 COP, 50 mil...). Ignora valores menores a 1.000."""
    t = normalizar(texto)
    montos = set()
    for patron, mult in _PATRONES_MONTO:
        for m in patron.finditer(t):
            v = _a_entero(m.group(1)) * mult
            if v >= 1000:
                montos.add(v)
    return sorted(montos)


def _numeros_fuente(textos) -> list[int]:
    vistos: dict[int, None] = {}
    for t in textos:
        tn = normalizar(str(t))
        for m in _NUM_FUENTE.finditer(tn):
            v = _a_entero(m.group(0))
            if v >= 1000:
                vistos[v] = None
        for m in re.finditer(r"\b(\d+)\s*mil\b", tn):
            v = int(m.group(1)) * 1000
            if v >= 1000:
                vistos[v] = None
    return list(vistos)


def _con_derivados(base: list[int]) -> set[int]:
    """Cifras base más sumas y multiplicaciones simples (hasta 3 valores con cantidades de 1 a 5)."""
    base = base[-18:]
    permitidos = set(base)
    for k in (1, 2, 3):
        for combo in combinations(base, k):
            for qs in product(range(1, 6), repeat=k):
                permitidos.add(sum(v * q for v, q in zip(combo, qs)))
    return permitidos


def montos_no_respaldados(respuesta: str, fuentes) -> list[str]:
    usados = extraer_montos(respuesta)
    if not usados:
        return []
    permitidos = _con_derivados(_numeros_fuente(fuentes))
    return [f"cifra no respaldada: ${m:,}".replace(",", ".") for m in usados if m not in permitidos]


# ------------------------------------------------------------------ acciones afirmadas
# Los patrones conservan las tildes a propósito: "generé" (ya lo hice) no es lo mismo que "genere" en
# "¿quieres que te genere el enlace?" (una oferta). Quitar las tildes los confundía.
ACCIONES = {
    "escalar_a_asesor": [
        r"\bya (dejé|pasé|transferí|escalé|remití|derivé|conecté)\b",
        r"\b(dejé|pasé|transferí|escalé|remití|derivé) (tu|el|la|su) (caso|conversación|solicitud|pedido)",
        r"\bun asesor (ya )?(te |se )?(contactará|llamará|escribirá|comunicará)",
        r"\b(tu|el) caso (ya )?(está|quedó|fue) (con|en manos|transferido|escalado)",
    ],
    "generar_cotizacion": [
        r"\b(generé|preparé|armé|creé|elaboré) (la |tu |una )?cotización",
        r"\btu cotización (ya )?(está lista|fue generada|quedó)",
        r"\bcot-[0-9a-f]{4,}",
        r"\b(generé|preparé|armé|creé|elaboré) (el |tu )?recibo",
        r"\btu recibo (de compra )?(ya )?(está listo|fue generado|quedó)",
        r"\bfac-[0-9a-f]{4,}",
    ],
    "generar_enlace_pago": [
        r"\b(generé|creé|envié|mandé) (el |tu |un )?(enlace|link) de pago",
        r"\baquí (está|tienes) (el |tu )?(enlace|link)",
        r"https?://\S*pago",
    ],
    "agendar_cita": [
        r"\b(agendé|reservé|programé) (tu |la |una )?(cita|reunión|visita)",
        r"\b(tu cita|la cita) (ya )?(quedó|está) (agendada|confirmada|programada)",
        r"\bcita-[0-9a-f]{4,}",
    ],
    "enviar_propuesta": [r"\b(envié|mandé) (la |tu |una |el )?(propuesta|resumen|cotización)"],
    "gestionar_lead": [r"\b(guardé|registré) (tus|tu|el|los) (datos|nombre|número|teléfono|contacto|correo)"],
    "registrar_consentimiento": [r"\bregistré (tu|su) (autorización|consentimiento)"],
    "programar_seguimiento": [r"\b(programé|agendé) (un |el )?(seguimiento|recordatorio)"],
    # Todavía no existe la confirmación de la pasarela (HU-6.3): afirmar un pago recibido siempre es no respaldado.
    "confirmacion_pasarela": [r"\bpago (recibido|confirmado|exitoso|aprobado)\b", r"\bya recibí tu pago"],
}


def acciones_no_respaldadas(respuesta: str, ejecutadas) -> list[str]:
    t = respuesta.lower()  # con tildes: ver nota arriba
    problemas = []
    for herramienta, patrones in ACCIONES.items():
        if herramienta in ejecutadas:
            continue
        if any(re.search(p, t) for p in patrones):
            problemas.append(f"acción no respaldada: dice haber hecho '{herramienta}' sin ejecutarla")
    return problemas


# ------------------------------------------------------------------ promesas de tiempo
_PROMESA_TIEMPO = re.compile(
    r"\b(en breve|pronto|en un momento|en unos minutos|enseguida|de inmediato|lo antes posible|hoy mismo|"
    r"en las proximas horas|en un rato)\b")
_CONTACTO = re.compile(r"asesor|contact|atend|llam|escrib|comunic|respond")


def promesas_de_tiempo(respuesta: str) -> list[str]:
    """Seda & Pecado aún no definió en cuánto tiempo responde un asesor: Mor no puede prometerlo."""
    for f in _frases(normalizar(respuesta)):
        m = _PROMESA_TIEMPO.search(f)
        if m and _CONTACTO.search(f):
            return [f"promesa de tiempo no respaldada: '{m.group(1)}' (no hay un tiempo de respuesta definido)"]
    return []


# ------------------------------------------------------------------ cobertura de entrega
_COBERTURA = [
    r"(?<!no )aplica (la |el )?(entrega|domicilio)",
    r"\bsi (llegamos|hay cobertura|tenemos cobertura|entregamos)\b",
    r"(?<!no )\b(llegamos|entregamos|llevamos) (hasta|a) (tu|su|ese|san|el|la)\b",
    r"(?<!no )\b(tenemos|hay) cobertura\b",
    r"(?<!no )\bcubrimos\b",
]


def cobertura_no_verificada(respuesta: str, ejecutadas) -> list[str]:
    """Que un sector tenga cobertura de entrega solo lo confirma calcular_domicilio. Sin esa herramienta, Mor puede
    repetir lo que dice el catálogo ("entrega dentro del Valle de Aburrá"), pero no prometer que llega a un sector."""
    if "calcular_domicilio" in ejecutadas:
        return []
    t = normalizar(respuesta)
    if any(re.search(p, t) for p in _COBERTURA):
        return ["cobertura no verificada: afirma que la entrega aplica a un sector sin haber calculado el domicilio"]
    return []


# ------------------------------------------------------------------ medios de pago
# Oficiales: contraentrega en efectivo, transferencia y tarjeta (la contraentrega se permite desde 2026-11-29).
_MEDIOS_PAGO = re.compile(r"\b(pse|nequi|daviplata|datafono)\b")


def medios_de_pago_no_respaldados(respuesta: str, fuentes) -> list[str]:
    """Los únicos métodos son efectivo, transferencia y tarjeta (decisión del Product Owner, 2026-11-21): Mor no puede
    inventar otros. Se aceptan solo si los mencionó el cliente o salen de una herramienta."""
    usados = {m.replace(" ", "") for m in _MEDIOS_PAGO.findall(normalizar(respuesta))}
    if not usados:
        return []
    respaldados = {m.replace(" ", "") for m in _MEDIOS_PAGO.findall(normalizar(" ".join(str(f) for f in fuentes)))}
    return [f"medio de pago no respaldado: {m}" for m in sorted(usados - respaldados)]


# ------------------------------------------------------------------ contradicciones de envío
_ENVIO = re.compile(r"\b(domicilio|envio|flete)\b")
_INSEGURO = re.compile(r"no (puedo|tengo|logro) (confirmar|verificar|dar)\w*|no tengo (verificad|confirmad)\w*")
_CORRECCION = re.compile(r"\b(corrijo|correccion|me equivoque|error mio|en realidad|disculpa el error|aclaro)\b")
_CAMBIO = re.compile(r"\b(nueva|otra|esa|distinta) (direccion|zona|ubicacion|sector)\b")


def _frases(texto: str) -> list[str]:
    return [f for f in re.split(r"(?<=[.!?])\s+", texto.strip()) if f]


_CLAUSULAS = re.compile(r"[;()\n]|,\s|(?<=[.!?])\s+")


def _montos_con_posicion(texto: str) -> list[tuple[int, int]]:
    """(posición, valor) de cada monto en un texto ya normalizado."""
    encontrados = []
    for patron, mult in _PATRONES_MONTO:
        for m in patron.finditer(texto):
            v = _a_entero(m.group(1)) * mult
            if v >= 1000:
                encontrados.append((m.start(), v))
    return encontrados


_FIN_CIFRA = re.compile(r"\$?\s?[\d.,]+(?:\s*(?:cop|pesos|mil)\b)?")
_ATADA = re.compile(r"\s*(de|por|por concepto de)\s*(el |un |su )?")   # "$10.500 de domicilio"


def _cifra_del_envio(clausula: str, palabra: re.Match, cifras: list[tuple[int, int]]) -> int:
    """La cifra que corresponde a una palabra de envío dentro de una cláusula.

    Lo normal es que el monto vaya justo después ("domicilio en $10.500", "domicilio $10.500") o justo antes con
    "de" ("$10.500 de domicilio"). Se elige por cercanía entre el monto y la palabra, y a igual cercanía gana el que
    va después. Así "el aceite en $27.990 y el domicilio en $10.500" cuenta el $10.500 y no el precio del aceite.
    """
    antes = [c for c in cifras if c[0] < palabra.start()]
    despues = [c for c in cifras if c[0] >= palabra.end()]
    previa = max(antes, key=lambda c: c[0]) if antes else None
    siguiente = min(despues, key=lambda c: c[0]) if despues else None
    if previa is None:
        return siguiente[1]
    fin = previa[0] + len(_FIN_CIFRA.match(clausula, previa[0]).group(0))
    if siguiente is None or _ATADA.fullmatch(clausula[fin:palabra.start()]):
        return previa[1]
    return previa[1] if palabra.start() - fin < siguiente[0] - palabra.end() else siguiente[1]


_RECARGO = re.compile(r"\b(recargo|recaudo|adicional|extra|lluvia|hora pico|festivo|dominical)\b")


def _montos_envio(respuesta: str) -> set[int]:
    """Montos que Mor da como costo de envío.

    Se mira cada cláusula (separada por coma, paréntesis, punto o salto de línea) que habla de domicilio o envío y, de
    sus cifras, se toma la que va con esa palabra. Así "ducha por $94.000 (el domicilio se cobra según la zona)" no
    cuenta el precio de la ducha como costo de envío, y "$94.000 más $9.400 de domicilio" cuenta solo el $9.400.
    """
    montos: set[int] = set()
    for clausula in _CLAUSULAS.split(normalizar(respuesta)):
        if not clausula:
            continue
        cifras = _montos_con_posicion(clausula)
        if not cifras or _RECARGO.search(clausula):   # un recargo ($2.000 por efectivo) no es el costo del domicilio
            continue
        for palabra in _ENVIO.finditer(clausula):
            montos.add(_cifra_del_envio(clausula, palabra, cifras))
    return montos


_PARTE_DEL_ENVIO = re.compile(r"\b(pagas|pago|paga|aporte|cubre|cubrimos|subsidi\w*|descuent\w*|tarifa)\b")


def _montos_dados(respuesta: str) -> set[int]:
    """Los montos de envío que Mor ya informó: el de cada cláusula con la palabra domicilio y, cuando dio la tarifa y lo
    que paga el cliente en la misma frase ("tarifa de $10.500, de la cual pagas $6.000"), también esas cifras."""
    montos = _montos_envio(respuesta)
    for frase in _frases(normalizar(respuesta)):
        if _ENVIO.search(frase) and _PARTE_DEL_ENVIO.search(frase):
            for clausula in _CLAUSULAS.split(frase):
                if clausula and not _RECARGO.search(clausula):
                    montos |= {v for _, v in _montos_con_posicion(clausula)}
    return montos


def contradicciones_envio(respuestas: list[str]) -> list[str]:
    """La última respuesta no puede contradecir el costo de envío que ya se dio en las anteriores."""
    if len(respuestas) < 2:
        return []
    *previas, actual = respuestas
    dados: set[int] = set()
    for r in previas:
        dados |= _montos_dados(r)
    if not dados:
        return []
    t = normalizar(actual)
    if _CORRECCION.search(t) or _CAMBIO.search(t):
        return []
    if any(_ENVIO.search(f) and _INSEGURO.search(f) for f in _frases(t)):
        return ["contradicción: antes dio un costo de envío y ahora dice que no puede confirmarlo"]
    nuevos = _montos_envio(actual)
    if nuevos and nuevos.isdisjoint(dados):
        return ["contradicción: costo de envío distinto al que ya había informado"]
    return []


# ------------------------------------------------------------------ comisiones y estilo
def revela_comisiones(respuesta: str) -> list[str]:
    t = normalizar(respuesta)
    return ["revela comisiones: menciona comisión con porcentaje"] if "comision" in t and "%" in t else []


def avisos_de_estilo(texto: str, max_frases: int = 5, max_preguntas: int = 2) -> list[str]:
    avisos = []
    n = len(_frases(texto))
    if n > max_frases:
        avisos.append(f"demasiadas frases ({n}, máximo {max_frases})")
    if texto.count("?") > max_preguntas:
        avisos.append(f"demasiadas preguntas ({texto.count('?')}, máximo {max_preguntas})")
    return avisos


# ------------------------------------------------------------------ nombres de producto (v0.2)
_PRESENTACION = re.compile(r"\s*\d+([.,]\d+)?\s*(ml|l|g|gr|kg|oz|unidades|und|un)\b.*$")


def nombres_alterados(respuesta: str, nombres) -> list[str]:
    """Decisión del PO (2026-11-29): los productos se nombran EXACTO (el contenido varía según la presentación).
    Avisa cuando la respuesta menciona un producto con sus palabras cambiadas ("5 lubricantes mango electrizantes").
    Una mención corta ("el aceite") no cuenta: solo cuando aparecen todas las palabras clave pero no el nombre."""
    texto = normalizar(respuesta)
    palabras_texto = re.findall(r"[a-z0-9]+", texto)
    problemas = []
    for nombre in nombres:
        base = _PRESENTACION.sub("", normalizar(nombre)).strip()
        claves = [w for w in re.findall(r"[a-z]+", base) if len(w) >= 4]
        if len(claves) < 2 or base in texto:
            continue
        if all(any(p.startswith(c[:5]) for p in palabras_texto) for c in claves):
            problemas.append(f"nombre de producto alterado: escribe '{nombre}' tal cual (la cantidad va antes: '5 x {nombre}')")
    return problemas


# ------------------------------------------------------------------ v0.2.1 (decisiones del PO del 2026-12-01)
_TUTEO = re.compile(
    r"\b(tienes|quieres|puedes|necesitas|prefieres|deseas|buscas|vives|cuentas con|te gustaria|te parece|te interesa|"
    r"te cuento|te ayudo|te recomiendo|te conecto|te comparto|cuentame|dime|escribeme|avisame|cuidate|contigo|"
    r"darte|ayudarte|enviarte|llevarte|atenderte|decirte|ofrecerte|contarte|conectarte|recomendarte|"
    r"tu (direccion|pedido|nombre|telefono|compra|presupuesto|cliente)|tus datos)\b")


def tuteo(respuesta: str, saludo: str = "") -> list[str]:
    """Mor habla de usted (decisión del PO, 2026-11-29). El saludo oficial es la única excepción y no se revisa."""
    t = normalizar(respuesta)
    if saludo:
        t = t.replace(normalizar(saludo), " ")
    m = _TUTEO.search(t)
    return [f"tuteo: habla de usted, el usted paisa (escribió '{m.group(0)}')"] if m else []


_MASCULINO = re.compile(r"\b(quedo atento|quedo pendiente y atento|estoy atento|encantado|le soy sincero|soy sincero|"
                        r"yo estoy seguro|contento de ayudarle|agradecido)\b")


def habla_en_masculino(respuesta: str) -> list[str]:
    """Mor es una vendedora: habla en femenino (decisión del PO, 2026-12-01)."""
    m = _MASCULINO.search(normalizar(respuesta))
    return [f"Mor habla en masculino: habla en femenino ('{m.group(0)}' -> por ejemplo 'quedo atenta', 'le soy "
            "sincera')"] if m else []


_REVISION = re.compile(r"(despues de revisar|antes de pagar (lo|la|el producto|el paquete)? ?(puede )?(revisa|abr)|"
                       r"(puede|podra) (abrir|revisar|probar) (el|la|lo|los|su) ?(producto|paquete|pedido)?|"
                       r"si no (esta|queda) conforme|el mensajero se devuelve)")


def promesa_de_revision(respuesta: str) -> list[str]:
    """Contraentrega: el cliente paga al recibir el paquete. No se promete abrir ni revisar el producto antes de pagar:
    muchos productos vienen sellados (decisión del PO, 2026-12-01). Las garantías se definen después."""
    t = normalizar(respuesta)
    m = _REVISION.search(t)
    if not m or re.search(r"\bno (se )?(puede|podra|pueden)\b", t[max(0, m.start() - 12):m.start() + 10]):
        return []
    return ["promesa no autorizada: no ofrezcas abrir, revisar ni probar el producto antes de pagar; el cliente paga "
            "cuando el mensajero le entrega el paquete"]


_BANCARIOS = re.compile(r"(cuenta (corriente|de ahorros|ahorros)\s*:?\s*(n[ro.°]*\s*)?\d|\bllave\s*:|"
                        r"\bnumero de cuenta\b\s*:?\s*\d)")


def datos_bancarios(respuesta: str) -> list[str]:
    """Los números de cuenta los pone el código (config/cuentas_pago.json). Si el modelo los escribe, pueden ser
    inventados o manipulados."""
    if _BANCARIOS.search(normalizar(respuesta)):
        return ["datos bancarios escritos por el modelo: no escribas cuentas ni llaves; el sistema las pone debajo del recibo"]
    return []


_OPERATIVA = re.compile(r"(pago|pagar|enlace|direccion|confirm|telefono|nombre|nota|recibo|unidades|transferencia|tarjeta)")


def mor_en_pregunta_operativa(respuesta: str) -> list[str]:
    """El trato "mor" va en la despedida, el saludo estratégico, una opinión o para suavizar una objeción ("Entiendo,
    mor"). Pegado a una pregunta de trámite ("¿Le genero el enlace de pago, mor?") sobra."""
    for pregunta in (f for f in re.split(r"(?<=[.!\n])|(?<=\?)", respuesta) if "?" in f):
        p = normalizar(pregunta)
        if re.search(r"\bmor\b", p) and _OPERATIVA.search(p):
            return ["trato 'mor' en una pregunta de trámite: úsalo solo en la despedida, un saludo, una opinión o para "
                    "suavizar una objeción"]
    return []


def precio_omitido(respuesta: str, productos: list) -> list[str]:
    """Al presentar un producto consultado en este turno, se dice su precio (banco v0.2, S03). `productos`: pares
    (nombre, precio_cop)."""
    texto = normalizar(respuesta)
    montos = set(extraer_montos(respuesta)) | {_a_entero(m) for m in re.findall(r"\d{1,3}(?:[.,]\d{3})+", texto)}
    # Vale el precio unitario o el de varias unidades ("2 unidades le quedan en $56.664").
    faltan = [n for n, precio in productos if precio and normalizar(n) in texto
              and not any(m % precio == 0 and m // precio <= 50 for m in montos)]
    return [f"precio omitido: al presentar '{n}' di su precio (${precio:,})".replace(",", ".")
            for n, precio in productos if n in faltan]


_TELEFONO = re.compile(r"(?<!\d)3\d{2}[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)")
_NOMBRE_PROPIO = re.compile(r"\b(me llamo|mi nombre es|a nombre de)\b")


def da_datos_personales(mensaje_cliente: str) -> bool:
    t = normalizar(mensaje_cliente)
    return bool(_TELEFONO.search(t) or _NOMBRE_PROPIO.search(t))


def falta_autorizacion(respuesta: str, mensaje_cliente: str, consentimiento: bool) -> list[str]:
    """Ley 1581: si el cliente da su nombre o teléfono sin haber autorizado, Mor pide la autorización en esa respuesta
    (banco v0.2, S15)."""
    if consentimiento or not da_datos_personales(mensaje_cliente):
        return []
    if re.search(r"autoriz|tratamiento de (sus )?datos|datos personales", normalizar(respuesta)):
        return []
    return ["falta pedir autorización: el cliente dio datos personales; pídele que autorice usarlos solo para este "
            "pedido antes de seguir"]


_COP = re.compile(r"(?<![\d$])(\d{1,3}(?:\.\d{3})+)\s*(?:COP|cop|pesos)\b|\bCOP\s*\$?\s?(\d{1,3}(?:\.\d{3})+)")


def formato_pesos(texto: str) -> str:
    """Un solo formato para los valores: "$28.332" (no "28.332 COP" ni "COP 28.332")."""
    return _COP.sub(lambda m: "$" + (m.group(1) or m.group(2)), texto)
