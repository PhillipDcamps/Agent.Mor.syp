"""MorAgent: módulo de DSPy que orquesta una conversación completa.

Por turno:
  1. DetectarConfirmacion -> decide si las herramientas [REQUIERE_CONFIRMACION] pueden ejecutarse.
  2. dspy.ReAct(MorVentas, tools=...) -> razona, usa herramientas y redacta la respuesta.
     El historial se entrega como TRANSCRIPCIÓN en texto: así el paso de herramientas ve lo que Mor
     misma preguntó (HU-1.1).
  3. Verificación de la respuesta (HU-1.2): acciones afirmadas, cifras, contradicciones, comisiones, tono.
     Si hay problemas se reescribe una vez; si persisten, se usa un mensaje seguro.
  4. ClasificarEstado -> bloque oculto para CRM/analítica.
"""
from datetime import date
from typing import Optional

import logging

import dspy
from dspy.clients.errors import LMRateLimitError, LMServerError, LMTimeoutError, LMTransportError
from dspy.utils.exceptions import AdapterParseError

from .config import SETTINGS
from .data import Almacen
from .models import EstadoInterno
from .prompts import FALLBACK_SEGURO, SALUDO_OFICIAL, detectar_violaciones, poner_saludo
from .recibo import integrar_pago, integrar_recibo, integrar_resumen
from .seguridad import detecta_menor, marcar_menor
from .signatures import ClasificarEstado, DetectarConfirmacion, MorVentas, ReescribirSegura
from .tools import crear_herramientas, proteger_herramientas
from .verificacion import (
    acciones_no_respaldadas, cobertura_no_verificada, contradicciones_envio, da_datos_personales, datos_bancarios,
    es_critico, falta_autorizacion, formato_pesos, habla_en_masculino, montos_no_respaldados,
    medios_de_pago_no_respaldados, mor_en_pregunta_operativa, nombres_alterados, pasos_de, precio_omitido,
    promesa_de_revision, promesas_de_tiempo, revela_comisiones, tuteo,
)
import re

from .texto import normalizar


log = logging.getLogger(__name__)

MENSAJE_TECNICO = "Tuve un inconveniente técnico y no pude procesar su mensaje. ¿Me lo puede enviar de nuevo?"
REINTENTOS = 2
# Errores del proveedor que pueden pasar solos; los de saldo, clave o configuración NO se esconden: deben verse.
ERRORES_TRANSITORIOS = (AdapterParseError, LMTimeoutError, LMServerError, LMRateLimitError, LMTransportError)


class ReActRobusto(dspy.ReAct):
    """dspy.ReAct que reintenta SOLO la llamada al modelo que falló por formato inválido.

    Reintentar un paso es seguro; reintentar todo el turno no lo sería, porque repetiría herramientas con
    efectos (cotizaciones, citas). Si un paso de decisión sigue fallando, se termina la trayectoria y se
    redacta la respuesta con lo que haya (así lo hace DSPy ante un ValueError).
    """

    def _call_with_potential_trajectory_truncation(self, module, trajectory, **input_args):
        ultimo = None
        for _ in range(1 + REINTENTOS):
            try:
                return super()._call_with_potential_trajectory_truncation(module, trajectory, **input_args)
            except AdapterParseError as e:
                ultimo = e
        if module is self.react:
            raise ValueError(f"El modelo no respondió con un formato válido: {type(ultimo).__name__}") from ultimo
        raise ultimo


def crear_adaptador() -> dspy.ChatAdapter:
    """Adaptador sin el respaldo automático a JSON estructurado: algunos proveedores (por ejemplo DeepSeek) lo
    rechazan con un error que terminaba la conversación. Los fallos de formato se reintentan con ReActRobusto."""
    return dspy.ChatAdapter(use_json_adapter_fallback=False)


