"""HU-2.1: reglas editables, validaciones y vigencias."""
import copy
import os
from datetime import date

import pytest

from mor import reglas as R

from tests.reglas_prueba import TIENDAS_PRUEBA as TIENDAS, tablas_prueba


def tablas():
    return copy.deepcopy(tablas_prueba())


def errores(t):
    return R.validar(t, TIENDAS)[0]


def test_la_semilla_de_seda_y_pecado_es_valida_y_sin_comisiones():
    errs, avisos, datos = R.validar(R.tablas_semilla(), {"seda_pecado"})
    assert errs == [] and avisos == []
    repo = R.ReglasRepo(datos)
    assert [(z.zona, z.tarifa_total_cop) for z in repo.zonas_en()] == [("A", 7_900), ("B", 10_500), ("C", 13_900), ("D", 13_900)]
    assert repo.aporte("seda_pecado", "C") == 4_500                        # PROVISIONAL, por definir
    assert repo.regla_comision("seda_pecado") is None                      # comisiones por definir
    assert {r.condicion for r in repo.recargos} == set(R.CONDICIONES_RECARGO) - {"recaudo_efectivo"}   # PO, 2026-11-29


def test_la_semilla_ya_no_trae_tiendas_de_nexa():
    texto = str(R.tablas_semilla()).lower()
    assert not any(n in texto for n in ("esquina", "prismaticos", "living57", "nexa"))


def test_una_tienda_que_no_existe_no_es_valida():
    t = tablas()
    t["tiendas_domicilio"].append({"tienda_id": "tienda_inexistente", "zona": "A", "aporte_cop": 4_500, "_fila": 9})
    assert any("'tienda_inexistente' no existe" in e for e in errores(t))


@pytest.mark.parametrize("km,zona", [(0, "A"), (3, "A"), (3.01, "B"), (5, "B"), (5.5, "C"), (8, "C"), (8.1, "D"), (25, "D")])
def test_los_limites_de_zona_son_cerrados_a_la_derecha(km, zona):
    repo = R.ReglasRepo.desde_tablas(tablas_prueba(), TIENDAS)
    z = repo.zona_para_km(km)
    assert (z.zona if z else None) == zona


def test_sin_zona_d_lo_que_pasa_de_8_km_no_tiene_cobertura():
    t = tablas()
    t["zonas"] = t["zonas"][:3]
    t["tiendas_domicilio"] = [r for r in t["tiendas_domicilio"] if r["zona"] != "D"]
    assert R.ReglasRepo.desde_tablas(t, TIENDAS).zona_para_km(8.1) is None


def test_la_zona_d_cobra_por_km_adicional_y_paga_al_domiciliario_por_km():
    from decimal import Decimal
    repo = R.ReglasRepo.desde_tablas(tablas_prueba(), TIENDAS)
    d = repo.zona_para_km(10)
    assert d.km_extra(Decimal(10)) == 2 and d.tarifa_para_km(Decimal(10)) == 16_700 and d.pago_para_km(Decimal(10)) == 11_800
    assert d.km_extra(Decimal("8.01")) == 1  # cualquier fracción cuenta como km completo


def test_solo_la_zona_con_km_adicional_puede_quedar_sin_limite():
    t = tablas()
    t["zonas"][2]["km_hasta"] = None
    assert any("sin límite" in e and "fila 4" in e for e in errores(t))


def test_aporte_con_umbral_y_rampa():
    a = R.AporteZona("x", "A", 4_500, umbral_ticket_cop=35_000, rampa_pct=R.Decimal(30))
    assert [R.aporte_para_ticket(a, v) for v in (20_000, 34_999, 35_000, 45_000, 50_000, 65_000, 500_000)] == [0, 0, 0, 3_000, 4_500, 4_500, 4_500]
    sin_rampa = R.AporteZona("x", "A", 4_500, umbral_ticket_cop=35_000)
    assert [R.aporte_para_ticket(sin_rampa, v) for v in (34_999, 35_000)] == [0, 4_500]


def test_rampa_fuera_de_0_100_o_umbral_negativo():
    t = tablas()
    t["tiendas_domicilio"][0]["rampa_pct"] = 130
    t["tiendas_domicilio"][1]["umbral_ticket_cop"] = -5
    errs = errores(t)
    assert any("rampa_pct" in e and "fila 2" in e for e in errs) and any("umbral_ticket_cop" in e for e in errs)


