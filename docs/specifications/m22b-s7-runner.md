# M22b S7 — `LovedSyncRunner` (diseño)

Estado: **completo, pendiente de revisión del orquestador** (2026-11-04). Sin código. Base: spec
`m22b-loved-sync.md` (DM-6, DM-7, DM-8, DM-10, DM-11, §6), ADR-0037 §1 y §6, filas S7 de
`docs/quality/m22b-review-audit.md`. Las decisiones marcadas **[propia]** son internas y del arquitecto; no son
estándar ni del owner.

Decisiones de partida (del encargo, no se reabren): runner en `api` con engine app y lock 13 de sesión; evento
`lastfm.loved_sync.changed {state}` por canal propio + listener; escritor del like en el paso 3 justo después de
`settle_resolved_picks`, barriendo también los `resolved AND like_outcome IS NULL`; `ABORTED_UNLINKED` ≡
`NOT_APPLICABLE`; `initial_completed_at` evaluado en el mismo turno, después de sembrar.

---

## 1. Forma del runner

Copia de `PlaylistImportRunner` (`library/playlist_import_runner.py:90-151`):

- `run_forever(runner, settings, sleep)` idéntico a `playlist_import_runner.py:90-103`: turno, `except Exception` con
  log, `sleep(interval)`. `CancelledError` sale (parada).
- `run_turn()` abre `try_hold_loved_sync_runner_lock(engine)` (clave 13, nueva, gemela de
  `data/advisory_lock.py:361-382`). Sin clave ⇒ `lock_skipped=True` y vuelve. Con clave, la conexión del lock
  (AUTOCOMMIT) **sólo lee**: `SELECT now()` (`playlist_import_runner.py:144`) y nada más. Cada escritura va en la
  transacción corta que abre cada método del store (`loved_item_store.py:197, 211, 224, 237, 250, 263, 278`) o del
  escritor (`loved_like_writer.py:60`).
- **Orden del turno [propia, obligatoria]:** **fase A** (pasos 1-5) para **todos** los usuarios, y **después** la
  **fase B** (paso 6, global). No se entrelaza por usuario: el paso 4 de un usuario desvinculado tiene que haber
  borrado sus pendientes antes de que el paso 6 global pueda elegirlos (R19).
- `LovedSyncRunnerSettings` (dataclass congelada, como `playlist_import_runner.py:53-68`):
  `interval_seconds=30`, `resolutions_per_turn=20` (DM-8), `resolve_timeout_seconds=60` (lo recibe `LovedResolver`,
  `loved_resolver.py:52,126`), `resolution_step_budget_seconds=120` **[propia]**, `spacing_retry_max=1` **[propia]**,
  `enabled=True`.
- **Cadencia efectiva** = `interval_seconds` + duración del turno (`run_forever` duerme *después*, no hay solape). Con 20
  ítems × 5 s de espaciado (`ytm_budget_store.py:23`) el paso 6 ya pasa de 30 s; por eso el tope de tiempo del paso 6
  (§2.2): al superarlo no se empieza otro ítem.
- **Logs [F6]:** nunca el `LovedItem` (su `repr` lleva nombres, `loved_item_store.py:177-188`). Sólo contadores del
  `LovedTurnResult` y nombres de tipo de excepción, como `loved_resolver.py:131`.
- **`now`:** el que se pasa a `resolve`/`settle` es el `now()` de la base leído en la conexión del lock justo antes de
  cada ítem. `awaiting_duration_since` se fija con `now()` de la base (`loved_item_store.py:168-170`) y se compara con
  el `now` pasado (`loved_resolver.py:110-113`); un reloj de Python mezclaría relojes. `jitter` = `random.random()`
  inyectable.

### 1.1 Resultado del turno

