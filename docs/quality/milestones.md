# Registro de estado por milestone

Formato de `docs/implementation-plan.md` §14. Una entrada por milestone; se
actualiza al terminarlo y al recibir la respuesta del owner.

---

## M0 — UI/UX completa con mocks

```
status               COMPLETE
automated_tests      PASS   (411, MeloraClient)
code_review          PASS   (hallazgos y cierre en m0-visual-rework.md §7)
security_review      PASS   (m0-visual-rework.md §8)
manual_acceptance    PASS   (owner, 2026-09-23)
owner_approval       APPROVED  (2026-09-23)
known_issues         deuda aceptada: literales de color en desktop_shell.dart
                     y el tamaño de ese fichero (m0-visual-rework.md §7)
```

---

## M1 — Technical Foundation

```
status               COMPLETE
automated_tests      PASS   (31, MeloraServer, contra el PostgreSQL del stack;
                             sin omisiones en ningún orden de ejecución)
code_review          PASS   (13 hallazgos; 12 corregidos, 1 aplazado a deuda.
                             Dos de gravedad alta, los dos en AT-4: no veía
                             las rutas WebSocket montadas con include_router,
                             y una `starlette.routing.Route` añadida a mano
                             eludía la comprobación entera. Detalle abajo.)
security_review      PASS   (dos pasadas. La primera, sobre 077df11: 10
                             hallazgos, todos corregidos; dos de gravedad alta
                             —AT-4 no inspeccionaba ninguna ruta real, y
                             `src/melora/data/` estaba fuera del repositorio
                             por una regla de .gitignore—. La segunda, sobre
                             las correcciones de la revisión de código: 8
                             hallazgos, 7 corregidos y 1 aplazado a deuda; dos
                             de gravedad alta, otra vez en AT-4. Detalle abajo.)
manual_acceptance    PASS   (ejecución delegada: el owner pidió el 2026-09-24
                             que los siete casos los ejecutara yo y reservar su
                             participación para las pruebas cliente-servidor.
                             Recorridos enteros partiendo de `down -v`, con el
                             detalle en m1-owner-test-package.md §H. Sigue sin
                             probarse en el servidor del owner: otra máquina,
                             posiblemente otra arquitectura, otro `.env`.)
owner_approval       APPROVED  (2026-09-24, sobre la ejecución delegada de los
                             siete casos)
known_issues         1. El stack solo se ha probado en Windows con Docker
                        Desktop y contenedores Linux/amd64.
                     2. El worker no tiene HEALTHCHECK: M1 no expone un latido
                        consultable desde fuera del proceso.
                     3. AT-5 no existe todavía: no hay módulos de dominio que
                        ejercitar sin cliente HTTP.
                     4. No hay canal de declaración de capacidad para
                        WebSockets: `APIWebSocketRoute` no admite
                        `openapi_extra`. AT-4 los trata como violación
                        incondicional (fallar cerrado), así que el primer
                        WebSocket real —el canal de eventos de ADR-0009— la
                        romperá a propósito y obligará a diseñar ese canal.
                     5. `melora api` devuelve 1 para todo fallo de
                        preparación. ADR-0010 §3.3.5 pide un código por caso,
                        pero lo dice para S4/S5 y esa tabla no existe: se
                        define cuando llegue, no antes.
                     6. `src/melora/data/engine.py` no lo usa nadie todavía
                        (`create_app_engine`, `create_session_factory`,
                        `probe_connection`). Lo estrena el primer caso de uso
                        con sesión de base de datos; si ese milestone no lo
                        usa, se borra.
                     7. La contraseña de `melora_owner` sigue siendo legible
                        en `/proc/<pid>/environ` del proceso que sirve:
                        `unsetenv` reordena el array de entorno pero no borra
                        la cadena original. El descarte garantiza que ninguna
                        lectura desde Python la devuelva, no más. Cerrar esa
                        vía pide un mecanismo de fichero de secreto
                        (`MELORA_DB_OWNER_PASSWORD_FILE`), que no está en M1.
                     8. AT-4 comprueba que una ruta **declare** capacidad, no
                        que el valor sea una capacidad reconocida ni que algo
                        la aplique: no hay catálogo cerrado ni autorización
                        todavía. Ambas cosas llegan con la autenticación.
```