def test_minimo_mayor_que_maximo_se_rechaza_con_fila():
    t = tablas()
    t["comisiones"][2]["minimo_cop"] = 2_000_000
    assert any("Hoja 'comisiones', fila 4" in e and "mínimo" in e for e in errores(t))


def test_km_desde_debe_ser_menor_que_km_hasta():
    t = tablas()
    t["zonas"][0].update(km_desde=4, km_hasta=2)
    assert any("Hoja 'zonas', fila 2" in e and "km_desde" in e for e in errores(t))


def test_porcentajes_fuera_de_0_100():
    for valor in (-1, 101):
        t = tablas()
        t["comisiones"][0]["porcentaje"] = valor
        assert any("porcentaje" in e for e in errores(t)), valor
    t = tablas()
    t["descuentos"][0]["descuento_pp"] = 150
    assert any("Hoja 'descuentos'" in e for e in errores(t))


def test_zonas_que_se_traslapan_se_rechazan():
    t = tablas()
    t["zonas"][1]["km_desde"] = 2.5  # B arranca antes de que termine A
    assert any("se traslapan" in e for e in errores(t))
    t = tablas()
    t["zonas"][3]["km_desde"] = 6  # D (abierta) se mete en C
    assert any("se traslapan" in e for e in errores(t))


def test_zonas_traslapadas_pero_con_vigencias_distintas_se_aceptan():
    t = tablas()
    for z in t["zonas"][:2]:
        z["vigente_hasta"] = "2026-12-31"   # A y B actuales se cierran a fin de año
    t["zonas"] += [{"zona": "A", "km_desde": 0, "km_hasta": 3.5, "tarifa_total_cop": 8_500, "vigente_desde": "2027-01-01", "_fila": 6},
                   {"zona": "B", "km_desde": 3.5, "km_hasta": 5, "tarifa_total_cop": 11_000, "vigente_desde": "2027-01-01", "_fila": 7}]
    assert errores(t) == []
    repo = R.ReglasRepo.desde_tablas(t, TIENDAS)
    assert repo.zona_para_km(3.2, date(2026, 12, 31)).zona == "B"               # antes del cambio, 3,2 km era zona B
    assert repo.zona_para_km(3.2, date(2027, 1, 1)).tarifa_total_cop == 8_500   # desde el 1 de enero es zona A nueva


def test_hueco_entre_zonas_es_advertencia_no_error():
    t = tablas()
    t["zonas"][1].update(km_desde=3.5)
    errs, avisos, _ = R.validar(t, TIENDAS)
    assert errs == [] and any("no hay ninguna zona" in a for a in avisos)


def test_zona_inexistente_o_tienda_inexistente():
    t = tablas()
    t["tiendas_domicilio"][0]["zona"] = "Z"
    t["tiendas_domicilio"][1]["tienda_id"] = "fantasma"
    errs = errores(t)
    assert any("zona 'Z'" in e for e in errs) and any("'fantasma'" in e for e in errs)


def test_fecha_con_formato_malo_y_vigencia_invertida():
    t = tablas()
    t["zonas"][0]["vigente_desde"] = "15/01/2027"
    t["zonas"][1].update(vigente_desde="2027-02-01", vigente_hasta="2027-01-01")
    errs = errores(t)
    assert any("AAAA-MM-DD" in e for e in errs) and any("posterior" in e for e in errs)


def test_dos_reglas_del_mismo_tienda_vigentes_a_la_vez():
    t = tablas()
    t["comisiones"].append({"regla_id": "PRB-NUEVA", "tienda_id": "tienda_fija", "tipo": "porcentaje_fijo",
                            "porcentaje": 10, "_fila": 5})
    assert any("vigencias que se cruzan" in e for e in errores(t))
    # cerrando la anterior y programando la nueva, es válido y aplica según la fecha
    t["comisiones"][0]["vigente_hasta"] = "2026-12-31"
    t["comisiones"][3]["vigente_desde"] = "2027-01-01"
    assert errores(t) == []
    repo = R.ReglasRepo.desde_tablas(t, TIENDAS)
    assert repo.regla_comision("tienda_fija", date(2026, 12, 31)).porcentaje == 9
    assert repo.regla_comision("tienda_fija", date(2027, 1, 1)).porcentaje == 10


def _con_escalonada():
    t = tablas()
    t["comisiones"].append({"regla_id": "E1", "tienda_id": "tienda_fija", "tipo": "escalonado", "modo": "tramo", "_fila": 5,
                            "vigente_desde": "2030-01-01"})
    t["comisiones"][0]["vigente_hasta"] = "2029-12-31"
    t["tramos"] = [{"regla_id": "E1", "hasta_cop": 100_000, "porcentaje": 9, "_fila": 2},
                   {"regla_id": "E1", "hasta_cop": None, "porcentaje": 5, "_fila": 3}]
    return t


