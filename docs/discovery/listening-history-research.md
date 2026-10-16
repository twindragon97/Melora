# Cómo funcionan el historial de escuchas («Recently played» / «Recents») en las apps de streaming

Investigación de producto (regla `look-at-spotify-first.md`). Verificado el
**2026-10-16** con búsqueda web y lectura de páginas oficiales; sin capturas
propias ni cuentas.

Preguntas: qué cuenta como escucha para el historial, cuánto se guarda, qué se
muestra (pistas o contextos, agrupación), si se puede borrar o pausar (sesión
privada) y qué pasa con las escuchas sin conexión. Spotify primero; YouTube
Music y Apple Music en breve.

Leyenda de fuentes: **[O]** oficial del fabricante · **[F]** foro de la
comunidad (incluye moderadores/«Spotify Star» y staff) · **[T]** artículo de
terceros · **[N]** conocimiento previo no confirmado con fuente en esta sesión
(tratar como hipótesis).

## 1. Spotify

### 1.1 Qué cuenta como escucha
- **Stream / estadísticas: 30 s** (ya sabido; foros lo repiten y dicen que es
  igual online y offline) [F][T].
- **Historial visible: no hay documento oficial del umbral.** Lo que hay:
  - Staff en el foro: en **escritorio** «Recently played» muestra pistas
    reproducidas **cualquier tiempo**; en **móvil** hace falta **≥ 30 s** [F].
  - Otro staff, en otro hilo: «si pulsas Play va directo a Recently played, da
    igual cuánto suene» [F]. Contradictorio con lo anterior → las fuentes no
    son estables entre versiones.
  - Web API `GET /me/player/recently-played`: la doc oficial **no** fija umbral
    [O]; desarrolladores observan que sólo devuelve pistas **llegadas al final**
    y omite las saltadas [F].
- Last.fm (ya sabido, oficial): >30 s de duración y escuchada la mitad o 4 min.

### 1.2 Cuánto guarda
- Página oficial «Recent activity»: en escritorio, Recents muestra **«the last
  50 songs you listened to»**; para móvil **no da límite** [O].
- Móvil: **90 días** («Recents», que sustituyó a «Listening history» a finales
  de 2024) según prensa [T]; en 2021 el anuncio del Home Hub hablaba de **hasta
  3 meses** [T]. Staff: escritorio no muestra los 90 días en detalle como el
  móvil [F].
- Exportación de datos: «Streaming History» cubre el **último año**; «Extended
  Streaming History», **toda la vida de la cuenta** [O] (no es el historial de
  la app, pero prueba que el servidor guarda más de lo que se muestra).
- Sí distinto entre móvil (≈90 días) y escritorio (50 canciones).

### 1.3 Qué muestra
- Oficial: Recents contiene **música, podcasts y audiolibros que has escuchado
  o guardado**; en móvil hay **filtros** arriba (p. ej. «Music») [O].
  Acceso: móvil → Home → avatar → Recents; escritorio → icono de la cola →
  Recents [O].
- Móvil: **línea temporal agrupada por día**, mezclando tipos de contenido
  [T] (varias fuentes concuerdan, ninguna oficial).
- La API oficial devuelve por elemento **pista + `played_at` + `context`**
  (playlist/álbum/artista del que vino) [O], es decir: el dato base es la
  **pista**, con el contexto adjunto.
- Aparte, el estante **«Recently played» del Home** muestra **contextos**
  (álbumes, playlists, artistas) [N] — confirmado sólo indirectamente por el
  anuncio de 2021 («tracks… as well as playlists, albums, and shows») [T].

### 1.4 Borrar y pausar
- **Borrar: no se puede**, ni entero ni por elemento, según respuestas del foro
  hasta abril de 2025 e Idea Exchange abierta [F]. Algunas guías antiguas
  describían borrar ítems sueltos en escritorio [T]; no coincide con lo actual.
  La página oficial no menciona borrar.
- **Sesión privada [O]** (página «How to enable private listening»):
  - Tu escucha **no aparece en Friend Activity**.
  - **No se actualizan los artistas escuchados recientemente** de tu perfil.
  - **No se usa para personalizar recomendaciones** ni aparece en **Wrapped**.
  - **Termina sola a las 6 horas** o al reiniciar Spotify.
  - Móvil: avatar → Settings and privacy → Privacy and social → Listening
    activity → Private Session. Escritorio: avatar → Private session.
  - La página oficial **no dice** si oculta del Recents propio; un hilo del
    foro dice que no aparece en el historial [F].
- **Exclude from your taste profile [O]**: por playlist o pista; deja de influir
  en recomendaciones y Wrapped (salvo el tiempo total). No toca el historial.

### 1.5 Sin conexión
- Foros (moderadores): la escucha offline **se guarda en la app y se envía al
  reconectar**, y cuenta con el mismo umbral de 30 s [F].
- Hay quejas de que lo escuchado offline (p. ej. Apple Watch) **no aparece en
  el historial** de otros dispositivos aunque sí cuenta para el total anual
  [F]. O sea: cuenta para estadísticas, la sincronización del historial visible
  es poco fiable.
- Nada oficial al respecto.

