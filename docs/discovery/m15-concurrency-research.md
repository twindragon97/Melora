# M15 · Q4 — Concurrencia de descargas: qué la limita y cómo acotarla

Investigación de `integration-researcher`, verificada el **2026-10-21**, para la
pregunta Q4 de `m15-queue-discovery.md` (Bloque C).

El owner rechazó la propuesta fija («2 a la vez en el servidor, 1 por usuario») y
propuso otra cosa:

- fijar un techo de CPU para el contenedor y descargar «a lo máximo que pueda»;
- y comprobar antes si el límite real no será YouTube bloqueando por spam.

**Respuesta corta:** la evidencia respalda su **segunda** intuición. El límite que
se alcanza primero es el **ritmo de peticiones que YouTube tolera desde una IP o
sesión**. La red viene después y la CPU la última. Una concurrencia que se ajuste
según la CPU libre seguiría subiendo hasta que YouTube bloquee, porque la CPU
nunca daría la señal de parar.

De ahí salen dos mandos distintos:

- **Los slots** (cuántas descargas a la vez) deciden la latencia y el reparto
  entre usuarios.
- **El ritmo agregado de la instancia** (vídeos por hora hacia YouTube) decide si
  YouTube nos bloquea.

El techo de CPU sirve como red de seguridad, no como gobernador (§4, §5).

Etiquetas de fuente que se usan en todo el documento:

- **[oficial]**: documentación o código del propio proyecto.
- **[issue]**: issue o discusión del proyecto, sin valor normativo.
- **[terceros]**: blog, foro o guía ajena.
- **[código Melora]**: medido en este repositorio.
- **[inferencia]**: deducción mía que no ha sido medida.

---

## 0. Cómo descarga hoy Melora [código Melora]

### Cómo se pide el audio

En `MeloraServer/src/melora/providers/youtube_music_audio.py`:

- Se usa `-f bestaudio` o una de sus variantes opus o m4a (`_FORMAT_SELECTORS`, L119).
- **No** se pasan `-x`/`--extract-audio` ni `--audio-format`: se baja el flujo de
  audio tal cual y **no hay transcodificación con ffmpeg**.
- `publication.py` usa `ffprobe` para *medir* el resultado, no para convertirlo.

### Flags fijos (L138-143)

```
--retries 10 --fragment-retries 10 --extractor-retries 3 --socket-timeout 30
--sleep-requests 1 --no-playlist
```

Además:

- `--js-runtimes deno:...` (L195): yt-dlp-ejs resuelve los retos JS de YouTube con Deno.
- `--ignore-config --no-remote-components` (L201).
- **No hay** `--sleep-interval`, `--limit-rate`, `-N` (que se queda en el valor
  por defecto, 1), `--extractor-args` ni cookies. Se usan los clientes por defecto
  de yt-dlp.

### Cuántas extracciones hace cada job

`probe()` (L397, un `--simulate`) **no se llama desde ningún punto de `src/`**: el
grep de `probe(` sólo encuentra su definición. Así que cada job hace **una**
extracción de yt-dlp, la de `acquire()`.

[inferencia] La búsqueda y el catálogo (`providers/youtube_music.py`) también
hablan con YouTube Music desde la misma IP. Ese tráfico cuenta para el mismo
presupuesto.

### Cómo se clasifican los errores (`_classify_failure`, L339-354)

| Texto en stderr | Clase | Efecto |
|---|---|---|
| `"Sign in to confirm you're not a bot"` | `FORBIDDEN` | no reintentable |
| `HTTP Error 403` o `HTTP Error 429` | `RATE_LIMITED` | suelo de 5 min (ADR-0005 §8) |
| `"video is unavailable"` | `NOT_FOUND` | — |

**El suelo de 5 min se aplica al job, no a la instancia.** Verificado en
`acquisition/worker.py` L180-186:

- el suelo `rate_limited_floor_seconds = 300` (`settings.py` L74) sólo alarga el
  *backoff* de reintento del job que falló;