### Hallazgos de la revisión de código (2026-09-24)

Corregidos, con prueba de regresión salvo donde se indica:

| # | Gravedad | Qué estaba mal |
|---|---|---|
| 1 | Alta | AT-4 no veía ninguna ruta WebSocket montada con `include_router`: FastAPI deja esos contextos con `path` vacío y la ruta real en `starlette_route`, y la guarda los descartaba. |
| 2 | Alta | AT-4 usaba una lista blanca de tipos, así que una `starlette.routing.Route` añadida a `app.router.routes` no se examinaba. Ahora la regla está invertida: todo camino no vacío debe justificarse. |
| 3 | Media | AT-3 no cubría `Depends` ni `BackgroundTasks`. `status` se detecta por el patrón de las constantes `HTTP_xxx_*`, no como nombre suelto: `job.status` es dominio legítimo. |
| 4 | Media | **Defecto vivo:** el proceso `worker` cargaba Uvicorn, porque `cli.py` importaba el módulo de la API al arrancar. AT-2 no lo veía (solo miraba `worker/`). Import perezoso + AT-2 ampliada + AT-2b, que comprueba el cierre real de importaciones en un subproceso. |
| 5 | Media | **Seguridad:** el descarte de la contraseña de `melora_owner` se deshacía solo — `load_settings()` recarga `.env` con `setdefault` y la reinyectaba. Ahora el descarte es irreversible dentro del proceso. |
| 6 | Media | El nombre de esa variable estaba escrito a mano en el entrypoint y en su test: un cambio de prefijo habría convertido el descarte en un no-op silencioso. |
| 7 | Baja | `except MigrationLockTimeoutError: raise`, una captura que no hacía nada. |
| 8-13 | Baja | Documentación que no describía la realidad: la cabecera del `Dockerfile` decía "NO PROBADO", `app.py` daba AT-5 por entregada, `engine.py` citaba un módulo inexistente, los rangos abiertos de `pyproject.toml` no explicaban que el pin vinculante es el lock, y el apagado del worker en Windows no decía que se retrasa hasta un latido. |

Huecos de cobertura cerrados en el mismo cambio: validación del nombre de rol
en `grant_alembic_version_read` (se ejecuta como `melora_owner`) y timeout del
advisory lock con dos conexiones reales.

### Hallazgos de la re-auditoría de seguridad (2026-09-24)

Se auditaron las correcciones de arriba, no M1 entero. La regla nueva de AT-4
—"todo camino no vacío debe justificarse"— todavía tenía dos puntos ciegos:

| # | Gravedad | Qué estaba mal |
|---|---|---|
| 1 | Alta | Un `Mount` en `/` era invisible: Starlette normaliza su camino a cadena vacía y la guarda lo descartaba; y una app ASGI cruda o `StaticFiles` no expone rutas por las que descender. Un `app.mount("/", StaticFiles(...))` dejaba esa superficie entera fuera de D-05 sin que el arranque protestara. |
| 2 | Alta | La exención de `/docs` y compañía era por nombre de camino, así que una `Route("/docs", handler)` escrita a mano —o un `Mount("/docs")`, que exime un subárbol— pasaba sin declarar nada. Ahora la exención es por procedencia: el endpoint de las rutas que crea FastAPI vive en el propio framework. |
| 3 | Media | El prefijo del montaje se perdía al comparar con la lista pública: una sub-app montada en `/admin` con una ruta interna `/healthz` casaba con `("GET", "/healthz")`. |
| 4 | Media | El docstring del descarte de credenciales afirmaba que cerraba la lectura vía `/proc`. Comprobado en el contenedor vivo: no la cierra. Corregida la afirmación; la vía queda como deuda conocida (nº 7 arriba). |
| 5 | Media | El `repr` de `Settings` imprimía las contraseñas en claro, y el `Settings` original sobrevive como local de dos frames durante toda la vida del proceso. Ya había aparecido truncado en una salida de pytest con valores reales. Ahora `password` es `field(repr=False)`. |
| 6 | Baja | El registro de descarte contaminaba entre pruebas. |
| 7 | Baja | AT-4 valida que haya declaración, no que sea válida (deuda nº 8 arriba). |
| 8 | Baja | La comprobación al construir la app es puntual, no un invariante; documentado. |

