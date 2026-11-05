# M22b · Revisión y auditoría

Un apartado por diff. Cada hallazgo, cerrado o con decisión explícita (`.claude/rules/milestone-gates.md`).

## S1 · migración 0048 (`7fafa651`)

### Auditoría de seguridad: PASS (2026-11-04)

Sin hallazgos altos ni medios.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| A1 | baja | `INSERT`/`UPDATE (artist, track, sent_at)` en `lastfm_love_sent`: una fila con nombres arbitrarios haría que un unlike posterior envíe `unlove` con esos nombres. Sin RLS, el aislamiento depende del código. Riesgo incremental casi nulo: el `api` ya escribe `lastfm_love_queue` desde 0045 | **S5**: el upsert filtra por el `user_id` del ítem, con prueba de que coincide; la sobrescritura de nombres sigue como S0-2 |
| A2 | info/baja | Leer nombres y `event_at` de `personalization_signal` amplía lo que una inyección SQL en el `api` podría leer. Hoy ningún código lo usa. Las columnas son el mínimo de §3.4 | **S3/S4**: toda lectura de `personalization_signal` y `lastfm_loved_item` con `WHERE user_id`, y prueba de aislamiento entre dos usuarios |
| A3 | baja | `UPDATE` sin columnas en `ytm_background_budget`: un `api` comprometido podría parar o inflar el cupo. El runner necesita casi todas las columnas | Aceptado. Opcional: listar columnas para que una futura no llegue sola al `api` |
| A4 | info | Desvincular, revincular a otra cuenta y la purga de instancia no borran las tablas nuevas (borrar el usuario sí, por cascada y `USER_SCOPED_TABLES`). Hoy nadie las escribe | **S8** cubre los tres caminos, no sólo desvincular |

Downgrade e interpolación sin hallazgo.

### Revisión de código: PASS (2026-11-04)

Columnas, CHECK, FK, `ON DELETE`, índices y downgrade coinciden con §3.1-3.4. Ningún CHECK impide un estado del diseño.
`track_id ON DELETE CASCADE` es el de §3.1, y `SET NULL` chocaría con el CHECK de `resolved`.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R1 | a corregir | §6 pide la batería de integración entera para una pieza con migración. El agente la corrió (2217 pasadas, 3 fallos: dos de permisos ya ajustados y uno de tiempos que pasa solo), pero no la repitió después de ajustarla | La batería entera se repite después de S2, con los dos diffs juntos: S2 ocupa ahora `melora_ci` y nunca van dos pytest a la vez |
| R2 | menor | `resolution_id` y `track_id` sin índice propio: borrar un `match_resolution` o una pista recorre la tabla entera | Anotado. Hoy nadie borra expedientes, y pistas sólo `demo_seed` |
| R3 | menor | Si se borra su `match_resolution`, un ítem queda en `needs_pick` con `resolution_id` nulo | **S3** trata ese caso como expediente cerrado |
| R4 | menor | Borrar la pista borra también la marca de DM-7, y el ítem puede reimportar un like que el usuario había quitado | Residuo aceptado: sólo `demo_seed` borra pistas |
| R5 | menor | No existe `test_migration_0048.py`, y 0045/0046 ahora prueban la cabeza | **I1** añade `test_migration_0048.py`: CHECK, índices y un downgrade que conserva `SELECT (user_id)` y `DELETE` |

## S2 · cupo por clases (`9bdf2a85`)

### Auditoría de seguridad: PASS (2026-11-04)

Inyección limpia: los f-strings sólo meten constantes del módulo y todo lo variable va enlazado. El tope, el disyuntor y el
espaciado de 5 s siguen siendo de instancia: cambiar de clase no los esquiva. Sin logs.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| A5 | info | La ráfaga máxima de la instancia sube de 20 a 25 fichas (20 del común y 5 del subcubo) | Pendiente de decidir junto con la revisión |
| A6 | media si S7 la incumple | Un sello `loved_incremental` vigente bloquea todos los mixes. Sólo la caducidad de 2 min y la regla «renovar sólo con ítems reservables» lo acotan | **S7** sólo renueva justo antes de reservar un ítem elegible. «Sync now» lleva su propio límite (S10). El reparto por usuario de DM-8 tiene que existir. Se audita en S7 |
| A7 | baja | El constructor no valida `loved_share` ni las capacidades. Ritmo y capacidad viven en cada proceso, así que el más generoso marca el tope | **S7**: el `api` construye el store con los mismos valores por defecto que el worker, sin sobrescribirlos |

### Revisión de código: PASS (2026-11-04)

Las reglas de §4 se cumplen en todos los estados. SET y WHERE coinciden. No se pierden ni se regalan fichas. Bajo
READ COMMITTED el WHERE se reevalúa sobre la fila nueva. `_EXPLAIN_DENIAL` nunca da SPACING a un mix bloqueado por demanda.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R6 | a corregir | Si `now()` queda por detrás de la última reserva, el tiempo transcurrido es negativo. Con espaciado ≤ 0 (sólo en pruebas), eso puede escribir `loved_tokens < 0` y lanzar `IntegrityError` | `GREATEST(0, …)` en las dos expresiones. Regresión en I3 |
| R7 | menor | `try_reserve` con `klass=MIX` por defecto: una llamada loved que olvide la clase reservaría como mix | `klass` pasa a ser obligatorio |
| R8 = A5 | menor | La ráfaga sube de 20 a 25 | Decisión mía: el común baja a 15 y la suma sigue en 20, como fija ADR-0014 |
| R9 | menor | Las unitarias nuevas no prueban la semántica de §4 | La cubre I3 (`84cb3579`, 23 pruebas, vistas en rojo con dos mutaciones) |

### Correcciones R6-R8 (`b848abe6`): re-revisión y re-auditoría PASS (2026-11-04)

- El `GREATEST(0, …)` no cambia nada cuando el tiempo transcurrido es ≥ 0. No queda ninguna llamada sin `klass=`. Con
  capacidad 15 las pruebas no se vuelven vacuas, y el peor caso por hora vuelve a 140, como en ADR-0036.
- La re-auditoría no encuentra interpolación nueva, ni forma de pasar de 120/h, ni logs.
- Regresión de R6: dos pruebas en `test_ytm_budget_classes.py` con la marca de relleno en el futuro. Las dos se vieron
  en rojo al quitar los `GREATEST` (`CheckViolationError`) y la mutación se revirtió con `cmp` idéntico.
- Menores cerrados: el doble de prueba usa ahora `*, klass`, y ADR-0037 §4 aclara que «capacidad 20» en ADR-0036 y m23b
  significa la ráfaga de la instancia (15 + 5).

### R1 cerrado: batería de integración entera sobre S1 + S2 (`8518b1c0`, 2026-11-04)

2243 pasadas, 1 omitida, 2 fallos, en 1 h 11 min. Los dos pasan solos (2 pasadas, código de salida 0), y ninguno
toca código de M22b:

- `test_playlist_import_runner_smoke::test_fallo_transitorio_se_reintenta…`: el que ya se había visto fallar en batería
  y pasar solo. Depende de los tiempos.
- `test_scrobble_purge::test_batches_of_500…`: borró 700 filas en un lote de 500. Es un defecto real de M22, no de
  M22b: `DELETE … WHERE id IN (SELECT … LIMIT … SKIP LOCKED)` no garantiza el `LIMIT` en PostgreSQL, porque según el
  plan la subconsulta se reevalúa. Queda como tarea aparte, fuera de M22b.

## S3 · `LovedItemStore` (`0009c4df`, `2ff96239`, `274ac3d6`; integración `e0c53072`)

Integración: 16 pruebas con el rol del `api` contra `melora_ci`, incluido el aislamiento entre dos usuarios (A2), con
tres mutaciones vistas en rojo. Sin defecto de producción.

### Auditoría de seguridad: PASS (2026-11-04)

Inyección limpia (las f-strings sólo meten `_ELIGIBLE`), columnas dentro de lo concedido en 0046/0048, sin logs, los
borrados no alcanzan a otro usuario ni a un `resolved`.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| F1 | media si S7 la incumple | Un ítem que el runner deje en `pending_resolution` con `not_before` nulo (excepción, caída) mantiene `has_reservable` en true y el sello vivo para siempre: bloquea los mixes (A6) | **S7**: cada intento escribe `not_before` o un estado final, sin salidas que no toquen la fila. Prueba: un resolvedor que lanza deja `has_reservable` en false |
| F2 | info | El reintento tras `loved_full` pone el contador a 0; ocurre una vez por lectura completa, no en bucle | Tenerlo en cuenta en el tope de S7 |
| F3 | baja | Faltaba la prueba de aislamiento entre dos usuarios contra la base (A2) | Cerrado en `e0c53072` |
| F4 | info | `users_with_loved_snapshot` es otra consulta entre usuarios y el docstring decía lo contrario | Corregido con R10 |
| F5 | info | Las escrituras de S4/S7 tienen que usar el `user_id` del ítem y recomprobar `pending_resolution`; la limpieza, bajo el mismo lock | **S4/S7**, se audita allí |
| F6 | info | `LovedItem` lleva nombres en su `repr` | **S7** no loguea el objeto, sólo contadores |

### Revisión de código: FAIL → corrección en curso (2026-11-04)

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R10 | a corregir | Un usuario que quita todos sus loved se queda sin filas en la instantánea, sale de la lista de usuarios y la limpieza no vuelve a pasar por él: sus pendientes siguen elegibles y el resolvedor le pondría like a lo que acaba de quitar | La lista pasa a ser la unión de la instantánea y `lastfm_loved_sync` (`users_to_sync`) |
| R11 | menor | Un `loved_full` incompleto se registra `malformed` pero fija `last_success_at`, así que el reintento de `failed` se dispararía a diario | El reintento exige `last_outcome IN ('ok', 'empty')` |
| R12 | info | Relojes del worker y de la base distintos en la comparación del reintento | Anotado, efecto de segundos |
| R13 | info | `next_batch` no bloquea filas: depende del advisory lock del runner | **S7** lo verifica |
| R14 | info | La marca `initial_completed_at` puede adelantarse a una página que llega entre la siembra y la evaluación | **S5**: evaluarla sin claves de la instantánea sin ítem |
| R15 | info | Una siembra masiva comparte `first_seen_at`; dentro de un usuario el orden es alfabético | Anotado; la spec no fija orden |
| R16 | info | Sin reserva, los mismos 20 se eligen cada turno y los resolubles por R0/R2 que van detrás esperan | **S4/S7** deciden si un ítem sin reserva cede su turno |

### Correcciones R10-R11 (`4a126007`): re-revisión y re-auditoría PASS (2026-11-04)

R10 y R11 cerrados, con regresiones de integración vistas en rojo (22 pruebas). Verificado que un `loved_full` completo
escribe sólo `ok` (con filas) o `empty` (sin filas). `melora_app` tiene `SELECT` de `last_outcome` (0048) y de
`lastfm_loved_sync`. Nada nuevo expuesto entre usuarios.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R17 | menor | El primer `empty` aún sin confirmar (DM-7) ya reabre los `failed`; si el vacío es real, un reabierto podría resolverse antes del segundo `empty` | Aceptado: es el mismo riesgo que ya tienen los pendientes y el ciclo de retraso que DM-7 acepta |
| R18 | menor | El reintento mira el último resultado: un `ok` seguido de un fallo de red retrasa el reintento hasta el siguiente `ok`/`empty` | Aceptado: se equivoca hacia el lado seguro |
| R19 = A-info | info | Un usuario desvinculado sigue en `users_to_sync()` hasta S8 (sus señales se borran, la fila de sync no). Antes de S8 es útil: la limpieza le borra todo lo que no tiene like | **S7**: para un usuario sin vínculo, sólo limpieza local, nada que use Last.fm. **S8**: borrar `lastfm_loved_sync` y decidir cómo se siembra al revincular, porque `initial_completed_at` sobrevive |

**S3 cerrada.**

## S4

### Batería de integración entera con la 0049 (`adf4b29a`, 2026-11-04)

2269 pasadas, 1 saltada, 1 fallo en 1 h 10 min. El fallo es
`test_playlist_import_runner_smoke::test_fallo_transitorio_se_reintenta…`, la tercera vez que se ve fallar en
batería. Ejecutada sola pasa (1,6 s). Es un fallo de tiempos ya conocido y no tiene que ver con M22b.
`test_scrobble_purge` no ha fallado esta vez.

Revisión y auditoría del diff de S4 (`9ffe36c6..`, con la 0049 incluida) pendientes: van al cerrar S4.

### Revisión y auditoría del diff de S4 (`9ffe36c6..fe6ee4b2`): PASS las dos (2026-11-04)

