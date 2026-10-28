# Vista única de álbum (D-262..D-264) · Revisión y auditoría

Pasadas de sólo lectura sobre `git diff 790f6417..e728abbc`, hechas el 2026-10-28 en paralelo. Las transcribe el
orquestador; el estado de cada hallazgo se actualiza al cerrarlo.

| Pasada | Alcance | Veredicto |
|---|---|---|
| Revisión servidor | `routes/albums.py`, `external_pages`, `catalog`, `app`, pruebas | PASS con cambios |
| Revisión cliente | `AlbumScreen`, `AlbumPage`, rutas, providers, C-D1/C-D2 | PASS con cambios |
| Cobertura de pruebas | lo borrado y portado en `MeloraClient/test` | BLOCK (3 perdidas, 1 debilitada, 2 por decidir) |
| Auditoría | entrada `ref`, authZ, aislamiento, proveedor, cliente | PASS, sin altos ni medios |

## Hallazgos que se arreglan antes del paquete de prueba

| Id | Origen | Hallazgo | Estado |
|---|---|---|---|
| S-1 | Rev. servidor | El log de acceso deja en claro `/api/v1/albums/ytm:…` (la ruta retirada se tapaba) | Arreglado `90cdba8` |
| S-2 | Rev. servidor | Página viva fallida: un álbum guardado sale «no guardado» y se pierde el refresco | Arreglado (S-2) |
| S-4 | Rev. servidor | `album.album_id` nulo con copia `fetched_at` NULL servida en vivo | Arreglado (S-2) |
| S-5 | Rev. servidor | Conexión de más por GET | Arreglado (S-2) |
| S-3 | Rev. servidor | La página viva fallida no lleva `version` ni `download_summary` | Anotado en la spec §2.3 |
| S-6 | Rev. servidor | Docstrings con la ruta vieja | Arreglado `90cdba8` |
| C-1 / Cob-4 | Rev. cliente + Cob. | Un lookup o una relectura de página en vuelo antes de Download borra el resultado aplicado | Arreglado `2c9d63c` |
| C-2 | Rev. cliente | Los contadores de un álbum con filas vivas se congelan en la foto de la página | Arreglado `2c9d63c` |
| C-3 | Rev. cliente | Volver a un álbum vivo relee YouTube Music y un fallo sustituye la página ya vista | Arreglado `dd58eac` |
| C-L1 | Rev. cliente | La cabecera no valida `ytm:` ⇒ `browse_id` y UUID ⇒ `album_id` (crash con `!`) | Arreglado `dd58eac` |
| Cob-1..3 | Cob. | Sin prueba: `track.assetId` desde la fila, duración medida que gana a la del catálogo, y su respaldo | Repuestas (cobertura) |
| Cob-6 | Cob. | Aislamiento: el fallo tardío de A no deja error en la pantalla de B | Repuesta (cobertura) |

## Decisiones

- **Cob-5, `retry_after` en la página de álbum:** no se repone. En `790f6417` nada del cliente consumía
  `AlbumDetailFailure.retryAfter`, así que no se pierde nada visible; la página muestra `rate_limited` con reintento.
- **C-L2/C-L3, desviaciones de la spec §4:** el despacho por tipo de ref queda en la pantalla y no en un
  `PlaybackContext.album(ref, title)`, y el guardado sigue con los dos mapas. Comportamiento igual; la spec §4.1 ya lo
  permitía para el guardado.

## Bajos, a `improvements.md`

Presupuesto de refresco global agotable por un solo usuario (Aud., anterior a este cambio); bucle teórico de
canónicas alternas (C-L4).

## Pasadas sobre los arreglos

| Pasada | Alcance | Veredicto |
|---|---|---|
| Re-revisión (y seguridad) | `e728abbc..b595b22` | PASS con cambios: M-1 (página de A visible a B), L-2, L-3, I-1 |
| Tercera | `c10aca2`, `256565f` | PASS con cambios: LOW-1 (lectura de B que lanza), LOW-2 |
| Cuarta | `108ddbc` | PASS |

Cerrados: L-3 `c10aca2`; M-1, L-2, I-1 `256565f`; LOW-1, LOW-2 y la comprobación del solicitante en
`_readAlbumPage` `108ddbc`. Decisión: una relectura fallida que conserva la página vieja no deja aviso (L-1),
como Spotify sin conexión; queda en `improvements.md`.
