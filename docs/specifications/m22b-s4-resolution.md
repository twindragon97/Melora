# M22b S4 — Resolución de un ítem loved (diseño)

Estado: **aprobado** (D-316: Q1 = A, Q1-bis = a R3 ⇒ pick, Q2 = actor de sistema, Q3 = `no_match`). Sin código de producción. Base: `m22b-loved-sync.md`
DM-4/5/6/8 y §6, ADR-0037 §1. Árbol medido en `06b7335a`.

## 0. Hallazgo bloqueante: sin duración, R3 nunca da Alta

- `scoring.py:203-204`: si `target.duration_s is None` se añade `DURATION_UNKNOWN`; `scoring.py:269-273`: con cualquier
  degradación la banda es como mucho `MEDIUM`. `decide` (`resolver.py:169-189`) sólo da `RESOLVED_AUTO` en `HIGH`; con
  algún elegible devuelve `NEEDS_CHOICE`; `NO_CANDIDATES` sólo si ningún candidato pasa los filtros.
- `lastfm_loved_item` no tiene duración (spec §3.1), `LovedItem` tampoco (`loved_item_store.py:91-100`), y 0048 no concede
  ninguna columna de duración de `personalization_signal` (`0048_lastfm_loved_sync.py`, spec §3.4).
- Consecuencia: **todo ítem que llegue a R3 acaba en «Needs your pick» o en `no_match`, nunca en Alta.** DM-4 «Alta ⇒ se
  materializa» sólo se alcanza por R0, R2 o el mapeo reutilizado. Para el owner (61 loved) eso serían decenas de picks.
- Es exactamente el problema que M23b resolvió con D-310 / DM-59..62 (`m23b-generation.md:72-82`): duración de
  `track.getInfo` en la caché compartida `lastfm_track_duration` (0047), pedida por el bucle de señales del `worker`; y
  «aceptar sin duración» fue **rechazado** por el owner para mixes.

Decisión pedida en §8 Q1. S4a/b/c/e no dependen de ella; **S4d (el orquestador del ítem) sí** (§7): construirlo antes
gastaría reservas en picks que nunca pueden ser Alta, que es justo lo que DM-62 evita en mixes.

## 1. Cómo un ítem se convierte en un `match_resolution` (pregunta 1)

**Sólo cuando se va a llamar a YouTube Music (R3).** R0, R2 y el mapeo reutilizado dejan el ítem `resolved` sin
expediente propio (`resolution_id = NULL`): no hay pregunta que hacer ni evidencia de búsqueda que guardar.

### 1.1 `source_reference`

```
lastfm:loved:v<normalizer_version>:<quote(artist_key)>:<quote(title_key)>
```

- `quote` = `urllib.parse.quote(s, safe="")`: las claves normalizadas pueden contener `:`; codificadas, el formato es
  inyectivo. Determinista desde `(normalizer_version, artist_key, title_key)` del ítem. **Sin `user_id`.**
- El prefijo `lastfm:loved:` no colisiona con `spotify:track:` (`providers/spotify_import.py:146-148`).
- La versión del normalizador va dentro: con otro normalizador la misma cadena de clave podría no significar la misma
  canción, y un mapeo viejo no debe reutilizarse a ciegas. Decisión propia.
- Vive en `lastfm/` (función pura `loved_source_reference(item)`), no en `matching/`.
- Sirve a dos índices de 0042: `ix_match_resolution_source_reference` (`0042:131-136`, sólo `track_id IS NOT NULL`)
  para reutilizar entre usuarios, y `uq_match_resolution_open_per_source` (`0042:124-130`, `(requested_by_user_id,
  source_reference)` con estado abierto `queued|needs_choice|transient_failure`) que impide dos expedientes abiertos del
  mismo usuario para la misma clave.

### 1.2 Creación del expediente

Una transacción corta, **después** de la reserva concedida (§4) y antes de llamar al proveedor:

1. `SELECT id, state FROM match_resolution WHERE requested_by_user_id = :user AND source_reference = :ref AND
   track_id IS NULL AND state IN ('queued','needs_choice','transient_failure')` (mismo patrón que
   `playlist_import_store.py:88-92`). Si existe, se reutiliza (reintento tras transitorio, o reanudación tras caída).
2. Si no, `INSERT` como `_INSERT_QUEUED_RESOLUTION` (`playlist_import_store.py:94-100`) pero con
   `request_kind='loved_sync'`, `ON CONFLICT DO NOTHING` + relectura para la carrera del índice único:
   - `target_title = item.title`, `target_artists = [item.artist_name]` (tal como los lista Last.fm),
     `target_album = NULL`, `target_duration_s = NULL` (o la duración si Q1 = A), `target_explicit = NULL`;
   - `source_reference` de §1.1; `requested_by_user_id = item.user_id` — **obligatorio**: `read_dossier`
     (`store.py:373-379`), `list_own_open_picks` y `choose` filtran por él; `state='queued'`; `track_id = NULL`.
3. En la **misma** transacción, `UPDATE lastfm_loved_item SET resolution_id = :id` (filtrado por `user_id`, claves y
   `resolution_state='pending_resolution'`). Así el ítem apunta a su expediente antes de que exista la pregunta.

