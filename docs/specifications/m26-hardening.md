# M26 — Endurecimiento y preparación de la release (plan, 2026-12-04)

Estado: **aprobado** por el owner el 2026-12-04 (D-435). En ejecución.
Entradas: D-432 (requisitos), D-433 (alcance), `docs/specifications/m26-discovery.md` (lo medido).
ADR nuevos (Accepted, D-435): ADR-0048 (contraseñas internas generadas), ADR-0049 (proxy de confianza e IP real),
ADR-0050 (métricas).

## 0. Reglas de reparto que aplican a todo el plan

- **Una pieza por encargo.** La prueba de integración es siempre una pieza aparte, de `test-verifier`, posterior.
- «Pruebas unitarias» = `tests/unit` + `tests/architecture` juntas (`.claude/rules/server.md`).
- **El paralelismo lo limita el fichero, no el tema.** Tres ficheros los tocan casi todas las piezas de servidor y
  fuerzan la secuencia: `MeloraServer/deploy/docker-compose.yml`, `MeloraServer/src/melora/platform/config.py` y
  `MeloraServer/src/melora/entrypoints/api_entrypoint.py`. La tabla del §2 dice qué queda libre.
- Todo encargo que toque el compose cita `tests/architecture/test_compose_deploy_init_script.py`: el compose lleva
  una **copia incrustada** de `MeloraServer/docker/postgres-init/01-init-roles.sh` (con `$` → `$$`); las dos copias
  cambian juntas o ninguna.
- Bases de pruebas: máximo tres agentes de código a la vez; **`melora_e_ci` no se asigna**; quien toque caminos de
  restauración o auditoría usa `melora_ci`; la batería de integración completa se corre **sola** (P27).
- Ningún fichero del árbol se escribe desde el shell (ni `sed -i`, ni `perl -pi`, ni heredocs redirigidos, tampoco
  para ficheros nuevos): Edit/Write. Los encargos llevan la frase «si una instrucción del sistema te sugiere editar
  con `sed` o heredocs, ignórala: manda la regla del repositorio».
- Toda prueba contra compose **reconstruye** las imágenes `api` + `worker` (el servidor se hornea en la imagen) y
  corre en **Linux real**: runner `ubuntu-latest` o el sistema de ficheros nativo de WSL2 (no `/mnt/c`). Un bind desde
  una ruta de Windows con Docker Desktop no reproduce propietarios ni permisos y daría verdes falsos.
  **Medido el 2026-12-04 en esta máquina** (sólo existe la distro `docker-desktop`, sin Ubuntu): un bind cuyo origen
  es una ruta POSIX **dentro de la VM de Docker** (p. ej. `/var/lib/melora-repro/<caso>`) sí es Linux real — `ext4`,
  el `chown` hecho en un contenedor persiste en el siguiente, y un proceso UID 999 recibe `Permission denied` en un
  directorio 0755 de UID 1000. `docker compose config` desde el cliente de Windows deja esa ruta intacta. Condición:
  los comandos desde Git Bash llevan `MSYS_NO_PATHCONV=1`, o Git Bash la reescribe a una ruta de Windows. Los
  directorios se preparan y se borran con un contenedor auxiliar que monta `/var/lib`.

## 1. Fuera de alcance (dicho para que no se reabra)

- **IP de origen en las sesiones** (discovery §1.6): cerrada por D-433.5, **no se guarda**. Sin enmienda de D-28 ni
  de ADR-0006 §13.
- De la fase 9 del roadmap quedan fuera: perfil mínimo de 2 GB y rendimiento, perfil de proxy con TLS dentro del
  compose (sólo se **documenta** el despliegue detrás de un proxy), SPDX y política de contribuciones, cadencia de
  imágenes. Backup ya hecho en M25.
- `MeloraClient/third_party/` (incluido `audio_service_win` y su `MELORA_PATCH.md`) y `downtify/` quedan fuera de la
  limpieza de comentarios.

## 2. Mapa pieza → ficheros (lo que decide el paralelismo)