## 2. YouTube Music
- **Oficial** (support.google.com/youtubemusic/answer/6364666) [O]:
  - Ver y borrar: Settings → Privacy & location → Manage watch history.
  - **Borrar un elemento**: icono junto a cada entrada. Borrar todo: no lo
    describe esa página; Google My Activity permite gestionar y **auto-borrar**
    por periodo [T].
  - **Pausar**: «Pause watch history»; lo que reproduces **no aparece en el
    historial ni se usa para recomendaciones**; algunas emisoras
    personalizadas pueden desaparecer del Home.
  - El ajuste es **compartido con YouTube** (misma cuenta).
- Umbral, límite de días y offline: **no documentado** [—]. La vista de
  historial muestra **pistas** agrupadas por periodo («Today», «Yesterday»…)
  [N].

## 3. Apple Music
- **Oficial** (guía de Música para Mac, «Use Listening History») [O]:
  desactivarlo hace que Apple Music **ignore tus hábitos** para recomendaciones
  y para las playlists **Replay**, y oculta lo que escuchas a tus seguidores.
  Es un interruptor permanente, no una sesión con caducidad.
- **Recently Played** muestra **contextos** (álbumes, playlists, emisoras), no
  canciones [T][F]. El historial **por pista** está en la cola: Playing Next →
  deslizar/subir a **History** [T].
- **Borrar: no hay botón** para Recently Played; la única salida es empujar
  con nuevas escuchas [T][F].
- Umbral, retención y offline: no documentado [—].

## 4. Estructura consistente (decidible)
1. **Dos vistas distintas** en las tres apps: un **estante de contextos**
   recientes (álbum/playlist/artista) y un **historial por pista** con fecha.
   El dato base es la **pista con marca de tiempo y contexto de origen**.
2. El historial por pista se presenta **en orden cronológico inverso,
   agrupado por día** (Spotify móvil; YouTube Music).
3. **Ventana acotada en la vista**, con el servidor guardando más (Spotify:
   ~90 días en móvil, 50 en escritorio; exportación de 1 año o de por vida).
4. **Modo que no registra**: Spotify con caducidad (6 h o reinicio) y efecto
   en social + recomendaciones + Wrapped; YouTube Music y Apple Music con un
   interruptor permanente. Las tres: lo no registrado **no alimenta
   recomendaciones**.
5. **Borrado**: el líder (Spotify) y Apple **no lo permiten**; YouTube Music sí
   por elemento. No es un patrón consistente.
6. **Offline**: la escucha se encola localmente y se envía al reconectar
   (Spotify, foros); el sector usa el mismo umbral online y offline.
7. **Umbral**: el único documentado de forma oficial es el de **Last.fm**; el
   de Spotify para *stream* (30 s) es consistente en todas las fuentes; el del
   historial visible **no es consistente** ni entre plataformas de Spotify.

## 5. Textos revisables (pueden variar entre versiones)
- Spotify: «Recents», «Recently played», «Private session», «Listening
  activity», «Exclude from your taste profile», «Music» (filtro).
- YouTube Music: «Manage watch history», «Pause watch history», «Privacy &
  location».
- Apple Music: «Recently Played», «Use Listening History», «History»,
  «Playing Next».

## 6. Enlaces
Oficiales [O]:
- Spotify, Recent activity: https://support.spotify.com/us/article/recent-activity/
- Spotify, Private listening: https://support.spotify.com/us/article/private-listening/
- Spotify, Exclude from taste profile: https://support.spotify.com/article/exclude-playlists-or-tracks-from-your-taste-profile/
- Spotify, Understanding your data: https://support.spotify.com/us/article/understanding-your-data/
- Spotify Web API, Get Recently Played: https://developer.spotify.com/documentation/web-api/reference/get-recently-played
- YouTube Music, watch history: https://support.google.com/youtubemusic/answer/6364666
- Apple, Use Listening History (Mac): https://support.apple.com/guide/music/musf7da17c25/mac

Foros [F]:
- Umbral móvil vs escritorio / saltadas: https://community.spotify.com/t5/Your-Library/Why-does-recently-played-songs-show-songs-I-skipped-immediately/m-p/5066927
- API omite saltadas: https://community.spotify.com/t5/Spotify-for-Developers/Get-Recently-Played-Tracks-doesn-t-return-skipped-tracks/td-p/5339618
- No se puede borrar: https://community.spotify.com/t5/Live-Ideas/Removing-items-from-Recently-Played-history/idc-p/6935757/highlight/true
- No se puede borrar (antiguo): https://community.spotify.com/t5/Accounts/How-do-I-delete-my-recently-played-history/td-p/4888038
- Offline se envía al reconectar: https://community.spotify.com/t5/Your-Library/Does-offline-streams-count/m-p/6568432/highlight/true
- Offline no aparece en historial: https://community.spotify.com/t5/Your-Library/Listening-history-is-not-updated-when-I-play-Spotify-offline-on/td-p/5797197
- Apple, Recently Played no editable: https://discussions.apple.com/thread/254590992

Terceros [T]:
- Recents 90 días: https://www.androidauthority.com/spotify-recents-page-rollout-3503222
- Recents por día: https://beebom.com/how-see-spotify-listening-history/amp/
- Home Hub 2021 (3 meses, contextos): https://forums.appleinsider.com/discussion/220752
- Apple, sin botón de borrar: https://www.macworld.com/article/673493/how-to-clear-recently-played-on-apple-music.html
- Apple, historial en la cola: https://freeyourmusic.com/blog/apple-music-listening-history