`LovedTurnResult` (mutable, como `RunnerTurnResult`, `playlist_import_runner.py:71-87`): `lock_skipped`, `users`,
`seeded`, `marked_removed`, `unmarked_removed`, `picks_settled`, `picks_closed`, `likes_imported`, `likes_already`,
`likes_not_applicable`, `likes_signal_gone`, `removed`, `retried_failed`, `initial_completed`, `resolved`,
`needs_pick`, `no_match`, `transient`, `no_budget`, `spacing`, `waits`, `provider_halted`, `step_budget_exhausted`,
`errors`, `notifications` (cuenta avisos enviados, no usuarios distintos). Sólo enteros y booleanos.

---

## 2. (a) El turno

### 2.1 Fase A — turno por usuario

Para cada `user_id` de `users_to_sync()` (`loved_item_store.py:310-314`; incluye a quien vació sus loved, R10). Un
fallo de un usuario (`SQLAlchemyError` o `Exception`) se registra con su tipo, `errors += 1`, y se pasa al siguiente;
`DatabaseUnavailableError` corta la fase A y salta la B (si no hay base, no hay nada útil que hacer). `changed[user]`
se pone a `True` si **cualquier** paso marca «cambia la tarjeta»; al acabar los pasos del usuario, si `changed`, se
emite el aviso (§6). **[propia, S7-1b]** También si el usuario falló a mitad: lo ya escrito está confirmado (cada paso
es su transacción), así que se avisa antes de pasar al siguiente. Con `DatabaseUnavailableError`, no.

| # | Paso (DM-8) | Llamada | Frontera de transacción | Cambia la tarjeta si… |
|---|---|---|---|---|
| 0 | Hora de referencia | `SELECT now()` en la conexión del lock ⇒ `seeded_before` | lectura AUTOCOMMIT | — |
| 1 | Sembrar | `seed_user(user)` (`loved_item_store.py:195-207`) | 1 tx: fila de sync + `INSERT … ON CONFLICT DO NOTHING` | `rowcount > 0` (`total`, `pending`) |
| 1b | Importación inicial (DM-10, R14) | `mark_initial_completed(user, seeded_before)` **(nuevo, pieza S7-b)** | 1 tx: un `UPDATE … WHERE initial_completed_at IS NULL AND …` | `True` (estado `importing` → otro) |
| 2 | Reconciliar DM-7 | `reconcile_removed_locally(user)` (`:261-266`) | 1 tx: marcar + desmarcar | `marked + unmarked > 0` (`added`) |
| 3a | Picks resueltos | `settle_resolved_picks(user)` (`:222-233`) | 1 tx | `> 0` (`needs_pick`) |
| 3b | Picks abandonados (D-316 Q4) | `close_abandoned_picks(user)` (`:235-246`) | 1 tx | `> 0` (`needs_pick`, `not_found`) |
| 3c | Escritor del like | `resolved_without_like(user)` **(nuevo, pieza S7-a)** y, por cada clave, `LovedLikeWriter.apply_like(user, artist_key, title_key)` (`loved_like_writer.py:58-83`) | 1 tx **por ítem** (la del escritor) | resultado `IMPORTED`, `ALREADY_LIKED` o `ABORTED_SIGNAL_GONE`. **No** `NOT_APPLICABLE` ni `ABORTED_UNLINKED` (R44: mismo trato, sin aviso, mismo contador) |
| 4 | Limpiar lo desamado sin like | `remove_unloved_without_like(user)` (`:209-220`) | 1 tx | `> 0` (`total`, cualquier contador) |
| 5 | Reintento de `failed` tras `loved_full` | `retry_failed_after_full_read(user)` (`:248-259`) | 1 tx | `> 0` (`failed` → `pending`) |

Notas de la fase A:

- **3b antes de 4 a propósito:** 3b convierte en `no_match` un `needs_pick` con expediente ajeno o cerrado
  (`loved_item_store.py:74-83`), y 4 borra `no_match` cuya clave ya no está (`:45`). Con ese orden el filtro de A24 en 4
  (pieza S7-e) no deja nada atrás.
