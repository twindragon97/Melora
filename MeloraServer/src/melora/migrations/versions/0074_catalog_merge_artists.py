"""M24d: `catalog_merge_artists` (fusion de artistas duplicados) y el despacho por `kind` de `catalog_undo_merge`.

Revision ID: 0074_catalog_merge_artists
Revises: 0073_artist_merged_into

`docs/specifications/m24d-merge.md`. Misma plantilla que 0071 (pistas): propiedad de quien migra, `SECURITY DEFINER`,
`search_path = pg_catalog, pg_temp`, todo calificado, sin SQL dinamico, `REVOKE ALL FROM PUBLIC` y `EXECUTE` solo a
la app. No hace falta ningun `ALTER`: `_MERGE_KINDS` ya incluye `artist` y 0073 recreo
`ck_catalog_merge_moved_row_table` con `artist` (la tupla de 0070 es la version historica).

`catalog_merge_artists` cubre: argumentos, bloqueo ordenado de los dos artistas, H2, *stale* bajo bloqueo, rechazo
por MBID, fila de `catalog_merge`, compresion de cadenas, `artist.merged_into_id`, caratula y las tablas que
referencian artistas (`artist_provider_ref`, `track_artist`, `album`, `followed_artist`, `track.primary_artist_id`),
con su diario.

Orden: argumentos (P0M21) -> bloqueo -> xid -> auditoria (P0M20) -> stale (P0M10) -> MBID (P0M11) -> escrituras.

Decisiones y trampas:

- **El bloqueo es `FOR UPDATE` explicito, y no se puede sustituir.** Un `UPDATE artist SET merged_into_id = ...`
  pelado toma `FOR NO KEY UPDATE`, que **no choca con `FOR KEY SHARE`**. Los escritores de la aplicacion se protegen
  con `FOR KEY SHARE` (S10b); si el merge no tomara `FOR UPDATE`, no esperarian y la proteccion seria nula.
- **Rechazo por MBID (P0M11), antes de escribir nada.** La PK de `artist_provider_ref` es `(provider, external_id)`
  (0030), asi que un MBID pertenece a un solo artista por construccion, y `ux_artist_provider_ref_one_mbid` es
  `(artist_id) WHERE provider = 'musicbrainz'`. Por tanto «los dos tienen MBID» implica siempre que son distintos:
  el caso «el mismo MBID en los dos» no existe. La condicion es *A tiene fila `musicbrainz` y B tambien*, **sin
  comparar `external_id`**; no se «mejora» comparando valores.
- El merge mueve `artist_provider_ref` con `UPDATE`, y solo funciona por ser `SECURITY DEFINER`: nadie tiene
  ese grant (0030).
- `artist` no es tabla privada: sus filas de diario llevan `user_id = NULL`. `audio_outcome = 'none'` y
  `download_cancelled = false` (NOT NULL que en artistas no significan nada).
- Auditoria exigida por H2: `catalog.artist.merged` con `resource_type = 'artist'`; el resto del predicado (xmin,
  `pg_xact_status`, `actor_kind`, `actor_session_id`) es literal de 0071.
- Salida: `RETURNS TABLE (merge_id uuid)`. En artistas no hay audio ni descargas, asi que `audio_outcome` y
  `download_cancelled` (que 0071 devuelve) no aportan nada.

**`catalog_undo_merge` despacha por `kind`.** Se rehace con `CREATE OR REPLACE` (misma firma que 0072). El
`kind` se lee sin bloqueo antes de la auditoria para exigir `catalog.<kind>.merge_undone`; con un merge inexistente
sale NULL (`COALESCE` a `track`) y el primer error sigue siendo P0M20. Dependen del `kind`: la accion de auditoria,
la lectura del merge, la tabla bloqueada, `later_merge.kind` y la tabla donde se anula `merged_into_id`.
**Diario de artistas.** El undo trata `followed_artist` (mismas tres formas que `track_like`), `artist` (dos
formas: `merged_into_id` y `artwork_id`), `album`, `track_artist` (`updated` y `deleted`) y `artist_provider_ref`, y
una forma (`primary_artist_id`) **dentro** de la rama `track` heredada de 0072. Todas llevan guarda «la fila sigue
como la dejo el merge». El `CASE` sigue sin `ELSE`. La guarda de `artwork_id` es exacta: el paso 9 anota
`copied_artwork_id` en el diario y el undo compara contra eso, no contra el `artwork_id` actual del absorbido
(D-375); por eso la rama exige las dos claves.

Errores: P0M21 argumentos, P0M20 falta auditoria, P0M10 stale, P0M11 MBID, P0M23 integridad (sin DETAIL, H8). El
bloqueo ocupado (55P03) lo pone `lock_timeout` de la ruta y se propaga tal cual.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0074_catalog_merge_artists"
down_revision: Union[str, None] = "0073_artist_merged_into"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SQLSTATE_AUDIT_ENTRY_MISSING = "P0M20"
SQLSTATE_INVALID_ARGUMENTS = "P0M21"
SQLSTATE_STALE = "P0M10"
SQLSTATE_MBID_CONFLICT = "P0M11"
SQLSTATE_INTEGRITY = "P0M23"

_FUNCTION_SIGNATURE = "public.catalog_merge_artists(uuid, uuid, uuid, text)"
_UNDO_FUNCTION_SIGNATURE = "public.catalog_undo_merge(uuid)"

_FUNCTION_SQL = """
CREATE FUNCTION public.catalog_merge_artists(
    p_merge_id uuid,
    p_absorbed uuid,
    p_survivor uuid,
    p_reason text
)
RETURNS TABLE (merge_id uuid)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
#variable_conflict use_column
DECLARE
    v_current_xid bigint;
    v_constraint text;
    v_found_rows integer := 0;
    v_absorbed_merged uuid;
    v_survivor_merged uuid;
    v_survivor_artwork uuid;
    v_absorbed_artwork uuid;
    v_actor_user_id uuid;
    v_seq integer := 0;
    v_step_rows integer;
    v_row record;
