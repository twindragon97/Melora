# M22b S8 — Purga de los datos de loved (diseño)

Estado: **completo, pendiente de revisión del orquestador** (2026-11-05). Sin código. Base: spec `m22b-loved-sync.md`
DM-13 (:118-121), A4 (`docs/quality/m22b-review-audit.md:16`), nota de S4 (`m22b-s4-resolution.md:64-68, 123-127`), S7
§2.1 nota «usuario desvinculado» (`m22b-s7-runner.md:85-88`) y §4.2 (`:224-228`). Las decisiones marcadas **[propia]**
son del arquitecto; no son estándar ni del owner.

---

## 0. Dos correcciones al encargo (medidas)

1. **El cambio de cuenta también corre en el `worker`.** `worker/main.py:228-237` construye `LastFmLinkStore(engine)` y
   `LastFmLinkService` con el engine del worker, y el `LinkPoller` llama a `confirm_pending` → `attend_pending` →
   `complete` → `_discard_data_of_previous_account` (`link_service.py:275`, `link_store.py:295`). Lo dice también
   `m22-scrobbling.md:375` («en los dos caminos (api y el attend_pending del worker)»). Así que `link_store.py:349` **no**
   es sólo `api`: el camino «revincular a otra cuenta» corre con rol worker cuando lo cierra el sondeo. Hoy funciona
   porque el worker tiene `DELETE` sobre las tablas de señales.
2. **A4 no habla de la purga por gracia sino de la purga de instancia.** `m22b-review-audit.md:16` dice «desvincular,
   revincular a otra cuenta y **la purga de instancia**». Ésa es `melora lastfm purge-data`
   (`lastfm/instance_purge.py:105`, ToS 9.3, rol propietario), no `PostgresSignalPurger`. Son cuatro caminos, no tres:

| # | Camino | Dónde | Proceso / rol | Bloqueo del vínculo |
|---|---|---|---|---|
| P1 | Desvincular | `link_store.py:515-553` (`unlink`) | `api` / app | `FOR UPDATE` (`:523`) |
| P2 | Revincular a otra cuenta | `link_store.py:328-359` | `api` **o** `worker` / app o worker | `FOR UPDATE` (`:337`) |
| P3 | Gracia vencida (`auth_error`) | `signal_purge.py:125-163` | `worker` / worker | `FOR SHARE` (`:68, :142`) |
| P4 | Purga de instancia | `instance_purge.py:119-182` | CLI / propietario | `LOCK TABLE … EXCLUSIVE` (`:57, :122`) |
| — | Borrar el usuario | cascada + `USER_SCOPED_TABLES` (`data/user_scoped_tables.py:99-100`) | — | ítems y sync cubiertos; expedientes: residuo §4 |

---

## 1. Decisión 1 — quién purga, y con qué privilegio

### 1.1 Hechos de permisos (grep en migraciones)

- `melora_app`: `SELECT, INSERT, UPDATE, DELETE` en `lastfm_loved_item` y `lastfm_loved_sync` (`0048:183`); sobre
  `match_resolution` sólo `UPDATE` de columnas `state, resolved_by_stage, updated_at` (`0012:51, 65`),
  `chosen_video_id` (`0015:92`), `track_id, failure_kind` (`0043:35, 41`). Sin `DELETE` (`0012:58`).
- `melora_worker`: sobre `lastfm_loved_item` sólo `SELECT` por columnas, `user_id` incluida (`0049:32-35, 48`);
  **nada** sobre `lastfm_loved_sync`; **nada** sobre `match_resolution` (ninguna migración le concede nada; `0043:18`
  «Sin cambios para `melora_worker`»).

Como P2 y P3 corren con rol worker, la opción (b) del encargo («que no lo haga el worker y lo recoja el runner del
`api`») no cubre P2 sin un marcador nuevo de «cuenta cambiada» (que tampoco existe: `lastfm_loved_sync` no guarda la
cuenta, y revincular la misma cuenta también reemplaza la fila del vínculo, `link_store.py:296`), es decir, también
migración. La pregunta real es **cómo** darle al worker la capacidad.

### 1.2 Opciones

