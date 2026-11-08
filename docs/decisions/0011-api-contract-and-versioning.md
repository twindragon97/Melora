# ADR-0011: Contrato de API, versionado y compatibilidad cliente/servidor

- Status: Accepted
- Date: 2026-09-12
- **Enmienda de M23c (2026-11-05, ADR-0038, D-323):** §4b. `POST /me/mixes/{id}/save` guarda su `Idempotency-Key` en la propia playlist, no en una tabla genérica.
- **Enmienda de M27 (2026-10-25), al final del documento:** §7 (forma del objeto `artwork` sin `width`/`height`, `POST /media/tickets` con `kind: "artwork"`, `artwork_profiles` en `/api/v1/server`) y **§8 (el cuerpo `track` pasa a depender del solicitante, porque lleva un ticket por sesión)**. Fuente: `docs/specifications/m27-artwork.md` §2 y §4, aprobada en **D-248**, con **D-245**, **D-246** y **D-247**.
- **Revisión 2026-09-16 (D-88, D-89):** bloqueo de login por `credential_reset_required` sin revelar el estado antes de validar la contraseña, forma de los endpoints de reset autorizado, y ausencia de sesiones tras una restauración.
- **Revisión 2026-09-15 (D-87, nomenclatura):** el campo de permisos del usuario en `/me/bootstrap` pasa a llamarse **`permissions[]`** y su versión **`permissions_version`**. `server_features[]` sigue siendo la única taxonomía de funciones de instancia, y no existe ninguna lista `features[]` paralela.
- **Revisión 2026-09-15 (alineación con ADR-0005):** el estado de job `requested` se proyecta como **`matching`** y no como `queued`. ADR-0005 es el dueño de la máquina de estados del job y lo proyecta así: una solicitud recién admitida todavía no ha resuelto candidatos y puede acabar en `needs_pick`, así que mostrarla como en cola sería prematuro.
- **Revisión 2026-09-15:** incorpora **D-83** y **D-84**. **D-83 (el estado global de adquisición no es visible para quien no lo pidió):** **corregido** en tres puntos donde el contrato filtraba actividad ajena. (1) El recurso compartido `track` exponía `availability = acquiring`, lo que revelaba a cualquier usuario que había un job en curso; la proyección compartida pasa a derivarse **solo de assets, nunca de jobs** (`metadata_only` | `available` | `unavailable`) y el estado en vuelo viaja únicamente en los campos privados hermanos del solicitante y en los tipos administrativos con `downloads.queue.read` (§8). (2) En la tabla del §10.2, `downloading` no exigía solicitud propia y chocaba con la fila `not_available`; ahora `matching`, `queued` y `downloading` **exigen solicitud propia activa** y la precedencia queda escrita: **sin solicitud propia y sin audio ⇒ `not_available`**. (3) `TrackListDownloadSummary` se calcula sobre la **proyección enmascarada** del usuario, nunca sobre el estado global de los jobs (§10.5). Se cierra el residuo 13. **D-84:** el campo público del handshake se llama **`server_features[]`**; sustituye **solo el nombre** del campo que D-73 llamó `capabilities[]`, y nada más de D-73 cambia. `capabilities` queda reservado a los permisos del usuario autenticado (D-77) en `/me/bootstrap`, y la lista `features[]` de bootstrap y de "Consequences" se unifica con `server_features[]`. Secciones afectadas: §4a, §5, §6, §8, §9, §10.1, §10.2, §10.5, §10.7, "Rationale", "Consequences", "Qué queda abierto" y "Validation".
- **Revisión 2026-09-12 (b):** incorpora **D-82** (modelo común de TrackList, estado por pista y descarga masiva). Añade el **§10**, que fija la semántica de fila (`TrackListItem`), la enumeración de disponibilidad por pista con `failed ≠ needs_pick`, `playback_state` separado del estado de descarga, la separación entre disponibilidad global y pertenencia privada, el `TrackListDownloadSummary`, las acciones derivadas de estado más permisos y los endpoints de bulk (`Download all`, `Cancel Download All`, reordenar) con su idempotencia. No cambia ninguna regla previa: reutiliza la convergencia del §4a, la honestidad de nulos del §1, la separación de tipos administrativos del §8 y las referencias de artwork del §7. Secciones afectadas: **§10 (nuevo)**, §9 (una fila de la tabla), "Rationale", "Consequences", "Qué queda abierto" y "Validation".
- **Revisión 2026-09-12:** incorpora **D-73** y **D-77**. D-73 **cierra** el residuo 1 de "Qué queda abierto" (cómo anunciar varias mayores) y **amplía explícitamente D-23**, cuya lista de campos del handshake estaba **cerrada**: el handshake pasa a ser **ampliable** —`api_version`, `minimum_client_version`, `capabilities[]` y, si resulta útil, `supported_api_versions[]`— **sin** obligar a servir varias mayores simultáneas mientras no existan. D-77 fija **SemVer** para las versiones de MeloraClient y de la API y confirma que el contrato HTTP sigue bajo **`/api/v1`**. Secciones afectadas: §5, §6, "Qué queda abierto" y "Validation". *(Nota 2026-09-15: el campo `capabilities[]` del handshake se llama `server_features[]` desde D-84.)*
- Cierra: **UI-Q29** (versionado cliente/servidor) y el residuo 3 de ADR-0003 §"Qué queda abierto" ("contrato de API y versionado, sin ADR asignado"). Fija además la forma con la que el contrato expresa ADR-0001, ADR-0005, ADR-0006 y ADR-0007.
- Decisiones vinculantes que lo condicionan: **D-03** (pool global frente a estado privado), **D-05/D-24** (permisos validados en cada petición; nunca confiar en un `role` del cliente), **D-08** (discografía completa con disponibilidad), **D-09** (peticiones de descarga **idempotentes** y deduplicadas), **D-13/D-14/D-49** (personalización condicionada y estado "warming up"), **D-23** (handshake público mínimo con `api_version` y `minimum_client_version`, más rate limiting), **ampliado por D-73** (handshake ampliable), **D-25** (autenticación siempre; lista cerrada de endpoints públicos), **D-26/D-28** (tokens y sesiones), **D-30/D-31** (importación de Spotify y su resumen), **D-33** (banda `high/medium/low`, nunca porcentaje), **D-34/D-35** (visibilidad y control de la cola), **D-37** (datos honestos; sin métricas inventadas), **D-38** (metadatos sí, artwork sí, audio no, liked true), **D-39** (formato original), **D-41** (el JSON lleva **referencia, nunca bytes**), **D-45** (atribución solo administrativa), **D-46/D-47** (nada social), **D-48** (TLS), **D-54** (Python 3.12+), **D-55** (PostgreSQL), **D-77** (nombres de capability estables y semánticos; SemVer para cliente y API), **D-82** (semántica común de TrackList, estado por pista, `PlaybackState` separado, resumen agregado y bulk idempotente; §10), **D-83** (el estado global de adquisición se enmascara para quien no lo pidió; `available` visible para todos; estado global y atribución solo para administradores con permiso de descargas; §8, §10.2, §10.5), **D-84** (`server_features[]` en el handshake; §5), **precisada por D-87** (`server_features[]` ≠ `permissions[]`: el campo de permisos del usuario autenticado es `permissions[]`).
- Depende de: ADR-0001 (identidad, variantes, disponibilidad), ADR-0002 (taxonomía de errores de proveedor), ADR-0003 (módulos y fronteras), ADR-0004 (persistencia), ADR-0005 (jobs), ADR-0006 (autenticación, capabilities, tickets de media, endpoints públicos), ADR-0007 (artwork). Coordina con: ADR-0008 (streaming), ADR-0009 (tiempo real), ADR-0010 (runtime y framework).
- **Nota de numeración (D-62):** 0008 Streaming · 0009 Realtime · 0010 Runtime y framework · 0011 API Contract · 0012 Last.fm · 0013 Licensing. Las referencias de ADR-0003 y ADR-0004 a otros números deben leerse con esta corrección. **ADR-0014** es Personalization and Mix Generation (D-81).

## Context

ADR-0003 definió trece módulos y once fronteras, pero dejó sin decidir **cómo se ve todo eso desde fuera**. Sin contrato, tres invariantes del owner quedan a merced de la implementación:

- La atribución de descargas no debe llegar a clientes no administradores (D-45), y "omitirla en tiempo de ejecución" es exactamente el tipo de garantía que se rompe con un `SELECT *` mal puesto.
- La separación entre catálogo compartido y estado privado (D-03) tiene que ser visible en la forma de las respuestas, no solo en el esquema de base de datos.
- La petición de descarga debe ser idempotente (D-09) de una manera que el cliente pueda usar sin coordinación.

Además hay un problema operativo específico del self-hosting: **cliente y servidor se actualizan por separado y por gente distinta**. Un usuario puede actualizar la app desde una tienda mientras su servidor lleva meses sin tocarse, o al revés. D-23 ya previó el problema exponiendo `api_version` y `minimum_client_version` sin autenticación, pero nadie ha definido qué significan ni qué pasa en cada combinación. Eso es UI-Q29 y sigue abierto.

**Añadido por D-82:** la UI real de las listas de canciones impone una cuarta invariante de contrato. Una misma lista mezcla pistas en estados distintos y la cabecera muestra un resumen agregado; si cada pantalla define su propia forma de fila y su propio motor de descarga masiva, esa semántica se duplica seis veces y diverge. El contrato tiene que ofrecer **una sola forma de fila y un solo mecanismo de bulk** para playlist, álbum, mix, liked songs, lista de artista y resultados de búsqueda (§10).

## Options considered

### A. Estilo del contrato

1. **GraphQL.** Rechazada: un único cliente conocido y un backend modular no necesitan consultas arbitrarias; a cambio complica la autorización (hay que evaluarla por campo para que un resolver no cruce la frontera 3 de ADR-0003), el rate limiting (el coste de una consulta no se conoce a priori), el caché HTTP y los bytes (los binarios saldrían igualmente por HTTP). Añade un runtime y una superficie de ataque sin resolver ningún problema que exista.
2. **gRPC / protobuf.** Rechazada: el cliente es Flutter y lo soportaría, pero el sistema se autohospeda tras proxies domésticos y se depura con herramientas HTTP corrientes; el binario dificulta el diagnóstico del self-hoster, complica el streaming por `Range` de ADR-0008 y obliga a un pipeline de generación de código en las dos partes. Ningún requisito de latencia o de tamaño lo justifica.
3. **RPC sobre POST-JSON** (un endpoint, un método por cuerpo). Rechazada: pierde gratis semántica HTTP que aquí sí se usa (caché privada, `Range`, `ETag`, códigos de estado, `Retry-After`) y confunde lecturas con mutaciones en logs y en rate limiting.
4. **Elegida: REST sobre JSON**, orientada a recursos, con un conjunto **pequeño y explícito** de endpoints de acción para las operaciones que no son recursos (`ensurePlayable`, reautenticación, transferencia de Owner, confirmación de importación).

### B. Versionado

1. **Sin versión** ("evoluciona siempre de forma compatible"). Rechazada: con actualizaciones desacopladas es una promesa que nadie puede mantener, y el fallo se manifiesta como datos raros en la UI, no como un error claro.
2. **Versión por cabecera `Accept`** (`application/vnd.melora.v2+json`). Rechazada: invisible en logs y en una URL que el self-hoster pueda probar con curl; más difícil de enrutar en un proxy; mayor probabilidad de que un intermediario la pierda.
3. **Versión por recurso o por endpoint.** Rechazada: N versiones vivas que nadie puede razonar en conjunto.
4. **Elegida: una única versión mayor en la ruta** (`/api/v1/...`), evolución **solo aditiva** dentro de una mayor, y negociación de funciones por **descubrimiento de capacidades**, no por comparar números de versión.

