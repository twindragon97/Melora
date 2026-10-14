# ADR-0020: Un resultado externo de la búsqueda pasa a ser una pista confirmada del catálogo compartido

- Status: Accepted (pendiente de revisión antes de que ningún agente de código toque M7 P6, D-142)
- Date: 2026-10-14
- Decisión de producto que registra: **D-142** (M7, Q6 de `docs/specifications/m7-search.md` §6). **No la reabre**: este ADR fija **cómo** se cumple sin romper los invariantes.
- Enmienda: **ADR-0001 §5 y §5.1** (un peldaño nuevo en la escalera y una cuarta vía de confirmación) y **ADR-0005 §3 E1** y su «Qué queda abierto» 14 (cómo entra en el pipeline una petición que todavía no tiene `track_id`), **solo para el camino de la búsqueda**.
- Decisiones vinculantes que lo condicionan: **D-03** (pool global, estado privado), **D-08** (metadatos conocidos ≠ audio disponible), **D-33** («Needs your pick»; ante duda razonable se pregunta; los administradores corrigen después), **D-34** (cada uno ve solo sus solicitudes), **D-35** (`downloads.request`), **D-83** (estado global de adquisición ≠ estado visible; «en vuelo» colapsa en «no disponible»), **D-84** (`CandidateMatch` ≠ `ConfirmedCanonicalMapping`; `EnsureAvailability` único), **D-85** (auditoría seudonimizada), **D-142**.
- Hechos del código medidos el 2026-10-14 que este ADR usa:
  - `track_recording` (migración `0011`) tiene **`UNIQUE(track_id)`** pero sobre `video_id` solo un **índice no único** (`ix_track_recording_video`). ADR-0001 §2 afirma que `(provider, provider_id)` apunta a una sola entidad; **el esquema no lo garantiza hoy**.
  - `track_recording.resolution_id` es **nullable** (`ON DELETE SET NULL`): una confirmación sin expediente cabe sin cambiar esa columna.
  - `store.record_confirmed_match` aplica la precedencia `confidence_rank`: `asserted` > `matched_manual` > `matched_auto` (migración `0015`).
  - `MatchingService.choose` confirma en **una** transacción identidad + estado + auditoría (`AuditAction.MATCHING_RESOLUTION_CHOSEN`), y su guarda de seguridad es que el `video_id` **pertenezca al expediente del propio usuario** (`CandidateNotInDossierError`).
  - `AcquisitionService.ensure_playable` rechaza con `TrackIdentityNotConfirmedError` toda pista sin fila en `track_recording`.
  - `track.duration_ms_canonical` es `NOT NULL`; `CandidateTrack.duration_s` puede ser `None` (D-112: el estante *Top result* nunca la trae).
  - `MusicCatalogProvider` no tiene ninguna consulta por `video_id` salvo `duration_of`.
  - `track.created_at` existe y es compartido.
  - El único escritor de `artist` hoy es `catalog/demo_seed.py`; no hay regla de reutilización de artistas que heredar.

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

**Reconciliación con la regla de «un `video_id` de cliente no es autoritativo».** Lo que el cliente aporta es **una elección**, no metadatos: la petición lleva **solo el `video_id`**, validado con la expresión que ya existe (`^[A-Za-z0-9_-]{11}$`). Título, artistas, duración, `explicit` y `video_type` los lee **el servidor del proveedor** (§1.1). Así la elección es autoritativa —como en «Needs your pick», que es lo que D-142 decide— y los metadatos del catálogo compartido nunca son texto del cliente.

**Reconciliación con ADR-0005 §3 (regla de admisión).** **No cambia.** El orden es:

```
materializeSearchResult(video_id, user_id)  ->  track_id          # paso previo, idempotente (este ADR)
ensurePlayable(track_id, variant_key, user_id, origin, bulk_id, on_failed)   # ADR-0005 §3, sin cambios
```

Cuando `ensurePlayable` corre, la pista **ya tiene** un mapeo confirmado, así que E1 lo encuentra y la admisión de §3 se cumple tal cual: ningún `CandidateMatch` entra en el pipeline. Esto **cierra «Qué queda abierto» 14 de ADR-0005 para este camino**: la petición sin `track_id` no entra por la firma canónica, sino que **obtiene** su `track_id` antes. Los demás caminos sin `track_id` (importación, loved tracks) siguen como estaban.

Los dos pasos son **idempotentes por separado** y van en el mismo endpoint del API, en este orden. Si el primero tiene éxito y el segundo rechaza (cuota de D-57, por ejemplo), queda una `Track` `metadata_only` sin job. **No es un defecto**: es una pista conocida y sin audio, exactamente el estado de D-08/D-38; repetir el clic la reutiliza por R0. §3 se ocupa de qué ve el resto en ese caso.