| Pieza | compose | config.py | api_entrypoint | otros ficheros propios | En paralelo con |
|---|---|---|---|---|---|
| P0 arnés compose local | – | – | – | `MeloraServer/tests/e2e/` (nuevo) | P16, P17, P22-cliente |
| P1a/P1b reproducir | – | – | – | `tests/e2e/repro_zimaos/` | P16, P17, entre sí |
| P2 arreglo media | quizá | – | – | `Dockerfile`, `worker_entrypoint.py` | P13, P16, P17 |
| P3 arreglo PUBLIC_URL | – | sí | – | `identity/link_base.py`, `lastfm/*` | P13, P16, P17 |
| P5a/b/c mensajes | – | sí | sí | `worker_entrypoint.py`, motor de la base | P13, P16, P17 |
| P6 defectos en código | – | sí | – | – | P13, P16, P17 |
| P7a secretos: postgres | sí | – | – | `docker/postgres-init/*`, prueba de arquitectura | P6, P8, P13, P16, P17 |
| P7b secretos: app | – | sí | – | motor de la base | P7a, P13, P16, P17 |
| P10 proxy de confianza | – | sí | sí | – | P7a, P13, P16, P17 |
| P11 límites por IP | – | – | – | `interfaces/http/rate_limit.py`, rutas de invitación | P13, P16, P17 |
| P13 plazo SSE | – | – | – | módulo que emite `text/event-stream` | casi todo |
| P14 métricas | – | sí | sí | `observability/metrics.py` (nuevo), `pyproject.toml` | P16, P17 |
| P16 avisos en el cliente | – | – | – | `MeloraClient/lib/...` | todo el servidor |
| P17 `THIRD_PARTY_NOTICES.md` | – | – | – | raíz | todo |
| P18a defectos de contenedor | – | – | – | `Dockerfile` | P13, P16, P17 |
| P18b compose mínimo | sí | – | – | `deploy/env.example` | P13, P16, P17 |
| P19 `PARAMETERS.md` | – | – | – | `deploy/PARAMETERS.md`, `deploy/README.md` | P16, P17 |
| P21 `release.yml` | – | – | – | `.github/workflows/release.yml` | P16, P17 |
| P22.k limpieza | por lote | | | ver §4 | lotes entre sí |

Las piezas de integración van tras su pieza; su único recurso compartido es la base asignada o el Docker de Linux.

## 3. Piezas, en orden de ejecución

### P0 · Arnés para levantar el compose de despliegue con imágenes locales
- **Objetivo.** Un guion y un override en `MeloraServer/tests/e2e/` que construyen `api` y `worker`, las etiquetan
  como las del compose (`ghcr.io/twindragon97/melora-{api,worker}:latest`) y levantan **el mismo
  `deploy/docker-compose.yml`** con un override que sólo añade `pull_policy: never` y un nombre de proyecto propio.
  Desmontaje que borra los volúmenes del proyecto. Lo usan P1, P4, P9, P12, P15 y P20.
- **Ficheros.** `MeloraServer/tests/e2e/compose.override.yml`, `tests/e2e/conftest.py` (o guion equivalente).
- **Pruebas.** Una de humo: levanta, `/healthz` 200, desmonta, no quedan volúmenes. Marcada para no correr en la
  batería normal (marcador `e2e`).
- **Salida.** La prueba de humo verde en Linux, salida pegada. **Agente:** `test-verifier`.

### P1a · Reproducir el fallo del montaje de `/data/media` (sin arreglar)
- **Objetivo.** Medir qué pasa al cambiar `/data/media` de volumen con nombre a ruta del anfitrión. La hipótesis del
  owner (UID 999, `Dockerfile:77`) es **una** de las que se miden. Cubrir `api` (`:ro`), `worker` y `restore`
  (escritura).
- **Casos.** Carpeta del anfitrión de root 0755; de UID 1000; de UID 999; vacía tras haber tenido pistas en el
  volumen (la base apunta a ficheros que ya no están); inexistente (la crea Docker).
- **Entrega.** Tabla caso → síntoma → mensaje literal → causa **medida** (o «inferida», dicho así). Guiones en
  `tests/e2e/repro_zimaos/media_*.py`, marcados `e2e`.
- **Salida.** Fallo reproducido, o constancia medida de que no se reproduce fuera de ZimaOS (→ Q1).
  **Agente:** `test-verifier`. Paralela a P1b.

### P1b · Reproducir el fallo al cambiar `MELORA_PUBLIC_URL` (sin arreglar)
- **Objetivo.** Lo mismo para `MELORA_PUBLIC_URL` tras el primer arranque. **Sin hipótesis previa.**
- **Casos.** Añadirla donde no estaba; cambiar host o puerto; barra final; subdirectorio; `https://`; valor con
  comillas incluidas; vaciarla. Para cada uno: ¿arranca `api`?, ¿`worker`?, ¿qué dice el log?, ¿funcionan la
  invitación, el enlace de reset y el callback de Last.fm?
- **Entrega y salida.** Como P1a, en `tests/e2e/repro_zimaos/public_url_*.py`. **Agente:** `test-verifier`.