### C. Forma de la fila de lista y de la descarga masiva (D-82)

1. **Un tipo de fila por pantalla** (`PlaylistTrackRow`, `AlbumTrackRow`, `SearchResultRow`…) y un endpoint de "descargar todo" por pantalla. Rechazada por D-82 de forma explícita: multiplica la lógica de estado por seis, garantiza que las pantallas diverjan y obliga al cliente a reimplementar el mapeo estado → acciones en cada una.
2. **Un job monolítico por lista** ("descarga de la playlist X") con su propio progreso. Rechazada: rompe la deduplicación de jobs compartidos de ADR-0005, impide que una pista con `needs_pick` no bloquee al resto y haría que dos listas con la misma pista la descargaran dos veces.
3. **Elegida: un solo tipo de fila (`TrackListItem`) y un solo mecanismo de bulk** (`BulkDownloadRequest` → N solicitudes → jobs compartidos), reutilizados por cualquier TrackList compatible. La diferencia entre pantallas es de presentación, no de contrato.

## Decision

### 1. Forma y convenciones

- **Base:** `/api/v{major}/`. Todo bajo TLS según D-48.
- **Recursos en plural y en `kebab-case`** cuando haga falta separar palabras: `/tracks`, `/albums`, `/artists`, `/playlists`, `/me/downloads`, `/admin/downloads`, `/needs-your-pick`. El espacio `/me/…` contiene **todo lo privado del solicitante** (D-03): biblioteca, playlists, historial, descargas propias, cuentas vinculadas, sesiones, preferencias. El espacio `/admin/…` contiene lo que exige capabilities administrativas.
- **Acciones** (lo que no es un recurso): sub-recurso en `POST`, nunca un verbo suelto en la raíz: `POST /me/downloads` (pedir), `POST /me/downloads/{job_id}/cancel`, `POST /auth/reauth`, `POST /admin/owner-transfer`, `POST /me/imports/{import_id}/confirm`.
- **Métodos:** `GET` sin efectos, `POST` crea o ejecuta acción, `PUT` reemplaza, `PATCH` con **JSON Merge Patch** (RFC 7386) para actualizaciones parciales, `DELETE` elimina. `PUT`/`DELETE` son idempotentes por definición.
- **JSON:** campos en `snake_case`; identificadores **UUID opacos** generados por Melora (nunca identificadores de proveedor como clave primaria del contrato, ADR-0001 §2); fechas RFC 3339 en UTC; duraciones con sufijo de unidad (`duration_ms`, `eta_s`); tamaños en bytes con sufijo (`byte_size`).
- **Enumeraciones:** cadenas `snake_case`, cerradas y documentadas. **Regla de compatibilidad hacia delante: el cliente debe tolerar valores y campos desconocidos sin fallar**, mapeándolos a un cubo `unknown` con un comportamiento seguro definido. Sin esta regla, la evolución aditiva del §5 no sirve de nada.
- **Nulos con significado (D-37):** cuando un dato no se conoce se devuelve `null`, jamás un valor inventado ni un cero. Esto aplica literalmente a `percent`, `eta_s`, `bytes_total` y `speed_bps` de una descarga sin `Content-Length` (ADR-0005 §11).
- **Cabeceras de petición:** `Authorization: Bearer` (ADR-0006 §5) y `X-Melora-Client: melora-flutter/<version> (<platform>)`, obligatoria y tolerante: si falta o no se puede interpretar, la petición se atiende pero se registra como cliente desconocido y **no** obtiene ninguna concesión de compatibilidad. `<version>` es **SemVer** (D-77, §5).
- **Cabeceras de respuesta:** `X-Request-Id` siempre (correlación con logs y con `problem+json`), `Cache-Control: private` por defecto, `RateLimit-Limit` / `RateLimit-Remaining` / `RateLimit-Reset` en endpoints limitados, `Retry-After` en `429` y `503`.
- **Concurrencia optimista** donde hay edición multi-dispositivo: las playlists llevan `revision` y admiten `If-Match` con su `ETag`. Un reordenado manual (D-10) que compite con una resincronización de importación (D-31) falla con `409` en vez de perder la edición. Qué escrituras exigen `If-Match`: ADR-0023 §2.

### 2. Errores

**`application/problem+json` (RFC 9457)** en toda respuesta ≥ 400:

```
{ "type": "about:blank", "title": "...", "status": 403, "detail": "...",
  "code": "forbidden.capability_missing", "request_id": "...",
  "retry_after_s": null, "errors": [ { "field": "...", "code": "..." } ] }
```

- **`code` es el contrato**, no `detail`. Es una cadena estable; el cliente decide la UI y **localiza el texto** a partir de ella. `detail` es texto neutro para diagnóstico y logs, no para mostrar tal cual.
- **Catálogo mapeado desde la taxonomía de ADR-0002** para todo lo que venga de un proveedor: `upstream_changed` (severidad alta, siempre observable, D-40), `rate_limited`, `not_found`, `forbidden`, `not_linked`, `unavailable`, `transient`. **Prohibido el fallo silencioso** y prohibido devolver un 200 con un cuerpo que en realidad es un error.
- **No filtrar existencia:** cuando el actor no puede siquiera saber que el objetivo existe (reglas de objetivo de ADR-0006 §2), se responde `404`, no `403`. Cuando sí puede saberlo pero le falta la capability, `403` con motivo estable.
- **Nunca secretos** en `detail`, `errors` ni `title` (ADR-0006 §10). El filtro de redacción del módulo Platform se aplica también a la serialización de errores.
- Códigos usados: `400` validación, `401` sin sesión o token inválido, `403` capability o regla de objetivo, `404`, `409` conflicto (incluida idempotencia incompatible y `If-Match`), `410` recurso caducado (ticket, invitación, pick), `413`, `422` semántica, `426` cliente demasiado antiguo (§5), `429`, `503` con `Retry-After`.

### 3. Paginación, filtrado y ordenación

- **Paginación por cursor opaco**: `?limit=&cursor=` → `{ "items": [...], "next_cursor": null | "..." }`. El cursor codifica la clave de orden y el id de desempate; es opaco y el cliente no lo interpreta. Se elige frente a `offset` porque todas las listas relevantes (cola de descargas, historial, biblioteca) mutan mientras se paginan y el offset duplica o salta filas.
- **Sin totales globales por defecto.** Se devuelve `total` solo cuando es barato **y** el ámbito es del propio usuario (número de pistas de su playlist). Nunca un total del catálogo o de la instancia sin sesión: D-23 prohíbe exponer estadísticas, y D-03 ya advirtió que el "Albums 186" del prototipo no aplica a la biblioteca privada.
- **Filtros y orden en lista blanca**: `?sort=added_at:desc` con un conjunto cerrado de campos por endpoint. No existe lenguaje de consulta libre; un filtro arbitrario es un coste de base de datos arbitrario.
- Límite por defecto 50, máximo 200.

### 4. Idempotencia (D-09)

Dos mecanismos, y la distinción importa:

**a) Convergencia de dominio (la que exige D-09).** `POST /api/v1/me/downloads` con `{ track_id, variant_key, origin }` **es idempotente por naturaleza**, sin ninguna cabecera: la clave de convergencia es `(track_id, variant_key)` (ADR-0001 §8, ADR-0005 §3), garantizada por un índice único parcial. Respuestas:

| Situación | Código | Cuerpo |
|---|---|---|
| Ya está en la pool | `200` | `{ "result": "already_in_pool", "track": {...} }` — sin job |
| Job activo existente (propio o de otro) | `200` | `{ "result": "joined", "download": {...} }` — **el mismo `job_id`**, con su progreso (D-09), **sin revelar que hay otros solicitantes** (D-34) |
| Job creado | `201` | `{ "result": "created", "download": {...} }` |
| Sin `downloads.request` | `403` | `code: forbidden.capability_missing` (D-35) — jamás un job silencioso |

Repetir la llamada N veces no crea filas ni duplica atribución. Esto es lo que hace que el reintento tras un corte de red sea seguro sin coordinación del cliente.

**Relación con D-83.** Antes de esta llamada, un usuario sin solicitud propia ve la pista como `not_available` aunque exista un job global activo (§8, §10.2). Al pedirla se **añade como solicitante del job existente** (`joined`, mismo `job_id`, sin job nuevo) y **a partir de ese momento** ve su estado y su progreso. Es la única revelación que D-83 acepta, y no incluye ni quién ni cuántos esperan la pista.

**b) `Idempotency-Key` para lo que no converge solo.** Cabecera obligatoria en `POST` que crean entidades nuevas sin clave natural: crear playlist, confirmar importación (D-31, porque reenviarla duplicaría una playlist de 500 pistas), crear invitación. El servidor guarda `(user_id, endpoint, key) → respuesta` con TTL 24 h; repetir con el mismo cuerpo devuelve la respuesta guardada, y repetir la misma clave con **otro** cuerpo devuelve `409 conflict.idempotency_key_reused`. Aplazado para playlists en M9: ADR-0023 §4.

### 5. Versionado y compatibilidad cliente/servidor (UI-Q29, D-73, D-77, D-84)

**Mayor única en la ruta.** `v1` es la versión inicial y, conforme a D-77, **el contrato HTTP sigue bajo `/api/v1`**. Una instancia puede servir dos mayores durante una migración, pero **no está obligada a hacerlo mientras solo exista una** (D-73).

**Esquema de numeración: SemVer (D-77).** Cierra el residuo 4 de este ADR en su parte de esquema:

- **MeloraClient** se versiona con **SemVer** (`MAJOR.MINOR.PATCH`), y ese es el valor que viaja en `X-Melora-Client` y el que se compara con `minimum_client_version`. La comparación es **SemVer**, no lexicográfica.
- **La API** se versiona también con SemVer a efectos de documentación y de release notes; en la **ruta** solo aparece la **mayor** (`/api/v1`), porque las minor y patch son aditivas por definición y no cambian la URL.
- `minimum_client_version` es una versión SemVer completa. Quién la fija en cada release sigue siendo residuo (proceso, no formato).

**Dentro de una mayor, solo cambios aditivos:** nuevos endpoints, nuevos campos opcionales, nuevos parámetros opcionales, nuevos valores de enumeración, nuevos tipos de evento. **Prohibido** dentro de una mayor: eliminar o renombrar campos, cambiar tipos, estrechar validaciones, cambiar el significado de un valor existente o convertir un campo opcional en obligatorio. Cualquiera de esas cosas exige una mayor nueva. En SemVer: lo aditivo es **minor**, lo incompatible es **major** y obliga a `/api/v2`.

**Handshake ampliable (D-73).** El handshake público `GET /api/v1/server` deja de ser una lista **cerrada** de campos y pasa a ser **un objeto ampliable de forma aditiva**, con la misma regla de tolerancia del §1: el cliente ignora lo que no entiende.

| Campo del handshake | Obligatorio en v1 | Responde a |
|---|---|---|
| `product_id` | sí | Si esto es un servidor Melora |
| `api_version` | sí | Qué mayor habla **hoy** este servidor (la que debe usar el cliente) |
| `minimum_client_version` | sí | Qué versión de MeloraClient acepta este servidor (SemVer) |
| `server_name` | opcional | Nombre visible de la instancia |
| `authentication_required` | sí | Siempre `true` en v1 (D-25) |
| `server_features[]` | sí, aunque sea vacío | Qué funciones opcionales **de servidor** (no permisos de usuario) anuncia esta instancia **antes** de autenticarse: por ejemplo `invitations.preview`, `lastfm.callback`. Es una lista de cadenas estables. **D-84 fija este nombre y sustituye al `capabilities[]` que D-73 dio al campo**; no tiene relación con las `capabilities` de usuario, que siguen siendo autenticadas |
| `supported_api_versions[]` | **opcional** | Conjunto de mayores servidas simultáneamente. **No se implementa mientras solo exista `v1`**; cuando aparezca una segunda mayor, el servidor lo publica y el cliente, si lo encuentra, lo prefiere sobre `api_version` |

