# Álbumes guardados (D-257/D-258/D-259) · Revisión y auditoría del código

Pasadas de sólo lectura sobre `git diff c2eeada..5d43dee` (26 commits, 101 ficheros), hechas el 2026-10-27 en
paralelo. Las transcribe el orquestador; el estado de cada hallazgo se actualiza al cerrarlo.

| Pasada | Alcance | Veredicto |
|---|---|---|
| Revisión A | 0040, importador, servicio de guardar, ruta PUT/DELETE, `NOT_FOUND`, auditoría | PASS con cambios |
| Revisión B | página desde la copia, Library, Recently played, «Download all» | PASS con cambios |
| Revisión C | refresco (plan, aplicar, orquestador), conversión, arranque, ajustes | PASS con cambios |
| Revisión D | cliente Flutter (C1, C2, C3) | **FAIL** (2 bloqueantes) |
| Auditoría | todo el diff; condiciones A1–A8 del diseño | PASS con condiciones; A1–A8 cumplidas |

## Hallazgos que se arreglan antes del paquete de prueba

| Id | Origen | Hallazgo | Estado |
|---|---|---|---|
| D-B1 | Rev. D | La marca «No longer available» y la retirada de Download se pierden al sustituir la fila por la de `track-rows/lookup` | Arreglado `fde4aa0` |
| D-B2 | Rev. D | «Download all» se ofrece cuando lo único que falta son pistas retiradas | En curso |
| B-SF1 | Rev. B | El `download_summary` de la página desde la copia cuenta como faltantes las retiradas sin audio | Pendiente (servidor) |
| D-S1 | Rev. D | Los atajos de Home en escritorio abren la página del catálogo de una copia | Pendiente |
| A-SF1 | Rev. A | El tope diario se comprueba aunque la copia la haya creado otro mientras tanto (`external_album_save.py:120-125`) | Pendiente |
| A-L3 / Aud. L2 | Rev. A + Aud. | El proveedor y la carátula se gastan antes de comprobar el tope | Pendiente (precomprobación sin bloqueo) |
| A-L5 | Rev. A | Un PUT no borra la fila heredada del usuario | Pendiente |
| A-SF2 | Rev. A | `album_import` copia el procedimiento de alta de pista de `search_result_materialization` usando nombres privados | Pendiente (función pública compartida) |
| C-SF1 | Rev. C | Una pista nueva que resuelve a la `track_id` de una fila sin `provider_video_id` choca con la PK y el refresco falla en bucle | Pendiente |
| C-SF2 / Aud. A4 | Rev. C + Aud. | La unidad del presupuesto es una lectura de álbum, que pueden ser 2 llamadas | Se documenta (spec §3.3 y docstring) |
| Aud. ML1 + C-L3 | Aud. + Rev. C | Las omisiones deterministas esperan sólo 15 min y pueden agotar el presupuesto; la conversión comparte presupuesto y se apaga con 0 | Pendiente (24 h y presupuesto propio) |
| Aud. L3 | Aud. | 0040 concede `UPDATE (provider_video_id)` y `UPDATE (last_failure_refresh_at)` sin uso; `put_external_save` muerto con `INSERT` aún concedido | Pendiente (0040 aún no está aplicada en la base del owner) |

## Decisiones

- **Aud. L4 → D-260**: «Download all» desde la copia no gasta el límite de resultados de búsqueda. El owner lo deja así.

## Bajos, a `improvements.md` §31

A-L4 (posible interbloqueo entre importaciones con ATV compartidas), A-L6 (pequeñas duplicaciones), A-L7 (403 nuevo
para quien no tiene `downloads.request`), A-L8 (`_is_http_not_found` depende del texto de ytmusicapi), B-L1 a B-L4,
C-L1, C-L2, C-L4 a C-L8, D-L1 a D-L6. Detalle en `improvements.md` §31.4.
