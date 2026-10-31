# M23: qué ofrece Last.fm para generar mixes

- **Verificado el:** 2026-10-31, sólo con documentación pública y páginas de terceros.
- **Sin llamadas a la API:** nada de lo que sigue es medición nuestra. No se usó clave, cuenta ni `.env`.
- **Complementa, no sustituye:** `docs/specifications/integrations/lastfm.md` (§6, §7, §11.2, §11.3) y ADR-0012 §7, que no se repiten aquí salvo donde hay novedad o discrepancia.

Etiquetas: `[OFICIAL]` documentación de Last.fm, `[TERCEROS]` lo reportado por otros proyectos (medido por ellos, no por nosotros), `[INFERENCIA]` deducción propia.

## Conclusiones

1. **`track.getSimilar` no es fiable como pieza central.** `[TERCEROS, oct. 2026]` Varios proyectos lo ven vacío, con HTTP 200 y sin error, en pistas populares recientes. Last.fm no ha dicho nada `[OFICIAL, por ausencia]`.
2. **`artist.getSimilar` + `artist.getTopTracks` es la vía que los proyectos afectados están adoptando.** `[TERCEROS]` Ningún informe encontrado degrada `artist.getSimilar`.
3. **El mapeo de `lastfm.md` §6.3 sigue siendo válido, salvo Radio y Genre,** que hay que replantear (§4).
4. **Last.fm no devuelve mixes ni identificadores reproducibles.** `[OFICIAL]` Ya constaba en §6.1 de la guía; sigue igual: el índice de métodos no trae recomendaciones personalizadas.
5. **Hay cinco discrepancias o huecos en nuestros documentos** que conviene resolver antes de diseñar (§5).

## 1. Métodos

Ninguno de esta tabla requiere sesión: basta `api_key`, lo que dice cada página oficial enlazada. `[OFICIAL]`

Salvo `user.getRecentTracks` (máximo 200), **ninguna página documenta un máximo de `limit`**. Todos los que paginan usan `page` y `limit` con 50 por defecto; en `artist.getSimilar` y `track.getSimilar` no consta valor por defecto ni hay `page`.