`display_snapshot`: **no hay columna**; para los picks sin pista se deriva de `target_title/target_artists/
target_duration_s` (`_import_display_snapshot`, `store.py:619-632`). Con duración nula sale `"duration": null`, que el
cliente ya admite (`download_row_support.dart:70-74`).

**Ciclo de vida de un expediente `transient_failure` de loved:** el runner de M20 nunca lo ve
(`_LIST_DUE_RESOLUTIONS`, `playlist_import_store.py:429-440`, filtra `request_kind='import'`), y por lo mismo
`_EXPIRE_STALE_TRANSIENT` (`:444-448`) nunca lo caduca. Dueños: lo reutiliza §1.2.1 en el siguiente intento; S8 lo
caduca al purgar (§3); si el ítem acaba `failed` o se limpia, queda como evidencia (sin `DELETE` para `melora_app`,
0043:17) y se reutiliza si la clave vuelve.

## 2. ¿Reutilizar `resolve_queued` o un método hermano? (pregunta 2)

**Reutilizar `ResolutionService.resolve_queued` sin cambiarlo.** Medido, todo lo acoplado a importaciones es no-op
para un expediente sin filas de playlist:

| Paso de `resolve_queued` | Con un expediente `loved_sync` |
|---|---|
| `read_open_import_target` (`store.py:696-700,748-766`) | Sólo mira `match_resolution` (`id`, sin pista, `queued|transient_failure`, con `requested_by_user_id` y `source_reference`). **No filtra `request_kind` ni exige fila de playlist.** Funciona |
| `find_resolved_mapping` (`store.py:703-708`) | Reutiliza entre usuarios, gana la elección manual. Deseado |
| `import_batch.list_download_targets` (`import_batch.py:69-84`) | Une filas de playlist ⇒ `[]` |
| `adopt_resolved_mapping` / `settle_queued` (`store.py:779-802,834-877`) | `_FILL_ITEMS_SQL` sobre `playlist_item` rellena 0 filas; el `UPDATE` del expediente sí se hace |
| `notify_imports_of_resolutions` (`playlist_import_notify.py:29-33`) | Une `playlist_item` ⇒ ningún `pg_notify` |
| `_request_import_downloads` (`service.py:293-302`) | `if ... not targets: return` ⇒ **no pide descarga** |

Por qué no un flag ni un hermano: un flag tocaría código aprobado de M20 y sus dobles (`test_playlist_import_runner.py:75`,
`test_spotify_track_link.py:134,284`) sin cambiar comportamiento; un hermano duplicaría ~100 líneas (materialización,
`_Superseded`, cupo diario) como hizo M23b, que tuvo motivo propio (DM-39: no crear expediente). Aquí sí queremos
expediente y `needs_choice`, que es lo que hace `resolve_queued`.

**Coste aceptado de no ser atómico con el ítem:** `resolve_queued` confirma el expediente en su transacción y el ítem se
asienta en otra. Si el proceso cae entre medias, el siguiente turno lo recupera **sin gastar reserva** (pasos 3-4 de §4):
el mapeo (`resolved_*`) se encuentra por `find_resolved_mapping`, y un `needs_choice` propio por la lectura de §1.2.1.
Sólo un `no_candidates` perdido se re-busca (una reserva, caso raro).

**Lo que la reutilización fija y es pregunta del owner (§8 Q2):** `resolve_queued` materializa con
`materialize_planned_on(..., cap=cap)` (`service.py:719-725`): **cuenta contra el tope diario de resultados de búsqueda
del usuario** (`DEFAULT_SEARCH_RESULT_DAILY_CAP = 100`, `search_result_audit.py:37`) y se audita como clic del usuario
(`search_result_materialization.py:191-218`). M20 lo aceptó para importaciones. Para loved, una importación inicial
grande agotaría el tope del día y el usuario no podría confirmar resultados de búsqueda propios. Si Q2 = «actor de
sistema», el cambio mínimo a M20 es un parámetro keyword-only con el valor actual por defecto (p. ej.
`materialization=MaterializationMode.USER_CAP`) que en modo sistema llame a `_materialize` sin tope con un par de
auditoría propio (`catalog.loved_sync_created/_reused`). `AuditAction` no tiene CHECK en migraciones (búsqueda sin
resultados en `migrations/versions`), así que no hace falta migración; sí el enum y su prueba de arquitectura si la hay.

## 3. «Needs your pick» y `choose` (pregunta 3)

**Hoy un expediente `loved_sync` NO sale en Descargas.** `_LIST_OWN_IMPORT_PICKS_SQL` (`store.py:605-614`) exige
`r.request_kind = 'import'` y un `playlist_item` vivo; `_LIST_OWN_OPEN_PICKS_SQL` (`store.py:595-600`) hace `JOIN track`
y deja fuera los sin pista. Lo usan las dos lecturas de Descargas (`downloads_feed_reader.py:72`,
`acquisition/service.py:881`).

Cambio (aditivo, en `list_own_open_picks`): tercera consulta

