# ADR-0020: Un resultado externo de la búsqueda pasa a ser una pista confirmada del catálogo compartido

- Status: Accepted (enmendado el 2026-10-14 para cerrar el BLOCK de revisión de código y auditoría de seguridad; pendiente de re-revisión de esta enmienda antes de que ningún agente de código toque M7 P6, D-142)
- Date: 2026-10-14
- Decisión de producto que registra: **D-142** (M7, Q6 de `docs/specifications/m7-search.md` §6). **No la reabre**: este ADR fija **cómo** se cumple sin romper los invariantes.
- Enmienda: **ADR-0001 §5 y §5.1** (un peldaño nuevo en la escalera y una cuarta vía de confirmación) y **ADR-0005 §3 E1** y su «Qué queda abierto» 14 (cómo entra en el pipeline una petición que todavía no tiene `track_id`), **solo para el camino de la búsqueda**. Además fija, para **todos** los escritores de `track_recording`, qué pasa cuando el `video_id` ya pertenece a otra pista (§4.1, D-152).
- Decisiones vinculantes que lo condicionan: **D-03** (pool global, estado privado), **D-08** (metadatos conocidos ≠ audio disponible), **D-33** («Needs your pick»; ante duda razonable se pregunta; los administradores corrigen después), **D-34** (cada uno ve solo sus solicitudes), **D-35** (`downloads.request`), **D-57** (cuota de solicitudes activas), **D-83** (estado global de adquisición ≠ estado visible; «en vuelo» colapsa en «no disponible»), **D-84** (`CandidateMatch` ≠ `ConfirmedCanonicalMapping`; `EnsureAvailability` único), **D-85** (auditoría seudonimizada), **D-142**, **D-150** (lo que otro dio de alta sin audio sale como externo), **D-152** (el matching descarta una versión que ya tiene otra pista; nunca falla), **D-153** (desde la búsqueda solo vídeos oficiales).
- Hechos del código medidos el 2026-10-14 que este ADR usa:
  - `track_recording` (migración `0011`) tiene **`UNIQUE(track_id)`** pero sobre `video_id` solo un **índice no único** (`ix_track_recording_video`). ADR-0001 §2 afirma que `(provider, provider_id)` apunta a una sola entidad; **el esquema no lo garantiza hoy**.
  - **Diferencia anterior a este ADR, anotada para que nadie lea que ADR-0001 y el esquema coinciden del todo:** la misma línea de ADR-0001 (`docs/decisions/0001-canonical-music-identity.md:82`) admite **N** identidades externas por entidad, mientras que `0011` creó `UNIQUE(track_id)`: hoy una pista tiene **como mucho una** grabación. Este ADR no la resuelve; la usa (§2) y la deja dicha.
  - `track_recording.resolution_id` es **nullable** (`ON DELETE SET NULL`): una confirmación sin expediente cabe sin cambiar esa columna.
  - `store.record_confirmed_match` (`matching/store.py:221-243`) hace `INSERT … ON CONFLICT (track_id) DO UPDATE` con la precedencia `confidence_rank`: `asserted` > `matched_manual` > `matched_auto` (migración `0015`). **No contempla ningún conflicto sobre `video_id`**: con el índice único del §4 una colisión lanzaría `IntegrityError`.
  - Hoy esa colisión acabaría en: un **5xx** en `MatchingService.request` (la confirmación automática, `matching/service.py:284`; el `except IntegrityError` de `329-344` solo trata `_PENDING_INDEX` y relanza lo demás), y un engañoso **`DatabaseUnavailableError`** en `choose` (`service.py:481`, recogido por el `except SQLAlchemyError` de `545-546`). Son los dos únicos llamadores de `record_confirmed_match`.
  - `MatchingService.choose` confirma en **una** transacción identidad + estado + auditoría (`AuditAction.MATCHING_RESOLUTION_CHOSEN`), y su guarda de seguridad es que el `video_id` **pertenezca al expediente del propio usuario** (`CandidateNotInDossierError`).
  - `AcquisitionService.ensure_playable` rechaza con `TrackIdentityNotConfirmedError` toda pista sin fila en `track_recording`.
  - `track.duration_ms_canonical` es `NOT NULL`; `CandidateTrack.duration_s` puede ser `None` (D-112: el estante *Top result* nunca la trae).
  - `MusicCatalogProvider` no tiene ninguna consulta por `video_id` salvo `duration_of`.
  - `track.created_at` existe y es compartido.
  - El único escritor de `artist` hoy es `catalog/demo_seed.py`; no hay regla de reutilización de artistas que heredar.
  - **Privilegios:** la migración `0006_catalog.py:331-333` da al rol `app` **solo `SELECT`** sobre las tablas del catálogo (`_APP_READABLE_TABLES`: `artist`, `album`, `track`, `album_track`, `track_artist`, `audio_asset`, `track_asset`, `demo_catalog_row`). Hoy `app` **no puede** dar de alta ni un artista ni una pista.
  - `artist.name_normalized` solo tiene un índice **no único** (`ix_artist_name_normalized_id`, `0006:152`). Nada impide dos artistas con el mismo nombre normalizado.
  - `catalog/queries.py:213-225` (`_LIST_ARTISTS_*_SQL`) lista **todos** los artistas, sin condición de disponibilidad.
  - Ritmos (`interfaces/http/app.py`): `_RESOLUTION_RATE_LIMIT_PER_MINUTE = 10` (`:251`), para la resolución, que **sí** llama al proveedor; `_DOWNLOAD_REQUEST_RATE_LIMIT_PER_MINUTE = 30` (`:253-260`), calibrado **suponiendo que no se llama a ningún proveedor**. Una ruta nueva no hereda ningún limitador.
  - `requires_permission(...)` (`interfaces/http/capability.py:82`) se declara en el decorador de la ruta como **dependencia de FastAPI**: se ejecuta **antes** del cuerpo del manejador. `POST /api/v1/me/downloads` la usa con `DOWNLOADS_REQUEST` (`routes/downloads.py:284-287`).
  - La expresión `^[A-Za-z0-9_-]{11}$` para `video_id` ya existe en `routes/matching.py` y en `youtube_music.py`.
  - Los identificadores del catálogo y de `track_recording` se generan con `uuid.uuid4()` (p. ej. `store.py:236`).
  - **Medido en la base de desarrollo del owner:** **0** `video_id` repetidos entre **5** filas de `track_recording`. El camino de fallo de la migración (§4.2) es real pero hoy no se dispara.

