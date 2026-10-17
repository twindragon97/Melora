# M10 — Paquete de prueba del owner (versión 2)

> Preparado el 2026-10-17. La versión 1 tenía las pruebas 1-15; esta añade lo
> que pediste al probarla: **guardar álbumes y seguir artistas de YouTube
> Music** (D-199 a D-207) y la **limpieza del catálogo de ejemplo** (D-202). El
> árbol que pruebas está revisado y auditado entero, incluidos todos los
> arreglos posteriores a cada revisión (`docs/specifications/m10-saves.md`,
> `m10-external-library.md`; restos en `docs/improvements.md` §25 y §26).

## 1. Lo que M10 añade, en una frase

**Tu biblioteca, de verdad.** El corazón guarda en tu servidor, puedes guardar
álbumes y seguir artistas —también los de YouTube Music, que se abren siempre al
día—, y Liked Songs, Albums y Artists dejan de ser atrezo.

## 2. Lo que ya está comprobado por mí

| qué | resultado |
|---|---|
| servidor | unitarias y arquitectura **2171** verdes; integración entera **verde** sobre el árbol final (cifra en §2.1) |
| cliente | **1698** verdes; `flutter analyze` limpio |
| revisión y auditoría, primera parte (pruebas 1-15) | todo arreglado y re-revisado: **PASS** (detalle en la versión 1, commit `62a3194`) |
| revisión y auditoría, ampliación | seis encargos en paralelo, todos **PASS**. Lo más serio lo medí yo contra YouTube Music: en las **colaboraciones** el nombre llega como «Lady Gaga & Bradley Cooper» aunque el canal es el de Lady Gaga, y ese nombre se habría quedado atado a su canal para siempre. Arreglado. Las re-revisiones encontraron además un bucle infinito de reintentos en MusicBrainz introducido por un arreglo, y una prueba de arquitectura debilitada por mí. Todo arreglado y re-revisado: **PASS** |
| arranque real | al reconstruir, el **worker no arrancaba**: le faltaba `httpx` en la imagen (sólo estaba en desarrollo, así que ninguna prueba lo veía). Arreglado, con una prueba nueva que lo impide |
| tu base | migraciones `0029` y `0030` aplicadas. Catálogo de ejemplo **retirado** (45 canciones, 7 álbumes, 4 artistas); tus 3 likes, 8 escuchas, 12 canciones en playlists y 13 audios **intactos** |
| identidad de artistas | **AC/DC**, **Avantasia** y **Led Zeppelin** identificados por su canal de YouTube Music (los mismos que medí). Queen aún no: no tiene nada descargado |
| api viva | resumen con 6 contadores (`liked 3 · playlists 2`, el resto 0); listas de YouTube Music vacías; identificador mal formado 422; la página de **AC/DC** en YouTube Music ofrece **Follow** y la de un álbum suyo **Save** — **sin escribir nada** |
| MusicBrainz | **apagado**: falta tu correo en el `.env` (§7) |
| builds | APK nuevo instalado en el emulador (hay que volver a abrir la app). Windows: la abierta es la anterior; pendiente de que la cierres (§7) |

### 2.1 Batería de integración final

**1007 verdes, 1 saltada** (la de mutación de esquema, que pide una variable
aparte), salida 0, en 17 min 45 s, sobre `0d4ff12`: el código del servidor no ha
cambiado desde `858a936`, lo posterior es sólo documentación.

## 3. Lo que decidiste (resumen)

Primera parte:

- **Corazón**, como el prototipo; «Add to playlist» sigue en el menú (D-185).
- Like también a canciones **sin audio** (D-186); **no** a canciones de YouTube
  Music: primero Download (D-188).
- Liked Songs: **lo último arriba**, vistas recordadas, Play y Shuffle (D-187).
- **Catalogue retirado** (D-189) y, ahora, **su contenido de ejemplo también**
  (D-202).
- Home de escritorio con Liked y tus álbumes (D-190); «Recently added» por
  fecha (D-191); like en móvil desde reproductor, mini y ⋯ (D-192).
- Todo se sincroniza **al abrir** (D-195); Liked Songs en **Recently played**
  (D-196); el perfil cuenta tus likes (D-197).

Ampliación:

- **Seguir a un artista de YouTube Music** guarda un acceso directo a su página,
  que se carga **al día** cada vez (D-199).
- **Guardar un álbum de YouTube Music** sólo te afecta a ti: aparece en tu
  Albums y abre su página viva; **no** entra en el catálogo (D-207, que sustituye
  a D-200).
