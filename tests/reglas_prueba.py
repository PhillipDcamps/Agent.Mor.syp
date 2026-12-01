"""Reglas de PRUEBA para el motor de comisiones (HU-2.2).

Seda & Pecado aún no tiene comisiones definidas (la semilla no trae ninguna), pero el motor conserva sus cinco tipos de
regla para cuando se definan las de los distribuidores. Estas tablas solo existen para probarlo: no son reglas reales.
"""
import copy

from mor import reglas as R

TIENDAS_PRUEBA = {"seda_pecado", "tienda_fija", "tienda_exito"}


def tablas_prueba() -> dict:
    t = copy.deepcopy(R.tablas_semilla())
    t["tiendas_domicilio"] += [{"tienda_id": "tienda_fija", "zona": z, "aporte_cop": 4_500, "umbral_ticket_cop": 35_000,
                                "rampa_pct": 30} for z in "AB"]
    t["comisiones"] = [
        {"regla_id": "PRB-FIJO", "tienda_id": "tienda_fija", "tipo": "porcentaje_fijo", "porcentaje": 9,
         "minimo_cop": 3_000, "maximo_cop": 30_000, "nota": "PRUEBA: 9 % con mínimo y tope."},
        {"regla_id": "PRB-ESCALERA", "tienda_id": "seda_pecado", "tipo": "escalera_comportamiento", "porcentaje": 10,
         "piso_pct": 7, "minimo_cop": 3_000, "maximo_cop": 30_000, "nota": "PRUEBA: arranca en 10 % y baja por condición."},
        {"regla_id": "PRB-EXITO", "tienda_id": "tienda_exito", "tipo": "exito_con_limites", "porcentaje": 15,
         "minimo_cop": 300_000, "maximo_cop": 1_500_000, "nota": "PRUEBA: 15 % solo si se cierra."},
    ]
    # El motor conserva el recargo por recaudo en efectivo (con umbral); Seda & Pecado no lo usa. Se prueba aquí.
    t["recargos"].append({"recargo_id": "REC-EFECTIVO", "nombre": "Recaudo en efectivo de más de $150.000",
                          "condicion": "recaudo_efectivo", "valor_cop": 2_000, "lo_paga": "cliente",
                          "pago_domiciliario_cop": 1_000, "umbral_cop": 150_000})
    t["descuentos"] = [
        {"regla_id": "PRB-ESCALERA", "condicion": "exclusividad", "descuento_pp": 1.5, "cumple": 0},
        {"regla_id": "PRB-ESCALERA", "condicion": "preparacion_menor_10_min", "descuento_pp": 1, "cumple": 0},
        {"regla_id": "PRB-ESCALERA", "condicion": "catalogo_sincronizado", "descuento_pp": 0.5, "cumple": 0},
        {"regla_id": "PRB-ESCALERA", "condicion": "punto_unico_despacho_zona_a_o_b", "descuento_pp": 0.5, "cumple": 0},
        {"regla_id": "PRB-ESCALERA", "condicion": "aporte_logistico_elevado_6500", "descuento_pp": 0.5, "cumple": 0},
    ]
    return R.numerar(t)


def repo_prueba() -> R.ReglasRepo:
    return R.ReglasRepo.desde_tablas(tablas_prueba(), TIENDAS_PRUEBA)
