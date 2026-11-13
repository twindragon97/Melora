# ADR-0020: Un resultado externo de la búsqueda pasa a ser una pista confirmada del catálogo compartido

- Status: Accepted (enmendado tres veces el 2026-10-14: la primera para cerrar el BLOCK de revisión de código y auditoría de seguridad; la segunda para cerrar el BLOCK de revisión acotado a §4.1 y escribir las condiciones de la auditoría —tope diario, cupo del proveedor, ocultación de artistas—; la **tercera** para cerrar el BLOCK de revisión sobre el contrato con el cliente de «Needs your pick» (§4.1.4, §4.1.6), fijar el reintento y la guarda de §4.1.3, y cumplir la condición del PASS de la auditoría: el tope cuenta R0 y RS (D-154, §6.2), un clic en vuelo por usuario (§6) y el cupo liberado al terminar el hilo (§6.1). **Cerrado el 2026-10-14: PASS de revisión de código (quinta pasada, sobre las correcciones de texto de `c6b0340`) y PASS de auditoría de seguridad (cuarta pasada); los agentes de código ya pueden tocar M7 P6**, D-142)
- Date: 2026-10-14
- Revisión posterior (2026-10-15): una canción con dos `video_id` (audio ATV y videoclip OMV): las páginas de álbum usan la lista de audio y el Download rechaza los videoclips (D-162). Ver **ADR-0021**; sustituye la nota de «Qué queda abierto» 6 sobre «una llamada por clic» sólo en lo que ADR-0021 cambia.
- Revisión posterior (2026-10-15, revisión del alta): §1.1 pide derivar el `VariantDescriptor` del título; **aún no hay extractor de variante** en el catálogo, así que la materialización fija `version_type = original` y `version_label` vacío. Un «X (Live)» entra como original hasta que M11 añada la extracción. No rompe la deduplicación, que va por `video_id`.
- Revisión posterior (2026-10-15, revisión de código del tramo de identidad): en §4.1.4, el motivo sintético al leer se aplica a **toda** fila ocupada, también a las que traían un motivo de **filtro**; si no, una descartada por filtro que se ocupó después seguía ofreciéndose a mano (CR-2) y cada toque daba 409. La base no cambia: solo la respuesta pierde el motivo de filtro de esa fila.
- Revisión posterior (2026-10-14, ajuste de D-149): una pista de RS **no tiene álbum**, así que todo consumidor de la fila de pista del catálogo tolera `album = null` (servidor: la fila lo emite en vez de ocultar la pista; cliente: sin álbum, subtítulo solo con el artista y sin «Ir al álbum»). §1.1 no cambia.
- Revisión posterior (2026-10-14, D-155): las **páginas externas de artista y álbum** que abre la búsqueda son **vistas de solo lectura** del proveedor (`m7-search.md` §3.1.1); no escriben en el catálogo, y un Download desde ellas es el mismo clic R0/RS de §5–§6. **§1.1 no cambia**: RS sigue sin materializar álbumes ni escribir `album_track`. Lo que añaden es una frontera de entrada nueva (`browse_id`), validada como `video_id`.
- Decisión de producto que registra: **D-142** (M7, Q6 de `docs/specifications/m7-search.md` §6). **No la reabre**: este ADR fija **cómo** se cumple sin romper los invariantes.
- Enmienda: **ADR-0001 §5 y §5.1** (un peldaño nuevo en la escalera y una cuarta vía de confirmación) y **ADR-0005 §3 E1** y su «Qué queda abierto» 14 (cómo entra en el pipeline una petición que todavía no tiene `track_id`), **solo para el camino de la búsqueda**. Además fija, para **todos** los escritores de `track_recording`, qué pasa cuando el `video_id` ya pertenece a otra pista (§4.1, D-152), y añade un motivo de descarte al matching de M11 (§4.1.2) con su contrato en el cliente de M12 (§4.1.6).
- Decisiones vinculantes que lo condicionan: **D-03** (pool global, estado privado), **D-08** (metadatos conocidos ≠ audio disponible), **D-33** («Needs your pick»; ante duda razonable se pregunta; los administradores corrigen después), **D-34** (cada uno ve solo sus solicitudes), **D-35** (`downloads.request`), **D-57** (cuota de solicitudes activas), **D-83** (estado global de adquisición ≠ estado visible; «en vuelo» colapsa en «no disponible»), **D-84** (`CandidateMatch` ≠ `ConfirmedCanonicalMapping`; `EnsureAvailability` único), **D-85** (auditoría seudonimizada), **D-142**, **D-150** (lo que otro dio de alta sin audio sale como externo), **D-152** (el matching descarta una versión que ya tiene otra pista; nunca falla), **D-153** (desde la búsqueda solo vídeos oficiales), **D-154** (tope de 100 al día, ajustable; cuenta cada Download aceptado sobre un resultado externo, sea R0 o RS).
- Hechos del código medidos el 2026-10-14 que este ADR usa:
  - `track_recording` (migración `0011`) tiene **`UNIQUE(track_id)`** pero sobre `video_id` solo un **índice no único** (`ix_track_recording_video`). ADR-0001 §2 afirma que `(provider, provider_id)` apunta a una sola entidad; **el esquema no lo garantiza hoy**.
  - **Diferencia anterior a este ADR, anotada para que nadie lea que ADR-0001 y el esquema coinciden del todo:** la misma línea de ADR-0001 (`docs/decisions/0001-canonical-music-identity.md:82`) admite **N** identidades externas por entidad, mientras que `0011` creó `UNIQUE(track_id)`: hoy una pista tiene **como mucho una** grabación. Este ADR no la resuelve; la usa (§2) y la deja dicha.
  - `track_recording.resolution_id` es **nullable** (`ON DELETE SET NULL`): una confirmación sin expediente cabe sin cambiar esa columna.
  - `store.record_confirmed_match` (`matching/store.py:221-243`) hace `INSERT … ON CONFLICT (track_id) DO UPDATE` con la precedencia `confidence_rank`: `asserted` > `matched_manual` > `matched_auto` (migración `0015`). **No contempla ningún conflicto sobre `video_id`**: con el índice único del §4 una colisión lanzaría `IntegrityError`.
  - Hoy esa colisión acabaría en: un **5xx** en `MatchingService.request` (la confirmación automática, `matching/service.py:284`; el `except IntegrityError` de `329-344` solo trata `_PENDING_INDEX` y relanza lo demás), y un engañoso **`DatabaseUnavailableError`** en `choose` (`service.py:481`, recogido por el `except SQLAlchemyError` de `545-546`). Son los dos únicos llamadores de `record_confirmed_match`.
  - En `request`, **`store.save` escribe el expediente antes** de `record_confirmed_match` (`service.py:273-290`), y después un `UPDATE` de estado lo deja `RESOLVED_AUTO` con `chosen_video_id` (`:291-299`). Cuando la identidad choca, el expediente ya está escrito.
  - `resolve()` es **pura**, sin base de datos: la fase 2 de `request` corre «sin conexión a la base» (`service.py:267-268`).
  - `Resolution.__post_init__` (`matching/models.py:295-299`, hallazgo CR-12) **prohíbe** un `NEEDS_CHOICE` sin alternativas: sin candidatos, el estado es `no_candidates`.
  - «Pendiente» es **solo** `needs_choice` (`store.find_pending_for_track`, `store.py:336-358`), y `uq_match_resolution_pending_per_track` (`service.py:237-242`) hace que cada Download devuelva **el mismo** expediente pendiente mientras exista.
  - `match_candidate` es **de solo inserción** para la aplicación: no hay `UPDATE` (`0012_matching_privileges.py:61-63`). `match_resolution.state` sí se actualiza (`_UPDATE_STATE_SQL`).
  - `DiscardReason` (`models.py:140-154`) y el CHECK `ck_match_candidate_discard_reason` (`0011:83-90`, `:195-198`) tienen **seis** valores. Y `ck_match_candidate_scored_xor_discarded` (`0011:202-205`) exige que una fila esté **o** puntuada **o** descartada, nunca las dos.
  - `choose` ofrece **también los descartados** (`service.py:453-473`, hallazgo CR-2): todo `video_id` del expediente es elegible a mano.
  - `_raise_real_state` lanza siempre `ResolutionNotPendingError(state)` (`service.py:550-570`).
  - `_violated_constraint` vive en el **servicio** (`matching/service.py:92`), no en el store.
  - El comentario de `matching/store.py:320` afirma que `rank` es `NULL` en los descartados.
  - La guarda del segundo candidato, `_wins_clearly` (`matching/resolver.py:465-492`), compara el mejor con el **segundo de la lista puntuada**: hay duda si la diferencia de puntuación no pasa de `runner_up_margin` **y** las etiquetas sustantivas difieren. `_sort_key` (`resolver.py:442-462`) ordena **primero por puntuación descendente**.
  - `_dossier_body` (`interfaces/http/routes/matching.py:165-189`) reparte las filas por `discard_reason`: `NULL` va a `candidates`, el resto a `discarded`. `_candidate_body` (`:127-162`) lleva `discard_reason` como texto y `score` anulable.
  - **Cliente de M12** (`MeloraClient/`): cada descartado de «Needs your pick» tiene `onTap: _choose(...)` (`lib/features/downloads/needs_pick_screen.dart:432`); `needsPickDiscardReason` (`lib/ui/strings/app_strings.dart:651-659`) traduce todo motivo desconocido como «Rejected by Melora's filters»; un código de error desconocido cae en el `default` de `lib/data/api/matching_repository.dart:221-226`, que lo convierte en `network`; y `needsPickMessageFor` (`needs_pick_screen.dart:121-135`) manda todo estado desconocido a «se identificó sola».
  - `MatchingService.choose` confirma en **una** transacción identidad + estado + auditoría (`AuditAction.MATCHING_RESOLUTION_CHOSEN`), y su guarda de seguridad es que el `video_id` **pertenezca al expediente del propio usuario** (`CandidateNotInDossierError`).
  - `AcquisitionService.ensure_playable` rechaza con `TrackIdentityNotConfirmedError` toda pista sin fila en `track_recording`.
  - `track.duration_ms_canonical` es `NOT NULL`; `CandidateTrack.duration_s` puede ser `None` (D-112: el estante *Top result* nunca la trae).
  - `MusicCatalogProvider` no tiene ninguna consulta por `video_id` salvo `duration_of`, que es **`get_song(video_id)`** leyendo `videoDetails.lengthSeconds` (`providers/youtube_music.py:176-203`).
  - El proveedor es **una** instancia con **un** semáforo y **un** executor de `_DEFAULT_MAX_CONCURRENCY = 4` plazas (`youtube_music.py:106`, `:137-140`) y un timeout de `_DEFAULT_TIMEOUT_S = 15.0` (`:112`). Lo comparten la búsqueda, el matching y `duration_of`.
  - El semáforo se suelta **al volver `asyncio.wait_for`** (`youtube_music.py:267-272`), no al terminar el hilo: tras un timeout, el hilo del executor sigue ocupado con la llamada colgada mientras el permiso ya está libre.
  - `interfaces/http/rate_limit.py` es **en memoria, de ventana fija y por proceso**: admite ráfagas de ~2× en el cambio de ventana y se multiplica por el número de procesos `api` (auditoría, 2026-10-14).
  - La cuota de D-57 **no tiene valor por defecto**: «ausente == sin cuota» (`platform/config.py:906-907`), para que no haya «una cuota inventada por quien escribe el servicio».
  - `audit_event` tiene índice parcial sobre `actor_user_id` (`0007_audit.py:426-431`) y sobre `(occurred_at, id)`.
  - `track.created_at` existe y es compartido.
  - El único escritor de `artist` hoy es `catalog/demo_seed.py`; no hay regla de reutilización de artistas que heredar.
  - **Privilegios:** la migración `0006_catalog.py:331-333` da al rol `app` **solo `SELECT`** sobre las tablas del catálogo (`_APP_READABLE_TABLES`: `artist`, `album`, `track`, `album_track`, `track_artist`, `audio_asset`, `track_asset`, `demo_catalog_row`). Hoy `app` **no puede** dar de alta ni un artista ni una pista.
  - `artist.name_normalized` solo tiene un índice **no único** (`ix_artist_name_normalized_id`, `0006:152`). Nada impide dos artistas con el mismo nombre normalizado.
  - `catalog/queries.py:213-225` (`_LIST_ARTISTS_*_SQL`) lista **todos** los artistas, sin condición de disponibilidad. Un álbum tiene `album.primary_artist_id` (`queries.py:230`).
  - «Audio disponible» en el código es `audio_asset.state = 'available'` a través de `track_asset` (`_PLAYABLE_ASSET_BY_TRACK_SQL`, `catalog/availability.py:42-54`); el esquema admite assets en `downloading`, `validating`, `missing` o `quarantined`.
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

