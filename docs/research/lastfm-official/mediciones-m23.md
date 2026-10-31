# M23 · Mediciones reales de lecturas de Last.fm

Salida de `MeloraServer/tools/measure_lastfm_reads.py` ejecutado por el owner el 2026-10-31. Sólo GET, sin sesión ni firma.
Lo medido aquí manda sobre lo que `docs/discovery/m23-lastfm-reads.md` §7 dejaba sin verificar. Es una foto de un día con una
muestra pequeña: vale como forma, no como tasa.

## R1 · `track.getSimilar` (`limit=50`)

| Pista | n | `match` | `mbid` |
|---|---|---|---|
| AC/DC · Back in Black | 50 | 0,145..1 | 48 % |
| Led Zeppelin · Stairway to Heaven | 50 | 0,212..1 | 44 % |
| Queen · Bohemian Rhapsody | 50 | 0,167..1 | 50 % |
| Michael Jackson · Billie Jean | 50 | 0,058..1 | 62 % |
| Nirvana · Smells Like Teen Spirit | 50 | 0,115..1 | 72 % |
| Radiohead · Creep | 50 | 0,105..1 | 66 % |
| Avantasia · The Scarecrow | 50 | 0,197..1 | 100 % |
| Eminem · Lose Yourself | 50 | 0,094..1 | 82 % |
| Adele · Rolling in the Deep | 50 | 0,042..1 | 54 % |
| Daft Punk · Get Lucky | 50 | 0,061..1 | 68 % |
| Imagine Dragons · Radioactive | 50 | 0,102..1 | 72 % |
| Majestica · Power Train | **0** | | |
| The Weeknd · Blinding Lights | **0** | | |
| Dua Lipa · Levitating | **0** | | |
| Harry Styles · As It Was | **0** | | |
| Billie Eilish · bad guy | **0** | | |

- **Vacío con HTTP 200 y sin error** en las cinco más recientes. El guion puso *Power Train* en el grupo 2010, pero la app la muestra como de 2025.
- *bad guy* es de 2019, así que el corte no es exactamente 2020. Causa no medida.
- **`match` va de 0 a 1,** frente al 10,95 del ejemplo oficial.

## R2 · `artist.getSimilar` (`limit=50`)

Sano en los ocho: AC/DC, Led Zeppelin, Queen, Michael Jackson, Nirvana, Radiohead, Avantasia y Eminem. Siempre 50 resultados, `match` hasta 1
y mínimo entre 0,055 y 0,455, `mbid` entre 86 y 98 %, imagen con URL en 49-50 de 50. Que la imagen sea útil no está medido.

## R3 · Profundidad de `artist.getTopTracks` (Led Zeppelin)

| Petición | n | `total` | `mbid` |
|---|---|---|---|
| `limit=50` | 50 | 245879 | 100 % |
| `limit=200` | 200 | 245879 | 90 % |
| `limit=1000` | 1000 | 245879 | 34 % |
| `limit=2000` | 2000 | 245879 | 21 % |
| `limit=50 page=50` | 50 | 245879 | 4 % |

Cuanto más hondo, menos `mbid`, así que `mbid` no sirve como identidad más allá de las primeras decenas.

## R4 · Etiquetas

- `artist.getTopTags`: 10 elementos, claves `count,name,url`. **Trae `count`.**
- `tag.getTopTracks` (`power metal`, `limit=50`): 50 elementos, sin `count`.

## R5 y R6 · Errores

| Caso | HTTP | Error |
|---|---|---|
| `track.getSimilar` de pista inexistente | **200** | 6 |
| `artist.getTopTracks` de artista inexistente | **200** | 6 |
| `user.*` de usuario inexistente, salvo el siguiente | 404 | 6 |
| `user.getTopTags` de usuario inexistente | **200** | ninguno, n=0 |

El código HTTP no basta: hay que leer `error` en el cuerpo, y `user.getTopTags` vacío no prueba que el usuario exista.

## R6 · Lecturas `user.*` con una cuenta real

