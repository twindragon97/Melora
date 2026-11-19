# M24d · Merge de duplicados (pistas y artistas) — especificación

Fecha: 2026-11-13. Estado: **borrador para el orquestador**. Las preguntas del §7 las decide el owner; el resto son
decisiones internas propuestas para ADR-0043 (Anexo A).

Fuentes que **no** se reabren: D-363, D-364 (`docs/discovery/open-questions.md`), `docs/discovery/merge-inventory.md`
(§1-§7), `docs/research/merge-duplicates-research.md`. Reglas vigentes: ADR-0001 §9 (y sus notas de M9/M10), ADR-0020 §2,
ADR-0024 §5, ADR-0025, D-206, ADR-0007 (precedente de `artwork.merged_into_id`), 0064 y 0050 (precedente de función
`SECURITY DEFINER` para una operación destructiva multitabla).

Etiquetas: **[D-nnn]** decidido por el owner · **[ADR]** fijado en un ADR · **[PROPIO]** propuesta de esta spec, revisable ·
**[A VERIFICAR]** dato que la pieza comprueba en el código antes de escribir; si el código dice otra cosa, gana el código y
se anota aquí.

Abreviaturas: **S** = `MeloraServer/src/melora`, **C** = `MeloraClient/lib`, **A → B** = A absorbida, B superviviente.

---

## 0. Resumen y troceado

El admin ve una lista de **posibles duplicados** que propone el sistema, compara dos lado a lado (solo catálogo), elige cuál
se queda y confirma. El merge mueve lo privado de A a B sin enseñarlo, deja `A.merged_into_id = B`, y queda en un
**registro** desde el que «Undo merge» lo devuelve tal como estaba [D-363, D-364]. Nunca hay merge automático [ADR-0020 §2].

### 0.1 Entregas

| Entrega | Contenido | Migraciones | Piezas | Marcos |
|---|---|---|---|---|
| **M24d-0** | Maquetas HTML móvil y escritorio aprobadas por el owner [D-364.1]. Las hace el orquestador | — | — | todos |
| **M24d-1** | **Pistas**: esquema, funciones de merge y undo, lecturas con id viejo, candidatos, rutas, cliente | 0070, 0071, 0072 | §5.1 | 01-06 / D01-D06 |
| **M24d-2** | **Artistas**: columna, lecturas, función, candidatos, cliente | 0073, 0074 | §5.1 | 01-06 en modo artista |

Álbumes fuera [D-363.1]. Orden: 0 → 1 → 2. Reparto como M24b: **S** `server-engineer`, **I** `test-verifier`
(integración, después), **C** `flutter-client-engineer`. Una pieza por encargo; revisión y auditoría antes de cada
paquete de prueba (`milestone-gates.md`).

**Excepción al reparto S/I:** las piezas que escriben funciones PL/pgSQL (S2*, S3*, S11*) **no tienen pruebas
unitarias** posibles. Implementan y comprueban que la migración aplica en `melora_ci`; las pruebas por regla, con la
mutación en rojo, son de las piezas I que las siguen.

### 0.2 Convenciones comunes

- Errores con `problem_response`: `401`, `403 auth.permission_denied`, `404 not_found`, `422 validation_error`,
  `503 unavailable` (con `Retry-After`), y los `409` propios del §2.
- **`Cache-Control: no-store`** en todas las respuestas nuevas, también en errores.
- **Permiso:** `catalog.correct` (`identity/permissions.py:66`, en el paquete Admin L119; Owner lo tiene todo). Es la
  primera ruta que lo usa. Sin permiso nuevo ni migración de permisos. El cliente pinta la entrada «Duplicates» mirando
  `permissions[]`.
- **Privacidad [D-363.4]:** ninguna respuesta, log, evento de auditoría ni texto de la UI deriva de datos privados: ni
  usuarios, ni recuentos de likes, playlists, escuchas o seguidores. Solo se muestra catálogo.
- **Imagen Docker:** toda entrega con cambio de servidor reconstruye `api` **y** `worker` antes del banco.
- **Migraciones:** la primera libre es la **0070** (última: `0069_instance_read_grants.py`). Cada pieza con migración
  corre la **batería de integración completa**, con `MELORA_DB_NAME=melora_ci` en todo comando fuera de pytest. Las
  tablas nuevas con FK a `app_user` entran en el `TRUNCATE` de `tests/integration/test_owner_bootstrap.py`. Los CHECK de
  enumeraciones van como **tupla literal** (`_MERGE_KINDS`, `_MOVED_TABLES`, `_AUDIO_OUTCOMES`).
- **UI:** `docs/architecture/ui-feedback-guide.md` §3 en toda pieza C y fidelidad 1:1 con el HTML aprobado en M24d-0.

---

## 1. Pantallas y estados (marcos para las maquetas M24d-0)

Numeración: `NN` móvil (`docs/design/m24d-mobile.html`), `DNN` escritorio (`docs/design/m24d-desktop.html`). Móvil:
fila «Duplicates» en Server administration. Escritorio: entrada «Duplicates» en el hub «Server» [D-364.1]. Solo con
`catalog.correct`. Textos [PROPIO] salvo que se diga.

### 01 / D01 · Fila de entrada

| estado | qué ve |
|---|---|
| normal | «Duplicates» · subtítulo «{n} possible duplicates» (pistas + artistas) |
| cero | «No duplicates found» |
| error de carga | «—», la fila sigue navegable |

### 02 / D02 · Lista de candidatos

- Pestañas **Tracks / Artists** (Artists deshabilitada con «Coming soon» hasta M24d-2). Acción secundaria «Merge history»
  (→ 05).
- Cada fila = **un par**: las dos portadas/avatares, título/nombre, artista, y la **señal** que lo propuso como chip con
  texto (no solo color): «Same title · same artist · Δ 0:01», «Same name», «Same MusicBrainz ID».
- Por fila: «Compare» (→ 03) y menú «Not a duplicate» (§2.5).
- Escritorio: tabla A | B, y el panel de comparar (D03) a la derecha sin cambiar de pantalla.
- Si Q2 = a: sección plegada «Dismissed ({n})» al final, con «Restore» por fila.

| estado | qué ve |
|---|---|
| a · cargando | esqueleto de 3 filas, sin «0» |
| b · normal | pares, paginados al hacer scroll |
| c · vacío | «No possible duplicates. Melora proposes pairs with the same title, artist and a similar length.» |
| d · error | mensaje + «Try again» |
| e · par descartado | la fila sale animada y queda un aviso con «Undo» de 5 s (llama a `undismiss`) |
| f · par cambiado por otro admin | al abrirlo: «This pair changed. Refresh the list.»; desaparece al refrescar |

### 03 / D03 · Comparar lado a lado

Dos columnas iguales, solo catálogo:

| dato | pista | artista (M24d-2) |
|---|---|---|
| cabecera | portada, título, artista principal y featured | avatar, nombre |
| identidad | duración, `version_type`, etiqueta de versión, explícita, álbum(es) | canal de YouTube Music, MBID (o «No MusicBrainz ID») |
| fuente | id de vídeo de su grabación, o «No recording» | — |
| audio | «Audio available» / «No audio» / «Downloading…» [D-364.2] | — |
| catálogo | fecha de alta | nº de pistas y álbumes **del catálogo** |
| avisos | Δ de duración > 3 s; `variant_key` distinto («Different version tags») | — |

- Selector **«Keep this one»** en cada columna. Preselección según Q4 [D-365], regla en §5.3.
- Bloqueado (artistas con dos MBID distintos): banner «These artists have different MusicBrainz IDs, so they are
  different artists» y sin botón Merge.

### 04 / D04 · Confirmar

Hoja (móvil) o diálogo (escritorio), sin datos de cuentas:

- «{A} will be merged into {B}. Likes, playlists and other listener data move to {B}. Nobody's data is shown to you.»
- Audio según §4.3: «{B} keeps its audio» / «{B} takes the audio of {A}» / «Neither has audio».
- Si A tiene una descarga activa: «The download of {A} will be cancelled.» [D-364.2]
- «You can undo this from Merge history. A cancelled download is not restarted, and changes listeners make after the
  merge are kept.» (la segunda frase depende de Q1)
- Campo opcional «Reason» (≤ 500, aviso de no poner datos personales; `REASON_MAX_LENGTH` de `audit/entry.py`).
- Botones «Cancel» / «Merge». Al pulsar: «Merging…» en el botón en ≤ 100 ms; el resto deshabilitado.

### 05 / D05 · Resultado y registro («Merge history»)

- Resultado: aviso «Merged into {B}» con acción «Undo» (§2.7) y el par sale de 02 animado.
- Registro: más reciente primero: «{A} → {B}», fecha, actor (display name), «Merged» / «Undone {fecha}». Por fila
  «Undo merge» si `can_undo`; si no, la razón en texto: «Undo the later merge into {B} first», «{B} has new audio since
  the merge».

| estado | qué ve |
|---|---|
| a · cargando / b · normal / c · vacío «No merges yet» / d · error + «Try again» | |
| e · undo en curso | «Undoing…» en la fila |
| f · undo hecho | la fila pasa a «Undone» resaltada; el par vuelve a 02 |
| g · undo bloqueado (`409`) | la razón del servidor bajo la fila, persistente |

### 06 / D06 · Errores del merge

| causa (§2) | qué ve |
|---|---|
| `409 merge.stale` | «This pair changed while you were looking. Refresh.» Vuelve a 02 refrescada |
| `409 merge.busy` | «Melora is busy with these tracks. Try again in a moment.» Merge vuelve a estar activo |
| `409 merge.mbid_conflict` | el banner de 03 |
| red / 5xx | «Couldn't merge. Nothing was changed.» y el botón vuelve a «Merge» |

---

## 2. Contrato HTTP

Todas exigen `catalog.correct`; todas `no-store`. `{kind}` ∈ `tracks` | `artists` (este último desde M24d-2; antes `404`).

### 2.1 `GET /api/v1/admin/catalog/duplicates?kind=track|artist&cursor=&limit=` (nuevo)

`200 {"items": [Pair], "next_cursor": str|null, "total": int}`; `limit` 1-50 (defecto 25).
`Pair = {"pair_key": "<low_id>:<high_id>", "a": Summary, "b": Summary, "signals": [Signal]}`, con `a.id < b.id`.
`Signal` ∈ `{"kind":"same_title_artist","duration_delta_ms":int}`, `{"kind":"same_name"}`, `{"kind":"same_mbid"}`.
`Summary` (pista) = `{id, title, artist_name, duration_ms, version_type, artwork, has_audio, is_downloading}`;
(artista) = `{id, name, artwork}`. `total` cuenta pares (dato de catálogo). Con `?dismissed=true` lista los descartados
(si Q2 = a).

### 2.2 `GET /api/v1/admin/catalog/{kind}/{id}/merge-preview?into={id}` (nuevo)

`200 {"absorbed": Detail, "survivor": Detail, "audio_outcome": "keep_survivor"|"take_absorbed"|"none",
"cancels_download": bool, "warnings": ["variant_differs"|"duration_over_3s"], "blocked": null|"mbid_conflict",
"suggested_survivor_id": uuid}`. `Detail` = los campos de 03. Errores: `404` si alguno no existe o ya está fusionado;
`422` si `id == into`.

`suggested_survivor_id` es el id de la fila preseleccionada (regla en §5.3, Q4). El cliente la marca como «Keeps» y el
admin puede cambiarla; el servidor **no** la impone: el merge usa el par `{absorbed, survivor}` que mande el cliente.

### 2.3 `POST /api/v1/admin/catalog/{kind}/{id}/merge` (nuevo)

Cuerpo `{"into_id": uuid, "reason": str|null}` (`reason` ≤ 500). `200 {"merge_id", "survivor_id", "audio_outcome",
"download_cancelled": bool}`.

| error | cuándo |
|---|---|
| `422 validation_error` | `into_id == id`, `reason` > 500 |
| `404 not_found` | alguna de las dos no existe |
| `409 merge.stale` | alguna ya tiene `merged_into_id` (incluye repetir la petición: no hace falta `Idempotency-Key`) |
| `409 merge.busy` | `lock_timeout` al bloquear las filas (§4.6) |
| `409 merge.mbid_conflict` | artistas con MBID distinto |
| `400 merge.invalid_request` | la función rechaza los argumentos (`P0M21`; normalmente la ruta valida antes y da el `422`) |
| `409 merge.conflict` | la función capturó un error de integridad (`P0M23`); «Couldn't merge. Nothing was changed.» |
| `500` | falta la fila de auditoría de la transacción (`P0M20`): defecto, cuerpo genérico |

Tabla completa de SQLSTATE → HTTP en §3.2. Ninguna respuesta lleva detalle de PostgreSQL (H8).

### 2.4 `GET /api/v1/admin/catalog/merges?kind=&cursor=&limit=` (nuevo)

`200 {"items":[{"merge_id","kind","absorbed":Summary,"survivor":Summary,"actor_display_name","merged_at","reason",
"undone_at":null|ts,"can_undo":bool,"undo_blocked_by":null|"later_merge"|"audio_changed"|"already_undone"}],
"next_cursor"}`. `actor_display_name` se resuelve **al leer** desde `actor_user_id` (H4); «deleted user» si es NULL.
Todo sale de `catalog_merge` y de las filas de catálogo, **nunca** de `catalog_merge_moved_row` (§3.1):
`later_merge` = existe un merge posterior vivo con `survivor_id = B` o B tiene `merged_into_id`; `audio_changed` = los
`track_asset` actuales de B no son `catalog_merge.audio_asset_ids`.

**Corregido al implementar S8 (2026-11-14).** Esa descripción de `later_merge` **no** es la que hay que
implementar: la buena es el predicado de **dos ramas** de §3.2 («Decidido antes de S3a»), que es el que tiene la
función, y S8 lo **importa** del mismo módulo en vez de reescribirlo —si los dos textos divergen, el registro
miente—. En concreto, la coletilla «**o B tiene `merged_into_id`**» **no** se añade como rama aparte: la función
no la tiene, y ese estado —B fusionada sin un merge vivo que la absorba— es incoherente y el undo lo rechaza con
`P0M10`. Y `audio_changed` se implementa con la definición literal de §4.3 (*algún `asset_id` de
`audio_asset_ids` ya no tiene fila `track_asset` con `track_id = survivor_id`*): su prueba usa un asset
**cambiado por otro con el mismo recuento**, que es lo que distingue esa definición de un simple conteo.

**La prueba que garantiza la coincidencia no comprueba el registro aislado:** lee el veredicto del registro,
**llama al undo**, y exige que coincidan. Si el registro dijera que se puede y la ruta respondiera `409`, el
admin pulsaría un botón que falla.

### 2.5 `POST /api/v1/admin/catalog/duplicates/dismiss` y `/undismiss` (nuevos)

Cuerpo `{"kind", "a_id", "b_id"}` (el servidor ordena). `204`. Los dos son idempotentes. Errores: `404` si alguna no
existe, `422` si son la misma.

### 2.6 Lecturas con un id fusionado (rutas existentes, cambio **aditivo**)

Toda ruta que recibe un id de pista (y de artista en M24d-2) en la ruta o en el cuerpo **resuelve un salto** a la
superviviente y responde como si se hubiera pedido B [PROPIO, Anexo A decisión 1]:

- el cuerpo describe a **B**, con `id` = B;
- campo nuevo `redirected_from: "<A>"` **solo** cuando hubo redirección (clave que ningún parser conoce);
- `200`, no `301`: el cliente instalado no sigue redirecciones de API.

**C0 hecha** (`docs/quality/m24d-design-review.md`): el cliente instalado tolera `id` = B con `redirected_from`. Con
estas condiciones del servidor:

- **Nombre fijo:** el campo se llama exactamente `redirected_from`. La redirección **nunca añade** `track`, `video_id`
  ni `browse_id` a un objeto que antes no los traía (los discriminadores por clave del cliente,
  `search_responses.dart:216-217` y `:423`).
- **R1 · `GET /me/library/tracks/contains?ids=…`:** responde con **las claves pedidas** (A) y el valor de la
  superviviente; nunca cambia la clave a B (`library_saves_controller.dart:280-285` descarta claves no pedidas).
- **R2 · `POST /media/tickets`:** **no redirige `asset_id`**. El asset de A se sigue sirviendo con su id, o el ticket
  se devuelve con el `asset_id` pedido (`media_tickets_responses.dart:81-88` empareja por id exacto).
- Riesgos aceptados: R3 (filas A en pantalla sin progreso hasta releer; pieza de cliente opcional), R4 (un like sobre
  una fila A vieja cae en B).

**Enmienda ADR-0024 L116** («fusionada ⇒ 404» pasa a «fusionada ⇒ superviviente»).

#### 2.6.1 Inventario fijado (medido el 2026-11-14), y tres correcciones que cambian la pieza

El `[A VERIFICAR]` queda resuelto. **Once rutas reciben un `track_id`** del cliente, más dos que reciben
`asset_id` de audio y **no** redirigen. Y la lista que tenía escrita arriba era **equivocada en tres puntos**:

- **No existe `GET /tracks/{id}`.** Era la ruta que encabezaba la lista y el hogar natural de
  `redirected_from`. Lo único bajo `/tracks/{...}` es `POST /api/v1/tracks/{track_id}/resolution`.
- **Solo UNA ruta devuelve un objeto de pista**, `POST /me/downloads`, **y ya resuelve el salto** desde M13 con
  `resolve_live_track_id` (`acquisition/store.py`). O sea que `redirected_from`, tal como está diseñado —un
  campo en el cuerpo que describe a B—, **hoy no tiene casi dónde aparecer**. El nombre y la forma del campo se
  conservan para cuando exista una ruta que devuelva pista, pero **la pieza no es «añadir un campo»: es hacer
  que la operación funcione sobre la superviviente**.
- **El trabajo real es heterogéneo**, porque hoy cada ruta falla distinto: `404`, `422`, `200` con rechazo por
  elemento, y **dos que responden `204` sin hacer nada**.

**Y hay un resolvedor que reutilizar, no que inventar:** `resolve_live_track_id` (`acquisition/store.py`) ya
sigue la cadena, detecta ciclos y se usa en cinco sitios. La pieza lo aplica en el borde de las rutas.

| # | ruta | id | hoy con una pista fusionada |
|---|---|---|---|
| 1 | `GET /me/library/tracks/contains` | query `ids` (1-50) | `200` con `false` |
| 2 | `PUT /me/library/tracks` | query `id` | **`404`** `library.track_not_found` |
| 3 | `DELETE /me/library/tracks` | query `id` | **`204` que no quita nada** |
| 4 | `POST /me/playlists` | body `initial_track_id` | `422` `playlist.unknown_track` |
| 5 | `POST /me/playlists/{id}/items` | body `track_id` | `422` `playlist.unknown_track` |
| 6 | `POST /me/listens` | body `items[].track_id` (lote) | `200` con el ítem `rejected/unknown_track` |
| 7 | `POST /me/now-playing` | body `track_id` | **`204` que no hace nada**, sin llegar a Last.fm |
| 8 | `POST /me/downloads` | body `track_id` | **ya resuelve el salto** |
| 9 | `POST /me/bulk-downloads/{id}/rotate` | body `track_id` | sin determinar leyendo |
| 10 | `POST /tracks/{track_id}/resolution` | path | **`404`** (`matching/target_source.py` filtra `merged_into_id IS NULL`) |
| 11 | `POST /me/radios` | body `entry_id` con `entry_kind="track"` | `200`, no filtra |
| B | `POST /media/tickets`, `GET/HEAD /media/audio/{asset_id}` | `asset_id` | **no se redirige** (R2) |

**Lo que de verdad importa de esta tabla son las filas 3 y 7**, los dos `204` silenciosos: quitar un «me
gusta» con el id viejo responde *hecho* y **no quita nada**, y marcar «suena ahora» no hace nada ni llega a
Last.fm. Un `404` al menos le dice algo al cliente; un `204` miente. Las dos son **requisito de prueba
explícito** de su pieza.

**La causa común de 2, 4, 5 y 6** es que las dos condiciones de visibilidad de
`interfaces/http/listen_visibility.py` llevan `NOT_MERGED_CONDITION_SQL` **a propósito** («una pista fusionada
no se muestra, así que tampoco se acepta su escucha»).

**Decidido: el salto se resuelve en el borde de la ruta, y los predicados NO se tocan.** La alternativa
—quitarles el `NOT_MERGED`— arreglaría cuatro rutas de un golpe y es peor: esos predicados los usan también
las **lecturas** (búsqueda, filas de catálogo), donde «una pista fusionada no se muestra» **sigue siendo
cierto y deseado**, así que debilitarlos haría reaparecer las pistas absorbidas en sitios que M24d quiere
limpios. Resolviendo primero, el predicado recibe ya a B, lo acepta por su propio criterio, y conserva
intacto su significado. Coste: una línea por ruta, y hay que acordarse en cada una — por eso el inventario de
arriba es el contrato, y por eso las piezas se agrupan **por fichero de rutas**, no por helper.

**Resuelto midiendo en S4a-3 (2026-11-14), y el resultado corrige la regla general:**

- **Fila 9 · `rotate` ya hace lo correcto, y resolver el salto la ROMPERÍA.** `acquisition/queue_rotation.py`
  busca por `bulk_download_item.track_id`, y el merge **no reescribe** ese `track_id` (0071 solo **cancela**
  los ítems en vuelo, §4.2). O sea que los ítems del lote siguen llevando el id viejo, que es justamente el
  que manda el cliente: resolver a B haría buscar B entre ítems que llevan A, y dejaría de encontrarlos.
  **Queda quieta, con prueba de no-regresión.**
  **Lección, y es la razón de ser de la puerta de medición:** «resolver el salto en el borde» **no** es una
  regla que se aplique a ciegas. Vale cuando la ruta busca **la pista**; no vale cuando busca **filas que
  guardan el id de la pista sin reescribirlo**. Antes de aplicarla hay que preguntarse contra qué columna se
  compara el id.
- **Fila 11 · `radio` no daba `404` pero estaba silenciosamente mal.** La radio se sembraba con el **artista de
  la absorbida** y `mix.entry_ref` apuntaba a A. Arreglado resolviendo en `post_radio`. Es el tipo de fallo
  peor de los tres: no devuelve error, así que nadie lo nota hasta que el resultado es raro.
- **Pendiente, y es de S4c:** `personalization/generation_snapshot_store.py` lee el `entry_ref` de radios **ya
  existentes** sin filtrar `merged_into_id`, así que una radio creada **antes** de un merge conserva
  `entry_ref = A` y su primera pista puede ser la absorbida. Encaja exactamente en S4c (`entry_ref` está en su
  descripción).

### 2.7 `POST /api/v1/admin/catalog/merges/{merge_id}/undo` (nuevo)

`200 {"merge_id", "undone_at"}`. Errores: `404`; `409 merge.undo_blocked` con `{"reason": "later_merge"|
"audio_changed"|"already_undone", "blocking_merge_id": uuid|null}`; `409 merge.busy`; `409 merge.conflict` (`P0M23`) y
`500` (`P0M20`) como en §2.3 (tabla en §3.2).

### 2.8 Auditoría

Acciones nuevas en `AuditAction` (`audit/entry.py:66`): `catalog.track.merged`, `catalog.track.merge_undone`,
`catalog.artist.merged`, `catalog.artist.merge_undone`, `catalog.duplicate.dismissed`,
`catalog.duplicate.undismissed`. Detalle de `catalog.track.merged` / `catalog.artist.merged`: `merge_id`, `kind`,
`absorbed_id`, `survivor_id`. Nada más: **nunca** recuentos ni ids de usuario [D-363.4]. `audio_outcome` **no** va en la
auditoría: lo decide la función y queda en `catalog_merge`. La fila de `merged` / `merge_undone` se escribe **antes** de
la función, con el `merge_id` que genera la ruta (§4.5), y la función la exige y comprueba que su `merge_id` coincide con
el parámetro (§3.2, H2). **Resuelto (M6 de la revisión de diseño, medido en `melora_ci`):** `audit_event` **no tiene**
`target_type` ni `target_id`. Tiene `resource_type text` y `resource_id text` (anulables) y `target_user_id uuid`.
0064 localiza su fila por `target_user_id` porque borra una cuenta; el objetivo de un merge es una pista o un
artista, así que las funciones de M24d la localizan por `action` + `resource_type` + `resource_id` +
`actor_session_id` no nulo + el criterio de `xmin` de 0064 L168-191. `resource_type` = `track` / `artist` /
`catalog_merge`; `resource_id` = el id absorbido, o el `merge_id` al deshacer. El `merge_id` va en
`change_summary` y la función comprueba que coincide con su parámetro.

### 2.9 Tiempo real

Sin evento nuevo en v1 [PROPIO]: los oyentes ven el cambio al recargar sus listas. Si el job cancelado tenía
solicitantes, reciben lo que ya emite la cancelación existente, **después del commit** (§4.5).

---

## 3. Esquema y migraciones

### 3.1 0070 · esquema de pistas (S1)

- **`track`:** `CHECK (merged_into_id IS NULL OR merged_into_id <> id)` (`ck_track_not_merged_into_self`) e índice
  parcial `ix_track_merged_into (merged_into_id) WHERE merged_into_id IS NOT NULL` (patrón 0039:90-111). Hoy no hay
  ninguna fusionada (inventario §7).
- **`catalog_merge`:** registro, **solo catálogo**, legible por la app.

| columna | tipo |
|---|---|
| `id` | uuid PK |
| `kind` | text, CHECK `IN _MERGE_KINDS = ('track','artist')` |
| `absorbed_id`, `survivor_id` | uuid NOT NULL, CHECK distintos (sin FK: sirven para dos tablas) |
| `actor_user_id` | uuid FK `app_user` `ON DELETE SET NULL` |
| `reason` | text NULL, ≤ 500 |
| `audio_outcome` | text CHECK `IN _AUDIO_OUTCOMES = ('keep_survivor','take_absorbed','none')` |
| `audio_asset_ids` | uuid[] NOT NULL DEFAULT `{}` (asset que pasaron a B; para `audio_changed`) |
| `download_cancelled` | bool |
| `merged_at`, `undone_at` | timestamptz; `undone_at` NULL |
| `undone_by_user_id` | uuid FK `app_user` `ON DELETE SET NULL` |

  Índices: `(survivor_id, merged_at DESC) WHERE undone_at IS NULL` (regla LIFO) y `(merged_at DESC)` (registro).
  **Sin instantánea del nombre del actor** (H4: 0064 no la seudonimizaría). El nombre se resuelve **al leer** por
  `actor_user_id` y es «deleted user» si es NULL. `reason` queda como el de la auditoría de admin, con el aviso «Please
  don't write personal data» de la maqueta.
- **`catalog_merge_moved_row`:** lo movido, incluido **dato privado en reposo**. **No entra en
  `USER_SCOPED_TABLES`** sino en `CASCADE_DELETED_USER_TABLES` (S1a-bis): registrarla metería la tabla en el bucle de
  `_delete_private_state`, que corre como `melora_app`, y eso exigiría darle `SELECT (user_id)` sobre el diario —
  recuento por cuenta, prohibido por D-363. El borrado llega por la cascada de la FK hacia `app_user`, medido.

| columna | tipo |
|---|---|
| `merge_id` | uuid FK `catalog_merge` `ON DELETE CASCADE` |
| `seq` | int (orden de reposición) |
| `table_name` | text, CHECK tupla literal `_MOVED_TABLES` |
| `user_id` | uuid FK `app_user` **`ON DELETE CASCADE`** (borrar la cuenta borra su rastro). `CHECK (table_name NOT IN _PRIVATE_MOVED_TABLES OR user_id IS NOT NULL)` (H3), con `_PRIVATE_MOVED_TABLES` tupla literal; el CHECK se plantea así porque `moved_row` también guarda filas de catálogo con `user_id` NULL. La función **deriva el dueño** en las tablas sin `user_id` propio (columnas medidas en `melora_ci`, 2026-11-13): `playlist_item` → dueño de su `playlist`, `match_resolution` → `requested_by_user_id`, `lastfm_loved_item` → su propia `user_id` (está en su clave primaria), `bulk_download_item` → `bulk_download_request.user_id` por su `bulk_id` (no tiene columna de usuario, pero es el lote de descarga de una persona: va en `_PRIVATE_MOVED_TABLES`, corregido al revisar S1a). NULL solo en filas de catálogo (`album_track`, `track_asset`, `track_recording`, compresión de cadenas…) |
| `row_key` | jsonb (clave de la fila tal como quedó tras el merge) |
| `before` | jsonb (fila o columnas antes del merge; `null` si el merge la creó) |
| `action` | text CHECK `IN ('updated','deleted','inserted')` |

  PK `(merge_id, seq)`. **`melora_app` no tiene ningún privilegio** sobre esta tabla: solo la tocan las funciones del
  §3.2, así que ninguna ruta puede derivar de ella ni un recuento.
  **Vida limitada (H7):** las `moved_row` de un merge las borra **la propia función** (sin job aparte) **solo al
  deshacer ese merge** (`undone_at` deja de ser NULL), en `catalog_undo_merge`. **No** se borran cuando entra un merge
  posterior sobre B: `later_merge` es un bloqueo **temporal** (deshacer el merge posterior vuelve a habilitar el
  anterior), y con las filas borradas quedaría `can_undo = true` sin nada que restaurar. La privacidad en reposo la cubre
  la cascada al borrar la cuenta (H3); la retención mientras el merge vive es un riesgo aceptado (Anexo A), atable a la
  retención de auditoría (M24b) si algún día molesta.
- **`catalog_duplicate_dismissal`:** PK `(kind, low_id, high_id)`, CHECK `low_id < high_id`, `dismissed_by_user_id` FK
  `ON DELETE SET NULL`, `dismissed_at`.
- **Grants a `melora_app`:** `SELECT` en `catalog_merge`; `SELECT, INSERT, DELETE` en `catalog_duplicate_dismissal`.
  Ningún `UPDATE` ni `DELETE` nuevo sobre tablas existentes (Anexo A decisión 2).
- `test_owner_bootstrap.py`: las tres tablas al `TRUNCATE`.
- **Medido (M1):** `melora_app` puede `SELECT … FOR UPDATE` y `FOR KEY SHARE` sobre `track` gracias a
  `GRANT UPDATE (artwork_id)` de 0039 (L51-54, L156). Es una **dependencia** del diseño (§4.6, Anexo A decisión 8) con
  prueba de arquitectura en S1b.
- **Antes de S1, los resuelve el orquestador con Grep** (no la pieza): grants de 0061, 0065, 0067 y 0068; tablas
  creadas con SQL crudo (§4.8).
- Lo comprueba una prueba de integración (I1b): `delete_user_account` (0064) no falla con las FK nuevas y no deja
  `moved_row` que referencie la cuenta borrada.

### 3.2 0071 / 0072 · funciones `SECURITY DEFINER` (S2*, S3*)

- 0071: `catalog_merge_tracks(p_merge_id uuid, p_absorbed uuid, p_survivor uuid, p_reason text)
  RETURNS TABLE (merge_id uuid, audio_outcome text, download_cancelled boolean)`.

  **Corregido en S2d-2b (2026-11-13): `download_cancelled` se calcula, no se recibe.** §2.3 lo define como campo
  de la **respuesta** (`200 {"merge_id", "survivor_id", "audio_outcome", "download_cancelled"}`), o sea como lo
  que la fusión **hizo**, y el cuerpo de la petición no lo manda. Recibirlo como parámetro hacía que la API
  informara de lo que la ruta supuso, no de lo que pasó — y desde D-367 la función decide sola: un job en
  `validating` se deja intacto, y puede no haber ningún job. Un `true` ahí sería un «descarga cancelada» falso en
  la pantalla del admin, justo lo que prohíbe `ui-feedback.md`. Vale `true` si algún job quedó `cancelled` **o**
  si se levantó `cancel_requested`.

  **Trampa descubierta al hacer este cambio:** cambiar la firma de una función **editando la migración en su
  sitio** rompe el `downgrade` en cualquier base que ya tenga la versión anterior aplicada, porque el `DROP` de la
  migración editada nombra una firma que allí no existe. En `melora_ci` se arregló borrando la función vieja a
  mano y `alembic stamp`. Mientras 0071 no esté aprobada y solo viva en `melora_ci` esto es gratis; **en cuanto se
  aplique a `melora` deja de serlo**, y un cambio de firma necesitará una migración nueva. Comprobado el
  2026-11-13: `melora` está en `0069_instance_read_grants` y no tiene la función.

  **El `merge_id` lo genera la ruta**
  (UUID) y lo pasa como parámetro, para poder escribir la auditoría antes de llamar (H2). **Sin `p_actor` ni
  `p_actor_name`**: el actor sale de la fila de auditoría (H2, abajo).
- 0072: `catalog_undo_merge(p_merge_id uuid) RETURNS void`. Sin `p_actor`; `undone_by_user_id` también sale de la fila
  de auditoría. Su fila de auditoría es `action = 'catalog.track.merge_undone'`,
  `resource_type = 'catalog_merge'`, `resource_id = p_merge_id::text` y `change_summary ->> 'merge_id'` igual al
  parámetro (§2.8), con el mismo criterio de `xmin` y de actor de sesión que 0071.