- **Método nuevo en `MusicCatalogProvider`**: una consulta por `video_id` que devuelve un `CandidateTrack` o `None` si el proveedor no lo conoce, con la misma traducción desconfiada y los mismos topes que `search_tracks` (`_MAX_TEXT_LENGTH`, descartar antes que inventar; `m7-search.md` §4.2). **Valida el `video_id` con `^[A-Za-z0-9_-]{11}$` antes de llamar** y rechaza lo demás sin E/S: no confía en que la ruta lo haya hecho. Un fallo **lanza** (`ProviderError`), nunca devuelve `None` para decir «falló». Se llama **fuera** de toda transacción y de todo lock. Su cupo y su timeout están en §6.1.
- **Una sola llamada por clic: `get_song(video_id)`**, la misma que ya hace `duration_of` (`youtube_music.py:176-203`), leyendo más campos de la misma respuesta: `videoDetails.lengthSeconds` (lo único que hoy se lee, **medido**), y además el título, el autor, el `musicVideoType` y el `playabilityStatus`. **Que esos campos vengan en esa respuesta es inferido** de la forma de la respuesta del reproductor de YouTube que devuelve `ytmusicapi`, **no medido** en este ADR: P6 lo comprueba contra una respuesta real antes de escribir el método. Si alguno falta y hace falta una segunda llamada, P6 lo dice y se revisa este punto (el coste por clic se dobla y §6.1 tiene que contarlo). El método nuevo **sustituye** a `duration_of` en este camino; no se llama a los dos.
- **Solo vídeos oficiales (D-153).** El método nuevo devuelve también el `videoType` y el `playabilityStatus` que lee del proveedor, y la materialización **solo** acepta:
  - `videoType` en una **lista de permitidos**: `MUSIC_VIDEO_TYPE_ATV` (audio oficial) y `MUSIC_VIDEO_TYPE_OMV` (videoclip oficial). Cualquier otro valor —`UGC`, `PODCAST_EPISODE`, ausente o desconocido— se rechaza. Es una lista de permitidos, no de prohibidos: un tipo nuevo que YouTube añada queda fuera hasta que alguien lo admita.
  - `playabilityStatus.status == "OK"`. Cualquier otro estado (`UNPLAYABLE`, `LOGIN_REQUIRED`, ausente) se rechaza.
  - El rechazo es un error de dominio explícito (4xx), **sin escribir nada**. Los nombres exactos del error y del código los fija P6.
- **Topes de texto:** título y nombre de artista se cortan o se descartan con un tope de **500 caracteres** por campo (el `_MAX_TEXT_LENGTH` del proveedor; si ese valor no es 500, P6 lo iguala o aplica 500 aquí). El cliente los pinta **como texto plano**, nunca como HTML ni Markdown: siguen siendo texto de un tercero, aunque sea un canal oficial.
- **Sin duración no hay pista.** `duration_ms_canonical` es `NOT NULL` y ADR-0001 fija que desconocida ≠ cero. Si el proveedor no la da en esa llamada, la materialización **se rechaza con un error explícito**. No se inventa, y no se hace una segunda llamada para buscarla.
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
- Deshacer una alta perdida (§4.2, paso 6) es un **rollback**, no un `DELETE`: no hace falta borrar.
- `track_recording` ya es escribible por `app` (lo escribe el matching), y la auditoría también; no cambian.
- `match_candidate` **sigue siendo de solo inserción**: §4.1 está diseñado para no necesitar `UPDATE` sobre él.
- `melora_worker` sigue sin privilegios sobre el catálogo (ADR-0004 §7.1).

Corregir (rebind, merge, split) sí necesitará `UPDATE`/`DELETE`, y eso es de M24, con su propio rol o su propia decisión; no se adelanta aquí.

> **Enmienda 2026-11-13 (M24d, ADR-0043 decisión 3).** Queda decidido, y no es
> un rol nuevo: la escritura va en funciones `SECURITY DEFINER` propiedad de
> `melora_owner`, con `EXECUTE` solo para `melora_app`. **`melora_app` no
> recibe ningún `UPDATE` ni `DELETE` nuevo** sobre tablas existentes, y
> `melora_worker` sigue sin privilegios sobre el catálogo.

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
   - **`track.created_at` ni `artist.created_at` entran en el contrato compartido** (ni en filas de búsqueda, ni en Catalogue, ni en ninguna ordenación visible tipo «añadidas recientemente» del catálogo compartido). Una marca de tiempo junto a una pista sin audio es actividad de otro con reloj. **Tampoco en la respuesta del endpoint de §6** ni en ninguna otra respuesta: tras un clic que cae en R0, un `created_at` anterior al clic diría, con hora, que otro la dio de alta antes. P6 lo **confirma** recorriendo las respuestas que tocan `track` y lo deja en su informe (Validation).
   - **Ninguna ordenación visible depende del orden de alta.** Los identificadores de `track`, `artist`, `track_artist` y `track_recording` siguen siendo **UUIDv4** (`uuid.uuid4()`), y P6 **no** puede pasarlos a UUIDv7 ni a nada ordenado por tiempo: un UUIDv7 lleva la marca de tiempo dentro y filtraría el «cuándo» por el `id`, incluso en un desempate. Ver también §3.4.
   - **Nada de la pista apunta a su solicitante.** El vínculo usuario ↔ pista vive solo en la solicitud (`job_requester`, `bulk_download_item`, ADR-0005) y en la auditoría (§5.2), nunca en `track`, `artist` ni `track_recording` (`resolution_id` queda `NULL` en este camino).
2. **El artista nuevo** que se cree con la pista revela lo mismo, y **se oculta igual que la pista (extensión de D-150 a los artistas):** un artista **no aparece** en Catalogue (`catalog/queries.py:213-225`, que hoy los lista todos) **ni** en la búsqueda local salvo que cumpla **al menos una** de estas dos condiciones, ambas estructurales:
   - **(a) Tiene audio:** alguna pista suya (`track_artist`) tiene un `track_asset` cuyo `audio_asset.state = 'available'` — **la misma condición** que `_PLAYABLE_ASSET_BY_TRACK_SQL` (`catalog/availability.py:42-54`), no que exista la fila. Un asset en `downloading`, `validating`, `missing` o `quarantined` **no** hace visible al artista: si no, un job de RS en vuelo lo destaparía antes de tener audio, que es justo lo que D-83 colapsa en «no disponible».
   - **(b) Tiene un álbum suyo**, definido como: **aparece en `track_artist` de alguna pista que tiene `album_track`**. No se usa `album.primary_artist_id` (`queries.py:230`). Las dos definiciones ocultan igual a un artista de RS, porque RS no escribe `album_track` (§1.1); solo difieren para artistas del catálogo que son **solo invitados** (un *featuring* en un álbum de otro). Se elige la que **no** los oculta porque es lo que hace Spotify: un artista que solo aparece como invitado tiene su página con la sección «Appears On» (comportamiento visible de la aplicación, **no** documentación oficial; ver `.claude/rules/look-at-spotify-first.md`). `album_track` solo lo escriben la siembra de demostración, la materialización por página de álbum (D-08) y la importación, nunca un clic de búsqueda.

   La condición es estructural, sin columna de procedencia (que sería otra marca sobre quién lo creó), y por eso no esconde a los artistas del catálogo de demostración, que tienen álbumes aunque sus pistas no tengan audio (D-08). Un artista de RS no tiene álbum en M7 (§1.1), así que queda oculto hasta que alguna pista suya tenga audio. Su página directa por `id` no se enumera desde ningún sitio; P6 decide si además responde 404 mientras esté oculto, y lo deja escrito.
