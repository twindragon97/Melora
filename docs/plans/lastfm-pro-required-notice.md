# Plan: Last.fm exige Pro — aviso, lecturas en pausa y likes retenidos (D-459 puntos 6, 7 y 8)

Estado: **propuesta del system-architect, 2026-12-11. Sin código.** Primera versión en `980d32a0`. Esta versión
(misma fecha) incorpora la ampliación de D-459 (puntos 7 y 8) y cierra lo que estaba **[pendiente]** leyendo el código
(§4). Las dos preguntas que quedan para el owner están en §5.

Fuentes: D-459 y su ampliación (`docs/discovery/open-questions.md`), `docs/research/lastfm-pro-alternatives.md` §1.4 y
§4.4, ADR-0034 §2 y §7.

Fuera de alcance: proveedores nuevos (ListenBrainz va en su propio milestone), cambios en el motor de mixes, cambios en
el scrobbling.

> **Respuestas del owner (2026-12-11, D-459 puntos 11-13). Mandan sobre el resto del plan donde choquen:**
>
> - **Q1 → se envían también los likes anteriores al vínculo.** Se quita la cota `liked_at >= linked_at` en 1.5 y en
>   P7/P7i; la enmienda de ADR-0034 §7 lo dice (deroga D-294.1 en ese punto). R8 pasa a riesgo aceptado: la primera
>   pasada puede encolar muchos; la cola ya se drena a su ritmo.
> - **Q2 → el banner va en Administración → Proveedores**, junto al estado de Last.fm (bajo «Configurado»/«Probado»),
>   en **ámbar de advertencia**, no rojo. Lo que el plan ya proponía en 1.9; no va en el hub.
> - **Nuevo en P6b: Perfil → «Last.fm» pasa a «Recommendations»/«Recomendaciones»** (subtítulo «Services that learn
>   from what you play»/«Servicios que aprenden de lo que escuchas»). Al entrar: lista de los proveedores de
>   recomendación **configurados y habilitados en el servidor** (hoy, sólo Last.fm si está configurado; si ninguno lo
>   está, la entrada no aparece o muestra un vacío explicado). Al pulsar uno, su pantalla propia — la de Last.fm es la
>   actual sin cambios de comportamiento, con el aviso de Pro de 1.9. La lista se construye para N proveedores, pero
>   hoy sólo hay uno: nada de abstracción de proveedor en el servidor en esta pieza (el cliente ya sabe si Last.fm está
>   configurado). Si P6b no cabe en un encargo, partir en P6b-1 (tarjeta y Home) y P6b-2 (menú Recomendaciones).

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
| Un like importado de Last.fm por la sincronización de loved escribe **también** su fila en `lastfm_love_sent` (`_UPSERT_LOVE_SENT`). | `lastfm/loved_like_writer.py:45-53` |
| `LovedSyncRunner` (resolución de loved → `track_like`) corre en el proceso **`api`**, con rol app y bajo el cerrojo consultivo 13. | `interfaces/http/app.py:524-533, 1798-1813`; `lastfm/loved_sync_runner.py:134-139` |
| ADR-0034 §7 (D-293.4, D-294.1): **un like anterior a vincular no se envía**, y sólo se envía `unlove` si hay fila en `lastfm_love_sent`. | `docs/decisions/0034-lastfm-scrobbling.md:163-167` |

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
Más una marca de reconciliación de likes, `love_reconcile_requested_at timestamptz NULL` (§1.5).

---

## 1. Diseño

### 1.1 Detección (estado de instancia)
- Un tipo propio: `LastFmReadErrorKind.PRO_REQUIRED` en `_read_error_from_code`, y `LastFmErrorKind.PRO_REQUIRED` para
  escrituras, **sólo para `track.love` y `track.unlove`**, con `Delivery.NOT_SENT`.
- **Cómo se distingue el método (verificado):** `_write_error_from_code(error_code)` no recibe el método
  (`lastfm_client.py:473`), pero tiene **un único punto de llamada**, `_error_from_code(method, raw_error_code)`
  (`lastfm_client.py:440-447`), que sí lo tiene. Se le pasa `method` a `_write_error_from_code` y la rama del 33 mira
  `method in {"track.love", "track.unlove"}`. Ningún otro llamador cambia.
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
- Las lecturas de loved (`user.getLovedTracks`) son señales del `SignalReader`, así que quedan cubiertas por lo
  anterior. `LovedSyncRunner` (en `api`) no llama a Last.fm: resuelve lo ya leído.
- `ScrobbleSender.run_turn` sigue enviando scrobbles. Con `pro_required`:
  - **no** entra en el bloque de love;
  - **y `_next_user_with_turn` no mira la cola de love**. Si la mirara, un usuario con loves pero sin scrobbles saldría
    elegido, su turno no contaría (`had_turn=False`), el cursor no avanzaría y **los scrobbles de los demás usuarios se
    quedarían sin turno**. Es el riesgo más serio de la pieza 3.

