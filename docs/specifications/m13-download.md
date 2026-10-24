# M13 — Descarga de una pista

Estado: **plan aprobado el 2026-10-10** (D-115) · Depende de M11 y M5b · Siguiente: M14 (lotes)

ADR-0005 es la especificación normativa y tiene 921 líneas. **Este documento no la
reinterpreta**: dice qué trozo de ella entra en M13, qué trozo espera y por qué el
corte cae donde cae. Si algo de aquí contradice ADR-0005, manda el ADR.

## 1. Lo que M13 entrega

El owner eligió «mínimo honesto **más** progreso por polling» (D-115). En orden de
dependencia:

1. **Tablas `acquisition_job` y `job_requester`** con el único parcial sobre
   `(track_id, variant_key)` para estados no terminales. Ese índice **es** la
   garantía de D-09/D-34 — dos usuarios no descargan lo mismo dos veces — y es
   estructural, no una comprobación de código (ADR-0005 §1).
2. **Pipeline `EnsureAvailability`**, punto de entrada único, con la firma canónica
   de ADR-0005 §3. Las etapas E1–E3 en una transacción y en el orden del ADR:
   **identidad confirmada y vigente (E1)** → autorización → **pool primero** →
   cuota, bajo el advisory lock por usuario → política ante `failed` →
   convergencia.

   > **Corregido el 2026-10-10.** La versión anterior de esta línea enumeraba
   > «E1–E3» y luego listaba «autorización → pool → cuota → política →
   > convergencia», **sin nombrar la resolución de identidad**. Eso no es E1:
   > E1 es asegurar que `(track_id, variant_key)` es un mapeo **confirmado**
   > (ADR-0001 §5.1) y **vigente**, siguiendo `merged_into_id` y `TrackAlias`
   > (ADR-0001 §9), y el ADR dice expresamente que *un `CandidateMatch` no
   > puede entrar en el pipeline*.
   >
   > La omisión tuvo consecuencia: la implementación etiquetó como «E1» una
   > comparación de `variant_key` y no comprobó identidad ni fusión. Lo encontró
   > la revisión (H2), y el agente que lo escribió no tenía por qué dudar del
   > plan. Dos cosas se siguen de ahí y por eso entran en M13:
   >
   > - Sin identidad confirmada, el worker recibe un job **sin `video_id` que
   >   descargar**, y en M13 no hay ningún camino que ejecute la escalera de
   >   identidad desde el job.
   > - Con un `track_id` **fusionado** se crea un job sobre la identidad muerta
   >   **en paralelo** al de la pista superviviente, y el único parcial no puede
   >   verlo porque son `track_id` distintos. Es decir, rompe la misma
   >   convergencia que el índice existe para garantizar.
   >
   > Se reutiliza `matching/store.confirmed_identity_of`, que M12 ya entregó.
   >
   > Y el **advisory lock por usuario** de la cuota también entra, por la misma
   > razón de conformidad: ADR-0005 §5.7 lo exige literalmente *«para que D-57
   > sea un límite real y no aproximado»*, y `advisory-lock-keys.md` ya tiene la
   > clave reservada (`classid 5`, `objid = user_id`). Lo que §2 difiere a M15 es
   > el **otro** lock, el del scheduler (`classid 4`, §5.9). Confundirlos fue mío.
3. **Puerto `AudioSource`** (ADR-0002 §2.2) con `YouTubeMusicAudioSource` sobre
   yt-dlp. Primera implementación del rol `DownloadProvider` de D-02.
4. **Worker real**: reclamación con `SELECT … FOR UPDATE SKIP LOCKED`, lease con
   heartbeat, reaper de leases expirados, limpieza de temporales al arrancar.
5. **Publicación atómica** (ADR-0004 §3): descarga a `/data/tmp/jobs/<job_id>/`,
   medición con `ffprobe`, `sha256` del fichero publicado, `rename` al layout
   direccionado por contenido, y **sólo entonces** `audio_asset.state = available`
   y el enlace `track_asset`.
6. **Reintentos con backoff** y la taxonomía de errores de ADR-0005 §8. Entran en
   M13 porque un fallo de red sin reintento deja el job muerto, y eso no es «una
   descarga correcta»: obligaría a volver a tocar la máquina de estados en M14.
7. **Cancelar lo propio** (D-35): un job sin solicitantes activos pasa a
   `cancelled`.
8. **Progreso por polling** (adelanto parcial de M16, decisión del owner):
   `bytes_done`, `bytes_total`, `percent`, `speed_bps`, `eta_s` con los nombres de
   contrato de ADR-0005 §11 y su regla dura — **si no hay `bytes_total`, `percent`
   y `eta_s` son `null`**, nunca un número inventado (D-37).
9. **Cliente**: el botón Download pide de verdad, la fila proyecta su estado y el
   progreso se consulta por polling.

## 2. Lo que M13 **no** entrega, y dónde vive