- Errores por `SQLSTATE` propio que la ruta traduce: `P0M10` stale, `P0M01` later_merge, `P0M02` audio_changed,
  `P0M03` already_undone; `lock_not_available` (55P03) → `merge.busy`. Más los de H2 y H8 (tabla de abajo).

  **Decidido antes de S3a (2026-11-13):**
  - **`later_merge` mira dos ramas, no solo el superviviente.** El índice
    `ix_catalog_merge_survivor_live (survivor_id, merged_at DESC)` sugiere comprobar solo
    `survivor_id = m.survivor_id`, y eso **deja un agujero con pérdida irreversible**: tras A→B y luego B→C, el
    merge A→B pasaría el LIFO, pero la compresión de cadenas ya puso `A.merged_into_id = C` y **todas** las filas
    están en C, así que el undo pondría A a `NULL`, no restauraría nada (cada fila falla el «sigue en B») y
    **borraría el diario** (H7). Es exactamente la cadena de `test_chain_is_compressed_to_one_hop`.

    Así que bloquea con `P0M01` si existe otro `catalog_merge` **vivo** (`undone_at IS NULL`, `kind = 'track'`) que
    cumpla **una** de las dos:
    1. `survivor_id = m.survivor_id` **y** `(merged_at, id) > (m.merged_at, m.id)` — el LIFO por superviviente;
    2. `absorbed_id = m.survivor_id` — **sin comparar fechas**, porque un merge que se llevó a B es
       necesariamente posterior.

    El desempate por `id` es por determinismo: `merged_at` sale de `clock_timestamp()` (0071 L148), así que dos
    iguales son prácticamente imposibles, pero el orden queda total.

    **Medido en I2a-2, y precisa lo de arriba:** la rama 2 y la red de seguridad de estado (abajo) son **dos
    defensas independientes**, y **cualquiera de las dos** evita la pérdida. Quitando la rama 2, la cadena no
    se bloquea con `P0M01` pero la red la atrapa con `P0M10`. O sea que la pérdida irreversible describe el
    diseño **sin ninguna de las dos**, que es como estaba antes de este bloque; lo que aporta la rama 2 sobre
    la red es **el motivo correcto** —`later_merge` con su `blocking_merge_id`, en vez de un `merge.stale`
    genérico— y por tanto el texto que el registro puede enseñar (§2.4). No se puede quitar ninguna creyendo
    que la otra la cubre: cubren la pérdida, no el mensaje. La prueba de la cadena **distingue el código**, así
    que se entera.

    **Este predicado lo tienen que copiar S7b y S8**, que calculan `blocking_merge_id` y `can_undo` leyendo solo
    `catalog_merge` (§2.4). Si se copia sin la rama 2, el registro ofrecerá «Undo merge» en un merge cuyo undo da
    `409`. El rojo de I2 es: quitar la rama 2 y ver fallar el undo de la cadena.
  - **Red de seguridad de estado bajo el bloqueo**, después de los `FOR UPDATE` y antes de tocar nada:
    `A.merged_into_id = survivor_id` y `B.merged_into_id IS NULL`; si no, `P0M10`. El predicado de arriba lo deriva
    del registro, y esto lo comprueba contra la realidad.
  - **Una `table_name` sin rama tiene que fallar, no saltarse.** La función borra el diario al final, así que una
    fila que el `CASE` no reconozca se perdería en silencio. El `CASE` del bucle va **sin `ELSE`**, que levanta
    `case_not_found` solo; nunca `EXECUTE format(...)` (H1). Importa más mientras las piezas van por tandas: la
    función intermedia reconoce solo las tablas ya implementadas y **debe** romper con las demás.
- **Plantilla 0064/0050** (H1, revisión `docs/quality/m24d-design-review.md`): propiedad de `melora_owner`,
  **`SET search_path = pg_catalog, pg_temp`** y **todo objeto calificado con `public.`** (tablas y funciones propias;
  `pg_catalog.` en las del sistema), `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE` **solo** a `melora_app` (**ningún
  `EXECUTE` al rol del worker**), sin SQL dinámico. Prueba de arquitectura (S1b, §5.1): lee `pg_proc.proconfig` de toda
  función `SECURITY DEFINER` y exige `search_path` con `pg_temp` al final.
- **El llamante se valida dentro (H2, opción (a), como 0064).** La ruta comprueba `catalog.correct` **y además** escribe
  la fila de auditoría (`catalog.track.merged` / `catalog.track.merge_undone`; en M24d-2 las de artista) **antes** de
  llamar. La función exige esa fila con el criterio A2/N1 de `0064_delete_user_account.py` L168-191:
  - existe en `public.audit_event` una fila con esa `action`, `outcome = 'succeeded'` y objetivo = A (en el undo, el
    merge que se deshace), y su `merge_id` coincide con el parámetro (§2.8). Las columnas son `resource_type` y
    `resource_id`, **no** `target_type` / `target_id`, que no existen (§2.8, M6 de la revisión);
  - es **de la transacción en curso**: se lee `pg_catalog.pg_current_xact_id()` después del primer `FOR UPDATE` (que
    asigna el xid principal), se calcula el desfase módulo 2^32 entre el `xmin` de la fila y ese xid, y se exige
    `pg_catalog.pg_xact_status(xid + desfase) = 'in progress'`. Admite la fila escrita en un savepoint de la misma
    transacción y rechaza cualquiera ya confirmada;
  - el actor es de sesión: `actor_kind = 'user'`, `actor_user_id IS NOT NULL`, `actor_session_id IS NOT NULL`. La rama
    `actor_kind = 'system'` de 0064 (L187) **no se copia**;
  - si no existe: `RAISE` con `P0M20` (tabla de abajo).

  `catalog_merge.actor_user_id` y `undone_by_user_id` se toman **de esa fila**, nunca de un parámetro.

  **Decidido en S2a (0071):**
  - **La auditoría (`P0M20`) se comprueba antes que el *stale* (`P0M10`)**, al revés que 0064, que mira primero si el
    usuario existe. Es una guarda de identidad del llamante y va antes que la lógica de negocio: así no se revela si
    unas pistas existen a quien no dejó su fila. En la práctica no cambia nada porque la ruta valida antes, pero el
    orden está elegido, no heredado.
  - **El `merge_id` viaja en `change_summary` con esa clave literal**, y la función compara
    `change_summary ->> 'merge_id'`. Es un acoplamiento silencioso: **S7a debe construir su `ChangeSummary` con la
    clave llamada exactamente `merge_id`**, o la función responderá `P0M20` y la ruta lo verá como defecto `500`.
    La prueba positiva de este camino es de **I1a**.
  - **El criterio del `xmin` tiene dos barreras, y I1a solo prueba su efecto conjunto** (medido al mutar: debilitar
    `d.delta >= 0` deja la batería verde, y debilitar `= 'in progress'` también; solo cae al quitar las dos). No es
    un defecto, pero **la segunda barrera guarda un caso real y hoy sin prueba**: en `READ COMMITTED`, una fila de
    auditoría escrita por **otra** transacción que confirme **después** de nuestro `FOR UPDATE` se vuelve visible y
    tiene `delta > 0`; lo único que la rechaza es que su estado sea `committed` y no `in progress`. Una fila
    confirmada **antes** tiene `delta < 0` y la rechaza la primera barrera, que es lo que prueba I1a. Aislar la
    segunda exige dos transacciones solapadas, así que **va a I3**.
  - **La fila A no genera `moved_row`** y es correcto: el undo la devuelve a `NULL` desde `catalog_merge.absorbed_id`
    (§4.2, fila `track`). Las que sí lo generan son las **comprimidas** (su valor anterior era A, no `NULL`) y la
    carátula de B. **Aviso para S3a:** las dos llevan `table_name = 'track'` pero `before` de forma distinta
    (`{merged_into_id}` frente a `{artwork_id}`), así que la rama `track` del `CASE` se decide por las claves de
    `before`, no por el nombre de la tabla.
- **Validaciones internas** (no confía en la ruta): argumentos no nulos; `p_absorbed <> p_survivor`; las dos filas
  existen y siguen sin `merged_into_id`, **comprobado de nuevo bajo el `FOR UPDATE`**; `reason` ≤ 500. Normalmente no
  se alcanzan porque la ruta valida antes.
- **Errores de integridad sin detalle (H8).** La función captura `unique_violation` y `foreign_key_violation` y relanza
  `P0M23` **sin** `DETAIL` ni el mensaje original, que llevaría `Key (user_id, track_id)=(…)`. La ruta **nunca**
  registra ni devuelve `message_detail` de una excepción de estas funciones.
- **SQLSTATE propios de H2 y H8 y su traducción HTTP:**

  | SQLSTATE | Cuándo | HTTP | Cuerpo |
  |---|---|---|---|
  | `P0M20` | falta la fila de auditoría de esta transacción | `500` | error genérico; se registra como defecto, no se enseña el motivo |
  | `P0M21` | argumentos inválidos (nulos, iguales, `reason` > 500) | `400` | `merge.invalid_request` |
  | `P0M10` | una de las filas no existe o ya está fusionada (es el código que ya tenía *stale*; **no** se añade un `P0M22`, que se solapaba con él) | `409` | `merge.stale` (el mismo de §2.3) |
  | `P0M23` | integridad (`unique_violation`, `foreign_key_violation` capturadas sin detalle) | `409` | `merge.conflict`, con «Couldn't merge. Nothing was changed.» |
  | `P0M11` | **sólo artistas** (0074, paso 5): los dos tienen MBID y es **distinto** | `409` | `merge.mbid_conflict`: «no son el mismo artista». Fila añadida en S12-3b |

  **Por qué `P0M11` no podía quedarse sin fila, medido con su mutación:** sin su rama en `_translate`, cae al
  error genérico y la ruta responde **`503` «servicio no disponible»**. O sea que el admin vería una caída de la
  base donde en realidad hay una decisión del catálogo —estos dos no son el mismo artista—, y reintentaría sin
  motivo. La traducción vive en el `_translate` de `track_merge.py`, **compartido**, porque esta tabla tiene que
  ser idéntica para los dos caminos; la función de pistas nunca levanta `P0M11`, así que para pistas no cambia
  nada.

  Ninguna de estas respuestas lleva detalle de PostgreSQL, ni se registra `message_detail` (H8).
- **Undo sin SQL dinámico:** reponer cada `moved_row` es un **`CASE` estático por `table_name`** (una rama por tabla de
  `_MOVED_TABLES`), nunca `EXECUTE format(...)`. Antes de tocar una fila privada, el undo compara su `user_id` actual
  con el registrado en `moved_row`; si no coincide, no la toca.
- **Permisos:** la ruta comprueba `catalog.correct`; la función no conoce permisos, pero **sí** valida que el llamante
  dejó su auditoría (arriba). Corrige la versión anterior, que decía que 0064 no valida al llamante: sí lo hace.
- Mientras la entrega no esté aprobada, cada pieza S2*/S3* rehace la función con `CREATE OR REPLACE` **dentro de su
  misma migración** (0071 o 0072). Una vez aprobadas son inmutables y un arreglo va en una migración nueva.
- **Cómo se ve el rojo** (piezas I): la prueba aplica una copia mutada del cuerpo con `CREATE OR REPLACE` sobre
  `melora_ci`, ve el fallo, y restaura con la versión de la migración; se comprueba que el cuerpo vuelve a ser el de la
  migración comparando `pg_get_functiondef`.
- **Regla M2 para toda pieza de PL/pgSQL** (S2*, S3*, S11* y las I que mutan): `apply_migrations()` es `upgrade head`,
  así que una migración editada tras aplicarse **no llega** a `melora_ci`. Cada encargo: (1) `downgrade` y `upgrade`
  explícitos con `MELORA_DB_NAME=melora_ci`; (2) antes de informar, comprueba que `pg_get_functiondef` coincide con el
  fichero; (3) tras una mutación con `CREATE OR REPLACE`, restaura y vuelve a comparar. Una mutación olvidada vive en
  la base y `git diff` no la ve.

### 3.3 0073 / 0074 · artistas (M24d-2)

- 0073: `artist.merged_into_id` uuid FK `artist.id`, CHECK no-autorreferencia, índice parcial; `_MOVED_TABLES` ampliada.
- 0074: `catalog_merge_artists(...)` y `catalog_undo_merge` reemplazada para `kind = 'artist'`.

---

## 4. Reglas de reescritura y Undo

### 4.1 Principios

1. **Redirección por `merged_into_id`**, sin `TrackAlias`. La fila A **nunca se borra** (un `DELETE` arrastraría por
   CASCADE jobs, mixes y love-sync).
2. **Cadenas de un salto:** al fusionar B → C, toda fila con `merged_into_id = B` pasa a C en la misma transacción y se
   registra en `moved_row` (patrón ADR-0007). Toda lectura es `COALESCE(merged_into_id, id)` sin recursión.
3. **Se reescribe** lo privado único o visible y lo que alimenta identidad futura. **Se resuelve al leer** lo que es
   historia, append-only o se regenera solo.
4. **Undo exacto, LIFO por superviviente:** un merge se deshace solo si (a) no está deshecho, (b) A sigue con
   `merged_into_id = B`, (c) B sigue viva y (d) es el último merge vivo con `survivor_id = B`. Si no, `409` con la razón.
5. **Undo frente a cambios posteriores del usuario** [PROPIO, Q1 a]: solo vuelve lo que sigue **tal como lo dejó el
   merge**. Una fila movida que el usuario borró después no resucita. Lo que creó sobre B después se queda en B.

### 4.2 Pistas: tabla por tabla

| tabla | regla en el merge | colisión | Undo |
|---|---|---|---|
| `track` (A) | `merged_into_id = B`; compresión de cadenas | — | `NULL`; restaura las comprimidas |
| `track.artwork_id` (B) | si B no tiene y A sí, B toma la de A [PROPIO] | — | vuelve a `NULL` si sigue igual |
| `track_like` **P** | `INSERT (user, B, liked_at) ON CONFLICT DO UPDATE SET liked_at = LEAST(...)`, después `DELETE` de A [ADR-0024 §5] | se guarda el `liked_at` original de B | se reinserta el de A **si la fila de B sigue existiendo**; si el merge **creó** el like de B (el usuario solo lo tenía en A), se borra de B; si lo modificó, B recupera su `liked_at` original |
| `playlist_item` **P** | `UPDATE track_id = B` por id; conserva id, posición y `added_at` [ADR-0023 §3] | no hay | ítems que sigan existiendo y en B vuelven a A |
| `listen` **P** | **no se reescribe**; se lee con un salto | — | no hace falta |
| `lastfm_love_queue` **P** | regla de likes: mover; si B ya la tiene, se borra la de A | se guarda la fila de A | como likes |
| `lastfm_love_sent` **P** | regla de likes | igual | como likes |
| `lastfm_loved_item` **P** | `UPDATE track_id = B` (PK por claves de texto, no choca) | — | sí, si sigue en B |
| `mix_item`, `recommendation_item` **P** | **no**: se leen con un salto, quitando la segunda aparición de B en la misma lista; la regeneración las sustituye [cierra ADR-0014 L509] | — | no |
| `bulk_download_item` **P** | **no**; los no terminales del job cancelado siguen la cancelación existente (§4.5) | — | no |
| `match_resolution` **P** | pendientes de A: `UPDATE track_id = B` si el usuario no tiene otra pendiente sobre B (`uq_match_resolution_pending_per_track`); si la tiene, la de A se cierra con `state = 'dismissed'`. Cerradas: se quedan | se guarda el estado | sí, si siguen pendientes |
| `playlist_item` con `resolution_id` (0042:139-155) | sin `track_id` todavía; nada que mover. El escritor que resuelva después debe usar la pista viva (§4.6) | — | — |
| `acquisition_job` + `job_requester` | job activo de A **cancelado** (§4.5) [D-364.2]; terminales se quedan en A | — | **no**: el undo no relanza descargas |
| `track_recording`, `track_asset` | §4.3 | — | sí, salvo `audio_changed` |
| `album_track` | `UPDATE track_id = B`; si B ya está en ese álbum, se borra la de A | se guarda la fila | sí |
| `track_artist` | **no**: B conserva sus créditos [D-364: metadatos de la superviviente] | — | no |
| `mix_candidate_resolution` | `UPDATE track_id = B` (si no, la generación vuelve a apuntar a A) | — | sí |

**Medido en `melora_ci` para S2b (2026-11-13).** Columnas y claves de las tablas privadas, para que la pieza no
las re-derive:

La columna «choca» sale de `pg_index.indisunique`, no del nombre del índice.

| tabla | clave | dueño para `moved_row.user_id` | choca al mover a B |
|---|---|---|---|
| `track_like` | PK `(user_id, track_id)` | `user_id` | **sí** (PK) |
| `playlist_item` | PK `id`; único `(playlist_id, position)`; `ix_playlist_item_track` **no** es único | `playlist.user_id` por `playlist_id` (NOT NULL) | no |
| `lastfm_love_queue` | PK `(user_id, track_id)`; además `state`, `attempts`, `version`, `claimed_at` | `user_id` | **sí** (PK) |
| `lastfm_love_sent` | PK `(user_id, track_id)` | `user_id` | **sí** (PK) |
| `lastfm_loved_item` | PK `(user_id, artist_key, title_key)`; `ix_lastfm_loved_item_user_track` **no** es único (medido) | `user_id` | no |
| `match_resolution` | PK `id`; **único parcial** `uq_match_resolution_pending_per_track (track_id, requested_by_user_id) WHERE state = 'needs_choice' AND track_id IS NOT NULL` | `requested_by_user_id`, **nullable** | **sí**, solo entre `needs_choice` |

Consecuencias decididas aquí:

- **«Pendiente» en `match_resolution` es exactamente `state = 'needs_choice'`**, que es lo que cubre el índice
  parcial. Las `queued` y `transient_failure` con `track_id = A` **no se mueven**: no las ve el usuario como una
  elección pendiente, y el escritor que las resuelva está obligado por §4.6 a usar la pista viva. **S5 debe incluir
  el resolutor de `match_resolution` en su inventario de escritores por nombre**, porque esta decisión descansa
  entera en esa obligación. El estado de descarte es `dismissed` (CHECK `ck_match_resolution_state`).
- **Una pendiente sin dueño no se toca.** `match_resolution.requested_by_user_id` es nullable y su FK hacia
  `app_user` es `ON DELETE SET NULL` (medido), así que una `needs_choice` huérfana es alcanzable. Escribir su
  `moved_row` violaría el CHECK H3 de 0070 (`user_id` NOT NULL para tablas privadas), y `check_violation` **no**
  lo atrapa el manejador H8: abortaría con un 23514 crudo y su DETAIL. Por eso el `UPDATE` lleva
  `requested_by_user_id IS NOT NULL` y esas filas se quedan en A.
- **`melora_app` no tiene `UPDATE` sobre `track_like` ni sobre `match_resolution`** (solo INSERT/SELECT, más DELETE
  en `track_like`). No es un problema porque la función es `SECURITY DEFINER` de `melora_owner`, pero sí confirma
  que estas reescrituras **no pueden vivir fuera** de la función.
- `lastfm_love_queue` puede tener una fila de A **reclamada por el worker** (`state = 'sending'`). Moverla o
  borrarla deja al worker sin fila que actualizar. Se asume aceptable por la tolerancia de ADR-0034 L168, pero
  **[A VERIFICAR] qué hace el worker cuando su `UPDATE` afecta a 0 filas** antes de cerrar M24d-1.

#### 4.2.1 Contrato del diario para las tablas privadas

`before` es nullable, así que `inserted` lo deja en `NULL`. `row_key` identifica la fila **como estaba**, y para
las PK compuestas lleva todas sus columnas.

**`seq` es el orden de reposición, y en `track_like` 0071 lo numeraba al revés (defecto encontrado al abrir
S3a-2, 2026-11-13).** El undo recorre el diario por `seq` **descendente**, así que el `seq` que el merge asigna
decide el orden del undo. Las tres formas de `track_like` **no** son independientes: la de A solo se repone
«si la fila de B sigue existiendo» (§4.2), y las de B la borran o la cambian. Con el orden original
(`deleted` = 1, `inserted` = 2, `updated` = 3) el undo iba `updated` → `inserted` → `deleted`, de modo que en el
caso «B no tenía like» el paso `inserted` **borraba la fila de B** y entonces `deleted` ya no encontraba a B y
**no reponía el like de A: se perdía del todo**. Así que el `deleted` tiene que ser el `kind` **más alto** para
quedar **primero** en el undo. Comprobado caso a caso con ese orden:

| caso del merge | diario | undo con `deleted` primero |
|---|---|---|
| B no tenía like | `deleted` + `inserted` | repone A (B existe con el `liked_at` de A), luego borra el de B |
| B tenía y `LEAST` cambió | `deleted` + `updated` | repone A, luego devuelve a B su `liked_at` anterior |
| B tenía y `LEAST` no cambió | solo `deleted` | repone A |
| el usuario quitó el like de B y lo volvió a poner | igual que arriba | no repone A y no toca B: el `liked_at` de B ya no es el de A |

Las ramas de B (`inserted`, `updated`) comparan el `liked_at` actual de B con el de A, que leen del `deleted`
del **mismo usuario y el mismo merge**; es lo que mantiene vivo un «me gusta» rehecho sobre B.

**La condición de la rama de A, corregida tras verla en rojo (I2b-1, 2026-11-13).** La versión anterior de este
párrafo decía «la existencia de la fila de B, y no una comparación de fechas». **Era un defecto**, y lo destapó
una prueba que se negó a debilitarse: con la existencia sola, las dos ramas **discrepan sobre la misma fila de
B**. En el caso «B no tenía like», si el usuario quita el like de B y lo vuelve a poner, la rama `inserted` la
trata como **suya** y la deja —correcto—, mientras la rama `deleted` la trata como **del merge** y repone el de
A. El usuario acaba con **dos** likes donde tenía uno, y le **resucita** un like que había quitado, que es justo
lo que §4.1 prohíbe.

La condición correcta repone el like de A si la fila de B existe **y además** una de estas dos:

1. este usuario **no** tiene fila `inserted` ni `updated` en este merge —el caso en que el `LEAST` no cambió
   nada—, porque entonces el merge no tocó la fila de B y su valor original no está registrado en ninguna parte,
   así que la existencia es lo único comprobable; **y es lo correcto**: ahí el usuario tenía like en **las dos**,
   de modo que acabar con dos después del undo es exactamente su estado anterior;
2. el `liked_at` de B es **igual** al `before.liked_at` de esta misma fila `deleted` (que es el de A, y es lo que
   el merge dejó en B en los casos `inserted` y `updated`).

Es **igualdad**, no `<=`: no supone nada sobre el orden de las fechas de un like rehecho.

**Y es decisión interna, no de producto, porque está medido** (2026-11-13, `melora_ci` y el código): los únicos
escritores de `track_like` son `library/like_store.py` y `lastfm/loved_like_writer.py`, los dos
`INSERT ... ON CONFLICT DO NOTHING`, y **`melora_app` no tiene `UPDATE` sobre `track_like`** —solo `SELECT`,
`INSERT` y `DELETE`; el `UPDATE` lo tiene únicamente `melora_owner`, que es el definer de las funciones de
M24d—. O sea que un `liked_at` distinto **solo** puede venir de que el usuario borrara el like y lo volviera a
poner, que es el supuesto en el que se apoya la condición. Si algún día un escritor cambia `liked_at` en sitio,
esta condición deja de valer y **pasa a ser pregunta para el owner**.

**Las demás tablas privadas no tienen esta dependencia**: §4.2.1 les da una sola forma por usuario. **Y el audio
tampoco** (comprobado al encontrar esto, 2026-11-13): sus tres bloques —bajar las principales de B, el choque de
`asset_id`, y el movimiento del resto— se numeran en bloques consecutivos, y dentro del bloque del choque las dos
formas tocan **filas distintas** (la de A y la de B), así que el `seq` inverso sí es el orden correcto. El `ORDER
BY (asset_id, step)` de ese bloque no estorba.

El rojo de este defecto es de **I2**: devolver `kind` a 1/2/3 y ver que el undo del caso «B no tenía like»
pierde el like de A.

**Dos decisiones más, al abrir S3a-2b (2026-11-13):**

- **`track_like` reparte sus tres formas por `action`, no por las claves de `before`.** El `deleted` y el
  `updated` tienen **el mismo** `before` (`{liked_at}`) y se distinguen solo por el `track_id` del `row_key`
  (A frente a B). Usar `action` es explícito; las ramas `track` y `match_resolution` siguen repartiendo por
  claves de `before` porque ahí sí basta.
- **El `deleted` de `lastfm_love_queue` / `lastfm_love_sent` se repone sin condición** (con
  `ON CONFLICT DO NOTHING`), al contrario que el de `track_like`. No es una incoherencia: la condición de
  `track_like` («si la fila de B sigue existiendo») existe porque **la fila de B llevaba el valor de A**, así
  que hay que preguntarse si el usuario conservó el resultado de la fusión. En estas dos, la fila de B **no se
  tocó**: el único efecto del merge fue borrar la de A, y el inverso exacto es volver a insertarla. La fila se
  repone entera con `pg_catalog.jsonb_populate_record` sobre el `before`, que es la fila completa en jsonb;
  así `state`, `attempts`, `claimed_at`, `version`, `next_attempt_at` y los nombres vuelven juntos y los cuatro
  CHECK de la tabla se cumplen por construcción —incluido
  `ck_lastfm_love_queue_claimed_matches_state`, que ata `state = 'sending'` a un `claimed_at` no nulo—. Medido
  en `melora_ci`: `lastfm_love_queue` tiene 11 columnas y 4 CHECK, así que nombrarlas a mano sería frágil ante
  una columna nueva.
- **El `updated` de esas dos mueve la PK de vuelta y no toca nada más**, así que lo que el worker haya hecho
  mientras (`state`, `attempts`, `claimed_at`) se conserva, que es lo que se quiere para una fila que pudo
  estar reclamada.

| tabla | caso | `action` | `row_key` | `before` |
|---|---|---|---|---|
| `track_like` | fila de A que se va | `deleted` | `{user_id, track_id: A}` | `{liked_at}` de A |
| `track_like` | B no tenía like: lo crea el merge | `inserted` | `{user_id, track_id: B}` | `NULL` |
| `track_like` | B ya tenía y `LEAST` **cambió** su `liked_at` | `updated` | `{user_id, track_id: B}` | `{liked_at}` **anterior** de B, leído antes del upsert |
| `track_like` | B ya tenía y `LEAST` no cambió nada | — | — | no se escribe fila |
| `playlist_item` | ítem movido | `updated` | `{id}` | `{track_id: A}` |
| `lastfm_love_queue` / `lastfm_love_sent` | B **no** tenía fila: la de A se mueve cambiando su PK | `updated` | la clave **nueva**: `{user_id, track_id: B}` | `{track_id: A}` |
| `lastfm_love_queue` / `lastfm_love_sent` | B **sí** tenía fila: la de A se borra y la de B no se toca | `deleted` | `{user_id, track_id: A}` | la fila entera de A, columna a columna |
| `lastfm_loved_item` | `track_id` movido | `updated` | `{user_id, artist_key, title_key}` | `{track_id: A}` |
| `match_resolution` | pendiente movida | `updated` | `{id}` | `{track_id: A}` |
| `match_resolution` | pendiente descartada por choque | `updated` | `{id}` | `{state: 'needs_choice'}` |

El valor anterior de B **se lee antes** de la escritura: `RETURNING` de un `ON CONFLICT DO UPDATE` devuelve el
valor nuevo, no el viejo.

**Por qué `track_like` no usa el movimiento de PK y las dos de Last.fm sí.** `track_like` tiene que **fundir** un
valor (`liked_at` se queda con el `LEAST` de los dos), así que su escritura es un upsert sobre B seguido del
borrado de A, y el diario necesita las tres formas. `lastfm_love_queue` y `lastfm_love_sent` no funden nada: o la
fila de A pasa a B tal cual, o sobra. Mover la PK conserva `state`, `attempts`, `claimed_at` y `version` sin
copiarlos a mano, que es lo que se quiere para una fila que el worker puede tener reclamada.

### 4.3 Audio y grabación [D-364.2]

«Tiene audio» = `track_asset.is_primary` con `audio_asset.state = 'available'`.

| caso | qué hace | Undo |
|---|---|---|
| B tiene audio | nada se mueve. A conserva su grabación y su asset; el fichero de A queda sin uso hasta que exista la limpieza de `media.delete` (fuera de M24d) | trivial |
| solo A tiene audio | **intercambio**. Los `track_asset` de A pasan a B (ids en `catalog_merge.audio_asset_ids`). Las `track_recording` se cruzan en tres pasos por `ux_track_recording_one_per_track`: guardar y borrar la de B, mover la de A a B, reinsertar la de B en A | inverso; **bloqueado con `audio_changed`** si los `track_asset` de B ya no son exactamente los movidos |
| ninguna | nada se mueve | trivial |

**Resuelto en S2d (medido en `melora_ci`, 2026-11-13).** Si B tiene filas `track_asset` en estado no disponible
(`quarantined`, `missing`) al recibir las de A, **se quedan con `is_primary = false` y se guardan en `moved_row`**.

**Corregido en S2d-1 (caso borde medido, 2026-11-13):** si B ya tiene **el mismo `asset_id`** que se mueve pero
con `is_primary = false`, la regla «la fila de A se borra» a secas **le quita el audio a B**: se borra la única
fila principal que había y B se queda con cero. La fila de B tiene que **heredar el `is_primary` de la de A**
(diario `updated`, `before = {is_primary: false}`). Es alcanzable justo en el caso que importa: si esa fila de B
fuera principal, B «tendría audio» y el merge sería `keep_survivor`, así que el caso sólo existe con `false`.

**Aviso para S3a, medido en I1c-2:** en el caso del `asset_id` coincidente, `audio_asset_ids` sale **vacío**,
porque ese asset se **borra** de A en vez de moverse — B ya lo tenía. Pero B **sí** cambió: heredó el
`is_primary`. O sea que `audio_asset_ids` vacío **no** significa «el audio no se tocó», y la comprobación
`audio_changed` del undo, definida como «los `track_asset` de B ya no son exactamente los movidos», sería vacua
justo en ese caso. S3a tiene que mirar también las filas de `moved_row` de `track_asset`, no solo
`audio_asset_ids`.

**Eso chocaba con S8, y queda resuelto aquí (2026-11-13).** Si `audio_changed` se calculara leyendo `moved_row`,
**S8 no podría reproducirlo**, porque `melora_app` no tiene ningún privilegio sobre esa tabla (§2.5) y §5.1 pide
expresamente que `can_undo` se calcule «sin leer `moved_row`». El registro enseñaría `can_undo = true` en un merge
cuyo undo responde `409`, que es la clase de feedback que `ui-feedback.md` prohíbe.

**Decisión: `audio_changed` se define una sola vez, sobre `catalog_merge` y `track_asset`, y nada más.**

- **`audio_asset_ids` pasa a contener todo lo que el merge dejó o cambió en el lado de B**: los `asset_id`
  **movidos** de A (lo que ya guardaba) **más** el `asset_id` **heredado** del caso del choque, que es el que hoy
  falta y el que dejaba la comprobación vacua. No incluye las principales de B que el merge **bajó**: que una de
  ésas vuelva a estar en `true` lo comprueba el undo fila a fila con su «sigue como lo dejó el merge», no este
  bloqueo.
- **`audio_changed` ⇔ algún `asset_id` de `catalog_merge.audio_asset_ids` ya no tiene fila `track_asset` con
  `track_id = survivor_id`.** La calculan **igual** la función (`P0M02`) y S8, las dos leyendo solo esas dos
  tablas. Con `audio_outcome` distinto de `take_absorbed` el array está vacío y no hay bloqueo, que es correcto:
  el merge no tocó el audio.

Cambiar `audio_asset_ids` reabre 0071, y hoy es gratis porque vive solo en `melora_ci`; en cuanto se aplique a
`melora` costará una migración nueva. Se hace a la vez que el arreglo del `seq` de `track_like` (§4.2.1) para
reabrirla **una sola vez**.

**Anterior a M24d, no causado por el merge (leído el código, 2026-11-13):** una pista puede tener **dos** filas
`is_primary`. `publication.py::_INSERT_TRACK_ASSET_SQL` inserta con `is_primary` por defecto `True` y
`ON CONFLICT (track_id, asset_id) DO NOTHING`, sin bajar la principal que hubiera; y la tabla no lo impide. Si A
las tuviera, B recibiría dos. No es bloqueante para M24d: el lector (`availability.py`) ordena por
`is_primary DESC, bound_at DESC`, así que desempata de forma determinista. Queda anotado como condición
preexistente, no como defecto de la fusión.
Y no es una preferencia: `track_asset` **no tiene ninguna restricción que impida dos filas `is_primary` sobre la
misma pista** (su única es la PK `(track_id, asset_id)`). Sin bajar la de B, la base aceptaría dejar a B con dos
principales y el lector elegiría una al azar. La PK sí obliga a lo otro: si B ya tuviera el **mismo** `asset_id`
que se mueve, la fila de A se borra en vez de moverse.

Datos medidos que usa esta sección: `track_asset (track_id!, asset_id!, is_primary!, bound_by!, bound_at!)`, PK
`(track_id, asset_id)`. `track_recording` tiene **tres** únicas: `id`, `ux_track_recording_one_per_track (track_id)`
y `ux_track_recording_video (video_id)`; el cruce en tres pasos sortea la segunda y no toca la tercera, porque
`video_id` no cambia. `audio_asset.state` ∈ `('downloading','validating','available','quarantined','missing','superseded')`.
`catalog_merge.audio_outcome` ∈ `('keep_survivor','take_absorbed','none')` y `audio_asset_ids` es un array NOT NULL.

Así la grabación de B corresponde a su audio, y el `video_id` de la otra sigue llevando a B a través de A por R0
(ADR-0020 L300).

### 4.4 Artistas: tabla por tabla (M24d-2)

| tabla | regla | colisión | Undo |
|---|---|---|---|
| `artist` (A) | `merged_into_id = B`; compresión | — | sí |
| `track.primary_artist_id`, `album.primary_artist_id` | `UPDATE = B` | — | sí |
| `track_artist` | `UPDATE artist_id = B` | si existe `(track, B, role)`, se borra la de A | sí |
| `followed_artist` **P** | regla de likes con `followed_at = LEAST` [ADR-0024 §5 nota] | `followed_at` original de B | como likes (incluido borrar el que creó el merge) |
| `artist_provider_ref` | `UPDATE artist_id = B` (canales y MBID) | si los dos tienen MBID **distinto** → rechazo `merge.mbid_conflict` (`ux_artist_provider_ref_one_mbid`, 0030:88) | sí |
| `listen.context_artist_id` **P** | no; se lee con un salto | — | no |
| `artist.artwork_id` | como pistas | — | sí |

Tras unir artistas, las pistas iguales de A y B quedan bajo B y aparecen como candidatos de pista. No se fusionan solas.

### 4.5 Orden dentro de la transacción del merge

Todo en **una transacción y una conexión**, con el **orden global de bloqueos**: `track` primero (las dos filas en orden
de id), después cuota y job. Nadie toma estos bloqueos en otro orden.