- **3c sólo con lo que S5/S6 dejan `resolved` y sin `like_outcome`.** `ABORTED_SIGNAL_GONE` deja el ítem `resolved`
  sin like; el paso 4 del **mismo** turno lo borra (`loved_item_store.py:49`). El escritor bloquea vínculo `FOR SHARE`
  y luego ítem `FOR UPDATE` (`loved_like_writer.py:63, 66`), el mismo orden que `signal_purge`; no toma la clave 5 ni
  ninguna otra, así que no hay orden de claves que respetar con la 13 (que no está en ninguna transacción).
- **Usuario desvinculado (R19):** sus señales ya no existen (las borra la desvinculación), así que 1 no siembra, 3c
  devuelve `ABORTED_UNLINKED` (`loved_like_writer.py:64-65`) y 4 borra todo lo que no tiene like. Nada de la fase A
  llama a Last.fm, y como la fase B corre **después**, sus pendientes ya no existen cuando se elige el lote. No hace
  falta filtro de vínculo en `_NEXT_BATCH`. Borrar `lastfm_loved_sync` sigue siendo S8.
- **1b — condición exacta** **[propia sobre DM-10]**: marca `initial_completed_at = now()` si (i) es nulo, (ii) existe
  `lastfm_signal_sync` `loved_full` del usuario con `last_outcome IN ('ok','empty','malformed')` (R55, R80) y
  `last_success_at <= :seeded_before`. Se acepta `malformed` porque, sin ello, un `malformed` persistente dejaría la
  importación en `importing` para siempre. Con un `malformed` transitorio la marca puede llegar antes de que el
  siguiente barrido completo (que se reprograma pronto) siembre lo que faltaba, y entonces vuelve a haber pendientes.
  S9: un `loved_full` con `malformed` persistente no puede mostrar «al día». La (ii) **no** demuestra que las páginas estén sembradas (R54):
  `last_success_at` es reloj del worker y anterior a su commit. Lo que cierra R14 es la (iv), junto con la (iii):
  (iii) no hay ítem `pending_resolution`, (iv) no hay clave en `personalization_signal` `kind='loved'` sin ítem. El
  `UPDATE` fija también `updated_at = now()` (R58).
  `needs_pick`, `no_match`, `failed` y `resolved` sin like **no** bloquean: DM-10 sólo cuenta `pending_resolution`.
  Permisos: `melora_app` lee esas columnas de `lastfm_signal_sync` y `personalization_signal` y actualiza
  `lastfm_loved_sync` (spec §3.4, filas 189-191). Consecuencia: como 1 corre antes que 1b en el mismo turno, un ítem
  recién sembrado bloquea la marca, y lo que se siembre **después** de marcada entra como `loved_incremental`
  (`loved_item_store.py:30-31`).

### 2.2 Fase B — resolución global (DM-8 paso 6)

1. `batch = next_batch(settings.resolutions_per_turn)` (`loved_item_store.py:316-337`): incrementales antes que bulk,
   un ítem por usuario y ronda, usuarios por `last_resolution_at NULLS FIRST` (`:110-126`). Es la única lectura entre
   usuarios; cada `LovedItem` lleva su `user_id` y toda escritura posterior filtra por él (`:134-137`, F5). No bloquea
   filas: la exclusión la da la clave 13 (R13).
2. Por cada ítem, mientras no se haya agotado `resolution_step_budget_seconds`:
   - `now` = `SELECT now()` en la conexión del lock.
   - `result = await resolver.resolve(item, now=now, jitter=jitter)` (`loved_resolver.py:63-67`). El resolvedor ya
     asienta (`settle`) dentro; el runner **no** vuelve a asentar salvo en la red de seguridad de abajo. Hoy `resolve`
     devuelve sólo la salida y descarta el booleano de `settle` (`loved_resolver.py:66`); la pieza S7-r3 lo expone
     (`ResolveResult(outcome, settled)`).
   - La **renovación del sello de demanda** no la hace el runner: va dentro de `_decide`, inmediatamente antes de
     `try_reserve` (`loved_resolver.py:90`), pieza S7-r1. Motivo: renovar antes de `resolve` sella demanda para ítems
     que luego salen por R0/R2 (`:72-79`) o por la espera de duración (`:84-88`) y nunca reservan, y eso bloquea los
     mixes 2 min sin causa (A6, en su lectura estricta). `has_reservable` (`loved_item_store.py:339-343`) queda como
     oráculo de pruebas; el runner no lo llama.
   - Según `outcome.kind`:

| Salida | Qué hace el runner | ¿Aviso? |
|---|---|---|
| `RESOLVED`, `NEEDS_PICK`, `NO_MATCH`, `TRANSIENT` (reintento o `failed`) | contar y seguir | si `settled` es `True` |
| `WAIT` con fecha | contar (`waits`) y seguir | no (una espera no cambia ningún contador de la tarjeta) |
| `NO_BUDGET` | contar y **seguir** (los siguientes pueden salir gratis por R0/R2) | no (`settle` no escribe, `loved_item_store.py:163, 275-276`) |
| `SPACING` | dormir `min(wait_seconds, 5)` y reintentar **el mismo ítem** una vez (`spacing_retry_max`); si vuelve `SPACING`, seguir con el siguiente | no |
| `RATE_LIMITED` | el resolvedor ya abrió el disyuntor (`loved_resolver.py:137-139`); `provider_halted=True` y **cortar** la fase B (como `playlist_import_runner.py:275-278`) | no |
| `WAIT` sin fecha | contar (`waits`) y seguir; ver §4.2 (A11/R22) | no |
| excepción ≠ `DatabaseUnavailableError` | **red de seguridad F1**: `item_store.settle(item, LovedOutcome(TRANSIENT), now=now, jitter=jitter)` en un `try` propio; si también falla, log del tipo y cortar la fase B. `errors += 1` | si el `settle` de red devolvió `True` |
| `DatabaseUnavailableError` | cortar la fase B, `errors += 1`. El ítem queda sin `not_before`, pero el sello de demanda caduca a los 2 min sin renovación (`ytm_budget_store.py:27`), así que no bloquea los mixes | no |

3. **R16 (aceptado):** sin reserva, el `settle` no escribe y el mismo lote sale en el turno siguiente; los resolubles
   gratis que van detrás esperan. Se acepta: el subcubo de loved rinde ≥ 30/h (DM-6), así que la cabeza avanza al
   menos un ítem cada ~2 min y el retraso es de latencia, no de pérdida; con el disyuntor abierto todo espera igual.
   Seguir iterando tras `NO_BUDGET` (tabla) ya deja pasar los gratis que están **dentro** del lote.
4. **F2:** el reintento de `failed` pone el contador a 0 una vez por `loved_full` (`loved_item_store.py:52-59`); con
   el tope de 20 por turno y el backoff de `settle` (`:295-303`) no hay bucle.

### 2.3 Arranque y parada

- `_start_loved_sync_runner(app)` en `interfaces/http/app.py`, junto a `_start_playlist_import_runner`
  (`app.py:358-367`) y arrancado en `_close_services_on_shutdown` tras `import_runner_task` (`app.py:450`); parada con
  `_stop_task` (`app.py:390-397`). Lee `app.state.loved_sync_runner` y `app.state.loved_sync_runner_settings`; si falta
  alguno o `enabled` es falso, no arranca.
- Construcción en `create_app`: **un solo** `AsyncEngine` app para `LovedItemStore`, `LovedCaseStore`,
  `LovedLikeWriter`, `PostgresCandidateMemoryStore`, `PostgresYtmBudgetStore` y la clave 13 (R33, A20).
  `PostgresYtmBudgetStore(engine)` **sin** argumentos con nombre (`ytm_budget_store.py:134-143`), para que el `api` y
  el `worker` tengan el mismo ritmo y capacidad (A7). El `resolution_service` es el de `app.state` (el que ya usa M20);
  no se crea otro.
- Clave 13: constantes `LOVED_SYNC_RUNNER_LOCK_CLASSID = 13`, `…_OBJID = 0`, función
  `try_hold_loved_sync_runner_lock` copia literal de `advisory_lock.py:361-382` (AUTOCOMMIT, invalidar si soltar
  falla). Fila 13 en `docs/specifications/advisory-lock-keys.md`, calcada de la fila 12 (`:37`) con su frase de
  seguridad (soltar en `finally`, invalidar la conexión si falla), referencia M22b DM-8, y diciendo que las escrituras
  van en transacciones aparte **sin** clave 5.

