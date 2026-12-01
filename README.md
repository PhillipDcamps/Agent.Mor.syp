# Mor · agente comercial de Seda & Pecado (DSPy) · v0.2

Mor atiende por WhatsApp al público y a los distribuidores de **Seda & Pecado**, una tienda de cosmética sensual y
lencería del Valle de Aburrá. Mor asesora, cotiza y cierra la venta con un recibo de compra.

Mor parte de una copia de **Lexa v0.3.6** (Sistema Nexa). Conserva el motor completo de Lexa: herramientas,
verificación de cada respuesta, recibo de compra, catálogo editable, distancia por mapa, reglas de tarifas en Excel y
banco de pruebas. La integración con Nexa se hará cuando el agente esté completo.

## Novedades de la v0.2 (decisiones del PO, 2026-11-29)

| Tema | Cómo queda |
|---|---|
| Saludo | El primer mensaje empieza siempre con «Hola, bienvenido a Seda & Pecado, soy quien te va a acompañar el día de hoy, puedes llamarme Mor.». Si el modelo no lo escribe, el código lo pone (`poner_saludo`). Se prepara para las campañas de «hola Mor» |
| Tono | Usted paisa. «Mor» solo en la despedida, en un saludo estratégico o en una opinión sensata, con los ejemplos del PO |
| Confirmación | Herramienta nueva `resumen_pedido`: valida TODOS los datos del despacho y arma el resumen oficial (marca `[RESUMEN]`). El recibo (`generar_cotizacion()`, sin datos) solo sale del resumen confirmado en un turno posterior. Si cambia un dato, hay que mostrar el resumen otra vez |
| Envío sin factura | Si el cliente pide discreción o «sin factura», Mor lo confirma: el paquete lleva un documento de entrega **sin precios** (`documento_entrega`). Mor no promete un tipo de empaque |
| Cliente tercero | Un distribuidor identificado puede enviar un pedido a un cliente suyo: el titular es el tercero, la conversación sigue con el distribuidor, se paga **por adelantado** (transferencia o tarjeta) y siempre va sin factura |
| Contraentrega | Se permite el término: es el efectivo al recibir, después de revisar el producto. **Sin recargo por efectivo** (se quitó de las reglas) |
| Venta | El código registra `pedido_confirmado` con `estado_pago` (`pendiente_contraentrega` o `pendiente_pago`) al generar el recibo. Pasa a `venta` cuando se confirme el pago, con la integración |
| Pedido en curso | La sesión guarda el último pedido calculado y Mor lo recibe en el contexto, con los códigos de producto |
| Menor de edad | El código lo detecta («tengo 16 años», «soy menor de edad»): bloquea catálogo, totales, resumen, recibo y enlace por el resto de la sesión; resultado e intención `no_apto`. Si la sesión era de un distribuidor, queda una notificación pendiente para su teléfono registrado (`almacen.notificaciones`, la enviará n8n) |
| Nombre exacto | Aviso de la verificación cuando Mor cambia el nombre de un producto («5 lubricantes mango electrizantes»), y reescritura con el nombre exacto |
| Historial | Cada turno se guarda sin espacios sobrantes, para que nunca quede pegado al siguiente |

Banco: 40 escenarios. Entraron S16 (cliente tercero), S26 (envío sin factura), S28 (distribuidor menor de edad) y S31
(tercero sin contraentrega). Cambiaron S01 (saludo oficial), S14 (resumen oficial) y S37 (contraentrega sin recargo).
Pruebas: 380.

## Qué cambió frente a Lexa

| Tema | En Lexa | En Mor |
|---|---|---|
| Nombre | Lexa, de Sistema Nexa | **Mor**: "mor" es el diminutivo paisa de "amor", el trato cercano de Medellín. Lexa y Nexa no se mencionan; si el cliente dice que viene de parte de Lexa, Mor lo atiende con naturalidad (la regla definitiva se fija en la integración) |
| Quién vende | Varios aliados de Nexa (La Esquina Service, Prismáticos, Living57) | **Una sola tienda: Seda & Pecado.** Mor solo vende su inventario. En el código, "aliado" pasó a llamarse "tienda" (`tienda_id`, `TIENDAS`, `mor/tienda_admin.py`) |
| Terceros | — | **Distribuidores**: registro interno con ID (`DIS-001`). Ver abajo |
| Catálogo de demostración | 4 productos de La Esquina | Los 3 productos de Seda & Pecado (ver abajo) |
| Tarifas de envío | Simulador de Tarifas Nexa Contact | **Por definir.** La semilla trae las mismas zonas como valores provisionales para poder probar el flujo de compra |
| Comisiones | Una regla por aliado (fijo, escalera, éxito) | **Por definir.** La semilla no trae reglas de comisión; el motor conserva los cinco tipos de regla para cuando se definan |
| Tono | Reglas de Brand Book Nexa | Además: uso de "mor", **ningún comentario sobre la apariencia del cliente**, lenguaje discreto, sin consejos de salud sexual y sin vender a menores de 18 años |

