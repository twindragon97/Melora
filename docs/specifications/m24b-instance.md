# M24b · Administración de instancia y proveedores — especificación

Fecha: 2026-11-12. Estado: **borrador para el orquestador**; las preguntas del §6 las decide el owner.

Fuentes que **no** se reabren: D-357 y D-358 (`docs/discovery/open-questions.md`) y el inventario
`docs/discovery/m24b-inventory.md` (B01-B27, P1-P14). Contratos existentes: `routes/admin_status.py`,
`routes/admin_settings.py`, `lastfm/gate.py` (ADR-0034), `lastfm/cache_budget.py` (ADR-0014 §3.1, D-64; el inventario
lo cita como ADR-0012 §9, que pide la métrica visible en Administración).

Etiquetas: **[D-nnn]** decidido por el owner · **[ADR]** fijado en un ADR · **[PROPIO]** propuesta de esta spec,
revisable · **[A VERIFICAR]** dato que la pieza comprueba en el código antes de escribir. Si el código dice otra cosa,
gana el código y se anota aquí.

Abreviaturas: **S** = `MeloraServer/src/melora`, **C** = `MeloraClient/lib`.

---

## 0. Resumen y troceado

M24b sustituye los mocks del perfil con datos reales:
- la tarjeta del servidor, que ve cualquier usuario [D-357.3];
- «Storage» (disco del volumen, recuentos y caché de Last.fm frente a su tope) [D-358.2, D-358.9];
- «Providers», que pasa a ser una pantalla de estado y salud de YouTube Music, Spotify import y Last.fm, con un «Test»
  bajo demanda [D-357.1, D-358.1];
- «Server settings»: la retención de la auditoría (editable, con reautenticación), el diario de seguridad y el nombre
  del servidor, estos dos en solo lectura [D-358.3, D-358.4].

Además se quitan «Minimum quality» y «Download quality» [D-358.5].

Las credenciales siguen en el entorno [D-357.2]: **ninguna pantalla escribe configuración de proveedores**.

### 0.1 Entregas

| Entrega | Contenido | Migración | Piezas | Marcos |
|---|---|---|---|---|
| **M24b-0** | Maquetas HTML de móvil y escritorio, aprobadas por el owner [D-357.4]. Las hace el orquestador; ningún agente de código | — | — | todos |
| **M24b-1** | Tarjeta del servidor real. Ruta nueva `GET /api/v1/server/stats` (cualquier sesión) | — | S1, I1, C1 | 01 / D01 |
| **M24b-2** | «Storage»: disco + recuentos + caché de Last.fm (`GET /api/v1/admin/status/lastfm-cache`) | **0069**: grants de lectura a `melora_app` (§2.6) | S2, I2 (batería completa), C2 | 02, 03 / D02, D03 |
| **M24b-3** | «Providers», estado de solo lectura (`GET /api/v1/admin/providers`). El «Test» se pinta deshabilitado | — (sus grants van en la 0069) | S3, I3, C3 | 04 / D04 |
| **M24b-4** | «Test» por proveedor (`POST /api/v1/admin/providers/{id}/test`) | — | S4 (YouTube Music + Spotify y el limitador), S5 (Last.fm y la puerta), I4, C4 | 05 / D05 |
| **M24b-5** | «Server settings» (sin cambios de servidor) y retirada de las filas de calidad | — | C5, C6 | 06, 07 / D06, D07 |

Orden: 0 → 1 → 2 → 3 → 4. **M24b-5** solo toca el cliente, así que puede solaparse con cualquier entrega de servidor
(excepción de `model-policy.md` §7). S2 va antes que S3 porque es S2 quien escribe la 0069, y la 0069 incluye los grants
que necesita S3.

**Reparto** (`agent-boundaries.md`), igual que en M24c:
- **S** = `server-engineer`: implementación **y** pruebas unitarias.
- **I** = `test-verifier`: pruebas de integración, después y con el código puesto.
- **C** = `flutter-client-engineer`.

Una pieza por encargo. Cada entrega pasa revisión y auditoría antes de su paquete de prueba (`milestone-gates.md`).

### 0.2 Convenciones comunes

- **Errores:** el envoltorio existente (`problem_response`). Códigos comunes:
  - `401` sin sesión;
  - `403 auth.permission_denied`;
  - `503 unavailable` si la base no está disponible (patrón de `admin_settings.py:58-68`, con `Retry-After`);
  - `422 validation_error` si el cuerpo está mal formado.
- **`Cache-Control: no-store`** en todas las respuestas nuevas, también en los errores.
- **Permisos:** el cliente decide qué pinta mirando `permissions[]`, no el rol `[A VERIFICAR que /me/bootstrap lo lleva,
  como asumió M24c §0.3]`. Admin y Owner tienen todos los permisos usados aquí (`identity/permissions.py:58-85`).
  **Ningún permiso es nuevo**, así que no hace falta migración de permisos.
- **Ninguna respuesta lleva secretos** de ningún tipo: ni clave o secreto de Last.fm, ni tokens, ni URL ni cuerpo del
  proveedor, ni `failure_reason`. Los logs solo llevan la clase del error.