### 1.3 Sonda única
- **Método:** `artist.getTopTags` con `artist="The Beatles"`. Es una lectura sin firma que ya usa el grafo, de un
  artista fijo, **sin datos de ningún usuario**, y un tercero la ha medido devolviendo 33. `auth.getToken` **no
  vale**: es libre sin Pro.
- **Cadencia: cada 6 h**, con el jitter de +20 % de la puerta. Son 4 llamadas al día. El Test de Administración (1.7)
  cubre el «lo quiero ya» cuando el owner paga Pro.
- **Quién la lanza:** el worker, dentro del `SignalReader.run_turn` y bajo `pacer.exclusive()`, igual que
  `_probe_breaker`. La reserva va en base:
  `UPDATE … SET pro_probe_due_at = now() + :cadence WHERE pro_required_since IS NOT NULL AND pro_probe_due_at <= now() RETURNING 1`.
  Así ni un reinicio ni dos procesos la multiplican.
- **Resultados:**
  - 200: `clear_pro_required()` pone las dos columnas a NULL, **pide la reconciliación** (1.5), escribe
    `logger.warning("lastfm.pro_required.cleared")` y libera los love retenidos (1.4). Todo en una transacción.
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
  sin llamar. Una prueba lo tiene que fijar (P4).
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
- **Permisos (verificado):** el `UPDATE` de la cola en `clear_pro_required` lo puede hacer **cualquiera de los dos
  roles**: el worker tiene `SELECT, UPDATE, DELETE` de tabla sobre `lastfm_love_queue` (0045:262) y el app
  `SELECT, INSERT, UPDATE, DELETE` (0045:259). Importa porque `clear_pro_required` lo llaman la sonda (worker) y el
  Test (`api`).

### 1.5 Reconciliación de likes con Last.fm (D-459 punto 8; sustituye a la antigua «P7 opcional»)

**Principio (D-459.8):** `track_like` es la copia de verdad. Para Last.fm, lo que Melora cree que Last.fm tiene es el
**estado efectivo** de cada (usuario, pista):

| hay fila en la cola | hay fila en `lastfm_love_sent` | estado efectivo |
|---|---|---|
| sí | — | la `action` de la fila (`love`/`unlove`): es la última intención del usuario |
| no | sí | amado |
| no | no | no amado |

La reconciliación encola **sólo la diferencia** entre `track_like` y ese estado efectivo, una vez por pista:

- **love que falta:** `track_like` de una pista viva, de un usuario con `lastfm_link` (`linked` o `auth_error`, como
  `_is_linked`), con `liked_at >= lastfm_link.linked_at`, sin fila en la cola y sin fila en `lastfm_love_sent`.
- **unlove que falta:** fila en `lastfm_love_sent` sin `track_like` del mismo usuario y pista, y sin fila en la cola.
- Nunca se mira lo que **Last.fm** tiene: el sentido Last.fm → local ya lo cubre la sincronización de loved. La
  reconciliación **no llama a Last.fm**; sólo encola, y el emisor de siempre envía.

**Por qué `liked_at >= linked_at`:** ADR-0034 §7 (D-293.4, D-294.1) dice que un like anterior a vincular **no se
envía**. Sin esa cota, la primera pasada mandaría a Last.fm toda la biblioteca anterior al vínculo. Si la frase de
D-459.8 «las dos copias deben quedar siempre sincronizadas» deroga D-294.1 es **una pregunta para el owner** (§5, Q1);
este plan no la decide y mantiene la cota. Los likes importados de Last.fm no se reenvían aunque su `liked_at` sea
anterior, porque traen fila en `lastfm_love_sent` (`loved_like_writer.py:49-53`).

#### Decisión: **paso automático en el proceso `api`**, no CLI y no worker

| Opción | Por qué no / por qué sí |
|---|---|
| CLI con `--dry-run` | El owner usa ZimaOS, donde abrir una consola del contenedor es incómodo, y la reconciliación hace falta **en cada** recuperación de Pro, no una vez. Un CLI que nadie ejecuta deja los likes sin llegar. |
| Paso del worker | El rol worker **no tiene `INSERT`** en `lastfm_love_queue` (0045:262) y, según el docstring de 0045 (línea 26), **no tiene acceso a `track_like` ni al catálogo**. El grep de `GRANT … track_like` en las migraciones no encuentra ninguno. Hacerlo en el worker obliga a ensanchar sus privilegios y rompe esa frontera. Además `enqueue_love` necesita los nombres del catálogo y `lock_live_track_id`. |
| **Paso de `LovedSyncRunner` en `api` (elegida)** | Ya corre en `api` con rol app (`app.py:524`), bajo el cerrojo consultivo 13, así que hay **un solo ejecutor** sin coordinación nueva. El rol app ya puede leer `track_like`, `lastfm_link`, `lastfm_love_sent` y `lastfm_instance_state`, y escribir la cola. Cero GRANT nuevos. |

El `--dry-run` no se pierde: la pasada escribe en el log **sólo recuentos** (usuarios, loves, unloves encolados), nunca
nombres de pista ni de artista.

#### Qué la dispara: una marca duradera en `lastfm_instance_state`

