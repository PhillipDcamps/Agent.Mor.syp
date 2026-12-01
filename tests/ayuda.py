"""Ayudas para las pruebas.

Desde v0.2 el recibo sale del resumen que el cliente confirmó: resumen_pedido (un turno) -> el cliente confirma en el
turno siguiente -> generar_cotizacion(). `cotizar` hace ese recorrido completo con la firma de antes.
"""


def cotizar(h, sesion, productos, sector_cliente=None, condiciones=None, fecha_hora_entrega=None, confirmar=True, **datos):
    h["resumen_pedido"](productos, sector_cliente=sector_cliente, condiciones=condiciones,
                        fecha_hora_entrega=fecha_hora_entrega, **datos)
    sesion.turno += 1                      # el cliente ve el resumen y responde en el turno siguiente
    if confirmar:
        sesion.confirmacion_vigente = True
    return h["generar_cotizacion"]()