- **UI:** `docs/architecture/ui-feedback-guide.md` §3 en toda pieza C, y fidelidad 1:1 con el HTML aprobado en M24b-0.
- **Imagen Docker:** toda entrega con cambio de servidor reconstruye `api` **y** `worker` antes del banco.
- **Migración:** la primera libre es la **0069**; la última es `0068_job_admin_priority_grant.py`. La pieza que la
  escribe corre la batería de integración completa, y todo comando fuera de pytest lleva `MELORA_DB_NAME=melora_ci`.

---

## 1. Pantallas y estados (marcos para las maquetas)

Numeración: `NN` = móvil (`docs/design/m24b-mobile.html`), `DNN` = escritorio (`docs/design/m24b-desktop.html`). En
escritorio, las pantallas de admin van en la sección lateral «Administration» (D-346).

**Quién ve qué:**
- **Oyente:** solo 01/D01. No ve el hub ni la sección de administración, como hoy.
- **Admin y Owner:** ven todo. Cada control se pinta según su permiso (§0.2).

### 01 / D01 · Tarjeta del servidor (cualquier usuario)

- **Dónde está:** en móvil, en la cabecera del perfil (`profile_screen.dart:668-697`, hoy `serverStats()` con mock). En
  escritorio, en la cabecera de Settings (D:L1183).
- **Qué muestra:** «v{server_version}» (D-359.1) y «{N} tracks · {M} albums · {usado} used of {total}». «Usado» es `total − libre` **del volumen
  entero** (B05), no solo de Melora.
- **Estados a pintar:**

| estado | qué ve |
|---|---|
| a · cargando | esqueleto de las tres cifras, sin «0» |
| b · normal | las tres cifras |
| c · disco no medible (`disk: null`) | los recuentos y la cifra de disco como «—», sin aviso de error |
| d · instancia vacía (`track_count = 0`) | «No music yet» [PROPIO] |
| e · error de red o 5xx | cifras «—» y reintento al tocar. Nunca cifras de mock |

El oyente y el admin ven exactamente lo mismo [D-357.3].

### 02 / D02 · Filas del hub de administración (admin)

Las filas «Storage», «Providers» (antes «Download sources») y «Server settings» llevan subtítulos reales:

| fila | subtítulo | permiso | estados |
|---|---|---|---|
| Storage | «{libre} free of {total}» | `server.status.read` | — |
| Providers | «All working» o «{n} need attention» [PROPIO]. Sustituye «1 of 4 configured» (`app_strings.dart:2311`): hay **tres** proveedores, no cuatro [D-357.1] | `server.status.read` | — |
| Server settings | «Audit log kept {n} days» | `server.settings.read` | si el diario de seguridad está en alarma, punto de aviso en la fila (sin depender solo del color: icono + texto «Security journal needs attention») |

Si un subtítulo no se puede cargar, la fila sigue navegable y muestra «—».

### 03 / D03 · Storage (admin, `server.status.read`)

Tres bloques **independientes**. Cada uno tiene su carga y su error, y un fallo en uno no tapa a los otros.

1. **Disco.** Barra libre/total con la leyenda «Whole disk, including other files» [PROPIO]. No lleva desglose
   [D-358.2] ni «Backups» (M25).
   - Error `503 storage_unavailable`: «Couldn't measure the disk» + «Try again».
2. **Biblioteca.** Pistas y álbumes, con las mismas cifras que 01.
3. **Caché de Last.fm** [D-358.9]:
   - total frente al tope de 50 MB, con una marca en 40 MB (desalojo);
   - `graph` frente a 20 MB y `charts` frente a 5 MB, con la insignia «Frozen» si están congeladas;
   - una sola cifra «Personal data (all users)» con la suma de `loved` + `profile` (§2.2);
   - «Measured {hace}».

   Estados:

   | estado | qué ve |
   |---|---|
   | e · aún sin medir (`measured_at: null`) | «Not measured yet — the server measures it every hour» |
   | f · Last.fm no configurado | «Last.fm isn't configured», sin barra |
   | error | solo en este bloque |

   Ningún control es editable: solo métricas [D-358.9].

### 04 / D04 · Providers (admin, `server.status.read`)

Tres filas fijas, en este orden: YouTube Music, Spotify import y Last.fm. No hay prioridad, interruptor ni «Add
source» [D-357.1]. Cada fila lleva:
- **chip de estado** (tabla del §3.4);
- **línea de detalle:**
  - «No credentials needed» (YouTube Music y Spotify);
  - «Configured on the server» o «Not configured» (Last.fm);
- **«Last problem: {clase legible} · {hace}»**, o «No problems recorded»;
- **botón «Test»**, que en M24b-3 se pinta deshabilitado.

**Estados de la lista:**

| estado | qué ve |
|---|---|
| a · cargando | esqueleto de tres filas |
| b · error de la lista | mensaje + «Try again» |
| c · todo bien | las tres filas sin aviso |

**Estados por fila (cada uno es un marco):**

