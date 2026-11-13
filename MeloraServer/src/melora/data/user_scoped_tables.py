"""Registro único de tablas por usuario (ADR-0004 §7, D-86).

Toda tabla de datos por usuario lleva `user_id` (directo o por cadena de
propiedad) y se declara aquí. Tres consumidores lo usan: la prueba de
aislamiento de D-03, la prueba de borrado de D-24 y el paso de verificación
de la reconciliación de restauración (M25). Una tabla con una columna
`user_id` que no esté en este registro debe hacer fallar la build: es
exactamente lo que comprueba
`tests/integration/test_user_scoped_tables_registry.py` contra un esquema
real.

`app_user` **no** entra: es la tabla de identidad, no una tabla *de* un
usuario (igual que `user_tombstone`, que tampoco tiene `user_id`, ADR-0004
§7).

`refresh_token` (M4 §2.2) **tampoco** entra, y no es un olvido: su criterio
de pertenencia es `session_id`, no `user_id` -- no tiene columna `user_id`
en absoluto, ni siquiera indirecta, porque el borrado de un usuario ya le
llega por la cascada `app_user -> session -> refresh_token`
(`ON DELETE CASCADE` en las dos relaciones). El registro de este módulo
declara columnas `user_id` (directas o por cadena de propiedad); una tabla
sin ninguna no tiene nada que declarar aquí.

`CASCADE_DELETED_USER_TABLES` (más abajo) recoge el caso intermedio: tablas que sí tienen
columna `user_id` pero que no se registran aquí porque registrarlas exigiría privilegios a
`melora_app` que ADR-0043 le niega. Los dos conjuntos son disjuntos y su unión es el conjunto
de todas las columnas `user_id` del esquema.
"""

from __future__ import annotations