3. **Listados de pistas por artista (regla para todos, presentes y futuros).** Un artista **visible** puede tener pistas de RS sin audio: por ejemplo, un homónimo del catálogo de demostración al que RS reutilizó (§1.1). Si su página listara sus pistas sin filtro, la pista de RS saldría ahí y revelaría lo mismo que D-150 oculta en la búsqueda. Por eso: **todo listado plano de pistas por artista** —la página del artista hoy, y cualquier «Songs», «Top tracks» o equivalente que se añada después— **aplica el filtro de D-150**: una pista sale **solo si** es `AVAILABLE` (condición (a) de arriba), **o** tiene relación propia viva del usuario que mira, **o** llega por un `album_track` (pertenece a un álbum conocido, D-08). Es **la misma regla** que §3.2 fija para «On your server», con la tercera condición estructural de los artistas; no son dos definiciones. Las listas de pistas **de un álbum** no cambian: salen por `album_track` y ya cumplen la tercera condición.
4. **La proyección por pista de ADR-0005 §16.1 no cambia.** Para quien no tiene relación propia, una pista materializada por otro y sin audio es **`NOT_AVAILABLE` con Download**, haya o no un job en vuelo. Si la pide, R0 la reutiliza y E3 lo adjunta al job existente (D-83). Antes de pedirla nunca ve «Downloading» ni «Matching» de otro; lo que ve **después** de pedirla está en §3.3.
5. **El caso del §1 —materializada, sin job porque la cuota rechazó— es indistinguible** para los demás de una que está bajando para otros: las dos son `NOT_AVAILABLE`. Es lo que D-83 exige.

#### 3.2 En qué sección sale una pista sin audio que dio de alta otro — **cerrada por D-150**

Era la subpregunta de Q5 (`m7-search.md` §6). **El owner eligió la opción B (D-150):** una pista que **otro** usuario dio de alta desde la búsqueda y que **aún no tiene audio** sale en **«Not on your server yet»** hasta tenerlo, como cualquier resultado externo. Pulsar Download sobre ella cae en R0 y reutiliza la pista, sin duplicado.

Referencia de producto que se usó: Spotify no tiene el caso (un solo catálogo). Lo más parecido es Apple Music con biblioteca + catálogo, que separa «lo tuyo» de «lo del catálogo» por **disponibilidad para ti**, no por quién lo añadió. Esa referencia es por analogía, no medida.

Opciones que se descartaron: **A** (salir en «On your server» como no disponible, que revela en la sección local que alguien la eligió) y **C** (no salir en ninguna búsqueda, que obligaría a ocultar un resultado legítimo del proveedor).

**Regla de P3 que se deriva:** «On your server» = pistas `AVAILABLE` (con `audio_asset.state = 'available'`, §3.1.2 (a)) o con relación propia viva del usuario; **lo demás es externo**. El filtro de «Not on your server yet» deja de ser «excluir los `video_id` con `track_recording`» y pasa a ser «excluir los `video_id` cuya pista sea `AVAILABLE` o tenga relación propia viva del usuario». La misma regla vale para los artistas (§3.1.2) y para los listados de pistas por artista (§3.1.3).

#### 3.3 Sin oráculo antes del clic; lo que se ve después

El endpoint (§6) **no** puede servir para preguntar «¿alguien ha pedido ya este `video_id`?». Por eso:

- **Misma forma.** La respuesta de un clic que acaba en R0 y la de uno que acaba en RS tienen **el mismo código, los mismos campos y la misma estructura**: el `track_id` (que tras el clic es una relación propia, así que verlo es legítimo) y el estado de la solicitud propia, proyectado por ADR-0005 §16.1. Nada en la respuesta dice si la pista se creó o se reutilizó. Los errores (permiso, ritmo, clic en vuelo, tope diario, cuota, `video_id` inválido, vídeo no oficial, sin duración, proveedor caído u ocupado) son también los mismos en los dos caminos; el tope diario **cuenta y bloquea los dos** (§6.2).
- **Mismo tiempo.** El camino R0 **no** se salta la llamada al proveedor: el endpoint **siempre** lee el `video_id` del proveedor y aplica D-153 **antes** de mirar R0 (§6, pasos 5-6). Así los dos caminos hacen la misma E/S externa, que es lo que domina el tiempo, y un vídeo no oficial se rechaza igual exista o no en el catálogo. La diferencia que queda —unas pocas filas insertadas dentro de la transacción— es ruido frente a la llamada al proveedor; no se añaden retardos artificiales.
- **Fila externa.** Bajo D-150, la fila de «Not on your server yet» de una pista ya dada de alta por otro y sin audio **no se distingue** de la de un `video_id` que no existe: **sin `track_id`**, con los metadatos del proveedor (no los del catálogo) y la misma acción Download.
- **Auditoría.** Los dos caminos auditan, con acciones distintas (§5.2), y la auditoría solo la ve un administrador: no es una diferencia observable para el usuario.
- **Lo que sí se distingue, y no viene de este ADR.** La respuesta **inmediata** es igual, pero lo que el solicitante ve **después** puede no serlo: si su clic cae en R0 sobre una pista con un job **ya en marcha**, ADR-0005 E3 adjunta su solicitud a ese job, y su proyección propia (ADR-0005 §16.1) muestra progreso enseguida —puede pasar a «Downloading» o incluso a disponible mucho antes que una pista recién creada— y le dice que otro la pidió antes. Es la consecuencia de que un job sea único por pista (ADR-0005 E3), que este ADR no cambia. Lo que revela es que **alguien** pidió **esa** canción hace poco, nunca quién: el mismo orden de revelación que §3.1.1 ya acepta para la existencia de la pista. Por eso este apartado garantiza que el **endpoint** no es un oráculo, no que el progreso posterior sea idéntico.

#### 3.4 Orden de la búsqueda local

La búsqueda local (P3) ordena **solo por relevancia** (similitud `pg_trgm` contra la consulta) con desempate por `id` (UUIDv4, aleatorio). **Nunca** por `created_at`, por fecha de alta, por popularidad ni por número de reproducciones o solicitudes: cualquiera de esos órdenes convierte la posición de una fila en actividad de otros usuarios. Es requisito para P3, con su prueba.

### 4. Concurrencia e idempotencia

**La clave de convergencia de la materialización es el `video_id`, y la garantiza un índice único, no un lock.**

#### 4.1 Todo escritor de `track_recording` ante un `video_id` que ya es de otra pista (D-152)

**Regla para todos: ese candidato queda excluido y registrado como tal; se elige otro, o el expediente queda pendiente con lo que quede, o sin candidatos. Nunca falla** (ni 5xx, ni `DatabaseUnavailableError`), y **nunca queda un `NEEDS_CHOICE` sin nada que ofrecer** (CR-12). El duplicado que causó el choque lo fusiona M24.

Vocabulario de esta sección: un candidato está **ocupado** si su `video_id` tiene `track_recording` de **otra** pista. Un candidato es **elegible** si no está ocupado **y** no tiene el motivo de descarte nuevo de §4.1.2.

##### 4.1.1 Mecanismo común, en el store: sin savepoint, con un error propio

**Sustituye** a lo que decía la primera enmienda (un resultado de tres valores y un savepoint dentro del store).

- `record_confirmed_match` **conserva** su resultado de hoy (afirmada / rechazada por precedencia) y **no abre ningún savepoint**.
- Si el `INSERT` viola **el índice único nuevo** sobre `video_id` —y solo ese, identificado por su nombre con `_violated_constraint`; cualquier otra violación se sigue relanzando tal cual, como pide CR-10—, lo traduce a un **error de dominio propio** («ese `video_id` ya es de otra pista»; el nombre lo fija P6).
- **Dónde vive `_violated_constraint`.** Hoy está en el servicio (`matching/service.py:92`). Que el store lo importe del servicio invertiría la dependencia (el servicio depende del store, no al revés). **P6 lo mueve al store** —o a un módulo común de la capa de persistencia del matching, si otro llamador lo necesita— y el servicio lo importa de ahí. No se duplica.
- Tras ese error la transacción de quien llama **está abortada** en PostgreSQL. Cada llamador decide cómo salir: `request` con su savepoint (§4.1.3), `choose` deshaciendo la transacción entera (§4.1.4). El savepoint **solo** hace falta en `request` (punto D de la revisión).

##### 4.1.2 Un motivo de descarte nuevo, no elegible

**Un valor nuevo de `DiscardReason`** —nombre propuesto `taken_by_other_track`; el definitivo lo fija P6— para el candidato que **sobrevivió a los filtros y se puntuó**, pero estaba ocupado. Es la forma de que la exclusión quede **escrita** sin `UPDATE` sobre `match_candidate` y de que la decisión siga siendo reproducible desde lo guardado (invariante 4): omitir el candidato sin más rompería esa invariante.