| Fuera de M13 | Dónde | Por qué no aquí |
|---|---|---|
| Equidad entre usuarios, `user_scheduler_state`, advisory lock del scheduler | **M15** (ADR-0005 §5) | Con un job a la vez no hay nada que repartir. Implementarla sin contención real sería escribir un algoritmo distribuido que ninguna prueba puede ejercitar todavía |
| `BulkDownloadRequest`, `BulkDownloadItem`, `effective_rank` | **M14** (ADR-0005 §16) | Sin lotes, el rango no tiene de qué derivarse |
| Barra de progreso en la UI, progreso agregado de lote | **M16** (ADR-0005 §16.10) | M13 entrega los **datos** de progreso; pintarlos y agregarlos es M16 |
| SSE / `NOTIFY` hacia el cliente | **M19** (ADR-0009) | M13 hace polling, que ADR-0009 exige como modo degradado obligatorio: no es trabajo desechable |
| Pausa administrativa global, cola global con atribución | **M24c** | Necesita la UI de administración |
| Streaming, `Range`, transcodificación, caché | **M17** (ADR-0008) | M13 deja el fichero en la pool; servirlo es otro milestone |
| Pick de **fuente** (`awaiting_pick` del job) | ver §6 | Decisión de alcance, razonada abajo |

### 2.1 El estado `awaiting_pick` del job se crea pero no se usa

ADR-0005 §10 distingue **dos** picks: el de **identidad** (M12, ya entregado) y el de
**fuente** (¿cuál de los streams que ofrece YouTube Music para este vídeo?). El
segundo sólo aparece «si ningún stream domina».

En M13 el estado existe en el `CHECK` de la tabla —quitarlo obligaría a una
migración para añadirlo— pero **ningún camino lo produce**: con una sola fuente y el
criterio de D-70 («conservar el mejor stream nativo disponible») siempre hay un
stream que domina, y la selección es determinista. Queda anotado como hueco
conocido, no como funcionalidad a medias: no hay ningún control en la UI que
prometa resolverlo.

### 2.2 La consecuencia de §2.1 que no saqué, y que rompió la cadena entera

**Encontrado el 2026-10-12 midiendo, no leyendo.** Pedí una descarga de verdad
por el servicio real y miré el estado en la base:

```
peticion -> outcome=accepted state=requested
d5c2eae6-... | requested |  | 0 |      <- y ahi se queda para siempre
```

ADR-0005 §2 define la secuencia `requested → resolving → queued`, y su tabla
dice que `requested` **no es reclamable** y que `resolving` sí («trabajo
corto»): un worker coge el job en `resolving`, elige el stream de la fuente y lo
pasa a `queued`.

Pero §2.1 decidió que **en M13 no hay elección de fuente**, y no saqué la
consecuencia: eso deja `resolving` como un salto vacío que nadie implementó.
Medido: un job nace `requested`, el worker sólo reclama `queued`, y los únicos
sitios que escriben `queued` son el reencolado de un `failed`, el reintento tras
fallo y el reaper. **Nada mueve un job recién creado.** Ninguna descarga habría
empezado nunca.

**La decisión:** en M13 la admisión deja el job en **`queued`** al terminar con
éxito. El trabajo que la secuencia del ADR reparte entre `requested` y
`resolving` o ya está hecho en la admisión —la identidad, que es E1— o no existe
todavía —la elección de fuente—. Saltar a un estado que no tiene nada que hacer
no es fidelidad al ADR: es una cola que no avanza.

Cuando llegue la elección de fuente, la admisión volverá a dejar el job en
`requested` y un worker lo llevará por `resolving`. Queda dicho aquí para que
ese día se lea como lo que es: recuperar un salto que M13 se salta a propósito,
no inventar uno nuevo.

> **Por qué ninguna prueba lo vio, y van veintitrés.** Las del servicio
> comprueban que el job se crea en `requested`, que es **correcto** según el
> ADR. Las del worker siembran jobs en `queued` con dobles, que es **correcto**
> en aislamiento. Las dos capas en verde, y la junta entre ellas sin probar por
> nadie. Es la firma exacta de los fallos de M11 y M12, y la tercera vez que el
> hueco nace de mi plan y no de quien lo implementó.

## 3. Modelo de datos (migración `0016`)

Subconjunto de ADR-0005 §1. **No se crean las columnas de lote** (`eff_local_rank`,
`eff_bulk_created_at`, `eff_bulk_id`): su derivación está en §16.6 y no hay de qué
derivarla hasta M14. Crearlas ahora serían tres columnas sin consumidor, que es lo
que `.claude/rules/code-style.md` prohíbe.

`acquisition_job`: `id`, `track_id`, `variant_key`, `state`, `phase`,
`admin_priority`, `attempts`, `next_attempt_at`, `locked_by`, `lease_expires_at`,
`lease_recoveries`, `cancel_requested`, `bytes_done`, `bytes_total`,
`progress_updated_at`, `failure_class`, `failure_reason`, `created_at`,
`first_eligible_at`, `terminal_at`, `resulting_asset_id`.

`job_requester`: `job_id`, `user_id`, `origin`, `state`, `requested_at`,
`resolved_at`.

`job_attempt` y `job_event` según §1. `job_event` es append-only, con el mismo
patrón de guardia que `audit_event` (M5b).

**Invariantes como constraints, no como código:**

- Único parcial `(track_id, variant_key)` donde `state NOT IN ('available','failed','cancelled')`.
- Único parcial `(job_id, user_id)` donde `state IN ('active','paused')`.
- `CHECK` de `state`, `phase`, `origin`, `failure_class` y `job_requester.state`,
  cada uno con su enum de dominio. **AT-11 los comprueba**: todo enum de dominio
  debe ser subconjunto de la tupla del `CHECK` de su migración.
