# M10 — Paquete de prueba del owner (versión 4)

> Versión 4 (2026-10-19): añade las pruebas **41-47** con los arreglos de lo que
> encontraste en la v3 (`m10-owner-findings-v3.md`): Liked Songs quedándose en
> «Queued», el aleatorio que vaciaba la cola y las etiquetas de artistas en
> Search. Sólo cambia la app; el servidor es el mismo de la v3.
>
> Preparado el 2026-10-18. La versión 1 tenía las pruebas 1-15, la 2 añadió
> 16-27 (YouTube Music en tu biblioteca) y esta añade **28-40**, lo que pediste
> al probar la 2: el **álbum de YouTube Music como «hijo» de la playlist**
> (D-209, D-214, D-215), **una sola página por artista** (D-211, D-212) y la
> **descripción del artista** (D-213). El árbol que pruebas está revisado y
> auditado entero, incluidos los arreglos posteriores a cada revisión
> (`docs/specifications/m10-v2-design.md`; restos en `docs/improvements.md` §26).
> La actualización de la documentación de contratos y ADR está en marcha y
> queda cerrada **antes** de tu APROBADO.

## 1. Lo que M10 añade, en una frase

**Tu biblioteca, de verdad.** El corazón guarda en tu servidor, puedes guardar
álbumes y seguir artistas —también los de YouTube Music, que se abren siempre al
día—, y Liked Songs, Albums y Artists dejan de ser atrezo.

## 2. Lo que ya está comprobado por mí

| qué | resultado |
|---|---|
| servidor | unitarias y arquitectura **2262** verdes; integración entera **1063** verdes, 1 saltada (la de mutación de esquema), salida 0, sobre el código final |
| cliente | **1798** verdes (salida 0, comprobada); `flutter analyze` limpio |
| revisión y auditoría, versiones 1 y 2 | **PASS** (detalle en los commits `62a3194` y `7b82437`) |
| revisión y auditoría, versión 3 | tres encargos en paralelo. La revisión del servidor **bloqueó**: el identificador de YouTube Music de un artista se olvidaba de MusicBrainz. La de la app **bloqueó**: la página del álbum no seguía las descargas que ya estaban en marcha al abrirla. La auditoría pidió no aceptar títulos con caracteres de control (un carácter nulo atascaba el envío de tus escuchas) y un límite de peticiones en la consulta nueva. Todo arreglado y re-revisado y re-auditado: **PASS** |
| revisión y auditoría, versión 4 | revisión **PASS** con un fallo nuevo que habrías notado: tras activar el aleatorio, **Anterior** dejaba de volver atrás. Arreglado (la cola recuerda lo que de verdad sonó) y re-revisado: **PASS**. Auditoría **PASS** |
| prueba intermitente | una prueba fallaba al azar tras quitar la semilla fija del aleatorio; arreglada y la batería pasada dos veces seguidas |
| fallo cazado al probar | desde un cambio de servidor de hoy, la app confundía las canciones de tu servidor con las de YouTube Music en las páginas de álbum y artista. Arreglado en la app; por eso servidor y apps se actualizan **a la vez** |
| tu base | migración `0031` aplicada (contexto de escucha «álbum de YouTube Music») |
| MusicBrainz | **encendido** con tu correo: en sus primeras vueltas resolvió e identificó a AC/DC, Avantasia y Led Zeppelin, sin conflictos |
| api viva | buscar «avantasia» da **un solo** Avantasia, identificado; su página trae descripción, «On your server» con **7** canciones tuyas y Follow; consulta de filas 200 y 422 si va mal formada; idioma mal formado 422 — **sin escribir nada** |
| builds | Windows y Android **recompiladas otra vez con la v4 y abiertas** (cerré las anteriores) |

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

Versión 3:

- Un **álbum de YouTube Music**, guardado o no, se comporta como una playlist:
  Play y Shuffle tocan lo que ya está en tu servidor y se saltan lo demás, tocar
  una canción sin descargar ofrece descargarla, y el **recuadro de estado** dice
  cuántas tienes, cuántas se descargan y cuántas faltan (D-209, D-214).
  «Download all» sale desactivado («Coming soon»), como en las playlists, hasta
  que se haga para todas las listas (D-210).
- Reproducir desde él dice **«Playing from»** y su título, y sale en Recently
  played (D-215).
- **Una página por artista**, la de YouTube Music, con una sección **«On your
  server»** con lo suyo que tienes; Search lo muestra una sola vez (D-211). Un
  artista sin canal conocido abre una **página de reserva** con lo que tienes
  suyo (D-212).
- **Descripción del artista** en el idioma de la app (hoy inglés), recortada con
  «More»/«Less» (D-213).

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
| 21 | Sigue a **AC/DC** desde su página y comprueba Artists | **una sola tarjeta** AC/DC, que abre la página de YouTube Music; el contador cuenta **uno** (desde la versión 3 ya no hay página de AC/DC «del servidor») |
| 22 | Deja de seguir AC/DC | la tarjeta desaparece |
| 23 | Descarga desde Search una canción de **AC/DC**, **Avantasia** o **Led Zeppelin** que no tengas | se descarga con el artista **que ya tenías**: no aparece un segundo AC/DC |
| 24 | Descarga una canción en **colaboración** (p. ej. «Shallow», Lady Gaga y Bradley Cooper) | el artista nuevo se llama **Lady Gaga**, no «Lady Gaga & Bradley Cooper» |
| 25 | Quita el Follow y el Save de las pruebas 16 y 18 | salen de Artists y Albums |
| 26 | Haz 16 en un dispositivo y abre Artists en el otro | ya sale |
| 27 | Con **otro usuario**, si lo tienes | no ve lo que sigues ni lo que guardas de YouTube Music |

### 4.3 Versión 3

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 28 | Abre un **álbum de YouTube Music** con canciones que ya tienes y otras que no (p. ej. uno de AC/DC o Avantasia, buscando) | salen **Play**, **Shuffle** y «Download all» desactivado con «Coming soon»; el **recuadro de estado** dice cuántas están en tu servidor y cuántas no |
| 29 | Pulsa **Play** | suenan sólo las que tienes; la cola dice **«Playing from»** y el título del álbum |
| 30 | En un álbum donde **no** tienes ninguna, pulsa Play | aviso de que aún no hay nada que reproducir |
| 31 | Toca una canción sin descargar y confirma | se descarga; la fila y el recuadro **avanzan solos** hasta poder reproducirla, sin salir de la página |
| 32 | Sal del álbum a mitad de una descarga y vuelve | sigue avanzando sola |
| 33 | Cuando las tienes todas | el recuadro de estado **desaparece** |
| 34 | Escucha algo desde ese álbum la mitad o 4 minutos y ve a Home | el álbum sale en **Recently played** y abre su página de YouTube Music |
| 35 | Busca **«avantasia»** | **un solo** Avantasia; abre su página de YouTube Music |
| 36 | En la página de **Avantasia** | arriba el bloque **About** con su descripción en tres líneas y **More**; More la despliega y **Less** la recoge; debajo **«On your server»** con tus canciones y álbumes suyos |
| 37 | Desde **Search**, abre Avantasia; prueba también «Go to artist» desde una canción suya y su tarjeta en Artists | abre la página de **YouTube Music**. Desde Search, Atrás vuelve a Search sin cambiar de pestaña (comprobado con el router real); desde Liked o Library no lo he medido: si Atrás falla ahí, repórtalo |
| 38 | Busca **«queen»** | sale **dos veces** (todavía no está identificado, desviación 27). Abre el de «On your server»: **página de reserva** con su nombre, tu canción (Bohemian Rhapsody), Follow y sin «Similar artists» |
| 38b | En esa página, descarga **Bohemian Rhapsody**; cuando suene, vuelve a buscar «queen» | ahora sale **una sola vez** y abre su página de YouTube Music: la descarga identificó al artista |
| 39 | Un artista con descripción corta | sin More |
| 40 | Las pruebas 16-27 siguen valiendo | (lo de la versión 2 no se ha roto) |

