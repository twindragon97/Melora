# M13 · Paquete de pruebas del owner

Estado: **pendiente de tu APROBADO** · Milestone: descarga de una pista

Reescrito el 2026-10-11 después de pasarlo yo entero, y **actualizado tras los
gates**. La versión anterior te pedía comprobar cosas que no se podían
comprobar; los cambios están en §5.

> **Qué cambió desde que diste el visto bueno a tus pruebas manuales.** Después
> de aquello pasé la revisión de código y la auditoría de seguridad, y
> encontraron **tres bloqueantes más**. Por eso te pido que vuelvas a pasarlo:
> no es el mismo código que probaste.
>
> Lo que notarás distinto, y conviene que lo mires a propósito:
>
> - **El menú de una fila recién pedida ya no ofrece cosas que no funcionan.**
>   Antes, tras pulsar Download, aparecían «Try again», «Play» o «Like»
>   respaldados por el prototipo. Ahora una fila encolada ofrece **sólo
>   Cancel**, y una ya descargada **nada**. Si ves alguna de las otras, es un
>   fallo.
> - **Cancel aparece también nada más pulsar Download**, mientras la pista se
>   está identificando. Antes el botón salía y desaparecía solo a los diez
>   segundos; ahora se queda, y cancela de verdad.
> - **Volver atrás ya no mata la actualización automática.** Si entras a un
>   álbum, de ahí a otro, y vuelves, el primero sigue refrescándose solo.
>   Antes se quedaba en «Queued» para siempre.

## 0. Qué hace M13, en una frase

Pulsas **Download** en una pista, el servidor **se la descarga de verdad** de
YouTube Music, la mide, la valida y la guarda en la pool — y la app te dice la
verdad sobre lo que ha pasado, tanto en el mensaje como en la fila.

## 1. Lo que NO verás, y no son fallos

Esto va primero porque, si no, lo leerás como un fallo.

**1. No podrás escuchar la canción dentro de la app.** La reproducción es M17.
El paso **E** te la saca a tu disco para abrirla con tu reproductor.

**2. No hay barra de progreso ni porcentaje.** D-115 dejó *pintar* el progreso
para M16; en M13 entran los **datos** y que la fila alcance su estado final. Lo
que sí verás es la fila pasar de `Queued` a su duración cuando termine, sola.

**3. La pantalla «Downloads» de la barra inferior sigue siendo el mock** del
prototipo, con sus lotes y su barra que avanza sola. No te fíes de nada de lo
que muestre: la verdad está en la fila del álbum y en los pasos E y F.

**4. «Retry download» sigue siendo mock**, pero ya **no aparece**: el servidor
no anuncia esa acción, así que no la verás en el menú. Si alguna vez la ves,
eso sí es un fallo — avísame.

**5. «Drag to reprioritise» no reordena nada.** Cuando algo queda encolado, la
tarjeta del álbum dice *«Tracks download in the order you see them. Drag to
reprioritise.»* y es mentira: no hay llamada de reordenar. Reordenar es M14. El
texto viene del prototipo y hasta hoy no se podía llegar a él.

**6. Hay 45 pistas que NUNCA se descargarán.** El catálogo mezcla la semilla de
demo —Iron Larkspur, Nebula Choir, Midnight Ferris, Coral Static…— que es
**ficticia y no existe en YouTube Music**, con unas pocas reales. Si pulsas
Download en una ficticia verás *«Melora couldn't find any version of this
track»* y la fila no cambiará: **las dos cosas son correctas**.

Las que **sí** se pueden descargar, todas comprobadas contra YouTube Music el
2026-10-11:

| artista | pistas |
|---|---|
| AC/DC | Thunderstruck · Back in Black · Hells Bells · You Shook Me All Night Long · Highway to Hell |
| Avantasia | The Scarecrow · Sign of the Cross · Dying for an Angel |
| Led Zeppelin | Whole Lotta Love · Stairway to Heaven · Immigrant Song |
| Queen | Bohemian Rhapsody |

Dos avisos: **Thunderstruck lleva la duración desviada 10 s a propósito** y es
la única que abre la elección manual (paso D). Y **The Scarecrow dura 11
minutos**, así que tarda bastante más.

## 2. Antes de empezar

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

> **El `--build` no es opcional, y te lo digo porque me pasó a mí.** Sin él,
> compose reutiliza las imágenes viejas. Y como es `api` quien aplica las
> migraciones al arrancar, una imagen `api` vieja deja la base **sin las tablas
> nuevas**: Download responde «no encuentro esa pista» y el worker entra en un
> ciclo de reinicios.