- Los botones están en la **cabecera de la página**, no en la fila de Search
  (D-203).
- **El mismo artista** seguido desde tu servidor y desde YouTube Music sale en
  **una sola tarjeta**, que abre la página viva (D-205). Se reconoce por su
  **identificador de YouTube Music** y por **MusicBrainz**; **nunca sólo por el
  nombre** (D-204, D-206).
- MusicBrainz usa **tu correo** como contacto, que pones tú en el `.env` (D-208).

**Cómo llegar a un álbum real**: **buscando** («AC/DC», «Avantasia», «Led
Zeppelin», «Queen»), desde **History** o desde «Go to album» de una canción.
Para las pruebas 3 y 4 usa una canción real que aún muestre **Download**.
Algunas tarjetas de Home móvil siguen siendo de ejemplo.

## 4. Qué probar

En **Windows** y **Android**.

### 4.1 Primera parte (igual que en la versión 1)

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 1 | Con una canción sonando, pulsa el **corazón** (reproductor, mini o barra de escritorio) | se rellena, sale «Added to your Liked Songs» y la canción está en **Liked Songs**; el contador sube |
| 2 | Vuelve a pulsarlo | se vacía, sale de Liked Songs |
| 3 | En la página de un álbum real, dale like a una canción **sin audio** desde el menú ⋯ de la fila | entra en Liked Songs con su estado; tocarla ofrece la descarga |
| 4 | En **Liked Songs**, pulsa **Download** en esa canción | la fila avanza sola hasta poder reproducirse, **sin perder el corazón** |
| 5 | En Liked Songs: **Play**, **Shuffle**, y cambia la vista; cierra y abre la app | la cola dice «Playing from» **Liked Songs**; la vista se recuerda |
| 6 | Escucha algo **desde Liked Songs** la mitad o 4 minutos | aparece la tarjeta **Liked Songs** en Recently played de Home |
| 7 | En la página de un álbum de tu servidor, **Save album**; en la de un artista, **Follow** | «Saved» y «Following»; salen en **Albums** y **Artists** y en «Recently added» |
| 8 | Quita el guardado y el seguimiento | salen de Albums, Artists y «Recently added» |
| 9 | En Albums, cambia a «By artist»; cierra y abre la app | ordenado por artista y recordado |
| 10 | Haz un like o un guardado en **un** dispositivo y abre la misma pantalla en el **otro** | ya se ve |
| 11 | En Search, una **canción** de YouTube Music («Not on your server yet») | **no** ofrece like |
| 12 | Biblioteca | ya no está **Catalogue**; contadores reales (un guion mientras cargan) |
| 13 | Home de **escritorio** | el acceso «Liked songs» con tu número y tus álbumes guardados |
| 14 | Perfil (móvil) y ajustes (escritorio) | la cifra es tu número de likes |
| 15 | Entra con **otro usuario**, si lo tienes | no ve nada tuyo |

### 4.2 Ampliación: YouTube Music en tu biblioteca

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 16 | En Search, abre un **artista** de YouTube Music que no esté en tu servidor y pulsa **Follow** | pasa a «Following» al momento; sale en **Library → Artists** con subtítulo «Artist» |
| 17 | Toca su tarjeta en Artists | abre su **página de YouTube Music** con sus discos actuales |
| 18 | En Search, abre un **álbum** de YouTube Music y pulsa **Save** | «Saved»; sale en **Library → Albums** con su artista; tocarlo abre su página |
| 19 | Comprueba que ese álbum **no** aparece como álbum de tu servidor (Search → «On your server») | no aparece: guardarlo sólo te afecta a ti |
| 20 | Contadores de la biblioteca y «Recently added» | incluyen lo que sigues y guardas de YouTube Music |
| 21 | Sigue a **AC/DC** desde Search (la de YouTube Music) **y** desde la página de AC/DC de tu servidor | **una sola tarjeta** AC/DC en Artists, que abre la página de YouTube Music; el contador cuenta **uno** |
| 22 | Deja de seguir AC/DC desde **una** de las dos páginas | la tarjeta desaparece y la otra página también dice «Follow» al volver a abrirla |
| 23 | Descarga desde Search una canción de **AC/DC**, **Avantasia** o **Led Zeppelin** que no tengas | se descarga con el artista **que ya tenías**: no aparece un segundo AC/DC |
| 24 | Descarga una canción en **colaboración** (p. ej. «Shallow», Lady Gaga y Bradley Cooper) | el artista nuevo se llama **Lady Gaga**, no «Lady Gaga & Bradley Cooper» |
| 25 | Quita el Follow y el Save de las pruebas 16 y 18 | salen de Artists y Albums |
| 26 | Haz 16 en un dispositivo y abre Artists en el otro | ya sale |
| 27 | Con **otro usuario**, si lo tienes | no ve lo que sigues ni lo que guardas de YouTube Music |