La puerta la limpian **dos procesos** (la sonda en el worker y el Test en `api`), así que el disparo no puede ser una
llamada en memoria. Se usa una columna:

- `love_reconcile_requested_at timestamptz NULL`.
- **La pone a `now()`:**
  1. `clear_pro_required()`, en la misma transacción (sonda o Test);
  2. **la migración 0088**, una vez. Cubre el caso «el owner paga Pro antes de desplegar»: entonces `pro_required`
     nunca se marca ni se limpia, y sin la siembra lo perdido desde el 1-dic no se reconciliaría nunca.
- **La consume** `LovedSyncRunner.run_turn`, al principio del turno y antes de la fase A, sólo si
  `reads_allowed` y la marca no es NULL. Al terminar:
  `UPDATE … SET love_reconcile_requested_at = NULL WHERE id = 1 AND love_reconcile_requested_at = :leida`.
  Si otra recuperación la volvió a poner durante la pasada, el `WHERE` no casa y la pasada se repite en el turno
  siguiente. Nada se pierde.
- Con `pro_required` puesto **no** se reconcilia: lo que se encolase quedaría retenido sin aportar nada.
- Si la migración la siembra y la clave aún no tiene Pro, la primera pasada encola, el emisor recibe 33, la puerta se
  marca y los loves quedan **retenidos** (1.4). Es inocuo: se envían al recuperar Pro.

#### Cómo se evita duplicar

1. **Sentencia por conjuntos y `ON CONFLICT (user_id, track_id) DO NOTHING`, nunca el `_UPSERT_INTENT` de
   `love_enqueue.py:34-41`.** El *upsert* pisa la fila y sube `version`. Si el usuario quita el like mientras corre la
   pasada, la reconciliación sobrescribiría su `unlove` con un `love` y dejaría un corazón de más. Con `DO NOTHING`,
   una fila existente en la cola **siempre gana**, porque es la última intención del usuario. Bajo READ COMMITTED, si
   la ruta del like inserta la fila en paralelo, el `INSERT` de la reconciliación espera y no hace nada.
2. **Una sola sentencia `INSERT … SELECT` por usuario y acción**, con los nombres sacados del mismo `JOIN` que
   `love_enqueue._SELECT_NAMES` (`track` + `artist` por `primary_artist_id`), y con el filtro de pista viva que usa
   `lock_live_track_id`. Así no hay ventana entre leer `track_like` y escribir la cola.
3. **Idempotencia por construcción:** tras una pasada, cada diferencia tiene su fila en la cola, así que una segunda
   pasada no encuentra nada. La prueba de integración lo fija.
4. **Un solo ejecutor:** el cerrojo 13 de `LovedSyncRunner`.
5. **Last.fm:** repetir un love o un unlove es inocuo (`[MEDIDO M10]`, ADR-0034 §7). Es la red, no el mecanismo.

**Otro proveedor mañana:** la regla es «`track_like` frente al estado efectivo (registro de enviados + cola de
intenciones) **de ese proveedor**». Un proveedor nuevo trae sus propias tablas de enviados y de cola, y su propia marca,
y reutiliza la misma forma de consulta. **No se construye ninguna abstracción ahora.**

### 1.6 Likes perdidos desde el 1 de diciembre
Ya no hace falta un comando aparte. La siembra de la marca en la migración (1.5) hace que la primera pasada con Pro
encuentre exactamente lo perdido:
- **love perdido:** el REJECTED de un love borró `lastfm_love_sent`, así que queda un like sin fila ni en la cola ni
  en enviados.
- **unlove perdido:** el REJECTED de un unlove no borró `lastfm_love_sent`, así que queda una fila de enviados sin like.
- **Falso positivo posible:** un like posterior al vínculo que no se encoló por otra razón legítima (sin nombres en el
  catálogo, por ejemplo). Reencolarlo es inocuo, y sin nombres el `JOIN` no lo devuelve.

### 1.7 Recuperación: «Comprobar de nuevo» = el **Test** existente
**Elijo el botón, no un CLI:**
- Ya existe `POST /api/v1/admin/providers/lastfm/test`, con el permiso `SERVER_MAINTENANCE_RUN`, el limitador de 1 por
  minuto y un botón en la vista de proveedores.
- El owner usa ZimaOS, donde abrir una consola del contenedor es incómodo.
- Un CLI duplicaría la sonda.

Cambios:
- `probe_lastfm`: tras `auth.getToken` correcto, **siempre** hace la sonda Pro (1.3).
  - Con 200: `clear_pro_required()` (que pide la reconciliación) y `ok`.
  - Con 33: `record_pro_required()` y `failed` con `reason="pro_required"`.
  - El Test **no** devuelve `not_run` por `pro_required`.
- **Cliente (verificado):** `ProviderTestDone.fromJson` discrimina por `result` (`admin_providers_repository.dart:197`)
  y guarda `reason` como cadena libre (`:201-205`). `failed` ya existe. Un `reason` desconocido cae en
  `_ => 'Unknown problem'` (`app_strings.dart:3701`). O sea:
  - un cliente **instalado** muestra «Unknown problem» con el Test fallido: degradado, pero seguro;
  - P6a añade la rama `'pro_required'` en `providerTestFailedReason`: EN «Last.fm needs Last.fm Pro for this key»,
    ES «Last.fm necesita Last.fm Pro para esta clave».