Si algo va mal, el primer sitio donde mirar:

```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml logs worker --tail 20
```

Las dos líneas buenas, comprobadas en ejecución:

```
INFO melora.worker.main: Esquema verificado: 0016_acquisition
INFO melora.worker.main: Worker listo: late, purga la auditoría y procesa la cola
```

Si ves `Esquema de base de datos desalineado` repitiéndose, es lo del `--build`.
Que el worker se niegue a operar contra un esquema que no conoce es deliberado
y correcto: a ciegas corrompería datos en vez de dar un error.

## 3. Tu parte, paso a paso

Ve a **Library → Catalogue** y elige un artista de la tabla de §1.

### A · El botón Download pide de verdad

Pulsa **Download** en una pista que no tengas y confirma.

**Qué debe pasar:** un mensaje **`Requested · <título>`**.

> **Sólo ese mensaje es provocable, y es un fallo de mi paquete anterior que te
> pidiera cuatro.** Una fila encolada o ya descargada **no ofrece Download**,
> así que con una sola cuenta no puedes llegar a «ya se está descargando» ni a
> «ya está en tu servidor». Si consigues ver alguno de los otros, cuéntamelo:
> significaría que el botón aparece donde no debe.

**El mensaje dura 2,6 segundos** (valor que viene del prototipo). Es poco para
los textos largos que M13 añadió; si te parece corto, dímelo y lo subimos — es
decisión tuya, no un defecto.

### B · La fila y el resumen cambian, y se actualizan solos

Esto es lo que más me interesa que mires.

Sin salir de la pantalla, mira **la fila** y **la tarjeta de estado** de arriba:

| momento | la fila | la tarjeta |
|---|---|---|
| al pedir | `Queued`, **sin botón** | suma «1 Queued» |
| al terminar | su **duración**, sin botón | «N On your server» |

**Lo segundo pasa solo, sin tocar nada.** La app pregunta al servidor cada 10 s
mientras haya algo vivo, y deja de preguntar cuando no queda nada (ADR-0009
§1). No hace falta salir y volver.

**Y si sales y vuelves a entrar, el estado sigue ahí.** Hasta hoy el servidor
se olvidaba de tu descarga en cuanto cambiabas de pantalla.

### C · Cancel cancela de verdad

**Paso nuevo**, y el fallo que encontré pasando esto: hasta hoy decía
«cancelada» y no cancelaba nada.

1. Pide una descarga.
2. **Pulsación larga** sobre la fila → se abre la hoja de acciones.
3. **Cancel download**.

**Qué debe pasar:** el mensaje `Download request cancelled`, y **la fila vuelve
a «Not on your server» con su botón Download**.

**Lo que me interesa:** que la fila y el mensaje **digan lo mismo**. Si el
mensaje dice cancelada y la fila sigue en `Queued`, es el fallo de antes y
quiero saberlo.

El menú sólo debe ofrecer **Cancel download**. Si ofrece «Reprioritise»,
«Try again», «Play», «Like» o «Add to playlist», **avísame**: el servidor no
anuncia ninguna de ésas, y que aparezcan era el último fallo que encontraron
los gates. Haz la pulsación larga **sin salir de la pantalla** después de
pulsar Download, que es donde salían.

Pruébalo también **justo al pulsar Download**, mientras la pista aún se está
identificando: Cancel debe estar ahí y debe cancelar. Antes aparecía y
desaparecía solo diez segundos después.

### C2 · Volver atrás no mata la actualización automática

**Paso nuevo**, de otro fallo que encontraron los gates.

1. Entra en un álbum y pide una descarga. Déjala en marcha.
2. **Sin esperar**, abre otro álbum desde esa misma pantalla.
3. Vuelve atrás con la flecha.

**Qué debe pasar:** el primer álbum sigue actualizándose solo — la fila llega a
su estado final sin que toques nada.

Antes de este arreglo se quedaba en «Queued» para siempre, que es el síntoma
que tú reportaste al principio, reapareciendo por otra puerta.

### D · Elegir una versión a mano

La única pista que pregunta es **Thunderstruck**, y sólo **la primera vez**:
una vez eliges, su identidad queda confirmada y la app —correctamente— no
vuelve a preguntar.

Si ya la elegiste antes y quieres repetirlo, dímelo y la dejo preguntando otra
vez; hace falta borrar su identidad, no sólo su descarga.

**Qué debe pasar:** una hoja «We found several versions» con los candidatos y
**el motivo de cada uno** («the length doesn't match exactly», «it's a video,
not the official audio»). Al elegir uno: `Requested · Thunderstruck` y la fila
a `Queued`.