#### 1.1 De dónde salen los metadatos

- **Método nuevo en `MusicCatalogProvider`**: una consulta por `video_id` que devuelve un `CandidateTrack` o `None` si el proveedor no lo conoce, con la misma traducción desconfiada y los mismos topes que `search_tracks` (`_MAX_TEXT_LENGTH`, descartar antes que inventar; `m7-search.md` §4.2). Un fallo **lanza** (`ProviderError`), nunca devuelve `None` para decir «falló». Se llama **fuera** de toda transacción y de todo lock.
- **Sin duración no hay pista.** `duration_ms_canonical` es `NOT NULL` y ADR-0001 fija que desconocida ≠ cero. Si el proveedor no la da (ni el método nuevo ni `duration_of`), la materialización **se rechaza con un error explícito**. No se inventa.
- **`VariantDescriptor`** se deriva con el normalizador de ADR-0001 §4 sobre el título del proveedor, igual que cualquier otra pista; `explicitness = unknown` si el proveedor no se pronuncia; `is_official_audio` desde `video_type`.
- **Artista primario:** se reutiliza un `artist` existente con el mismo `name_normalized` (mismo `normalizer_version`); si no hay, se crea. Es una regla propia y gruesa: **dos homónimos acaban en el mismo artista**. Se acepta en v1 porque no hay identidad de artista entre fuentes (ADR-0001 §5: todo es texto) y porque es lo que corrige el split de §9; queda en riesgos.
- **Álbum: ninguno en M7.** `CandidateTrack` trae `album_title` pero no `browse_id`, y casar un álbum por título es justo el error de la etapa E del baseline (D-108). La pista queda sin `album_track`; el álbum llega cuando se materialice por su página (D-08) o por una importación.

### 2. Duplicados de pista canónica

**Decisión: antes de crear, solo se busca por `video_id` (R0). No se busca por texto, ni exacto ni aproximado.** Si dos usuarios eligen dos `video_id` distintos de la misma canción, **salen dos pistas canónicas**. Es una consecuencia aceptada y la corrige el **merge** de ADR-0001 §9.

Por qué no la búsqueda por clave exacta (opción 5):

- **Es R2 sin sus guardas.** `title_normalized` + artista + `variant_key` + Δ duración es la entrada del scoring de M11; quitarle el score y las degradaciones de §6.3 lo hace **más** permisivo, no menos. Sería el scoring por la puerta de atrás, que D-142 excluye.
- **Un merge automático equivocado es peor que un duplicado.** Dos grabaciones distintas con el mismo título y artista y duración parecida (versión de álbum y de single, una remasterización que el baseline trata como cosmética, ADR-0001 §3) se fundirían **sin nadie a quien preguntar**, y la pista que el usuario eligió no sería la que suena. D-33: ante duda razonable, se pregunta; aquí no hay a quién. Un duplicado, en cambio, es visible y reversible sin pérdida.
- **Encima, no cabe en el esquema:** con `UNIQUE(track_id)` en `track_recording`, reutilizar una pista existente obligaría a **descartar** el `video_id` elegido, que es lo contrario de D-142 («confirma su `video_id`»).

**Lo que sí mitiga el duplicado, sin decidir identidad:** la búsqueda enseña primero lo local. P3 ya excluye de «Not on your server yet» los `video_id` con `track_recording`, y «On your server» sale encima; el usuario ve la pista que ya existe antes de pedir otra. Detectar posibles duplicados para un administrador (misma clave exacta, sin actuar) es trabajo de M24, no de M7.

### 3. Privacidad

#### 3.1 Lo que se decide aquí, valga lo que valga la respuesta de §3.2

1. **La entrada en el catálogo ya delata algo, y se acota a eso.** Que exista una `Track` sin audio revela que **alguien** buscó y eligió esa canción. Es el mismo orden de revelación que D-83 acepta para `AVAILABLE` («que el audio exista no revela quién lo pidió»): se revela el **qué**, nunca el **quién** ni el **cuándo**. Para que siga siendo solo eso:
   - **`track.created_at` no entra en el contrato compartido** (ni en filas de búsqueda, ni en Catalogue, ni en ninguna ordenación visible tipo «añadidas recientemente» del catálogo compartido). Una marca de tiempo junto a una pista sin audio es actividad de otro con reloj.
   - **Nada de la pista apunta a su solicitante.** El vínculo usuario ↔ pista vive solo en la solicitud (`job_requester`, `bulk_download_item`, ADR-0005) y en la auditoría (§5.2), nunca en `track`, `artist` ni `track_recording` (`resolution_id` queda `NULL` en este camino).
   - **El artista nuevo** que se cree con la pista revela lo mismo y se trata igual.