| Método | Parámetros útiles | Devuelve | `mbid` en el ejemplo oficial |
|---|---|---|---|
| [`user.getTopArtists`](https://www.last.fm/api/show/user.getTopArtists) | `user`, `period`, `limit`, `page` | `rank`, `name`, `playcount`, `url` | Campo presente |
| [`user.getTopTracks`](https://www.last.fm/api/show/user.getTopTracks) | `user`, `period`, `limit`, `page` | `rank`, `name`, `playcount`, `artist` | Pista vacío; el artista tiene el campo |
| [`user.getRecentTracks`](https://www.last.fm/api/show/user.getRecentTracks) | `user`, `from`, `to`, `extended`, `limit` (máx. 200), `page` | `artist`, `name`, `album`, `date uts`, `nowplaying`; con `extended=1`, si está amada | Campo presente en pista, artista y álbum |
| [`user.getLovedTracks`](https://www.last.fm/api/show/user.getLovedTracks) | `user`, `limit`, `page` | `name`, `date uts`, `artist` | Pista vacío |
| [`artist.getSimilar`](https://www.last.fm/api/show/artist.getSimilar) | `artist` o `mbid`, `limit`, `autocorrect` | `name`, **`match` documentado de 0 a 1** | Con valor |
| [`track.getSimilar`](https://www.last.fm/api/show/track.getSimilar) | `track`+`artist` o `mbid`, `limit`, `autocorrect` | `name`, **`match` sin escala documentada (el ejemplo da 10.95)**, `artist` | Pista vacío |
| [`artist.getTopTracks`](https://www.last.fm/api/show/artist.getTopTracks) | `artist` o `mbid`, `limit`, `page`, `autocorrect` | `rank`, `name`, `playcount`, `listeners` | Pista vacío |
| [`tag.getTopTracks`](https://www.last.fm/api/show/tag.getTopTracks) | `tag`, `limit`, `page` | `rank`, `name`, `artist`; ordenado por número de etiquetados | Pista vacío; artista con valor |
| [`tag.getTopArtists`](https://www.last.fm/api/show/tag.getTopArtists) | `tag`, `limit`, `page` | `rank`, `name`, `url` | Campo presente |
| [`chart.getTopTracks`](https://www.last.fm/api/show/chart.getTopTracks) | `limit`, `page` | `name`, `playcount`, `listeners`, `artist` | Campo presente |
| [`chart.getTopArtists`](https://www.last.fm/api/show/chart.getTopArtists) | `limit`, `page` | `name`, `playcount`, `listeners` | Campo presente |
| [`chart.getTopTags`](https://www.last.fm/api/show/chart.getTopTags) | `limit`, `page` | `name`, `reach`, `taggings` | No aplica |

**Periodos** de `user.getTop*`: `overall` (por defecto), `7day`, `1month`, `3month`, `6month`, `12month`. `[OFICIAL]`

Otros que importan al mix `[OFICIAL]`:

- [`user.getTopTags`](https://www.last.fm/api/show/user.getTopTags): `count` es **cuántas veces el usuario aplicó esa etiqueta**, no lo que escucha.
- [`artist.getTopTags`](https://www.last.fm/api/show/artist.getTopTags): `name` y `url`; el ejemplo no trae peso. Sin `limit`.
- [`tag.getSimilar`](https://www.last.fm/api/show/tag.getSimilar): `name`, `url`, sin puntuación. Sin `limit`.
- [`user.getWeeklyTrackChart`](https://www.last.fm/api/show/user.getWeeklyTrackChart): `from`, `to`; `rank`, `playcount`.
- `geo.getTopArtists`, `geo.getTopTracks`: existen en el [índice](https://www.last.fm/api/intro); no se abrió su ficha.

**Lectura práctica del `mbid`.** `[INFERENCIA]` Los ejemplos pueden no representar los datos reales, pero el vacío se repite en casi todos los de pista. Hay que tratar `(artista, pista)` como la identidad de pista y el `mbid` como un extra. El de artista parece más utilizable.

**Máximos no oficiales.** `[TERCEROS, baja calidad]` Un [OpenAPI no oficial](https://raw.githubusercontent.com/api-evangelist/lastfm/refs/heads/main/openapi/lastfm-track-api-openapi.yml) dice `limit` máximo 1000. No se codifica como límite; ADR-0012 ya manda partir de 50 y subir sólo si se observa que funciona.

## 2. Si siguen funcionando hoy

**Oficial:** las páginas de los métodos siguen publicadas y sin aviso de degradación. No se encontró ningún comunicado sobre similares. La ausencia de aviso no prueba que funcionen.

### `track.getSimilar`: degradación reportada `[TERCEROS]`

| Fuente | Fecha | Lo que reporta | Solidez |
|---|---|---|---|
| [Navis #120](https://github.com/Porthorion/Navis/issues/120), [PR #123](https://github.com/Porthorion/Navis/pull/123) | 21-22 oct. 2026 | Vacío en Blinding Lights, Starboy, Anti-Hero y Shape of You; Creep y Bohemian Rhapsody dan 20. Sin efecto: `autocorrect`, `limit`, mayúsculas, User-Agent, MBID | La mejor: nombra pistas y repite en vivo |
| [Navidrome #6290](https://github.com/navidrome/navidrome/issues/6290) | 8 oct. 2026 | Vacío para una pista, mientras `artist.getSimilar` da resultados (22 similares en sus registros) | Un solo caso; el fallo principal del informe es de Navidrome |
| [Palette PR #196](https://github.com/thientran01/palette/pull/196) | 24 oct. 2026 | Cero en las 4 semillas, en cada ejecución | Registro del autor; **el arreglo no se probó contra la API real** |
| [EBBLESS PR #217](https://github.com/MalGriot/EBBLESS/pull/217) | 30 sep. 2026 | Error 6 en `track.getSimilar`, `getTopTags` y `getInfo` para una pista; `artist.getSimilar` responde | Otro síntoma: desconocida, no vacía |

- **Corte «desde ~2015»:** lo afirma sólo Navis, y sobre una muestra pequeña. Ni la causa ni el corte están demostrados.
- **Desde cuándo:** los informes hallados son de sep.-oct. 2026. No hay datos de antes; que sea reciente es sólo lo que aparenta.
- **Contraejemplo:** en EBBLESS, «Karma Police» y «No Surprises» siguen dando 25 candidatos por la vía normal, lo que encaja con que el catálogo antiguo responda.

**Cómo reaccionar a la respuesta** `[TERCEROS]`, según Navis: caché de 24 h si hay resultados y 10 min si está vacía, y sin cachear como vacío un fallo de red o de cuota.

**El error 6 no significa lo mismo para todos.** Navis y EBBLESS lo leen como «pista no encontrada», mientras que la [lista oficial](https://www.last.fm/api/errorcodes) lo define como `Invalid parameters` por falta de un parámetro. `[OFICIAL]` Hay que distinguirlo por el mensaje o medirlo; si no, un error nuestro de parámetros parecería una pista desconocida.

### `artist.getSimilar`: sin informes de degradación

Búsqueda específica sin resultados en contra, y todos los informes de arriba dicen que responde: Navis cuenta 10-20 artistas por semilla. `[TERCEROS]` El encargo mencionaba informes de degradación de este método: **no los encontré**, lo que no descarta que existan.

### Imágenes

- **Condiciones:** el uso de imágenes está excluido, [ToS 5.1.8](https://www.last.fm/api/tos). `[OFICIAL]`
- **Práctica:** desde ~2019 se reportan marcadores de una estrella blanca en lugar de la imagen de artista ([Volumio](https://forum.volumio.org/post63554.html), [Emby](https://emby.media/community/topic/74250-lastfm-plugin-stopped-working/)). `[TERCEROS]`
- **Melora:** ya no las usa ni por URL (`lastfm.md` §11.2, D-294.8). Sin impacto.

## 3. Límites y condiciones

Cuotas, por IP y por cuenta, ya están en `lastfm.md` §7.1 y §11.3. Reconfirmado hoy en [/api/intro](https://www.last.fm/api/intro) y [/api/errorcodes](https://www.last.fm/api/errorcodes): no hay cifra, ventana ni cabecera publicadas. `[OFICIAL]` Las cifras de «5 peticiones por segundo» siguen siendo de [terceros](https://raw.githubusercontent.com/api-evangelist/lastfm/refs/heads/main/rate-limits/lastfm-rate-limits.yml), no se codifican.

Condiciones ([ToS](https://www.last.fm/api/tos), sin fecha de actualización visible) `[OFICIAL]`:

| Cláusula | Qué dice | Para los mixes |
|---|---|---|
| 3.1, 3.2 | Sólo *«solely for non-commercial purposes»*; lo comercial exige acuerdo aparte | Sin cambios |
| 4.3.4 | Tope de 100 MB; caché según cabeceras HTTP, obligatoria | Ya en §11.2 y D-64 |
| 4.4 | Límites a discreción de Last.fm, también *«the number of users you may serve»* | Sin cifra; una instancia grande no tiene garantía |
| 4.1 | Permite adaptar datos en obras derivadas y combinarlos en colectivas, con 4.2 y 4.3 | Base más cercana para los mixes |
| 4.1 | Las colectivas incluyen los datos *«in its entirety in unmodified form»* | Ver abajo |
| 2.7, 4.2.2 | Atribución al publicar datos u obras derivadas | Ya en D-65 |
| 2.3 | Fuera del EEE, usar datos sólo con permiso expreso de los usuarios | **Pendiente de encaje legal por instancia** |
| 5.1.6 | No usar datos para *«personally identify or contact any User»* | Sin impacto si cada mix sigue privado |
| 9.2, 9.3 | Baja sin causa; al terminar, borrar los datos cuanto antes | Los mixes deben sobrevivir sin Last.fm (ver abajo) |

**Listas, recomendaciones y radio:** el texto no contiene «recommendation», «playlist» ni «radio». `[OFICIAL, por ausencia]` Ni lo autoriza ni lo prohíbe de forma expresa. Tampoco da derecho a reproducir música desde Last.fm; Melora reproduce lo suyo.

**Dudas de lectura, no asesoramiento legal** `[INFERENCIA]`:

- Un mix calculado por Melora se parece más a una obra derivada que a una colectiva, pero el texto no lo aclara.
- Los elementos de un mix sacados de Last.fm cuentan para el tope si copian el nombre literal (§11.2 B). Si se guardan como `track_id` de Melora, la guía lo trata como dato propio; también es una suposición.
- «Guardar como playlist» y una baja de 9.3: aplica la misma duda. Conviene una decisión explícita.

## 4. Tipos de D-13

Los nombres y algoritmos los decide el owner más adelante (D-13). Esto es qué pueden alimentar los datos. La columna de suficiencia es `[INFERENCIA]`.

| Tipo | Métodos | ¿Basta Last.fm? | Lo que falta o cambia |
|---|---|---|---|
| **Daily** | `user.getTopArtists` y `getTopTracks` (`7day`, `1month`), `getLovedTracks`, `getRecentTracks` página 1; `artist.getSimilar` + `artist.getTopTracks` | Sí como señal | Sin rotación ni cálculo diario propio de Last.fm; la variedad es de Melora |
| **Discovery** | `artist.getSimilar` de los top, filtrando los ya escuchados con `getTopArtists` y `getRecentTracks`; `artist.getTopTracks` | Sí, con matices | «Ya escuchado» es incompleto con listas acotadas; Melora añade su historial. Sin novedades recientes: no hay método de lanzamientos |
| **Deep Cuts** | `artist.getTopTracks` por las páginas finales, restando `user.getTopTracks` y `getRecentTracks` | Parcialmente | Profundidad de página no documentada. La cola puede traer directos o duplicados, sin datos de álbum en la respuesta: hay que filtrar |
| **Artist** | `artist.getTopTracks` de la semilla; `artist.getSimilar` + sus top | Sí | El más sólido: no toca `track.getSimilar` |
| **Genre** | `artist.getTopTags` de los top del usuario → `tag.getTopTracks`, `tag.getTopArtists`; `chart.getTopTags` para descubrir etiquetas | Parcialmente | Etiquetas libres, sin taxonomía ni puntuación en `tag.getSimilar`. **`user.getTopTags` no sirve de perfil** para quien no etiqueta. Peso de `artist.getTopTags` por confirmar |
| **Radio** | Semilla de pista: `track.getSimilar` si responde; si no, `artist.getSimilar` + `artist.getTopTracks` | Sí, con vía alternativa | Sin vía alternativa quedaría vacío en catálogo reciente, y con ella deja de ser similitud por pista: es por artista |

**Lo que Last.fm no da para ningún tipo:** recomendación personalizada, identificador reproducible (§6.3 de la guía), año o fecha de la pista, duración en las respuestas de estos ejemplos, y una similitud por pista fiable en música reciente `[TERCEROS]`.

**Alternativas, sólo como candidatas sin evaluar.** D-14 exige proveedor externo y D-13 admite otros detrás de `RecommendationProvider`. Navis plantea [ListenBrainz, AudioMuse-AI o Deezer](https://github.com/Porthorion/Navis/issues/120). ListenBrainz ofrecía [similitud de artistas en su API Labs](https://blog.metabrainz.org/?p=12333), con datos que ellos mismos describían como limitados y la similitud por pista como futura (entrada de nov. 2024; puede haber cambiado) `[TERCEROS: fuente del propio proyecto]`. No cambia la decisión de D-13.

## 5. Discrepancias y huecos en nuestros documentos

No se han corregido, y necesitan decisión:

1. **`lastfm.md` §6.3, «Melora Radio… con `track.getSimilar`».** Hay que añadir vía alternativa.
2. **`lastfm.md` §6.2, `artist.getTopTags` «con su peso».** El [ejemplo oficial](https://www.last.fm/api/show/artist.getTopTags) no muestra peso. Puede venir en la respuesta real.
3. **`lastfm.md` §6.3, Genre con `user.getTopTags`.** Según la [ficha oficial](https://www.last.fm/api/show/user.getTopTags), mide cuánto etiqueta el usuario.
4. **`match`:** ADR-0012 §6 expone `getSimilarArtists` y `getSimilarTracks` en el mismo contrato, pero una escala es de 0 a 1 y la otra no consta. No normalizar sin medir.
5. **Clases de ADR-0012 §7.** `artist.getTopTracks`, `artist.getTopTags`, `chart.*`, `geo.*`, `user.getWeeklyTrackChart` y `user.getRecentTracks` página 1 **no están asignados a una clase**; P4 no los nombra y P5 sólo cubre lo histórico. M23 los va a usar.

## 6. Coste con la vía por artista

`[INFERENCIA, ejemplo propio]` Cada semilla cuesta `1 + K` peticiones (`artist.getSimilar` más `artist.getTopTracks` de K artistas); Navis usa K = 5, Palette K = 4. Con 1 petición por segundo (freno de M22, presupuesto interno) y 5 semillas por usuario y K = 5, en frío son **30 peticiones**: unos **30 s por mix y usuario**, sin contar las reservas ni el AIMD. Por eso importan la caché compartida de similares (§11.2) y el recorrido de usuarios con cursor (ADR-0012 §7).

## 7. Sin verificar

Sólo se aclara con una llamada real a la API, que aquí estaba prohibida. Una lectura con la clave de una instancia, no autenticada, bastaría (salvo el punto 8):

1. Tasa real de vacíos de `track.getSimilar`, por década.
2. Si `artist.getTopTags` trae `count`, y la escala de `match` de `track.getSimilar`.
3. Máximo real de `limit` y profundidad de `artist.getTopTracks`.
4. Si `mbid` de pista viene relleno en respuestas reales.
5. Qué devuelve una lectura `user.*` con el perfil privado. El [error 17](https://www.last.fm/api/errorcodes) existe (*«Login: User requires to be logged in»*), pero **no encontré fuente que lo relacione con la privacidad**. Tampoco sobre si una sesión lo evitaría; las fichas sólo dicen que no hace falta.
6. Qué código y mensaje da una pista desconocida (6, u otro).
7. Cabeceras de caché de estos métodos: 4.3.4 obliga a respetarlas y no hay fuente pública que las detalle.
8. Cobertura actual de ListenBrainz y de los demás candidatos.
