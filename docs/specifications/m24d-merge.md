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

- Selector **«Keep this one»** en cada columna. Preselección según Q4 (recomendada: la que tiene audio; si empatan, la
  más antigua).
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
"cancels_download": bool, "warnings": ["variant_differs"|"duration_over_3s"], "blocked": null|"mbid_conflict"}`.
`Detail` = los campos de 03. Errores: `404` si alguno no existe o ya está fusionado; `422` si `id == into`.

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

### 2.4 `GET /api/v1/admin/catalog/merges?kind=&cursor=&limit=` (nuevo)

`200 {"items":[{"merge_id","kind","absorbed":Summary,"survivor":Summary,"actor_display_name","merged_at","reason",
"undone_at":null|ts,"can_undo":bool,"undo_blocked_by":null|"later_merge"|"audio_changed"|"already_undone"}],
"next_cursor"}`. Todo sale de `catalog_merge` y de las filas de catálogo, **nunca** de `catalog_merge_moved_row` (§3.1):
`later_merge` = existe un merge posterior vivo con `survivor_id = B` o B tiene `merged_into_id`; `audio_changed` = los
`track_asset` actuales de B no son `catalog_merge.audio_asset_ids`.

### 2.5 `POST /api/v1/admin/catalog/duplicates/dismiss` y `/undismiss` (nuevos)

Cuerpo `{"kind", "a_id", "b_id"}` (el servidor ordena). `204`. Los dos son idempotentes. Errores: `404` si alguna no
existe, `422` si son la misma.

### 2.6 Lecturas con un id fusionado (rutas existentes, cambio **aditivo**)

Toda ruta que recibe un id de pista (y de artista en M24d-2) en la ruta o en el cuerpo **resuelve un salto** a la
superviviente y responde como si se hubiera pedido B [PROPIO, Anexo A decisión 1]:

- el cuerpo describe a **B**, con `id` = B;
- campo nuevo `redirected_from: "<A>"` **solo** cuando hubo redirección (clave que ningún parser conoce);
- `200`, no `301`: el cliente instalado no sigue redirecciones de API.

**Condición previa: C0** (§5.1) comprueba que el cliente instalado tolera un `id` distinto del pedido. Si no lo tolera,
la alternativa es responder con `id` = A y los datos de B, y el orquestador lo decide antes de S4a.

Afecta a [A VERIFICAR la lista completa con Grep de `track_id` en `interfaces/http/routes`]: `GET /tracks/{id}`,
stream/descarga de audio, `PUT/DELETE` de like, añadir a playlist, radio por pista, pedir descarga. **Enmienda ADR-0024
L116** («fusionada ⇒ 404» pasa a «fusionada ⇒ superviviente»).

### 2.7 `POST /api/v1/admin/catalog/merges/{merge_id}/undo` (nuevo)

`200 {"merge_id", "undone_at"}`. Errores: `404`; `409 merge.undo_blocked` con `{"reason": "later_merge"|
"audio_changed"|"already_undone", "blocking_merge_id": uuid|null}`; `409 merge.busy`.

### 2.8 Auditoría

Acciones nuevas en `AuditAction` (`audit/entry.py:66`): `catalog.track.merged`, `catalog.track.merge_undone`,
`catalog.artist.merged`, `catalog.artist.merge_undone`, `catalog.duplicate.dismissed`,
`catalog.duplicate.undismissed`. Detalle: ids de A y B, `merge_id`, `audio_outcome`, `download_cancelled`, `reason`.
**Nunca** recuentos ni ids de usuario [D-363.4]. [A VERIFICAR la forma de `target_*` de `audit_event` (0007:400).]

### 2.9 Tiempo real

Sin evento nuevo en v1 [PROPIO]: los oyentes ven el cambio al recargar sus listas. Si el job cancelado tenía
solicitantes, reciben lo que ya emite la cancelación existente (§4.5).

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
| `actor_display_name` | text (instantánea, como la auditoría) |
| `reason` | text NULL, ≤ 500 |
| `audio_outcome` | text CHECK `IN _AUDIO_OUTCOMES = ('keep_survivor','take_absorbed','none')` |
| `audio_asset_ids` | uuid[] NOT NULL DEFAULT `{}` (asset que pasaron a B; para `audio_changed`) |
| `download_cancelled` | bool |
| `merged_at`, `undone_at` | timestamptz; `undone_at` NULL |
| `undone_by_user_id` | uuid FK `app_user` `ON DELETE SET NULL` |

  Índices: `(survivor_id, merged_at DESC) WHERE undone_at IS NULL` (regla LIFO) y `(merged_at DESC)` (registro).
- **`catalog_merge_moved_row`:** lo movido, incluido **dato privado en reposo**.

| columna | tipo |
|---|---|
| `merge_id` | uuid FK `catalog_merge` `ON DELETE CASCADE` |
| `seq` | int (orden de reposición) |
| `table_name` | text, CHECK tupla literal `_MOVED_TABLES` |
| `user_id` | uuid NULL FK `app_user` **`ON DELETE CASCADE`** (borrar la cuenta borra su rastro) |
| `row_key` | jsonb (clave de la fila tal como quedó tras el merge) |
| `before` | jsonb (fila o columnas antes del merge; `null` si el merge la creó) |
| `action` | text CHECK `IN ('updated','deleted','inserted')` |

  PK `(merge_id, seq)`. **`melora_app` no tiene ningún privilegio** sobre esta tabla: solo la tocan las funciones del
  §3.2, así que ninguna ruta puede derivar de ella ni un recuento.
- **`catalog_duplicate_dismissal`:** PK `(kind, low_id, high_id)`, CHECK `low_id < high_id`, `dismissed_by_user_id` FK
  `ON DELETE SET NULL`, `dismissed_at`.
- **Grants a `melora_app`:** `SELECT` en `catalog_merge`; `SELECT, INSERT, DELETE` en `catalog_duplicate_dismissal`.
  Ningún `UPDATE` ni `DELETE` nuevo sobre tablas existentes (Anexo A decisión 2).
- `test_owner_bootstrap.py`: las tres tablas al `TRUNCATE`.
- [A VERIFICAR] que `delete_user_account` (0064) no falla con las FK nuevas.
- [A VERIFICAR] que `melora_app` puede hacer `SELECT … FOR UPDATE` sobre `track` (necesita `UPDATE` en alguna columna;
  tiene `UPDATE (artwork_id)` de 0039:156). Si no, el bloqueo del §4.5 se hace en una función pequeña.
- [A VERIFICAR] grants de 0061, 0065, 0067 y 0068, que no se revisaron al escribir esta spec.

### 3.2 0071 / 0072 · funciones `SECURITY DEFINER` (S2*, S3*)

- 0071: `catalog_merge_tracks(p_absorbed uuid, p_survivor uuid, p_actor uuid, p_actor_name text, p_reason text,
  p_download_cancelled bool) RETURNS TABLE (merge_id uuid, audio_outcome text)`.
- 0072: `catalog_undo_merge(p_merge_id uuid, p_actor uuid) RETURNS void`.
- Errores por `SQLSTATE` propio que la ruta traduce: `P0M10` stale, `P0M01` later_merge, `P0M02` audio_changed,
  `P0M03` already_undone; `lock_not_available` (55P03) → `merge.busy`.
- Plantilla 0064/0050: propiedad de `melora_owner`, `SET search_path = pg_catalog, public`, `REVOKE ALL FROM PUBLIC`,
  `GRANT EXECUTE` solo a `melora_app`, sin SQL dinámico.
- **No comprueban permisos**: lo hace la ruta (`catalog.correct`), igual que 0064.
- Mientras la entrega no esté aprobada, cada pieza S2*/S3* rehace la función con `CREATE OR REPLACE` **dentro de su
  misma migración** (0071 o 0072). Una vez aprobadas son inmutables y un arreglo va en una migración nueva.
- **Cómo se ve el rojo** (piezas I): la prueba aplica una copia mutada del cuerpo con `CREATE OR REPLACE` sobre
  `melora_ci`, ve el fallo, y restaura con la versión de la migración; se comprueba que el cuerpo vuelve a ser el de la
  migración comparando `pg_get_functiondef`.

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
| `match_resolution` **P** | pendientes de A: `UPDATE track_id = B` si el usuario no tiene otra pendiente sobre B (`uq_match_resolution_pending_per_track`); si la tiene, la de A se cierra con el estado de descarte existente [A VERIFICAR nombre]. Cerradas: se quedan | se guarda el estado | sí, si siguen pendientes |
| `playlist_item` con `resolution_id` (0042:139-155) | sin `track_id` todavía; nada que mover. El escritor que resuelva después debe usar la pista viva (§4.6) | — | — |
| `acquisition_job` + `job_requester` | job activo de A **cancelado** (§4.5) [D-364.2]; terminales se quedan en A | — | **no**: el undo no relanza descargas |
| `track_recording`, `track_asset` | §4.3 | — | sí, salvo `audio_changed` |
| `album_track` | `UPDATE track_id = B`; si B ya está en ese álbum, se borra la de A | se guarda la fila | sí |
| `track_artist` | **no**: B conserva sus créditos [D-364: metadatos de la superviviente] | — | no |
| `mix_candidate_resolution` | `UPDATE track_id = B` (si no, la generación vuelve a apuntar a A) | — | sí |

### 4.3 Audio y grabación [D-364.2]

«Tiene audio» = `track_asset.is_primary` con `audio_asset.state = 'available'`.

| caso | qué hace | Undo |
|---|---|---|
| B tiene audio | nada se mueve. A conserva su grabación y su asset; el fichero de A queda sin uso hasta que exista la limpieza de `media.delete` (fuera de M24d) | trivial |
| solo A tiene audio | **intercambio**. Los `track_asset` de A pasan a B (ids en `catalog_merge.audio_asset_ids`). Las `track_recording` se cruzan en tres pasos por `ux_track_recording_one_per_track`: guardar y borrar la de B, mover la de A a B, reinsertar la de B en A | inverso; **bloqueado con `audio_changed`** si los `track_asset` de B ya no son exactamente los movidos |
| ninguna | nada se mueve | trivial |

[A VERIFICAR en S2d] qué hacer si B tiene filas `track_asset` en estado no disponible (`quarantined`, `missing`) al
recibir las de A: propuesta, se quedan con `is_primary = false` y se guardan en `moved_row`.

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

1. La ruta bloquea `SELECT … FROM track WHERE id IN (A, B) ORDER BY id FOR UPDATE` con `SET LOCAL lock_timeout`
   (fallo → `merge.busy`) y comprueba que las dos siguen vivas (`merge.stale`).
2. Con el bloqueo puesto, cancela el job activo de A por el camino de cancelación de admin de M24c [A VERIFICAR el
   servicio y que liquida `job_requester` y `bulk_download_item`]. Una admisión concurrente sobre A espera al bloqueo
   (§4.6) y después ve A fusionada.
3. Llama a la función, que vuelve a tomar el bloqueo (ya lo tiene la transacción) y hace el resto.
4. Escribe la auditoría y confirma.

El worker que estuviera descargando el job de A no debe publicar sobre A. [A VERIFICAR en S7c, que es una pieza Python]
que la publicación comprueba el estado del job bajo bloqueo; si no lo hace, S7c añade la comprobación.

### 4.6 Concurrencia

- **Escritores de referencias privadas en la API** (like, añadir a playlist, cola de love, admisión de descarga, la
  resolución de un `playlist_item` pendiente): resuelven la pista viva **dentro de su transacción** con
  `SELECT COALESCE(merged_into_id, id) FROM track WHERE id = :id FOR KEY SHARE`. `FOR KEY SHARE` espera al `FOR
  UPDATE` del merge, y en READ COMMITTED relee la fila ya fusionada, así que el like cae en B. [A VERIFICAR la lista
  con Grep de `INSERT INTO (track_like|playlist_item|lastfm_love_queue)` y de `UPDATE playlist_item SET track_id`.]
- **Escritores del worker:**

| escritor | tratamiento |
|---|---|
| publicación del asset de un job | §4.5 |
| `lastfm_love_sent` | lo que caiga en A tras el merge se acepta («un corazón de más», ADR-0034 L168); las lecturas resuelven un salto |
| candidatos de mixes (`INSERT track/track_recording … ON CONFLICT (video_id)`, 0047:360-362) | devuelve A por `video_id`; `mix_candidate_resolution` se resuelve al leer con un salto |
| refs de MusicBrainz y creación de pistas con `primary_artist_id` (M24d-2) | una ref nueva sobre A fusionado se lee con un salto. [A VERIFICAR en S10b] que quien crea pistas o refs resuelve el artista vivo bajo `FOR KEY SHARE` |

### 4.7 Lecturas que cambian

Hoy hay dos criterios incompatibles (inventario §2). Con cadenas de un salto quedan así:

| hoy | pasa a |
|---|---|
| sigue la cadena: `acquisition/store.py:159-213` (20 saltos), `lastfm/recent_accepted.py:18-46` (CTE recursiva) | un salto; se conserva la detección de ciclo como defensa |
| filtra `IS NULL` en **listados de catálogo**: `local_track_search.py:81`, `artist_on_server.py:33`, `visible_tracks.py:38`, `target_source.py:82` | se queda: un listado no muestra A |
| filtra `IS NULL` en **datos del usuario**: `listen_visibility`, `candidate_memory_store.py:43`, `loved_free_stages.py:30` | resuelve un salto (si no, el historial pierde las escuchas de A) |
| lectores de `listen`, `mix_item`, `recommendation_item` (18 ficheros por Grep, entre ellos `playback/history_store.py`, `personalization/mix_reading.py`, `recommendation_reading.py`, `profile_store.py`, `lastfm/readiness_store.py`, `media/artwork_refs.py`) | resuelven un salto y deduplican por B donde sea una lista [A VERIFICAR uno a uno en S4b/S4c] |

Una prueba de arquitectura (S4b) falla si aparece `merged_into_id IS NULL` fuera de una lista blanca de listados.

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
| tablas creadas con SQL crudo (estilo 0035) | [A VERIFICAR en S1] Grep de `CREATE TABLE` en `op.execute` | — |

---

## 5. Piezas y banco del emulador

### 5.1 Piezas (una por encargo; prioridad en el orden escrito)

**M24d-1 · pistas**

| pieza | qué | pruebas obligatorias (mutación vista en rojo y revertida) |
|---|---|---|
| **S1** | 0070 (§3.1) y los [A VERIFICAR] de §3.1 y §4.8 | CHECK rechaza `merged_into_id = id`; `melora_app` sin privilegio sobre `catalog_merge_moved_row` (prueba de grants); bootstrap con TRUNCATE; batería completa |
| **S2a** | 0071: esqueleto de la función (bloqueo, stale, `track`, compresión de cadenas, `catalog_merge`, carátula) | sin unitarias (§0.1); la migración aplica |
| **I1a** | pruebas de S2a | cadena A→B, B→C deja A→C; stale; sin ciclo |
| **S2b** | 0071: tablas privadas de §4.2 (likes, playlist, love, loved, match pendientes) | sin unitarias |
| **I1b** | una prueba por fila privada de §4.2, con dos usuarios | — |
| **S2c** | 0071: tablas compartidas (`album_track`, `mix_candidate_resolution`) | sin unitarias |
| **S2d** | 0071: audio y grabación (§4.3) | sin unitarias |
| **I1c** | pruebas de S2c y S2d | los tres casos de audio |
| **S3a** | 0072: undo, esqueleto + LIFO + filas privadas | sin unitarias |
| **S3b** | 0072: undo de compartidas y audio | sin unitarias |
| **I2** | merge + undo deja las tablas idénticas (instantánea antes/después); like quitado tras el merge no resucita; like creado por el merge se borra; `later_merge`; `audio_changed` | — |
| **C0** | investigar si el cliente instalado tolera `id` distinto del pedido y `redirected_from` (cola, Liked, caché offline, parsers que eligen tipo por clave). **Va antes de S4a** | informe; prueba con `fromJson` sobre la forma real |
| **S4a** | redirección de §2.6 en las rutas | id viejo en cada ruta da `200` con B y `redirected_from` |
| **S4b** | lectores de `listen` y los `IS NULL` de datos de usuario (§4.7) + prueba de arquitectura | historial con escuchas de A las muestra como B, una sola vez |
| **S4c** | lectores de `mix_item`, `recommendation_item`, `entry_ref`, `seed_key` | B no sale dos veces en un mix |
| **S5** | escritores con `FOR KEY SHARE` (§4.6) | resolución viva sobre A devuelve B |
| **I3** | concurrencia: like y merge simultáneos (el like cae en B); merges cruzados A→B y B→A (uno da `stale` o `busy`, nunca ciclo) | — |
| **S6a** | candidatos de pista (§2.1, §5.3) | Δ 16 s no sale; `version_type` distinto no sale; forma cerrada |
| **S6b** | dismiss / undismiss (§2.5) | par descartado no vuelve; undismiss lo devuelve |
| **S6c** | preview (§2.2) | `audio_outcome` en los tres casos; sin claves fuera del contrato |
| **S7a** | ruta merge (§2.3) + orden del §4.5 + auditoría | `403` sin `catalog.correct`; `409 stale` al repetir; la auditoría no lleva ids de usuario ni recuentos |
| **S7b** | ruta undo (§2.7) + auditoría | traducción de cada `SQLSTATE` |
| **S7c** | publicación del worker con el job cancelado (§4.5) | el job cancelado no publica |
| **S8** | registro (§2.4) | `can_undo` y `undo_blocked_by` en los tres casos, sin leer `moved_row` |
| **I4** | rutas de S6-S8 de extremo a extremo; job descargando durante el merge | — |
| **I5** | batería completa tras M24d-1 | — |
| **C1** | 01 + 02 móvil | estados a-f |
| **C2** | 03 + 04 + 06 móvil | ≤ 100 ms a «Merging…»; errores de 06 |
| **C3** | 05 móvil (registro y undo) | estados a-g |
| **C4** | D01 + D02 escritorio | como C1 |
| **C5** | D03 + D04 + D06 escritorio | como C2 |
| **C6** | D05 escritorio | como C3 |

**M24d-2 · artistas**

| pieza | qué | pruebas |
|---|---|---|
| **S9** | 0073 (columna, CHECK, índice) | batería completa |
| **S10a** | lecturas de artista: los listados filtran `IS NULL` y las rutas con id viejo redirigen [A VERIFICAR inventario con Grep `FROM artist\|JOIN artist`] | id viejo → B; la búsqueda no muestra A |
| **S10b** | escritores de `primary_artist_id`, `track_artist`, refs y follow resuelven el artista vivo (§4.6) | — |
| **S11a** | 0074: merge de artistas (§4.4) | sin unitarias |
| **S11b** | 0074: undo de artistas | sin unitarias |
| **I6** | una prueba por fila de §4.4; MBID distinto → rechazo; merge + undo idéntico | — |
| **S12** | candidatos de artista (§5.3) + preview + rutas `artists` | mismo nombre y mismo MBID salen; dos MBID distintos no salen |
| **S13** | auditoría y registro con `kind=artist` | — |
| **I7** | integración de S12-S13 + batería completa | — |
| **C7** | pestaña Artists en 02/03/04 móvil | — |
| **C8** | ídem escritorio | — |

### 5.2 Criterios del banco (emulador contra el banco 8001; **nunca** en `melora`)

1. **Sembrar** en la base del banco: una copia de una pista existente con otro `video_id` (dos `track` iguales, una con
   audio) y otra pareja sin audio, como los casos de `melora` (inventario §7).
2. **Lista:** las dos parejas salen con «Same title · same artist · Δ 0:00». Un oyente no ve la fila y `curl` con su
   token a `/admin/catalog/duplicates` da `403`.
3. **Comparar:** la que tiene audio lo dice y viene preseleccionada (si Q4 = a); ningún dato de cuentas en pantalla.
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

---

## 6. Riesgos

- **Dato privado en reposo** en `catalog_merge_moved_row`: aislado por grants (la app no lo ve) y borrado con la cuenta.
  Revisarlo en la auditoría de seguridad de M24d-1.
- **Función `SECURITY DEFINER` grande:** superficie privilegiada. Se mitiga con `search_path` fijo, sin SQL dinámico,
  `EXECUTE` solo a `melora_app` y una revisión de seguridad específica.
- **Lectores olvidados:** un lector de historial que siga filtrando `IS NULL` hace desaparecer escuchas de A. Lo cubren
  S4b y su prueba de arquitectura.
- **Cliente instalado** con un `id` distinto del pedido: C0, antes de S4a.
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
   - Las rutas responden con la superviviente, `id` = B y `redirected_from` aditivo, si C0 confirma que el cliente lo
     tolera.
   - *Descartadas:* tabla `TrackAlias` (duplica `merged_into_id` sin un caso que la necesite); `404` para ids viejos
     (rompe colas, cachés y Liked del cliente instalado); cadenas de N saltos (hoy hay dos criterios en el código y
     coste en cada lectura).
2. **Escritura privilegiada por funciones `SECURITY DEFINER`** (`catalog_merge_tracks`, `catalog_merge_artists`,
   `catalog_undo_merge`). Son propiedad de `melora_owner`, con `EXECUTE` solo para `melora_app`, y el permiso se
   comprueba en la ruta. Plantilla: 0064 y 0050.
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
   - `catalog_merge_moved_row` es dato privado: solo lo tocan las funciones, y se borra en cascada con la cuenta.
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
8. **Concurrencia.** `FOR UPDATE` de las dos filas en orden de id, con `lock_timeout`, antes de cancelar el job. Los
   escritores de referencias privadas resuelven la entidad viva con `FOR KEY SHARE`.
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

**Revisar si:** aparecen álbumes duplicados; el catálogo crece tanto que la consulta de candidatos necesita índice; se
añade la unión manual de pares no propuestos (Q5).