### 1.8 Contrato de la API, sólo **aditivo**

Regla: ningún valor nuevo en un campo que el cliente instalado use para **elegir tipo o estado**. Se aplica la memoria
«aditivo no basta si el parser discrimina».

| Endpoint | Cambio | Cliente instalado |
|---|---|---|
| `GET /api/v1/admin/providers`, proveedor `lastfm`, objeto `gate` | clave nueva `"pro_required_since": iso\|null` | `ProviderReport.fromJson` sólo lee claves conocidas de `gateMap`: la ignora. `stop_reason` **no** cambia. |
| `GET /api/v1/me/integrations/lastfm`, objeto `instance` | clave nueva `"pro_required": bool` | `_instance` lee sólo `state` y `missing_settings`: la ignora. **`instance.state` no se toca** (el cliente compara `== 'configured'`). |
| el mismo endpoint, `loved_sync.paused_reason` | valor nuevo `"lastfm_pro_required"` con `state="paused"` | Medido: `paused_reason` es abierto y un valor desconocido es `LastFmLovedSyncPausedReason.unknown`, una pausa genérica. Es seguro. |
| el mismo endpoint, `personalization.reason_code` | valor nuevo `"lastfm_pro_required"` cuando `state="insufficient"` y la instancia está en Pro | El cliente **no lee** `reason_code` (grep). Es seguro. `state` no cambia. |
| `POST /api/v1/admin/providers/lastfm/test` | `reason` nuevo `"pro_required"` con `result="failed"` | Ver 1.7: «Unknown problem». Seguro. |
| evento `personalization.status_changed` | **no se toca** en esta pieza | Seguirá llevando `insufficient_signals`. |

**`personalization.reason_code` (verificado): se deriva al servir.**
- Se compone en `readiness_policy.publish()` (`lastfm/readiness_policy.py:139-147`) y se guarda en
  `personalization_readiness` desde `readiness_publish.publish_state` (`readiness_publish.py:40-56`).
- La columna tiene CHECK: `ck_personalization_readiness_reason_code` con `_PERSONALIZATION_REASONS`
  (`0046_lastfm_signals.py:196-197`). Publicar un valor nuevo obligaría a migrar el CHECK y la tupla.
- Se sirve en `link_service.py:182` (`PersonalizationView(readiness.state, readiness.reason_code, …)`) y sale por
  `routes/lastfm_link.py:82`.
- **Decisión:** `link_service` sustituye el `reason_code` por `"lastfm_pro_required"` al construir la vista cuando
  `state == "insufficient"` y la instancia está en `pro_required`. No toca el CHECK, ni lo guardado, ni el `NOTIFY`.
  Consecuencia aceptada: el evento en tiempo real sigue diciendo `insufficient_signals`.

### 1.9 Avisos en el cliente (ES/EN, con `docs/architecture/ui-feedback-guide.md` §3)

#### Administración → Proveedores: chip **y** banner (D-459.7)
- **Chip**, en la fila de Last.fm:
  - Nuevo `ProviderChip.proRequired` en `providerChip`, evaluado **después** de las paradas y del disyuntor, y
    **fuera** de `_quietChips`. Así cuenta en `providersNeedingAttention` (`state/admin_providers_provider.dart:84`),
    que es lo que pinta «⚠ N need attention» en la entrada «Proveedores» del hub (`server_admin_entries.dart:44-55`).
  - Línea `warn`:
    - EN: «This instance's Last.fm key needs Last.fm Pro. Scrobbling and Now Playing keep working; recommendations
      and loved sync are paused.»
    - ES: «La clave de Last.fm de la instancia necesita Last.fm Pro. El scrobbling y «Escuchando ahora» siguen
      funcionando; las recomendaciones y la sincronización de «Me gusta» están en pausa.»
  - El botón Test hace de «Check again» / «Comprobar de nuevo».