---

## 3. (b) Matriz de criterios

Filas de `s7_criterios.txt` (número = línea de `docs/quality/m22b-review-audit.md`).

| Fila | Id | Lo cierra | Prueba que lo demuestra |
|---|---|---|---|
| 43 | A6 | S7-r1 (renovar dentro de `_decide` justo antes de `try_reserve`); el reparto por usuario ya está en `_NEXT_BATCH` (`loved_item_store.py:114-126`) | unidad S7-r1: R0/R2 y espera de duración **no** renuevan; con reserva sí, antes de `try_reserve`. I2b: el sello caduca si el runner para |
| 44 | A7 | §2.3, construcción sin argumentos | arquitectura en S7-3 (inspección de la llamada en `app.py`) |
| 91 | F1 | §2.2, red de seguridad en excepción + S7-r2 (`WAIT` sin fecha tras reserva) | unidad S7-2 con resolvedor que lanza ⇒ `settle(TRANSIENT)` llamado; I2b: tras la excepción `has_reservable` es `False` |
| 92 | F2 | §2.2 punto 4 | aceptado (información), sin prueba nueva |
| 95 | F5 | el store ya filtra por `user_id` y recomprueba `pending_resolution` (`loved_item_store.py:134-137`); toda la limpieza dentro de la clave 13 (§1) | I2c (dos usuarios) |
| 96 | F6 | §1 logs | unidad S7-2: `caplog` no contiene `artist_name` ni `title` de un ítem de prueba |
| 105 | R13 | §2.2 punto 1: `next_batch` sólo se llama con la clave 13 | I2c: dos `run_turn` concurrentes, uno sale con `lock_skipped` |
| 108 | R16 | §2.2 punto 3, **aceptado** | unidad S7-2: tras `NO_BUDGET` se sigue con el siguiente ítem |
| 120 | R19 | §2.1 nota «usuario desvinculado» (fase A completa antes de B). S8 queda para la purga | I2c: usuario sin vínculo ni señales ⇒ sus ítems sin like desaparecen y el resolvedor no lo ve |
| 143 | R22 | §4.2: `open_case`→None aceptado; `QUEUED` por carrera, S7-r2 | unidad S7-r2 |
| 150 | A11 | §4.2, aceptado | — |
| 153 | A14 | nadie fuera del runner construye ni llama a `LovedResolver` | arquitectura en S7-3 (sólo el módulo del runner y `create_app` lo importan); I2b: `resolve_queued(cap=0)` sin `system_actor` no materializa |
| 164 | R33 | §2.3: engine app | I2a con `melora_app` real |
| 197 | R35 | §4.1, piezas S7-r35a y S7-r35b | unidad S7-r35b en rojo antes del cambio |
| 222 | — (upsert con worker) | §2.3: engine app | I2a: `apply_like` con `melora_app` escribe `lastfm_love_sent` |
| 234 | R44 | §2.1 paso 3c: mismo trato | unidad S7-1: los dos resultados ⇒ mismo contador, sin aviso |
| 236 | A20 | §2.3 construye `LovedLikeWriter` con engine app | I2a |
| 271 | R50/A23 | §2.1 paso 3c y §6 | unidad S7-1 (aviso por paso), I2d (aviso real) |
| 285 | A24 | pieza S7-e: `AND resolution.requested_by_user_id = :user_id` en el `EXISTS` de `loved_item_store.py:47-48` | unidad de la SQL + I2a (expediente ajeno cerrado: 3b lo pasa a `no_match`, 4 lo borra) |
| 106 | R14 | §2.1 paso 1b, condiciones (ii) y (iv) | I2c: `loved_full` con éxito escrito **después** de `seeded_before` ⇒ no marca |
| 146 | R25 | ya cerrado en S5: `resolve_live_track_id` (`loved_like_writer.py:71`) | I2a: pista fusionada ⇒ like sobre la viva |

