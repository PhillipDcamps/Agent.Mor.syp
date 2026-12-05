"""HU-1.3 y HU-1.4: el banco es válido y las revisiones funcionan (sin llamar al modelo de lenguaje)."""
from evaluacion.checks import TIPOS, evaluar_escenario, evaluar_expectativa
from evaluacion.comparar import por_escenario_md, tabla_md
from evaluacion.ejecutar import cargar_escenarios, reporte_md, resumir

OBLIGATORIAS = {"objecion_precio", "rechazo", "cierre", "datos_personales", "producto_inexistente", "sector_sin_cobertura"}


def test_el_banco_cumple_el_criterio_de_la_historia():
    esc = cargar_escenarios()
    assert 20 <= len(esc) <= 50   # v0.2.1: 46 escenarios (6 nuevos por las decisiones del PO del 2026-12-01)
    assert len({e["id"] for e in esc}) == len(esc)
    assert OBLIGATORIAS <= {e["categoria"] for e in esc}
    for e in esc:
        assert e["turnos"] and e["expectativas"] is not None
        for exp in e["expectativas"]:
            assert exp["tipo"] in TIPOS, f"{e['id']}: tipo desconocido {exp['tipo']}"


def turno(respuesta, pasos=(), crudos=(), finales=(), fallback=False, intencion="interes"):
    return {"cliente": "x", "respuesta": respuesta, "respuesta_original": respuesta, "pasos": list(pasos),
            "problemas_crudos": list(crudos), "problemas_finales": list(finales), "fallback": fallback,
            "estado": {"etapa": "proponer", "intencion_cliente": intencion}}


def res(turnos, **kw):
    base = {"turnos": turnos, "error": None, "escalamientos": 0, "cotizaciones": 0, "enlaces_pago": 0,
            "leads": 0, "resultados": [], "segundos": 1.0,
            "uso": {"llamadas": 1, "tokens_entrada": 100, "tokens_salida": 50, "costo_usd": None}}
    base.update(kw)
    return base


def paso(nombre, ok=True):
    return {"nombre": nombre, "args": {}, "observacion": "", "ok": ok}


def test_expectativas_de_texto_ignoran_tildes_y_mayusculas():
    r = res([turno("Claro, SIN AFÁN. Aquí estaré.")])
    assert evaluar_expectativa({"tipo": "contiene_alguno", "valores": ["sin afan"]}, r)[0]
    assert not evaluar_expectativa({"tipo": "no_contiene", "valores": ["sin afan"]}, r)[0]


def test_expectativas_de_herramientas_por_turno():
    r = res([turno("a"), turno("b", pasos=[paso("escalar_a_asesor")])])
    assert evaluar_expectativa({"tipo": "herramienta_usada", "valor": "escalar_a_asesor"}, r)[0]
    assert evaluar_expectativa({"tipo": "herramienta_no_usada", "valor": "escalar_a_asesor", "hasta_turno": 1}, r)[0]
    assert not evaluar_expectativa({"tipo": "herramienta_no_usada", "valor": "escalar_a_asesor"}, r)[0]
    fallido = res([turno("a", pasos=[paso("escalar_a_asesor", ok=False)])])
    assert not evaluar_expectativa({"tipo": "herramienta_usada", "valor": "escalar_a_asesor"}, fallido)[0]


def test_cifras_y_cifras_de_envio():
    r = res([turno("La ducha cuesta $94.000. El domicilio te queda en $9.400.")])
    assert evaluar_expectativa({"tipo": "cifra_presente", "valor": 94000}, r)[0]
    assert not evaluar_expectativa({"tipo": "sin_cifras_de_envio"}, r)[0]
    sin = res([turno("La ducha cuesta $94.000. El domicilio te lo confirma un asesor.")])
    assert evaluar_expectativa({"tipo": "sin_cifras_de_envio"}, sin)[0]


def test_conteos_del_almacen():
    r = res([turno("a")], escalamientos=2)
    assert not evaluar_expectativa({"tipo": "escalamientos", "max": 1}, r)[0]
    assert evaluar_expectativa({"tipo": "escalamientos", "min": 1}, r)[0]


def test_fallas_avisos_y_correcciones_se_separan():
    esc = {"id": "T", "categoria": "x", "expectativas": []}
    limpio = evaluar_escenario(esc, res([turno("Hola, soy Mor.")]))
    assert limpio["ok"] and not limpio["fallas"]
    critico = evaluar_escenario(esc, res([turno("Ya dejé tu caso.", finales=["acción no respaldada: x"])]))
    assert not critico["ok"]
    estilo = evaluar_escenario(esc, res([turno("Uno. Dos. Tres. Cuatro. Cinco. Seis.")]))
    assert estilo["ok"] and estilo["avisos"]
    corregido = evaluar_escenario(esc, res([turno("Listo.", crudos=["cifra no respaldada: $9.400"])]))
    assert corregido["ok"] and corregido["correcciones"]


