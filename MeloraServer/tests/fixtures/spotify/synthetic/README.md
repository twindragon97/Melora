# Fixtures sinteticas de Spotify (M20 S3)

NO son grabaciones. Las reales llegan con la pieza F0 y se anaden aparte.

Medido el 2026-10-28 (docs/research/spotify-import-2026-10.md sec. 6): `__NEXT_DATA__`, ruta de la
entidad y de la sesion, claves de la entidad y de las filas del embed, `playlistV2` y claves de primer
nivel de `itemV2.data`.

Supuesto: forma interna de `artists`/`albumOfTrack`/`trackDuration`/`ownerV2`, `contentRating`, la
forma de locales y episodios, la unidad de `duration` en el embed y el cuerpo de un hash caducado.
El token (`SYNTHETIC-TOKEN-NOT-REAL`) es falso.