Reglas que hacen que esto sea ampliable sin complicar v1:

1. **El cliente debe ignorar campos desconocidos del handshake.** Sin esta regla, cualquier campo futuro sería un cambio incompatible.
2. **`api_version` no desaparece nunca.** Un cliente que solo entienda `api_version` seguirá funcionando aunque exista `supported_api_versions[]`; la regla de lectura es: si hay `supported_api_versions[]`, elige de ahí la mayor más alta que el cliente soporte; si no lo hay, usa `api_version`.
3. **`server_features[]` es un conjunto abierto de cadenas estables y semánticas**, no un mapa de banderas booleanas ni un espejo de la UI. Vacío significa "nada opcional anunciado", no error.
4. **Nada de estadísticas ni de datos del catálogo** en ninguno de estos campos (D-23 se mantiene íntegro en lo que importa: la superficie pública no revela contenido ni actividad).

**Esto amplía D-23 de forma explícita.** D-23 fijó un handshake público con un conjunto de campos **cerrado** (`product_id`, `api_version`, `minimum_client_version`, `server_name`, `authentication_required`). **D-73 sustituye esa clausura** por un objeto ampliable con `server_features[]` (nombre fijado por D-84) y, opcionalmente, `supported_api_versions[]`. Lo que **no** cambia de D-23: el handshake sigue siendo el único punto que describe al servidor sin sesión y sigue prohibido exponer estadísticas.

**Matriz de compatibilidad:**

| Caso | Detección | Comportamiento |
|---|---|---|
| **Cliente viejo ↔ servidor nuevo, misma mayor** | El cliente lee el handshake antes de cualquier otra cosa | Funciona. Lo garantiza la regla aditiva más la tolerancia a campos y enumeraciones desconocidos del §1. Las funciones nuevas simplemente no aparecen |
| **Cliente por debajo de `minimum_client_version`** | Handshake (comparación SemVer), más `X-Melora-Client` en cada petición | El servidor responde **`426 Upgrade Required`** con `code: client.too_old` en todo salvo el handshake y el liveness. El cliente muestra una pantalla bloqueante de actualización con la versión mínima. Nunca se degrada en silencio |
| **Cliente nuevo ↔ servidor viejo, misma mayor** | Handshake + `GET /api/v1/me/bootstrap` | Funciona en modo reducido. El cliente **no adivina por número de versión**: pregunta por `server_features[]` y oculta o deshabilita lo que el servidor no declare, con un aviso explícito de "esta función requiere actualizar tu servidor" cuando el usuario la busque |
| **Cliente nuevo ↔ servidor con una mayor inferior a la mínima que el cliente soporta** | `api_version`, o `supported_api_versions[]` si existe | El cliente **se niega a continuar** y pide actualizar el servidor. Intentar hablar una mayor que no se entiende produce datos incorrectos, que es peor que un error claro |
| **Servidor que sirve dos mayores durante una migración** | `supported_api_versions[]` | El cliente elige la mayor más alta que ambos soportan. Escenario **previsto pero no implementado** mientras solo exista `v1` (D-73) |
| **Cliente que pide una mayor que el servidor no sirve** | Ruta inexistente | `404` con `code: api.version_unsupported` y el `api_version` soportado en `detail` |

**Descubrimiento de capacidades, no comparación de versiones.** `GET /api/v1/me/bootstrap` (autenticado) devuelve, en una sola llamada, lo que el cliente necesita para dibujarse entero: `user`, `permissions[]` (**permisos del usuario autenticado**: los nombres de ADR-0006 §1 revisado por D-77, congelados en este contrato), `permissions_version`, `server_features[]` (**el mismo conjunto de funciones de instancia** que publica el handshake, repetido para que una resincronización no obligue a releerlo), `server_settings` visibles para ese usuario, `personalization: { state }` y `linked_accounts[]`. Este es el mecanismo real de compatibilidad: un servidor que aún no sabe importar de Spotify simplemente no lista esa función en `server_features[]`.

**Dos nombres para dos alcances, deliberadamente separados (D-84):** `server_features[]` es **pública y de la instancia** (qué funciones opcionales ofrece este servidor, sin mirar quién pregunta) y viaja en el handshake y en `/me/bootstrap`; **`permissions[]` se reserva exclusivamente a los permisos del usuario autenticado** (D-87) (qué puede hacer este actor, ADR-0006 §1, D-77) y solo viaja en respuestas autenticadas. Una no se deriva de la otra: que la instancia anuncie una función no concede permiso para usarla, y tener un permiso no hace aparecer una función que la instancia no ofrece.

**Depreciación.** Un endpoint que va a desaparecer se marca con `Deprecation` y `Sunset` (RFC 8594) durante al menos una versión de servidor antes de retirarse. **Política de soporte:** el servidor sostiene la mayor anterior durante al menos un ciclo de versión, y el cliente sostiene la mayor actual y la anterior. Es lo mínimo que hace tolerable que el self-hoster actualice cuando le venga bien.

**Versionado del esquema de eventos:** `event_schema_version` (ADR-0009 §9) se versiona **por separado y de forma aditiva**, anunciado en `hello`. Un cambio incompatible de eventos implica mayor de API nueva.

### 6. Endpoints públicos y rate limiting (D-25, D-23, D-73)

Lista **cerrada**, heredada de ADR-0006 §11 y concretada en rutas. **Regla estructural: el router deniega por defecto**; un endpoint es autenticado salvo que esté en esta lista, y una prueba de arquitectura falla la build si aparece uno público que no esté aquí. Lo que D-73 amplía es **el contenido del handshake**, no la lista de endpoints públicos, que sigue cerrada.

| Ruta | Contenido | Límite de arranque |
|---|---|---|
| `GET /api/v1/server` | Handshake de D-23 ampliado por D-73: `product_id`, `api_version`, `minimum_client_version`, `server_name?`, `authentication_required`, `server_features[]` (D-84), `supported_api_versions[]?`. **Nada de estadísticas** | 60/min por IP |
| `POST /api/v1/auth/login` | — | 5/min por IP **y** 10/h por cuenta, con retardo progresivo |
| `POST /api/v1/auth/refresh` | Rotación (ADR-0006 §6) | 60/min por sesión |
| `POST /api/v1/auth/register` | Requiere token de invitación válido | 5/min por IP para toda petición **y** 5/h por IP para códigos no canjeables; reserva antes de Argon2 (M24a-3, D-338) |
| `POST /api/v1/invitations/preview` | `{ valid, server_name?, offered_role, inviter_display_name }` en tiempo constante. **El token va en el cuerpo, no en la URL**, para que no acabe en logs ni en historiales de proxy | 10/min por IP |
| `GET /invite/{código}` | Página HTML sin base ni JavaScript (M24a-3 S7); el código se redacta en los logs | 30/min por IP |
| `GET /reset` | Página HTML sin base, con un único script fijado por hash en la CSP, que lee el código del fragmento y limpia la barra (ADR-0039 §3, D-332.2, M24a-4 S4). `/reset/*` → 404 genérico y redactado en los logs | 30/min por IP |
| `POST /api/v1/auth/credential-reset/redeem` | Canje del reset de un admin (ADR-0039 §3, M24a-4 S2). `204` sin sesión; cualquier fallo es `400 auth.reset_invalid` | 5/min por IP para toda petición **y** 5/h para códigos no canjeables; reserva antes de Argon2 (M24a-4 S3) |
| `GET /api/v1/integrations/lastfm/callback` | ADR-0006 §12 | 20/min por IP |
| `GET /healthz` | `200` sin cuerpo | 60/min por IP |

Todo lo demás responde `401` sin sesión: biblioteca, búsqueda, reproducción, streaming, artwork, playlists, likes, recomendaciones, descargas, administración y configuración (D-25).

**Rate limiting autenticado** (no cubierto por D-23 pero necesario): límites por usuario en los endpoints que salen a la red o generan trabajo — búsqueda que consulta al proveedor, creación de descargas, **creación y reordenación de bulks (§10.8)**, importación, apertura del stream de eventos de ADR-0009. Los excesos devuelven `429` con `Retry-After`. Con varios procesos `melora-api` los contadores en memoria son aproximados, igual que en ADR-0006 §11, y se documenta.

### 7. Recursos binarios: referencias, nunca bytes (D-41)

**El JSON no transporta bytes jamás.** Todo binario es una referencia con URL propia:

```
"artwork": { "artwork_id": "...", "url": "/api/v1/media/artwork/<id>/<profile>?ticket=...",
             "width": 640, "height": 640, "expires_at": "..." }
```

| Recurso | Ruta | Autorización |
|---|---|---|
| Artwork | `GET /api/v1/media/artwork/{artwork_id}/{profile}` | MediaTicket `res=artwork` o `Authorization` (ADR-0006 §9) |
| Mosaico | `GET /api/v1/media/mosaic/{mosaic_key}` | MediaTicket `res=mosaic` |
| Audio | `GET /api/v1/media/audio/{asset_id}` | MediaTicket `res=audio`, con `Range`; detalles de transcodificación, perfiles y `206` en ADR-0008 |

- El ticket es **un recurso, un usuario, ligado a la sesión** (ADR-0006 §9): no es una URL pública ni una credencial autónoma; cerrar sesión lo invalida en menos de un segundo.
- `Cache-Control: private` siempre; `ETag` derivado del hash de contenido (ADR-0007 §1), lo que hace que el `304` sea gratis y que un cambio de imagen invalide solo lo que cambió.
- **Renovación sin recargar listas:** `POST /api/v1/media/tickets` con una lista explícita de referencias devuelve tickets nuevos para **esas** referencias. No existe, ni existirá, un ticket "para todo el artwork".
- **Por qué nunca bytes en JSON:** un base64 incrustado infla la respuesta ~33 %, impide `Range` y `206` (imprescindibles para audio y para el `seek`), anula el caché por recurso y la deduplicación de ADR-0007, y obligaría a rehacer el trabajo en cada lista. La referencia conserva todo eso y además mantiene la autorización de bytes en un solo sitio.
- El cliente **nunca** pide imágenes a YouTube Music (D-41): el contrato no expone URLs de origen a clientes no administradores.
- **Perfiles de artwork:** el conjunto de `profile` servidos es el de ADR-0007 §4 y, tras **D-78**, sus valores concretos son **parámetro de implementación**; el contrato trata `profile` como una cadena de un conjunto cerrado que el servidor publica, no como un número fijo en el cliente.
- **Toda fila de TrackList lleva su referencia de artwork**, tenga o no audio (§10.1, ADR-0007 §5 y §10.5): el artwork no depende del estado de descarga.

#### 7.1 Forma de la referencia de audio (fijada el 2026-10-12, P0 de M17)

Este apartado decía que «aquí sólo se fija la forma de la referencia» y, para
audio, **sólo daba la ruta**. La forma queda fijada ahora, antes de
implementarla, porque un contrato a medias se rellena solo y mal.

**La fila lleva el identificador, no el ticket:**

```
"audio": { "asset_id": "..." }        // o null si no hay asset reproducible
```

**Y el ticket se emite al ir a reproducir**, por `POST /api/v1/media/tickets`
con la referencia explícita.

**Actualizado el 2026-10-13 (D-126): la referencia también lleva la duración
medida.** El catálogo (`track.duration_ms`) es la del `metadata_only`, y el
audio real mide menos -- hasta 9 s menos en casos medidos. D-37 exige datos
técnicos reales, nunca prometidos, y el cliente necesita la duración **antes**
de reproducir para dibujar la barra de progreso, así que no basta con que ya
viaje en la cabecera `X-Melora-Duration-Ms` del endpoint de bytes:

```
"audio": { "asset_id": "...", "duration_ms": 208409 }   // o null si no hay asset reproducible
```

`duration_ms` es `audio_asset.duration_ms_measured` del asset referenciado, no
una copia del `duration_ms` de `track`. Igual que el `asset_id`, se trae en la
misma consulta que ya resuelve el asset reproducible
(`catalog/availability.py:load_playable_assets`), sin abrir otra.

**Por qué asimétrico con artwork, que sí lleva la URL firmada.** Los números
de este mismo ADR lo deciden: avisa de que `TrackListItem` ya engorda la
respuesta de listas largas, y un ticket de audio dura **6 h** (ADR-0006 §9.3).
Firmar uno por fila en una lista de 200 pistas significa firmar 199 tickets que
nadie usará, y además ponerles una caducidad larga. El artwork es el caso
contrario: se consume **siempre**, en el mismo scroll que devuelve la lista, y
por eso allí sí vale la pena el ticket incrustado.

**`audio: null` no sustituye a `availability`.** Son dos cosas: `availability`
dice qué puede hacer el usuario con la fila, y `audio` dice si hay bytes a los
que apuntar. El cliente dibuja acciones a partir de `available_actions[]` como
siempre (§1) y usa `audio` sólo para saber a qué `asset_id` pedir el ticket.

**Lo que esta referencia no puede llevar nunca:** nada de atribución,
solicitante, popularidad ni actividad de otros usuarios. El `asset_id` apunta
al asset **compartido** de la pool, y la frontera 3 de ADR-0003 (con D-45 y
D-47) prohíbe que de él se derive quién lo pidió o lo descargó.

#### 7.2 `POST /api/v1/media/tickets`: cuerpo y respuesta (escrito el 2026-10-12, tras M17 P2)

El §7 decía sólo «una lista explícita de referencias». La forma concreta la
fijó la implementación de M17 P2, y se escribe aquí para que deje de ser una
decisión suelta dentro de una ruta.

**Petición.** `{"items": [{"kind": "audio", "asset_id": "<uuid>", "profile":
"original"}]}` — entre 1 y 50 elementos, `profile` opcional con
`original` por defecto, y campos extra **rechazados** (`422`).

**El cuerpo no tiene campo de usuario, y no puede tenerlo.** `sub` y `sid`
salen siempre de la sesión autenticada. Un `user_id` en el cuerpo es un `422`,
no un campo ignorado: ignorarlo en silencio dejaría creer que se puede pedir
un ticket para otro.

**Respuesta `200`** con `Cache-Control: no-store` —un ticket es una
credencial, no contenido cacheable—:

```
{ "tickets":     [ {kind, asset_id, profile, ticket, expires_at, url} ],
  "unavailable": [ {kind, asset_id, profile} ] }
```

**El lote es parcial a propósito, y el cliente debe leerlo por referencia.** Un
asset retirado entretanto no tumba las otras cuarenta y nueve. Si **ninguna**
referencia es servible, la respuesta sigue siendo `200` con `tickets` vacío:
la pregunta era por referencia y se responde por referencia. El cliente nunca
puede dar por hecho que existe `tickets[0]`.

Esto **no** incumple la prohibición del §6 de «devolver un `200` con un cuerpo
que en realidad es un error». Lo que esa regla prohíbe es el fallo
**silencioso**; aquí cada referencia que no obtiene ticket aparece nombrada en
`unavailable`.

**`unavailable` no distingue «no existe» de «no disponible», y es
deliberado.** Distinguirlos convertiría el endpoint en un oráculo para
enumerar qué assets contiene la pool compartida, que es exactamente lo que la
frontera 3 de ADR-0003 (con D-45 y D-47) no quiere conceder.

**Sin limitador por minuto, y es una decisión.** El §6 pide límites en los
endpoints «que salen a la red o generan trabajo»; emitir un ticket es una
consulta y un HMAC, y el tope de 50 por petición acota el lote. No está en esa
lista y no se le añade un limitador por si acaso.

**Perfiles aceptados en v1: `original` y `high`, y nada más** (corregido el
2026-10-12 al revisar P2). La implementación aceptaba además `medium`, `low` y
`data_saver`, y eso **se contradice con D-120**: por la regla 3 de ADR-0008
§5.1 un perfil de bitrate inferior al del asset es **T2**, y D-120 saca T2 de
M17. Firmar un ticket de `low` sería prometer algo que el servidor no puede
servir, y el ticket promete lo contrario —«un ticket de `low` no sirve
`original` ni al revés» (ADR-0006 §9.5)—, así que la ruta de bytes sólo
podría elegir entre incumplir el ticket o fallar. Los tres perfiles bajos
vuelven cuando llegue la preferencia de calidad de D-72, que es lo único que
los hace pedibles. `compat_aac` queda fuera por su propio motivo: es un perfil
de T2 y además está desactivado por defecto (ADR-0008 §4.3).


### 8. Cómo se refleja ADR-0001 en el contrato

**Recurso `track`** (proyección compartida, idéntica para todos los usuarios — D-03):

`id` · `title` · `artists[] {artist_id, name, role, position}` · `album {album_id, title, artwork}` · `duration_ms` · `isrc?` · `variant { version_type, explicitness, version_label, remaster_year, is_official_audio }` · `variant_key` · `availability` · `artwork`.

- **`variant_key` es parte pública del contrato** porque es la clave de convergencia de las descargas (§4a). Es opaca para el cliente: la copia y la reenvía, no la construye. La regla dura de ADR-0001 §3 se hace visible aquí: `explicit` y `clean` son pistas distintas y nunca convergen.
- **`availability`** ∈ `metadata_only` | `available` | `unavailable`: es la **proyección compartida** de `Track.availability` (ADR-0001 §7), derivada y nunca editable. `metadata_only` es un estado **normal**, no un error.
- **La proyección compartida no expone adquisición en vuelo (D-83).** Se deriva **solo de assets, nunca de jobs**: `available` si hay un asset `available` enlazado y presente; `unavailable` si el asset enlazado está `missing` o `quarantined`; `metadata_only` en cualquier otro caso. El valor interno `acquiring` de ADR-0001 §7 **no existe en este tipo**: se colapsa en el valor que la pista tendría sin el job (`metadata_only`, o `unavailable` si su asset enlazado falta). Así el recurso sigue siendo **idéntico para todos los usuarios** y nadie puede deducir que otro está descargando la pista. `available` sí es visible para todos: que el audio exista en la pool no revela quién lo pidió (D-83).
- **Dónde viaja el estado en vuelo, y solo ahí:** (a) en los **campos privados hermanos** de `track` para quien tiene **solicitud propia activa**: `track_list_item.availability` y `download_progress` dentro de una lista (§10.2, §10.7), y el objeto `download` de `/me/downloads` y de la respuesta del §4a; (b) en `GET /admin/downloads` y en `admin.queue_changed` (ADR-0009), con `downloads.queue.read`, junto con la atribución (D-45). Ningún otro tipo, administrativo o no, lo expone. La disponibilidad de una **fila** y la del `track` son dos campos distintos en dos niveles distintos, deliberadamente.
- **`external_identities` no se expone** a clientes normales. Los `videoId` y equivalentes son internos del servidor; publicarlos invita al cliente a saltarse a Melora y contradice el espíritu de D-41 y de ADR-0002 §2.1 (el fetch lo hace siempre el servidor). Aparecen **solo** en `/admin/catalog/...` con `catalog.correct`, para la UI de rebind/merge/split de ADR-0001 §9.

**Estado privado (D-38, D-03).** El objeto compartido nunca contiene datos de usuario. La proyección personal viaja en un objeto hermano, poblado **solo** para el solicitante:

```
"track": { ...catálogo compartido... },
"user_state": { "is_liked": true, "added_at": "...", "in_library": true }
```

Así el estado D-38 —"metadatos sí, artwork sí, audio no, liked true"— se expresa exactamente como `availability: "metadata_only"` + `artwork` presente + `user_state.is_liked: true`, que es lo que la pantalla "Liked Songs" necesita para marcar la pista como pendiente de descargar. La composición la hace la capa de API llamando al API del módulo Library (ADR-0003 frontera 2), **no** con un join entre esquemas de módulos.

> **Significado de los tres campos (M10, 2026-10-18, ADR-0024 §4).**
> `user_state` es del par `(solicitante, pista)` y vale lo mismo en cualquier
> lista. `is_liked`: hay like. `added_at`: la fecha del like, o `null`; la
> fecha de alta en una playlist va en el sobre del ítem, no aquí.
> `in_library`: `is_liked` o la pista está en alguna playlist **viva** del
> solicitante. Se compone con una consulta por página.

**Matching (D-33).** Donde haya candidatos, el contrato devuelve `match: { band: "high"|"medium"|"low", reasons: [...] }`. **El score numérico no se expone nunca**, ni como porcentaje ni como decimal.

**Atribución (D-45): separación por tipo, no por filtrado.**

| Endpoint | Capability | Qué devuelve |
|---|---|---|
| `GET /api/v1/me/downloads` | ninguna especial | **Solo sus solicitudes**: estado, fase, progreso, error legible y posición en **su** cola. Sin `requested_by`, sin número de solicitantes, sin nada de lo que se pueda inferir quién más espera (D-34, D-46) ni qué se descarga para otros (D-83) |
| `GET /api/v1/admin/downloads` | `downloads.queue.read` (ADR-0006 §1, D-77) | Cola global **con** `requested_by[]` (D-45) y estado global en vuelo (D-83) |
| `GET /api/v1/admin/audit` | `audit.read` (ADR-0006 §1) | Auditoría de **solo lectura** y seudonimizada (D-85, ADR-0006 §13). Nunca permite pasar de un seudónimo al usuario, y **no existe ningún endpoint para editar ni borrar entradas** |

**Regla estructural:** son **dos tipos de respuesta distintos**, no el mismo tipo con un campo omitido en tiempo de ejecución. El campo `requested_by` **no existe** en el esquema no administrativo, de modo que un error de serialización no puede filtrarlo. Esto es la frontera 3 de ADR-0003 expresada en el contrato. Ningún endpoint de catálogo (`/tracks`, `/albums`, `/artists`) devuelve atribución ni estado en vuelo bajo ninguna forma.

**Personalización (D-14, D-49, D-74).** `GET /api/v1/me/home` devuelve siempre `personalization: { state, reason_code }` más las secciones que correspondan. El **conjunto de estados y su semántica los fija ADR-0014** (`personalizationReadiness`, D-74); este contrato solo garantiza que el estado viaja como enumeración cerrada y tolerante a valores desconocidos (§1). Mientras el estado no sea el de personalización disponible, las secciones devueltas se marcan con un origen honesto (`recent_library`, `saved_albums`, `followed_artists`, `own_history`) y **el contrato no admite mixes generados de relleno**: la lista de mixes está vacía y el cliente muestra la explicación de D-49. **No se expone ninguna métrica numérica de cobertura** (D-37, D-49).

### 9. Relación con ADR-0009: qué va por API y qué por el canal

| | API (ADR-0011) | Canal de eventos (ADR-0009) |
|---|---|---|
| Mutaciones | **Todas**, sin excepción | Ninguna. El canal es unidireccional |
| Autorización | Por petición (D-05) | Por sesión al abrir y filtrado por capability al entregar |
| Lecturas completas | Sí | No: los eventos llevan referencias y campos mínimos |
| Progreso de descarga | `GET /me/downloads` (snapshot, también en modo degradado) | `download.progress`, efímero y muestreado a 1/s |
| **Estado de una TrackList y su resumen (§10)** | `GET` de la lista, con `items[]` y `download_summary` | `download.state_changed`, `pick.pending` y `bulk_download.summary_changed` (ADR-0009 §9), con coalescencia por lista |
| Cambio de estado | Consulta | Notificación |
| Fuente de verdad | **Sí** | No |