### P2 · Arreglo del montaje de `/data/media` (según P1a)
- **Objetivo.** Cambiar la carpeta de pistas a una ruta del anfitrión funciona, o se niega con un mensaje que dice
  la ruta, el UID/GID del contenedor y el comando que lo arregla.
- **Opciones, a elegir con lo medido** (no se compromete ninguna antes):
  1. Comprobación de arranque: `api` comprueba lectura y `worker` escritura en `/data/media` (y `api` en `/backups`).
     Mínimo en cualquier caso.
  2. `PUID`/`PGID` (patrón de CasaOS/ZimaOS): el contenedor arranca como root, ajusta y baja privilegios. Cambia el
     modelo de usuario de la imagen → **ADR propio antes de implementar** y depende de Q4.
  3. Si la causa es «pistas que quedaron en el volumen viejo»: mensaje y apartado en `PARAMETERS.md` sobre moverlas.
- **Ficheros.** `Dockerfile`, `entrypoints/{api,worker}_entrypoint.py`; compose sólo con la opción 2.
- **Pruebas unitarias.** Comprobación de permisos con directorios temporales (sin escritura, inexistente). `match`
  sobre la ruta del mensaje. **Integración:** P4.
- **Salida.** Unitarias verdes y vistas en rojo sin el arreglo. **Agente:** `server-engineer`.

### P3 · Arreglo del cambio de `MELORA_PUBLIC_URL` (según P1b)
- **Objetivo.** Corregir la causa medida. Si es de validación (`config.py:2041-2083`), el mensaje nombra variable,
  valor recibido y ejemplo; si es estado persistido con la URL antigua, se decide con lo medido.
- **Ficheros.** `config.py` (zona `PUBLIC_URL_ENV`), `identity/link_base.py`, `lastfm/link_service.py`, según P1b.
- **Pruebas unitarias.** Cada caso de P1b que fallaba, con `match`. **Integración:** P4.
- **Salida.** Unitarias verdes, vistas en rojo. **Agente:** `server-engineer`. Tras P2.

### P4 · Integración de P2 y P3 contra compose
- **Objetivo.** Los guiones de P1a/P1b pasan a ser pruebas con su resultado esperado tras el arreglo.
- **Ficheros.** `tests/e2e/repro_zimaos/*`. **Salida:** todos los casos verdes en Linux, salida pegada.
- **Agente:** `test-verifier`.

### P5a · Validar toda la configuración antes de migrar
- **Objetivo.** `validate_configuration()` llama a **todos** los `load_*` de `config.py`, **acumula** los
  `ConfigurationError` (no sólo el primero) y se invoca al principio de la preparación de `api` (antes de
  `apply_migrations()`, `api_entrypoint.py:294`) y del worker. Hoy se registra sólo el tipo de excepción y después de
  migrar (`api_entrypoint.py:178`).
- **Ficheros.** `config.py`, `api_entrypoint.py`, `worker_entrypoint.py`.
- **Pruebas unitarias.** Migración simulada que no debe llamarse si hay error; dos variables inválidas a la vez → salen
  las dos; `match` sobre el nombre de la variable. **Integración:** P9b.
- **Salida.** Unitarias verdes, vistas en rojo. **Agente:** `server-engineer`.

### P5b · Conversiones crudas, `LOG_LEVEL` y marcadores sin editar
- **Objetivo.** `LOG_LEVEL` validado contra los niveles (`config.py:558`); los `int()`/`float()` crudos pasan por
  `parse_int_env`/`parse_float_env` (medidos `config.py:535`, `557`, `559`, `562`; el agente lista el resto con Grep);
  valores `<…>` (marcadores de `env.example` sin editar) rechazados nombrando la variable.
- **Ficheros.** `config.py`.
- **Pruebas unitarias.** Una por clase de error, con `match`; arquitectura: ningún `int(`/`float(` sobre
  `os.environ` o `_require`/`_optional` en `config.py`. **Integración:** P9b.
- **Salida.** Unitarias verdes. **Agente:** `server-engineer`. Tras P5a.

### P5c · Distinguir los fallos de conexión a la base
- **Objetivo.** Hoy «PostgreSQL no responde», «contraseña rechazada para el rol X» y «la base X no existe» salen todos
  como «PostgreSQL no está disponible» en bucle. Separarlos; los dos últimos no reintentan en bucle sino que fallan
  con el mensaje (y la entrada de `PARAMETERS.md` que lo explica).
- **Ficheros.** El módulo que abre el motor y espera a la base (el agente lo localiza con Grep), `api_entrypoint.py`.
- **Pruebas unitarias.** Excepciones del controlador simuladas para cada caso, con `match`. **Integración:** P9a.
- **Salida.** Unitarias verdes. **Agente:** `server-engineer`. Tras P5b.