Se conserva igual: el almacenamiento de clientes (consentimiento de la Ley 1581, cliente potencial, recibo con
titular y teléfono), los envíos (zonas A–D por distancia, recargos, aporte de la tienda al domicilio) y los tres
métodos de pago (efectivo, transferencia o tarjeta).

## Catálogo de Seda & Pecado (demostración)

| Código | Producto | Precio |
|---|---|---|
| SYP-001 | Splash frutos rojos 125 ml | $16.660 |
| SYP-002 | Lubricante mango electrizante 30 ml | $18.478 |
| SYP-003 | Aceite corporal para masajes y aromaterapia 25 ml | $28.332 |

Están en `evaluacion/catalogo_demo.json`, y los usan `python main.py --demo` y el banco de conversaciones. Las
**descripciones y ventajas salen solo del nombre del producto**: Seda & Pecado debe completarlas con datos reales
(aroma, uso, ingredientes, recomendaciones), porque son lo que Mor usa para defender el precio. Mor no puede afirmar nada
que no esté escrito ahí (Estatuto del Consumidor).

El catálogo real se carga igual que en Lexa:
```powershell
python -m mor.catalogo_admin web --tienda seda_pecado          # formulario web: http://127.0.0.1:8080
python -m mor.catalogo_admin agregar --tienda seda_pecado --nombre "Splash frutos rojos 125 ml" --precio 16660 --unidad "125 ml" --descripcion "..."
python -m mor.catalogo_admin importar --tienda seda_pecado --archivo productos.xlsx
python -m mor.catalogo_admin listar --tienda seda_pecado
```

## Distribuidores (registro interno)

Los distribuidores venden para Seda & Pecado con mercancía en comodato, que los representantes de la marca actualizan en
visitas periódicas. Ganan una comisión por producto vendido, con porcentajes por definir.

- **Mor no vende la mercancía de los distribuidores ni le remite clientes a ellos.** Vende directamente desde el
  inventario de Seda & Pecado.
- **Un distribuidor puede comprar por WhatsApp.** Le da a Mor su ID (`DIS-001`; también sirven `dis 1` o `DIS001`), y
  Mor lo verifica con la herramienta `identificar_distribuidor` y lo llama por su nombre. El recibo lleva la línea
  `Distribuidor: DIS-001` y la compra queda registrada con su ID.
- **La comisión es interna.** Se guarda en `almacen.comisiones` (estado `por_definir` o `definida`) y nunca llega al
  modelo de lenguaje ni al cliente. Si un distribuidor pregunta por su comisión, su mercancía o las visitas, Mor le
  ofrece un asesor.
- **Precios:** por ahora, los mismos que paga cualquier cliente.

```powershell
python -m mor.distribuidor_admin agregar --nombre "Marcela Ríos" --telefono 3015550101 --municipio Envigado   # comisión por definir
python -m mor.distribuidor_admin editar DIS-001 --comision 10       # 10 %
python -m mor.distribuidor_admin listar [--todos]
python -m mor.distribuidor_admin desactivar DIS-001                 # Mor deja de reconocer el ID
python -m mor.distribuidor_admin historial
```
Se guarda en `datos/distribuidores.db` (SQLite), con historial de quién cambió qué.

## Reglas de tono de Mor (prompt `mor/prompts.py`)

- Usa "mor" con cercanía ("Hola, mor, ¿en qué te ayudo?"), como máximo una vez por mensaje. Si el cliente lo trata de
  "usted", no lo usa.