Sin bloqueantes. La integración de S4 (I-S4a-c) se escribe en paralelo; lo que sólo ella puede probar queda a su cargo.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R20 | a corregir | Un acierto R0/R2 con expediente propio abierto lo deja abierto y huérfano (el ítem pasa a `resolution_id = NULL`; nadie lo caduca) | **Corregir**: caducar también el expediente propio en R0/R2, filtrando por usuario |
| R21 | a corregir | Un `resolve_queued` que adopta un mapeo (`reused`) no llama a YouTube Music pero pone a cero el disyuntor | **Corregir**: sin `record_success` cuando `reused` |
| R22 | menor | `open_case` → None tras reservar, o `QUEUED` por carrera: reserva gastada con `WAIT` sin fecha | Aceptado: carreras raras que convergen por los pasos 3-4. Junto con A11 va a **S7** |
| R23 | menor | Un timeout que cae tras el commit de `resolve_queued` cuenta un TRANSIENT y el siguiente turno lo asienta por mapeo sin `resolution_id` propio | Aceptado: no se pierde nada |
| R24 | menor | Un expediente reutilizado conserva el `target_duration_s` con que se abrió | Aceptado: con D-317 sólo se abre sin duración tras 24 h o con normalizador viejo |
| R25 | menor | `find_resolved_mapping` no sigue pistas fusionadas (M20 igual) | **S5**: resolver la pista viva antes del like |
| R26 | info | `loved_item_store` importa `matching.service` vía `loved_outcome` | Anotado |
| R27 = A10 | Low | 0049 concede al `worker` `not_before`, que nadie lee desde D-317 | **Corregir en 0049**: la base del owner está en 0047, así que sólo `melora_ci` la tiene aplicada |
| R28 | info | `merged: dict` sin tipos | Se corrige con R20/R21 |
| A11 | Low | Reserva antes de `open_case`: un `None` gasta reserva sin `not_before` ni estado final (patrón F1) | **S7**, con F1 |
| A12 | Low | `expire_with_mapping` cierra por `id` sin comprobar que el expediente es del usuario | **Corregir**: filtro por `requested_by_user_id` |
| A13 | info | El mapeo entre usuarios da prioridad a `resolved_manual`: la elección de A resuelve automáticamente a B con la misma clave normalizada | Igual que M20, acotado a candidatos ofrecidos y detrás de R0/R2. Aceptado; se le comenta al owner |
| A14 | info | Actor de sistema: ningún endpoint lo expone; ritmo por `try_reserve` y reparto por usuario | **S7**: ningún endpoint invoca el resolvedor; prueba de que `cap=0` sin `system_actor` no materializa |
| A15 | info | La auditoría loved firma el sistema, sin `user_id` | Nada |

### Re-revisión de las correcciones (`fe6ee4b2..73a17d84`): FAIL por R29 (2026-11-04)

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R29 | **alta** | `_EXPIRE_OWN_CASE` (la corrección de R20) pasa a `expired` desde `transient_failure` sin poner `failure_kind = NULL`; el CHECK de 0011 lo rechaza. El ítem quedaría atascado para siempre (la excepción se repite en cada turno, sin asentar) | **Corregir**: `failure_kind = NULL`. Primero la integración en rojo, después el arreglo |
| R30 | media | El mismo defecto en `_EXPIRE_SUPERSEDED_SQL` (`matching/store.py`), que usa `adopt_resolved_mapping`: lo alcanzan loved (mapeo con caso en `transient_failure`) y M20 | **Corregir junto con R29**: es el mismo cambio y la misma prueba. Defecto heredado de M20 |
| R31 | baja | Ninguna integración cubre `expire_own_case` ni `expire_with_mapping` con el caso de otro usuario (lo central de A12) | **Corregir**: la integración del primer paso |
| R32 | baja | Si `melora_ci` conservara el `not_before` de la 0049 vieja, `test_migration_0049` saldría en rojo por el entorno | Medido después de la corrección: el worker no tiene `not_before` en `melora_ci`; la batería lo confirma |
| R33 | info | `_NEXT_BATCH` y `_HAS_RESERVABLE` leen `not_before`: si el runner de S7 corriera con `melora_worker`, A10 lo dejaría sin permiso | **S7**: decir con qué rol corre el runner (el diseño dice `api`) |

Re-auditoría de las mismas correcciones: **PASS**. A16 (permiso suelto de `not_before` en `melora_ci`) ya estaba
medido: `has_column_privilege` da falso tras la corrección. A17 (el ítem seguiría apuntando a un expediente caducado)
no ocurre: `settle` con RESOLVED y `own_case=False` deja `resolution_id = NULL`. Sin otras imágenes, CI ni worktrees
con la 0049 vieja: editarla en su sitio es seguro.

### Batería de integración entera sobre las correcciones (`73a17d84`, 2026-11-04)

2280 ok, 1 omitida, 1 fallo en 70 min: `test_playlist_import_runner_smoke::test_fallo_transitorio_se_reintenta_pasado_el_plazo_y_caduca_pasada_la_ventana`,
el inestable ya conocido (ver S1+S2). Repetido solo: 5/5 ok. R32 queda cerrado: `test_migration_0049` pasa en la batería.

### Corrección R29/R30 (`09f05da1`): re-revisión y re-auditoría PASS (2026-11-04)

`failure_kind = NULL` en `_EXPIRE_OWN_CASE` y `_EXPIRE_SUPERSEDED_SQL`; R31 cubierto con 4 integraciones (2 vistas en
rojo por `ck_match_resolution_failure_only_when_transient`). La revisión repasó todos los `UPDATE match_resolution`:
ningún otro saca un expediente de `transient_failure` sin limpiar `failure_kind`. La prueba de «otro usuario» sale roja
quitando cualquiera de los dos filtros de propiedad. Nota de la auditoría (informativa): el caso ajeno de esa prueba
está en `queued`, no en `transient_failure`.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R34 | media | Lo señalan las dos: `_LOCK_OWN_OPEN_CASE` admite `needs_choice` pero `_EXPIRE_SUPERSEDED_SQL` no. El resolvedor llama a `expire_with_mapping` (línea 76) **antes** de mirar `needs_choice` y no mira su resultado: un acierto por mapeo con el caso propio en «elige tú» da RESOLVED y deja ese caso abierto, huérfano (el patrón de R20 por otro camino) | **Corregir**: con el caso en `needs_choice`, `expire_with_mapping` lo caduca con `_EXPIRE_OWN_CASE` en la misma transacción (los expedientes loved no tienen filas de importación que rellenar; M20 caduca `needs_choice` sólo con el estado, `expire_pending`). Integración en rojo primero |

### Corrección R34 (`1edaf133`): re-revisión y re-auditoría PASS (2026-11-04)

El bloqueo lee el estado y un `needs_choice` propio se caduca con `_EXPIRE_OWN_CASE` en la misma transacción. El
expediente caducado sale de `_LIST_OWN_LOVED_PICKS_SQL`; los candidatos quedan en la tabla, igual que con
`expire_pending` de M20. Saltarse `_FILL_ITEMS_SQL` es correcto: no hay filas de playlist con referencia `lastfm:loved:`.
Auditoría: doble filtro por usuario (bloqueo y UPDATE); la prueba de «otro usuario» sólo sale roja si se quitan los dos.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R35 | baja | `loved_resolver.py:76` no mira el booleano de `expire_with_mapping`/`expire_own_case`: si una elección manual gana la carrera, el resolvedor asienta RESOLVED con la pista del mapeo y no con la elegida | **S7**, con R13/R16: si el cierre devuelve False, releer en vez de asentar |
| — | nit | Rama `needs_choice` con `rowcount` 0 devuelve False con commit, no rollback; no escribe nada | Nada |

## S5 · Escritor del like (`35f2afe6`) y limpieza S5b (`927d1795`)