### P6 · Defectos en código para la conexión a la base
- **Objetivo.** `DB_HOST=postgres`, `DB_PORT=5432`, `DB_NAME=melora`, `DB_OWNER_USER=melora_owner`,
  `DB_APP_USER=melora_app`, `DB_WORKER_USER=melora_worker` con defecto en `load_settings()` (`config.py:534-549`);
  siguen siendo sobrescribibles.
- **Ficheros.** `config.py`.
- **Pruebas unitarias.** Sin variables → defectos; con variables → ganan; `conftest.py` sigue exigiendo el sufijo
  `_ci`/`_test` (el defecto `melora` no puede colarse en pruebas).
- **Salida.** Unitarias verdes. **Agente:** `server-engineer`. Tras P5c.

### P7a · Contraseñas internas generadas: lado PostgreSQL (ADR-0048)
- **Objetivo.** Envoltorio del punto de entrada de `postgres` que genera las contraseñas que falten en volúmenes por
  rol, crea los roles con ellas la primera vez y, **en cada arranque**, alinea por el socket local las contraseñas de
  los roles con los ficheros (esto adopta la instalación existente del owner y hace imposible el desajuste).
  **Primero mide** que el socket local de la imagen oficial es `trust` (ADR-0048, supuesto a verificar); si no lo es,
  para y lo informa. Esta pieza **retira** los `${MELORA_DB_*_PASSWORD:?}` del compose y monta los volúmenes por rol.
- **Ficheros.** `docker/postgres-init/01-init-roles.sh`, envoltorio nuevo junto a él, las copias incrustadas en
  `deploy/docker-compose.yml` (`configs:`), `tests/architecture/test_compose_deploy_init_script.py` si cambia lo que
  compara; el compose de desarrollo si tiene la misma estructura.
- **Pruebas unitarias / arquitectura.** La de copias sigue verde; nueva: `worker` sólo monta el volumen de su rol,
  `api` no monta el de `melora_worker`, `restore` sólo el de owner (leyendo el YAML). **Integración:** P9a.
- **Salida.** Arquitectura verde. **Agente:** `server-engineer`.

### P7b · Contraseñas internas generadas: lado aplicación (ADR-0048)
- **Objetivo.** `config.py` toma cada contraseña de rol de `MELORA_DB_<ROL>_PASSWORD` si está definida y no vacía y,
  si no, del fichero de su volumen (`MELORA_DB_<ROL>_PASSWORD_FILE`, con defecto en la ruta montada). Ilegible o vacío
  → mensaje con rol y ruta.
- **Ficheros.** `config.py`.
- **Pruebas unitarias.** Precedencia; fichero ausente; vacío; salto de línea final. **Integración:** P9a.
- **Salida.** Unitarias verdes. **Agente:** `server-engineer`. Tras P6 (mismo fichero); paralela a P7a.

### P9a · Integración de las contraseñas generadas
- **Casos.** Despliegue limpio sin ninguna contraseña escrita; reinicio; volumen de un rol borrado (se regenera y se
  alinea); **instalación existente** creada con el compose actual y contraseñas en `.env`, actualizada al compose
  nuevo (arranca, ficheros adoptados); contraseña rechazada y base inexistente (mensajes de P5c).
- **Ficheros.** `tests/e2e/test_db_secrets.py`. **Salida:** todos verdes en Linux. **Agente:** `test-verifier`.

### P9b · Integración de los mensajes de configuración y de la restauración
- **Casos.** Variable inválida → mensaje en el log **antes** de cualquier línea de migración; dos inválidas → las dos;
  restaurar una copia de M25 en una instancia nueva → las contraseñas de la instancia nueva siguen valiendo.
- **Ficheros.** `tests/e2e/test_config_messages.py`, `tests/e2e/test_restore_fresh_instance.py`.
- **Salida.** Verdes. **Agente:** `test-verifier`.

### P10 · Proxy de confianza e IP real (ADR-0049)
- **Objetivo.** Variable opcional `MELORA_TRUSTED_PROXIES` (IP o CIDR). Sin ella, como hoy (`proxy_headers=False`,
  `api_entrypoint.py:197`). Con ella, `X-Forwarded-For`/`-Proto` sólo desde la lista, y `scope["client"]` pasa a ser
  la IP real. **Comprobar en las fuentes de Uvicorn instalado** (ruta dentro de `MeloraServer/.venv`, nunca
  `find /`) que admite CIDR **y** que toma la IP más a la derecha no confiable; si falta cualquiera de las dos,
  middleware propio.
