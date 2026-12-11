# Plan: Last.fm exige Pro — aviso, lecturas en pausa y likes retenidos (D-459 punto 6)

Estado: **propuesta del system-architect, 2026-12-11. Sin código.** Escrito con el presupuesto de turnos agotado: lo
marcado **[pendiente]** no está verificado en el código y lo tiene que confirmar el agente de la pieza antes de tocar.

Fuentes: D-459 (`docs/discovery/open-questions.md`), `docs/research/lastfm-pro-alternatives.md` §1.4 y §4.4.

Fuera de alcance: proveedores nuevos, cambios en el motor de mixes, cambios en el scrobbling.

---

## 0. Lo medido en el código (2026-12-11)

| Hecho | Dónde |
|---|---|
| `_checked_body` lee `error` del cuerpo antes que el estado HTTP: el 403 con `error:33` llega como código 33. | `providers/lastfm_client.py:427-437` |
| Lecturas: 33 no está en ninguna tabla y cae en `UNREADABLE`. | `lastfm_client.py:454-470` |
| `plan_read_error` manda `UNREADABLE` a `"unreadable"` + `UNREADABLE_RETRY`, cuenta como fallo y no avisa a la puerta. | `lastfm/signal_turns.py:129-149` |
| La misma `plan_read_error` se usa para las **señales** (`_record_error`), el **grafo** (`_defer_graph`), las **etiquetas** (`_defer_tag`) y las **duraciones** (`_defer_duration`). Los tres últimos se aplazan **en memoria**, por clave. | `worker/signal_reader.py:509, 575, 662, 741` |
| Escrituras: 33 cae en «cualquier otro entero»: `PERMANENT` + `Delivery.REJECTED`. | `lastfm_client.py:473-485` |
| love/unlove: eso acaba en `LoveFate.REJECTED` y la fila **se borra**. Con `love`, también se borra `lastfm_love_sent`. | `lastfm/love_outcome.py:72`, `love_queue_store.py:165-214` |
| La cola de love ya guarda **una fila por (usuario, pista)**, y un like o unlike nuevo hace *upsert* de la acción con `version + 1`. Un `unlove` sin fila en `lastfm_love_sent` se borra sin llamar. | `lastfm/love_enqueue.py:34-41`, `love_queue_store.py:117-163` |
| Las filas `pending` de love **caducan** por `created_at` a los **14 días** (`load_scrobble_enqueue_window_days`, defecto 14) en dos sitios: `_DELETE_EXPIRED` dentro de `claim_next` y `expire_by_window` del purgador (cada 60 s). | `love_queue_store.py:39-42, 84-90`, `worker/scrobble_purge.py:42-51`, `platform/config.py:2111` |
| La sincronización de loved **nunca borra** un like de Melora: el único `DELETE FROM track_like` está en `library/like_store.py:37`. | grep |

### 0.1 ¿Se pueden reutilizar `gate.py`, `_GATE_CODES` o `INSTANCE_REJECTED`? **No. Hace falta un estado aparte.**

- `lastfm_instance_state` tiene **una sola fila**, y la leen igual el lector de señales, el emisor de scrobbles y love,
  el now playing y la auth.
- `GateState.is_stopped` (`stop_reason IS NOT NULL`) apaga `worker_sends_allowed`, `now_playing_allowed` y
  `auth_allowed` (`gate.py:66-75`). `ScrobbleSender.run_turn` sale si `is_stopped` (`scrobble_sender.py:105-107`).
  Así que poner el 33 como un `stop_reason` más **pararía el scrobbling**, que es justo lo que D-459 prohíbe.
- `stop_reason` tiene un CHECK con la tupla `_LASTFM_STOP_REASONS = ("suspended", "invalid_key", "bad_signature")`
  (0045:65). En el cliente, `providerChip` y `AppStrings.lastfmStopProblem(stopReason)` lo interpretan, y el Test
  responde `not_run`/`stopped` (`admin_provider_test.py:84`). Un valor nuevo ahí cambiaría el significado para los
  clientes ya instalados.
- `_GATE_CODES` (love: 26, 29, 10) y `INSTANCE_REJECTED` (lecturas) **reencolan y abren el disyuntor o la parada para
  todo**. Tampoco sirven.