| Método | n | `total` | `mbid` |
|---|---|---|---|
| `user.getTopArtists` `overall` | 21 | 21 | 95 % |
| `user.getTopArtists` `3month` | 9 | 9 | 89 % |
| `user.getTopArtists` `7day` | 4 | 4 | 75 % |
| `user.getTopTracks` `1month` | 16 | 16 | 19 % |
| `user.getRecentTracks` `limit=200` | 200 | 487 | 81 % |
| `user.getRecentTracks` `limit=1000` | 487 | 487 | 85 % |
| `user.getLovedTracks` `limit=1000` | 61 | 61 | 87 % |
| `user.getTopTags` | 1 | | 0 % |

- `user.getRecentTracks` devolvió más de 200, el máximo documentado. Se mide con 487, así que el tope real no está visto.
- **`user.getTopTags` no sirve para Genre:** sólo una etiqueta. Hay que sacar el género de las etiquetas de los artistas.
- **La cuenta del owner es pequeña:** 21 artistas y 487 escuchas. Con 4 artistas en 7 días y 9 en 3 meses, puede no dar para 6 Daily Mix.
- `user.getInfo`, claves: `playcount,playlists,album_count,bootstrap,url,country,name,artist_count,age,track_count,subscriber,image,registered,realname,gender,corrections,type`.

## R7 · Cabeceras

Sin `cache-control`, `expires`, `age`, `etag`, `last-modified` ni `retry-after` en ningún método. La caché la decide Melora, dentro de los términos.

## R8 · Formas, `from`, `autocorrect`, objeto suelto y POST sin firma

**Formas (claves y tipos, sin valores).** Casi todo número llega como cadena numérica; `artist.getTopTags.count` es el único entero visto.

```text
user.getTopArtists   topartists.artist[]: streamable, image[]{size,#text}, mbid, url, playcount, @attr{rank}, name
                     topartists.@attr: user, totalPages, page, total, perPage
user.getTopTracks    toptracks.track[]: streamable{fulltrack,#text}, mbid, name, image[], artist{url,name,mbid}, url, duration, @attr{rank}, playcount
                     toptracks.@attr: user, totalPages, page, perPage, total
user.getRecentTracks recenttracks.track[]: artist{mbid,#text}, streamable, image[], mbid, album{mbid,#text}, name, url, date{uts,#text}
                     recenttracks.@attr: user, totalPages, page, total, perPage
user.getLovedTracks  lovedtracks.track[]: artist{url,name,mbid}, date{uts,#text}, mbid, url, name, image[], streamable{fulltrack,#text}
                     lovedtracks.@attr: user, totalPages, page, total, perPage
artist.getSimilar    similarartists.artist[]: name, mbid, match, url, image[], streamable
                     similarartists.@attr: artist
artist.getTopTags    toptags.tag[]: count(int), name, url
                     toptags.@attr: artist
```

- **El artista cambia de forma según el método:** `{url,name,mbid}` en `getTopTracks` y `getLovedTracks`, `{mbid,#text}` en `getRecentTracks`.
- **`streamable` también:** cadena en artistas y `getRecentTracks`, objeto en `getTopTracks` y `getLovedTracks`.
- **`artist.getTopTags` ignoró `limit=5`:** devolvió 10.
- `user.getRecentTracks` con `from` de hace 30 días y `limit=200`: 21 de 21, y el primero no era `nowplaying`. Con una pista sonando no está medido.
- **`autocorrect`, con `led zepelin`:**

| Método | `autocorrect=1` | `autocorrect=0` |
|---|---|---|
| `artist.getSimilar` | n=5, `@attr.artist` = `Led Zeppelin` | n=0, `Led Zepelin` |
| `artist.getTopTags` | n=10, `Led Zeppelin` | n=0, `Led Zepelin` |

  HTTP 200 sin error en los cuatro. Con `autocorrect=0`, un nombre mal escrito da un vacío que no se distingue de un artista sin datos.
- **Objeto suelto:** con `limit=1`, `artist.getTopTags` y `user.getLovedTracks` devuelven **lista**. Lo que documentan otros proyectos no se vio aquí; el parser debe seguir aceptando los dos.
- **POST sin firma ni `sk`:** `artist.getSimilar` da HTTP 200, n=5. **Decide DM-5:** las lecturas pueden ir por POST, con la clave fuera de la URL.

## Sin medir

- Qué devuelve una lectura `user.*` con el perfil privado.
- Tope real de `user.getRecentTracks` y de `user.getTopArtists`.
- Tasa de vacíos con una muestra grande.