```sql
SELECT r.id AS resolution_id, r.target_title, r.target_artists, r.target_duration_s
FROM match_resolution r
WHERE r.requested_by_user_id = :user_id AND r.state = :pending
  AND r.track_id IS NULL AND r.request_kind = 'loved_sync'
  AND EXISTS (SELECT 1 FROM lastfm_loved_item li
              WHERE li.user_id = :user_id AND li.resolution_id = r.id)
ORDER BY r.created_at, r.id
```

con `_import_display_snapshot` para el `display_snapshot`. El `EXISTS` deja fuera los huérfanos tras desvincular (DM-13
borra los ítems). `melora_app` ya tiene `SELECT` en `lastfm_loved_item` (0048). La versión de Descargas se mueve sola:
el disparador `trg_match_resolution_download_version` (`0034:169-172`) salta en cualquier `INSERT/UPDATE` con
`requested_by_user_id`. **Para S8:** al purgar, caducar (`state='expired'`) los expedientes `loved_sync` abiertos del
usuario, para que el disparador avise y no queden filas vivas sin ítem.

**`choose` sobre un `loved_sync`:** funciona sin cambios y **no pide descarga**. `read_dossier` no filtra `request_kind`
(`store.py:373-379`); `_plan_trackless_choice` + `_confirm_trackless` (`service.py:998-1061`) materializan con el tope
del usuario (aquí sí es un clic suyo), `list_download_targets` da `[]`, `settle_chosen_trackless` cierra el expediente
como `resolved_manual` con `track_id` (rellena 0 filas), la notificación no casa nada y `_request_import_downloads`
vuelve en `not targets`. El like lo aplica S6 en el turno siguiente (expediente con `track_id`).

**Hueco para S6 (no S4):** descartar (`video_id=None`, `service.py:878-880`) deja el expediente `dismissed`; el ítem se
quedaría `needs_pick` para siempre y contado en la tarjeta. Propuesta: S6 pasa a `no_match` un `needs_pick` cuyo
expediente está `dismissed|expired` o es `NULL`. Es visible en la tarjeta (§8 Q3).

## 4. Flujo de un ítem; dónde corren R0 y R2 (pregunta 4)

`resolve_loved_item(item) -> LovedOutcome`, por este orden; los pasos 1-4 **no reservan**:

1. **R0** — memoria compartida, sólo `outcome='resolved'`. **No** reutilizar `PostgresCandidateMemoryStore.decided`: lee
   `m.expires_at` (`candidate_memory_store.py:28-32`), que 0048 no concede (`_CANDIDATE_API_COLUMNS`,
   `0048:60`) ⇒ `permission denied` con `melora_app`. Consulta propia: `outcome='resolved' AND normalizer_version =
   NORMALIZER_VERSION AND track_id IS NOT NULL`, unida a `track` con `merged_into_id IS NULL`. Correcto sin
   `expires_at` porque un `resolved` nunca caduca (`remember_resolved_on` pasa TTL `None`, `:125-129`). El `api` no
   escribe la memoria (sin `INSERT`; asimetría aceptada: lo que resuelve loved lo reutiliza el mapeo por
   `source_reference`, no la memoria de mixes).
2. **R2** — `PostgresCandidateMemoryStore.exact_catalog_matches` (`:38-45,95-101`) sirve tal cual: lee `artist` y
   `track`, que `melora_app` ya lee. Con una clave.
3. **Mapeo** — `matching.store.find_resolved_mapping(ref)` (`store.py:769-776`). Si hay y el ítem tiene expediente propio
   abierto (§1.2.1), `adopt_resolved_mapping` lo caduca en la misma transacción (rellena 0 filas). Ítem ⇒ `resolved`.
4. **Expediente propio ya decidido** (recuperación tras caída): si §1.2.1 encuentra uno propio en `needs_choice` ⇒
   `NEEDS_PICK` sin reserva.
5. **(Si Q1 = A) Duración** — lectura de `lastfm_track_duration`; sin fila ⇒ `WAIT` sin reservar (como DM-62); fila nula
   ⇒ según §8 Q1-bis.
6. **Tope diario** — sólo si Q2 = tope del usuario: lectura previa como `bulk_drainer.py:735-742`
   (`count_search_result_downloads`, `next_search_result_slot_at`); lleno ⇒ `WAIT(until=slot)`.
7. **Reserva** — `PostgresYtmBudgetStore.try_reserve(klass=item.resolution_class)`. `SPACING` ⇒ `SPACING(wait_s)`;
   denegada ⇒ `NO_BUDGET`. Ninguna escribe en el ítem (§5).
8. **Expediente** — §1.2.
9. **`resolve_queued(case_id, cap=..., artwork_store=...)`**, y después `record_success()` / `record_rate_limited(jitter)`
   del disyuntor como `candidate_resolver.py:126-164` (de instancia, DM-6).
10. Traducción (§5) y asiento del ítem.

## 5. Tipo de salida y transiciones (pregunta 5)