- `resulting_asset_id` sólo puede estar puesto si `state = 'available'`.

## 4. El puerto y el adaptador

```
AudioSource
  probe(track_id, variant_key)  -> formatos ofrecidos
  acquire(job, on_progress)     -> fichero + metadatos técnicos medidos
```

Reglas de la frontera, iguales que en `MusicCatalogProvider` (AT-10): ningún tipo,
campo crudo ni excepción de yt-dlp cruza. La taxonomía de errores es la de ADR-0002
§5.3, traducida en el adaptador.

**Qué stream se pide.** D-70 dejó `preferred_source_format` **sin fijar** a
propósito, hasta probar en Android y Windows. Así que el valor por defecto es
«el mejor audio nativo», y el ajuste existe y es configurable (invariante 5) para
que la prueba de D-70 se pueda hacer sin tocar código.

### 4.1 `bestaudio`, nunca `bestaudio/best` — y por qué, medido

Downtify pide `-f bestaudio/best` y ordena los `player_client` como
`ios,android,web_embedded,mweb,web,tv`, con un comentario que explica que `ios`
y `android` van primero porque dan audio sin necesitar runtime de JavaScript.
Parece el ajuste bueno, y para Melora es una trampa. Medido el 2026-10-10 sobre
`b4tTvUmxdeE`:

| orden de clientes | `-f bestaudio` | `-f bestaudio/best` |
|---|---|---|
| el de Downtify | **falla**: «Requested format is not available» | baja un `.mp4` con **dos streams**, `h264` + `aac`, 2 958 285 bytes |
| el de defecto | `.webm`, opus, **un solo** stream de audio, 2 332 762 bytes | igual |

Dos conclusiones, y las dos cambian el adaptador:

1. **No se adopta el orden de Downtify.** Con esos clientes no hay ningún
   formato sólo-audio para esta pista; el `/best` lo tapaba cayendo a un stream
   combinado. Downtify no lo nota porque transcodifica todo a mp3 320 y el vídeo
   se cae por el camino. Melora guarda la esencia original (D-39, D-69), así que
   para Melora eso significa **meter vídeo en la pool de audio**.

2. **Se pide `bestaudio` a secas.** Un `/best` que baja vídeo en silencio es
   peor que un fallo limpio: gasta bytes, pone un `container` y un `codec`
   equivocados, y hace que el bitrate medido sea una mentira -- los 158 658 bps
   del `.mp4` son el **combinado**, no el del audio. Si no hay formato
   sólo-audio, eso es una condición real que se trata (`FailureClass`), no algo
   que se disimula.

### 4.2 La validación que esto convierte en obligatoria

El fichero publicado debe tener **exactamente un stream de audio y ningún
stream de vídeo**, comprobado con `ffprobe` antes de publicar. No es una
comprobación de cortesía: es lo que hace honesto el bitrate.

`ffprobe` devuelve `bit_rate = N/A` a nivel de stream para Opus en WebM, así que
el bitrate sale de `format.bit_rate` -- y ése sólo es el del audio **si el
fichero no lleva nada más**. Sin esta validación, el caso de arriba habría
escrito 158 658 bps en `audio_asset` como si fuera el bitrate del audio, que es
exactamente lo que D-37 prohíbe.

**La comprobación, medida (2026-10-10).** Contar streams por tipo discrimina
limpiamente:

```
ffprobe -v error -select_streams v -show_entries stream=index -of csv=p=0 <fichero>
```

Cero líneas ⇒ no hay vídeo. Lo mismo con `-select_streams a` debe dar
exactamente una. Comprobado sobre dos ficheros, el bueno descargado de verdad y
el malo fabricado con `ffmpeg` pegándole un stream de vídeo:

| | streams de audio | streams de vídeo | `format.bit_rate` |
|---|---|---|---|
| audio suelto (`.webm`, Opus) | 1 | **0** | 125 097 |
| con vídeo pegado (`.mp4`) | 1 | **1** | 106 379 |

Y ese `106 379` es el argumento entero de esta sección: **no** es el bitrate del
audio, **ni** es un valor obviamente roto que alguien notaría. Es un número
verosímil que se habría guardado en `audio_asset.bitrate_bps` y que la UI habría
mostrado al usuario como la calidad de su pista. Un dato falso que parece bueno
es peor que un fallo.

### 4.3 Lo que no se copia de Downtify, y es deliberado

- `nocheckcertificate: True` (`downloader.py:508`). Debilitar la verificación de
  TLS está prohibido por D-48 y por `.claude/rules/security.md`.
- `remote_components: ['ejs:github']` (`downloader.py:533`): yt-dlp descargando
  y ejecutando un solver de JavaScript desde GitHub en tiempo de ejecución.
  ADR-0010 §4.3 lo prohíbe expresamente y por eso el runtime de JS va fijado en
  la imagen.
- La transcodificación incondicional a mp3 320 (`downloader.py:537-542`):
  segunda pérdida de calidad, que es justo lo que D-39 y D-69 no permiten.
- La resolución del fichero final por `glob` del basename
  (`downloader.py:576-582`): nuestra ruta sale del hash del contenido, así que
  el problema no existe.