1. La ruta genera el `merge_id` (UUID), bloquea `SELECT … FROM public.track WHERE id IN (A, B) ORDER BY id FOR UPDATE`
   con `SET LOCAL lock_timeout` (fallo → `merge.busy`) y comprueba que las dos siguen vivas (`merge.stale`).
2. Escribe la fila de auditoría (`catalog.track.merged`, con ese `merge_id`), que la función exige (§3.2, H2).
3. Llama a la función pasándole el `merge_id`; vuelve a tomar el bloqueo (ya lo tiene la transacción), revalida y hace
   el resto, **incluida la cancelación del job activo de A**.

   **La cancelación va dentro de la función, no en el store (M7, corrige H5).** Medido el 2026-11-13: `melora_app`
   solo tiene `SELECT` sobre `acquisition_job` y `UPDATE (admin_priority)` por 0068, así que la ruta **no puede**
   cancelar aunque use la conexión del merge. Siendo parte de la función, además, la cancelación es atómica con el
   resto por construcción. Estados: `queued` (y equivalentes no empezados) → cancelado; `downloading` y `validating`
   → `cancel_requested`. Liquida `job_requester` y `bulk_download_item`. Una admisión concurrente
   sobre A espera al bloqueo de `track` (§4.6) y después ve A fusionada.

   **Resuelto en S2d-2 (leído el código, 2026-11-13), y corrige dos cosas del párrafo de arriba.** El camino
   existente es `service.py::close_job_if_no_requesters`, con `store.cancel_unclaimed_job`,
   `store.request_job_cancellation`, `store.mark_requester_cancelled` y `bulk_store.cancel_live_items_for_job`.
   De leerlo salen cuatro diferencias:

   - **«No empezado» tiene una lista exacta:** `_UNCLAIMED_JOB_STATES = {requested, resolving, queued,
     awaiting_pick, paused}` → `state = 'cancelled'`, `terminal_at = now()`.
   - **`validating` NO se toca.** Solo `downloading` levanta `cancel_requested = true`; el código deja
     `validating` fuera **a propósito**, con un comentario que lo dice. El párrafo de arriba lo incluía por error.
     La bandera es cooperativa: el worker es quien tiene los temporales que borrar, así que escribir `cancelled`
     desde fuera dejaría un intento a medias sin nadie que limpie.

     **Decisión del owner (2026-11-13): un job en `validating` se deja terminar.** El fichero se publica sobre A,
     y no se tira trabajo: cuando B no tenía audio, el merge ya le pasó el de A, y el `video_id` de la grabación
     sigue llevando a B a través de A por R0 (ADR-0020 L300). Se descartaron cancelarlo igual (tira trabajo hecho
     y deja sin dueño la limpieza de los temporales) y republicarlo sobre B (pieza nueva en el worker).
     **Consecuencia para S7c:** el worker solo se niega a publicar sobre A si el job está `cancel_requested` o
     cancelado; un `validating` que termina **sí** publica sobre A, y eso es lo querido, no un descuido.

     **Medido al hacer S7c (2026-11-14): hoy NADA escribe `validating` en `acquisition_job`.** El estado existe
     en el enum y se **lee** en dos sitios (`admin_queue.py`, `store.py`), pero el worker mantiene el job en
     `downloading` hasta cerrarlo, así que un job `validating` **solo aparece sembrado a mano**. O sea que
     D-367 decide bien sobre una rama que **hoy no se alcanza**: vale como invariante del dato si algún día ese
     estado se usa, y entretanto no cuesta nada. Conviene saberlo antes de razonar sobre ella como si pasara.

     **CORREGIDO EN I3 (2026-11-14): el «hueco» de abajo NO existe, y el error de razonamiento fue mío.** El
     agente de S7c lo planteó como **riesgo no probado** —hizo bien— y yo lo escribí como hecho. Medido: el
     `INSERT` en `track_asset` hace que la FK tome **`FOR KEY SHARE` sobre la fila de A**, que el merge ya
     tiene en `FOR UPDATE`. Así que el merge espera el job del worker y el worker espera la pista del merge:
     **PostgreSQL detecta el interbloqueo y aborta uno de los dos (`40P01`)**. Nunca queda un `track_asset`
     colgado de una pista fusionada, y la prueba de I3 lo afirma. El coste real es que **un merge puede abortar
     con `40P01`** y el admin reintenta — y eso ya está mapeado a `merge.busy` desde S7a, o sea que la ruta lo
     cuenta bien. El párrafo siguiente queda como registro de lo que creí y no era.

     **Lo que creí y no era (queda por honestidad del registro).** La guarda del worker
     toma `FOR KEY SHARE` sobre la fila del job, que sí choca con el `FOR UPDATE` que el merge hace sobre el
     job. Pero en 0071 el **audio se lee antes** de bloquear el job (pasos 11a-d antes del paso de
     cancelación). Secuencia: el worker coge el job, el merge bloquea las pistas y lee el audio —A todavía no
     tiene asset—, decide `none`/`keep_survivor` y **no mueve nada**; el merge se queda esperando el job; el
     worker publica **sobre A** y confirma; el merge sigue y cancela. Resultado: **el audio queda colgado de A**,
     que ya está fusionada, así que las lecturas de B no lo ven y el usuario vería «sin audio» con el fichero ya
     en disco. No es pérdida de dato del usuario, pero es trabajo tirado y un estado confuso, y la limpieza de
     `media.delete` todavía no existe. **Arreglarlo no cabe en el worker sin tocar 0071** (habría que bloquear
     el job antes de leer el audio) o bien haciendo que la guarda resuelva la pista viva y publique **sobre la
     superviviente** —lo que contradiría D-367 en su caso—. **I3 tiene que probar esta carrera y el owner
     decidir con el dato delante.**
   - **La cancelación del merge NO es la retirada de un solicitante.** El camino existente cancela el job solo
     **si no queda ningún solicitante vivo**, y marca `cancelled` únicamente al que se retira. Aquí A desaparece
     del catálogo, así que se cancelan **todos** los `job_requester` vivos (`state IN ('active','paused')`) y el
     job se cierra sin consultar si queda alguien. Es comportamiento **nuevo**: no existe una «cancelación de
     admin de M24c» que copiar — M24c trajo pausa, concurrencia, reintento y prioridad, no una cancelación.
   - **Hay que escribir `job_event`**, append-only, donde el camino existente deja constancia de cada transición
     (`withdrawn_unclaimed`, `withdrawn_cancel_requested`). `kind` no tiene CHECK (medido), así que el merge usa
     `merge_cancelled` / `merge_cancel_requested`. Sin esto, el historial del job tendría un salto de estado sin
     causa.

   `bulk_download_item` sí se reutiliza tal cual: además de los `active`/`needs_pick` con ese `job_id`, cierra los
   `deferred` de la **misma pista y variante**, porque un diferido no guarda `job_id` y el drenador volvería a
   pedirlo. Aquí sin el filtro por `user_id` del lote, porque no es la retirada de una persona.

   **`job_requester` no se escribe en el diario (S2d-2).** No está en `_MOVED_TABLES` de 0070, y el CHECK
   `ck_catalog_merge_moved_row_table` lo rechaza. No es un olvido de 0070: §4.2 ya decide que **el undo no
   relanza descargas**, así que una fila de diario para los solicitantes prometería algo que el undo no hará.
   `acquisition_job` y `bulk_download_item` sí están en la lista y sí se escriben, como registro de lo que
   cambió. Los `job_event` son append-only y tampoco se deshacen.

   **El merge puede tener que cancelar más de un job.** La única parcial de `acquisition_job` es por
   `(track_id, variant_key)`, así que A puede tener varios jobs vivos a la vez, uno por variante. El paso
   recorre todos los no terminales de A.

   `job_event.id` **no tiene default** (medido): hay que generarlo con `gen_random_uuid()`.
4. Confirma.
5. **Solo después del commit:** avisos a los solicitantes, eventos de tiempo real y señal al worker. Si el commit falla,
   no sale ninguno.

**Prueba obligatoria (S7a):** si el merge falla después de haber cancelado el job (por ejemplo, la función lanza
`stale` al revalidar), el job **no** queda cancelado y no sale ningún aviso: el «Nothing was changed» de 06 es cierto.
Con la cancelación dentro de la función esto sale solo, y la prueba lo fija para que siga siendo cierto.

**S7c es obligatoria:** el worker que estuviera descargando el job de A comprueba el estado del job **bajo bloqueo**
antes de publicar el asset, y si es `cancel_requested` o cancelado no publica sobre A.

### 4.6 Concurrencia

- **Dependencia (H6, M1):** `FOR UPDATE` y `FOR KEY SHARE` sobre `track` por `melora_app` solo funcionan porque tiene
  `GRANT UPDATE (artwork_id)` de 0039 (L51-54, L156); PostgreSQL exige `UPDATE` en alguna columna para bloquear filas.
  Queda en el ADR y una **prueba de arquitectura** (S1b) falla si ese grant desaparece. Un `INSERT` que solo confía en
  la FK **no** sirve: espera al merge y después inserta sobre A.
- **Escritores de referencias privadas en la API** (like, añadir a playlist, cola de love, admisión de descarga, la
  resolución de un `playlist_item` pendiente): resuelven la pista viva **dentro de su transacción** con
  `SELECT COALESCE(merged_into_id, id) FROM track WHERE id = :id FOR KEY SHARE`. `FOR KEY SHARE` espera al `FOR
  UPDATE` del merge, y en READ COMMITTED relee la fila ya fusionada, así que el like cae en B. **La lista debe ser
  completa:** la fija el orquestador con Grep de `INSERT INTO (track_like|playlist_item|lastfm_love_queue)` y de
  `UPDATE playlist_item SET track_id` antes de S5, y una **prueba de arquitectura de escritores** (S5) falla si aparece
  un escritor de esas tablas fuera de la lista.
#### 4.6.1 Inventario de escritores fijado (medido el 2026-11-14), y lo que S4a **no** resolvió

**Medido: hoy no existe ni un `FOR KEY SHARE` en todo `src`.** Los seis escritores de referencias privadas son:

| # | escritor | tabla | estado hoy |
|---|---|---|---|
| 1 | `library/like_store.py:28` | `track_like` | la ruta resuelve en el borde (S4a-1), **sin bloqueo** |
| 2 | `lastfm/loved_like_writer.py:46` | `track_like` | ya llamaba a `resolve_live_track_id` (`:77`), **sin bloqueo** |
| 3 | `library/playlist_store.py:147` | `playlist_item` | la ruta resuelve en el borde (S4a-2), **sin bloqueo** |
| 4 | `library/playlist_import_store.py:74` | `playlist_item` | importación de Spotify; **no resuelve** |
| 5 | `matching/store.py:743` | `playlist_item` (`UPDATE … SET track_id`) | es el escritor que resuelve un `playlist_item` pendiente (§4.2); **no resuelve** |
| 6 | `lastfm/love_enqueue.py:33` | `lastfm_love_queue` | **no resuelve** |

**Y aquí está lo que importa: S4a hizo que las rutas funcionen, pero NO las hizo seguras ante la carrera.**
La resolución del borde es un `SELECT` normal, así que **no espera** al `FOR UPDATE` del merge: puede devolver A
justo antes de que el merge confirme, y entonces el like se inserta sobre A **después** de la fusión. Eso es
exactamente lo que §4.6 pide evitar con `SELECT COALESCE(merged_into_id, id) … FOR KEY SHARE`, que sí espera y
en READ COMMITTED relee la fila ya fusionada.

**Así que S5 no es «añadir resolución donde falta»: es convertir las resoluciones de S4a en resoluciones con
bloqueo, y añadirlas en los tres sitios que no tienen ninguna.** Sin eso, los arreglos de S4a dejan una ventana
estrecha en la que el dato del usuario se escribe sobre una pista que acaba de desaparecer, y nadie se enteraría
—no hay error, solo un like que no aparece—.

**S5 hecha (2026-11-14), y mi lista de seis estaba corta por tres sitios.** El helper compartido es
`platform/live_track.py` (`lock_live_track_id` / `lock_live_track_ids`), en `platform/` porque
`personalization` no puede importar `acquisition`. Quedan con bloqueo los **ocho** escritores: los seis de la
tabla **más** los dos que mi `grep` de `INSERT INTO` se dejó fuera —`delete_like` (un `DELETE`) y la
**admisión de descarga** (`acquisition/service.py`, que §4.6 **sí** nombra)— y los dos `settle_*` de
`matching/store.py`, que escribían `match_resolution.track_id` sin resolver mientras `playlist_item` recibía
la viva: **dos filas que debían decir lo mismo y decían cosas distintas**. Que `match_resolution.track_id` sea
«lo resuelto» y no «lo pedido» —lo pedido vive en `target_*` y `source_reference`— es lo que hace que
resolverlo no pierda información.

**Conjunto enumerado y diferido, para no redescubrirlo:** siguen resolviendo **sin bloqueo**
`catalog/album_import.py:345`, `catalog/search_result_materialization.py:473`, `routes/mixes.py:357`,
`routes/now_playing.py:151` y `matching/service.py:776`; y siguen escribiendo sin resolver
`matching/store.py::save`, `loved_case_store.py:56`, `playlist_import_store.py:96` y los dos de
`lastfm_loved_item` (`loved_item_store.py:90` y `:169`). **Fuera de alcance a propósito:** §4.6 fija el
contrato en los escritores de referencias privadas, y el efecto de estos otros es una fila apuntando a una
pista muerta que **las lecturas resuelven** (§4.7.1) o que la regeneración sustituye. Si algún día uno de
ellos pasa a ser dato que el usuario ve directamente, vuelve aquí.

**Hallazgo de la auditoría de M24d-1 (2026-11-14): el bloqueo nuevo puede esperar sin tope.** Ninguno de los
ocho llamantes de `lock_live_track_id(s)` fija `lock_timeout`, y medido: el motor del `api`
(`data/engine.py`) **no** pone `statement_timeout`, y `docker/postgres-init/01-init-roles.sh` lo pone **solo al
rol del worker**; `melora_app` tampoco tiene `idle_in_transaction_session_timeout`. Así que si una transacción
de merge se queda colgada —una sesión del `api` que pierde la red a mitad—, **toda escritura de oyente sobre
esas dos pistas espera indefinidamente** (like, añadir a playlist, cola de love, admisión de descarga),
reteniendo su conexión del pool. **Es superficie nueva**: antes de M24d esas rutas no tomaban ningún bloqueo.

No lo dispara un oyente —hace falta una transacción de admin atascada— y en operación normal la espera dura lo
que dura el merge, que no hace E/S externa; de ahí la gravedad media-baja. Y `FOR KEY SHARE` **no** bloquea a
otros oyentes entre sí: el único `FOR UPDATE` sobre `track` en todo `src` es el del propio merge, con
`lock_timeout = '5s'`, así que lo peor que un oyente puede provocar es que el merge del admin falle con
`merge.busy`, que es lo querido.

**Arreglo elegido: `SET LOCAL lock_timeout` en el helper**, traduciendo `55P03` a una respuesta reintentable.
Se prefiere a poner `statement_timeout` al rol en el script de arranque porque vive en el código, se prueba, y
**no deja fuera las instalaciones ya creadas**, que no vuelven a ejecutar ese script. Lo segundo queda
apuntado como endurecimiento aparte.

**Guarda:** `tests/architecture/test_private_track_writers_lock.py` falla si aparece un escritor de
`track_like`, `playlist_item` o `lastfm_love_queue` fuera de la lista blanca (con motivo por entrada), y
además exige que esos ficheros **nombren** el helper, de modo que quitar el bloqueo también se detecta. Dos
límites, dichos en su docstring: es **por fichero y no por sentencia**, y no ve SQL armado con la API de
SQLAlchemy —la convención del proyecto es `text()`—.

- **Escritores del worker:**

| escritor | tratamiento |
|---|---|
| publicación del asset de un job | §4.5 |
| `lastfm_love_sent` | lo que caiga en A tras el merge se acepta («un corazón de más», ADR-0034 L168); las lecturas resuelven un salto |
| candidatos de mixes (`INSERT track/track_recording … ON CONFLICT (video_id)`, 0047:360-362) | devuelve A por `video_id`; `mix_candidate_resolution` se resuelve al leer con un salto |
| refs de MusicBrainz y creación de pistas con `primary_artist_id` (M24d-2) | una ref nueva sobre A fusionado se lee con un salto. **Antes de S10b**, una pieza de M24d-2 mide si el rol del worker puede bloquear filas de `artist` (`FOR KEY SHARE`; mismo requisito de `UPDATE` en alguna columna que M1). S10b hace que quien crea pistas o refs resuelva el artista vivo bajo ese bloqueo |

### 4.7 Lecturas que cambian

Hoy hay dos criterios incompatibles (inventario §2). Con cadenas de un salto quedan así:

| hoy | pasa a |
|---|---|
| sigue la cadena: `acquisition/store.py:159-213` (20 saltos), `lastfm/recent_accepted.py:18-46` (CTE recursiva) | un salto; se conserva la detección de ciclo como defensa |
| filtra `IS NULL` en **listados de catálogo**: `local_track_search.py:81`, `artist_on_server.py:33`, `visible_tracks.py:38`, `target_source.py:82` | se queda: un listado no muestra A |
| filtra `IS NULL` en **datos del usuario**: `listen_visibility`, `candidate_memory_store.py:43`, `loved_free_stages.py:30` | resuelve un salto (si no, el historial pierde las escuchas de A). **Enmendado el 2026-11-14 para `listen_visibility`:** ese fichero **no se toca**; §2.6.1 decide resolver el salto **en el borde de la ruta**, porque sus dos predicados los usan **escrituras y validaciones** (aceptar una escucha, «suena ahora», añadir a playlist, dar like), ya resueltas en S4a-1 y S4a-2, y debilitarlos afectaría también a lecturas donde «una pista fusionada no se muestra» sigue siendo deseado. Los otros dos ficheros **sí** son trabajo de S4b |
| lectores de `listen`, `mix_item`, `recommendation_item` (18 ficheros por Grep, entre ellos `playback/history_store.py`, `personalization/mix_reading.py`, `recommendation_reading.py`, `profile_store.py`, `lastfm/readiness_store.py`, `media/artwork_refs.py`) | resuelven un salto y deduplican por B donde sea una lista [A VERIFICAR uno a uno en S4b/S4c] |

Una prueba de arquitectura (S4b) falla si aparece `merged_into_id IS NULL` fuera de una lista blanca de listados.

#### 4.7.1 Inventario fijado de lectores (medido el 2026-11-14) y **D-372**, el alcance de S4c

El `[A VERIFICAR uno a uno]` queda resuelto: **12 consultas sobre `listen`** en 9 ficheros (una, la de
`lastfm/recent_accepted.py`, **ya resuelve el salto** con una CTE recursiva: no se toca), y **~20 sobre
`mix_item` / `recommendation_item`** en 11 ficheros, más un lector de `entry_ref`. **`seed_key` es clave de
artista y el salto de pista no le afecta.**

**El concepto que organiza el trabajo es «¿duplica?»**: si una consulta puede devolver A y B como **dos filas**
que, resueltas las dos a B, habría que **fundir en una**. Resolver sin fundir es peor que no resolver, porque
enseña la misma canción dos veces.

**En `listen`, lo visible es el historial, y su trampa no está en la consulta sino después:**
`playback/history_store.py` devuelve una fila **por escucha**, así que no duplica; pero sus consumidores
**deduplican por `track_id` con `dict.fromkeys`**, así que **la deduplicación tiene que ocurrir después de
resolver**. Al revés, B sale dos veces. Eso es S4b-1, **hecho**: la resolución va en el **store**, con una
llamada en lote por página, de modo que ningún consumidor puede olvidarse y la deduplicación ocurre después
**por construcción**.

**Corregido al medirlo (S4b-1):** los consumidores de `list_history` son **dos**, no tres —`routes/history.py`
y `routes/recently_played.py`—. `routes/lastfm_recent.py` **no** lee el historial: lee
`lastfm/recent_accepted.py`, que ya resolvía el salto con su CTE recursiva. Duplican de verdad `generation_snapshot_store.py:117` (y además pierde las
escuchas de A, porque sus `track_ids` vienen de `album_track`) y `profile_store.py:38` (condicional, si las
claves normalizadas difieren): van a S4b-2 con los dos filtros `IS NULL` de datos de usuario
(`candidate_memory_store.py:43`, `loved_free_stages.py:30`) y la prueba de arquitectura.

**Aclaración de alcance (2026-11-14), porque D-372 se aplicó donde no tocaba.** D-372 decide el alcance de las
lecturas de **`mix_item` y `recommendation_item`** —listas y recuentos de mezclas—. **No** cubre los
**agregados sobre `listen`**, aunque vivan en `personalization/`: ésos son el historial del usuario alimentando
la personalización, y son **S4b**. El error fue mío al escribirlo, y un agente aplicó D-372 correctamente a
dos sitios que no le correspondían (`generation_snapshot_store.py:50`, `recommendation_store.py:55`).
**Dejarlos fuera recreaba la incoherencia que la pieza acababa de quitar:** cinco lecturas de `listen`
agregando por artista, tres resolviendo el salto y dos no. **Invariante que queda, y que hay que poder
afirmar cerrada:** *todos* los agregados de `listen` resuelven el salto; los que no lo hacen son booleanos,
escalares, conjuntos de ids o exclusiones deliberadas, y están enumerados.

**Lista cerrada de los 11 lectores de `listen` en `src` (medida al terminar S4b, 2026-11-14).** Siete
resuelven; cuatro no, **y cada uno por una razón de clase**, no por olvido:

| # | sitio | resuelve | por qué |
|---|---|---|---|
| 1 | `lastfm/readiness_store.py` `_SELECT_LOCAL_LISTENS` | sí | agregado por artista |
| 2 | `personalization/profile_store.py` `_SELECT_LISTEN_TRACKS` | sí | agregado por (artista, título) |
| 3 | `personalization/generation_snapshot_store.py` `_SELECT_LISTENS_SINCE` | sí | agregado por artista |
| 4 | `personalization/recommendation_store.py` `_LISTENS_SINCE` | sí | agregado por artista |
| 5 | `personalization/generation_snapshot_store.py` `_SELECT_ALBUM_LISTENS` | sí | agregado por pista; **suma** A con B |
| 6 | `lastfm/recent_accepted.py` | sí | ya lo hacía, con CTE recursiva (sigue cadenas largas) |
| 7 | `playback/history_store.py` | sí | en el **store**, en lote, para que la deduplicación de las rutas quede después |
| 8 | `readiness_store.py` `_SELECT_LOCAL_30D` | no | **escalar** `count(*)` sin JOIN a `track` |
| 9 | `interfaces/http/listen_visibility.py:51` | no | **booleano**, y el id ya llega resuelto del borde (§2.6.1) |
| 10 | `media/artwork_janitor.py:61` | no | **conjunto de ids** de referencias; la absorbida **debe** seguir protegida |
| 11 | `catalog/demo_seed.py:501` | no | **guarda de borrado** del lote demo, por id literal |

**Todos** los sitios que usan `COALESCE(t.merged_into_id, t.id)` —unos doce tras S4b-2 y S4c, y la lista exacta
la da `grep`, no este texto— resuelven **un solo
salto a propósito**, porque 0071 comprime las cadenas y hay prueba
(`test_chain_is_compressed_to_one_hop`); cada sitio lleva la nota, y si algún día existieran cadenas largas
—p. ej. si se implementara `TrackAlias`, que ADR-0001 menciona y hoy no existe— **hay que revisar todos ellos**.
El único que sigue cadenas largas es `lastfm/recent_accepted.py`, con su CTE recursiva.

**D-372 · S4c arregla solo lo que el usuario ve, más lo que crea el duplicado (owner, 2026-11-14).** De las
~14 lecturas de mezclas y recomendaciones, **16 consultas en total están marcadas «duplica»**, y casi todas son
**recuentos internos** («¿está llena esta mezcla?»). Decisión del owner:

- **Dentro:** la lista de pistas de la mezcla (`personalization/mix_reading.py:35`), la mezcla **guardada** como
  playlist (`mix_save.py:61`), el mosaico de carátulas (`media/artwork_refs.py:109`), la lista de Quick picks
  (`recommendation_reading.py:22`), y —la más importante— **`mix_publisher_store.py:101`**, que es la
  deduplicación **de escritura**: hoy, si A ya está en la mezcla y llega B, **entran las dos**. Arreglarla deja
  de **crear** duplicados nuevos, que es más barato que quitarlos en todas partes después.
- **Fuera, y aceptado por escrito:** los recuentos (`mix_reading.py:25`, `generation_snapshot_store.py:99` y
  `:130`, `generation_state_store.py:52`, `generation_report.py:63` y `:67`, `radio_request.py:66`,
  `mix_publisher_store.py:100`, `recommendation_store.py:39`). Quedan algo altos hasta la siguiente
  regeneración, y su único efecto es decidir cuándo parar de rellenar: como mucho, **una mezcla con una pista
  menos**. §4.2 ya dice que la regeneración las sustituye.

  **Corregido por la revisión de M24d-1 (2026-11-14): dos de esa lista los clasifiqué mal yo, y el motivo
  escrito es lo que habría impedido que alguien volviera a mirarlos.**
  - **`mix_reading.py:25` NO es un recuento interno: es un campo de respuesta.** Sale al cliente como
    `item_count` (`mix_reading.py:107` → `routes/mixes.py:76`), así que «su único efecto es decidir cuándo
    parar de rellenar» **es falso para esa consulta**. Manifestación: un mix con A y B en su generación vigente
    dice `item_count: 20` y el detalle devuelve **19** pistas. **Sale de la lista y se arregla**, deduplicando
    igual que la lista — lo cual **honra** D-372 («arreglar lo que el usuario ve») en vez de contradecirlo,
    porque la decisión del owner se tomó sobre la premisa de que eran internos.
  - **`recommendation_store.py:39` no devuelve un recuento, devuelve ids.** Es `_PREVIOUS`, que
    `previous_quick_picks` usa para comparar lo previo con lo nuevo. No resuelve, así que tras un merge la
    comparación ve diferencia y **regenera**: es **autocurativo** y no daña al usuario. Queda fuera por eso, no
    por ser un recuento. Y con esto queda resuelto el «sin determinar leyendo» de más abajo.
  - **Un tercer tipo que no estaba en ninguna de las dos listas:** `generation_snapshot_store.py:142-149`
    (`_SELECT_MIX_TRACKS`) lee `mix_item` y produce un **conjunto de claves** `(artist_key, title_key)` del
    `track_id` crudo, para excluir lo que ya está en una mezcla. Si A se fusiona en B con título normalizado
    distinto, la exclusión se calcula con las claves de A y **B puede volver a entrar** en otra mezcla de la
    regeneración siguiente. Queda **enumerado y diferido**: el efecto es una repetición **entre** mezclas que
    la regeneración corrige, no un duplicado **dentro** de una lista. Lo que no vale es que siguiera sin
    aparecer en ninguna lista.
  - **Y una deriva del texto:** más abajo decía «los **seis** que usan `COALESCE`». Tras S4b-2 y S4c son
    **unos doce**, así que la frase pasa a ser «**todos** los sitios que usan `COALESCE(merged_into_id, id)`»,
    sin número: quien buscara «seis» encontraría doce y no sabría si sobran seis o faltan. Comprobado por la
    revisión: **la nota del salto único está en todos ellos**, y **no hay ningún sitio donde un salto no
    baste**.
- **Descartada:** marcar las mezclas como caducadas al fusionar. Era más limpia de concepto y habría ahorrado
  trabajo, pero cambia una decisión ya tomada (cierre de ADR-0014 L509) y hasta regenerar dejaría las mezclas
  vacías o viejas; además habría exigido medir antes cuánto tarda la regeneración.

**Pendiente de S4c también:** `personalization/generation_snapshot_store.py:104` lee el `entry_ref` de radios
**ya existentes** sin filtrar, así que una radio creada **antes** de un merge conserva `entry_ref = A`.

**Lo que ya resuelve en la entrada y no hay que tocar** (medido): los diez sitios que llaman a
`resolve_live_track_id(s)` al **escribir** —`routes/listens.py`, `routes/mixes.py`, `routes/library.py`,
`routes/now_playing.py`, `routes/playlists.py`, `matching/service.py`, `catalog/album_import.py`,
`catalog/search_result_materialization.py`, `lastfm/loved_like_writer.py`, `acquisition/service.py`—.

**Sin determinar leyendo, para quien siga:** no se revisaron `playback/listen_store.py`,
`scrobble_outbox_store.py`, `routes/recommendations.py`, ni cómo `recommendation_store.py:90` compara las
pistas previas con las nuevas. El salto de `artwork` (`COALESCE(merged_into_id, id)` en `media/artwork_*.py`)
es **otro** alias, de carátula, y no es este salto.

#### 4.7.2 Inventario de lectores de **artista** (medido el 2026-11-17), y lo que cambia de S10a

Equivalente al §4.7.1 de pistas, con el mismo criterio de D-372: se resuelve **lo que el oyente ve**; los
recuentos internos, las claves de texto y las validaciones booleanas, no. Lo que sigue está medido leyendo el
código; lo que no se verificó se dice al final.

##### El hecho estructural que organiza todo, y que no estaba escrito

Las dos ramas de `artist_visible_sql` (`catalog/artist_visibility.py:49-67`) cuelgan de **`track_artist`**. Como
§4.4 mueve **todas** las filas de `track_artist` de A a B, **A se queda sin ninguna y pasa a ser invisible por
construcción** en los ocho sitios que usan ese predicado.

De ahí salen dos conclusiones, y la segunda invierte lo que yo esperaba:

1. **El filtrado de los listados ya está hecho, pero por accidente.** Es una propiedad emergente, no una
   invariante, y se rompe exactamente en el agujero de improvements §52: si nace una pista nueva con
   `primary_artist_id = A` y su fila de `track_artist`, **A resucita como entrada de listado**. Una línea
   `AND {alias}.merged_into_id IS NULL` dentro de `artist_visible_sql` cubre los ocho llamadores y convierte el
   accidente en invariante.
2. **El problema real no es que A aparezca: es que con un id de A todo falla en silencio.** Precisamente por ser
   invisible, hoy mismo un id de artista fusionado daría `404` en la página de artista y en el follow, degradaría
   el contexto de una escucha a `other`, y haría desaparecer la tarjeta de «escuchado hace poco». Son fallos
   mudos, que es la peor forma de fallar.

##### Pero no metas el filtro en los tres llamadores que no son listados

De esos ocho, **tres son validaciones de escritura**: `listen_visibility.ARTIST_VISIBLE_SQL`, la guarda de
`PUT /me/library/artists` y, por detrás, `playback/listen_store._ARTIST_EXISTS`. Es el mismo caso que §2.6.1
decidió para pistas: ahí **no** se tocó `listen_visibility`, se resolvió el salto **en el borde de la ruta**.
Mismo criterio aquí, o un follow con un id viejo seguirá dando 404 en vez de seguir al artista vivo.

##### Las rutas que reciben un id de artista y tienen que redirigir

| # | ruta | de dónde sale el id | hoy |
|---|---|---|---|
| 1 | `GET /api/v1/artists/{artist_id}` | path | `404` |
| 2 | `PUT /api/v1/me/library/artists?artist_id=` | **query** | `404` |
| 3 | `DELETE /api/v1/me/library/artists?artist_id=` | **query** | `204` que miente: borra una fila que ya no existe |
| 4 | `POST /api/v1/me/listens`, contexto de artista | cuerpo | degrada el contexto a `other` en silencio |
| 5 | `POST /api/v1/me/radios` con `entry_kind="artist"` | cuerpo | **sigue funcionando sobre A**: `routes/mixes.py:356-359` resuelve el salto **solo** cuando el kind es `TRACK`, y el `else` pasa el id crudo |

**Trampa de la 1**, y es la que rompe el cuerpo si se hace a medias: `get_artist` **reutiliza el id del path en
cinco sitios más** después de consultar el store (seguidores, browse ids, «on your server», carátulas y el
`browse_id` del cuerpo). Hay que resolver **una vez arriba** y pasar el id vivo a los cinco, o la respuesta
mezclará datos de A y de B.

##### `redirected_from` no existe todavía en ninguna parte

Medido por mí: **cero apariciones** en `MeloraServer` y **cero** en `MeloraClient`. En M24d-1 la pieza que lo
introducía quedó como «si hace falta» y nunca hizo falta, porque solo una ruta devuelve un objeto de pista y ya
resolvía el salto.

O sea que **S10a lo estrena en todo el proyecto**, y con él la guarda de nombre y la prueba de arquitectura que
aquella pieza dejó sin hacer. La pieza de cliente C10 depende de este campo: sin él no puede abrir la página del
artista vivo cuando le llega un id viejo.

##### Cuatro cosas que el inventario destapó y no estaban previstas

1. **`routes/recently_played.py:183-197` deduplica por clave cruda antes de resolver nada.** Es la misma trampa
   que ya apareció con pistas: si el salto se resuelve **después** del dedup, A y B dan **dos tarjetas del mismo
   artista**; si no se resuelve, la de A **desaparece**. La resolución va **antes**, y en lote.