| | Qué | Privilegio que gana el worker | Complejidad |
|---|---|---|---|
| (a) | `GRANT` directos en 0050 | `DELETE` de fila entera en dos tablas de usuario donde 0048/0049 lo dejaron en lectura, + `SELECT`/`UPDATE (state, failure_kind, updated_at)` en `match_resolution`: el **primer** permiso del worker sobre la tabla de evidencia, y `UPDATE (state)` le deja poner **cualquier** estado válido a **cualquier** expediente | baja (3-4 líneas de `GRANT`) |
| (b) | Runner del `api` detecta y purga | ninguno | alta, y no cierra P2-worker (ver arriba) |
| (c) | Función `SECURITY DEFINER` en 0050 | **una** capacidad: «purgar lo de loved de un usuario» (+ un `SELECT (user_id)` para detectar, §1.3.1) | media (una función plpgsql, patrón ya en el repo) |

### 1.3 Recomendación [propia]: (c)

**Migración `0050_loved_purge_function`** con `lastfm_loved_purge_user(target_user uuid)`, llamada por **los tres
caminos por usuario** (P1, P2, P3) con el rol que tengan, un único cuerpo SQL:

- Por qué no (a): mínimo privilegio. `0012_matching_privileges.py:29-35` lo dejó escrito para este caso exacto: «Cuando
  haya que purgar expedientes […] el camino correcto **no** es devolverle `DELETE` a la aplicación: es una función
  `SECURITY DEFINER` como `audit_purge_expired_batch` (migración `0008`), o el rol del worker». Con (c) un worker
  comprometido sólo puede hacer lo que la purga hace (equivalente a lo que ya puede hacer con las señales, que borra),
  no reescribir el estado de expedientes ajenos a loved.
- Por qué no (b): no cubre P2 cuando lo cierra el sondeo, y repartiría la misma regla entre dos procesos.
- Coste aceptado: una migración, que obliga a la batería entera (`.claude/rules/server.md`).

Forma (patrón `0008:147-210`):

```sql
CREATE FUNCTION lastfm_loved_purge_user(target_user uuid)
RETURNS TABLE (items integer, syncs integer, cases integer)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$ ... $$;
REVOKE ALL ON FUNCTION lastfm_loved_purge_user(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lastfm_loved_purge_user(uuid) TO "<app>", "<worker>";
GRANT SELECT (user_id) ON lastfm_loved_sync TO "<worker>";   -- §1.3.1
```

Cuerpo, **en este orden** (§2 explica por qué):

1. `target_user IS NULL` ⇒ `RAISE EXCEPTION` (un `NULL` no debe borrar nada en silencio).
2. `DELETE FROM lastfm_loved_item WHERE user_id = target_user` — **todos**, con `like_outcome` o sin él (DM-13 no
   distingue; lo que «se queda» es `track_like`).
3. `UPDATE match_resolution SET state = 'expired', failure_kind = NULL, updated_at = now() WHERE requested_by_user_id
   = target_user AND request_kind = 'loved_sync' AND track_id IS NULL AND state IN ('queued', 'needs_choice',
   'transient_failure')` — el mismo predicado que `_EXPIRE_OWN_CASE` (`loved_case_store.py:47-51`) con
   `requested_by_user_id + request_kind` en vez de `id`. `failure_kind = NULL` por el CHECK de 0011
   (`ck_match_resolution_failure_only_when_transient`, ver `0043:14-15`). El disparador
   `trg_match_resolution_download_version` (migración `0034:169-172`) mueve la versión de Descargas por sí solo.
4. `DELETE FROM lastfm_loved_sync WHERE user_id = target_user`.
5. Devuelve los tres recuentos.

`VOLATILE` es necesario (y es el valor por defecto): con `READ COMMITTED` cada sentencia de una función volátil toma
instantánea nueva, que es lo que hace funcionar el orden del §2.

Envoltorio Python [propia]: `purge_loved_data(connection, user_id) -> LovedPurgeCounts` junto a
`delete_generated_data` en `lastfm/signal_purge.py`; ejecuta `SELECT * FROM lastfm_loved_purge_user(:user_id)` y, si
algún recuento es > 0, emite en la **misma** transacción el aviso `melora_loved_sync` con `{"user_id"}` (S7 §6; sale
al confirmar, como `purge_and_publish`, `signal_purge.py:94-102`). Logs: sólo `user_id` y recuentos.