**Decisión propuesta:** un estado **ortogonal** en la misma fila: `pro_required_since timestamptz NULL` y
`pro_probe_due_at timestamptz NULL`. Expuesto en `GateState` como `pro_required: bool` y con un predicado nuevo
`reads_allowed = not is_stopped and not breaker_open and not pro_required`. **Los predicados de envío no cambian.**

---

## 1. Diseño

### 1.1 Detección (estado de instancia)
- Un tipo propio: `LastFmReadErrorKind.PRO_REQUIRED` en `_read_error_from_code`, y `LastFmErrorKind.PRO_REQUIRED` en
  `_write_error_from_code`, **sólo para `track.love` y `track.unlove`**.
- Para `track.scrobble` y `track.updateNowPlaying` **no se toca la clasificación**: según el aviso oficial del 26-nov
  son libres. Si alguna vez devolvieran 33, eso se anota como riesgo R1 y no se resuelve en esta pieza.
- `plan_read_error(PRO_REQUIRED)` devuelve `ErrorPlan(outcome="transient", next_due_at=now + failure_backoff(1),
  counts_as_failure=False, gate_error_code=33, ends_turn=True)`. No suma fallo ni al usuario ni a la semilla.
- `_signal_gate` y `ScrobbleSender._signal_gate_code` traducen el 33 a `gate.record_pro_required()`, nunca a
  `record_auth_failure`.
- `record_pro_required()` hace
  `UPDATE … SET pro_required_since = now(), pro_probe_due_at = now() + :cadence WHERE id = 1 AND pro_required_since IS NULL RETURNING 1`.
  Sólo quien consigue la fila escribe `logger.warning("lastfm.pro_required.detected")`. Así el log sale **una vez**
  por episodio. Las llamadas que ya estaban en vuelo aún escriben su línea `INFO` habitual, unas pocas como mucho.

### 1.2 Dejar de leer
- `SignalReader._gate_allows_requests` pasa a usar `state.reads_allowed`. Si `pro_required` está puesto, el turno
  **no reclama a ningún usuario**; sólo intenta la sonda (1.3). La purga local de `_purge_expired_if_due` sigue
  corriendo como hoy.
- `ScrobbleSender.run_turn` sigue enviando scrobbles. Con `pro_required`:
  - **no** entra en el bloque de love;
  - **y `_next_user_with_turn` no mira la cola de love**. Si la mirara, un usuario con loves pero sin scrobbles saldría
    elegido, su turno no contaría (`had_turn=False`), el cursor no avanzaría y **los scrobbles de los demás usuarios se
    quedarían sin turno**. Es el riesgo más serio de la pieza 3.

### 1.3 Sonda única
- **Método:** `artist.getTopTags` con `artist="The Beatles"`. Es una lectura sin firma que ya usa el grafo, de un
  artista fijo, **sin datos de ningún usuario**, y un tercero la ha medido devolviendo 33. `auth.getToken` **no
  vale**: es libre sin Pro.
- **Cadencia: cada 6 h**, con el jitter de +20 % de la puerta. Son 4 llamadas al día. El Test de Administración (1.6)
  cubre el «lo quiero ya» cuando el owner paga Pro.
- **Quién la lanza:** el worker, dentro del `SignalReader.run_turn` y bajo `pacer.exclusive()`, igual que
  `_probe_breaker`. La reserva va en base:
  `UPDATE … SET pro_probe_due_at = now() + :cadence WHERE pro_required_since IS NOT NULL AND pro_probe_due_at <= now() RETURNING 1`.
  Así ni un reinicio ni dos procesos la multiplican.
- **Resultados:**
  - 200: `clear_pro_required()` pone las dos columnas a NULL, escribe `logger.warning("lastfm.pro_required.cleared")`
    y libera los love retenidos (1.4).
  - 33: no cambia nada.
  - 29: `record_rate_limit`.
  - 26 o 10: `record_stop`.
  - Cualquier otro: no cambia nada.

### 1.4 Love y unlove retenidos
- `plan_love_outcome`: `PRO_REQUIRED` (o código 33) da `LoveFate.REQUEUE` con un `pro_required=True` en el plan. La
  fila vuelve a `pending` y **no se borra**. `lastfm_love_sent` queda como lo dejó el reclamo: con `love` se insertó
  antes de la llamada y se conserva, cosa inocua porque repetir un love es inocuo.