2. **El conserje de carátulas deja de proteger la de A.** `media/artwork_janitor.py:72-85` protege la carátula de
   un artista por sus pistas, sus álbumes o sus seguidores, y tras la fusión A no tiene ninguna de las tres. Si
   es temporal, el conserje puede desalojarla. Eso es cierto; **lo que este hallazgo decía que pasaba entonces,
   no.** Medido el 2026-11-18, y rebaja la pieza a una prueba (D-374):

   - **Desalojar no borra nada y no toca `artist.artwork_id`.** Devuelve la fila de `artwork` a `pending` con
     `content_hash` NULL y `evicted_at` puesto (D-246.2); sólo desaparecen los ficheros, y el conserje **no
     escribe nunca en `artist`**. No hay puntero colgando: hay una carátula sin bytes que **se vuelve a descargar
     sola** la primera vez que alguien la mire (condición de reclamable de `artwork_fetch_store.py:63-75`:
     `last_accessed_at > evicted_at`, y `artwork_refs.py:190` es quien lo sube).
   - **El caso común se protege a través de B.** Si el paso 9 copió la carátula de A a B, las referencias de A
     —pistas, álbumes, seguidores— están ahora en B, que apunta a esa misma fila: referenciada, y de hecho
     **promocionada a `persistent`** por el propio conserje.
   - **La promoción es de un solo sentido** (las dos únicas escrituras de `persistence` ponen `'persistent'`;
     `temporary_ttl` sólo es el valor por defecto al crearse, 0039) y desalojar lo exige. Una carátula que tuvo
     alguna referencia mientras corría el conserje **ya no se puede desalojar nunca**.

   O sea que la ventana que el merge abre de nuevo es «A ganó su primera referencia menos de una pasada (1 h)
   antes de fusionarse», y su peor caso es una descarga de fondo. No se añade protección; se fija con prueba.
   La parte que **sí** se arregla es otra, y es de exactitud, no de carátulas desalojadas: la guarda del undo
   infería qué valor copió el paso 9, y ahora el paso 9 lo registra (D-375).

   **Medido el 2026-11-17, y abarata la pieza:** el conserje corre **dentro del proceso `api`**
   (`interfaces/http/app.py:1577-1583`, `ArtworkJanitorStore(app_engine)`), o sea con el rol **`melora_app`**, que
   tiene `SELECT` de tabla completa sobre `artist` — no aparece en `_API_COLUMNS` de
   `test_migration_0046.py`, que es la lista de las tablas donde el permiso es por columna. Así que **S11c no
   necesita migración ni permiso nuevo**: le basta añadir la rama que protege la carátula de un artista
   redirigido cuya fusión siga deshacible. Lo que no hay que hacer es meterlo en el conserje por el lado de
   `_RESOLVED_REFERENCES`: ese `COALESCE(x.merged_into_id, x.id)` es de la tabla **`artwork`**, otra cosa que
   casualmente se llama igual.
3. **`mix.entry_ref` de una radio de artista** no se reescribe y lo escribe la ruta 5. Mínimo: que la ruta 5
   escriba ya el id vivo; el histórico queda diferido y enumerado, como se hizo con pistas.
4. **Un comentario que 0073 acaba de dejar mintiendo:** `interfaces/http/local_catalog_search.py:16` dice que
   «`album` no tiene `merged_into_id` (solo `track` lo tiene)». Desde 0073 es falso para `artist`.

##### Lo que **no** se toca, por clase

- **El artista leído dentro de otra cosa** (el nombre de una pista, la cabecera de un álbum, los créditos, las
  carátulas, los mixes, el scrobbling): unos veinticinco sitios que llegan al artista por
  `track.primary_artist_id`, `album.primary_artist_id`, `track_artist.artist_id` o `artist_provider_ref.artist_id`,
  **las cuatro columnas que el merge reescribe**. Es la mitad grande del inventario y no hay que tocar ni una.
- **Las claves de texto** (`mix.seed_key`, `recommendation_set.seed_artist_key`, `lastfm_loved_item.artist_key`, y
  la memoria de candidatos, que une por `name_normalized`): son nombres, no ids.
- **Los recuentos internos** (D-372). Con una salvedad que conviene escribir: `catalog/artist_backfill.py:51`
  contará a cada absorbido **para siempre** y, a diferencia de los recuentos de mezclas, **no es autocurativo**.
  No se arregla, pero queda dicho con ese motivo.
- **Los artistas externos**: `followed_external_artist` se indexa por `browse_id` y no guarda `artist_id`, así que
  queda fuera. El **traductor** sí entra —`resolve_catalog_artists` emite `catalog_artist_id` al cliente—, y
  aunque en el caso normal devuelve ya el vivo, conviene resolver el salto ahí como defensa barata contra el
  agujero de §52: una ref nueva creada sobre A haría que el cliente abriera una página que da 404.

##### Dependencia que hay que recordar

Todo lo clasificado como «nada, porque el merge lo reescribe» **depende de que 0074 reescriba de verdad** las
cuatro columnas de §4.4. Si alguna se cae del alcance, esa clase entera se invierte y hay que volver aquí.

##### No verificado

Los artistas como **texto** del proveedor en emparejamiento y en lotes; y el lector de
`worker/musicbrainz_resolution.py` (que es escritor y lo cubre S10b).

**Cerrado el 2026-11-17:** las funciones `SECURITY DEFINER` de 0064/0071/0072 **no hacen ningún `JOIN artist`**.
Lo único que mencionan es `artist_key`, columna de **texto**, que §4.7.2 ya clasifica como clave de nombre y no se
toca. Queda fuera del alcance de S10a.

##### Lo que el cliente instalado hace hoy con `id` = B, medido (2026-11-17)

Dos hechos que cambian cómo hay que leer la pieza de cliente **C10**:

- **El parser no discrimina por presencia de clave.** `ArtistDetailResponse.fromJson`
  (`catalog_responses.dart:157-187`) construye el objeto con las claves que conoce e **ignora las demás**, así que
  `redirected_from` es aditivo sin riesgo. No es el caso de
  `aditivo-no-basta-si-el-parser-discrimina`: aquí no hay discriminador.
- **Y la página no se rompe: muestra a B.** El guardia de `catalog_artist_screen.dart:91` compara
  `state.artistDetailArtist?.id == widget.artistId`; con `id` = B esa comparación es falsa, así que `browseId`
  queda nulo y **no se dispara el camino de redirección al navegador de YouTube Music** — pero el `switch` de
  abajo pinta `_Loaded` con el artista del estado, que es **B**. O sea que con el cliente instalado `/artist/A`
  ya enseñaría la página del artista vivo, y lo único que queda inhabilitado es ese salto al `browse_id`.

C10 deja de ser «que la página funcione» y pasa a ser **«que vuelva a funcionar el salto por `browse_id`»**,
aceptando `redirected_from == artistId` en ese guardia. Es un alcance más pequeño del que la fila de C10 sugiere.

### 4.8 Columnas de id sin FK

Inventario: Grep de columnas `*track*|*album*|*artist*|*entry*|*seed*` y de columnas uuid en `migrations/versions`
0006-0069 (0019, 0042, 0044-0048 y 0051 revisadas a mano).

| columna | qué es | merge |
|---|---|---|
| `mix.entry_ref` (uuid, 0051:75) + `entry_kind` track/album/artist | entrada de la radio a demanda | no se reescribe; quien la lee resuelve un salto [A VERIFICAR lectores en S4c] |
| `mix.seed_key` (texto, 0051:69), `recommendation_set.seed_artist_key` (0047:167) | clave de texto de artista o etiqueta (`radio_request.py:226` usa `seed.key`) | [A VERIFICAR en S4c] que es clave de texto y no un uuid; si lo es, no le afecta |
| `bulk_download_request.source_ref` (texto, 0032:92), kinds album/artist | lote histórico; único parcial `(user, kind, ref)` activo | no se reescribe, así que no hay choque |
| `playlist.save_request_mix_id` (0051:134) | mix, no catálogo | no aplica |
| `playlist_item.resolution_id` (0042:143) | ítem de importación pendiente | §4.2 y §4.6 |
| `lastfm_love_queue/sent.artist`, `.track` (texto, 0045:187-232), `artist_key`/`title_key` de 0046-0048 | texto enviado o recibido de Last.fm | no aplica |
| `match_resolution.source_reference`, `audio_asset.source_ref`, `acquisition_job.source_ref` | texto del proveedor | no aplica |
| `artwork_id` de cada entidad (0039:142) | tiene FK a `artwork` | §4.2 y §4.4 |
| `recent_search` (0019) | solo texto de la consulta | no aplica |
| tablas creadas con SQL crudo | **Resuelto (M4, 2026-11-13).** Las únicas son `acquisition_scheduler` y `user_scheduler_state`, de 0035. Ninguna referencia `track` ni `artist` | nada que hacer |

### 4.9 Hallazgos de la revisión y la auditoría del undo (2026-11-13)

**Nota de numeración (corregida el 2026-11-14):** esta sección y su subsección nacieron como «4.7» y
**chocaban con la §4.7 ya existente** («Lecturas que cambian»), que es la que referencia la pieza S4b. Pasan a
4.9 y 4.9.1. Si algún commit o documento anterior cita «§4.7» hablando de hallazgos del undo, se refiere a
esto.

Revisión y auditoría del diff de 0072, las dos **antes** de cualquier paquete de prueba
(`milestone-gates.md`). Las dos devolvieron **BLOCK**. Lo decidido:

- **B1 · bloqueante, confirmado midiendo.** 0071 **sí** escribe diario para `acquisition_job` (dos formas,
  `{state}` y `{cancel_requested}`) y para `bulk_download_item` (`{state, deferred_reason}`, con `user_id`),
  en el paso de la cancelación. El `CASE` del undo **no tenía rama para ninguna de las dos**, así que
  **cualquier merge que cancelara una descarga quedaba indeshacible para siempre**: `case_not_found`
  (SQLSTATE `20000`), que el handler no atrapa y que no es ningún `P0M*`, o sea un `500` en vez de un `409`
  con razón. **Y la causa fue mía**: declaré el juego de ramas completo sin comprobarlo contra 0071.
  **Arreglo:** dos `WHEN` **explícitos y vacíos** (`NULL;`) con el comentario de por qué no se repone —§4.2 ya
  decide que el undo **no relanza descargas**—, de modo que el `CASE` sin `ELSE` siga cazando tablas futuras.
  La trampa funcionó: cazó una tabla que faltaba. Lo que falló fue mi afirmación de que no faltaba ninguna.
- **B1b · la prueba que debía cazarlo no podía.** El round-trip de I2d dice en su propia cabecera que caza
  «una tabla sin rama», y **no siembra ningún job** ni mete esas dos tablas en la foto. Una prueba que declara
  una garantía que no cubre es peor que no tenerla. **Arreglo:** sembrar un job vivo y afirmar que **siguen
  canceladas** después del undo (que es justo lo que §4.2 quiere). **Corrección (re-revisión):** las dos tablas
  quedan **fuera** de la igualdad de la foto, no dentro — la fusión las cancela, así que no pueden ser idénticas
  antes y después—; se comprueban aparte, en la misma prueba. La versión anterior de esta línea decía «meter las
  dos tablas en la foto» y era incorrecta.
- **F1 · privacidad, confirmado leyendo el código.** Los dos reinsertos `deleted` de `lastfm_love_queue` y
  `lastfm_love_sent` eran **incondicionales**. Medido: `lastfm/link_store.py` **borra** las dos tablas y la
  propia fila de `lastfm_link` al desvincular, y `lastfm/instance_purge.py` las borra **en toda la instancia**
  (es la copia de datos de la ToS 9.3 de Last.fm). El diario **sobrevive** a las dos, porque sus cascadas son
  solo `app_user` y `catalog_merge`. Así que deshacer un merge viejo **resucitaba datos que el usuario o la
  instancia habían borrado** —con `artist`, `track` y `sent_at`—, y para la cola hay además efecto **hacia
  fuera**: el único filtro del worker es `lastfm_link.status = 'linked'`, así que tras revincular —quizá **otra
  cuenta** de Last.fm— un *love* resucitado podía salir a la red. Es el mismo principio de §4.1 que ya rige los
  likes: *lo que el usuario borró no resucita*. **Arreglo:** los dos `deleted` se condicionan a que el usuario
  **siga vinculado** (`EXISTS` sobre `lastfm_link` con `status = 'linked'`), que cubre el desvinculado **y** la
  purga, porque las dos borran la fila del vínculo.
- **F2 / m3 · el handler era más estrecho que H8.** Capturaba solo `unique_violation` y
  `foreign_key_violation`, así que **`check_violation` (23514) y `not_null_violation` (23502) escapaban con su
  `DETAIL`**, que es `Failing row contains (...)`: **la fila entera**, con `user_id` y `track_id`. Y hay camino
  real: los reinsertos usan `jsonb_populate_record` + `SELECT r.*`, que **suministra NULL explícito** para una
  columna que no existía cuando se escribió el diario, de modo que **el DEFAULT no se aplica**; una migración
  futura con una columna `NOT NULL DEFAULT` convierte todo undo pendiente en un 23502 con dato privado en el
  detalle. El diario vive mientras el merge viva, así que la deriva de esquema es el caso normal, no el raro.
  **Arreglo:** añadir `check_violation` y `not_null_violation` al handler de **las dos** funciones, y corregir
  el comentario que decía que una columna nueva no rompe nada.
- **M1 · dos principales, confirmado con una medición que yo ya tenía.** La guarda `audio_changed` detecta que
  un asset **desaparezca** de B, no que le **añadan** un principal nuevo. Y `publication.py` inserta
  `track_asset` con `is_primary` por defecto `true` y `ON CONFLICT DO NOTHING`, **sin bajar la principal que
  hubiera** (§4.3, medido antes). Así que: B con principal obsoleto → el merge lo baja → una publicación nueva
  deja otro principal en B → el undo repone el obsoleto a `true` y **B queda con dos**.
  **Decisión: no bloquear, no crear el segundo.** La rama que repone `is_primary = true` lo hace **solo si B no
  tiene ya otra principal**. Motivo: el estado de dos principales **ya es alcanzable sin merges** (es anterior
  a M24d) y el lector desempata de forma determinista, así que bloquear el undo entero por algo que el sistema
  ya tolera sería desproporcionado; lo que no vale es que el undo lo **cause**.
- **F3 · la función prueba identidad, no autorización.** H2 exige una fila de auditoría de sesión de la
  transacción en curso, y `melora_app` puede escribirla; o sea que **quien pueda provocar ese `audit_event`
  puede deshacer cualquier merge**. Es igual que en 0071 y coherente con el diseño, pero queda como
  **requisito explícito de S7b**: el permiso `catalog.correct` lo comprueba **la ruta**, y es el único sitio
  donde se comprueba.
- **m4 y m5 · aceptados y documentados, no arreglados.** Si la fila padre de un reinserto desapareció (el
  álbum, el `audio_asset`, la `resolution_id`), sale `foreign_key_violation` → `P0M23`, y el merge queda
  indeshacible **con error visible**: es ruidoso, no silencioso, y se acepta. Igual si alguien insertó una
  grabación nueva en B después del merge: `ux_track_recording_one_per_track` → `P0M23`. Y el caso de una
  grabación **movida a una tercera pista** deja a B sin grabación en silencio, pero **medido: ningún código de
  producción mueve `track_recording.track_id`** —`search_result_materialization.py` y `matching/store.py` solo
  insertan—, así que solo es alcanzable manipulando la base a mano. Si algún día aparece ese camino, hay que
  volver aquí.
- **M2 y F4 · huecos de prueba.** `P0M23` **no aparece en ninguna** de las pruebas del undo, así que el único
  sitio que garantiza que no se filtra `DETAIL` no está ejercitado; hay dos caminos baratos
  (`ux_album_track_position` y `ux_track_recording_one_per_track`), y la prueba debe afirmar el SQLSTATE **y**
  que el texto no contiene `Key (`. Y faltan tres negativos de H2: `actor_kind <> 'user'`,
  `actor_session_id IS NULL` y `outcome <> 'succeeded'` —el bloque ya se ha copiado una vez y la próxima copia
  puede perder una condición sin que nada se ponga rojo—.

#### 4.9.1 La re-revisión de los arreglos (2026-11-13), que encontró un bloqueante nuevo

`milestone-gates.md` exige que el código escrito **después** de una revisión vuelva a revisarse. Se hizo, y
encontró que **mi arreglo de F1 estaba mal por los dos lados**:

- **B2 · `status = 'linked'` es «vinculado ahora», no «el mismo vínculo que al fusionar».** Si el usuario
  desvincula —lo que borra las colas y la fila del vínculo— y **vuelve a vincular**, el `EXISTS` es cierto otra
  vez y el undo **resucita** justo lo que el usuario borró, con la salida a la red que F1 quería cerrar, y
  posiblemente **a otra cuenta** de Last.fm. La prueba que escribí cubría desvincular **sin** revincular, que
  es el caso benigno.
- **M3 · y además bloqueaba una reposición legítima.** `lastfm/love_enqueue.py` dice literal que **cualquier**
  fila de vínculo cuenta, **también `auth_error`**; y un `auth_error` lo pone el **sistema**
  (`scrobble_outbox_store.py`), no el usuario. O sea que un usuario en `auth_error` tiene cola viva y no ha
  borrado nada, y mi condición se saltaba sus filas **en silencio** — y el undo borra el diario después, así
  que la pérdida era **permanente**.

**La condición correcta es por el vínculo, no por su estado: `lk.linked_at <= catalog_merge.merged_at`, sin
filtrar `status`.** Medido en el código, y es lo que la hace válida: el **único** `INSERT` de `lastfm_link`
**no** escribe `linked_at` (toma el DEFAULT), y el **único** `UPDATE` toca `status` y `status_changed_at` y
**nunca** `linked_at`. O sea que `linked_at` es **inmutable por vínculo**, así que la condición significa
exactamente «el vínculo que existía cuando se fusionó». Cubre los cuatro casos: desvincular (no hay fila),
purga de instancia (no hay fila), desvincular y revincular (fila nueva, `linked_at` posterior) y `auth_error`
sobre el vínculo original (se repone, que es lo correcto).

#### D-368 · Las colas de Last.fm borradas por choque **no se reponen** (decisión del owner, 2026-11-13)

**El arreglo de B2 también estaba mal, y lo encontró la tercera pasada.** `linked_at` es inmutable **por
fila**, pero **no por vínculo**: leído en `lastfm/link_store.py`, `PendingTurn.complete()` hace, en una
transacción, (1) `_discard_data_of_previous_account`, que **devuelve sin borrar nada si la cuenta es la
misma**, (2) `DELETE` de la fila del vínculo en `auth_error`, y (3) `INSERT` de una fila nueva sin `linked_at`,
que toma el DEFAULT. O sea que **re-autorizar la misma cuenta tras una sesión caducada** —el flujo de
recuperación diseñado— deja un `linked_at` posterior al merge **sin haber borrado ni un love**. Con mi
condición, el undo se saltaba esas filas en silencio y borraba el diario: **pérdida permanente**.

Y no hay arreglo posible sobre `lastfm_link` sola: *desvincular y revincular la misma cuenta* (que **sí** borró
las colas) y *re-autorizar la misma cuenta tras `auth_error`* (que **no** borró nada) dejan filas
**indistinguibles**. Comprobado leyendo las dos rutas.

**Decisión del owner: esas filas no se reponen.** Las ramas `deleted` de `lastfm_love_queue` y
`lastfm_love_sent` pasan a ser **`WHEN` vacíos explícitos**, como `acquisition_job` y `bulk_download_item`, y
**la condición del vínculo desaparece del todo**.

Razones, en orden:

1. **Casi nunca pierde nada, y lo que pierde ya lo perdía el merge.** La forma `deleted` solo aparece cuando
   **las dos** pistas tenían fila para el mismo usuario: el merge borra **el duplicado** y deja intacta la de
   B. **Corregido tras la cuarta revisión (2026-11-13):** la mitad **estructural** de esto es cierta y está
   leída en 0071 —el choque se detecta con `kept.user_id = s.user_id`, y no hay otro sitio que escriba
   `deleted` para esas dos tablas—, pero la mitad **semántica** que le conté al owner **no la garantiza el
   código**: el choque se decide solo por `(user_id, track_id)`, **sin** comparar `artist` ni `track` ni
   `action`. Así que la fila que sobrevive cubre ese tema **solo cuando artista y título coinciden**; si A y B
   se fusionaron siendo la misma canción con títulos distintos (`Song` frente a `Song (Remastered)`), el
   *love* enviado con los textos de A no queda cubierto, y sin rastro en `lastfm_love_sent` el *unlove*
   posterior no se puede encolar (`love_enqueue.py`, D-294.1). En la cola puede darse incluso lo contrario: A
   con un `love` pendiente y B con un `unlove`.
   **Lo que calibra la decisión:** esa fila **el merge ya la borra para siempre**, con undo o sin él, así que
   D-368 **no añade una clase de pérdida nueva** — renuncia a que el undo la repare. **El owner mantuvo D-368
   con este matiz delante (2026-11-13)**: lo que se pierde ya lo perdía el merge, así que el matiz corrige la
   razón pero no el resultado.

#### D-369 · La forma `updated` de las colas de Last.fm necesita un discriminador (owner, 2026-11-13)

La auditoría encontró que las `updated` de `lastfm_love_queue` y `lastfm_love_sent` son **las dos únicas
`updated` de la función sin guarda de «sigue como lo dejó el merge»**: su `row_key` es `(user_id, track_id)`,
así que una fila **recreada después del merge** es indistinguible de la que el merge movió, y el `before` solo
guarda `{track_id}`. Las demás `updated` llevan el id propio de la fila.

Tres consecuencias leídas, todas condicionadas a que entre el merge y el undo se usara y recreara esa cola:
un **reenvío duplicado** a la misma cuenta (inocuo); un **unlove que no llega nunca** a Last.fm, porque
`love_enqueue` solo lo encola si hay rastro para esa pista y el undo se llevó el rastro (silencioso); y un
unlove de A que **retira el tema de B**, porque `claim_next` toma `artist`/`track` de la fila.

**Decisión del owner: arreglarlo ahora**, porque 0071 todavía no ha tocado su base y después costaría una
migración nueva. 0071 guarda en el `before` de esa forma un **discriminador de identidad de fila** y las dos
ramas `updated` del undo lo exigen. **Antes de implementar hay que medir qué columna sirve**: tiene que ser
inmutable para la vida de la fila. Candidatas: `created_at` en la cola y `sent_at` en el enviado. **Si alguna
resulta mutable, no se inventa un sustituto: se para y se pregunta.**

#### D-370 · El diario deja de guardar la fila entera de las colas de Last.fm (owner, 2026-11-13)

`catalog_merge_moved_row.before` guarda, en la forma `deleted` de esas dos tablas, la **fila completa**
(`user_id`, `artist`, `track`, `sent_at`), y ahí se queda mientras el merge no se deshaga. Ni desvincular ni
`instance_purge` —que se declara la copia de datos de la ToS 9.3 y borra precisamente esas tablas— la limpian,
así que **sobrevive una copia de lo que la purga promete borrar**. Contraste con el estándar del propio
proyecto: al cambiar de cuenta, `scrobble_outbox` **anula** `artist` y `track`.

**Y desde D-368 nadie la lee**: es escritura pura. **Decisión del owner: dejar de guardarla.** 0071 escribe en
esa forma solo la **clave** (`row_key`, que ya lleva `user_id` para el CHECK de H3) y `before` a `NULL`. Es la
opción que menos superficie deja, y no pierde nada porque ya no se repone.
2. **Elimina la clase entera de fallos**, no un caso: ni resucita lo borrado (B2, F1) ni lo pierde en silencio
   (M3, M-1). Las dos direcciones desaparecen porque ya no hay nada que decidir.
3. **La forma `updated` sigue reponiéndose**: solo mueve la PK de una fila que **existe**. Si el usuario
   desvinculó, no hay fila y el `UPDATE` no toca nada; si re-autorizó, la fila sigue ahí y devolverla es lo
   correcto. **Matizado por D-369/D-371:** «segura por construcción» era demasiado: no distingue la fila que el
   merge movió de una **recreada** después, y eso sí necesitaba condición en `lastfm_love_sent`.

#### D-371 · D-369 solo se aplica a `lastfm_love_sent`; la cola queda como riesgo aceptado (owner, 2026-11-13)

La medición que D-369 exigía **paró la mitad del arreglo**, y el agente hizo lo correcto: informó y **no
inventó un sustituto**.

- **`lastfm_love_sent.sent_at` sirve**: sus dos únicos escritores son un `INSERT` plano y un upsert que
  actualiza `artist` y `track` y **no** `sent_at`; el merge solo cambia `track_id`. **D-369 aplicado ahí**: el
  `before` de la forma `updated` lleva `sent_at` y la rama del undo lo exige.
- **`lastfm_love_queue.created_at` NO sirve**: `love_enqueue.py` lo reescribe (`created_at = now()`) en el
  upsert de «última intención». Y medido además: `created_at` **sostiene la caducidad** de la cola
  (`love_queue_store.py` lo usa en dos ventanas de expiración), así que dejarlo quieto cambiaría la conducta de
  M22. `version` tampoco sirve: una fila recreada arranca en el valor por defecto y **puede coincidir** con el
  registrado. No queda ninguna columna.

**Decisión del owner: dejarlo así y anotarlo.** Lo que el arreglo de `sent` **sí** cierra es el caso dañino —el
unlove que retira **el tema equivocado**, porque `claim_next` toma `artist`/`track` de `lastfm_love_sent`—. Lo
que queda es más estrecho: si entre el merge y el undo esa cola se usa y se recrea, el undo re-etiqueta la fila
nueva y un unlike posterior de la superviviente puede **no llegar a Last.fm sin avisar**
(`love_enqueue._SELECT_HAS_LOVE_TRACE` exige rastro en `sent` **o** en la cola, y la cola se fue).

**Si algún día molesta, el arreglo está apuntado:** una columna nueva inmutable en `lastfm_love_queue`, escrita
por `love_enqueue`, registrada en el `before` de la forma `updated` de 0071 y exigida por el undo. Cuesta una
migración sobre una tabla **que ya existe en la base del owner**, más código de M22 y pruebas, por un caso
estrecho.
4. Los «me gusta» de Melora (`track_like`) **sí** se reponen, así que el estado que el usuario ve no cambia.

**Consecuencias en las pruebas, medidas antes de encargarlo:** las dos tablas salen de la igualdad de la
instantánea de I2d —como ya salieron las de descarga— y se comprueban aparte; y las dos pruebas de integridad
(`check_violation` y `not_null_violation`) usaban precisamente la rama `deleted` de `lastfm_love_queue` para
provocar la violación, así que tienen que pasar a otra de las que reponen fila entera (`album_track`,
`track_asset` o `track_recording`).

Y tres más de la misma re-revisión:

- **M5 · la guarda de M1 bloqueaba una reposición legítima.** El merge baja **todas** las principales de B, sin
  límite, y §4.9 reconoce que dos principales es un estado alcanzable. Con dos, el undo repone la primera y al
  llegar a la segunda su `NOT EXISTS` ya ve una principal y **se la salta en silencio**, rompiendo la igualdad
  que promete la foto. **Arreglo:** excluir de esa comprobación los assets que **este mismo merge** registró en
  el diario, de modo que siga suprimida solo la principal que creó una publicación **posterior**.
- **m7 · el mismo error de B1, un nivel más abajo.** La cobertura tabla→rama está **completa y confirmada** (13
  tablas que 0071 escribe ↔ 13 `WHEN`), pero la guarda de `action` **no** es uniforme: cuatro ramas
  (`track`, `playlist_item`, `lastfm_loved_item`, `match_resolution`) **ignoran `action`**. Si 0071 empezara a
  escribir un `deleted` para una de ellas, el undo ejecutaría el `UPDATE` del `updated`, no encontraría fila y
  **perdería la fila en silencio**, sin `case_not_found`. **Arreglo:** la misma guarda explícita que ya tienen
  `album_track` y `mix_candidate_resolution`.
- **m6 · «ruidoso» no basta si el ruido no distingue.** Ampliar el handler hace que un `not_null_violation` por
  **deriva de esquema** —que §4.9 llama el caso normal— salga como un `P0M23` indistinguible de un choque de
  datos: el operador buscará una colisión que no existe. **Arreglo:** `GET STACKED DIAGNOSTICS` del
  **nombre** de la restricción y un `RAISE LOG` antes del `RAISE EXCEPTION`. Un nombre de restricción no es un
  valor y no filtra nada, y es lo único que falta para distinguir defecto de conflicto. Esto sostiene la
  decisión de aceptar m4/m5 como aceptables **por ser visibles**, que sin esto era más débil de lo que decía.

**Huecos de prueba que dejó la re-revisión:** los dos brazos nuevos del handler (`check_violation`,
`not_null_violation`) **no están ejercitados** —los dos `P0M23` llegan por `unique_violation`, que ya estaba—;
los tres negativos de H2 no tienen **control positivo**, así que si su copia del `INSERT` deriva seguirán
verdes por el motivo equivocado; y la comprobación de que no se filtra `DETAIL` no mira `item.diag` ni tiene
control positivo que demuestre que, si se filtrara, el texto **contendría** `Key (`.

**Lo que las dos dieron por limpio**, para no repetirlo: H1 (todo calificado, sin SQL dinámico, `search_path`
y `EXECUTE` correctos), el guardia de propiedad (en las cinco privadas, en ninguna de catálogo), el cruce entre
usuarios (ninguno: toda rama privada se restringe al `user_id` del diario), H3 y H7, los mensajes de los `RAISE`
nuevos (interpolan solo **nombres** de clave y `action`, nunca valores), y el orden del `seq` del resto de
tablas. Ninguna decisión de diseño de §4.2.1 ni de §4.3 salió mal.


#### 4.9.2 La re-revisión y la re-auditoría de **todo el milestone** (2026-11-14), y el arreglo que rompió dos cosas

`milestone-gates.md` exige revisar el árbol que se entrega, no el que se revisó una vez. Esta vuelta se hizo sobre
el diff completo de M24d-1, y encontró cinco cosas en el servidor. Las cinco se arreglaron (`84df8a34`), y **mi
propio arreglo de la primera rompió dos más** que encontró la vuelta siguiente (`7c5c2452`). Queda escrito porque
el patrón —el arreglo de un hallazgo de disponibilidad abriendo dos hallazgos de disponibilidad— es el que esta
regla existe para pillar.

**Lo que encontró la primera vuelta:**

1. **(auditoría, el importante) El bloqueo nuevo de S4a/S5 esperaba sin tope.** Ninguno de los ocho llamantes de
   `lock_live_track_id(s)` fijaba `lock_timeout`, el motor del `api` no pone `statement_timeout` y el rol
   `melora_app` tampoco lo tiene (solo el del worker, 30 s). O sea que un merge colgado dejaba **toda** escritura
   de oyente sobre esas dos pistas esperando indefinidamente, con su conexión del pool retenida. Es **superficie
   nueva**: antes de M24d esas rutas no tomaban ningún bloqueo. **Arreglo: `SET LOCAL lock_timeout = '2s'` dentro
   del helper**, elegido frente a `ALTER ROLE` en el script de arranque porque vive en el código, se prueba y no
   deja fuera las instalaciones ya creadas, que no vuelven a ejecutar ese script. 2 s < los 5 s del merge, así que
   **el merge gana**, que es lo que se quiere.
2. **(revisión) `item_count` de un mix no se deduplicaba y la lista sí**, así que un mix con A y B decía 20 y el
   detalle devolvía 19. Yo lo había dejado fuera de alcance con el motivo «son recuentos internos»; **el motivo era
   falso**, porque ese campo sale al cliente. Queda una divergencia **anterior y distinta** anotada en
   improvements §50: la ruta descarta las pistas sin metadatos.
3. **(revisión) El descarte de un duplicado respondía `503`** donde todo el resto del milestone responde
   `409 merge.busy`.
4. **(revisión) Una consulta de resolución por ítem** al guardar un mix como playlist, y además en **orden de
   posición**, cuando `lock_live_track_ids` ordena por id. Una resolución por lote lo arregla y quita de paso la
   dependencia del orden.
5. Un comentario duplicado.

**Lo que ese arreglo rompió, y lo encontró la segunda vuelta:**

- **El `55P03` salía como `DBAPIError` pelado, y hay un llamante que no es una ruta.** `_DATABASE_DOWN` de
  `lastfm/loved_sync_runner` es `(DatabaseUnavailableError, OperationalError, InterfaceError, OSError)`; un
  `DBAPIError` pelado no es ninguno, así que **atravesaba `run_phase_a` y el turno entero**: el tope de 2 s de
  **un** usuario abandonaba a los demás y saltaba la fase B. **Arreglo:** `TracksBusyError`, subtipo de
  `DatabaseUnavailableError`, traducido en el borde del helper, más una cláusula propia en las dos fases del runner
  que cuenta el error y **sigue**.

  El motivo que yo había escrito para no traducirlo —«un subtipo se le escaparía a `matching/service.py`, que
  captura solo `SQLAlchemyError`»— **era falso, y la revisión lo midió**: el helper **ya** lanzaba
  `DatabaseUnavailableError` por ese mismo camino para la cadena corrupta, y llega bien porque las rutas capturan
  las tres cosas y responden con `database_unavailable_response`, que además pone **`Retry-After`**. La
  preocupación de «un 503 sin forma de reintentar» tampoco existía.

- **`SET LOCAL` dura toda la transacción del llamante, no la sentencia.** Así que el tope de 2 s acotaba también lo
  que el llamante hiciera **después**, y hay un sitio donde eso cambia la conducta: `acquisition/service.py`
  resuelve la pista viva y luego, en la misma transacción, `store.find_live_job` toma `FOR UPDATE` sobre
  `acquisition_job` **apoyándose a propósito en que esa consulta espera** (H3, ADR-0005 §7.4). Con una admisión
  masiva reteniendo esa fila más de 2 s, la admisión del otro usuario pasaba de esperar a fallar. **Arreglo:**
  reponer el valor previo justo después de tomar el bloqueo —restaurar el GUC **no** suelta los bloqueos ya
  tomados—, leyendo el anterior con un CTE para no depender del orden de evaluación dentro de una lista de
  selección.

- Y dos de mantenimiento que la segunda vuelta también vio: el guardián
  `test_private_track_writers_lock.py` describía la arquitectura **anterior** y dejaba `append_locked_item` como
  una puerta de inserción sin bloqueo **que nadie vigilaba** (ahora `mix_save` está en la lista de ficheros que
  deben nombrar el helper); y el `409` nuevo **no dejaba rastro** mientras el `503` anterior registraba clase y
  `SQLSTATE`, así que un interbloqueo recurrente se volvía invisible (ahora loguea `request_id` y `SQLSTATE`, nunca
  el mensaje de PostgreSQL: H8).