| estado | qué ve |
|---|---|
| d · YouTube Music frenada | chip «Slowed down», detalle «Downloads resume around {hora}» (de `brake_until`), «Test» deshabilitado con el motivo |
| e · YouTube Music «Requires update» | último fallo `upstream_changed` posterior al último éxito |
| f · Spotify «Requires update» | `provider_changed` posterior al último éxito |
| g · Last.fm «Not configured» | instrucción en solo lectura [D-288.4, D-357.2]: «Set MELORA_LASTFM_API_KEY and MELORA_LASTFM_SHARED_SECRET on the server and restart it» |
| h · Last.fm «Auth error» (`invalid_key` o `bad_signature`) | detalle «Check the key and secret, then restart the server» |
| i · Last.fm «Suspended» | detalle «Lifted only from the server console» (`melora lastfm clear-stop`, DM-16) |
| j · Last.fm «Rate limited» | disyuntor abierto, con «until {hora}» |
| k · Last.fm con vínculos en `auth_error` | línea extra «{n} accounts need to reconnect Last.fm». Solo es un número, sin nombres ni enlace a cuentas |

### 05 / D05 · Test (admin, permiso del §2.4)

Al pulsar, el botón cambia en ≤ 100 ms a «Testing…» con un indicador (guía de feedback §1).

**Resultados, en la propia fila:**

| resultado | qué ve |
|---|---|
| a · «Working · {latencia} ms» | — |
| b · «Failed: {motivo legible}» | marca persistente hasta el siguiente Test o hasta salir de la pantalla |
| c · «Not run: {motivo}» | cuando el servidor no llamó: no configurado, parada, disyuntor o freno |
| d · enfriamiento tras un `429` | botón deshabilitado con cuenta atrás desde `retry_after_s` |
| e · error de red | «Couldn't reach Melora» |

«Last checked {hace}» es el último Test **de esta sesión del cliente**, porque no se persiste (§6 Q3). Se anuncia a
lectores de pantalla.

### 06 / D06 · Server settings (admin, `server.settings.read`)

| fila | contenido | estados |
|---|---|---|
| Server name | solo lectura [D-358.3]: `server_name` del handshake (`routes/server.py:47-54`) o, si no viene, el host de la URL del servidor. Ayuda: «Set MELORA_SERVER_NAME on the server to change it» | — |
| Audit log retention | «{n} days» con «Change» (requiere `server.settings.manage`; sin él la fila es de solo lectura) | carga, error |
| Security journal | solo lectura, con `server.status.read`: «Healthy», o «Needs attention: {n} lines pending, oldest {edad}», o «Not writable» | carga, error, sin permiso (fila oculta) |

### 07 / D07 · Cambiar la retención

Hoja en móvil y diálogo en escritorio, con un campo numérico en días.

**Flujo:**
- Al confirmar, `PUT` → `403` de reautenticación → el flujo de reautenticación que ya existe (M24a) → reintento.
  `[A VERIFICAR el code exacto del 403 de requires_recent_reauth y el componente de reauth del cliente]`.
- **Éxito:** el valor cambia en la fila con un resaltado animado.
- **`422 below_minimum`:** error en el campo, con el mínimo si el cliente lo conoce `[A VERIFICAR si el servidor lo
  devuelve; si no, texto genérico]`.

**Estados a pintar:**
- a · edición;
- b · reautenticando;
- c · guardando;
- d · error de validación;
- e · error de red, que conserva el valor tecleado.

### Fuera de los marcos, en la pieza C6

- Se quitan «Minimum quality» (M:L1337) y «Download quality» (M:L1488, D:L1186) [D-358.5].
- Se borran los mocks `mock_admin.dart:96-176` y la ruta de `admin_controller.dart:124-125` que los sirve.
- Sobre «Simultaneous downloads» de usuario (B21), ver §6 Q7.

---

## 2. Contratos HTTP

### 2.1 `GET /api/v1/server/stats` (nuevo) — tarjeta del servidor

**Permiso:** sesión válida, sin permiso específico [D-357.3].

**Respuesta `200`:**
```json
{ "server_version": "0.24.0", "track_count": 12480, "album_count": 186,
  "disk": { "free_bytes": 0, "total_bytes": 0, "measured_at": "…Z" } }
```

**`server_version` (D-359.1).** Es la versión de producto, semántica, escrita en `MeloraServer/pyproject.toml`
(`[project] version`, hoy `0.1.0`). El servidor la lee al arrancar con `importlib.metadata.version("melora")`, que
funciona en la imagen porque el paquete va instalado. Se sube a mano al cerrar cada milestone; M24b la deja en
`0.24.0`. No sustituye a `api_version` del handshake.

**Precisión del orquestador sobre D-359.1: va en esta ruta autenticada, no en el handshake.** En el selector se dijo
«la anuncia en el saludo inicial», pero el handshake (`routes/server.py`) responde sin sesión. Publicar ahí la versión
exacta permite a cualquiera que alcance el puerto saber qué versión corre y buscarle fallos conocidos. Lo que ve el
usuario no cambia, porque la tarjeta solo se pinta con sesión. Si el owner la quiere también antes de iniciar sesión,
se añade al handshake en una pieza aparte.
- **Si el disco no se puede medir:** `"disk": null` y `200`. No se responde `503`, para no tumbar la tarjeta entera por
  una cifra.
- **Si la base no está:** `503 unavailable`.