**Dos reglas que amarran las dos piezas:**

1. **Todo estado alcanzable por un evento es alcanzable por una lectura de API.** No existe información que solo viaje por el canal.
2. **Endpoints de resincronización obligatorios**, usados tanto tras `resync_required` como en modo degradado por polling: `GET /me/bootstrap` (estado general, permisos del usuario en `permissions[]`, `server_features[]`, personalización, cuentas vinculadas), `GET /me/downloads`, `GET /me/needs-your-pick`, `GET /me/sessions`, **`GET /me/bulk-downloads` y el `GET` de la lista afectada (§10)**, y las listas de biblioteca y playlists con su `revision`.

Consecuencia deliberada: **MeloraClient funciona entero sin el canal de eventos**, solo con menos inmediatez.

### 10. Semántica común de TrackList y descarga masiva (D-82)

**Principio del contrato, no negociable:** `TrackList → BulkDownloadRequest → solicitudes por pista → jobs compartidos`. Un único mecanismo sirve para playlist, mix, álbum, liked songs, lista de pistas de artista, resultados de búsqueda y **cualquier TrackList compatible**. **El contrato no admite endpoints ni tipos de descarga masiva por pantalla.** La cadena de dominio (bulk, relaciones de solicitud, consolidación de prioridades relativas, fair scheduling) la define **ADR-0005**; aquí se fija **cómo se ve desde fuera**.

#### 10.1 `TrackListItem`: un solo tipo de fila

Toda lista de pistas devuelve `items[]` de un **único** tipo reutilizado:

```
"item": {
  "item_id": "...",                 // identidad de la fila dentro de la lista (posición estable, no el track_id)
  "position": 12,
  "track": { ...§8, catálogo compartido... },   // incluye duration_ms, artwork y track.availability (sin estado en vuelo, D-83)
  "user_state": { ...§8, privado del solicitante... },
  "availability": "queued",         // §10.2 — estado de la fila para ESTE usuario (proyección enmascarada)
  "playback_state": "idle",         // §10.3 — nunca mezclado con lo anterior
  "download_progress": null,        // §10.7 — presente solo si procede, y con nulos honestos
  "pick_ref": null,                 // referencia al pick pendiente si availability = needs_pick
  "failure": null,                  // { failure_class, reason_code } si availability = failed
  "available_actions": ["download"] // §10.6 — derivadas de estado + permisos
}
```

- **`duration` y `artwork` no son campos nuevos**: viajan dentro de `track` (§8) y la referencia de artwork sigue las reglas del §7 y de ADR-0007 §5, **exista o no el audio**.
- **Mismo tipo, distinta presentación.** Que playlist, álbum, mix, liked songs y búsqueda compartan el tipo **no** obliga a que se dibujen igual; obliga a que signifiquen lo mismo. Una pantalla puede ocultar campos, nunca reinterpretarlos.
- **Declaración de lista compatible.** Toda respuesta de lista que devuelva `items[]` de este tipo incluye un descriptor:
  `"track_list": { "kind": "playlist"|"album"|"mix"|"liked_songs"|"artist_tracks"|"search_results"|…, "id": "…"|null, "supports_bulk_download": true|false, "revision": n|null }`.
  El cliente **no codifica por pantalla** qué listas admiten `Download all`: lee `supports_bulk_download`. `kind` es una enumeración abierta por la regla aditiva del §1.

#### 10.2 `availability` de la fila: enumeración cerrada, con `failed ≠ needs_pick`

`track_list_item.availability` ∈ `not_available` · `matching` · `needs_pick` · `queued` · `downloading` · `available` · `failed`.

Es una **proyección por usuario, derivada y nunca editable**. Sus entradas son la existencia de audio en la pool (`track.availability`, §8) y **la relación del propio usuario** con la pista: su solicitud (ADR-0005 §2), su pick pendiente y su último intento. **El estado global de un job solo interviene a través de una solicitud propia activa** (D-83): el mismo estado interno se proyecta distinto según el usuario autenticado. Derivación:

| Fila | Se deriva de | Notas |
|---|---|---|
| `available` | existe `AudioAsset` reproducible (`track.availability = available`) | Visible para todos (D-83). **No** implica pertenencia a la biblioteca privada (§10.4) |
| `needs_pick` | pick pendiente **del solicitante**, de identidad o de fuente (ADR-0005 §10, D-33) | `pick_ref` apunta al pick; `band` viaja como `high/medium/low`, **nunca porcentaje** |
| `downloading` | **solicitud propia activa** sobre un job en `downloading` o `validating` | `download_progress` presente (§10.7) |
| `queued` | **solicitud propia activa** sobre un job en `queued` o `paused` | La posición que se devuelve es la de **su** cola (§8), nunca la global |
| `matching` | **solicitud propia activa** sobre un job en `requested` o `resolving` (ADR-0005 §2), o resolución de identidad **del propio usuario** sin job (D-44) | Estado transitorio y normal |
| `failed` | último intento propio terminal en error, sin asset y sin solicitud propia activa | `failure.failure_class` y `reason_code` estables (§2); **no** se reintenta solo |
| `not_available` | ninguno de los anteriores: sin audio y sin solicitud propia activa, pick propio ni fallo propio (`metadata_only`/`unavailable`). **Incluye el caso en que exista un job global activo cuyos únicos solicitantes son otros usuarios** (D-83) | Estado **normal** (D-08, D-38), no un error |

**Precedencia, evaluada en este orden y sin excepciones:**

1. Hay audio reproducible ⇒ `available`.
2. Si no, hay pick pendiente del usuario ⇒ `needs_pick`.
3. Si no, hay **solicitud propia activa** ⇒ `matching`, `queued` o `downloading` según el estado del job.
4. Si no, el último intento propio terminó en error ⇒ `failed`.
5. Si no ⇒ `not_available`. **Sin solicitud propia y sin audio ⇒ `not_available`, sea cual sea el estado global del job.**

**`failed` y `needs_pick` son valores distintos y el contrato garantiza que se pueden distinguir siempre**, porque llevan acciones distintas: `failed` → **Try again** (se intentó y falló: proveedor, red, yt-dlp, validación), `needs_pick` → **Choose version** (Melora no sabe con confianza suficiente cuál es la versión correcta). **Prohibido** colapsarlos en un único estado de error, y prohibido derivar uno del otro en el cliente.

**Alcance y privacidad (D-34, D-45, D-46, D-83).** La proyección se calcula **solo con datos del solicitante**: no revela cuántos ni quiénes más esperan esa pista, ni la atribución, **ni que la pista se esté adquiriendo para otros**. Si otro usuario pidió la pista y su job está en curso, la fila de quien no la ha pedido es **`not_available`** con acción **Download**, sin progreso, sin requesters y sin acción de cancelar. Si pulsa **Download**, la llamada del §4a devuelve `joined` sobre el mismo job y, **desde ese momento**, la fila pasa a `matching`/`queued`/`downloading` con su progreso. Cuando el job termina, `available` es visible para todos.

#### 10.3 `playback_state`: separado del estado de descarga

`playback_state` ∈ `idle` · `loading` · `playing` · `paused` · `error`. Es un **eje ortogonal**: una fila puede ser `availability: "available"` y `playback_state: "playing"` **a la vez**. **`playing` no es, ni será, un valor de `availability`**, y `paused` de reproducción no tiene nada que ver con la pausa de descarga de D-57.

Es estado de la **sesión de reproducción del dispositivo** (ADR-0008): el servidor lo rellena con lo que sepa de la sesión que consulta y, en lo que sea local al dispositivo, el cliente lo compone. El contrato fija **la enumeración y la separación**, no quién es autoritativo sobre cada valor; ese reparto es residuo (ver "Qué queda abierto" 14). **No existe control remoto entre dispositivos en v1** (D-76, ADR-0009).

#### 10.4 `available` no significa "en mi biblioteca" (D-03, D-82.3)

`availability: "available"` significa **exactamente** que el audio existe en la pool global y se puede reproducir. **No** implica guardado en biblioteca, liked, álbum guardado ni pertenencia a ninguna playlist. La pertenencia privada viaja **solo** en `user_state` (§8: `is_liked`, `in_library`, `added_at`), que es un objeto hermano y separado. Las cuatro combinaciones son legales y ninguna es un error:

| | `user_state.in_library = false` | `user_state.in_library = true` |
|---|---|---|
| `availability = available` | audio en la pool que este usuario no ha guardado | caso típico de biblioteca descargada |
| `availability ≠ available` | resultado de búsqueda o discografía (D-08) | **D-38 literal**: metadatos sí, artwork sí, audio no, liked true |

**Regla estructural:** ningún endpoint deriva pertenencia privada de disponibilidad global ni al revés. Son dos campos en dos objetos distintos, compuestos por la capa de API (frontera 2 de ADR-0003).

#### 10.5 `TrackListDownloadSummary`

Toda lista compatible devuelve, junto a `items[]`, un resumen **derivado de los estados individuales** y calculado **sobre la lista entera, no sobre la página** (§3):

```
"download_summary": { "total": 12, "available": 4, "downloading": 1, "queued": 1,
                      "needs_pick": 1, "failed": 1, "cancelled": 0 }
```

- **Se calcula sobre la proyección enmascarada del usuario autenticado (D-83):** es la agregación de `track_list_item.availability` de cada ítem **tal como la ve ese usuario** (§10.2), **nunca** del estado global de los jobs ni del valor interno de ADR-0001 §7. Una pista que solo se descarga para otros cuenta como no disponible y **no suma** en `downloading` ni en `queued`; si lo hiciera, el contador filtraría actividad ajena aunque cada fila estuviera bien enmascarada.
- Los contadores usan **las mismas claves** que los valores de §10.2, más `cancelled`, que cuenta los ítems cuya solicitud en el bulk vigente fue cancelada (y que, por tanto, vuelven a mostrarse como `not_available`, aunque el job siga en curso para otros).
- `matching` no tiene contador propio en v1 porque ninguna pantalla lo pide; es aditivo si algún día hace falta (§5).
- **La UI muestra solo una parte** ("4 On your server · 1 Downloading · 1 Queued"); el contrato entrega el conjunto completo y **no** decide qué se enseña.
- El resumen es **el mismo tipo** para la cabecera de una lista y para un `BulkDownloadRequest` (§10.8), con la diferencia de que el del bulk se acota a los ítems de ese bulk, con la misma regla de enmascarado.
- **Sin métricas inventadas** (D-37): el resumen cuenta filas, no estima tiempos ni porcentajes de lista.

#### 10.6 `available_actions[]`: estado + permisos, nunca pantalla

`available_actions[]` es una lista de **identificadores de acción estables** que el servidor deriva de `(availability, playback_state, capabilities del solicitante, ajustes de instancia)`. El cliente **no** codifica la tabla por pantalla: dibuja lo que llega y, si no reconoce una acción, la ignora (§1).

| Estado de la fila | Acciones (si el permiso lo permite) |
|---|---|
| `not_available` | `download` |
| `matching` | `cancel_own_request` *(añadida en M13, ver abajo)* |
| `queued` | `cancel_own_request`, `reprioritize_own` (y la posición en **su** cola) |
| `downloading` | `cancel_own_request` (progreso en `download_progress`) |
| `needs_pick` | `choose_version` |
| `failed` | `try_again` |
| `available` | `play`, `add_to_queue`, y las de biblioteca (`like`, `add_to_playlist`…) según `user_state` | (`like`, en todos los estados desde M10: ver la nota de abajo.)