**Lo que las dos vueltas dieron por limpio en el servidor**, para no repetirlo: solo dos sitios bloquean filas de
`track` en todo `src/melora` (el `FOR KEY SHARE` del helper y el `FOR UPDATE` del merge) y **los dos** están
acotados, igual que el deshacer; `is_busy` es seguro con cualquier excepción porque `sqlstate_of` es todo
`getattr(..., None)`; el `409` se devuelve **después** de comprobar `CATALOG_CORRECT` y no dice nada sobre la
existencia de una pista; no hay fuga de detalle de PostgreSQL por ninguno de los caminos nuevos (ni en la respuesta
ni en los registros, y el motor del `api` lleva `hide_parameters=True`); los once llamantes del helper están todos
en transacción explícita, ninguno en `AUTOCOMMIT`; `item_count` no puede divergir de la lista por el `JOIN`, porque
las dos consultas pierden las mismas filas; y el orden de bloqueo por id es coherente entre el helper y el merge,
así que no abre interbloqueo.

Lo que se decidió **no** arreglar está en improvements §50, con el motivo de cada uno.

---

## 5. Piezas y banco del emulador

### 5.1 Piezas (una por encargo; prioridad en el orden escrito)

**M24d-1 · pistas**

| pieza | qué | pruebas obligatorias (mutación vista en rojo y revertida) |
|---|---|---|
| **S1a** | 0070 (§3.1). Los [A VERIFICAR] de §3.1 y §4.8 que se resolvían con Grep ya están resueltos (M3-M6 de la revisión) | CHECK rechaza `merged_into_id = id`; CHECK de `moved_row` rechaza fila privada con `user_id` NULL; prueba de grants: `melora_app` sin privilegio sobre `catalog_merge_moved_row`, solo `SELECT` en `catalog_merge`; bootstrap con TRUNCATE; batería completa |
| **S1b** | pruebas de arquitectura de base. **Hecho** (`d07cef53`, `tests/integration/test_privileged_write_invariants.py`): recorre **todas** las `prosecdef`, no una lista, así que las funciones de 0071 nacen cubiertas. Verificado creando a mano una función con `search_path = public, pg_temp` en `melora_ci`: la guarda la caza y tras borrarla vuelve a verde | `proconfig` de toda función `SECURITY DEFINER` con `pg_temp` al final y sin `public`, propietario `melora_owner`; `melora_app` bloquea de verdad una fila de `track` (`FOR UPDATE`) y el conjunto exacto de 9 `UPDATE` de columna sobre track/artist/album queda fijado con el porqué; `melora_worker` sin `UPDATE` en `artist`. **Desviación:** «ningún `EXECUTE` de las funciones de merge al worker» no cabía aquí porque las funciones no existen todavía; pasa a **S2a** |
| **S2a** | 0071: esqueleto de la función (bloqueo, stale, `track`, compresión de cadenas, `catalog_merge`, carátula) | sin unitarias (§0.1); la migración aplica; **`EXECUTE` solo para `melora_app`: ni `melora_worker` ni `PUBLIC`** (heredado de S1b) |
| **I1a** | pruebas de S2a | cadena A→B, B→C deja A→C; stale; sin ciclo |
| **S2b-1** | 0071: privadas **sin colisión** — `playlist_item`, `lastfm_loved_item`, `match_resolution` (§4.2, §4.2.1) | sin unitarias |
| **S2b-2** | 0071: privadas **con colisión de PK** — `track_like`, `lastfm_love_queue`, `lastfm_love_sent` (§4.2, §4.2.1) | sin unitarias |
| **I1b** | una prueba por fila privada de §4.2, con dos usuarios; borrar una cuenta (0064) no falla y no deja `moved_row` que la referencie; `unique_violation` sale como SQLSTATE propio sin detalle (H8); función sin fila de auditoría de su transacción → `P0M20` | — |
| **S2c** | 0071: tablas compartidas (`album_track`, `mix_candidate_resolution`) | sin unitarias |
| **S2d-1** | 0071: audio y grabación (§4.3), más `audio_outcome` y `audio_asset_ids` | sin unitarias |
| **S2d-2** | 0071: cancelación del job de A (§4.5 paso 3), con `job_requester` y `bulk_download_item` | sin unitarias |
| **I1c** | pruebas de S2c y S2d | los tres casos de audio |
| **S3a-1** | 0072: esqueleto del undo (auditoría, bloqueos, `P0M03`/`P0M01`/`P0M10`, `undone_at`, rama `track`, bucle en `seq` inverso, borrado del diario, H8) | sin unitarias |
| **S3a-2** | 0072: ramas de las tablas privadas (§4.2.1) | sin unitarias |
| **S3b-1** | 0072: ramas de las compartidas (`album_track`, `mix_candidate_resolution`) | sin unitarias |
| **S3b-2** | 0072: audio (`track_asset`, `track_recording`) y `audio_changed` (`P0M02`) | sin unitarias |
| **I2** | merge + undo deja las tablas idénticas (instantánea antes/después); like quitado tras el merge no resucita; like creado por el merge se borra; `later_merge`; `audio_changed`; el undo borra las `moved_row` de su merge (H7) y solo entonces; el undo no toca una fila cuyo `user_id` cambió | — |
| **S4a-1** | §2.6 en la biblioteca: rutas 1, 2 y 3 del inventario de §2.6.1 (`contains`, `PUT` y `DELETE` de like) | `contains?ids=A` responde con **la clave A** y el valor de B (R1); `PUT` con id viejo deja el like en B y no da `404`; **`DELETE` con id viejo quita de verdad el like de B** (hoy es un `204` que no quita nada) |
| **S4a-2** | §2.6 en `playlists.py` (4, 5), `listens.py` (6) y `now_playing.py` (7) | escucha con id viejo **se acepta** y cuenta para B, una sola vez; añadir a playlist con id viejo añade B y no da `422`; **`now-playing` con id viejo no es un `204` vacío**: llega a Last.fm con B |
| **S4a-3** | §2.6 en el resto: rutas 9, 10 y 11, **midiendo primero** las dos que §2.6.1 deja sin determinar | `POST /tracks/{A}/resolution` no da `404`; radio por pista con id viejo usa B; lo de `rotate` según lo medido |
| **S4a-4** (si hace falta) | el campo `redirected_from` donde tenga hogar, y la guarda de que la redirección **no añade** `track`/`video_id`/`browse_id` a un objeto que no los traía | prueba de arquitectura del nombre del campo; `/media/tickets` no cambia `asset_id` (R2) |
| **S4b** | lectores de `listen` y los `IS NULL` de datos de usuario (§4.7) + prueba de arquitectura | historial con escuchas de A las muestra como B, una sola vez |
| **S4c** | lectores de `mix_item`, `recommendation_item`, `entry_ref`, `seed_key` | B no sale dos veces en un mix |
| **S5** | escritores con `FOR KEY SHARE` (§4.6), lista fijada antes por el orquestador | resolución viva sobre A devuelve B; prueba de arquitectura de escritores (§4.6) |
| **I3** | concurrencia: like y merge simultáneos (el like cae en B); merges cruzados A→B y B→A (uno da `stale` o `busy`, nunca ciclo). **Añadido en I1a:** aislar la barrera `= 'in progress'` del criterio de `xmin` (abajo) | — |
| **S6a** | candidatos de pista (§2.1, §5.3) | Δ 16 s no sale; `version_type` distinto no sale; forma cerrada |
| **S6b** | dismiss / undismiss (§2.5) | par descartado no vuelve; undismiss lo devuelve |
| **S6c** | preview (§2.2) | `audio_outcome` en los tres casos; sin claves fuera del contrato |
| **S7a** | ruta merge (§2.3) + orden del §4.5 (`merge_id` generado por la ruta, cancelación en store, auditoría antes, efectos tras commit) | `403` sin `catalog.correct`; `409 stale` al repetir; la auditoría solo lleva `merge_id`, `kind`, `absorbed_id`, `survivor_id` (sin ids de usuario ni recuentos); **«Nothing was changed»: si el merge falla tras cancelar, el job no queda cancelado ni sale aviso**; `downloading`/`validating` quedan en `cancel_requested`; ninguna respuesta ni log lleva `message_detail` |
| **S7b** | ruta undo (§2.7) + auditoría | traducción de cada `SQLSTATE` según la tabla de §3.2 |
| **S7c** | **obligatoria:** publicación del worker comprueba el estado del job bajo bloqueo (§4.5) | el job cancelado o en `cancel_requested` no publica |
| **S8** | registro (§2.4) | `can_undo` y `undo_blocked_by` en los tres casos, sin leer `moved_row` |
| **I4** | rutas de S6-S8 de extremo a extremo; job descargando durante el merge | — |
| **I5** | batería completa tras M24d-1 | — |
| **C1** | 01 + 02 móvil | estados a-f |
| **C2** | 03 + 04 + 06 móvil | ≤ 100 ms a «Merging…»; errores de 06 |
| **C3** | 05 móvil (registro y undo) | estados a-g |
| **C4** | D01 + D02 escritorio | como C1 |
| **C5** | D03 + D04 + D06 escritorio | como C2 |
| **C6** | D05 escritorio | como C3 |
| **C9** (opcional, R3) | remapear A→B en las filas en pantalla al llegar `redirected_from` | la fila A recibe el progreso de B sin releer |

Las piezas S2*, S3*, S11* y las I que mutan cumplen la regla M2 del §3.2.

**M24d-2 · artistas**

| pieza | qué | pruebas |
|---|---|---|
| **S9** | 0073 (columna, CHECK, índice) | batería completa |
| **S10a** | ~~una pieza~~ **troceada en S10a-1..5** (abajo, §5.1.3): el inventario de §4.7.2 la dejó con cinco rutas, un filtro, un dedup y un campo nuevo, y eso no cabe en un encargo | — |
| **S10a-1** | `resolve_live_artist_id(s)` en `catalog/artist_identity.py`, el sembrador compartido `tests/integration/seed_merged_artist.py` y la **ruta 1** (`GET /artists/{id}`) con sus **seis** reutilizaciones del id y el estreno de `redirected_from` | cadena A→B→C; ruta 1 da 200 con `id`=B y `redirected_from`=A; sin fusión no sale la clave; el cuerpo **no mezcla** A y B |
| **S10a-2** | rutas 2 y 3: `PUT` y `DELETE /me/library/artists?artist_id=` | `PUT` con id viejo sigue a B y no da 404; **`DELETE` con id viejo quita de verdad el follow de B** (hoy es un 204 que no quita nada) |
| **S10a-3** | rutas 4 y 5: contexto de artista en `POST /me/listens`, y `POST /me/radios` con `entry_kind="artist"` escribiendo **ya el id vivo** en `mix.entry_ref` | escucha con id viejo conserva el contexto de artista y cuenta para B; radio por artista con id viejo usa B |
| **S10a-4** | `routes/recently_played.py:183-197`: resolver **en lote y antes** del dedup por clave cruda | A y B no dan dos tarjetas del mismo artista, y la de A no desaparece |
| **S10a-5** | la línea `AND {alias}.merged_into_id IS NULL` en `artist_visible_sql`, el salto defensivo en `resolve_catalog_artists` y el comentario de `local_catalog_search.py:16` que 0073 dejó mintiendo | la prueba del filtro usa la **forma §52** del sembrador: con la forma post-merge seguiría verde con la línea borrada |
| **S10m** | medir si el rol del worker puede bloquear filas de `artist` (H6); lo hace el orquestador o una pieza de verificación antes de S10b. **Hecho** (§5.1.1), y decidió §5.1.2 | resultado medido en `melora_ci` |
| **S10b** | escritores de `primary_artist_id`, `track_artist`, refs y follow resuelven el artista vivo (§4.6), con el resolver **que bloquea**, hermano de `platform/live_track.py` | — |
| **S11a** | 0074: merge de artistas (§4.4) | sin unitarias |
| **S11b** | 0074: undo de artistas | sin unitarias |
| **S11c** | **reescrita el 2026-11-18 (D-374), tras medir el conserje.** La protección que pedía esta ficha no se hace: desalojar **no borra la fila ni toca `artist.artwork_id`**, el caso común se protege a través del superviviente, y la promoción a `persistent` es de un solo sentido. En su lugar, (a) el paso 9 registra la carátula copiada y la guarda del undo pasa a ser exacta (D-375), y (b) una prueba fija lo medido. Detalle en §4.7.2 | el undo deja intacto el puntero del absorbido con su carátula desalojada, y la guarda devuelve a B a NULL aunque la del absorbido haya cambiado |
| **I6** | una prueba por fila de §4.4; MBID distinto → rechazo; merge + undo idéntico; **cadena A→B, B→C deja A→C** (el resolver de S10a-1 sigue cadenas, así que el merge tiene que comprimirlas como hace 0071); y **reproducir la ruta 1 y las de follow contra la salida real de 0074**, porque hasta entonces las pruebas de S10a usan un sembrador que es una **suposición** sobre una función que no existía | — |
| **S12** | candidatos de artista (§5.3) + preview + rutas `artists` | mismo nombre y mismo MBID salen; dos MBID distintos no salen |
| **S13** | auditoría y registro con `kind=artist` | — |
| **I7** | integración de S12-S13 + batería completa | — |
| **C7** | pestaña Artists en 02/03/04 móvil | — |
| **C8** | ídem escritorio | — |
| **C10** | R5: el guardia de `catalog_artist_screen.dart:91` acepta `redirected_from == artistId` para que `/artist/A` abra la página en vivo | `/artist/A` muestra B |

#### 5.1.1 S10m medido (2026-11-17): el worker **no** puede bloquear filas de `artist`, y además no podrá leer la columna nueva

El plan de S10b daba por hecho que los dos roles podían bloquear filas de `artist`, igual que M24d-1 hace con
`track`. **No es así.** Medido en `melora_ci` **intentándolo**, no deduciéndolo del catálogo, y cada intento en su
propia transacción (un fallo aborta la transacción entera, así que reutilizarla haría que el segundo intento
fallara por culpa del primero):

| rol | `artist` | `track` |
|---|---|---|
| `melora_app` | bloquea (`FOR KEY SHARE` y `FOR UPDATE`) | bloquea |
| `melora_worker` | **no**, `42501 insufficient_privilege` | bloquea |

**La causa:** PostgreSQL exige `UPDATE` sobre **alguna columna** para bloquear filas, y sobre `artist` el único
`UPDATE` no-owner es `artwork_id` **para `melora_app`**. El worker sí lo tiene sobre `track` (0047), y de ahí que
ahí sí pueda. Es la misma dependencia que M24d-1 tiene del grant de 0039.

**Y el worker sí escribe artistas**, así que esto importa de verdad. Inventariado por código, no por `compose`:

- el **generador de mixes** corre en el worker sin interruptor (`worker/main.py` → `generation_loop` →
  `candidate_resolver` → `search_result_materialization`) e inserta en `artist`, `track_artist`,
  `artist_provider_ref` y `musicbrainz_lookup`;
- el **bucle de MusicBrainz** del worker inserta refs y actualiza `musicbrainz_lookup`.

Está declarado a propósito en `0047_mix_generation.py` citando ADR-0036 §15, así que **no es privilegio
sobrante**. Los demás escritores de artista (emparejamiento, drenador de lotes, importación de Spotify, loved,
álbumes, carátulas) corren en el `api`, comprobado siguiendo la cadena hasta `interfaces/http/app.py`.

##### Dos cosas que medí mal al principio, corregidas

1. Escribí que el worker tenía «INSERT sin SELECT» sobre `artist` y que «no puede leer lo que inserta». **Es
   falso.** `0046_lastfm_signals.py` le concede **SELECT por columnas** `(id, name_normalized)`. Lo medí con
   `information_schema.table_privileges`, que **no muestra los grants de columna**; hay que mirar
   `column_privileges`. La conclusión sobre el bloqueo no cambia —lo que falta es `UPDATE`—, pero el motivo que
   escribí sí.
2. Lo que sí es exacto es `track_artist`: el worker tiene INSERT y no SELECT, y 0047 lo dice en su comentario
   («mínimo privilegio»). Tampoco es un descuido.

##### La trampa que esto deja montada para S10b

El `SELECT` del worker sobre `artist` es **por columnas**, y `merged_into_id` la crea 0073 **después**. O sea que
un ayudante con la forma real del de pistas —`SELECT id, merged_into_id ... FOR KEY SHARE`— **seguiría fallando
con 42501 aunque se conceda el `UPDATE`**, ahora por la columna que no puede leer.

Y mi propia prueba de S10m **no lo habría detectado**: pide `SELECT id`, así que se pondría verde en cuanto
existiera el `UPDATE`. **Al repetirla tras 0073 hay que pedir las dos columnas**, que es la forma que el código
va a usar de verdad.

**Conclusión para S10b:** si se elige el mismo patrón de bloqueo que M24d-1, hacen falta **dos** concesiones al
worker sobre `artist`, no una: `UPDATE` de una columna (para poder bloquear) y `SELECT (merged_into_id)` (para
poder leer lo que el bloqueo devuelve). Van en 0073, que todavía solo vive en `melora_ci`.

##### §5.3(b) no tiene el agujero que parecía

El inventario señaló que la PK de `artist_provider_ref` es `(provider, external_id)`, así que **dos artistas no
pueden tener el mismo MBID** y el segundo se queda sin fila. Es cierto —medido— pero **§5.3(b) ya lo sabía y da
el rodeo**: el candidato sale de que A tenga la ref de MusicBrainz y B tenga un canal cuyo `musicbrainz_lookup`
resuelve al mismo MBID. No hay que rehacer §5.3; queda dicho aquí para que nadie lo reabra.

#### 5.1.2 S10b decidido (2026-11-17): bloqueo como en M24d-1, con dos permisos nuevos para el worker

Con lo de §5.1.1 encima de la mesa había tres salidas: **(a)** conceder al worker lo que le falta y usar el mismo
patrón de bloqueo que M24d-1, **(b)** un *advisory lock*, o **(c)** aceptar la carrera y resolver con un salto al
leer, como ya se hace con las refs en §4.7.

**Se elige (a).** Y lo que descarta (c) no es una preferencia de estilo, es un caso concreto:

> El bucle de MusicBrainz del worker lee quién es el dueño de un canal y luego inserta la ref `(musicbrainz, X)`
> sobre ese artista. Si entre lo uno y lo otro se fusiona A dentro de B, el merge se lleva la ref de A a B y el
> worker escribe **una ref de MBID nueva sobre A**. Al deshacer, el undo intenta devolverle a A la suya, y A
> pasaría a tener **dos**: `ux_artist_provider_ref_one_mbid` es único por `artist_id` donde
> `provider = 'musicbrainz'`. Resultado: el undo revienta y **la fusión se queda sin poder deshacerse**.

Es el mismo tipo de daño que en M24d-1 justificó bloquear: no es que se vea algo raro en pantalla, es que una
operación que prometemos reversible deja de serlo.

**Esto está razonado sobre el esquema y el código, no medido**, porque la función de merge de artistas (0074) aún
no existe. **I6 tiene que probarlo**: fusionar, escribir la ref sobre el absorbido simulando la carrera, deshacer
y exigir que el undo siga funcionando.

**(b)** se descarta por dos motivos: sería un segundo protocolo que la función definer de 0074 también tendría
que respetar, y nada parecido al guardián `test_private_track_writers_lock` lo vigilaría; además
`data/advisory_lock.py` fija `lock_timeout` sin reponerlo, que es exactamente el contagio que M24d-1 acaba de
arreglar en el ayudante de pistas.

**Lo que (a) cuesta**, y va en 0073 porque aún solo vive en `melora_ci`: `GRANT SELECT (merged_into_id)` y
`GRANT UPDATE (artwork_id)` sobre `artist` al rol del worker. El `UPDATE` **no** es porque el worker escriba
carátulas de artista: es que PostgreSQL exige `UPDATE` sobre alguna columna para dejar bloquear filas. Es la
misma dependencia que M24d-1 tiene del grant de 0039, y conviene que quede dicho para que nadie lo quite por
parecer sobrante. No se concede `UPDATE (merged_into_id)`: eso dejaría al worker redirigir artistas.

#### 5.1.3 S10a troceada en cinco (2026-11-17), y el sembrador que hace falta porque 0074 no existe

S10a se escribió como una línea de tabla cuando el inventario de artistas no estaba hecho. Hecho el inventario
(§4.7.2), la pieza son **cinco rutas, un filtro de visibilidad, un dedup y un campo nuevo que el proyecto no
tiene**. Eso es exactamente la forma de encargo que `.claude/rules/agent-boundaries.md` documenta como la que
agota el presupuesto sin informe, tres veces en M17 y otras tres en M18. Se trocea antes de encargar, no después.

**El orden de S10a-1..5 es de dependencia, no de importancia:** S10a-1 estrena el resolver, el sembrador y el
nombre del campo, y las cuatro siguientes los heredan. Si S10a-1 pone un nombre distinto de `redirected_from`, lo
arrastran las cuatro y además el cliente (C10).

##### El problema de orden que M24d-1 no tenía: aquí el merge llega **después**

En pistas, la función de merge (0071) se escribió **antes** que las piezas de ruta, así que las pruebas de ruta
podían fusionar de verdad. En artistas el orden es el inverso: 0074 es S11a, posterior a todo S10a. O sea que
**las pruebas de S10a tienen que sembrar a mano el estado post-fusión**, y esa siembra es una **suposición sobre
una función que todavía no está escrita**.

Dos consecuencias, y la segunda es la que evita una prueba vacua:

1. **El sembrador es compartido y vive en S10a-1** (`tests/integration/seed_merged_artist.py`), no uno por pieza.
   Cinco agentes inventando cinco siembras distintas darían cinco suposiciones distintas, y ninguna comprobada.
2. **Hacen falta dos formas, no una.** La **post-merge** (A redirigido *y* sus cuatro columnas de §4.4 ya
   reescritas, así que A se queda sin filas de `track_artist`) es la que usan las pruebas de ruta. Pero con esa
   forma, A **ya es invisible** por el hecho estructural de §4.7.2, así que la prueba del filtro de S10a-5
   **seguiría verde con la línea del filtro borrada**: no probaría nada. Esa prueba necesita la **forma §52** —
   redirigido pero conservando una fila de `track_artist` —, que es el único estado en que el filtro es el que
   decide.

Y la red de seguridad, apuntada en la fila de **I6**: reproducir la ruta 1 y las de follow **contra la salida real
de 0074** en cuanto exista. Hasta ese momento, lo verde de S10a dice que el código hace lo que yo creo que 0074
dejará, no que haga lo que 0074 deja.

##### Una duda que el troceado resolvió por el camino: cadena o un salto

El resolver de pistas **sigue cadenas** con tope de 20 saltos y detección de ciclo
(`acquisition/store.resolve_live_track_id`), aunque 0071 las comprime a uno; el techo está sólo para que un dato
corrupto no cuelgue la transacción. El de artistas se escribe igual, por simetría y porque es más barato que
razonar si un ciclo es imposible. Pero eso **añade una obligación a 0074**: comprimir las cadenas como hace 0071,
y una prueba que lo fije (añadida a I6, que no la listaba).

##### El filtro de visibilidad puede entrar en cualquier orden

Lo dudé y no se sostiene: de los ocho llamadores de `artist_visible_sql`, tres son validaciones de escritura, y un
A **correctamente** fusionado ya es invisible para ellas sin el filtro. O sea que la línea no cambia nada para
esas tres y no hay acoplamiento de orden con las rutas. Lo que sí hay que respetar es lo de §4.7.2: el salto se
resuelve **en el borde de la ruta**, no dentro de `listen_visibility`.

### 5.2 Criterios del banco (emulador contra el banco 8001; **nunca** en `melora`)

1. **Sembrar** en la base del banco: una copia de una pista existente con otro `video_id` (dos `track` iguales, una con
   audio) y otra pareja sin audio, como los casos de `melora` (inventario §7).
2. **Lista:** las dos parejas salen con «Same title · same artist · Δ 0:00». Un oyente no ve la fila y `curl` con su
   token a `/admin/catalog/duplicates` da `403`.
3. **Comparar:** la que tiene audio lo dice y viene preseleccionada (Q4, §5.3); ningún dato de cuentas en pantalla.
4. **Merge con datos de dos usuarios:** antes, el usuario 1 da like a A y a B; el 2 añade A dos veces a una playlist.
   Después, en base: un like en B con el `liked_at` más antiguo; los dos ítems en B con sus posiciones; A con
   `merged_into_id = B`. En pantalla del usuario 1: Liked con una sola entrada.
5. **Audio que pasa:** fusionar la que tiene audio **dentro** de la que no; B suena en el emulador.
6. **Id viejo:** con la app abierta en una cola que contiene A, tras el merge, reproducir A suena B.
7. **Job activo:** con una descarga de A en curso, el merge la cancela, y la confirmación lo avisó.
8. **Undo:** el registro muestra el merge. Undo deja las tablas como antes (misma consulta que en 4) y el par vuelve a la
   lista. Repetir Undo → «Undone».
9. **Undo bloqueado:** fusionar una tercera en B y luego intentar deshacer el primero → «later merge».
10. **Not a duplicate:** el par desaparece y no vuelve al refrescar; el «Undo» del aviso lo devuelve.
11. **Auditoría:** las acciones de §2.8 aparecen en la pantalla de auditoría de M24a sin usuarios ni recuentos.
12. **(M24d-2)** Guns N' Roses / Wind Rose sembrados como en `melora`: salen por «Same name»; tras el merge el artista
    vacío redirige y sus pistas quedan bajo el completo.

**No verificables en el banco** (solo en pruebas): las carreras de I3 y `merge.busy`.

### 5.3 Consultas de candidatos [PROPIO]

**Dos hechos medidos al implementar S6a (2026-11-14) que corrigen cosas que yo venía repitiendo en los
encargos, y que conviene no volver a equivocar:**

- **`insertar_pista` (`seed_playback.py:44`) crea un artista NUEVO en cada llamada.** Sus pistas comparten
  `title_normalized` y el **nombre** del artista, pero **no** el `primary_artist_id`, así que dos de ellas
  **no** forman un par de §5.3. Para sembrar candidatos hace falta un artista compartido explícito. Lo había
  dicho al revés en tres encargos.
- **No había lector reutilizable de `has_audio` tal como lo define §4.3.** `load_track_availability` cuenta
  cualquier asset disponible **sin exigir `is_primary`**, y `ON_YOUR_SERVER_CONDITION_SQL` tampoco; ninguno es
  §4.3. S6a escribe el predicado de §4.3 (el mismo de 0071), así que **hay dos definiciones de «tiene audio»
  en el sistema** y conviene saberlo antes de reutilizar la que no toca. Para `is_downloading` sí se reutiliza
  la constante de la cola de administración de M24c.

**Pistas.** Se reutilizan los umbrales de `matching/settings.py:46-48`: `exact_s = 3` para el aviso y `tolerated_s = 15`
para el corte.

```sql
SELECT a.id AS low_id, b.id AS high_id,
       abs(a.duration_ms_canonical - b.duration_ms_canonical) AS delta_ms
FROM track a JOIN track b
  ON a.id < b.id
 AND a.primary_artist_id = b.primary_artist_id
 AND a.title_normalized  = b.title_normalized
 AND a.version_type      = b.version_type
WHERE a.merged_into_id IS NULL AND b.merged_into_id IS NULL
  AND abs(a.duration_ms_canonical - b.duration_ms_canonical) <= :tolerated_ms
  AND (a.id, b.id) > (:cursor_low, :cursor_high)
  AND NOT EXISTS (SELECT 1 FROM catalog_duplicate_dismissal d
                  WHERE d.kind = 'track' AND d.low_id = a.id AND d.high_id = b.id)
ORDER BY a.id, b.id
LIMIT :limit
```

- **Exigir el mismo `version_type` estrecha D-363.2** (que habla de título, artista y duración). Motivo: no proponer
  directo frente a estudio (ADR-0001 §9; investigación, conclusión 4). Los dos casos medidos en `melora` son `original`
  los dos, así que salen igual.
- Un `variant_key` distinto **no** excluye; sale como aviso en 03.
- [A VERIFICAR] índice `(primary_artist_id, title_normalized)`. Con 587 pistas no hace falta; queda en «Revisar si».

**Artistas.**
- (a) Mismo `name_normalized`, los dos vivos.
- (b) Mismo MBID: A tiene `artist_provider_ref (musicbrainz, X)` y B tiene un canal `youtube_music` cuyo
  `musicbrainz_lookup.mbid = X` en estado resuelto (ADR-0025 §5). Es la forma en que «conviven» dos artistas con el
  mismo MBID, porque la PK de 0030 impide que el MBID tenga dos refs.
- Se excluyen los pares con dos MBID distintos.
- [A VERIFICAR] que el «conflicto contado» de ADR-0025 L90 no existe con otro nombre; si existe, es una fuente más.
- El nombre solo **propone** [D-363.2, D-206].

**Preselección (Q4, D-365).** Es el valor de `suggested_survivor_id` (§2.2).
- Pistas: la que tiene audio; si empatan, la más antigua.
- Artistas: la que tiene enlaces (MBID, YouTube Music) y más pistas; si empatan, la más antigua.

---

## 6. Riesgos

- **Dato privado en reposo** en `catalog_merge_moved_row`: aislado por grants (la app no lo ve) y borrado con la cuenta.
  Revisarlo en la auditoría de seguridad de M24d-1.
- **Función `SECURITY DEFINER` grande:** superficie privilegiada. Se mitiga con `search_path = pg_catalog, pg_temp` y
  todo calificado, validación del llamante por su auditoría, sin SQL dinámico, `EXECUTE` solo a `melora_app` y una
  revisión de seguridad específica.
- **Lectores olvidados:** un lector de historial que siga filtrando `IS NULL` hace desaparecer escuchas de A. Lo cubren
  S4b y su prueba de arquitectura.
- **Cliente instalado** con un `id` distinto del pedido: C0 hecha (tolera con R1-R5, §2.6).
- **Merge equivocado:** el undo LIFO lo cubre, salvo el job cancelado y lo que el usuario cambió después (Q1).
- **Presupuesto de turnos:** S2* y S3* son PL/pgSQL largo. Si una pieza no cabe, se parte otra vez por tablas.

---

## 7. Preguntas para el owner (solo producto)

> **Respondidas el 2026-11-13 (D-365): las cinco con la opción (a).** Q4 se amplía a artistas: se preselecciona la
> que tiene enlaces (MBID, YouTube Music) y más pistas, y si empatan, la más antigua.

**Q1 · Undo cuando el oyente cambió algo después del merge.** Por ejemplo: tras unir A en B, un usuario quita el like de
B, y luego el admin deshace.
- a) **Solo vuelve lo que sigue como lo dejó el merge**: su like no reaparece en ningún lado. *(recomendada: respeta lo
  último que hizo el usuario; MusicBrainz y Plex no documentan nada mejor)*
- b) Se restaura todo como estaba antes del merge, aunque reaparezca un like que el usuario quitó.

**Q2 · «Not a duplicate» reversible.**
- a) **Sí, con «Undo» en el aviso de 5 s y una sección «Dismissed» con «Restore».** *(recomendada: barato y coherente
  con un merge que se puede deshacer)*
- b) Solo el «Undo» del aviso; pasado eso, es definitivo.

**Q3 · Reautenticación antes de unir.**
- a) **No**, porque el merge se puede deshacer. *(recomendada; la reautenticación de M24b protegía un cambio sin vuelta
  atrás inmediata)*
- b) Sí, como al cambiar la retención de auditoría.

**Q4 · Cuál viene preseleccionada para quedarse.**
- a) **La que tiene audio; si empatan, la más antigua.** *(recomendada; en Plex sobrevive la primera seleccionada)*
- b) Siempre la más antigua.
- c) Ninguna: el admin tiene que elegir.

**Q5 · Unir dos que el sistema no propuso** (por ejemplo, títulos escritos de forma distinta).
- a) **No en M24d**; solo pares propuestos. *(recomendada: es el alcance de D-364.1)*
- b) Sí, con un buscador «Find duplicate» en la ficha.

---

## Anexo A · Borrador de ADR-0043 «Merge administrativo de pistas y artistas» (no aplicado)

**Contexto.** ADR-0001 §9 define el merge. ADR-0020 §2 acepta duplicados por `video_id` y deja a M24 el rol de la
corrección. ADR-0025 deja los conflictos de MBID esperando. D-363 y D-364 fijan alcance, detección, undo exacto,
privacidad, pantalla y audio.

**Decisiones.**

1. **Ids viejos: redirección por `merged_into_id`, sin `TrackAlias`.**
   - `merged_into_id` ya es el alias, como en MusicBrainz y en `artwork`.
   - Cadenas **comprimidas a un salto**, con `CHECK` contra sí misma e índice parcial.
   - Las rutas responden con la superviviente, `id` = B y `redirected_from` aditivo (C0: el cliente instalado lo
     tolera). `contains` conserva las claves pedidas y `/media/tickets` no redirige `asset_id`.
   - *Descartadas:* tabla `TrackAlias` (duplica `merged_into_id` sin un caso que la necesite); `404` para ids viejos
     (rompe colas, cachés y Liked del cliente instalado); cadenas de N saltos (hoy hay dos criterios en el código y
     coste en cada lectura).
2. **Escritura privilegiada por funciones `SECURITY DEFINER`** (`catalog_merge_tracks`, `catalog_merge_artists`,
   `catalog_undo_merge`). Son propiedad de `melora_owner`, con `search_path = pg_catalog, pg_temp` y todo calificado,
   `EXECUTE` solo para `melora_app` (nunca el worker), sin SQL dinámico. El permiso se comprueba en la ruta, que además
   genera el `merge_id` y escribe la auditoría antes de llamar; la función exige esa fila de su propia transacción, con
   actor de sesión, y toma de ella el actor (criterio A2/N1 de 0064). Valida dentro argumentos, existencia y estado bajo
   bloqueo; los errores de integridad salen con un SQLSTATE propio sin detalle. Plantilla: 0064 y 0050.
   - *Descartada (a): `UPDATE`/`DELETE` por columnas a `melora_app`* (patrón 0040:111). Harían falta en unas diez
     tablas, entre ellas `track.merged_into_id`, `track_asset`, `track_recording` (su `DELETE` se retiró a propósito,
     0011:254), `track_artist` y `artist_provider_ref` (nadie tiene `UPDATE`, 0030). Además ampliaría para siempre lo
     que cualquier ruta puede hacer sobre datos de **otros** usuarios, y la app tendría que leer el registro privado del
     undo.
   - *Descartada (b): rol de base propio con otra conexión.* Supone una segunda credencial y otro pool para una
     operación rara.
   - *Coste aceptado:* el PL/pgSQL se prueba contra `melora_ci`, no con pruebas unitarias, y cada arreglo tras aprobar
     es una migración nueva.