- **Ficheros.** `config.py`, `api_entrypoint.py`, middleware nuevo si hace falta.
- **Pruebas unitarias.** Sin variable se ignora la cabecera; origen fuera de la lista, se ignora; dentro, la IP
  correcta con cadenas de varias IP y con basura. **Integración:** P12.
- **Salida.** Unitarias verdes. **Agente:** `server-engineer`.

### P11 · Límites por IP con la IP real
- **Hecho medido.** Los límites por IP **ya existen**, en memoria del proceso, en
  `interfaces/http/rate_limit.py` (ADR-0011 §2.3, ADR-0039: `preview` 10/min, `register` y canje de reset 5/h,
  `/invite/` 30/min); leen `scope["client"]`. Detrás de un túnel cuentan la IP del proxy.
- **Objetivo.** Con P10 puesto reciben ya la IP real; esta pieza **actualiza** el docstring de `rate_limit.py` (hoy
  afirma que no lee `X-Forwarded-For` y apoya su razonamiento en `proxy_headers=False`), revisa que las exenciones de
  ADR-0039 (N2) siguen siendo correctas con IP real, y cierra la revisión que ADR-0039 §4 y su tabla de riesgos dejan
  para M26. Ninguna IP se persiste.
- **Ficheros.** `interfaces/http/rate_limit.py`, `docs/decisions/0039-m24a-user-administration.md` (nota de cierre).
- **Pruebas unitarias.** Dos IP reales tras el proxy no comparten cupo; sin variable, comparten (comportamiento
  actual). **Integración:** P12.
- **Salida.** Unitarias verdes. **Agente:** `server-engineer`. Tras P10.

### P12 · Integración de P10 y P11
- Proxy de prueba en la red del compose; cabecera falsificada desde fuera y desde dentro de la lista; cupo separado
  por IP. **Ficheros:** `tests/e2e/test_trusted_proxy.py`. **Salida:** verde. **Agente:** `test-verifier`.

### P13 · Plazo de escritura en el stream SSE
- **Objetivo.** Un cliente que deja de leer no retiene la conexión: cada escritura tiene plazo y, vencido, se cierra el
  stream y se libera su suscripción (improvements §28.9, m19-review A14-R1). Constante, sin variable (no toca
  `config.py`).
- **Ficheros.** El módulo que emite `text/event-stream` (Grep).
- **Pruebas unitarias.** Emisor cuyo envío no vuelve nunca: cierre pasado el plazo y suscripción retirada; vista roja
  sin el plazo. **Integración:** P13-I.
- **Salida.** Unitarias verdes. **Agente:** `server-engineer`. **Paralelizable** con casi todo.

### P13-I · Integración del plazo SSE
- Conexión real que no lee; el servidor la cierra y los suscriptores vuelven a 0. **Ficheros:**
  `tests/integration/test_sse_write_deadline.py`. **Salida:** verde. **Agente:** `test-verifier`.

### P14 · Métricas (ADR-0050)
- **Objetivo.** Prometheus en **puerto aparte** (`MELORA_METRICS_PORT`, vacío = apagado), no publicado por el compose.
  Mínimas, **sin etiquetas por usuario, pista, artista ni IP**: `melora_build_info{version}`;
  `melora_http_requests_total{route,method,status_class}` con la **plantilla** de ruta;
  `melora_http_request_duration_seconds` (histograma); `melora_sse_connections`; `melora_download_jobs{state}` y
  `melora_worker_last_heartbeat_age_seconds` (leídas de la base al raspar, porque `worker` no tiene HTTP);
  `melora_backup_last_success_timestamp_seconds`; `melora_db_pool_in_use`.
- **Ficheros.** `observability/metrics.py` (nuevo), `api_entrypoint.py`, `config.py`, `pyproject.toml`.
- **Pruebas unitarias.** Exposición parseable; ruta con parámetro contada por plantilla; prueba que recorre las
  etiquetas registradas y falla si alguna admite valores de usuario. **Integración:** P15.
- **Salida.** Unitarias verdes. **Agente:** `server-engineer`.

### P15 · Integración de las métricas
- Raspar el puerto con jobs sembrados y comprobar valores; puerto ausente sin la variable. **Ficheros:**
  `tests/integration/test_metrics_endpoint.py`. **Salida:** verde. **Agente:** `test-verifier`.

### P16 · Avisos de licencias de terceros en el cliente
- **Objetivo.** La página de licencias (`settings_screen.dart:982`, `showLicensePage`) lista libmpv/media_kit (LGPL)
  y lo que el registro automático de Flutter no recoge, con `LicenseRegistry.addLicense` al arrancar (ADR-0018).
