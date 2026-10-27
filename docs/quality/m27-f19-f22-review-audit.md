# M27 · Revisión y auditoría de F19–F22

`git diff 9b32378d..26b73a7a -- MeloraServer`, 2026-10-27. Revisión y auditoría de sólo lectura, transcritas
por el orquestador.

**Revisión: PASS. Auditoría: PASS.**

## Lo comprobado

**Una sola carga por página.** Álbum, artista, género y búsqueda (`lookup`) hacen cada uno una única carga de
carátulas, fuera de la transacción versionada. Se conservan el 503 y el `touch`.

**Divisiones de F19.** No cambian los campos que no son de carátula: versiones, información de lote, orden y
deduplicación siguen igual.

**F20.** La función devuelve ahora 3 valores y tiene un solo llamador. La búsqueda sólo carga carátulas de
pistas que el usuario puede ver, así que no sirve para sondear el catálogo.

**F22.** Las miniaturas del proveedor pasan por la misma canonicalización y la misma lista de servidores
permitidos que en las páginas externas: https, puerto 443 y sólo `yt3.googleusercontent.com`,
`lh3.googleusercontent.com` y `yt3.ggpht.com`. El cliente no puede inyectar URLs.

**Firma, interés y `touch`.** Siguen siendo por sesión.

**F21.** Rechaza las rutas relativas y `..`, y comprueba el solapamiento en los dos sentidos.

## Bajas

| # | Hallazgo | Estado |
|---|---|---|
| 1 | F21 no protege la carpeta de `MELORA_SECRET_KEY_FILE` si el operador la cambia | Pendiente: F24 |
| 2 | F21 valida la ruta resuelta pero devuelve la original: si se cambia un enlace después de arrancar, las escrituras se desvían | Pendiente: F24 |
| 3 | `_catalog_track_ids` resuelve y toca carátulas de filas que luego se descartan. No hay fuga | Aceptado |
| 4 | Faltan pruebas del 503 con el llavero roto en género y búsqueda, del `touch` y de «una carga por petición» | Anotado |
| 5 | La prueba del álbum afirma `artwork is None` para la fila del proveedor | Se actualiza en F23 |