3. **Registro del merge.**
   - `catalog_merge` es catálogo, legible por la app, y basta para calcular `can_undo`.
   - `catalog_merge` no guarda el nombre del actor: se resuelve al leer.
   - `catalog_merge_moved_row` es dato privado: solo lo tocan las funciones, toda fila privada lleva `user_id` (derivado
     si la tabla no lo tiene), se borra en cascada con la cuenta, y la función la borra solo al deshacer el merge.
     Mientras el merge vive se conserva (riesgo aceptado, abajo).
   - El undo es exacto y **LIFO por superviviente**. Solo restaura las filas que siguen como las dejó el merge y no
     relanza las descargas canceladas.
4. **Reescribir o resolver al leer**, tabla por tabla (spec §4.2 y §4.4).
   - Enmienda ADR-0001 §9: el **historial (`listen`) no se reescribe**; se lee con un salto, como `artwork`
     (ADR-0007). `listen` sigue siendo solo inserción.
   - Cierra ADR-0014 L509: `mix_item` y `recommendation_item` se resuelven al leer y se sustituyen al regenerar.
   - El love de Last.fm se mueve con la regla de los likes.
5. **Audio: el mejor disponible** [D-364.2]. Las grabaciones se intercambian para que la de la superviviente
   corresponda a su audio.
6. **Metadatos y créditos:** los de la superviviente; solo se rellena su carátula si no tiene.
7. **Candidatos.**
   - Pista: mismo artista principal, título normalizado y `version_type`, con Δ de duración ≤ `tolerated_s`.
   - Artista: mismo nombre normalizado, o mismo MBID vía `musicbrainz_lookup`.
   - Los descartes son persistentes por par. Nunca hay merge automático (ADR-0020 §2, D-206).
8. **Concurrencia.** `FOR UPDATE` de las dos filas en orden de id, con `lock_timeout`, antes de cancelar el job. Orden
   global: `track`, después cuota y job. La cancelación se hace en el store con la conexión del merge y sus efectos salen
   tras el commit. Los escritores de referencias privadas (lista completa, con prueba de arquitectura) resuelven la
   entidad viva con `FOR KEY SHARE`.
   - **Dependencia:** bloquear filas exige `UPDATE` en alguna columna; `melora_app` lo tiene por `GRANT UPDATE
     (artwork_id)` de 0039. Una prueba de arquitectura falla si desaparece. El rol del worker se mide antes de S10b.
9. **Privacidad.** Ninguna ruta, auditoría ni UI expone usuarios ni recuentos [D-363.4].

**Enmiendas a insertar:**
- ADR-0001 §9: `TrackAlias` → `merged_into_id`; el historial se resuelve al leer.
- ADR-0024 L116: fusionada ⇒ superviviente.
- ADR-0020 L137: el rol queda decidido (funciones `SECURITY DEFINER`).
- ADR-0025 «Revisar si»: el merge de artistas está hecho; con MBID distinto no se une.
- ADR-0014 L509: cerrado.

**Consecuencias.**
- Positivas: un solo criterio de lectura; los datos de usuario no se pierden (que es justo lo que falla en Spotify);
  undo real.
- Negativas: lógica en PL/pgSQL; los ficheros de audio de A quedan sin uso hasta que exista la limpieza de
  `media.delete`; un job cancelado no vuelve con el undo.
- Aceptadas: el canal lateral débil de `merge.busy` (revela que alguien escribe sobre A o B en ese instante) y
  `is_downloading` en los candidatos, que el admin ya ve por M24c.
- Aceptada: la retención de `catalog_merge_moved_row` (dato privado en reposo) mientras el merge siga vivo, porque
  `later_merge` es un bloqueo temporal y borrarlas antes dejaría `can_undo = true` sin nada que restaurar (H7). Se puede
  atar a la retención de auditoría (M24b) si algún día molesta.

**Revisar si:** aparecen álbumes duplicados; el catálogo crece tanto que la consulta de candidatos necesita índice; se
añade la unión manual de pares no propuestos (Q5).

#### 5.1.4 Las puertas de S10a-1 y S10a-2 (2026-11-17)

`.claude/rules/milestone-gates.md` exige revisión y auditoría **sobre el árbol que se entrega**, y que lo escrito
después de una revisión vuelva a pasar por ella. Registro para que el cierre del milestone no tenga que
reconstruirlo:

| diff | revisión | auditoría | cierre |
|---|---|---|---|
| `bb51df03` (S10a-1) | **PASS**, 8 hallazgos, ninguno bloqueante | **PASS**, 3 observaciones y 1 sospecha, ninguna bloqueante | `bd5a8124` |
| `bb51df03..c553bb46` (S10a-2..5 + el cierre) | **PASS**, 6 no bloqueantes y 3 sospechas | **PASS**, 3 observaciones y 2 sospechas | `6cb89c54` |
| `6cb89c54` (el segundo cierre) | — | — | — |
| `6cb89c54..5ab926bc` (S10b, S11a, S11b, S11c, I6, S12, S13) — **56 commits, ~2000 líneas** | **A migración: PASS**, 1 hallazgo de código y 5 textos · **B servicios: PASS**, 3 observaciones y 1 sospecha · **C rutas: BLOCK**, 2 bloqueantes | **PASS**, 4 observaciones; dejó 3 comprobaciones de privilegios que **medí yo**: las 5 dieron `False` | `67d4ac77`, `faa5d233`, `169cf599` |
| `5ab926bc..6170d527` (los cinco commits de arreglo) | **PASS**, 1 comentario mintiendo y 4 observaciones | **PASS**, sin hallazgos | este commit |
| `6170d527..419059a3` (el cliente entero, S14 e I7) — **13 commits** | **A datos/estado: PASS**, 4 medidos y 2 sospechas · **B móvil: PASS**, 9 hallazgos y 4 sospechas · **C escritorio+servidor: PASS**, 2 nuevos | **PASS**, sin hallazgos de severidad media o alta; 3 notas | `d6e303a4` |
| `419059a3..d6e303a4` (los arreglos de las puertas) | **PASS**, 3 nuevos menores y 1 corrección a mi encargo | **PASS**, sin vulnerabilidades | este commit |

**Lo que las puertas del cliente encontraron y yo no:** dos textos que mentían (**los dos míos**), dos acciones que
se perdían al cambiar de pestaña, y la maqueta **06e**, que cubre el caso del `403` y yo había declarado
inexistente. Ninguna de las dos baterías podía ver nada de eso.

**Y lo que la re-revisión me corrigió:** dije «cinco commits de arreglo» y era **uno** —los había agrupado—. Da
igual para el resultado, pero un rango mal contado en un encargo es exactamente lo que hace que un revisor busque
donde no hay nada.

**Tres hallazgos nuevos quedaron anotados y no arreglados, y el motivo es el gate, no la pereza**
(`improvements.md` §63.12–§63.14): cada línea nueva obliga a otro ciclo completo de revisión y auditoría sobre el
árbol entregado, y una petición invisible, una barra que se reinicia y un radio que no se atenúa no lo valen.
Queda dicho para que la próxima vez se arreglen con el milestone abierto, no después.

**La revisión se partió en tres porque a los revisores les aplica «una pieza por encargo»**: un encargo que empieza
con «lee 2000 líneas» se queda sin turnos antes de pensar, y eso está medido desde M13. Las tres partes y la
auditoría corrieron **en paralelo**, que es gratis porque son read-only.

**Los dos bloqueantes eran míos, y del mismo tipo:** pedí que los textos de pistas quedaran idénticos y verifiqué
que **el mecanismo** existía en vez de comparar **el resultado** —quedaron agramaticales, «Alguno de los pistas no
existe»—; y dejé **una prueba roja en el árbol** después de que el agente de la vista previa me avisara por escrito
de que no había corrido ese fichero. La regla que sale: *un aviso de un agente sobre lo que no ha medido es una
tarea para mí, no una nota al pie.*

**Precisión sobre los textos**, que la re-revisión me acotó con razón: los **seis del manejador de fusionar** son
idénticos byte a byte a los de antes del milestone; los **dos del deshacer** sí cambiaron, a propósito, a
redacción neutra, porque ese camino sirve ya a los dos tipos. El cliente despacha por código de error y no por
texto, así que no rompe nada.

**S10a queda cerrada con las dos puertas sobre el árbol entregado**, que es lo que la regla pide. Se revisaron
**juntos** los cuatro commits posteriores a `bb51df03`, no uno por uno: son diffs pequeños y contiguos, y lo que
la regla exige es que lo revisado sea el árbol que se entrega.

El segundo cierre (`6cb89c54`) no lleva fila propia a propósito: son **logs y un docstring**, más dos pruebas
añadidas; no cambia ninguna respuesta ni ninguna consulta. Lo que sí hice yo sobre él, porque era justo el riesgo
que introducía, fue comprobar que **ningún** sitio del servidor construye el mensaje de `DatabaseUnavailableError`
con datos de usuario: los treinta y tantos que lo lanzan interpolan ids de **catálogo** o texto fijo. Si alguien
añade uno que interpole datos privados, ese registro empieza a filtrar.

**Lo que las dos puertas verificaron y no hay que volver a investigar:**

- Los **ocho** sitios que interpolan `artist_visible_sql`: paréntesis equilibrados, el fragmento envuelto entero
  (así que ningún `AND`/`OR` del llamador lo reagrupa), alias en ámbito y apuntando a `artist`, sin colisión con
  los alias internos, y ninguno es un `LEFT JOIN` que la condición convertiría en interno.
- Que la condición nueva es **estrictamente más restrictiva**: no puede destapar lo que D-150 oculta.
- Que los **cinco** sitios resuelven el salto **en el borde** y no dentro de las validaciones, y que la guarda y
  la escritura usan siempre el **mismo** id (así que una fusión concurrente no salta ninguna comprobación).
- Que no hay `KeyError` posible en los tres usos del resolver de lote: siembra el mapa con todos los ids pedidos.
- Que la fecha de la tarjeta fusionada la fija el `ORDER BY` del store, no una casualidad.
- Que el lote de ids del cliente está acotado (50 ítems) y el coste depende de la profundidad, no del número.
- Que la conversión de texto a uuid del historial no puede recibir un valor mal formado, y por **dos** motivos
  independientes: el tipo de la columna y el CHECK `ck_listen_context_coherence` de 0031.
- Que el guardián de la lista blanca **no se afloja**: exige igualdad exacta en los dos sentidos.

Los restos decididos y no tocados están en `docs/improvements.md` §53, §54 y §55.

**Lo que las dos puertas confirmaron y conviene no volver a investigar:**

- Los **seis** sitios de la ruta 1 usan el id resuelto, verificado leyendo el manejador completo y no sólo el
  diff. Todo lo por-usuario sigue colgando de `session.user_id`.
- **La visibilidad se comprueba sobre el id resuelto y es global, no por usuario**, así que la redirección **no
  puede sacar a un artista del filtro**: si el superviviente no es visible, el id del absorbido sigue dando 404.
- **`redirected_from` no filtra nada**: su valor es el id que el propio cliente envió.
- **Coste acotado**: 19 consultas de clave primaria en el peor caso, y un ciclo se corta en 2.

**La decisión de producto que salió de la auditoría** está en `docs/improvements.md` §54.5: el **oráculo de
existencia** —antes un id fusionado y uno inventado respondían lo mismo, 404, y ahora no— **se deja**, porque los
ids son `uuid4` (sólo se sondea lo que ya se tenía, y venía de una respuesta donde el artista era público) y lo
único que se filtra es que un administrador fusionó dos fichas, sin quién ni cuándo. Cerrarlo rompería §2.6 a
cambio de nada medible.

El resto de los restos, con su motivo, en `docs/improvements.md` §53 y §54.

#### 5.1.5 S10b troceada en tres (2026-11-17), con el inventario de escritores medido

Igual que S10a, la ficha de S10b era una línea escrita antes de tener el inventario. Medido ahora sobre `src/`
(literales `INSERT`/`UPDATE` sobre las columnas de artista que §4.4 reescribe), los escritores son:

| # | escritor | qué escribe | rol | de dónde saca el id |
|---|---|---|---|---|
| 1 | `worker/musicbrainz_resolution.py:269` | `artist_provider_ref` (MBID) | **worker** | lee el dueño del canal y luego inserta |
| 2 | `catalog/artist_identity.py:51` | `artist_provider_ref` (canal de YTM) | app | identidad recién resuelta |
| 3 | `catalog/search_result_materialization.py:61,74` | `track.primary_artist_id` y `track_artist` | app | identidad de artista |
| 4 | `catalog/album_import.py:52` | `album.primary_artist_id` | app | identidad de artista |
| 5 | `library/followed_artist_store.put_follow` | `followed_artist` | app | **ya resuelto en el borde** por S10a-2, pero **sin bloqueo** |
| — | `catalog/demo_seed.py:532,539,554` | las mismas columnas | propietario | siembra de demo, retirada en 2026-10-17 |

**El número 1 es el que justificó bloquear** (§5.1.2): su carrera no deja algo raro en pantalla, deja una fusión
que **ya no se puede deshacer**, porque el undo chocaría con `ux_artist_provider_ref_one_mbid`.

**Una asimetría con pistas que conviene decir antes de escribir el guardián:** en M24d-1 el guardián
(`tests/architecture/test_private_track_writers_lock.py`) protege tablas **privadas**, y el daño es un dato de
usuario que se queda sobre la pista muerta. Aquí las tablas son de **catálogo compartido**, y el daño es otro:
perder la reversibilidad (caso 1) o dejar un follow sobre un artista muerto (caso 5). El guardián se escribe
igual, pero su motivo escrito no puede copiarse del de pistas.

**El troceado**, en orden de dependencia:

| pieza | qué | por qué va sola |
|---|---|---|
| **S10b-1** | el ayudante que bloquea (`lock_live_artist_id(s)`, hermano de `platform/live_track.py`), sus pruebas, y el escritor **1** | el ayudante lo heredan las otras dos, y el caso 1 es el que motiva la pieza entera: conviene cerrarlo primero y no último |
| **S10b-2** | los escritores **2, 3, 4** y el **5** pasando del resolvedor sin bloqueo al que bloquea | son cuatro sitios del lado de la app, todos con la misma forma |
| **S10b-3** | el guardián de arquitectura de escritores de artista, con su motivo propio | necesita que los cinco estén ya convertidos, o nace rojo |

**Lo que S10b-1 tiene que respetar del ayudante de pistas, y que M24d-1 aprendió a base de romperlo:**

- `SET LOCAL lock_timeout` **dura toda la transacción**, no la sentencia. El de pistas lee el valor anterior en un
  CTE y lo repone después de tomar el bloqueo, porque si no, el tope de 2 s contagia a lo que el llamante haga
  luego — y hay un `FOR UPDATE` que espera **a propósito**. Reponer el GUC **no** suelta los bloqueos.
- El vencimiento (`55P03`) tiene que salir como un **subtipo propio** de `DatabaseUnavailableError`, no como un
  `DBAPIError` pelado: un error pelado es invisible para los `except` tipados y en M24d-1 tiró el turno de
  **todos** los usuarios por el tope de uno.
- `ORDER BY id` en el bloqueo del lote, para que dos lotes solapados no se abracen.
- Depende del `GRANT UPDATE (artwork_id)` de 0073 para el worker (PostgreSQL exige `UPDATE` sobre alguna columna
  para dejar bloquear filas). Ese grant **parece sobrante y no lo es**.

Y lo que **no** cabe en S10b: la prueba de la carrera del MBID con fusión y deshacer. Esa es de **I6**, porque
necesita 0074, y ya está apuntada ahí.

#### 5.1.6 S10b-1 deja un requisito a S11a: el ayudante espera a un `FOR UPDATE` que aún no existe

S10b-1 escribió `platform/live_artist.py` (`lock_live_artist_id(s)`, `ArtistsBusyError`), que lee con
`FOR KEY SHARE`. **El bloqueo solo sirve si el merge y el undo de artistas toman un `FOR UPDATE` explícito sobre
las dos filas**, como `catalog/track_merge.py:39` (`... WHERE id IN (:a, :b) ORDER BY id FOR UPDATE`).

El motivo es de PostgreSQL y conviene no descubrirlo en S11a: un `UPDATE artist SET merged_into_id = ...` pelado
toma `FOR NO KEY UPDATE`, que **no conflictúa con `FOR KEY SHARE`**. O sea que sin el `FOR UPDATE` explícito el
ayudante no espera a nada y la carrera del escritor 1 sigue abierta, con el agravante de que ahora *parece*
cerrada porque hay un bloqueo escrito.

Dos consecuencias, las dos para S11a/I6 y ninguna para S10b:

1. **S11a debe tomar `FOR UPDATE ... ORDER BY id` sobre los dos artistas**, y lo mismo S11b al deshacer. El
   `ORDER BY id` no es cosmético: fija el orden de bloqueo frente a los lotes del ayudante.
2. ~~**I6 tiene que probar que espera de verdad**~~ — **CERRADO el 2026-11-17, y no en I6.** Escrito el párrafo
   anterior quedaba claro que no hacía falta la 0074 para probarlo: basta **simular el merge** con una transacción
   que retenga `SELECT ... FOR UPDATE` sobre el artista. Está en
   `tests/integration/test_live_artist_lock_concurrency.py`, con el motor del propietario reteniendo y el del rol
   del worker esperando, y comprueba tres cosas: que **vence con `ArtistsBusyError`** tras esperar de verdad, que
   sin nadie reteniendo **no espera**, y que **`lock_timeout` vuelve a su valor anterior** tras bloquear.

   **Medido:** quitar `FOR KEY SHARE` de `_LOCK_ARTISTS` la pone roja con `DID NOT RAISE ArtistsBusyError`. O sea
   que el bloqueo **sí** es un bloqueo, que es lo que ninguna prueba demostraba hasta ahora: las tres de S10b-1
   siembran una fusión **ya terminada**, así que habrían seguido verdes con el ayudante reducido al resolvedor de
   lectura.

   La espera va **en un solo sentido a propósito** (A retiene y no pide nada más), porque el `deadlock_timeout`
   por defecto es 1 s y vencería antes que el `lock_timeout` de 2 s: una prueba mal montada daría `40P01` y
   fallaría por un motivo distinto del que pretende medir.

   **Lo que sigue siendo de I6** es la carrera completa MBID + fusión + deshacer, que sí necesita la 0074.

**Y un abrazo que S10b-1 evitó por los pelos**, anotado porque la forma volverá en S10b-2: la primera entrega
tomaba **dos bloqueos en llamadas separadas** (el dueño del canal, y luego el dueño del MBID para distinguir
`ALREADY_LINKED` de `CONFLICT`). Dos llamadas secuenciales dan orden arbitrario, y en la rama `CONFLICT` esos dos
artistas comparten un MBID, o sea que son exactamente la pareja que alguien va a fusionar: el merge retendría uno
y esperaría el otro mientras el worker hace lo contrario. Y habría salido como **40P01**, no como 55P03, porque el
`deadlock_timeout` por defecto (1 s) salta antes que el `lock_timeout` de 2 s — un `DBAPIError` pelado, la trampa
que el subtipo existe para evitar. Arreglado tomando **un solo lote** con los dos ids.

**Regla general que sale de ahí, para S10b-2:** un escritor que necesite dos artistas vivos los pide en **una
sola llamada al lote**, nunca en dos llamadas seguidas.

**Un matiz honesto sobre `ArtistsBusyError` en el escritor 1:** el bucle del worker captura `except Exception` y
reintenta con espera (`worker/musicbrainz_resolution.py:333`), así que el subtipo **no le cambia nada a él**. Es
correcto de todos modos porque lo heredan los cuatro escritores de la app de S10b-2, cuyas rutas ya responden 503
ante `DatabaseUnavailableError` (la rama que añadió S10a).

**Una condición que el arreglo introduce, medida y acotada:** subir la consulta de `mbid_owner` por encima del
`INSERT` cambia un caso concurrente. Antes se leía **después** del intento, así que si otro escritor insertaba el
mismo MBID en medio, se veía su dueño y salía `ALREADY_LINKED`; ahora se lee antes, se vería `None`, y saldría
`CONFLICT`. **Hoy es inalcanzable**, y por una razón que conviene escribir en vez de confiar en ella: las
referencias de MBID las escribe **solo** el worker de MusicBrainz, que es consumidor único por el cerrojo
consultivo (`try_acquire_musicbrainz_consumer_lock`, `musicbrainz_resolution.py:160`). El escritor 2
(`catalog/artist_identity.py`) escribe referencias de canal de YTM, no de MBID.

Si algún día aparece un segundo escritor de referencias de MBID, esa distinción vuelve a ser una carrera. La
consecuencia sería pequeña —`CONFLICT` solo alimenta dos contadores y una línea de registro
(`musicbrainz_resolution.py:350-355`), no aparta ni pone en cuarentena nada—, pero es el mismo patrón que la
invisibilidad del artista absorbido antes de S10a-5: **una propiedad que se cumple por cómo está montado el
sistema hoy, no por una invariante escrita**.

#### 5.1.7 El troceado de S10b-2 cambia al medir de dónde sale el id (2026-11-17)

La ficha de §5.1.5 decía «los escritores 2, 3, 4 y el 5, cuatro sitios con la misma forma». Medido antes de
encargarlo, **no son cuatro sitios y no tienen la misma forma**:

- `catalog/search_result_materialization.py` y `catalog/album_import.py` (los escritores 3 y 4) **no sacan el id
  de artista por su cuenta**: los dos llaman a `resolve_artist_for_insert` (`catalog/artist_identity.py:70`). O
  sea que el bloqueo puesto **dentro** de esa función los cubre a los dos sin tocarlos.
- En cambio el escritor 2 tiene **dos** caminos, no uno: `resolve_artist_for_insert`, y el de
  `record_youtube_music_ref_if_absent` -> `record_ref_for_artist`, que saca el id de un
  `SELECT track.primary_artist_id` y recibe el `artist_id` desde fuera.

El troceado real queda así:

| pieza | qué |
|---|---|
| **S10b-2a** | `catalog/artist_identity.py`: los dos caminos bajo bloqueo, y sus pruebas unitarias. Cubre de paso a los escritores 3 y 4 |
| **S10b-2b** | el escritor 5 (`library/followed_artist_store.put_follow`), que ya resuelve en el borde desde S10a-2 pero **sin bloqueo** |
| **S10b-2c** | las pruebas de integración de los dos anteriores |

**Un matiz de diseño que el encargo deja decidir y no impone:** el camino del artista **nuevo** no corre la
carrera (una fila recién insertada no puede estar ya fusionada), así que bloquear ahí es simetría, no necesidad.

**Y una comprobación que puede invalidar la pieza entera si sale mal:** el bloqueo solo sirve si el llamante
escribe en la **misma transacción** en que resuelve. Si `search_result_materialization` o `album_import`
resolvieran en una transacción y escribieran en otra, el bloqueo dentro de `resolve_artist_for_insert` no
protegería nada en esos dos caminos. El encargo pide comprobarlo y **informarlo**, no arreglarlo: sería otra
pieza, y conviene saberlo antes de dar S10b por cerrada.

#### 5.1.8 Las dos puertas de S10b, y la regla general que resultó no ser general (2026-11-17)

Revisión: **BLOCK**. Auditoría: **PASS sin bloqueantes**. Los dos informes midieron en vez de deducir, y entre
los dos encontraron seis cosas que las piezas no vieron. Lo que sigue es lo decidido.

##### El bloqueante: una sexta ruta escritora, y por qué se escapó

`interfaces/http/follow_identity.unfollow_external_identity` (desde `routes/external_library.py:397`) resolvía con
`resolve_catalog_artists` —el resolvedor de **lectura**— y borraba de `followed_artist` en la misma transacción.
Si un merge movía la fila entre resolver y borrar, el «dejar de seguir» de la biblioteca externa **no borraba nada
y respondía 204**: dato privado, fallo silencioso.

**La causa no fue falta de búsqueda, fue la búsqueda equivocada, y estaba avisada.** `improvements.md` §56.2 dice,
escrito dos piezas antes, que medir literales de escritura encuentra **escritores** y no **llamadores**. Al
encargar S10b-2b pedí «busca si hay algún otro sitio que **escriba** en `followed_artist`», que es otra vez la
pregunta de los literales; el agente respondió correctamente que no hay ninguno, porque todos los literales están
en `library/followed_artist_store.py`. La pregunta que faltaba era por los **llamadores** de ese store.

Y hay un agravante que conviene no perder: **el guardián de arquitectura documentaba una protección que no
existía.** Su motivo para `followed_artist_store.py` decía que el id «lo resuelve y bloquea la ruta
`routes/library.py`», y había dos rutas. La cuenta de escrituras no cambiaba, así que el guardián seguía verde.
De ahí sale una limitación estructural que ahora está escrita en su propio docstring: **cuenta escrituras por
fichero, así que un llamador nuevo de un store ya permitido es invisible para él**, y el motivo de la lista hay
que releerlo, no sólo contar.

##### La regla de «un solo lote» no es general: los importadores no pueden cumplirla

§5.1.6 dejó escrito que «un escritor que necesite dos artistas vivos los pide en una sola llamada al lote». La
revisión midió que **`catalog/album_import.py` la incumple**, y no por descuido: `_write` resuelve el artista del
álbum y después, en la misma transacción, `track_for_position` -> `_insert_track` ->
`resolve_artist_for_insert` toma **otro bloqueo por cada pista**. Lo mismo en `album_refresh_apply.py`. Un
importador **no conoce su conjunto de artistas de antemano**, así que no puede pedirlos en un lote.

**Decisión:** la regla se queda, pero acotada a lo que de verdad cubre, y se añade la salida para lo demás.

1. **Vale para un escritor que, dentro de una función, necesita dos artistas concretos.** Ése es el caso del
   MBID, y ahí el lote único es obligatorio.
2. **No vale para los importadores**, que resuelven artistas a medida que recorren un plan. Para ellos el orden de
   bloqueo es el del plan, arbitrario respecto al id.
3. **Por tanto S11a tiene que tolerar `40P01`**, con un reintento acotado, y no suponer que el único vencimiento
   posible es `55P03`. Esto es un **requisito nuevo de S11a** que sale de aquí, y es del mismo tipo que el que ya
   tenía (`FOR UPDATE ... ORDER BY id` explícito): sin él, un abrazo con un importador sale como `DBAPIError`
   pelado, que es la trampa que el subtipo existe para evitar.

Escribo esto ahora y no después porque el proyecto ya se reprocha el patrón contrario —arreglarlo y escribirlo
luego—, y porque hoy el defecto es **latente**: el merge de artistas no existe, así que no hay con quién
abrazarse.

##### Dos refuerzos que la auditoría añade al requisito de S11a

- **El tope de espera es por nivel de salto, no total.** El `lock_timeout` de 2 s se aplica a cada adquisición, y
  el bucle emite hasta 21 sentencias: con cadenas largas y un merge en vuelo en cada nivel, una petición podría
  retener su conexión unos 42 s (el motor de `api` no pone `statement_timeout`). Hoy no es alcanzable —no hay
  cadenas largas y ningún `FOR UPDATE` sobre `artist`—, y 0074 comprimirá las cadenas a un salto. Queda dicho en
  el docstring del ayudante en vez de añadir un plazo total, que sería código para un caso que 0074 elimina.
- **Y el aviso más valioso de las dos puertas:** la prueba de concurrencia usa un `FOR UPDATE` **explícito**, así
  que el día que S11a se escriba con un `UPDATE artist SET merged_into_id` pelado, **la prueba seguirá verde y la
  protección de S10b será nula**, porque `FOR NO KEY UPDATE` no choca con `FOR KEY SHARE`. O sea que la prueba que
  demuestra que el bloqueo bloquea **no** demostrará que protege contra el merge real. Eso lo tiene que probar I6
  contra la ruta real del merge.

##### Para I6, dos casos nuevos medidos por las puertas

- **Un follow puede quedar huérfano sobre el absorbido.** El borrado sólo borra la fila del id vivo, así que una
  fila escrita antes del merge y no reescrita por él no se podría borrar por ninguna ruta, y el `PUT` crearía una
  segunda fila en el superviviente. Depende de que el merge reescriba `followed_artist.artist_id` (§4.4): I6 debe
  **afirmarlo contra la salida real de 0074**, no suponerlo.
- **El ciclo de `merged_into_id` está CONFIRMADO posible, ya no es sospecha.** La auditoría midió que un `INSERT`
  multifila con X->Y e Y->X **se acepta**: la FK se comprueba al final de la sentencia y
  `ck_artist_not_merged_into_self` sólo prohíbe el autociclo. Su efecto, también medido, es benigno: el ayudante
  lanza a los 21 saltos en 0,032 s, sale como 503 genérico y al registro como texto fijo. **No es vector de
  agotamiento.** Pero conviene que 0074 no lo empeore.

##### La revisión acertó el defecto y falló la red: una prueba secuencial no lo habría cazado

La revisión propuso cubrir el bloqueante con «una prueba de integración sobre los escritores de
`followed_artist`». **Eso es falso, medido:** `catalog/artist_identity.resolve_catalog_artists` **ya** resolvía al
artista vivo antes del arreglo (lo añadió S10a-1, y su comentario lo dice: el id sale al cliente). O sea que
secuencialmente el borrado **siempre tocó la fila correcta**, y una prueba de integración secuencial habría
estado **verde con el defecto puesto**.

Lo que distingue «resolver» de «resolver con bloqueo» es **sólo la concurrencia**. Así que la red que faltaba es
una prueba de dos conexiones sobre el camino del borrado, con la mutación de referencia siendo el defecto
original: quitar el bloqueo de `unfollow_catalog_identity`.

**Y la moraleja, que vale más que el caso:** encargar la red equivocada es peor que no encargar ninguna, porque
el resultado **parece cobertura**. Un informe de revisión puede acertar el defecto y errar el remedio, y el
remedio es la parte que se queda en el árbol. Conviene comprobar que la prueba propuesta se pondría roja con el
defecto puesto **antes** de encargarla, que es exactamente la condición de entrega que el proyecto ya exige a los
agentes: *tu prueba no vale si no la has visto ponerse roja*. Esa condición también se aplica a quien decide qué
prueba pedir.

#### 5.1.9 S10b cerrada: las puertas, el re-cierre, y las dos puertas del re-cierre

| qué | resultado |
|---|---|
| revisión de `bb734f6f..e2091dc3` | **BLOCK** — una sexta ruta escritora sin bloqueo |
| auditoría del mismo diff | **PASS** sin bloqueantes, con hallazgos |
| re-revisión de `e2091dc3..af22f320` | **PASS** — el guardián promete más de lo que caza |
| re-auditoría del mismo diff | **PASS** — el guardián estrecha §52, no lo cierra |

Las cuatro midieron en vez de deducir, y eso es lo que las hizo útiles: el bloqueante salió de leer **llamadores**
y no literales, y la ceguera del guardián de **ejecutar su propio escáner** contra formas sintéticas.

**Lo que el re-cierre dejó hecho:** el regex de las **dos** reglas admite alias, `AS`, `ONLY`, esquema y tabla
entrecomillada; un `INSERT` sin lista de columnas cuenta; el escáner recorre `scripts/` y `tools/`; el docstring
**declara sus límites** y ya no afirma que ningún `INSERT` escriba la columna; y las dos pruebas que esperan
llevan plazo duro, para que una regresión del tope **falle** en vez de colgar la batería.

**Lo que queda abierto, con decisión escrita:** §52 (el grant por columnas, aplazado), §53 (los cinco
resolvedores con tres techos), §56.1 (la guarda de nombre), §56.4 (la rama `winner`), §56.5 y §56.6 (dos hechos
del entorno de pruebas sin documentar).

**Y los tres requisitos que S10b le impone a S11a**, los tres medidos y ninguno obvio:

1. El merge y el undo deben tomar `FOR UPDATE ... ORDER BY id` **explícito**. Un `UPDATE` pelado toma
   `FOR NO KEY UPDATE`, que **no choca** con `FOR KEY SHARE`, así que la protección de S10b sería nula —y la
   prueba de concurrencia **seguiría verde**, porque usa un `FOR UPDATE` explícito.
2. Debe **tolerar `40P01`** con reintento acotado, porque los importadores toman varios bloqueos en llamadas
   separadas y no pueden evitarlo.
3. Si 0074 escribe `merged_into_id` desde **funciones SQL de migración** —como hizo la de pistas—, el guardián
   **no verá nunca al escritor real** y su anotación no existirá. Hay que decidir entonces si la regla debe mirar
   también las funciones SQL o si basta documentarlo.

#### 5.1.10 Lo medido antes de trocear S11a (2026-11-17), y el hueco que encontró en M24d-1

La batería completa con S10b dentro: **3063 pasadas, 1 saltada, exit 0**, 2 h 07 min.

Antes de partir S11a medí el esquema, porque partir sin medir es lo que salió mal en §5.1.7. Las cuatro
mediciones, todas en el código:

1. **El esquema ya admite artistas y S11a no lleva ningún `ALTER`** — pero el dato hay que leerlo en **0073, no
   en 0070**, y por poco lo leo mal. 0070 define `_MERGE_KINDS = ("track", "artist")` y mete en `_MOVED_TABLES`
   las cinco tablas satélite (`artist_provider_ref`, `followed_artist`, `track`, `album`, `track_artist`), pero
   **no `artist`**, que es la tabla donde el merge escribe los dos pasos propios (comprimir la cadena y la
   carátula). Leyendo solo 0070 concluí que faltaba un `ALTER`: **0073 ya recreó el CHECK con `artist` dentro**
   (`_MOVED_TABLES` y `_PREVIOUS_MOVED_TABLES`, líneas 42-65). O sea que `_MOVED_TABLES` **se redefine en cada
   migración que lo toca**, y la de más abajo cuenta la historia, no el estado. `followed_artist` sí está además
   en `_PRIVATE_MOVED_TABLES`, luego su fila de diario **exige** `user_id` por el CHECK H3; `artist` no está,
   luego las suyas van con `user_id` NULL. `absorbed_id`/`survivor_id` son `uuid` sin FK a `track`, así que valen tal cual.
   Dos columnas obligan a un valor en el merge de artistas aunque no signifiquen nada ahí: `audio_outcome` es
   NOT NULL con CHECK, luego `'none'`, y `download_cancelled` es NOT NULL, luego `false`.