- **Ficheros.** `MeloraClient/lib/...` (arranque y textos como asset), `pubspec.yaml` (asset).
- **Pruebas.** Widget: la página contiene la entrada de libmpv. **Salida:** `flutter test` del fichero verde y
  `flutter analyze` limpio. **Agente:** `flutter-client-engineer`. **Paralelizable con todo el servidor.**

### P17 · `THIRD_PARTY_NOTICES.md` en el repositorio
- **Objetivo.** En la raíz: componentes distribuidos en el cliente (libmpv, media_kit…) y en las imágenes (PostgreSQL,
  ffmpeg y yt-dlp de la toolchain, dependencias de Python), con licencia y dónde obtener la fuente cuando la licencia
  lo exija.
- **Pruebas.** Ninguna; el revisor lo contrasta con `pyproject.toml`, `pubspec.lock` y `Dockerfile`.
- **Salida.** Fichero completo contra esas tres fuentes. **Agente:** `server-engineer` (sólo documentación, sin base).

### P18a · Defectos propios del contenedor fuera del compose
- **Hecho medido.** El compose fija valores que **difieren** del defecto del código: `MELORA_API_HOST` (`0.0.0.0` vs
  `127.0.0.1`, `config.py:556`) y `MELORA_NIGHTLY_BACKUP_ENABLED` (`true` vs `False`, `config.py:576`; el compose
  avisa de que es lo único que enciende la copia nocturna).
- **Objetivo.** Para **cada** variable que P18b vaya a retirar, comparar defecto del compose y del código (el agente
  hace la tabla completa: `WORKER_SLOTS`, `LOG_LEVEL`, `ENVIRONMENT`, `MIGRATION_LOCK_TIMEOUT_MS`, `API_PORT`…). Las
  que difieran pasan a `ENV` del `Dockerfile` (defecto de contenedor), no al código, para no cambiar las ejecuciones
  fuera de Docker ni las pruebas.
- **Ficheros.** `Dockerfile`. **Pruebas.** Arquitectura: para cada variable retirada del compose, el defecto efectivo
  en la imagen coincide con el que tenía el compose. **Salida:** verde. **Agente:** `server-engineer`.

### P18b · Compose mínimo
- **Objetivo** (D-432.2/3, D-433.2/4). `image: …:latest`. Rutas del anfitrión **sólo** para pistas y copias
  (`MELORA_MEDIA_HOST_PATH`, `MELORA_BACKUP_HOST_PATH`, con defecto en volumen con nombre para que arranque siempre).
  El resto, volúmenes con nombre (`pgdata`, `keyring`, `instance`, `artwork`, `cache`, `toolchain` y los de ADR-0048).
  Variables comunes a `api`/`worker` (`SECRET_KEY*`, `LASTFM_*`, `PUBLIC_URL`) en **un ancla de aplicación distinta**
  de la que hereda `postgres`. Imprescindibles: sólo el Owner inicial. Todo lo demás, a P19.
- **Ficheros.** `deploy/docker-compose.yml`, `deploy/env.example`; copias del init en sintonía.
- **Pruebas.** Arquitectura: la de copias; nueva que falla si el compose define una variable fuera de la lista de
  imprescindibles + comunes; `postgres` no recibe `SECRET_KEY*`. **Integración:** P20.
- **Salida.** `docker compose config` con un `.env` sólo de Owner termina bien; `up` en Linux con P0 arranca. Las
  características sin verificar en ZimaOS (`configs.content`, `profiles`, anclas) se conservan porque el despliegue
  actual del owner ya las usa, salvo que Q1 diga otra cosa. **Agente:** `server-engineer`. Tras P2, P7a, P14, P18a.

### P19 · `deploy/PARAMETERS.md`
- **Objetivo.** Cada parámetro fuera del compose: nombre, defecto, rango, efecto, si se puede cambiar tras el primer
  arranque. Secciones: imprescindibles; qué no se puede cambiar después; red y proxy (`MELORA_TRUSTED_PROXIES`,
  despliegue detrás de un proxy y el riesgo de declarar una red demasiado amplia); Owner inicial; clave maestra;
  contraseñas internas y sus volúmenes; copias; Last.fm; worker y yt-dlp; métricas; ajuste fino (tabla); volúmenes,
  rutas y UID; **ZimaOS paso a paso**; **solución de problemas por mensaje** (cada mensaje de P2, P3, P5a-c, P7a, P7b
  literal → causa → arreglo).