**Definiciones [PROPIO]:**
- `track_count` = `COUNT(DISTINCT ta.track_id)` de `track_asset` unido a `audio_asset`, con `audio_asset.state =
  'available'`.
- `album_count` = álbumes distintos (`album_track`) con al menos una de esas pistas.

Solo cuentan pistas **con audio**, no las filas de catálogo que deja la búsqueda. Así la cifra no delata qué se ha
buscado. `[A VERIFICAR que no queden filas de demo con asset available (demo retirada 2026-10-17) y que melora_app
tenga SELECT sobre las tres tablas]`.

**Por qué una ruta nueva y no ampliar `/admin/status/storage`:**
1. `/admin/*` es, por convención, el espacio de rutas con permiso de admin. Abrir una de ellas a cualquier sesión rompe
   esa regla y la prueba que la vigile `[A VERIFICAR si existe]`.
2. La ruta de admin ya la consume el escritorio en Downloads (`server_storage_repository.dart`), con su propio
   contrato. Cambiar su permiso altera un contrato vivo.
3. La forma es distinta: aquí hay recuentos, allí no.

La medición del disco se comparte extrayendo la llamada a `disk_usage` (no se duplica). **Se corrige el docstring de
`admin_status.py:6-7`**: dice que el consumo global es solo de admin, y D-357.3 lo cambia para la tarjeta.

**Privacidad:**
- La respuesta no lleva usuarios, fechas de adquisición ni pistas: solo agregados de instancia.
- **No se empuja en vivo**, para que un oyente no pueda correlacionar «la cifra subió ahora» con la actividad de otro.
  Se relee al abrir la pantalla.
- Revelar el tamaño de la biblioteca es lo que el owner aceptó en D-357.3.

### 2.2 `GET /api/v1/admin/status/lastfm-cache` (nuevo) — bloque de caché de Storage

**Permiso:** `server.status.read`.

**Respuesta `200`:**
```json
{ "lastfm_configured": true, "measured_at": "…Z" | null,
  "total_bytes": 0, "eviction_threshold_bytes": 41943040, "quota_bytes": 52428800,
  "shared": [ { "category": "graph", "bytes": 0, "quota_bytes": 20971520, "frozen": false },
              { "category": "charts", "bytes": 0, "quota_bytes": 5242880, "frozen": false } ],
  "private_bytes": 0 }
```
**De dónde sale cada dato:**
- Se lee `lastfm_cache_usage` (lo escribe el worker cada hora: `worker/cache_usage.py`, `cache_usage_store.py:108`).
- Los topes vienen de las constantes de `cache_budget.py:18-23`, no se duplican.
- `frozen` sale de `is_frozen` / la función de `cache_budget.py:83-97` `[A VERIFICAR nombre]`.
- `measured_at` es el `max(measured_at)`.
- Si la tabla está vacía: `measured_at: null` y ceros.

**Categorías privadas:** `loved` y `profile` salen de fuentes privadas de usuario (`cache_budget.py:27-30`), así que van
**sumadas** en `private_bytes`. Con uno o dos usuarios, el desglose por categoría daría a entender el volumen de «loved»
de alguien.

`lastfm_configured` sale de `load_lastfm_credentials` (`config.py:1867-1926`), sin devolver nada de ellas.

### 2.3 `GET /api/v1/admin/providers` (nuevo) — estado

**Permiso:** `server.status.read`.

**Respuesta `200`:**
```json
{ "providers": [
  { "id": "youtube_music", "configuration": "not_required",
    "last_failure": { "class": "upstream_changed", "at": "…Z" } | null,
    "last_success_at": "…Z" | null,
    "brake": { "level": 1, "until": "…Z", "reason": "rate_limited" } | null },
  { "id": "spotify_import", "configuration": "not_required",
    "last_failure": { … } | null, "last_success_at": "…Z" | null },
  { "id": "lastfm", "configuration": "configured" | "not_configured",
    "gate": { "stop_reason": "invalid_key" | "bad_signature" | "suspended" | null,
              "stopped_at": "…Z" | null, "rate_limited_until": "…Z" | null },
    "links_needing_reconnect": 0 } ] }
```
- **El orden es fijo.** El chip lo calcula el cliente con la tabla del §3.4: el servidor da los hechos, no la etiqueta
  [PROPIO].
- **Sin `failure_reason`, sin ids de job o importación, sin pistas ni usuarios.**
- `brake` es `null` si `brake_level = 0` o si `brake_until` ya pasó.

### 2.4 `POST /api/v1/admin/providers/{provider_id}/test` (nuevo) — Test

- **`provider_id`:** `youtube_music`, `spotify_import` o `lastfm`. Otro valor da `404 not_found`. Sin cuerpo.
- **Permiso:** `server.maintenance.run` [PROPIO, §6 Q2]. Sin reautenticación: no cambia configuración.
- **Respuesta `200`, también cuando el Test no se ejecutó:**
  ```json
  { "provider": "lastfm", "result": "ok" | "failed" | "not_run",
    "reason": null | "not_configured" | "stopped" | "breaker_open" | "brake_active"
              | "invalid_key" | "bad_signature" | "suspended" | "rate_limited"
              | "timeout" | "unreachable" | "provider_changed" | "unexpected_response",
    "latency_ms": 312 | null, "checked_at": "…Z" }
  ```
  - `not_run` lleva siempre motivo, y su `reason` es de los cuatro primeros.
  - `failed` lleva uno de los demás motivos.
  - Un proveedor caído **no** se responde con 5xx: el Test funcionó y su resultado es `failed`.