# Tabla -> columna que referencia al usuario propietario. M3 solo tiene
# referencia directa; una tabla que solo llegue a `user_id` por cadena de
# propiedad (join a través de otra tabla) documentaría aquí esa cadena el
# día que exista, en vez de una columna.
USER_SCOPED_TABLES: dict[str, str] = {
    "session": "user_id",
    # M5 §2.2: las excepciones de permisos de un usuario son datos **suyos**.
    # Sí entran aquí, a diferencia de `refresh_token`: tienen columna
    # `user_id` directa, y al borrar un usuario deben irse con él -- una
    # concesión huérfana sería un privilegio sin dueño.
    "user_permission_grant": "user_id",
    # M13. **Aquí y sólo aquí vive la atribución de una descarga** (D-45): qué
    # usuario pidió qué. El job es de la instancia y es compartido; esta fila
    # es lo único que dice quién espera, y por eso es dato privado del usuario
    # (D-34, D-46) y se va con él al borrarlo (D-24).
    #
    # El `acquisition_job` **no** entra, y la distinción es la que sostiene
    # D-03: el job es un objeto compartido sin dueño, y borrar un usuario no
    # puede llevarse por delante una descarga que otros también pidieron. Lo
    # que se borra es su relación con ella; si no queda ninguna, la
    # reconciliación de ADR-0005 §9 cancela el job.
    "job_requester": "user_id",
    # M15 S1 (ADR-0028 §2.1): el cobro de equidad y la pausa propia de un usuario.
    "user_scheduler_state": "user_id",
    # M7 S19 (D-148): el texto que un usuario buscó es dato privado suyo.
    "recent_search": "user_id",
    # M8 S1 (D-163): lo que un usuario escuchó es dato privado suyo.
    "listen": "user_id",
    # M9 S1 (D-175): las playlists son datos del usuario. `playlist_item` no entra:
    # no tiene `user_id`, le llega por la cascada `app_user -> playlist -> playlist_item`.
    "playlist": "user_id",
    # M20 S1 (ADR-0032 §4): el trabajo de importar una playlist de Spotify es del usuario.
    "playlist_import": "user_id",
    # M10 S1 (ADR-0024): lo que un usuario guardó es dato privado suyo.
    "track_like": "user_id",
    "saved_album": "user_id",
    "followed_artist": "user_id",
    # M10 S14 (ADR-0024 §9): los artistas externos que un usuario sigue son dato privado suyo.
    "followed_external_artist": "user_id",
    # M14 S1 (m14-download-all §2): lo que un usuario pidió descargar en bloque es
    # atribución privada suya. `bulk_download_item` no entra: no tiene `user_id`,
    # le llega por la cascada `app_user -> bulk_download_request -> item`.
    "bulk_download_request": "user_id",
    # M19 S1a (ADR-0027 §2): el contador de versión de las descargas de un usuario.
    "user_download_version": "user_id",
    # M21 S3 (ADR-0033 punto 4): el vínculo con Last.fm y la vinculación en curso son
    # del usuario. Llevan su `sk` y su token cifrados: borrar al usuario los borra.
    "lastfm_link": "user_id",
    "lastfm_link_pending": "user_id",
    # M22 S3 (ADR-0034 puntos 3 y 7): lo que se entrega a Last.fm es del usuario.
    # `lastfm_instance_state` no entra: es de la instancia.
    "scrobble_outbox": "user_id",
    "lastfm_love_queue": "user_id",
    "lastfm_love_sent": "user_id",
    # M23a S1 (m23a-signals §4): lo que se lee de Last.fm sobre un usuario, su estado de
    # lectura, su preparación y su interruptor son suyos. La caché compartida
    # (`lastfm_artist_cache`, `lastfm_similar_artist`, `lastfm_artist_tag`,
    # `lastfm_cache_usage`) no tiene `user_id` y no entra.
    "personalization_signal": "user_id",
    "lastfm_signal_sync": "user_id",
    "personalization_readiness": "user_id",
    "personalization_settings": "user_id",
    # M23b S1 (m23b-generation §6): los mixes, su estado de generación y lo que se
    # recomienda en Inicio son del usuario. `mix_item` no tiene `user_id` (cuelga de
    # `mix`); `recommendation_item` sí. La caché compartida, las duraciones, la memoria
    # de candidatos y el presupuesto de YouTube Music no entran.
    "mix": "user_id",
    "mix_generation_state": "user_id",
    "recommendation_set": "user_id",
    "recommendation_item": "user_id",
    # M22b S1 (m22b-loved-sync §3): lo que un usuario tiene como «loved» en Last.fm y el estado
    # de su sincronización son suyos.
    "lastfm_loved_item": "user_id",
    "lastfm_loved_sync": "user_id",
    # M24a-1b S3 (m24a-users §2.2): la foto de perfil de un usuario es suya; el fichero vive
    # en disco y lo barre S4.
    "user_avatar": "user_id",
    # M24a-4 S1a (ADR-0039 §3): los resets emitidos sobre un usuario son suyos; los que emitió
    # se van por la cascada de `created_by_user_id`.
    "credential_reset": "user_id",
}

# Tablas con columna `user_id` que **no** entran en `USER_SCOPED_TABLES` porque su borrado llega
# por la cascada de la FK hacia `app_user` (`ON DELETE CASCADE`) y no por `_delete_private_state`.
#
# `catalog_merge_moved_row` (M24d, 0070, ADR-0043) es el diario de deshacer un merge: guarda
# filas privadas de **varias** cuentas y `melora_app` tiene cero privilegios sobre ella (sólo la
# tocan funciones `SECURITY DEFINER`). Registrarla en `USER_SCOPED_TABLES` obligaría a darle a
# `melora_app` DELETE y `SELECT (user_id)` (PostgreSQL exige SELECT sobre la columna que lee el
# WHERE), y con eso podría contar filas por cuenta: rompe ADR-0043 y D-363.
#
# Los dos conjuntos son disjuntos y juntos cubren todas las columnas `user_id` del esquema;
# `tests/integration/test_user_scoped_tables_registry.py` lo comprueba, y comprueba además que
# cada tabla exenta tiene de verdad la FK en cascada desde esa columna hacia `app_user`.
CASCADE_DELETED_USER_TABLES: dict[str, str] = {
    "catalog_merge_moved_row": "user_id",
}
