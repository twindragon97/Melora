# Las traducciones al español que el owner escribió en su diseño

**Esto es material de referencia, no una decisión.** Lo extraje yo el 2026-12-02 de los dos exports de Claude
Design del owner, porque los encargos de traducción lo estaban citando **a medias** y eso hacía que los agentes
escribieran su propia versión de palabras que el owner ya había elegido.

## Por qué existe este fichero

Su español vive en **tres sitios distintos** dentro de los exports, y los primeros encargos sólo citaban el primero:

1. **El diccionario de móvil** — `Melora App.dc.html`, bloque `es`, **líneas 982-1046**, emparejable clave a clave
   con el inglés de 917-981. Es el que citaban los tramos 1, 2 y 3.
2. **El diccionario de escritorio** — `Melora App Desktop.dc.html`, bloque `es`, desde la **línea 888**.
3. **El español EN LÍNEA**, fuera de los diccionarios: expresiones `s.lang === 'es' ? '…' : '…'` repartidas por
   las dos plantillas. **Son las 110 parejas de abajo**, y es la fuente que faltaba.

**Lo que costó no tenerlo:** el tramo 3 tradujo «All», «Songs» y «Artists» como propias. Acertó —escribió «Todo»,
«Canciones» y «Artistas», que es **exactamente** lo que pone el owner— pero por casualidad, no por consulta. En
otra palabra menos obvia habría divergido.

## Cómo se usa

**Si el texto inglés aparece en esta tabla PARA EL MISMO REFERENTE, se usa la palabra del owner, literal.** Si no
aparece, la traducción es propia **y se dice que lo es** (ver `m30-appearance.md` §6.3.bis, regla 5: no atribuirle
nada por analogía).

**Lo de «el mismo referente» no es una cautela retórica, y la propia tabla lo demuestra:** él traduce `Off` como
«Desactivada» (la autenticación en dos pasos, femenino) y `off` como «apagada» (un interruptor). Si tu cadena
inglesa coincide pero habla de otra cosa, **la palabra puede no servirte**: páralo y dilo en vez de forzarla.

Ojo también: algunas parejas son **datos de ejemplo** de la maqueta («Madrid · ahora», «Copias 216 GB»,
«Conectado como joel_rocks», «Rock Classics»). Lo que vale de ellas es **la forma y la voz**, no el dato.

**Y dos filas que NO están aquí aunque el `grep` las encontrara**, porque no son traducciones sino el **conmutador
de idioma** de la maqueta: `English → Español` y `es → en`. Dejarlas habría hecho que alguien tradujera «English»
como «Español», justo lo contrario de lo que dice la lista de «inglés a propósito» de la prueba de claves.

**Esta tabla es un SUELO, no el total.** La extracción sólo recoge las parejas `'…' : '…'` de una línea y con
comilla simple; una expresión partida en dos líneas o con comilla doble no sale. Si buscas una cadena y no está,
**mira también los dos diccionarios** antes de darla por no traducida.