## Context

En M7, la búsqueda tiene una sección **«Not on your server yet»** con resultados de YouTube Music y un botón **Download**. Un resultado es un `video_id` que **no existe en el catálogo**. M13 solo descarga pistas con **identidad confirmada** (ADR-0005 §3 E1), y es así por diseño: ningún job ejecuta la escalera de identidad.

El owner decidió (D-142) que **elegir un resultado concreto confirma** su `video_id` como grabación de una pista del catálogo compartido, por analogía con «Needs your pick», **sin pasar por el scoring de M11**; si ese `video_id` ya está mapeado, se reutiliza la pista. Aceptó la consecuencia: un clic confirma para todos, y un clic equivocado deja la versión equivocada para todos.

Eso choca, en la letra, con dos reglas que hay que reconciliar y no saltarse:

1. ADR-0001 §5: «un identificador de vídeo propuesto por un cliente **no es autoritativo**; solo lo es uno que ya viva en `ExternalIdentity` (R0) o que provenga de una elección manual registrada (`matched_manual`)».
2. ADR-0005 §3: «un `CandidateMatch` no puede entrar en el pipeline».

## Options considered

Las opciones de producto (Q6 A/B/C de `m7-search.md`) ya las cerró D-142. Las que quedan son de cómo:

1. **Materializar dentro de `ensurePlayable`** (E1 crea la pista). Rechazada: mete escritura de catálogo y una llamada al proveedor dentro de la transacción de E1–E3, y ADR-0005 §3 quiere E1 como comprobación de un mapeo ya confirmado.
2. **Un paso previo, idempotente, que materializa y confirma; luego el `ensurePlayable` de siempre.** **Elegida.**
3. **Confiar en los metadatos que manda el cliente** (título, artista, duración del resultado que pintó). Rechazada: el catálogo compartido quedaría escrito con texto fabricado por cualquier cliente.
4. **Atar la confirmación a «este resultado se te ofreció»** (caché de resultados por usuario o token firmado en cada fila). Rechazada en v1: la caché no sobrevive a N procesos `api`, el token exige una clave nueva, y lo que protegería es poco, porque cualquier usuario con `downloads.request` puede buscar ese mismo `video_id` y obtenerlo igual.
5. **Antes de crear, buscar una pista existente por clave exacta** (`title_normalized` + artista + `variant_key` + Δ ≤ 3 s). Rechazada: ver §2.

## Decision

### 1. Dónde encaja en la escalera de identidad

**Un peldaño nuevo, `RS` — selección explícita de una grabación concreta**, que solo existe para este camino (un resultado externo que un usuario eligió en la búsqueda):

| Orden | Nivel | Señal | Resultado |
|---|---|---|---|
| 1 | **R0** (ADR-0001 §5) | El `video_id` ya tiene `track_recording` | `MATCHED(track_id)`: se reutiliza la pista, **sin tocar su identidad** (no se sobrescribe la confianza ni el `video_id` de nadie) |
| 2 | **RS** (nuevo) | Un usuario eligió ese `video_id` concreto en «Not on your server yet» | `NEW_TRACK(track_id)` con `track_recording(confidence = matched_manual, resolution_id = NULL)` |

**RS sustituye a R1–R4 en este camino**, no se suma a ellos: no hay `MatchCandidateSet`, no hay score, no hay bandas, no hay `NEEDS_PICK`. Es D-142 dicho en términos de la escalera.

**Cuarta vía de confirmación en ADR-0001 §5.1.** Las tres que hay (automática, «Needs your pick», administrativa) parten de un `CandidateMatch`. RS no: **no hay candidato que promover**, porque el usuario no eligió entre propuestas de Melora, sino una grabación del proveedor. Por eso se registra como vía propia y no como variante de la 2:

4. **Selección explícita desde la búsqueda (D-142)** ⇒ `track_recording(confidence = matched_manual)` sobre una `Track` creada en el mismo acto; sin expediente.

**Por qué `matched_manual` y no una confianza nueva.** La precedencia ya hace exactamente lo que hace falta: un `matched_auto` posterior **nunca** la pisa, y un `asserted` administrativo **siempre** la corrige (`confidence_rank`, migración `0015`). Un valor nuevo obligaría a redefinir el orden sin ganar nada. La procedencia distinta —búsqueda frente a «Needs your pick»— queda en la auditoría (§5.2), que es donde se consulta, y en `resolution_id = NULL`.

**Reconciliación con la regla de «un `video_id` de cliente no es autoritativo».** Lo que el cliente aporta es **una elección**, no metadatos: la petición lleva **solo el `video_id`**, validado con la expresión que ya existe (`^[A-Za-z0-9_-]{11}$`) **dos veces**: en el modelo del cuerpo de la petición y otra vez en el método nuevo del proveedor (§1.1), antes de cualquier E/S. Título, artistas, duración, `explicit` y `video_type` los lee **el servidor del proveedor** (§1.1). Así la elección es autoritativa —como en «Needs your pick», que es lo que D-142 decide— y los metadatos del catálogo compartido nunca son texto del cliente.