- **La ausencia de clasificación de errores.** Downtify no distingue un 403 de
  un vídeo borrado de un 429: todo acaba en `status='error'` con el mensaje
  crudo de yt-dlp enseñado al cliente. Aquí no es referencia, es contraejemplo;
  la taxonomía es la de ADR-0005 §8.
- Las credenciales en un `cookies.txt` en claro apuntado por variable de
  entorno. Melora las quiere en el almacén cifrado de instancia (D-29), y al
  subproceso se le pasan por fichero temporal o entrada estándar, **nunca** como
  argumento, porque los argumentos los ve cualquier proceso de la máquina
  (ADR-0010 §4.3 punto 5).

### 4.4 El transporte del progreso, medido (2026-10-10)

Downtify lee el progreso con un **hook de Python en proceso**, y nosotros
ejecutamos yt-dlp como **subproceso** (ADR-0010 §3.5), así que ahí no hay nada
que copiar: es un hueco que Downtify no resuelve para este caso. Medido contra
la imagen del worker, esto funciona:

```
--newline --progress
--progress-template "PROG|%(progress.status)s|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s"
--print "after_move:FINAL|%(filepath)s"
```

y produce líneas así:

```
PROG|downloading|1024|2332762|NA|537879.435942392|4
PROG|downloading|3072|2332762|NA|1284636.2799601196|1
FINAL|/tmp/pg/a.webm
```

Tres cosas que importan y que cuesta turnos descubrir:

1. **`--progress` es obligatorio.** Sin él, yt-dlp **no emite ninguna línea de
   progreso** cuando la salida no es una terminal, que es siempre nuestro caso.
   Comprobado: la primera medición, sin ese flag, no dio ni una línea.
2. **`NA` es el literal que yt-dlp pone cuando no sabe un valor.** Hay que
   parsearlo como ausencia, nunca como número. Es la regla de D-37 y de
   ADR-0005 §11: si no hay `bytes_total`, `percent` y `eta_s` son `null`, no un
   número inventado. Un `NA` convertido a `0` sería una barra de progreso que
   miente.
3. **`--print after_move:%(filepath)s` da la ruta final** de forma fiable, lo
   que de paso evita el `glob` del basename que Downtify usa y que su propio
   comentario reconoce como frágil con títulos que llevan corchetes.

La velocidad la calcula yt-dlp, no el cliente, así que cumple D-37 («el
progreso lo produce el servidor»). Si se prefiere derivarla de deltas propios,
los bytes están ahí para hacerlo.

### 4.5 Clasificar un fallo de yt-dlp, medido (2026-10-11)

ADR-0005 §8 exige distinguir `transient`, `not_found`, `forbidden`,
`rate_limited` y `upstream_changed`, porque cada uno tiene una política
distinta: unos se reintentan con backoff y otros son terminales. Downtify no
sirve de referencia —no clasifica nada, todo acaba en `status='error'` con el
mensaje crudo—, así que hay que medirlo.

Medido contra la imagen del worker:

```
existe             -> exit 0,  y `--simulate --print` da id|duration sin bajar bytes
id inexistente     -> exit 1,  "ERROR: [youtube] <id>: This video is unavailable"
id malformado      -> exit 1,  "ERROR: [youtube:truncated_id] ...: Incomplete YouTube ID"
host inalcanzable  -> exit 1,  "ERROR: [generic] ...: Unable to download webpage:
                                [Errno -2] ... (caused by TransportError(...))"
```

**El código de salida es `1` para todo y no discrimina nada.** La clase vive
únicamente en el texto de `stderr`, es decir en cadenas en inglés de un programa
que publica versiones **porque el origen se rompe** (ADR-0010 §4.2). Dos
consecuencias de diseño:

1. **`probe` sale gratis.** `--simulate --print` da disponibilidad y duración sin
   descargar un byte, que es exactamente lo que ADR-0002 §2.2 pide del puerto.
2. **Un error que no reconocemos se clasifica como `upstream_changed`**, no como
   `transient`. Y es deliberado: `upstream_changed` es terminal y levanta alarma
   de salud del proveedor (ADR-0005 §8), mientras `transient` reintentaría cinco
   veces con backoff y se callaría. Si yt-dlp empieza a decir algo que no
   entendemos, eso **es** la señal de que el origen o la herramienta cambiaron, y
   queremos enterarnos a la primera en vez de que se disuelva en reintentos.

   Dicho de otro modo: el lado seguro de una clasificación desconocida es fallar
   fuerte, no insistir en silencio.

Y la fragilidad queda anotada donde toca: el adaptador reconoce patrones de
`stderr`, así que **una prueba debe fijar los patrones medidos arriba**. El día
que yt-dlp cambie el texto, lo que tiene que ponerse rojo es esa prueba, no una
descarga en producción.

#### 4.5.1 Tres casos que no son «desconocidos», y el 403 es el importante

La regla «lo desconocido es `upstream_changed`» es un buen **valor por defecto**
y se queda. Pero al implementarla, tres de los fallos más frecuentes caían en
ella, y **no son desconocidos en absoluto**: dos están en la propia tabla de
ADR-0005 §8 y el tercero lo medí en vivo.

