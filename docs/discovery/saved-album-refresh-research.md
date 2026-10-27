# Álbum guardado que cambia en origen: cómo lo hace Spotify (y otros)

Investigación para **D-257 punto 3**, según `.claude/rules/look-at-spotify-first.md`.
Verificado el **2026-10-27**. Sin autenticar ninguna cuenta; sólo documentación pública y foros.

Leyenda de fuentes: **[O]** oficial (soporte del fabricante, docs de desarrollador) · **[C]** foro de la comunidad de
Spotify (moderadores/voluntarios «Star», no artículo de soporte) · **[T]** terceros.

## 1. Spotify: estructura (consistente entre fuentes)

**El guardado es una referencia al objeto vivo del catálogo, no una copia.** [O]
- `GET /me/albums` devuelve por cada guardado sólo `added_at` (propio del usuario) más el **objeto álbum completo
  actual** del catálogo (`tracks`, `total_tracks`, `images`, `restrictions`…). Lo único del usuario es la relación
  y la fecha. Guardar es `PUT /me/albums?ids=…`: se guarda un **id**.
- La disponibilidad se calcula en el momento y por mercado: `restrictions.reason` ∈ `market | product | explicit`;
  un álbum está disponible en un mercado si **al menos una** pista lo está; con `market` la pista trae `is_playable`.
- **Track relinking:** si una pista no está disponible en tu país pero hay otra versión enlazada, el cliente
  reproduce esa y la API la devuelve con `linked_from` apuntando al original. Si no hay versión, `is_playable: false`.

| Caso | Qué ve el usuario | Fuente |
|---|---|---|
| Se añade una pista al mismo id | Aparece sin más, porque se lee el objeto vivo. Sin aviso. | inferido de [O] (referencia viva); no hay documento que lo diga explícitamente |
| Pista sustituida por remaster/otra versión | Si se enlaza (relinking), suena la otra versión **sin aviso**; si no, la original queda gris | [O] relinking; [C] |
| Pista retirada o restringida por región | **Se queda en el álbum, en gris, no reproducible.** Los ajustes «Show unplayable songs» (móvil) / «Show unavailable songs in playlists» (escritorio) permiten mostrarlas u ocultarlas. Puede volver si vuelve la licencia | [C] varios hilos, [T] |
| Reedición con id nuevo | El guardado **sigue apuntando al id viejo**. No migra a la nueva edición; la página del artista puede mostrar sólo la nueva y esconder la vieja, que sigue en la biblioteca y a veces sigue sonando. Una idea de la comunidad para actualizar al deluxe no se implementó | [C] |
| Álbum retirado del todo | Se queda en la biblioteca, gris/no reproducible; usuarios reportan que a veces **desaparece sin aviso**. Comportamiento no documentado oficialmente | [C], [T] (Roon: «you are never told about it») |

**Señal de «álbum actualizado»: ninguna.** No he encontrado ni en docs ni en foros ningún aviso de cambio; todas las
fuentes coinciden en que los cambios son silenciosos.

Puede variar por versión: el nombre y la ubicación del ajuste de «canciones no disponibles», si se oculta o se
muestra en gris por defecto, y si un álbum retirado desaparece o se queda gris. No hay artículo de
support.spotify.com que lo fije; la explicación «gris = no disponible en tu país por licencias» viene de
moderadores de la comunidad.

## 2. Otros servicios (breve)

- **Apple Music** [O]: la biblioteca guarda **sus propias entradas** (más parecido a una copia). Una canción retirada
  del catálogo queda **en gris con la etiqueta «No Longer Available»**; la solución oficial es borrar esa entrada
  y volver a añadirla desde el catálogo si sigue existiendo. Otros grises: filtro Clean (explícitas), canciones
  ocultas, región. Un artículo de terceros [T] dice que cuando el proveedor edita un álbum hay que quitarlo y volver
  a añadirlo, o sea que la copia de la biblioteca **no se actualiza sola**; la página oficial no lo menciona.