BEGIN
    -- 1. Argumentos.
    IF p_merge_id IS NULL OR p_absorbed IS NULL OR p_survivor IS NULL
       OR p_absorbed = p_survivor
       OR (p_reason IS NOT NULL AND pg_catalog.char_length(p_reason) > 500) THEN
        RAISE EXCEPTION 'catalog_merge_artists: argumentos invalidos (M24d)' USING ERRCODE = 'P0M21';
    END IF;

    -- 2. Bloqueo de los dos artistas en orden de id. FOR UPDATE explicito: un UPDATE pelado toma FOR NO KEY UPDATE,
    -- que no choca con el FOR KEY SHARE de los escritores (S10b) y anularia la proteccion.
    FOR v_row IN
        SELECT a.id, a.merged_into_id, a.artwork_id
          FROM public.artist AS a
         WHERE a.id IN (p_absorbed, p_survivor)
         ORDER BY a.id
           FOR UPDATE
    LOOP
        v_found_rows := v_found_rows + 1;
        IF v_row.id = p_absorbed THEN
            v_absorbed_merged := v_row.merged_into_id;
            v_absorbed_artwork := v_row.artwork_id;
        ELSE
            v_survivor_merged := v_row.merged_into_id;
            v_survivor_artwork := v_row.artwork_id;
        END IF;
    END LOOP;

    -- `pg_current_xact_id()` asigna el xid si aun no hay, asi que no hace falta que el bloqueo lo haya asignado
    -- (el bucle puede recorrer cero filas).
    v_current_xid := pg_catalog.pg_current_xact_id()::pg_catalog.text::pg_catalog.int8;

    -- 3. H2: la fila de auditoria es de esta transaccion, de sesion, y su merge_id coincide.
    SELECT e.actor_user_id
      INTO v_actor_user_id
      FROM public.audit_event AS e
     CROSS JOIN LATERAL (
           SELECT ((e.xmin::pg_catalog.text::pg_catalog.int8 - (v_current_xid & 4294967295) + 2147483648)
                       % 4294967296 + 4294967296) % 4294967296 - 2147483648 AS delta
     ) AS d
     WHERE e.action = 'catalog.artist.merged'
       AND e.outcome = 'succeeded'
       AND e.resource_type = 'artist'
       AND e.resource_id = p_absorbed::pg_catalog.text
       AND e.change_summary ->> 'merge_id' = p_merge_id::pg_catalog.text
       AND e.actor_kind = 'user'
       AND e.actor_user_id IS NOT NULL
       AND e.actor_session_id IS NOT NULL
       AND CASE
               WHEN d.delta >= 0
                   THEN pg_catalog.pg_xact_status(
                       (v_current_xid + d.delta)::pg_catalog.text::pg_catalog.xid8
                   )
           END = 'in progress'
     LIMIT 1;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'catalog_merge_artists: falta la auditoria catalog.artist.merged de esta transaccion (M24d H2)'
            USING ERRCODE = 'P0M20';
    END IF;

    -- 4. Stale bajo el bloqueo: los dos existen y siguen vivos.
    IF v_found_rows <> 2 OR v_absorbed_merged IS NOT NULL OR v_survivor_merged IS NOT NULL THEN
        RAISE EXCEPTION 'catalog_merge_artists: uno de los artistas no existe o ya esta fusionado (M24d)'
            USING ERRCODE = 'P0M10';
    END IF;

    -- 5. Rechazo por MBID distinto, antes de escribir nada. La PK de artist_provider_ref es (provider, external_id)
    -- y ux_artist_provider_ref_one_mbid es (artist_id) WHERE provider = 'musicbrainz': un MBID es de un solo
    -- artista, asi que «los dos tienen MBID» implica siempre MBIDs distintos. No se comparan valores a proposito.
    IF EXISTS (SELECT 1 FROM public.artist_provider_ref AS r
                WHERE r.artist_id = p_absorbed AND r.provider = 'musicbrainz')
       AND EXISTS (SELECT 1 FROM public.artist_provider_ref AS r
                    WHERE r.artist_id = p_survivor AND r.provider = 'musicbrainz') THEN
        RAISE EXCEPTION 'catalog_merge_artists: los dos artistas tienen MBID (M24d)' USING ERRCODE = 'P0M11';
    END IF;

    BEGIN
        -- 6. Registro del merge. En artistas no hay audio ni descargas.
        INSERT INTO public.catalog_merge
            (id, kind, absorbed_id, survivor_id, actor_user_id, reason, audio_outcome, download_cancelled, merged_at)
        VALUES
            (p_merge_id, 'artist', p_absorbed, p_survivor, v_actor_user_id, p_reason, 'none',
             false, pg_catalog.clock_timestamp());

        -- 7. Compresion de cadenas: lo que ya apuntaba a A pasa a B y queda registrado para el undo.
        WITH compressed AS (
            UPDATE public.artist AS a
               SET merged_into_id = p_survivor
             WHERE a.merged_into_id = p_absorbed
         RETURNING a.id
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY c.id),
               'artist',
               NULL,
               pg_catalog.jsonb_build_object('id', c.id),
               pg_catalog.jsonb_build_object('merged_into_id', p_absorbed),
               'updated'
          FROM compressed AS c;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 8. A queda fusionado en B (la fila nunca se borra).
        UPDATE public.artist SET merged_into_id = p_survivor WHERE id = p_absorbed;

        -- 9. Caratula: B toma la de A solo si no tiene.
        IF v_survivor_artwork IS NULL AND v_absorbed_artwork IS NOT NULL THEN
            UPDATE public.artist SET artwork_id = v_absorbed_artwork WHERE id = p_survivor;
            v_seq := v_seq + 1;
            INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
            VALUES (
                p_merge_id, v_seq, 'artist', NULL,
                pg_catalog.jsonb_build_object('id', p_survivor),
                pg_catalog.jsonb_build_object('artwork_id', NULL, 'copied_artwork_id', v_absorbed_artwork),
                'updated'
            );
        END IF;

        -- 10. followed_artist (privada): B se queda con el `followed_at` mas antiguo (misma regla que `track_like`,
        -- 9d de 0071; §4.4). El `DO UPDATE` solo funciona por ser esta funcion SECURITY DEFINER: la app tiene
        -- SELECT, INSERT y DELETE sobre `followed_artist`, no UPDATE (0027). El `followed_at` previo de B se lee de
        -- `public.followed_artist` (las CTE de una sentencia ven la misma instantanea), no del RETURNING. Las filas
        -- de diario llevan `user_id` NO NULO (CHECK H3: `followed_artist` es tabla privada); `kind` es el orden del
        -- undo (seq descendente), `deleted` va el ultimo a proposito. Ver catalog_undo_merge (0072).
        WITH removed AS (
            DELETE FROM public.followed_artist AS fa
             WHERE fa.artist_id = p_absorbed
         RETURNING fa.user_id, fa.followed_at
        ),
        upserted AS (
            INSERT INTO public.followed_artist (user_id, artist_id, followed_at)
            SELECT r.user_id, p_survivor, r.followed_at
              FROM removed AS r
            ON CONFLICT (user_id, artist_id)
            DO UPDATE SET followed_at = LEAST(public.followed_artist.followed_at, EXCLUDED.followed_at)
            RETURNING user_id
        ),
        journal AS (
            SELECT r.user_id,
                   3 AS kind,
                   'deleted' AS journal_action,
                   pg_catalog.jsonb_build_object('user_id', r.user_id, 'artist_id', p_absorbed) AS journal_key,
                   pg_catalog.jsonb_build_object('followed_at', r.followed_at) AS journal_before
              FROM removed AS r
            UNION ALL
            SELECT r.user_id,
                   2,
                   'inserted',
                   pg_catalog.jsonb_build_object('user_id', r.user_id, 'artist_id', p_survivor),
                   NULL::pg_catalog.jsonb
              FROM removed AS r
             WHERE NOT EXISTS (
                   SELECT 1
                     FROM public.followed_artist AS existing
                    WHERE existing.user_id = r.user_id
                      AND existing.artist_id = p_survivor
             )
            UNION ALL
            SELECT r.user_id,
                   1,
                   'updated',
                   pg_catalog.jsonb_build_object('user_id', r.user_id, 'artist_id', p_survivor),
                   pg_catalog.jsonb_build_object('followed_at', existing.followed_at)
              FROM removed AS r
              JOIN public.followed_artist AS existing
                ON existing.user_id = r.user_id
               AND existing.artist_id = p_survivor
             WHERE r.followed_at < existing.followed_at
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY j.kind, j.user_id),
               'followed_artist',
               j.user_id,
               j.journal_key,
               j.journal_before,
               j.journal_action
          FROM journal AS j;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 11. Tablas compartidas: no son privadas, asi que `user_id` del diario va NULL (el CHECK H3 solo exige
        -- dueno para las privadas), al reves que el paso 10.
        --
        -- ORDEN DE BLOQUEO, ANOTADO Y ACEPTADO (no arreglar aqui): esta funcion sostiene `artist FOR UPDATE` y
        -- aqui escribe filas de `track`; el UPDATE las toma en orden de recorrido, no de id, mientras el merge de
        -- pistas (0071) las toma en orden de id. Frente a un merge de pistas concurrente es posible un
        -- interbloqueo (40P01). Lo mismo vale para (a) el undo, que con los dos artistas bloqueados escribe
        -- `track`, `album`, `track_artist` y `artist_provider_ref`, y (b) el paso 7 de este merge, que bloquea
        -- filas de `artist` fuera del par ordenado (la compresion de cadenas). Se acepta: las rutas lo responden
        -- como «ocupado, reintenta».
        -- 11a. track.primary_artist_id: sin colision posible (sin unico que lo incluya).
        WITH moved AS (
            UPDATE public.track AS t
               SET primary_artist_id = p_survivor
             WHERE t.primary_artist_id = p_absorbed
         RETURNING t.id
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY m.id),
               'track',
               NULL,
               pg_catalog.jsonb_build_object('id', m.id),
               pg_catalog.jsonb_build_object('primary_artist_id', p_absorbed),
               'updated'
          FROM moved AS m;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 11b. album.primary_artist_id: igual (ix_album_primary_artist_release no es unico).
        WITH moved AS (
            UPDATE public.album AS al
               SET primary_artist_id = p_survivor
             WHERE al.primary_artist_id = p_absorbed
         RETURNING al.id
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY m.id),
               'album',
               NULL,
               pg_catalog.jsonb_build_object('id', m.id),
               pg_catalog.jsonb_build_object('primary_artist_id', p_absorbed),
               'updated'
          FROM moved AS m;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 11c. track_artist, PK (track_id, artist_id, role): si B ya tiene la fila (track, B, role), la de A se
        -- borra (fila entera al diario para el undo); despues se mueve el resto. Misma forma que 10a de 0071.
        WITH removed AS (
            DELETE FROM public.track_artist AS ta
             USING public.track_artist AS kept
             WHERE ta.artist_id = p_absorbed
               AND kept.artist_id = p_survivor
               AND kept.track_id = ta.track_id
               AND kept.role = ta.role
         RETURNING ta.track_id, ta.role, pg_catalog.to_jsonb(ta) AS whole_row
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY r.track_id, r.role),
               'track_artist',
               NULL,
               pg_catalog.jsonb_build_object('track_id', r.track_id, 'artist_id', p_absorbed, 'role', r.role),
               r.whole_row,
               'deleted'
          FROM removed AS r;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        WITH moved AS (
            UPDATE public.track_artist AS ta
               SET artist_id = p_survivor
             WHERE ta.artist_id = p_absorbed
         RETURNING ta.track_id, ta.role
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY m.track_id, m.role),
               'track_artist',
               NULL,
               pg_catalog.jsonb_build_object('track_id', m.track_id, 'artist_id', p_survivor, 'role', m.role),
               pg_catalog.jsonb_build_object('artist_id', p_absorbed),
               'updated'
          FROM moved AS m;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 11d. artist_provider_ref (canales y MBID): UPDATE artist_id. Solo funciona por ser esta funcion
        -- SECURITY DEFINER: nadie tiene UPDATE sobre la tabla (0030). Sin colision: la PK es
        -- (provider, external_id), asi que cambiar artist_id nunca la toca, e ux_artist_provider_ref_one_mbid no
        -- puede chocar porque el paso 5 ya rechazo (P0M11) que los dos tengan MBID. LA SEGURIDAD DE ESTE PASO
        -- DEPENDE DEL PASO 5: quien toque uno debe mirar el otro.
        WITH moved AS (
            UPDATE public.artist_provider_ref AS r
               SET artist_id = p_survivor
             WHERE r.artist_id = p_absorbed
         RETURNING r.provider, r.external_id
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY m.provider, m.external_id),
               'artist_provider_ref',
               NULL,
               pg_catalog.jsonb_build_object('provider', m.provider, 'external_id', m.external_id),
               pg_catalog.jsonb_build_object('artist_id', p_absorbed),
               'updated'
          FROM moved AS m;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;
    EXCEPTION
        WHEN unique_violation OR foreign_key_violation OR check_violation OR not_null_violation THEN
            -- H8: sin DETAIL ni el mensaje original (llevaria valores de la fila). El nombre de la restriccion no
            -- es un valor: va solo al log del servidor para distinguir deriva de esquema de un choque de datos.
            GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
            RAISE LOG 'catalog_merge_artists: integridad, constraint=%', v_constraint;
            RAISE EXCEPTION 'catalog_merge_artists: conflicto de integridad (M24d H8)' USING ERRCODE = 'P0M23';
    END;

    RETURN QUERY SELECT p_merge_id;