> Antes decía *«Version chosen. Downloading now.»* y no pedía nada. Ésa fue la
> segunda mentira de este milestone.

### E · Ver y medir el fichero

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec -T worker sh -c 'find /data/media/audio -type f -printf "%s bytes  %p\n"'
```

Una línea por canción. El nombre del fichero es el `sha256` de su contenido:
así deduplica la pool, por bytes y no por títulos (ADR-0004 §3).

Y lo que el servidor **midió**, no lo que le dijeron (salida real de hoy):

```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec -T worker sh -c 'F=$(find /data/media/audio -type f | head -1); ffprobe -v error -show_entries stream=codec_name,sample_rate,channels -show_entries format=duration,bit_rate,size -of default=nw=1 "$F"'
```

```
codec_name=opus
sample_rate=48000
channels=2
duration=208.421000
```

> Las comillas **simples** importan: en PowerShell las dobles harían que `$F` y
> `$(...)` se interpretaran antes de llegar al contenedor.

### F · Escucharla

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec -T worker sh -c 'cat $(find /data/media/audio -type f | head -1)' > "$env:USERPROFILE\Desktop\prueba-melora.webm"
```

Ábrelo con VLC. **Si suena completa y sin cortes, M13 está hecho.**

## 4. Qué te pido que me digas

1. Si algún **mensaje no corresponde** con lo que de verdad pasó.
2. Si la **fila y el mensaje se contradicen** en la misma pantalla.
3. Si la fila **no llega sola** a su estado final quedándote mirando.
4. Si el menú de una fila ofrece algo que **no hace nada** al pulsarlo.
5. Si el fichero **suena bien**.

Y después, tu **APROBADO** o lo que falte para dártelo. Lo pido explícitamente
porque el que diste el 11 fue sobre tus pruebas manuales, y **después** los
gates encontraron tres bloqueantes más: no es el mismo código.

## 5. Qué cambió en este paquete, y por qué

Pasé el paquete anterior yo entero. Los cinco pasos salieron en verde, pero
encontré cuatro cosas mal **en el documento**, no en el producto:

- **Te pedía comprobar cuatro mensajes y sólo uno es provocable.** Corregido en
  el paso A, con el motivo.
- **Decía que la fila es «la foto del instante» y no avanza sola.** Era cierto
  por la mañana y dejó de serlo: ahora se actualiza. Corregido en B.
- **Decía «provoca la elección como en M12»**, y eso sólo funciona la primera
  vez: después la identidad queda confirmada. Corregido en D.
- **No mencionaba Cancel**, que es donde apareció el fallo del día.

## 6. Mi parte: lo ejecutado

### 6.1 Medido de punta a punta

Siete descargas reales desde la app, con yt-dlp y ffprobe dentro del
contenedor. Ejemplo (`Highway to Hell`):

```
state = available        bytes_done = 3329312
sha256 = a093077a241cde1c5a9f17ee7e5a8c846126ccba23be7c4adf994a8e8d52bccc
opus · 48000 Hz · 2 canales · 208421 ms   (todo medido)
extraída a Windows: 3329312 bytes, sha256 idéntico
```

Y una comprobación que no buscaba: borré Thunderstruck y la volví a pedir
eligiendo la misma versión. El fichero salió **byte a byte idéntico** —mismo
`sha256`, misma ruta—, así que el pipeline es determinista.

También quedó ejercitada de verdad la **máquina de reintentos**: YouTube Music
nos limitó el ritmo, el worker lo clasificó `rate_limited`, programó el
siguiente intento con backoff y la descarga terminó en el segundo intento.

### 6.2 Lo que sigue abierto

- **La pool no recoge basura.** Hoy hay un fichero en disco sin registro en la
  base (residuo de mis pruebas contra la otra base, que comparte el volumen de
  medios). Nadie lo detecta ni lo recupera. Si algún día restauras una copia de
  seguridad anterior a unas descargas, esos ficheros ocupan disco para siempre.
- **La cuota de descargas activas por usuario viene sin poner**, deliberado por
  D-57: sin ajuste no se inventa un límite. Está cableada
  (`MELORA_MAX_ACTIVE_REQUESTS_PER_USER`) pero vacía. **Es decisión tuya**: si
  quieres un tope, dime el número.
- **La equidad entre usuarios es M15.**
- **`has_own_pending_pick` sigue fijo**: es del subsistema de matching, no de
  descargas.
- **`own_last_attempt_failed` está implementado pero sin prueba propia.**
- Los puntos 3, 4 y 5 del apartado §1.