```python
class LovedOutcomeKind(StrEnum):
    RESOLVED = "resolved"        # track_id; via r0|r2|mapping|r3
    NEEDS_PICK = "needs_pick"    # resolution_id
    NO_MATCH = "no_match"
    TRANSIENT = "transient"      # cuenta intento
    RATE_LIMITED = "rate_limited"# no cuenta; el runner acaba el turno
    NO_BUDGET = "no_budget"      # no cuenta
    SPACING = "spacing"          # no cuenta; wait_seconds
    WAIT = "wait"                # no cuenta; until (tope diario), sin duración, o expediente cerrado por otro camino
```

`FAILED` no es salida del resolvedor: lo decide la transición de `TRANSIENT` al llegar a 5.

| De `resolve_queued` | Salida |
|---|---|
| `RESOLVED_AUTO` (también `reused=True`), `track_id` | `RESOLVED` |
| `NEEDS_CHOICE` (incluye materialización rechazada ⇒ `allow_auto=False`) | `NEEDS_PICK(case_id)` |
| `NO_CANDIDATES` | `NO_MATCH` |
| `TRANSIENT_FAILURE` con `rate_limited` | `RATE_LIMITED` |
| `TRANSIENT_FAILURE` sin él | `TRANSIENT` |
| `QUEUED` con `daily_cap` | `WAIT(until=slot)` |
| `QUEUED` (superado u expediente ya no abierto) | `WAIT` sin fecha; el siguiente turno lo recoge por los pasos 3-4 |
| Excepción inesperada (no `DatabaseUnavailableError`) | `TRANSIENT` (mismo criterio que `playlist_import_runner.py:258-266`) |
| `DatabaseUnavailableError` | se propaga; el runner corta el turno |

**Transiciones en `lastfm_loved_item`** (métodos nuevos del store). Todas con `WHERE user_id AND artist_key AND
title_key AND resolution_state = 'pending_resolution'` y `updated_at = now()`; al salir de `pending_resolution`,
`transient_failures = 0` y `not_before = NULL` (spec §3.1):

| Salida | Escritura |
|---|---|
| `RESOLVED` | `resolution_state='resolved'`, `track_id`; `resolution_id` = el propio expediente sólo si lo resolvió R3 (`resolve_queued` sin `reused`); en R0/R2/mapeo, y también si `resolve_queued` o el paso 3 adoptaron un mapeo (el propio queda `expired`, `store.py:799`), `NULL`. Nunca el de otro usuario |
| `NEEDS_PICK` | `'needs_pick'`, `resolution_id` |
| `NO_MATCH` | `'no_match'` |
| `TRANSIENT` | `n = transient_failures + 1`; si `n >= 5` ⇒ `'failed'` (con `not_before = NULL`); si no, `transient_failures = n`, `not_before = now() + failure_backoff(n, jitter)` (`signal_turns.py:57-58,123-126`, 60 s doblando, tope 6 h) |
| `RATE_LIMITED`, `NO_BUDGET`, `SPACING`, `WAIT` sin fecha | **ninguna escritura**: no cuenta intento (ADR-0012:253) y no pone `not_before`, porque `has_reservable` (`loved_item_store.py:84-87`) dejaría de renovar el sello de demanda |
| `WAIT(until)` | sólo `not_before = until` |

`updated_at` importa para `failed`: `_RETRY_FAILED_AFTER_FULL_READ` (`loved_item_store.py:48-55`) compara
`last_success_at > item.updated_at`, así que el `UPDATE` que pone `failed` **tiene** que fijar `updated_at = now()`.

`lastfm_loved_sync.last_resolution_at = now()` (orden de DM-8) en la misma transacción de cada salida que gastó o
decidió algo (`RESOLVED`, `NEEDS_PICK`, `NO_MATCH`, `TRANSIENT`); no en las que no escriben. Lo escribe el store de S4b.

Nota para S5/S7: un ítem `resolved` sin `like_outcome` es estado intermedio. El runner debe barrerlo (además de los
`needs_pick` de S6), y la limpieza DM-8(4) no lo cubre si la clave desaparece antes del like: S5 lo aborta por la
comprobación (a) de DM-5 y el ítem se queda. Propuesta: añadir `resolved AND like_outcome IS NULL` a
`_REMOVE_UNLOVED_WITHOUT_LIKE` (cambio en S3) — decisión de diseño, no de producto.

## 6. Permisos (pregunta 6)

- Camino M20 (`match_resolution` `INSERT`, `UPDATE` de `state/resolved_by_stage/updated_at/chosen_video_id/track_id/
  failure_kind`, `match_candidate` `INSERT`, materialización, auditoría): ya lo usa el `api` (0012, 0015, 0043).
- `lastfm_loved_item`, `lastfm_loved_sync`, `ytm_background_budget`: 0048.
- **Gap encontrado:** R0 con `decided()` necesita `expires_at`; se evita con la consulta propia de §4.1 (sin cambio de
  permisos). Si se prefiere reutilizar `decided()`, hay que conceder `SELECT (expires_at)`.
- Si Q1 = A: `SELECT (artist_key, title_key, normalizer_version, duration_s, expires_at) ON lastfm_track_duration` a
  `melora_app`, y el `worker` necesita saber qué claves loved quieren duración (o lee `lastfm_loved_item`, que hoy no
  puede — ADR-0037 §3 dice «nada nuevo» para `melora_worker` — o se calcula desde `personalization_signal kind='loved'`,
  que sí lee). Si 0048 aún no está aplicada en la base del owner, va en 0048; si lo está, 0049 (comprobar
  `alembic current` en `melora` antes de decidir).