2. **0072 está cableada a `kind = 'track'`** en dos sitios (el `WHERE m.kind = 'track'` y el del `later_merge`),
   y exige la auditoría `catalog.track.merge_undone`. No es un descuido: §3.3 ya dice que S11b la **reemplaza**.
   Consecuencia útil para I6: hasta S11b, deshacer un merge de artista responde `P0M10` «no existe», que es el
   comportamiento correcto mientras el undo de artistas no exista.
3. **El guardián excluye `migrations/` con motivo escrito**, así que 0074 **no** pondrá roja la batería de
   arquitectura. Eso cierra el requisito 3 de arriba por la vía de documentarlo: la ceguera está declarada en el
   docstring del guardián, no descubierta en S11a.
4. **El requisito 2 ya está cumplido en el lado del merge, y no estaba en el del escritor.** `track_merge.py`
   trata `40P01` igual que `55P03` (`is_busy`, con el comentario que dice que el orden `app_user` → `track` de la
   ruta es el opuesto al de los escritores), y la ruta lo responde como `merge.busy`. S12/S13 reutilizan esa
   maquinaria para artistas, luego ahí no hay nada que inventar.

**El hueco: `live_track.py` y `live_artist.py` solo traducen `55P03`.** Los dos ayudantes capturan `DBAPIError`
y preguntan `is_lock_timeout`, que es estrictamente `55P03` (medido en `advisory_lock.py:127-129`). Un `40P01`
sale **pelado**, y un `DBAPIError` pelado no lo coge ningún `except` tipado: cae en
`_handle_unexpected_exception` y la ruta responde **500**, no 503. `is_deadlock_detected` ya existe, y
`bulk_service.py:286` ya tiene el precedente de reintento con jitter — pero **en el dueño de la transacción**,
que es el único sitio donde puede estar: un `40P01` aborta la transacción, así que el ayudante no puede
reintentar, solo traducir.

Esto **no es un riesgo futuro de artistas: es alcanzable hoy en pistas**, porque 0071 existe y la ruta del merge
reconoce por escrito que su orden de bloqueo es el opuesto. Es estrecho (hace falta un ciclo, no basta la
espera, que sí sale como `55P03`), pero el resultado es un 500 donde el contrato dice 503. Sale como pieza
aparte y **antes** de 0074, que es lo que lo vuelve frecuente en artistas.

#### 5.1.11 S10c y S11a troceada en tres

| pieza | qué | criterio |
|---|---|---|
| **S10c** | traducir `40P01` en los **dos** ayudantes (`live_track.py`, `live_artist.py`) al error ocupado que las rutas ya responden 503, con mensaje propio distinto del vencimiento | unitarias con `sqlstate="40P01"` fabricado, como las de `55P03`; un `XX000` sigue saliendo pelado |
| **S11a-1** | 0074: el esqueleto de `catalog_merge_artists` — argumentos, **`FOR UPDATE ... ORDER BY id` explícito** sobre los dos artistas, H2 de auditoría, `stale`, **el rechazo por MBID distinto**, la fila de `catalog_merge` (`audio_outcome='none'`, `download_cancelled=false`), la compresión de cadenas, `merged_into_id = B` y la carátula | sin unitarias; su prueba la escribe la pieza siguiente |
| **S11a-1t** | la prueba que discrimina el requisito 1: `catalog_merge_artists` abierta en una conexión y `lock_live_artist_id` en otra **tiene que** lanzar `ArtistsBusyError`. **Mutación de entrega: quitar el `FOR UPDATE` de 0074 y verla roja** | — (la batería completa se mueve al final de S11a-3; ver abajo) |
| **S11a-2** | las tablas privadas: `followed_artist` con la regla de likes (`followed_at = LEAST`) y su diario **con `user_id`** | — |
| **S11a-3** | las compartidas: `track.primary_artist_id`, `album.primary_artist_id`, `track_artist` (colisión `(track, B, role)` → se borra la de A) y `artist_provider_ref` | — |
| **S11b** | el undo, reemplazando `catalog_undo_merge` para despachar por `kind` | + batería completa |

**La maquinaria para llamar a la función ya existe y S11a-1t no la inventa** (medido el 2026-11-18, para que el
encargo la reciba y no la busque): `tests/integration/test_catalog_merge_tracks_skeleton.py` tiene el *fixture*
`actor` (usuario + sesión, y la limpieza), `_write_audit` (la fila que exige H2), `_merge`, `_assert_fails` y
`_sqlstate`. La red de artistas que ya existe,
`tests/integration/test_live_artist_lock_concurrency.py`, **simula** el merge con un `FOR UPDATE` escrito a mano,
y eso es exactamente lo que S11a-1t sustituye por la llamada **real** a `catalog_merge_artists`.

Dos detalles que esa sustitución obliga a cambiar y que no son evidentes:

- `_merge` usa `engine.begin()` como contexto, que **confirma al salir**. La prueba de concurrencia necesita la
  transacción del merge **abierta** mientras la otra conexión llama al ayudante, así que hay que abrirla a mano
  (auditoría, llamada, **sin confirmar**) y cerrarla con `rollback` en un `finally`.
- La función es `SECURITY DEFINER` con `GRANT EXECUTE` al rol de la **app**, luego la conexión que retiene es la
  del motor de la app; la que espera sigue siendo la del **worker**, que puede tomar `FOR KEY SHARE` sobre
  `artist` por los grants de 0073.

**S11a-1t medida por mí (2026-11-18), y la mutación demuestra algo más limpio de lo que esperaba.** Mutando
**solo la función de `melora_ci`** (`CREATE OR REPLACE` sin el `FOR UPDATE`, nunca el fichero, para no poder
dejar el árbol mutado):

| prueba | con 0074 sano | sin el `FOR UPDATE` |
|---|---|---|
| `test_catalog_merge_artists_lock.py` (nueva, llama a la función **real**) | 3 pasadas | **1 roja** |
| `test_live_artist_lock_concurrency.py` (la vieja, **simula** el merge) | 3 pasadas | **3 pasadas** |

Esa segunda fila es la lección de §5.1.9 **medida en vez de razonada**: con la protección del merge quitada, la
red que parecía cubrirla sigue entera en verde. Una prueba que simula lo que quiere vigilar no vigila nada, y
desde fuera es indistinguible de una que sí.

**Cadencia de la batería completa, revisada el 2026-11-18.** La tabla decía «+ batería completa» en S11a-1t;
la muevo al **final de S11a-3**. Motivo: 0074 solo añade una función que todavía nadie llama, así que la medida
ancha de ayer (3063 con 0073) sigue siendo la línea base buena, y dos horas aquí bloquean S11a-2 y S11a-3 sin
comprar información. Es la misma decisión que tomé en 0071 («tras I1a y otra vez tras S2d, no tras cada S2*»).
Lo que sí corrí: `unit`+`architecture` completas y un subconjunto de integración con el arranque del owner, el
esqueleto de pistas, las dos de concurrencia y los grants por columna.

#### 5.1.12 Dos cosas medidas al revisar S11a-2, las dos para S11b

1. **El undo rompe a propósito ante una `table_name` sin rama, así que S11b tiene trabajo obligatorio que no es
   «despachar por `kind`».** Medido en `0072_catalog_undo_merge.py:183` y su docstring: el `CASE` del diario va
   **sin `ELSE`**, y cualquier `table_name` sin rama levanta `case_not_found`. Y el orden del diario es
   `ORDER BY r.seq DESC` (línea 188), que es lo que el comentario del paso 10 afirma: comprobado, no supuesto.

   **Corrección del 2026-11-18, al leer el diff de S11a-3: escribí «las dos ramas» y son muchas más.** Lo dije
   con 0074 a medias, contando los nombres que había visto. Medidas las ramas que 0072 tiene (`track`,
   `playlist_item`, `lastfm_loved_item`, `match_resolution`, `track_like`, `lastfm_love_queue`,
   `lastfm_love_sent`, `album_track`, `mix_candidate_resolution`, `track_asset`, `track_recording`) contra los
   nombres que 0074 escribe, a S11b le faltan **cinco ramas nuevas** — `artist`, `followed_artist`, `album`,
   `track_artist`, `artist_provider_ref` — **y una sexta cosa que no se ve contando tablas**: la rama de `track`
   **sí existe**, pero solo entiende las formas de `before` con `merged_into_id` o `artwork_id`, y 0074 le añade
   `primary_artist_id`. Esa caería en su `ELSE`, que levanta «forma de before desconocida para track». O sea que
   buscar las tablas que faltan **no encuentra** ese caso: hay que mirar también las formas dentro de las ramas
   que ya hay. Es la misma trampa que §56.2 (buscar literales encuentra escritores, no llamadores) con otro
   disfraz, y es la tercera vez este milestone.

   **Consecuencia de planificación: S11b no es una pieza.** Son cinco ramas, una forma nueva en una rama
   existente, el despacho por `kind`, la puerta del `later_merge` para `kind = 'artist'` y el nombre de auditoría
   `catalog.artist.merge_undone`. Hay que trocearla antes de encargarla, y contar **formas de `before`**, no
   tablas.

   Lo que **sí** salió bien de la convención: 0074 escribe `row_key` con el id del **superviviente** para las
   filas `updated` cuyo id movido forma parte de la clave, y la fila entera en `before` para las `deleted`. Es
   exactamente lo que espera la rama de `album_track` del undo (`0072:370-389`, con su
   `jsonb_populate_record`), así que las formas nuevas son estructuralmente compatibles con el undo que falta.
2. **El empate de `followed_at` no está probado, y es el caso interesante del paso 10 precisamente por lo que
   **no** escribe.** Si A y B tienen la misma fecha, el `LEAST` deja el valor igual y la condición
   `r.followed_at < existing.followed_at` **omite la fila `updated`** del diario. El comportamiento es correcto
   —no hay nada que reponer— pero significa que el undo tiene que ser correcto para una forma de diario con
   `deleted` y **sin** `updated`. Lo apuntó el propio agente como límite de sus datos (fechas a 30 días), y su
   sitio natural es la pieza del undo, no esta. Anotado en `docs/improvements.md` §57.

**La forma de salida de 0074, decidida (2026-11-18): `RETURNS TABLE (merge_id uuid)`, una sola columna.** 0071
devuelve tres (`merge_id`, `audio_outcome`, `download_cancelled`) porque ahí las tres se calculan. En artistas las
otras dos serían **constantes sin significado**, y devolver una constante invita a que la ruta la lea y la enseñe;
el registro ya guarda `audio_outcome = 'none'` en `catalog_merge` para quien lo necesite. No hay uniformidad que
conservar, porque la ruta de artistas es código nuevo de S12/S13 y no comparte el lector de filas con la de
pistas.

**Y un detalle para las piezas de prueba:** 0074 define sus `SQLSTATE` como constantes de módulo, igual que 0071.
En 0071 **nunca se usaron** (su SQL lleva los literales), pero 0064 sí las interpola y
`tests/integration/test_delete_user_account_function.py:29` las **importa** en vez de repetir el código. Las
pruebas de artistas deben importar `SQLSTATE_MBID_CONFLICT` del módulo de la migración en vez de escribir
`"P0M11"` a mano, que es lo que convierte esas constantes en algo útil por primera vez.

**Por qué el rechazo por MBID va en S11a-1 y no en S11a-3** (donde lo ponía §4.4 por tabla): es una
precondición que rechaza **antes de escribir nada**, como `stale`, y fija el `SQLSTATE` que la ruta traducirá.
Dejarlo con su tabla lo convertiría en una comprobación a mitad de la escritura.

**`SQLSTATE` del rechazo por MBID: `P0M11`, nuevo.** Medido: los códigos vivos son `P0M01`, `P0M02`, `P0M03`,
`P0M10`, `P0M20`, `P0M21` y `P0M23`, y §3.2 dice por escrito que `P0M22` **no** se añade porque se solapaba con
*stale*. El agrupamiento existente es `0x` dominio del undo, `1x` estado bajo bloqueo, `2x` protocolo e
integridad; el conflicto de MBID es una precondición comprobada **bajo bloqueo**, así que le toca la decena del
`10`. La ruta lo traducirá a `409 merge.mbid_conflict` (§3.2 línea 181) en S12/S13, y hay que **añadir la fila a
la tabla de §3.2** cuando esa pieza lo mapee.

**Y el rechazo es más simple de lo que §4.4 insinúa, medido en 0030:88.** La PK de `artist_provider_ref` es
`(provider, external_id)`, así que un MBID pertenece a **un solo** artista por construcción; el índice parcial
`ux_artist_provider_ref_one_mbid` es sobre `(artist_id) WHERE provider = 'musicbrainz'`. De las dos cosas sale
que «los dos tienen MBID» implica **siempre** que son distintos: el caso «el mismo MBID en los dos» no existe.
La condición de rechazo es, entonces, *A tiene fila `musicbrainz` y B también*, sin comparar valores.

**Un privilegio que solo funciona por ser `SECURITY DEFINER`.** `artist_provider_ref` tiene
`GRANT SELECT, INSERT` y **nadie** tiene `UPDATE` ni `DELETE` (0030:92, con el motivo escrito en su docstring).
El merge necesita `UPDATE artist_id`, y puede porque la función es `SECURITY DEFINER` como la de pistas. Queda
dicho para que nadie «arregle» el grant ni mueva ese paso fuera de la función.

**Un orden de bloqueo que §4.5 no contempla.** El orden global de §4.5 es `track` → cuota → job, y no tiene
hueco para `artist`. El merge de artistas es la primera transacción que sostiene `artist FOR UPDATE` y **después**
escribe filas de `track` (el `UPDATE ... primary_artist_id`), que las toma en orden de recorrido y no de id.
Frente a un merge de pistas concurrente eso es un `40P01` posible; se acepta y se anota, porque las dos rutas lo
responden como «ocupado, reintenta», y se decide en S11a-3, que es la que escribe ese `UPDATE`.

### §5.1.13 El troceo de S11b, contando formas de `before` (2026-11-18)

La batería completa tras S11a-3 dio **`3074 passed, 1 skipped`** (2 h 15 min, exit 0). El baseline con 0073 era
3063/1 y las tres piezas añadieron 3 + 5 + 3 = 11 pruebas: **3063 + 11 = 3074 exacto**, o sea que no hay
regresión *y* no se perdió ninguna prueba. El recuento exacto compra las dos cosas; un «verde» compra una.

#### El inventario de formas, medido en 0074

§5.1.12 decía «cinco ramas nuevas más una forma». Contando **formas de `before`** —que es lo que la regla de
§5.1.12 pedía y yo todavía no había hecho— salen **diez manejadores**, porque tres tablas llevan varias:

| `table_name` | `action` | `row_key` | `before` | de dónde |
|---|---|---|---|---|
| `artist` | `updated` | `{id}` (el de la cadena) | `{merged_into_id: absorbido}` | paso 7 |
| `artist` | `updated` | `{id: superviviente}` | `{artwork_id: NULL}` | paso 9 |
| `followed_artist` | `deleted` | privada, `user_id` no nulo | fila entera | paso 10 |
| `followed_artist` | `inserted` | ídem | — | paso 10 |
| `followed_artist` | `updated` | ídem | `{followed_at}` | paso 10 |
| `track` | `updated` | `{id}` | `{primary_artist_id: absorbido}` | 11a — **rama existente, forma nueva** |
| `album` | `updated` | `{id}` | `{primary_artist_id: absorbido}` | 11b |
| `track_artist` | `deleted` | `{track_id, artist_id: absorbido, role}` | fila entera | 11c |
| `track_artist` | `updated` | `{track_id, artist_id: superviviente, role}` | `{artist_id: absorbido}` | 11c |
| `artist_provider_ref` | `updated` | `{provider, external_id}` | `{artist_id: absorbido}` | 11d |

O sea que **`artist` no es una rama, son dos formas**, y eso tampoco se ve contando tablas. Mismo defecto que
§5.1.12 describe, una vuelta más abajo: cambiar la unidad de recuento encontró lo que la anterior no veía.

#### El preámbulo no es un cambio de cadena

Medido en `0072_catalog_undo_merge.py:75-185`: el chequeo de auditoría (paso 2, acción
`catalog.track.merge_undone` literal) **precede** a la lectura del merge (paso 3), así que la función **todavía
no sabe el `kind`** cuando elige qué acción exigir. Clasificación de los pasos:

| paso de 0072 | ¿depende del `kind`? |
|---|---|
| 1 argumentos (`P0M21`) | no |
| 2 auditoría H2 | **sí**: la acción literal |
| 3 lectura sin bloqueo | **sí**: `AND m.kind = 'track'` |
| 4 bloqueo `FOR UPDATE ... ORDER BY id` | **sí**: la tabla (`track` / `artist`) |
| 5 relectura, `P0M03`, `later_merge` (`P0M01`), red de seguridad (`P0M10`) | **sí** sólo en `later_merge.kind` |
| `audio_changed` (`P0M02`) | **no**, y se deja tal cual: 0074 no mete nada en `audio_asset_ids`, el array va vacío y el paso nunca bloquea |
| 6 salida del registro | **sí**: la tabla |
| 7 diario | **sí**: las diez formas de arriba |

**Decisión sobre el orden (mía, no re-abierta):** se lee el `kind` sin bloqueo **antes** del chequeo de
auditoría y se exige la acción `'catalog.' || coalesce(v_kind, 'track') || '.merge_undone'`. El `coalesce`
preserva la precedencia actual exactamente: con un `merge_id` inexistente el `kind` sale NULL, se exige la acción
de pistas y el primer error sigue siendo `P0M20` y no `P0M10`. Comprobado contra el único test que fija esa
precedencia (`test_catalog_undo_merge_gate.py:168`, `test_unknown_merge_id_is_stale`), que **escribe auditoría
válida** para el uuid inventado, así que pasa la puerta y cae en `P0M10` igual que hoy. La alternativa de aceptar
las dos acciones (`action IN (...)`) se descarta: dejaría que una auditoría de pistas autorizara el deshacer de
un artista.

**Dos cosas más, medidas:**

- **`audit_event` no tiene CHECK sobre `action`** (14 restricciones, ninguna de acción): `catalog.artist.merge_undone`
  ya es insertable y **S11b no arrastra trabajo de migración por ahí**. Lo que falta es el enum de Python —
  `entry.py:147` sólo tiene `CATALOG_TRACK_MERGE_UNDONE`— y eso es de **S12/S13**, que es quien escribe auditoría
  por esa vía; las pruebas de 0074 la insertan con SQL de dueño y se la saltan.
- **El `downgrade` de 0074 hoy sólo hace `DROP FUNCTION`** de `catalog_merge_artists`. Precedente de la casa para
  una función reemplazada: `0009_audit_guard_hardening.py` **no** restaura el cuerpo anterior, lo documenta y se
  queda en «el lado seguro de un downgrade parcial». Se sigue ese precedente, con una línea que diga la
  consecuencia: bajar 0074 deja un `catalog_undo_merge` que despacha por `kind` y cuya rama de artista lee
  `artist.merged_into_id` (de 0073); como el `DROP` impide crear merges de artista, esa rama queda inalcanzable.

#### S11b en seis encargos, y por qué ese corte

| pieza | qué | puerta |
|---|---|---|
| **S11b-1** | preámbulo + despacho por `kind` (`CREATE OR REPLACE` en 0074, misma firma). Diario **sin tocar**: un merge de artista con filas de diario cae en `case_not_found`, que es el límite honesto de la pieza | los **7** `test_catalog_undo_merge_*` verdes + el cuerpo de 0072 diffeado contra el de 0074 con toda línea no añadida justificada |
| **S11b-1t** | el `FOR UPDATE` **del undo** (§4.6.1 / línea 2109) con el undo real abierto, calcando `_merge_en_vuelo`; el undo de un merge de artista **sin filas de diario**; y el `case_not_found` con filas | mutación: quitar el `FOR UPDATE` del undo → rojo pegado |
| **S11b-2** | la rama `followed_artist`, tres acciones. Plantilla: `track_like`, `0072:266-329` | — |
| **S11b-2t** | ida y vuelta, el **empate de `followed_at`** (improvements §57) y **un caso de cambio posterior al merge** (el usuario deja de seguir a B) | ese caso, o la mutación que quita la guarda «sigue como lo dejó el merge», vista en rojo |
| **S11b-3** | los siete manejadores restantes: `artist`×2, la forma `primary_artist_id` **dentro** de la rama `track` que ya existe, `album`, `track_artist`×2, `artist_provider_ref` | — |
| **S11b-3t** | ida y vuelta por tabla + **un caso de cambio posterior** (B gana carátula propia) | ídem |

**La batería completa va una vez, al final de S11b.** Pero **S11b-1 no es como S11a**: allí aplacé la batería
porque 0074 añadía una función que nadie llamaba; aquí se **reemplaza** una función que el código de pistas ya
aprobado sí llama, así que su puerta son los siete ficheros del undo antes de abrir S11b-2.

**Lo que una prueba de ida y vuelta no ve:** «merge + undo = foto idéntica» sigue verde si una rama pierde su
guarda de «sigue como lo dejó el merge», porque en la ida y vuelta nadie cambió nada en medio. De ahí la columna
de puerta de -2t y -3t: o un caso con cambio posterior, o la mutación de la guarda vista en rojo. Sin una de las
dos es otra vez la lección del bloqueo simulado de S11a-1t.

### §5.1.14 S11b cerrada: las seis piezas y lo que midieron (2026-11-18)

Las seis salieron en un día, ninguna se quedó sin turnos y todas entregaron informe. Commits: `f0fe737b`
(preámbulo y despacho), `c9b8b8cf` (el bloqueo del undo), `cad0b0eb` (`followed_artist`), `24d655eb` (sus
pruebas), `21647396` (los siete compartidos), `3bf64c02` (sus pruebas). Con esto el `CASE` del diario está
completo para `kind = 'artist'`.

#### El troceo por formas se pagó donde dijo

La trampa anunciada en §5.1.13 era real y el agente la encontró exactamente ahí: la forma `primary_artist_id`
entró como un `ELSIF` **dentro** de la rama `WHEN 'track'` que ya existía, no como rama nueva, y `artist` no era
una rama sino dos formas. **Un troceo que hubiera contado tablas que faltan no habría listado ninguno de los
dos casos**, y el primero habría caído en el `ELSE` de «forma de before desconocida», que es un rojo que parece
un defecto del merge y no una rama que falta.

#### La medición que se repitió en los dos sitios

Con la guarda de «sigue como lo dejó el merge» quitada de la función viva:

| pieza | rojas | **idas y vuelta** |
|---|---|---|
| S11b-2t (`followed_artist`, quitando las dos) | 3, las de cambio posterior | **las 5 verdes** |
| S11b-3t (#2, #3 y #7, una a una) | 1 cada vez, la de cambio posterior | **todas verdes** |

O sea que **una ida y vuelta no vigila la guarda**, porque entre el merge y el deshacer nadie cambia nada. Eso
era un razonamiento al trocear S11b y ahora está medido dos veces, con mutaciones distintas y en tablas
distintas. Es la misma forma que el bloqueo simulado de S11a-1t: **dos redes indistinguibles desde fuera, una de
las cuales no vigila nada**. La consecuencia operativa, ya aplicada: toda rama con guarda se entrega con un caso
de cambio posterior, o con su mutación en rojo.

#### Tres cosas que corregí yo al revisar, y que los informes no traían

1. **Una mutación que parecía verde y no probaba nada.** Arreglé un mensaje, corrí los siete ficheros del undo y
   me dieron 64 verdes… contra el **cuerpo anterior**: **correr pytest no reaplica la función cuando la base ya
   está en head**, porque alembic no ve nada que hacer. Un `git diff` limpio y una batería verde y aun así no se
   estaba probando lo escrito. Desde ahí el flujo obligatorio, y puesto en todos los encargos siguientes, es
   **editar → aplicar a mano → comprobar que la función viva coincide con el fichero → pytest**.
2. **Un riesgo aceptado por el motivo equivocado** (§58.1 de improvements): el agente aceptó que el
   `track_artist` movido puede chocar al deshacer «porque nada inserta filas para un artista ya fusionado», y eso
   es **falso aquí** — §52 lo mide y el sembrador tiene `sembrar_forma_52` para ese estado. El riesgo se acepta
   igual, pero por el motivo correcto: ningún código lo hace **hoy**. Aceptar algo por una razón falsa es peor
   que aceptarlo, porque la razón es lo que alguien releerá.
3. **Una guarda sin mutación**, confesada por el propio agente: el `EXISTS` de #5. La muté yo y cae exactamente
   su prueba, con el síntoma predicho (`P0M23`, el FK abortando el undo entero). O sea que la guarda que el
   agente añadió **de más** está vigilada.

#### Dos sucesiones de pruebas en vez de parches

La prueba del límite de S11b-1t (`case_not_found` con una tabla sin rama) se habría puesto roja **dos veces**, y
ninguna fue un parche: primero se movió de `followed_artist` a una tabla compartida, y al completarse el `CASE`
se convirtió en la ida y vuelta de `artist_provider_ref`. Lo que lo hizo barato fue que la prueba **llevaba
escrito en su propio comentario cuándo se pondría roja y qué hacer entonces**; sin eso, el rojo esperado se
parchea a ciegas y se pierde la cobertura.

#### La puerta de S11b, medida

La batería completa dio **`3097 passed, 1 skipped`, exit 0** (2 h 14 min), con la función viva de `melora_ci`
comprobada igual al fichero **antes** de lanzarla. El baseline tras S11a-3 era 3074/1 y las tres piezas de prueba
añadieron 3 + 8 + 12 = 23: **3074 + 23 = 3097 exacto**. El recuento exacto es lo que compra las dos cosas a la
vez: que no hay regresión en lo que ya estaba —y aquí importa más que en S11a, porque S11b **reemplaza** una
función que el undo de pistas ya aprobado llama— y que no se perdió ninguna prueba por el camino, que es lo que
un «verde» sin número no distingue. La prueba del límite se **convirtió** en vez de añadirse, y el número lo
refleja: 3 ficheros, 23 pruebas nuevas, no 24.

Un apagón de la máquina interrumpió la primera ejecución. Comprobar el árbol no bastaba: lo que lo cerró fue
medir las tres cosas que un `git diff` limpio no garantiza —`melora_ci` en 0074, la **función viva igual al
fichero** y la base del owner intacta en 0072—, y esperar a que Postgres acabara su recuperación en vez de leer
un fallo de conexión como un fallo de la base.

### 5.1.15 S11c, que dejó de ser una protección al medirla (2026-11-18)

La ficha pedía proteger en el conserje la carátula del artista absorbido. **No se implementó, y el motivo es que
medir el conserje antes de diseñar tumbó su premisa**: desalojar no borra la fila ni toca `artist.artwork_id`, el
caso común queda protegido a través del superviviente, y la promoción a `persistent` es de un solo sentido. El
detalle y las tres medidas están en §4.7.2, hallazgo 2, reescrito; las decisiones, en D-374 y D-375.

Quedó en dos piezas de tres líneas y dos pruebas (`d1ff55aa`, `c8136be8`): el paso 9 anota `copied_artwork_id` y
la guarda del undo compara contra el diario en vez de releer el absorbido vivo; una prueba discrimina eso —vista
en rojo con la guarda anterior mutada en la función viva— y otra fija lo medido del conserje. La familia del undo
de artistas pasa de 23 a 25.

**Lo que esto enseña, y es lo que vale más que la pieza:** de las dos vías de riesgo que yo mismo había escrito en
improvements §58.2, **una era inventada**. No la midió nadie al escribirla, y estuvo a punto de costar una pieza de
protección contra algo que no pasa. La regla que sale: **antes de diseñar una defensa, medir el mecanismo del que
se defiende** — y aquí bastaron dos lecturas de fichero y un grep.

El resto no se arregla y queda dicho, con el motivo **corregido** después de medirlo: la rama `track` /
`artwork_id` tiene la misma guarda inferencial, pero esa guarda está en 0074 y cambiarla sería gratis. Lo que lo
bloquea es el otro lado —el paso de carátula del merge de pistas vive en **0071**, ya aplicada— y que las filas
de diario ya escritas no llevarían la clave. Ver improvements §58.2.

### 5.1.16 I6 re-alcanzada: cuatro de sus cinco puntos ya están medidos (2026-11-18)

Antes de encargar I6 inventarié las pruebas de artista que existen: **36** en seis ficheros (merge 11, undo 25).
Contra los cinco puntos de la ficha de I6:

| punto de I6 | estado medido |
|---|---|
| una prueba por fila de §4.4 | **cubierto**, y en buena parte como efecto secundario: cada ida y vuelta del undo afirma primero el estado que dejó el merge. Las siete filas tienen prueba de los dos lados, salvo `listen.context_artist_id`, que §4.4 marca «no se reescribe» y vive en las pruebas de ruta |
| MBID distinto → rechazo | **cubierto** por `test_el_rechazo_por_mbid_no_deja_bloqueos`, que además afirma que el rechazo no deja bloqueos |
| cadena A→B, B→C deja A→C | **cubierto** por `test_cadena_vuelve_a_apuntar_al_absorbido`, que afirma la compresión del lado del merge antes de deshacerla |
| merge + undo idéntico | **parcial**: hay ida y vuelta **por tabla**, pero ninguna foto del estado completo |
| las rutas contra la salida real de 0074 | **no cubierto**, y es el punto con valor de verdad |

El quinto es el que importa, y conviene nombrar por qué: los cinco ficheros de ruta de S10a
(`test_artist_*_s10a[1-5].py`) siembran el estado posterior a la fusión **a mano**, con
`sembrar_forma_post_merge`, escrito cuando la función no existía. O sea que **cinco ficheros descansan sobre una
suposición** sobre lo que el merge deja. Ahora la función existe y la suposición se puede comprobar.

**Cómo se comprueba, y es más barato que repetir cinco ficheros de ruta:** una prueba de **equivalencia** que
corre el merge real y compara, columna por columna, el estado resultante con el que deja el sembrador. Si la
equivalencia es total sobre las tablas que leen las rutas, repetir las rutas contra el merge real no añade
información, y eso queda dicho como motivo. Si no lo es, la diferencia es exactamente el defecto que las cinco
pruebas de ruta no podían ver.

Así que I6 queda en dos piezas: **I6-1** la equivalencia sembrador/función, y **I6-2** la foto del estado completo
para el `merge + undo idéntico`.

#### I6-1, medida: la equivalencia es total, y la suposición queda validada

`tests/integration/test_merge_real_vs_sembrador_i6.py`, dos pruebas, verdes. Compara `to_jsonb` de **todas** las
columnas de las cinco tablas entre un mundo sembrado a mano y uno fusionado de verdad, con los ids sustituidos por
etiquetas. **No difiere ninguna columna**: lo que `sembrar_forma_post_merge` supuso cuando la función no existía es
exactamente lo que la función hace.

**Y el control no es decorativo.** La segunda prueba compara `sembrar_forma_52` contra el merge real y afirma que
las diferencias son **exactamente dos** —`track.primary_artist_id` y `track_artist.artist_id`, las dos de la pista
colgada de A, con valor sembrado `A` y real `B`—. Eso es lo que convierte el verde de la primera en información:
un comparador que no se ha visto detectar una diferencia no distingue «igual» de «no mira».

Dos límites que hay que decir con precisión, porque «total» sin ellos sería falso:

1. **Quedan fuera las columnas de tiempo** (`*_at`) y `variant_key`, por volátiles. Así que la regla `followed_at =
   LEAST` de §4.4 **no la mide esta prueba**; la miden
   `test_catalog_merge_artists_private.py::test_follow_con_colision_deja_una_fila_con_la_fecha_mas_antigua` y las
   idas y vueltas de `_followed.py`, incluido el empate.
2. **De los seis ficheros de ruta, cinco quedan validados y el sexto no, a propósito.**
   `test_artist_visibility_merged_s10a5.py` usa `sembrar_forma_52`, que es un estado que **el merge no produce**:
   es el que §52 mide que puede dejar el worker insertando catálogo ya redirigido. O sea que su premisa no es una
   suposición sobre el merge, sino la forma de §52 — y ahora sabemos **en qué dos columnas** se separa. Es la misma
   familia que §58.1.

#### I6-2, medida: la foto del estado completo vuelve exacta, fechas incluidas

`tests/integration/test_merge_undo_estado_completo_i6.py`, una prueba, verde. Mundo rico —A con dos pistas y B con
una, un crédito que **choca** y otro que no, canal, carátula en A y no en B, y tres seguimientos de dos usuarios
con fechas distintas— y **tres** fotos: antes, fusionado y deshecho. `_diferencias(antes, despues)` sale vacío.

**Lo que esta pieza mide y I6-1 no podía:** compara **las mismas filas** antes y después, así que las columnas
`*_at` y `variant_key` **sí entran**. Eso cierra el límite 1 de arriba: el seguimiento que el merge movió a la
fecha más antigua (regla `LEAST`) **recupera su fecha propia exacta** al deshacer, afirmado contra el valor de la
primera foto. La misma lectura entre dos mundos distintos no lo podía ver.

**La foto intermedia no es adorno, es el control.** Afirma que fusionar sí cambió lo esperado —`merged_into_id`,
`artwork_id`, el canal, `primary_artist_id`, el seguimiento, y la **desaparición** de la fila del crédito que
choca— porque sin ella una foto que no mirara nada daría verde en la comparación final.

Fuera de la foto, a propósito y dicho en el docstring: `catalog_merge`, su diario y `audit_event`. **El estado de
catálogo y de usuario tiene que volver; el rastro de que pasó, no.**

### 5.1.17 S12/S13 medidas antes de encargar: sin migración, y con dos dependencias que el orden original rompía

**Lo que ya está hecho y abarata la pieza:** las rutas **ya están parametrizadas por `kind`**, con
`Literal["track", "artist"]` y seis puertas explícitas `if kind != "track": return _kind_unavailable(...)` en
`admin_catalog_duplicates.py` (lista, preview, merge, dismissal) y `admin_catalog_merges.py` (lista). S12 es
abrir esas puertas, no diseñar rutas.

**Lo que no hace falta, medido contra la base y no supuesto:**

| se temía | medido |
|---|---|
| migración para el CHECK de descartes | `_MERGE_KINDS = ("track", "artist")` en 0070: `ck_catalog_duplicate_dismissal_kind` **ya admite `artist`** |
| permisos para la fuente (b) | `melora_app` tiene `SELECT` sobre `artist`, `artist_provider_ref` y `musicbrainz_lookup`; ninguna está en `_API_COLUMNS`, o sea sin restricción por columna |
| que el «conflicto contado» de ADR-0025 L90 fuera una fuente más | **no se persiste**: `LinkOutcome.CONFLICT` es un contador de la pasada del worker (`musicbrainz_resolution.py:370`), y los estados del lookup son `pending/resolved/none/failed`, sin `conflict`. **[A VERIFICAR] resuelto: no hay tercera fuente.** Y explica la forma de la fuente (b): un conflicto deja el lookup `resolved` con su MBID y **sin** insertar la referencia, que es exactamente el par que §5.3 (b) describe |

**Las dos dependencias que el orden «S12 y luego S13» rompía**, las dos verificadas leyendo el código:

1. **El enum de `entry.py` es prerrequisito, no S13.** `track_merge.py:151` escribe la fila de auditoría a través de
   `AuditAction`, y `catalog_merge_artists` levanta `P0M20` si esa fila no está en la misma transacción. Sin
   `CATALOG_ARTIST_MERGED` y `CATALOG_ARTIST_MERGE_UNDONE` en el enum, la ruta de fusionar artistas **no puede
   ponerse verde**. Va primero, en una pieza mínima.
2. **La ruta de deshacer no tiene puerta de `kind`.** `POST …/{merge_id}/undo` llama directo a `merge_undo.py`, que
   es de pistas en duro: `later.kind = 'track'` (línea 53), `merge.kind != CatalogKind.TRACK` (119) y
   `AuditAction.CATALOG_TRACK_MERGE_UNDONE` (127). Si se abriera la puerta de fusionar antes de hacerlo consciente
   del `kind`, se crearían fusiones de artista **cuyo deshacer responde `P0M20`**. O sea: el servicio de deshacer
   va **antes** que la puerta de fusionar.

**Decisión de forma, para que no la tome cada agente por su cuenta:** se **parametrizan por `kind` los servicios
existentes** con un descriptor pequeño por tipo (acción de auditoría, tabla que se bloquea, consulta de «fusión
posterior», comprobaciones propias), en vez de un módulo de artistas en paralelo. Motivo: los dos flujos difieren
en cuatro valores y una comprobación, y duplicar forkearía la maquinaria de ocupado y la traducción de errores que
§3.2 exige **idéntica**; `merge_undo.py` ya importa `_translate` y `sqlstate_of` de `track_merge.py`.

**Interpretación propia, anotada por si el owner la quiere al revés:** §5.3 dice «se excluyen los pares con dos
MBID distintos» sin decir de dónde sale el MBID. Lo implemento en el sentido **conservador** —cuenta tanto el de
la referencia como el que resuelve el lookup—, porque dos MBID distintos son MusicBrainz diciendo que son artistas
distintos, venga de donde venga el dato. La lectura estrecha (sólo referencia contra referencia) propondría pares
que el paso 5 **no** rechaza pero que la evidencia externa desaconseja.

#### S12-1, hecha: la unión agregada antes de cortar, y una lectura estrecha que resulta segura

La consulta une las dos fuentes como aristas y **agrega por par con `bool_or` antes de filtrar, ordenar y cortar**,
que es lo que hace que un par de las dos fuentes salga **una sola fila con dos señales** y que el cursor keyset no
pueda repetirlo ni saltárselo. Página y total comparten el fragmento, como en pistas, para que no discrepen.

Dos decisiones del implementador que reviso y acepto, con su motivo:

1. **La exclusión por MBID distintos se aplica también a los pares de la fuente por nombre**, no sólo a los de la
   fuente MBID. Es lo coherente con §5.1.17: dos MBID distintos son evidencia externa de que son artistas
   distintos, y proponerlos por llamarse igual sería proponer lo que la evidencia desaconseja.
2. **La señal `same_mbid` exige referencia de un lado y canal resuelto del otro**, literal a §5.3 (b): dos
   artistas con sólo canales que resuelven al mismo MBID no salen. **Medido por qué es seguro:** para que eso
   ocurra, un **tercer** artista tiene que ser el dueño de la referencia de ese MBID —si no, el worker la habría
   insertado en el primero que resolvió—, y entonces los dos aparecen igualmente emparejados **con ese tercero**.
   O sea que el par es alcanzable por otro camino y no se pierde ninguna fusión posible.

#### S12-1t: la consulta, vigilada con dos mutaciones

Siete pruebas en `tests/integration/test_admin_catalog_duplicates_artists.py`, y **las dos propiedades que de
verdad podían romperse se vieron rojas**:

| mutación | qué cayó |
|---|---|
| quitar la agregación (`bool_or` + `GROUP BY`) | el par de las dos señales **sale dos veces** (`assert 2 == 1`) y la paginación cuenta 6 donde hay 7 |
| quitar el `NOT EXISTS` de MBID distintos | el par de nombre igual con MBID distintos **aparece** |

La prueba de la exclusión lleva además **un par de control** con el mismo nombre y sin MBID que **sí** sale, para
que «no aparece» no pueda deberse a que no aparezca nada.

**Un hecho del contrato que conviene no volver a investigar:** el `artwork` de un artista **sin** carátula no sale
`null`. No es un fallo de esta pieza: `resolve_for_artists` (`media/artwork_refs.py:468-482`) devuelve una carátula
**virtual** para el artista que no tiene ninguna, que es el diseño de M27. Efecto secundario que conviene saber:
esa misma llamada **encola backfill** de carátula para los artistas que no la tienen, así que listar duplicados de
artista alimenta esa cola, igual que cualquier otro listado de artistas.

#### El matiz de la decisión de forma, tras aplicarla dos veces

La decisión general —parametrizar en vez de duplicar— **se cumplió en el deshacer y no en el fusionar**, y la
diferencia tiene motivo:

- **Deshacer sí se parametriza**, y salió casi gratis: es **una** función SQL para los dos tipos, así que el
  `kind` sólo elige la acción de auditoría y el resumen, y el merge posterior que bloquea pasó a compararse con
  `later.kind = m.kind`, que no necesita parámetro ninguno.
- **Fusionar no**: son **dos funciones SQL distintas, con columnas de retorno distintas**, que bloquean tablas
  distintas. Parametrizar `TrackMerge` la habría llenado de ramas, así que artistas tiene módulo propio
  (`catalog/artist_merge.py`), como ya hacía `merge_undo.py`, que importa de `track_merge.py` lo compartido.

**Lo que sí se comparte en los dos casos, y es la parte que importa:** la detección de «ocupado», `sqlstate_of` y
**la tabla de traducción de errores**, que §3.2 exige **idéntica** para los dos caminos. Por eso `P0M11` →
`MergeMbidConflictError` se añade al `_translate` que ya existe, no a uno nuevo: la función de pistas nunca lo
levanta, así que añadirlo no cambia nada para pistas y evita dos tablas que puedan divergir.

**Piezas:** S12-0 el enum · S12-1 la consulta de candidatos · S12-2 el servicio de deshacer consciente del `kind` ·
S12-3 el servicio de fusionar y su puerta · S12-4 lista y preview · S12-5 descartes · S13 la lista de fusiones con
`kind=artist` · I7 integración y batería completa.

#### Lo que queda

*(Obsoleto desde §5.1.18: S11c, I6, S12 y S13 están cerradas. Se conserva porque describe el orden que se
planificó, no el que se ejecutó.)*

**S11c** (el conserje de carátulas) debe mirar §58.2 **antes** de diseñar su protección: la guarda de la carátula
infiere el valor copiado porque el paso 9 del merge no lo journaliza, y registrarlo haría más pequeña la
protección. Después: **I6**, **S12**/**S13** (que añaden la fila `P0M11` → `409 merge.mbid_conflict` a la tabla
de §3.2, reutilizan la maquinaria de ocupado de `track_merge.py` y **tienen que añadir al enum de `entry.py` las
dos acciones de artista**, que hoy no están), **I7**, y el cliente **C7**, **C8** y **C10**.

### 5.1.18 Fin del lado servidor de M24d-2, y el estado exacto al cerrar el 2026-11-18

**Terminado y comitado, árbol limpio:** I6, S12 entera (0, 1, 2, 3, 3b, 4, 4b, 5) y S13. **El lado servidor está
cerrado excepto I7 y la batería completa**, que son las dos piezas que siguen abiertas en él. Decisiones
del owner por el camino: **D-374** (S11c pasa de protección a prueba), **D-375** (el paso 9 journaliza
`copied_artwork_id`), **D-376** (la vista previa enseña el identificador MusicBrainz **efectivo**, venga de la
referencia o del canal).

**Seis puertas pasadas:** las cuatro de cierre (revisión en tres partes + auditoría, en paralelo porque son
read-only) y, tras arreglar los dos bloqueantes, **las dos de re-cierre sobre el diff de arreglos** (`67d4ac77`,
`faa5d233`, `169cf599`, `efb8e5b9`, `6170d527`), las dos PASS y la auditoría sin un solo hallazgo. Eso cumple
`milestone-gates.md`: lo que se revisa tiene que ser el árbol que se entrega.

**Los dos bloqueantes eran míos, y las lecciones son de método — la tabla de las seis puertas y el detalle están
en §5.1.4:**

1. Verificar que el **mecanismo** existe no es verificar la **salida**. Pedí que los textos de pistas no cambiaran,
   comprobé que `_MERGE_NOUNS` estaba puesto, y la interpolación producía «Alguno de los pistas no existe». Se
   cierra comparando byte a byte contra el commit anterior, que es lo que hice al arreglarlo.
2. **Un aviso de un agente sobre lo que no ha medido es una tarea, no una nota al pie.** El agente de S12-4
   escribió que no había corrido `test_admin_catalog_merge.py`; comité igualmente y la prueba estaba roja.

**Estado de las bases al cerrar, medido tras matar la batería:** `melora_ci` en **0074**, **`melora`, la del owner,
intacta en 0072**, y **cero conexiones con transacción abierta** en las dos. Sin procesos vivos. Lo que esa medición
**no** cubre es que el cuerpo vivo de la función siga igual al fichero: eso se midió **antes** de lanzar la batería,
y por eso es una precondición del punto 1 y no un hecho heredado.

#### El orden de mañana

1. **Relanzar la batería completa de integración**, que paré a 1 h 24 min de ~2 h 15 min para no dejar un proceso
   vivo al cerrar la sesión. **Precondición, que es la lección de S11b:** comprobar antes que el cuerpo vivo de
   las funciones de `melora_ci` coincide con el fichero, porque pytest **no** reaplica una función si la base ya
   está en head, y entonces un `git diff` limpio y un verde no prueban que se midió el código comitado. El
   comparador es `apply_0074_ambas.py`, que **vive en el scratchpad y un reinicio puede borrarlo**; si ya no está,
   se reescribe.

   Luego: `cd MeloraServer && ./.venv/Scripts/python.exe -m pytest tests/integration -q`, **sin `MELORA_DB_NAME`**
   (la fixture aborta a propósito si está). Mejor **volcando a un fichero** en vez de a `| tail`, que es lo que
   hizo que la ejecución de anoche no dejara ni un resultado parcial al matarla. **Se esperan 3129 pasadas y 1
   saltada**: las 3097 del cierre de S11b más las 32 pruebas de integración añadidas desde entonces. Si el número
   no cuadra exacto, la diferencia es información, y **el primer sospechoso son mis datos, no el código**: una
   pytest matada se salta el *teardown*, así que puede haber filas sobrantes de anoche. Puede solaparse con el
   cliente, que es trabajo más largo.
2. **I7**, la pieza final de integración del servidor. **Va antes de las puertas**, no después: escribe código, y
   `milestone-gates.md` pide que lo revisado sea el árbol que se entrega.
3. **Cliente C7, C8 y C10**, que encienden la pestaña Artists: hoy el cliente **fija `kind: 'track'`**
   (`admin_duplicates_repository.dart:448,498,580`) y la pestaña está inhabilitada con «Coming soon»
   (`admin_duplicates_view.dart:247`). Tiene que pintar además el campo nuevo `mbid` (D-376).
4. **Revisión y auditoría del diff de I7 y del cliente**, antes del paquete de prueba.
5. **El emulador lo recorro yo** contra el servidor real del owner, y **sólo entonces** el paquete de prueba y la
   decisión del owner.

**Hoy no se podía probar en el emulador, y no es un defecto:** el servidor ya acepta artistas, pero el cliente
instalado todavía no los pide. De ahí que el orden sea cliente → puertas → emulador → paquete, que es el que el
owner eligió cuando se lo medí.

### 5.1.19 El cliente, medido antes de encargarlo (2026-11-19)

**Por qué el cliente va antes que I7 aunque I7 sea servidor:** la batería completa está corriendo sobre
`melora_ci`, e I7 también la usa. Dos cosas sobre esa base se pisan (`model-policy.md` §7). El cliente usa
`flutter test`, así que sí puede solaparse. **I7 sigue yendo antes de las puertas**, que es lo que importaba del
orden de ayer.

**Precondición de la batería, cumplida hoy:** `apply_0074_ambas.py` → `TODO COINCIDE`, las dos funciones vivas de
`melora_ci` iguales al fichero.

#### Lo que medí, y que corrige mi propia nota de ayer

1. **El tipo no se manda de una sola forma.** Es **parámetro** en la lista (`GET .../duplicates?kind=`) y en los
   descartes (cuerpo), pero **segmento de ruta** en `GET/POST /api/v1/admin/catalog/{kind}/{id}/merge-preview|merge`.
   Mi nota decía «el cliente fija `kind: 'track'`» y eso sólo describe tres de los cinco sitios: en
   `admin_duplicates_repository.dart:518` y `:542` la palabra `track` está **dentro de la URL**.
   (Y la ruta del fichero en mi nota también estaba mal: es `lib/data/api/`, no `lib/features/admin/`.)
2. **El parser de pares reventaría con artistas.** `DuplicateTrackSummary.fromJson` exige `title` y `artist_name`
   con cast no nulo; el resumen de artista emite sólo `id`, `name`, `artwork`. Hace falta modelo propio, no
   reutilizar el de pistas. Es el fallo de «aditivo no basta si el parser discrimina», pero al revés: aquí lo que
   falta son claves, no sobra una.
3. **`audio_outcome: "none"` ya se parsea.** `MergeAudioOutcome` tiene `none`, así que no hay nada que tocar;
   lo comprobé porque ese parser **lanza** ante un valor desconocido.
4. **`blocked` de la vista previa no lo lee nadie.** El servidor lo emite para los dos tipos (`None` siempre en
   pistas, y por eso ignorarlo no se notaba). En artistas puede ser `true` por conflicto de MBID, así que **tal
   cual, la pantalla de comparación enseñaría un botón «Merge» vivo que responde `409`** — justo lo que la guía
   de feedback prohíbe. Cerrarlo es parte del encargo de comparación, no una mejora.
5. **El contador de la fila de entrada tiene que sumar los dos tipos.** La maqueta **01a** dice literalmente
   «Entry row - normal (tracks + artists)», y `duplicatesCountProvider` hoy pide sólo pistas. Esto no estaba en
   ninguna ficha: sale de leer la maqueta.
6. **Las maquetas aprobadas ya cubren todo el caso de artistas** (`a102c7c1`): **02i** pestaña Artists activa,
   **03c** comparación con los campos y la preselección («el que tiene vínculos y más pistas»), **03d** el caso
   bloqueado, **04c** el diálogo con «Merge these artists?», **06c** el error `merge.mbid_conflict` con el mismo
   aviso que 03d. Las señales nuevas que emite el servidor son `same_name` y `same_mbid`.

   **Ojo con un desajuste entre el texto y el dibujo de 03d:** el rótulo dice «no Merge button», pero el HTML
   pinta el botón **deshabilitado** (`btn dis`). Manda el HTML, que es la verdad visual. Y 03d omite la fila
   «Added» por brevedad del boceto: **se mantiene**, como en 03c.

#### Dos decisiones de diseño que son mías

- **El estado se parte por tipo** (`NotifierProvider.family` con el `kind` como clave), no un `kind` mutable en un
  notifier único. Hoy es `autoDispose` sin familia. Con un solo notifier, una respuesta de pistas en vuelo
  aterriza en la lista de artistas tras cambiar de pestaña, y un descarte optimista se revierte en la lista
  equivocada.
- **Modelos de artista propios para el resumen y el detalle**, por el punto 2. Lo genérico se queda en el par y en
  las señales, que sí comparten forma.

#### El reparto, una pieza por encargo y en secuencia

Dos agentes de cliente no pueden solaparse, así que van uno detrás de otro:
**C7-1a** modelos y parsers · **C7-1b** el tipo en las cinco llamadas · **C7-2** el estado por tipo ·
**C7-3** la lista móvil (02i) · **C7-4** la comparación móvil (03c, 03d, 04c, 06c, y el `blocked` del punto 4) ·
**C7-5** el historial móvil con `kind=artist` · **C8-1/2/3** lo mismo en escritorio, un encargo cada uno ·
**C9** el contador de 01a · **C10** el guardia de `catalog_artist_screen.dart`.

#### El historial de artistas, medido para su encargo

La fila que emite `GET /api/v1/admin/catalog/merges?kind=artist` es **estructuralmente idéntica** a la de pistas
—`merge_id`, `kind`, `absorbed`, `survivor`, `actor_display_name`, `merged_at`, `reason`, `undone_at`, `can_undo`,
`undo_blocked_by`, y `next_cursor` en la página—. **Lo único que cambia son los dos resúmenes**: el de artista es
`{id, name, artwork}` y el de pista trae `title`, `artist_name`, `duration_ms`, `version_type`, `has_audio`,
`is_downloading`.

Dos consecuencias para el cliente, que no se ven leyendo sólo el JSON:

1. **`MergeHistoryEntry` está tipada con el resumen de pista**, así que el historial de artistas necesita su
   propio tipo de fila. Por eso C7-1b lo dejó fuera, y con razón.
2. **El texto del bloqueo se rompe en artistas:** `AppStrings.mergeUndoBlockedReason(blocked, entry.survivor.title)`
   pide un `title`, y un artista tiene `name`. Hay que darle variante, no reutilizarlo tal cual.
3. Y `audio_changed` **no puede ocurrir en artistas** (no hay audio que cambie), así que los motivos posibles son
   `later_merge` y `already_undone`. Un texto sobre audio en el historial de artistas sería mentira.

#### Requisito que C9 **tiene** que cerrar, descubierto al revisar C7-2

El controlador de pistas invalida el contador al fusionar (`ref.invalidate(duplicatesCountProvider)` dentro de
`leaveAfterMerge`); el de artistas **no lo hace**, y el agente lo decidió así con un motivo que hoy es correcto:
ese contador es de pistas.

**Deja de ser correcto en cuanto C9 haga que el contador sume los dos tipos** (maqueta 01a). Entonces fusionar o
descartar un par de artistas dejaría el número de la fila «Duplicates» obsoleto hasta recargar la pantalla. Así
que **C9 no está terminada si no invalida el contador desde los dos controladores**, el de pistas y el de
artistas, y no sólo si cambia la consulta.

Es el patrón de «aditivo no basta»: una decisión local correcta que caduca cuando cambia algo lejano. Queda
escrita aquí porque el encargo de C9 lo hará otro agente que no ha visto C7-2.

**Observación menor, anotada y no arreglada:** `_pageSize` y `_minVisiblePairs` están duplicadas en los dos
controladores, porque en el de pistas son privadas. Pueden divergir en silencio y entonces las dos pestañas
paginarían distinto. Arreglarlo obliga a tocar el fichero de pistas; se decide cuando las pantallas existan.

### 5.1.20 El cliente, pieza a pieza y lo que encontró cada una (2026-11-19)

Once encargos, **uno por pieza**, cada uno con su mutación vista en rojo como condición de entrega. Todos
verificados por mí antes de comitar: diff leído, números re-medidos y, cuando el agente avisó de algo que no había
medido, medido por mí.

| pieza | commit | qué cerró |
|---|---|---|
| C7-1a | `b3104846` | modelos de artista, con tipo propio para que el compilador separe los pares |
| C7-1b | `80419b7f` | el tipo en las seis llamadas (parámetro, cuerpo **y segmento de ruta**) |
| C7-2 | `d5ce9989` | estado propio, para que una respuesta tardía no caiga en la otra pestaña |
| C7-3 | `fed4df9e` | la pestaña Artists en móvil (02i) |
| C7-4a | `18ac13aa` | comparar artistas, con el caso bloqueado apagado |
| C7-4b | `48cae926` | fusionar, y **el arreglo del deshacer** |
| C7-5a | `b5f8cc88` | la fila del historial de artistas |
| C7-5b | `ca471be8` | historial móvil con pestañas (D-377) |
| C8-2 | `90135e87` | comparar y fusionar en escritorio |
| C8-3 | `c46182c6` | historial de escritorio con pestañas |
| C9 | `45a93f3f` | el contador del hub sumando los dos tipos |
| C10 | `592a6106` | abrir la página de un artista fusionado |

**Falta C8-1**, la lista de escritorio, que depende del recuento de D-378.

#### Los cuatro defectos que no salían en ninguna prueba

Los cuatro los encontré **midiendo**, no leyendo informes, y los cuatro eran visibles para el owner:

1. **`blocked` no lo leía nadie** (medido antes de encargar la pantalla). En pistas el servidor manda siempre
   `null`, así que ignorarlo no se notaba; en artistas puede ser `true`, y la pantalla habría ofrecido un «Merge»
   vivo que responde `409`.
2. **El contador del hub se quedaba viejo** al fusionar un artista, porque sólo el controlador de pistas lo
   invalidaba. La decisión del agente era correcta mientras el contador fuera sólo de pistas: **caducó** con C9.
3. **Deshacer recargaba la lista equivocada.** El agente lo clasificó como «el mismo hueco ya aceptado»; al medirlo
   era otra cosa: `undoMergeFromToast` recargaba **siempre** pistas, así que deshacer un merge de artistas avisaba
   «Undone» y no devolvía el par a la vista. Su prueba de regresión tiene un rojo mejor que un número: el falso
   **delata** que se pide `fetchTrackPairs`.
4. **`redirected_from` no se parseaba en ningún sitio** (cero resultados al grepear `lib`), así que el salto a la
   página del artista en vivo no ocurría para un artista fusionado.

#### Las tres lecciones de método, que valen más que las piezas

1. **Un aviso de un agente sobre lo que no ha medido es una tarea mía.** Pasó **cuatro** veces (C7-1a, C9, C10 y
   el riesgo de los andamios). Las cuatro veces, al medirlo, había algo: dos pruebas que sí vigilaban, un defecto
   real y cuatro rojas escondidas.
2. **Con un cambio que toca una pantalla compartida, la batería entera no es opcional.** Llevaba la tarde corriendo
   sólo pruebas dirigidas para no quitarle CPU a la batería de servidor, y C9 dejó **cuatro rojas** que ninguna
   prueba dirigida podía ver: el contador hace ahora una segunda petición y cuatro montajes sólo respondían la
   primera.
3. **Verificar el mecanismo no es verificar la salida.** Es la lección de ayer, y hoy se aplicó al revés y
   funcionó: cuando un agente **refactorizó** la pantalla de pistas (C8-3, 327 líneas), lo que comprobé no fue su
   informe sino que **su fichero de pruebas seguía sin modificar y en verde**.

#### Desviaciones conscientes, para que nadie las «arregle»

- **Pestañas en el historial** en vez de la lista única de 05b/D05b (**D-377**), con el motivo en su ficha.
- **El botón «Merge» queda presente y apagado** en el caso bloqueado, aunque los rótulos de 03d, D03d y D06c digan
  que desaparece: **manda el HTML**, que lo pinta con la clase `dis` en las dos maquetas.
- **En escritorio no se conserva la posición de scroll** al cambiar de pestaña, porque el contenedor scrollea una
  vez para las dos; en móvil sí, porque cada pestaña tiene su lista. El **estado** de cada pestaña persiste en
  ambos.
- **El aviso de artistas pone el nombre entre comillas** como 05a, y el de pistas no. Quien se desvía de la maqueta
  es el de pistas, que es anterior; no se toca dentro de este milestone.

#### El defecto que metí yo con una forma inventada (2026-11-19)

Lo encontré al medir una discrepancia de una línea en el informe de I7: le pedí comprobar que `blocked` fuera
**falso** y escribió que comprobaba que era **nulo**. Esa palabra destapó esto:

- **El servidor manda `blocked` como `str | None`**: vale `"mbid_conflict"` o `None`
  (`merge_preview.py`: `blocked: str | None`, `blocked="mbid_conflict" if conflict else None`).
- **El cliente lo parseaba como booleano**: `json['blocked'] as bool? ?? false`. En Dart, castear
  `"mbid_conflict"` a `bool?` **lanza**, y el `catch (_)` del repositorio convierte esa excepción en
  `ArtistMergePreviewFailure`.
- **Consecuencia:** justo en el caso bloqueado —el único para el que existe toda esa interfaz— la pantalla
  enseñaría **un error de carga genérico** en vez del aviso de 03d. **03d, D03d y el camino de `mbid_conflict`
  eran inalcanzables en la realidad.**

**La culpa es mía y conviene que quede escrito cómo:** el JSON de ejemplo del encargo de C7-1a **lo escribí yo**,
con `"blocked": true`, **sin medir el serializador**. El agente implementó fiel a mi dato y construyó sus pruebas
con esa misma forma, así que **pasaban sin ejercitar nada**: el falso emitía un `bool` de Dart que el servidor no
emite jamás.

Es exactamente la trampa que ya tengo escrita como regla —*las filas de prueba se construyen con la forma que
emite el servidor*— y la violé en el sitio donde más duele: **en el dato que yo mismo le di al agente como
«medido»**. Un hecho que el orquestador pasa como medido tiene que estar medido; si se lo inventa, el agente no
tiene forma de saberlo y la prueba hereda el error.

**Y por eso ninguna puerta lo habría cazado:** las dos baterías estaban verdes, el `blocked` del servidor tiene su
prueba de integración, y el del cliente tenía la suya. Lo que faltaba era que **alguna** de las dos mirase la misma
forma, y el único sitio donde las dos se tocan es el viaje de I7.

### 5.1.21 Mi recorrido por el emulador contra la instancia real del owner (2026-11-19)

Lo recorrí yo, con el cliente compilado de `083aed17` e instalado en el emulador, contra el servidor del owner
(`10.0.2.2:8000`) **después de reconstruir `api` y `worker`**. Todo lo que sigue está **visto en pantalla y medido
en la base**, y están separadas las dos cosas.

**La reconstrucción, con la migración dentro.** `melora` estaba en `0072` antes y quedó en
`0074_catalog_merge_artists` después, sin ningún paso manual: la aplica el arranque de la API. Los **cuerpos vivos**
de `catalog_merge_artists` y `catalog_undo_merge` coinciden **byte a byte** con el fichero del árbol (md5
`00bd5048…` y `74d7b543…`, 15 649 y 43 031 caracteres), medido en una comparación de solo lectura.

**Estado de partida, y el mismo al terminar:** 120 artistas (0 fusionados), 622 pistas (0 fusionadas), 0 descartes,
0 merges sin deshacer, 0 filas movidas. Los dos pares reales son **Guns N' Roses** (1 pista frente a 3) y
**Wind Rose** (1 frente a 3).

| escenario | visto en pantalla | medido en la base |
|---|---|---|
| recuento del hub | «4 possible duplicates» | 2 pares de pistas + 2 de artistas = 4 |
| pestañas Tracks/Artists (D-377) | las dos, con el texto «same track or artist» | — |
| lista de artistas | los dos pares, «2 artists», «Same name» | coincide con la API |
| comparar (D-378) | «1 track · 0 albums» frente a «3 tracks · 0 albums» | `track_count` 1 y 3 en la API |
| confirmación | «Merge these artists?», «no links, 1 track» / «MusicBrainz and YouTube Music links, 3 tracks» | — |
| fusionar | lista baja a 1 par, aviso «Merged into «Guns N' Roses»» con Undo | fila `kind=artist`, 1 artista fusionado |
| **deshacer desde el aviso** | la lista **de artistas** vuelve a 2 pares y sale «Merge undone» | `undone_at` a los 4 s, 0 fusionados |
| deshacer desde el historial | abre ya en **Artists**, marca verde, «Undone today», «The pair is back in Duplicates.» | `undone_at` puesto, 0 fusionados |
| descartar | lista baja a 1, aviso «Marked as not a duplicate» con cuenta atrás | 1 descarte |
| deshacer el descarte | el par vuelve a la lista | 0 descartes |
| estado vacío | «No possible duplicates» + «Melora proposes artists with the same name or the same MusicBrainz ID.» | los dos pares descartados |

**El arreglo del `undo` quedó probado en pantalla**, que es lo que faltaba: deshacer un merge de artistas refresca
**la lista de artistas**, no la de pistas.

**Dos cosas que no se pueden ver en la instancia del owner, y por qué:**

1. **El caso bloqueado (03d).** `merge-preview` devuelve `blocked: null` en los **dos** pares reales, porque en cada
   uno sólo un lado tiene MBID. Hace falta un conflicto de MBID sembrado. Queda cubierto por
   `test_admin_catalog_merge_artists.py` y `test_admin_catalog_merge_preview_artists.py` en el servidor y por cuatro
   ficheros del cliente, todos con la **forma real** (`str | None`) después del defecto del día.
2. **La redirección del artista absorbido.** `GET /api/v1/artists/{id}` da **404** para los cuatro artistas de los
   dos pares, fusionados o no. **La causa medida no es el merge ni los álbumes, sino el audio:** el predicado de
   visibilidad (`artist_visible_sql`) exige que el artista tenga alguna pista con audio **disponible**, y los dos
   tienen 3 pistas con **0** descargadas. Ese criterio es de **M9** (`0be6f34a`, dos `state = 'available'` ya
   entonces); lo único que M24d-2 le añadió es excluir a los artistas fusionados.

   **Y es coherente de punta a punta:** buscando «Guns» en la aplicación, ese artista **no aparece** entre lo que
   hay en el servidor, sólo como resultado externo descargable. O sea que el owner no se topa con una ficha rota:
   no se le ofrece. La redirección la prueba `test_artist_live_resolver_and_route_s10a1.py` con datos sembrados.

**Lo que me equivoqué al medir, por si vuelve a pasar.** Dos veces di por roto el `undo` porque el aviso ya se había
retirado solo cuando toqué: entre la captura y mi toque pasan minutos, que es mi latencia leyendo la imagen, no la
del aviso. La forma correcta es **encadenar el toque en la misma orden**, sin leer en medio. Encadenado, los dos
`undo` funcionaron a la primera.

**Lo que queda en la base del owner:** su catálogo intacto —los dos pares siguen dando 1 y 3 pistas, igual que al
empezar—, **cinco filas** en el diario de merges en vez de una (las cuatro mías, todas deshechas y visibles en
«Merge history» como «Undone today») y **16 eventos de auditoría**, simétricos: 4 `catalog.artist.merged`, 4
`catalog.artist.merge_undone`, 4 `catalog.duplicate.dismissed` y 4 `catalog.duplicate.undismissed`. Que la
auditoría registre las fusiones de artistas con nombre propio queda, de paso, comprobado.

**Lo que NO vi en pantalla y queda dicho como tal:** la shell de **escritorio** (no puedo capturar la pantalla del
owner, y no lo rodeo), el **403** de la pestaña de artistas, el **caso bloqueado** y la **redirección**. Los cuatro
tienen prueba automática; ninguno está visto.

### 5.1.22 Segunda pasada: el paquete entero, recorrido a petición del owner (2026-11-19)

El owner pidió que recorriera yo el paquete en el emulador y arreglara lo que encontrara. Pasada completa sobre
`cecb3482` (código idéntico al revisado), punto por punto de «Qué cambia para ti», **y además la pestaña de pistas,
que es lo que ya funcionaba y lo que más riesgo tenía de romperse**.

| punto del paquete | resultado |
|---|---|
| fila del hub «4 possible duplicates» | ✓, y **sigue los cambios**: 4 → 3 al fusionar un artista, → 2 al descartar los dos |
| dos pestañas, artistas sólo al abrirla | ✓ |
| **pistas: comparar, fusionar, deshacer, «Not a duplicate»** | ✓ **sin regresión**; el texto dice «Merge these tracks?» y conserva el punto del audio |
| comparar artistas, con recuentos | ✓ «1 track · 0 albums» frente a «3 tracks · 0 albums» |
| fusionar artistas | ✓ aviso «Merged into «Guns N' Roses»» con Undo |
| deshacer desde el aviso | ✓ en **los dos** tipos, medido en la base a los 4 s |
| historial con dos pestañas, abre en la que venías | ✓ comprobado **desde Tracks** (abre en Tracks) **y desde Artists** (abre en Artists) |
| deshacer desde el historial | ✓ |
| «Not a duplicate» y deshacerlo | ✓ desde el menú `⋯`, con cuenta atrás |
| estado vacío | ✓ descartando los dos pares desde la app |

**No encontré ningún defecto.** Lo único anotado es `improvements.md` §64.3: el aviso del merge sobrevive a la
navegación y tapa dos filas del panel de Perfil — **medido igual con pistas**, así que es del sistema de avisos de
la app y no de esta pieza.

**El caso bloqueado seguía sin poder verse.** Intenté sembrar un conflicto de MBID en la base del owner con una
fila que luego borraría, y el entorno **bloqueó la escritura directa**; no lo rodeé. Sigue cubierto sólo por
pruebas.

**La base del owner quedó otra vez igual:** 120 artistas y 622 pistas sin fusionar, 0 descartes, 0 merges
abiertos, y los dos pares con sus 1 y 3 pistas. El diario pasó de 5 a **8 filas** (un merge de artista y dos de
pista, los tres deshechos) y la pasada dejó **12 eventos de auditoría**.