#### 1.3.1 La detección de P3 tiene que ver a quien sólo tiene loved

`_EXPIRED_AUTH_ERROR_USERS` (`signal_purge.py:48-56`) sólo elige usuarios en `auth_error` vencido con algo en
`personalization_signal`, `lastfm_signal_sync`, `personalization_readiness`, `mix` o `recommendation_set`, a propósito
(«si no, cada hora se repetiría la purga», `:48`). Un usuario con `lastfm_loved_sync` (o ítems con like) pero sin
señales —vació sus loved (R10), o su purga de señales ya corrió antes de que exista S8— **nunca entraría en el bucle**
y su sync y sus expedientes abiertos sobrevivirían a DM-13. Arreglo: añadir a esa consulta
`OR EXISTS (SELECT 1 FROM lastfm_loved_item WHERE user_id = l.user_id) OR EXISTS (SELECT 1 FROM lastfm_loved_sync
WHERE user_id = l.user_id)`. El worker ya lee `lastfm_loved_item.user_id` (0049); para `lastfm_loved_sync` necesita
`SELECT (user_id)`, que va en 0050. Tras la purga ninguna de las dos tablas tiene filas del usuario, así que la
condición de «no repetir cada hora» se mantiene.

Expedientes abiertos **sin** ítem ni sync (residuo de antes de S8): no se detectan; no los hay hoy porque nadie ha
desvinculado con S6/S7 en producción (`melora` está en 0047). No merece un `SELECT` del worker sobre
`match_resolution`.

### 1.4 Dónde se llama

| Camino | Sitio | Nota |
|---|---|---|
| P1 | `link_store.py:541`, justo después de `delete_generated_data` | dentro del `if locked is not None` |
| P2 | `link_store.py:352`, justo después de `delete_generated_data` | vale igual con engine app o worker |
| P3 | `signal_purge.py:153-155`, dentro del `if status == "auth_error"`, después de `delete_generated_data` | **sólo `auth_error`**; con la detección de §1.3.1 |
| P4 | `instance_purge.py:_purge`, **sin** la función: el rol propietario lo hace con SQL global | §1.5 |

**P3 con `unknown_user`: no se purga loved [propia].** `PostgresSignalPurger` ya distingue: con `unknown_user` el
vínculo sigue y se conservan los mixes (`signal_purge.py:153-155`), porque el error 6 puede ser un método suelto
(DM-18). Loved sigue la misma regla: el paso 4 del runner ya borra lo que no tiene like cuando faltan las señales
(`loved_item_store.py:42-54`), y lo que tiene like se queda como memoria de biblioteca (DM-7) hasta que la lectura
vuelva a funcionar. Si la cuenta de verdad desapareció, el vínculo acabará en `auth_error` o lo quitará el usuario,
y entonces entra P3 o P1.

`delete_generated_data` **no** se amplía: su contrato es «mixes y recomendaciones» (`signal_purge.py:105-115`). Que los
tres sitios que la llaman sean exactamente los tres de loved es coincidencia útil, no motivo para mezclarlas.

Docstrings que quedan falsos y hay que corregir en S8-2: `signal_purge.py:1-7` (enumera lo que borra) y `:119` («el
worker tiene `DELETE` sobre las tres tablas»).

### 1.5 P4 — purga de instancia

Rol propietario, sin función. Tras `_DELETE_LOVE_SENT` (`instance_purge.py:134`), con `_delete_returning_users` para que
los usuarios entren en `affected` y reciban su aviso:

- `DELETE FROM lastfm_loved_item RETURNING user_id`
- `DELETE FROM lastfm_loved_sync RETURNING user_id`
- `UPDATE match_resolution SET state='expired', failure_kind=NULL, updated_at=now() WHERE request_kind='loved_sync'
  AND track_id IS NULL AND state IN (…abiertos…) AND requested_by_user_id IS NOT NULL RETURNING
  requested_by_user_id AS user_id`