> **`add_to_playlist` en todos los estados de catálogo (M9, 2026-10-17,
> D-177, D-178, ADR-0023 §5).** Las filas `not_available`, `matching`,
> `needs_pick`, `queued`, `downloading` y `failed` también anuncian
> `add_to_playlist`: pertenecer a una playlist no depende del audio (L425).
> Una fila externa (sin `track` del catálogo, o pista ajena sin audio que la
> búsqueda presenta como externa, D-150) **nunca** la anuncia.
>
> **`like` en todos los estados de catálogo (M10, 2026-10-18, D-186, D-188,
> ADR-0024 §3).** Las filas `not_available`, `matching`, `needs_pick`,
> `queued`, `downloading` y `failed` también anuncian `like`: un like no
> depende del audio (D-38, L425). Es **una** acción para los dos sentidos; el
> cliente elige «Like» o «Unlike» con `user_state.is_liked`. Exige
> `library.manage.own`. Una fila externa **nunca** la anuncia. Las páginas de
> álbum y de artista anuncian `save_album` y `follow_artist` con el mismo
> permiso.

> **`matching` no tenía fila, y M13 (2026-10-11) le dio una.** La revisión de
> código de M13 encontró que era el único estado donde el cliente y el servidor
> discrepaban: el cliente ofrecía Cancel por D-35 («un Listener cancela sus
> propias solicitudes») y el servidor no anunciaba nada, así que el botón
> aparecía al pulsar Download y desaparecía al siguiente sondeo sin que nada
> hubiera cambiado de estado.
>
> Se resolvió **del lado del servidor** porque se comprobó que la acción
> funciona de verdad: `matching` se deriva de los estados de job `requested` y
> `resolving`, los dos en `_UNCLAIMED_JOB_STATES`, y `withdraw_request` los
> trata igual que `queued`. Es decir, el servidor estaba **escondiendo** una
> capacidad existente, no protegiendo una inexistente.

- **Los permisos mandan, y se revalidan en cada mutación** (D-05): sin `downloads.request` no aparece `download` **y** el `POST` se rechaza igual con `403` (§4a). `cancel_own_request`, `reprioritize_own` y `try_again` dependen de `downloads.manage.own` (ADR-0005 §12).
- **Nada administrativo se cuela aquí** (D-45): `available_actions[]` nunca incluye acciones sobre solicitudes ajenas ni expone `requested_by`; la gestión global vive en `/admin/downloads` y en `admin.*`, que son **tipos de respuesta distintos** (§8).
- `available_actions[]` es **informativo, no autoritativo**: su ausencia oculta un botón, pero la autorización real ocurre en la petición.

#### 10.7 Progreso individual: lo que el servidor sepa, y nada más

`download_progress`, presente **solo** cuando el solicitante tiene una solicitud propia activa sobre el job:

```
"download_progress": { "progress_percent": 42, "downloaded_bytes": 1234567,
                       "total_bytes": 2930000, "speed_bytes_per_second": 180000,
                       "eta_seconds": 9 }
```

- **Cualquiera de los campos puede ser `null`** y el cliente debe tolerarlo: si no hay `total_bytes` (streams sin `Content-Length`), `progress_percent` y `eta_seconds` son **`null`**, no 0 ni un valor estimado (D-37, ADR-0005 §11). En ese caso la UI muestra progreso indeterminado.
- **El cliente no calcula ni inventa estos valores.** Velocidad y ETA se derivan en el servidor de deltas reales (ADR-0005 §11); Flutter los muestra tal cual.
- El objeto es `null` completo cuando la fila no está en `downloading`. Como `downloading` exige solicitud propia activa (§10.2), quien no la tiene nunca recibe progreso (D-83).
- Los cambios viajan por SSE como `download.progress` (ADR-0009 §9), efímero y muestreado a ≤1/s; el snapshot siempre está disponible por `GET` de la lista o de `/me/downloads` (§9).

**`acquisition_job` (M14 QF3, 2026-10-20, aditivo).** Cada fila de lista lleva `"acquisition_job": true | false`. Es `true` solo cuando el estado en vuelo de la fila (`matching`, `queued`, `downloading`, `needs_pick`) viene de una solicitud **propia** con job vivo; `false` para un item de lote diferido que espera cupo (`queued`/`matching` por cuota, tope diario o identidad), para `failed`, `available`, `not_available` y para el job de otro usuario (D-83). Sirve al cliente para distinguir un `queued` que un worker va a tomar ya (sondeo rápido) de uno que espera cupo (sondeo lento). Los clientes que no lo conocen lo ignoran (§14 Q2).

#### 10.8 Endpoints de bulk: `Download all`, `Cancel Download All` y reordenar

**Forma del contrato; el comportamiento de dominio es de ADR-0005.**

| Endpoint | Qué hace | Idempotencia |
|---|---|---|
| `POST /api/v1/me/bulk-downloads` | Crea un `BulkDownloadRequest` sobre una TrackList compatible. Cuerpo: `{ "source": { "kind", "id" }, "item_order": [item_id…]\|null, "scope": "missing" }` | **Convergencia de dominio (§4a):** la clave es `(user_id, source.kind, source.id)` entre bulks **activos**. Repetir devuelve `200 { "result": "joined", "bulk": {…} }` con el **mismo `bulk_id`**; solo el primero devuelve `201 created`. Además, cada pista converge por `(track_id, variant_key)`, así que **no se crean solicitudes, picks ni jobs duplicados** por repetir la llamada |
| `GET /api/v1/me/bulk-downloads` y `/{bulk_id}` | Sus bulks, con `state`, `download_summary` (§10.5) y `revision` | — |
| `POST /api/v1/me/bulk-downloads/{bulk_id}/cancel` | `Cancel Download All`: cancela **las relaciones de solicitud del usuario en ese bulk**. **No** destruye jobs compartidos si otro usuario los espera, ni cancela el interés del propio usuario derivado de **otro** bulk activo (D-82.14, ADR-0005 §7) | Idempotente: repetir devuelve `200` con el mismo resultado terminal; un bulk ya cancelado no vuelve a cancelarse |
| `POST /api/v1/me/bulk-downloads/{bulk_id}/reorder` | Cambia el **orden relativo de ese bulk**. Cuerpo: `{ "item_order": [item_id…] }` con `If-Match` sobre `revision`; conflicto ⇒ `409` | Idempotente: reenviar el mismo orden no cambia nada y no crea solicitudes |

Reglas del contrato que acompañan a lo anterior:

1. **Listas sin id estable** (resultados de búsqueda) **no tienen clave natural**: para ellas `POST /me/bulk-downloads` exige `Idempotency-Key` (§4b) y el cuerpo lleva la lista explícita de referencias. Sin clave, `400`.
2. **`Download all` no crea un job monolítico.** La respuesta nunca contiene "un job de la lista": contiene un `bulk_id`, su `download_summary` y las filas afectadas. El progreso de la lista es la agregación de los individuales.
3. **Semántica por estado al crear el bulk** (D-82.7, aplicada por ADR-0005): `available` no hace nada · `downloading`/`queued` se reutiliza la solicitud o el job existente · `needs_pick` queda pendiente de elección · **`failed` no se reintenta automáticamente** (sigue exigiendo `try_again`) · `not_available` genera solicitud nueva, que **se une al job global existente si lo hay** (§4a, D-83).
4. **`item_order` fija el orden relativo del bulk**, que es lo que la UI promete ("Tracks download in the order you see them. Drag to reprioritise"). **Orden relativo del bulk ≠ cola global del servidor**: el contrato **no** expone ninguna prioridad absoluta ni la posición global. La consolidación de órdenes cuando la misma pista pertenece a varios bulks la define **ADR-0005**, y el contrato solo devuelve la posición **dentro de su bulk** y dentro de **su** cola.
5. **Tamaño del bulk ≠ concurrencia.** El contrato **no impone un máximo artificial de pistas por `Download all`** (D-82.10). Lo que sí existe es el rate limiting del §6 sobre la creación y la reordenación de bulks, y las cuotas de solicitudes activas por usuario de ADR-0005 §5.7, que se expresan como error de dominio o `429` (residuo 8).
6. **Estados terminales del bulk**, expuestos como enumeración cerrada y tolerante (§1): `completed`, `completed_with_errors`, `waiting_for_choices`, `partially_completed`, `cancelled`. **Una pista en `needs_pick` o `failed` no bloquea el resto**, por eso el bulk tiene estados terminales parciales y no un simple booleano. La máquina de estados que los produce es de ADR-0005.
7. **Ninguna respuesta de bulk lleva atribución** (D-45) ni número de solicitantes (D-34), tampoco cuando el job es compartido.

### 11. Fronteras

*(Sin cambios estructurales; el §10 se apoya en las mismas fronteras: la composición de `TrackListItem` la hace la capa de API llamando a los APIs de Catalog, Library y Acquisition, nunca con joins entre esquemas de módulos — ADR-0003 frontera 2.)*

### Reset de credenciales y bloqueo de login (D-88, D-89)

**Qué responde un login bloqueado.** El endpoint de login responde **igual que ante credenciales incorrectas** mientras el solicitante **no haya demostrado conocer la contraseña**. Solo **después** de validar la contraseña correctamente se devuelve, en lugar de una sesión, el error estable `credential_reset_required` (HTTP 403 con `code`).

La razón es de privacidad operativa: si el bloqueo se revelara antes de validar la contraseña, cualquiera podría **enumerar cuentas** y, peor aún, averiguar **qué cuentas quedaron bloqueadas tras una restauración**, que es justo la información que un atacante querría para elegir objetivo. Quien ya conoce la contraseña correcta no gana nada con esa señal y, en cambio, necesita saber por qué no entra.

**Consecuencia honesta:** un usuario que además ha olvidado su contraseña no distingue un caso del otro. No es un problema práctico, porque el camino es el mismo: pedir un reset a un administrador.

**Endpoints del reset autorizado** (forma, no implementación):
- `POST /api/v1/admin/users/{user_id}/credential-reset` — exige `users.manage` y **reautenticación reciente**; devuelve **una sola vez** el token de un solo uso, que el administrador entrega fuera de banda.
- `POST /api/v1/auth/credential-reset/redeem` — público; canjea token y contraseña nueva, y responde de forma **genérica e indistinguible** ante token inexistente, caducado o ya usado.

**El *break-glass* del Owner no tiene endpoint** (ADR-0006): es una acción de operador en el host, fuera de la API. El contrato no la expone ni la insinúa.

**Tras una restauración no hay sesiones** (D-89): todas las peticiones autenticadas responden 401, los clientes vuelven a autenticarse y resincronizan con `GET /api/v1/me/bootstrap`.

## Rationale