| inglés | español del owner |
|---|---|
| `3 days ago` | hace 3 días |
| `320 kbps only` | Solo 320 kbps |
| `Add` | Añadir |
| `Add to playlist` | Añadir a playlist |
| `Affects every account` | Afecta a todas las cuentas |
| `All` | Todo |
| `All users · ` | Todos los usuarios ·  |
| `Artists` | Artistas |
| `Artwork 24 GB` | Portadas 24 GB |
| `At 03:00, external disk` | A las 03:00, disco externo |
| `Auto-download liked songs` | Descargar favoritos |
| `Automatic scrobbling` | Scrobbling automático |
| `Backups 216 GB` | Copias 216 GB |
| `Best the server can find` | La mejor que encuentre el servidor |
| `Change` | Cambiar |
| `Comfortable` | Cómoda |
| `Connect` | Conectar |
| `Connect Last.fm` | Conectar Last.fm |
| `Connect your Last.fm` | Conecta tu Last.fm |
| `Connected` | Conectado |
| `Connected as joel_rocks` | Conectado como joel_rocks |
| `Connected server` | Servidor conectado |
| `Connected to music.melora.io` | Conectado a music.melora.io |
| `Current` | Actual |
| `Dark` | Oscuro |
| `Desktop` | Escritorio |
| `Disconnect` | Desconectar |
| `Download notifications` | Avisos de descarga |
| `Download quality` | Calidad de descarga |
| `Downloaded this week` | Descargado esta semana |
| `Earlier this week` | Esta semana |
| `Equalizer` | Ecualizador |
| `Every 6 hours` | Cada 6 horas |
| `FLAC and 320 kbps` | FLAC y 320 kbps |
| `FLAC when available` | FLAC cuando esté disponible |
| `Flat` | Plano |
| `Fresh` | Nuevo |
| `From the back of your server` | Del fondo de tu servidor |
| `Gapless playback` | Sin pausas |
| `General` | General |
| `Highest quality` | Calidad máxima |
| `Home` | Inicio |
| `Jobs by account` | Trabajos por cuenta |
| `Keep liked songs on the phone` | Guarda favoritos en el móvil |
| `Keyboard shortcuts` | Atajos de teclado |
| `Language` | Idioma |
| `Last 30 days` | Últimos 30 días |
| `Last backup` | Última copia |
| `Last scan` | Último escaneo |
| `Last.fm connected` | Last.fm conectado |
| `Last.fm disconnected` | Last.fm desconectado |
| `Light` | Claro |
| `List cleared` | Lista limpia |
| `MP3 320 next to the original` | MP3 320 junto al original |
| `Madrid · 2 h ago` | Madrid · hace 2 h |
| `Madrid · now` | Madrid · ahora |
| `Madrid · yesterday` | Madrid · ayer |
| `Melora sends every play to your profile.` | Melora envía cada escucha a tu perfil. |
| `Mini player window` | Reproductor flotante |
| `Music 960 GB` | Música 960 GB |
| `Not connected` | Desconectado |
| `Off` | Desactivada |
| `Offline copies` | Copias sin conexión |
| `Other accounts on this server can see you` | Otras cuentas del servidor podrán verte |
| `Other accounts see your activity` | Otras cuentas verán tu actividad |
| `Pick the one you want on your server. Melora downloads only that one.` | Elige la que quieres en tu servidor. Melora descargará solo esa. |
| `Playback` | Reproducción |
| `Playlist created on your server` | Playlist creada en tu servidor |
| `Point the camera at the QR in your Melora dashboard` | Apunta la cámara al QR de tu panel Melora |
| `Queue cleared` | Cola vaciada |
| `Queue settings` | Ajustes de la cola |
| `Rarities and live sets` | Rarezas y directos |
| `Recommendations on Home` | Recomendaciones en Home |
| `Rediscover` | Redescubre |
| `Rock Classics` | Rock Classics |
| `Saved to your server` | Se guardan en tu servidor |
| `Scrobble everything you play` | Scrobbling de todo lo que escuchas |
| `Scrobble what you play and get sharper recommendations.` | Registra lo que escuchas y recibe recomendaciones mejores. |
| `Server` | Servidor |
| `Server disk` | Disco del servidor |
| `Server free space` | Libre en servidor |
| `Server offline or disk full` | Servidor caído o disco lleno |
| `Sign-in` | Acceso |
| `Signed out` | Sesión cerrada |
| `Simultaneous downloads` | Descargas simultáneas |
| `Small always-on-top window` | Ventana pequeña siempre visible |
| `Songs` | Canciones |
| `Space · ⌘K · ⌘⇧D` | Espacio · ⌘K · ⌘⇧D |
| `Speed` | Velocidad |
| `This phone · Android` | Este móvil · Android |
| `Today` | Hoy |
| `Tracks` | Pistas |
| `View` | Ver |
| `We found several versions` | Encontramos varias versiones |
| `When the server finishes a track` | Cuando el servidor termina una pista |
| `Yesterday` | Ayer |
| `Your loved tracks in sync` | Tus favoritos sincronizados |
| `Your playlists are private. Nobody else on the server sees them.` | Tus playlists son privadas. Nadie más en el servidor las ve. |
| `active` | activo |
| `artists` | artistas |
| `off` | apagada |
| `on` | activa |
| `on disk` | en disco |
| `playlists` | playlists |
| `private` | privada |
| `songs` | canciones |
| `today 03:00` | hoy 03:00 |
| `tracks` | pistas |