Nuevos campos `loved_items`, `loved_syncs`, `loved_cases` en `InstancePurgeCounts` (`:88-102`),
`ChangeSummary.lastfm_data_purged` (`:165-179`), el log (`:183-199`) y la frase de `PURGE_EXPLANATION` (`:74-81`:
«…la cola de loved, **lo importado de tus loved de Last.fm (no los likes)**…»). **[orquestador, S8-3]** `_notify_affected`
**no** añade el aviso `melora_loved_sync`: el aviso de estado del vínculo que ya emite hace que el cliente relea
`GET /me/integrations/lastfm`, que lleva el bloque `loved_sync` (S9); un segundo aviso no daría información nueva y
`notify_loved_sync_changed` no encaja en la transacción de la purga. El `LOCK TABLE lastfm_link IN EXCLUSIVE MODE` (`:122`) ya excluye al
escritor del like (`FOR SHARE`) y al `seed_user` de §2.3.

---

## 2. Decisión 2 — orden y concurrencia

**Orden de bloqueos (no cambia):** vínculo primero, lo toma quien llama (P1/P2 `FOR UPDATE`, P3 `FOR SHARE`); después
la función toca filas de ítem, de expediente y de sync, en ese orden. Es el mismo orden vínculo → ítem del escritor del
like (`loved_like_writer.py:67-72`) y de `signal_purge`.

**Por qué ítems antes que expedientes.** `open_case` inserta el expediente y, en la misma transacción, apunta el ítem
(`_POINT_ITEM_AT_CASE`, `loved_case_store.py:64-68`); si el ítem ya no está pendiente deshace todo
(`_ItemNoLongerPendingError`, `:78-79`). Con el `DELETE` de ítems primero:

- Si la purga llega antes al ítem, el `UPDATE` de `open_case` espera, ve 0 filas al confirmar la purga y revierte su
  `INSERT`: no nace expediente.
- Si `open_case` llega antes, la purga espera en la fila del ítem; al confirmar `open_case`, el `DELETE` borra el ítem y
  la sentencia **siguiente** (el `UPDATE` de expedientes, instantánea nueva) ve el expediente recién confirmado y lo
  caduca.

Al revés (caducar primero) el `UPDATE` no vería el expediente de un `open_case` en vuelo y quedaría uno abierto sin
ítem. Sin ciclo de esperas: `open_case` no necesita nada que la purga tenga antes del ítem; `expire_with_mapping`
(`:117-146`) y `choose` sólo tocan el expediente; `settle` sólo el ítem; `mark_initial_completed` bloquea sync y sólo
**lee** ítems.

### 2.1 Interacción con el runner y el escritor

| Concurrente | P1/P2 (`FOR UPDATE`) | P3 (`FOR SHARE`, `auth_error`) |
|---|---|---|
| Escritor del like (`FOR SHARE` vínculo → `FOR UPDATE` ítem) | espera al vínculo; tras el commit no hay vínculo `linked` o el ítem ya no existe ⇒ `ABORTED_UNLINKED` o `NOT_APPLICABLE` | no espera, pero con `auth_error` devuelve `ABORTED_UNLINKED` (`loved_like_writer.py:70-71`) antes de tocar el ítem |
| Resolvedor, `open_case` | §2 | §2 |
| Resolvedor, `resolve_queued` sobre un expediente caducado | su `UPDATE` condicionado a estado abierto no casa ⇒ *superseded*; la ficha del cupo se pierde (S7 §4.2 ya lo aceptó citando esta purga, `m22b-s7-runner.md:224-228`) | igual |
| `choose` en «Needs your pick» a la vez | si `choose` gana, el expediente queda `resolved_manual` y el `UPDATE` de la purga no lo toca (ya no está abierto): queda como mapeo compartido, que es lo deseado; S7-c no encuentra ítem y no da like. Si gana la purga, `choose` ve el expediente caducado | igual |
| `settle` / pasos 2-5 del runner | 0 filas | 0 filas |

### 2.2 R19 y la fase A después de la purga

Tras P1/P2/P3 el usuario sale de `users_to_sync` (`loved_item_store.py:131-133`): no tiene señales `loved` ni fila de
sync. Lo que dice S7 (`m22b-s7-runner.md:85-88`: «1 no siembra […] Borrar `lastfm_loved_sync` sigue siendo S8») queda
cerrado por §1, **salvo una carrera que S8 tiene que cerrar**:

### 2.3 Carrera de `seed_user`: fila de sync huérfana