Un defecto adicional encontrado al verificar la corrección del nº 6, y peor que
el original: el `.env` de mentira de una prueba unitaria se quedaba pegado a
`os.environ` para el resto de la sesión, y a partir de ahí tres pruebas de
integración **se omitían** culpando a PostgreSQL de estar caída. Un fallo
ruidoso se había convertido en verde silencioso. El aislamiento restaura ahora
el entorno completo, y `_can_connect` ya no traduce un error de configuración a
"base inalcanzable". Verificado en los cuatro órdenes de ejecución: 31 pruebas,
ninguna omitida.

---

## M2 — Handshake (primera vertical slice)

```
status               COMPLETE
automated_tests      PASS   (97 MeloraServer · 470 MeloraClient · 3 en vivo
                             cliente↔servidor, `MeloraClient/test_live/`;
                             sin omisiones en ningún orden de ejecución)
code_review          PASS   (9 hallazgos: 1 alto, 4 medios, 4 bajos. Todos
                             corregidos. El alto dejaba la pantalla de
                             conexión colgada sin recuperación.)
security_review      PASS   (8 hallazgos, 2 de ellos *must-fix* reproducidos
                             ejecutando código contra el servidor vivo. Todos
                             corregidos y verificados contra el contenedor
                             reconstruido.)
manual_acceptance    PASS   (owner, 2026-09-25. Ejecutó los tres casos de la
                             app y añadió un cuarto por su cuenta —remota con
                             https inexistente—; los cuatro correctos, con el
                             detalle en m2-owner-test-package.md §C-bis. Los
                             doce de infraestructura los ejecuté yo, §B.)
owner_approval       APPROVED  (2026-09-25)
known_issues         1. El contador del límite de peticiones vive en la
                        memoria del proceso: reiniciar la API lo reinicia y no
                        valdría para varias instancias.
                     2. No se interpreta `X-Forwarded-For`; tras un proxy
                        inverso el límite contaría la IP del proxy. Deliberado
                        hasta que M26 documente el despliegue tras proxy.
                     3. Ventana fija: a caballo de dos ventanas caben el doble
                        de peticiones en un instante.
                     4. `server_features` va vacía: todavía no hay ninguna
                        función opcional que anunciar.
                     5. El nombre del servidor remoto no se pinta en ninguna
                        pantalla. Cuando se pinte habrá que acotar su
                        longitud: lo elige el servidor.
                     6. Pendiente de decisión del owner (m2-owner-test-package
                        §D): un `429` y un "esto no es Melora" muestran
                        "Couldn't connect to your server" aunque el servidor
                        sí contestara. El `code` que los distingue ya se
                        guarda en el estado; aplicarlo es una línea.
                     7. Quedan 108 literales de color fuera de `app/theme/` en
                        35 ficheros del cliente, con un trinquete que impide
                        que crezcan.
```

### Qué está entregado y funcionando

`GET /api/v1/server` sirve el handshake de ADR-0011 §5, y la pantalla de
conexión de MeloraClient lo consulta de verdad: el andamiaje que decidía el
resultado mirando si la URL contenía `unreachable` u `old` está retirado, igual
que la palanca de fase del panel `M0 demo states`. La interfaz aprobada en M0 no
cambió. Verificado de punta a punta contra el contenedor.

### Correcciones de revisión — estado

La lista completa vivía en el scratchpad de la sesión del 2026-09-24; su
contenido está resumido aquí para poder retomarla sin ella.

**Hechas y verificadas (servidor):**

- **A1** — `try_parse_semver` levantaba `ValueError` con un número de más de
  4300 dígitos, y como la puerta de versión corre antes del enrutado, un
  anónimo generaba 500 ilimitados —sin límite de peticiones, porque las reglas
  son por ruta exacta— escribiendo ~2 KB de traza al log en cada uno.
  Comprobado en vivo: ese ataque ahora da `404`.
