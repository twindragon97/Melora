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