def test_regla_escalonada_valida_se_acepta():
    assert errores(_con_escalonada()) == []


def test_regla_escalonada_exige_tramos_y_un_ultimo_tramo_sin_limite():
    t = _con_escalonada()
    t["tramos"] = t["tramos"][:1]
    assert any("sin límite" in e for e in errores(t))
    t["tramos"] = []
    assert any("no tiene filas en la hoja 'tramos'" in e for e in errores(t))


def test_tramos_de_una_regla_inexistente():
    t = tablas()
    t["tramos"].append({"regla_id": "NO-EXISTE", "hasta_cop": 10, "porcentaje": 1, "_fila": 9})
    assert any("NO-EXISTE" in e for e in errores(t))


# --- escalera por comportamiento
def test_escalera_exige_piso_y_el_piso_no_supera_la_base():
    t = tablas()
    t["comisiones"][1]["piso_pct"] = None
    assert any("piso_pct" in e for e in errores(t))
    t = tablas()
    t["comisiones"][1]["piso_pct"] = 12
    assert any("piso" in e and "base" in e for e in errores(t))


def test_descuentos_cumple_acepta_1_0_si_no_y_rechaza_otro_valor():
    t = tablas()
    t["descuentos"][0]["cumple"] = "Sí"
    t["descuentos"][1]["cumple"] = "no"
    assert errores(t) == []
    t["descuentos"][2]["cumple"] = "quizás"
    assert any("'cumple' debe ser 1 o 0" in e and "fila 4" in e for e in errores(t))


def test_descuentos_de_una_regla_que_no_es_escalera_o_no_existe():
    t = tablas()
    t["descuentos"].append({"regla_id": "PRB-FIJO", "condicion": "x", "descuento_pp": 1, "cumple": 1, "_fila": 9})
    t["descuentos"].append({"regla_id": "FANTASMA", "condicion": "x", "descuento_pp": 1, "cumple": 1, "_fila": 10})
    errs = errores(t)
    assert any("no es de tipo escalera_comportamiento" in e for e in errs) and any("FANTASMA" in e for e in errs)


def test_condicion_de_descuento_repetida():
    t = tablas()
    t["descuentos"].append(dict(t["descuentos"][0], _fila=9))
    assert any("repetida" in e for e in errores(t))


# --- recargos
def test_recargos_condicion_valida_valor_y_quien_paga():
    t = tablas()
    t["recargos"][0]["condicion"] = "granizo"
    t["recargos"][1]["lo_paga"] = "nadie"
    t["recargos"][2]["pago_domiciliario_cop"] = 99_999
    errs = errores(t)
    assert any("condición 'granizo'" in e for e in errs) and any("'lo_paga'" in e for e in errs) and any("no puede superar" in e for e in errs)


def test_el_recargo_de_efectivo_exige_umbral_y_no_se_repite_la_condicion():
    t = tablas()
    next(r for r in t["recargos"] if r["condicion"] == "recaudo_efectivo")["umbral_cop"] = None
    assert any("umbral_cop" in e for e in errores(t))
    t = tablas()
    t["recargos"].append(dict(t["recargos"][0], recargo_id="OTRO", _fila=9))
    assert any("dos recargos con vigencias que se cruzan" in e for e in errores(t))


def test_campos_obligatorios_por_tipo():
    t = tablas()
    t["comisiones"].append({"regla_id": "X", "tienda_id": "tienda_exito", "tipo": "valor_fijo", "_fila": 5})
    t["comisiones"].append({"regla_id": "Y", "tienda_id": "tienda_exito", "tipo": "inventada", "_fila": 6})
    errs = errores(t)
    assert any("valor_fijo_cop" in e for e in errs) and any("tipo 'inventada'" in e for e in errs)


def test_distancia_negativa_y_sector_repetido():
    t = tablas()
    t["distancias"] = [{"tienda_id": "tienda_fija", "sector": "Laureles", "km": -1, "_fila": 2},
                       {"tienda_id": "tienda_fija", "sector": "Laureles", "km": 2, "_fila": 3},
                       {"tienda_id": "tienda_fija", "sector": "LAURELES ", "km": 2, "_fila": 4}]
    errs = errores(t)
    assert any("km" in e and "fila 2" in e for e in errs) and any("repetido" in e for e in errs)


