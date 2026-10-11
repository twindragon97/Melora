# M13 · Paquete de pruebas del owner

Estado: **pendiente de tu prueba** · Milestone: descarga de una pista

## 0. Qué hace M13, en una frase

Pulsas **Download** en una pista y el servidor **se la descarga de verdad** de
YouTube Music, la mide, la valida y la guarda en la pool — y tu app te dice la
verdad sobre lo que ha pasado.

## 1. Antes de empezar: tres cosas que NO verás, y no son fallos

Esto es lo primero porque, si no, lo leerás como un fallo y no lo es.

**1. No podrás escuchar la canción dentro de la app.** La reproducción es M17.
En M13 la canción se descarga y queda en el servidor; para oírla, el paso 4 de
abajo te la saca a tu disco y la abres con tu reproductor de siempre.

**2. La pantalla de descargas sigue siendo una simulación.** Es el mock de la
fase de prototipo, con sus lotes y su barra de progreso que avanza sola. Lo
decidimos así (D-116): M13 conecta **sólo el botón de una pista**, los lotes son
M14 y el progreso real es M16. El mock está marcado como simulación en el
código, pero en pantalla **no se distingue**, así que no te fíes de lo que
muestre esa pantalla: la verdad está en el paso 3 y 4.

**3. «Retry download» del menú de la pista sigue siendo mock.** Y hay un mensaje
que te remite a él, así que si te sale «falló antes, usa Retry download», ese
botón todavía no pide nada al servidor. Es el siguiente cabo que queda.

**4. «Drag to reprioritise» no reordena nada.** Cuando una pista queda encolada,
la tarjeta de estado del álbum añade *«Tracks download in the order you see
them. Drag to reprioritise.»*, y la acción `Reprioritise` del menú de la pista
sólo muestra un aviso que te remite a la pantalla de Downloads — que es el mock.
**No hay ninguna llamada de reordenar en el repositorio real**, así que arrastrar
no le dice nada al servidor. Encontrado el 2026-10-11 probando: ese texto
existía desde el prototipo, pero hasta hoy no se podía llegar a él, porque nunca
había un «Queued» de verdad que lo hiciera aparecer. Reordenar es M14.

**5. Hay 45 pistas que NUNCA se van a descargar, y no es un fallo.** El catálogo
mezcla la semilla de demo —Iron Larkspur, Nebula Choir, Midnight Ferris, Coral
Static…— que es **ficticia** y no existe en YouTube Music, con unas pocas pistas
reales. Si pulsas Download en una ficticia verás *«Melora couldn't find any
version of this track»* y la fila no cambiará: **las dos cosas son correctas**,
no se pidió ninguna descarga porque no hay nada que pedir.

Las que **sí** puedes descargar, todas comprobadas el 2026-10-11 contra YouTube
Music (las diez nuevas resuelven solas y en banda alta):

| artista | pistas |
|---|---|
| AC/DC | Thunderstruck · Back in Black · Hells Bells · You Shook Me All Night Long · Highway to Hell |
| Avantasia | The Scarecrow · Sign of the Cross · Dying for an Angel |
| Led Zeppelin | Whole Lotta Love · Stairway to Heaven · Immigrant Song |
| Queen | Bohemian Rhapsody |

Dos avisos sobre esa lista: **Thunderstruck lleva la duración desviada 10 s a
propósito** y es la única que abre «Needs your pick» siempre — es la pista para
probar la elección manual, no un fallo. Y **The Scarecrow dura 11 minutos**, así
que su descarga tarda bastante más que las demás.

## 2. Tu parte, paso a paso

### Antes: arrancar el servidor

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

> **El `--build` no es opcional, y te lo digo porque me pasó a mí.** Sin él,
> compose reutiliza las imágenes que ya tienes construidas, aunque el código
> haya cambiado. Y como es el contenedor `api` el que aplica las migraciones al
> arrancar, una imagen `api` vieja deja la base **sin las tablas nuevas**: el
> botón Download responde «no encuentro esa pista» y el worker entra en un
> ciclo de reinicios. Eso es exactamente el fallo que viste, y la causa era mi
> imagen sin reconstruir, no tu prueba.

### M13-CLIENTE-1 · El botón Download pide de verdad

Es el que cierra el fallo que **tú encontraste**: antes el toast decía
«Requested» y detrás no había nadie pidiendo nada.

1. Abre la app y entra en **Library → Catalogue**.
2. Elige un artista, baja a su discografía, entra en un álbum y abre una pista.
3. Pulsa **Download**.

