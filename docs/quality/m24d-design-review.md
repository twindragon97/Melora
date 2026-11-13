### M24d · Revisión del diseño antes de código (2026-11-13)

Sobre `docs/specifications/m24d-merge.md` (`81752620`, D-365). Hay dos informes:
- **auditoría de diseño** (security-auditor) de §3, §4 y el Anexo A: **PASS con cambios**;
- **C0** (investigación del cliente instalado): **TOLERA CON RIESGOS**.

Además, el orquestador ha medido dos hechos en `melora_ci`, cada uno en una transacción que se deshace:
- **M1.** `melora_app` puede hacer `SELECT … FOR UPDATE` y `FOR KEY SHARE` sobre una fila real de `track`. Puede porque
  tiene `GRANT UPDATE (artwork_id)` sobre `artist`, `album` y `track` (0039 L51-54 y L156). PostgreSQL exige `UPDATE` en
  alguna columna para bloquear filas.
- **M2.** Las pruebas de integración aplican las migraciones con `apply_migrations()`, que es `upgrade head`. Una
  migración editada después de aplicarse **no llega** a `melora_ci` sin un `downgrade`/`upgrade` explícito.

#### Auditoría de diseño: hallazgos y decisión

| # | Sev. | Hallazgo | Decisión del orquestador |
|---|---|---|---|
| H1 | ALTA | §3.2: `search_path = pg_catalog, public` permite sombrear tablas con una temporal. Las plantillas 0064 y 0050 usan `pg_catalog, pg_temp` y califican todo con `public.` | Copiar la plantilla: `pg_catalog, pg_temp` y todo calificado `public.`. Prueba de arquitectura que lea `proconfig` de las funciones definer y exija `pg_temp` al final |
| H2 | ALTA | §3.2: las funciones confían en el llamante (`p_actor` por parámetro). Contra lo que dice la spec, 0064 **sí** valida: exige la fila de auditoría de su transacción (A2/N1, L168-191) | Opción (a), igual que 0064. La ruta escribe la auditoría `catalog.track.merged` / `merge_undone` **antes** de llamar. La función exige esa fila de su transacción (objetivo = A, actor de sesión, `xmin` en curso) y toma de ella el actor. Valida dentro: argumentos no nulos y distintos, filas existentes y no fusionadas (de nuevo bajo bloqueo), `reason` ≤ 500 |
| H3 | MEDIA | §3.1: `moved_row.user_id` anulable. `playlist_item`, `match_resolution` y `lastfm_loved_item` no tienen `user_id` propio y sobrevivirían al borrado de la cuenta | `CHECK (user_id IS NOT NULL)` para toda fila privada. La función deriva el dueño (de la playlist, `requested_by_user_id`…). Prueba de integración: borrar una cuenta no deja `moved_row` que la referencie |
| H4 | MEDIA | §3.1: `catalog_merge.actor_display_name` no se seudonimiza al borrar la cuenta (0064 no lo conoce) | Sin instantánea: el nombre se resuelve al leer, y es «deleted user» si el id es NULL. `reason` queda como el de la auditoría de admin, con el aviso «Please don't write personal data» de la maqueta |
| H5 | MEDIA | §4.5: no hay cancelación de admin transaccional. `withdraw_request` confirma por su cuenta, y en `downloading` solo levanta `cancel_requested` | Se cancela a nivel de store, con la conexión del merge y sin confirmar dentro. Avisos, tiempo real y señal al worker van **después** del commit. `downloading` y `validating` = `cancel_requested`. S7c (el worker comprueba el estado bajo bloqueo antes de publicar) pasa a obligatorio. Prueba obligatoria: si el merge falla tras cancelar, el job **no** queda cancelado («Nothing was changed» es cierto) |
| H6 | MEDIA | §4.6: los bloqueos dependen de `UPDATE (artwork_id)` de 0039. Un `INSERT` que solo confía en la FK espera al merge e inserta sobre A | Dependencia explícita en el ADR, con prueba de arquitectura que falle si desaparece el grant (M1). Para M24d-2 se mide el rol del worker antes de S10b. La lista de escritores de §4.6 debe ser completa, con una prueba de arquitectura de escritores |
| H7 | BAJA | §3.1: `moved_row` guarda dato privado indefinidamente | **Corregido al aplicarlo:** se borran **solo al deshacer ese merge**, dentro de la propia función y sin job aparte. **No** al entrar un merge posterior sobre B, como decía la propuesta: `later_merge` es un bloqueo temporal (deshacer el posterior rehabilita el anterior) y con las filas borradas quedaría `can_undo = true` sin nada que restaurar. La retención mientras el merge vive es riesgo aceptado en ADR-0043 |
| H8 | BAJA | §3.2: un `unique_violation` lleva `Key (user_id, track_id)=(…)` en el mensaje | La función captura `unique_violation` y `foreign_key_violation` y lanza un SQLSTATE propio sin detalle. La ruta nunca registra ni devuelve `message_detail` |