**Reconciliación con ADR-0005 §3 (regla de admisión).** **No cambia.** El orden es:

```
materializeSearchResult(video_id, user_id)  ->  track_id          # paso previo, idempotente (este ADR)
ensurePlayable(track_id, variant_key, user_id, origin, bulk_id, on_failed)   # ADR-0005 §3, sin cambios
```

Cuando `ensurePlayable` corre, la pista **ya tiene** un mapeo confirmado, así que E1 lo encuentra y la admisión de §3 se cumple tal cual: ningún `CandidateMatch` entra en el pipeline. Esto **cierra «Qué queda abierto» 14 de ADR-0005 para este camino**: la petición sin `track_id` no entra por la firma canónica, sino que **obtiene** su `track_id` antes. Los demás caminos sin `track_id` (importación, loved tracks) siguen como estaban.

Los dos pasos son **idempotentes por separado** y van en el mismo endpoint del API (§6), en el orden que fija §6. **La admisión y la cuota (D-57) se comprueban antes de dar de alta** (§6, paso 4), así que el caso normal de «cuota llena» no escribe nada en el catálogo. Queda un residuo: si la cuota se llena entre esa comprobación y `ensurePlayable` (carrera del propio usuario consigo mismo), queda una `Track` `metadata_only` sin job. **No es un defecto**: es una pista conocida y sin audio, exactamente el estado de D-08/D-38; repetir el clic la reutiliza por R0. §3 se ocupa de qué ve el resto en ese caso.

#### 1.1 De dónde salen los metadatos

- **Método nuevo en `MusicCatalogProvider`**: una consulta por `video_id` que devuelve un `CandidateTrack` o `None` si el proveedor no lo conoce, con la misma traducción desconfiada y los mismos topes que `search_tracks` (`_MAX_TEXT_LENGTH`, descartar antes que inventar; `m7-search.md` §4.2). **Valida el `video_id` con `^[A-Za-z0-9_-]{11}$` antes de llamar** y rechaza lo demás sin E/S: no confía en que la ruta lo haya hecho. Un fallo **lanza** (`ProviderError`), nunca devuelve `None` para decir «falló». Se llama **fuera** de toda transacción y de todo lock.
- **Solo vídeos oficiales (D-153).** El método nuevo devuelve también el `videoType` y el `playabilityStatus` que lee del proveedor, y la materialización **solo** acepta:
  - `videoType` en una **lista de permitidos**: `MUSIC_VIDEO_TYPE_ATV` (audio oficial) y `MUSIC_VIDEO_TYPE_OMV` (videoclip oficial). Cualquier otro valor —`UGC`, `PODCAST_EPISODE`, ausente o desconocido— se rechaza. Es una lista de permitidos, no de prohibidos: un tipo nuevo que YouTube añada queda fuera hasta que alguien lo admita.
  - `playabilityStatus.status == "OK"`. Cualquier otro estado (`UNPLAYABLE`, `LOGIN_REQUIRED`, ausente) se rechaza.
  - El rechazo es un error de dominio explícito (4xx), **sin escribir nada**. Los nombres exactos del error y del código los fija P6.
- **Topes de texto:** título y nombre de artista se cortan o se descartan con un tope de **500 caracteres** por campo (el `_MAX_TEXT_LENGTH` del proveedor; si ese valor no es 500, P6 lo iguala o aplica 500 aquí). El cliente los pinta **como texto plano**, nunca como HTML ni Markdown: siguen siendo texto de un tercero, aunque sea un canal oficial.
- **Sin duración no hay pista.** `duration_ms_canonical` es `NOT NULL` y ADR-0001 fija que desconocida ≠ cero. Si el proveedor no la da (ni el método nuevo ni `duration_of`), la materialización **se rechaza con un error explícito**. No se inventa.
- **`VariantDescriptor`** se deriva con el normalizador de ADR-0001 §4 sobre el título del proveedor, igual que cualquier otra pista; `explicitness = unknown` si el proveedor no se pronuncia; `is_official_audio` desde `video_type` (`ATV` ⇒ verdadero).
- **Artista primario:** se reutiliza un `artist` existente con el mismo `name_normalized` y el mismo `normalizer_version`; si hay varios, **gana el `id` menor** (`ORDER BY id LIMIT 1`, determinista); si no hay ninguno, se crea, y se escribe la fila de `track_artist`. Es una regla propia y gruesa: **dos homónimos acaban en el mismo artista**. Se acepta en v1 porque no hay identidad de artista entre fuentes (ADR-0001 §5: todo es texto) y porque es lo que corrige el split de §9; queda en riesgos. La carrera entre dos altas simultáneas está en §4.3.
- **Álbum: ninguno en M7.** `CandidateTrack` trae `album_title` pero no `browse_id`, y casar un álbum por título es justo el error de la etapa E del baseline (D-108). La pista queda sin `album_track`; el álbum llega cuando se materialice por su página (D-08) o por una importación.

#### 1.2 Privilegios de escritura en el catálogo

Hoy el rol `app` solo tiene `SELECT` sobre el catálogo (`0006_catalog.py:331-333`). RS necesita escribir en **tres** tablas. **P6 añade, en una migración nueva, exactamente:**

```sql
GRANT INSERT ON artist, track, track_artist TO "<rol app>";
```

**Y nada más.** Ni `UPDATE` ni `DELETE` en ninguna de las tres, ni ningún privilegio sobre `album`, `album_track`, `audio_asset`, `track_asset` ni `demo_catalog_row`. Por qué basta:

- `INSERT … ON CONFLICT DO NOTHING` (§4.3) solo exige `INSERT`; `DO UPDATE` exigiría `UPDATE`, y por eso no se usa.
- `INSERT … RETURNING` exige `SELECT` sobre las columnas devueltas, que `app` ya tiene.
- Deshacer una alta perdida (§4.2, paso 5) es un **rollback**, no un `DELETE`: no hace falta borrar.
- `track_recording` ya es escribible por `app` (lo escribe el matching), y la auditoría también; no cambian.
- `melora_worker` sigue sin privilegios sobre el catálogo (ADR-0004 §7.1).

Corregir (rebind, merge, split) sí necesitará `UPDATE`/`DELETE`, y eso es de M24, con su propio rol o su propia decisión; no se adelanta aquí.

### 2. Duplicados de pista canónica

**Decisión: antes de crear, solo se busca por `video_id` (R0). No se busca por texto, ni exacto ni aproximado.** Si dos usuarios eligen dos `video_id` distintos de la misma canción, **salen dos pistas canónicas**. Es una consecuencia aceptada y la corrige el **merge** de ADR-0001 §9.

Por qué no la búsqueda por clave exacta (opción 5):

- **Es R2 sin sus guardas.** `title_normalized` + artista + `variant_key` + Δ duración es la entrada del scoring de M11; quitarle el score y las degradaciones de §6.3 lo hace **más** permisivo, no menos. Sería el scoring por la puerta de atrás, que D-142 excluye.
- **Un merge automático equivocado es peor que un duplicado.** Dos grabaciones distintas con el mismo título y artista y duración parecida (versión de álbum y de single, una remasterización que el baseline trata como cosmética, ADR-0001 §3) se fundirían **sin nadie a quien preguntar**, y la pista que el usuario eligió no sería la que suena. D-33: ante duda razonable, se pregunta; aquí no hay a quién. Un duplicado, en cambio, es visible y reversible sin pérdida.
- **Encima, no cabe en el esquema:** con `UNIQUE(track_id)` en `track_recording`, reutilizar una pista existente obligaría a **descartar** el `video_id` elegido, que es lo contrario de D-142 («confirma su `video_id`»).

**Lo que sí mitiga el duplicado, sin decidir identidad:** la búsqueda enseña primero lo local, y «On your server» sale encima; el usuario ve la pista que ya existe antes de pedir otra. Detectar posibles duplicados para un administrador (misma clave exacta, sin actuar) es trabajo de M24, no de M7.

**El duplicado tiene una segunda consecuencia, que cierra D-152:** si una pista de álbum sin audio y una pista creada por RS acaban siendo la misma canción, M11/M12 pueden proponer para la primera **el mismo `video_id`** que ya es de la segunda. Eso choca con el índice único del §4. Qué hace cada escritor está en §4.1.

### 3. Privacidad

#### 3.1 Lo que se decide aquí

1. **La entrada en el catálogo ya delata algo, y se acota a eso.** Que exista una `Track` sin audio revela que **alguien** buscó y eligió esa canción. Es el mismo orden de revelación que D-83 acepta para `AVAILABLE` («que el audio exista no revela quién lo pidió»): se revela el **qué**, nunca el **quién**, y **sin marca de tiempo**. No se promete «nunca el cuándo»: quien observe el catálogo en dos momentos distintos puede inferir que algo apareció entre ellos, y eso no se puede impedir sin ocultar el catálogo. Lo que sí se garantiza:
   - **`track.created_at` ni `artist.created_at` entran en el contrato compartido** (ni en filas de búsqueda, ni en Catalogue, ni en ninguna ordenación visible tipo «añadidas recientemente» del catálogo compartido). Una marca de tiempo junto a una pista sin audio es actividad de otro con reloj.
   - **Ninguna ordenación visible depende del orden de alta.** Los identificadores de `track`, `artist`, `track_artist` y `track_recording` siguen siendo **UUIDv4** (`uuid.uuid4()`), y P6 **no** puede pasarlos a UUIDv7 ni a nada ordenado por tiempo: un UUIDv7 lleva la marca de tiempo dentro y filtraría el «cuándo» por el `id`, incluso en un desempate. Ver también §3.4.
   - **Nada de la pista apunta a su solicitante.** El vínculo usuario ↔ pista vive solo en la solicitud (`job_requester`, `bulk_download_item`, ADR-0005) y en la auditoría (§5.2), nunca en `track`, `artist` ni `track_recording` (`resolution_id` queda `NULL` en este camino).
2. **El artista nuevo** que se cree con la pista revela lo mismo, y **se oculta igual que la pista (extensión de D-150 a los artistas):** un artista **no aparece** en Catalogue (`catalog/queries.py:213-225`, que hoy los lista todos) **ni** en la búsqueda local mientras **todas** sus pistas estén sin audio **y** no tenga ningún álbum. La condición es estructural, sin columna de procedencia (que sería otra marca sobre quién lo creó): un artista entra en esas listas si tiene **al menos un `album_track`** de algún álbum suyo **o al menos una pista con audio** (`track_asset`). Se formula así, y no como «creado por RS», para no esconder a los artistas del catálogo de demostración, que tienen álbumes aunque sus pistas no tengan audio (D-08). Un artista de RS no tiene álbum en M7 (§1.1), así que queda oculto hasta que alguna pista suya tenga audio. Su página directa por `id` no se enumera desde ningún sitio; P6 decide si además responde 404 mientras esté oculto, y lo deja escrito.
3. **La proyección por pista de ADR-0005 §16.1 no cambia.** Para quien no tiene relación propia, una pista materializada por otro y sin audio es **`NOT_AVAILABLE` con Download**, haya o no un job en vuelo. Si la pide, R0 la reutiliza y E3 lo adjunta al job existente (D-83). Nunca ve «Downloading» ni «Matching» de otro.
4. **El caso del §1 —materializada, sin job porque la cuota rechazó— es indistinguible** para los demás de una que está bajando para otros: las dos son `NOT_AVAILABLE`. Es lo que D-83 exige.