| `stderr` | caía en | es |
|---|---|---|
| `HTTP Error 403: Forbidden` al bajar los datos | `upstream_changed` | **reintentable** |
| `HTTP Error 429: Too Many Requests` | `upstream_changed` | `rate_limited` |
| `not available in your country` | `upstream_changed` | `forbidden` |

**El 403 es el que más importa, porque es el fallo real que esta sesión
produjo.** Al probar el toolchain salió `unable to download video data: HTTP
Error 403: Forbidden`, con la extracción de metadatos funcionando; probé cinco
`player_client` alternativos y fallaron todos; y al reintentar sin cambiar
**nada**, bajó. Era anti-bot pasajero, probablemente disparado por mis propias
sondas repetidas.

Clasificado como `upstream_changed`, ese caso dejaría la descarga **muerta para
siempre** —es terminal, sin reintento— y además levantaría la alarma de «yt-dlp
está roto» cuando no lo está. El fallo más probable del sistema tratado como el
más grave.

**Se clasifica `rate_limited`**, y no `transient`, por lo que dice ADR-0005 §8:
`RateLimited` reintenta con **suelo alto** (5 min; **retirado en M15**, S5: ahora frena
la instancia el freno de ADR-0028 §4) y *«no cuenta como intento de
calidad: se limita por separado para no agotar los intentos por culpa del
proveedor»*. Eso describe el anti-bot exactamente: no es un fallo de red
cualquiera, es el origen pidiendo que bajemos el ritmo.

Y encaja con el `Forbidden` del ADR, que habla de *anti-bot **persistente***: un
403 que insiste agota los reintentos y acaba terminal por el camino normal. La
distinción entre pasajero y persistente la hace el contador de intentos, no el
clasificador.

> **De dónde salió el hueco, dicho para que no se repita.** Mi encargo decía
> «no inventes patrones no medidos», y el agente obedeció bien: lo que faltaba
> era que yo **incluyera el 403 que ya había medido**. El dato existía en la
> sesión y no llegó al encargo. Es la regla 3 de `agent-boundaries.md` —darle
> los hechos verificados en el propio encargo— incumplida por mí.

### 4.6 Lo que sí se toma, porque son hechos y no código

Los números de robustez, que son configuración y no expresión protegida (D-01):
`--retries 10`, `--fragment-retries 10`, `--extractor-retries 3`,
`--socket-timeout 30`, `--sleep-requests 1`, `--no-playlist`.

Y un hueco de Downtify: **no tiene timeout global de job**, sólo
`socket_timeout` por socket, así que una descarga colgada ocupa un permiso
indefinidamente.

> **Corregido el 2026-10-12.** Esta sección decía que «aquí eso lo cubre el
> lease, que expira y devuelve el job a `queued`». **Es falso, y lo encontró la
> revisión de código.** El lease protege de que el worker **muera**, no de que
> se **cuelgue**: mientras el proceso viva, el *heartbeat* renueva el lease cada
> 30 s sin mirar si la descarga avanza. Así que un yt-dlp colgado mantiene el
> job vivo indefinidamente — y como el worker procesa de uno en uno, **detiene
> la cola entera**, que es exactamente el hueco de Downtify que esta frase
> presumía de heredar resuelto.
>
> Van veinticinco casos de texto que afirma lo que el código no hace, y éste es
> mío: escribí la comparación favorable sin comprobar que la mecánica la
> sostuviera. Lo que de verdad hereda el lease es la recuperación tras la
> **muerte** del worker, que sí está verificada por prueba (ADR-0005 §9).
>
> **Cerrado el 2026-10-12.** Hay un **plazo global por intento**,
> `acquire_timeout_seconds`, con 600 s de arranque y configurable. Al vencer se
> clasifica `TRANSIENT` —reintentable con backoff, y si el cuelgue se repite los
> intentos se agotan y acaba terminal por el camino normal, igual que el 403
> anti-bot— y **se mata el subproceso**: un `wait_for` que sólo cancela la
> corrutina dejaría al hijo huérfano consumiendo red y CPU.
>
> Los 600 s no son arbitrarios: yt-dlp puede gastar varios minutos sólo
> reintentando conexión antes de bajar el primer byte (`--retries 10` con
> `--socket-timeout 30`), así que un plazo de minutos acota el caso peor sin
> estorbar al normal, donde una canción tarda segundos.
>
> **Lo que sigue abierto** es la **detección de estancamiento** —sin progreso
> durante N intervalos ⇒ abortar—, que es más precisa: un plazo fijo acota el
> peor caso pero no distingue «lento» de «colgado». Queda como refinamiento.

**Qué se guarda.** El stream tal y como llega (D-39, D-69). **Sin remux en M13**:
D-69 lo permite «cuando haga falta», y en M13 no hace falta —nada consume el
fichero todavía, porque el streaming es M17—. `ffprobe` sólo **mide**; no reescribe.

## 5. Medición y publicación

`ffprobe` rellena `codec`, `bitrate_bps`, `sample_rate_hz`, `channels` y
`duration_ms_measured`. **Medidos, no declarados**: es lo que exige D-37 y lo que
ADR-0002 §2.2 pide del puerto. El owner aprobó instalar ffmpeg/ffprobe en la imagen
(D-115).

Validación antes de publicar: la duración medida debe caer dentro de la tolerancia
de la pista; si no, el intento falla con «el audio obtenido no corresponde a la
pista» (ADR-0005 §8, última fila), que es el mismo criterio que M11 aplica a los
candidatos.

