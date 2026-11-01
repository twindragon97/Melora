# M23 · Cómo obtienen recomendaciones de Last.fm otros proyectos

Investigado el **2026-11-01**. Sólo documentación, repositorios y foros públicos: ninguna llamada a Last.fm, ni con clave ni sin ella.

**Etiquetas de fuente**

| Etiqueta | Significa |
|---|---|
| `[O]` | Documentación o condiciones oficiales de Last.fm |
| `[C]` | Código público leído |
| `[R]` | README, wiki o Docker Hub del propio proyecto: lo dice, no se comprobó en código |
| `[T]` | Issue, PR, foro o artículo de terceros |
| `[M]` | Medido por Melora (`docs/research/lastfm-official/mediciones-m23.md`) |
| `[I]` | Inferencia mía |

**Límite del método.** El código y las condiciones se leyeron con una herramienta que resume a través de un modelo pequeño, no línea a línea. Los nombres y números de `[C]` son los que devolvió esa lectura; antes de basar una decisión en una constante concreta, conviene abrir el fichero enlazado. Las citas de condiciones sí se cruzaron con `d-terms-limits-catalog.md`.

---

## 1. Respuesta corta

- **Last.fm no ofrece un método oficial de recomendaciones.** Todo proyecto que use la API monta un puente propio: parte de los artistas del usuario, pide similares a Last.fm, y coge las canciones más populares de esos similares. Lo que varía es cuánta lógica pone encima. La similitud (el «si te gusta X, te gusta B») sí la decide Last.fm.
- **Existe una segunda vía: las estaciones de la web de Last.fm,** con recomendaciones personales ya hechas, en JSON, sin clave. Ahí Last.fm decide casi todo. Dos proyectos la usan en producción. **No está documentada y el texto de las condiciones la excluye** (§3.3).
- **`track.getSimilar` vacío es un fallo conocido por otros, sin explicación oficial.** Tres proyectos lo reportan en octubre de 2026. Los tres ya lo usaban antes de que fallara, y le han añadido o piden una caída a `artist.getSimilar`.

---

## 2. Proyectos

### 2.1 Vía estaciones: Last.fm elige las canciones