Notas de la auditoría que se adoptan:
- sin `EXECUTE` para el rol del worker;
- el undo, con un `CASE` estático por tabla y nunca SQL dinámico;
- el undo compara el `user_id` actual de la fila con el registrado antes de tocarla;
- orden global de bloqueos: `track` primero, después cuota y job;
- quedan aceptados y anotados en el ADR el canal lateral débil de `merge.busy` y el `is_downloading`, que el admin ya ve por M24c.

#### C0: cliente instalado

La forma `id` = B con `redirected_from` vale: ningún parser rechaza claves desconocidas, y los dos discriminadores por
clave (`search_responses.dart:216-217` y `:423`) no la usan.

| # | Sev. | Riesgo | Decisión |
|---|---|---|---|
| R1 | media | `GET /me/library/tracks/contains?ids=A` con clave B se descarta (`library_saves_controller.dart:280-285`) | **Condición del servidor:** `contains` responde con las claves pedidas y el valor de la superviviente |
| R2 | media | Los tickets de audio emparejan por `asset_id` exacto (`media_tickets_responses.dart:81-88`) | **Condición del servidor:** `POST /media/tickets` no redirige `asset_id`. El asset de A sigue sirviéndose con su id, o el ticket se devuelve con el `asset_id` pedido |
| R3 | baja | Las filas A en pantalla dejan de recibir progreso hasta releer | Se acepta. Pieza de cliente opcional: remapear A→B al llegar `redirected_from` |
| R4 | baja | Un like sobre una fila A vieja cae en B; Liked se pone al día al releer | Se acepta |
| R5 | baja | M24d-2: `/artist/A` no redirige a la página en vivo (`catalog_artist_screen.dart:91`) | Pieza de cliente en M24d-2: aceptar `redirected_from == artistId` en el guardia |

Restricción adicional: el campo se llama exactamente `redirected_from`, y la redirección nunca añade `track`, `video_id`
ni `browse_id` a un objeto que antes no los traía.

#### Para los encargos de PL/pgSQL (M2)

Cada encargo debe hacer tres cosas:
- `downgrade` y `upgrade` explícitos con `MELORA_DB_NAME=melora_ci`;
- antes de informar, comprobar que `pg_get_functiondef` coincide con el fichero;
- tras una mutación con `CREATE OR REPLACE`, restaurar y volver a comparar.

Una mutación olvidada vive en la base y `git diff` no la ve.

#### Hechos para S1 (orquestador, medidos en `melora_ci` el 2026-11-13)

**M3 · Claves foráneas hacia `track` y `artist`.** Leídas de `pg_constraint`, coinciden con el inventario §4.

- Hacia `track`:
  - CASCADE: `acquisition_job`, `album_track`, `bulk_download_item`, `lastfm_love_queue`, `lastfm_love_sent`,
    `lastfm_loved_item`, `mix_candidate_resolution`, `mix_item`, `recommendation_item`, `track_artist`, `track_asset`,
    `track_recording`;
  - RESTRICT: `listen`, `match_resolution`, `playlist_item`, `track_like`;
  - `track.merged_into_id`: NO ACTION.
- Hacia `artist`:
  - RESTRICT: `album`, `followed_artist`, `track`, `track_artist`;
  - SET NULL: `listen.context_artist_id`;
  - CASCADE: `artist_provider_ref`.

**M4 · Tablas creadas con SQL crudo.** Solo las de 0035 (`acquisition_scheduler` y `user_scheduler_state`). Ninguna
referencia `track` ni `artist`.