- **Conserva su puntuación.** El candidato ocupado **sigue contando para la guarda del segundo candidato** (§4.1.3) y la decisión depende de su score, así que la fila guarda `score`, `breakdown`, `band` y `rank` como cualquier puntuada, **además** del motivo.
- **Prioridad de motivos.** Un candidato que ya descartó un filtro (palabra negativa, título, artista, duración, sin `video_id`, no disponible) **conserva su motivo**, con `score` nulo como hoy; el motivo nuevo solo se aplica a los **supervivientes** puntuados. Así, el motivo nuevo implica `score` no nulo, y los demás motivos implican `score` nulo.
- **Es la única excepción a CR-2.** CR-2 hace elegible a mano todo descartado, porque lo que decidió un filtro es una recomendación y la persona sabe más. Este motivo no es una recomendación: es un hecho del esquema (el índice único impide la confirmación). `choose` lo rechaza con el error de §4.1.4; la pantalla lo enseña entre los descartados, **sin** acción de elegir (§4.1.6).
- **Migración nueva** (la de P6, junto al índice único del §4.2):
  1. Sustituye `ck_match_candidate_discard_reason` por el mismo CHECK con **siete** valores.
  2. Sustituye `ck_match_candidate_scored_xor_discarded` por: si `discard_reason` es el motivo nuevo, `score IS NOT NULL`; si no, la regla de hoy `(discard_reason IS NULL) <> (score IS NULL)`. Se escribe como `CASE` dentro del CHECK, para que «puntuada y descartada» siga siendo imposible para los seis motivos de siempre.
  3. **`downgrade`** comprueba si hay filas con el motivo nuevo y, si las hay, **falla** con un error que las cuenta, en vez de borrarlas o reescribirlas: es la misma política de §4.2 (una migración no decide sola qué se pierde). Sin filas, restaura los dos CHECK de `0011`.
  4. `models.py`: `DiscardReason` gana el valor y `DiscardedCandidate` puede llevar el `ScoredCandidate` (solo con este motivo); `store.save` lo escribe con su puntuación.
  5. **El comentario de `matching/store.py:320`** («`rank` es `NULL` en los descartados») deja de ser verdad: con el motivo nuevo un descartado sí lleva `rank`. P6 lo corrige para que diga la regla de verdad (nulo en los seis motivos de filtro; presente con el motivo nuevo).

##### 4.1.3 Confirmación automática (`MatchingService.request`)

**Dónde se excluye: se le pasa al resolvedor el conjunto de `video_id` ocupados** (de las dos opciones que pedía la revisión). Se descarta la otra —una consulta dentro de la fase 2— porque rompería la pureza de `resolve()` (`service.py:267-268`) y sus pruebas unitarias, que no tocan la base.

- **Lectura previa, corta y sin transacción**, junto a la de la fase 1: `SELECT video_id FROM track_recording WHERE track_id <> :track_id`. Es el conjunto **global**, porque los candidatos no se conocen antes de llamar al proveedor. **Coste dicho**: hoy son 5 filas; crece con el número de pistas confirmadas. Disparador de revisión en «Validation».
- **`resolve(target, provider, settings, occupied)`** sigue siendo pura. Puntúa a **todos** los supervivientes, ocupados incluidos, y ordena con `_sort_key` como hoy. Después:
  - **El mejor elegible** es el primero de la lista ordenada que no está ocupado.
  - **La guarda del segundo candidato** se aplica al mejor elegible contra **sus vecinos por los dos lados** de la lista ordenada completa, ocupados incluidos. **«Lista ordenada completa» es `ranked`** (`resolver.py:95`): los supervivientes del filtro **más** los ocupados, y **nunca** los descartados por un filtro, que `_gather` lleva en una lista aparte. **Y se conserva el atajo de hoy**: con `settings.baseline_mode` o con `len(ranked) < 2` (`resolver.py:484`) no hay guarda, igual que ahora; P6 llama a `_wins_clearly` para cada par en vez de reimplementar la regla a la letra, o los resultados de M11 en modo baseline cambiarían (cuarta revisión de código, 2026-10-14):
    - **por encima**: **todos** los que tiene delante, que por definición son ocupados;
    - **por debajo**: el **inmediatamente siguiente**, ocupado o no, como hoy.

    Cada par se juzga con la regla de hoy de `_wins_clearly`, aplicada en valor absoluto: hay duda si la diferencia de puntuación **no pasa** de `runner_up_margin` **y** las etiquetas sustantivas difieren. Basta un par con duda para que **no** se elija en silencio (D-33). Por qué los dos lados: si un ocupado puntúa **por encima** del mejor elegible, pegado a él y con otras etiquetas, la duda sobre cuál es la canción es la misma que si puntuara por debajo; mirar solo al siguiente la dejaría pasar. Por qué **todos** los de encima y no solo el anterior: aunque `_sort_key` ordena primero por puntuación (y el anterior es el más cercano por arriba), el anterior puede tener las **mismas** etiquetas y otro más arriba, también dentro del margen, no; los que están fuera del margen no disparan nada, así que comprobarlos todos no cambia el coste. Con `occupied` vacío el mejor elegible es el primero, no tiene nadie encima, y la guarda es **exactamente** la de hoy: no cambia ningún resultado aprobado de M11.
  - **Estado:** `RESOLVED_AUTO` si el mejor elegible está en banda Alta y pasa la guarda; si no, `NEEDS_CHOICE` con los elegibles que hoy serían alternativas; y **si no queda ningún elegible, `NO_CANDIDATES`** (punto A; es lo que exige `Resolution.__post_init__`).
  - Los ocupados van a `discarded` con el motivo de §4.1.2 y su puntuación.
- **La carrera** (la fila de la otra pista aparece entre la lectura previa y la escritura; la ventana es la duración de la fase 2, segundos, porque la lectura es anterior a la búsqueda). **Como mucho dos intentos de confirmación automática**, cada uno en **su propio** savepoint:
  1. La fase 3 abre la transacción de siempre y, **dentro**, un **savepoint** (`connection.begin_nested()`) que cubre `store.save`, `record_confirmed_match` y el `UPDATE` de estado.
  2. Si `record_confirmed_match` lanza el error de §4.1.1, **se deshace el savepoint**: el expediente escrito como `RESOLVED_AUTO` con `v` desaparece, sin `UPDATE` sobre `match_candidate`. La transacción exterior sigue viva.
  3. Se recalcula la decisión **sin volver a llamar al proveedor**, con una función **pura** del resolvedor sobre los candidatos ya obtenidos y `occupied ∪ {v}` (mismas reglas de arriba: otro elegible en Alta que pase la guarda, `NEEDS_CHOICE` con los elegibles restantes, o `NO_CANDIDATES`).
  4. **Segundo intento.** Si esa decisión es `RESOLVED_AUTO` con otro candidato `w`, se escribe en un **savepoint nuevo, propio**, abierto para este intento: el primero ya se deshizo y no se reutiliza. Sin ese savepoint, un segundo choque abortaría la **transacción exterior** y el expediente no se podría escribir. Si la decisión no es automática, se escribe directamente en la transacción exterior: `store.save` de un `NEEDS_CHOICE` o un `NO_CANDIDATES` no toca `track_recording` y no puede chocar.
  5. **Si `w` choca también**, se deshace ese segundo savepoint y se escribe, en la transacción exterior, la decisión final calculada sobre `occupied ∪ {v, w}`, **forzada a no automática**: aunque quede un elegible en Alta que pase la guarda, el estado es `NEEDS_CHOICE` con los elegibles que queden; y si no queda ninguno, **`NO_CANDIDATES`** (CR-12). Esa escritura no llama a `record_confirmed_match`, así que no puede chocar: el bucle termina ahí. Forzarla a no automática es lo que acota el bucle sin un tercer savepoint: dos choques seguidos en una sola petición dicen que el catálogo está cambiando debajo y que preguntar es lo prudente (D-33).
  6. **No se audita una afirmación** que no se hizo. La respuesta es el estado del expediente, nunca un 5xx.
- **Un expediente pendiente que se quedó sin elegibles.** RS puede ocupar un `video_id` en cualquier momento, así que un `NEEDS_CHOICE` válido al guardarse puede no tener ningún elegible cuando la fase 1 lo encuentra (`find_pending_for_track`, `service.py:231`). En ese caso `request` **no** lo devuelve: lo pasa a **`expired`** con un `UPDATE` de estado guardado por `state = 'needs_choice'` (sobre `match_resolution`, que sí lo admite; nunca sobre `match_candidate`) y sigue con una resolución nueva, que registrará los ocupados con su motivo. `expired` y no `no_candidates` porque el expediente **sí** tuvo candidatos: lo que pasó es que lo ofrecido dejó de valer. Las lecturas del expediente para la pantalla y la proyección de la fila tratan igual a un `NEEDS_CHOICE` sin elegibles: **no** se proyecta como «Needs your pick» (no se enseña una hoja vacía), sino con su Download, que lleva a este camino. Esas lecturas no escriben.

##### 4.1.4 «Needs your pick» (`MatchingService.choose`)

- **Los ocupados no se ofrecen**: la lectura del expediente calcula la elegibilidad al leer, cruzando con `track_recording`, sin escribir. Una fila con el motivo de §4.1.2 tampoco se ofrece como elegible.
- **Cómo se proyecta en la respuesta una fila que se ocupó después de guardarse** (puntuada, con `discard_reason NULL` en `match_candidate`, y cuyo `video_id` es ahora de otra pista). **Decisión: se mueve a `discarded` con el motivo nuevo de §4.1.2 como motivo sintético**, conservando `score`, `breakdown` y `band`. En `_dossier_body` (`routes/matching.py:171-172`) el reparto deja de ser «`discard_reason` guardado es `NULL`» y pasa a ser «**elegible al leer**»: lo que va a `candidates` es lo elegible; lo ocupado va a `discarded` con `discard_reason` = el motivo nuevo, se haya guardado así o se haya calculado ahora. El cálculo es de lectura: **no** escribe en `match_candidate` (sigue siendo de solo inserción) y la fila guardada sigue diciendo la verdad sobre el momento de la decisión, que es lo que pide la invariante 4. El `discard_reason` de la respuesta es, por tanto, **el motivo al leer**, y así queda dicho en el docstring de `_dossier_body`.
  - **Por qué no omitirla:** el usuario vio esa versión en la hoja (o la ve otro dispositivo suyo) y desaparecería sin explicación; además, la guarda puede haber dependido de ella, y esconderla haría ilegible por qué se le pregunta.
  - **Por qué no una bandera** (`is_taken` en cada fila de `candidates`): serían dos formas de decir lo mismo —el motivo guardado y la bandera calculada—, y un cliente que no conozca la bandera **la pintaría como elegible**, con su acción de elegir, que es justo el defecto que se quiere evitar. Con el motivo sintético, el ocupado siempre llega por el mismo sitio y con el mismo valor, guardado o calculado, y el cliente lo trata en **un solo** caso (§4.1.6).
  - **Consecuencia:** si todas las filas de `candidates` se van a `discarded` por esta regla, el expediente es un `NEEDS_CHOICE` sin elegibles y se proyecta como dice el último punto de §4.1.3 (con su Download, no como hoja vacía).