Hechos medidos para D-318: ni la ruta de likes ni un disparador avisan de cambios en `track_like`; Liked se relee al
abrirse y con `lastfm.loved_sync.changed`. El escritor no emite nada propio.

### Auditoría de seguridad: PASS (2026-11-04)

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| A18 | info | El `DO UPDATE` sobrescribe con los nombres de Last.fm los de un love que mandó Melora; con una resolución equivocada, un unlike haría `unlove` del nombre de Last.fm | Lo pide DM-5; **S0-2** |
| A19 | hipótesis | Un `love` de Melora en cola para el mismo `(user, track)`, al entregarse, borra y reinserta `lastfm_love_sent` con los nombres de Melora | **Integración de S5**: cubrir el orden «love en cola, después import» |

### Revisión de código: FAIL por R36 (2026-11-04)

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R36 | **media-alta** | `_LINK_IS_LINKED` lee el vínculo sin bloquearlo. Desvincular y cambiar de cuenta lo bloquean `FOR UPDATE` y borran `lastfm_love_sent`; en la carrera, el escritor deja un `love_sent` vivo tras desvincular y, tras un cambio de cuenta, un unlike enviaría `unlove` a la cuenta nueva. `love_enqueue` ya lo resuelve con `FOR SHARE` | **Corregir**: vínculo `FOR SHARE` primero (orden vínculo → ítem, como `signal_purge`), que cubre también la comprobación (a). Unitaria del bloqueo; la carrera, en integración con dos conexiones |
| R37 | baja | El `DO UPDATE` también pisa `sent_at`; DM-5 dice sólo `artist, track` | **Corregir**: quitar `sent_at` del `SET`, alineado con la spec (`sent_at` es cuándo se mandó el love) |
| R38 | baja | Unlike concurrente con un like previo: entre el `INSERT … DO NOTHING` y el upsert, `delete_like` no ve rastro y no encola `unlove`; queda `love_sent` sin like | Residuo aceptado, se anota en DM-7 (cerrarlo pide UPDATE sobre `track_like`) |
| R39 | baja | Dos ítems que resuelven a la misma pista viva: el segundo queda `already_liked` y reescribe los nombres de `love_sent` | Aceptado (índice no único, CHECKs se cumplen) |
| R40 | baja | `_SET_OUTCOME` mueve `track_id` a la viva y deja `resolution_id` en el expediente que la resolvió | Aceptado: el expediente es la procedencia |
| R41 | baja | Unitarias sólo de parámetros; falta `loved_at=None` | **Corregir** la de `loved_at=None` y la de `FOR SHARE`; lo semántico va a integración |
| — | condición | Con el rol worker el upsert falla (sin UPDATE en `lastfm_love_sent`) | **S7** (R33): el runner corre con `api` |

### Correcciones R36/R37/R41 (`7880fae2`) y S5b (`927d1795`): re-revisión y re-auditoría PASS (2026-11-04)

R36 cerrado: el vínculo `FOR SHARE` va antes que el ítem y se serializa con `unlink` y con el cambio de cuenta (los dos
`FOR UPDATE`). No hay ningún camino que bloquee ítem → vínculo (grep en `src/`). S5b: la limpieza no alcanza ítems con
`like_outcome`; con el escritor en curso, la recomprobación de Postgres conserva el like aplicado.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R42 | baja | La rama nueva de S5b no tiene integración | **Integración de S5**: `resolved`+NULL sin señal se borra; con `imported` o con señal, se conserva |
| R43 | baja | La unitaria del estado no `linked` usaba `"unlinked"`, que no existe | **Corregido**: `auth_error` (0044) |
| R44 | info | Sin vínculo y sin ítem ahora da `ABORTED_UNLINKED` y no `NOT_APPLICABLE` | **S7**: no tratar distinto los dos resultados |
| R45 / A21 | info | La purga por gracia toma el vínculo `FOR SHARE`, compatible con el del escritor: puede aplicar un like con una señal que se borra a la vez. Borrar la cuenta durante el escritor puede dar deadlock, que Postgres resuelve abortando una | Aceptado: sólo afecta al propio usuario, sin cruce de cuentas; mismo patrón que los demás escritores `FOR SHARE` |
| A20 | info | `LovedLikeWriter` aún no se construye en `src/`; con el rol worker el upsert fallaría | **S7** (R33): engine app, con integración de permisos reales |

### Batería de integración entera sobre `448ea8fa` (2026-11-04)

2302 ok, 1 omitida, 1 fallo: otra vez `test_playlist_import_runner_smoke::test_fallo_transitorio_…`. No era inestable:
usaba `NOW` del módulo y en la batería el módulo se importa más de 10 min antes de ejecutarse, así que la ventana
`NOW + 10 min` quedaba por detrás del fallo recién escrito. Corregido en `3241059f` (reloj de ahora, como la prueba de
`interrupt_stale_readings` del mismo fichero); el fichero pasa 5/5. Incluye el arreglo de R29/R30 sobre el camino de M20
sin fallos nuevos.

### Integración de S5 (`29d05593`, 2026-11-04)

9 pruebas con `melora_app`, todas las de la lista salvo A19. Mutaciones vistas en rojo: sin `FOR SHARE` el escritor no
espera al bloqueo del vínculo (R36); con `sent_at` en el `DO UPDATE`, se pisa la fecha (R37).
**A19, cerrado sin prueba:** medido en `love_queue_store.py`. El worker entrega el love de Melora con los nombres del
catálogo, y después borra e inserta `love_sent` con esos nombres. Su bloqueo `FOR NO KEY UPDATE` del vínculo choca con el
`FOR SHARE` del escritor, así que van en serie. `love_sent` acaba con los nombres del último love enviado de verdad: es
el caso de nombres de A18, para **S0-2**.

## S6 · Picks y reconciliación DM-7 (`3ee129ec`, `9ccf7189`)

### Revisión PASS y auditoría PASS (2026-11-04)