2. **La proyección por pista de ADR-0005 §16.1 no cambia.** Para quien no tiene relación propia, una pista materializada por otro y sin audio es **`NOT_AVAILABLE` con Download**, haya o no un job en vuelo. Si la pide, R0 la reutiliza y E3 lo adjunta al job existente (D-83). Nunca ve «Downloading» ni «Matching» de otro.
3. **El caso del §1 —materializada, sin job porque la cuota rechazó— es indistinguible** para los demás de una que está bajando para otros: las dos son `NOT_AVAILABLE`. Es lo que D-83 exige.

#### 3.2 Pregunta para el owner: en qué sección sale una pista sin audio que dio de alta otro

Es la subpregunta de Q5 (`m7-search.md` §6) y **sigue abierta**: D-141, D-143 y D-144 no la cierran. Es comportamiento visible, así que es del owner. **No bloquea este ADR ni P6**; **bloquea P3**, cuyo filtro depende de la respuesta.

Referencia de producto: Spotify no tiene el caso (un solo catálogo). Lo más parecido es Apple Music con biblioteca + catálogo, que separa «lo tuyo» de «lo del catálogo» por **disponibilidad para ti**, no por quién lo añadió. Esa referencia es por analogía, no medida, y queda dicha como tal.

- **A.** Sale en **«On your server»** como no disponible, con Download (como en la página de álbum, D-08). Es lo que hoy dice el texto de P3 y la opción A de Q5. Revela en la sección local que alguien la eligió.
- **B (recomendada).** Hasta tener audio, sale en **«Not on your server yet»**, como cualquier resultado externo. Es la extensión directa de D-83 —«en vuelo» colapsa en «no disponible»— a la sección: **«On your server» = `AVAILABLE` o relación propia viva; lo demás es externo.** No cuesta nada: pulsar Download sobre ella cae en R0 y reutiliza la pista, sin duplicado. Y es la que menos revela: la sección local nunca enseña lo que otro pidió y no llegó a bajar.
- **C.** No sale en ninguna búsqueda hasta tener audio, ni siquiera como externa. Rechazable: el proveedor la seguiría devolviendo, así que habría que ocultar un resultado legítimo y el usuario no podría pedirla.

Con B, la regla de P3 cambia de «excluir los `video_id` con `track_recording`» a «excluir los `video_id` cuya pista sea `AVAILABLE` o tenga relación propia viva del usuario».

### 4. Concurrencia e idempotencia

**La clave de convergencia de la materialización es el `video_id`, y la garantiza un índice único, no un lock.**

1. **P6 añade un índice único sobre `track_recording.video_id`** (migración nueva). Es lo que ADR-0001 §2 ya afirmaba y el esquema no hacía. La migración **comprueba antes** si hay `video_id` repetidos y, si los hay, **falla con un mensaje explícito** en vez de resolverlos: decidir cuál se queda es una corrección administrativa (§5.3), no algo que una migración haga sola.
2. **Una transacción, en este orden**, después de leer al proveedor (§1.1) y sin ninguna E/S dentro:
   1. R0: si el `video_id` ya tiene `track_recording` ⇒ devolver su `track_id` (siguiendo `merged_into_id`, ADR-0001 §9) y terminar.
   2. Reutilizar o crear el `artist`.
   3. Insertar la `track`.
   4. `INSERT INTO track_recording … ON CONFLICT (video_id) DO NOTHING RETURNING id`.
   5. Si no devuelve fila, otra petición ganó: **se deshace la transacción entera** —la `track` y el `artist` recién creados desaparecen con ella, sin huérfanos— y se relee por `video_id` el `track_id` ganador. Es la misma forma que `_LostTheRace` en `MatchingService.choose`.
   6. Escribir la auditoría (§5.2) **en la misma transacción**.
3. Después, `ensurePlayable(track_id, …)` con su idempotencia de siempre: dos usuarios que llegan a la vez acaban con **una** pista, **un** job y **dos** `job_requester` (ADR-0005 §3 paso 5).

**Por qué no un advisory lock.** El índice único es la invariante; la carrera es rara (dos personas eligiendo el mismo vídeo en el mismo instante) y perderla cuesta un rollback barato. Un lock nuevo (`classid` 6 por `crc32(video_id)`) solo ahorraría ese rollback a cambio de otra entrada en `advisory-lock-keys.md` y otra regla de orden de adquisición. Si la medición demuestra lo contrario, se añade ahí, con su entrada en el registro.

**Prueba exigible a P6:** dos materializaciones concurrentes del mismo `video_id` contra PostgreSQL real dejan **una** `track`, **una** `track_recording` y ningún `artist` huérfano. Debe verse en rojo quitando el índice único.