---

## 4. (c) Decisiones sobre R35 y A11/R22

### 4.1 R35 — el resolvedor no mira el booleano del cierre

**Camino concreto.** `_NEXT_BATCH` sólo elige `pending_resolution` (`loved_item_store.py:109`) y un `NEEDS_PICK`
asentado saca el ítem de ahí (`:144-147`). Para que un ítem **pendiente** tenga un expediente propio `needs_choice` que
el usuario pueda elegir, hace falta que un intento anterior llegara a `needs_choice` y **no** asentara `NEEDS_PICK`:
`open_case` ya apuntó el ítem al expediente (`loved_case_store.py:135-145`), `resolve_queued` lo dejó `needs_choice`, y
luego el `settle` no ocurrió (caída del proceso, o `DatabaseUnavailableError` que se propaga sin asentar,
`loved_resolver.py:64, 128-129`) o el runner aplicó la red F1 `TRANSIENT`. En el siguiente intento,
`find_open_case` (`loved_resolver.py:70`) lo ve abierto; si entre esa lectura y `expire_*` (`:76-78`) el usuario elige
en «Needs your pick», `expire_with_mapping` devuelve `False` (`loved_case_store.py:113-114, 127-128`) y el resolvedor
asienta `RESOLVED` con la pista del mapeo (`loved_resolver.py:79`), no la elegida. Tampoco lo recoge el paso 3a, que
exige `needs_pick` (`loved_item_store.py:66`).

**Decisión [propia]:** releer el expediente en la rama `False`. Opción descartada: `WAIT` sin escribir + ampliar el paso
3a a pendientes con expediente propio resuelto a mano, porque toca la SQL de S6 (`loved_item_store.py:63-70`) para un
caso que sólo nace en el resolvedor.

- **S7-r35a** (case store): `LovedCaseStore.closed_case_pick(item, case_id) -> uuid | None`: devuelve `track_id` si
  el expediente `case_id` es de `item.user_id` y está `resolved_manual` o `resolved_auto` con `track_id`; si no,
  `None`. Hoy no existe ningún lector de expedientes cerrados (`loved_case_store.py:84-148` sólo tiene
  `find_open_case`, `expire_*`, `open_case`).
- **S7-r35b** (resolvedor): en `loved_resolver.py:74-79`, si `expire_*` devuelve `False`, llamar a
  `closed_case_pick`. Con pista ⇒ `LovedOutcome(RESOLVED, track_id=<la elegida>, resolution_id=case_id, own_case=True)`.
  Sin pista (descartado/caducado por otro camino) ⇒ seguir con el `hit` como hoy. **Prueba en rojo obligatoria**: doble
  de case store con `expire_with_mapping → False` y `closed_case_pick → T_elegida`, `hit.track_id = T_mapeo`; hoy sale
  `T_mapeo`, tras el cambio `T_elegida`. Pegar la salida roja; revertir la mutación antes de informar.

### 4.2 A11 / R22 — reserva gastada sin `not_before`

**Hecho:** no hay primitiva para devolver una reserva (`ytm_budget_store.py:152-200`: sólo `try_reserve`,
`renew_loved_demand`, `record_rate_limited`, `record_success`).

- **`open_case` → `None` tras reservar (`loved_resolver.py:96-98`): aceptado.** `open_case` sólo devuelve `None` cuando
  el ítem ya no está pendiente (`loved_case_store.py:144-148`), así que **no** hay patrón F1: el ítem no cuenta para
  `has_reservable` ni se vuelve a elegir. Se pierde una ficha (de 120/h) en una carrera que, bajo la clave 13, sólo
  puede abrir una escritura ajena al runner (p. ej. la purga del desvincular, S8). Añadir una devolución abriría un
  segundo escritor de fichas que tendría que convivir con el espaciado atómico de `_RESERVE`
  (`ytm_budget_store.py:86-102`): más superficie que la ficha que salva. Alternativa considerada y descartada:
  `open_case` antes de `try_reserve`; crea expedientes `queued` sin cupo para cada ítem sin reserva y cambia lo revisado
  en S4 por una ficha.