- **YouTube Music** [T]: no hay página oficial encontrada. Los foros (Sonos) describen pistas en gris al caducar los
  derechos, igual que en Spotify.
- **Deezer** [T]: sólo páginas de Bose: pista en gris si no está en tu región o se retiró del catálogo. Nada oficial.

## 3. Recomendación para D-257 punto 3

1. **El modelo no coincide del todo con Spotify:** allí el guardado es un id que apunta al catálogo vivo y nunca
   está desfasado. La copia de Melora con refresco en segundo plano se parece más a un caché del catálogo vivo, y es
   una solución **propia**. Es razonable porque YouTube no se consulta al abrir. Lo que se ve tras el refresco sí
   imita a Spotify: los cambios se aplican sin avisar.
2. **Pistas que desaparecen en origen: mantenerlas y marcarlas, no ocultarlas ni borrarlas.** Que se queden en su
   posición con un estado «no disponible en origen», que es lo que hacen Spotify (gris) y Apple («No Longer
   Available»). Si ya hay audio descargado en el servidor, la pista sigue sonando: es la ventaja de tenerlo en
   casa. Y no se borra nunca por un refresco, porque la desaparición puede ser temporal.
3. **Reedición con id nuevo:** no migrar automáticamente; el guardado sigue en el álbum viejo, como en Spotify.
4. **Intervalo:** el mes vale para las altas y los cambios de metadatos. Spotify no tiene intervalo porque lee en
   vivo, así que la referencia es «siempre fresco». Propuesta propia: refrescar también, con límite de frecuencia,
   cuando una reproducción o descarga **falle** contra YouTube. Así, una retirada se marca cuando importa, sin
   bajar el intervalo general.

## Fuentes

Oficiales:
- Spotify Web API, Get User's Saved Albums: https://developer.spotify.com/documentation/web-api/reference/get-users-saved-albums
- Spotify Web API, Track Relinking: https://developer.spotify.com/documentation/web-api/concepts/track-relinking
- Apple, canciones que faltan o en gris: https://support.apple.com/en-us/HT204406

Comunidad de Spotify (moderadores/voluntarios, no soporte oficial):
- https://community.spotify.com/t5/Content-Questions/Greyed-Out-Songs/td-p/1497670
- https://community.spotify.com/t5/Content-Questions/What-happens-to-your-playlist-when-a-song-becomes-unavailable/m-p/5326366/highlight/true
- https://community.spotify.com/t5/Content-Questions/playlist-not-available/m-p/5341359
- https://community.spotify.com/t5/Content-Questions/Missing-music-from-albums/td-p/4396644
- https://community.spotify.com/t5/Your-Library/IDEA-Merge-Album-Versions/m-p/5726714
- https://community.spotify.com/t5/Other-Podcasts-Partners-etc/Spotify-routinely-removes-Liked-Songs-from-albums/td-p/5091647
- https://community.spotify.com/t5/Subscriptions/Album-grayed-out-and-unavailable-for-playback/m-p/2587832/highlight/true

Terceros:
- Digital Music News (ajuste de canciones no reproducibles): https://www.digitalmusicnews.com/?p=268332
- Headphonesty: https://www.headphonesty.com/2023/11/songs-not-available-on-spotify/
- Roon, retiradas silenciosas: https://community.roonlabs.com/t/pink-floyd-albums-from-qobuz-no-longer-available/301142
- Sir Apfelot (Apple Music): https://sir-apfelot.de/en/apple-music-why-are-songs-and-albums-suddenly-no-longer-available-58354/
- Sonos (YouTube Music): https://en.community.sonos.com/components-architectural-228999/why-are-some-youtube-music-songs-in-my-list-unavailable-to-play-6870595
- Bose (Deezer): https://support.bose.co.uk/article/bose-smart-soundbar-deezer-tracks-are-missing-grayed-out-or-do-not-play