- **«Sólo el estado final» ya lo da el esquema.** La fila es única por (usuario, pista) y el *upsert* sustituye la
  acción. Un like y un unlike seguidos mientras está retenido dejan un `unlove` que, sin `lastfm_love_sent`, se borra
  sin llamar. Una prueba lo tiene que fijar (pieza 3).
- **Caducidad:** con `pro_required`, las dos consultas de caducidad (`_DELETE_EXPIRED` y `_EXPIRE_BY_WINDOW`) **no
  borran love**. Se añade
  `AND NOT EXISTS (SELECT 1 FROM lastfm_instance_state WHERE id = 1 AND pro_required_since IS NOT NULL)`.
- **Al recuperar Pro**, dentro de la misma transacción de `clear_pro_required`:
  `UPDATE lastfm_love_queue SET created_at = now(), next_attempt_at = now() WHERE state = 'pending'`.
  Sin esto, todo lo retenido más de 14 días **caducaría en la primera pasada del purgador**.
- **Migración de la cola: no hace falta.** No se añade ningún estado `held`. La retención la da la puerta más la
  excepción de caducidad.
  - Alternativa descartada: un estado `held` en `_LOVE_QUEUE_STATES`. Obliga a cambiar el CHECK y la prueba de
    arquitectura, y toca los `catalog_merge`/`undo_merge` de 0071, 0072 y 0074, que conocen la tabla.
  - **[pendiente]:** confirmar que el rol worker tiene `UPDATE (created_at, next_attempt_at)` sobre
    `lastfm_love_queue`. 0045:262 da `SELECT, UPDATE, DELETE` sin lista de columnas, así que **probablemente sí**.

### 1.5 Likes perdidos desde el 1 de diciembre
Hasta que se despliegue esta pieza, cada like o unlike rechazado con 33 **se perdió**. ¿Se puede reconstruir desde
`Liked` (`track_like`)? **Sí, de forma aproximada y sin llamar a Last.fm:**
- **love perdido:** `track_like` con `liked_at >= '2026-12-01'`, de un usuario que estaba vinculado en ese momento
  (`lastfm_link.linked_at <= liked_at`), **sin** fila en `lastfm_love_sent` y **sin** fila en la cola. El REJECTED de
  un love borra `lastfm_love_sent`, así que lo que falta es precisamente lo perdido.
- **unlove perdido:** fila en `lastfm_love_sent` **sin** `track_like`. El REJECTED de un unlove no borra
  `lastfm_love_sent`.
- Volver a encolarlos es **idempotente** en Last.fm.
- **Falso positivo posible:** un like posterior al 1-dic que no se encoló por otra razón legítima, como no tener
  nombres de pista. Reencolarlo es inocuo.
- **Propuesta:** un comando CLI de un solo uso, `melora lastfm requeue-lost-loves --since 2026-12-01 [--dry-run]`,
  que encole con `enqueue_love`/`enqueue_unlove`. **Es una pieza aparte (P7) y opcional**, a decidir por el owner.
  Sin él, esos likes entrarán en Last.fm sólo cuando el usuario vuelva a pulsarlos.

### 1.6 Recuperación: «Comprobar de nuevo» = el **Test** existente
**Elijo el botón, no un CLI:**
- Ya existe `POST /api/v1/admin/providers/lastfm/test`, con el permiso `SERVER_MAINTENANCE_RUN`, el limitador de 1 por
  minuto y un botón en la vista de proveedores.
- El owner usa ZimaOS, donde abrir una consola del contenedor es incómodo.
- Un CLI duplicaría la sonda.

Cambios:
- `probe_lastfm`: tras `auth.getToken` correcto, **siempre** hace la sonda Pro (1.3).
  - Con 200: `clear_pro_required()` y `ok`.
  - Con 33: `record_pro_required()` y `failed` con `reason="pro_required"`.
  - El Test **no** devuelve `not_run` por `pro_required`.
- **[pendiente]:** comprobar cómo trata el cliente un `reason` desconocido del Test. Se necesita la cadena nueva
  `pro_required` y una ruta segura para un `reason` desconocido.

### 1.7 Contrato de la API, sólo **aditivo**