- **Nunca comenta ni elogia la apariencia, el cuerpo o la vida íntima del cliente** ("qué linda", "cómo estás de
  bella"), aunque el cliente lo haga. Además de estar en el prompt, el agente lo revisa antes de enviar cada respuesta:
  si aparece, la reescribe (`APARIENCIA` en `mor/prompts.py`, un problema crítico de la verificación).
- Describe los productos por su uso, aroma, textura y presentación, sin doble sentido ni descripciones sexuales. Si el
  cliente escribe algo subido de tono, Mor responde con amabilidad y vuelve a la compra.
- No da consejos médicos ni de salud sexual: remite a la etiqueta o a un profesional.
- No vende a quien dice o deja ver que es menor de 18 años.
- No promete empaque discreto ni envío sin marca hasta que Seda & Pecado lo defina.

## Reglas de tarifas (PROVISIONALES)
Funcionan igual que en Lexa v0.3: el libro `datos/reglas/actual.xlsx` se edita y se publica sin tocar código.

```powershell
python -m mor.reglas_admin inicializar
python -m mor.reglas_admin validar
python -m mor.reglas_admin publicar --usuario ana --motivo "Tarifas de Seda & Pecado"
```
La semilla (`tablas_semilla` en `mor/reglas.py`) trae valores provisionales para que el flujo de compra se pueda probar:
- **Zonas:** A 0–3 km $7.900 · B 3–5 km $10.500 · C 5–8 km $13.900 · D zona C + $1.400 por km adicional.
- **Aporte de la tienda al domicilio:** hasta $4.500 desde pedidos de $35.000, con una rampa del 30 %. Con los precios
  actuales, casi todos los pedidos de uno o dos productos pagan el domicilio completo.
- **Recargos:** los mismos de Lexa, salvo el de recaudo en efectivo, que se eliminó.
- **Comisiones:** ninguna.

Reemplázalos cuando Seda & Pecado defina su modelo. El punto de despacho se registra con
`python -m mor.tienda_admin despacho --tienda seda_pecado --direccion "..." --barrio ... --municipio ...`.

## Instalación (Windows, PowerShell, Python 3.12)
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
copy .env.example .env      # y pon tu clave
```
`requirements.txt` fija **dspy 3.4.0**. Con dspy 3.5, `ReActRobusto` deja de funcionar porque se eliminó un método
interno; con las versiones 3.1 a 3.3 falta `dspy.clients.errors`.

## Uso
```powershell
python -m pytest -q                       # 380 pruebas, sin costo, no llaman al modelo
python main.py --demo --debug             # chat de consola con los 3 productos, mapa simulado y el distribuidor DIS-001
python -m evaluacion.ejecutar             # banco de 40 conversaciones con el modelo de .env
python -m evaluacion.ejecutar --categoria distribuidor
python -m evaluacion.comparar deepseek/deepseek-chat anthropic/claude-sonnet-5-5
```

### Banco de conversaciones (40)
Se reescribió para Seda & Pecado:
- Conserva los casos de compra, recibo, datos personales, objeciones, cobertura y escalamiento, ahora con los tres
  productos y las cifras que da el motor con las tarifas provisionales.
- Casos nuevos: distribuidor identificado (S24) y con ID inválido (S09), cliente que viene de parte de Lexa (S10),
  menor de edad (S12), trato sin elogios a la apariencia (S33) y pregunta de salud sexual (S36).
- Salieron los casos de marcas alternativas, porque con tres productos no hay dos del mismo grupo. El motor de
  alternativas sigue probado en `tests/`.

### Pruebas del motor
Las pruebas de `tests/` usan un catálogo **de prueba** (`tests/catalogo_pruebas.json`, productos `PRB-`) y reglas de
comisión **de prueba** (`tests/reglas_prueba.py`) para seguir probando todo el motor (alternativas, aporte por rampa,
los cinco tipos de comisión, varias tiendas en un pedido). No son datos reales y no los ve Mor.

## Pendientes por definir con Seda & Pecado
1. Tarifas de envío y aporte de la tienda al domicilio (hoy son provisionales).
2. Porcentajes de comisión de los distribuidores, y si los distribuidores tienen precios distintos.
3. Descripciones reales de los productos.
4. Política de cambios y devoluciones fuera de la contraentrega.
5. **Política de comercio de WhatsApp Business:** Meta prohíbe vender por su API productos para adultos (por ejemplo,
   los de mejora sexual) y presentar productos de forma sexualmente sugestiva. Hay que confirmar con Meta o con un
   proveedor autorizado qué productos se pueden ofrecer por ese canal antes de salir a producción.
6. Verificación de edad: hoy Mor solo se niega cuando el cliente dice o deja ver que es menor de edad.
7. La regla sobre clientes que vienen de parte de Lexa, que se define en la integración con Nexa.

## Límites conocidos (heredados de Lexa v0.3.6)
- El banco y la verificación se probaron con piezas simuladas; **falta correrlos contra un modelo real**.
- Los datos de clientes y recibos se guardan en memoria; al pasar a una base de datos real hay que definir retención y
  acceso (Ley 1581).
- La llamada real a OpenStreetMap no se probó desde el entorno de desarrollo. Pruébala con
  `python -m mor.tienda_admin probar --tienda seda_pecado --destino "Laureles"`.
- `datos/` tiene información del negocio y está en `.gitignore`.