- **`QUEUED` por carrera tras reservar** (`translate_queued`, `loved_outcome.py:75-77`): **no aceptado**, porque ahí el
  ítem **sí** sigue pendiente con `not_before` nulo, que es literalmente el patrón F1 y gastaría una ficha por turno
  mientras dure. **S7-r2** (resolvedor): en `_resolve_case`, un `WAIT` sin `until` pasa a `until = now +
  LOVED_QUEUED_RETRY` (60 s, constante con nombre **[propia]**, el primer escalón del backoff de DM-8). `_resolve_case`
  necesita recibir `now`. Prueba en rojo: `resolve_queued` doble que devuelve `QUEUED` ⇒ hoy `until is None`, después
  `now + 60 s`. No he verificado qué otro camino puede dejar hoy un expediente loved en `QUEUED` tras reservar; la
  pieza cierra la rama sea cual sea.

---

## 5. (d) Piezas

Una cosa por encargo. Las S implementan **y** escriben sus pruebas unitarias (`tests/unit tests/architecture`); las I
van después, con `test-verifier`. Orden recomendado = orden de la tabla. Toda pieza con mutación: revertir antes de
informar; si se acaban los turnos, decirlo en la primera línea. Las piezas S7-r* tocan el mismo fichero
(`loved_resolver.py`): en secuencia.

| Pieza | Contenido (una cosa) | Depende de |
|---|---|---|
| S7-a | `LovedItemStore.resolved_without_like(user_id) -> list[tuple[str, str]]`: claves `resolved AND like_outcome IS NULL` del usuario | — |
| S7-b | `LovedItemStore.mark_initial_completed(user_id, seeded_before) -> bool` con las 4 condiciones de §2.1 | — |
| S7-e | A24: filtro `requested_by_user_id` en `_REMOVE_UNLOVED_WITHOUT_LIKE` (`loved_item_store.py:47-48`) | — |
| S7-r1 | Resolvedor: `renew_loved_demand(item.resolution_class)` justo antes de `try_reserve` (`loved_resolver.py:90`) | — |
| S7-r3 | Resolvedor: `resolve` devuelve `ResolveResult(outcome, settled)` con el booleano de `settle` (`loved_resolver.py:66`, `loved_item_store.py:268`) | S7-r1 |
| S7-r2 | Resolvedor: `WAIT` sin fecha tras `resolve_queued` ⇒ `until = now + 60 s` | S7-r3 |
| S7-r35a | `LovedCaseStore.closed_case_pick` | — |
| S7-r35b | Resolvedor: rama `False` de `expire_*` relee | S7-r35a, S7-r2 |
| S7-1 | **Cuerpo del turno, fase A**, con dobles de store, escritor y `notify`: pasos 0-5 de §2.1, aislamiento de fallo por usuario, contadores, «cambia la tarjeta» por paso | S7-a, S7-b |
| S7-2 | **Fase B** con dobles: §2.2 completa (salidas, espaciado, corte por `RATE_LIMITED`, tope de tiempo, red F1, logs F6) | S7-r3, S7-1 |
| S7-3 | **Bucle + clave 13 + lifespan + parada**: `run_forever`, `try_hold_loved_sync_runner_lock`, fila 13 en el registro, construcción en `create_app` (A7), arquitectura de A14 | S7-2 |
| S7-4 | **Emisor**: `lastfm/loved_sync_notify.py`, canal `melora_loved_sync`, carga `{"user_id"}`; el runner recibe el `notify` real | S7-3 |
| S7-5 | **Listener + evento SSE** `lastfm.loved_sync.changed {state}`: parser (patrón `realtime/listener.py:244-261`), lote (`:593-628`), relectura que calcula `state` con la derivación de S9 | **S9** |

**Integración I2, partida** (cada una un encargo; todas con `melora_app` real y base `melora_ci`):