- REST sobre JSON es lo más simple que satisface los requisitos actuales, que es literalmente la regla de arquitectura del proyecto. Ninguna alternativa resolvía un problema existente; todas añadían runtime, herramientas o complejidad de autorización.
- Poner la mayor en la ruta hace que el problema más probable del self-hosting —versiones desparejadas— sea diagnosticable con un navegador y un `curl`, no con un analizador de cabeceras.
- Distinguir "qué mayor hablas" de "qué funciones tienes" evita el antipatrón de que el cliente deduzca capacidades por número de versión, que es donde nacen los fallos silenciosos entre despliegues heterogéneos.
- **Un handshake ampliable cuesta hoy casi nada y evita una migración desagradable mañana** (D-73): declarar `server_features[]` desde v1 y reservar `supported_api_versions[]` como opcional permite anunciar una segunda mayor el día que exista, sin convertir ese día en un cambio incompatible del único endpoint que los clientes viejos saben leer.
- **Nombres distintos para alcances distintos** (D-84): llamar `capabilities` a la vez a una lista pública de funciones de instancia y a una lista privada de permisos era una invitación a que el cliente tratara una función anunciada como un permiso concedido, o al revés. Con `server_features[]` y `permissions[]` (D-87) el error deja de ser posible por confusión de nombre.
- SemVer (D-77) es suficiente y conocido: no hace falta un esquema propio para comparar `minimum_client_version`, y la regla "aditivo = minor, incompatible = major" ya coincide con la disciplina de este ADR.
- La idempotencia de la descarga sale gratis de la identidad canónica: como la clave de convergencia es `(track_id, variant_key)` y está respaldada por un índice único, D-09 se cumple sin cabeceras ni coordinación, y el reintento tras un corte de red es seguro por construcción.
- **Derivar la disponibilidad compartida solo de assets** (D-83) es la forma más simple de que el recurso `track` sea a la vez idéntico para todos y privado respecto a la actividad: un campo que no depende de los jobs no puede revelar un job. El estado en vuelo queda donde ya había autorización por solicitante (la fila, `/me/downloads`) o por capability (`/admin/downloads`).
- **Un solo `TrackListItem` es la forma barata de cumplir D-82**: la alternativa (un tipo por pantalla) obliga a reimplementar seis veces el mapeo estado → acción, y es exactamente ahí donde una pantalla acabaría mostrando "Try again" para un `needs_pick`. Con un tipo único, la regla se escribe una vez en el servidor.
- **Una precedencia escrita y un resumen calculado sobre la fila ya enmascarada** hacen que D-83 se cumpla en un único punto: si la fila es correcta, el resumen no puede filtrar, porque no tiene otra fuente.
- **Separar `availability` de `playback_state` evita un error de modelado que la UI castiga inmediatamente**: si `playing` fuera un estado de descarga, reproducir una pista disponible borraría la información de que está disponible, y no habría forma de expresar "descargando algo mientras suena otra cosa".
- **Separar disponibilidad global de pertenencia privada** (§10.4) es D-03 aplicado a la fila más repetida del producto: si la biblioteca se dedujera de la pool, cada descarga de cualquier usuario aparecería en la biblioteca de todos.
- **Derivar `available_actions[]` en el servidor** hace que D-05 y D-35 se cumplan sin que el cliente conozca el catálogo de permisos: retirar `downloads.request` hace desaparecer el botón y rechazar la petición, con una sola fuente de verdad.
- **La convergencia del bulk reutiliza el mecanismo del §4a en lugar de inventar uno nuevo**: pulsar `Download all` dos veces es tan seguro como pulsar `Download` dos veces, y por la misma razón (claves naturales con índice único), no por una cabecera que el cliente tenga que recordar.
- Separar el tipo de respuesta administrativo del normal convierte D-45 en una propiedad del contrato. Un campo que no existe no se puede filtrar por descuido.
- Devolver referencias y no bytes preserva a la vez el caché HTTP, la deduplicación de ADR-0007, el `Range` de ADR-0008 y el modelo de tickets de ADR-0006; embeber bytes habría roto los cuatro a la vez.
- Códigos de error estables con texto localizado en el cliente es la única forma de no acabar con mensajes en inglés dentro de una UI bilingüe ni con traducciones dispersas por el servidor.

## Consequences

### Positive
- Un solo estilo, depurable con herramientas corrientes, sin runtime adicional.
- La compatibilidad entre versiones tiene una respuesta definida para cada combinación, incluido el bloqueo explícito del cliente demasiado antiguo.
- El handshake puede crecer sin romper clientes antiguos, y la segunda mayor deja de ser un cambio incompatible pendiente (D-73).
- Las invariantes de privacidad (D-34, D-45, D-46, D-47) son tipos distintos, no filtros.
- **Ningún tipo no administrativo puede revelar qué se descarga para otros** (D-83): el `track` compartido no depende de jobs y la fila solo muestra estado en vuelo con solicitud propia.
- El cliente puede reintentar peticiones de descarga sin miedo a duplicar.
- **Añadir una pantalla con lista de pistas no añade contrato**: basta con devolver `TrackListItem` y el descriptor `track_list` (§10.1).
- **`Download all` es seguro de pulsar dos veces**, igual que `Download`, y `Cancel Download All` no puede romper la descarga de otro usuario.
- Cliente y servidor pueden actualizarse por separado sin romperse mientras la mayor coincida.
- El contrato funciona sin el canal de eventos, así que un entorno de red hostil degrada la experiencia, no la funcionalidad.

### Negative / trade-offs
- La regla aditiva es una disciplina permanente: un renombrado "inocente" de campo se convierte en una mayor nueva o en un fallo de cliente.
- `server_features[]` es una superficie de compatibilidad que hay que mantener y podar, o se convierte en un vertedero de banderas.
- Tras D-84 los nombres ya no colisionan, pero el riesgo de fondo persiste: usar `server_features[]` para decidir algo que corresponde a `permissions[]` (o al revés) sigue siendo un error posible de implementación; el §5 lo prohíbe por escrito y las pruebas deben cubrirlo.
- **Dos campos llamados `availability`** (el compartido de `track`, §8, y el de la fila, §10.2) conviven en la misma respuesta anidados a distinto nivel **y con enumeraciones distintas**: el compartido no tiene estado en vuelo y el de la fila sí, solo con solicitud propia. Es deliberado y está documentado, pero es un punto de confusión que las pruebas deben vigilar.
- **El enmascarado de D-83 tiene un efecto visible aceptado:** un usuario que pulsa **Download** sobre una pista `not_available` puede ver al instante un progreso avanzado, o `available` poco después, porque se ha unido a un job que ya estaba en curso. Es la revelación mínima que D-83 acepta y la UI debe tolerarla sin tratarla como incoherencia.
- **La proyección compartida y la proyección por usuario tienen reglas distintas** y exigen pruebas de regresión específicas: ninguna respuesta no administrativa puede contener `acquiring`, ni una fila `matching`/`queued`/`downloading` sin solicitud propia, ni un resumen que cuente pistas ajenas.
- **`TrackListItem` engorda la respuesta de listas largas**: `track` + `user_state` + estado + acciones + ticket de artwork por fila. Una página de 200 filas no es pequeña, y `?fields=` sigue descartado por ahora.
- El `download_summary` sobre la lista entera obliga a una agregación que no puede salir de la página ya paginada; es una consulta más por lectura de lista, y además tiene que aplicar la proyección por usuario del §10.2, no un conteo directo de jobs.
- `Idempotency-Key` requiere una tabla de respuestas guardadas con su propia retención.
- La paginación por cursor complica saltar a una página concreta; se acepta porque ninguna pantalla del prototipo lo pide.
- Tipos separados para vistas administrativas y normales duplican definiciones de esquema; es el precio de que la privacidad no dependa de recordar excluir un campo.
- Las URLs con ticket caducan, así que una lista JSON cacheada mucho tiempo en el cliente contendrá URLs muertas y habrá que renovarlas (§7).

## Qué queda abierto

1. ~~Anunciar varias mayores simultáneas en el handshake~~ — **cerrado por D-73**: el handshake es ampliable, `server_features[]` (nombre de D-84) existe desde v1 y `supported_api_versions[]` está reservado como campo opcional que solo se publica cuando haya una segunda mayor. No hay que implementar varias mayores mientras no existan.
2. **Nombres definitivos de los identificadores de permiso** (campo `permissions[]`, D-87): **cerrado por D-77** en cuanto a criterio y catálogo (ADR-0006 §1 revisado). Queda como trabajo mecánico propagar los nombres renombrados a ADR-0005, ADR-0009 y a este documento en su próxima revisión.
3. **Especificación ejecutable (OpenAPI) y generación de cliente**: depende del framework web, que es ADR-0010 y sigue pendiente de aprobación.
4. **Proceso de release**: el **esquema** de numeración queda cerrado por D-77 (SemVer); sigue abierto **quién y con qué criterio** sube `minimum_client_version` en cada release y cuánto tiempo se tolera un cliente por debajo.
5. **`Accept-Language` y localización**: se decide que el servidor devuelve códigos y el cliente localiza; queda abierto si algún texto generado por el servidor (motivos de fallo de ADR-0005 §8) necesita catálogo de traducción propio.
6. **Contrato de streaming de audio**: perfiles, transcodificación, `Range`, `206` y matriz de codecs (D-39) los cierra ADR-0008; aquí solo se fija la forma de la referencia.
7. ~~Endpoints de notificaciones del sistema (UI-Q28)~~ — **cerrado por D-75**: fuera de v1. En v1 no hay endpoints de notificaciones externas; los avisos viven dentro de MeloraClient y llegan por SSE (ADR-0009).
8. **Cuotas y topes por usuario** en peticiones de descarga (residuo de ADR-0005 §5) y su expresión como `429` o como error de dominio. **D-82 lo agrava**: un `Download all` de 500 pistas choca de frente con `max_active_requests_per_user` (ADR-0005 §5.7) y hay que decidir si el bulk se rechaza entero, se admite parcialmente o se admite y va soltando solicitudes conforme haya hueco. **Esto es decisión del owner**, no de implementación, porque cambia lo que la UI promete.
9. **Firma del cursor de paginación**: hoy es opaco pero no autenticado; se revisará si alguna lista permite inferir datos ajenos manipulándolo.
10. **Enumeración de `personalization.state`** en `/me/home` y `/me/bootstrap`: la fija **ADR-0014** (D-74). Este contrato solo garantiza que es una enumeración cerrada y tolerante a valores desconocidos.
11. **Valores de `profile` de artwork** en las referencias del §7: parámetro de implementación tras D-78 (ADR-0007 §2 y §4).
12. **Cómo se expone la pausa de solicitudes (D-57) en la fila**: hoy `paused` se proyecta como `queued` (§10.2). Si la UI necesita distinguirlo, se añade un valor o una bandera; **es aditivo** y no obliga a mayor nueva.
13. ~~Si `acquiring` sin solicitud propia debe mostrarse como `downloading` o como `not_available`~~ — **cerrado por D-83**: se enmascara. Sin solicitud propia y sin audio la fila es `not_available`, y el recurso `track` compartido no expone adquisición en vuelo (§8, §10.2, §10.5).
14. **Quién es autoritativo sobre cada valor de `playback_state`** (§10.3) y cuánto del estado de reproducción viaja por API frente a lo que es puramente local del dispositivo: lo cierra **ADR-0008**. Aquí solo queda fijada la enumeración y su separación del estado de descarga.
15. **Nombres definitivos de los identificadores de `available_actions[]`** (`download`, `try_again`, `choose_version`…): se congelan al publicar `/api/v1`, con la misma disciplina que las capabilities (residuo 2).

## Validation / revisit trigger

Se revisa esta decisión si:
- aparece un segundo cliente con necesidades de consulta distintas (por ejemplo una integración de terceros), único escenario que reabriría GraphQL;
- se necesita una mayor `v2`, lo que activaría la publicación de `supported_api_versions[]` prevista por D-73 —un cambio aditivo, ya no un cambio incompatible del handshake—;
- se observa en instancias reales que los clientes quedan bloqueados con `426` con demasiada frecuencia, lo que indicaría una política de `minimum_client_version` demasiado agresiva;
- alguna respuesta no administrativa resulta contener atribución o datos derivados de otro usuario: sería un fallo de la frontera 3 de ADR-0003 y exigiría corrección inmediata más prueba de regresión;
- **alguna respuesta no administrativa permite deducir adquisición en vuelo sin solicitud propia** —`acquiring` en `track`, una fila `matching`/`queued`/`downloading` o `download_progress` sin solicitud propia, o un `download_summary` que cuente pistas ajenas—: sería un incumplimiento de D-83 y exigiría corrección inmediata más prueba de regresión;
- **alguna pantalla necesita un campo de fila que `TrackListItem` no tenga y se plantea un tipo propio**: la respuesta por defecto es ampliar el tipo común de forma aditiva, y solo si eso resulta imposible se reabre D-82;
- **se observa un cliente derivando `try_again` para un `needs_pick`, o tratando `available` como "está en mi biblioteca"**, lo que indicaría que la proyección del §10 no se está respetando y exigiría prueba de regresión;
- **el `download_summary` sobre listas muy largas resulta caro** de agregar en cada lectura, lo que empujaría a materializarlo o a servirlo en un endpoint aparte, **siempre por usuario** (D-83);
- el tamaño de las respuestas de listas obliga a campos parciales (`?fields=`), que hoy se descarta por complejidad —el §10.1 hace este escenario más probable—;
- la renovación de tickets de media resulta molesta en la práctica, lo que empujaría a alargar sus TTL (ADR-0006 §9) antes que a cambiar el contrato;
- los contadores de rate limiting en memoria dejan de ser suficientes con varios procesos `melora-api`;
- `server_features[]` empieza a usarse para describir contenido o actividad de la instancia, lo que violaría D-23 y obligaría a podarla, o para transportar permisos de usuario, lo que violaría D-84.

