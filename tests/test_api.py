"""Pruebas de la API web (api.py). Usan un agente falso: no llaman al modelo ni cuestan nada."""
import dspy
import pytest
from fastapi.testclient import TestClient

from api import crear_app
from mor import data
from mor.models import EstadoInterno

TOKEN = "token-de-prueba-suficientemente-largo"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class AgenteFalso:
    creados: list[str] = []

    def __init__(self, almacen, cliente_id, canal):
        self.sesion = almacen.sesion(cliente_id, canal)
        self.mensajes: list[str] = []
        AgenteFalso.creados.append(cliente_id)

    def __call__(self, mensaje_cliente):
        self.mensajes.append(mensaje_cliente)
        if "asesor" in mensaje_cliente:
            self.sesion.solicita_humano = True
        estado = EstadoInterno(etapa="descubrir", intencion_cliente="exploracion", tipo_objecion="ninguna",
                               alternativas_ofrecidas=0, productos_mencionados=["SYP-001"],
                               siguiente_accion="Preguntar el municipio.")
        return dspy.Prediction(respuesta=f"Hola, mor. Mensaje {len(self.mensajes)}: {mensaje_cliente}",
                               estado_interno=estado, error_modelo="")


@pytest.fixture
def cliente():
    AgenteFalso.creados = []
    app = crear_app(almacen=data.Almacen(), fabrica_agente=AgenteFalso, configurar_modelo=False, token=TOKEN)
    with TestClient(app) as c:
        yield c


def test_salud_no_pide_token(cliente):
    r = cliente.get("/salud")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_mensaje_sin_token_o_con_token_errado_se_rechaza(cliente):
    cuerpo = {"cliente_id": "573001112233", "texto": "Hola"}
    assert cliente.post("/mensaje", json=cuerpo).status_code == 401
    assert cliente.post("/mensaje", json=cuerpo, headers={"Authorization": "Bearer otro"}).status_code == 401


def test_mensaje_responde_y_conserva_la_conversacion_por_cliente(cliente):
    r1 = cliente.post("/mensaje", json={"cliente_id": "573001112233", "texto": "Hola"}, headers=AUTH)
    r2 = cliente.post("/mensaje", json={"cliente_id": "573001112233", "texto": "¿Precio?"}, headers=AUTH)
    r3 = cliente.post("/mensaje", json={"cliente_id": "573009998877", "texto": "Hola"}, headers=AUTH)
    assert r1.status_code == r2.status_code == r3.status_code == 200
    assert "Mensaje 2" in r2.json()["respuesta"]          # mismo cliente: sigue la misma conversación
    assert "Mensaje 1" in r3.json()["respuesta"]          # otro cliente: conversación nueva
    assert AgenteFalso.creados == ["573001112233", "573009998877"]
    cuerpo = r1.json()
    assert cuerpo["productos_mencionados"] == ["SYP-001"] and cuerpo["escalar_a_humano"] is False
    assert "comision" not in str(cuerpo).lower()


def test_pedir_asesor_marca_escalamiento(cliente):
    r = cliente.post("/mensaje", json={"cliente_id": "573001112233", "texto": "quiero un asesor"}, headers=AUTH)
    assert r.json()["escalar_a_humano"] is True


@pytest.mark.parametrize("cuerpo", [
    {"cliente_id": "", "texto": "Hola"},
    {"cliente_id": "57300 111", "texto": "Hola"},
    {"cliente_id": "573001112233", "texto": ""},
    {"cliente_id": "573001112233", "texto": "x" * 2001},
    {"cliente_id": "573001112233", "texto": "Hola", "canal": "telegrama"},
])
def test_entradas_invalidas(cliente, cuerpo):
    assert cliente.post("/mensaje", json=cuerpo, headers=AUTH).status_code == 422


def test_olvidar_sesion_reinicia_la_conversacion(cliente):
    cliente.post("/mensaje", json={"cliente_id": "573001112233", "texto": "Hola"}, headers=AUTH)
    assert cliente.delete("/sesion/573001112233", headers=AUTH).json()["existia"] is True
    r = cliente.post("/mensaje", json={"cliente_id": "573001112233", "texto": "Hola"}, headers=AUTH)
    assert "Mensaje 1" in r.json()["respuesta"]


def test_sin_token_configurado_no_arranca():
    with pytest.raises(RuntimeError, match="MOR_API_TOKEN"):
        crear_app(almacen=data.Almacen(), fabrica_agente=AgenteFalso, configurar_modelo=False, token="corto")