Orden de publicación, y el orden importa: `rename` **antes** de `state = available`.
Al revés, la pool anunciaría un asset cuyo fichero todavía no está en su sitio.

### 5.1 El `rename` cruza dispositivos y falla (medido el 2026-10-12)

**La publicación atómica estaba rota en producción tal como está desplegada**, y
sólo se vio ejecutando una descarga de verdad dentro del contenedor:

```
OSError: [Errno 18] Invalid cross-device link:
  '/data/tmp/jobs/<job_id>/b4tTvUmxdeE.webm' -> '/data/media/audio/15/e5/<sha>.webm'
```

Comprobado aparte, sin red:

```
/data/tmp    -> overlay      (la capa del contenedor)
/data/media  -> /dev/sdd     (el volumen)

os.replace entre los dos    -> errno 18, EXDEV
os.replace dentro de media  -> OK
```

La causa es el reparto de volúmenes: `docker-compose.yml` monta `media`, `cache`
e `instance`, y **no monta nada en `/data/tmp`**, así que los temporales del
worker viven en la capa del contenedor. `os.replace` no mueve ficheros entre
sistemas de ficheros, y la publicación atómica depende precisamente de ese
`rename`.

**Por qué ninguna prueba lo vio.** Todas pasan `tmp_path` como raíz de
temporales **y** como raíz de medios, así que las dos caen en el mismo sistema
de ficheros y el `rename` funciona. La prueba era correcta; el entorno que
reproducía, no. Es la primera vez en M13 que el hueco no está entre dos capas de
código, sino entre el código y **su despliegue**.

**La decisión.** La descarga sigue yendo a `/data/tmp` —ADR-0004 §8.1 excluye
`/data/tmp` del backup a propósito, y las descargas en vuelo no deben entrar en
él—, y la publicación pasa a:

1. Si `os.replace` funciona, se usa: es el camino rápido y lo correcto cuando
   ambas rutas comparten dispositivo.
2. Si falla con `EXDEV`, se copia a un nombre temporal **dentro del directorio
   de destino**, se fuerza a disco, y se hace `os.replace` **dentro del volumen
   de medios**, que sí es atómico.

Así la publicación sigue siendo atómica donde importa —en el destino, que es lo
que la pool observa— y los bytes en vuelo siguen fuera del backup hasta estar
validados. Es el patrón de cualquier almacén direccionado por contenido.

**Y queda una precisión pendiente contra ADR-0004 §3**, que describe la
secuencia como *«descarga en `/data/tmp`, validación, `rename` al layout
definitivo»* sin advertir que esas dos rutas pueden estar en volúmenes
distintos. El ADR no está equivocado en la intención, le falta esa condición.

## 6. Contrato HTTP

> **Corregido el 2026-10-11.** La versión anterior de este apartado decía
> `DELETE /me/downloads/{job_id}` y `GET /me/downloads/{job_id}`, y **las dos
> contradecían ADR-0011**, que es la fuente de verdad del contrato:
>
> - §55 fija que las acciones van como **sub-recurso en `POST`, nunca un verbo
>   suelto**, y nombra literalmente `POST /me/downloads/{job_id}/cancel`.
> - §250 exige `GET /me/downloads` —la **colección**— como endpoint obligatorio
>   de resincronización y de modo degradado por *polling*. El de un job suelto
>   no lo menciona.
>
> Es la segunda vez que mi plan contradice un ADR normativo (la primera fue la
> etapa E1, §1 punto 2). Y el patrón de daño es el mismo: el agente implementa
> lo que pone el plan y no tiene ningún motivo para dudar de él. Por eso se
> corrige **antes** de encargar la pieza, no después de revisarla.

- **`POST /me/downloads`** — cuerpo `{track_id, variant_key, origin}` (ADR-0011
  §92). Permiso `downloads.request`; sin él, `403`
  `forbidden.capability_missing` y **jamás un job silencioso**. Idempotente por
  naturaleza, sin ninguna cabecera, porque la clave de convergencia es
  `(track_id, variant_key)`. Respuestas, tal como las fija el ADR:

  | Situación | Código | Cuerpo |
  |---|---|---|
  | Ya está en la pool | `200` | `{"result": "already_in_pool", "track": {...}}`, sin job |
  | Job activo existente, **propio o de otro** | `200` | `{"result": "joined", "download": {...}}` con **el mismo `job_id`** y su progreso (D-09), **sin revelar que hay otros solicitantes** (D-34) |
  | Job creado | `201` | `{"result": "created", "download": {...}}` |

  El `track_id` que devuelve el objeto `download` es el **vigente**: si la pista
  pedida estaba fusionada, E1 resuelve a la superviviente y el cliente tiene que
  poder enterarse (§1 punto 2).

- **`GET /me/downloads`** — la colección: **sólo las solicitudes propias**, con
  estado, fase, progreso, error legible y posición en **su** cola. Sin
  `requested_by`, sin número de solicitantes, sin nada de lo que se pueda
  inferir quién más espera (D-34, D-46) ni qué se descarga para otros (D-83).
  Es además el endpoint de *polling* que M16 usará.

- **`POST /me/downloads/{job_id}/cancel`** — retira la solicitud propia (D-35,
  ADR-0005 §7). Idempotente.