#### 3.2 En qué sección sale una pista sin audio que dio de alta otro — **cerrada por D-150**

Era la subpregunta de Q5 (`m7-search.md` §6). **El owner eligió la opción B (D-150):** una pista que **otro** usuario dio de alta desde la búsqueda y que **aún no tiene audio** sale en **«Not on your server yet»** hasta tenerlo, como cualquier resultado externo. Pulsar Download sobre ella cae en R0 y reutiliza la pista, sin duplicado.

Referencia de producto que se usó: Spotify no tiene el caso (un solo catálogo). Lo más parecido es Apple Music con biblioteca + catálogo, que separa «lo tuyo» de «lo del catálogo» por **disponibilidad para ti**, no por quién lo añadió. Esa referencia es por analogía, no medida.

Opciones que se descartaron: **A** (salir en «On your server» como no disponible, que revela en la sección local que alguien la eligió) y **C** (no salir en ninguna búsqueda, que obligaría a ocultar un resultado legítimo del proveedor).

**Regla de P3 que se deriva:** «On your server» = pistas `AVAILABLE` o con relación propia viva del usuario; **lo demás es externo**. El filtro de «Not on your server yet» deja de ser «excluir los `video_id` con `track_recording`» y pasa a ser «excluir los `video_id` cuya pista sea `AVAILABLE` o tenga relación propia viva del usuario». La misma regla vale para los artistas (§3.1.2).

#### 3.3 Sin oráculo: R0 y RS responden igual

El endpoint (§6) **no** puede servir para preguntar «¿alguien ha pedido ya este `video_id`?». Por eso:

- **Misma forma.** La respuesta de un clic que acaba en R0 y la de uno que acaba en RS tienen **el mismo código, los mismos campos y la misma estructura**: el `track_id` (que tras el clic es una relación propia, así que verlo es legítimo) y el estado de la solicitud propia, proyectado por ADR-0005 §16.1. Nada en la respuesta dice si la pista se creó o se reutilizó. Los errores (permiso, ritmo, cuota, `video_id` inválido, vídeo no oficial, sin duración, proveedor caído) son también los mismos en los dos caminos.
- **Mismo tiempo.** El camino R0 **no** se salta la llamada al proveedor: el endpoint **siempre** lee el `video_id` del proveedor y aplica D-153 **antes** de mirar R0 (§6, pasos 5-6). Así los dos caminos hacen la misma E/S externa, que es lo que domina el tiempo, y un vídeo no oficial se rechaza igual exista o no en el catálogo. La diferencia que queda —unas pocas filas insertadas dentro de la transacción— es ruido frente a la llamada al proveedor; no se añaden retardos artificiales.
- **Fila externa.** Bajo D-150, la fila de «Not on your server yet» de una pista ya dada de alta por otro y sin audio **no se distingue** de la de un `video_id` que no existe: **sin `track_id`**, con los metadatos del proveedor (no los del catálogo) y la misma acción Download.
- **Auditoría.** RS audita y R0 no (§5.2), pero la auditoría solo la ve un administrador: no es una diferencia observable para el usuario.

#### 3.4 Orden de la búsqueda local

La búsqueda local (P3) ordena **solo por relevancia** (similitud `pg_trgm` contra la consulta) con desempate por `id` (UUIDv4, aleatorio). **Nunca** por `created_at`, por fecha de alta, por popularidad ni por número de reproducciones o solicitudes: cualquiera de esos órdenes convierte la posición de una fila en actividad de otros usuarios. Es requisito para P3, con su prueba.

### 4. Concurrencia e idempotencia

**La clave de convergencia de la materialización es el `video_id`, y la garantiza un índice único, no un lock.**

#### 4.1 Todo escritor de `track_recording` ante un `video_id` que ya es de otra pista (D-152)

**Regla para todos: se descarta ese candidato y se prueba otro, o la pista queda pendiente. Nunca falla** (ni 5xx, ni `DatabaseUnavailableError`). El duplicado que causó el choque lo fusiona M24.

**Mecanismo común, en el store.** `record_confirmed_match` deja de devolver un booleano y devuelve un resultado de **tres** valores: **afirmada**, **rechazada por precedencia** (la de hoy) y **`video_id` ya de otra pista**. Para detectar el tercero sin abortar la transacción de quien llama, la sentencia va dentro de un **`SAVEPOINT`** (`connection.begin_nested()`), y la `IntegrityError` se trata **solo** si la restricción violada es el índice único nuevo (por su nombre, con el `_violated_constraint` que ya existe; cualquier otra violación se sigue relanzando, como pide CR-10). Con el savepoint deshecho, la transacción exterior sigue viva y quien llama decide. El nombre del índice lo fija P6 (p. ej. `uq_track_recording_video`); el nombre del valor del resultado, también.

Además, **las lecturas de candidatos excluyen de antemano** los `video_id` que ya tienen `track_recording` de **otra** pista. Es lo que hace que «se prueba otro» sea normal y no una excepción; el savepoint queda para la carrera entre la lectura y la escritura.

Por escritor:

| Escritor | Dónde | Qué hace ante la colisión |
|---|---|---|
| Confirmación automática (`RESOLVED_AUTO`) | `MatchingService.request`, `service.py:284` | Los candidatos ya ocupados por otra pista **se excluyen antes de puntuar**, así que el scoring elige otro o no elige ninguno. Si aun así la escritura choca (carrera), el expediente **no** queda `RESOLVED_AUTO`: se guarda pendiente (`NEEDS_CHOICE`) con los candidatos restantes, o sin candidatos si no queda ninguno, y **no se audita una afirmación** que no se hizo. La respuesta es el estado del expediente, nunca un 5xx. |
| «Needs your pick» (`choose`) | `MatchingService.choose`, `service.py:481` | Los candidatos ocupados por otra pista **no se ofrecen** al leer el expediente. Si el usuario elige uno que se ocupó entre medias, se **descarta** ese candidato, la elección **no** se confirma, el expediente sigue `NEEDS_CHOICE` y se responde con su estado real **sin ese candidato** —la misma forma que `_LostTheRace` → `_raise_real_state`—, con un error de dominio 4xx que diga «esa versión ya no está disponible, elige otra». **Nunca** `DatabaseUnavailableError`. No se audita una elección confirmada. |
| RS (este ADR) | `materializeSearchResult` | Ya cubierto: `ON CONFLICT (video_id) DO NOTHING`; si pierde, rollback y R0 sobre el ganador (§4.2). Una pista nueva no puede chocar por `track_id`. |
| Rebind `asserted` (§5.3, ADR-0001 §9) | M24 | No existe hoy. Cuando exista, **no** reasigna un `video_id` que es de otra pista: ese caso no es un rebind sino un **merge**, y la operación lo rechaza con un error de dominio que lo diga. M24 lo diseña; la regla queda fijada aquí. |

**Pruebas exigibles a P6**, contra PostgreSQL real y vistas en rojo quitando la exclusión y el savepoint:

- **`request`:** pista A con candidato `v` ya mapeado a la pista B ⇒ el expediente de A no queda `RESOLVED_AUTO` con `v`, no hay 5xx, B conserva `v` intacto, y no hay entrada de auditoría de afirmación para A. Incluye el caso de carrera (la fila de B aparece entre la lectura y la escritura), que es el que prueba el savepoint.
- **`choose`:** expediente `NEEDS_CHOICE` de A cuyo candidato `v` pasa a ser de B antes de elegir ⇒ respuesta 4xx de dominio (no `DatabaseUnavailableError`, no 5xx), expediente sigue `NEEDS_CHOICE`, `v` sigue siendo de B, y la lectura del expediente ya no ofrece `v`.

#### 4.2 Índice, migración y transacción de RS

1. **P6 añade un índice único sobre `track_recording.video_id`** (migración nueva). Es lo que ADR-0001 §2 ya afirmaba y el esquema no hacía. La migración **comprueba antes** si hay `video_id` repetidos y, si los hay, **falla** en vez de resolverlos: decidir cuál se queda es una corrección, no algo que una migración haga sola. Pero no deja al owner sin salida:
   - **El error lista**, por cada `video_id` repetido, el `video_id`, los `track_id` que lo comparten y el título de cada pista, para que se pueda decidir sin otra consulta.
   - **Procedimiento SQL documentado** (lo escribe P6 en la propia migración o en `docs/`, y se ejecuta con el **rol de migración**, no con `app`): por cada `video_id` repetido, elegir la pista que se queda —preferir la que tenga audio (`track_asset`) y, entre iguales, la de mayor `confidence_rank`— y, en una transacción, `DELETE FROM track_recording WHERE id = <perdedora>`. La pista perdedora vuelve a `metadata_only` (sin identidad confirmada) y la próxima resolución la tratará con §4.1. Si la perdedora tiene audio propio, el procedimiento lo dice y se detiene: ese caso es un merge (M24), no un borrado.
   - **En desarrollo**, la alternativa es reiniciar la base de desarrollo y volver a sembrar.
   - **Medido el 2026-10-14 en la base de desarrollo del owner: 0 `video_id` repetidos entre 5 grabaciones.** El camino de fallo es real y se prueba, pero hoy no se dispara.
2. **Una transacción, en este orden**, después de leer al proveedor (§1.1) y sin ninguna E/S dentro:
   1. R0: si el `video_id` ya tiene `track_recording` ⇒ devolver su `track_id` (siguiendo `merged_into_id`, ADR-0001 §9) y terminar.
   2. Reutilizar o crear el `artist` (§4.3).
   3. Insertar la `track` y su `track_artist`.
   4. `INSERT INTO track_recording … ON CONFLICT (video_id) DO NOTHING RETURNING id`.
   5. Si no devuelve fila, otra petición ganó: **se deshace la transacción entera** —la `track`, su `track_artist` y el `artist` recién creados desaparecen con ella, sin huérfanos y sin necesitar `DELETE`— y se relee por `video_id` el `track_id` ganador. Es la misma forma que `_LostTheRace` en `MatchingService.choose`.
   6. Escribir la auditoría (§5.2) **en la misma transacción**.
3. Después, `ensurePlayable(track_id, …)` con su idempotencia de siempre: dos usuarios que llegan a la vez acaban con **una** pista, **un** job y **dos** `job_requester` (ADR-0005 §3 paso 5).

**Por qué no un advisory lock.** El índice único es la invariante; la carrera es rara (dos personas eligiendo el mismo vídeo en el mismo instante) y perderla cuesta un rollback barato. Un lock nuevo (`classid` 6 por `crc32(video_id)`) solo ahorraría ese rollback a cambio de otra entrada en `advisory-lock-keys.md` y otra regla de orden de adquisición. Si la medición demuestra lo contrario, se añade ahí, con su entrada en el registro.