- **Al elegir:** si el `video_id` tiene el motivo nuevo **o** está ocupado (comprobación de lectura dentro de la transacción, antes de `record_confirmed_match`), o si `record_confirmed_match` lanza el error de §4.1.1 (carrera), **se deshace la transacción entera** —basta, porque la identidad es lo primero que se escribe: no hace falta savepoint— y se responde con un **error de dominio nuevo, 4xx**, que diga «esa versión ya es de otra pista; elige otra» y lleve el estado real del expediente. **No** es `ResolutionNotPendingError` —que diría «ya no está pendiente» cuando sí lo está (`service.py:570`)— **ni** `CandidateNotInDossierError` —el candidato sí está en el expediente—. De `_LostTheRace` se reutiliza **solo la forma del rollback**, no `_raise_real_state`. Nombre y código, de P6; el código es un valor **estable** del cuerpo del error, porque el cliente lo mapea por código y no por estado HTTP (§4.1.6). **Nunca** `DatabaseUnavailableError`. No se audita una elección confirmada.
- **Si era el último elegible**, después del rollback y en una transacción corta aparte, el expediente pasa a **`expired`** con el mismo `UPDATE` guardado por `state = 'needs_choice'` que §4.1.3, y el error lo dice (estado real `expired`). Así no queda un `NEEDS_CHOICE` vacío al que cada Download devolvería (punto A en el lado de `choose`). El siguiente Download hace una resolución nueva.

##### 4.1.5 Los otros dos escritores

| Escritor | Dónde | Qué hace ante la colisión |
|---|---|---|
| RS (este ADR) | `materializeSearchResult` | `ON CONFLICT (video_id) DO NOTHING`; si pierde, rollback y R0 sobre el ganador (§4.2). Una pista nueva no puede chocar por `track_id`. No pasa por `record_confirmed_match`. |
| Rebind `asserted` (§5.3, ADR-0001 §9) | M24 | No existe hoy. Cuando exista, **no** reasigna un `video_id` que es de otra pista: ese caso no es un rebind sino un **merge**, y la operación lo rechaza con un error de dominio que lo diga. M24 lo diseña; la regla queda fijada aquí. |

**Pruebas exigibles a P6**, contra PostgreSQL real y vistas en rojo quitando la exclusión, el savepoint o el motivo, según el caso:

- **`request`, exclusión:** pista A con candidato `v` ya mapeado a la pista B ⇒ el expediente de A no queda `RESOLVED_AUTO` con `v`, no hay 5xx, B conserva `v` intacto, `v` queda guardado con el motivo nuevo **y su puntuación**, y no hay entrada de auditoría de afirmación para A.
- **`request`, todos ocupados:** si todos los supervivientes de A están ocupados ⇒ `no_candidates`, **nunca** `needs_choice`.
- **`request`, carrera:** la fila de B aparece entre la lectura previa y la escritura ⇒ mismo resultado que la exclusión, **sin** segunda llamada al proveedor (el doble lo cuenta) y sin rastro del expediente `RESOLVED_AUTO` deshecho. Es la que prueba el savepoint.
- **`request`, doble carrera:** chocan `v` y después `w` ⇒ el expediente queda `NEEDS_CHOICE` con los elegibles restantes **aunque uno de ellos esté en Alta y pase la guarda**, o `NO_CANDIDATES` si no queda ninguno; nunca 5xx ni transacción exterior abortada. Debe verse en rojo quitando el savepoint propio del segundo intento.
- **`request`, guarda:** con un ocupado pegado al mejor elegible y otras etiquetas sustantivas, el resultado **no** es `RESOLVED_AUTO`, y se reproduce desde las filas guardadas. Se prueba **en los dos lados**: con el ocupado puntuando por debajo **y** por encima del mejor elegible. Con `occupied` vacío, las pruebas de M11 del resolvedor siguen verdes sin cambios.
- **`request`, expediente caducado:** un `NEEDS_CHOICE` cuyos elegibles quedaron todos ocupados ⇒ el siguiente `request` lo pasa a `expired` y abre uno nuevo.
- **`choose`:** expediente `NEEDS_CHOICE` de A cuyo candidato `v` pasa a ser de B antes de elegir ⇒ el error nuevo 4xx (no `ResolutionNotPendingError`, no `DatabaseUnavailableError`, no 5xx), expediente sigue `NEEDS_CHOICE` si quedan elegibles y `expired` si no, `v` sigue siendo de B, y la lectura del expediente ya no ofrece `v`. Además, elegir una fila guardada con el motivo nuevo da el mismo error (la excepción a CR-2).
- **Proyección:** una fila guardada con `discard_reason NULL` cuyo `video_id` pasa a ser de otra pista sale en `discarded`, con el motivo nuevo y su puntuación, y **no** en `candidates`; y la fila de `match_candidate` sigue sin cambiar.

##### 4.1.6 El contrato con el cliente de «Needs your pick» (pieza de cliente de M7)

El cliente aprobado de M12 **contradice** este ADR en cuatro sitios (ver «Hechos»): la forma de la respuesta aguanta, pero el comportamiento no. Por eso **M7 lleva una pieza de cliente propia**, aparte de P6 y después de que P6 fije los nombres, con exactamente estas cuatro cosas:

1. **La fila con el motivo nuevo no tiene acción de elegir.** En `needs_pick_screen.dart` el `onTap: _choose(...)` de los descartados (`:432`) deja de ponerse cuando `discard_reason` es el motivo nuevo: la fila se pinta, sin `onTap` y sin aspecto de pulsable. Los descartados por los seis motivos de filtro conservan su acción (CR-2).
2. **Su texto propio** en `needsPickDiscardReason` (`app_strings.dart:653-661`; el `default` está en `:660`), y no el genérico «Rejected by Melora's filters», que diría que lo rechazó un filtro cuando lo que pasa es que esa versión ya está asignada a otra canción del servidor. Texto propuesto, revisable: «Already used by another song on this server». No dice **cuál** ni de quién, igual que §3.1.
3. **El código del error nuevo de `choose` dentro de `MatchingErrorCode`**, mapeado en `matching_repository.dart` (`:221-226`) **antes** del `default`, con su mensaje propio («esa versión ya es de otra pista; elige otra»), en vez de caer en `network` y decir «servidor inaccesible». **Mapearlo no basta para que el mensaje se vea**: tras un `ChoiceFailure` el controlador pone `failed`, y el texto sale del `switch (estado.error)` de `needs_pick_screen.dart:137-143`, cuyo comodín `_ => needsPickFailed` se tragaría el valor nuevo. **Ese `switch` lleva su caso propio** (cuarta revisión de código, 2026-10-14). Tras ese error la pantalla **recarga el expediente**, porque el estado real puede haber cambiado (seguir `needs_choice` con una fila menos, o `expired`).
4. **`expired` llega a la pantalla por el camino real, no por uno inalcanzable.** `needsPickMessageFor` (`needs_pick_screen.dart:121-135`) solo mira `serverState` con `status == settled`, y `settled` solo lo fija la respuesta de `request` con `needs_your_pick == false`; pero `request` **nunca devuelve** `expired` (§4.1.3: lo caduca y abre una resolución nueva). `expired` solo llega por la **recarga** del punto 3, y esa recarga es `_loadDossier` (`needs_pick_controller.dart:192-217`), que hoy pone **siempre** `NeedsPickStatus.needsChoice` e ignora `response.state`: un expediente caducado acabaría en `candidates.isEmpty` y en la hoja vacía «No versions to choose from right now» (`needs_pick_screen.dart:159`). **Decidido:** cuando el error nuevo de `choose` —que lleva el estado real— o `_loadDossier` reciben un estado distinto de `needs_choice`, el controlador pasa a **`settled` con `serverState` igual al estado recibido**, y entonces `needsPickMessageFor` pinta el texto de `expired` en vez de caer en el `_` que dice «se identificó sola». El mismo arreglo cubre el GET de un expediente `needs_choice` que al leerse se queda sin elegibles, que hoy también cae en la hoja vacía. Texto propuesto para `expired`, revisable: que las versiones que había ya no están disponibles y que vuelva a pulsar Download (es lo que hace §4.1.3: el siguiente Download abre una resolución nueva).

**Pruebas de esa pieza** (widget, controlador y repositorio, en el cliente): la fila con el motivo nuevo no responde al toque y lleva su texto; el código del error nuevo llega como su `MatchingErrorCode` y no como `network`, **y su mensaje propio se ve en pantalla**, no solo en el mapeo del repositorio; y `expired` se prueba **por el camino real** —elegir, recibir el error nuevo con estado `expired`, recargar, ver su mensaje—, no construyendo a mano un estado `settled`, que pasaría sin cubrir el camino que de verdad se recorre. Cada una vista en rojo quitando su cambio.

