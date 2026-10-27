# ADR-0031 — Identidad de un álbum y vista única de álbum

- Estado: **Aceptada**, 2026-10-27 (D-263 elige la opción A; D-264 aprueba la especificación).
- Pieza: D-0 de `docs/specifications/unified-album-view.md` (§5, §7). Sólo documento; va antes de S-A1.
- Fuente: la especificación aprobada, §0-§5 y §7 «Entrega». Investigación: `docs/research/unified-album-view.md`.
  Decisiones: D-261..D-264 en `docs/discovery/open-questions.md`.

## Contexto

Hoy el cliente tiene dos pantallas de álbum (`CatalogAlbumScreen` sobre `GET /api/v1/albums/{id}` y
`ExternalAlbumScreen` sobre `GET /api/v1/external/albums/{browse_id}`), y D-261 parcheó la diferencia
redirigiendo las copias a la externa. El owner pidió una sola página que el servidor rellene «de manera
inteligente» (D-262): copia guardada, álbum sólo del servidor o YouTube Music en vivo. No hay esquema nuevo, pero
se fija el contrato de identidad de un álbum y se rompe una ruta existente, de ahí este ADR (§5).

## Decisión

1. **Fuente viva: YouTube Music, nunca YouTube a secas** (§0). Proveedor `youtube_music`, browse ids `MPREb_…`.
   La búsqueda de vídeos y yt-dlp siguen siendo sólo adquisición de audio. Todo nombre nuevo usa `ytm`, nunca `yt`.
2. **Referencia de álbum (`ref`)**: un único segmento de ruta, igual en cliente y servidor (§1.1):
   UUID desnudo (`album.id`) o `ytm:` + browse id, con regex `^ytm:MPREb_[A-Za-z0-9_-]{1,32}$`. Cualquier otra
   cosa ⇒ 404 `album.invalid_ref` sin tocar proveedor ni base de datos. Prefijo explícito, no detección por
   formato, para dejar sitio a otro proveedor sin ambigüedad.
3. **Canónica** (§1.2): **`ytm:{browse_id}` siempre que el álbum tenga fila en `album_provider_ref`; si no, el
   UUID.** La copia es una caché de YouTube Music, no una identidad propia; la identidad que el usuario guardó no
   cambia aunque cambie lo que se sirve (*relinking* de Spotify). Es estable al guardar y coincide con lo que ya
   usa el servidor (`track_list` `external_album` en copias, `recently_played._album_key`). Se aparta a propósito
   de «UUID si existe copia» de la investigación. `album_provider_ref` no se borra nunca: un `ytm:` es alias
   permanente.
4. **Endpoint único `GET /api/v1/albums/{ref}`** (§2), con este orden de resolución:
   1. parsear `ref`; inválida ⇒ 404 `album.invalid_ref`;
   2. UUID inexistente ⇒ 404 `album.not_found`; UUID con fila en `album_provider_ref` ⇒ paso 3 con su browse id;
      sin ella ⇒ álbum del servidor, `source = "catalog"`;
   3. `ytm:` con copia ⇒ la copia con **cero llamadas al proveedor** (D257 §3.2), `source = "copy"`
      (`"youtube_music"` sólo en el caso `fetched_at` NULL);
   4. `ytm:` sin copia ⇒ YouTube Music en vivo, `source = "youtube_music"`.

   La respuesta lleva siempre `source`, `album.canonical_ref`, `track_list` derivado de la canónica,
   `download_summary` y `available_actions` calculados por el servidor, y una sola lista `items` (§2.3, §2.4).
   El cliente reemplaza la ruta una vez si la canónica difiere de la pedida (§4.2).
5. **Ruptura aceptada**: la ruta `GET /api/v1/albums/{id}` cambia de forma de respuesta (un UUID es un `ref`
   válido), y **`GET /api/v1/external/albums/{browse_id}` se retira** en la misma entrega (S-B1): un envoltorio
   tendría que devolver la forma vieja, que es lo que se retira. Escrituras y lotes no cambian (§3).
6. **Abrir un álbum nunca escribe en el catálogo compartido** (D-263). Sólo guardar crea la copia, como hoy.
7. **Sin migración de datos** (§5): escuchas, lotes, `track_list.kind` y Recently played conservan sus claves
   `album`/`external_album`; no hay 0041 y 0040 queda intacta.
8. **Restricción de entrega** (§7): la forma nueva no es aditiva y el cliente instalado elige el tipo de fila por
   la clave `track`, así que **`api` + `worker` no se reconstruyen hasta que el cliente nuevo esté listo**. El humo
   intermedio va contra la batería; el paquete de prueba dice instalar primero el cliente y luego reiniciar el
   servidor.

## Alternativas descartadas

- **B — UUID local para todo, materializando una fila al visitar** (patrón Navidrome/Jellyfin). Un solo tipo de
  id, pero una lectura provoca una escritura en el catálogo compartido, cada álbum hojeado deja una fila
  «esqueleto», y crear filas por visitas de un usuario roza la invariante de no exponer actividad privada.
  Precedente: Plex + TIDAL fusionó álbumes remotos como marcadores y heredó duplicados, huecos y restos al acabar
  la integración. Spotify tiene un único id porque él es el catálogo; Melora no.
- **C — Dos endpoints, una pantalla, fachada en el cliente.** El cambio más pequeño, pero la elección de fuente
  la hace el cliente: cada regla nueva habría que repetirla en ambos lados, y no cumple el «rellenado por el
  servidor» de D-262.

## Consecuencias

- Se adopta el patrón de AIP-122 (acepta alias, responde con el canónico) y las relaciones catálogo/biblioteca
  de Apple Music: el cliente sigue viendo dos formas de `ref`, pero reparte sólo por tipo de ref; la decisión de
  fuente es del servidor.
- Las pruebas que leen el cuerpo de `/albums/{id}` y de `external_pages` se ponen en rojo a propósito y se
  reparan en piezas aparte (§7: S-A2, T-A2, T-B).
- El cliente borra `CatalogAlbumScreen`, `ExternalAlbumScreen`, las rutas `/catalog/album/:id` y
  `/external/album/:id` y la redirección D-261, y unifica el parser de filas (riesgo de discriminador, §2.4).
- Caso teórico aceptado: un álbum sólo del servidor que más tarde quedara enlazado pasaría a canónica `ytm:`
  sin aviso; hoy ningún camino lo enlaza.

## Disparadores de revisión

- Un segundo proveedor de álbumes (nuevo prefijo de `ref`).
- Aparece un camino que enlace un álbum existente a YouTube Music, o se permite borrar de `album_provider_ref`.
- Se decide mostrar pistas que la copia no tiene frente a YouTube Music (D-264, P2), o marcar álbumes retirados
  enteros (P1, `improvements.md` §31).
