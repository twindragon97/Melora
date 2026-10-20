# M19 — Revisión y auditoría del diseño (antes de código, 2026-10-20)

Sobre ADR-0027 y `docs/specifications/m19-realtime.md` (`3a9ab5e`, `416817e`). Auditoría
de seguridad **BLOCK** (1 crítico) y revisión técnica **BLOCK** (5 altos). Ninguna pieza se
encarga hasta que el arquitecto corrija los dos documentos con estas decisiones.

## Bloqueantes y decisión del orquestador

| id | hallazgo | decisión |
|---|---|---|
| A-C1 / R-H3 | Los triggers diferidos corren con el rol que confirma: el worker (`melora_worker`) no tiene permisos sobre `job_requester`, `app_user` ni la tabla nueva ⇒ el primer cambio de estado del worker falla en el COMMIT y entra en bucle. La spec dice «no `SECURITY DEFINER`» y no da GRANT. | Patrón ya usado en 0007/0008: **funciones de trigger `SECURITY DEFINER`, propiedad de `melora_owner`, `SET search_path = pg_catalog, pg_temp`, nombres cualificados (`public.…`), `REVOKE ALL … FROM PUBLIC`**; el ayudante que incrementa no es definer y tiene `EXECUTE` revocado; app y worker **sin DML** sobre `user_download_version` (la app sólo `SELECT`). S1-IT con un cambio de estado confirmado **como `melora_worker`**. |
| R-H1 | uvicorn espera a que acaben las conexiones antes del *lifespan*: con un stream abierto el apagado nunca llega a cerrar nada. | La señal de salida la gestiona el arranque: **`uvicorn.Server` con `handle_exit` que activa un evento de la app** que todo generador SSE vigila y con el que termina; además `timeout_graceful_shutdown` acotado. Prueba con un `uvicorn.Server` real. |
| R-H2 / A-L4 | Un borrado de usuario concurrente hace fallar el COMMIT del escritor (FK al insertar o reintentar el contador). | **La migración rellena una fila de contador para cada usuario existente y un trigger crea la fila al dar de alta un usuario**: el trigger de descargas sólo hace `UPDATE` (0 filas si el usuario ya no existe, sin comprobación de FK). Escribir el invariante: ninguna transacción que tenga `app_user FOR UPDATE` escribe tablas de descargas de otro usuario. IT: escritor bloqueado antes del COMMIT → borrado confirmado → el escritor confirma sin error. |
| R-H4 | La tabla nueva no está en `USER_SCOPED_TABLES` ⇒ `test_user_scoped_tables_registry` falla. | Registrarla en S1. |
| R-H5 / R-M1 | `get_playlist` usa `FOR SHARE` + `lock_timeout`: incompatible con `READ ONLY` y frágil bajo `REPEATABLE READ`. | **Sólo la versión y las lecturas de estado de descarga** (proyecciones, `load_list_bulk_info`, filas) comparten una transacción `REPEATABLE READ, READ ONLY`; cabecera y elementos de la playlist, metadatos, permisos y `user_state` quedan fuera. Tabla por ruta en la spec (las tres vistas de `/me/downloads`, los GET de lote, las cuatro listas, `track-rows/lookup`, la página de artista externo y la relectura del hub). La llamada al proveedor siempre **antes** de abrir la transacción. IT de coherencia: leer contador → otra conexión confirma un cambio del usuario → leer filas en la misma transacción → las filas no lo reflejan y `version` cuadra. |

## Medios y bajos, con decisión