Mientras esa pieza no esté, **P6 no se entrega al owner**: la ruta del servidor sería correcta y la pantalla ofrecería una acción que siempre falla con un mensaje falso.

#### 4.2 Índice, migración y transacción de RS

1. **P6 añade un índice único sobre `track_recording.video_id`** (migración nueva). Es lo que ADR-0001 §2 ya afirmaba y el esquema no hacía. La migración **comprueba antes** si hay `video_id` repetidos y, si los hay, **falla** en vez de resolverlos: decidir cuál se queda es una corrección, no algo que una migración haga sola. Pero no deja al owner sin salida:
   - **El error lista**, por cada `video_id` repetido, el `video_id`, los `track_id` que lo comparten y el título de cada pista, para que se pueda decidir sin otra consulta.
   - **Procedimiento SQL documentado** (lo escribe P6 en la propia migración o en `docs/`, y se ejecuta con el **rol de migración**, no con `app`): por cada `video_id` repetido, elegir la pista que se queda —preferir la que tenga audio (`track_asset`) y, entre iguales, la de mayor `confidence_rank`— y, en una transacción, `DELETE FROM track_recording WHERE id = <perdedora>`. La pista perdedora vuelve a `metadata_only` (sin identidad confirmada) y la próxima resolución la tratará con §4.1. Si la perdedora tiene audio propio, el procedimiento lo dice y se detiene: ese caso es un merge (M24), no un borrado.
   - **En desarrollo**, la alternativa es reiniciar la base de desarrollo y volver a sembrar.
   - **Medido el 2026-10-14 en la base de desarrollo del owner: 0 `video_id` repetidos entre 5 grabaciones.** El camino de fallo es real y se prueba, pero hoy no se dispara.
2. **Una transacción, en este orden**, después de leer al proveedor (§1.1) y sin ninguna E/S dentro:
   1. **Tope diario** (§6.2): contar; si se ha alcanzado, rechazar **antes** de mirar R0, igual para R0 que para RS.
   2. R0: si el `video_id` ya tiene `track_recording` ⇒ tomar su `track_id` (siguiendo `merged_into_id`, ADR-0001 §9), escribir la auditoría **de reutilización** (§5.2) y terminar.
   3. Reutilizar o crear el `artist` (§4.3).
   4. Insertar la `track` y su `track_artist`.
   5. `INSERT INTO track_recording … ON CONFLICT (video_id) DO NOTHING RETURNING id`.
   6. Si no devuelve fila, otra petición ganó: **se deshace la transacción entera** —la `track`, su `track_artist` y el `artist` recién creados desaparecen con ella, sin huérfanos y sin necesitar `DELETE`— y se relee por `video_id` el `track_id` ganador. Es la misma forma que `_LostTheRace` en `MatchingService.choose`. El clic pasa a ser un **R0**: en una transacción corta nueva se repite el tope (paso 1) y se escribe la auditoría de reutilización, igual que en el paso 2. Así el clic perdido cuenta una vez, ni cero ni dos. **Si esa transacción corta falla, el clic falla** antes del paso 8 —`DatabaseUnavailableError`, sin `ensurePlayable`—: el «no *best effort*» de §5.2 vale también aquí, aunque esta no sea la transacción de la materialización, porque si no quedaría un Download aceptado **sin** contar. Y **el tope repetido en esa transacción puede rechazar** un clic que pasó el paso 1: es lo que se quiere, no un fallo (cuarta revisión de código, 2026-10-14). Un clic cuya auditoría se comitó pero cuyo `ensurePlayable` falla después cuenta igual: es conservador, cuenta una sola vez y ya ocurría en RS.
   7. Escribir la auditoría de alta (§5.2) **en la misma transacción**.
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

Se reutiliza la de M5b sin rediseñarla, con **dos `AuditAction` nuevas**, cada una con el actor (`load_audit_actor`), el recurso (`track`) y el `video_id` en el resumen de cambio, **en la misma transacción** que la materialización y **no *best effort***:

- **Alta RS** (p. ej. `CATALOG_SEARCH_RESULT_CONFIRMED`): cuando RS **crea** la identidad. Por la misma razón escrita en `choose`: afirmar una identidad sobre la pool global es una acción cuya evidencia es el punto.
- **Reutilización R0** (p. ej. `CATALOG_SEARCH_RESULT_REUSED`): cuando el clic cae en R0, incluido el RS que perdió la carrera (§4.2, paso 6). No afirma ninguna identidad; existe para que **el tope diario cuente los dos caminos** (§6.2, D-154) y para que una inundación de clics deje rastro con actor aunque no cree nada.

Son dos acciones y no una porque al administrador le importa distinguir quién **confirmó** una identidad de quién **reutilizó** una existente; esa diferencia solo la ve él. Visibles solo con permiso administrativo; seudonimizadas al borrar la cuenta (D-85). **Lo que cuenta el tope diario** (§6.2) es la suma de las dos: por eso tiene que haber **exactamente una fila por clic aceptado**, sea R0 o RS.

#### 5.3 Corrección

**No hay camino nuevo.** Se corrige con las operaciones de ADR-0001 §9 —**rebind** (otra grabación para la misma pista), **merge** (dos pistas que son la misma, el caso del §2 y de D-152) y **split**—, que escriben `confidence = asserted` y por tanto ganan a `matched_manual` por `confidence_rank`. Un rebind nunca toma un `video_id` que es de otra pista (§4.1): eso es un merge. La auditoría de §5.2 dice quién confirmó qué y cuándo, que es lo que el administrador necesita para decidir.

**Esas operaciones no tienen pantalla ni endpoint hoy.** Llegan en **M24** (los comentarios del código lo llaman «M24a»). Hasta entonces, un clic equivocado **se queda** para todos, que es la consecuencia que el owner aceptó en D-142. Este ADR no diseña esa pantalla.

### 6. El endpoint y su ritmo

**Endpoint: `POST /api/v1/me/downloads/search-result`**, cuerpo `{"video_id": "<11 caracteres>"}`. Es una ruta **nueva** y **no hereda ningún limitador**, así que lleva el suyo. Orden obligatorio, y cada paso corta antes del siguiente sin escribir nada:

1. **Permiso:** `requires_permission(Permission.DOWNLOADS_REQUEST)` como dependencia de la ruta (§5.1).
2. **Validación del cuerpo:** `video_id` contra `^[A-Za-z0-9_-]{11}$` en el modelo de la petición (422 si no).
3. **Limitador propio, por usuario, de como mucho 10 por minuto**, antes de cualquier llamada al proveedor. La cifra sale de `_RESOLUTION_RATE_LIMIT_PER_MINUTE = 10`, que es el que ya protege la otra ruta que llama al proveedor por clic; **no** se reutiliza el de 30/min de `POST /me/downloads`, que se calibró suponiendo que no se llama a ningún proveedor (`app.py:253-260`). Cubre todos los clics, acaben en R0 o en RS (§3.3). Si el limitador de `POST /me/downloads` y este comparten cubo o no lo decide P6; lo que no puede pasar es que este quede por encima de 10/min. **Frena el ritmo, no el total**, y por proceso (ver hechos): el total lo acota el paso 4.
3 bis. **Como mucho un clic en vuelo por usuario** en este endpoint. Un segundo clic simultáneo del mismo usuario **se rechaza al momento** con un error de dominio propio (nombre y código de P6; el mismo en R0 y en RS), **no se pone a la cola**. Así ningún usuario ocupa más de un puesto en la cola del cupo de 1 plaza (§6.1) y no puede dejar sin plaza a los demás encadenando clics. El registro es en memoria y por proceso, como el limitador; se libera al terminar la petición pase lo que pase (`finally`), incluido el fallo o el timeout del proveedor. Con N procesos `api`, un usuario puede tener como mucho N en vuelo, que se acepta igual que el limitador.
4. **Tope diario (§6.2), admisión y cuota (D-57), como comprobaciones de lectura**, antes de dar de alta: si el usuario ya alcanzó su tope diario, o si `ensurePlayable` no admitiría la solicitud (cuota de solicitudes activas llena, o la regla de admisión que corresponda), se responde con ese rechazo y **no se llama al proveedor ni se escribe nada**. La carrera residual con la cuota está en §1; la del tope, en §6.2.
5. **Proveedor**, fuera de toda transacción: el método nuevo de §1.1, que vuelve a validar el `video_id`, con el cupo y el timeout de §6.1.
6. **D-153 y duración:** `videoType` permitido, `playabilityStatus` correcto, duración presente. Si no, rechazo explícito sin escribir.
7. **Materialización** (§4.2): tope diario otra vez, dentro de la transacción; luego R0 o RS, cada uno con su auditoría.
8. **`ensurePlayable(track_id, …)`** (ADR-0005 §3, sin cambios).

**Enmienda 2026-10-21 (M19, revisión R18-A1): `on_failed` opcional en el cuerpo.** El cuerpo
acepta además `on_failed` con los mismos valores y el mismo valor por defecto que en
`POST /me/downloads` (`skip`), y se pasa tal cual al paso 8. Motivo: una descarga suelta pedida
desde aquí que falla deja una fila sin `external_video_id` (sólo los items de lote lo llevan), así
que el cliente no puede reintentarla por `POST /me/downloads`; con `skip`, volver a pulsar contesta
`previous_failure_skipped` y el usuario queda en un bucle sin salida. **Sólo el «Try again»
explícito del usuario manda `retry`** (ADR-0005 §3.4: nada reintenta en silencio); el Download de
una fila no disponible sigue con `skip`. Es aditivo: un cliente que no lo manda se comporta igual
que antes. Coste aceptado: cada «Try again» por esta ruta vuelve a llamar al proveedor (paso 5) y
cuenta para el tope diario (§6.2) como cualquier clic. La alternativa estructural —guardar el vídeo
de origen en los jobs sueltos para que entren en el índice del cliente— necesita migración y queda
en `docs/improvements.md`.

