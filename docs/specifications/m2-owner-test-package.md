# M2 — OWNER TEST PACKAGE

Fecha: 2026-09-25 · `M2.status` = `READY_FOR_OWNER_TEST` · `owner_approval` = `PENDING`

Formato de `docs/implementation-plan.md` §9 y §10, **partido en dos** según lo que
pediste el 2026-09-24: los casos de infraestructura los ejecuto y te los reporto
yo; tu parte es lo único que solo tú puedes juzgar, que es lo que ves al usar la
app.

---

## A. Summary

M2 es la **primera vertical slice real**: el cliente deja de fingir y habla con
el servidor.

Hasta ahora, la pantalla de "conéctate a tu servidor" decidía qué mostrarte
mirando si la dirección que escribías contenía las palabras `unreachable` u
`old`. Eso era el andamiaje de M0 y ya no existe.

Qué se implementó:

- **`GET /api/v1/server`**, el handshake público de ADR-0011 §5: el único punto
  que describe al servidor sin sesión. Dice qué producto es, qué versión de API
  habla, qué versión mínima de cliente acepta y si exige autenticación.
- **El modelo de error del contrato** en toda respuesta de error: un código
  estable que el cliente sabe interpretar, y un identificador de petición para
  cruzarla con el log.
- **Límite de 60 peticiones por minuto y por IP** en las dos rutas públicas.
- **Puerta de versión de cliente**: un cliente demasiado antiguo recibe un
  rechazo explícito con la versión mínima, pero **sigue pudiendo leer el
  handshake**, que es lo que le permite enterarse de por qué lo rechazan.
- **La capa de red de MeloraClient** (ADR-0016), confinada a un solo directorio
  y con una prueba que rompe la compilación si se escapa de ahí.
- **La pantalla de conexión conectada de verdad**, alimentando la misma máquina
  de estados que aprobaste en M0.

Qué **no** entra, y no es un fallo: login, contraseñas, tokens, sesiones,
usuarios, catálogo, búsqueda y descargas. Cada cosa llega en su milestone. Al
conectar verás que el servidor pide autenticarse, y ahí se acaba M2.

**La interfaz no ha cambiado.** Los mismos avisos, los mismos textos, los mismos
colores que aprobaste el 2026-09-23.

---

## B. Lo que he ejecutado yo (2026-09-25)

Contra el stack Docker levantado y la imagen reconstruida con el código final.

| # | Qué comprueba | Resultado |
|---|---|---|
| 1 | El handshake devuelve exactamente los campos del contrato, sin estadísticas ni nada del catálogo | `{"product_id":"melora","api_version":"v1","minimum_client_version":"0.1.0","authentication_required":true,"server_features":[]}` |
| 2 | Cabeceras: identificador de petición, caché privada, cuotas | `x-request-id`, `cache-control: private`, `ratelimit-limit: 60` presentes; la cabecera `server` ya no se envía |
| 3 | Ruta inexistente | `404` en el formato del contrato, con `code: api.route_not_found` |
| 4 | Pedir una versión de API que no existe | `404` con `code: api.version_unsupported`, diciendo cuál sí se sirve |
| 5 | Cliente demasiado antiguo | `426` en una ruta normal; el handshake sigue dando `200` |
| 6 | Límite de peticiones | Bloqueo exacto en la **petición 61** de la ventana, con `code: rate_limited` |
| 7 | Ataque del número de versión gigante (antes: `500` con traza al log, sin límite) | `404` |
| 8 | Barra final con `Host` falsificado (antes: redirección construida con esa cabecera) | `404` |
| 9 | Batería automática del servidor | **97 pruebas**, en los dos órdenes de ejecución, sin omisiones |
| 10 | Batería automática del cliente | **470 pruebas**, `flutter analyze` limpio |
| 11 | Cliente real contra servidor real | **3 pruebas en vivo** en verde (`MeloraClient/test_live/`) |
| 12 | La app de Windows compila | `melora_client.exe` construido sin error |

Los casos 7 y 8 son defectos que encontraron las revisiones de este milestone y
que ya están cerrados; los incluyo para que conste que se verificaron contra el
servidor real, no solo en pruebas.

---

## C. Lo que tienes que probar tú

Son tres cosas y ninguna necesita terminal salvo para arrancar.

### Preparación

1. Con el servidor levantado. Desde `MeloraServer/`:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d
   ```

2. Arranca la app de escritorio. Desde `MeloraClient/`:

   ```bash
   flutter run -d windows
   ```

### TEST M2-A — Conectarse a un servidor de verdad

**Pasos:** en la pantalla de conexión, escribe `http://localhost:8000` y pulsa
conectar.

**Lo que debe pasar:** aparece brevemente el aviso de "comprobando" y termina en
el aviso morado de **que hace falta autenticarse**. Eso es el final correcto de
M2: el servidor existe, habla el mismo idioma, y pide credenciales que todavía
no hay.

**Falla si:** se queda en "comprobando" y no sale de ahí, el botón se queda
muerto, o aparece un error.

### TEST M2-B — Una dirección donde no hay nada

**Pasos:** escribe `http://localhost:9999` (ahí no hay nada escuchando) y pulsa
conectar.

**Lo que debe pasar:** el aviso rojo de error de conexión, y **el botón vuelve a
estar disponible** para reintentar.

**Falla si:** la app se queda colgada, o no puedes volver a intentarlo sin
reiniciarla.