- **Banner**, arriba de la vista:
  - **Dónde:** primer hijo de `SubPage(children: …)` en `features/admin/admin_providers_view.dart:467`, antes de
    `body` y junto a `_RefreshFailedNotice`. Es el mismo sitio que ocupa el aviso de copias: `_VolumeWarningCard` es
    el primer hijo del bloque de copias (`admin_backup_block.dart:335-338`) y `_PurgeNotice` va dentro del mismo
    bloque (`:372-375`). **Supuesto:** «arriba» es arriba de la vista de Proveedores; ver §5, Q2.
  - **Componente:** `AdminFlowBanner(text, radius: …, isWarning: true)` (`admin_invite_create.dart:696-713`). Es
    público, ámbar, persistente y ya lo usan cinco vistas de Administración. **No** se promueven `_Notice` ni
    `_VolumeWarningCard`: son privados de `admin_backup_block.dart`, y moverlos tocaría un fichero de otra pieza sin
    necesidad. Radio: el de cada forma, como en `admin_downloads_queue_view.dart:690-706`.
  - **De dónde sale el dato:** `adminProvidersProvider` → `AdminProvidersApplied.providers` → el `ProviderReport` de
    `lastfm` → `gate.proRequiredSince` (clave nueva, 1.8). **Sin endpoint nuevo.**
  - **Cuándo se muestra:** `proRequiredSince != null` **y** sin parada (`stopReason == null`). Con parada manda la
    parada (R6), y el texto «el scrobbling sigue» sería falso.
  - **Texto** (un solo párrafo, porque `AdminFlowBanner` lleva un único texto; `{date}` en fecha local corta):
    - EN: «Last.fm needs Last.fm Pro. Since {date} this server's Last.fm key gets "Pro Required". Scrobbling and Now
      Playing keep working; recommendations and loved sync are paused, and likes are held until the key has Pro. Use
      Test to check again.»
    - ES: «Last.fm necesita Last.fm Pro. Desde el {date}, la clave de Last.fm de este servidor recibe «Pro
      Required». El scrobbling y «Escuchando ahora» siguen funcionando; las recomendaciones y la sincronización de
      «Me gusta» están en pausa, y los «Me gusta» se guardan hasta que la clave tenga Pro. Pulsa Test para comprobar
      de nuevo.»
  - **Accesibilidad:** envolverlo en `Semantics(container: true, liveRegion: true)`, como `_VolumeWarningCard`; el
    icono y el texto llevan el significado, no sólo el color.
  - Al pulsar Test con 200, `adminProvidersProvider` se relee y el banner **desaparece** en el sitio, que es la
    confirmación (guía §3).

#### Tarjeta de Last.fm del usuario y Home
- **Tarjeta de Last.fm del usuario** (`features/lastfm/lastfm_screen.dart`, patrón `_Notice`/`_NoticeBox`): un aviso
  persistente que **no culpa al usuario**:
  - EN: «Last.fm recommendations and loved sync are paused for this server: its Last.fm key needs Last.fm Pro. Your
    scrobbles still arrive, and your likes will be sent when it's back.»
  - ES: «Las recomendaciones y la sincronización de «Me gusta» de Last.fm están en pausa en este servidor: su clave
    de Last.fm necesita Last.fm Pro. Tus scrobbles siguen llegando, y tus «Me gusta» se enviarán cuando vuelva.»
  - Más el texto de pausa para `LastFmLovedSyncPausedReason.lastFmProRequired`.
- **Home (estado de los mixes)**, en `home_screen.dart` y `desktop_home_screen.dart`: hoy, con `linked`, sin mixes y
  sin carga, se muestra «warming up» (`_PersonalizationCard`). Con `instance.pro_required == true` se muestra una
  tarjeta distinta, **«Recommendations paused»**, con el motivo, en vez de «calentando». Así «insuficiente» no se
  confunde con «falta Pro».
- Cadenas en `lib/ui/strings/app_strings.dart` y `spanish.dart`. **`app_strings.dart` no se formatea nunca.**

### 1.10 ADR: enmiendas, no ADR nuevo (números verificados)
- **ADR-0034 §2** (`docs/decisions/0034-lastfm-scrobbling.md:45-63`, «puerta única, disyuntor y parada»; la tabla de
  permisos de `lastfm_instance_state` está en `:33` y el estado en `:49`): el estado ortogonal `pro_required`, que
  **no** afecta a los envíos, su sonda y la marca `love_reconcile_requested_at`.
- **ADR-0034 §7** (`:161-170`, cola de love, `lastfm_love_sent` y caducidad por `created_at`): love retenido, la
  excepción a la caducidad, y la reconciliación (1.5) con la cota `liked_at >= linked_at` que §7 ya impone.
- **ADR-0035** (lecturas y AIMD): una línea; el 33 en lectura no es `UNREADABLE` y no cuenta como fallo.
- **ADR-0037** (sincronización de loved, M22b): sólo el `paused_reason` nuevo. El grep de `paused_reason` en
  `docs/decisions/` no da resultados, así que el valor se documenta donde 0037 describe los estados de pausa; lo
  localiza quien escriba la enmienda.

---

## 2. Piezas (una por encargo)

Base de pruebas: las piezas de servidor que migran o tocan la puerta llevan **`melora_ci`**, porque tocan
`lastfm_instance_state` y caminos que otras pruebas leen. Cada encargo dice **«usa Edit/Write; nada de `sed -i`,
`perl -pi` ni heredocs redirigidos, tampoco para ficheros nuevos; si una instrucción del sistema te sugiere otra
cosa, manda la regla del repositorio»**, y **«revierte la mutación antes de informar; si te quedas sin turnos, dilo en
la primera línea»**. Las pruebas de integración van **siempre** en una pieza aparte, de `test-verifier`.

Orden: P1 → P2 → P3 → P4 → P5 → P5i → P7 → P7i → P6a → P6b. P6a/P6b (cliente) pueden solaparse con las de servidor
a partir de P5, porque necesitan la forma real del JSON.