La respuesta es la misma en forma en R0 y en RS (§3.3). Los errores propios de este endpoint (clic en vuelo, tope diario, vídeo no oficial, sin duración) llevan cada uno un **código estable** en el cuerpo, y el cliente que pinta «Not on your server yet» los distingue de `network` por ese código, por la misma razón que §4.1.6 punto 3.

#### 6.1 Cupo y timeout del proveedor

**El endpoint comparte la instancia del proveedor con la búsqueda** (y con el matching): un solo cliente, una sola sesión, un solo executor. Crear una instancia aparte añadiría hilos en vez de repartir los que hay, y el límite de 4 existe para acotar cuánto ocupa la frontera externa (`youtube_music.py:103-106`). Para que los clics no vacíen las plazas de la búsqueda:

- **Cupo propio de 1 plaza de las 4**: un segundo semáforo, de tamaño 1, que el método nuevo adquiere **antes** del semáforo general. Así, por proceso, los clics nunca ocupan más de una plaza y la búsqueda conserva al menos tres. Se elige 1 y no 2 porque un clic es una sola llamada (§1.1) y la búsqueda es lo que el usuario está mirando mientras tanto; el valor es una constante con nombre y P6 puede hacerla ajuste si la medición lo pide.
- **Timeout corto: 5 s**, frente a los 15 s generales, y **cubre también la espera del cupo**, no solo la llamada: un clic que no consigue plaza en ese tiempo falla igual que uno al que el proveedor no contesta. Una consulta por `video_id` no tiene motivo para tardar lo que una búsqueda con varios estantes; 5 s es un tercio del general y propio, P6 lo ajusta si mide otra cosa.
- **El cupo se libera cuando termina el hilo, no cuando vence el timeout.** Hoy el semáforo se suelta al volver `wait_for` (`youtube_music.py:267-272`), pero el hilo del executor sigue ocupado con la llamada colgada hasta que el timeout de red de la librería la corta. Con el cupo liberado así, un proveedor colgado dejaría que cada clic nuevo tomara la plaza y ocupara **otro** hilo, hasta llenar los 4 y dejar sin plaza a la búsqueda: el cupo no acotaría nada. **Remedio para P6:** en este camino, los permisos (el del cupo y el general) se sueltan con un *callback* sobre la tarea **del executor** —el `concurrent.futures.Future` de `executor.submit`, no el futuro de `asyncio` que envuelve `wait_for`, porque cancelar ese envoltorio al vencer el plazo lo da por terminado al instante aunque el hilo siga— y `wait_for` espera sobre `asyncio.shield` para que el timeout corte la espera sin tocar la tarea. Así, con el proveedor colgado, los clics fallan a los 5 s por cupo y **nunca ocupan más de un hilo** por proceso. **Deuda anotada:** el semáforo general tiene el mismo defecto en la búsqueda y el matching, y el mismo patrón lo arreglaría; no se toca en P6 salvo en este camino. **Condición de implementación** (cuarta auditoría, 2026-10-14): el callback de un `concurrent.futures.Future` corre **en el hilo del worker**, y `asyncio.Semaphore.release()` no es seguro llamarlo desde otro hilo. P6 libera con `loop.call_soon_threadsafe(sem.release)`, capturando el `loop` **antes** del `submit`, y tolera el `RuntimeError` si el bucle ya está cerrado al apagar. Y garantiza **una sola liberación por permiso**: si falla la adquisición del cupo o del general no hay `submit` ni callback, así que esa liberación es explícita, y no se duplica con un `async with`. **Prueba:** con el proveedor colgado, el permiso vuelve cuando termina el hilo y nunca se libera dos veces.
- **El fallo es el mismo error de «proveedor no disponible»** de §1.1, igual en R0 y en RS (§3.3), sin escribir nada.
- **Una llamada por clic** (`get_song`, §1.1). Si P6 mide que hacen falta dos, las dos van dentro del mismo cupo y del mismo presupuesto de 5 s, y se dice en el informe de P6.

#### 6.2 Tope diario de Downloads sobre resultados externos, por usuario (D-154)

**Por qué hace falta.** El limitador del paso 3 acota el ritmo: 10/min son unas **14 400 altas al día** por usuario, más las ráfagas del cambio de ventana y multiplicado por los procesos `api`. Cada alta RS es una pista, quizá un artista, y una fila permanente en el catálogo de **todos**, que nadie puede borrar hasta M24.

**La regla.**

- **Cuenta (D-154):** **cada Download aceptado sobre un resultado externo, sea R0 o RS**: las entradas de auditoría con cualquiera de las dos `AuditAction` de §5.2 cuyo actor es el usuario, en las **últimas 24 horas** (ventana deslizante sobre `occurred_at`). Un clic rechazado antes de la materialización (permiso, ritmo, en vuelo, tope, cuota, vídeo no oficial, sin duración, proveedor) no escribe auditoría y no cuenta. **Por qué los dos y no solo las altas** (auditoría, tercera pasada): contar solo las RS mientras se bloquean todos los clics dejaba un oráculo en el borde. Con la cuenta en 99, un clic RS la sube a 100 y bloquea el siguiente; uno R0 no. Así, con dos clics se averiguaba si otro usuario había dado de alta una canción. Si los dos caminos cuentan igual, la cuenta avanza igual pase lo que pase y no dice nada. En la práctica casi no cambia el uso: lo que ya tiene audio sale en «On your server», no como externo (D-149, D-150), así que los clics de este endpoint son casi siempre canciones nuevas.
- **Bloquea:** una vez alcanzado el tope, **todo** clic de este endpoint, acabe en R0 o en RS. Con la cuenta de arriba esto **ya no es lo que evita el oráculo** —lo evita contar los dos caminos—, pero no estorba y es lo más simple: el tope es uno, y el usuario en su tope no puede pedir nada desde «Not on your server yet» durante 24 horas, tal como lo dice D-154. Sigue pudiendo descargar todo lo que ya está en «On your server» por `POST /me/downloads`. (La versión anterior de este punto decía que bloquear los dos «mantiene §3.3» contando solo las RS; era falso, por el oráculo del borde de arriba.)
- **Dónde:** como lectura en el paso 4 (para no gastar una llamada al proveedor en un clic que se va a rechazar), y otra vez **dentro de la transacción** de §4.2, antes de R0, que es la comprobación que manda. La consulta usa el índice de `actor_user_id` de `0007`; si la medición pide un índice compuesto (`actor_user_id, action, occurred_at`), P6 lo añade en su migración.
- **Carrera aceptada.** Con `READ COMMITTED` y sin lock, varias materializaciones simultáneas del mismo usuario pueden leer la cuenta a la vez y pasarse del tope. La cota que este ADR acepta es la **pesimista**: el limitador es de ventana fija y por proceso, así que en el cambio de ventana deja pasar unas **20 peticiones por proceso `api`** (~2 × 10), y en el peor caso todas llegan a la transacción a la vez: el exceso puede ser **de unas 20 por proceso**, no de «unas pocas». El clic en vuelo único del paso 3 bis lo reduce en la práctica a uno por proceso, pero la aceptación no depende de eso. Se acepta por la misma razón que §4.2 rechaza un advisory lock nuevo: el exceso está acotado, cada fila tiene su auditoría con actor, y no rompe ninguna invariante.
- **Respuesta:** un error de dominio propio (p. ej. 429 con su código; el nombre lo fija P6), el mismo en R0 y en RS.
- **Un administrador no está exento por ser administrador**: el tope es por usuario y por `downloads.request`. Si el owner lo quiere sin tope para sí, lo sube con el ajuste.

**El número: 100 al día por usuario, ajustable** con un ajuste de entorno nuevo (nombre de P6, con el prefijo de los demás; mínimo 1). **Confirmado por el owner en D-154.**

Nació como propuesta propia, porque no hay referencia de Spotify ni de otra aplicación de streaming: en ellas un usuario no escribe en el catálogo. El razonamiento con el que se propuso, y que el owner aceptó:

- **El uso normal está muy por debajo.** El tope solo cuenta Downloads pedidos **uno a uno** sobre resultados externos de la búsqueda: lo que ya está en «On your server», las importaciones de playlists y los álbumes no pasan por aquí. Un día intenso de descubrimiento —pedir a mano unas decenas de canciones sueltas— cabe con margen; 100 es del orden de **dos veces** ese día intenso.
- **El abuso queda acotado a algo que un administrador puede revisar.** Frente a 14 400, 100 son **144 veces menos** filas permanentes por usuario y día, y cada una tiene su entrada de auditoría con actor (§5.2): lo que un usuario puede ensuciar en un día cabe en una pantalla.
- **Y lo acota por debajo de lo que ya acota la cuota.** Cada alta RS lleva detrás una solicitud de descarga; la cuota de D-57 limita cuántas están **activas**, no cuántas se crean al día. El tope es la pieza que faltaba para el total.

**Desviación consciente del precedente de D-57.** La cuota de D-57 no tiene valor por defecto —«ausente == sin cuota»— para no inventar un número (`config.py:906-907`). Aquí sí lo hay, porque es **condición de la auditoría de seguridad** (2026-10-14): sin valor por defecto, una instalación recién puesta quedaría con el total sin acotar, que es justo el hallazgo. El owner puede subirlo, pero no quitarlo por omisión.

## Rationale

- Cumple D-142 literalmente: el clic confirma ese `video_id`, sin scoring, y reutiliza si ya está mapeado.
- No toca la regla de admisión de M13: lo que entra en `ensurePlayable` sigue siendo un mapeo confirmado.
- Reutiliza piezas que ya existen —`matched_manual`, `confidence_rank`, la auditoría de M5b, la proyección de §16.1, la forma de la carrera de `choose`, `requires_permission`, el limitador por usuario, `get_song`, el estado `expired`— en vez de abrir otras.
- Lo único nuevo en el esquema es un índice que ADR-0001 ya daba por hecho, un motivo de descarte con su CHECK, y el mínimo privilegio de `INSERT` que la escritura exige.
- El índice único deja de ser un riesgo para el matching existente porque cada escritor tiene escrito qué hace al chocar (D-152), sin `UPDATE` sobre `match_candidate` y sin romper la reproducibilidad de la decisión; y el cliente de M12 tiene escrito qué enseña cuando eso pasa (§4.1.6).