## 7. Piezas (pregunta 7), en orden

| Pieza | Contenido | Depende de |
|---|---|---|
| S4a | `loved_source_reference` (pura) + R0 loved (consulta propia) + uso de `exact_catalog_matches` + `find_resolved_mapping`: función «etapas gratuitas» que devuelve `RESOLVED(track_id, via)` o nada. Unitarias | — |
| S4b | Transiciones del store (§5): `settle_resolved/needs_pick/no_match/transient/defer` + `last_resolution_at`, y `LovedOutcome` + traducción pura desde `QueuedOutcome`. Unitarias de la traducción y del backoff | — |
| S4c | Expediente (§1.2: buscar propio abierto / insertar / apuntar el ítem, una transacción) | S4a |
| S4e | Tercera consulta de `list_own_open_picks` (§3). Unitarias | S4c |
| S4f | Duración para loved (si Q1 = A): grant + lista de deseados del `worker` + lectura en el `api` | **Q1** |
| S4d | `resolve_loved_item`: orquesta §4 (duración, tope, reserva, `resolve_queued`, disyuntor, traducción, asiento). Unitarias con dobles | S4a-c, (S4f), **Q1, Q2** |
| I-S4 | Integración (aparte, `test-verifier`): R0/R2/mapeo sin reserva; R3 con proveedor falso ⇒ `needs_pick` visible en Descargas; `choose` ⇒ `resolved_manual`, **ningún** `acquisition_job`; transitorio ×5 ⇒ `failed` con `updated_at`; dos usuarios reutilizan el mapeo; rol `melora_app` real | todas |

S4a, S4b, S4c y S4e no dependen de ninguna respuesta y pueden empezar ya.

## 8. Preguntas para el owner

- **Q1 (bloquea Alta por R3 y S4d).** Sin duración, R3 no puede dar Alta (§0). (A) Reutilizar la duración de M23b
  (`lastfm_track_duration` + `track.getInfo` desde el `worker`); los ítems esperan duración antes de reservar —
  **recomendada**, coherente con D-310; (B) aceptar que todo lo que llegue a R3 vaya a «Needs your pick»; (C) aceptar
  Alta sin duración para loved — contradice D-310. A cambia ADR-0037 §3 (permisos del `worker` o del `api`).
  - **Q1-bis (si A).** Cuando Last.fm no tiene duración para esa pista (fila nula; 45/50 y 46/50 la traían en M23b),
    ¿el ítem va igualmente a R3 y acaba en «Needs your pick» (el usuario aún puede elegir a mano), o directo a «couldn't
    be added» (`no_match`, sin gastar reserva, como DM-62 en mixes)? Recomendación: **a R3 ⇒ pick**, porque a
    diferencia de un mix aquí hay una persona que quiere esa canción.
- **Q2 (tope diario).** La materialización de loved, ¿cuenta contra el tope diario de resultados de búsqueda del usuario
  (100/día, como importaciones de M20; una importación grande dejaría al usuario sin poder confirmar búsquedas ese día y
  tardaría días) o va como actor de sistema sin tope (como mixes, ADR-0036 punto 15; requiere un parámetro nuevo en
  `resolve_queued` y acciones de auditoría nuevas)? Recomendación: **actor de sistema**, porque no es un clic del
  usuario y el ritmo ya lo pone el cupo de YouTube Music (30/h de loved).
- **Q3 (tarjeta).** Un pick descartado en «Needs your pick», ¿cuenta como «couldn't be added» (`no_match`)?
  Recomendación: sí.

## 9. S4f: duración para loved

Estado: **propuesta** (diseño de S4f, sin código). Base: D-316, ADR-0037 §8. Árbol medido en `bb34bf19`.

**Sustituye**, sólo para el caso «sin duración»: el paso 5 de §4 («sin fila ⇒ `WAIT` sin reservar»), la fila
«`WAIT` sin fecha ⇒ ninguna escritura» de §5 en lo que toca a la espera de duración, y la viñeta «Si Q1 = A» de §6. Lo
demás de §4-§6 sigue igual.

### 9.1 De dónde saca el `worker` las claves (pregunta 1)

**Decisión: de `lastfm_loved_item`, sólo ítems que el `api` ya intentó y dejó esperando duración.** Requiere un
`SELECT` por columnas nuevo para `melora_worker` (§9.4).

Descartado: `personalization_signal kind='loved'` anti-unido a `lastfm_track_duration`. Sin permiso nuevo, pero:

- **No termina nunca.** Cada loved, resuelto o no, vuelve a la lista cada vez que su fila de duración caduca (30 días
  con valor, 7 sin él, `track_duration_store.py:21-22`). La consulta sobre el ítem deja de pedir en cuanto el ítem sale
  de `pending_resolution`.
- **Pide antes de las etapas gratuitas.** R0, R2 y el mapeo (S4a) no necesitan duración; la vía de señales le
  preguntaría a Last.fm también por esas. Con el owner: 61 loved, 13 ya resueltos por S4a ⇒ 13 peticiones inútiles
  ahora y ~61 cada 30 días para siempre. En un usuario con miles de loved, miles.