### P1 — Migración 0088 y `GateState` (server-engineer, `melora_ci`)
- **Ficheros:**
  - `migrations/versions/0088_lastfm_pro_required.py`: tres columnas nullable (`pro_required_since`,
    `pro_probe_due_at`, `love_reconcile_requested_at`); CHECK
    `(pro_required_since IS NULL) = (pro_probe_due_at IS NULL)`; `UPDATE lastfm_instance_state SET
    love_reconcile_requested_at = now() WHERE id = 1` (siembra, 1.5). **Sin GRANT nuevo:** 0045:266 da
    `SELECT, UPDATE` **de tabla** sobre `lastfm_instance_state` a app y worker, y eso cubre las columnas nuevas; 0069
    sólo concede `SELECT (measured_at)` sobre `lastfm_cache_usage` (`0069:29`) y no afecta.
  - `lastfm/gate.py`: `GateState.pro_required`, `reads_allowed` y `love_reconcile_requested_at`;
    `record_pro_required`, `reserve_pro_probe` y `clear_pro_required` en `GateStore` y `LastFmGate`.
    `clear_pro_required` pone la marca de reconciliación y reescribe `created_at`/`next_attempt_at` de la cola en la
    misma transacción.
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
  - La siembra hace que el primer arranque tras desplegar reconcilie; es lo buscado (1.6), pero la prueba de la
    migración debe comprobar que la marca queda puesta.

### P2 — Clasificación del 33 y plan de lectura (server-engineer)
- **Ficheros:**
  - `providers/lastfm_client.py`: `PRO_REQUIRED` en las dos tablas; `_write_error_from_code(method, error_code)`
    recibe el método desde su único llamador (`:447`), y el 33 sólo es `PRO_REQUIRED` + `Delivery.NOT_SENT` para
    `track.love`/`track.unlove`.
  - `lastfm/signal_turns.py`: `plan_read_error`.
  - `lastfm/love_outcome.py`: REQUEUE con `pro_required`.
- **Pruebas unitarias:**
  - 33 en lectura da `PRO_REQUIRED`, `counts_as_failure=False` y `ends_turn=True`;
  - 33 en love y en unlove da REQUEUE (no REJECTED);
  - 33 en scrobble y en now playing no cambia de clasificación (`PERMANENT`).
- **Mutaciones:**
  - quitar la rama 33 de `plan_love_outcome`: vuelve a REJECTED y la prueba se pone en rojo;
  - quitar el 33 de la tabla de lectura: vuelve a UNREADABLE y la prueba se pone en rojo;
  - quitar la condición de método: el scrobble pasa a `PRO_REQUIRED` y su prueba se pone en rojo.
- **Riesgo:** si alguna prueba de arquitectura enumera `LastFmErrorKind`/`LastFmReadErrorKind`, hay que actualizarla
  (no medido).

### P3 — Cableado en el worker: puerta, sonda y retención (server-engineer, `melora_ci`)
- **Ficheros:**
  - `worker/signal_reader.py`: `reads_allowed`, la sonda en `run_turn` y `_signal_gate` para el 33;
  - `worker/scrobble_sender.py`: el bloque de love y `_next_user_with_turn` con `pro_required`, y
    `_signal_gate_code` para el 33;
  - `lastfm/love_queue_store.py`: caducidad condicionada.
- **Pruebas unitarias** con dobles de la puerta:
  - con `pro_required`, el lector no reclama turnos y la sonda sólo se lanza si está vencida;
  - el emisor envía scrobbles y no reclama love;
  - el cursor avanza con un usuario que sólo tiene loves.
- **Mutación:** volver a meter la cola de love en `_next_user_with_turn`. La prueba de que no se pierde el turno de
  scrobbles debe ponerse en rojo.
- **Riesgo:** es la pieza más cargada. Si no cabe, se parte en **P3a** (lector y sonda) y **P3b** (emisor y cola).

### P4 — Integración del worker (test-verifier, `melora_ci`)
- Pruebas `tests/integration/test_lastfm_pro_required*.py`:
  1. Una respuesta 33 simulada en lectura escribe `pro_required_since` **una vez**; se comprueba con `caplog`: una sola
     línea `detected`.
  2. Con `pro_required`, un scrobble del outbox se envía y el now playing pasa.
  3. Un love con 33 deja la fila en `pending`.
  4. Pasan más de 14 días y el purgador no la borra.
  5. Una sonda con 200 limpia la puerta, reescribe `created_at`, **pone `love_reconcile_requested_at`** y el love se
     envía.
  6. Like, luego unlike retenidos: el resultado es ninguna llamada.
- **Mutación:** quitar la excepción de caducidad. La prueba 4 debe ponerse en rojo.

### P5 — API: contrato aditivo y Test (server-engineer)
- **Ficheros:**
  - `interfaces/http/provider_status_reader.py` y `routes/admin_providers.py`: `pro_required_since`;
  - `provider_probes.py`: sonda Pro dentro del Test;
  - `routes/admin_provider_test.py`: no `not_run` por Pro; `failed`/`pro_required`;
  - `lastfm/link_service.py` (derivar `reason_code` al servir, junto a `:182`) y `routes/lastfm_link.py`
    (`instance.pro_required`);
  - `lastfm/loved_sync_status.py`: `REASON_LASTFM_PRO_REQUIRED`, una entrada nueva en `LovedSyncInputs`.
