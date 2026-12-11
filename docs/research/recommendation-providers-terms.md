# Términos de uso de los proveedores de recomendaciones adicionales

**Fecha de verificación:** 2026-12-11. **Contexto:** D-459 (`docs/discovery/open-questions.md`). Este informe parte de
`docs/research/lastfm-pro-alternatives.md` (§4-§6) y no repite lo que ya está allí.

**Regla del owner:** antes de confirmar un proveedor, hay que investigar sus términos a fondo. Si hay algo raro o es
de pago, se descarta.

**Qué es Melora, a efectos de términos:** un servidor autoalojado, multiusuario, no comercial y de código abierto
(GitHub `twindragon97/Melora`). Hay muchas instancias, cada una con pocos usuarios (familia y amigos). Descarga audio
de YouTube Music con `yt-dlp` y `ytmusicapi` y guarda una caché compartida de metadatos.

**Etiquetas usadas en el informe:**

- **[oficial]**: página del propio proveedor o de su personal.
- **[tercero]**: foros, artículos o voluntarios.
- **[inferido]**: conclusión mía, no leída en ninguna fuente.
- **[medido]**: comprobado en el código de Melora.

**Sobre las citas.** Son fragmentos devueltos por la herramienta de extracción (≤125 caracteres por cita), no lecturas
del texto completo. Algunas páginas de `listenbrainz.org` se generan con JavaScript y **no se pudieron leer**; cuando
pasa, se dice.

---

## 0. Veredictos

| Proveedor | Veredicto | Motivo en una línea |
|---|---|---|
| **ListenBrainz + MusicBrainz** | **APTO CON CONDICIONES** | Gratis y sin clave para uso no comercial, con datos CC0 y CC BY-NC-SA. Las condiciones están en §1.7: User-Agent, 1 petición/s, atribución, *opt-in* y fragilidad de labs. |
| **Deezer `related`/`top`** | **DESCARTADO** | Exige desarrollador aprobado y la creación de accesos está **cerrada** desde 2025. Prohíbe crear una base de datos o copia local del contenido y prohíbe facilitar descargas. Los términos cambian sin aviso. |
| **YouTube Music `related`/radio** | **DESCARTADO** si se aplica la regla al pie de la letra | Los ToS de YouTube prohíben el acceso automatizado sin permiso escrito y **no existe vía oficial** para «relacionados» (se retiró en 2023). Ver §3.7: es la **misma** clase de incumplimiento que Melora ya asume; la decisión de aceptarlo es del owner. |

---

## 1. ListenBrainz (con MusicBrainz)

### 1.1 Términos y licencia de datos

