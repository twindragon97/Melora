"""M24d S3a-1: esqueleto de `catalog_undo_merge` (deshacer la fusion de pistas).

Revision ID: 0072_catalog_undo_merge
Revises: 0071_catalog_merge_tracks

`docs/specifications/m24d-merge.md` 3.2 (bloque "Decidido antes de S3a"). Plantilla de 0071: propiedad de quien
migra (`melora_owner`), `SECURITY DEFINER`, `search_path = pg_catalog, pg_temp`, todo calificado, sin SQL dinamico,
`REVOKE ALL FROM PUBLIC` y `EXECUTE` solo a `melora_app`.

Esta pieza (S3a-1) cubre: argumentos, auditoria H2 (`catalog.track.merge_undone`), lectura y bloqueo ordenado de
las dos pistas, `P0M03` (ya deshecho), `P0M01` (`later_merge`, las dos ramas), red de seguridad de estado (`P0M10`),
la rama `track` del diario (cadenas comprimidas y caratula de B), cierre de `catalog_merge` y borrado del diario (H7).
Faltan, y se anaden **en esta misma migracion** mientras la entrega no este aprobada (rehaciendo la funcion con
`CREATE OR REPLACE`), S3a-2 (tablas privadas), S3b-1 (tablas compartidas) y S3b-2 (audio). Mientras tanto la funcion
**rompe a proposito** con `case_not_found` ante cualquier `table_name` sin rama: el `CASE` va sin `ELSE` porque el
diario se borra al final y una fila saltada se perderia en silencio.

Errores: P0M20 falta auditoria, P0M21 argumentos, P0M10 inexistente o estado incoherente, P0M03 ya deshecho,
P0M01 hay un merge posterior que depende de este, P0M23 integridad (sin DETAIL, H8). El bloqueo ocupado (55P03) lo
pone `lock_timeout` de la ruta y se propaga tal cual.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from melora.data.migrate import validate_role_name
from melora.platform.config import load_settings

revision: str = "0072_catalog_undo_merge"
down_revision: Union[str, None] = "0071_catalog_merge_tracks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SQLSTATE_BLOCKED_BY_LATER_MERGE = "P0M01"
SQLSTATE_AUDIO_CHANGED = "P0M02"
SQLSTATE_ALREADY_UNDONE = "P0M03"
SQLSTATE_STALE = "P0M10"
SQLSTATE_AUDIT_ENTRY_MISSING = "P0M20"
SQLSTATE_INVALID_ARGUMENTS = "P0M21"
SQLSTATE_INTEGRITY = "P0M23"

_FUNCTION_SIGNATURE = "public.catalog_undo_merge(uuid)"

_FUNCTION_SQL = """
CREATE FUNCTION public.catalog_undo_merge(p_merge_id uuid)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $body$
DECLARE
    v_current_xid bigint;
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

    -- 2. xid y auditoria H2. `pg_current_xact_id()` asigna el xid si aun no hay, asi que no hace falta bloquear antes.
    v_current_xid := pg_catalog.pg_current_xact_id()::pg_catalog.text::pg_catalog.int8;

    SELECT e.actor_user_id
      INTO v_actor_user_id
      FROM public.audit_event AS e
     CROSS JOIN LATERAL (
           SELECT ((e.xmin::pg_catalog.text::pg_catalog.int8 - (v_current_xid & 4294967295) + 2147483648)
                       % 4294967296 + 4294967296) % 4294967296 - 2147483648 AS delta
     ) AS d
     WHERE e.action = 'catalog.track.merge_undone'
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
        RAISE EXCEPTION 'catalog_undo_merge: falta la auditoria catalog.track.merge_undone de esta transaccion (M24d H2)'
            USING ERRCODE = 'P0M20';
    END IF;

    -- 3. Lectura sin bloqueo, solo para conocer las dos pistas.
    SELECT m.absorbed_id, m.survivor_id
      INTO v_absorbed_id, v_survivor_id
      FROM public.catalog_merge AS m
     WHERE m.id = p_merge_id AND m.kind = 'track';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'catalog_undo_merge: el merge no existe (M24d)' USING ERRCODE = 'P0M10';
    END IF;

    -- 4. Bloqueo de las dos pistas en orden de id (mismo orden global que catalog_merge_tracks, sin NOWAIT).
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
           AND later_merge.kind = 'track'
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
        RAISE EXCEPTION 'catalog_undo_merge: el estado de las pistas no coincide con el registro (M24d)'
            USING ERRCODE = 'P0M10';
    END IF;

    BEGIN
        -- 6. A sale del registro, no del diario.
        UPDATE public.track SET merged_into_id = NULL WHERE id = v_merge.absorbed_id;

        -- 7. Diario en orden inverso. CASE sin ELSE: una table_name sin rama levanta case_not_found (H1, sin EXECUTE).
        FOR v_row IN
            SELECT r.table_name, r.user_id, r.row_key, r.before, r.action
              FROM public.catalog_merge_moved_row AS r
             WHERE r.merge_id = p_merge_id
             ORDER BY r.seq DESC
        LOOP
            CASE v_row.table_name
                WHEN 'track' THEN
                    -- 0071 solo escribe 'updated' para track; otra action seria un defecto, no una fila a perder.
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
                            -- Sin condicion, a proposito y al reves que track_like: alli la fila de B llevaba el valor
                            -- de A y hay que ver si el usuario lo conservo; aqui la fila de B no se toco, el unico
                            -- efecto del merge fue borrar la de A y el inverso exacto es reinsertarla. La fila entera
                            -- vuelve por jsonb_populate_record, asi state y claimed_at vuelven juntos (CHECK) y una
                            -- columna nueva NOT NULL DEFAULT si rompe: populate_record suministra NULL explicito y el
                            -- DEFAULT no se aplica (23502, atrapado por el handler).
                            -- Solo si el vinculo es el MISMO que existia al fusionar (mismo principio que 4.1 con los
                            -- likes: lo que el usuario borro no resucita). Desvincular y la purga de instancia borran
                            -- la cola y el vinculo, y el diario sobrevive; si el usuario revincula, un love repuesto
                            -- podria salir a otra cuenta. No se filtra por status: un auth_error lo pone el sistema, la
                            -- cola sigue viva y el usuario no borro nada (love_enqueue.py: cualquier fila cuenta).
                            -- linked_at sirve para identificar el vinculo porque el unico INSERT no lo escribe (toma
                            -- el DEFAULT) y el unico UPDATE nunca lo toca: es inmutable por vinculo.
                            INSERT INTO public.lastfm_love_queue
                            SELECT r.*
                              FROM pg_catalog.jsonb_populate_record(NULL::public.lastfm_love_queue, v_row.before) AS r
                             WHERE v_row.user_id = (v_row.before ->> 'user_id')::pg_catalog.uuid
                               AND EXISTS (
                                   SELECT 1 FROM public.lastfm_link AS lk
                                    WHERE lk.user_id = v_row.user_id AND lk.linked_at <= v_merge.merged_at
                               )
                            ON CONFLICT (user_id, track_id) DO NOTHING;
                        ELSE
                            RAISE EXCEPTION 'catalog_undo_merge: action desconocida para lastfm_love_queue (%)', v_row.action;
                    END CASE;
                WHEN 'lastfm_love_sent' THEN
                    -- Misma logica que lastfm_love_queue (rama aparte para no usar SQL dinamico).
                    CASE v_row.action
                        WHEN 'updated' THEN
                            UPDATE public.lastfm_love_sent
                               SET track_id = v_merge.absorbed_id
                             WHERE user_id = v_row.user_id
                               AND track_id = v_merge.survivor_id;
                        WHEN 'deleted' THEN
                            -- El merge solo borro la fila de A y B no se toco; solo si el vinculo es el mismo que
                            -- existia al fusionar, sin mirar status (ver lastfm_love_queue: lo borrado por desvincular
                            -- o purgar no resucita, y un auth_error del sistema no bloquea la reposicion).
                            INSERT INTO public.lastfm_love_sent
                            SELECT r.*
                              FROM pg_catalog.jsonb_populate_record(NULL::public.lastfm_love_sent, v_row.before) AS r
                             WHERE v_row.user_id = (v_row.before ->> 'user_id')::pg_catalog.uuid
                               AND EXISTS (
                                   SELECT 1 FROM public.lastfm_link AS lk
                                    WHERE lk.user_id = v_row.user_id AND lk.linked_at <= v_merge.merged_at
                               )
                            ON CONFLICT (user_id, track_id) DO NOTHING;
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
                -- todas las tablas que 0071 escribe; las dos sin efecto (acquisition_job, bulk_download_item) son
                -- WHEN vacios, no ausencias.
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


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_FUNCTION_SIGNATURE}")