- Volumen de la opción elegida para el owner: como mucho una petición por cada uno de los 48 que llegan a R3, una vez
  (más la renovación de los que sigan pendientes al caducar). El ritmo ya lo acotan los permisos del pacer y el tope de
  llamadas por turno (`signal_reader.py:286-296`, `calls_per_turn`); esto no añade un ritmo propio.

**Contrato del marcador (implícito, decisión propia):** un ítem «espera duración» si y sólo si

```
resolution_state = 'pending_resolution' AND not_before IS NOT NULL
AND normalizer_version = :normalizer_version
AND NOT EXISTS (fila vigente de lastfm_track_duration con esas claves y esa versión)
```

- `not_before IS NOT NULL` sólo lo escriben `WAIT(until)` y `TRANSIENT` (§5). Un `TRANSIENT` ya llegó a R3 y por tanto
  ya tenía duración vigente, así que el `NOT EXISTS` lo excluye; si su duración caducó entretanto, volver a pedirla es
  correcto. Q2 = actor de sistema elimina el `WAIT(until=slot)` del tope diario, así que hoy `WAIT(until)` sólo nace de
  la espera de duración.
- Por tanto un ítem recién sembrado (`not_before` NULL) **no** se pide: primero pasa por S4a. Esto evita la carrera
  «el `worker` pregunta por algo que R2 resuelve un segundo después».
- «Vigente» = lo mismo que `classify_duration` (`candidate_memory.py:56-74`): `d.normalizer_version = :normalizer_version
  AND d.expires_at > now()`. Una fila de otra versión cuenta como ausente y `record_from_track_info` la reescribe
  (`ON CONFLICT (artist_key, title_key)`, `track_duration_store.py:30`).
- **Regla para el futuro:** quien añada otra escritura de `not_before` sobre un ítem pendiente sin duración debe saber
  que con ello lo apunta a la lista del `worker`. Alternativa explícita descartada: una columna `awaiting_duration_at`
  en 0049; más clara, pero añade esquema, una transición más en S4b y otro `UPDATE` que mantener coherente con
  `not_before`, para distinguir un caso que hoy no existe.

El fragmento vive **una vez** como constante SQL (`LOVED_AWAITING_DURATION_SQL`, alias `item`, parámetro
`:normalizer_version`) en un módulo nuevo `lastfm/loved_duration_demand.py`, y lo importan la lista y el claim, igual
que `GRAPH_WORK_PENDING_SQL` (`signal_turn_store.py:19,55`), para que no diverjan.

### 9.2 Dónde se engancha en el `worker` (pregunta 2)

Dos cambios en código aprobado de M23b, ninguno en `signal_reader.py`:

1. **Claim** (`signal_turn_store.py:43-46`). `_DURATION_DEMAND_SQL` pasa a

   ```
   OR ((EXISTS (... mix.demand <> 'none' ...)
        OR EXISTS (SELECT 1 FROM lastfm_loved_item item
                   WHERE item.user_id = link.user_id AND <LOVED_AWAITING_DURATION_SQL>))
       AND NOT (link.user_id = ANY(CAST(:idle_users AS uuid[]))))
   ```

   La exclusión de `idle_users` cubre **las dos** ramas: sin ella un usuario cuyas claves loved están todas aplazadas en
   memoria (`_duration_deferred`, `signal_reader.py:489-491`) reclamaría turno vacío en cada ciclo. `claim_turn`
   añade `normalizer_version = NORMALIZER_VERSION` a `params` sólo cuando `duration_demand` (como ya hace con
   `idle_users`, `:89-91`). Sin ítems loved esperando, el `EXISTS` nuevo es falso y el claim se comporta como hoy.
2. **Lista de deseados** (composición en `worker/main.py:284-290`). El `duration_demand` que recibe `SignalReader` pasa
   de `partial(wanted_durations_for, ...)` a una función que concatena **primero** las de mixes y **después** las
   loved, sin repetir clave:

   ```sql
   SELECT item.artist_key, item.title_key, item.artist_name, item.title
   FROM lastfm_loved_item item
   WHERE item.user_id = :user_id AND <LOVED_AWAITING_DURATION_SQL>
   ORDER BY CASE WHEN item.resolution_class = 'loved_incremental' THEN 0 ELSE 1 END,
            item.first_seen_at, item.artist_key, item.title_key
   LIMIT :limit            -- LOVED_DURATION_BATCH = 50
   ```

   Cada fila ⇒ `DurationRequest((artist_key, title_key), artist_name, title)` (`duration_demand.py:21-25`): se pregunta
   a Last.fm con los nombres tal como los lista él. El orden replica `_NEXT_BATCH` (`loved_item_store.py:71-83`). El
   `LIMIT` sólo acota memoria y la consulta; el ritmo real lo pone `calls_per_turn`. `wanted_durations_for` ya devuelve
   `()` sin fila de `mix_generation_state` (`generation_state_store.py:118-123`), así que un usuario sólo-loved funciona.
   Mixes primero: con cero ítems loved el resultado es idéntico al de hoy (la prueba de ADR-0037 «sin loved da lo
   mismo»).