END;
$body$
"""

_UNDO_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION public.catalog_undo_merge(p_merge_id uuid)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
DECLARE
    v_current_xid bigint;
    v_kind text;
    v_constraint text;
    v_actor_user_id uuid;
    v_absorbed_id uuid;
    v_survivor_id uuid;
    v_found_rows integer := 0;
    v_absorbed_merged uuid;
    v_survivor_merged uuid;
    v_merge public.catalog_merge%ROWTYPE;
    v_row record;
BEGIN
    -- 1. Argumentos.
    IF p_merge_id IS NULL THEN
        RAISE EXCEPTION 'catalog_undo_merge: argumentos invalidos (M24d)' USING ERRCODE = 'P0M21';
    END IF;

    -- 1b. El `kind` se lee sin bloqueo ANTES de la auditoria, porque la accion que se exige depende de el. Con un
    -- merge inexistente sale NULL y se exige la de pistas: el primer error sigue siendo P0M20 y no P0M10.
    SELECT m.kind INTO v_kind FROM public.catalog_merge AS m WHERE m.id = p_merge_id;

    -- 2. xid y auditoria H2. `pg_current_xact_id()` asigna el xid si aun no hay, asi que no hace falta bloquear antes.
    v_current_xid := pg_catalog.pg_current_xact_id()::pg_catalog.text::pg_catalog.int8;

    SELECT e.actor_user_id
      INTO v_actor_user_id
      FROM public.audit_event AS e
     CROSS JOIN LATERAL (
           SELECT ((e.xmin::pg_catalog.text::pg_catalog.int8 - (v_current_xid & 4294967295) + 2147483648)
                       % 4294967296 + 4294967296) % 4294967296 - 2147483648 AS delta
     ) AS d
     WHERE e.action = 'catalog.' || COALESCE(v_kind, 'track') || '.merge_undone'
       AND e.outcome = 'succeeded'
       AND e.resource_type = 'catalog_merge'
       AND e.resource_id = p_merge_id::pg_catalog.text
       AND e.change_summary ->> 'merge_id' = p_merge_id::pg_catalog.text
       AND e.actor_kind = 'user'
       AND e.actor_user_id IS NOT NULL
       AND e.actor_session_id IS NOT NULL
       AND CASE
               WHEN d.delta >= 0
                   THEN pg_catalog.pg_xact_status(
                       (v_current_xid + d.delta)::pg_catalog.text::pg_catalog.xid8
                   )
           END = 'in progress'
     LIMIT 1;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'catalog_undo_merge: falta la auditoria catalog.%.merge_undone de esta transaccion (M24d H2)',
            COALESCE(v_kind, 'track')
            USING ERRCODE = 'P0M20';
    END IF;

    -- 3. Lectura sin bloqueo, solo para conocer los dos extremos.
    SELECT m.absorbed_id, m.survivor_id
      INTO v_absorbed_id, v_survivor_id
      FROM public.catalog_merge AS m
     WHERE m.id = p_merge_id AND m.kind = v_kind;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'catalog_undo_merge: el merge no existe (M24d)' USING ERRCODE = 'P0M10';
    END IF;

    -- 4. Bloqueo de los dos extremos en orden de id (mismo orden global que catalog_merge_tracks, sin NOWAIT).
    IF v_kind = 'artist' THEN
        FOR v_row IN
            SELECT a.id, a.merged_into_id
              FROM public.artist AS a
             WHERE a.id IN (v_absorbed_id, v_survivor_id)
             ORDER BY a.id
               FOR UPDATE
        LOOP
            v_found_rows := v_found_rows + 1;
            IF v_row.id = v_absorbed_id THEN
                v_absorbed_merged := v_row.merged_into_id;
            ELSE
                v_survivor_merged := v_row.merged_into_id;
            END IF;
        END LOOP;
    ELSE
        FOR v_row IN
            SELECT t.id, t.merged_into_id
              FROM public.track AS t
             WHERE t.id IN (v_absorbed_id, v_survivor_id)
             ORDER BY t.id
               FOR UPDATE
        LOOP
            v_found_rows := v_found_rows + 1;
            IF v_row.id = v_absorbed_id THEN
                v_absorbed_merged := v_row.merged_into_id;
            ELSE
                v_survivor_merged := v_row.merged_into_id;
            END IF;
        END LOOP;
    END IF;

    -- 5. Relectura con bloqueo y comprobaciones, en este orden.
    SELECT m.*
      INTO v_merge
      FROM public.catalog_merge AS m
     WHERE m.id = p_merge_id
       FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'catalog_undo_merge: el merge no existe (M24d)' USING ERRCODE = 'P0M10';
    END IF;

    IF v_merge.undone_at IS NOT NULL THEN
        RAISE EXCEPTION 'catalog_undo_merge: el merge ya esta deshecho (M24d)' USING ERRCODE = 'P0M03';
    END IF;

    -- later_merge (3.2): dos ramas. La 2 (B absorbida despues) no compara fechas: sin ella, tras A->B y B->C la
    -- compresion de cadenas ya dejo A en C y el undo pondria A a NULL sin restaurar nada y borraria el diario.
    IF EXISTS (
        SELECT 1
          FROM public.catalog_merge AS later_merge
         WHERE later_merge.undone_at IS NULL
           AND later_merge.kind = v_kind
           AND later_merge.id <> p_merge_id
           AND (
               (later_merge.survivor_id = v_merge.survivor_id
                AND (later_merge.merged_at, later_merge.id) > (v_merge.merged_at, v_merge.id))
               OR later_merge.absorbed_id = v_merge.survivor_id
           )
    ) THEN
        RAISE EXCEPTION 'catalog_undo_merge: hay un merge posterior que depende de este (M24d)'
            USING ERRCODE = 'P0M01';
    END IF;

    -- audio_changed (4.3): se deshace solo si todo asset que el merge dejo en la superviviente sigue ahi. Con
    -- audio_outcome distinto de take_absorbed el array esta vacio y nunca bloquea. La aplicacion calcula lo mismo
    -- sin leer el diario.
    IF EXISTS (
        SELECT 1
          FROM pg_catalog.unnest(v_merge.audio_asset_ids) AS a(asset_id)
         WHERE NOT EXISTS (
               SELECT 1 FROM public.track_asset AS ta
                WHERE ta.track_id = v_merge.survivor_id AND ta.asset_id = a.asset_id
         )
    ) THEN
        RAISE EXCEPTION 'catalog_undo_merge: el audio de la superviviente cambio desde el merge (M24d)'
            USING ERRCODE = 'P0M02';
    END IF;

    -- Red de seguridad: el registro dice una cosa, la realidad bajo el bloqueo tiene que decir lo mismo.
    IF v_found_rows <> 2 OR v_absorbed_merged IS DISTINCT FROM v_merge.survivor_id OR v_survivor_merged IS NOT NULL THEN
        RAISE EXCEPTION 'catalog_undo_merge: el estado de las filas de % no coincide con el registro (M24d)',
            COALESCE(v_kind, 'track')
            USING ERRCODE = 'P0M10';
    END IF;

    BEGIN
        -- 6. A sale del registro, no del diario.
        IF v_kind = 'artist' THEN
            UPDATE public.artist SET merged_into_id = NULL WHERE id = v_merge.absorbed_id;
        ELSE
            UPDATE public.track SET merged_into_id = NULL WHERE id = v_merge.absorbed_id;
        END IF;

        -- 7. Diario en orden inverso. CASE sin ELSE: una table_name sin rama levanta case_not_found (H1, sin EXECUTE).
        FOR v_row IN
            SELECT r.table_name, r.user_id, r.row_key, r.before, r.action
              FROM public.catalog_merge_moved_row AS r
             WHERE r.merge_id = p_merge_id
             ORDER BY r.seq DESC
        LOOP
            CASE v_row.table_name
                WHEN 'track' THEN
                    -- 0071 y 0074 (paso 11a) solo escriben 'updated' para track; otra action seria un defecto, no una
                    -- fila a perder.
                    IF v_row.action <> 'updated' THEN
                        RAISE EXCEPTION 'catalog_undo_merge: action desconocida para track (%)', v_row.action;
                    END IF;
                    IF v_row.before ? 'merged_into_id' THEN
                        -- Fila comprimida: volvia a apuntar a A; ahora apuntaba a B si sigue como la dejo el merge.
                        UPDATE public.track
                           SET merged_into_id = (v_row.before ->> 'merged_into_id')::pg_catalog.uuid
                         WHERE id = (v_row.row_key ->> 'id')::pg_catalog.uuid
                           AND merged_into_id = v_merge.survivor_id;
                    ELSIF v_row.before ? 'artwork_id' THEN
                        -- Caratula de B. El merge no registra el valor nuevo, pero es la caratula de A, asi que
                        -- este AND es la comprobacion de "sigue como la dejo el merge".
                        UPDATE public.track
                           SET artwork_id = (v_row.before ->> 'artwork_id')::pg_catalog.uuid
                         WHERE id = (v_row.row_key ->> 'id')::pg_catalog.uuid
                           AND artwork_id = (
                               SELECT a.artwork_id FROM public.track AS a WHERE a.id = v_merge.absorbed_id
                           );
                    ELSIF v_row.before ? 'primary_artist_id' THEN
                        -- Forma de un merge de ARTISTAS (11a de catalog_merge_artists), no de pistas: la pista paso del
                        -- artista absorbido al superviviente. El AND protege a una pista cuyo artista principal cambio
                        -- despues del merge: si ya no apunta al superviviente, no se pisa.
                        UPDATE public.track
                           SET primary_artist_id = (v_row.before ->> 'primary_artist_id')::pg_catalog.uuid
                         WHERE id = (v_row.row_key ->> 'id')::pg_catalog.uuid
                           AND primary_artist_id = v_merge.survivor_id;
                    ELSE
                        -- Sin silencio: el diario se borra al final. Es un defecto, no un error de negocio (P0001).
                        RAISE EXCEPTION 'catalog_undo_merge: forma de before desconocida para track (claves: %)',
                            (SELECT pg_catalog.string_agg(k, ', ') FROM pg_catalog.jsonb_object_keys(v_row.before) AS k);
                    END IF;
                WHEN 'playlist_item' THEN
                    IF v_row.action <> 'updated' THEN
                        RAISE EXCEPTION 'catalog_undo_merge: action desconocida para playlist_item (%)', v_row.action;
                    END IF;
                    -- Guardia de propiedad (3.2): la tabla no tiene user_id, el dueno es el de su lista. El AND sobre
                    -- track_id es "sigue como lo dejo el merge"; un item borrado despues no resucita (sin fila).
                    UPDATE public.playlist_item
                       SET track_id = v_merge.absorbed_id
                     WHERE id = (v_row.row_key ->> 'id')::pg_catalog.uuid
                       AND track_id = v_merge.survivor_id
                       AND EXISTS (
                           SELECT 1 FROM public.playlist AS p
                            WHERE p.id = playlist_item.playlist_id AND p.user_id = v_row.user_id
                       );
                WHEN 'lastfm_loved_item' THEN
                    IF v_row.action <> 'updated' THEN
                        RAISE EXCEPTION 'catalog_undo_merge: action desconocida para lastfm_loved_item (%)', v_row.action;
                    END IF;
                    -- El guardia es trivial (el dueno esta en la clave) pero hace la regla uniforme.
                    UPDATE public.lastfm_loved_item
                       SET track_id = v_merge.absorbed_id
                     WHERE user_id = (v_row.row_key ->> 'user_id')::pg_catalog.uuid
                       AND artist_key = v_row.row_key ->> 'artist_key'
                       AND title_key = v_row.row_key ->> 'title_key'
                       AND track_id = v_merge.survivor_id
                       AND user_id = v_row.user_id;
                WHEN 'match_resolution' THEN
                    IF v_row.action <> 'updated' THEN
                        RAISE EXCEPTION 'catalog_undo_merge: action desconocida para match_resolution (%)', v_row.action;
                    END IF;
                    IF v_row.before ? 'track_id' THEN
                        -- Pendiente movida: solo se repone si sigue pendiente (4.2).
                        UPDATE public.match_resolution
                           SET track_id = v_merge.absorbed_id
                         WHERE id = (v_row.row_key ->> 'id')::pg_catalog.uuid
                           AND track_id = v_merge.survivor_id
                           AND state = 'needs_choice'
                           AND requested_by_user_id = v_row.user_id;
                    ELSIF v_row.before ? 'state' THEN
                        -- Pendiente descartada por choque: se quedo en A (track_id sigue siendo el absorbido).
                        UPDATE public.match_resolution
                           SET state = 'needs_choice'
                         WHERE id = (v_row.row_key ->> 'id')::pg_catalog.uuid
                           AND state = 'dismissed'
                           AND track_id = v_merge.absorbed_id
                           AND requested_by_user_id = v_row.user_id;
                    ELSE
                        RAISE EXCEPTION 'catalog_undo_merge: forma de before desconocida para match_resolution (claves: %)',
                            (SELECT pg_catalog.string_agg(k, ', ') FROM pg_catalog.jsonb_object_keys(v_row.before) AS k);
                    END IF;
                WHEN 'track_like' THEN
                    -- Se reparte por action: deleted y updated comparten la forma de before ({liked_at}). Cada rama
                    -- lleva su propia condicion, pero el orden del seq es parte del contrato: `deleted` va primero y
                    -- esta fijado en 0071 (los `kind`) con su prueba; reordenarlo pierde el like de A. El valor que el merge dejo en la fila
                    -- de B es el liked_at de A, que esta en el before de la fila deleted del mismo usuario; si el
                    -- usuario rehizo el like de B despues, su liked_at ya no coincide y lo creado en B se queda en B (4.1).
                    CASE v_row.action
                        WHEN 'deleted' THEN
                            -- Like de A borrado por el merge: se repone solo si la fila de B sigue existiendo (4.2).
                            -- Existencia, mas igualdad de fecha si el merge toco la fila de B (ver abajo); nunca orden.
                            INSERT INTO public.track_like (user_id, track_id, liked_at)
                            SELECT v_row.user_id,
                                   v_merge.absorbed_id,
                                   (v_row.before ->> 'liked_at')::pg_catalog.timestamptz
                             WHERE EXISTS (
                                   SELECT 1 FROM public.track_like AS tl
                                    WHERE tl.user_id = v_row.user_id
                                      AND tl.track_id = v_merge.survivor_id
                                      AND (
                                          -- El LEAST no cambio nada: el merge no toco la fila de B, su valor original
                                          -- no esta registrado y la existencia es lo unico comprobable.
                                          NOT EXISTS (
                                              SELECT 1 FROM public.catalog_merge_moved_row AS o
                                               WHERE o.merge_id = p_merge_id
                                                 AND o.table_name = 'track_like'
                                                 AND o.user_id = v_row.user_id
                                                 AND o.action IN ('inserted', 'updated')
                                          )
                                          -- Si lo toco, B debe seguir con el liked_at de A (igualdad, no orden): si
                                          -- difiere, el usuario borro y rehizo el like, y lo de B se queda en B.
                                          OR tl.liked_at = (v_row.before ->> 'liked_at')::pg_catalog.timestamptz
                                      )
                             )
                            ON CONFLICT (user_id, track_id) DO NOTHING;
                        WHEN 'inserted' THEN
                            -- El merge creo el like de B: se borra solo si conserva el liked_at que puso el merge.
                            DELETE FROM public.track_like
                             WHERE user_id = v_row.user_id
                               AND track_id = v_merge.survivor_id
                               AND liked_at = (
                                   SELECT (d.before ->> 'liked_at')::pg_catalog.timestamptz
                                     FROM public.catalog_merge_moved_row AS d
                                    WHERE d.merge_id = p_merge_id
                                      AND d.table_name = 'track_like'
                                      AND d.action = 'deleted'
                                      AND d.user_id = v_row.user_id
                               );
                        WHEN 'updated' THEN
                            -- El merge cambio el liked_at de B por el de A: se devuelve el anterior con la misma condicion.
                            UPDATE public.track_like
                               SET liked_at = (v_row.before ->> 'liked_at')::pg_catalog.timestamptz
                             WHERE user_id = v_row.user_id
                               AND track_id = v_merge.survivor_id
                               AND liked_at = (
                                   SELECT (d.before ->> 'liked_at')::pg_catalog.timestamptz
                                     FROM public.catalog_merge_moved_row AS d
                                    WHERE d.merge_id = p_merge_id
                                      AND d.table_name = 'track_like'
                                      AND d.action = 'deleted'
                                      AND d.user_id = v_row.user_id
                               );
                        ELSE
                            RAISE EXCEPTION 'catalog_undo_merge: action desconocida para track_like (%)', v_row.action;
                    END CASE;
                WHEN 'followed_artist' THEN
                    -- Misma regla y mismo problema que track_like (gana el followed_at mas antiguo), con artist_id y
                    -- followed_at. El orden del seq es parte del contrato (paso 10 del merge): `deleted` va el ultimo
                    -- y el undo recorre en seq descendente, asi que se procesa primero; reordenarlo pierde el follow
                    -- de A. El valor que el merge dejo en B es el followed_at de A, que esta en el before de la fila
                    -- deleted del mismo usuario; si el usuario rehizo el follow de B despues, su followed_at ya no
                    -- coincide y lo de B se queda en B.
                    CASE v_row.action
                        WHEN 'deleted' THEN
                            -- Follow de A borrado por el merge: se repone solo si la fila de B sigue existiendo.
                            -- Existencia, mas igualdad de fecha si el merge toco la fila de B; nunca orden.
                            INSERT INTO public.followed_artist (user_id, artist_id, followed_at)
                            SELECT v_row.user_id,
                                   v_merge.absorbed_id,
                                   (v_row.before ->> 'followed_at')::pg_catalog.timestamptz
                             WHERE EXISTS (
                                   SELECT 1 FROM public.followed_artist AS fa
                                    WHERE fa.user_id = v_row.user_id
                                      AND fa.artist_id = v_merge.survivor_id
                                      AND (
                                          -- El LEAST no cambio nada: el merge no toco la fila de B, su valor original
                                          -- no esta registrado y la existencia es lo unico comprobable.
                                          NOT EXISTS (
                                              SELECT 1 FROM public.catalog_merge_moved_row AS o
                                               WHERE o.merge_id = p_merge_id
                                                 AND o.table_name = 'followed_artist'
                                                 AND o.user_id = v_row.user_id
                                                 AND o.action IN ('inserted', 'updated')
                                          )
                                          -- Si lo toco, B debe seguir con el followed_at de A (igualdad, no orden): si
                                          -- difiere, el usuario dejo de seguir y volvio a seguir B, y lo de B se queda.
                                          OR fa.followed_at = (v_row.before ->> 'followed_at')::pg_catalog.timestamptz
                                      )
                             )
                            ON CONFLICT (user_id, artist_id) DO NOTHING;
                        WHEN 'inserted' THEN
                            -- El merge creo el follow de B: se borra solo si conserva el followed_at que puso el merge.
                            -- Protege al usuario que dejo de seguir a B y lo volvio a seguir despues del merge.
                            DELETE FROM public.followed_artist
                             WHERE user_id = v_row.user_id
                               AND artist_id = v_merge.survivor_id
                               AND followed_at = (
                                   SELECT (d.before ->> 'followed_at')::pg_catalog.timestamptz
                                     FROM public.catalog_merge_moved_row AS d
                                    WHERE d.merge_id = p_merge_id
                                      AND d.table_name = 'followed_artist'
                                      AND d.action = 'deleted'
                                      AND d.user_id = v_row.user_id
                               );
                        WHEN 'updated' THEN
                            -- El merge cambio el followed_at de B por el de A: se devuelve el anterior con la misma
                            -- condicion. Si el usuario rehizo el follow de B despues, la fecha ya no coincide y no se pisa.
                            UPDATE public.followed_artist
                               SET followed_at = (v_row.before ->> 'followed_at')::pg_catalog.timestamptz
                             WHERE user_id = v_row.user_id
                               AND artist_id = v_merge.survivor_id
                               AND followed_at = (
                                   SELECT (d.before ->> 'followed_at')::pg_catalog.timestamptz
                                     FROM public.catalog_merge_moved_row AS d
                                    WHERE d.merge_id = p_merge_id
                                      AND d.table_name = 'followed_artist'
                                      AND d.action = 'deleted'
                                      AND d.user_id = v_row.user_id
                               );
                        ELSE
                            RAISE EXCEPTION 'catalog_undo_merge: action desconocida para followed_artist (%)', v_row.action;
                    END CASE;
                WHEN 'artist' THEN
                    -- Tablas de catalogo: user_id NULL. Dos formas de before, las dos 'updated' (pasos 7 y 9 del merge).
                    IF v_row.action <> 'updated' THEN
                        RAISE EXCEPTION 'catalog_undo_merge: action desconocida para artist (%)', v_row.action;
                    END IF;
                    IF v_row.before ? 'merged_into_id' THEN
                        -- Cadena comprimida: apuntaba al absorbido (el before, no NULL) y el merge la dejo apuntando
                        -- al superviviente. El AND protege a un artista fusionado en otro despues del merge.
                        UPDATE public.artist
                           SET merged_into_id = (v_row.before ->> 'merged_into_id')::pg_catalog.uuid
                         WHERE id = (v_row.row_key ->> 'id')::pg_catalog.uuid
                           AND merged_into_id = v_merge.survivor_id;
                    ELSIF v_row.before ? 'artwork_id' AND v_row.before ? 'copied_artwork_id' THEN
                        -- Se exigen las dos claves: la guarda compara con `copied_artwork_id`; una fila con solo
                        -- `artwork_id` (forma anterior a D-375) compararia contra NULL, no casaria nunca y el diario
                        -- se borraria sin reponer nada. Asi cae en el ELSE y falla en voz alta.
                        -- Caratula del superviviente: el merge le dio la del absorbido solo porque no tenia. Vuelve a
                        -- NULL solo si sigue teniendo exactamente la que copio el merge (`copied_artwork_id`, anotada
                        -- en el diario en el paso 9); si gano otra despues, no se toca. La guarda compara con lo
                        -- anotado y no con el `artwork_id` actual del absorbido porque este puede cambiar de
                        -- caratula por cualquier via entre fusionar y deshacer. (Desalojar por el conserje no lo
                        -- altera: devuelve la fila de `artwork` a pending y no escribe en `artist`.)
                        UPDATE public.artist
                           SET artwork_id = (v_row.before ->> 'artwork_id')::pg_catalog.uuid
                         WHERE id = (v_row.row_key ->> 'id')::pg_catalog.uuid
                           AND artwork_id = (v_row.before ->> 'copied_artwork_id')::pg_catalog.uuid;
                    ELSE
                        RAISE EXCEPTION 'catalog_undo_merge: forma de before desconocida para artist (claves: %)',
                            (SELECT pg_catalog.string_agg(k, ', ') FROM pg_catalog.jsonb_object_keys(v_row.before) AS k);
                    END IF;
                WHEN 'album' THEN
                    IF v_row.action <> 'updated' THEN
                        RAISE EXCEPTION 'catalog_undo_merge: action desconocida para album (%)', v_row.action;
                    END IF;
                    -- El AND protege a un album cuyo artista principal cambio despues del merge.
                    UPDATE public.album
                       SET primary_artist_id = (v_row.before ->> 'primary_artist_id')::pg_catalog.uuid
                     WHERE id = (v_row.row_key ->> 'id')::pg_catalog.uuid
                       AND primary_artist_id = v_merge.survivor_id;
                WHEN 'track_artist' THEN
                    -- 0074 (11c) escribe por seq: (1) choques borrados, (2) filas movidas. Al reves se deshace primero
                    -- lo movido y luego se reponen los choques, que no se pisan entre si.
                    CASE v_row.action
                        WHEN 'updated' THEN
                            -- Fila movida del absorbido al superviviente (row_key lleva al superviviente). El AND sobre
                            -- artist_id protege a un credito que se quito o cambio despues del merge (sin fila, no hay
                            -- nada que devolver).
                            UPDATE public.track_artist
                               SET artist_id = (v_row.before ->> 'artist_id')::pg_catalog.uuid
                             WHERE track_id = (v_row.row_key ->> 'track_id')::pg_catalog.uuid
                               AND artist_id = v_merge.survivor_id
                               AND role = v_row.row_key ->> 'role';
                        WHEN 'deleted' THEN
                            -- Choque: el superviviente ya tenia el credito y el merge borro el del absorbido; el inverso
                            -- exacto es reinsertarlo entero. DO NOTHING protege a un credito rehecho despues; el EXISTS
                            -- protege a una pista borrada despues (sin el, el FK abortaria todo el undo).
                            INSERT INTO public.track_artist
                            SELECT r.*
                              FROM pg_catalog.jsonb_populate_record(NULL::public.track_artist, v_row.before) AS r
                             WHERE EXISTS (SELECT 1 FROM public.track AS t WHERE t.id = r.track_id)
                            ON CONFLICT (track_id, artist_id, role) DO NOTHING;
                        ELSE
                            RAISE EXCEPTION 'catalog_undo_merge: action desconocida para track_artist (%)', v_row.action;
                    END CASE;
                WHEN 'artist_provider_ref' THEN
                    IF v_row.action <> 'updated' THEN
                        RAISE EXCEPTION 'catalog_undo_merge: action desconocida para artist_provider_ref (%)', v_row.action;
                    END IF;
                    -- Canal o MBID movido al superviviente. Solo funciona por ser SECURITY DEFINER (nadie tiene UPDATE,
                    -- 0030). El AND protege a una referencia reasignada a otro artista despues del merge.
                    UPDATE public.artist_provider_ref
                       SET artist_id = (v_row.before ->> 'artist_id')::pg_catalog.uuid
                     WHERE provider = v_row.row_key ->> 'provider'
                       AND external_id = v_row.row_key ->> 'external_id'
                       AND artist_id = v_merge.survivor_id;
                WHEN 'lastfm_love_queue' THEN
                    CASE v_row.action
                        WHEN 'updated' THEN
                            -- B no tenia fila: la de A cambio de PK. Se devuelve y no se toca nada mas: state, attempts,
                            -- claimed_at y version quedan como los dejo el worker (la fila pudo estar reclamada).
                            UPDATE public.lastfm_love_queue
                               SET track_id = v_merge.absorbed_id
                             WHERE user_id = v_row.user_id
                               AND track_id = v_merge.survivor_id;
                        WHEN 'deleted' THEN
                            -- No se repone nada, a proposito (D-368). La forma 'deleted' solo aparece cuando las dos
                            -- pistas tenian fila para el mismo usuario: el merge borro el DUPLICADO y la fila que
                            -- sobrevive ya cubre ese artista y titulo en Last.fm; reponerla encolaria un segundo love
                            -- del mismo tema. Ademas ninguna condicion sobre lastfm_link distingue un desvinculado de
                            -- una re-autorizacion (ambos dejan una fila nueva), y la que se probo perdia datos.
                            -- La rama 'updated' de arriba si repone: solo mueve la PK de una fila que existe, asi que es
                            -- segura por construccion y no necesita condicion.
                            NULL;
                        ELSE
                            RAISE EXCEPTION 'catalog_undo_merge: action desconocida para lastfm_love_queue (%)', v_row.action;
                    END CASE;
                WHEN 'lastfm_love_sent' THEN
                    -- Misma logica que lastfm_love_queue (rama aparte para no usar SQL dinamico).
                    CASE v_row.action
                        WHEN 'updated' THEN
                            -- D-369: sent_at identifica la fila que el merge movio (nadie lo cambia). Una fila recreada
                            -- despues para (usuario, superviviente) tiene otro y se queda donde esta.
                            UPDATE public.lastfm_love_sent
                               SET track_id = v_merge.absorbed_id
                             WHERE user_id = v_row.user_id
                               AND track_id = v_merge.survivor_id
                               AND sent_at = (v_row.before ->> 'sent_at')::pg_catalog.timestamptz;
                        WHEN 'deleted' THEN
                            -- No se repone nada, a proposito (D-368): ver lastfm_love_queue. El merge borro el duplicado
                            -- y la fila de B ya cubre ese tema; reponer enviaria un segundo registro del mismo love.
                            -- 'updated' (arriba) si repone y es segura por construccion.
                            NULL;
                        ELSE
                            RAISE EXCEPTION 'catalog_undo_merge: action desconocida para lastfm_love_sent (%)', v_row.action;
                    END CASE;
                WHEN 'album_track' THEN
                    -- Tabla de catalogo: su fila de diario lleva user_id NULL, asi que no hay guardia de propiedad.
                    CASE v_row.action
                        WHEN 'updated' THEN
                            -- La fila de A se movio a B (row_key lleva B). El AND sobre track_id es "sigue como lo dejo el merge".
                            UPDATE public.album_track
                               SET track_id = v_merge.absorbed_id
                             WHERE album_id = (v_row.row_key ->> 'album_id')::pg_catalog.uuid
                               AND track_id = v_merge.survivor_id;
                        WHEN 'deleted' THEN
                            -- Sin condicion, a proposito: B ya estaba en el album, no se toco, y el unico efecto del
                            -- merge fue borrar la fila de A; el inverso exacto es reinsertarla entera. Asi vuelven
                            -- disc_no y track_no originales, que es lo que evita chocar con ux_album_track_position.
                            INSERT INTO public.album_track
                            SELECT r.*
                              FROM pg_catalog.jsonb_populate_record(NULL::public.album_track, v_row.before) AS r
                            ON CONFLICT (album_id, track_id) DO NOTHING;
                        ELSE
                            RAISE EXCEPTION 'catalog_undo_merge: action desconocida para album_track (%)', v_row.action;
                    END CASE;
                WHEN 'mix_candidate_resolution' THEN
                    -- Una sola forma ('updated'). track_id pasa de un uuid no nulo a otro no nulo, asi que el CHECK de
                    -- outcome no se toca. Tabla de catalogo: sin guardia de propiedad.
                    IF v_row.action = 'updated' THEN
                        UPDATE public.mix_candidate_resolution
                           SET track_id = v_merge.absorbed_id
                         WHERE artist_key = v_row.row_key ->> 'artist_key'
                           AND title_key = v_row.row_key ->> 'title_key'
                           AND track_id = v_merge.survivor_id;
                    ELSE
                        RAISE EXCEPTION 'catalog_undo_merge: action desconocida para mix_candidate_resolution (%)', v_row.action;
                    END IF;
                WHEN 'track_asset' THEN
                    -- Catalogo: user_id NULL, sin guardia de propiedad. 0071 escribe por seq: (1) bajadas de
                    -- is_primary de B, (2) choque de asset_id (se borra la de A y la de B hereda is_primary),
                    -- (3) filas de A movidas a B. Al reves es el orden correcto y los tres bloques tocan filas distintas.
                    CASE v_row.action
                        WHEN 'deleted' THEN
                            -- Sin condicion: la fila de B no se toco; el inverso exacto de borrar la de A es reinsertarla.
                            INSERT INTO public.track_asset
                            SELECT r.*
                              FROM pg_catalog.jsonb_populate_record(NULL::public.track_asset, v_row.before) AS r
                            ON CONFLICT (track_id, asset_id) DO NOTHING;
                        WHEN 'updated' THEN
                            IF v_row.before ? 'track_id' THEN
                                -- Fila movida de A a B; el AND sobre track_id es "sigue como lo dejo el merge".
                                UPDATE public.track_asset
                                   SET track_id = v_merge.absorbed_id
                                 WHERE track_id = v_merge.survivor_id
                                   AND asset_id = (v_row.row_key ->> 'asset_id')::pg_catalog.uuid;
                            ELSIF v_row.before ? 'is_primary' THEN
                                -- Bajada o herencia de is_primary: before trae el valor anterior, asi que una sola
                                -- sentencia sirve para las dos. El ultimo AND es "sigue como lo dejo el merge": el
                                -- merge lo dejo en el valor contrario al registrado; si ya es igual, no hay nada que hacer.
                                -- Reponer a true solo si B no tiene ya otra principal (una publicacion posterior pudo
                                -- dejar otra): no se bloquea ni se crea la segunda, porque ese estado ya es alcanzable
                                -- sin merges y el lector desempata de forma determinista. La comprobacion ignora los
                                -- assets que este mismo merge registro en el diario: 0071 (11b) baja TODAS las
                                -- principales de B, y si habia dos, la primera repuesta haria saltarse la segunda.
                                -- Las que no estan en el diario (una publicacion posterior) siguen suprimiendo.
                                UPDATE public.track_asset
                                   SET is_primary = (v_row.before ->> 'is_primary')::pg_catalog.bool
                                 WHERE track_id = v_merge.survivor_id
                                   AND asset_id = (v_row.row_key ->> 'asset_id')::pg_catalog.uuid
                                   AND is_primary = NOT (v_row.before ->> 'is_primary')::pg_catalog.bool
                                   AND (
                                       (v_row.before ->> 'is_primary')::pg_catalog.bool = false
                                       OR NOT EXISTS (
                                           SELECT 1 FROM public.track_asset AS other
                                            WHERE other.track_id = v_merge.survivor_id
                                              AND other.is_primary
                                              AND other.asset_id <> (v_row.row_key ->> 'asset_id')::pg_catalog.uuid
                                              AND NOT EXISTS (
                                                  SELECT 1 FROM public.catalog_merge_moved_row AS j
                                                   WHERE j.merge_id = p_merge_id
                                                     AND j.table_name = 'track_asset'
                                                     AND (j.row_key ->> 'asset_id')::pg_catalog.uuid = other.asset_id
                                              )
                                       )
                                   );
                            ELSE
                                RAISE EXCEPTION 'catalog_undo_merge: forma de before desconocida para track_asset (claves: %)',
                                    (SELECT pg_catalog.string_agg(k, ', ') FROM pg_catalog.jsonb_object_keys(v_row.before) AS k);
                            END IF;
                        ELSE
                            RAISE EXCEPTION 'catalog_undo_merge: action desconocida para track_asset (%)', v_row.action;
                    END CASE;
                WHEN 'track_recording' THEN
                    -- Catalogo: sin guardia de propiedad. El merge cruza las grabaciones por
                    -- ux_track_recording_one_per_track: (1) borra la de B, (2) mueve la de A a B, (3) reinserta la de B
                    -- en A con el mismo id. Recorridas al reves (3, 2, 1) el cruce se deshace y cada paso libera la
                    -- restriccion que necesita el siguiente; la condicion de cada rama respeta ese orden.
                    CASE v_row.action
                        WHEN 'inserted' THEN
                            DELETE FROM public.track_recording
                             WHERE id = (v_row.row_key ->> 'id')::pg_catalog.uuid
                               AND track_id = v_merge.absorbed_id;
                        WHEN 'updated' THEN
                            UPDATE public.track_recording
                               SET track_id = v_merge.absorbed_id
                             WHERE id = (v_row.row_key ->> 'id')::pg_catalog.uuid
                               AND track_id = v_merge.survivor_id;
                        WHEN 'deleted' THEN
                            INSERT INTO public.track_recording
                            SELECT r.*
                              FROM pg_catalog.jsonb_populate_record(NULL::public.track_recording, v_row.before) AS r
                            ON CONFLICT (id) DO NOTHING;
                        ELSE
                            RAISE EXCEPTION 'catalog_undo_merge: action desconocida para track_recording (%)', v_row.action;
                    END CASE;
                WHEN 'acquisition_job' THEN
                    -- No se repone nada, a proposito: 4.2 decide que el undo no relanza descargas. 0071 escribe
                    -- diario aqui al cancelar jobs ({state} o {cancel_requested}); devolverlos relanzaria trabajo.
                    -- Esta escrita explicitamente para que el CASE sin ELSE siga cazando tablas futuras.
                    NULL;
                WHEN 'bulk_download_item' THEN
                    -- Igual que acquisition_job: 4.2, el undo no relanza descargas, asi que el item cancelado
                    -- ({state, deferred_reason}) no se repone. Explicita para no abrir un ELSE que se lo trague todo.
                    NULL;
                -- Sin ELSE a proposito: su valor es cazar (case_not_found) una tabla futura que alguien anada a
                -- _MOVED_TABLES sin tocar el undo, en vez de perder su fila al borrar el diario. Las ramas cubren
                -- todas las tablas que escriben 0071 (pistas) y 0074 (artistas: artist, album, track_artist,
                -- artist_provider_ref, followed_artist y el track de primary_artist_id); las dos sin efecto
                -- (acquisition_job, bulk_download_item) son WHEN vacios, no ausencias.
            END CASE;
        END LOOP;

        -- 8. Cierre del registro; el actor sale de la auditoria, nunca de un parametro.
        UPDATE public.catalog_merge
           SET undone_at = pg_catalog.clock_timestamp(),
               undone_by_user_id = v_actor_user_id
         WHERE id = p_merge_id;

        -- 9. H7: el diario lo borra el undo, y solo el undo.
        DELETE FROM public.catalog_merge_moved_row WHERE merge_id = p_merge_id;
    EXCEPTION
        WHEN unique_violation OR foreign_key_violation OR check_violation OR not_null_violation THEN
            -- H8: ni DETAIL ni el mensaje original, que podrian revelar datos de otro usuario. check_violation y
            -- not_null_violation llevan en el DETAIL la fila entera (user_id, track_id): la funcion corre como duena
            -- de la tabla y PostgreSQL no lo oculta.
            -- El nombre de la restriccion no es un valor y no filtra nada: va solo al log del servidor para que el
            -- operador distinga una deriva de esquema (columna nueva NOT NULL, el caso normal de 4.7) de un choque
            -- de datos. El mensaje que ve el usuario no cambia.
            GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
            RAISE LOG 'catalog_undo_merge: integridad, constraint=%', v_constraint;
            RAISE EXCEPTION 'catalog_undo_merge: conflicto de integridad (M24d)' USING ERRCODE = 'P0M23';
    END;
END;
$body$
"""


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(_FUNCTION_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {_FUNCTION_SIGNATURE} FROM PUBLIC")
    op.execute(f'GRANT EXECUTE ON FUNCTION {_FUNCTION_SIGNATURE} TO "{app_role}"')
    # Misma firma que 0072: CREATE OR REPLACE conserva propietario y grants; se repiten por claridad.
    op.execute(_UNDO_FUNCTION_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {_UNDO_FUNCTION_SIGNATURE} FROM PUBLIC")
    op.execute(f'GRANT EXECUTE ON FUNCTION {_UNDO_FUNCTION_SIGNATURE} TO "{app_role}"')


def downgrade() -> None:
    # No se restaura el cuerpo de 0072 (precedente: 0009). Bajar 0074 deja un catalog_undo_merge que despacha por
    # `kind` y cuya rama de artista lee artist.merged_into_id. El DROP impide crear merges de artista nuevos, pero
    # en una base que ya los hizo sus filas y su diario sobreviven, y el undo retenido sigue entrando en la rama de
    # artista para deshacerlos: es el comportamiento deseable, y por eso no se restaura el cuerpo anterior.
    op.execute(f"DROP FUNCTION {_FUNCTION_SIGNATURE}")
