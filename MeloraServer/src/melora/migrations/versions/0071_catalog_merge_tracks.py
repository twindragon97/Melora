"""M24d S2a: esqueleto de `catalog_merge_tracks` (fusion de pistas duplicadas).

Revision ID: 0071_catalog_merge_tracks
Revises: 0070_catalog_merge_schema

`docs/specifications/m24d-merge.md` 3.2, 4.1 y 4.5. Plantilla de 0064: propiedad de quien migra (`melora_owner`),
`SECURITY DEFINER`, `search_path = pg_catalog, pg_temp`, todo calificado, sin SQL dinamico, `REVOKE ALL FROM PUBLIC`
y `EXECUTE` solo a `melora_app`.

Esta pieza (S2a) cubre: argumentos, bloqueo ordenado de las dos pistas, validacion del llamante (H2, criterio
A2/N1 de 0064 sin la rama `system`), *stale* bajo bloqueo, `track.merged_into_id`, compresion de cadenas, fila de
`catalog_merge` y caratula. Faltan, y se anaden **en esta misma migracion** mientras no este aprobada, S2b
(tablas privadas), S2c (tablas compartidas) y S2d (audio, grabacion y cancelacion del job).

Orden: argumentos (P0M21) -> bloqueo -> xid -> auditoria (P0M20) -> stale (P0M10). La auditoria va antes que el
stale para no revelar la existencia de pistas a quien no dejo su fila. `#variable_conflict use_column` porque la
tabla de salida se llama `merge_id` / `audio_outcome` como columnas de `catalog_merge*`.

Errores: P0M20 falta auditoria, P0M21 argumentos, P0M10 stale, P0M23 integridad (sin DETAIL, H8). El bloqueo
ocupado (55P03) lo pone `lock_timeout` de la ruta y se propaga tal cual.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0071_catalog_merge_tracks"
down_revision: Union[str, None] = "0070_catalog_merge_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SQLSTATE_AUDIT_ENTRY_MISSING = "P0M20"
SQLSTATE_INVALID_ARGUMENTS = "P0M21"
SQLSTATE_STALE = "P0M10"
SQLSTATE_INTEGRITY = "P0M23"

_FUNCTION_SIGNATURE = "public.catalog_merge_tracks(uuid, uuid, uuid, text)"

_FUNCTION_SQL = """
CREATE FUNCTION public.catalog_merge_tracks(
    p_merge_id uuid,
    p_absorbed uuid,
    p_survivor uuid,
    p_reason text
)
RETURNS TABLE (merge_id uuid, audio_outcome text, download_cancelled boolean)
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
    v_job record;
    v_audio_outcome text := 'none';
    v_download_cancelled boolean := false;
    v_survivor_has_audio boolean;
    v_absorbed_has_audio boolean;
    v_moved_asset_ids uuid[] := '{}';
    v_promoted_asset_ids uuid[] := '{}';
    v_survivor_recording public.track_recording%ROWTYPE;
    v_absorbed_recording public.track_recording%ROWTYPE;
    v_survivor_recording_found boolean := false;