Todo lo demás lo reutiliza tal cual: `_pending_durations` (aplazados, reposo `DURATION_IDLE`, `_graph_frozen`),
`_read_duration` (`autocorrect=0`, error 6 ⇒ fila nula), `_store_duration` y `record_from_track_info`.

### 9.3 Cómo lo lee el `api` y qué hace S4d (pregunta 3)

**Reutilizar `PostgresCandidateMemoryStore.durations([key])` + `classify_duration` sin cambios.** `_SELECT_DURATIONS`
(`candidate_memory_store.py:47-51`) lee exactamente `artist_key, title_key, normalizer_version, duration_s, expires_at`
(y `now()`, que no necesita permiso) ⇒ eso es lo que concede 0049, nada más (no `source` ni `checked_at`).

Paso 5 de §4, sustituido:

| `DurationState` | S4d |
|---|---|
| `Seconds(v)` | sigue a la reserva; el expediente lleva `target_duration_s = v` (§1.2 paso 2) |
| `NoDuration` | sigue a la reserva con `target_duration_s = NULL` ⇒ R3 sin Alta posible ⇒ «Needs your pick» (D-316 Q1-bis) |
| `Unqueried` (sin fila, caducada u otra versión) | `WAIT(until = now + LOVED_DURATION_WAIT)`, `LOVED_DURATION_WAIT = 5 min`; **sin reserva**, sin contar intento, sin `last_resolution_at` |

`WAIT(until)` ya existe en §5 («sólo `not_before = until`»), así que S4b no necesita transición nueva.

**Por qué escribir `not_before` y no «ninguna escritura»:** con `not_before` NULL el ítem sigue en `_ELIGIBLE`
(`loved_item_store.py:66`), `has_reservable` da verdadero, el runner renueva el sello de demanda loved y
`_ANY_LOVED_DEMAND` (`ytm_budget_store.py:74-78`) deja a los mixes sin el cubo común mientras se espera a Last.fm, que
puede tardar. Con `not_before` futuro el ítem sale de `_ELIGIBLE`, el sello caduca y los mixes siguen. Además
`not_before` es el marcador de §9.1.

Contrapartidas, aceptadas:

- **Latencia**: peor caso ≈ `DURATION_IDLE` (10 min, `signal_reader.py:101`, si el usuario estaba en reposo cuando el
  `api` escribió la espera) + `LOVED_DURATION_WAIT` (5 min, hasta que el `api` vuelve a mirar) + el ritmo del pacer.
  Menor que el ritmo del cubo loved (30/h) en una carga inicial, así que no se nota en la tarjeta.
- **Relecturas**: el `api` repite S4a (lecturas baratas) cada 5 min por ítem en espera.
- Mientras todos esperan, los mixes pueden gastar el cubo común; el subcubo loved es propio (0048) y no se pierde.

5 min y no 10: el primer término (reposo del `worker`) no depende de esto; el segundo sí, y acortarlo no cuesta más
que relecturas. Por debajo de ~1 min no aporta nada frente al pacer. Decisión propia.

### 9.4 Migración 0049 (pregunta 4)

`0049_loved_duration_grants`, `down_revision = "0048_lastfm_loved_sync"`. **Sólo permisos**, sin esquema ni índices:
el `user_id` de la lista y del claim es prefijo de `pk_lastfm_loved_item`.

```python
_DURATION_API_COLUMNS = "artist_key, title_key, normalizer_version, duration_s, expires_at"
_LOVED_WORKER_COLUMNS = (
    "user_id, artist_key, title_key, artist_name, title, normalizer_version, "
    "resolution_class, resolution_state, not_before, first_seen_at"
)
# upgrade
GRANT SELECT (<_DURATION_API_COLUMNS>) ON lastfm_track_duration TO "<app_role>"
GRANT SELECT (<_LOVED_WORKER_COLUMNS>) ON lastfm_loved_item TO "<worker_role>"
# downgrade, en orden inverso
REVOKE SELECT (<_LOVED_WORKER_COLUMNS>) ON lastfm_loved_item FROM "<worker_role>"
REVOKE SELECT (<_DURATION_API_COLUMNS>) ON lastfm_track_duration FROM "<app_role>"
```

Roles con `validate_role_name(load_settings().db_app.user)` y `...db_worker.user`, como 0047:101 y 0048:70.

- El `worker` **no** necesita nada sobre `lastfm_track_duration`: es tabla suya de 0047 (`_NEW_TABLES`, `:85`;
  `_WORKER_FULL_TABLES`, `:91`).
- Privacidad: nombres y claves son los que el propio `worker` escribió en `personalization_signal`; lo nuevo que ve es
  `resolution_state`, `resolution_class`, `not_before` y `first_seen_at`. Ni `track_id`, ni `resolution_id`, ni
  `like_outcome`, ni escritura.
- `melora_app` lee duraciones compartidas sin usuario (la duración de una pista no es dato privado,
  `track_duration_store.py:3-4`).