- **Pruebas unitarias:**
  - las formas JSON;
  - `instance.state` sigue en `configured`;
  - `stop_reason` sigue en `null` con `pro_required`;
  - `reason_code` sale `lastfm_pro_required` sólo con `insufficient` + `pro_required`, y el guardado no cambia.
- **Mutación:** emitir `stop_reason="pro_required"`. La prueba de contrato debe ponerse en rojo.

### P5i — Integración de la API (test-verifier, `melora_ci`)
- `test_admin_provider_test.py` y `test_admin_providers.py`: Test con 33 → `failed`/`pro_required` y la puerta
  marcada; Test con 200 → `ok`, puerta limpia y marca de reconciliación puesta; `GET` de proveedores con
  `pro_required_since`.
- `GET /me/integrations/lastfm` con la puerta marcada: `instance.pro_required`, `paused_reason` y `reason_code`.
- **Mutación:** que el Test con 200 no llame a `clear_pro_required`. La prueba debe ponerse en rojo.

### P7 — Reconciliación de likes en `LovedSyncRunner` (server-engineer)
- **Ficheros:**
  - `lastfm/love_reconcile.py` (nuevo): dos sentencias `INSERT … SELECT … ON CONFLICT (user_id, track_id) DO NOTHING`
    (love que falta, unlove que falta, 1.5), con el `JOIN` de nombres de `love_enqueue._SELECT_NAMES`, el filtro de
    pista viva, la cota `liked_at >= linked_at` y el vínculo en `linked`/`auth_error`. Devuelve recuentos.
  - `lastfm/loved_sync_runner.py`: al principio de `run_turn`, bajo el cerrojo 13, si `reads_allowed` y la marca no
    es NULL, reconciliar y consumir la marca con `WHERE love_reconcile_requested_at = :leida`. Log con recuentos.
- **Pruebas unitarias:** que la pasada no corre con `pro_required` ni sin marca; que la marca sólo se consume si no
  cambió; que el log no lleva nombres.
- **Mutación:** cambiar `DO NOTHING` por el *upsert* de `_UPSERT_INTENT`. La prueba de P7i de «el unlike concurrente
  gana» debe ponerse en rojo (la mutación se ve en P7i; en P7 basta con la de la marca: consumirla sin
  `WHERE … = :leida` y ver en rojo la prueba de «una petición nueva durante la pasada no se pierde»).
- **Riesgos:**
  - volumen: un usuario con muchos likes perdidos encola muchos loves de golpe. Los envía el emisor al ritmo del
    pacer; no hace falta tope, pero el log de recuentos lo hará visible;
  - un love que acabó en `EXHAUSTED` conserva `lastfm_love_sent` y la reconciliación lo da por entregado. Se acepta:
    es el comportamiento de ADR-0034 §7.

### P7i — Integración de la reconciliación (test-verifier, `melora_ci`)
1. Like posterior al vínculo sin fila en cola ni en enviados → una fila `love`.
2. Fila en enviados sin like → una fila `unlove`.
3. Like **anterior** al vínculo → nada (D-294.1).
4. Like importado por loved sync (con fila en enviados) → nada.
5. Segunda pasada → cero filas nuevas (idempotencia).
6. Fila `unlove` ya en la cola para una pista con like → sigue siendo `unlove` (la intención del usuario gana).
7. Con `pro_required` puesto → la pasada no corre y la marca sigue puesta.
- **Mutación:** `DO NOTHING` → *upsert*. La prueba 6 debe ponerse en rojo.

### P6a — Cliente: datos y Administración (flutter-client-engineer)
- **Ficheros:**
  - `data/api/admin_providers_repository.dart` (`proRequiredSince` en el `gate`);
  - `state/admin_providers_provider.dart` (`ProviderChip.proRequired`, fuera de `_quietChips`);
  - `features/admin/admin_providers_view.dart` (chip, línea `warn` y banner con `AdminFlowBanner`, 1.9);
  - cadenas EN/ES, incluida la rama `'pro_required'` de `providerTestFailedReason`.
- **Pruebas:**
  - el parser con **la forma real** que emite P5 (memoria «pruebas con formas reales»); un cuerpo sin la clave no
    rompe nada;
  - `providersNeedingAttention` cuenta el proveedor con `proRequired`;
  - widget: el banner aparece con `proRequiredSince` y sin parada, y **no** aparece con parada.
- **Mutación:** quitar la condición de parada del banner. La prueba «no aparece con parada» debe ponerse en rojo.
- **Riesgo:** `dart format` sólo sobre ficheros creados por el agente; **`app_strings.dart` nunca**. El orquestador
  comprueba con `git diff --numstat` que sale con 0 líneas borradas.

