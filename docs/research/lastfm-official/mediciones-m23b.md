# M23b · Mediciones S0 sobre la cuenta del owner

Salida de `MeloraServer/tools/measure_m23b.py --user joel`, ejecutado por el owner el 2026-11-01 contra `melora` en solo lectura. Es la medición de `docs/specifications/m23b-generation.md` §15. Una foto de un día con 21 artistas: vale para esta cuenta, no como tasa general.

Señales: 21 artistas, 211 `top_track`, 61 `loved`, 20 artistas con grafo.

## Lectura por medición

| # | Resultado | Lectura |
|---|---|---|
| M1 | `artist.getTopTracks` con `limit=50` da 50 filas en artista grande, medio y pequeño; `rank` en `@attr`; `mbid` 100/100/66 %. **Sin `duration`** | La forma vale. Falta la duración: ver M3 |
| M2 | 10 artistas, 1 con menos de 50 filas. De 360 títulos en los puestos 11-50, 7 sucios (2 %: 5 directos, 1 remaster, 1 otro); además 12 `feat` | Las colas están limpias. Se mantiene el top 50 de ADR-0036 punto 2 |
| M3 | **Inválida como medida de `H`** (abajo) | `H` sigue sin medir |
| M4 | Media 2,1 llamadas a YouTube Music por resolución, máximo 3, 0 fallos transitorios en 100 | Válida: no depende de la duración |
| M5 | Afinidad 0,15/0,25/0,35: 6/7/10 grupos voraces, 1 claro, **1 Daily de 21 semillas** en los tres. Suelo 0,10/0,25/0,46: 222/221/151 similares, 200/199/132 no conocidos | La afinidad no mueve el resultado. Con `match_floor` 0,25 apenas se pierde nada frente a 0,10 |
| M6 | Etiquetas `Power metal`, `hard rock`, `heavy metal`; `tag.getTopTracks` da 50 filas **con `duration`**, `rank` en `@attr` | El relleno por etiquetas es viable |
| M7 | 260 consultas: `top_track` 127/211 con ≥10 filas (60 %), `loved` 47/52 (90 %), global 66 %. Ninguna con 1-9 filas: o lista o nada. 1 error `lastfm:6` en `loved` | **Criterio 1 de §15.1 (≥70 %) no se cumple.** `track.getSimilar` sigue fuera (DM-33). La edad de las vacías no es concluible en `top_track`: 72 de 84 sin año |

## M5 ampliada: por qué sale un solo Daily

Medido por el orquestador el 2026-11-01 sobre `melora`, en solo lectura y sin red externa, con la función de agrupación del guion y otros mínimos:

| `min_seeds` / `min_share` | Daily (con afinidad 0,15, 0,25 y 0,35) |
|---|---|
| 3 / 10 % (spec) | 1: `[21]` |
| 2 / 10 % | 2: `[19, 2]` |
| 2 / 5 % | 2: `[19, 2]` |
| 1 / 10 % | 2: `[19, 2]` |
| 1 / 5 % | 2: `[19, 2]` |

Lo que lo limita es la concentración del peso: el artista mayor tiene el 38 % y los tres mayores el 77 %. Por etiqueta principal de Last.fm: `power metal` 12 semillas y 59 % del peso; `hard rock` 2 semillas y 38 %; otras seis etiquetas con una semilla y ~0 %; una semilla sin etiquetas. **Sin comprobar** que el `[19, 2]` coincida con ese reparto. Ningún ajuste de umbrales da más de 2 Daily en esta cuenta hoy.

## M3 no midió `H`

Salida tal cual: `top_track` 45 `needs_choice` + 5 `no_candidates`; adyacentes 49 + 1. Banda del mejor: Media o ninguna. `H` = 0 % en los dos casos.

**Ese 0 % lo garantiza la aritmética, no YouTube Music.** El guion construye `MatchTarget(title, artists)` sin duración (`tools/measure_m23b.py:932`), y:

- `scoring.py:203-204`: objetivo sin duración → degradación `DURATION_UNKNOWN`.
- `scoring.py:269`: con cualquier degradación, nunca Alta.
- Sin duración ni álbum, el máximo es 30 + 25 + 10 + 5 = 70, por debajo de `high_min` = 80.

No se aplica por tanto la revisión de ADR-0036 «por debajo del 30 %».

**Lo que sí dice M3:** YouTube Music devolvió candidato que pasa los filtros duros de título y artista en 94 de 100 pares (90 % de los escuchados, 98 % de los no escuchados), con 0 fallos.

## Hueco de diseño que M3 destapa

El defecto no es sólo del guion. **La spec no dice de dónde sale la duración de un candidato**, e `artist.getTopTracks` no la da (M1). Es la fuente de Discovery, Deep Cuts y de todo artista nuevo. Con el invariante 5 de la spec (sólo banda Alta entra en un mix), S9 tal como está escrito **no publicaría ninguna pista nueva**.

Comprobado en el código a 2026-11-01:

- La migración 0046 no guarda duración en ninguna tabla de señales.
- `providers/lastfm_client.py` no tiene `track.getInfo`, ni está en su lista de métodos de lectura.
- `track.getInfo` sí documenta `duration` en milisegundos (`c-loved-user-library.md` §4). **Sin medir** cuántas veces viene vacía.
- `user.getTopTracks` y `tag.getTopTracks` traen `duration` en la respuesta (`mediciones-m23.md`, M6). **Sin medir** si viene rellena.

Bloquea S9 hasta que el owner decida.

## M3 repetida con duración (2026-11-02)

Ejecutada por el owner con el guion corregido (`--solo 3`, commit `a03aa855`): mismos 100 pares, 0 fallos transitorios y 0 errores de Last.fm, 2,1 llamadas a YouTube Music por resolución (máximo 3).

| | `top_track` (conocidas) | adyacentes no escuchadas (lo de Discovery) |
|---|---|---|
| `track.getInfo` con duración | 45/50 | 46/50 |
| **A**: duración de Last.fm y comparador sin cambios, `H_A` | **64 %** (32/50) | **80 %** (40/50) |
| A sólo con duración | 71 % | 87 % |
| A, sin candidato (el filtro de duración descarta) | 10 | 3 |
| A, degradaciones del mejor no Alta | `duration_not_exact` 5, `duration_unknown` 3 | `duration_not_exact` 3, `duration_unknown` 4, `not_official_audio` 1 |
| **B**: sin duración, título y artista exactos y audio oficial, `H_B` | **74 %** (37/50), 3 empates | **70 %** (35/50), 11 empates |
| B, aceptados que difieren de Last.fm > 3 s | 5/34 | 2/31 |
| B, aceptados que difieren > 15 s | 0/34 | 0/31 |

Lectura:

- **Las dos opciones superan con holgura el 30 % de ADR-0036**, así que no se reabren el presupuesto ni P10 de D-303.
- Con 50 pares por caso, una diferencia de 10 puntos está dentro del ruido (±13 puntos aproximadamente). **Las cifras no separan A de B con claridad.**
- B no aceptó ningún candidato con más de 15 s de diferencia. Entre 3 y 15 s puede ser otra edición de la misma grabación o una grabación distinta: **no medido**.
- A cuesta una llamada a Last.fm más por candidato. B no cuesta nada, pero rebaja la comprobación de identidad sobre el catálogo compartido para un solo llamador.