**Qué debe pasar.** Según lo que responda el servidor verás **uno** de estos
mensajes, y no son intercambiables:

| mensaje | qué significa |
|---|---|
| `Requested · <título>` | se creó la descarga: es el caso normal |
| `This track is already downloading` | ya había una en marcha, te uniste a ella |
| `"<título>" is already on your server` | ya la tenías descargada; **no** se creó nada |
| `"<título>" failed before. Use "Retry download"...` | a ti ya te falló antes |

**Lo que me interesa que mires:** que el mensaje **corresponda** con la
situación. Si pulsas Download dos veces seguidas en la misma pista, el segundo
no debería decir «Requested» otra vez.

### M13-CLIENTE-1b · La fila de la pista también cambia

Esto es **nuevo**, y es el fallo que encontraste tú: antes el toast decía la
verdad y la fila seguía diciendo «Not on server» con su botón Download, como si
no hubiera pasado nada.

Después de pulsar Download, mira **la fila de la pista**, no el toast:

| lo que respondió el servidor | lo que debe mostrar la fila |
|---|---|
| se creó la descarga | **Queued** (o Downloading, si ya iba por ahí) |
| ya la tenías | **On your server** |
| te había fallado antes | **Failed** |

Y el botón de la fila tiene que cambiar con ella: si pasa a Queued, **Download
deja de estar** y aparece Cancel. Una fila encolada que siga ofreciendo
Download es un fallo.

**Dos cosas que no son fallos:**

- **La fila no avanza sola.** Es la foto del instante en que pediste, no un
  progreso en vivo: no verás la barra moverse ni el estado pasar a «On your
  server» cuando el worker termine, hasta que recargues la pantalla. El
  progreso en vivo es M16.
- **No verás porcentaje, velocidad ni tiempo restante.** El servidor todavía no
  los manda (D-37), y preferimos no pintar una barra inventada.

### M13-CLIENTE-2 · Elegir una versión a mano también pide de verdad

Era la **segunda mentira**, y la encontramos después de cerrar la primera: al
elegir una versión en «Needs your pick», la app decía *«Version chosen.
Downloading now.»* y tampoco pedía nada.

1. Provoca la ventana de elección como en M12 (la pista sembrada a propósito con
   la duración desviada).
2. Elige una versión de la lista.

**Qué debe pasar.** El mensaje ya no dice «Downloading now» sin más: dice lo que
el servidor respondió de verdad, igual que la tabla de arriba.

### M13-SERVIDOR-1 · Ver el fichero que se descargó

Esto es lo que demuestra que la descarga es real y no una animación.

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec worker sh -c "find /data/media/audio -type f -printf '%s bytes  %p\n'"
```

**Qué debe pasar.** Una línea por canción descargada, con su tamaño. El nombre
del fichero es el `sha256` de su contenido: así es como la pool deduplica bytes
idénticos sin mirar títulos (ADR-0004 §3).

Y para ver lo que el servidor **midió** de ese fichero, no lo que le dijeron
(ejecutado y comprobado, la salida de abajo es real):

```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec -T worker sh -c 'F=$(find /data/media/audio -type f | head -1); echo "fichero: $F"; ffprobe -v error -show_entries stream=codec_name,sample_rate,channels -show_entries format=duration,bit_rate,size -of default=nw=1 "$F"'
```

```
fichero: /data/media/audio/15/e5/15e5d8a7….webm
codec_name=opus
sample_rate=48000
channels=2
duration=149.181000
size=2332762
bit_rate=125097
```

Esos valores los mide `ffprobe` sobre el fichero, **no** son lo que declaró
yt-dlp. Es la diferencia que D-37 exige: la calidad que te enseñe la app algún
día saldrá de aquí.

> Las comillas **simples** alrededor del `sh -c` importan: en PowerShell las
> dobles harían que el `$F` y el `$(...)` se interpretaran antes de llegar al
> contenedor, y el comando fallaría.

### M13-SERVIDOR-2 · Escucharla

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec -T worker sh -c 'cat $(find /data/media/audio -type f | head -1)' > "$env:USERPROFILE\Desktop\prueba-melora.webm"
```

Te deja `prueba-melora.webm` en el Escritorio. Ábrelo con VLC o con el
reproductor que uses.

**Qué debe pasar.** Suena la canción, completa y sin cortes. Si suena, M13 está
hecho: el audio salió de YouTube Music, pasó la validación y está en la pool.