- con un solo worker FIFO no importa;
- con N slots, los demás seguirían golpeando a YouTube mientras ese job espera (§5.3).

### Ejecución

- `acquisition/settings.py`: `acquire_timeout_seconds = 600`, un job a la vez.
- Ningún fichero compose del repo fija `cpus`, `cpu_shares` ni `deploy.resources`
  (búsqueda en `**/*compose*.y*ml`: sin coincidencias).
- **Hoy el worker no tiene techo de CPU.**

---

## 1. Límites de yt-dlp y de YouTube

### 1.1 Lo que dice el proyecto yt-dlp [oficial]

**Wiki «Extractors», sección YouTube** — <https://github.com/yt-dlp/yt-dlp/wiki/Extractors>

El error *«This content isn't available, try again later»* aparece cuando la
sesión de invitado o la cuenta supera el límite de vídeos pedidos. Estas son las
cifras del wiki:

| Sesión | Vídeos por hora | Peticiones de página o player por hora |
|---|---|---|
| Invitado | ~300 | ~1000 |
| Con cuenta | ~2000 | ~4000 |

- Un vídeo cuesta varias peticiones de página o player. Por eso el wiki da a la
  vez una cifra de vídeos y otra de peticiones.
- El wiki recomienda **5-10 s entre descargas**, con `-t sleep` o las opciones `--sleep-*`.
- Usar una cuenta conlleva riesgo de **baneo temporal o permanente**. El wiki
  recomienda limitar el ritmo y el volumen, y usar cuenta sólo si hace falta (mejor
  una desechable).
- YouTube impone poco a poco el **PO Token**. Los clientes por defecto no lo
  necesitan, aunque sin él puede faltar algún formato.
- **Matiz:** estas cifras son la observación empírica del proyecto yt-dlp sobre
  YouTube, **no un límite publicado por YouTube**. No he encontrado ninguna cifra
  de YouTube.

**FAQ, «HTTP Error 429: Too Many Requests or 402: Payment Required»** — <https://github.com/yt-dlp/yt-dlp/wiki/FAQ>

- *«These two error codes indicate that the service is blocking your IP address
  because of overuse.»*
- Suele ser temporal.
- Remedios que propone:
  - resolver un CAPTCHA y pasar cookies;
  - pedir el desbloqueo;
  - cambiar de IP (`--proxy`, `--source-address`).
- La FAQ también habla de un *throttling* con chunks de más de 10 MB. No aplica a
  Melora: los ficheros de audio rara vez llegan a ese tamaño y yt-dlp ya gestiona
  el chunking.
- Las cookies exportadas son de **todos** los sitios: hay que tratarlas como secreto.

**README, opciones** — <https://github.com/yt-dlp/yt-dlp/blob/master/README.md>

| Opción | Texto o valor oficial |
|---|---|
| `--sleep-requests S` | «seconds to sleep between requests during data extraction» |
| `--sleep-interval S` / `--max-sleep-interval S` | pausa antes de cada descarga, aleatoria dentro del rango |
| `-t sleep` (preset) | `--sleep-subtitles 5 --sleep-requests 0.75 --sleep-interval 10 --max-sleep-interval 20` |
| `-r, --limit-rate` | ancho de banda máximo en bytes/s |
| `--throttled-rate` | ritmo mínimo por debajo del cual se asume *throttling* y se re-extrae |
| `-N, --concurrent-fragments` | «default is 1» (fragmentos DASH/HLS en paralelo **dentro** de una descarga) |
| `-R, --retries` | 10 por defecto |
| `--extractor-retries` | 3 por defecto |

**PO Token Guide** — <https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide>

| Necesitan token GVS | No lo necesitan |
|---|---|
| `web`, `mweb`, `web_music`, `tv_simply`, `web_creator` | `tv`, `web_embedded`, `android_vr` |

- Sin token, las peticiones *«may return HTTP Error 403, or result in your
  account or IP address being blocked»*.
- **No da umbrales de volumen ni de concurrencia.**
- Recomienda un plugin proveedor (`bgutil-ytdlp-pot-provider`) frente a extraer
  el token a mano.