El runner lee `users_to_sync` (incluye al usuario), la purga confirma, y luego `seed_user` ejecuta `_ENSURE_SYNC_ROW`
(`loved_item_store.py:21, 235-238`), que **recrea** `lastfm_loved_sync` para un usuario ya desvinculado. Desde ese
momento `users_to_sync` lo lista para siempre y la fila sobrevive a DM-13.

**Arreglo [propio]:** `seed_user` toma primero `SELECT status FROM lastfm_link WHERE user_id = :user_id FOR SHARE`
(el app tiene `SELECT` completo, `0044:153`) y, sin fila o con estado distinto de `linked`, devuelve 0 **sin** asegurar
la fila de sync ni sembrar. Con P1/P2 (`FOR UPDATE`) serializa; con `auth_error` sale sin escribir; el worker que pasa
un vínculo a `auth_error` necesita bloquear la fila y también serializa. Consecuencia aceptada: en `auth_error` dentro
de la gracia no se siembra nada nuevo (las señales están congeladas igualmente). Actualizar la nota de S7 §2.1 en la
misma pieza.

---

## 3. Decisión 3 — `lastfm_love_sent`: manda ADR-0034

DM-13 dice que «los likes ya aplicados y la entrada en `lastfm_love_sent` **se quedan**». El código y el ADR anterior
dicen lo contrario y **mandan**:

- ADR-0034 §7, `docs/decisions/0034-lastfm-scrobbling.md:167`: «**Desvincular y revincular con otra cuenta borran cola y
  tabla** [PROPIA, extensión de D-293.7 del owner]: tras desvincular, un like anterior vuelve a ser "anterior a
  vincular", lo que deja un corazón de más y **nunca borra uno ajeno**». Implementado y probado (M22 S9, criterio D-1,
  `m22-scrobbling.md:488`) en `link_store.py:116, 347, 528`, y P4 también (`instance_purge.py:70, 134`).
- Si se conservara tras P2, un unlike posterior enviaría `track.unlove` **a la cuenta nueva** con los nombres de la
  vieja (el unlove se direcciona por nombre y sale si hay fila, `0034:163`). Eso es justo lo que el ADR protege.
- Donde DM-13 sí es correcto: P3 (el vínculo persiste y `PostgresSignalPurger` no toca `love_sent`) y `track_like`
  en todos los caminos.

**Enmienda de DM-13** (texto propuesto para `m22b-loved-sync.md:118-121`, va con la pieza S8-2):

> **[DM-13] Retención y privacidad** (R6, R8): `lastfm_loved_item` y `lastfm_loved_sync` se borran, y los expedientes
> `loved_sync` abiertos del usuario se caducan, al desvincular, al revincular con otra cuenta, al vencer la gracia de
> `auth_error` y en la purga de instancia (spec S8, `m22b-s8-purge.md`). Al borrar el usuario se borran ítems y sync (cascada y `USER_SCOPED_TABLES`), pero sus expedientes quedan abiertos y anónimos (`requested_by_user_id` a `NULL`, residuo §4 de S8). Los likes ya aplicados
> (`track_like`) **se quedan**: son biblioteca del usuario. `lastfm_love_sent` sigue ADR-0034 §7: se borra al
> desvincular y al revincular con otra cuenta (para no enviar `unlove` a una cuenta ajena) y se conserva en la gracia.
> La materialización en el catálogo compartido no dice de quién salió (residuo aceptado de M23b:80).

No es pregunta del owner: el owner no ve `lastfm_love_sent`; ve sus likes, que se quedan en todos los caminos.

---

## 4. Residuos (anotados, fuera de S8)

- **Borrar el usuario** pone `match_resolution.requested_by_user_id` a `NULL` (`0011:117-119`, `SET NULL`); sus
  expedientes `loved_sync` abiertos quedan abiertos y anónimos. Nadie los ve (todas las lecturas filtran por usuario) y
  es **lo mismo que ya pasa con los de importación de M20**. Preexistente.
- **Expedientes `transient_failure` huérfanos por el paso 4** en operación normal (S4 :64-68, «queda como evidencia y
  se reutiliza»): no se tocan; S8 sólo caduca en las purgas.