**Contrato social de MetaBrainz [oficial]** (https://metabrainz.org/social-contract):

- *«The factual database content will be in the public domain»*
- *«the non-factual database content will be released under Creative Commons licenses»*
- *«We won't object to commercial use of our content»*
- *«charging for the content itself is forbidden»*

**MusicBrainz, licencia por tipo de dato [oficial]**
(https://musicbrainz.org/doc/About/Data_License y https://musicbrainz.org/doc/MusicBrainz_Database):

- **Datos núcleo (CC0):** *«The core data of the database is licensed under the CC0»*. Incluye artistas, grabaciones,
  *releases*, *release groups*, relaciones y URLs, y las entidades de género.
- **Datos suplementarios (CC BY-NC-SA 3.0):** *«The remaining portions of the database are released under the»*
  Attribution-NonCommercial-ShareAlike 3.0. La página de la base de datos clasifica aquí las **etiquetas (tags),
  incluidas las asociaciones de género**, las valoraciones, las anotaciones, el historial de ediciones y las
  estadísticas derivadas.
- **Consecuencia para Melora [inferido]:**
  - El MBID, los nombres y la duración (`recording.length`) son CC0.
  - Las **etiquetas y géneros por artista o grabación** son CC BY-NC-SA. Melora es no comercial, así que puede
    usarlas, pero debe **atribuir** a MusicBrainz.
  - La caché compartida de etiquetas queda bajo **ShareAlike**: si se redistribuye, va con la misma licencia.

**ListenBrainz, licencia de los datos:**

- La documentación oficial dice que ListenBrainz *«allows you to publicly store a record of all of the songs that you
  listen to»* **[oficial]** (https://listenbrainz.readthedocs.io/en/latest/).
- La página de GDPR de MetaBrainz dice que las escuchas se *«made available to the public»* y se incluyen en los
  *dumps* públicos. **No dice qué licencia tienen** **[oficial]** (https://metabrainz.org/gdpr).
- Que los datos de ListenBrainz son **CC0** consta **sólo en fuentes de terceros**: el artículo de Zenodo
  (https://zenodo.org/record/14877361/files/000044.pdf) y el texto de alta citado por AlternativeTo
  (https://alternativeto.net/software/listenbrainz/about).
- La página oficial `https://listenbrainz.org/data/` **no se pudo leer** (se genera con JavaScript). La página de *dumps*
  de la documentación (https://listenbrainz.readthedocs.io/en/latest/users/listenbrainz-dumps.html) no declara licencia.
  **CC0 de ListenBrainz: tercero, sin confirmar en página oficial.**

**Términos de la API.** No he encontrado un ToS específico de la API de ListenBrainz.

- `https://listenbrainz.org/terms-of-service/` **no se pudo leer** (JavaScript).
- `https://metabrainz.org/conditions` da **404**.
- Lo que rige en la práctica es la documentación de la API (§1.4) y el contrato social.

### 1.2 Coste

**Uso no comercial gratuito [oficial]:**

- MusicBrainz: *«Non-commercial use of this web service is free»* (https://musicbrainz.org/doc/MusicBrainz_API).
- MetaBrainz: *«Personal use of our datasets will always be free.»* (https://metabrainz.org/datasets).

**Planes de pago [oficial]** (https://metabrainz.org/supporters/account-type). Existen y son **sólo comerciales**:
Bronze 100 USD/mes, Silver 600, Gold 1250 y Unicorn 2000. Los niveles «Non-commercial / Personal» y «Non-profit
Organizations» cuestan **0 USD**.

**Punto dudoso.** La misma página dice:

> *«If you are an open source developer, a small non-profit, or are using our data … as part of an official university
> or research project, please sign up as a commercial user.»*

Para el nivel Non-profit añade: *«… authors of open-source software using our data.»* Es decir, piden a los autores de
software libre que se registren en el nivel comercial **gratuito**. Dos matices:

- **Leído:** la página introduce estos niveles con *«To access our datasets or the MusicBrainz Live Data Feed…»*, o sea,
  se refieren a los *datasets* y al Live Data Feed.
- **Inferido:** que el registro también se espere de quien sólo usa la **API web**. La página de la API no lo pide y
  dice que no hace falta clave.

No es un cobro, pero conviene que el **proyecto** Melora (no cada instancia) valore registrarse a coste 0 como gesto
de buena fe. Es decisión del owner.

**Apoyo económico «moral» [oficial]:** *«financial support strongly urged, even for CC0 data»* … *«on a moral basis
rather than a legal one!»* (https://metabrainz.org/datasets/derived-dumps). Va dirigido a usuarios comerciales; Melora
no lo es.

**Cambios anunciados.** No he encontrado ningún anuncio de cobro para uso no comercial. Sí hubo **restricciones por
abuso de scrapers de IA** (§1.5).

**Registro, clave o token:**

| Uso | ¿Hace falta? | Fuente |
|---|---|---|
| MusicBrainz, lecturas | No. A *«Do I need an API key?»* responde *«Currently, no.»* | [oficial] https://musicbrainz.org/doc/MusicBrainz_API |
| ListenBrainz, lecturas generales (stats, popularity, similar-users) | No hace falta token, pero *«may receive higher rate limits»* con él | [oficial] https://listenbrainz.readthedocs.io/en/latest/users/api/index.html |
| ListenBrainz, `submit-listens` y *feedback* | Token de usuario obligatorio | [oficial] https://listenbrainz.readthedocs.io/en/latest/users/api/core.html y …/recommendation.html |
| **LB Radio (`/1/explore/lb-radio`) y `/1/metadata/lookup`** | **Token obligatorio desde el 2025-12-11** | [oficial, blog] https://blog.metabrainz.org/2025/12/11/we-cant-have-nice-things-because-of-ai-scrapers/ |

Sobre LB Radio, el blog dice: *«LB Radio will now require users to be logged in to use it»* y *«API endpoint users will
need to send the Authorization header.»* **La página de referencia `misc.html` no lo menciona** (documentación
desfasada [inferido]).

**Consecuencia:** LB Radio deja de ser una opción «sin cuenta» para cubrir el hueco de material por etiqueta. Esto
corrige `lastfm-pro-alternatives.md` §3.1, §3.2 y §4.3.

### 1.3 Uso permitido

- **Muchas instancias autoalojadas, multiusuario, con caché.**
  - Nada de lo leído lo prohíbe. Los datos núcleo son CC0 y las etiquetas son CC BY-NC-SA (permitidas en uso no
    comercial).
  - La única advertencia de almacenamiento: *«Do not scrape or paginate through the user's entire history using the
    listens endpoint.»* **[oficial]** (core.html). Para un histórico completo, se usa la exportación.
- **Combinar con otras fuentes:** no hay restricción en lo leído. La única condición es ShareAlike sobre las etiquetas.
- **Uso para descargar audio:** MetaBrainz no sirve audio. Sus términos no dicen nada al respecto.
- **Apps de terceros y móviles:** MusicBrainz dice que su API *«is aimed at developers of media players, CD rippers,
  taggers, and other applications»* **[oficial]**.
- **Atribución:**
  - Obligatoria para las etiquetas y géneros (CC BY-NC-SA, cláusula «BY»).
  - No he encontrado ninguna exigencia de **logotipo** en la UI.
  - **Propuesta [inferido]:** una línea «Datos de MusicBrainz y ListenBrainz (MetaBrainz Foundation)» en «Acerca de»
    o junto a las etiquetas, con enlace a las licencias.

### 1.4 Límites e identificación

**ListenBrainz [oficial]** (api/index.html):

- *«never make more than ONE call per second»*; al pasarse, `429`.
- Cabeceras `X-RateLimit-*`.
- *«We require that all requests to the ListenBrainz API include a valid User-Agent header»* y *«Requests without a
  valid user agent may be blocked without further notice.»*

**MusicBrainz [oficial]** (https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting):

- **Por IP:** 1 petición/s de media; al pasarse, `503` para todas las peticiones.
- **Global:** 300 peticiones/s.
- **User-Agent obligatorio** con contacto. Formatos: `Application name/<version> ( contact-url )` o
  `( contact-email )`.
- Se bloquean los User-Agent anónimos.
- Advertencia para aplicaciones distribuidas, que **afecta a Melora**: no programar tareas a hora fija, porque muchas
  instalaciones despertando a la vez sobrecargan el servidor. Recomiendan llamadas *«at random intervals throughout the
  day»*.
- Advertencia final: *«If you program your application this way and it impacts our service, we will block your
  application.»*

**Implicación para el User-Agent [inferido].** Con muchas instancias de Melora, el riesgo es que MetaBrainz bloquee
**el User-Agent de Melora entero** por culpa de unas pocas instancias. Por eso:

- Jitter aleatorio en todos los trabajos programados.
- Caché agresiva.
- Un User-Agent del tipo `Melora/<versión> ( https://github.com/twindragon97/Melora )`. **Nunca** el correo personal
  del owner ni el de un usuario.

### 1.5 Estabilidad

- **API v1 de ListenBrainz y API de MusicBrainz:** oficiales y documentadas.
- **Endpoints experimentales:**
  - `GET /1/cf/recommendation/user/{user}/recording`: *«This endpoint is experimental and probably will change in the
    future.»* **[oficial]** (recommendation.html).
  - `similar-artists` vive en `labs.api.listenbrainz.org`. La portada de labs lo lista como *«Similar Artists Viewer»*,
    pero **no dice nada de estabilidad, autenticación ni términos** **[oficial, leído hoy]** (https://labs.api.listenbrainz.org/).
- **Historial de cambios bruscos [oficial]** (blog del 2025-12-11):
  - Se **retiraron sin preaviso** tres endpoints de labs (`mbid-mapping`, `mbid-mapping-release`,
    `mbid-mapping-explain`).
  - LB Radio y `metadata/lookup` pasaron a exigir token.
  - La causa fueron los scrapers de IA.
  - `similar-artists` no se tocó, pero **está en la misma zona** que se retiró.
  - Riesgo: **alto para labs, bajo para la API v1** [inferido].
- **Precedente:** MetaBrainz cerró AcousticBrainz en 2022 **[tercero, copia del blog]**
  (https://gwern.net/doc/www/blog.metabrainz.org/54a8eae256b311a8a14cce1195ca19e27dd1f298.html). Demuestra que cierran
  proyectos enteros, aunque con anuncio.

### 1.6 Datos personales

Hay dos modos distintos.

**A. Sólo grafo (sin cuenta del usuario).** Melora envía:

- MBID de artistas y grabaciones.
- La IP de la instancia y el User-Agent.

**Qué se registra [oficial]:** MetaBrainz guarda *«logs of all web requests»* con IP, User-Agent y recurso pedido
(https://metabrainz.org/privacy).

**Qué no sale [inferido]:** no sale ningún identificador de usuario. Las semillas sí derivan del gusto de los usuarios
de la instancia, pero sin atribuirse a ninguno. **No hace falta consentimiento individual.** Basta mencionarlo en la
información de privacidad de la instancia.

**B. Vinculado por el usuario (*opt-in*).**

- **Leer stats o escuchas.** Basta el **nombre de usuario** de ListenBrainz, y esos datos ya son públicos en LB. El
  vínculo, en cambio, revela a la instancia la identidad del usuario en LB.
- **Enviar escuchas (`submit-listens`)** o *feedback*. Requiere el **token** del usuario: es un secreto, va cifrado y
  es por usuario, igual que el `sk` de Last.fm. Las escuchas pasan a ser **públicas** y a entrar en los *dumps*
  públicos **[oficial: GDPR]**, CC0 según terceros.
- **Consentimiento en LB.** El usuario debe *«acknowledge that we may process their Listen data»* o borrar su cuenta
  **[oficial: GDPR]**.
- **Borrado.** Al borrar la cuenta, las escuchas pueden seguir usándose *«up to two weeks»* para recomendaciones
  **[oficial: GDPR]**.
- **En Melora hace falta:** *opt-in* explícito por usuario, con un texto que diga que **sus escuchas serán públicas y
  se publicarán en *dumps* abiertos**, y desvinculación en un paso.

### 1.7 Veredicto: APTO CON CONDICIONES

Sin coste para uso no comercial, sin clave para leer, datos abiertos, límites publicados y sin prohibiciones que
choquen con Melora. Las condiciones:

1. **User-Agent** del proyecto con URL de contacto genérica (el repositorio). **1 petición/s por instancia** en LB y MB,
   **jitter** en los trabajos programados y caché agresiva del grafo compartido.
2. **Atribución** a MusicBrainz/MetaBrainz en la UI o en «Acerca de», porque las etiquetas son CC BY-NC-SA 3.0. La
   caché de etiquetas queda bajo ShareAlike.
3. **`similar-artists` (labs) no puede ser la única fuente del grafo.** Puede desaparecer sin aviso, como sus vecinos
   en diciembre de 2025. Hace falta un *fallback* declarado: si falla, la capacidad se marca «no disponible» y no se
   rellena en silencio.
4. **LB Radio exige token.** Sólo sirve para quien vincule su cuenta LB; no vale como fuente de instancia.
5. **Señales por usuario sólo con *opt-in*.** El envío de escuchas, con aviso explícito de que se vuelven públicas.
   Token cifrado por usuario.
6. **Dudoso, decisión del owner:** registrar el proyecto en el nivel Non-profit de MetaBrainz, a 0 USD. La página lo
   pide a los autores de software libre que usan sus *datos*; para la API sólo es una inferencia.

---

## 2. Deezer (`artist/{id}/related`, `artist/{id}/top`)

### 2.1 Términos aplicables [oficial]

Fuente: https://developers.deezer.com/termsofuse, **«Last updated: 27 October 2026»**. Rige la ley francesa y los
tribunales de París (§XIII).

**Acceso:**

- **§I:** el acceso *«is reserved to Developers who have been expressly selected and approved by DEEZER»*.
- **§II(a)-(b):** se solicita, y Deezer aprueba o rechaza a discreción.
- **§I:** Deezer puede cambiar los términos en cualquier momento, y seguir usándolo equivale a aceptarlos.
- Incluso la API simple pasa por los términos: *«You have to login to accept the terms and conditions of the simple
  API»* (https://developers.deezer.com/api/artist).

**Uso:**

- **§III(1):** sólo fines *privados, personales y no comerciales* aprobados en la solicitud.
- **§III(2):** *«shall not combine any Content with visual or audiovisual images»*.
- **§III(4):** *«No creation of Content database, no local copy.»* Prohíbe extraer contenido para una base de datos
  propia o habilitar copias locales.
- **§III(10):** prohíbe trabajos derivados y eludir cuotas o controles.
- **§III(11):** prohíbe usos que faciliten la descarga, el *streaming* o la compartición ilegales.
- **§II(c):** las credenciales no se comparten con terceros.

**Límites:** *«use limitations, quotas, rate limits»* (§II(d)), sin cifras. El límite «50 peticiones / 5 s» sigue siendo
sólo de terceros.

**Terminación (§IX):** *«at any time, with or without cause»*, y obliga a cesar el uso del contenido.

**Directrices [oficial]** (https://developers.deezer.com/guidelines): prohíben guardar audio y ofrecerlo para descarga.
Las reglas de logotipo están en `/guidelines/logo`, que **no leí**.

### 2.2 Coste y acceso

- **Coste:** sin tarifas en los términos (§VIII sólo menciona *«the amounts, if any, paid»*). El FAQ de desarrolladores
  dice que no hay API de pago **[tercero, fragmento de búsqueda]**. La página oficial
  (https://support.deezer.com/hc/en-gb/articles/360011538897-Deezer-FAQs-For-Developers) **redirige a un login de
  Zendesk y no se pudo leer**.
- **Acceso cerrado:**
  - **[oficial: Community Manager de Deezer, 2025-10-19]**
    (https://en.deezercommunity.com/features-feedback-44/api-auth-impossible-80857): *«Too many abuses and
    misappropriations of the possibilities offered by our API, contrary to our Terms & Conditions»* … *«have
    unfortunately led us to disable the possibility of creating new accesses»*. Sin plazo de reapertura.
  - **[tercero: voluntario del foro, 2025-06-18]** en el mismo hilo: *«Deezer API was disabled for the time being»*.
  - **[tercero]** Un desarrollador de MetaBrainz cuenta que Deezer cerró su API y no les contestó
    (https://community.metabrainz.org/t/adding-deezer-as-a-third-party-music-service/698866).

### 2.3 Uso permitido para Melora

- **Caché compartida de metadatos:** **prohibida** por §III(4) [oficial].
- **Muchas instancias:** cada una sería un «Developer» que tendría que ser aprobado, y hoy no se aprueba ninguno
  [oficial + inferido].
- **Combinar con YouTube Music para descargar audio:** §III(11) prohíbe facilitar descargas ilegales. Usar los
  «relacionados» de Deezer para decidir qué audio se baja de YouTube se acerca a eso [inferido; dudoso como mínimo].
- **Combinar con imágenes:** §III(2) choca con mostrar el contenido junto a carátulas [inferido].

### 2.4 Estabilidad

API oficial, pero con el alta cerrada desde 2025, términos cambiables unilateralmente y terminación sin causa.

### 2.5 Datos personales

En lecturas de catálogo no saldría nada del usuario: sólo IDs de Deezer y la IP de la instancia [inferido]. Es
irrelevante, dado el veredicto.

### 2.6 Veredicto: DESCARTADO

Varias cosas raras, todas oficiales:

- Acceso sólo para desarrolladores aprobados, y alta cerrada.
- Prohibición expresa de base de datos y copia local.
- Prohibición de facilitar descargas.
- Términos cambiables y terminables sin causa.

Esto **sustituye** lo que `lastfm-pro-alternatives.md` §3.1 y §5.1 dejaban «sin verificar» sobre Deezer.

---

## 3. YouTube Music (`related` / radio vía `ytmusicapi`)

### 3.1 Términos aplicables

**ToS de YouTube [oficial]** (https://www.youtube.com/t/terms?hl=es), *«En vigor a partir del 29 de noviembre de
2023»*. Se cita la versión en español, que es la que sirvió la página. Apartado «Permisos y restricciones»:

- **Punto 1:** prohíbe *«acceder, reproducir, descargar, distribuir…»* cualquier parte del Servicio o del Contenido
  *«salvo: (a) según lo específicamente permitido por el Servicio; (b) con el permiso previo y por escrito de YouTube y
  de los titulares de los derechos correspondientes; o (c) según lo permita la legislación vigente»*.
- **Punto 3:** prohíbe *«acceder al Servicio mediante cualquier medio automatizado (como robots, robots que extraen
  información o redes de robots), excepto: (a) en el caso de motores de búsqueda públicos, conforme a los archivos
  robots.txt de YouTube; (b) con el permiso previo y por escrito de YouTube; o (c) según lo permita la legislación
  vigente»*.
- **Otro punto:** limita el uso a *«uso personal no comercial»* para ver o escuchar contenido.

**Términos de los Servicios de API de YouTube [oficial]**
(https://developers.google.com/youtube/terms/api-services-terms-of-service):

- Cubren **sólo las API oficiales** (Data API, Reporting API…).
- §3.1: acceder *«by the means described in the Agreement, including in accordance with the documentation»*.
- §16.3: no hay licencia para reproducir contenido audiovisual fuera de esas API.
- `ytmusicapi` **no** usa estas API, así que estos términos no la amparan.

**No hay vía oficial para «relacionados» [oficial]**
(https://developers.google.com/youtube/v3/revision_history):

- 2023-06-12: *«The search.list method's relatedToVideoId parameter has been deprecated.»*
- 2023-08-07: *«That parameter is no longer supported, and references to the parameter have been removed from the API
  documentation.»*
- No hay sustituto oficial, y YouTube Music no tiene API pública.

**`ytmusicapi`:**

- *«Unofficial API for YouTube Music»*, *«This project is not supported nor endorsed by Google»* **[oficial de la
  biblioteca]** (https://ytmusicapi.readthedocs.io/en/stable/).
- Licencia MIT **[GitHub]** (https://github.com/sigma67/ytmusicapi).

### 3.2 Coste

Gratis y sin clave: `ytmusicapi` sin autenticar no necesita cuenta. No hay planes de pago porque no hay producto de API.

### 3.3 Uso permitido

Por la letra de los ToS, **ningún** uso automatizado está permitido sin permiso escrito:

- Ni cachear como «base de datos».
- Ni multiusuario.
- Ni descargar.
- Ni combinarlo con otras fuentes.

No se exige atribución ni logotipo, porque no hay acuerdo de API.

### 3.4 Límites e identificación

No hay límites documentados, porque no hay API oficial. En la práctica hay bloqueos por IP o desafíos anti-bot
[inferido]. No se pide User-Agent identificable.

### 3.5 Estabilidad

API no oficial: Google puede cambiar el formato interno en cualquier momento y `ytmusicapi` tiene que seguirle. Es el
mismo riesgo que Melora ya tiene en búsqueda y resolución.

### 3.6 Datos personales [medido + inferido]

- **Medido:** Melora crea `YTMusic()` **sin autenticar** (`MeloraServer/src/melora/providers/factory.py:48`). No sale
  ninguna cuenta de Google ni ningún identificador de usuario.
- **Inferido:** salen los `videoId` y `browseId` semilla y la IP de la instancia. Google puede asociar a esa IP un
  perfil de gustos **del hogar**, no de cada persona. No requiere consentimiento individual más allá de la información
  de privacidad de la instancia.

### 3.7 Veredicto: DESCARTADO al pie de la letra

El punto 3 de los ToS prohíbe el acceso automatizado sin permiso escrito, y no hay vía oficial para relacionados ni
radio. Eso es «algo raro» en el sentido de la regla.

**Lo que es nuevo y lo que ya se asume, por separado.** No es una etiqueta más suave: es lo que el owner necesita
para decidir sabiéndolo.

- **Misma clase de incumplimiento.** Melora ya usa `ytmusicapi` para buscar y resolver, y ya llama a
  `get_artist` y `get_watch_playlist` [medido: `providers/youtube_music.py:371-380`,
  `interfaces/http/external_search.py:306`]. Además descarga audio con `yt-dlp`, que choca con el punto 1. Usar
  `related` o la radio **no añade una cláusula nueva incumplida**.
- **Lo que sí es nuevo:**
  - **Más volumen** de peticiones automatizadas desde cada instancia, de forma periódica (generación de mixes). Eso
    sube la probabilidad de bloqueo por IP, que afectaría también a la búsqueda y a la descarga.
  - **Más dependencia** de un formato interno que cambia: dos funciones del producto colgando del mismo punto frágil.
- **No es nuevo:** no se envían datos de cuenta, sigue sin coste y sigue sin registro.

Si el owner decide aceptarlo pese a la regla, la condición mínima sería: **jitter**, caché y tope de peticiones de
recomendación por instancia, para que un bloqueo no se lleve por delante la búsqueda.

---

## 4. Lo que corrige o amplía `lastfm-pro-alternatives.md` (no lo edito)

- **LB Radio exige token desde el 2025-12-11.** Deja de ser candidato sin cuenta para el material por etiqueta (§3.1,
  §3.2, §4.3 de ese documento).
- **Deezer:** sus términos **prohíben** base de datos y copia local, y el alta está **cerrada**. Lo que §3.1 y §5.1
  dejaban sin verificar queda resuelto en contra.
- **MusicBrainz:** las etiquetas y géneros son **CC BY-NC-SA 3.0**, no CC0. Hay obligación de atribución.
- **Labs de ListenBrainz:** hay un precedente de retirada sin preaviso (diciembre de 2025) que refuerza el riesgo de
  `similar-artists`.
- **Licencia de datos de ListenBrainz:** CC0 sólo según terceros. Las lecturas públicas no piden token, pero con token
  el límite puede ser mayor (§6 de ese documento).

## 5. No verificado

- La licencia CC0 de los datos de ListenBrainz en una página **oficial**: `listenbrainz.org/data` y el ToS de LB se
  generan con JavaScript y no se pudieron leer.
- El ToS específico de ListenBrainz, si existe: `/terms-of-service/` no se pudo leer y `metabrainz.org/conditions`
  da 404.
- Si la petición de registrarse a 0 USD se aplica también a quien sólo usa la API.
- Si `similar-artists` de labs sigue funcionando hoy. No lo llamé: no se autentica nada ni se prueba la API durante
  la investigación.
- Las directrices de logotipo de Deezer (`/guidelines/logo`) y su FAQ (login de Zendesk). Irrelevantes, dado el
  veredicto.
- La política para desarrolladores de YouTube (Developer Policies), referida por los términos de la API y no leída.
  No cambia el veredicto, porque `ytmusicapi` queda fuera de esas API.

## 6. Fuentes

**Oficiales:**

- https://metabrainz.org/social-contract
- https://metabrainz.org/supporters/account-type
- https://metabrainz.org/datasets
- https://metabrainz.org/datasets/derived-dumps
- https://metabrainz.org/privacy
- https://metabrainz.org/gdpr
- https://musicbrainz.org/doc/About/Data_License
- https://musicbrainz.org/doc/MusicBrainz_Database
- https://musicbrainz.org/doc/MusicBrainz_API
- https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting
- https://listenbrainz.readthedocs.io/en/latest/
- https://listenbrainz.readthedocs.io/en/latest/users/api/index.html
- https://listenbrainz.readthedocs.io/en/latest/users/api/core.html
- https://listenbrainz.readthedocs.io/en/latest/users/api/recommendation.html
- https://listenbrainz.readthedocs.io/en/latest/users/api/misc.html
- https://listenbrainz.readthedocs.io/en/latest/users/listenbrainz-dumps.html
- https://labs.api.listenbrainz.org/
- https://blog.metabrainz.org/2025/12/11/we-cant-have-nice-things-because-of-ai-scrapers/
- https://developers.deezer.com/termsofuse
- https://developers.deezer.com/guidelines
- https://developers.deezer.com/api/artist
- https://en.deezercommunity.com/features-feedback-44/api-auth-impossible-80857 (respuesta del Community Manager,
  2025-10-19)
- https://www.youtube.com/t/terms?hl=es
- https://developers.google.com/youtube/terms/api-services-terms-of-service
- https://developers.google.com/youtube/v3/revision_history
- https://ytmusicapi.readthedocs.io/en/stable/
- https://github.com/sigma67/ytmusicapi

**No legibles:**

- https://listenbrainz.org/terms-of-service/ (JavaScript)
- https://listenbrainz.org/data/ (JavaScript)
- https://metabrainz.org/conditions (404)
- https://support.deezer.com/hc/en-gb/articles/360011538897-Deezer-FAQs-For-Developers (login de Zendesk)

**Terceros:**

- https://zenodo.org/record/14877361/files/000044.pdf
- https://alternativeto.net/software/listenbrainz/about
- https://community.metabrainz.org/t/adding-deezer-as-a-third-party-music-service/698866
- https://gwern.net/doc/www/blog.metabrainz.org/54a8eae256b311a8a14cce1195ca19e27dd1f298.html
- https://www.webpronews.com/ai-scrapers-overwhelm-musicbrainz-prompting-api-restrictions-and-ethical-debates
