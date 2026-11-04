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
