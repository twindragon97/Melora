# M27 · Revisión y auditoría de F25, F26 y F27 (D-255)

Pasadas combinadas de revisión y seguridad, de sólo lectura, hechas el 2026-10-27. Las transcribe el orquestador.

| Pieza | Commit | Veredicto | Hallazgos | Estado |
|---|---|---|---|---|
| F25: el álbum prefiere la portada de audio oficial | `358bc44` | PASS | Un álbum podía quedarse sin portada hasta el siguiente arranque. Faltaba probar la cláusula `EXISTS track_recording` | Arreglado en F26 |
| F26: rellenar sin esperar al arranque | `df3b398` | PASS | `allow_video` liberaba todas las ATV del álbum, no sólo la que falló (iba contra D-255). Había dos versiones de la misma regla. La subconsulta recorría todo el catálogo | Arreglado en F27 |
| F27: una sola regla | `8f69e32` | PASS | R1: con dos ATV sin imagen, el álbum espera al arranque | Aceptado; anotado en `improvements.md` §30.18 |

En las tres pasadas, la seguridad sale limpia: sólo hay parámetros ligados y datos del catálogo, sin datos por
usuario ni permisos nuevos.
