# M27 · Revisión y auditoría de F16, F17 y F18

Revisión y auditoría de sólo lectura, hechas el 2026-10-27. Las transcribe el orquestador.

## F16 y F17 (`2b6f8016..f1cc2293`)

**Revisión: PASS. Auditoría: PASS.**

- **F16.** La página externa de artista carga las carátulas de `on_your_server` en la única carga de la
  página, igual que la página de artista del catálogo. Sólo resuelve ids visibles.
- **F17.** La tarjeta de álbum externo de «Recently played» se resuelve por usuario: primero la fila guardada
  del propio usuario, después la última pista escuchada. Nunca se acuña un V a partir del `browse_id`.
- **Bajas:**
  - la pista escuchada se pasa también cuando la fila guardada ya resuelve, lo que causa una deriva de
    `touch` y del interés;
  - falta una prueba de «gana la pista más reciente»;
  - falta una prueba del 503;
  - `_album_summaries` está duplicado.

  La auditoría añade una nota informativa: la pista de reserva no vuelve a comprobar si sigue visible.
- **Huecos del mismo tipo que encontró la revisión:**
  - las filas del catálogo de la página externa de álbum, de `top_tracks` de la página externa de artista y
    de la página de género. Se arreglan en F19;
  - `POST /catalog/track-rows/lookup`. Se arregla en F20.

## F18 (`9927a90`, D-253)

**Auditoría: PASS.** La api no puede escribir en `/data/media`. El worker no monta `artwork`. Todas las
rutas de fichero siguen confinadas a la raíz. Los hallazgos H1, H2 y R1 de F9 dejan de aplicar.

| # | Sev. | Hallazgo | Estado |
|---|---|---|---|
| C1 | Baja | §6.1 y §8.1 de ADR-0004 seguían diciendo que el backup cubre sólo `/data/media` | **Corregido**: ahora nombran los originales del volumen `artwork` |
| C2 | Baja | `MELORA_ARTWORK_ROOT` no se valida: una ruta relativa o una que se solape con `/data/instance` o `/keyring` dejaría carátulas donde no deben | Se arregla en F21: fallar al arrancar si no es absoluta o si se solapa |
| C3 | Baja | `improvements.md` §30.14 aún pedía endurecer `media-init` | **Corregido** |
| C4 | Info | El texto base de ADR-0010 aún hablaba de la excepción dentro de `media` | **Corregido** |

El orquestador comprobó la hipótesis de los permisos: `/data/artwork` y sus subdirectorios pertenecen a
`melora` (999:999), el mismo usuario que ejecuta la api.