- **Límite de frecuencia:**
  - **un Test por proveedor cada 60 s en toda la instancia**, no por admin [PROPIO];
  - la ventana empieza al **entrar** la petición: una petición en vuelo cuenta, y eso da el vuelo único;
  - si se excede: `429 provider_test.rate_limited` con `retry_after_s` y `Retry-After`;
  - el limitador vive en memoria del proceso `api` `[A VERIFICAR que api es un solo proceso; si hay varios workers de
    uvicorn, usar pg_try_advisory_lock con clave por proveedor]`.
- **Tiempo límite:** 10 s por Test. Si se agota, `failed / timeout`.

**Qué prueba cada uno.** Ninguno escribe en catálogo, pool, importaciones, jobs ni datos de usuario, ni gasta cupo de
ningún usuario:

| proveedor | antes de llamar | la llamada | lo que **no** hace |
|---|---|---|---|
| **YouTube Music** | si hay freno activo: `not_run / brake_active`, sin llamar | **una** búsqueda de catálogo con una consulta fija, por el adaptador de búsqueda existente, saltándose cualquier caché de búsqueda y sin ingerir resultados. Es `ok` si vuelve ≥ 1 resultado con la forma esperada `[A VERIFICAR adaptador y caché]` | **No prueba la extracción de audio** (yt-dlp). Esa extracción es la que provoca comprobaciones anti-bot y alimenta el freno, y forzarla bajo demanda podría empeorar un freno. **No** informa al planificador (`report_outcome` u otro) |
| **Spotify import** | — | `GET` del embed de una playlist pública fija, que el código guarda como constante, pasado por el parser existente. Es `ok` si el parseo da ≥ 1 pista. `embed_shape_changed` → `failed / provider_changed` `[A VERIFICAR qué id es estable: candidata una playlist editorial de Spotify]` | No crea `playlist_import`, no casa pistas ni toca el catálogo |
| **Last.fm** | sin credenciales: `not_run / not_configured`. Con `stop_reason`: `not_run / stopped`. Con disyuntor abierto: `not_run / breaker_open`. En ninguno de los tres llama | `auth.getToken` **firmado**, con el cliente existente (`lastfm_client.py:231`). Valida la clave **y** el secreto sin sesión de usuario. Los errores se traducen así: 10 → `invalid_key`, 13 → `bad_signature`, 26 → `suspended`, 29 → `rate_limited`, 4 → `invalid_key` (`lastfm_client.py:55-56`) | El token obtenido se descarta: nunca se devuelve ni se loguea. No toca `lastfm_link`, sesiones ni scrobbles. Gasta peticiones de la clave de instancia, no de un usuario |

**Last.fm y la puerta: la tensión con «sin escribir nada».** La regla de `gate.py:3-4` es que cualquier llamada que
vea 26, 29, 10 o 13 escribe el estado de instancia. Propongo [PROPIO, §6 Q1] que **el Test registre en la puerta
exactamente como cualquier otra llamada**:
- 10 y 26 → parada;
- 29 → disyuntor;
- 13 → la misma confirmación que la sonda del worker (DM-13, `record_signature_stop`): el Test hace la misma llamada
  sin sesión que esa sonda `[A VERIFICAR la equivalencia en scrobble_sender.py:323]`.

Un éxito **no** levanta paradas: eso sigue siendo cosa del arranque y de `melora lastfm clear-stop`.

«Sin escribir nada» se cumple sobre los datos de usuarios, catálogo y cupo. La puerta es el estado de protección de la
clave compartida, y ocultarle un 10 visto contradiría ADR-0034.

**Errores:**
- `401`, `403`, `404`, `429`.
- `503 unavailable` si no se puede leer el estado previo (freno o puerta). Sin estado no se llama: se falla cerrado.

### 2.5 Sin cambios

- `GET|PUT /api/v1/admin/settings/audit-retention` y `GET /api/v1/admin/status/security-journal` se consumen tal cual.
- `GET /api/v1/admin/status/storage` no cambia, salvo el docstring.
- `server_name` ya viaja en el handshake.

### 2.6 Migración 0069 · grants de lectura (pieza S2)

Solo privilegios para `melora_app`, sin esquema nuevo:
- `GRANT SELECT (category, bytes, measured_at) ON lastfm_cache_usage`. Seguro que falta: la 0046 la deja «sólo para el
  worker», con su `GRANT` a `worker_role` (`0046_lastfm_signals.py:13,298-301`).
- `[A VERIFICAR, y añadir a la 0069 lo que falte]` `SELECT` sobre:
  - `acquisition_job (state, failure_class, <marca de tiempo terminal>)` (grants por columna en 0035/0038);
  - `acquisition_scheduler (brake_level, brake_until, brake_reason)`;
  - `playlist_import (state, failure_class, finished_at)`;
  - `lastfm_link (status)`;
  - `lastfm_instance_state` (la 0045:266 ya da `SELECT`).

