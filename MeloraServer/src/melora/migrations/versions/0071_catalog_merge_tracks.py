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

_FUNCTION_SIGNATURE = "public.catalog_merge_tracks(uuid, uuid, uuid, text, boolean)"

_FUNCTION_SQL = """
CREATE FUNCTION public.catalog_merge_tracks(
    p_merge_id uuid,
    p_absorbed uuid,
    p_survivor uuid,
    p_reason text,
    p_download_cancelled boolean
)
RETURNS TABLE (merge_id uuid, audio_outcome text)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
#variable_conflict use_column
DECLARE
    v_current_xid bigint;
    v_found_rows integer := 0;
    v_absorbed_merged uuid;
    v_survivor_merged uuid;
    v_survivor_artwork uuid;
    v_absorbed_artwork uuid;
    v_actor_user_id uuid;
    v_seq integer := 0;
    v_step_rows integer;
    v_row record;
    v_audio_outcome text := 'none';
BEGIN
    -- 1. Argumentos.
    IF p_merge_id IS NULL OR p_absorbed IS NULL OR p_survivor IS NULL OR p_download_cancelled IS NULL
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
             p_download_cancelled, pg_catalog.clock_timestamp());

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

        -- S2b-2: tablas privadas con colision de PK (track_like, lastfm_love_queue, lastfm_love_sent).
        -- S2c: tablas compartidas (album_track, mix_candidate_resolution).
        -- S2d: audio (track_recording, track_asset), calculo de `v_audio_outcome` y cancelacion del job de A.
    EXCEPTION
        WHEN unique_violation OR foreign_key_violation THEN
            -- H8: sin DETAIL ni el mensaje original, que llevaria `Key (user_id, track_id)=(...)`.
            RAISE EXCEPTION 'catalog_merge_tracks: conflicto de integridad (M24d H8)' USING ERRCODE = 'P0M23';
    END;

    RETURN QUERY SELECT p_merge_id, v_audio_outcome;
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