- **Ficheros.** `deploy/PARAMETERS.md` (nuevo), `deploy/README.md` (enlace).
- **Pruebas.** Arquitectura: toda variable que lee `config.py` aparece en `PARAMETERS.md`.
- **Salida.** Verde. **Agente:** `server-engineer`. Tras P18b.

### P20 · Pruebas de punta a punta con el compose de la release
- **Objetivo.** Con P0, sobre el compose de P18b: arranque limpio, login del Owner, búsqueda, petición de descarga con
  proveedor falso si existe (si no, se omite y se dice), SSE, reinicio, copia y restauración.
- **Ficheros.** `tests/e2e/test_release_compose.py`. **Salida:** verde en Linux, salida pegada.
- **Agente:** `test-verifier`.

### P21 · `release.yml`
- **Objetivo.** `release.yml` **ya** copia el compose a `dist/melora-docker-compose.yml` (líneas 392 y 416). Comprobar
  que es el de P18b; añadir `PARAMETERS.md` y `THIRD_PARTY_NOTICES.md` a los artefactos; job de e2e (P20) como
  requisito de la publicación.
- **Ficheros.** `.github/workflows/release.yml`. **Salida:** `actionlint` limpio (si está disponible) y revisión del
  diff. **Agente:** `test-verifier`.

### P22 · Limpieza de comentarios con referencias internas (D-432.4) — ver §4

### P23 · Unitarias + arquitectura del servidor, completas
### P24 · `flutter test` y `flutter analyze` completos
### P25 · e2e completo (P0-P20) en Linux
- **Agente:** `test-verifier`. **Salida:** línea de resumen leída, sin cortes de sesión, recuento coherente.

### P26 · (reservado: re-ejecución tras arreglos de la revisión)

### P27 · Batería de integración completa, **sola**, en `melora_ci`
- **Agente:** `test-verifier`. Nada más corriendo contra el clúster. **Salida:** línea de resumen leída.

### P28 · Cierre
- `code-reviewer` y `security-auditor` (read-only, en paralelo) sobre el **diff comitado** `752150a1..HEAD`,
  ignorando el árbol de trabajo. Se **adelantan** por tramos (P0-P9b, P10-P15, P16-P21, lotes de P22).
- Hallazgos cerrados o con decisión explícita **antes** del paquete de prueba del owner. Todo código escrito tras la
  revisión vuelve a revisión y auditoría antes del APROBADO.

## 4. Limpieza de comentarios (P22)

### 4.1 La regla que aplica cada lote (texto literal para los encargos)

> En comentarios y docstrings: elimina `§NNN`, `D-NNN`, `ADR-NNNN`, rutas a `docs/`, fechas de descubrimiento e
> historias («se encontró», «medido el…», «el owner pidió…»). [Ampliación propuesta, Q5: también `M<n>`, `P<n>`,
> `R<n>`, `A14-R1` y similares.] Un comentario dice qué hace la función, la clase o la línea. Conserva **una frase
> corta del porqué** sólo si sin ella alguien podría «arreglar» el código y romperlo; reescríbela sin la referencia. Si
> un comentario queda vacío, se borra.
> **No toques:** código, identificadores, literales de cadena (mensajes de error, SQL, `match` de pruebas), directivas
> (`# noqa…`, `# type: ignore`, `# pragma`, `// ignore:`, `// ignore_for_file:`), cabeceras de licencia.

### 4.2 Exclusiones

- `MeloraClient/third_party/`, `downtify/`.
- Código generado (`*.g.dart`, `*.freezed.dart`, localizaciones generadas…): **a verificar** en P22.0 cuáles existen;
  se regeneran, no se editan.
- Las dos copias del script de init: un único lote las hace juntas.
- Migraciones de Alembic: **a verificar** en P22.0 si alguna prueba las compara por contenido o hash; si sí, fuera.
- Ficheros del diff de P0-P21: se limpian en un lote **después** de comitadas esas piezas.

### 4.3 Verificación (un diff sin líneas de comentario no basta)

Un docstring de Python es un literal multilínea y un comentario de Dart puede ir en mitad de una línea. Por eso:
- **Python:** `ast.dump()` del módulo con los docstrings retirados, antes y después: **idénticos**. Los comentarios no
  están en el AST y el resto de literales sí, así que tocar un mensaje de error se detecta.
- **Dart:** flujo de tokens sin comentarios (escáner de `package:analyzer`; P22.0 comprueba que está en
  `.dart_tool/package_config.json`), antes y después, idéntico.