La pieza S2 corre la batería de integración completa.

---

## 3. «Último fallo real» por proveedor

**No se persiste nada nuevo** [PROPIO]. Todo sale de datos que ya existen. Lo único que necesita migración son los
grants del §2.6.

### 3.1 YouTube Music

- **Freno vigente:** `acquisition_scheduler.brake_level/brake_until/brake_reason` (`rate_limited`, `bot_check`,
  `unavailable_streak`; 0035:64). Es la señal viva principal.
- **Último fallo:** el `acquisition_job` más reciente con `failure_class ∈ {upstream_changed, forbidden,
  rate_limited}`, y su marca de tiempo.
  - `[A VERIFICAR si la columna es terminal_at o progress_updated_at, y si failure_class se escribe también en los
    reintentos o solo en el estado terminal]`.
  - **No cuentan** `not_found`, `unavailable`, `validation` ni `poison`: son de la pista, no del proveedor.
    `unavailable` sostenido ya lo recoge el freno (`unavailable_streak`).
  - `transient` tampoco cuenta (red local o reintento automático) [PROPIO, §6 Q6].
- **Último éxito:** el `acquisition_job` más reciente en estado terminal de éxito `[A VERIFICAR el nombre del estado]`.
- **Privacidad:** solo clase y hora. El job es compartido y no tiene `user_id`, pero exponer la pista diría qué pidió
  alguien, así que no se expone.

### 3.2 Spotify import

- **Último fallo:** `playlist_import.failure_class` + `finished_at`, con clases de proveedor `{provider_changed,
  rate_limited, upstream_timeout}`.
  - `unavailable` queda `[A VERIFICAR]`: si significa «embed inalcanzable» cuenta; si significa «playlist privada», no.
  - No cuentan `not_found`, `too_large`, `incomplete` ni `interrupted`.
- **Último éxito:** el `finished_at` más reciente con estado de éxito.
- **Privacidad:** la fila tiene `user_id` con `CASCADE`, y solo se lee el agregado (`max`). Efecto aceptado: si se borra
  al usuario, ese fallo desaparece del estado.

### 3.3 Last.fm

- **El estado es el vigente, no un histórico:** `lastfm_instance_state.stop_reason/stopped_at/rate_limited_until`.
  - El arranque limpia `invalid_key` y `bad_signature` (`gate.py:44-45`), así que tras reiniciar con la clave arreglada
    el aviso desaparece solo.
  - `suspended` solo se levanta con la CLI.
- **`links_needing_reconnect`:** `COUNT(*)` de `lastfm_link` con `status = 'auth_error'`. Es un número sin
  identidades. Señala problemas de cuentas, no de la clave.

### 3.4 Chip de estado (lo calcula el cliente) [PROPIO]

| proveedor | condición, en orden | chip |
|---|---|---|
| YouTube Music | `brake` no nulo | **Slowed down** (aviso) |
| | `last_failure.class = upstream_changed` y más reciente que `last_success_at` | **Requires update** |
| | otro `last_failure` más reciente que el último éxito | **Having problems** |
| | resto | **Working** |
| Spotify import | `provider_changed` más reciente que el último éxito | **Requires update** |
| | otro fallo más reciente | **Having problems** |
| | resto | **Working** |
| Last.fm | `not_configured` | **Not configured** (neutro, no error) |
| | `stop_reason ∈ {invalid_key, bad_signature}` | **Auth error** |
| | `suspended` | **Suspended** |
| | `rate_limited_until` no nulo | **Rate limited** |
| | resto | **Configured** |

«{n} need attention» del hub (02) cuenta los chips distintos de Working, Configured y Not configured.

Los estados de D-29 quedan así:
- «Configured» y «Not configured» solo aplican a Last.fm, porque YouTube Music y Spotify no tienen credenciales.
- «Requires update» es el `upstream_changed` o el `provider_changed`.
- «Auth error» es la parada por clave o firma.

---

## 4. Auditoría y tiempo real

- **Auditoría:**
  - El cambio de retención ya se audita (`AuditRetentionSetting.change`, con actor y sesión): sin cambios.
  - Las rutas nuevas son de lectura y **no se auditan** (regla de M24c §0.3).
  - **El Test no se audita** [PROPIO, §6 Q4]: no cambia configuración ni datos. Deja un log estructurado
    `admin.provider_test provider=… result=… reason=… actor_user_id=…`, sin secretos, y queda acotado por el límite de
    60 s.
  - Si el owner prefiere auditarlo: acción nueva `provider.test` en `AuditAction` y en la tupla de la prueba de
    arquitectura, en modo estricto y escrita **después** de la llamada con su resultado.
- **Tiempo real:** **nada se empuja en vivo en M24b** [PROPIO].
  - 01 se relee al abrir el perfil o Settings. Para el oyente es deliberado (§2.1).
  - 03, 04 y 06 se releen al abrir, al tirar para refrescar (móvil) y cada **30 s mientras están visibles** (patrón de
    M24c-1a).
  - Un evento SSE de estado de proveedores exigiría trigger y canal nuevos (ADR-0027). No compensa con datos que
    cambian en escala de minutos.