**Prueba exigible a P6:** dos materializaciones concurrentes del mismo `video_id` contra PostgreSQL real dejan **una** `track`, **una** `track_recording` y ningún `artist` huérfano. Debe verse en rojo quitando el índice único.

#### 4.3 Carrera de artistas: se acepta por escrito

Dos altas simultáneas de `video_id` **distintos** del mismo artista nuevo no chocan en `track_recording` y pueden crear **dos** artistas homónimos, porque `artist.name_normalized` no es único (`0006:152`). **Se acepta, y no se añade un índice único sobre `(name_normalized, normalizer_version)`.** Por qué:

- Un índice así prohibiría para siempre dos artistas homónimos **distintos**, que es justo lo que `artist.disambiguation` existe para permitir, y lo prohibiría también a los escritores futuros (materialización por página de álbum, D-08; importación), que sí pueden tener con qué distinguirlos. Sería convertir una regla gruesa y provisional de RS en una restricción del esquema.
- La consecuencia de perder la carrera es la misma que la de §2: un duplicado visible y reversible, que corrige el merge de M24.

Lo que lo hace convergente: la regla de reutilización de §1.1 elige **el `id` menor** entre los homónimos, así que, perdida la carrera una vez, **todas las altas posteriores** de ese artista van al mismo y el duplicado no crece. **Prueba exigible a P6:** con dos artistas homónimos ya sembrados (mismo `name_normalized` y `normalizer_version`), una alta RS de ese artista los reutiliza y elige el de `id` menor, y no crea un tercero. Debe verse en rojo quitando el `ORDER BY id`.

### 5. Quién puede hacerlo y cómo se corrige un error

#### 5.1 Permiso

**`downloads.request`** (D-35), sin permiso nuevo, y **comprobado antes de escribir en el catálogo compartido y antes de llamar al proveedor**, no solo dentro de `ensurePlayable`: un usuario sin permiso no puede dar de alta pistas aunque luego no se le deje descargarlas, ni gastar llamadas al proveedor. Se declara con **`requires_permission(Permission.DOWNLOADS_REQUEST)` en el decorador de la ruta**, como dependencia de FastAPI, que se ejecuta **antes** del cuerpo del manejador (`capability.py:82`; es como lo hace `POST /api/v1/me/downloads`). No vale comprobarlo dentro del manejador después de la llamada al proveedor. Es el mismo razonamiento de ADR-0005 §12 para el lote: Download es Download.

**Asimetría que se deja dicha:** `choose_version` exige `downloads.manage.own` (`interfaces/http/track_row.py:191`), porque resuelve una solicitud **ya hecha**. Este botón es **la solicitud** —que además confirma, por D-142—, así que le corresponde `downloads.request`.

#### 5.2 Auditoría

Se reutiliza la de M5b sin rediseñarla: **una `AuditAction` nueva** (p. ej. `CATALOG_SEARCH_RESULT_CONFIRMED`) con el actor (`load_audit_actor`), el recurso (`track`) y el `video_id` en el resumen de cambio, **en la misma transacción** que la identidad y **no *best effort***, por la misma razón escrita en `choose`: afirmar una identidad sobre la pool global es una acción cuya evidencia es el punto. Solo se escribe cuando RS **crea** la identidad; el camino R0 no afirma nada y no audita. Visible solo con permiso administrativo; seudonimizada al borrar la cuenta (D-85).

#### 5.3 Corrección

**No hay camino nuevo.** Se corrige con las operaciones de ADR-0001 §9 —**rebind** (otra grabación para la misma pista), **merge** (dos pistas que son la misma, el caso del §2 y de D-152) y **split**—, que escriben `confidence = asserted` y por tanto ganan a `matched_manual` por `confidence_rank`. Un rebind nunca toma un `video_id` que es de otra pista (§4.1): eso es un merge. La auditoría de §5.2 dice quién confirmó qué y cuándo, que es lo que el administrador necesita para decidir.

**Esas operaciones no tienen pantalla ni endpoint hoy.** Llegan en **M24** (los comentarios del código lo llaman «M24a»). Hasta entonces, un clic equivocado **se queda** para todos, que es la consecuencia que el owner aceptó en D-142. Este ADR no diseña esa pantalla.

### 6. El endpoint y su ritmo

**Endpoint: `POST /api/v1/me/downloads/search-result`**, cuerpo `{"video_id": "<11 caracteres>"}`. Es una ruta **nueva** y **no hereda ningún limitador**, así que lleva el suyo. Orden obligatorio, y cada paso corta antes del siguiente sin escribir nada:

1. **Permiso:** `requires_permission(Permission.DOWNLOADS_REQUEST)` como dependencia de la ruta (§5.1).
2. **Validación del cuerpo:** `video_id` contra `^[A-Za-z0-9_-]{11}$` en el modelo de la petición (422 si no).
3. **Limitador propio, por usuario, de como mucho 10 por minuto**, antes de cualquier llamada al proveedor. La cifra sale de `_RESOLUTION_RATE_LIMIT_PER_MINUTE = 10`, que es el que ya protege la otra ruta que llama al proveedor por clic; **no** se reutiliza el de 30/min de `POST /me/downloads`, que se calibró suponiendo que no se llama a ningún proveedor (`app.py:253-260`). Cubre todos los clics, acaben en R0 o en RS (§3.3). Si el limitador de `POST /me/downloads` y este comparten cubo o no lo decide P6; lo que no puede pasar es que este quede por encima de 10/min.
4. **Admisión y cuota (D-57), como comprobación de lectura**, antes de dar de alta: si `ensurePlayable` no admitiría la solicitud de este usuario (cuota de solicitudes activas llena, o la regla de admisión que corresponda), se responde con ese mismo rechazo y **no se llama al proveedor ni se escribe nada**. La carrera residual con la cuota está en §1.
5. **Proveedor**, fuera de toda transacción: el método nuevo de §1.1, que vuelve a validar el `video_id`.
6. **D-153 y duración:** `videoType` permitido, `playabilityStatus` correcto, duración presente. Si no, rechazo explícito sin escribir.
7. **Materialización** (§4.2): R0 o RS.
8. **`ensurePlayable(track_id, …)`** (ADR-0005 §3, sin cambios).