## Enmienda de M14 a §10.8 (2026-10-19)

**Enmienda M14.** `POST /me/bulk-downloads` acepta `acknowledge_deferral` (D-219) y
responde además `200 nothing_missing` y `409 bulk.deferral_not_acknowledged
{fits_today, later}`; `item_order` debe ser `null` hasta M15. Nuevo `POST
/me/bulk-downloads/preview`, sin efectos. `reorder` llega en M15. `Idempotency-Key`
no se usa en M14 (ningún tipo sin clave natural). Las listas exponen `active_bulk`;
`track_list.kind` gana `external_album`.

## Enmienda de M15: cola propia, rotación y pausa (2026-10-24)

Contrato de ADR-0028 §6, tal como quedó implementado. **`reorder` con `item_order` se retira** antes de
existir: arrastrar para reordenar se sustituyó por **tocar para rotar** (D-227), así que la regla 4 de
§10.8 («`item_order` fija el orden relativo del bulk») queda sin efecto y `item_order` sigue siendo
`null`. La UI ya no promete «Drag to reprioritise».

| Endpoint | Cuerpo | Respuesta | Errores, en este orden |
|---|---|---|---|
| `POST /api/v1/me/bulk-downloads/{bulk_id}/rotate` | exactamente uno de `{"track_id": uuid}` o `{"external_video_id": str}` (D-243); ninguno o los dos ⇒ `422` | `200 {"revision": int, "version": int}` | `404` lote ajeno o no activo, o referencia que no es item del lote · `409 conflict.not_queued` si el item no está en `Q` (sueltas y «Paused by you»; desde D-243 `matching` sí está en `Q`) |
| `POST /api/v1/me/downloads/{job_id}/rotate` | — | igual | `404` sin solicitud propia viva, sea cual sea el estado del job · `409 conflict.not_in_bulk` si la solicitud es suelta o ningún lote activo la gobierna · `409 conflict.not_queued` si está `paused` (sin mirar el job) o no está en `Q` |
| `POST /api/v1/me/downloads/pause` | — | `200 {"paused_by_you": true, "version": int}` | idempotente |
| `POST /api/v1/me/downloads/resume` | — | `200 {"paused_by_you": false, "version": int}` | idempotente |

Los cuatro exigen `downloads.manage.own` y comparten **un** limitador de 30/min por usuario (`429` con
`Retry-After`). Rotar el primero de `Q` no escribe nada ni toma la clave 5 (R-L2). `503 unavailable` con
`Retry-After` ante fallo de base de datos, como el resto.

Campos nuevos, todos aditivos y nulables (el cliente no elige tipo por presencia de clave):

- Cada fila de `GET /me/downloads?view=rows` y de `downloads.snapshot`/`downloads.changed`:
  `queue_position` (int|null, 1-based sólo entre las filas propias en cola que no son «Paused by you»),
  `queue_wait` (`paused_by_you`, `paused_by_admin`, `slowed_down`, `one_at_a_time`, `your_limit`,
  `waiting_turn`, `deferred` o null), `reprioritizable` (bool: la fila está en el `Q` de un lote) y
  `bulk_id` (sólo en las filas **diferidas**, que se rotan por el endpoint de lote; null en el resto).
- Raíz de `view=rows` y de los dos eventos: `paused_by_you` (bool). `bulk.revision` pasa de `null` a
  entero.
- `reprioritize_own` entra en las acciones servidas de las filas de lista, sólo con lote activo, sin
  `loose_requested_at` y con solicitud propia `active`. `try_again` sigue sin servirse: el cliente lo
  deriva de `failed`.
- Una fila «Paused by you» es idéntica sea cual sea el estado real del job (D-233): `queued`, sin `phase`
  ni progreso, `bytes_done` = 0 (no `null`, porque el cliente instalado lo lee como entero).

## Enmienda de M27: carátulas (2026-10-25)

Fuente: `docs/specifications/m27-artwork.md` («spec»), §1.6-§1.8, §2 y §4 ([DA-1]); aprobada por el owner
en **D-248**, con **D-245** (BlurHash), **D-246** (recorrido de carga) y **D-247** (tamaños). Prevalece
sobre el texto del §7 y del §8 que se cita. Lo que corresponde a ADR-0007 está en su sección «Enmiendas
de M27».

### §7: la forma del objeto `artwork` ([DA-1])

El ejemplo del §7 se sustituye por la forma de spec §2.1, que prevalece también sobre ADR-0007 §9:

```
"artwork": {
  "artwork_id": "8a3c…-uuid",
  "state": "available",
  "blurhash": "LEHV6nWB2yk8pyo0adR*.7kCMdnj",
  "inherited": "album",
  "url": "/api/v1/media/artwork/8a3c…/{profile}?ticket=…",
  "expires_at": "2026-10-26T10:00:00Z"
}
```

- `artwork_id`: siempre presente, el de la **superviviente** si hubo colapso por hash; con el perfil, es la
  clave de la caché del cliente.
- `state` ∈ `available` | `pending` | `unavailable`; un valor desconocido se trata como `pending` (§1).
- `blurhash`: cadena o `null` hasta que exista; su llegada se anuncia con `artwork.changed` (ADR-0009).
- `inherited` ∈ `none` | `album` | `artist`: es de la **referencia**, no de la carátula.
- `url`: plantilla con el literal `{profile}`; presente si `state ∈ {available, pending}`, `null` si
  `unavailable`. Se firma también en `pending`, para el *fetch-through* con el canal caído.
- `expires_at`: caducidad del ticket de `url`.
- **Se quitan `width` y `height`.** El cliente dibuja en su caja con `BoxFit.cover` y elige el perfil por su
  tamaño, no por el del original. Tampoco hay `kind`, ni `profiles` por fila, ni nada que afine el canal
  lateral L3 (`fetched_at`, `persistence`, `last_accessed_at`).
- Si la cadena de ADR-0007 §5 no da nada, `"artwork": null`, como hasta ahora.
- **Compatibilidad (§5):** es aditivo para los clientes instalados, cuyos parsers dan `null` con un objeto.
  **El objeto no contiene `track`, `video_id` ni `browse_id`**, que son claves por cuya presencia el
  cliente elige tipo (spec §0); ninguna pieza las añade ni las quita.
- **Un ticket por fila, con `{profile}` en plantilla, y no uno por perfil**: los perfiles son versiones de
  la misma imagen, y cinco tickets por fila multiplicarían por cinco el peso de las listas (Negative /
  trade-offs, `TrackListItem`). Sigue siendo cierto que «no existe un ticket para todo el artwork»: el
  ticket es de **un** `artwork_id`, y el comodín `prf="*"` sólo cubre sus perfiles (ADR-0006 §9, enmienda
  de M27).
- **Dónde va el objeto** (spec §2.3): `track` y `track.album` de toda fila de TrackList, los resúmenes y
  el detalle de álbum y artista, la búsqueda (local y externa), la biblioteca (también la externa) y las
  filas de descargas. En `/me/downloads` y en `downloads.*` el objeto va **resuelto en la fila**; el
  `artwork_id` que guarda el `display_snapshot` no se reenvía, y se sigue mandando `thumbnail: null`. El
  resumen de playlist sigue en `null` hasta los mosaicos (M28).

**Tabla de recursos del §7:**
- **Artwork:** `GET /api/v1/media/artwork/{artwork_id}/{profile}`, con `?ticket=` o
  `Authorization: Bearer`. Se exige sesión viva **en cada petición**, **no** `playback.use`. `profile` e id
  se validan antes que el ticket; un id desconocido responde igual que una fila `pending` (`404
  artwork.pending`, L1). `Cache-Control: private, max-age=<segundos que le quedan al ticket>, immutable`
  (86400 con Bearer); `ETag: "<content_hash>-<perfil>"`. Errores de spec §2.6. Límites: 600/min por
  sesión y 1200/min por usuario.
- **Mosaico:** fuera de M27; llega con M28.

**Perfiles (cierra el residuo 11 con D-247).** `GET /api/v1/server` publica, de forma aditiva (§5, D-73):

```
"artwork_profiles": [
  {"name": "p1", "max_px": 192}, {"name": "p2", "max_px": 320}, {"name": "p3", "max_px": 480},
  {"name": "p4", "max_px": 720}, {"name": "p5", "max_px": 1200}
]
```

Los nombres son opacos y el cliente no codifica cifras: elige el menor con `max_px ≥ lado lógico mayor ×
devicePixelRatio`, o el mayor si ninguno llega. No son estadísticas ni datos del catálogo, así que la regla
4 del handshake se cumple.

### §7.2: `POST /api/v1/media/tickets` con `kind: "artwork"`

Spec §1.8 (S6b).

- Acepta `kind: "artwork"` con `artwork_ids`, **de 1 a 200**. No pide `playback.use`.
- Devuelve **un elemento por cada id pedido**, con la forma de los elementos de `artwork.changed`
  (`artwork_id`, `state`, `blurhash`, `url`, `expires_at`; la forma de arriba sin `inherited`),
  resolviendo el alias para el estado.
- **Un id desconocido recibe un elemento `pending`, sin BlurHash y con URL firmada**, igual que una fila
  conocida que aún no tiene bytes (L1). Es la misma intención que la lista `unavailable` del audio —que
  el endpoint no sirva de oráculo—, resuelta de otra forma porque aquí `pending` es un estado normal.
- La misma llamada sirve al cliente para **releer en lote al reconectar** el canal (ADR-0009, enmienda de
  M27), y anota el interés de la sesión.
- La envoltura exacta del cuerpo y de la respuesta respecto a los `items[]` y `tickets[]`/`unavailable[]`
  del audio la fija la pieza S6b; spec §1.8 sólo fija lo anterior.

### §8: el cuerpo `track` depende del solicitante (R-M6)

El §8 dice que el recurso `track` es una «proyección compartida, idéntica para todos los usuarios», y la
implementación lo documenta como «nada de este cuerpo depende del solicitante» (`track_object_body`, spec
§0). **Con un ticket por sesión dentro de `artwork.url`, eso deja de ser cierto.**

- **Lo que sigue siendo compartido e idéntico para todos:** el catálogo y, dentro de `artwork`,
  `artwork_id`, `state`, `blurhash` e `inherited`. Nada de eso revela actividad de otros usuarios (D-03,
  D-83), y el objeto no expone `persistence` ni `last_accessed_at`.
- **Lo que depende del solicitante:** `artwork.url` y `artwork.expires_at`, firmados con su usuario y su
  sesión.
- **Regla:** el constructor del cuerpo recibe el **firmante** (usuario y sesión) como **parámetro
  explícito**. Ningún sitio puede reutilizar un cuerpo `track` entre sesiones ni guardarlo en una caché
  compartida.
- **Consecuencia para los deltas:** el ticket lleva un *nonce*, así que cada lectura firma una URL
  distinta. Quien compare cuerpos para decidir si algo cambió —el *hub* de `downloads.changed` y el
  `hasSameContentAs` del cliente— lo hace **sin** `artwork.url` ni `artwork.expires_at` (spec §2.3).