## 2.1 Qué te pido que me digas

1. Si los mensajes del toast **corresponden** con lo que pasa, o si alguno
   miente.
2. Si el fichero existe y **suena bien**.
3. Cualquier cosa que te parezca que la app te está contando y no es verdad —
   es el fallo que este milestone ha tenido tres veces y lo encontraste tú la
   primera.

## 2.2 Si algo va mal: el primer comando que conviene mirar

El worker **dice en voz alta** cuando la base no está donde él espera, así que
no hace falta adivinar:

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer
docker compose -f docker-compose.yml -f docker-compose.dev.yml logs worker --tail 20
```

Las dos líneas que buscas, comprobadas en ejecución:

```
INFO melora.worker.main: Esquema verificado: 0016_acquisition
INFO melora.worker.main: Worker listo: late, purga la auditoría y procesa la cola
```

Si en su lugar ves `Esquema de base de datos desalineado` repitiéndose, es el
caso de arriba: la base no está migrada y el worker **se niega a operar contra
un esquema que no conoce** (ADR-0010 §3.3.2). Se arregla con el `--build`. Que
se niegue es deliberado y es lo correcto: un worker que opera a ciegas contra un
esquema desconocido corrompe datos en vez de dar un error.

## 3. Mi parte: lo ejecutado

### 3.1 La descarga real, medida de punta a punta

Dentro del contenedor, con yt-dlp y ffprobe reales, el rol del worker y la red:

```
state = available        bytes_done = 2332762
sha256 = 15e5d8a78dc0633f6731038aa3dc5408fc8adb87848f32c783f6a0230cc1ad16
opus · 48000 Hz · 2 canales · 125097 bps · 149181 ms   (todo medido)
fichero en disco: sí, 2332762 bytes, coincide con la base
restos en el temporal: 0
```

Ese `sha256` es el mismo que medí a mano el primer día sobre el fichero
descargado, y los 149 181 ms son la duración que medí entonces.

### 3.2 Los dos gates: BLOCK los dos, y por qué está bien

**Revisión de código: BLOCK.** Y la auditoría de seguridad, también.

No es mala señal: es la señal de que los gates sirven. Las **1425 pruebas
estaban verdes y M13 no descargaba nada**.

Nueve defectos reales encontrados, y **los nueve salieron de medir, no de leer**:

| defecto | consecuencia |
|---|---|
| la cadena partida entre admisión y worker | **ninguna descarga empezaba nunca** |
| `bytes_done` siempre 0 en éxito | el historial mentía tras una descarga buena |
| el temporal no se borraba al terminar bien | fuga de disco permanente |
| el `rename` cruzaba dispositivos | la publicación atómica fallaba en producción |
| dos toasts del cliente | afirmaban descargas que nadie pedía |
| el «Try again» envenenaba el job | el reintento dejaba la pista peor que antes |
| yt-dlp heredaba la contraseña de la base | ejecuta JavaScript del origen remoto |
| el `stderr` crudo salía a la base y al cliente | filtraba rutas internas del servidor |
| el hash bloqueaba el bucle de eventos | una descarga **correcta** acababa envenenada |

### 3.3 Lo que sigue abierto, dicho

Dos cosas que estaban en esta lista **ya están cerradas**, y lo digo porque las
leíste abiertas:

- El **plazo por intento** existe (`acquire_timeout_seconds`, 600 s, cableado en
  compose): una descarga colgada ya no detiene la cola.
- El **`fencing` del progreso ya tiene prueba**, y contra PostgreSQL de verdad,
  no contra un doble (`test_fencing_en_progreso_lo_impone_postgres_de_verdad`).

Lo que sigue abierto:

- **La cuota de solicitudes por usuario viene sin poner**, y es deliberado: D-57
  dice que sin ajuste no se inventa un límite. Está cableada
  (`MELORA_MAX_ACTIVE_REQUESTS_PER_USER`) pero vacía, así que hoy el único freno
  es el límite por minuto. **Es una decisión tuya, no un defecto**: si quieres un
  tope, dime el número.
- **La equidad entre usuarios es M15**: hasta entonces un usuario puede retrasar
  a los demás aunque la cuota esté puesta.
- **La pantalla de descargas sigue siendo el mock** y **«Retry download» sigue
  sin pedir nada** (los dos cabos del apartado 1). Lo que sí quedó conectado hoy
  es la fila de la pista (M13-CLIENTE-1b).
