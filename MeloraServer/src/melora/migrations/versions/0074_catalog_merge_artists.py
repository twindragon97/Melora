"""M24d S11a-1: esqueleto de `catalog_merge_artists` (fusion de artistas duplicados).

Revision ID: 0074_catalog_merge_artists
Revises: 0073_artist_merged_into

`docs/specifications/m24d-merge.md`. Misma plantilla que 0071 (pistas): propiedad de quien migra, `SECURITY DEFINER`,
`search_path = pg_catalog, pg_temp`, todo calificado, sin SQL dinamico, `REVOKE ALL FROM PUBLIC` y `EXECUTE` solo a
la app. No hace falta ningun `ALTER`: `_MERGE_KINDS` ya incluye `artist` y 0073 recreo
`ck_catalog_merge_moved_row_table` con `artist` (la tupla de 0070 es la version historica).

Esta pieza cubre: argumentos, bloqueo ordenado de los dos artistas, H2, *stale* bajo bloqueo, rechazo por MBID,
fila de `catalog_merge`, compresion de cadenas, `artist.merged_into_id` y caratula. Las tablas que referencian
artistas (`artist_provider_ref`, `track_artist`, `album`, `followed_artist`...) se anaden **en esta misma migracion**
en S11a-2 y S11a-3 mientras no este aprobada.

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
- Cuando S11a-2 mueva `artist_provider_ref` con `UPDATE`, solo funcionara por ser `SECURITY DEFINER`: nadie tiene
  ese grant (0030).
- `artist` no es tabla privada: sus filas de diario llevan `user_id = NULL`. `audio_outcome = 'none'` y
  `download_cancelled = false` (NOT NULL que en artistas no significan nada).
- Auditoria exigida por H2: `catalog.artist.merged` con `resource_type = 'artist'`; el resto del predicado (xmin,
  `pg_xact_status`, `actor_kind`, `actor_session_id`) es literal de 0071.
- Salida: `RETURNS TABLE (merge_id uuid)`. En artistas no hay audio ni descargas, asi que `audio_outcome` y
  `download_cancelled` (que 0071 devuelve) no aportan nada.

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

    -- El FOR UPDATE ha asignado el xid principal.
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
                pg_catalog.jsonb_build_object('artwork_id', NULL),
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


def upgrade() -> None:
    app_role = validate_role_name(load_settings().db_app.user)
    op.execute(_FUNCTION_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {_FUNCTION_SIGNATURE} FROM PUBLIC")
    op.execute(f'GRANT EXECUTE ON FUNCTION {_FUNCTION_SIGNATURE} TO "{app_role}"')


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_FUNCTION_SIGNATURE}")
