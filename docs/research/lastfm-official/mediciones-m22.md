# M22 · Mediciones reales contra Last.fm

Salida de `MeloraServer/tools/measure_lastfm.py` ejecutado por el owner, sin URL de autorización. Ids de
`guia-implementacion-m22.md` §4.1. Lo medido aquí manda sobre lo que los informes marcaban `[A MEDIR]`.

## 2026-10-30: M1, M2, M7 y M6

Ninguno dejó nada en el perfil: Last.fm filtró `Unknown Artist` en los tres envíos.

### M1 · Errores en un POST de escritura por HTTPS

| Caso | HTTP | Cuerpo JSON |
|---|---|---|
| `track.unlove` sin `track` | 400 | `{"message": str, "error": 6}` |
| `track.unlove` con firma mala | 400 | `{"message": str, "error": 13}` |

- `error` es **número**. El cuerpo sólo tiene esas dos claves.
- **Sin `Retry-After`** ni cabecera de límites: `access-control-allow-methods`, `access-control-allow-origin`,
  `access-control-max-age`, `alt-svc`, `content-length`, `content-type`, `date`, `server`, `via`.
- `message` no repitió ningún parámetro enviado en estos dos casos.

### M2 · `track.scrobble` con una pista, filtrada (JSON)

HTTP 200.

```text
scrobbles
  @attr: {ignored: número 1, accepted: número 0}
  scrobble: OBJETO con
    artist:         {corrected: "0", #text: "Unknown Artist"}
    album:          {corrected: "0"}                 sin #text si no se envió
    track:          {corrected: "0", #text: "Canción de prueba 0"}
    ignoredMessage: {code: "1", #text: ""}           texto VACÍO
    albumArtist:    {corrected: "0", #text: ""}      #text vacío si no se envió
    timestamp:      cadena de 10 caracteres, igual a la enviada
```

### M7 · Lo mismo en XML (sin `format`)

HTTP 200. `<lfm status="ok"><scrobbles ignored="1" accepted="0"><scrobble>` con `track`, `artist`, `album`,
`albumArtist` (atributo `corrected`), `timestamp` e `ignoredMessage code="1"`. Misma información que el JSON.

### M6 · Lote de 11 con `artist[10]`, `album` y `albumArtist` en la primera (JSON)

HTTP 200: **la firma con arrays de más de 10 elementos y con mayúsculas funciona** (no hubo error 13).

- `scrobble` es **array** con el lote y **objeto** con una sola pista: confirmado.
- `@attr`: `ignored` 11, `accepted` 0, suma lo enviado.
- Las entradas vuelven **en el orden enviado**, y cada `timestamp` es igual al enviado. La última sale como `?` en la
  salida porque el guion sólo imprime nombres de una lista permitida (`Canción de prueba 20` quedaba fuera), no porque
  Last.fm la cambiara: su longitud es la esperada. **Falta M5** para confirmarlo con un lote mixto de aceptadas e
  ignoradas.

### Consecuencias para la implementación

1. **JSON sirve (A7):** tiene la misma información que el XML. `@attr` existe, y `accepted` e `ignored` son números.
2. **El parser** normaliza `scrobble` objeto o array; trata `corrected` y `code` como cadenas y `#text` como opcional.
3. **Decide el `code`, no el texto:** `ignoredMessage.#text` llega vacío aun filtrado, como avisaba un tercero
   (`b-scrobbling.md`). Código desconocido: ignorada, sin romper.
4. **Sin `Retry-After`:** el disyuntor del 29 no puede fiarse de esa cabecera; en estos casos no apareció.
5. **Un error real va con HTTP 400 y cuerpo JSON:** hay que leer el cuerpo también en los no 200.