---

## 5. Piezas y banco del emulador

### 5.1 Piezas (una por encargo, por prioridad dentro de cada una)

| pieza | qué | pruebas obligatorias (mutación vista en rojo y revertida) |
|---|---|---|
| **S1** | `GET /server/stats` (con `server_version`, D-359.1) + extracción de la medición del disco + docstring; `pyproject` a `0.24.0` | `server_version` coincide con los metadatos del paquete; un oyente obtiene `200`; disco que falla → `disk: null` y `200`; un asset `quarantined` no cuenta; un álbum sin pistas `available` no cuenta; sin sesión → `401` |
| **I1** | integración de S1 contra `melora_ci`, sembrando assets en varios estados | la respuesta no tiene claves fuera del contrato (prueba de forma cerrada) |
| **C1** | tarjeta 01/D01 con `fromJson` sobre la forma real y retirada del mock `serverStats` | estados a-e; ninguna cifra de mock alcanzable |
| **S2** | 0069 + `GET /admin/status/lastfm-cache` | `loved`/`profile` nunca salen por separado; tabla vacía → `measured_at: null`; oyente → `403` |
| **I2** | **batería de integración completa** (por la migración) + integración de S2 | — |
| **C2** | Storage 03/D03 + subtítulo de la fila 02 | bloques independientes (falla el disco y la caché se pinta) |
| **S3** | `GET /admin/providers` (consultas del §3) | `not_found` no es último fallo; `transient` tampoco; freno vencido → `brake: null`; ninguna respuesta contiene `failure_reason` ni ids (aserto sobre el JSON) |
| **I3** | integración de S3 sembrando jobs, importaciones, freno, puerta y vínculos | — |
| **C3** | Providers 04/D04 con el chip del §3.4 (tabla de verdad en pruebas unitarias) y «Test» deshabilitado | estados a-k |
| **S4** | limitador + Test de YouTube Music y Spotify con adaptadores falsos | freno → `not_run`, **sin llamada** (el falso lo comprueba); segundo Test en < 60 s → `429`; timeout → `failed`; ninguna escritura en base (contador de sentencias o rol de solo lectura en la prueba) |
| **S5** | Test de Last.fm con la puerta | parada → no llama; 10/29 → escriben la puerta (si Q1 = a); éxito → no limpia paradas; el token no aparece en la respuesta ni en el log (`caplog`) |
| **I4** | integración de S4+S5 con proveedores falsos a nivel HTTP | — |
| **C4** | Test 05/D05 | ≤ 100 ms a «Testing…»; cuenta atrás del `429`; anuncio accesible |
| **C5** | Server settings 06/D06 + 07/D07 sobre los contratos existentes | flujo de reautenticación; el `422` conserva el valor; diario en alarma |
| **C6** | quitar las filas de calidad y los mocks restantes de admin | no queda ningún uso de `mock_admin.dart` para estas pantallas |

### 5.2 Criterios del banco (emulador contra el banco 8001)

**Se escribe solo en la base del banco, nunca en `melora`.** Cada criterio dice cómo se induce:

1. **Oyente:**
   - Ve la tarjeta con cifras reales (comparar con `COUNT` en base).
   - No ve el hub.
   - `curl` a `/admin/providers` con su token devuelve `403`.
2. **Admin, Storage:** libre/total coincide con `df` del volumen del contenedor. La caché de Last.fm muestra `measured_at`
   y los topes. El estado «sin medir» se induce con `DELETE FROM lastfm_cache_usage` antes del pase horario.
3. **Providers, todo bien:** tres filas en Working/Configured.
4. **Freno:** `UPDATE acquisition_scheduler SET brake_level=1, brake_until=now()+interval '10 min',
   brake_reason='rate_limited'`.
   - Al releer: «Slowed down».
   - El Test da «Not run».
   - Después se restaura con `brake_level=0, brake_until=NULL, brake_reason=NULL`.
5. **Requires update:** se pone `failure_class='upstream_changed'` y estado fallido en un job sembrado, con fecha
   posterior al último éxito `[A VERIFICAR columnas]`. Lo mismo para Spotify con un `playlist_import` en
   `provider_changed`.
6. **Last.fm suspendida:** `UPDATE lastfm_instance_state SET stop_reason='suspended', stopped_at=now()`.
   - Se ve «Suspended».
   - El Test da «Not run».
   - Se limpia con `melora lastfm clear-stop`.
7. **Last.fm sin configurar:** se arranca `api`+`worker` del banco sin las dos variables `[A VERIFICAR que el compose del
   banco lo permite con un override]`. Se ve «Not configured» con la instrucción, y la caché dice «Last.fm isn't
   configured».
8. **Vínculo en `auth_error`:** `UPDATE lastfm_link SET status='auth_error'` en un usuario de prueba. Se ve «1 account
   needs to reconnect», sin nombre.
9. **Test real:**
   - YouTube Music y Spotify dan «Working · n ms».
   - Last.fm con clave válida da «Working».
   - Un segundo Test inmediato muestra la cuenta atrás.