**M5 · Privilegios actuales de `melora_app`** (`role_table_grants`):

| Tabla | Privilegios |
|---|---|
| `track` | INSERT, SELECT, más `UPDATE (artwork_id)` de columna |
| `artist` | INSERT, SELECT |
| `track_like` | DELETE, INSERT, SELECT (sin UPDATE) |
| `playlist_item` | DELETE, INSERT, SELECT, UPDATE |
| `listen` | DELETE, INSERT, SELECT |
| `lastfm_love_queue` | DELETE, INSERT, SELECT, UPDATE |
| `lastfm_love_sent` | DELETE, INSERT, SELECT |
| `lastfm_loved_item` | DELETE, INSERT, SELECT, UPDATE |
| `mix_item` | SELECT |
| `recommendation_item` | DELETE, SELECT |
| `bulk_download_item` | DELETE, INSERT, SELECT, UPDATE |
| `match_resolution` | INSERT, SELECT |
| `acquisition_job` | SELECT |
| `track_recording` | INSERT, SELECT, UPDATE |
| `track_asset` | SELECT |
| `album_track` | INSERT, SELECT |
| `track_artist` | INSERT, SELECT |
| `followed_artist` | DELETE, INSERT, SELECT |
| `artist_provider_ref` | INSERT, SELECT |

Roles existentes: `melora_owner`, `melora_app` y `melora_worker`. Antes de S10b hay que medir los privilegios de
`melora_worker` sobre columnas de `artist` (H6).

**M6 · Forma real de `audit_event`** (medida en `melora_ci`, 2026-11-13). Corrige un supuesto de la especificación: no
existen `target_type` ni `target_id`.

- Recurso: `resource_type text` y `resource_id text`, ambos anulables.
- Usuario objetivo: `target_user_id uuid`, `target_display_name`, `target_role_at_time`, `target_pseudonym`.
- Actor: `actor_kind text NOT NULL`, `actor_user_id`, `actor_display_name`, `actor_session_id`, `actor_role_at_time`,
  `actor_pseudonym`.
- Resto: `id`, `occurred_at`, `action`, `outcome`, `change_summary jsonb NOT NULL`, `reason`, `reason_redacted`,
  `retention_days_at_insert`.
- `melora_app` tiene INSERT, SELECT y DELETE. No tiene UPDATE.

**Consecuencia para H2.** 0064 localiza su fila de auditoría por `target_user_id`, porque borra una cuenta. El objetivo
de un merge es una pista o un artista, así que las funciones de M24d la localizan por:
- `action` = `catalog.track.merged` / `catalog.artist.merged` / `catalog.merge.undone`;
- `resource_type` = `track` / `artist` / `catalog_merge`;
- `resource_id` = el id absorbido (o el `merge_id` al deshacer);
- `actor_session_id` no nulo;
- `xmin` de la fila en curso en esta transacción, con el mismo criterio de 0064 L168-191.

El `merge_id` que genera la ruta va en `change_summary`, y la función comprueba que coincide con su parámetro.

**M7 · Grants de 0061, 0065, 0067 y 0068** (leídos del código, 2026-11-13). Ninguno toca las tablas del merge salvo
donde se dice:

| Migración | Qué concede |
|---|---|
| 0061 | `INSERT` por columna en `user_permission_grant`. Nada del catálogo |
| 0065 | `DELETE` a `melora_app` en `job_requester`, `user_scheduler_state`, `listen`, `playlist`, `personalization_settings` y `recommendation_item` (borrado de cuenta) |
| 0067 | `UPDATE` por columna en `acquisition_scheduler`: `admin_paused_at`, `admin_paused_by`, `max_parallel_jobs` |
| 0068 | `UPDATE (admin_priority)` en `acquisition_job`. Sin `INSERT` |

Consecuencias para M24d:
- `melora_app` **no** tiene `UPDATE` sobre `acquisition_job` salvo `admin_priority`, así que la cancelación del job
  dentro del merge (H5) **tiene que ir en la función definer**, no en el store con la conexión de la ruta. Corrige lo
  escrito en §4.5 y es condición previa de S7a.
- El `DELETE` sobre `listen` y `recommendation_item` de 0065 ya existe; el merge no lo necesita, porque esas dos se
  resuelven al leer.