def test_excel_ida_y_vuelta(tmp_path):
    ruta = tmp_path / "reglas.xlsx"
    R.escribir_excel(tablas_prueba(), ruta)
    repo = R.ReglasRepo.desde_tablas(R.leer_excel(ruta), TIENDAS)
    assert repo.regla_comision("seda_pecado").piso_pct == 7 and len(repo.regla_comision("seda_pecado").descuentos) == 5
    assert repo.zona_para_km(12).zona == "D" and repo.recargo("recaudo_efectivo").umbral_cop == 150_000


def test_un_libro_de_la_version_anterior_sigue_leyendose(tmp_path):
    """Sin las hojas descuentos y recargos ni las columnas nuevas: se lee y queda con valores por defecto."""
    import openpyxl
    wb = openpyxl.Workbook(); wb.remove(wb.active)
    viejo = {"zonas": ["zona", "km_desde", "km_hasta", "tarifa_total_cop", "vigente_desde", "vigente_hasta"],
             "tiendas_domicilio": ["tienda_id", "zona", "aporte_cop", "vigente_desde", "vigente_hasta"],
             "comisiones": ["regla_id", "tienda_id", "tipo", "porcentaje", "valor_fijo_cop", "minimo_cop", "maximo_cop",
                            "modo", "vigente_desde", "vigente_hasta", "nota"],
             "tramos": ["regla_id", "hasta_cop", "porcentaje"], "distancias": ["tienda_id", "sector", "km"]}
    for hoja, cols in viejo.items():
        ws = wb.create_sheet(hoja); ws.append(cols)
    wb["zonas"].append(["A", 0, 3, 7900]); wb["tiendas_domicilio"].append(["tienda_fija", "A", 4500])
    wb.save(tmp_path / "v030.xlsx")
    repo = R.ReglasRepo.desde_tablas(R.leer_excel(tmp_path / "v030.xlsx"), TIENDAS)
    z = repo.zona_para_km(2)
    assert z.tarifa_total_cop == 7_900 and z.pago_domiciliario_cop is None and repo.recargos == []
    assert R.aporte_para_ticket(repo.aporte_zona("tienda_fija", "A"), 1_000) == 4_500  # sin umbral ni rampa: aporte completo


def test_excel_sin_una_hoja_da_mensaje_claro(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook(); wb.active.title = "zonas"; wb.save(tmp_path / "x.xlsx")
    with pytest.raises(ValueError, match="faltan las hojas"):
        R.leer_excel(tmp_path / "x.xlsx")


def test_publicadas_usa_semilla_si_no_hay_archivo_y_recarga_al_cambiar(tmp_path):
    pub = R.ReglasPublicadas(tmp_path / "actual.xlsx", TIENDAS)
    assert pub.repo().origen == "semilla" and "No hay reglas publicadas" in pub.advertencia
    t = tablas(); t["zonas"][0]["tarifa_total_cop"] = 8_000
    R.escribir_excel(t, tmp_path / "actual.xlsx")
    assert pub.repo().zonas_en()[0].tarifa_total_cop == 8_000 and pub.advertencia == ""
    # un cambio posterior se toma sin reiniciar
    t["zonas"][0]["tarifa_total_cop"] = 9_000
    R.escribir_excel(t, tmp_path / "actual.xlsx")
    os.utime(tmp_path / "actual.xlsx", (1, os.stat(tmp_path / "actual.xlsx").st_mtime + 5))
    assert pub.repo().zonas_en()[0].tarifa_total_cop == 9_000


def test_archivo_publicado_danado_no_tumba_la_venta(tmp_path):
    (tmp_path / "actual.xlsx").write_bytes(b"no es un excel")
    pub = R.ReglasPublicadas(tmp_path / "actual.xlsx", TIENDAS)
    assert pub.repo().origen == "semilla" and "no se pudieron leer" in pub.advertencia


def test_un_libro_publicado_con_el_tienda_retirado_cae_a_la_semilla_con_aviso(tmp_path):
    t = tablas()
    t["tiendas_domicilio"].append({"tienda_id": "tienda_inexistente", "zona": "A", "aporte_cop": 4_500, "_fila": 9})
    R.escribir_excel(t, tmp_path / "actual.xlsx")
    pub = R.ReglasPublicadas(tmp_path / "actual.xlsx", TIENDAS)
    assert pub.repo().origen == "semilla" and "tienda_inexistente" in pub.advertencia