Regla: ningún valor nuevo en un campo que el cliente instalado use para **elegir tipo o estado**. Se aplica la memoria
«aditivo no basta si el parser discrimina».

| Endpoint | Cambio | Cliente instalado |
|---|---|---|
| `GET /api/v1/admin/providers`, proveedor `lastfm`, objeto `gate` | clave nueva `"pro_required_since": iso\|null` | `ProviderReport.fromJson` sólo lee claves conocidas de `gateMap`: la ignora. `stop_reason` **no** cambia. |
| `GET /api/v1/me/integrations/lastfm`, objeto `instance` | clave nueva `"pro_required": bool` | `_instance` lee sólo `state` y `missing_settings`: la ignora. **`instance.state` no se toca** (el cliente compara `== 'configured'`). |
| el mismo endpoint, `loved_sync.paused_reason` | valor nuevo `"lastfm_pro_required"` con `state="paused"` | Medido: `paused_reason` es abierto y un valor desconocido es `LastFmLovedSyncPausedReason.unknown`, una pausa genérica. Es seguro. |
| el mismo endpoint, `personalization.reason_code` | valor nuevo `"lastfm_pro_required"` cuando `state="insufficient"` y la instancia está en Pro | El cliente **no lee** `reason_code` (grep). Es seguro. `state` no cambia. |
| evento `personalization.status_changed` | **no se toca** en esta pieza | — |

**[pendiente]:** dónde se compone `personalization.reason_code` (`link_service`/`readiness_policy`). Elegir si el
valor se publica o sólo se deriva al servir. **Propuesta: derivarlo al servir**, para no tocar el CHECK de 0046.

### 1.8 Avisos en el cliente (ES/EN, con `docs/architecture/ui-feedback-guide.md` §3)
- **Administración → Proveedores, fila Last.fm.**
  - Nuevo `ProviderChip.proRequired` en `providerChip`, evaluado **después** de las paradas y del disyuntor, y
    **fuera** de `_quietChips`. Así cuenta en `providersNeedingAttention`, que es el aviso del hub de Administración
    y el patrón que siguen los avisos existentes.
  - Línea `warn`:
    - EN: «This instance's Last.fm key needs Last.fm Pro. Scrobbling and Now Playing keep working; recommendations
      and loved sync are paused.»
    - ES: «La clave de Last.fm de la instancia necesita Last.fm Pro. El scrobbling y «Escuchando ahora» siguen
      funcionando; las recomendaciones y la sincronización de «Me gusta» están en pausa.»
  - El botón Test hace de «Check again» / «Comprobar de nuevo».
- **Tarjeta de Last.fm del usuario** (`features/lastfm/lastfm_screen.dart`, patrón `_Notice`/`_NoticeBox`): un aviso
  persistente que **no culpa al usuario**:
  - EN: «Last.fm recommendations and loved sync are paused for this server: its Last.fm key needs Last.fm Pro. Your
    scrobbles still arrive, and your likes will be sent when it's back.»
  - ES: el equivalente.
  - Más el texto de pausa para `LastFmLovedSyncPausedReason.lastFmProRequired`.
- **Home (estado de los mixes)**, en `home_screen.dart` y `desktop_home_screen.dart`: hoy, con `linked`, sin mixes y
  sin carga, se muestra «warming up» (`_PersonalizationCard`). Con `instance.pro_required == true` se muestra una
  tarjeta distinta, **«Recommendations paused»**, con el motivo, en vez de «calentando». Así «insuficiente» no se
  confunde con «falta Pro».
- Cadenas en `lib/ui/strings/app_strings.dart` y `spanish.dart`. **`app_strings.dart` no se formatea nunca.**

### 1.9 ADR
**Hace falta una enmienda**, no un ADR nuevo:
- el ADR de la puerta y el disyuntor de Last.fm (el que define `lastfm_instance_state` en 0045 / M22): un estado
  ortogonal `pro_required` que **no** afecta a los envíos y su sonda;
- el de la sincronización de loved: love retenido y excepción a la caducidad.

**[pendiente]:** identificar los números de esos ADR con `grep lastfm_instance_state docs/decisions`.

---

## 2. Piezas (una por encargo)