Sin carreras dañinas con la elección (`_SETTLE_CHOSEN_TRACKLESS_SQL` cambia estado y pista a la vez), con el
resolvedor (sólo `pending_resolution`) ni con la limpieza. `match_resolution.track_id` es FK `RESTRICT` (0014), así que
la pista de un expediente resuelto no se borra. `already_liked` quitado también se marca (R38). Aislamiento correcto en
las tres funciones.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R46 | baja | `_SETTLE_RESOLVED_PICKS` no mira `resolution.state`: un expediente `dismissed`/`needs_choice` con pista daría un like no elegido | **Corregir**: `state IN ('resolved_manual','resolved_auto')` |
| R47 | baja | `test_open_cases_match_neither_pick_transition` es vacua (comprueba la ausencia del filtro que falta) | **Corregir** con R46 |
| R48 | info | Con R46, un `dismissed`/`expired` con pista no lo cubriría ninguna transición | **Corregir con R46**: `close` sin `track_id IS NULL` (D-316 Q4: descartado es «Couldn't be added») |
| A22 | info | El `EXISTS` de `close` no filtra por `requested_by_user_id`: el estado de un expediente ajeno decidiría el ítem propio | **Corregir**: un expediente que no es del usuario cuenta como abandonado (si sólo se filtra dentro del `EXISTS`, el ítem se atascaría) |
| R49 | info | Residuo: `needs_pick` con expediente en un estado que no sea `resolved_*`, `dismissed`, `expired` ni NULL | Ninguna ruta lo produce hoy; anotado |
| R50 / A23 | info | Sin llamador en `src/`. El runner debe usar el engine app, decidir si el escritor actúa en el mismo paso que `settle`, y emitir `lastfm.loved_sync.changed` cuando cambien recuentos | **S7** |

### Correcciones R46/R48/A22/R47 (`eef8d361`): re-revisión y re-auditoría PASS (2026-11-04)

Integración: 4 pruebas vistas en rojo antes del arreglo; el fichero da 18/18. En los caminos reales no queda ningún
`needs_pick` sin transición: `needs_choice` sólo pasa a `resolved_manual`, `dismissed` o `expired`, y un expediente
ajeno lo cierra el `NOT EXISTS`. `close` no puede cerrar una elección en curso (lee `needs_choice` o `resolved_manual`
confirmados). Ni el `rowcount` ni el estado final dependen de datos de otro usuario.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R51 | info | Un `needs_pick` con expediente propio en `queued`/`transient_failure`/`no_candidates`/`insufficient_metadata` no lo recoge nadie | Hoy inalcanzable (ninguna escritura devuelve un `needs_choice` a esos estados); aceptado |
| R52 | info | Un `resolved_*` sin pista tampoco; no hay CHECK que lo impida (medido: los CHECK de 0011 no lo cubren) | Aceptado: todas las escrituras a `resolved_*` ponen pista en el mismo `UPDATE` |
| R53 | menor | Falta la variante de A22 con expediente ajeno `resolved_manual` con pista | Opcional; **I2** (runner contra base) puede cubrirla |
| A24 | info | `_REMOVE_UNLOVED_WITHOUT_LIKE` mantiene el `EXISTS` sin `requested_by_user_id` | **S7**, por coherencia con A22; hoy inalcanzable |

## S7 · `LovedSyncRunner` (`e52f1aa8..9c1086a8`)

### Revisión (dos partes) y auditoría: PASS las tres (2026-11-05)

Medido aparte por el orquestador: A28 (GRANT del rol app para `resolve_queued(system_actor=True)`) lo cubre I-S4c
(`448ea8fa`, con `melora_app`); A27: el engine app usa el pool por defecto (5 + 10), y las tres claves de sesión del
`api` (9, 12, 13) retienen como mucho 3.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R54 | baja | La condición (ii) de `mark_initial_completed` no prueba «páginas sembradas»: `last_success_at` es reloj del worker y anterior al commit. R14 lo cierra (iv) (+ iii) | **Corregir** comentario y spec; I2c cubre «página confirmada entre siembra y 1b ⇒ no marca» |
| R55 | baja | Un usuario cuyos barridos acaban `malformed` (no cuadran, >200 páginas…) no termina nunca la importación inicial | **Decisión del orquestador**: (ii) acepta también `malformed` (la lectura ocurrió y sembró lo leído; lo que faltara entra como incremental). Si `loved_full` falla, la pausa de DM-14 lo dice |
| R56 | baja | El `WAIT` de 60 s gasta ficha sin mover `last_resolution_at` | Aceptado: sólo afecta al reparto entre usuarios, y es una carrera rara |
| R57 | info | `translate_queued` sin `daily_cap_until` | Anotado: inalcanzable con `system_actor` (D-316 Q2) |
| R58 | nit | `_MARK_INITIAL_COMPLETED` no fija `updated_at` | **Corregir** |
| R70 | media | Falta la prueba de arquitectura de A7 | **Corregir** |
| R71 | baja | A14 sólo recorre `routes/` | **Corregir**: todo `src/melora` con lista blanca |
| R72 | baja | Las ramas `DatabaseUnavailableError` del runner no se alcanzan (los stores no la traducen) | **Corregir**: `OperationalError`/`InterfaceError`/`OSError` cuentan como base caída; quitar el `raise` muerto |
| R73 | baja | El aviso de la fase B espera al final de la fase (hasta ~2 min) | **Corregir**: aviso por ítem en el bucle, como dice §6 |
| R74 | baja | Criterio R44 duplicado | **Corregir**: un predicado junto a `LikeWriteResult` |
| R75 | baja | Ninguna prueba fija «`after_choice` antes de leer la versión» | **Corregir** |
| R76 | baja | La red F1 no suma `transient`; faltan tipos; `engine`/`resolver` opcionales | **Corregir** los dos primeros; lo opcional se acepta (pruebas) |
| R77 | nota | Logs y pruebas de `loved_pick_follow_up.py` en inglés | **Corregir** los logs |
| A25 | baja | La elección dispara las transiciones sobre todos los `needs_pick` del usuario | Aceptado: acotado al propio usuario y al limitador de la ruta |
| A26 | info | `NOTIFY` no autenticado | **S7-5**: validar carga, sólo releer, entregar sólo al dueño |

### Correcciones (`0be6a831..bc9aec6d`): re-revisión y re-auditoría PASS (2026-11-05)

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R78 | baja | Ninguna prueba cubre el barrido `finally` del aviso en la fase B | **Corregir**, vista en rojo |
| R79 / A30 | baja | `notified_users` cuenta avisos, no usuarios | **Corregir**: renombrar a `notifications` y la prueba con «al final» |
| R80 | baja | El motivo de R55 era falso: un `malformed` con filas se reprograma pronto y lo que falta entra en el siguiente barrido completo (no como incremental); DM-14 no mira `loved_full` | **Se mantiene R55** (sin él, un `malformed` persistente deja «importing» para siempre); con uno transitorio la tarjeta sale antes de «importing», pero el siguiente barrido siembra pendientes y con pendientes nunca dice «al día» (DM-11). **Corregir** comentario, spec y fila R55. **S9**: un `loved_full` con `malformed` persistente no puede mostrar «al día» |
| A29 | baja | A14 no ve `**{"system_actor": True}` ni el runner invocado desde `app.state` en una ruta | **Corregir** la prueba de arquitectura |
| A31 | info | `OSError` en `_DATABASE_DOWN` es amplio; hoy el resolvedor convierte los fallos de red en TRANSIENT | **Corregir**: prueba que fije que `LovedResolver.resolve` no deja salir `OSError` |

### Batería de integración entera sobre `9c1086a8` (S7 con el runner en el lifespan, 2026-11-05)

2330 ok, 1 omitida, 0 fallos (71 min). Primera batería limpia de M22b; el runner de loved arranca en las cinco pruebas
que ejecutan el lifespan sin interferir.

## S8 · Purga de loved (`1fb26da0..d32e3bc0`) y retoques finales de S7 (`0548d54d`)

### Revisión PASS; auditoría FAIL por A32 (2026-11-05)

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| A32 | **media** | La función `SECURITY DEFINER` de 0050 lleva `SET search_path = pg_catalog, public` y tablas sin calificar: sin `pg_temp` explícito, Postgres busca antes en `pg_temp`, y un rol app/worker comprometido podría crear `pg_temp.lastfm_loved_item` con un disparador y ejecutar como el dueño. Contradice la convención de 0008:69-71 (`pg_catalog, pg_temp` y `public.` calificado), que el orquestador no vio al leer la migración | **Corregir 0050 en su sitio** (sólo vive en `melora_ci`; `melora` en 0047, sin imágenes con ella, mismo razonamiento que A10/0049): `pg_catalog, pg_temp` y `public.` en las tres tablas; vigilar que el disparador de descargas de `match_resolution` funcione con ese `search_path` (el defecto que cuenta 0008); reaplicar en `melora_ci` y repetir I8a-d |
| H1 | baja | El expediente caducado conserva `requested_by_user_id` y los términos | Aceptado: es la evidencia de M20 (`melora_app` sin `DELETE`, spec S4 §1.2) |
| H2 | baja | ¿Like tras una purga concurrente? | No: `settle` sobre un ítem borrado no escribe y el escritor da `NOT_APPLICABLE` al no poder bloquearlo |
| R81 | baja | DM-13 dice que los expedientes se caducan también al borrar el usuario; no es así (`SET NULL`, residuo §4 del diseño) | **Corregir** DM-13 y §3 del diseño |
| R82 | trivial | `_ENSURE_SYNC_ROW =text(` | **Corregir** |
| R83 | baja | `PURGE_EXPLANATION` dice «tus loved» en un aviso de instancia | **Corregir**: «los loved de Last.fm de cada usuario» |

### Corrección A32 y R81-R83 (`5743e22a..23d98910`): re-revisión y re-auditoría PASS (2026-11-05)

A32 cerrada: `search_path = pg_catalog, pg_temp`, las tres tablas calificadas, ninguna llamada implícita resoluble en
`pg_temp`, y el disparador de 0034 con `search_path` propio; `proconfig` fijado por prueba. Medido en `melora_ci`:
integraciones de la purga 29 passed.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R84 | baja | La tabla §0 del diseño de S8 marcaba «Borrar el usuario» como cubierto entero | **Corregido**: «ítems y sync cubiertos; expedientes: residuo §4» |
| H1 | info | `lastfm_loved_purge_user` se llama sin calificar | Aceptado: `pg_temp` no sombrea funciones, y una impostora correría con los privilegios del propio rol (como mucho, saltarse su propia purga) |

## S9 · Bloque `loved_sync` (`8aa4695b..a9b0d9f0`)

### Revisión PASS y auditoría PASS (2026-11-05)

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R85 | media | Con el vínculo en `auth_error` no se lee nada, y la tarjeta diría `up_to_date` (o `importing` con ceros tras la gracia) | **Corregir** (decisión del orquestador): la derivación recibe el estado del vínculo; con `auth_error` ⇒ `paused`/`lastfm_unreachable` (motivo existente; la tarjeta principal ya pide reconectar) |
| R86 | baja | Tras la purga por gracia de `unknown_user`, sin fila `loved_incremental`, la tarjeta pasa a `up_to_date` unos minutos | **Corregir**: con la importación inicial marcada y sin fila `loved_incremental`, `syncing` |
| R87 | baja | `total` no es la suma de los demás recuentos (`resolved` sin like aplicado, likes quitados en local) | **Corregir** §4.1 con una línea |
| R88 | baja | Ninguna integración ejecuta el lector ni el GET con un vínculo real | **Pieza de integración aparte** (I-S9) |
| R89 | nit | Un viaje más por el `SELECT now()` | Aceptado: no es camino caliente |
| A34 | info | `load_snapshot` sin transacción: con un desvincular concurrente podría devolver datos propios efímeros | Aceptado: datos propios, sin fuga |
| A35 | info | El bloque también sale con vínculo no `linked` | Cubierto por R85 |
| — | nota C1 | Parsear `state` y `paused_reason` con tolerancia: un valor desconocido se pinta como `paused` genérico | **C1** |

## S10 · «Sync now» (`079c4ab0`) y correcciones de S9 (`149e3a44`)

### Revisión FAIL por R90; auditoría PASS (2026-11-05)

R85-R87 de S9, bien hechas. Auditoría: aislamiento por sesión, el límite de 5 min en la base no se salta reiniciando,
privilegios exactos de 0048.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R90 | **media** | Con el vínculo en `auth_error`, «Sync now» devuelve `409 lastfm_not_linked`, que contradice la tarjeta (`paused`) | **Corregir**: `409 lastfm_auth_error`, el patrón de `RetryRefusal.AUTH_ERROR`; §4.2 lo dice |
| R91 | baja | Dos pulsaciones a la vez sin fila de sync se aceptan las dos | **Corregir**: `INSERT … ON CONFLICT DO NOTHING` antes del `SELECT … FOR UPDATE` (crear la fila antes es inocuo) |
| R92 | baja | DM-9 cita un limitador en memoria que no existe; §4.1 y DM-14 no recogen R85/R86 | **Corregir** la spec |
| R93 | nit | Comentario de `_read_loved_sync` desfasado | **Corregir** |
| R94 | baja | Aceptar «Sync now» no avisa a las otras sesiones | **Corregir**: `notify_loved_sync_changed` tras el commit |
| R95 | baja | Falta la prueba de ruta «con `paused` se acepta y dice `paused`» | **Corregir** |
| R96 | baja | El `syncing` de R86 no caduca | **Comprobar** que el worker recrea `loved_incremental` tras la purga por gracia; si no, acotarlo a 10 min |
| A36 | baja | «Sync now» se salta el aplazamiento propio del usuario | Aceptado: es la forma de reintentar (§4.2), y queda acotado a 1 cada 5 min |
| A37 | hipótesis | Ráfagas de lecturas | Cubierto: el lector tiene marcapasos de instancia y una señal por turno |
| A38 | info | Sin limitador en memoria en el POST | Aceptado: el coste recae sólo en la propia sesión |

### S7-5 (`7ed21923`) y correcciones de S10 (`9181a21b`): revisión y auditoría PASS (2026-11-05)

A26 cumplido entero: carga validada (tipo, ≤80 bytes, sin claves duplicadas ni constantes, sólo `user_id` canónico),
nunca registrada; relectura con `JOIN app_user`/`lastfm_link`; `{state}` sólo al hub del dueño. R90-R96 de S10 bien.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R97 | media | Si cae la escucha del servidor no se emite `lastfm.loved_sync.changed`; la tarjeta se relee por `account.link_changed` nulo, pero Liked Songs (D-318) no | **C1** relee Liked también con `account.link_changed` nulo y con `hello`; se corrige §6 del diseño de S7. Sin cambio de contrato |
| R98 | baja | El SQL de `read_loved_sync` (listener) no se ejecuta en ninguna prueba | **Integración aparte** |
| R99 | baja | `parse_loved_sync_payload` idéntico a `parse_scrobbling_payload` | **Corregir**: un parser común |
| R100 | baja | Import duplicado en `app.py`; `lambda` y `partial` para lo mismo | **Corregir** |
| R101 | baja | Docstring de `loved_sync_notify.py` desfasado (tres llamadores en `api`) | **Corregir** |
| R102 | info | `read_loved_sync` repite la derivación de `_read_loved_sync`; `if state is not None` muerto | **Corregir**: una función compartida; quitar lo muerto. El nombre del evento se queda (`playlist_import.changed` también lleva punto) |
| A39/A40 | baja/info | Coste y avisos perdidos con `NOTIFY` forjados | Aceptado, como scrobbling |
| A41 | info | Entrega a todas las sesiones del dueño | Nada |
| A42 | info | Comentario «siguen vinculados» incluye `auth_error` | **Corregir** |

## Cliente · C1-C3 (`1bad4c7d..58d313ca`)

### Revisión FAIL por R103; auditoría PASS (2026-11-05)

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R103 | **alta** | Cada aviso hace un `reload()` de Liked que la cambia por la página 1 y la vuelve a hacer crecer: con más de 50 likes, Liked abierta encoge a 50 y salta el scroll cada ~30 s durante la importación (justo el caso de D-318); un aviso durante una relectura la corta | **Corregir**: relectura silenciosa que acumula las páginas aparte y cambia `entries` de una vez, nunca más corta que la anterior; prueba con más de una página |
| R104 | media | `hasLoaded` sigue en `true` toda la sesión: relee Liked aunque esté cerrada; con `hello` y Liked abierta relee dos veces | **Corregir**: relee sólo la vista montada (aviso que escucha la vista, como su `onResync`); quitar `hello` de `LastFmSync` (la vista ya lo cubre) |
| R105 | media | `sync_now_available_at` (hora del servidor) contra el reloj del dispositivo: un reloj atrasado deshabilita el botón más de 5 min | **Corregir**: acotar a 5 min |
| R106 | media | El cambio de estado se anuncia dos veces (anuncio y región viva) y la región viva anuncia cada recuento | **Corregir**: sólo el anuncio explícito |
| R107 | baja | `discarded` revierte el optimista en silencio | **Corregir**: deshabilitar mientras el cerrojo está tomado o tratarlo como «no se pudo, reintenta» |
| R108 | baja | La marca de error no se borra si luego llega `up_to_date` | **Corregir**: limpiarla al cambiar el estado |
| R109 | baja | Falta la prueba de que un cambio de usuario descarta la relectura programada | **Corregir** |
| R110 / A43 | info/baja | `Retry-After` repetido lanza; uno enorme desborda y deja el botón en «Syncing…» | **Corregir**: `headers['retry-after']?.firstOrNull`, tope de 1 h y cálculo que no lance dentro de `setState` |
| R111 | info | §5 aún cita «storage limit reached» | **Corregir** la spec |
| A44 | info | Un servidor que emitiese sin parar provocaría un ritmo acotado pero indefinido | Lo acota R104 (sólo vista abierta) y la ventana; aceptado (servidor propio) |
| A45 | info | Sin logs ni credenciales nuevas | Nada |

### Batería de integración entera sobre `23d98910` (0050 corregida, S8 completo, 2026-11-05)

2348 ok, 1 omitida, 1 fallo (77 min): `test_queue_fields::test_paused_by_you_conserva_su_hueco…`, orden de dos ítems
`paused_by_you` (código de M15, ajeno a M22b). Repetido solo: 10/10. Sacado como tarea aparte. La 0050 con
`search_path` corregido y toda la purga pasan en la batería. Lo posterior (S9, S10, S7-5, limpieza) va en la batería
final antes del APROBADO.

### Correcciones R103-R111 (`1021b623..54dc0926`): re-revisión FAIL por R112; re-auditoría PASS (2026-11-05)

A43 cerrada (cabecera repetida y valores enormes; el botón nunca queda en «Syncing…»). Sin mezcla entre usuarios.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R112 / A46 | **alta** | `refreshInPlace` no sube la generación: si termina durante un `reload()` de varias páginas, las siguientes páginas del `reload` se añaden sobre la lista completa ⇒ filas duplicadas. Pasa al reconectar con Liked abierta | **Corregir**: la relectura silenciosa no aplica si `isLoading` (al empezar y antes de escribir) y se repite al terminar el `reload` para no perder el aviso; prueba de la carrera, con mutación en rojo |
| R113 | media | Un resultado de descarga aplicado durante la relectura se pierde al sustituir la lista | **Corregir**: contador en `applyDownloadResult`; si cambió, reaplicar sobre la lista nueva; prueba |
| R114 | baja | La relectura correcta deja un `error` viejo | **Corregir**: `error: null` |
| R115 | baja | `on Object { result = null; }` traga la excepción | **Corregir**: reportarla (`FlutterError.reportError`) manteniendo la marca |
| A47 | info | Sin logs ni credenciales nuevas | Nada |

### Correcciones R112-R115 (`c7f4fe6d`): re-revisión y re-auditoría PASS (2026-11-05)

R112 cerrado en los cuatro órdenes (reload durante la relectura, relectura durante el reload, dos reloads, cambio de
usuario con la marca puesta). R113 sin bucle: `applyDownloadResult` sólo lo llama el Download de una pista.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R116 | baja | `_downloadResultCount++` va después de la salida temprana «la pista no está en la lista»: una pista recién llegada descargada durante la relectura sale como no descargada | **Corregir**: subir el contador tras comprobar la sesión; prueba |
| R117 | info | Un aviso antes de la primera página del primer `reload` se descarta por `!hasLoaded` | **Corregir**: tratar `isLoading` antes que `hasLoaded` (posponer) |
| A48 | info | `reportError` podría llevar un trozo de respuesta en un `FormatException`; hoy sólo a consola local | Anotado: filtrar si algún día hay destino remoto de errores |
| A49 | info | `_downloadResultCount` no se reinicia al cambiar de sesión | Nada: la generación ya descarta la relectura |

## Revisión y auditoría finales de lo pendiente (`5231fbf1..ebd49abd`): PASS las dos (2026-11-05)

R116/R117 correctos y R112 intacto. Integraciones sin credenciales reales, todas sobre `melora_ci`, con aislamiento
entre usuarios real.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R118 | media | Ninguna integración recorre runner → `NOTIFY` real ni «turno sin cambios ⇒ sin aviso» (I2d / R50 / A23) | **Endurecer**: prueba con `notify_loved_sync_changed` real y `LISTEN`: aviso en el primer turno, ninguno en el segundo |
| R119 | baja | `_RESTORE_BUDGET` de phase_b no limpia los sellos de demanda | **Endurecer**: el reset de `test_ytm_budget_classes.py` |
| R120 | baja | Prueba de lote frágil por tiempos (dos `NOTIFY` en el mismo lote de 50 ms) | **Endurecer**: ventana mayor o «al menos uno y todos iguales» |
| R121 | baja | Atributos privados como costura de prueba | Aceptado con nota |
| R122 / R123 | info | Sello que caduca sólo a nivel de store; `seeded == 2` depende de que nadie más deje señales | **Endurecer**: referencia en el docstring y una línea de comentario |
| R124 | info | `TRUNCATE` según el patrón de la batería | Nada |
| R125 | info | `test_loved_sync_runner_phase_a.py` (I2a, `c5bb9428`) sin revisar | **Revisión aparte** |
| A50 | baja | Falta la prueba HTTP de que otro usuario no puede elegir un pick loved ajeno | **Endurecer**: 404, nada cambia, sin aviso |
| A51 | baja | `conftest` no rechaza que la base de pruebas sea la de producción, y hay `TRUNCATE` globales | **Endurecer**: abortar si `MELORA_TEST_DB_NAME` coincide con la base de producción o `current_database()` no es la de pruebas |

### Revisión de I2a (`c5bb9428`, R125): PASS (2026-11-05)

Los siete escenarios de la matriz y la siembra; sin dependencia del reloj ni restos. Al endurecimiento: **B1** comprobar
tras el unlike que el paso 3c no vuelve a dar el like; **B2** contadores dependientes de una base limpia (vaciar las
señales loved en el arnés o contar sólo al usuario sembrado, en las pruebas hermanas a la vez); **B5** comentario de
`_SETTLE_RESOLVED_PICKS` («en el siguiente turno»: ahora es el mismo). B3/B4 informativos: la rama `needs_pick` del
filtro S7-e la cubre su unitaria.

### Batería de integración entera sobre `70145de6` (M22b completo, 2026-11-05)

2385 ok, 1 omitida, **0 fallos** (72 min). Cubre todo lo posterior a `23d98910`: S9, S10, S7-5, las correcciones
R103-R112 y las integraciones I2a-I2d, I4 e I-S7c.

### Endurecimiento cerrado (`35ee899a..` B1/B2, 2026-11-05)

A51 (guarda de base de producción), A50 (pick loved ajeno: 404, sin cambios ni aviso), R118 (NOTIFY real del runner),
R119, R120, R122, R123, B1, B2 y B5, cada uno con su prueba vista en rojo cuando cambia comportamiento. Pendiente de
re-revisión junto con E1.

### Prueba real en el emulador con la cuenta del owner (2026-11-05)

Servidor reconstruido (0048-0050 en `melora`). Importación de 61 loved: tarjeta «Importing · 36 of 61» y luego
«Up to date · 61», 4 picks, 8 sin añadir. Liked se relee ~1 s después de cada aviso. Elegir un pick da el like al
instante y **no** sale `track.love` (cola vacía, sin trazas en el worker). «Sync now»: 202, «Syncing…» y, tras
reabrir, «Available in 5 min» deshabilitado (el 429 no es alcanzable desde la interfaz; lo cubre la integración).

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| E1 | media | Tras «Sync now» sin novedades la tarjeta se queda en «Syncing…» indefinidamente: el servidor ya deriva `up_to_date`, pero el cambio lo hace la lectura del worker y sólo el runner avisa (y sólo con recuentos) | **Arreglar**: el worker avisa al terminar `loved_incremental`/`loved_full` (spec §3 paso 6 enmendado) |

### Re-revisión y re-auditoría de `70145de6..44de4061` (endurecimiento + E1): PASS y PASS (2026-11-05)

E1 avisa sólo tras confirmar, sólo con el `user_id` del dueño, nunca en lecturas descartadas, y un fallo del `NOTIFY`
no deja nada a medias (mismo patrón que el runner). El aviso por página de `loved_full` lo agrupa el listener (0,5 s).
Los estados que siguen sin aviso son todos por tiempo (`SYNCING_WINDOW`, `FAILING_PAUSE_AFTER`) y se ven en el
siguiente reintento, que ahora sí avisa.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R127 | media | Ninguna unitaria E1 prueba que una lectura loved **descartada** (`applied` falso, éxito o error) no avisa; dos mutaciones sobreviven | **Arreglar**: prueba parametrizada, vista en rojo |
| R128 / A55 | baja | A51 compara con el `MELORA_DB_NAME` del mismo entorno; con `MELORA_DB_NAME=melora_ci` y `MELORA_TEST_DB_NAME=melora` da verde | **Arreglar**: rechazar también `melora` por nombre y exigir sufijo de prueba |
| R129 | baja | El notificador se inyecta por atributo privado y nadie prueba el cableado de `main.py` | Aceptado con nota (como R121); el emulador lo prueba de punta a punta |
| R130 / R131 / R132 | info | `sleep(1.0)` sobrante; R120 ya no comprueba el lote; `DELETE` global en el arnés | Nada |
| A52 | info | Docstring de `loved_sync_notify.py` dice que sólo llama el proceso `api` | **Arreglar** con R127 |
| A53 | baja | La batería de concurrencia no usa la guarda A51 (sólo `!= "melora"` a mano) | A mejoras (`improvements.md`) |
| A54 | baja | Los helpers que truncan (`seed_playback.vaciar_catalogo`) no llevan guarda propia | A mejoras |
| A56 | info | La unitaria de la guarda no se aísla del `.env` (no abre conexión) | Nada |

### Re-revisión de `05724ddd..173a548e` (R127, A52, R128): PASS (2026-11-05)

R127 mata las dos mutaciones (cada una con un par distinto de casos, mutando en memoria). A52 coincide con el código.
R128 falla cerrada (`pytest.fail`, no `skip`) y el camino feliz `melora_ci` sigue. Diff sin código de producción.

| # | Sev. | Hallazgo | Decisión |
|---|---|---|---|
| R133 | baja | El docstring de `_refuse_production_database` no menciona el sufijo `_ci`/`_test` | **Arreglar** (una línea, tras la batería) |
| A57 | baja | La batería de concurrencia no tiene la guarda de R128 | Ya en mejoras §46 (A53) |

### E1 verificado en el emulador con el servidor reconstruido (2026-11-05)

`POST …/loved-sync` 14:10:36 → relectura automática 14:10:41 → «Up to date · 61» y «Available in 5 min», sin salir de
la pantalla.

### Batería final sobre el árbol entregado (2026-11-05)

`tests/integration` completa sobre `af390c8d` (código idéntico a `173a548e`): **2391 ok, 1 omitida, 0 fallos**
(1 h 14 min, `EXIT=0`). R133 aplicado después: sólo docstring en `tests/integration/conftest.py`; las 7 pruebas de la
guarda siguen verdes. Sin hallazgos abiertos que bloqueen el cierre.
