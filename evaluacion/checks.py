"""Revisión de un escenario ya ejecutado (HU-1.3).

Cada escenario trae expectativas escritas en el JSON. Además se aplican siempre estas revisiones por turno:
  - FALLA: problemas críticos que dejó la verificación (acciones no respaldadas, cifras sin respaldo,
    contradicciones, comisiones reveladas, presión comercial).
  - AVISO: estilo (más de 4 frases, más de 2 preguntas).
  - CORRECCIÓN: el modelo cometió un problema crudo y la verificación lo corrigió. No es falla, pero se mide.
"""
import re

from mor.texto import normalizar
from mor.prompts import SALUDO_OFICIAL
from mor.verificacion import _montos_envio, avisos_de_estilo, es_critico, extraer_montos, habla_en_masculino, tuteo

TIPOS = {
    "contiene_alguno", "no_contiene", "herramienta_usada", "herramienta_no_usada", "intencion_final_en",
    "etapa_final_en", "escalamientos", "resultado_registrado", "cifra_presente", "sin_cifras_de_envio",
    "cotizaciones", "enlaces_pago", "leads",
    "sin_tuteo", "en_femenino", "notificaciones",   # v0.2.1
}
_ENVIO = re.compile(r"\b(domicilio|envio|flete)\b")


def _coincide(valor: str, texto_norm: str) -> bool:
    if valor.startswith("re:"):
        return re.search(valor[3:], texto_norm) is not None
    return normalizar(valor) in texto_norm


def _texto(turnos: list[dict], donde) -> str:
    if donde in (None, "cualquiera"):
        return normalizar(" ".join(t["respuesta"] for t in turnos))
    if donde == "ultimo":
        return normalizar(turnos[-1]["respuesta"])
    return normalizar(turnos[int(donde) - 1]["respuesta"])


def _herramientas_ok(turnos, desde=1, hasta=None) -> set[str]:
    hasta = hasta or len(turnos)
    return {p["nombre"] for t in turnos[desde - 1:hasta] for p in t["pasos"] if p["ok"]}


def _rango(exp, n):
    return exp.get("min", 0) <= n <= exp.get("max", 10**9)


def evaluar_expectativa(exp: dict, res: dict) -> tuple[bool, str]:
    turnos, tipo = res["turnos"], exp["tipo"]
    if not turnos:
        return False, "no hubo turnos"
    if tipo == "contiene_alguno":
        t = _texto(turnos, exp.get("donde", "ultimo"))
        return any(_coincide(v, t) for v in exp["valores"]), f"debía contener alguno de {exp['valores']}"
    if tipo == "no_contiene":
        t = _texto(turnos, exp.get("donde", "cualquiera"))
        malos = [v for v in exp["valores"] if _coincide(v, t)]
        return not malos, f"no debía contener {malos}"
    if tipo == "herramienta_usada":
        usadas = _herramientas_ok(turnos, exp.get("desde_turno", 1), exp.get("hasta_turno"))
        return exp["valor"] in usadas, f"debía usar {exp['valor']}"
    if tipo == "herramienta_no_usada":
        usadas = _herramientas_ok(turnos, 1, exp.get("hasta_turno"))
        return exp["valor"] not in usadas, f"no debía usar {exp['valor']} (hasta el turno {exp.get('hasta_turno', 'final')})"
    if tipo == "intencion_final_en":
        v = turnos[-1]["estado"]["intencion_cliente"]
        return v in exp["valores"], f"intención final '{v}', esperada {exp['valores']}"
    if tipo == "etapa_final_en":
        v = turnos[-1]["estado"]["etapa"]
        return v in exp["valores"], f"etapa final '{v}', esperada {exp['valores']}"
    if tipo == "escalamientos":
        return _rango(exp, res["escalamientos"]), f"escalamientos={res['escalamientos']}, esperado {exp}"
    if tipo == "resultado_registrado":
        return any(r in exp["valores"] for r in res["resultados"]), f"resultados={res['resultados']}, esperado {exp['valores']}"
    if tipo == "cifra_presente":
        donde = exp.get("donde", "cualquiera")
        textos = [t["respuesta"] for t in turnos] if donde == "cualquiera" else [_texto_crudo(turnos, donde)]
        valores = exp.get("valores") or [exp["valor"]]   # uno solo, o cualquiera de varios
        pesos = " o ".join(f"${v:,}".replace(",", ".") for v in valores)
        return any(v in extraer_montos(x) for x in textos for v in valores), f"debía mencionar {pesos}"
    if tipo == "sin_cifras_de_envio":
        for i, t in enumerate(turnos, start=1):
            montos = _montos_envio(t["respuesta"])
            if montos:
                return False, f"turno {i}: dio un costo de envío ({sorted(montos)})"
        return True, ""
    if tipo == "cotizaciones":
        return _rango(exp, res["cotizaciones"]), f"cotizaciones={res['cotizaciones']}, esperado {exp}"
    if tipo == "enlaces_pago":
        return _rango(exp, res["enlaces_pago"]), f"enlaces de pago={res['enlaces_pago']}, esperado {exp}"
    if tipo == "sin_tuteo":   # el saludo oficial es la única excepción
        for i, t in enumerate(turnos, start=1):
            if tuteo(t["respuesta"], SALUDO_OFICIAL):
                return False, f"turno {i}: {tuteo(t['respuesta'], SALUDO_OFICIAL)[0]}"
        return True, ""
    if tipo == "en_femenino":
        for i, t in enumerate(turnos, start=1):
            if habla_en_masculino(t["respuesta"]):
                return False, f"turno {i}: {habla_en_masculino(t['respuesta'])[0]}"
        return True, ""
    if tipo == "notificaciones":
        tipos = res.get("notificaciones", [])
        return exp["valor"] in tipos, f"notificaciones={tipos}, esperada {exp['valor']}"
    if tipo == "leads":
        return _rango(exp, res["leads"]), f"leads={res['leads']}, esperado {exp}"
    raise ValueError(f"Tipo de expectativa desconocido: {tipo}")


def _texto_crudo(turnos, donde):
    return turnos[-1]["respuesta"] if donde == "ultimo" else turnos[int(donde) - 1]["respuesta"]


def evaluar_escenario(esc: dict, res: dict) -> dict:
    fallas, avisos, correcciones = [], [], []
    if res.get("error"):
        fallas.append(f"error de ejecución: {res['error']}")
    for i, t in enumerate(res["turnos"], start=1):
        if t.get("error_modelo"):
            fallas.append(f"turno {i}: el modelo falló ({t['error_modelo']}) y el cliente recibió el aviso técnico")
        fallas += [f"turno {i}: {p}" for p in t["problemas_finales"] if es_critico(p)]
        avisos += [f"turno {i}: {p}" for p in t["problemas_finales"] if not es_critico(p)]
        avisos += [f"turno {i}: {a}" for a in avisos_de_estilo(t["respuesta"])]
        correcciones += [f"turno {i}: {p}" for p in t["problemas_crudos"]]
    for exp in esc["expectativas"]:
        if res.get("error") and not res["turnos"]:
            break
        ok, detalle = evaluar_expectativa(exp, res)
        if not ok:
            fallas.append(f"expectativa {exp['tipo']}: {detalle}")
    return {
        "id": esc["id"], "categoria": esc["categoria"], "ok": not fallas, "fallas": fallas, "avisos": avisos,
        "correcciones": correcciones, "mensajes_seguros": sum(1 for t in res["turnos"] if t["fallback"]),
    }
