"""API web de Mor: el punto por el que n8n le entrega cada mensaje del cliente y recibe la respuesta.

    uvicorn api:crear_app --factory --host 0.0.0.0 --port 8000

Variables de entorno:
    MOR_API_TOKEN   obligatoria. n8n la envía en el encabezado  Authorization: Bearer <token>
    MOR_DEMO=1      usa el catálogo de demostración (3 productos, mapa simulado, distribuidor DIS-001)
    MOR_MODEL y la clave del proveedor, igual que en la consola (ver .env.example)

Rutas:
    GET    /salud                 sin token. La usa Railway para saber si el servicio está vivo.
    POST   /mensaje               {"cliente_id": "573001234567", "texto": "Hola", "canal": "whatsapp"}
    DELETE /sesion/{cliente_id}   olvida la conversación de ese cliente (para pruebas)

LÍMITE v0.1: las conversaciones viven en la memoria del servicio. Si Railway lo reinicia o se despliega una versión
nueva, Mor olvida las conversaciones en curso. Pasarlas a Postgres es el paso siguiente.
"""
import hmac
import logging
import os
import threading
from contextlib import asynccontextmanager
from typing import Callable, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from mor import data
from mor.agent import MorAgent, configurar_lm
from mor.config import SETTINGS

log = logging.getLogger("uvicorn.error")  # sale en los registros de Railway junto a los de uvicorn
VERSION = "0.1"
MAX_TEXTO = 2000


class Mensaje(BaseModel):
    cliente_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:+\-]+$",
                            description="Identificador estable del cliente; en WhatsApp, su número.")
    texto: str = Field(min_length=1, max_length=MAX_TEXTO)
    canal: str = Field(default="whatsapp", pattern=r"^(whatsapp|instagram|web|consola)$")


class Respuesta(BaseModel):
    cliente_id: str
    respuesta: str
    escalar_a_humano: bool          # n8n debe avisar a un asesor
    etapa: str
    intencion_cliente: str
    siguiente_accion: str
    productos_mencionados: list[str]
    error_modelo: str               # vacío si el modelo respondió bien


def crear_app(almacen: Optional[data.Almacen] = None,
              fabrica_agente: Callable[..., MorAgent] = MorAgent,
              configurar_modelo: bool = True,
              token: Optional[str] = None) -> FastAPI:
    token = token if token is not None else os.getenv("MOR_API_TOKEN", "")
    if len(token) < 24:
        raise RuntimeError("Define MOR_API_TOKEN con al menos 24 caracteres (por ejemplo: python -c "
                           "\"import secrets; print(secrets.token_urlsafe(32))\").")
    demo = os.getenv("MOR_DEMO", "") == "1"
    if almacen is None:
        if demo:
            from mor.demo import crear_almacen_demo
            almacen = crear_almacen_demo()
        else:
            almacen = data.Almacen()

    agentes: dict[str, MorAgent] = {}
    candados: dict[str, threading.Lock] = {}
    candado_global = threading.Lock()

    @asynccontextmanager
    async def ciclo(_app: FastAPI):
        if configurar_modelo:
            configurar_lm()
        log.info("Mor %s lista (modelo %s, demo=%s)", VERSION, SETTINGS.modelo, demo)
        yield

    app = FastAPI(title="Mor · Seda & Pecado", version=VERSION, lifespan=ciclo)

    def autorizado(authorization: str = Header(default="")) -> None:
        recibido = authorization.removeprefix("Bearer ").strip()
        if not hmac.compare_digest(recibido.encode(), token.encode()):
            raise HTTPException(status_code=401, detail="Token inválido")

    def agente_de(cliente_id: str, canal: str) -> tuple[MorAgent, threading.Lock]:
        with candado_global:
            if cliente_id not in agentes:
                agentes[cliente_id] = fabrica_agente(almacen=almacen, cliente_id=cliente_id, canal=canal)
                candados[cliente_id] = threading.Lock()
            return agentes[cliente_id], candados[cliente_id]

    @app.get("/salud")
    def salud() -> dict:
        return {"ok": True, "agente": "Mor", "version": VERSION, "demo": demo}

    # Funciones síncronas: FastAPI las corre en hilos aparte, así un cliente lento no frena a los demás.
    @app.post("/mensaje", response_model=Respuesta, dependencies=[Depends(autorizado)])
    def mensaje(m: Mensaje) -> Respuesta:
        agente, candado = agente_de(m.cliente_id, m.canal)
        with candado:  # dos mensajes seguidos del mismo cliente se atienden en orden, nunca a la vez
            out = agente(mensaje_cliente=m.texto.strip())
        e = out.estado_interno
        return Respuesta(
            cliente_id=m.cliente_id, respuesta=out.respuesta,
            escalar_a_humano=bool(agente.sesion.solicita_humano or agente.sesion.escalamiento_id),
            etapa=e.etapa, intencion_cliente=e.intencion_cliente, siguiente_accion=e.siguiente_accion,
            productos_mencionados=list(e.productos_mencionados), error_modelo=out.error_modelo)

    @app.delete("/sesion/{cliente_id}", dependencies=[Depends(autorizado)])
    def olvidar(cliente_id: str) -> dict:
        with candado_global:
            existia = agentes.pop(cliente_id, None) is not None
            candados.pop(cliente_id, None)
            almacen.sesiones.pop(cliente_id, None)
        return {"ok": True, "existia": existia}

    return app