| Encargo | Escenarios |
|---|---|
| I2a — fase A | Alta ya resuelta ⇒ like con fecha del love, `lastfm_love_sent` escrita; like previo conserva su fecha (`ALREADY_LIKED`); unlike en Melora ⇒ `removed_locally_at` y no vuelve; clave que desaparece; pista fusionada (R25); expediente ajeno cerrado (A24); **ninguna fila en `lastfm_love_queue`** |
| I2b — fase B | Media ⇒ `needs_pick`; sin candidatos ⇒ `no_match`; resolvedor que lanza ⇒ `has_reservable` falso (F1); cupo agotado ⇒ pendiente sin intento; sello de demanda caduca; `resolve_queued(cap=0)` sin `system_actor` no materializa (A14) |
| I2c — entre usuarios | dos usuarios aislados (criterio 10); dos runners ⇒ uno `lock_skipped` (R13); `initial_completed_at` con R14 (éxito posterior a `seeded_before` ⇒ no marca); usuario desvinculado ⇒ sólo limpieza (R19) |
| I2d — aviso | `LISTEN melora_loved_sync` recibe un aviso con sólo `user_id` por usuario cambiado y ninguno en un turno sin cambios. Tras S7-5 y S9: el SSE entrega `{state}` sólo al dueño |

---

## 6. Evento `lastfm.loved_sync.changed`

**Desviación [propia] de M20:** M20 emite `pg_notify` dentro de la transacción que escribe
(`library/playlist_import_notify.py:3-6`). Aquí eso no es alcanzable sin cambiar la firma de todos los métodos de S3-S6,
que abren su propia transacción (`loved_item_store.py:197, 211, 224, 237, 250, 263, 278`; `loved_like_writer.py:60`).
Se emite **después del commit**, en una transacción corta propia: nunca avisa de algo que se deshizo; si el proceso
cae entre el commit y el aviso, el aviso se pierde. Si lo que cae es la escucha del servidor, `on_reconnect` emite
`account.link_changed` nulo y el cliente relee la tarjeta; C1 relee también Liked Songs con
`account.link_changed` nulo y con `hello` (D-318).

- Canal `melora_loved_sync`, carga `{"user_id": "<uuid>"}` y nada más (NOTIFY no está autenticado; patrón de
  scrobbling, `listener.py:244-261`). El `state` **no** viaja: el listener lo calcula al releer, con la misma
  derivación pura que el GET (S9, spec §4.1:226-229), y entrega sólo al dueño. Por eso S7-5 va después de S9.
- Cuándo: fase A, un aviso por usuario al acabar sus pasos si algún paso cambió la tarjeta (tabla §2.1); fase B, un
  aviso por ítem con `settled` verdadero y salida distinta de `WAIT` (o el `settle` de red F1). El listener agrupa por
  lote, así que no hace falta coalescer en el runner.
- D-318: el cliente relee además Liked Songs con este evento (decisión ya tomada; pieza de cliente C1).

---

## 7. (e) Preguntas al owner: respondidas (2026-11-04)

1. **Latencia del pick → D-319: al instante.** Elegir en «Needs your pick» un expediente `loved_sync` da el like en
   la misma petición, como Spotify. Pieza nueva **S7-c**, fuera del runner: tras confirmar la elección (la ruta de
   elegir de M20, `matching/service.py` `choose`), si el expediente es `request_kind='loved_sync'`, se llama a
   `LovedItemStore.settle_resolved_picks(user_id)` y a `LovedLikeWriter.apply_like` para los ítems de ese expediente,
   **después** del commit de la elección y con el engine app. Sigue sin `enqueue_love` (DM-5: el escritor es el del
   store, no el `put_like` de la ruta de likes). Si falla, el runner lo recoge en su paso 3 (red de seguridad). Emite
   el aviso de §6.
2. **Latencia de una Alta: decisión del orquestador.** En la fase B, tras `settle` con `RESOLVED`, el runner llama al
   escritor para ese ítem en el acto (no espera al turno siguiente). El paso 3 sigue barriendo lo que quede. Se añade
   a S7-2.