### 4.4 Versión 4

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 41 | En **Windows**, en Liked Songs, descarga una canción sin audio y **cambia a otra ventana** mientras se descarga (sin minimizar) | al volver, la fila ha avanzado sola hasta poder reproducirse; ya no se queda en «Queued» |
| 42 | Igual, pero **minimiza** la ventana y vuelve a abrirla | al restaurarla, se pone al día enseguida |
| 43 | Reproduce desde Liked Songs, activa **Shuffle**, escucha dos o tres y quítalo | «Next up» no se vacía: sigue con las canciones que van **después** de la actual en el orden de Liked |
| 44 | Con Shuffle activo, pulsa **Anterior** | vuelve a la canción que acaba de sonar, no a una al azar |
| 45 | Activa Shuffle dos veces sobre la misma lista | sale un orden **distinto** cada vez |
| 46 | Busca un artista (p. ej. «avantasia» o «queen») | la lista de artistas va **sin** «On your server» ni «Not on your server yet»; las canciones y álbumes sí los conservan |
| 47 | Pon una canción con **«Play next»** y luego activa o quita Shuffle | límite conocido (desviación 28): pierde su prioridad |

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

Versión 3:

22. «Download all» **desactivado** también en los álbumes de YouTube Music hasta
    que se haga para todas las listas (D-210).
23. La **página de reserva** no tiene «Similar artists».
24. «On your server» enseña hasta **5 canciones y 10 álbumes**, sin «See all».
25. Al dar Play en un álbum de YouTube Music, suena sólo lo que tienes: no
    descarga lo demás (como las playlists, D-09).
26. La descripción sale en **inglés** porque la app sólo está en inglés; seguirá
    al idioma de Settings → Appearance cuando haya más.
27. Un artista **aún no identificado** (hoy Queen) sale **dos veces** en Search
    hasta que descargues algo suyo con audio oficial; nunca se unen por el nombre
    (D-206). Desde la v4 ya no llevan etiquetas, así que verás dos «Queen».

Versión 4:

28. Lo puesto con **«Play next»** pierde la prioridad al activar o quitar el
    aleatorio: la cola manual aún no va separada de la lista que suena
    (`docs/improvements.md` §26.27).
29. Al quitar el aleatorio con la última canción de la lista sonando, «Next up»
    queda vacío, como Spotify sin repetición.

## 6. Límites conocidos, no los reportes

- **Tocar una fila** de Liked Songs suena esa canción en contexto Liked.
- Liked Songs, Albums y Artists cargan **todas sus páginas** al abrirse.
- En History y Search una fila **no cambia sola** tras pulsar Download.
- Lo que hagas en otro dispositivo se ve al **volver a abrir** la pantalla (tiempo
  real en M19).
- Dejar de seguir desde la página de YouTube Music un artista que **sólo** seguías
  en tu servidor deja su tarjeta hasta que vuelvas a abrir Artists.
- **Queen** no está identificado hasta que descargues algo suyo con audio oficial,
  así que abre la página de reserva.
- Si te descargas canciones con la app ya abierta en otra pantalla, el recuadro
  de estado del álbum se actualiza al abrirlo.
- Sin carátulas todavía.

## 7. Antes de probar

Nada: el servidor está actualizado, MusicBrainz encendido y las dos apps
abiertas con la versión nueva. Las apps anteriores **no** sirven con este
servidor (las páginas de álbum de YouTube Music fallarían).

## 8. Lo que cierra M10

Que las cuarenta y ocho pruebas te salgan bien en las dos plataformas, tu decisión
sobre las desviaciones de §5 y tu **APROBADO**. Lo que arregle después de tu
prueba vuelve a revisión y auditoría antes del APROBADO.