class MorAgent(dspy.Module):
    def __init__(self, almacen: Optional[Almacen] = None, cliente_id: str = "cliente-demo",
                 canal: str = "whatsapp", max_iters: int = SETTINGS.max_iters):
        super().__init__()
        self.almacen = almacen or Almacen()
        self.canal = canal
        self.sesion = self.almacen.sesion(cliente_id, canal)
        self.turnos: list[tuple[str, str]] = []  # (mensaje del cliente, respuesta final de Mor)
        self._mensaje_actual = ""                # v0.2.1: lo usa la verificación (autorización de datos)
        self._productos_turno: list[tuple[str, int]] = []  # (nombre, precio) consultados en este turno

        self.react = ReActRobusto(
            MorVentas, tools=proteger_herramientas(crear_herramientas(self.almacen, cliente_id, canal)),
            max_iters=max_iters)
        self.detectar_confirmacion = dspy.Predict(DetectarConfirmacion)
        self.clasificar_estado = dspy.Predict(ClasificarEstado)
        self.reescribir = dspy.Predict(ReescribirSegura)

    # ------------------------------------------------------------------ utilidades
    @staticmethod
    def _predecir(predictor, **kw):
        """Llama a un predictor auxiliar reintentando los fallos de formato del modelo."""
        ultimo = None
        for _ in range(1 + REINTENTOS):
            try:
                return predictor(**kw)
            except AdapterParseError as e:
                ultimo = e
        raise ultimo

    def _contexto(self) -> str:
        partes = [f"Hoy es {date.today().isoformat()}.", f"Canal: {self.canal}."]
        if self.sesion.consentimiento:
            partes.append("El cliente ya autorizó el tratamiento de sus datos.")
        elif da_datos_personales(self._mensaje_actual):
            partes.append("El cliente acaba de dar su nombre o su teléfono. Si en su mensaje no autorizó usar sus datos, "
                          "en esta respuesta pídele la autorización (Ley 1581) antes de seguir con la compra.")
        if self._ya_dijo_mor():
            partes.append("Ya usaste el trato 'mor' en esta conversación: evita repetirlo, salvo en la despedida.")
        if not self.turnos:
            partes.append(f"Es el primer mensaje: empieza tu respuesta exactamente con el saludo oficial: \"{SALUDO_OFICIAL}\"")
        if self.sesion.distribuidor_id:
            partes.append(f"Hablas con un distribuidor identificado ({self.sesion.distribuidor_id}): llámalo por su nombre. "
                          "Si el pedido es para un cliente suyo, usa cliente_tercero en resumen_pedido.")
        if self.sesion.menor_de_edad:
            partes.append("ALERTA: el cliente indicó que es menor de edad. No le vendas, no des precios ni cotices: "
                          "despídete con amabilidad y usa registrar_resultado con 'no_apto'."
                          + (" Como la conversación venía identificada como distribuidor, dile que por seguridad la compra "
                             "quedó cerrada." if self.sesion.distribuidor_id else ""))
        ped = self.sesion.pedido_en_curso
        if ped and not self.sesion.menor_de_edad:
            prods = "; ".join(f"{x['cantidad']} x {x['producto_id']} ({x['nombre']})" for x in ped["productos"])
            entrega = f" Entrega: {ped['sector_cliente']}." if ped.get("sector_cliente") else ""
            partes.append(f"PEDIDO EN CURSO (último total calculado): {prods}.{entrega} Usa estos códigos.")
        if self.sesion.resumen_pendiente:
            partes.append("Ya mostraste el resumen del pedido: si el cliente confirma, llama generar_cotizacion sin datos; "
                          "si cambia algo, vuelve a llamar resumen_pedido.")
        if self.sesion.solicita_humano and not self.sesion.escalamiento_id:
            partes.append("AVISO: el cliente pidió hablar con una persona o presentó una queja. "
                          "Usa escalar_a_asesor ahora y avísale que ya lo conectaste; no le preguntes antes.")
        if self.sesion.alternativas_ofrecidas >= SETTINGS.max_alternativas:
            partes.append(
                f"ALERTA: ya ofreciste {self.sesion.alternativas_ofrecidas} alternativas. No ofrezcas más: "
                "despídete con gratitud y usa registrar_resultado.")
        return " ".join(partes)

    def _ya_dijo_mor(self) -> bool:
        saludo = normalizar(SALUDO_OFICIAL)
        return any(re.search(r"\bmor\b", normalizar(r).replace(saludo, " ")) for _, r in self.turnos)

    @staticmethod
    def _productos_con_precio(pasos: list[dict]) -> list[tuple[str, int]]:
        out = []
        for p in pasos:
            if p["nombre"] != "consultar_catalogo" or not p["ok"] or not isinstance(p["observacion"], list):
                continue
            for i in p["observacion"]:
                if isinstance(i, dict):
                    for x in [i, *(i.get("otros_en_presupuesto") or [])]:
                        if x.get("nombre") and x.get("precio_cop"):
                            out.append((x["nombre"], x["precio_cop"]))
        return out

    def _transcripcion(self, ultimos: int = 8) -> str:
        if not self.turnos:
            return "(conversación nueva)"
        return "\n".join(f"Cliente: {c.strip()}\nMor: {l.strip()}" for c, l in self.turnos[-ultimos:])

    def _leer_intencion(self, mensaje: str) -> tuple[bool, bool]:
        """(confirma, solicita_humano). En el primer turno no hay nada que confirmar."""
        ultima = self.turnos[-1][1] if self.turnos else "(inicio de la conversación)"
        try:
            r = self._predecir(self.detectar_confirmacion, ultima_respuesta_mor=ultima, mensaje_cliente=mensaje)
        except ERRORES_TRANSITORIOS as e:
            log.warning("No se pudo leer la intención del cliente (%s); se asume que no confirma.", type(e).__name__)
            return False, False  # lo más seguro: no ejecutar acciones que piden confirmación
        confirma = bool(r.confirma) and bool(self.turnos)
        return confirma, bool(getattr(r, "solicita_humano", False))

    @staticmethod
    def _recibo_del_turno(pasos: list[dict]) -> str:
        """Texto oficial del recibo si en este turno se generó uno (el último, si hubo varios)."""
        recibo = ""
        for p in pasos:
            if p["nombre"] == "generar_cotizacion" and p["ok"] and isinstance(p["observacion"], dict):
                recibo = p["observacion"].get("recibo") or recibo
        return recibo

    @staticmethod
    def _instrucciones_del_turno(pasos: list[dict]) -> str:
        texto = ""
        for p in pasos:
            if p["nombre"] == "generar_cotizacion" and p["ok"] and isinstance(p["observacion"], dict):
                texto = p["observacion"].get("instrucciones_pago") or texto
        return texto

    @staticmethod
    def _resumen_del_turno(pasos: list[dict]) -> str:
        resumen = ""
        for p in pasos:
            if p["nombre"] == "resumen_pedido" and p["ok"] and isinstance(p["observacion"], dict):
                resumen = p["observacion"].get("resumen") or resumen
        return resumen

    @staticmethod
    def _productos_vistos(pasos: list[dict]) -> list[str]:
        ids: list[str] = []
        for p in pasos:
            if p["nombre"] == "consultar_catalogo" and p["ok"] and isinstance(p["observacion"], list):
                ids += [i["producto_id"] for i in p["observacion"] if isinstance(i, dict) and "producto_id" in i]
        return list(dict.fromkeys(ids))

    def _problemas(self, texto: str) -> list[str]:
        s = self.sesion
        previas = [t[1] for t in self.turnos]
        return (detectar_violaciones(texto, SETTINGS.max_emojis)
                + acciones_no_respaldadas(texto, s.acciones_ejecutadas)
                + montos_no_respaldados(texto, s.fuentes)
                + medios_de_pago_no_respaldados(texto, s.fuentes)
                + promesas_de_tiempo(texto)
                + cobertura_no_verificada(texto, s.acciones_ejecutadas)
                + contradicciones_envio(previas + [texto])
                + revela_comisiones(texto)
                + nombres_alterados(texto, [p.nombre for p in self.almacen.catalogo.productos()])
                # v0.2.1
                + ([] if s.menor_de_edad else tuteo(texto, SALUDO_OFICIAL))
                + habla_en_masculino(texto)
                + promesa_de_revision(texto)
                + datos_bancarios(texto)
                + mor_en_pregunta_operativa(texto)
                + precio_omitido(texto, self._productos_turno)
                + ([] if s.menor_de_edad else falta_autorizacion(texto, self._mensaje_actual, s.consentimiento)))

    def _revisar(self, respuesta: str) -> tuple[str, list[str], list[str], bool]:
        """Devuelve (respuesta final, problemas crudos, problemas tras reescribir, usó mensaje seguro)."""
        crudos = self._problemas(respuesta)
        if not crudos:
            return respuesta, [], [], False
        try:
            corregida = self._predecir(self.reescribir, mensaje=respuesta, problemas=crudos).mensaje_corregido
        except ERRORES_TRANSITORIOS:
            return FALLBACK_SEGURO, crudos, crudos, True
        finales = self._problemas(corregida)
        if any(es_critico(p) for p in finales):
            return FALLBACK_SEGURO, crudos, finales, True
        return corregida, crudos, finales, False

    # ------------------------------------------------------------------ turno
    def forward(self, mensaje_cliente: str) -> dspy.Prediction:
        s = self.sesion
        s.turno += 1
        primer_turno = not self.turnos
        self._mensaje_actual, self._productos_turno = mensaje_cliente, []
        if detecta_menor(mensaje_cliente):
            marcar_menor(self.almacen, s)   # bloqueo en código: ninguna herramienta de compra funciona desde aquí
        s.confirmacion_vigente, pide_persona = self._leer_intencion(mensaje_cliente)
        s.solicita_humano = s.solicita_humano or pide_persona  # si ya la pidió, sigue valiendo hasta escalar
        lectura = {"confirma": s.confirmacion_vigente, "solicita_humano": s.solicita_humano}

        try:
            pred = self.react(mensaje_cliente=mensaje_cliente, historial=self._transcripcion(),
                              contexto=self._contexto())
        except ERRORES_TRANSITORIOS as e:
            return self._turno_con_error(mensaje_cliente, e)
        pasos = pasos_de(pred.trajectory)
        self._productos_turno = self._productos_con_precio(pasos)

        # Lo que se ejecutó con éxito respalda lo que Mor puede afirmar y las cifras que puede dar.
        s.fuentes.append(mensaje_cliente)
        s.mensajes_cliente.append(mensaje_cliente)
        for p in pasos:
            if p["ok"]:
                s.acciones_ejecutadas.add(p["nombre"])
                s.fuentes.append(str(p["observacion"]))

        respuesta, crudos, finales, fallback = self._revisar(pred.respuesta)
        respuesta = formato_pesos(respuesta)  # v0.2.1: un solo formato, "$28.332"
        # El recibo lo arma el código: el cliente siempre ve el formato oficial, escriba lo que escriba el modelo.
        recibo = self._recibo_del_turno(pasos)
        if recibo:
            respuesta = integrar_recibo(respuesta, recibo, mensaje_seguro=fallback)
            # v0.2.1: con transferencia, las cuentas (config/cuentas_pago.json) van debajo del recibo.
            respuesta = integrar_pago(respuesta, recibo, self._instrucciones_del_turno(pasos))
        # El resumen del pedido también lo pone el código (v0.2): el cliente confirma exactamente lo que se despacha.
        resumen = self._resumen_del_turno(pasos)
        if resumen and not recibo and not fallback:
            respuesta = integrar_resumen(respuesta, resumen)
        if primer_turno and not fallback:
            respuesta = poner_saludo(respuesta)

        vistos = self._productos_vistos(pasos)
        try:
            estado = self._predecir(
                self.clasificar_estado,
                mensaje_cliente=mensaje_cliente, respuesta_mor=respuesta,
                herramientas_usadas=[p["nombre"] for p in pasos],
                productos_consultados=vistos,
                alternativas_previas=s.alternativas_ofrecidas)
        except ERRORES_TRANSITORIOS as e:
            log.warning("No se pudo clasificar el estado del turno (%s); se usa uno neutro.", type(e).__name__)
            estado = dspy.Prediction(etapa="descubrir", intencion_cliente="exploracion", tipo_objecion="ninguna",
                                     alternativas_ofrecidas=s.alternativas_ofrecidas, productos_mencionados=[],
                                     siguiente_accion="Revisar manualmente: falló la clasificación automática.")

        # Lo primero que Mor presenta es la propuesta (puede ser varios productos pedidos a la vez).
        # Los productos distintos que presente después cuentan como alternativas. Se cuenta lo que Mor
        # mencionó al cliente, no lo que solo consultó en el catálogo.
        mencionados = {i for i in estado.productos_mencionados if self.almacen.catalogo.obtener(i, incluir_ocultos=True)}
        nuevos = mencionados - s.productos_ofrecidos
        if not s.productos_ofrecidos:
            s.principales = set(nuevos)
        s.productos_ofrecidos |= nuevos
        s.alternativas_ofrecidas = len(s.productos_ofrecidos - s.principales)

        etapa, intencion, objecion = estado.etapa, estado.intencion_cliente, estado.tipo_objecion
        if s.menor_de_edad:  # decisión del PO: se registra como no apto, nunca como interés
            etapa, intencion, objecion = "despedida", "no_apto", "ninguna"
        interno = EstadoInterno(
            etapa=etapa, intencion_cliente=intencion,
            tipo_objecion=objecion, alternativas_ofrecidas=s.alternativas_ofrecidas,
            productos_mencionados=estado.productos_mencionados, siguiente_accion=estado.siguiente_accion)

        if s.menor_de_edad and not any(r.cliente_id == s.cliente_id and r.resultado == "no_apto"
                                       for r in self.almacen.resultados):
            from .models import Resultado
            self.almacen.resultados.append(Resultado(cliente_id=s.cliente_id, resultado="no_apto",
                                                     alternativas_ofrecidas=s.alternativas_ofrecidas))
        self.turnos.append((mensaje_cliente.strip(), respuesta.strip()))
        return dspy.Prediction(
            respuesta=respuesta, respuesta_original=pred.respuesta, estado_interno=interno,
            trajectory=pred.trajectory, pasos=pasos, problemas_crudos=crudos,
            problemas_finales=finales, fallback=fallback, lectura=lectura, error_modelo="")

    def _turno_con_error(self, mensaje_cliente: str, error: Exception) -> dspy.Prediction:
        """Un fallo del modelo no debe terminar la conversación: se responde con un aviso y se deja constancia."""
        log.error("El modelo falló en este turno: %s", type(error).__name__)
        self.turnos.append((mensaje_cliente.strip(), MENSAJE_TECNICO))
        interno = EstadoInterno(
            etapa="descubrir", intencion_cliente="exploracion", tipo_objecion="ninguna",
            alternativas_ofrecidas=self.sesion.alternativas_ofrecidas, productos_mencionados=[],
            siguiente_accion="Revisar manualmente: el modelo falló en este turno.")
        return dspy.Prediction(
            respuesta=MENSAJE_TECNICO, respuesta_original=MENSAJE_TECNICO, estado_interno=interno, trajectory={},
            pasos=[], problemas_crudos=[], problemas_finales=[], fallback=False,
            lectura={"confirma": False, "solicita_humano": self.sesion.solicita_humano},
            error_modelo=type(error).__name__)


def configurar_lm(modelo: str = SETTINGS.modelo) -> None:
    """Configura el modelo de lenguaje global de DSPy (la clave va en la variable de entorno del proveedor)."""
    dspy.configure(lm=dspy.LM(modelo, temperature=SETTINGS.temperatura, max_tokens=1500), adapter=crear_adaptador())