- **A2** — el diccionario del limitador no purgaba nunca: 200 000 IPs medidas en
  +47 MiB, y como el límite es *por* IP, esas peticiones no se limitaban jamás.
- **A3** — el docstring afirmaba que no se lee `X-Forwarded-For`; cierto en
  nuestro código, pero Uvicorn reescribe `scope["client"]` desde esa cabecera si
  `FORWARDED_ALLOW_IPS` está puesta. Ahora `proxy_headers=False` explícito: la
  decisión la sostiene el código, no un default.
- **A4** — las respuestas 500 salían sin `X-Request-Id` ni `Cache-Control`.

**Pendientes:** ninguna. Las cuatro restantes del servidor (A5..A8) y las
siete del cliente (B1..B7) se aplicaron el 2026-09-25 y están verificadas.

**Servidor, segunda tanda:**

- **A5** — el `X-Request-Id` lo elegía quien llamaba, que podía repetirlo miles
  de veces y romper la atribución del log. Ahora lo genera siempre el servidor
  y el del cliente se registra aparte como `client_request_id`. Comprobado en
  vivo: dos peticiones con el mismo identificador entrante reciben dos
  distintos.
- **A6** — `/api/v1/server/` devolvía un `307` con `Location` construido desde
  el `Host` entrante y sin cubrir por ninguna regla de límite; ahora es un
  `404`, comprobado con `Host: evil.example`. La configuración del handshake se
  resuelve una vez al arrancar, en vez de leer `.env` en cada petición anónima.
  La cabecera `server` ya no se envía.
- **A7** — la rama genérica de `HTTPException` reflejaba su mensaje en `title`
  y `detail`; ahora hay texto fijo por código de estado y el mensaje va solo al
  log.
- **A8** — §2.4 de `m2-handshake.md` alineada con el código (`422`, no `400`) y
  `retry_after_s` emitido en el 429.

**Cliente:**

- **B1 (alto)** — `HandshakeResponse.fromJson` lanzaba con un campo conocido de
  tipo inesperado y la excepción escapaba hasta dejar la pantalla colgada en
  `checking`, sin recuperación salvo reiniciar la app. Corregido en las tres
  capas (comprobación de tipo, `catch` de último recurso, y `connect` que no
  puede quedarse en `checking`). Verificado con seis campos mal tipados a la
  vez: ninguno lanza y los valores por defecto caen del lado seguro.
- **B6** — `dio` **sí** seguía redirecciones, confirmado con un doble de
  transporte y no deducido de la documentación: un `302` a `http://` habría
  hecho viajar la petición en claro con la interfaz mostrando conexión segura.
- **B2** — la prueba que confinaba `dio` buscaba la cadena `package:dio`, así
  que un `export` dentro del directorio exento o un cliente HTTP distinto en
  `features/` la eludían. Ahora vigila el invariante, con un caso negativo por
  cada evasión.
- **B3, B4, B5, B7** — SemVer del cliente alineado con el del servidor;
  `api.version_unsupported` mapeado a `incompatible`; `server_features`
  llevado al estado; y tope de tamaño en la respuesta del handshake.

### Pregunta pendiente para el owner

Un `429` y un "esto no es un servidor Melora" muestran hoy *"Couldn't connect to
your server"*, cuando el servidor **sí** contestó. Cambiar ese texto es tocar
una pantalla aprobada, así que va como pregunta en el OWNER TEST PACKAGE en vez
de decidirse por cuenta propia. El `code` distinguido ya se conserva en el
estado para que la interfaz pueda usarlo el día que se decida.

---

## M3 — Login (primera credencial persistente)