### 5. Quién puede hacerlo y cómo se corrige un error

#### 5.1 Permiso

**`downloads.request`** (D-35), sin permiso nuevo, y **comprobado antes de escribir en el catálogo compartido**, no solo dentro de `ensurePlayable`: un usuario sin permiso no puede dar de alta pistas aunque luego no se le deje descargarlas. Es el mismo razonamiento de ADR-0005 §12 para el lote: Download es Download.

**Asimetría que se deja dicha:** `choose_version` exige `downloads.manage.own` (`interfaces/http/track_row.py:191`), porque resuelve una solicitud **ya hecha**. Este botón es **la solicitud** —que además confirma, por D-142—, así que le corresponde `downloads.request`.

#### 5.2 Auditoría

Se reutiliza la de M5b sin rediseñarla: **una `AuditAction` nueva** (p. ej. `CATALOG_SEARCH_RESULT_CONFIRMED`) con el actor (`load_audit_actor`), el recurso (`track`) y el `video_id` en el resumen de cambio, **en la misma transacción** que la identidad y **no *best effort***, por la misma razón escrita en `choose`: afirmar una identidad sobre la pool global es una acción cuya evidencia es el punto. Solo se escribe cuando RS **crea** la identidad; el camino R0 no afirma nada y no audita. Visible solo con permiso administrativo; seudonimizada al borrar la cuenta (D-85).

#### 5.3 Corrección

**No hay camino nuevo.** Se corrige con las operaciones de ADR-0001 §9 —**rebind** (otra grabación para la misma pista), **merge** (dos pistas que son la misma, el caso del §2) y **split**—, que escriben `confidence = asserted` y por tanto ganan a `matched_manual` por `confidence_rank`. La auditoría de §5.2 dice quién confirmó qué y cuándo, que es lo que el administrador necesita para decidir.

**Esas operaciones no tienen pantalla ni endpoint hoy.** Llegan en **M24** (los comentarios del código lo llaman «M24a»). Hasta entonces, un clic equivocado **se queda** para todos, que es la consecuencia que el owner aceptó en D-142. Este ADR no diseña esa pantalla.

## Rationale

- Cumple D-142 literalmente: el clic confirma ese `video_id`, sin scoring, y reutiliza si ya está mapeado.
- No toca la regla de admisión de M13: lo que entra en `ensurePlayable` sigue siendo un mapeo confirmado.
- Reutiliza piezas que ya existen —`matched_manual`, `confidence_rank`, la auditoría de M5b, la proyección de §16.1, la forma de la carrera de `choose`— en vez de abrir otras.
- Lo único nuevo en el esquema es un índice que ADR-0001 ya daba por hecho.

## Consequences

### Positive

- Download desde la búsqueda reutiliza M13 entero; no hay segundo motor de descarga (ADR-0003 frontera 12).
- El catálogo compartido nunca recibe metadatos del cliente.
- `(provider, video_id)` pasa a ser único de verdad, también para M11 y M12.

### Negative / trade-offs

- **Duplicados de pista canónica**: la misma canción elegida desde dos `video_id` da dos pistas, visibles en el catálogo hasta que un administrador las fusione, y sin herramienta para hacerlo hasta M24.
- **Un clic equivocado se queda para todos hasta M24** (aceptado en D-142).
- **Artistas homónimos se funden** por nombre normalizado.
- **Pistas sin álbum** desde este camino, hasta que el álbum se materialice por otro.
- **Una llamada más al proveedor** por Download desde la búsqueda, contra el mismo presupuesto acotado de `m7-search.md` §4.1.
- La existencia de la pista revela que alguien la eligió (el qué, no el quién ni el cuándo; §3.1).

## Qué queda abierto

1. **§3.2, para el owner:** sección de una pista sin audio que dio de alta otro. Recomendación B. Bloquea P3.
2. Si la migración del índice único encuentra `video_id` repetidos en una base existente, cómo se limpian (corrección administrativa, M24, o a mano con el owner).
3. Detección de posibles duplicados para administradores (sin actuar sobre la identidad): M24.
4. El nombre exacto del método nuevo del proveedor y de la `AuditAction` los fija P6.

## Validation / revisit trigger

- P6 entrega la prueba de concurrencia del §4, vista en rojo sin el índice.
- P6 entrega pruebas de: R0 reutiliza sin reescribir la confianza existente; sin `downloads.request` no se escribe nada en el catálogo; sin duración no se crea pista; la auditoría se escribe en la misma transacción y su fallo deshace la identidad.
- Revisar si los duplicados del §2 resultan frecuentes en uso real: entonces la detección de M24 sube de prioridad, y no la deduplicación automática.
- Revisar §4 (lock frente a rollback) si las métricas muestran carreras perdidas frecuentes.
