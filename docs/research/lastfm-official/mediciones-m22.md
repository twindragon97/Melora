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

## 2026-10-30: M10, M9, M8, M3, M4 y M5

Dejó en el perfil de la cuenta autorizada **4 escuchas permanentes** de `Melora Prueba Ñandú` (M3, M4 y dos de M5). M5 envió
tres; `Unknown Artist` fue filtrado. M9 dejó un corazón en una pista de prueba, pendiente de `--pasos M11`.

### M5 · Lote mixto: **la respuesta NO viene en el orden enviado**

Enviadas `Canción de prueba 3`, `4` (`Unknown Artist`) y `5`. Devueltas: `3`, `5`, `4`. Con `@attr` `accepted` 2, `ignored`
1, que suma lo enviado. **Las aceptadas van antes que las ignoradas.** El guion marca `timestamp` iguales `['sí', 'no',
'no']` porque compara por posición: es la prueba del desorden, no de un `timestamp` alterado.

**Consecuencia, la más importante de esta medición:** los estados por fila **no** se pueden asignar por posición. Es lo que
suponían `0012:152,155`; `b-scrobbling.md` §10 lo marcaba como no documentado. Propuesta para el ADR: cada lote lleva
`timestamp` únicos, porque los fija Melora, y las filas se casan por `timestamp`, que no cambia con `corrected`; lo que no
case pasa a `unconfirmed`, sin reenvío (D-293.3). Esto también da la correspondencia que pide D-294.5.

### M3 y M4 · Una pista aceptada, con y sin `[0]`

Las dos válidas, con la misma forma. **La firma funciona con no-ASCII y espacios** (`Ñandú`, `Canción`). `code` `"0"`,
`#text` vacío, `accepted` 1, `scrobble` objeto.

### M8 · `track.updateNowPlaying`

HTTP 200. `nowplaying` con `artist`, `track`, `album`, `albumArtist` e `ignoredMessage` (`code` `"0"`). A diferencia de
`track.scrobble`, `album` llega con `#text` vacío. Cuánto dura en el perfil: a ojo del owner.

### M10 · `track.unlove` de una pista nunca amada

HTTP 200 con **cuerpo `{}`**. No es un error.

### M9 · `track.love` dos veces

- Los dos: HTTP 200 con **cuerpo `{}`**. Amar lo ya amado no da error.
- **`user.getLovedTracks` justo después del primer love NO mostraba la pista**; tras el segundo, sí. Es decir, la lectura
  **no refleja la escritura al instante** `[INFERENCIA: retraso de propagación, un solo caso]`. Importa a M22b: no comprobar
  un love leyendo la lista justo después, ni interpretar su ausencia como unlove.
- El «INESPERADO» y «fecha cambió» del guion son un artefacto de esa ausencia: compara con una primera lectura vacía. **Si
  un love repetido cambia la fecha sigue sin medir.**

### Consecuencias añadidas

6. **Love y unlove:** éxito es HTTP 200 sin error, con cuerpo `{}`; no hay nada que guardar. Repetirlos es inocuo en lo
   medido, así que la cola puede reintentar.
7. **`unlove` de lo nunca amado es inocuo,** pero D-294.1 sigue vigente: el riesgo era borrar un love hecho en Last.fm.

### M11 · `track.unlove` de la pista de M9

HTTP 200 con cuerpo `{}`. El corazón de prueba queda retirado. Sin medir aún: M14 (sesión revocada), para el final del
milestone porque obliga a revincular; M13 (título y artista reales), con las escuchas normales; M12 (reenvío idéntico) no
se ejecuta porque D-293.3 no depende de él.

## 2026-10-30: M14, sesión revocada

Con la aplicación real, tras revocar el owner Melora en Last.fm, leído en los registros del servidor:

- `track.updateNowPlaying`: `error_code=9`, a las 16:19:36.
- `track.scrobble`: `error_code=9` con `delivery=rejected`, a las 16:23:36; el worker marca `auth_error` y la fila vuelve a `pending`
  sin intento.

**«9 ⇒ `auth_error`» pasa de inferencia a medido;** ADR-0034 §6 no cambia. **Sin medir de extremo a extremo:** entregar lo
pendiente al revincular con la misma cuenta. En esta prueba hubo un `DELETE …/link` a las 16:24:27 antes de volver a vincular,
que descartó la escucha pendiente (`undelivered=1`), como corresponde a desvincular. Ese camino lo cubre
`tests/integration/test_lastfm_relink.py`. M13, nombres reales: bien según el owner.