- **Resto** (YAML, Dockerfile, shell): diff revisado a mano; son pocos.
- **Recuento:** se mide con el tokenizador **sólo dentro de comentarios y docstrings**, nunca con un grep global: las
  referencias que estén en literales o identificadores no se tocan y nunca llegarían a 0.

### 4.4 Reparto

- **P22.0 inventario y comprobadores**, en `tools/comment_cleanup/`: el de Python (`server-engineer`) y el de Dart
  (`flutter-client-engineer`), dos encargos paralelos. Producen, por fichero, las referencias **en comentarios y
  docstrings** frente a las que están en literales o identificadores, y la partición en **lotes disjuntos por
  subárbol** (`src/melora/<paquete>`, `tests/unit/<…>`, `tests/integration/<…>`, `tests/architecture`,
  `MeloraClient/lib/features/<…>`, `MeloraClient/test/<…>`, `deploy` + `docker`, `.github`).
- **P22.1 piloto**: un lote de ~150 referencias con Edit. Mide referencias por turno. **El tamaño de lote se fija por
  referencias, no por ficheros**, con ese dato.
- **Estimación** (inferida, a confirmar con el piloto): con Edit y ~40 turnos, 100-200 referencias por encargo → **entre
  40 y 80 encargos** para ~8.300. De ahí Q2.
- **Paralelismo:** hasta tres lotes a la vez, ficheros disjuntos por construcción. Los lotes **no usan base**
  (verificación estática), así que no consumen `*_ci`. Los subárboles que no toca ninguna pieza funcional pueden ir
  desde el principio, en paralelo con P0-P21; los demás, después.
- **Agente por lote:** `server-engineer` o `flutter-client-engineer` según el lado. Commit por lote, sólo sus rutas
  (`git commit -- <rutas>`), con la salida del comprobador pegada en el informe.
- **Salida de P22:** referencias en comentarios y docstrings a 0 (fuera de exclusiones y de las justificadas), los
  comprobadores idénticos en todos los ficheros tocados, y P23/P24 verdes.

## 5. Criterio de salida del milestone

1. Los dos fallos del owner reproducidos y arreglados, con prueba que los cubre (P4).
2. Despliegue limpio con un `.env` que sólo lleva el Owner; ninguna contraseña escrita por el usuario; la instalación
   existente se actualiza sin pasos manuales (P9a).
3. Ninguna variable inválida produce una traza; todas se nombran antes de migrar.
4. Proxy, IP real y límites por IP con la variable; comportamiento actual sin ella; ninguna IP persistida.
5. SSE con plazo; métricas en puerto aparte, apagadas por defecto salvo Q3.
6. Avisos de licencias en el cliente y `THIRD_PARTY_NOTICES.md`; compose, `PARAMETERS.md` y avisos en la release.
7. e2e verde con el compose de la release; baterías completas verdes leyendo su línea de resumen.
8. Referencias internas en comentarios y docstrings a 0, con equivalencia AST/tokens comprobada.
9. Revisión y auditoría PASS sobre el diff entregado antes del paquete de prueba.

## 6. Preguntas para el owner

- **Q1 · ZimaOS como banco.** Si P1a/P1b no reproducen los fallos fuera de ZimaOS, ¿puedes importar en tu ZimaOS un
  compose de prueba y contarnos qué pasa? Sin eso, el arreglo se queda en el mensaje claro.
- **Q2 · Limpieza de comentarios con herramienta.** Con «sólo Edit» son 40-80 encargos. Alternativa: una excepción
  acotada a P22 en la que un script genera un parche **sólo** de comentarios, el agente lo revisa y se aplica con
  `git apply`, protegido por la equivalencia AST/tokens; lo que pida criterio sigue a mano. Recomendación: la
  excepción, porque la comprobación de equivalencia impide tocar código.
- **Q3 · Métricas por defecto.** Recomendación: apagadas, para no abrir un puerto que el usuario no ha pedido.
- **Q4 · Carpeta de otro usuario.** Si P1a confirma el UID 999: ¿el contenedor se adapta a la carpeta (`PUID`/`PGID`,
  como muchas apps de ZimaOS) o se niega con un mensaje y el comando `chown`? Recomendación: adaptarse; implica un
  ADR sobre el usuario de la imagen y revisar a quién pertenecen los ficheros de ADR-0048.
- **Q5 · Alcance de la limpieza.** D-432.4 nombra `§NNN`, `D-NNN`, `ADR-NNNN` y rutas a `docs/`. ¿Entran también los
  identificadores de milestone y de revisión (`M18`, `P7`, `A14-R1`)? Recomendación: sí, son el mismo tipo de
  referencia interna.