### 1.2 Issues y foros [issue] [terceros]

**yt-dlp #16747** (mayo de 2026), «YouTube seems to have started blocking by IP» — <https://github.com/yt-dlp/yt-dlp/issues/16747>

- Un contribuidor (ruben1PvP) responde que YouTube bloquea por IP «for years».
- Según él, ese bloqueo se manifiesta como *«Video is unavailable»* o *«Sign in to
  confirm you are not a bot»*, **no** como un 503.
- El caso del issue resultó no ser un bloqueo: un miembro lo atribuyó a que
  faltaba el runtime JS.
- **Utilidad para Melora:** esos dos textos son las señales de bloqueo ante las que
  hay que frenar.
- Choca con el clasificador: hoy `"video is unavailable"` se clasifica como
  `NOT_FOUND`, así que es ambiguo entre «vídeo borrado» y «bloqueo de IP».

**Foros y blogs:**
[render.com](https://community.render.com/t/yt-dlp-sign-in-problem/26692),
[technetexperts](https://www.technetexperts.com/fix-yt-dlp-cloud-signin-error/amp/),
[VRChat](https://ask.vrchat.com/t/specifically-youtube-videos-not-playing-as-of-yesterday/41893/10).

- El «not a bot» depende sobre todo de la **reputación de la IP**. Las IP de nube o
  de hosting compartido son las más afectadas; una IP doméstica parte con ventaja.
- Se menciona un bloqueo «agresivo» sobre las URL `videoplayback` (HTTP 403).
  Remedios: parar un rato, usar las opciones `--sleep-*` o cambiar de IP.
- Es información de segunda mano y anecdótica.

**Tube Archivist** [oficial de esa app] — <https://docs.tubearchivist.com/settings/application/>

- Dice: *«Multiple users have reported that their account got flagged and cookies
  will expire within a few hours.»*

### 1.3 ¿Hay cifras de descargas simultáneas o por hora desde una IP doméstica?

- **Por hora:** sólo las del wiki de yt-dlp: ~300 vídeos/h como invitado y
  ~2000/h con cuenta. Son empíricas del proyecto, no de YouTube.
- **Simultáneas:** **no he encontrado ninguna cifra**, ni oficial ni anecdótica
  fiable.
- La única guía práctica es la de Pinchflat (§3): 2 por defecto, y 1 si te limitan
  por IP.

**[inferencia]** YouTube cuenta peticiones por IP o sesión y por unidad de tiempo,
no «conexiones simultáneas». Por tanto:

- Lo que importa es el **ritmo agregado**.
- N slots sin pausa ≈ N × el ritmo de uno.
- 2 slots con `--sleep-interval 10` caen en el mismo régimen que 1 slot sin pausa.
- Una canción baja en pocos segundos (m13-download). Un solo worker con 5-10 s de
  pausa ya ronda 200-400 vídeos/h, que es el borde del límite de invitado.
- **2 slots con esas mismas pausas, en un lote sostenido, llegarían a 400-800/h:
  por encima del límite.**

La carga real de Melora es **a ráfagas**: importar una playlist mete de golpe 50-500
canciones. En esa ráfaga es donde importa un tope de ritmo sostenido, y donde la
diferencia entre 2 y 3 slots es irrelevante. Por eso el control de ritmo de §5.2 es
**central**, no opcional.

---

## 2. ¿Una descarga gasta CPU o red?

| Fase | Recurso | Fuente |
|---|---|---|
| Arranque de Python + yt-dlp | CPU, breve | [inferencia] |
| Extracción: páginas, player y API | red (pocas peticiones) + **resolver el reto JS con Deno** | [código Melora] + [terceros] |
| Descarga del flujo de audio | **red** (MB por canción); CPU casi nula | [inferencia] |
| Posprocesado ffmpeg | **no existe en Melora**: sin `-x` no hay transcodificación | [código Melora] |
| `ffprobe` de medición | CPU, breve | [código Melora] |

**Coste del reto JS con Deno** [terceros]:

- Fuentes: [ahaoboy, dev.to](https://dev.to/ahaoboy/improving-yt-dlp-ejs-with-rust-smaller-and-faster-5cnl)
  y el [hilo de HN](https://hn.svelte.dev/item/45898407).
- ~400 ms de arranque de Deno y ~350 ms por reto.
- En un benchmark de 316 ejecuciones, Deno tardó ~101 s en total (≈0,3 s por ejecución).
- **No está medido en Melora.**

Transcodificar con ffmpeg, por ejemplo a mp3, sí costaría segundos de CPU por
canción. Melora no lo hace, pero si algún día lo hiciera, la CPU pasaría a importar.

**[inferencia] Conclusión de la sección:**

- Por descarga, la CPU son ráfagas cortas, del orden de 1 s.
- La red se usa unos segundos; una línea doméstica de 100 Mbit/s o más aguanta
  bastantes descargas de audio en paralelo.
- El límite de YouTube (~1 vídeo cada 12 s como invitado) se alcanza **mucho antes**
  que la CPU o la red.
- **Limitar por CPU no protege de lo que de verdad falla.**
- Está por medir (§5.5).

---

## 3. Cómo lo hacen apps del estilo

| App | Concurrencia por defecto | Configuración | Pausas o ritmo | Fuente |
|---|---|---|---|---|
| **Pinchflat** (la más parecida: yt-dlp, autoalojada, por lotes) | `YT_DLP_WORKER_CONCURRENCY=2` «per queue» | número fijo por variable de entorno: *«Set to 1 if you're getting IP limited, otherwise don't touch it»* | no documentado en el README | [oficial] [README](https://github.com/kieraneglin/pinchflat) |
| **MeTube** | `MAX_CONCURRENT_DOWNLOADS=3`, *«the rest wait their turn»* | número fijo por variable de entorno | no tiene ajuste propio; se delega en `YTDL_OPTIONS` | [oficial] [README](https://github.com/alexta69/metube) |
| **Tube Archivist** | **no encontrado** en la documentación | — | *sleep interval* «at least 10 seconds to avoid throtteling and getting blocked», con ±50 % aleatorio; límite de velocidad (`--limit-rate`); `--throttled-rate` | [oficial] [docs](https://docs.tubearchivist.com/settings/application/) |
| **ytdl-sub** | sin ajuste de concurrencia en `throttle_protection` | — | `sleep_per_download_s` en rango (ejemplo 2,2-10,8 s) y `max_downloads_per_subscription` en rango, para parecer «human-like» | [oficial] [plugins](https://ytdl-sub.readthedocs.io/en/latest/config_reference/plugins.html) |
| **qBittorrent** | `MaxActiveDownloads=3`, `MaxActiveTorrents=5`, `MaxActiveUploads=3`; **cola desactivada por defecto** | número fijo | limita otra cosa (pares y disco), no el anti-bot | [oficial, código] [sessionimpl.cpp](https://github.com/qbittorrent/qBittorrent/blob/master/src/base/bittorrent/sessionimpl.cpp) |
| **JDownloader** | **no encontrado** en fuente oficial | según una guía de terceros: «Max.Dls» (descargas simultáneas) y «Max.Con» (conexiones por fichero), número fijo con límite por host | — | [terceros] [digit.in](https://www.digit.in/how-to/general/how-to-master-the-art-of-downloading-with-jdownloader-19235.html) |
| **Lidarr/Sonarr** | delega en su cliente de descarga (SABnzbd, qBittorrent...) | — | — | **conocimiento general, no verificado en la documentación oficial** |
| **yt-dlpp** (envoltorio) | `--n-dl-workers`, por defecto = **nº de CPU** | por CPU | — | [terceros] [PyPI](https://pypi.org/project/yt-dlpp) |

**Lectura:**

- Las apps de YouTube **fijan un número pequeño (2-3)** y ponen **pausas**.
- Ninguna de las verificadas ajusta la concurrencia por CPU. Sólo lo hace un
  envoltorio menor (yt-dlpp).
- Ninguna documenta concurrencia adaptativa.
- Pinchflat es la referencia más cercana: 2, y bajar a 1 si te limitan por IP.

---

## 4. Limitar por CPU del contenedor, y concurrencia adaptativa

### 4.1 Docker y Compose [oficial]

Fuente: <https://docs.docker.com/engine/containers/resource_constraints/>

- **`cpus`** (en Compose: `cpus:` o `deploy.resources.limits.cpus`):
  - equivale a `--cpu-period=100000` + `--cpu-quota`;
  - al pasarse del límite, el contenedor se **frena** (*«limited to before being
    throttled»*), **no se mata** (eso sólo ocurre con la memoria, por OOM).
- **`cpu_shares`**: es un peso relativo, *«only enforced when CPU cycles are
  constrained»*. Si sobra CPU, no limita nada.
- **`cpuset-cpus`**: fija qué núcleos puede usar.

[inferencia] Efecto sobre este worker:

- Con un techo bajo, la extracción, Deno y ffprobe tardan más, pero las descargas
  siguen funcionando.
- `acquire_timeout_seconds = 600` deja margen de sobra.
- El techo protege del pico del worker a la API, la base de datos y el reproductor
  del host. **No protege de YouTube.**

### 4.2 Concurrencia adaptativa (AIMD)

AIMD (*additive increase, multiplicative decrease*) es el patrón del control de
congestión de TCP: subir el límite de uno en uno mientras todo va bien y recortarlo
de golpe ante un error.

**Referencias genéricas** [terceros]:

- [`congestion-limiter`](https://docs.rs/crate/congestion-limiter/latest): algoritmos
  que tratan como pérdida un 429/503 explícito.
- [`rate_limiter_aimd`](https://docs.rs/rate_limiter_aimd): +1 por ventana correcta,
  ×0,9 cuando los errores superan un umbral.
- [Nota de NVIDIA NeMo](https://docs.nvidia.com/nemo/datadesigner/latest/dev-notes/owning-the-model-stack):
  +1 tras 25 éxitos seguidos; ante un 429, ×0,75 y enfriamiento (`Retry-After`, o
  2 s si no viene).

**No he encontrado** ningún front-end de yt-dlp ni gestor de descargas de vídeo o
música que use AIMD.

**[inferencia] Por qué no conviene un AIMD clásico aquí:**

- La señal de YouTube llega **tarde y con castigo**: un bloqueo de IP o un «not a
  bot» puede durar horas o días.
- Buscar el techo a base de chocar con él castiga la IP doméstica del owner, y con
  ella también su navegación.
- Sí tiene sentido la mitad «bajar ante error», con una subida lenta y **con techo**.

---

## 5. Recomendación para Melora

Cada punto lleva su origen: **(ref)** sale de una referencia citada arriba;
**(propia)** es propuesta mía.

### 5.1 Concurrencia: slots fijos y pequeños

Los slots no se derivan de la CPU.

| Ajuste | Arranque | Origen |
|---|---|---|
| `max_parallel_jobs` (instancia) | **2** | (ref) valor por defecto de Pinchflat y prototipo admin «Maximum parallel jobs = 2» |
| `max_concurrent_jobs_per_user` | **1** con 2 slots (`max(1, floor(slots × 50 %))`) | (ref) ADR-0005 §5.10 |
| Techo de CPU del `worker` en compose (`cpus:`) | p. ej. **1.0**, o la mitad de los núcleos del host | (propia) red de seguridad, no gobernador; valor por confirmar con §5.5 |

Respuesta directa al owner:

- Techo de CPU: **sí**, como protección del host.
- «Descargar a lo máximo que permita la CPU»: **no**. La CPU nunca avisaría antes
  de que YouTube bloquee.

### 5.2 Ritmo de la instancia: el control central

**Separación mínima global entre arranques de job (propia).**

- Ningún slot arranca una descarga si no han pasado **X s** desde que arrancó la
  anterior, sea del slot que sea.
- Es lo que `--sleep-interval` hace dentro de un proceso, llevado al nivel de la
  instancia. Así el ritmo no crece al añadir slots.
- Arranque propuesto: **X = 20 s con ±25 % de aleatoriedad**, unos 180 vídeos/h,
  por debajo de los ~300/h de invitado. Deja margen para el tráfico de búsqueda y
  catálogo, que sale de la misma IP.
- Referencias: 12 s equivale a ~300/h, el límite empírico (ref, wiki de yt-dlp);
  ~24 s, a ~150/h.
- Con esto, los 2 slots sirven para que una descarga lenta no bloquee a la
  siguiente y para el reparto justo; **no** multiplican el ritmo.

**Pausas dentro de cada descarga (yt-dlp).**

- Mantener `--sleep-requests 1`. (ref) Es más conservador que los 0,75 s del preset `-t sleep`.
- `--sleep-interval 5 --max-sleep-interval 10` es redundante si existe la
  separación global. Sólo hace falta si la separación global no se implementa en M15.
  (ref) Wiki de yt-dlp (5-10 s); Tube Archivist (≥10 s ±50 %); ytdl-sub (rangos aleatorios).
- **Dejar `-N` en 1.** Más fragmentos son más conexiones simultáneas a la misma IP.
  (propia; el 1 es el valor oficial por defecto)
- **No usar `--limit-rate` por defecto**, porque el ancho de banda no es lo que
  limita. Se puede exponer como ajuste opcional del admin, como hace Tube
  Archivist. (ref, opcional)

### 5.3 Frenada automática (propia, con forma de AIMD sólo en la bajada)

**Señales de bloqueo:**

| Señal | Hoy | Origen |
|---|---|---|
| `HTTP Error 429` / `403` | reconocida como `RATE_LIMITED` | — |
| `"Sign in to confirm you're not a bot"` | reconocida como `FORBIDDEN` | — |
| `"This content isn't available, try again later"` | **no reconocida**: cae en `UPSTREAM_CHANGED` | wiki de yt-dlp: es el límite de ritmo |
| `402` | no reconocida | FAQ de yt-dlp |

**Ante cualquiera de ellas, freno de instancia, no sólo del job:**

- bajar a **1 slot**;
- **pausar toda la cola** unos minutos, reutilizando el suelo de 5 min de
  `RATE_LIMITED` y haciéndolo crecer si el bloqueo se repite;
- duplicar la separación global de §5.2.

**Ante `FORBIDDEN`** («not a bot»): pausa más larga y aviso al admin, porque es el
caso que pide credenciales (D-29, M24b).

**Recuperación:** volver a los valores normales tras **M descargas limpias
seguidas** (por ejemplo, 20). **Nunca** pasar de `max_parallel_jobs` ni bajar de la
separación configurada.

**Riesgo anotado, sin cambio propuesto aquí:**

- `"video is unavailable"` va hoy a `NOT_FOUND`, pero también puede ser un bloqueo
  de IP (#16747).
- Una racha de `NOT_FOUND` en pistas que antes bajaban sería una señal de bloqueo.
- La decisión es de arquitectura.

### 5.4 Lo que no se recomienda

- **Concurrencia derivada de la CPU** (§2).
- **Cookies o cuenta para subir el límite a ~2000/h**, por el riesgo de baneo y
  porque las cookies caducan en horas. (ref) wiki de yt-dlp y Tube Archivist. Es
  decisión de D-29/M24b.
- **Un proveedor de PO token (bgutil)**, salvo que los clientes por defecto empiecen
  a fallar. (ref) PO Token Guide.

### 5.5 Qué medir en el paquete de prueba del owner

Lote de ~30 canciones (por ejemplo, una playlist importada), con 2 slots y la
separación global puesta:

1. **CPU:** `docker stats` del contenedor `worker`; anotar el CPU % máximo y el
   medio. Confirma o refuta §2.
2. **Tiempo por descarga** (de asignación a fin) y **ritmo real** en vídeos/h.
   Tiene que quedar cerca del objetivo de §5.2 y por debajo de ~300/h.
3. **Errores de bloqueo:** 429/403, «not a bot», «content isn't available» y
   `NOT_FOUND` inesperados. **Cero** es la condición para mantener los valores.
4. **Red:** ancho de banda durante las descargas. Se espera muy por debajo del de
   la línea.
5. **Cómo leer el resultado:**

   | Medición | Decisión |
   |---|---|
   | CPU baja, red baja y cero bloqueos | valores correctos; acortar la separación sólo con otra medición igual (nunca por debajo de 12 s) |
   | Algún bloqueo | 1 slot y una separación mayor en producción (opción (b) de Q4; ref: Pinchflat) |

### 5.6 Resumen de origen

| Viene de referencias | Es propio |
|---|---|
| 2 slots (Pinchflat, prototipo) | separación global entre arranques y su valor (20 s) |
| 1 por usuario (ADR-0005) | frenada de instancia con recuperación lenta |
| ~300 vídeos/h de invitado y 5-10 s entre descargas (wiki de yt-dlp) | techo de CPU como red de seguridad |
| pausas aleatorias (Tube Archivist, ytdl-sub) | lectura de las rachas de `NOT_FOUND` |
| `-N 1` (valor oficial por defecto) | umbrales concretos: 20 limpias, pausa creciente desde 5 min |
| no usar cuenta por defecto (yt-dlp, Tube Archivist) | — |

---

## Fuentes

**Oficiales:**

- yt-dlp:
  - [wiki Extractors](https://github.com/yt-dlp/yt-dlp/wiki/Extractors)
  - [FAQ](https://github.com/yt-dlp/yt-dlp/wiki/FAQ)
  - [README](https://github.com/yt-dlp/yt-dlp/blob/master/README.md)
  - [PO Token Guide](https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide)
- Apps de referencia:
  - [MeTube](https://github.com/alexta69/metube)
  - [Pinchflat](https://github.com/kieraneglin/pinchflat)
  - [Tube Archivist](https://docs.tubearchivist.com/settings/application/)
  - [ytdl-sub](https://ytdl-sub.readthedocs.io/en/latest/config_reference/plugins.html)
  - [qBittorrent sessionimpl.cpp](https://github.com/qbittorrent/qBittorrent/blob/master/src/base/bittorrent/sessionimpl.cpp)
- Docker:
  - [Docker resource constraints](https://docs.docker.com/engine/containers/resource_constraints/)

**Issues:**

- [yt-dlp #16747](https://github.com/yt-dlp/yt-dlp/issues/16747)

**Terceros:**

- Bloqueos por IP y «not a bot»:
  - [Render community](https://community.render.com/t/yt-dlp-sign-in-problem/26692)
  - [technetexperts](https://www.technetexperts.com/fix-yt-dlp-cloud-signin-error/amp/)
  - [VRChat forum](https://ask.vrchat.com/t/specifically-youtube-videos-not-playing-as-of-yesterday/41893/10)
- Coste del reto JS:
  - [dev.to ahaoboy](https://dev.to/ahaoboy/improving-yt-dlp-ejs-with-rust-smaller-and-faster-5cnl)
  - [HN](https://hn.svelte.dev/item/45898407)
- Otros gestores:
  - [digit.in JDownloader](https://www.digit.in/how-to/general/how-to-master-the-art-of-downloading-with-jdownloader-19235.html)
  - [yt-dlpp](https://pypi.org/project/yt-dlpp)
- AIMD:
  - [congestion-limiter](https://docs.rs/crate/congestion-limiter/latest)
  - [rate_limiter_aimd](https://docs.rs/rate_limiter_aimd)
  - [NVIDIA NeMo AIMD](https://docs.nvidia.com/nemo/datadesigner/latest/dev-notes/owning-the-model-stack)

**No encontrado:**

- cifra oficial de YouTube sobre ritmo o concurrencia;
- cifra de descargas simultáneas toleradas;
- concurrencia por defecto de Tube Archivist y JDownloader en fuente oficial;
- documentación oficial de Lidarr/SABnzbd sobre concurrencia;
- gestor de descargas que use AIMD.