BEGIN
    -- 1. Argumentos.
    IF p_merge_id IS NULL OR p_absorbed IS NULL OR p_survivor IS NULL
       OR p_absorbed = p_survivor
       OR (p_reason IS NOT NULL AND pg_catalog.char_length(p_reason) > 500) THEN
        RAISE EXCEPTION 'catalog_merge_tracks: argumentos invalidos (M24d)' USING ERRCODE = 'P0M21';
    END IF;

    -- 2. Bloqueo de las dos pistas en orden de id (orden global de bloqueos, 4.5).
    FOR v_row IN
        SELECT t.id, t.merged_into_id, t.artwork_id
          FROM public.track AS t
         WHERE t.id IN (p_absorbed, p_survivor)
         ORDER BY t.id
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

    -- El FOR UPDATE ha asignado el xid principal; referencia de A2 (como 0064).
    v_current_xid := pg_catalog.pg_current_xact_id()::pg_catalog.text::pg_catalog.int8;

    -- 3. H2: la fila de auditoria es de esta transaccion, de sesion, y su merge_id coincide.
    SELECT e.actor_user_id
      INTO v_actor_user_id
      FROM public.audit_event AS e
     CROSS JOIN LATERAL (
           SELECT ((e.xmin::pg_catalog.text::pg_catalog.int8 - (v_current_xid & 4294967295) + 2147483648)
                       % 4294967296 + 4294967296) % 4294967296 - 2147483648 AS delta
     ) AS d
     WHERE e.action = 'catalog.track.merged'
       AND e.outcome = 'succeeded'
       AND e.resource_type = 'track'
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
        RAISE EXCEPTION 'catalog_merge_tracks: falta la auditoria catalog.track.merged de esta transaccion (M24d H2)'
            USING ERRCODE = 'P0M20';
    END IF;

    -- 4. Stale bajo el bloqueo: las dos existen y siguen vivas.
    IF v_found_rows <> 2 OR v_absorbed_merged IS NOT NULL OR v_survivor_merged IS NOT NULL THEN
        RAISE EXCEPTION 'catalog_merge_tracks: una de las pistas no existe o ya esta fusionada (M24d)'
            USING ERRCODE = 'P0M10';
    END IF;

    BEGIN
        -- 5. Registro del merge. `audio_outcome` y `audio_asset_ids` los fija S2d.
        INSERT INTO public.catalog_merge
            (id, kind, absorbed_id, survivor_id, actor_user_id, reason, audio_outcome, download_cancelled, merged_at)
        VALUES
            (p_merge_id, 'track', p_absorbed, p_survivor, v_actor_user_id, p_reason, v_audio_outcome,
             v_download_cancelled, pg_catalog.clock_timestamp());

        -- 6. Compresion de cadenas (4.1.2): lo que ya apuntaba a A pasa a B y queda registrado para el undo.
        WITH compressed AS (
            UPDATE public.track AS t
               SET merged_into_id = p_survivor
             WHERE t.merged_into_id = p_absorbed
         RETURNING t.id
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY c.id),
               'track',
               NULL,
               pg_catalog.jsonb_build_object('id', c.id),
               pg_catalog.jsonb_build_object('merged_into_id', p_absorbed),
               'updated'
          FROM compressed AS c;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 7. A queda fusionada en B (la fila nunca se borra, 4.1.1).
        UPDATE public.track SET merged_into_id = p_survivor WHERE id = p_absorbed;

        -- 8. Caratula: B toma la de A solo si no tiene (4.2).
        IF v_survivor_artwork IS NULL AND v_absorbed_artwork IS NOT NULL THEN
            UPDATE public.track SET artwork_id = v_absorbed_artwork WHERE id = p_survivor;
            v_seq := v_seq + 1;
            INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
            VALUES (
                p_merge_id, v_seq, 'track', NULL,
                pg_catalog.jsonb_build_object('id', p_survivor),
                pg_catalog.jsonb_build_object('artwork_id', NULL),
                'updated'
            );
        END IF;

        -- 9. Tablas privadas sin colision (4.2, 4.2.1). Cada paso continua `v_seq`.
        -- 9a. playlist_item: el dueno sale de `playlist.user_id` (NOT NULL).
        WITH moved AS (
            UPDATE public.playlist_item AS pi
               SET track_id = p_survivor
             WHERE pi.track_id = p_absorbed
         RETURNING pi.id, pi.playlist_id
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY m.id),
               'playlist_item',
               pl.user_id,
               pg_catalog.jsonb_build_object('id', m.id),
               pg_catalog.jsonb_build_object('track_id', p_absorbed),
               'updated'
          FROM moved AS m
          JOIN public.playlist AS pl ON pl.id = m.playlist_id;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 9b. lastfm_loved_item: PK por claves de texto, mover `track_id` no choca.
        WITH moved AS (
            UPDATE public.lastfm_loved_item AS li
               SET track_id = p_survivor
             WHERE li.track_id = p_absorbed
         RETURNING li.user_id, li.artist_key, li.title_key
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY m.user_id, m.artist_key, m.title_key),
               'lastfm_loved_item',
               m.user_id,
               pg_catalog.jsonb_build_object(
                   'user_id', m.user_id, 'artist_key', m.artist_key, 'title_key', m.title_key
               ),
               pg_catalog.jsonb_build_object('track_id', p_absorbed),
               'updated'
          FROM moved AS m;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 9c. match_resolution, solo `needs_choice` con dueno (sin dueno violaria el CHECK H3, 23514 no atrapado).
        -- Primero se descartan las que chocarian con una pendiente del mismo usuario sobre B.
        WITH dismissed AS (
            UPDATE public.match_resolution AS mr
               SET state = 'dismissed'
             WHERE mr.track_id = p_absorbed
               AND mr.state = 'needs_choice'
               AND mr.requested_by_user_id IS NOT NULL
               AND EXISTS (
                   SELECT 1
                     FROM public.match_resolution AS other
                    WHERE other.track_id = p_survivor
                      AND other.state = 'needs_choice'
                      AND other.requested_by_user_id = mr.requested_by_user_id
               )
         RETURNING mr.id, mr.requested_by_user_id
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY d.id),
               'match_resolution',
               d.requested_by_user_id,
               pg_catalog.jsonb_build_object('id', d.id),
               pg_catalog.jsonb_build_object('state', 'needs_choice'),
               'updated'
          FROM dismissed AS d;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- Despues se mueven las que quedan pendientes en A.
        WITH moved AS (
            UPDATE public.match_resolution AS mr
               SET track_id = p_survivor
             WHERE mr.track_id = p_absorbed
               AND mr.state = 'needs_choice'
               AND mr.requested_by_user_id IS NOT NULL
         RETURNING mr.id, mr.requested_by_user_id
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY m.id),
               'match_resolution',
               m.requested_by_user_id,
               pg_catalog.jsonb_build_object('id', m.id),
               pg_catalog.jsonb_build_object('track_id', p_absorbed),
               'updated'
          FROM moved AS m;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 9d. track_like: B se queda con el `liked_at` mas antiguo (ADR-0024 5). Las CTE de una sentencia ven la
        -- misma instantanea, asi que el `liked_at` previo de B se lee de `public.track_like` y no del RETURNING
        -- del upsert (que daria el nuevo). Si `LEAST` no cambia nada no se escribe fila de diario (4.2.1).
        WITH removed AS (
            DELETE FROM public.track_like AS tl
             WHERE tl.track_id = p_absorbed
         RETURNING tl.user_id, tl.liked_at
        ),
        upserted AS (
            INSERT INTO public.track_like (user_id, track_id, liked_at)
            SELECT r.user_id, p_survivor, r.liked_at
              FROM removed AS r
            ON CONFLICT (user_id, track_id)
            DO UPDATE SET liked_at = LEAST(public.track_like.liked_at, EXCLUDED.liked_at)
            RETURNING user_id
        ),
        journal AS (
            SELECT r.user_id,
                   3 AS kind,  -- `kind` es el orden del undo (seq descendente): `deleted` va el ultimo A PROPOSITO
                               -- para quedar el primero al deshacer; no reordenar. Ver catalog_undo_merge (0072).
                   'deleted' AS journal_action,
                   pg_catalog.jsonb_build_object('user_id', r.user_id, 'track_id', p_absorbed) AS journal_key,
                   pg_catalog.jsonb_build_object('liked_at', r.liked_at) AS journal_before
              FROM removed AS r
            UNION ALL
            SELECT r.user_id,
                   2,
                   'inserted',
                   pg_catalog.jsonb_build_object('user_id', r.user_id, 'track_id', p_survivor),
                   NULL::pg_catalog.jsonb
              FROM removed AS r
             WHERE NOT EXISTS (
                   SELECT 1
                     FROM public.track_like AS existing
                    WHERE existing.user_id = r.user_id
                      AND existing.track_id = p_survivor
             )
            UNION ALL
            SELECT r.user_id,
                   1,
                   'updated',
                   pg_catalog.jsonb_build_object('user_id', r.user_id, 'track_id', p_survivor),
                   pg_catalog.jsonb_build_object('liked_at', existing.liked_at)
              FROM removed AS r
              JOIN public.track_like AS existing
                ON existing.user_id = r.user_id
               AND existing.track_id = p_survivor
             WHERE r.liked_at < existing.liked_at
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY j.kind, j.user_id),
               'track_like',
               j.user_id,
               j.journal_key,
               j.journal_before,
               j.journal_action
          FROM journal AS j;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 9e. lastfm_love_sent: no funde nada. Primero se borran las de A que chocan con una de B del mismo
        -- usuario (con la fila entera en el diario), despues se mueve la PK de las que quedan.
        WITH removed AS (
            DELETE FROM public.lastfm_love_sent AS s
             USING public.lastfm_love_sent AS kept
             WHERE s.track_id = p_absorbed
               AND kept.track_id = p_survivor
               AND kept.user_id = s.user_id
         RETURNING s.user_id
        )
        -- before = NULL a proposito (D-370): desde D-368 el undo no repone la forma 'deleted', asi que nadie lee la
        -- fila entera; y ni desvincular ni la purga de la ToS limpian el diario, con lo que guardarla dejaria una
        -- copia de lo que esa purga promete borrar. El row_key ya lleva user_id (CHECK H3 de 0070).
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY r.user_id),
               'lastfm_love_sent',
               r.user_id,
               pg_catalog.jsonb_build_object('user_id', r.user_id, 'track_id', p_absorbed),
               NULL,
               'deleted'
          FROM removed AS r;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        WITH moved AS (
            UPDATE public.lastfm_love_sent AS s
               SET track_id = p_survivor
             WHERE s.track_id = p_absorbed
         RETURNING s.user_id, s.sent_at
        )
        -- D-369: el row_key (user_id, track_id) no distingue la fila que el merge movio de una recreada despues.
        -- sent_at lo fija el INSERT y ningun escritor lo cambia (el upsert de loved_like_writer no lo toca), asi que
        -- sirve de identidad: el undo exige que coincida y no re-etiqueta una fila nueva a la pista absorbida.
        -- (lastfm_love_queue no tiene discriminador: love_enqueue reescribe created_at en su upsert.)
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY m.user_id),
               'lastfm_love_sent',
               m.user_id,
               pg_catalog.jsonb_build_object('user_id', m.user_id, 'track_id', p_survivor),
               pg_catalog.jsonb_build_object('track_id', p_absorbed, 'sent_at', m.sent_at),
               'updated'
          FROM moved AS m;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 9f. lastfm_love_queue: misma regla. Mover la PK conserva state, attempts, claimed_at y version.
        WITH removed AS (
            DELETE FROM public.lastfm_love_queue AS q
             USING public.lastfm_love_queue AS kept
             WHERE q.track_id = p_absorbed
               AND kept.track_id = p_survivor
               AND kept.user_id = q.user_id
         RETURNING q.user_id
        )
        -- before = NULL a proposito (D-370, D-368): ver lastfm_love_sent.
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY r.user_id),
               'lastfm_love_queue',
               r.user_id,
               pg_catalog.jsonb_build_object('user_id', r.user_id, 'track_id', p_absorbed),
               NULL,
               'deleted'
          FROM removed AS r;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        WITH moved AS (
            UPDATE public.lastfm_love_queue AS q
               SET track_id = p_survivor
             WHERE q.track_id = p_absorbed
         RETURNING q.user_id
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY m.user_id),
               'lastfm_love_queue',
               m.user_id,
               pg_catalog.jsonb_build_object('user_id', m.user_id, 'track_id', p_survivor),
               pg_catalog.jsonb_build_object('track_id', p_absorbed),
               'updated'
          FROM moved AS m;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 10. Tablas compartidas: no son privadas, asi que `user_id` del diario va NULL (el CHECK H3 solo
        -- exige dueno para las privadas), igual que los pasos 6 y 8 con `track`.
        -- 10a. album_track: si B ya esta en ese album, la fila de A se borra (con la fila entera en el diario);
        -- despues se mueve el resto. La otra unica, ux_album_track_position (album_id, disc_no, track_no), no
        -- estorba: la fila movida conserva su disc_no y track_no, que ya eran suyos.
        WITH removed AS (
            DELETE FROM public.album_track AS a
             USING public.album_track AS kept
             WHERE a.track_id = p_absorbed
               AND kept.track_id = p_survivor
               AND kept.album_id = a.album_id
         RETURNING a.album_id, pg_catalog.to_jsonb(a) AS whole_row
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY r.album_id),
               'album_track',
               NULL,
               pg_catalog.jsonb_build_object('album_id', r.album_id, 'track_id', p_absorbed),
               r.whole_row,
               'deleted'
          FROM removed AS r;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        WITH moved AS (
            UPDATE public.album_track AS a
               SET track_id = p_survivor
             WHERE a.track_id = p_absorbed
         RETURNING a.album_id
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY m.album_id),
               'album_track',
               NULL,
               pg_catalog.jsonb_build_object('album_id', m.album_id, 'track_id', p_survivor),
               pg_catalog.jsonb_build_object('track_id', p_absorbed),
               'updated'
          FROM moved AS m;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 10b. mix_candidate_resolution: no choca (PK por claves de texto, indice sobre track_id no unico).
        -- Cambiar un track_id no nulo por otro no nulo respeta el CHECK de outcome, que no se toca.
        WITH moved AS (
            UPDATE public.mix_candidate_resolution AS c
               SET track_id = p_survivor
             WHERE c.track_id = p_absorbed
         RETURNING c.artist_key, c.title_key
        )
        INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
        SELECT p_merge_id,
               v_seq + pg_catalog.row_number() OVER (ORDER BY m.artist_key, m.title_key),
               'mix_candidate_resolution',
               NULL,
               pg_catalog.jsonb_build_object('artist_key', m.artist_key, 'title_key', m.title_key),
               pg_catalog.jsonb_build_object('track_id', p_absorbed),
               'updated'
          FROM moved AS m;
        GET DIAGNOSTICS v_step_rows = ROW_COUNT;
        v_seq := v_seq + v_step_rows;

        -- 11. Audio y grabacion (4.3). Ni track_asset ni track_recording son privadas: `user_id` del diario NULL.
        -- 11a. Caso. «Tiene audio» = un track_asset principal cuyo audio_asset esta `available`.
        SELECT EXISTS (
                   SELECT 1
                     FROM public.track_asset AS ta
                     JOIN public.audio_asset AS aa ON aa.id = ta.asset_id
                    WHERE ta.track_id = p_survivor AND ta.is_primary AND aa.state = 'available'
               ),
               EXISTS (
                   SELECT 1
                     FROM public.track_asset AS ta
                     JOIN public.audio_asset AS aa ON aa.id = ta.asset_id
                    WHERE ta.track_id = p_absorbed AND ta.is_primary AND aa.state = 'available'
               )
          INTO v_survivor_has_audio, v_absorbed_has_audio;

        IF v_survivor_has_audio THEN
            v_audio_outcome := 'keep_survivor';
        ELSIF v_absorbed_has_audio THEN
            v_audio_outcome := 'take_absorbed';
        END IF;

        IF v_audio_outcome = 'take_absorbed' THEN
            -- 11b. Las principales que B ya tenia (con asset no disponible) bajan a `is_primary = false`: la base
            -- no impide dos principales sobre la misma pista y B quedaria con dos.
            WITH demoted AS (
                UPDATE public.track_asset AS ta
                   SET is_primary = false
                 WHERE ta.track_id = p_survivor AND ta.is_primary
             RETURNING ta.asset_id
            )
            INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
            SELECT p_merge_id,
                   v_seq + pg_catalog.row_number() OVER (ORDER BY d.asset_id),
                   'track_asset',
                   NULL,
                   pg_catalog.jsonb_build_object('track_id', p_survivor, 'asset_id', d.asset_id),
                   pg_catalog.jsonb_build_object('is_primary', true),
                   'updated'
              FROM demoted AS d;
            GET DIAGNOSTICS v_step_rows = ROW_COUNT;
            v_seq := v_seq + v_step_rows;

            -- 11c. track_asset: si B ya tiene ese asset_id (PK), la fila de A se borra con la fila entera y la de
            -- B hereda su `is_primary`. Esa fila de B solo puede estar en false (si fuera principal y disponible,
            -- B tendria audio y el caso seria keep_survivor), asi que sin la herencia B se quedaria sin principal.
            -- Corre despues de 11b, que solo baja filas en true, asi que no deshace la promocion: B termina con
            -- exactamente una principal.
            WITH removed AS (
                DELETE FROM public.track_asset AS a
                 USING public.track_asset AS kept
                 WHERE a.track_id = p_absorbed
                   AND kept.track_id = p_survivor
                   AND kept.asset_id = a.asset_id
             RETURNING a.asset_id, a.is_primary, pg_catalog.to_jsonb(a) AS whole_row
            ),
            promoted AS (
                UPDATE public.track_asset AS b
                   SET is_primary = true
                  FROM removed AS r
                 WHERE b.track_id = p_survivor
                   AND b.asset_id = r.asset_id
                   AND r.is_primary
                   AND NOT b.is_primary
             RETURNING b.asset_id
            ),
            journal AS (
                SELECT r.asset_id,
                       1 AS step,
                       'deleted' AS journal_action,
                       pg_catalog.jsonb_build_object('track_id', p_absorbed, 'asset_id', r.asset_id) AS journal_key,
                       r.whole_row AS journal_before
                  FROM removed AS r
                UNION ALL
                SELECT p.asset_id,
                       2,
                       'updated',
                       pg_catalog.jsonb_build_object('track_id', p_survivor, 'asset_id', p.asset_id),
                       pg_catalog.jsonb_build_object('is_primary', false)
                  FROM promoted AS p
            ),
            journaled AS (
                INSERT INTO public.catalog_merge_moved_row
                    (merge_id, seq, table_name, user_id, row_key, before, action)
                SELECT p_merge_id,
                       v_seq + pg_catalog.row_number() OVER (ORDER BY j.asset_id, j.step),
                       'track_asset',
                       NULL,
                       j.journal_key,
                       j.journal_before,
                       j.journal_action
                  FROM journal AS j
             RETURNING 1
            )
            -- Los promovidos tambien cuentan como audio cambiado de B (audio_changed, 4.3): ese asset no se mueve,
            -- pero B hereda su `is_primary`.
            SELECT (SELECT pg_catalog.count(*) FROM journaled),
                   COALESCE((SELECT pg_catalog.array_agg(p.asset_id) FROM promoted AS p), '{}')
              INTO v_step_rows, v_promoted_asset_ids;
            v_seq := v_seq + v_step_rows;

            WITH moved AS (
                UPDATE public.track_asset AS a
                   SET track_id = p_survivor
                 WHERE a.track_id = p_absorbed
             RETURNING a.asset_id
            ),
            journaled AS (
                INSERT INTO public.catalog_merge_moved_row
                    (merge_id, seq, table_name, user_id, row_key, before, action)
                SELECT p_merge_id,
                       v_seq + pg_catalog.row_number() OVER (ORDER BY m.asset_id),
                       'track_asset',
                       NULL,
                       pg_catalog.jsonb_build_object('track_id', p_survivor, 'asset_id', m.asset_id),
                       pg_catalog.jsonb_build_object('track_id', p_absorbed),
                       'updated'
                  FROM moved AS m
             RETURNING 1
            )
            SELECT (SELECT pg_catalog.count(*) FROM journaled),
                   COALESCE((SELECT pg_catalog.array_agg(m.asset_id ORDER BY m.asset_id) FROM moved AS m), '{}')
              INTO v_step_rows, v_moved_asset_ids;
            v_seq := v_seq + v_step_rows;

            -- 11d. track_recording, el cruce en tres pasos por ux_track_recording_one_per_track (track_id):
            -- borrar la de B, mover la de A a B, reinsertar la de B en A. ux_track_recording_video no estorba
            -- porque `video_id` no cambia en ninguno de los tres pasos. Si A no tiene grabacion no hay cruce, y
            -- si B no tiene, se reduce a mover la de A.
            SELECT r.* INTO v_absorbed_recording FROM public.track_recording AS r WHERE r.track_id = p_absorbed;
            IF FOUND THEN
                DELETE FROM public.track_recording AS r
                 WHERE r.track_id = p_survivor
             RETURNING r.* INTO v_survivor_recording;
                v_survivor_recording_found := FOUND;

                IF v_survivor_recording_found THEN
                    v_seq := v_seq + 1;
                    INSERT INTO public.catalog_merge_moved_row
                        (merge_id, seq, table_name, user_id, row_key, before, action)
                    VALUES (p_merge_id, v_seq, 'track_recording', NULL,
                            pg_catalog.jsonb_build_object('id', v_survivor_recording.id),
                            pg_catalog.to_jsonb(v_survivor_recording), 'deleted');
                END IF;

                UPDATE public.track_recording AS r
                   SET track_id = p_survivor
                 WHERE r.id = v_absorbed_recording.id;
                v_seq := v_seq + 1;
                INSERT INTO public.catalog_merge_moved_row
                    (merge_id, seq, table_name, user_id, row_key, before, action)
                VALUES (p_merge_id, v_seq, 'track_recording', NULL,
                        pg_catalog.jsonb_build_object('id', v_absorbed_recording.id),
                        pg_catalog.jsonb_build_object('track_id', p_absorbed), 'updated');

                IF v_survivor_recording_found THEN
                    INSERT INTO public.track_recording
                        (id, track_id, video_id, confidence, resolution_id, first_seen_at, last_verified_at)
                    VALUES (v_survivor_recording.id, p_absorbed, v_survivor_recording.video_id,
                            v_survivor_recording.confidence, v_survivor_recording.resolution_id,
                            v_survivor_recording.first_seen_at, v_survivor_recording.last_verified_at);
                    v_seq := v_seq + 1;
                    INSERT INTO public.catalog_merge_moved_row
                        (merge_id, seq, table_name, user_id, row_key, before, action)
                    VALUES (p_merge_id, v_seq, 'track_recording', NULL,
                            pg_catalog.jsonb_build_object('id', v_survivor_recording.id),
                            NULL, 'inserted');
                END IF;
            END IF;
        END IF;

        UPDATE public.catalog_merge AS cm
           SET audio_outcome = v_audio_outcome,
               audio_asset_ids = COALESCE(
                   (SELECT pg_catalog.array_agg(DISTINCT x.asset_id ORDER BY x.asset_id)
                      FROM pg_catalog.unnest(v_moved_asset_ids || v_promoted_asset_ids) AS x(asset_id)),
                   '{}')
         WHERE cm.id = p_merge_id;

        -- 11. Cancelacion de los jobs vivos de A (4.5). A desaparece del catalogo, asi que se cierran todos sus
        -- solicitantes sin consultar si queda alguien. `validating` y los terminales no se tocan (decision del
        -- owner, 2026-11-13); `downloading` solo levanta la bandera, porque los temporales son del worker.
        -- Hay un job vivo por variante, de ahi el bucle.
        FOR v_job IN
            SELECT j.id, j.variant_key, j.state, j.cancel_requested
              FROM public.acquisition_job AS j
             WHERE j.track_id = p_absorbed
               AND j.state NOT IN ('available', 'failed', 'cancelled')
             ORDER BY j.id
               FOR UPDATE
        LOOP
            IF v_job.state IN ('requested', 'resolving', 'queued', 'awaiting_pick', 'paused') THEN
                UPDATE public.acquisition_job AS j
                   SET state = 'cancelled', terminal_at = pg_catalog.now()
                 WHERE j.id = v_job.id;
                v_seq := v_seq + 1;
                INSERT INTO public.catalog_merge_moved_row
                    (merge_id, seq, table_name, user_id, row_key, before, action)
                VALUES (p_merge_id, v_seq, 'acquisition_job', NULL,
                        pg_catalog.jsonb_build_object('id', v_job.id),
                        pg_catalog.jsonb_build_object('state', v_job.state), 'updated');
                INSERT INTO public.job_event (id, job_id, kind, from_state, to_state)
                VALUES (pg_catalog.gen_random_uuid(), v_job.id, 'merge_cancelled', v_job.state, 'cancelled');
            ELSIF v_job.state = 'downloading' THEN
                UPDATE public.acquisition_job AS j
                   SET cancel_requested = true
                 WHERE j.id = v_job.id;
                v_seq := v_seq + 1;
                INSERT INTO public.catalog_merge_moved_row
                    (merge_id, seq, table_name, user_id, row_key, before, action)
                VALUES (p_merge_id, v_seq, 'acquisition_job', NULL,
                        pg_catalog.jsonb_build_object('id', v_job.id),
                        pg_catalog.jsonb_build_object('cancel_requested', v_job.cancel_requested), 'updated');
                INSERT INTO public.job_event (id, job_id, kind, from_state, to_state)
                VALUES (pg_catalog.gen_random_uuid(), v_job.id, 'merge_cancel_requested', v_job.state, v_job.state);
            ELSE
                CONTINUE;
            END IF;
            v_download_cancelled := true;

            -- `job_requester` no esta en `_MOVED_TABLES` de 0070 (CHECK del diario), asi que esta liquidacion no
            -- deja fila en `catalog_merge_moved_row`; la traza del job es `job_event`.
            UPDATE public.job_requester AS r
               SET state = 'cancelled', resolved_at = pg_catalog.now()
             WHERE r.job_id = v_job.id AND r.state IN ('active', 'paused');

            -- Un diferido no guarda `job_id`: se cierra por pista y variante o el drenador volveria a pedirlo.
            WITH old AS (
                SELECT i.id, i.state, i.deferred_reason, q.user_id
                  FROM public.bulk_download_item AS i
                  JOIN public.bulk_download_request AS q ON q.id = i.bulk_id
                 WHERE (i.job_id = v_job.id AND i.state IN ('active', 'needs_pick'))
                    OR (i.state = 'deferred' AND i.track_id = p_absorbed AND i.variant_key = v_job.variant_key)
                   FOR UPDATE OF i
            ), upd AS (
                UPDATE public.bulk_download_item AS i
                   SET state = 'cancelled', deferred_reason = NULL, resolved_at = pg_catalog.now()
                  FROM old
                 WHERE i.id = old.id
             RETURNING i.id
            )
            INSERT INTO public.catalog_merge_moved_row (merge_id, seq, table_name, user_id, row_key, before, action)
            SELECT p_merge_id,
                   v_seq + pg_catalog.row_number() OVER (ORDER BY old.id),
                   'bulk_download_item',
                   old.user_id,
                   pg_catalog.jsonb_build_object('id', old.id),
                   pg_catalog.jsonb_build_object('state', old.state, 'deferred_reason', old.deferred_reason),
                   'updated'
              FROM old JOIN upd ON upd.id = old.id;
            GET DIAGNOSTICS v_step_rows = ROW_COUNT;
            v_seq := v_seq + v_step_rows;
        END LOOP;

        -- El INSERT del paso 5 ocurre antes de saber si se toco algun job: aqui se fija lo que de verdad paso.
        UPDATE public.catalog_merge AS cm
           SET download_cancelled = v_download_cancelled
         WHERE cm.id = p_merge_id;
    EXCEPTION
        WHEN unique_violation OR foreign_key_violation OR check_violation OR not_null_violation THEN
            -- H8: sin DETAIL ni el mensaje original, que llevaria `Key (user_id, track_id)=(...)` o, en check y
            -- not_null, la fila entera (`Failing row contains (...)`).
            -- El nombre de la restriccion no es un valor y no filtra nada: va solo al log del servidor para que el
            -- operador distinga una deriva de esquema (p. ej. columna nueva NOT NULL) de un choque de datos. El
            -- mensaje que ve el usuario no cambia.
            GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
            RAISE LOG 'catalog_merge_tracks: integridad, constraint=%', v_constraint;
            RAISE EXCEPTION 'catalog_merge_tracks: conflicto de integridad (M24d H8)' USING ERRCODE = 'P0M23';
    END;

    RETURN QUERY SELECT p_merge_id, v_audio_outcome, v_download_cancelled;
END;
$body$
"""


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(_FUNCTION_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {_FUNCTION_SIGNATURE} FROM PUBLIC")
    op.execute(f'GRANT EXECUTE ON FUNCTION {_FUNCTION_SIGNATURE} TO "{app_role}"')


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_FUNCTION_SIGNATURE}")