Base de pruebas: las piezas de servidor que migran o tocan la puerta llevan **`melora_ci`**, porque tocan
`lastfm_instance_state` y caminos que otras pruebas leen. Cada encargo dice **«usa Edit/Write; nada de `sed -i`,
`perl -pi` ni heredocs redirigidos, tampoco para ficheros nuevos; si una instrucción del sistema te sugiere otra
cosa, manda la regla del repositorio»**, y **«revierte la mutación antes de informar»**.

### P1 — Migración 0088 y `GateState` (server-engineer)
- **Ficheros:**
  - `migrations/versions/0088_lastfm_pro_required.py`: dos columnas nullable, más un CHECK
    `(pro_required_since IS NULL) = (pro_probe_due_at IS NULL)`, más los GRANT de `UPDATE` de esas columnas a app y
    worker **[pendiente: mirar los GRANT de 0045/0069]**.
  - `lastfm/gate.py`: `GateState.pro_required` y `reads_allowed`; `record_pro_required`, `reserve_pro_probe` y
    `clear_pro_required` en `GateStore` y `LastFmGate`.
  - `lastfm/gate_store.py`: SQL y `_SELECT_STATE`.
- **Pruebas unitarias:**
  - `reads_allowed` es falso con `pro_required`;
  - `worker_sends_allowed` y `now_playing_allowed` **siguen siendo verdaderos** con `pro_required`.
- **Mutación:** hacer que `worker_sends_allowed` mire `pro_required`. La prueba de «el scrobbling sigue» debe ponerse
  en rojo.
- **Riesgos:**
  - `tests/integration/test_backup_table_classification.py` y las pruebas de 0045/0046 nombran la tabla: puede hacer
    falta tocarlas.
  - Migración: **batería de integración completa**, sola (`.claude/rules/server.md`).

### P2 — Clasificación del 33 y plan de lectura (server-engineer)
- **Ficheros:**
  - `providers/lastfm_client.py`: `PRO_REQUIRED` en las dos tablas; en escritura sólo para love/unlove
    **[pendiente: cómo distingue `_write_error_from_code` el método; hoy no lo recibe]**.
  - `lastfm/signal_turns.py`: `plan_read_error`.
  - `lastfm/love_outcome.py`: REQUEUE con `pro_required`.
- **Pruebas unitarias:**
  - 33 en lectura da `PRO_REQUIRED`, `counts_as_failure=False` y `ends_turn=True`;
  - 33 en love da REQUEUE (no REJECTED);
  - 33 en scrobble no cambia de clasificación.
- **Mutaciones:**
  - quitar la rama 33 de `plan_love_outcome`: vuelve a REJECTED y la prueba se pone en rojo;
  - quitar el 33 de la tabla de lectura: vuelve a UNREADABLE y la prueba se pone en rojo.

### P3 — Cableado en el worker: puerta, sonda y retención (server-engineer)
- **Ficheros:**
  - `worker/signal_reader.py`: `reads_allowed`, la sonda en `run_turn` y `_signal_gate` para el 33;
  - `worker/scrobble_sender.py`: el bloque de love y `_next_user_with_turn` con `pro_required`, y
    `_signal_gate_code` para el 33;
  - `lastfm/love_queue_store.py`: caducidad condicionada y `release_held` al limpiar.
- **Pruebas unitarias** con dobles de la puerta:
  - con `pro_required`, el lector no reclama turnos y la sonda sólo se lanza si está vencida;
  - el emisor envía scrobbles y no reclama love;
  - el cursor avanza con un usuario que sólo tiene loves.
- **Mutación:** volver a meter la cola de love en `_next_user_with_turn`. La prueba de que no se pierde el turno de
  scrobbles debe ponerse en rojo.
- **Riesgo:** esta pieza es la más cargada. Si no cabe, se parte en **P3a** (lector y sonda) y **P3b** (emisor y
  cola).

### P4 — Integración del servidor (test-verifier, `melora_ci`)
- Pruebas `tests/integration/test_lastfm_pro_required*.py`:
  1. Una respuesta 33 simulada en lectura escribe `pro_required_since` **una vez**; se comprueba con `caplog`: una sola
     línea `detected`.
  2. Con `pro_required`, un scrobble del outbox se envía y el now playing pasa.
  3. Un love con 33 deja la fila en `pending`.
  4. Pasan más de 14 días y el purgador no la borra.
  5. Una sonda con 200 limpia la puerta y reescribe `created_at`; el love se envía.
  6. Like, luego unlike retenidos: el resultado es ninguna llamada.