**Enmascaramiento (D-83):** quien no tiene relación con un job no ve nada de él
—ni que existe—. Cancelar un job ajeno o inexistente da **el mismo** resultado
observable, nunca un `403`, porque un `403` ya confirmaría que existe. La
colección simplemente no lo lista.

### 6.1 Dos casos que la tabla de ADR-0011 no cubre

La tabla del §92 del ADR tiene tres filas, y es anterior a la política
`on_failed` de D-82. Dos caminos del pipeline no encajan en ninguna, así que se
decide aquí y **queda como deuda contra ADR-0011**, que su propio residuo 11
obliga a cerrar antes de congelar `/api/v1`.

**Un `failed` propio reencolado con `on_failed = retry`.** El job existía pero
era **terminal**, así que `joined` —«job activo existente»— es factualmente
falso: no había ningún job activo al que unirse. De las dos respuestas
disponibles, `201 created` es la honesta: antes de la llamada no había descarga
en marcha y después sí. Que el `job_id` sea el de antes es un detalle de
implementación, no una razón para mentir sobre lo que pasó.

**Un `failed` propio con `on_failed = skip`** (el valor por defecto, D-82 punto
4). Aquí **no pasa nada a propósito**: la pista sigue fallida y exige un «Try
again» explícito del usuario. No es `created` ni es `joined`. Se responde `200`
con `result: "previous_failure_skipped"` y el objeto `download` del job fallido,
para que el cliente pueda enseñar el error y el botón de reintentar.

Lo que **no** se hace es forzarlo dentro de `joined`: sería decirle al cliente
que se ha unido a una descarga en curso cuando lo que hay es un fallo esperando
una decisión suya.

### 6.1.1 Una discrepancia con ADR-0011 que no es de M13

ADR-0011 fija dos veces (líneas 71 y 99) que la falta de permiso responde con
`code: forbidden.capability_missing`. **Ninguna ruta del servidor emite ese
código.** El mecanismo uniforme de permisos
(`interfaces/http/capability.py` + `error_handlers.py`) produce
`auth.permission_denied`, y lo hace desde que existe, o sea desde M5.

Así que no es un fallo de las rutas de descargas: es una **desviación previa y
general** del servidor respecto al contrato escrito. La ruta de descargas usa el
mecanismo existente a propósito — inventar un código distinto sólo para ella
habría roto la uniformidad, que es peor que el nombre literal del ADR.

Queda anotado para resolverlo antes de congelar `/api/v1`, junto con el residuo
11 de ADR-0005 y las dos filas nuevas del §6.1. La salida razonable es
**corregir ADR-0011 para que describa la realidad**, que es lo que
`.claude/rules/architecture.md` pide de la documentación de arquitectura, y no
cambiar un mecanismo que funciona en todas las rutas del servidor.

### 6.2 El aislamiento no puede depender de que la ruta se acuerde

`read_own_download(job_id)` sin `user_id` filtra el estado de un job ajeno en
cuanto alguien la reutilice con un `job_id` que venga del cliente. El precedente
está en este mismo repositorio: tras el hallazgo **M11-7**,
`matching/store.read_dossier` y `read_state` exigen `requested_by_user_id` **en
la firma y sin valor por defecto**, precisamente para que el aislamiento no
descanse en una intención escrita en un comentario.

Se aplica el mismo patrón: `user_id` obligatorio y un `WHERE` que compruebe que
existe una relación viva `(job_id, user_id)`, devolviendo `None` cuando no la
hay. Así «no es mío» y «no existe» son indistinguibles **por construcción** y no
por disciplina (D-83).

**Campos de progreso:** los nombres y la regla dura son de ADR-0005 §11 —
`bytes_done`, `bytes_total`, `percent`, `speed_bps`, `eta_s`—, y si no hay
`bytes_total`, entonces `percent` y `eta_s` son `null` y no un número
inventado (D-37). El cliente no interpola ni rellena huecos.

## 7. Gates

Además de la batería completa:

- **Convergencia bajo concurrencia real** (ADR-0005 §15): N peticiones simultáneas
  de la misma pista desde usuarios distintos ⇒ **un** job, N solicitantes. Con
  procesos de verdad contra Postgres, no razonando sobre una ejecución secuencial.
- **Supervivencia a reinicio**: matar el worker en medio de una descarga ⇒ el job
  vuelve a `queued` por expiración de lease y acaba bien. Es exactamente lo que
  Downtify no hace.
- **Publicación atómica**: en ningún instante existe un `audio_asset` `available`
  cuyo fichero no esté en su ruta final.
- **Enmascaramiento**: un usuario sin relación con el job no puede distinguir
  «no existe» de «existe y no es mío».
- **AT-11** sobre los cuatro enums nuevos.
- **Mutación** sobre el pipeline de admisión y la reclamación.

## 8. El toast que mentía

Hallazgo de la fase de discovery, anotado aquí porque M13 es quien lo cierra.

`detail_scaffold.dart` muestra **«Requested · \<título\>»** cuando la identificación
sale bien. No hay endpoint de descargas ni repositorio que lo pida: la cadena
termina en la identificación y el toast afirma una solicitud que nadie hizo.

Es el mismo patrón de las últimas dieciséis veces, y van diecisiete: **texto que
afirma lo que el código no hace**. La diferencia es que esta vez lo encontré
leyendo antes de implementar, no midiendo después.

