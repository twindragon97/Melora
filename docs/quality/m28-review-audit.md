# M28 · Revisión y auditoría (mosaicos de playlist)

Especificación `docs/specifications/m28-mosaics.md` (D-277, D-278).

## Servidor (`82eb9aed..a72cbab4`: S1, S2a, S2b, T1)

**Revisión (code-reviewer): PASS**, dos menores y dos notas. **Auditoría (security-auditor): PASS**, sin vulnerabilidades;
aislamiento por dueño y borrado en la propia sentencia, objeto `artwork` de lista blanca (nada de la playlist ni del
dueño), firma por sesión, parámetros enlazados, sin registros nuevos.

| Id | Origen | Hallazgo | Decisión |
|---|---|---|---|
| R-M1 / A-N1 | ambos | `PATCH` cargaba las teselas tras confirmar la escritura y dentro del mismo `try`: un fallo de carga daba 503 con el renombrado ya guardado (reintento ⇒ 412) | **Arreglado**: carga en su propio `try`; si falla, 200 con `artwork_tiles: []` |
| R-M2 | revisión | La extracción del `content_hash` del eslabón elegido no tiene prueba que la distinga | **Sin arreglo, decidido**: el índice único `ux_artwork_content_hash` impide dos supervivientes distintas con el mismo hash (medido en T1), así que distinguir por hash o por id da hoy el mismo resultado y ninguna prueba puede separarlos. El hash se conserva por [DM-2]: es la clave correcta si algún día se relaja el índice |
| R-N1 | revisión | `playlist_tiles_of` descarta `None` en silencio (podría dejar 2-3) | Comentado; hoy imposible (candidatas siempre con id y estado) |
| R-N2 | revisión | Una `pending` sin hash se distingue por id y puede colapsar al llegar | Aceptado en [DM-2] |
| A-N2 | auditoría | `GET /me/playlists` pasa a 503 si falla la carga de carátulas | Política de M27 (sin llavero no se sirven carátulas a `null` como si no hubiera); se mantiene |
| A-5 | auditoría | Peor caso 1000 × 50 ≈ 0,8 s estimado (200 × 50 medido: 166 ms); sólo contra los propios datos, con tope | Aceptado para v1 (spec §2.1) |

## Cliente (`82eb9aed..7aee9326`: C1a-C4) y re-revisión de `d4f9a7c1`

**Revisión (code-reviewer): PASS**, cuatro menores y cuatro notas; el arreglo de `PATCH` re-revisado y correcto.
**Auditoría (security-auditor): PASS**: parser tolerante que no lanza, URLs limitadas al origen del servidor
(`resolveArtworkUrl`), fusiones tras la guarda de generación y bloqueadas durante el cierre de sesión, relecturas de C4
sin bucles, `warning` de servidor sólo con `request_id`.

| Id | Origen | Hallazgo | Decisión |
|---|---|---|---|
| M1 | revisión | El lector de pantalla dice el nombre dos veces donde ya está visible junto a la portada | **Arreglado**: modo decorativo de `PlaylistCover` en esos sitios (criterio 8 del owner) |
| M2 | revisión | Etiqueta por defecto «Portada de …» fija, fuera de `AppStrings` | **Arreglado** |
| M3 | revisión | Añadir una pista a N playlists cerradas ⇒ N relecturas de la lista; un `reload()` de fondo fallido pone `state.error` | Aceptado: «una por vaciado» como pide la spec; hoy ningún sitio pinta ese error con lista cargada. A `improvements.md` |
| M4 | revisión | La prueba de arquitectura saldría verde con 0 llamadas encontradas | **Arreglado** (`3b475fcc`): exige ≥ 10, medido; límites del escaneo textual documentados |
| N1 | revisión | Posible costura entre celdas con tamaños fraccionarios | **Arreglado**: fondo del degradado bajo la rejilla |
| N2 | revisión | Si falla la carga de teselas tras un `PATCH`, la portada desaparece hasta la siguiente lectura | Aceptado (requiere un fallo de base justo tras confirmar) |
| N3 | revisión | En la tarjeta de Home, pasar de 0 a N teselas no tiene fundido cruzado | Aceptado; a `improvements.md` |
| H1 | auditoría | `resolveArtworkUrl` no protege `Uri.resolve` de una plantilla malformada (anterior a M28; sólo el propio servidor) | A `improvements.md` |
| H2 | auditoría | Las fusiones usan `mergeAll` con guarda de generación, no `mergeAllIfEpoch` | Aceptado: mismo patrón que el detalle desde M27, cubierto por `sessionEnding` |

## Re-revisión de lo escrito tras la revisión (`7aee9326..6d8405a3`)

**PASS** (code-reviewer). Los siete sitios decorativos tienen el nombre visible al lado; las dos cabeceras conservan
«Cover of …»; el modo decorativo no cambia lo pintado; el fondo sólo vive en el caso 4; el mínimo de 10 llamadas es
exacto (13 en `lib/features`, 3 de mixes). Nits aceptados: el fondo usa `coverMix` si `gradientKey` es `null` (hoy
ningún llamador lo deja así), y sólo la tarjeta rejilla tiene prueba de «una aparición». Sin superficie sensible: no
requiere nueva auditoría.