## Consequences

### Positive

- Download desde la búsqueda reutiliza M13 entero; no hay segundo motor de descarga (ADR-0003 frontera 12).
- El catálogo compartido nunca recibe metadatos del cliente, ni de vídeos de usuarios (D-153).
- `(provider, video_id)` pasa a ser único de verdad, también para M11 y M12.
- El endpoint no es un oráculo de qué han pedido otros (§3.3), tampoco en el borde del tope diario (§6.2).
- Lo que un usuario puede añadir al catálogo compartido en un día está acotado (§6.2).

### Negative / trade-offs

- **Duplicados de pista canónica**: la misma canción elegida desde dos `video_id` da dos pistas, visibles en el catálogo hasta que un administrador las fusione, y sin herramienta para hacerlo hasta M24.
- **El matching de una pista puede quedarse pendiente o sin candidatos** porque su mejor versión ya es de un duplicado (D-152), hasta que M24 los fusione.
- **Adelantarse a propósito (riesgo residual, severidad baja).** Alguien con `downloads.request` puede **elegir antes que nadie** el `video_id` oficial de pistas de álbum que todavía no tienen identidad, y quedárselo en una pista suelta suya; el matching de la pista de álbum lo encontrará ocupado (§4.1). D-152 aceptó ese efecto como **accidental**; el abuso **deliberado** no se impide, se acota: el limitador (§6, paso 3), el clic en vuelo único (paso 3 bis), el tope diario (§6.2) y la auditoría de §5.2, que identifica al actor de cada alta para que un administrador lo vea y lo corrija en M24.
- **Un clic equivocado se queda para todos hasta M24** (aceptado en D-142).
- **Artistas homónimos se funden** por nombre normalizado; y, a la inversa, una carrera puede crear **dos** artistas homónimos, que no crecen a más (§4.3).
- **Pistas sin álbum** desde este camino, hasta que el álbum se materialice por otro; sus artistas quedan ocultos hasta tener audio (§3.1.2).
- **Una llamada al proveedor por clic, siempre**, también cuando acaba en R0 (§3.3), contra el mismo presupuesto acotado de `m7-search.md` §4.1, bajo un límite de 10/min por usuario y con una sola plaza de las 4 por proceso (§6.1): con muchos clics simultáneos, algunos fallan por cupo en vez de esperar, y un segundo clic simultáneo del mismo usuario se rechaza al momento.
- **Un usuario en su tope diario no puede pedir nada desde «Not on your server yet»**, tampoco lo que ya existe en el catálogo, y los clics que caen en R0 también gastan tope (§6.2, D-154).
- **El tope se puede superar** en una carrera hasta en unas 20 por proceso `api` en el peor caso (§6.2).
- **El progreso posterior al clic puede delatar** que otro pidió la misma canción poco antes (§3.3), por cómo E3 adjunta solicitudes a un job.
- **La lectura previa de `request` crece con el catálogo confirmado** (§4.1.3).
- **Videoclips no oficiales y subidas de usuarios no se pueden pedir** desde la búsqueda (D-153).
- La existencia de la pista revela que alguien la eligió (el qué, no el quién, y sin marca de tiempo; §3.1).
- `app` pasa a poder insertar en `artist`, `track` y `track_artist`.
- **M7 lleva una pieza de cliente más** (§4.1.6), sin la cual P6 no se puede entregar.
- **La auditoría crece con cada clic aceptado**, no solo con cada alta (§5.2).

## Qué queda abierto

1. ~~§3.2, sección de una pista sin audio que dio de alta otro~~ — **cerrada por D-150** (opción B). Ya no bloquea P3.
2. ~~Cómo se limpian los `video_id` repetidos si la migración los encuentra~~ — **cerrado en §4.2**: error que los lista, procedimiento SQL con el rol de migración, o reinicio de la base en desarrollo. Hoy hay 0.
3. Detección de posibles duplicados para administradores (sin actuar sobre la identidad), y la fusión de los que causen D-152: M24.
4. Los nombres exactos del método nuevo del proveedor, de las dos `AuditAction`, del índice único, del motivo de descarte nuevo, del error de dominio de `record_confirmed_match`, del error nuevo de `choose`, del error del tope diario, del error del clic en vuelo, de su ajuste de entorno y de los demás errores de dominio los fija P6. Los textos de §4.1.6 los fija la pieza de cliente.
5. Si un artista oculto (§3.1.2) responde 404 a su página directa: lo decide P6 y lo deja escrito.
6. ~~Que `get_song` traiga en una sola respuesta título, autor, `musicVideoType` y `playabilityStatus` (§1.1)~~ — **medido el 2026-10-14, cerrado**: una llamada `get_song` real devuelve `videoDetails.title`, `author`, `lengthSeconds` y `musicVideoType`, más `playabilityStatus.status`. *Back in Black* (audio oficial) dio `MUSIC_VIDEO_TYPE_ATV`, 255 s y `OK`; su videoclip oficial, `MUSIC_VIDEO_TYPE_OMV`, 254 s y `OK`. Basta una llamada por clic.
7. ~~El valor del tope diario (100, §6.2)~~ — **cerrado por D-154**: 100 al día, ajustable; cuenta R0 y RS.
8. **Deuda:** el semáforo general del proveedor se suelta al volver `wait_for` y no al terminar el hilo (§6.1); el mismo patrón del *callback* lo arreglaría para la búsqueda y el matching.

## Validation / revisit trigger

- P6 entrega la prueba de concurrencia del §4.2, vista en rojo sin el índice.
- P6 entrega las pruebas de colisión del §4.1 en **`request`** (exclusión, todos ocupados ⇒ `no_candidates`, carrera sin segunda llamada al proveedor, doble carrera ⇒ no automática con el savepoint propio del segundo intento, guarda reproducible desde lo guardado y en los dos lados, expediente pendiente sin elegibles ⇒ `expired`), en **`choose`** (error nuevo, `expired` si era el último, fila con el motivo nuevo no elegible) y en la **proyección** (fila ocupada después de guardarse ⇒ `discarded` con el motivo nuevo), vistas en rojo quitando la exclusión, el savepoint o el motivo.
- P6 entrega la prueba de la migración del §4.1.2: el CHECK admite el motivo nuevo **con** puntuación y sigue rechazando puntuación con cualquier otro motivo; `downgrade` falla con filas del motivo nuevo.
- P6 entrega la prueba de artistas homónimos del §4.3, vista en rojo sin el `ORDER BY id`.
- P6 entrega pruebas de: R0 reutiliza sin reescribir la confianza existente; sin `downloads.request` no se escribe nada en el catálogo **ni se llama al proveedor**; con la cuota llena no se escribe nada ni se llama al proveedor; el limitador corta el undécimo clic en un minuto antes del proveedor; **un segundo clic simultáneo del mismo usuario se rechaza al momento, sin esperar cupo, y el registro se libera aunque el proveedor falle**; **el tope diario cuenta igual un clic R0 y uno RS (incluido el RS que perdió la carrera, una sola vez), rechaza los dos en cuanto se alcanza y no llama al proveedor**; un `video_id` inválido se rechaza en la ruta **y** en el método del proveedor; un `videoType` fuera de la lista o un `playabilityStatus` distinto de `OK` no escribe nada; sin duración no se crea pista; **con el cupo de clics ocupado, una búsqueda sigue encontrando plaza, y un clic que no la consigue en 5 s falla con el error de proveedor**; **con el proveedor colgado más allá de 5 s, clics sucesivos no ocupan más de un hilo del executor (el permiso del cupo sigue tomado hasta que el hilo termina)**; la auditoría se escribe en la misma transacción y su fallo deshace la identidad; la respuesta de R0 y la de RS tienen la misma forma; el rol `app` no tiene `UPDATE` ni `DELETE` sobre `artist`, `track` ni `track_artist`; un artista con todas sus pistas sin audio y sin álbum no sale en Catalogue ni en la búsqueda local; **un artista cuyo único asset está en `downloading` sigue oculto; un artista solo invitado en un álbum del catálogo sí sale; y la página de un artista visible no lista una pista de RS sin audio de otro usuario**.
- P6 **confirma en su informe** que `track.created_at` y `artist.created_at` no salen en ninguna respuesta del API (§3.1.1), con la lista de respuestas que tocan `track` que recorrió.
- P6 mueve `_violated_constraint` fuera del servicio (§4.1.1) y corrige el comentario de `matching/store.py:320` (§4.1.2).
- La pieza de cliente de §4.1.6 entrega sus tres pruebas, vistas en rojo, antes de que P6 se entregue al owner.
- P3 entrega la prueba de que la búsqueda local ordena solo por relevancia (§3.4) y aplica el filtro de D-150 (§3.2).
- Revisar si los duplicados del §2 resultan frecuentes en uso real: entonces la detección de M24 sube de prioridad, y no la deduplicación automática.
- Revisar §4.2 (lock frente a rollback) si las métricas muestran carreras perdidas frecuentes.
- Revisar §4.1.3 (conjunto global de ocupados) si `track_recording` pasa de unas **100 000** filas o la lectura previa se nota en la latencia de `request`: entonces se parte `resolve()` en búsqueda (con proveedor) y decisión (pura), con una consulta acotada a los `video_id` de los candidatos entre las dos.
- Revisar el tope diario (§6.2) si algún usuario legítimo lo alcanza, o si la auditoría muestra altas en masa por debajo de él.