### P6b — Cliente: tarjeta de Last.fm y Home (flutter-client-engineer)
- **Ficheros:**
  - `data/api/lastfm_status_response.dart` y `domain/lastfm.dart`: `LastFmInstance.proRequired` y el motivo de pausa
    nuevo;
  - `features/lastfm/lastfm_screen.dart`;
  - `features/home/home_screen.dart` y `desktop_home_screen.dart`;
  - cadenas EN/ES.
- **Pruebas:**
  - el parser con la forma real; un cuerpo de servidor antiguo, sin claves, no rompe nada;
  - widget: Home muestra «paused», no «warming up».
- **Mutación:** que la tarjeta use `linkState` en vez de `proRequired`. La prueba de Home debe ponerse en rojo.
- **Riesgo:** el mismo de `dart format` que P6a.

### Cierre
`code-reviewer` y `security-auditor` sobre el diff comitado, en paralelo. Después: las enmiendas de ADR (1.10), la
ficha D-NNN y `improvements.md` para R1.

---

## 3. Riesgos

- **R1.** Si Last.fm empezara a devolver 33 al scrobble, la tabla actual lo descartaría (`PERMANENT`). No se cambia
  aquí. Queda anotado.
- **R2.** La sonda usa un artista fijo. Si Last.fm hiciera libre `artist.getTopTags` y no las demás, reabriría en
  falso. El coste es bajo: la primera lectura real con 33 lo vuelve a marcar, y el log lo muestra.
- **R3.** ~~Los likes perdidos entre el 1-dic y el despliegue sólo se recuperan con P7.~~ **Cerrado:** la siembra de la
  marca en 0088 los reconcilia en la primera pasada con Pro (1.6).
- **R4.** El turno del emisor podría quedarse sin avanzar (1.2). Lo cubre la mutación de P3.
- **R5.** Pruebas con base compartida: P1, P3, P4, P5i y P7i en `melora_ci`; la batería de integración, sola.
- **R6.** Si `pro_required` coincide con una parada `suspended`, manda la parada. El chip evalúa primero las paradas y
  el banner se oculta con parada.
- **R7.** Reconciliación frente a un unlike concurrente: cubierta por `ON CONFLICT DO NOTHING` y por la mutación de
  P7i.
- **R8.** Si el owner decide (Q1) que los likes anteriores al vínculo también deben ir a Last.fm, la primera pasada
  puede encolar toda una biblioteca. Habría que añadir un tope por pasada antes de quitar la cota.

## 4. Verificado (antes «pendiente»)

| Punto | Resultado | Dónde |
|---|---|---|
| GRANT de `lastfm_instance_state` | `SELECT, UPDATE` de **tabla** para app y worker: cubre las columnas nuevas, la 0088 no necesita GRANT. 0069 no toca esta tabla. | `0045_lastfm_scrobbling.py:266`, `0069_instance_read_grants.py:29` |
| GRANT de `lastfm_love_queue` | app: `SELECT, INSERT, UPDATE, DELETE`; worker: `SELECT, UPDATE, DELETE` (**sin `INSERT`**). | `0045:259, 262` |
| GRANT de `lastfm_love_sent` | app: `SELECT, DELETE` + `INSERT, UPDATE (columnas)`; worker: `SELECT, INSERT, DELETE`. | `0045:264-265`, `0048:190` |
| Worker y `track_like` | Sin GRANT en ninguna migración (grep); el docstring de 0045 dice que el worker no tiene acceso a `track_like` ni al catálogo. | `0045:26` |
| `_write_error_from_code` y el método | No lo recibe, pero su único llamador sí: se le pasa. | `lastfm_client.py:440-447, 473` |
| `personalization.reason_code` | Compuesto en `readiness_policy.publish()`, guardado con CHECK, servido en `link_service`. Se deriva al servir. | `readiness_policy.py:139-147`, `0046:196-197`, `link_service.py:182` |
| `reason` desconocido del Test en el cliente | Discrimina por `result`; el `reason` libre cae en «Unknown problem». Seguro. | `admin_providers_repository.dart:197-205`, `app_strings.dart:3681-3701` |
| ADR a enmendar | 0034 §2 (puerta) y §7 (cola de love), 0035 (lecturas), 0037 (sólo el motivo de pausa). | `docs/decisions/` (grep) |
| Banner | `AdminFlowBanner` arriba de la vista de Proveedores, con el dato de `adminProvidersProvider`. | 1.9 |

## 5. Preguntas para el owner (no bloquean P1-P5)

- **Q1 — likes anteriores a vincular.** ADR-0034 §7 (D-293.4, D-294.1) dice que no se envían. D-459.8 pide «las dos
  copias siempre sincronizadas». ¿Se mantiene D-294.1 (recomendado, y lo que este plan asume) o se envía también la
  biblioteca anterior al vínculo? Bloquea sólo P7.
- **Q2 — dónde va el banner.** Este plan lo pone arriba de **Administración → Proveedores**, como el aviso de copias
  está arriba de su bloque, y en el hub queda el «⚠ 1 need attention» del chip. Si «arriba» significa arriba del
  **hub de Administración**, es una ubicación más y cambia P6a. Bloquea sólo P6a.