- **Memoria de DM-7 tras desvincular y revincular la misma cuenta.** Al borrar los ítems con like se pierde
  `removed_locally_at`. En el caso normal no tiene efecto: el escritor hace *upsert* en `lastfm_love_sent` también en
  `ALREADY_LIKED` (`loved_like_writer.py:81-85`), así que quitar el like en Melora envía `unlove` (M22) y la pista deja
  de estar amada en Last.fm; al revincular no se vuelve a sembrar. Sólo reaparece en Liked Songs si, **además**, el
  `unlove` no llegó o el usuario la volvió a amar en Last.fm (que es lo mismo que pasa hoy con un re-love: «un re-love
  en Last.fm no lo limpia» es sólo mientras el ítem existe, `loved_item_store.py:110-111`). Aceptado [propio]: vincular
  de nuevo es una importación nueva, coherente con ADR-0034:167. Demasiado estrecho para preguntar al owner; queda
  anotado por si lo ve.

---

## 5. Piezas (una cosa por encargo)

Las S implementan **y** sus unitarias (`tests/unit tests/architecture`); las I van después con `test-verifier`,
`melora_ci` y roles reales. Toda pieza con mutación: revertir antes de informar; si se acaban los turnos, decirlo en la
primera línea. `MELORA_DB_NAME=melora_ci` explícito en todo comando fuera de pytest.

| Pieza | Contenido | Depende de |
|---|---|---|
| S8-1 | **Migración 0050**: función `lastfm_loved_purge_user` (§1.3) + `GRANT SELECT (user_id) ON lastfm_loved_sync` al worker (§1.3.1); `downgrade` = `REVOKE` + `DROP FUNCTION`. Batería **entera**. Prueba de arquitectura si hay una que inventaríe funciones/grants | — |
| S8-2 | `purge_loved_data` + `LovedPurgeCounts` en `signal_purge.py`, cableado en P1, P2 y P3-`auth_error` (§1.4), detección de §1.3.1 en `_EXPIRED_AUTH_ERROR_USERS`, docstrings de `signal_purge.py:1-7, :119`, enmienda de DM-13 (§3). Unitarias: P3 `unknown_user` **no** la llama; los tres sitios la llaman después de `delete_generated_data` | S8-1, S7-4 (emisor del aviso) |
| S8-3 | P4: `instance_purge.py` (§1.5): SQL, recuentos, `ChangeSummary`, explicación, aviso | — (no necesita 0050) |
| S8-4 | `seed_user` con `FOR SHARE` del vínculo (§2.3) + nota de S7 §2.1 | — |

**Integración (cada una un encargo):**

| Encargo | Escenarios |
|---|---|
| I8a — función | Con `melora_worker` real: llamar la función borra ítems (con y sin like), caduca **sólo** los `loved_sync` abiertos **del** usuario (uno `import` suyo y uno `loved_sync` ajeno intactos; uno `resolved_manual` suyo intacto), borra la sync, `failure_kind` nulo en el que era `transient_failure`, la versión de Descargas se mueve. Negativo: el worker **sigue** sin poder `DELETE FROM lastfm_loved_item` ni `UPDATE match_resolution` directamente. `NULL` ⇒ error |
| I8b — caminos | P1 y P2 (las dos variantes: engine app y engine worker): tras el camino, cero filas de loved del usuario, `track_like` intacto, `love_sent` borrado; P2 con la misma cuenta no toca nada. P3: `auth_error` vencido purga; `auth_error` vencido **con sync y sin señales** purga (§1.3.1); `unknown_user` vencido no |
| I8c — carreras | `open_case` concurrente con P1 (§2): ningún expediente `loved_sync` abierto sin ítem al final, en los dos órdenes. `seed_user` tras P1 no recrea la sync (S8-4) |
| I8d — instancia | P4 con dos usuarios: recuentos, auditoría y avisos |

Orden recomendado: S8-1 → S8-4 → S8-3 → S8-2 → I8a → I8b → I8c → I8d.

---

## 6. Preguntas al owner

Ninguna. Nada de S8 cambia lo que el owner ve salvo que sus datos de loved desaparecen donde DM-13 ya decidió; sus
likes se quedan en todos los caminos. El único efecto visible posible (§4, tercer residuo) es estrecho y queda
anotado con decisión propia.