## 5. Desviaciones que decides tú

Primera parte:

1. **Play y Shuffle** en Liked Songs (el prototipo no los tiene).
2. Liked Songs con **lo último arriba**.
3. **Corazón** en vez del «+» de Spotify.
4. Un solo aviso de error: «Couldn't update your library. Try again.»
5. Textos «Save»/«Saved» y «Follow»/«Following».
6. «Recently added» con artistas y playlists, **4 tarjetas**.
7. Catalogue retirado **sin sustituto** hasta el Home de recomendaciones.
8. La tarjeta Liked Songs **se queda** en Recently played aunque quites todos tus
   likes.
9. El vacío de Liked Songs del móvil también en escritorio.
10. Volver a dar like a algo que ya estaba **no lo sube** en Liked Songs.
11. Sin permiso, o con una canción externa, el corazón **no se pinta**.
12. Guardar o seguir **no** muestra aviso de éxito.
13. Mientras llega el resumen, los contadores muestran **un guion**.
14. Las pantallas de **ejemplo** ya no ofrecen guardar ni seguir.

Ampliación:

15. Artista de YouTube Music en Artists: subtítulo «Artist», **sin** número de
    álbumes ni foto.
16. Su nombre es el **del momento de seguirlo**; en la tarjeta única de un
    artista seguido de las dos formas manda el nombre de tu servidor.
17. Si guardas el **mismo disco** desde tu servidor y desde YouTube Music, salen
    **dos tarjetas** (no hay forma fiable de saber que es el mismo álbum).
18. Si YouTube Music **no encuentra** el artista o el álbum, el servidor responde
    «proveedor no disponible» (no distingue «no existe» de «caído»): la app
    vuelve atrás y avisa igual.
19. Una canción descargada **sin** identificador fiable del artista (p. ej. un
    videoclip, o un crédito que no confirma el canal) crea un artista **nuevo**,
    aunque se llame igual que otro (D-206).
20. Si eliges la versión **a mano** («Needs your pick»), no se guarda el
    identificador del artista (sólo en la coincidencia automática).
21. Una canción en **colaboración** muestra sólo al **artista principal** (en
    «Shallow», Lady Gaga); los demás créditos no se guardan. Antes salía un
    artista inventado «Lady Gaga & Bradley Cooper». Acreditar a todos queda en
    `docs/improvements.md` §26.23.

## 6. Límites conocidos, no los reportes

- **Tocar una fila** de Liked Songs suena esa canción en contexto Liked.
- Liked Songs, Albums y Artists cargan **todas sus páginas** al abrirse.
- En History y Search una fila **no cambia sola** tras pulsar Download.
- Lo que hagas en otro dispositivo se ve al **volver a abrir** la pantalla (tiempo
  real en M19).
- Dejar de seguir desde la página de YouTube Music un artista que **sólo** seguías
  en tu servidor deja su tarjeta hasta que vuelvas a abrir Artists.
- **Queen** no está identificado hasta que descargues algo suyo con audio oficial.
- Con MusicBrainz apagado, sólo se unen artistas por el identificador de YouTube
  Music.
- Sin carátulas todavía.

## 7. Antes de probar

**MusicBrainz (opcional).** Abre el `.env` del servidor en el Bloc de notas,
añade al final, **en una línea nueva**, `MELORA_MUSICBRAINZ_CONTACT=tu@correo`,
guarda y reinicia el worker:

```powershell
notepad "C:\Users\Joel\Documents\Melora\MeloraServer\.env"
```

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer; docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d worker
```

Sólo letras ASCII normales: con tildes o caracteres raros el worker no arranca, a
propósito.

**Windows.** La app que tienes abierta es la **versión anterior**: sirve para
las pruebas 1-15, no para 16-27. Ciérrala y avísame y la compilo y te la abro; o
compílala tú:

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraClient; $env:VCToolsVersion = "14.44.35207"; flutter build windows --release
```

**Android.** El APK nuevo está instalado en el emulador; al reinstalar se cerró
la app, así que **vuelve a abrirla**.

## 8. Lo que cierra M10

Que las veintisiete pruebas te salgan bien en las dos plataformas, tu decisión
sobre las desviaciones de §5 y tu **APROBADO**. Lo que arregle después de tu
prueba vuelve a revisión y auditoría antes del APROBADO.