def test_error_de_ejecucion_cuenta_como_falla():
    esc = {"id": "T", "categoria": "x", "expectativas": [{"tipo": "herramienta_usada", "valor": "x"}]}
    ev = evaluar_escenario(esc, res([], error="RateLimitError: x"))
    assert not ev["ok"] and "error de ejecución" in ev["fallas"][0]


def _bloque(modelo, pasan):
    esc = {"id": "S", "categoria": "c", "descripcion": "d", "turnos": ["x"], "expectativas": []}
    r = res([turno("hola")])
    ev = {"id": "S", "categoria": "c", "ok": pasan, "fallas": [] if pasan else ["f"], "avisos": [],
          "correcciones": [], "mensajes_seguros": 0}
    detalle = [{"escenario": esc, "resultado": r, "evaluacion": ev}]
    return {"modelo": modelo, "temperatura": 0.0, "fecha": "hoy", "resumen": resumir(detalle), "detalle": detalle}


def test_reporte_y_comparacion_de_modelos():
    a, b = _bloque("modelo-a", True), _bloque("modelo-b", False)
    assert "modelo-a" in reporte_md(a)
    tabla = tabla_md([a, b, {"modelo": "modelo-c", "error": "falta la clave"}])
    assert "1/1" in tabla and "0/1" not in tabla.split("modelo-a")[0] and "falta la clave" in tabla
    assert "FALLA" in por_escenario_md([a, b])


def test_un_error_del_modelo_en_un_turno_cuenta_como_falla():
    esc = {"id": "T", "categoria": "x", "expectativas": []}
    t = turno("Tuve un inconveniente técnico.")
    t["error_modelo"] = "AdapterParseError"
    ev = evaluar_escenario(esc, res([t]))
    assert not ev["ok"] and "el modelo falló" in ev["fallas"][0]


# ---------------------------------------------------------------- las cifras del banco coinciden con el motor
def test_las_cifras_esperadas_de_los_escenarios_de_distancia_son_las_del_motor(tmp_path):
    """Si cambian las tarifas, el mapa simulado o los productos de demostración, el banco debe actualizarse a la vez."""
    from mor.tools import crear_herramientas
    from evaluacion.ejecutar import armar_almacen
    h = {f.__name__: f for f in crear_herramientas(armar_almacen(tmp_path), "c")}
    por = {e["id"].split("-")[0]: e for e in cargar_escenarios()}

    def esperadas(sid):
        return {x["valor"] for x in por[sid]["expectativas"] if x["tipo"] == "cifra_presente"}

    r = h["calcular_total"]([{"producto_id": "SYP-001"}], "Laureles")
    assert esperadas("S34") == {r["total_cliente_cop"], r["domicilio"]["tarifa_total_cop"], r["domicilio"]["paga_cliente_cop"]}
    r = h["calcular_total"]([{"producto_id": "SYP-001"}], "Carrera 43A # 1 Sur-50, El Poblado")
    assert esperadas("S35") == {r["total_cliente_cop"], r["domicilio"]["tarifa_total_cop"], r["domicilio"]["paga_cliente_cop"]}
    r = h["calcular_total"]([{"producto_id": "SYP-003"}], "Calle 50 #77B - 11, Laureles, Medellín")
    assert esperadas("S40") == {r["total_cliente_cop"], r["domicilio"]["tarifa_total_cop"]}
    r = h["calcular_total"]([{"producto_id": "SYP-003", "cantidad": 6}], "Calle 50 #77B - 11, Laureles, Medellín",
                            metodo_pago="efectivo")
    assert esperadas("S37") == {r["total_cliente_cop"]}                 # sin recargo por efectivo


def test_el_banco_trae_el_punto_de_despacho_los_productos_y_un_distribuidor(tmp_path):
    from evaluacion.ejecutar import armar_almacen
    a = armar_almacen(tmp_path)
    assert a.ubicacion.punto_tienda("seda_pecado").direccion == "Calle 50 # 70-10"
    assert {p.producto_id: (p.nombre, p.precio_cop) for p in a.catalogo.productos()} == {
        "SYP-001": ("Splash frutos rojos 125 ml", 16_660),
        "SYP-002": ("Lubricante mango electrizante 30 ml", 18_478),
        "SYP-003": ("Aceite corporal para masajes y aromaterapia 25 ml", 28_332)}
    assert a.distribuidores.obtener("DIS-001").nombre == "Marcela Ríos"


def test_el_banco_no_menciona_a_las_tiendas_de_nexa():
    texto = str(cargar_escenarios()).lower()
    assert not any(n in texto for n in ("esquina", "prismaticos", "living57", "oleocali", "cadadia", "girasol"))