| Proyecto | Licencia, actividad | Qué llama | Lógica propia | Problemas |
|---|---|---|---|---|
| [NavidroFM](https://github.com/4rft5/NavidroFM) ([`app.py`](https://raw.githubusercontent.com/4rft5/NavidroFM/main/app.py)) `[C]` | AGPL-3.0; 13 estrellas; último commit 2026-11-01 | `/player/station/user/{u}/recommended`, `/mix`, `/library` y `/player/station/tag/{tag}`. Sin clave ni sesión. Con User-Agent de navegador, `X-Requested-With: XMLHttpRequest` y `Referer` de last.fm | **Casi nula.** Respeta el orden de Last.fm. Repite la consulta (hasta 20, con 1 s de pausa) hasta reunir objetivo × 3, usando el resto como respaldo si falla la descarga. Quita duplicados por `artista:título`. Lista de bloqueo de artistas. No excluye lo ya oído | [#5](https://github.com/4rft5/NavidroFM/issues/5): respuesta no JSON. El autor vio un **500 intermitente** que se resolvía al recargar, y añadió manejo de errores `[T]` |
| [re-command](https://github.com/Snapyou2/re-command) ([`lastfm_api.py`](https://raw.githubusercontent.com/Snapyou2/re-command/main/apis/lastfm_api.py)) `[C]` | MIT; 130 estrellas; push 2026-06-07 | `/player/station/user/{u}/recommended`; el código lo llama *«the undocumented /recommended endpoint»*, *«No authentication required»*. La API oficial sólo para sesión y `track.love` | **Nula.** Primer artista y título, tope 100. Álbum y carátula de Deezer | [#2](https://github.com/Snapyou2/re-command/issues/2): fallaba al autenticar, no la estación `[T]`. Ningún issue habla de la calidad |
| [Gist de Pmmlabs](https://gist.github.com/Pmmlabs/d0f32ab463e1aafbffe7a161ce8d922b) `[C]` | 2020 | `/recommended?ajax=1`, y coge `_playlinks[0].url` | Nula | Indica que la vía existe al menos desde 2020 `[I]` |
| [Explo #135](https://github.com/LumePart/Explo/issues/135) `[T]` | Propuesta abierta desde 2026-05-09, sin decisión | `/recommended`, `/mix`, `/library`, `/neighbours` | No implementado. Explo sólo usa ListenBrainz `[R]` | Dicen: sólo hace falta el nombre público; **cada petición da un resultado distinto**; trae enlace de YouTube |
| [fooyin #1698](https://github.com/fooyin/fooyin/issues/1698) `[T]` | Propuesta abierta desde 2026-09-27, sin decisión | `/recommended`, *«undocumented path»* | No implementado | |

### 2.2 Vía API: Last.fm da similitud, el proyecto monta la lista

| Proyecto | Licencia, actividad | Llamadas | De datos a lista | Lógica propia |
|---|---|---|---|---|
| [Lidify](https://github.com/TheWicklowWolf/Lidify) ([`Lidify.py`](https://raw.githubusercontent.com/TheWicklowWolf/Lidify/main/src/Lidify.py)) `[C]` | MIT; 609 estrellas; push 2026-10-12 | `artist.getSimilar`, más etiquetas y cifras por candidato | Da **artistas**, no canciones, para añadirlos a Lidarr: máx. 7 semillas al azar × máx. 30 similares | **Baja.** Sólo excluye nombres ya en Lidarr y baraja. Sin puntuación |
| [DiscoveryLastFM](https://github.com/MrRobotoGit/DiscoveryLastFM) ([código](https://raw.githubusercontent.com/MrRobotoGit/DiscoveryLastFM/main/DiscoveryLastFM.py)) `[C]` | GPL-2.0; 174 estrellas; push 2026-03-29 | `user.getRecentTracks`, `artist.getInfo`, `artist.getSimilar` (50), `artist.getTopAlbums` | Da **álbumes**. Semillas: ≥ 20 escuchas en 3 meses. Hasta 20 similares por semilla con `match ≥ 0,46`. 5 álbumes por similar, sólo de estudio según MusicBrainz | **Baja.** Sólo umbrales. Caché 24 h; **no cachea vacíos** |
| [Navidrome](https://github.com/navidrome/navidrome) ([`agent.go`](https://raw.githubusercontent.com/navidrome/navidrome/master/adapters/lastfm/agent.go), [`provider_similarsongs.go`](https://raw.githubusercontent.com/navidrome/navidrome/master/core/external/provider_similarsongs.go)) `[C]` | Activo (issues de oct. 2026); licencia no comprobada aquí | `track.getSimilar`, `artist.getSimilar`, `artist.getTopTracks` | *Instant Mix*: primero similares de la pista; **si no llena, cae a** similares del artista + sus top. Lo que no esté en la biblioteca se descarta | **Media.** Sorteo ponderado: el artista principal pesa más y cada puesto del top pesa menos. Sin perfil de usuario: parte de una semilla |
| [Navis](https://github.com/Porthorion/Navis/issues/120) ([PR #123](https://github.com/Porthorion/Navis/pull/123)) `[T]` | Fusionado 2026-10-22; licencia no comprobada | `track.getSimilar`, y si no, `artist.getSimilar` + top | 5 similares × 3 pistas, intercaladas | **Baja.** Reintenta con el título limpio. Vacíos en caché 10 min, resultados 24 h |
| [palette](https://github.com/thientran01/palette/pull/196) `[T]` | Fusionado 2026-10-24; licencia no comprobada | Igual | 4 similares × 3 pistas, intercaladas por puesto, conservando el `match` del artista | **Baja** |
| [mymusicreco](https://github.com/mstraa/mymusicreco) ([`playlists.py`](https://raw.githubusercontent.com/mstraa/mymusicreco/main/mymusicreco/playlists.py), [`lastfm.py`](https://raw.githubusercontent.com/mstraa/mymusicreco/main/mymusicreco/lastfm.py)) `[C]` | **Sin licencia; 0 estrellas; creado 2026-10-26.** Evidencia débil: sin usuarios ni historial | `artist.getSimilar`, `artist.getTopTracks`, `artist.getTopTags`, `tag.getTopTracks`, `track.getInfo` (`userplaycount`), `user.*` | Discover Weekly: 15 semillas muestreadas del top 40, 30 pistas, una por artista. Daily: hasta 6 grupos **por etiqueta**, ~70 % conocidas | **Alta.** Es el único leído con mixes al estilo Spotify. También inventa su fórmula |

**Leídos sólo por README, no por código:**

- [Plex-Track-Manager](https://hub.docker.com/r/nyancod3r/plex-track-manager) `[R]`: «finds similar artists you don't listen to yet and picks their top tracks», máx. 20.
- [cratedigger](https://github.com/cdeschenes/cratedigger) `[R]`: similares ordenados por oyentes compartidos, con modo de reordenar por etiquetas.
- [Mixarr](https://awesome.ecosyste.ms/projects/github.com%2Faquantumofdonuts%2Fmixarr) `[T]`: GPL-3.0; similares, etiquetas y gráficos semanales, a Lidarr. Su código no se pudo abrir.
- [Digarr](https://awesome.ecosyste.ms/projects/github.com%2Fiuliandita%2Fdigarr) `[T]`: MIT; con IA y varias fuentes. Código no leído.

**No sirven como referencia de recomendación:**

- **Lidarr:** su lista de Last.fm sólo importa los top del usuario (artistas o álbumes por periodo), sin similares ([`LastFmUserSettings.cs`](https://raw.githubusercontent.com/Lidarr/Lidarr/develop/src/NzbDrone.Core/ImportLists/LastFm/LastFmUserSettings.cs)) `[C]`. La lista por etiqueta no se leyó.
- **naviList:** sus listas de Last.fm salen de los gráficos del propio usuario ([wiki](https://github.com/ofernander/naviList/wiki/ListenBrainz-and-Last.fm-Playlists)) `[R]`.

**Plugins de Plex, Jellyfin y Emby: no encontré ninguno maduro** que genere mixes con Last.fm. JellyJams usa datos locales ([foro](https://forum.jellyfin.org/t-jellyjams-automatic-playlist-generator-for-jellyfin-alpha?pid=65113)) `[T]`; [rockboxd](https://github.com/tsirysndr/rockboxd/releases/tag/2026.07.02) ofrece similares mediante Last.fm sólo como API tipo Jellyfin `[T]`; de Emby, nada. Búsqueda limitada: que no los encontrara no prueba que no existan.

**Licencias:** AGPL, GPL y «sin licencia» no permiten copiar código a Melora sin más. Ideas sí. MIT (Lidify, re-command) sí con atribución, aunque aquí no hay nada que merezca copiarse.

---

## 3. Vías de Last.fm

### 3.1 Resumen

| Vía | Estado | Sesión | Devuelve | ¿Permitida? |
|---|---|---|---|---|
| `user.getRecommendedArtists` | **Retirada.** Ficha con HTTP 404 y no está en el índice `[O, d-terms:20,201]`. [Rhythmbox MR 169](https://gitlab.gnome.org/GNOME/rhythmbox/-/merge_requests/169) y [tunes-player #175](https://github.com/mbrennwa/tunes-player/issues/175) lo confirman `[T]`. **Fecha de retirada: no encontrada** | Exigía sesión `[T, documentación antigua de un cliente]` | Artistas | Ya no existe |
| `user.getRecommendedTracks` | **Ausente del índice** `[O, d-terms:201]`. Su ficha no se pidió. Ningún proyecto la usa | ¿? | ¿? | No consta |
| `artist.getSimilar` | **Sano** `[M R2]`, `match` 0..1 `[O]` | No | Artistas | Sí |
| `artist.getTopTracks` | Sano; `mbid` baja con la profundidad `[M R3]` | No | Canciones | Sí |
| `track.getSimilar` | **Vacío con HTTP 200 en pistas recientes** `[M R1]` y §5 | No | Canciones | Sí |
| `tag.getTopTracks` | Da 50, sin `count` `[M R4]`. Lo usa mymusicreco `[C]` | No | Canciones | Sí |
| `tag.getSimilar` | Documentado, sin `limit` `[O]`. Sin medir. Quizá lo use Mixarr, sin confirmar | No | Etiquetas | Sí |
| `track.getInfo` con `username` | Da `userplaycount` según mymusicreco `[C]`. Sin medir | Sin comprobar | Metadatos | Sí |
| Estaciones `/player/station/...` | **Funcionando en producción** `[C]`, sin garantía | No | Canciones | **No, según el texto.** §3.3 |
| Página web de recomendaciones de usuario | **No verificada:** no encontré fuente ni proyecto que la use | ¿? | ¿? | Scraping prohibido `[O]` |
| `/api/radio`, `/api/playlists` | `[LITERAL]` *«DEPRECATED»* `[O, d-terms:257]` | | | Ya no existe |

### 3.2 Qué son las estaciones

- **Forma** `[C]+[T]`: JSON con `playlist[]`; cada elemento lleva `name`, `artists[].name`, `duration`, `url` y `playlinks[]` (`id`, `url`, `source`, `affiliate`). **Trae enlace de YouTube.** Según Explo #135, sin ID de ListenBrainz.
- **Significado, con fuentes viejas** `[T]`: una guía de estilo de Last.fm citada en [un bug de 2011](https://bugs-archive.lyrion.org/bug-17261.html) describe *Mix* como biblioteca + música nueva y *Recommended* como música nueva. **Sin descripción oficial actual.** Podrían corresponder a Daily (`mix`) y a Discovery (`recommended`) `[I]`.
- **Sin verificar:** tamaño de cada respuesta (NavidroFM consulta repetidamente, y re-command pone tope 100), comportamiento con perfil privado, calidad con cuentas pequeñas como la del owner, si `recommended` excluye de verdad lo oído, y si bloquean un servidor que lo pida para varios usuarios. **Ningún issue encontrado valora la calidad.**

### 3.3 Por qué las condiciones la excluyen

- **API ToS 2.6** `[O]`: *«You agree to only use Last.fm's web services as documented»* y *«You must not gather any other data from Last.fm in any other way.»*
- **Site ToS** `[O, d-terms:145-146]`: 6.3 prohíbe *«any automated use of the system, such as scripts»*; 6.7, *«spidering, "screen scraping," "database scraping,"»*.
- **NavidroFM y re-command incumplen ese texto** `[I]`, y el User-Agent de navegador de ambos imita al reproductor web. No encontré ninguna reacción de Last.fm contra ellos, cosa que **no** equivale a permiso.
- **Riesgos** `[I]`:
  - rotura sin aviso, sin contrato ni código de error;
  - con una clave registrada para el mismo sitio, 9.2 permite cancelar el acceso «with or without cause», también scrobbling y conexión;
  - Melora no es un script personal: es un servidor multiusuario.
- **Otro caso, menor:** Navidrome baja la página HTML del artista para leer `og:image` `[C]`, también fuera de la API. Su comentario menciona un posible *bot challenge*, indicio de que `www.last.fm` puede frenar a los robots `[I]`.

---

## 4. Patrones que se repiten

| Paso | Lo habitual | Variantes |
|---|---|---|
| **Punto de partida** | Top artistas o recientes | Lidify: artistas de la biblioteca, al azar. DiscoveryLastFM: ≥ 20 escuchas en 3 meses. mymusicreco: 15 de 40. Navidrome, Navis y palette: **una sola semilla** por petición |
| **Expansión** | **Un salto** de `artist.getSimilar`. **Ningún proyecto leído da dos saltos** | 20-30 por semilla; 4-5 si es relleno |
| **De artista a canción** | `artist.getTopTracks`, los primeros | 3 (Navis, palette), 6-8 (mymusicreco), máx(n, 20) con peso (Navidrome) |
| **Excluir lo conocido** | Conjunto de nombres normalizados | mymusicreco además comprueba `userplaycount = 0`. NavidroFM y re-command no excluyen por escuchas |
| **Orden** | **El de Last.fm, o al azar** | Sólo mymusicreco y Navidrome puntúan. DiscoveryLastFM usa un umbral de `match`, no un orden |
| **Cantidad** | 20-30 pistas | Pocas por artista. Intercalar artistas es común |
| **Refresco** | Por cron, sustituyendo | Semanal (NavidroFM). Estable por semana ISO (mymusicreco) |

El dueño de tunes-player lo resume: *«Everyone builds recommendations the same way»*, semillas, similares, ordenar y expandir `[T]`.

**Lo que no se repite:** Deep Cuts y penalización explícita por rotación: no aparecen en ningún código leído. La agrupación de Daily sólo en mymusicreco.

---

## 5. Contraste con nuestras mediciones: `track.getSimilar`

**Otros lo reportan, y en las mismas fechas:**

| Fuente | Qué dice |
|---|---|
| [Navis #120](https://github.com/Porthorion/Navis/issues/120) `[T]` | `{"similartracks":{"track":[]}}` **«for most tracks from about 2015 on»**: Blinding Lights, Starboy, Anti-Hero, Shape of You. `artist.getSimilar` da 10-20. El dueño dice que antes funcionaba con casi todo. Con sus 43 semillas, **30 caían a su último recurso antes del arreglo y 9 después** |
| [palette #196](https://github.com/thientran01/palette/pull/196) `[T]` | Cero similares en las cuatro semillas, con la clave aceptada |
| [navidrome #6290](https://github.com/navidrome/navidrome/issues/6290) `[T]` | Vacío para «Act», con datos de artista presentes. Sin respuesta de mantenedores; PR #6314 abierto |

**Encaja con R1** `[M]`: 11 de 11 con resultados hasta 2013 (*Get Lucky*) y vacíos desde 2019 (*bad guy*). El corte «sobre 2015» de Navis cae en el hueco que no medimos. Años de publicación: conocimiento general, no medidos.

**Causa: desconocida.** No encontré declaración oficial, y la ficha `[O]` no lo menciona. Que todos los reportes sean de octubre de 2026 y que Navis diga que «antes funcionaba» apunta a un cambio reciente, quizá aún en curso `[I]`. Si es así, también podrían vaciarse las antiguas: **sin datos para afirmarlo**.

**Cómo lo resuelven:** Navis, palette y Navidrome preguntan primero por la pista y caen a artista + top. Navis añade reintento con título limpio y un TTL corto para los vacíos, para no fijar un vacío 24 h. **Cuidado con leerlo como aval:** los tres ya tenían esa llamada antes de que fallara, y su caída es un arreglo sobre lo existente. No encontré ningún proyecto que la adopte de nuevo sabiendo del fallo.

---

## 6. Contraste con M23b (§0.3 y §3)

### 6.1 Coincide con lo que hacen los demás

- **La base es la correcta:** `artist.getSimilar` + `artist.getTopTracks`, un salto (DM-35), excluir conocidas, caché larga. Referencia: mymusicreco cachea similares 30 d y top 7 d; DM-34 pone top a 30 d.
- **Volumen comparable:** 10 pistas por artista (hay 3-8) y 25 semillas × 20 similares (hay 7-15 × 20-30). Algo por encima, sin ser raro.
- **Lo que Last.fm decide sigue siendo lo que el owner quiere:** quién se parece a quién y qué canciones son las representativas. **M23b no calcula similitud, así que no es un motor de recomendaciones en ese sentido.**
- **DM-33 (no usar `track.getSimilar`) es coherente con los datos:** vacío en 5 de 16 `[M R1]` y en las recientes de otros tres proyectos.

### 6.2 Más lógica propia que los demás

| Pieza | Comparación | Juicio |
|---|---|---|
| **Puntuación de 6 componentes** (§3.2) | Los proyectos usan el orden de Last.fm, azar o un umbral. Incluso mymusicreco usa sólo `match × afinidad de etiquetas / rango` | **Lo más sobrado.** Sin ninguna medición que muestre que mejora un orden `match × peso`. Es lo primero a recortar si se quiere «no hacer motor» |
| **Agrupación por grafo de Daily** (§3.3) | Sólo mymusicreco agrupa, y por etiquetas. Last.fm no da grupos | **Propia por necesidad**, porque el owner pidió los Daily (D-303.6). Lo que se puede discutir es el método |
| **Deep Cuts** (§3.5) y **Quick picks** (§3.7) | Sin equivalente | Decisiones de producto, no exceso técnico. Ya dichas como propias |
| **Rotación** −15/−8 (§3.2) | Los demás sustituyen la lista entera | Discutible en cuentas pequeñas. Pendiente de `show` |

### 6.3 Vías no aprovechadas

1. **`track.getSimilar` como primera opción, con caída a artista.** Es lo que más se acerca al «si escuchas la canción X, te puede gustar la canción B». El precedente existe (§5), con TTL corto para vacíos. **Antes habría que medir qué fracción de las pistas reales del owner devuelve vacío:** R1 no usó su historial, aunque *The Scarecrow* de Avantasia dio 50 y *Power Train* de Majestica dio 0. **Contra:** posible degradación en curso (§5) y una lectura más por semilla.
2. **`tag.getTopTracks`:** medido, y sólo en mymusicreco. Podría rellenar un Daily corto o Discovery en cuentas pequeñas.
3. **`track.getInfo.userplaycount`:** comprobación final de «nunca oída». Poco valor con 487 escuchas, porque la lista ya está entera; más con cuentas enormes. Una llamada por candidato.
4. **Umbral de `match`** (DiscoveryLastFM ≥ 0,46). M23b sólo pondera. R2 midió mínimos de 0,055: sin suelo, un artista poco afín puede entrar si faltan candidatos. Calibrable con `show`.
5. **Estaciones:** la única forma de que Last.fm elija las canciones, que es lo que el owner describe. **Las condiciones la excluyen**; no se contempla sin que él lo decida explícitamente.

### 6.4 Conclusión

**El diseño es razonable en su base y coincide con la práctica.** Sus diferencias son de dos clases: las que vienen de pedir mixes tipo Spotify, que ningún otro proyecto maduro intenta y que por eso no tienen referente, y la puntuación compuesta, que excede lo necesario sin evidencia a favor. DM-33 es defendible; recuperar la similitud por pista sería una mejora condicionada a medir primero.

---

## 7. No encontrado o sin verificar

- Declaración oficial sobre `track.getSimilar` y fecha de retirada de `user.getRecommendedArtists`. El MR de Rhythmbox no cargó entero: lo citado viene del fragmento de búsqueda.
- Código de Mixarr, Digarr, Plex-Track-Manager y cratedigger: las rutas probadas de la API de GitHub dieron 404 o no se leyó.
- Reacción de Last.fm contra quien use las estaciones; calidad de sus resultados; su descripción oficial.
- Fuera de alcance, pero visto: muchos de estos proyectos prefieren **ListenBrainz** como fuente, y un comentario en Explo #135 afirma que no genera listas semanales en muchas cuentas desde mediados de septiembre de 2026 `[T]`. No se investigó.