10. **Retención:** cambiarla pide reautenticación, el valor nuevo se ve en la fila y aparece en el registro de
    auditoría (pantalla de M24a). Un valor bajo el mínimo da error en el campo.
11. **Calidad:** las filas «Minimum quality» y «Download quality» ya no existen.

**No verificables en el banco** (solo en pruebas): disco no medible (`503` / `disk: null`), diario de seguridad en
alarma y `timeout` del Test. Se dice así en el paquete, no se finge.

---

## 6. Preguntas abiertas para el owner

Para la administración de la instancia, la referencia son apps autoalojadas (Spotify no tiene servidor propio). Lo que
digo de ellas **no está verificado en esta sesión**:
- Jellyfin muestra nombre y versión del servidor en el panel y tiene tareas programadas manuales.
- Navidrome no tiene comprobación de proveedores.

Hay que contrastarlo y guardar los enlaces antes de citarlo como estándar.

**Q1 · ¿El Test de Last.fm escribe en la puerta si ve 10, 13, 26 o 29?**
- (a) **Recomendada.** Sí, como cualquier llamada (ADR-0034). Un éxito no levanta paradas.
- (b) No escribe nada: solo informa. Deja la puerta desfasada respecto a lo que el admin acaba de ver.

**Q2 · Permiso del Test.**
- (a) **Recomendada.** `server.maintenance.run`: es una acción, no una lectura, y llama hacia fuera
  `[A VERIFICAR que hoy no tiene un significado incompatible]`.
- (b) `server.status.read`: quien ve el estado puede comprobarlo.
- (c) `providers.credentials.manage`: el nombre no encaja, porque aquí no hay credenciales.

**Q3 · ¿Se guarda el resultado del último Test?**
- (a) **Recomendada.** No. «Last checked» es de la sesión del cliente, y no hay migración.
- (b) Sí, en una tabla `provider_check` (otra migración), para que lo vean otros admins.

**Q4 · ¿Se audita el Test?**
- (a) **Recomendada.** No: log estructurado y límite de 60 s.
- (b) Sí, con la acción `provider.test`.

**Q5 · Versión «v1.6» (B03).**
- (a) **Recomendada.** No se muestra en M24b.
- (b) Mostrar `api_version`, que es la versión del contrato y no la del producto.
- (c) Exponer una versión de producto nueva en el handshake.

**Q6 · Qué clases cuentan como fallo del proveedor.**
- (a) **Recomendada.** Las del §3: sin `transient` ni `unavailable` sueltos.
- (b) Incluir `transient`. Daría más falsos «Having problems» por cortes de red locales.

**Q7 · «Simultaneous downloads» de Settings de usuario (B21).**
- (a) **Recomendada.** Quitarla en C6. Spotify no tiene nada equivalente, y el ajuste real es de instancia (M24c-3).
- (b) Dejarla solo para admin, como enlace a la cola.

**Q8 · Relectura de Providers.**
- (a) **Recomendada.** Cada 30 s mientras está visible.
- (b) Solo al abrir y al refrescar a mano.

---

## 7. Riesgos

- **El Test de YouTube Music no prueba la descarga.**
  - Un «Working» con descargas fallando es posible, por ejemplo con la búsqueda bien y la extracción bloqueada por
    `bot_check`.
  - Lo mitiga que el freno y el último fallo salen en la misma fila.
  - El texto del resultado debe decir «Search is working», no «YouTube Music is working» [PROPIO].
- **Playlist fija de Spotify:** si Spotify la retira, el Test falla sin que el import esté roto. Mitigación: constante
  con comentario y pregunta de mantenimiento en `improvements.md`.
- **Recuentos para todos:** con muy pocos usuarios, que la cifra suba al abrir puede insinuar actividad de otro. Se
  acepta (D-357.3), y la falta de tiempo real lo atenúa.
- **Coste de los `COUNT DISTINCT`** en cada apertura del perfil. Con ~10⁴ pistas es despreciable `[A VERIFICAR el plan
  con EXPLAIN en melora_ci]`. Si no, una caché de 60 s en proceso.

---

## Anexo A · Borrador de ADR (no aplicado; número a asignar, siguiente libre 0042)

**Estado de proveedores y comprobación bajo demanda (M24b).**

Contexto:
- Las credenciales de Last.fm siguen en el entorno (D-357.2), y YouTube Music y Spotify no tienen credenciales.
- El admin necesita saber si una integración funciona sin leer logs.

Decisión:
1. El estado sale de datos ya existentes (freno, fallos clasificados, puerta de Last.fm, vínculos en `auth_error`),
   sin sondeo periódico (D-358.1).
2. «Test» bajo demanda:
   - una llamada mínima de lectura por proveedor;
   - límite de 1 cada 60 s por proveedor en la instancia;
   - respeta freno y puerta;
   - el de Last.fm registra en la puerta como cualquier llamada (si Q1 = a).
3. No se prueba la extracción de audio de YouTube.

Consecuencias:
- Sin migración de esquema; solo grants de lectura (0069).
- Enmienda de la decisión de M16 Q4: los recuentos y el disco de la instancia los ve cualquier sesión, por
  `/api/v1/server/stats` (D-357.3). `/admin/status/storage` sigue siendo de admin.