```
status               COMPLETE
automated_tests      PASS   (203 MeloraServer · 499 MeloraClient · 7 en vivo
                             cliente↔servidor; sin omisiones en ningún orden)
code_review          PASS   (9 hallazgos: 4 medios y 5 bajos, todos corregidos)
security_review      PASS   (4 hallazgos; el alto era un oráculo de existencia
                             de cuenta por temporización, medido y cerrado)
manual_acceptance    PASS   (docs/specifications/m3-owner-test-package.md;
                             los 18 casos de infraestructura los ejecuté yo,
                             §B. La parte del owner son cuatro, en la app.
                             Ejecutados por el owner el 2026-09-25: correctos.)
owner_approval       APPROVED  (2026-09-25)
known_issues         1. La sesión dura 15 min y nada la renueva; sin efecto en
                        M3 porque ningún endpoint exige el token. M4.
                     2. Desactivar una cuenta no invalida su sesión. M4 debe
                        comprobar `status`, no solo la caducidad.
                     3. Los logins se serializan de dos en dos (5 concurrentes
                        = 930 ms). Inherente a Argon2id en self-host: un
                        atacante puede retrasar, no tumbar.
                     4. El contador del límite vive en memoria del proceso y no
                        interpreta `X-Forwarded-For`, igual que en M2.
                     5. Una instancia arrancada en M3 nunca tendrá la entrada
                        de auditoría de la creación de su Owner: el diario es
                        de M5b y no se puede rellenar hacia atrás.
                     6. Un solo usuario: el aislamiento multiusuario no se
                        puede probar hasta que existan invitaciones.
```

### Hallazgos de la auditoría de seguridad (2026-09-25)

| # | Gravedad | Qué estaba mal |
|---|---|---|
| 1 | Alta | **Oráculo de existencia de cuenta por temporización.** Contra un proceso recién arrancado, una sola petición distinguía si un usuario existía: 107 ms para uno real frente a 182 ms para uno inexistente, porque la primera petición tenía que fabricar el hash señuelo antes de verificar contra él. 74,5 ms de diferencia, por encima del criterio de 50 ms del propio requisito. **Y la prueba que debía cazarlo lo enmascaraba dos veces**: hacía una llamada de calentamiento antes de medir, y al quitarla seguía sin verse, porque compartir el servicio entre las 30 muestras diluía el coste en la mediana. Ahora el señuelo se calcula al construir el servicio; comprobado en vivo: 123 ms frente a 131 ms. |
| 2 | Media | Un Owner **desactivado** permitía crear un segundo Owner activo. Lo peligroso no era el ataque sino el vecino de la instrucción de recuperación: desactivar en vez de borrar, reutilizando el nombre, revienta el arranque con una violación de unicidad y deja el servidor sin servir. Migración `0003`: como máximo un Owner, activo o no. |
| 3 | Baja | Serialización de logins: documentada como límite de capacidad, no corregida. |
| 4 | Informativo | Sesión de cuenta desactivada no se revoca; dirigido a M4. |

**Política de contraseñas.** La auditoría recomendó, con argumento, rechazar las
que contengan el nombre del producto o de la instancia: `melora2077` es el primer
diccionario que prueba quien sabe que ahí corre Melora —y lo sabe, porque el
handshake lo anuncia—, y la lista de 6285 comunes no lo cubre precisamente por
ser específico del producto. Descartó expresamente las reglas de composición
(mayúsculas, dígitos, símbolos) como teatro que produce `Melora2026!`. Se
implementó solo lo primero.

### Hallazgos de la revisión de código (2026-09-25)

Los cuatro medios, todos en el cliente y todos corregidos:

1. Sin servidor conectado, el login caía a `https://music.melora.io` —un dominio
   de ejemplo de M0 que el proyecto no controla— **con usuario y contraseña**.
   Andamiaje de M0 sobrevivido justo en el camino de las credenciales. Ahora
   falla cerrado.
2. `copyWith(errorMessage: null)` no limpiaba nada: fallar el login y después
   ser rechazado por versión antigua mostraba el error de credenciales en la
   pantalla de incompatibilidad.
3. La pantalla decidía si vaciar el campo de contraseña **comparando el texto
   del mensaje de error**, que habría dejado de funcionar en silencio al
   traducir la app.
4. `FieldBox` se suscribía a un `FocusNode` ajeno y nunca se daba de baja. La
   revisión no lo reprodujo; se reprodujo antes de corregirlo.

Y uno bajo con consecuencia para M4: ningún login guardaba el nombre de
dispositivo ni la plataforma, así que **toda** fila de `session` nacía como
"dispositivo desconocido" y la lista de dispositivos de M4 se habría construido
sobre datos ya inservibles.