- **Mutación:** quitar la excepción de caducidad. La prueba 4 debe ponerse en rojo.

### P5 — API: contrato aditivo y Test (server-engineer)
- **Ficheros:**
  - `interfaces/http/provider_status_reader.py` y `routes/admin_providers.py`: `pro_required_since`;
  - `provider_probes.py`: sonda Pro dentro del Test;
  - `routes/admin_provider_test.py`: no `not_run` por Pro;
  - `routes/lastfm_link.py` y su vista (`instance.pro_required`, `personalization.reason_code`);
  - `lastfm/loved_sync_status.py`: `REASON_LASTFM_PRO_REQUIRED`, una entrada nueva en `LovedSyncInputs`.
- **Pruebas:**
  - unitarias de las formas JSON;
  - `instance.state` sigue en `configured`;
  - `stop_reason` sigue en `null` con `pro_required`.
- **Mutación:** emitir `stop_reason="pro_required"`. La prueba de contrato debe ponerse en rojo.
- La integración del Test (`test_admin_provider_test.py`, `test_admin_providers.py`) va en la **P5i**
  (test-verifier).

### P6 — Cliente (flutter-client-engineer; partir en P6a y P6b si no cabe)
- **P6a, datos y Administración:**
  - `data/api/admin_providers_repository.dart` (`proRequiredSince`);
  - `state/admin_providers_provider.dart` (`ProviderChip.proRequired`);
  - `features/admin/admin_providers_view.dart`;
  - las cadenas.
- **P6b, tarjeta y Home:**
  - `data/api/lastfm_status_response.dart` y `domain/lastfm.dart`: `LastFmInstance.proRequired`, el motivo de pausa
    nuevo;
  - `features/lastfm/lastfm_screen.dart`;
  - `features/home/home_screen.dart` y `desktop_home_screen.dart`;
  - las cadenas EN/ES.
- **Pruebas:**
  - el parser con **la forma real** que emite P5 (memoria «pruebas con formas reales»);
  - un cuerpo de servidor antiguo, sin claves, no rompe nada;
  - widget: Home muestra «paused», no «warming up».
- **Mutación:** que la tarjeta use `linkState` en vez de `proRequired`. La prueba de Home debe ponerse en rojo.
- **Riesgo:** `dart format` sólo sobre ficheros nuevos.

### P7 (opcional, la decide el owner) — `melora lastfm requeue-lost-loves` (server-engineer y luego test-verifier)
Sigue 1.5. Lleva `--dry-run` con recuentos y sin nombres de pista en el log.

### Cierre
`code-reviewer` y `security-auditor` sobre el diff comitado. Después, la enmienda de los ADR (1.9), D-NNN y
`improvements.md` para R1 y R3.

---

## 3. Riesgos

- **R1.** Si Last.fm empezara a devolver 33 al scrobble, la tabla actual lo descartaría (`PERMANENT`). No se cambia
  aquí. Queda anotado.
- **R2.** La sonda usa un artista fijo. Si Last.fm hiciera libre `artist.getTopTags` y no las demás, reabriría en
  falso. El coste es bajo: la primera lectura real con 33 lo vuelve a marcar, y el log lo muestra.
- **R3.** Los likes perdidos entre el 1-dic y el despliegue sólo se recuperan con P7.
- **R4.** El turno del emisor podría quedarse sin avanzar (1.2). Lo cubre la mutación de P3.
- **R5.** Pruebas con base compartida: P1 y P4 en `melora_ci`, la batería de integración sola.
- **R6.** Si `pro_required` coincide con una parada `suspended`, manda la parada. El chip evalúa primero las paradas.

## 4. Pendiente de verificar (no medido por falta de turnos)
- GRANT de `lastfm_instance_state` y `lastfm_love_queue` para los roles app y worker.
- Si `_write_error_from_code` puede recibir el método.
- Dónde se compone `personalization.reason_code`.
- Cómo trata el cliente un `reason` desconocido del Test.
- Los números de los ADR a enmendar.
- Si hay un banner de Administración aparte, del estilo del aviso de copias o de purgado, que convenga reutilizar en
  vez de, o además de, el chip.