- La pieza de la migración corre la batería de integración **completa** (`.claude/rules/server.md`). No crea tablas, así
  que no toca el `TRUNCATE` de `test_owner_bootstrap.py`. M22b-2 pasa a 0050 (ADR-0037 §8).

### 9.5 Piezas, en orden

| Pieza | Contenido | Pruebas | Depende de |
|---|---|---|---|
| S4f-1 | Migración 0049 (§9.4) | upgrade/downgrade en `melora_ci` + batería completa | — |
| S4f-2 | `lastfm/loved_duration_demand.py`: `LOVED_AWAITING_DURATION_SQL`, store `wanted(user_id)` (§9.2.2) y función pura de fusión (mixes primero, sin repetir clave). Inerte: nadie la llama aún | unitarias de la fusión (vacía ⇒ idéntica a mixes; repetida ⇒ una; orden) | — |
| S4f-3 | Claim (§9.2.1) + composición en `worker/main.py` | unitarias: SQL del claim con y sin `duration_demand`, `params` con `normalizer_version` sólo con demanda | S4f-2 |
| S4b | (ya planificada) `WAIT(until)` ⇒ `not_before = until` cubre la espera | — | — |
| S4d | Paso 5 según §9.3 con `durations()` + `classify_duration`; `LOVED_DURATION_WAIT` | unitarias con dobles de los tres estados | S4a-c, S4f-1 |
| I-S4f | Integración (aparte, `test-verifier`): `melora_app` real lee `durations()`; `melora_worker` real lee la lista; ítem recién sembrado **no** aparece, ítem con `WAIT` sí, con fila vigente no; claim elige a un usuario sólo-loved esperando y no a uno con todo resuelto; sin loved el claim y la lista de mixes no cambian; `idle_users` lo excluye | — | S4f-1..3 |

Para la prueba del owner: `api` **y** `worker` reconstruidos juntos (la imagen no recoge commits).

### 9.6 Preguntas abiertas

- **S4f-Q1 (visible para el usuario).** Una duración que nunca llega: el `worker` aplaza en memoria con backoff y no se
  rinde salvo con error 6 (fila nula), así que un `MALFORMED` persistente, o Last.fm caído mucho tiempo, deja el ítem en
  espera indefinida, sin reservar ni aparecer en la tarjeta como pick. Un techo (p. ej. tratar como `NoDuration` tras N
  horas esperando) lo convertiría en «Needs your pick». Medible desde `first_seen_at`/`updated_at`. Recomendación: sin
  techo por ahora (igual que mixes, D-310) y registrar el recuento de ítems en espera; pero es decisión del owner.
- **S4f-Q2 (diseño).** Un ítem con `normalizer_version` distinta de la actual: el `worker` no lo pide (filtro de §9.1) y
  el `api` vería `Unqueried` para siempre ⇒ espera indefinida. Hoy no ocurre (una sola versión; el ítem copia la de la
  señal, `loved_item_store.py:24-33`). Propuesta: S4d trata un ítem de versión vieja como `NoDuration` (va a R3 ⇒ pick),
  o el cambio de normalizador re-siembra los ítems. Dejarlo decidido antes de un futuro cambio de versión.

**Decisión del orquestador sobre S4f-Q2 (2026-11-04):** un ítem con una `normalizer_version` distinta de la actual se
trata como `NoDuration` (va a YouTube Music y acaba en «Needs your pick»), no se queda esperando. Es la opción sin
esquema nuevo y no deja ningún ítem atascado; hoy sólo hay una versión, así que no cambia nada medible. S4f-Q1 se le
pregunta al owner.

**S4f-Q1 decidida (D-317, 2026-11-04): límite de 24 h.** Cambios sobre §9 (decisión del orquestador para cumplirla):

- 0049 añade `lastfm_loved_item.awaiting_duration_since timestamptz null`, además de los permisos. `melora_worker` lo
  lee (se suma a su `SELECT` de columnas). Se cuenta desde que el ítem empieza a esperar, no desde `first_seen_at`: en
  una importación grande un ítem puede esperar cupo más de un día antes de llegar a pedir duración.
- **Esperando duración** = `pending_resolution AND awaiting_duration_since IS NOT NULL`, en vez de la heurística de
  `not_before` de §9: es explícita y no se confunde con el backoff de un transitorio. `LOVED_AWAITING_DURATION_SQL` la usa.
- S4d, con `Unqueried`: si `awaiting_duration_since` es nulo o tiene menos de 24 h (`LOVED_DURATION_WAIT_LIMIT`),
  `WAIT(until = now + 5 min)` y el asiento pone `awaiting_duration_since = COALESCE(awaiting_duration_since, now())`;
  si pasa de 24 h, se trata como `NoDuration` (reserva y busca con duración nula).
- Al salir de `pending_resolution` se pone a NULL junto con `transient_failures` y `not_before`. Es un cambio pequeño en
  `settle` (S4b2): pieza propia antes de S4d.

**A10 (auditoría de S4, 2026-11-04):** la lista de columnas del `worker` de §9.4 queda sin `not_before`. Con D-317 el
marcador de espera es `awaiting_duration_since` y ninguna consulta del `worker` lee `not_before`. La 0049 se corrigió en
su sitio porque sólo estaba aplicada en `melora_ci`.
