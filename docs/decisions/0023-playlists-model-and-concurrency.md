# ADR-0023 — Playlists: modelo de ítems, concurrencia y borrado

- Estado: **aceptado** (2026-10-17, M9), con las enmiendas ya insertadas en ADR-0001 y ADR-0011. Lo aprobó el orquestador con la
  especificación `docs/specifications/m9-playlists.md`.
- Decisiones del owner que lo motivan: D-175, D-176, D-177, D-178, D-179,
  D-180, D-182.
- Enmienda: **ADR-0001 §9** (merge) y **ADR-0011 §10.6** (acciones por estado).
  Aplaza: **ADR-0011 L105** (`Idempotency-Key` al crear playlist).

## Contexto

M9 introduce el primer estado privado **editable y ordenado** del usuario.
Tres ADR anteriores lo tocaban sin haberlo construido:

- ADR-0001 L284 y L333 daban por hecho que una pista no se repite en una
  playlist («respetando restricciones de unicidad»). D-175 decide lo contrario,
  como Spotify y Apple Music (`docs/discovery/playlists-research.md` §1), y el
  contrato de M6 ya lo anticipaba (`routes/catalog.py` L266-279: `item_id` no es
  `track_id`).
- ADR-0011 L63 fija `revision` + `If-Match`/`ETag` y `409`, sin decir qué
  escrituras lo exigen.
- ADR-0011 L105 exige `Idempotency-Key` al crear playlist; no existe la
  infraestructura.
- ADR-0011 §10.6 pone `add_to_playlist` sólo en filas `available`; D-177 permite
  añadir pistas sin audio.

## Decisión

### 1. Ítems con identidad propia y orden denso

`playlist_item` tiene **UUID propio** (`item_id` del contrato), estable ante
reorden. Sin `UNIQUE (playlist_id, track_id)`. Orden por entero **denso**
0..n-1 con `UNIQUE (playlist_id, position) DEFERRABLE INITIALLY DEFERRED`;
cada mutación toma `FOR UPDATE` sobre la fila `playlist` y renumera en la
misma transacción. Topes propios configurables: 10 000 ítems por playlist,
1 000 playlists vivas por usuario. `playlist_item` no lleva `user_id`: la
propiedad llega por `playlist`, y toda consulta de ítems se hace a través de
ella. `track_id` es `ON DELETE RESTRICT`.

Alternativas descartadas: posiciones con huecos o fraccionales (complejidad
de rebalanceo sin un coste medido que la justifique); `user_id` desnormalizado
en el ítem (exigiría FK compuesta y no añade aislamiento que la consulta por
`playlist` no dé).

### 2. Concurrencia optimista

`revision` sube en toda mutación; `ETag: "<revision>"` es la revisión del
contenido propio de la playlist, **no** un hash de la respuesta compuesta (las
filas llevan disponibilidad por usuario que cambia sin que la playlist
cambie), así que no se usa para `If-None-Match`. `If-Match` **obligatorio** en
`PATCH` (nombre/descripción) y en `move` (dependen de la versión que vio el
cliente); **opcional** en añadir (al final) y quitar (por `item_id`). Falta ⇒
`428`; no coincide ⇒ `409 conflict.playlist_revision` (no `412`, por ADR-0011
L63). El cliente adopta la revisión de cada respuesta de escritura; ante un
409 avisa y recarga, sin reintentar solo.

### 3. Enmienda de ADR-0001 §9 (merge)

Un merge `Track A → B` reescribe `playlist_item.track_id` de A a B
**conservando todos los ítems, sus `id`, sus posiciones y su `added_at`**. Con
duplicados permitidos (D-175) no hay colisión de unicidad que resolver: el
riesgo de ADR-0001 L333 desaparece para las playlists (sigue aplicando a likes
y a cualquier otra relación única). El `RESTRICT` de `playlist_item.track_id`
obliga a que M24 lo haga explícitamente.

> **Texto a insertar en ADR-0001**, como nota en blockquote justo después del
> punto «Merge» de §9 (L284), siguiendo el patrón de ADR-0011 L464:
>
> > **2026-10-17 (M9, D-175, ADR-0023 §3).** Una playlist **sí** puede contener
> > dos veces la misma pista. Al fusionar `A → B`, los ítems de playlist se
> > reescriben de A a B conservando todos (id, posición, `added_at`): no hay
> > unicidad que respetar en `playlist_item`. La restricción de unicidad de
> > este punto sigue valiendo para likes y demás relaciones únicas.
>
> Y en L333, al final de la viñeta de `merge`: «(Para playlists, resuelto por
> ADR-0023 §3: no hay colisión.)»

### 4. `Idempotency-Key` aplazado

M9 **no** construye la tabla `(user_id, endpoint, key) → respuesta` de
ADR-0011 L105. Consecuencias aceptadas: un reintento de `POST /me/playlists`
tras perder la respuesta puede crear una segunda playlist (visible y barata de
borrar); un reintento de añadir sin `allow_duplicate` choca con el aviso de
duplicado (409) en vez de duplicar en silencio. Se construye cuando llegue la
primera creación cara: la confirmación de importación de M20 (500 pistas).

### 5. Enmienda de ADR-0011 §10.6

`add_to_playlist` se anuncia en **todos** los estados de una pista del
catálogo (`not_available`, `matching`, `needs_pick`, `queued`, `downloading`,
`failed`, `available`), porque la pertenencia no depende del audio (D-177,
ADR-0011 L425). **Nunca** en una fila externa (D-178). Sigue atada a
`playlists.manage.own`.

> **Texto a insertar en ADR-0011**, como nota en blockquote justo después de la
> tabla de §10.6 (tras la fila `available`, L462, antes de la nota de
> `matching` de L464):
>
> > **`add_to_playlist` en todos los estados de catálogo (M9, 2026-10-17,
> > D-177, D-178, ADR-0023 §5).** Las filas `not_available`, `matching`,
> > `needs_pick`, `queued`, `downloading` y `failed` también anuncian
> > `add_to_playlist`: pertenecer a una playlist no depende del audio (L425).
> > Una fila externa (sin `track` del catálogo, o pista ajena sin audio que la
> > búsqueda presenta como externa, D-150) **nunca** la anuncia.
>
> Y en L63, al final: «Qué escrituras exigen `If-Match`: ADR-0023 §2.» Y en
> L105, al final: «Aplazado para playlists en M9: ADR-0023 §4.»

### 6. Borrado blando

`playlist.deleted_at`; toda lectura y escritura filtra `deleted_at IS NULL` y
una playlist borrada responde el mismo `404` que una ajena. `melora_app` no
tiene `DELETE` sobre `playlist`; el borrado con la cuenta llega por la cascada
desde `app_user`. La restauración (90 días, D-180) y la purga llegan con su
pantalla.

## Consecuencias

- Positivas: el contrato de M6 se cumple sin cambios; el merge de M24 es más
  simple para playlists; el cliente puede reordenar con claves estables.
- Negativas: mover en playlists grandes reescribe muchas filas (acotado por el
  tope); sin idempotencia, la creación no es segura ante reintentos; la
  retención de borradas no tiene purga hasta un milestone posterior.

## Revisar si

- Una playlist real supera el tope o el `GET` de detalle es lento (paginación
  por cursor, ADR-0011 §3).
- M20 necesita importar playlists grandes (idempotencia, añadido en bloque).
- Llega SSE (M19): `library.changed` con `scope: playlists` (ADR-0009 L247).