### TEST M2-C — Una dirección remota sin cifrar

**Pasos:** escribe `http://melora.ejemplo.com` (una dirección que no es de tu
red local) y pulsa conectar.

**Lo que debe pasar:** se rechaza **antes de enviar nada**, por la regla de que
fuera de la red local la conexión tiene que ir cifrada. No debe haber ninguna
opción de "continuar igualmente".

### TEST M2-D — Una dirección remota **con** https que no existe

Caso que añadió el owner al ejecutar la prueba, y que faltaba en esta lista:
lo anterior comprueba que una dirección remota **sin** cifrar se rechaza sin
llegar a enviarse; esto comprueba el camino contrario, que una remota **con**
cifrado sí se intenta y falla limpiamente cuando no hay nadie al otro lado.

**Pasos:** escribe `https://melora.ejemplo.com` y pulsa conectar.

**Lo que debe pasar:** la app **sí** intenta la conexión —ya no hay nada que
objetar al esquema— y termina en el error de que no encontró el servidor.

---

## C-bis. Resultado de la ejecución del owner (2026-09-25)

Los cuatro casos, ejecutados por el owner en la app de Windows:

| Caso | Qué vio | Veredicto |
|---|---|---|
| M2-A · `http://localhost:8000` | Pide autenticarse, y avisa de que la conexión no va cifrada | Correcto. Las dos cosas a la vez son lo esperado: el aviso de cifrado es D-48 informando de que es `http`, permitido por ser red local; y "pide autenticarse" es el final de M2 |
| M2-B · dirección local inexistente | Mensaje de que no existe | Correcto |
| M2-C · remota sin `https` | No llega a intentarlo: avisa de que las direcciones externas deben ir cifradas | Correcto. Se rechaza **antes** de enviar nada |
| M2-D · remota con `https` inexistente | Intenta la conexión y dice que no encontró el servidor | Correcto |

---

## D. Una pregunta de producto

En dos situaciones la app te dice hoy **"Couldn't connect to your server"**
cuando el servidor **sí** contestó:

1. Si el servidor te rechaza por exceso de peticiones.
2. Si en esa dirección hay *algo*, pero no es un servidor Melora — por ejemplo,
   te equivocas y escribes la dirección del router, o de otro servicio tuyo.

Las revisiones señalaron, con razón, que es engañoso: el mensaje dice que no se
pudo llegar a un servidor que contestó perfectamente. **No lo he cambiado**
porque tocar el texto de una pantalla que aprobaste es decisión tuya.

El dato para distinguir los casos ya se guarda, así que aplicarlo es una línea
de código. Las opciones:

- **Dejarlo como está.** Un mensaje para todos los fallos, más simple.
- **Un texto para "aquí hay algo que no es Melora"** y otro para "el servidor
  está saturado, prueba en un momento".
- Otra redacción que prefieras.

No hace falta que lo decidas para aprobar M2; si lo dejas para más adelante,
queda anotado como deuda.

---

## E. Critical Regression

**MeloraServer:** M1 sigue intacto. El arranque, las migraciones bajo bloqueo,
el reparto de los tres roles de PostgreSQL y el comportamiento sin base de datos
no se han tocado, y sus pruebas siguen en verde dentro de las 97.

**MeloraClient:** la única pantalla que cambia de comportamiento es la de
conexión. El resto de la app sigue con datos simulados, exactamente como la
aprobaste. Se retiró del panel `M0 demo states` **solo** la palanca que forzaba
una fase de conexión a mano —con un servidor real contestando, esa palanca solo
serviría para taparte lo que el servidor dice—; el resto del panel sigue ahí.

Se pagó además la deuda de M0 que quedaba: los 55 colores literales del shell de
escritorio y el troceo de ese fichero, de 2119 líneas a siete. **Sin cambio
visual**, comprobado comparando mecánicamente los valores de color antes y
después: 29 valores distintos, 122 usos, idénticos.

---

## F. Logs / Diagnostics

| Qué | Dónde |
|---|---|
| Peticiones y errores de la API | `docker compose logs api` |
| Estado de los contenedores | `docker compose ps` |
| Qué envía y recibe el cliente | la consola de `flutter run` |

Si algo falla, el cuerpo del error trae un `request_id`: mándamelo junto al log
de `api` y con eso se localiza la petición exacta.

---

## G. Known Issues

1. **El contador del límite de peticiones vive en la memoria del proceso.**
   Reiniciar la API lo reinicia, y no valdría para varias instancias.
2. **No se interpreta `X-Forwarded-For`.** Detrás de un proxy inverso, el límite
   contaría la IP del proxy. Es deliberado: confiar en esa cabecera sin
   configuración explícita permitiría a cualquiera falsear su IP y saltarse el
   límite. Se decide al documentar el despliegue tras proxy.
3. **`server_features` va vacía.** Correcto hoy, porque no existe todavía
   ninguna función opcional que anunciar.
4. **La ventana del límite es fija**, así que a caballo de dos ventanas caben el
   doble de peticiones en un instante. Aceptado y documentado.
5. **El nombre del servidor todavía no se muestra** en ninguna pantalla. Cuando
   se muestre habrá que acotar su longitud, porque lo elige el servidor remoto.

---

## H. Approval Request

M2 está listo para tu validación: tres casos, todos en la app.

No avanzaré a M3 —el login— hasta que respondas **APROBADO**.