La respuesta es la misma en forma en R0 y en RS (§3.3).

## Rationale

- Cumple D-142 literalmente: el clic confirma ese `video_id`, sin scoring, y reutiliza si ya está mapeado.
- No toca la regla de admisión de M13: lo que entra en `ensurePlayable` sigue siendo un mapeo confirmado.
- Reutiliza piezas que ya existen —`matched_manual`, `confidence_rank`, la auditoría de M5b, la proyección de §16.1, la forma de la carrera de `choose`, `requires_permission`, el limitador por usuario— en vez de abrir otras.
- Lo único nuevo en el esquema es un índice que ADR-0001 ya daba por hecho y el mínimo privilegio de `INSERT` que la escritura exige.
- El índice único deja de ser un riesgo para el matching existente porque cada escritor tiene escrito qué hace al chocar (D-152).

## Consequences

### Positive

- Download desde la búsqueda reutiliza M13 entero; no hay segundo motor de descarga (ADR-0003 frontera 12).
- El catálogo compartido nunca recibe metadatos del cliente, ni de vídeos de usuarios (D-153).
- `(provider, video_id)` pasa a ser único de verdad, también para M11 y M12.
- El endpoint no es un oráculo de qué han pedido otros (§3.3).

### Negative / trade-offs

- **Duplicados de pista canónica**: la misma canción elegida desde dos `video_id` da dos pistas, visibles en el catálogo hasta que un administrador las fusione, y sin herramienta para hacerlo hasta M24.
- **El matching de una pista puede quedarse pendiente** porque su mejor versión ya es de un duplicado (D-152), hasta que M24 los fusione.
- **Un clic equivocado se queda para todos hasta M24** (aceptado en D-142).
- **Artistas homónimos se funden** por nombre normalizado; y, a la inversa, una carrera puede crear **dos** artistas homónimos, que no crecen a más (§4.3).
- **Pistas sin álbum** desde este camino, hasta que el álbum se materialice por otro; sus artistas quedan ocultos hasta tener audio (§3.1.2).
- **Una llamada al proveedor por clic, siempre**, también cuando acaba en R0 (§3.3), contra el mismo presupuesto acotado de `m7-search.md` §4.1 y bajo un límite de 10/min por usuario.
- **Videoclips no oficiales y subidas de usuarios no se pueden pedir** desde la búsqueda (D-153).
- La existencia de la pista revela que alguien la eligió (el qué, no el quién, y sin marca de tiempo; §3.1).
- `app` pasa a poder insertar en `artist`, `track` y `track_artist`.

## Qué queda abierto

1. ~~§3.2, sección de una pista sin audio que dio de alta otro~~ — **cerrada por D-150** (opción B). Ya no bloquea P3.
2. ~~Cómo se limpian los `video_id` repetidos si la migración los encuentra~~ — **cerrado en §4.2**: error que los lista, procedimiento SQL con el rol de migración, o reinicio de la base en desarrollo. Hoy hay 0.
3. Detección de posibles duplicados para administradores (sin actuar sobre la identidad), y la fusión de los que causen D-152: M24.
4. Los nombres exactos del método nuevo del proveedor, de la `AuditAction`, del índice único, del valor nuevo de `record_confirmed_match` y de los errores de dominio los fija P6.
5. Si un artista oculto (§3.1.2) responde 404 a su página directa: lo decide P6 y lo deja escrito.

## Validation / revisit trigger

- P6 entrega la prueba de concurrencia del §4.2, vista en rojo sin el índice.
- P6 entrega las pruebas de colisión del §4.1 en **`request`** y en **`choose`**, vistas en rojo sin la exclusión y el savepoint.
- P6 entrega la prueba de artistas homónimos del §4.3, vista en rojo sin el `ORDER BY id`.
- P6 entrega pruebas de: R0 reutiliza sin reescribir la confianza existente; sin `downloads.request` no se escribe nada en el catálogo **ni se llama al proveedor**; con la cuota llena no se escribe nada ni se llama al proveedor; el limitador corta el undécimo clic en un minuto antes del proveedor; un `video_id` inválido se rechaza en la ruta **y** en el método del proveedor; un `videoType` fuera de la lista o un `playabilityStatus` distinto de `OK` no escribe nada; sin duración no se crea pista; la auditoría se escribe en la misma transacción y su fallo deshace la identidad; la respuesta de R0 y la de RS tienen la misma forma; el rol `app` no tiene `UPDATE` ni `DELETE` sobre `artist`, `track` ni `track_artist`; un artista con todas sus pistas sin audio y sin álbum no sale en Catalogue ni en la búsqueda local.
- P3 entrega la prueba de que la búsqueda local ordena solo por relevancia (§3.4) y aplica el filtro de D-150 (§3.2).
- Revisar si los duplicados del §2 resultan frecuentes en uso real: entonces la detección de M24 sube de prioridad, y no la deduplicación automática.
- Revisar §4.2 (lock frente a rollback) si las métricas muestran carreras perdidas frecuentes.
