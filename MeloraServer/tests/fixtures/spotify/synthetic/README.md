# Fixtures sinteticas de Spotify (M20 S3)

NO son grabaciones. Las reales llegan con la pieza F0 y se anaden aparte.

Medido el 2026-10-28 (docs/research/spotify-import-2026-10.md sec. 6): `__NEXT_DATA__`, ruta de la
entidad y de la sesion, claves de la entidad y de las filas del embed, `playlistV2` y claves de primer
nivel de `itemV2.data`.

Supuesto: forma interna de `artists`/`albumOfTrack`/`trackDuration`/`ownerV2`, `contentRating`, la
forma de locales y episodios, la unidad de `duration` en el embed y el cuerpo de un hash caducado.
El token (`SYNTHETIC-TOKEN-NOT-REAL`) es falso.

## embed_album.html (M20 S7)

TODO ES SUPUESTO: la sonda solo midio playlists. Se supone que el embed de album usa la misma ruta de
entidad (`props.pageProps.state.data.entity`), con `type: "album"`, `name`/`title`, los artistas en
`subtitle` separados por comas (o en `authors[].name`, que el proveedor prefiere si esta) y `trackList`.
Un cambio de forma (sin `__NEXT_DATA__`, sin entidad, sin `trackList`, `name` no textual, `type`
distinto de `album`) falla con `embed_shape_changed`/`provider_changed`. Se sustituira por la
grabacion real de F0.

## embed_track.html (M20 S8)

TODO ES SUPUESTO: la sonda solo midio playlists. Se supone que el embed de pista usa la misma ruta de
entidad que el de album, con `type: "track"`, `uri` (`spotify:track:<id>`), `name`/`title`, los artistas
en `artists[].name` (o en `subtitle` separados por comas), `duration` en ms e `isExplicit`; sin
`trackList`. Un cambio de forma (sin `__NEXT_DATA__`, sin entidad, `type` distinto de `track`, `uri` que
no es el pedido o con otro formato, `name` no textual, sin artistas ni `subtitle`) falla con
`embed_shape_changed`/`provider_changed`. Se sustituira por la grabacion real de F0.

## Actualización F0 (2026-10-29): qué pasó de supuesto a medido

Las grabaciones reales están en `tests/fixtures/spotify/` (y `tests/unit/test_spotify_import_recorded.py`).
Con ellas pasan de SUPUESTO a MEDIDO: álbum (artista en `subtitle`, sin `authors`, `trackList` presente),
canción (`artists[].name`, `duration` en ms) y las formas de página de research §6 (`artists.items[].profile.name`,
`albumOfTrack.name`, `trackDuration.totalMilliseconds`, `contentRating.label`). Los ficheros de este
directorio siguen siendo sintéticos y cubren lo que las grabaciones no tienen: locales, episodios, hash
caducado y errores. **Locales y episodios siguen sin medir** (ninguna playlist grabada los tenía).