| id | decisión |
|---|---|
| A-M1 | El trigger de `acquisition_job` sólo toca a los solicitantes **`active`** (y a `paused` únicamente en transiciones terminales); nunca a `cancelled`/`fulfilled`. Usa el índice parcial `ux_job_requester_live`. IT: el contador de un solicitante cancelado no se mueve. |
| A-M2 | Parseo estricto por mensaje en la escucha (`melora_downloads`: sólo UUID; `melora_progress`: JSON ≤ 300 B, campos acotados), errores capturados por mensaje sin salir del bucle, registro limitado sin eco del payload; `seq` acotado o reiniciado por intento. |
| A-L1 | Revalidar **por `session_id`** (patrón `MediaSessionLiveness.require_alive`: `revoked_at`, `expires_at`, `app_user.status`) y capturar la caducidad del access token al conectar; el stream termina a esa hora, nunca después. |
| A-L2 | La revalidación de 30 s también comprueba el permiso de descargas. |
| A-L3 | Una caída de BD en la revalidación cierra con un final **reintentable**, no `reauthorize_required`. |
| A-L5 | La conexión de escucha nunca abre transacción; `pg_notification_queue_usage()` en salud u observabilidad. |
| A §3 / R-L3 | El progreso en memoria sólo se aplica a filas cuyo `row_state` propio sea `downloading`, en REST y SSE. |
| R-M2 | `track-rows/lookup` y la página de artista externo (recorrido E2) también llevan `version`. |
| R-M3 | **Regla del cliente simplificada: un suelo por usuario.** Se descarta la parte de estado de descarga de cualquier respuesta o evento con `version` menor que la máxima vista; `>=` se aplica. Más simple que por clave y cierra el hueco de E2 sin canal. |
| R-M4 | Identidad del intento: el `job_attempt` abierto del job (o `MAX(attempt_no)`); un `attempt`/`seq` nulo cuenta como menor que cualquier valor. |
| R-M5 | Nombrar las funciones reales (`derive_row_availability`, `load_track_projections`, `merge_download_rows`); nada de inventar `track_download_state`. |
| R-M6 | El cliente **mapea, nunca recalcula**: disponibilidad de la fila = `row_state` tal cual; `removed` con el `row_state` del servidor; la clave de fila es la de `merge_download_rows`. |
| R-M7 | El hub y su último estado enviado se descartan al cerrarse el último stream del usuario; la marca de sucio se limpia **antes** de releer; definir qué pasa con los jobs de progreso al reiniciar la foto. |
| R-M8 | Clave 10 registrada en `advisory-lock-keys.md` **en S1**; fijar su `lock_timeout` y la consecuencia (aborta la transacción del escritor). |
| R-M9 | Partir piezas: S1a (tabla, relleno, alta de usuario, función, `job_requester` + `acquisition_job`, GRANT, registro, `USER_SCOPED_TABLES`), S1b (lotes y `match_resolution`); S1-IT en dos; S3 en listas y acciones (o por ruta); S9 en stream+eventos, auth/TTL/límites, cola y apagado. Pasar a §0 como hechos: el worker publica el asset y `available` en la misma transacción (`worker.py:1023-1058`, verificado por el orquestador); `bulk_download_item` no tiene `user_id`; `match_resolution.requested_by_user_id` es nulable con `ON DELETE SET NULL`. |
| R-L1 | E1: tamaño mínimo del fichero de prueba o aceptar la barra indeterminada (D-225); S9-IT exige ≥ N eventos `download.progress` por fila contra el servidor real. |
| R-L2 | Anotar en el ADR que, con el canal abierto, el paso a disponible por la descarga de **otro** usuario se ve en ≤ 30 s. |
| R-L4 | `uv lock` y comitar `uv.lock` con el nuevo suelo de fastapi. |
| R-L5 | Id de migración fijo (`0033_user_download_version`) y bajada que quita triggers, funciones y tabla. |

## Re-auditoría del diseño corregido (`4347ce0`): PASS

Bajos que se aplican en los encargos de cada pieza (no reabren el diseño):

| id | se aplica en | qué |
|---|---|---|
| RA-L1 | S1a | La función del trigger `AFTER INSERT ON app_user` también es definer endurecida (propietario `melora_owner`, `search_path` fijo, `REVOKE ALL`), cuerpo sólo `INSERT … ON CONFLICT DO NOTHING`, no diferido; el trigger se crea antes del relleno, que usa `ON CONFLICT DO NOTHING`; la prueba crea el usuario como `melora_app`. |
| RA-L2 | S1a | El ayudante lleva su propio `SET search_path = pg_catalog, pg_temp` y es de `melora_owner`; IT: `melora_app` y `melora_worker` reciben `permission denied` al llamarlo. |
| RA-L3 | S6 | El uso de la cola de NOTIFY sólo a registros o métricas internas, nunca a `/healthz` ni a rutas sin autenticar. |
| RA-L4 | S6 | Parseo estricto en Python: tipo exactamente `int` (sin `bool`), cotas explícitas (`a`,`s` ≤ 2^31-1; `b`,`t` ≤ 2^53), 300 B medidos en bytes antes de parsear, sin claves desconocidas, sin `NaN` ni duplicadas. |
| RA-L5 | doc (D1) | NOTIFY no está autenticado: sus datos nunca deciden autorización ni visibilidad, sólo valores de progreso y relecturas; reformular «nunca sale del proceso» como «sólo salen campos validados y reserializados». |
| RA-H (hipótesis) | S1a | **Decisión: el borrado de usuario toma `pg_advisory_xact_lock(10, 0)` antes del `DELETE`**, para no interbloquearse con un escritor que ya tiene la clave 10 y actualiza el contador de ese usuario; IT con las dos transacciones en su fase de confirmación. |

## Re-revisión técnica del diseño corregido (`4347ce0`): BLOCK — ronda 2, decisiones