## 9. Lo que falta por verificar: ninguna ruta del cliente está afirmada

**Decisión del owner (2026-10-11): entra en M13, y va lo último**, después de
cerrar todo lo demás del milestone.

### 9.1 El hecho, medido

El cliente pedía `POST /me/downloads` sin su prefijo `/api/v1`. El servidor
devolvía su 404 de enrutado y la app lo contaba como un problema de la pista.
Lo encontró el owner probando; ninguna de las 683 pruebas podía verlo.

La causa no era la errata, era el doble:

```dart
Future<ResponseBody> fetch(RequestOptions options, ...) async {
  ...devuelve la respuesta fija...
}
```

`options` no se usaba nunca: misma respuesta para cualquier ruta, método y
cuerpo. La prueba de que ése era el agujero es que **arreglar el fallo no
cambió ninguna prueba** — 683 antes, 683 después.

Las tres rutas de descargas ya están afirmadas (ruta completa, método y cuerpo),
verificadas por mutación: quitar el prefijo pone tres pruebas en rojo, una por
ruta.

### 9.2 Lo que sigue sin verificar, fichero por fichero

| fichero | estado |
|---|---|
| `matching_repository_test.dart` | su `fetch` ignora `options` entero, igual que hacía el de descargas |
| `catalog_repository_test.dart` | captura la petición pero sólo afirma `queryParameters`; la ruta nunca |
| `auth_repository_test.dart` | captura la petición y sólo comprueba que la contraseña **no** viaje en la URI — nunca que la URI sea la correcta |
| `handshake_repository_test.dart` | captura la petición y no afirma la ruta en ningún test |

Hoy funcionan, pero por suerte: nada las protege de la misma errata.

### 9.2.1 Las rutas, sacadas del servidor (2026-10-11)

Para que nadie las derive del cliente que está examinando, que es el error que
este apartado existe para evitar:

```
matching_repository
  POST    /api/v1/tracks/{track_id}/resolution
  GET     /api/v1/resolutions/{resolution_id}
  POST    /api/v1/resolutions/{resolution_id}/choice

catalog_repository
  GET     /api/v1/artists
  GET     /api/v1/artists/{artist_id}
  GET     /api/v1/albums/{album_id}

auth_repository
  POST    /api/v1/auth/login                     (routes/auth.py)
  POST    /api/v1/auth/refresh                   (routes/refresh.py)
  POST    /api/v1/auth/logout                    (routes/sessions.py)
  GET     /api/v1/me/bootstrap                   (routes/me.py)
  GET     /api/v1/me/sessions                    (routes/sessions.py)
  DELETE  /api/v1/me/sessions/{session_id}       (routes/sessions.py)
  POST    /api/v1/me/sessions/revoke             (routes/sessions.py)

handshake_repository
  GET     /api/v1/server                         (routes/server.py)
```

### 9.3 Cómo se cierra

Afirmar, para cada operación de esos cuatro repositorios, **la ruta completa, el
método y el cuerpo**. Las rutas se escriben a mano desde el contrato del
servidor, **nunca derivándolas del repositorio que se examina** — ése es el
error que ya cometió un doble de este mismo milestone, que decidía si una
sentencia estaba protegida buscando en ella el texto que debía verificar.

Condición de cierre: por cada repositorio, quitar el prefijo de una de sus rutas
tiene que poner una prueba en rojo, con la salida pegada.

### 9.4 Cerrado el 2026-10-11

Los cinco repositorios del cliente afirman ya la ruta que piden, el método y el
cuerpo cuando lo llevan. **Antes de hoy no lo hacía ninguno.**

| repositorio | rutas | commit |
|---|---|---|
| `downloads_repository` | 3 | `1a47bcc` |
| `matching_repository` | 3 | `f68786b` |
| `catalog_repository` | 3 | `f68786b` |
| `auth_repository` | 7 | `d72b697` |
| `handshake_repository` | 1 | `d72b697` |

La condición de cierre se cumplió **más fuerte de lo pedido**: en vez de mutar
una ruta por repositorio, se mutaron todas las de cada fichero a la vez.

```
descargas                    3 rutas  ->   3 rojas
matching + catálogo          6 rutas  ->   7 rojas
auth + handshake             8 rutas  ->   8 rojas
```

Una roja por ruta, así que ninguna quedó cubierta sólo de rebote por otra.

Un hallazgo del camino que merece quedar escrito, porque es la forma más
engañosa de este hueco: `auth_repository_test` **sí** capturaba la petición, y
la usaba para comprobar que la contraseña nunca viaja en la URI ni en las
cabeceras. Esa prueba es buena y sigue intacta. Pero nadie comprobaba que la
URI fuera **la correcta** — estaba verificado que el login no filtra la
contraseña, y no que el login vaya al sitio. Un fichero con pruebas de
seguridad serias puede tener el hueco igual.

Y el recuento que cierra el apartado: el fallo que lo abrió —`POST
/me/downloads` sin su prefijo— lo encontró el owner pulsando un botón, las 683
pruebas de entonces no podían verlo, y arreglarlo no cambió ninguna. Hoy ese
mismo fallo pone **21 pruebas en rojo** repartidas en cinco ficheros.
