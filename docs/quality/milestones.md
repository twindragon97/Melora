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