| id | decisión |
|---|---|
| R2-H1 (interbloqueo borrado ↔ confirmación del worker) | **El primer paso del ayudante, antes de pedir la clave 10, comprueba que existe la fila de contador del usuario y si no, vuelve sin hacer nada.** La transacción que borra ve su propio borrado y nunca pide la clave 10; el worker espera el cerrojo de fila y luego actualiza 0 filas. **Sustituye a la decisión RA-H** (el borrado ya no toma la clave 10). IT con el orden inverso: el worker con la clave 10 en su COMMIT mientras el borrado está a mitad, y ambos confirman sin error. |
| R2-H2 | Búsqueda (`routes/search.py`) e historial (`routes/history.py`) devuelven estado de descarga: entran en la tabla de §1.2 (proveedor antes, proyecciones dentro), en la enmienda a ADR-0011 y en los consumidores de §3. |
| R2-M1 / RA-L1 | La función del trigger de alta de usuario es definer endurecida; S1a-IT crea usuarios como `melora_app` (bootstrap) y como propietario (`create_user`). |
| R2-M2 | La app recibe **sólo `DELETE`** sobre `user_download_version` (para el borrado por el rol de la app que pide M24a); `INSERT`/`UPDATE` siguen siendo exclusivos de los triggers. El encargo de S1a dice que el borrado recorre `USER_SCOPED_TABLES`. |
| R2-M3 | El arranque construye la app él mismo (`create_app(shutdown_event=…)`) y se la pasa a `uvicorn.Config` sin `factory`; `handle_exit` activa ese evento. Se conservan `proxy_headers=False`, `server_header=False` y el `log_config` sin tickets. S9c-IT llama a `server.handle_exit(signal.SIGINT, None)` sobre la subclase real. |
| R2-M4 | `download.progress` **no lleva `version`** y queda fuera de la regla del suelo: se ordena sólo por `(attempt, progress_seq)` y sólo sobre una fila del almacén en `downloading` con el mismo `job_id`. Se corrige ADR §4. |
| R2-M5 | Nombrar en §0 las funciones reales de las páginas externas (`load_catalog_row_inputs`, `_external_download_state`, `compose_catalog_rows_by_video_id`, las tres conexiones de `get_external_album`); el encargo de S3a reestructura esas rutas para que sus lecturas de estado compartan una conexión `REPEATABLE READ` abierta tras la llamada al proveedor; la transacción `REPEATABLE READ` de la playlist es una nueva, tras cerrar la de `get_playlist`. |
| R2-M6 | Evento de fin con `reason: "superseded"` y regla del cliente: no reconectar ante `superseded`. |
| R2-M7 | S5 **añade** `pg_notify` junto a la escritura de progreso actual; la escritura por tick se retira en S7 (cuando el REST ya sirve el progreso desde memoria). |
| R2-M8 | El trigger de `acquisition_job` pasa a S1b; S1a no tiene unitarias y en su lugar ejecuta subida/bajada de la migración, la prueba del registro y la del bootstrap. |
| R2-M9 | Hechos a §0: altas de usuario en `bootstrap.py:246` (como `melora_app`) y `user_provisioning.py:111`; el borrado recorre el registro como propietario; predicado de `ux_job_requester_live` = `state IN ('active','paused')`; `bulk_store.py:467` pone solicitantes `fulfilled`/`failed` al terminar el job; el arranque usa `factory=True` hoy. |
| R2-L1..L7 | Claves advisory 1-9 en uso (10 libre); `N` = 3 en S9-IT; `stream_ttl_s` es la vida restante del token con tope de 60 min; anotar en ADR §8 que respuestas de igual versión pueden diferir en lo que el contador no sigue; el suelo se reinicia al cambiar de cuenta o cerrar sesión; una frase sobre los ajustes `melora.dv_<uid>` en el docstring de la migración; Liked no lleva `FOR SHARE`. |

## Comprobación de la ronda 2 (`b6c89a7`): BLOCK por texto, corregido por el orquestador

R2-H1 confirmado contra `user_deletion.py`: sin interbloqueo. Los dos medios y los bajos eran
de redacción y se aplicaron directamente en la spec y el ADR: límites (1 por sesión desplaza
al viejo sin `503`, luego 4/usuario y 200/proceso ⇒ `503`); S7 partido en **S7a** (progreso
de memoria en todo lector de §1.2) y **S7b** (retirar la escritura por tick, con `grep` de
lectores); S1b en una migración nueva `0034_download_version_triggers`; S1a-IT con un
`job_requester → fulfilled` confirmado como `melora_worker` (pasado al encargo en curso);
S6 con «métrica interna de la cola» en lugar de «salud»; qué hace el cliente desplazado
(sondeo sin canal, sin aviso de D-226, reintenta al volver a primer plano o iniciar sesión);
supuesto READ COMMITTED de R2-H1; item sin solicitud ⇒ nada; S3c remite a la tabla §1.2.
