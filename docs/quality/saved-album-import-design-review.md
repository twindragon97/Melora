# Revisión de diseño: `saved-album-import.md` (D-257)

Fecha: 2026-10-27. Revisor: `code-reviewer` (read-only). Objeto: `docs/specifications/saved-album-import.md`
en `81ab8ee7`, contrastado con el código de `MeloraServer/src/melora/`.

**Veredicto: PASS con cambios.** Los 14 hallazgos y las notas de piezas se aplican como texto vinculante
de la especificación (misma fecha).

## Hallazgos

| # | hallazgo | evidencia | se aplica en |
|---|---|---|---|
| 1 | Usar `fetch_album` para importar **y** refrescar: ya llama a `_with_audio_versions`, que cambia OMV por ATV si hay `audio_playlist_id`. «Sólo videoclip» = «sin ATV tras la sustitución». | `interfaces/http/external_search.py:228-265` | §1.3 |
| 2 | `fetch_album` devuelve `UNAVAILABLE` tanto para «no existe» como para `ProviderError`. Hace falta un estado `NOT_FOUND` distinto en `FetchedAlbum`; lo destructivo (marcarlo todo, copia mínima) sólo con `NOT_FOUND`. Con error de proveedor: sin cambios, reserva soltada, nada borrado. | `external_search.py:240-245` | §1.3, §3.3, §6, pieza S0 |
| 3 | `_with_audio_versions` se traga el `ProviderError` y devuelve los ids OMV. Proveedor y `fetch_album` deben decir si la sustitución funcionó. Si falló y hay OMV, el refresco aplica sólo metadatos (o nada) y suelta la reserva. Caso nuevo en T3. | `external_search.py:228-265` | §1.3, §3.3, S0, T3 |
| 4 | «Download all» vuelve a pedir el álbum y mapea por `video_id`: una posición OMV copiada no tiene grabación ⇒ `ExternalBulkTrack` ⇒ rechazo permanente (`VideoNotAudioError`). Requisito: con copia, los `source_arguments` del lote construyen la instantánea desde `album_track` (`track_id` del catálogo, sin proveedor). Pieza propia. Es lo que hace cumplir D-257.8 y D-257.2 en el lote. | `routes/bulk_downloads.py:186-203`, `acquisition/bulk_service.py:140,588-598`, `acquisition/bulk_drainer.py:106-112` | §2, §3.2, pieza S4c |
| 5 | Recently played toma la carátula del álbum externo de `saved_external_album`, y el janitor lee la tabla vieja. Pieza que resuelva por `album_provider_ref` (`album.artwork_id` o `V(ALBUM)`). Ambos ficheros son requisito para borrar la tabla en 0041. | `routes/recently_played.py:212-232`, `media/artwork_janitor.py:89` | §6.3, pieza S4b |
| 6 | El mecanismo del riesgo de S2 es otro: al topar con un `video_id` ocupado, el matching captura `VideoIdTakenByOtherTrackError` en SAVEPOINT, excluye el id y vuelve a decidir; tras dos choques pregunta al usuario. Nunca rompe por `UNIQUE`, pero **no** reutiliza la otra pista: queda una pista canónica duplicada hasta una fusión (M24). Se acepta y va a mejoras. Con el hallazgo 1 pasa a ser raro. | `matching/service.py:446-493,718` | §1.3 |
| 7 | El cupo del `ExternalSearchService` es por usuario. El refresco necesita **su propio limitador global** (o clave de sistema), nunca el cupo de un usuario. Documentar si es por proceso. | `external_search.py:235` | §3.3, §5 |
| 8 | Dos importaciones de álbumes distintos que comparten una ATV nueva no deben chocar con `UNIQUE(video_id)` de `track_recording`: `ON CONFLICT (video_id) DO NOTHING RETURNING` por grabación y releer la ganadora. Caso concurrente de álbumes distintos en T1. | `catalog/search_result_materialization.py:72-76,196-200` | §1.3, T1 |
| 9 | Hasta completar la conversión, `DELETE` borra también la fila `saved_external_album` del usuario, y `GET` / Library siguen mostrando las no convertidas. | `routes/external_library.py:427-500` | §2 |
| 10 | Vallado del refresco: la transacción de aplicar comprueba que la reserva sigue siendo suya (`UPDATE … WHERE refresh_claimed_until = :mine` o `SELECT … FOR UPDATE` sobre la fila de la ref). | — | §3.3 |
| 11 | Quitar la frase del CHECK de `audit_event.action`: no tiene; es texto libre por diseño. | — | §1.1 |
| 12 | Cabecera: con copia, `external.status = "ok"`. La copia guarda sólo el artista principal: se acepta y se documenta. | — | §3.2 |
| 13 | Auditoría de la conversión: actor sistema con el usuario como sujeto (no hay sesión al arrancar); no cuenta para el tope diario. | — | §6 |
| 14 | S7 corre en el worker y necesita sus permisos para el rol del worker. | — | §3.4, S7 |

## Notas sobre las piezas

- Partir S4: S4a `external_pages`; S4b `library.py` + `recently_played.py`; S4c instantánea del lote desde la copia.
- Pieza pequeña **antes** de S2/S5: estado `NOT_FOUND` en `FetchedAlbum` y bandera de sustitución (S0).
- C1 depende de S4b; C2 de S4a/S5; C3 de S3.
- S3 incluye el `DELETE` heredado (hallazgo 9).
- La importación rellena `album.title_normalized`, `normalizer_version` y `created_at`.
