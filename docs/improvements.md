# Mejoras pendientes

Lista de trabajo **decidido pero aplazado**. El owner la abrió el 2026-10-13 al
cerrar M18: *«apúntalo como mejoras y lo dejamos para eso»*, y el mismo día
pidió **unificarla**: *«lo suyo es que esté unificado, para que no estén las
mejoras desperdigadas en diferentes documentos»*.

**Qué entra aquí y qué no.** Entra lo que ya está analizado y no es un defecto
que rompa lo entregado: piezas decididas sin fecha, refuerzos ante casos que
hoy no se alcanzan, y preguntas de producto con su documento ya escrito. **No**
entra un defecto vivo que afecte a lo que el owner usa: eso se arregla en su
milestone. **Tampoco entra el alcance de un milestone futuro** que ya esté en
la hoja de ruta —la búsqueda real, Last.fm, los lotes de descarga—: eso no es
una mejora, es trabajo planificado.

Cada entrada apunta a donde está el análisis: una ficha de
`docs/discovery/open-questions.md`, el acta de un milestone en
`docs/quality/milestones.md`, un plan de `docs/specifications/` o un ADR. Esto
es un índice de prioridades, no un sitio donde repetirlo.

**Antes de este fichero no había un sitio, había cuatro convenciones.** Lo
aplazado se anotaba dentro del documento que lo descubría:

| dónde | con qué título |
|---|---|
| `docs/quality/milestones.md` | *«Pendiente, dicho para que no parezca olvido»* (M5b, M11, M12), *«Lo que queda abierto, dicho»* (M13, M17), *«Pendiente operativo, no de ningún milestone»* |
| `docs/discovery/open-questions.md` | fichas abiertas y residuos dentro de fichas ya resueltas |
| `docs/specifications/` | secciones *«Qué se queda fuera, y por qué»* y *«No entra, y está decidido, no olvidado»* |
| `docs/decisions/` | secciones *«Qué queda abierto»* y, en ADR-0018, *«Lo que no se midió»* |

**Esas secciones se quedan donde están**, porque el análisis pertenece al
documento que lo descubrió; lo que cambia es que **desde aquí se apunta a
ellas**, y que cada una de ellas **apunta de vuelta aquí**, para que haya **una
sola lista** que mirar.

El owner lo señaló el 2026-10-13: *«no tenías ya un documento de mejoras
futuras cuando ayer te dije que apuntaras la mejora?»*. Mi comprobación de
entonces buscó **ficheros** con ese nombre y no encontró ninguno, así que dije
que no había sitio. Lo había: no era un fichero, eran cuatro convenciones.

---

## 1. La cola de dos listas, al estilo Spotify

**Decidido por el owner, con diseño escrito y sin empezar.**
→ [`docs/decisions/0019-queue-two-lists.md`](decisions/0019-queue-two-lists.md)
y [`docs/specifications/queue-two-lists.md`](specifications/queue-two-lists.md)
(ficha **D-138**).

Separar la cola que el usuario añade a mano —que se consume una vez y el
aleatorio no toca— del contexto del álbum o playlist, que sí se baraja. La
manual suena primero.

**Lo que hay que saber antes de retomarlo:**

- El diseño trae un camino de **cinco etapas**, cada una probable a mano. La
  primera (encadenar) **ya está hecha** en M18.
- **Los prototipos no cubren este modelo**, así que las etiquetas y la
  estructura de las dos secciones son **decisión nueva de producto**, no una
  copia 1:1 — y en este proyecto el prototipo normalmente manda
  (`docs/discovery/queue-screen-prototype.md`).
- Quedan **9 preguntas del owner sin contestar**, tres con efecto visible: qué
  debe vaciar el botón «Vaciar», si la tarjeta «Suena desde» se queda
  repitiendo el nombre del álbum, y si acepta perder el barajado determinista.
- `jumpTo`, `removeAt`, `reorder` y `clear` **cambian de firma** (~27 usos en
  pruebas). Rotura compilada, no silenciosa.

**Lo que su §7 dejó fuera a propósito**, y que por tanto no es trabajo de esa
pieza sino candidato suelto para después: autoplay/radio al agotar el contexto
y *smart shuffle* (los dos piden recomendaciones del servidor, territorio de
ADR-0014), arrastrar entre secciones, un historial que recupere lo consumido,
persistir la cola entre arranques (es estado de servidor, ADR-0009), y encolar
un álbum entero a la cola manual.

## 2. ~~Que el encadenado no pueda girar en bucle~~ — **hecho el 2026-10-13**

El owner: *«pues arréglalo»*. Commit `56cd0ab`, con prueba y mutación en rojo.

**Lo que se hizo:** una pista que «termina» sin haber sonado ya no encadena —
se trata como fallo, que es lo honesto: el fichero no sonó. El estado pasa a
`error`, el motor se calla, y pulsar play reintenta.

**La señal no fue ninguna de las dos que yo propuse, y el motivo vale guardarlo
porque es un dato del entorno, no una opinión:**

- `_lastKnownPosition` la actualiza el vigía **cada 5 s**, así que una pista que
  muere al instante nunca llega a su primer tick: vale cero en el caso roto
  **y** en uno legítimo.
- Leer la posición del motor al terminar habría sido **ciego en Windows**:
  `just_audio_media_kit-2.1.0/lib/mediakit_player.dart:131` hace
  `_bufferedPosition = _position = Duration.zero` **justo antes** de evaluar que
  terminó. Verificado en el paquete instalado. En Android
  (`AudioPlayer.java:373`) la posición **sí** se conserva — una asimetría real
  entre plataformas, no teórica, exactamente de las que avisa **ADR-0018 §6**.

Se usa el **tiempo de reloj** entre emitir `play()` y recibir el aviso, que no
depende de nada que el motor reporte, con reloj inyectable. Umbral de **1 s**,
dicho como criterio y no como medición: ninguna pista musical dura menos, y un
fichero corrupto completa en milisegundos.

**Segunda vuelta, 2026-10-13: el owner rechazó ese arreglo** —*«no me
convence»*— y pidió investigar cómo lo resuelven las aplicaciones de verdad. De
ahí salió la regla `.claude/rules/look-at-spotify-first.md`, y lo investigado
corrigió el diagnóstico:

- Un fichero corrupto **normalmente no produce un final limpio**: ExoPlayer
  lanza `UnrecognizedInputFormatException` o `ParserException`, que llegan como
  **error**. El umbral de 1 s atacaba un síntoma que probablemente no se da.
- **Sí existe un fallo silencioso documentado**, pero es otro: la guía oficial
  dice que el contenido puede fallar **sin error visible** cuando el dispositivo
  no soporta un formato de muestreo concreto.
- **El patrón del sector no juzga pista por pista: acota cuántas veces se
  intenta.** Un **contador de fallos consecutivos con tope**, que se reinicia
  cuando algo suena bien.

  **Y «suena bien» no es «llega al final»** — eso lo cazó la revisión del
  2026-10-14, y la primera versión lo tenía mal. Los fallos también llegan **a
  mitad de pista**: el vigía avisa tras ~10 s de posición congelada. Con el
  reinicio atado sólo al final limpio, **tres cortes de red repartidos por una
  sesión paraban la música** aunque entre ellos hubieran sonado diez minutos —
  una **parada falsa**, peor que el bucle que el contador arregla. Arreglado en
  el commit siguiente: se repone cuando el intento **había sonado de verdad**,
  venga el fallo de donde venga, y también al **abandonar a mano** una pista que
  ya sonaba.

**Implementado así** en el commit `fa794c6`: al fallar una pista se **avanza a
la siguiente** hasta un tope de **3**, y entonces se para en `error`. Pulsar
play reintenta. Se justificó como *«como hacen las apps de streaming con algo
que no se puede reproducir»*, y **eso no se sostiene**: la investigación de
D-140 no encontró ninguna fuente que lo respalde. **Revertido por D-140**
(2026-10-14): al fallar, el reproductor se queda en la pista y la reintenta.

**Y una decisión que no copia la fuente a ciegas:** se descartó atar el tope al
**tamaño de la cola**, que es lo que sugiere el patrón, porque una cola de
cientos de pistas corruptas tardaría cientos de intentos en pararse — el mismo
bucle, sólo más largo.

**Lo que queda, y es la pieza que de verdad cierra la pregunta «¿se
reprodujo?»:** una **contabilidad de reproducción** con la regla **documentada**
de Last.fm —más de 30 s de duración, y reproducida la mitad o 4 minutos, lo que
ocurra antes—. Hace falta **igual** para el *scrobbling*, que ya está
planificado, así que el umbral inventado de 1 s desaparece ahí en vez de
arreglarse. **Es el bloque 16.**

**Corrección (2026-10-14, auditoría): el bucle del cliente SÍ puede provocarlo
todavía.** Esta ficha afirmaba lo contrario y era falso. El tope de 3 sólo
engancha cuando la pista **no sonó nada**; el caso realista —una pista que
decodifica sus primeros segundos y se congela, que es justo el fichero corrupto
para el que existe D-139— se cuela, porque:

- el vigía considera que hubo progreso con **cualquier** avance de posición,
  aunque sea de un milisegundo (`real_audio_playback.dart`, `stalled = position
  <= _lastKnownPosition`), y
- cada intento hace `seek` a la posición conocida, que en un `play()` nuevo es
  **cero**, así que **cada intento vuelve a reproducir el principio** y vuelve a
  producir ese avance.

Resultado medido sobre el código: el contador se repone en cada ciclo, nunca
llega a 1, y el giro se sostiene a **~2 tickets cada ~15 s (unos 8 por minuto)**
de forma indefinida y **sin cliente modificado**. Además la pista se recarga de
forma audible cada ~15 s y el usuario no puede pararlo salvo pausando.

El arreglo correcto es el que ya describe esta ficha: atar la reposición del
contador a **progreso significativo**, con la regla documentada del bloque 16,
en vez de a «un tick con cualquier avance». Hasta que eso esté, la señal de
progreso es un indicador que también vale `true` mientras la pista falla.

**Mejora adicional que salió de la auditoría:** no hay **ninguna espera** entre
reintentos, ni en el reintento interno del vigía ni en el del controlador. Un
**backoff** (5 s / 15 s / 30 s) acota la tasa incluso cuando el contador se
repone, y es lo que hacen los reproductores de streaming. No sustituye al
arreglo del umbral, lo complementa.

**Y la otra mitad de la ficha, que es de servidor:** `POST
/api/v1/media/tickets` es **el único endpoint de capacidad sin límite de tasa**
(confirmado: `app.py` sólo registra reglas para `/api/v1/server`, `/healthz`,
`/auth/login`, `/auth/reauth` y `/auth/refresh`). Coste medido por petición:
~3 viajes a la base de datos sin caché —validación de sesión, permisos
efectivos y `filter_playable`—, con lotes de hasta 50 referencias. Un usuario
autenticado cualquiera con `playback.use` puede saturar el pool de conexiones y
degradar **todos** los endpoints; no hay escalada de privilegio ni fuga por esta
vía.

**Precisión sobre la mitigación:** no basta la regla por IP. Hace falta **regla
por IP y contador por usuario**, como ya se hace en `/auth/reauth` (5/min por
usuario) y `/me/sessions` (30/min por usuario) — el límite por IP no aísla a
usuarios detrás del mismo NAT, y una cuenta puede rotar de IP. Para dimensionar:
la reproducción legítima pide ~1 ticket por pista, así que algo del orden de
30/min por usuario no molesta a nadie legítimo.

**Lo que la auditoría comprobó que sí está cubierto**, para no volver a
auditarlo: la emisión no tiene IDOR (`sub`/`sid` salen de la sesión, el cuerpo
es `extra="forbid"`); el ticket no se puede cruzar entre usuarios ni sesiones ni
ampliar su alcance; el valor del ticket se tapa en el log de acceso y los logs
de aplicación no llevan query; el cliente no registra la URL firmada en ningún
sitio; y el estado `error` no tiene ningún camino automático de salida ni deja
estado inconsistente al cerrar sesión a mitad de un reintento.

## 3. Quién tiene autoridad para decir que algo no está sonando

**Fichas D-128, D-133 y D-134.** Son tres caras de la misma pregunta sin
contestar, y conviene abordarlas **juntas** y no a parches:

- **D-128** — un `play()` colgado con el **foco de audio denegado** (una
  llamada entrante) no lo detecta ni el límite de tiempo ni el vigía.
- **D-133** — **pausar mientras una carga está en vuelo** no la cancela, así
  que el audio arranca con la interfaz diciendo «pausado». *(M18 cerró este
  caso para los siete disparadores conocidos; la pregunta de fondo sigue
  abierta.)*
- **D-134** — si la **pausa del motor falla**, el audio sigue y nada puede
  pararlo, porque `stop()` ya olvidó el asset.

El patrón común: la aplicación deduce si suena algo en vez de preguntárselo a
quien lo sabe. Es la misma clase de defecto que apareció **ocho veces** durante
M18.

**La pieza concreta que D-128 deja apuntada**, y que es la que se tocaría
primero: decidir si la detección debe mirar `engine.playing` en vez de —o
además de— la terminación del futuro. Afecta a `play()` y a `resume()` por
igual.

## 4. Refuerzos de casos hoy inalcanzables

- **D-136** — que la cola del móvil **conserve el hueco** de una fila sin pista
  en vez de descartarla. Hoy es inalcanzable (todas las vías de encolado pasan
  la pista), pero si se descarta una fila los índices se desalinean y **quitar
  una fila quita otra**. El panel de escritorio ya lo hace bien.
- **D-132** — el interceptor pone el `Bearer` **sin comprobar el host**. No
  explotable hoy; es una propiedad del interceptor, y cualquier dirección
  rancia futura la reabre.
- **Validación de rango de la duración medida**
  (`MeloraClient/lib/data/api/catalog_responses.dart:349`, comprobado vivo el
  2026-10-13). Se valida la **forma** del campo y no su rango, así que un valor
  negativo acabaría en el `seek` del motor. La auditoría de M18 lo etiquetó
  **teórico** —hace falta un servidor hostil, y el servidor sano ya rechaza en
  la publicación una duración fuera de tolerancia—, pero el remedio es **una
  línea**. Análisis en `milestones.md` §M18 *«Hallazgos abiertos de ambos
  informes»*, punto 4.
- **Honrar un `startIndex` explícito con el aleatorio encendido**
  (`queue-two-lists.md` §7, **Q6**): hoy ningún sitio de `lib/` pasa
  `startIndex`, así que es latente, no vivo.

## 5. Rendimiento, pendiente de medir en un dispositivo real

- **D-131** — el `seek(0)` **redundante** en cada arranque. El owner notó medio
  segundo a dos de retardo en el emulador; medido, **el servidor aporta 40 ms**
  de eso, y este `seek` es lo único nuestro que sobra. **Aparcado por decisión
  suya** hasta probar en un móvil de verdad.

## 6. El arranque en frío del `api` cuenta mal lo que pasa

**Lo que el owner pidió apuntar el 2026-10-13**, al ver errores en el log de
Docker: *«mira a ver si es algo peligroso y apúntalo para que lo miremos cuando
terminemos»*. El análisis completo está en `docs/quality/milestones.md`,
sección *«Pendiente operativo, no de ningún milestone»*.

**No es peligroso** y está medido: el `api` se negó a abrir el puerto con la
base a medias, murió, y al tercer intento arrancó. Es exactamente lo que
ADR-0010 §3.3.4 diseñó — **falló cerrado**, que es la propiedad valiosa.

**Dos cosas que sí merecen arreglo, ninguna urgente:**

1. **El mensaje miente, y eso costó preocupación del owner.** Dice «Fallo
   **inesperado**» para una condición **enteramente esperada** en un arranque
   en frío: `CannotConnectNowError` es transitoria por definición. Merece
   `WARNING` y un texto que diga que se reintenta, no un `ERROR` con traza.
   **Es el mismo patrón que este proyecto lleva persiguiendo** —un texto que
   afirma algo que no es— sólo que esta vez en un log y no en un comentario.
2. **`depends_on: condition: service_healthy` no lo evita.** Esa condición es
   orquestación de `compose up`; cuando la máquina reinicia, los contenedores
   vuelven por su **política de reinicio** y las condiciones no se reevalúan.
   Así que cada arranque en frío de la máquina quema dos reinicios del `api`.
   Hoy lo salva `unless-stopped`; conviene saber que lo que sostiene el orden
   es la política y no la dependencia declarada.

**Lo que NO hay que hacer:** subir el `start_period` ni meter un `sleep` para
que no se vea. El fallo cerrado se queda; lo que está mal es cómo se **cuenta**.

**Relacionado:** ADR-0010 *«Qué queda abierto»* punto 12 pide calibrar el
`start_period` del `api`, el lease de `restore_reconciliation` y el backoff del
worker **con restauraciones reales**. Es el mismo número, visto desde el ADR.

## 7. ~~Cerrar la app de Windows mientras suena revienta al salir~~ — **ya arreglado**

**Descartado al revisar el inventario, el 2026-10-13.** Entró en esta lista por
error: el texto decía «no consta arreglado» y **sí consta**.

Lo arregló **M17**, commit `b711f34` («cerrar la app mientras suena ya no
revienta el proceso»), con la causa diagnosticada: el reproductor **nunca se
liberaba**, así que el proceso moría con el motor nativo a mitad y un callback
nativo llegaba sobre un Dart ya destruido. Tocó cuatro ficheros, con prueba.
Verificado hoy que el arreglo **sigue en el código**:
`MeloraClient/lib/app/melora_app.dart:52` libera el reproductor al cerrar.

**Se deja escrito en vez de borrarse** porque la confusión es instructiva: el
acta de M17 describe el defecto con detalle **en su sección de hallazgos**, y el
barrido lo leyó como si siguiera abierto. Un acta cuenta lo que pasó, incluido
lo que se arregló después — **leerla como lista de pendientes produce falsos
positivos**. Es el mismo error de método que cometí yo hoy al buscar ficheros
por nombre en vez de por contenido.

## 8. Los controles del sistema, y lo que ADR-0018 nunca midió

**Fuera de M18 por decisión explícita** (`milestones.md` §M18 *«Fuera de M18»*),
y fuera también de `queue-two-lists.md` §7: **teclas de medios, panel de
Windows y notificación de Android**, con `audio_service` o una sesión de medios
como vía. **ADR-0018 §7 los deja sin medir**, y ninguna ruta probó esa
integración.

**El resto de ADR-0018 §7**, que es la lista de lo que no se debe dar por
probado:

- **Dispositivo Android físico**: sólo emulador (imagen de página de 16 KB).
- **Modo release en Android** (R8).
- Seek en un fichero con el átomo `moov` al final.
- **Estabilidad y memoria en ejecución larga.**
- Si el `play()` perdido en Windows depende de los códecs de esa máquina, y
  cualquier Windows distinto de esa build de 11.

Esto no es una tarea sino un **gate de medición** pendiente: cada punto puede
convertirse en trabajo o en nada, y hoy no se sabe cuál.

## 9. Lo que la reproducción deja sin decidir

Tres preguntas de producto que se dejaron abiertas **a propósito** y que no se
inventan:

- **El aleatorio en los bordes de la cola** (**D-135**, decidida en su parte
  principal). El owner fijó que «anterior» y «siguiente» son **inertes** cuando
  no hay pista en esa dirección, y dejó esto escrito: *«ten en cuenta que esto
  no es así si está activo la reproducción aleatoria pero eso no sé si es para
  más adelante»*. Con aleatorio espera otra cosa y **no definió qué**. Antes de
  preguntárselo hay que **medir qué hace hoy** —si barajar cambia el orden de la
  cola y por tanto si al final de la barajada hay o no siguiente—, para
  preguntar con datos.
- **Qué duración mostrar para una pista sin descargar** (**D-126**, resto). Con
  fichero se muestra la **medida**, que es lo que exige D-37; sin fichero sigue
  valiendo la del catálogo, y *«unificarlo del todo merece su propio corte»*.
- **El texto de error cuando el servidor sí contestó** (`milestones.md` §M2
  *«Pregunta pendiente para el owner»*). Un `429` y un «esto no es un servidor
  Melora» muestran *«Couldn't connect to your server»*, que es falso. Cambiarlo
  toca una pantalla aprobada, así que va como pregunta; el `code` distinguido
  **ya se conserva en el estado** para el día que se decida.

Y dos decisiones del owner que M13 dejó pendientes (`milestones.md` §M13 *«Lo
que queda abierto, dicho»*): el **tope de descargas activas por usuario** (hoy
sin poner a propósito, D-57) y los **2,6 s del toast**, que vienen del prototipo
y se quedan cortos para los textos largos que M13 añadió.

## 10. Lo que se acumula en el servidor y nadie limpia

Tres entradas del mismo tipo: cosas que crecen sin tope y sin función de
limpieza. Ninguna urge hoy porque los volúmenes son de desarrollo.

- **La pool no recoge basura.** Un fichero sin registro en la base no lo detecta
  ni lo recupera nadie. *(Anotado en M13 y repetido en M17 — es el mismo
  hallazgo las dos veces.)*
- **Los expedientes de matching no se purgan.** Cada identificación escribe uno,
  también cuando falla, y la aplicación **no puede borrarlos a propósito** (la
  migración `0012` se lo impide). Hace falta una función de purga.
  *(`milestones.md` §M12.)*
- **No hay bandeja de pendientes** (**D-110** punto 2): si se cierra la ventana
  de «Needs your pick» sin elegir, nada recuerda que la pista sigue sin
  resolver.

## 11. El formato de la pool no es el que se decidió

**Ficha D-70bis**, apartado *«Pendiente de implementar»*, y el residuo que
`m17-streaming.md` deja al dejar R-C4 fuera.

El owner decidió el 2026-10-12 que *«el formato de audio usado en el proyecto es
AAC/M4A»*, y que si la fuente no lo ofrece se descargue el mejor y se convierta.
Pero `acquisition.preferred_source_format` **existe sólo en el ADR, no en el
código**: medido el 2026-10-12, lo que el worker pide es `bestaudio` a secas. O
sea que **el formato de la pool lo decide hoy lo que ofrezca la fuente**, no la
decisión.

**Por qué no urge:** la pool está **vacía** (se limpió para las pruebas de M13),
y de tres pistas medidas las tres traían AAC-LC nativo. **Por qué importa:** si
la pool se vuelve mixta, nada lo detecta — R-C4, que era el mecanismo para
detectarlo, se dejó fuera de M17 por no tener lector.

**Residuo de la propia ficha, que es medición y no código:** comprobar **cada
cuánto** una fuente no ofrece AAC. El supuesto que sostiene la decisión es «es
raro»; si resultara frecuente, hay que revisarla.

## 12. Calibrar el matching, y que el instrumento de medida sirva

Tres entradas que forman un solo bloque: **no se puede calibrar hasta que haya
corpus, y el comparador está sesgado.**

- **Los umbrales y los pesos son hipótesis, no medidas**
  (`milestones.md` §M11). Calibrarlos necesita el corpus que el owner **aplazó**
  (**D-60**); por eso todos son configurables, y por eso la re-auditoría
  encontró cuatro formas de apagar una garantía con una variable de entorno.
- **El modo baseline no apaga la capa de texto** (CR-5 de M11), así que comparar
  con él mide «Melora con decisiones de Downtify» frente a «Melora», **no**
  Downtify frente a Melora. Es un defecto del **instrumento**, y mientras siga
  ahí cualquier comparación que se haga mide otra cosa. De las tres, ésta es la
  que yo haría primero, porque las otras dos dependen de ella.
- **El orden de las palabras en la consulta** (**D-114**, abierta desde el
  2026-10-07, no bloqueante): §3.1 construye *artistas + título* copiando a
  Downtify, y medido ese orden decide si la grabación correcta aparece.
  **Recomendación escrita entonces y que sigue valiendo: no tocarlo hoy; queda
  para la calibración.**

**Lo que NO es una mejora, y conviene no confundirlo:** que *«Bohemian Rhapsody
(Live Aid)»* no resuelva. Distinguir un directo de otro necesita lugar y fecha,
y **se decidió dejarlo así** — aceptar `(Live at Live Aid)` obligaría a aceptar
`(Live at Wembley)`, que es otro concierto. Es una decisión, no una deuda.

## 13. Los avisos de licencias de terceros no existen

`milestones.md` §M17: la build de libmpv es **LGPL** (medido), y el fichero de
avisos **no existe**.

**Bloquea distribuir, no desarrollar.** Por eso está aquí y no en un milestone:
hoy no impide nada de lo que el owner hace, y el día que haya que entregar un
binario a alguien se vuelve un requisito legal, no una mejora.

## 14. Deuda pequeña con remedio conocido

Ninguna bloquea nada. Están aquí para que no se redescubran.

- **La contraseña de `melora_owner` sigue siendo legible en
  `/proc/<pid>/environ`** del proceso que sirve (deuda nº 7 de M1): `unsetenv`
  reordena el array de entorno pero no borra la cadena original. El descarte
  garantiza que ninguna lectura **desde Python** la devuelva, no más. Cerrar la
  vía pide un mecanismo de fichero de secreto
  (`MELORA_DB_OWNER_PASSWORD_FILE`). **Es la única entrada de esta sección con
  carácter de seguridad.**
- **Seis hallazgos menores sobre las pruebas de M5b siguen abiertos** (§14.2).
  El más serio: del disparador de seudonimización sólo se ataca el bloque del
  **actor**, y las revocaciones de la migración `0009` no tienen una prueba por
  privilegio, así que **regresar uno de los dos `REVOKE` seguiría pasando**. Los
  cubre mientras tanto `scripts/attack_audit_triggers.py`, que sí los separa.
- **Literales de color en `desktop_shell.dart` y el tamaño de ese fichero**:
  deuda aceptada en el cierre de M0 (`m0-visual-rework.md` §7).
- **No hay canal de declaración de capacidad para WebSockets** (deuda nº 4 de
  M1): `APIWebSocketRoute` no admite `openapi_extra`, y AT-4 los trata como
  violación incondicional. **No es trabajo a hacer ahora**: el primer WebSocket
  real —el canal de eventos de ADR-0009— la romperá a propósito y obligará a
  diseñar ese canal. Queda anotado para que a nadie le sorprenda.

---

## 15. La sincronización de estados de descarga — **aplazada por el owner**

**Ficha D-118**, abierta el **2026-10-12 a la 1:36** con su frase al aprobar
M13: *«quiero mejorar la sincronización cliente/servidor de los estados de
descarga de las pistas; el calibrar los tiempos me sirve ahora pero no estoy del
todo satisfecho del cómo se hace»*.

**Ésta es la mejora que el owner pidió apuntar «para el futuro»**, y la que echó
en falta el 2026-10-13 al ver que no había una lista unificada. Quedó anotada
como ficha de discovery, que era el único sitio que existía entonces.

**Lo que la ficha ya aclara, y es lo que le quita urgencia:** no es una
implementación mal hecha. **ADR-0009 §1 eligió SSE como transporte principal y
dejó el sondeo como modo degradado obligatorio.** Hoy el degradado es el único
modo porque el canal en tiempo real es **M19** y todavía no existe. O sea que la
insatisfacción es con usar a tiempo completo lo que el ADR diseñó como plan B —
y el plan B está haciendo su trabajo.

**Decisión del owner, 2026-10-13:** *«se queda para el futuro, por el momento no
se hace la mejora de la sincronización de las descargas»*.

Así que **no se adelanta a M19**: cuando llegue el canal en tiempo real, esto
deja de ser una mejora y pasa a ser lo que ese milestone entrega.

**La regla que sí aplica mientras tanto**, y está en la ficha: **no seguir
afinando los números del sondeo**. Calibrar un plan B que va a desaparecer es
trabajo que se tira.

## 16. La contabilidad de reproducción, y el *scrobbling* que la necesita

**Sale de la investigación de D-139** (2026-10-13) y de la regla
`look-at-spotify-first.md`.

**La pregunta que cierra:** «¿se reprodujo esta pista?». Hoy se responde con un
umbral **inventado** de 1 segundo de reloj de pared. El sector no lo resuelve
así: **contabiliza cuánto sonó de verdad**, y la regla está **documentada**.

| referencia | regla |
|---|---|
| **Last.fm** (oficial, `last.fm/api/scrobbling`) | la pista debe durar **más de 30 s**, y haberse reproducido **la mitad de su duración o 4 minutos, lo que ocurra antes** |
| **Spotify** | el umbral conocido para que cuente un *stream* son **30 s** |

**Por qué no es trabajo extra:** Melora tiene **Last.fm planificado** (fase 6 de
la hoja de ruta), y el *scrobbling* **exige exactamente esta contabilidad**. Así
que se construye una vez y sirve dos veces: reportar a Last.fm, y decidir que
una pista que sonó cero no sonó.

**Un detalle de diseño que el umbral actual hace mal, y conviene no repetir:**
hoy se mide **reloj de pared desde que se emite el play**, así que **el tiempo
en pausa cuenta como reproducido**. La contabilidad de verdad mide **tiempo
sonando**, no tiempo transcurrido.

**Y lo que no se decide aquí:** si además se manda telemetría al servidor.
Existe un estándar para eso —**CMCD, CTA-5004**, que ExoPlayer soporta de
fábrica y con el que el reproductor informa de búfer, inanición y rendimiento en
cada petición— pero es otra conversación y otro propósito (diagnóstico de
entrega, no «cuenta como escuchada»).

## 17. Saber que una pista no se puede reproducir **antes** de intentarlo

**Sale de investigar cómo lo hace Spotify** (2026-10-14, regla
`look-at-spotify-first.md`), y es el hallazgo más útil de esa búsqueda: **para
este problema Spotify no tiene política de errores, porque se ahorra el caso.**

Su Web API marca cada pista con **`is_playable: false`** y un objeto
**`restrictions`** con el motivo (`market`, `product`, `explicit`), y hace
**relinking**: si la pista no está disponible en tu mercado, devuelve **otra
instancia de la misma canción** que sí lo esté. La aplicación la pinta **en
gris** antes de que la toques. Fuente oficial:
`developer.spotify.com/documentation/web-api/concepts/track-relinking`.

**Por eso no hay documentación de «qué pasa si falla al reproducir»:** el caso
está diseñado para no ocurrir. Y por eso las dos búsquedas por foros no
encontraron nada — estaban preguntando por una política que no existe.

**Qué significa para Melora.** El servidor **ya sabe** si una pista tiene bytes:
la fila trae `audio: null` cuando no los hay, y hay estados de disponibilidad.
Lo que falta es el equivalente al gris para un problema de **integridad**: hoy
un fichero corrupto o truncado **se descubre al reproducir**, no antes.

**Lo que habría que decidir**, y es una pieza con varias caras:

1. **Verificar la integridad al publicar en la pool** —tamaño, que el contenedor
   se pueda abrir, que la duración medida sea coherente— en vez de confiar en
   que la descarga salió bien.
2. **Marcar la fila** como no reproducible cuando esa verificación falla, para
   que la interfaz lo muestre **antes** y no haya que pulsar para enterarse.
3. **Qué hacer con un asset ya publicado que resulta estar roto**: ¿se degrada
   la fila, se borra el asset, se reintenta la descarga?

**Nada de esto es urgente**, y el contador de fallos consecutivos ya impide que
un fichero roto haga girar la aplicación. Pero mientras no exista, **todo fallo
de reproducción es indistinguible**: no sabemos si es la red, el ticket o el
fichero. Y esa ambigüedad es la que obligó a inventar heurísticas —el umbral de
1 s— en vez de saber.

**Relacionado:** el bloque 16 (contabilidad de reproducción) responde «¿se
reprodujo?»; éste responde «¿se **puede** reproducir?». Son las dos mitades de
la misma pregunta, y la segunda es la que Spotify contesta antes de empezar.

### Residuo medido que esta pieza cerraría (2026-10-14, reauditoría)

Con el umbral de 30 s puesto, el bucle del fichero que se congela **queda
acotado**: con las dos cotas puestas —3 recargas del vigía por generación y 3
fallos consecutivos en el controlador— el techo por episodio es de **12
peticiones de ticket en ~105 s**, y después `error`, que es terminal sin acción
del usuario. Pero queda un caso de segundo orden, medido por cálculo sobre el
código:

**Una pista truncada por encima del umbral** —que suena, por ejemplo, 35 s de
verdad y entonces muere— **sí cruza el umbral**, así que repone el contador del
controlador en cada giro y gira indefinidamente **en cualquier modo de repetición** (antes de D-140, solo con repetir-una: con repetir apagado el fallo saltaba a la siguiente pista y el giro se cortaba; desde D-140 nada salta, así que pasa en todos): hasta ~4
peticiones cada ~40 s, **unas 6 por minuto** (cifra corregida el 2026-10-14: la
versión anterior decía 3 por minuto, calculada cuando el vigía solo permitía
**una** recarga por estancamiento; la cota nueva permite tres, así que el ciclo
cabe más peticiones aunque esté acotado dentro de cada generación).

**No lo arreglo y creo que no hay que arreglarlo en el cliente**, por dos
motivos: cada giro hace sonar **30 s de audio de verdad**, así que es audible y
el usuario lo corta —no es un bucle silencioso—, y el ritmo es **menor que el de
una persona cambiando de pista a mano**. Pero es el ejemplo exacto de por qué
hace falta esta pieza: **el cliente no puede distinguir «pista corta» de «pista
truncada», y el servidor sí podría saberlo al publicar.**

Hipótesis **no verificada** de la misma auditoría, anotada para no perderla: como
el umbral se compara contra el valor de `position` que reporta el motor, un
contenedor con marcas de tiempo corruptas que dijera `position > 30 s` en el
primer tick resucitaría el bucle rápido. No se ha comprobado contra
`just_audio`/`media_kit` y exige un fichero concreto en la pool del propio
usuario, así que es severidad baja — pero es otra cara de lo mismo: **estamos
confiando en lo que dice el fichero.**

**Y un coste del arreglo, dicho para que no sorprenda.** La cota de recargas se
repone **solo en el `play()` público**, así que abarca todos los giros de
repetir-una: en una sesión larga repitiendo una pista, con tres cortes
pasajeros repartidos, el **cuarto** estancamiento falla la pista en vez de
recargarla en silencio.

**No es una parada falsa, lo he seguido camino a camino:** ese fallo llega al
controlador con la señal de progreso significativo en `true` (la pista sí había
sonado), así que el controlador **repone su contador** y reintenta con un
`play()` público — que a su vez repone la cota de recargas. O sea que la pista
**se recupera**, no se detiene. El único coste visible es que ese reintento
**vuelve a empezar desde el principio** en vez de retomar donde estaba, y en
repetir-una eso es lo que iba a pasar en el siguiente giro de todas formas.

Queda anotado porque es justo la forma de defecto que costó cinco arreglos hoy
—un presupuesto que no se repone cuando algo sí ha funcionado— y conviene que la
próxima persona que lo lea sepa que **esta vez se comprobó** y la recuperación
existe, en vez de volver a deducirlo.

### Pendiente de decisión del owner: un tope de vueltas por pista (2026-10-14)

**Sale de la auditoría de D-140.** La pista truncada **por encima** de los 30 s
repone el contador en cada vuelta y gira sin fin; desde D-140 eso pasa **en
todos los modos**, también en el normal. La auditoría lo deja en severidad
**baja** —no es un vector nuevo, no da más capacidad que llamar al endpoint
directamente, y cada vuelta hace sonar 30 s audibles—, pero con el alcance
ampliado un dispositivo desatendido con **una sola** pista dañada haría unas
**8.600 peticiones al día**.

**La opción que propuso, sin aplicar:** un tope de vueltas por pista que **no**
se reponga por progreso. Por ejemplo, N reintentos con progreso sobre el mismo
asset sin un final legítimo ni una acción del usuario en medio, y entonces
`error`.

**Por qué no se hizo:** el owner lo dejó para cuando volvamos a las mejoras. Y
la solución de fondo es otra: **este mismo bloque**, que el servidor detecte la
pista dañada al publicarla y la marque como no reproducible antes de que nadie
pulse play. El tope sería un parche hasta entonces; el límite de tasa del
endpoint de tickets (bloque 2) también acota el daño desde el servidor.

### Dos residuos que ningún indicador de hoy cubre (2026-10-14, revisión)

Los dos son **sospechas de severidad baja**, ninguno es un bucle, y los dos son
la misma pregunta de fondo del bloque 3: *nadie tiene autoridad para decir que
algo no está sonando.*

**1. La posición que repta en todos los ticks nunca se declara estancada.** El
vigía decide con `stalled = position <= _lastKnownPosition`, así que una
posición que avanza un instante en **cada** tick no entra nunca en la rama de
estancamiento: ni la cota de recargas ni `_retriedThisStall` llegan a mirarse.
El usuario ve «reproduciendo» con el reloj casi clavado y **silencio, para
siempre, sin que nadie avise**. Coste en peticiones: **cero** (no recarga). Es
el caso que ninguno de los indicadores puestos hoy cubre, y por eso está aquí y
no arreglado con un sexto indicador.

**2. El umbral de 30 s se compara contra la posición absoluta, no contra lo
escuchado.** Tras un `seek` al minuto 4, el primer tick con cualquier avance
deja la señal de progreso en verdadero sin que haya sonado nada. Efecto: ese
fallo no gasta presupuesto del tope, así que la secuencia de reintentos se
**alarga** — no se vuelve infinita, porque cada reintento pasa por el `play()`
público, que repone la señal. **Es casi seguro el mismo residuo que el bloque
16 ya va a cerrar** con la cuenta de tiempo escuchado; si al implementarlo se
confirma, no hace falta nada aparte.

**Y una tercera cosa, de redacción y no de código:** la cota de recargas es «desde
el último `play()` público», no «por generación» como dice su nombre, y las dos
difieren justo en los caminos que continúan una reproducción real sin pasar por
ese `play()` —reanudar y el giro de repetir-una—. El comportamiento está
analizado arriba y se autocura; lo que conviene es **que el nombre no mienta**.
Una opción barata es reponer la cota en el giro de repetir-una, que sí es una
pista empezando de nuevo tras un final legítimo. **Lo que no hay que hacer** es
atarla a la señal de progreso ni a la posición absoluta: como el umbral se
compara en absoluto, cada recarga volvería a superarlo y la cota quedaría otra
vez inalcanzable — o sea, el defecto de esta mañana reinventado.

## 18. Cuánto audio se baja por delante: hoy lo deciden dos librerías, no nosotros

**Sale de una pregunta del owner el 2026-10-14** («¿entonces no hace streaming
sino que se la descarga del tirón, o es porque están en la misma máquina?»)
después de observar que, parando la API con una canción sonando en Windows, la
canción **no se corta** y se puede adelantar hasta el final.

### Lo medido en Melora: las dos plataformas se comportan distinto

| plataforma | motor | límite | efecto medido |
|---|---|---|---|
| Android | ExoPlayer (Media3) | **50 s** de audio (`DEFAULT_MAX_BUFFER_MS`, por defecto) | *streaming* de verdad: tras 15 s reproducidos y con la API parada, adelantar a 3:36 de 4:15 **se atasca** y la posición no avanza |
| Windows | mpv vía `media_kit` | **32 MiB** de cache de demuxer (`JustAudioMediaKit.bufferSize`, `just_audio_media_kit` 2.1.0) | una canción entera cabe de sobra, así que con la API parada sigue sonando y **se puede adelantar al final** |

**Ninguna de las dos es una decisión nuestra:** son los valores por defecto de
cada librería. `JustAudioEngine` no configura nada.

Y la respuesta a la pregunta del owner es **ninguna de las dos opciones**: no
«se la descarga del tirón» (en Android no), y la máquina compartida solo hace
que llenar esos buffers sea instantáneo — no es lo que decide el
comportamiento. Lo que lo decide son esos dos límites, y que **una canción cabe
bajo uno y no bajo el otro**.

**Corrección anotada para que no se repita:** la primera medición que hice de
esto era inválida. Deduje «se baja el fichero entero» de que la línea del
registro de acceso aparecía en segundos, suponiendo que Uvicorn la escribe al
terminar la respuesta. **La escribe al enviar las cabeceras**
(`uvicorn/protocols/http/h11_impl.py`, dentro de `http.response.start`), así que
no dice nada del cuerpo. La medición válida fue por el lado del cliente:
adelantar con la API caída y **ver si la posición avanza**.

### Lo que hace Spotify, con fuentes

**Fuente primaria**, y es de ingenieros de Spotify: Kreitz y Niemelä,
*«Spotify — Large Scale, Low Latency, P2P Music-on-Demand Streaming»*, IEEE P2P
2010 (DOI 10.1109/P2P.2010.5569963). Citas literales del artículo:

- **Frenado:** *«While streaming from a server, clients throttle their requests
  such that they do not get more than approximately 15 seconds ahead of the
  current playback point, if there are peers available for the track.»*
- **Sin frenado desde la red de pares:** *«When downloading from the
  peer-to-peer network, no such throttling occurs and the client attempts to
  download the entire currently playing track.»*
- **Al cambiar de pista:** *«If a user changes tracks, requests relating to the
  current track are aborted.»*
- **Prelectura de la siguiente:** empieza a bajarla de la red de pares cuando
  quedan **30 s** de la actual, y pide al servidor el principio de la siguiente
  cuando quedan **10 s**.
- **Cache en disco:** por defecto como mucho el **10 % del espacio libre**, con
  un mínimo de **50 MB** y un máximo de **10 GB**; configurable entre 1 y 100 GB.
- **Y lo que esa cache consigue:** del total reproducido, **55,4 % salió de la
  cache**, 35,8 % de la red de pares y solo **8,8 % de los servidores**.

**Límite temporal de esa fuente, y es importante:** el P2P de escritorio se
retiró en **2014**, y el cliente móvil nunca lo tuvo. Así que la condición *«si
hay pares disponibles»* —de la que depende el frenado a 15 s— **hoy no se
cumple nunca**. Por la propia regla del artículo, eso implicaría que el cliente
moderno **no frena**. Es una **inferencia**, no una medición.

**Fuente de terceros, sin respaldo institucional y por tanto a verificar:**
descripciones del cliente actual dicen que pide el audio por **HTTPS con
peticiones de rango de ~512 kB** contra ficheros en CDN, gestionando él su
buffer y su cache.

### Qué me llevo de la comparación

1. **Un límite de lectura por delante es lo normal, y el número documentado de
   Spotify para la ruta de servidor es ~15 s.** Nuestros 50 s de Android están
   en el mismo orden; los 32 MiB de Windows **no son un límite de tiempo** y por
   eso se comporta distinto.
2. **Abortar la petición al cambiar de pista, que Spotify hace explícitamente:
   Melora ya lo hace.** Medido el 2026-10-14 en el emulador Android contando
   las conexiones TCP al servidor (`ss -tn dst 10.0.2.2`): con *Hells Bells*
   sonando había **una** conexión de audio (puerto local 56864, con ~1,3 MB
   esperando en el búfer porque ExoPlayer frena al llenar sus 50 s); tras
   saltar a *Back in Black* seguía habiendo **una sola**, en otro puerto
   (55800). La vieja se cierra. **No hay nada que arreglar aquí**, y queda
   dicho así para que nadie lo vuelva a investigar. No se ha medido en
   Windows.
3. **Spotify se apoya muchísimo en la cache de disco** —más de la mitad de lo
   reproducido— y Melora **no tiene ninguna cache en el cliente**. Es la
   diferencia arquitectónica más grande de las tres, y toca de lleno la función
   de Descargas.
4. **Que las dos plataformas difieran no es una decisión, es un descuido
   heredado.** Aunque no se toque el número, conviene **fijarlo a propósito** en
   vez de dejar que lo elija cada librería.

### Lo que NO propongo hacer ahora

Cambiar el buffer sin medir el efecto en una red lenta de verdad. Sobre
*localhost* cualquier valor parece bien, así que un cambio así se decide con una
prueba sobre red real, no aquí.
## 19. Una prueba de sesiones que falla una vez en la batería larga

Medido el 2026-10-14, durante T2 de M7: en la batería de integración entera
(663 verdes, 8 min 20 s) falló una vez
`tests/integration/test_sessions.py::test_delete_one_session_revokes_it_and_its_refresh_family`
—la lectura posterior de `/me/sessions` dio 401—. Relanzado solo, y otra vez
junto a la prueba nueva de la búsqueda, pasa (20 y 41 verdes). **No
investigado**: no toca la búsqueda, pero una prueba de revocación de sesiones
que falla de vez en cuando puede esconder una carrera real en la revocación,
así que no se da por ruido sin mirar. Pendiente: reproducirla con la batería
larga y ver si depende del orden o del reloj.

**Segunda, el mismo día (S-pieza de validación de la entrada, M7):**
`tests/integration/test_worker_runs_the_purge.py::test_run_purges_expired_entries_and_stops_promptly`
falló una vez en la batería entera (1996 verdes) y pasa suelta y en una tanda
corta. Su nombre dice «stops promptly»: probablemente un plazo de tiempo que no
aguanta la carga de la batería larga. Mismo tratamiento: anotada, sin
investigar, y no se da por ruido.

**Pista común, medida el 2026-10-14:** en las dos últimas baterías largas los
fallos fueron `asyncpg TooManyConnectionsError` (en `test_sessions.py`,
`test_sessions_schema.py` y la del worker de purga). En reposo Postgres tiene
7 conexiones de `max_connections = 100`, así que es **la propia batería** la
que acumula conexiones sin soltarlas, y el problema crece con cada prueba de
integración nueva (M7 ha añadido muchas que montan `create_app`). Hipótesis a
comprobar: motores o apps de prueba que no se cierran (`engine.dispose()`) al
terminar la prueba. Es probable que las dos inestables de arriba sean esto
mismo y no carreras del código.

**Resuelto el 2026-10-14.** Medido por módulo con `pg_stat_activity`: el
recuento de conexiones solo subía (de 0 a 93 de 100), con los saltos en los
ficheros que montan `create_app` (`test_external_pages_route` +23,
`test_matching_routes` +24, `test_catalog_routes` +12…). Causa:
`create_app_engine` usa el pool por defecto y `httpx.ASGITransport` no ejecuta
el `lifespan`, así que nadie llamaba a `dispose()`. Arreglo en las pruebas: un
fixture `autouse` en `tests/integration/conftest.py` que cierra los motores
creados en cada prueba. Después: dos baterías enteras seguidas, 715 verdes
cada una, sin `TooManyConnectionsError`, máximo 1 conexión tras cualquier
módulo. Las dos «inestables» eran esto, no carreras del código.

## 20. Dos carreras del matching anteriores a M7 (revisión de M7, 2026-10-15)

La revisión del tramo de identidad de M7 encontró dos casos que ya existían en
M11 y que M7 no introduce ni empeora:

1. Si `record_confirmed_match` devuelve `False` porque otra afirmación de más
   precedencia (una elección manual o un administrador) ganó entre la fase 1 y
   la fase 3 de `request`, el expediente se guarda igualmente como
   `RESOLVED_AUTO` con `chosen_video_id = v`, aunque `track_recording` apunta a
   otro vídeo. La auditoría sí se omite. El expediente dice una elección que no
   quedó en pie (`matching/service.py`, `_write_auto` y el `UPDATE` de estado).
2. La carrera por el índice de pendientes, cuando el ganador ya no deja
   pendiente, responde **503** (`DatabaseUnavailableError`) en un camino de
   concurrencia normal (`service.py`, rama del `_PENDING_INDEX`).

Ninguno filtra datos ni corrompe la identidad. Pendientes de decisión.

## 21. Restos del usuario anterior en avisos y cargas del cliente (auditoría de M7, 2026-10-15)

La última auditoría de M7 confirmó que **ningún dato por usuario sobrevive al
cierre de sesión**, y anotó cinco casos menores, todos anteriores a M7:

1. Si se cierra la hoja de «Needs your pick» mientras `choose` está en vuelo y
   el servidor responde con error, ese aviso no se ve (`needs_pick_screen.dart`).
2. Si `start` descarta una respuesta tras un cambio de sesión, puede salir un
   aviso genérico de fallo (`showNeedsPickSheet`, `_identifyThenDownload`).
3. `requestRealDownload` (`detail_scaffold.dart`) solo comprueba
   `context.mounted` tras el `await`: si la sesión muere con la petición en
   vuelo y la ficha sigue montada, el aviso puede llevar el título de la
   canción del usuario anterior. Arreglo: comparar el usuario de la sesión
   antes y después.
4. Las cargas de `server_catalog_controller.dart` no comprueban la sesión tras
   el `await` (catálogo de la instancia, no datos privados).
5. `adminControllerProvider` no se invalida al cerrar sesión (hoy son datos de
   prueba; hay que añadirlo cuando se conecte al servidor).
6. Búsquedas recientes sin red (`recent_searches_controller.dart`,
   `_withRemovedRestored`): si un `clear()` llega al servidor mientras otro
   borrado falla y la lista tampoco carga, la entrada de ese borrado reaparece
   en pantalla aunque ya no exista; la corrige la siguiente carga. Falta además
   una prueba fija de `clear()` y `remove()` solapados (revisado a mano en el
   re-cierre de M7).
7. Procedimiento manual de `0020`: el `UPDATE` que cancela los jobs de la
   pista perdedora deja sus `job_requester` vivos (a propósito: cancelar es
   decisión del usuario, y un job `failed` hace lo mismo) y no escribe
   `job_event`. Si se usa alguna vez, añadir el evento a mano.

## 22. Restos del actualizador de yt-dlp (re-cierre del 2026-10-15)

El actualizador automático (D-160, ADR-0010 §4.2) cerró revisión y auditoría
en PASS sobre `a437ba5`. Quedan, todos de gravedad baja o informativos y sin
recorrido real (exigen escribir en el volumen `toolchain` o ser PyPI con un
certificado válido):

1. `_clear_stale_directory` (`ytdlp_installer.py`) protege sólo un `current`
   **válido**; `remove_incomplete` protege cualquier destino del enlace. Usar el
   mismo criterio en los dos, o decirlo en el docstring. Además va fuera del
   `try`: si su `rmtree` falla, la pasada aborta sin auditoría.
2. `_resolve_binary_path` vuelve a resolver con `realpath` en vez de usar el
   binario que `valid_current_dir` ya validó: que la validación devuelva esa
   ruta.
3. Un fallo de la pasada mientras se espera a ella tras cancelar el bucle se
   traga sin log (`worker/ytdlp_update.py`, `suppress(Exception)`).
4. `_current_link_target_name` sigue un solo salto de enlace.
5. El hilo abandonado de `run_within_deadline` puede vivir hasta que venza el
   timeout de socket si PyPI gotea bytes en TLS o cabeceras (uno por pasada).
6. Riesgo aceptado: si otra tarea del worker falla, `asyncio.run` cancela la
   pasada directamente y el lock se suelta con pip aún escribiendo. Sólo
   importa con varias réplicas compartiendo el volumen.
7. Huecos de prueba: la rama de `_clear_stale_directory` con el destino como
   enlace.
## 23. Restos de la fila externa en vivo y de su recarga (D-161, 2026-10-15)

1. El sondeo de la fila externa no tiene tope total: 2 s el primer
   minuto, después 10 s, hasta estado terminal, 404/401/403 o cierre de sesión.

2. Recarga al terminar una descarga (`33d369a`): «sólo aplica la última» compara
   con la última recarga **lanzada**; si una anterior llega `ok` y la última
   llega `rate_limited`, se descartan las dos y la fila no pasa a «On your
   server» hasta la siguiente búsqueda. Arreglo: aplicar si
   `refresh > lastAppliedRefresh`. Raro: exige el limitador casi lleno y dos
   tandas separadas más de 1,5 s.
3. Faltan pruebas de que cerrar sesión o descartar el provider dentro de la
   ventana de 1,5 s impide la recarga (el código es correcto).
4. La recarga de una página externa ya en vuelo al cerrar sesión no comprueba
   la sesión; hoy inocuo (catálogo compartido, provider `autoDispose`).

## 24. Restos de M8 (biblioteca e historial, 2026-10-17)

Todos de gravedad baja o informativos, aceptados en la revisión y auditoría de M8:

1. **Interceptor de sesión** (anterior a M8, `session_interceptor.dart`): una
   petición en vuelo de A que vuelve con 401 después de que B haya entrado se
   reintenta con la credencial de B o cierra la sesión de B. La cola de escuchas
   añade peticiones en segundo plano que pueden caer en esa ventana. Arreglo:
   anotar la sesión en `onRequest` y no reintentar si cambió. Merece su encargo.
2. Una escucha que cualifica justo durante un cambio de servidor (fase
   `checking`) la descarta la cola, que exige `authenticated`.
3. Al cerrar sesión no se intenta un último envío de la cola (la cola ya
   envía en cada escucha).
4. La duración que cualifica es la de la pista (medida del fichero en M18),
   no la del motor, que ningún motor expone.
5. Un 400/413/422 descarta el lote entero de la cola; no hay envío al volver
   la red (sólo el reintento con espera, hasta 15 min).
6. En Windows la cola comparte el fichero cifrado del almacén seguro con el
   token de sesión: cada escucha reescribe ese fichero.
7. Una pista añadida a mano a la cola hereda el contexto de la reproducción
   (decidido al retirar la regla que la marcaba `other`).
8. «Earlier this week» usa la semana de lunes a domingo, y la cabecera de
   fecha no se recalcula si la pantalla sigue abierta al pasar la medianoche.
9. El subtítulo de una tarjeta de álbum en Recently played puede llevar el
   nombre de un artista principal oculto (igual que `GET /albums/{id}`).
10. Comentario de `local_track_search.py` ~L67-70 encima de la constante
    equivocada.
11. La primera vez que se abre History en una sesión de la app salen dos GET
    (el del controlador recién creado y el de la pantalla); la generación
    descarta el primero.
12. El microtask de refresco de Recently played en Home móvil usa `ref` sin
    comprobar `mounted` (ventana estrecha si Home se destruye en ese frame).
13. «Playing from» al reproducir desde una página de **álbum externo** o de
    **género** apunta a `/catalog/album/<browseId|género>`, que no existe
    (antes del arreglo de `7c1edd5` apuntaba al atrezo, igual de mal). Debería
    ir a la página externa o a ninguna.
14. Una pista sin artista principal (o una fila externa) ofrece «Go to artist»
    con id vacío; no debería ofrecerlo.

## 25. Restos de M9 (playlists, en curso)

1. `test_acquisition_worker_chain.py::test_cancelacion_en_vuelo_aborta_borra_temporal_y_nunca_queda_available`
   falló una vez en la batería entera de integración (`acquire_calls == 0`,
   esperaba 1) y pasa aislada (medido dos veces por el verificador y una por
   mí, 2026-10-17). Carrera de tiempo bajo carga, ajena a playlists.
2. **Borrar una cuenta con el rol `melora_app` falla** con `playlist` (y ya
   fallaba con `listen`, 0023): `user_deletion.py` hace `DELETE` por cada
   tabla de `USER_SCOPED_TABLES` y el rol no tiene `DELETE` sobre ellas. Hoy
   funciona porque el borrado usa `owner_database_url`; el docstring de
   `user_deletion.py` (L117-119) dice lo contrario. Decidir en M24a: marcar
   en el registro las tablas que se van por cascada, o una función
   `SECURITY DEFINER`, y la prueba con el rol `app` (auditoría M9, H1).
3. **El detalle de una playlist no pagina** (hasta 10 000 filas por GET) y
   los GET no tienen limitador de lectura (auditoría M9, H4). Paginación por
   cursor cuando una playlist real lo pida (ADR-0023 «Revisar si»).
4. `GET /me/playlists` calcula `track_count` con un `count(*)` correlado por
   playlist (revisión M9, datos 8); vigilar en M20.
5. El limitador de escritura de playlists vive en memoria de cada proceso
   (el límite se multiplica por workers), el tope configurable llega a
   100 000 playlists, las borradas en blando no cuentan para el tope y no hay
   purga, y el rol `app` puede hacer `UPDATE` de `playlist.user_id` (el
   código no lo hace; GRANT por columnas si se quiere endurecer). Auditoría
   M9, H5.
6. Las páginas de álbum del catálogo (`routes/catalog.py`) muestran pistas
   sin audio de artistas visibles sin aplicar `ON_YOUR_SERVER`: comportamiento
   de M7 que convive con D-150. El criterio de «se puede añadir a playlist»
   reutiliza ese fragmento, así que si se endurece, el añadido le sigue.
7. Quitar un ítem que ya no está y mover al mismo índice no suben la
   revisión (no son mutaciones); `PATCH` con el mismo nombre sí. Aceptado.
8. **Para M24 (merge):** `is_track_addable_by_user` rechaza una pista
   fusionada, pero las filas de álbum, historial y playlist no filtran
   `merged_into_id`, así que una fila fusionada anunciaría `add_to_playlist`
   y daría 422. Hoy no ocurre (no hay merge); al construirlo, mover
   `album_track`, `playlist_item` y `listen` al destino o no anunciar la
   acción (re-revisión M9, nota A).
10. **Descarga en vivo fuera del álbum y la playlist.** Tras pulsar Download,
    las filas de **History** (y lo que se pinta desde él: Recently played,
    índices de Library) y las filas locales de **Search** no reciben el
    resultado ni se sondean (`HistoryController._entryFromResponse`,
    `_LocalTrackRow`); sólo álbum (M7) y playlist (prueba del owner de M9)
    lo hacen. Las de Search casi nunca están sin audio (son
    `ON_YOUR_SERVER`), las de History raras veces. Mismo arreglo que la
    playlist cuando haga falta.
12. **Avisos tardíos de otra sesión.** `dismiss()` cierra el toast visible al
    salir de la sesión, pero una operación asíncrona de la sesión anterior
    puede emitir uno nuevo después. Playlists y descargas lo cortan por
    generación o por usuario; biblioteca, cola, importación… no se han
    revisado. Arreglo sin ciclo de providers: una «época» en `ToastController`
    que `_clearUserScopedState` suba y que cada llamador capture antes de su
    `await` (re-auditoría M9).
13. **El sondeo de la playlist adopta la revisión bajo el editor.** En móvil
    el editor va encima de `PlaylistScreen`, que sigue sondeando si hay
    descargas vivas; un GET aplicado tras el Save de otro dispositivo adopta
    la revisión nueva, el Save del editor sale con ella y sobrescribe sin 409
    ni aviso. Arreglo: que el editor fije la revisión que vio al abrirse (o al
    último rellenado) como `If-Match` de su Save, en vez de la vigente del
    controlador; o pausar el sondeo con el editor encima.
14. **Duplicación en el cliente de M10** (revisión de datos, baja):
    `SavedAlbumsController` y `FollowedArtistsController` son iguales salvo el
    tipo (y el bucle de páginas se repite en `LikedSongsController.reload`);
    los tres controladores de vista y las tres clases `*ViewStore` de
    `token_store.dart` son iguales salvo el prefijo. Un almacén parametrizado
    por prefijo y un cargador de páginas genérico.
16. **Lectura `contains` vieja que crea un override** (re-revisión final M10,
    baja): el orden de lectura sólo se anota en claves con override, así que
    una relectura de página sin override no lo anota y un `refreshLiked`
    (`createMissing`) más viejo que llegue después puede crear un override
    desfasado hasta la siguiente lectura. Ventana estrecha. Arreglo: un
    `lastAdoptedOrder` por relación para `createMissing`.
17. `import_controller.dart` y `playback_controller.dart` tienen `_generation`
    sin `ref.onDispose`; con la invalidación de Riverpod 3 (no crea Notifier
    nuevo) conviene comprobar que un tick pendiente de A no toca el estado
    reconstruido para B (re-revisión final M10).
15. Desviación anotada: el vacío de Liked de escritorio lleva «Discover
    music» a Search; el de móvil, a Home (prototipo M L444). Revisable.
11. `alreadyInPool` deja la fila `available` sin `asset_id` y sin sondeo, así
    que no suena hasta reabrir (álbum y playlist por igual).
9. Los `assert` de las respuestas de escritura de `routes/playlists.py`
   desaparecen con `python -O` (saldría `ETag: "None"`); cambiarlos por un
   `raise` explícito. Con el store actual no se alcanza (nota B).

## 26. Restos de la revisión de externos en biblioteca (M10, 2026-10-17)

Hallazgos bajos de la revisión y la auditoría del diff `62a3194..b52c48e`, que no
bloquean y se dejan para el final:

1. **404 frente a 503 al guardar/seguir algo inexistente.** `fetch_artist` y
   `fetch_album` (`interfaces/http/external_search.py`) no distinguen «no existe»
   de «caído»; las rutas dan 503 `provider_unavailable` en los dos casos (decisión
   anotada en `m10-external-library.md` §7.13). Separar requiere un estado
   `NOT_FOUND` en el servicio de búsqueda externa.
2. **Llamada de más al guardar un álbum externo**: `fetch_album` pide además las
   versiones de audio, que el guardado no usa. Una lectura ligera la ahorraría.
3. **Consultas de más en la página externa de artista** (`_artist_user_state`):
   ~5 donde bastan 3.
4. **Dos referencias de YouTube Music para un artista** en una carrera entre la
   coincidencia confirmada y el relleno (`record_ref_for_artist`). El esquema lo
   admite (Topic/OAC/Vevo); bloquear la fila del artista lo evitaría.
5. **El relleno elige la grabación de `video_id` más bajo**; si es un videoclip, el
   artista no se rellena aunque tenga otra ATV.
6. **`is_artist_browse_id` se importa del adaptador concreto** desde
   `matching/service.py`; moverlo detrás de `providers/catalog.py`.
7. **`musicbrainz_lookup.channel_id` sin CHECK de longitud** (sí lo tiene
   `artist_provider_ref.external_id`). Pide una migración nueva.
8. **Sin tope global de cuota de YouTube Music** entre usuarios (anterior a M10);
   un token bucket global o una caché corta por `browse_id`.
9. **Sin tope de filas** de artistas seguidos/álbumes guardados externos por
   usuario.
10. **El relleno no espacia las llamadas**; en un catálogo grande puede agotar el
    límite compartido. Retardo y corte tras K `RateLimited` seguidos.
11. **La navegación de las tarjetas externas está escrita tres veces** (escritorio,
    índice móvil y hub). Un getter `route` en los modelos de lista.
12. **Rutas con `browseId` interpolado** (`app/routing/routes.dart`): codificar con
    `Uri.encodeComponent`.
13. **Contador optimista desfasado en uno** al dejar de seguir desde la página
    externa una identidad emparejada sin externos sueltos; lo corrige la relectura
    del resumen.
14. **Dejar de seguir desde la página externa** una identidad que sólo se sigue en
    el catálogo deja la tarjeta del catálogo hasta la próxima relectura.
15. **Apagado ruidoso del worker** si otro bucle del `gather` falla; un
    `TaskGroup` lo ordenaría.
16. **El tope de 1 MiB se mira tras descomprimir** cada trozo; pedir
    `Accept-Encoding: identity` o medir sobre `aiter_raw`.
17. **Volver a pulsar una pista ya materializada** cuyo canal quedó sin referencia
    (colaboración rechazada por la salvaguarda) gasta una llamada al proveedor
    cada vez; acotado por el limitador del clic.
18. **Huecos de AT-10**: no detecta comparaciones con la columna envuelta en una
    función (`lower(name_normalized) = :n`), `BETWEEN`, `~`, `IS NOT DISTINCT FROM`,
    `similarity(...)` ni f-strings. Nadie las escribe hoy.
19. **Un 5xx ligado a un solo canal** se reintenta cada 60 s sin fin (UNAVAILABLE
    no cuenta intentos, decisión deliberada). Tope de aplazamientos por fila si
    aparece en los registros.
20. **Si MusicBrainz rechazara todo con 401/403** (p. ej., bloqueando nuestro
    User-Agent), cuentan como UNUSABLE y la cola entera acabaría en la caché
    negativa de 30 días. Tratar 401/403/407 como UNAVAILABLE.
21. **La AT de dependencias sólo compara entradas de primer nivel**: un paquete que
    sólo llega por el grupo dev de forma transitiva (p. ej. `pluggy`) no se ve, y
    el mapeo distribución→módulo está escrito a mano. Construir el cierre de
    ejecución desde `uv.lock` y usar `importlib.metadata.packages_distributions()`.
22. **«errores del proveedor» del relleno cuenta llamadas, no artistas** (hasta 3
    por artista desde 858a936); separar o documentarlo en el texto de la orden.
23. **Las colaboraciones sólo acreditan al artista principal**: desde 03ffd05 el
    artista nuevo se nombra con el primer crédito del canal, y los demás
    (`artists[1..]` de `get_watch_playlist`) no se guardan en `track_artist`.
    Acreditarlos pide su propia pieza (identidad de cada coartista incluida).
24. **Posible prueba intermitente**: `test/widget/track_row_like_test.dart`, «punto de «en Liked» del móvil sin override manda user_state», falló una vez en una pasada completa el 2026-10-18 y no se reprodujo ni en la batería entera ni en cinco pasadas sueltas. Vigilarla.
25. **httpx registra cada petición a MusicBrainz a nivel INFO**, con la URL y el
    id del canal (público), una línea por petición: contradice la política de no
    poner identificadores en los registros y hace ruido a 1 petición/s. Subir el
    registrador `httpx` a WARNING en el worker.
26. **El cliente no lee `Retry-After`** del 429 de la consulta de filas; usa su
    propio retroceso, suficiente con el tope de 60/min.
27. **La cola manual no está separada de la lista de contexto** (ADR-0019 pedía
    dos listas, con la manual por delante): `QueueController` sigue con una sola
    lista y `playNext`/`addToQueue` insertan en ella. Lo añadido a mano sobrevive
    al quitar el aleatorio (hay prueba), pero la garantía completa pide el modelo
    de dos listas. Visto al arreglar el aleatorio de Liked (M10 v3, 2026-10-19).
    Consecuencias visibles hoy: lo puesto con «Play next» pierde la prioridad al
    activar o quitar el aleatorio (va barajado o al final).
28. **Un mismo id añadido dos veces a la cola** pierde la copia al quitar el
    aleatorio (`queue_controller.dart`, se restaura con un conjunto). Contar
    apariciones en vez de un `Set`.
29. **Una excepción que se repite en el sondeo de Liked** se reintenta y se
    informa sin fin (acotado a una vez cada 2 min) mientras la pantalla esté
    visible; cortar tras N excepciones seguidas o informar sólo la primera.
30. **Un 403 persistente en Liked** sigue sondeando cada 2 min mientras haya filas
    vivas; marcar las filas como paradas tras K 403 seguidos si se quiere.
31. **La rama «empieza por la pista pulsada» de `setQueue` con aleatorio** no tiene
    llamador en producción (sólo `playList`, sin `startIndex`); queda cubierta por
    pruebas para cuando las filas reproduzcan con contexto.

## 27. Restos del drenador de lotes (M14 F6b, 2026-10-20)

1. **Ritmo, freno por 429 y cursor en la base de datos, para varias réplicas de
   `api`.** Hoy viven en la memoria del proceso (`BulkDrainer._last_provider_call_at`,
   `_halted_until`, `_last_served_user_id`) y Melora despliega UNA réplica de
   `api` (`MeloraServer/docker-compose.yml`). La clave 9 solo impide dos drenadores
   a la vez; con varias réplicas, cada turno podría caer en un proceso distinto y
   cada uno empezaría sin el ritmo ni el freno del anterior. Compartirlos exige una
   tabla o fila de estado del drenador. Ver `m14-download-all.md` §3.4.
2. **El freno por 429 se reinicia con respuestas que no tocaron al proveedor**
   (`bulk_drainer.py`, `_note_provider_success` tras `request`): `already_open`,
   `INSUFFICIENT_METADATA` y el atajo de identidad ya confirmada no llaman al
   proveedor pero reinician `_consecutive_rate_limits`, así que el siguiente 429
   vuelve al enfriamiento base. `request` debería decir si llamó al proveedor.
   (Revisión y auditoría de F6a/F6b.)
3. **Un `needs_pick` que falla al admitirse ignora el backoff**: `list_needs_pick_items`
   no filtra por `next_attempt_at`, así que agota sus 5 intentos en 5 turnos
   seguidos. Acotado; añadir el filtro.
4. **Carrera reabrir/crear** cuesta un intento al usuario si una inserción concurrente
   choca con el índice de un lote activo; se corrige solo en el siguiente turno.
   Capturar esa violación en `reopen_finished_bulk` y devolver `False`.
5. **`mark_bulk_finished` exagera en su docstring** (bajo READ COMMITTED el
   `NOT EXISTS` no ve una fila confirmada mientras esperaba) y `create_bulk` ignora
   un `False` (acabaría en 503). Hoy inalcanzable salvo un job que vuelva de
   terminal a vivo; suavizar el docstring y tratar `False` como `JOINED`.
6. **Ventana de un fotograma al abrir un álbum** (cliente, `catalog_album_screen.dart`
   y `bulk_download_action.dart`): `requestedAlbumId` se fija en `loadAlbum`, que corre
   tras el primer fotograma; un refresco de lote que llegue justo entonces puede pintar
   el álbum anterior un instante. Comparar con `polledAlbumId` (síncrono y limpiado en
   `dispose`). Revisión de CF5.
7. **Falta una prueba** de la re-comprobación de usuario en `openDownloadRowPick`
   (cambiar de usuario con la hoja abierta ⇒ sin `refresh()`). Revisión de CF5.
8. **Sincronización por sondeo (Q1-QF4b), restos menores** que el canal SSE hará
   innecesarios: un parpadeo de un intervalo si una fila se materializa mientras está
   en vuelo la consulta de fin de lote; restos del lote que se quedan si fallan los 5
   reintentos (se curan en la siguiente consulta buena); el registro de cada fallo de
   escritura de progreso no está limitado; `has_own_active_job` vale `True` por defecto
   en `local_track_row`/`LocalTrackHit`/`TrackProjection` (todos los llamadores lo pasan
   hoy; mejor sin defecto); el usuario que pausa sigue viendo el progreso del job
   compartido. Revisiones y auditorías de Q1-QF4b, 2026-10-20.
9. **Reconciliación del álbum de YouTube Music al acabar un lote (QF5/QF5b), restos
   menores** que M19 sustituye entero (versión monótona y foto al reconectar):
   `_isPostEndReadOwed` puede quedarse puesto si la reconciliación se rinde sin filas
   vivas y contaminar un lote posterior en la misma página; la lectura debida puede
   aceptar una lectura previa en vuelo si ninguna lectura de la reconciliación llegó a
   empezar (controlador en pausa o sin servidor); un segundo fin de lote durante una
   reconciliación ya no reinicia los fallos. Revisión de QF5b, 2026-10-20.

## 28. Restos de la revisión y auditoría del versionado (M19, 2026-10-21)

1. **Un rol interno comprometido puede retener la clave 10** (auditoría H1).
   `pg_advisory_lock` es de `PUBLIC` y no hay `idle_in_transaction_session_timeout`
   ni `statement_timeout` en ningún rol, así que una sesión que tome la clave 10 y
   se quede quieta hace que todos los `COMMIT` de descargas aborten a los 5 s. Una
   migración no puede arreglarlo (`ALTER ROLE` exige `CREATEROLE`): va en
   `docker/postgres-init/01-init-roles.sh` para volúmenes nuevos y como `ALTER ROLE`
   manual documentado para los existentes, **después de medir** las transacciones
   más largas del worker y del drenador para no abortarlas. Límite aceptado en
   ADR-0027 (enmienda del 2026-10-21).
2. **La lista de estados terminales del ayudante de 0034 está escrita a mano**
   (`('available','failed','cancelled')`, revisión, menor 1) y repite
   `_TERMINAL_JOB_STATES` de 0016. Si una migración futura añade un terminal y no
   recrea la función, los solicitantes `paused` dejan de enterarse. Falta una prueba
   de arquitectura con `ast` como la de `_DISCARD_REASONS`.
3. **Reasignar el dueño de una fila sólo avisa al nuevo** (revisión menor 2,
   auditoría H4): `job_requester.user_id`, `bulk_download_item.bulk_id`,
   `match_resolution.requested_by_user_id`. Hoy ningún camino los cambia (0012 no
   deja a la app tocar el último; el `SET NULL` sólo ocurre al borrar al dueño). Si
   alguno empieza a hacerlo, el disparador debe subir también a `OLD`.
4. **Borrar la fila del contador de un usuario vivo le apaga el tiempo real para
   siempre** (auditoría, nota): sólo se recrea con un `INSERT` en `app_user`. La
   app tiene `DELETE` por `USER_SCOPED_TABLES`; mientras ese recorrido sólo corra al
   borrar la cuenta entera no pasa nada.
5. **El cliente no sirve las acciones Play / Play next / Add to queue que manda el
   servidor** (revisión R9-M1): `servedActionsFor` filtra con
   `_servedTrackActions = {download, cancelDownload}` (más like), así que una fila que pasa
   a disponible pierde Cancel pero no gana Play. Viene de antes de M19 (lo dice el comentario
   de `desktop_track_menu.dart:28`); el servidor sí sirve `play` y `add_to_queue`
   (`SERVED_ACTIONS` en `track_row.py`). Cambiarlo toca el contrato de la escritura optimista.
6. **El hero con «N cancelled» no se pinta en ninguna pantalla de detalle** (R9-M2):
   `HeroHeader` sólo lo usa su prueba, y `_StatusCard` no tiene chip de cancelled ni lo resta
   de «not available». El resumen del servidor ya llega con `cancelled`.
7. **RESUELTO (M19 S7a4): el reaper cierra el intento en la misma transaccion que reencola o marca fallido.** ~~El reaper de leases vencidos no cierra el `job_attempt` del worker muerto~~
   (`_reap_one_expired_lease`, hallado en S7a3): deja un intento con `ended_at IS NULL`.
   La proyección de progreso usa el intento abierto mayor, así que el nuevo gana; el residuo
   es que entre el claim y el insert del intento nuevo de un job reencolado por el reaper se
   puede servir el aviso del huérfano unos milisegundos. Cerrarlo en el reaper (con su
   `ended_at` y un resultado propio) lo quita.
8. **Autenticar el payload de `melora_progress`** (re-auditoría de S7a3, A8-H1 residual):
   `NOTIFY` no tiene control de privilegios, así que un rol con `CONNECT` puede congelar el
   progreso en vivo o mostrar un porcentaje o una fase inventados (siempre sobre jobs propios
   del usuario y fallando hacia lo persistido). Un HMAC con un secreto que sólo conozcan el
   worker y la API lo cierra; mientras tanto es riesgo aceptado (`docs/quality/m19-review.md`
   R8).
9. **Plazo de escritura en el stream SSE** (auditoría de S9d, A14-R1): una conexión que
   anuncia ventana TCP cero y no lee retiene su sitio del registro de streams hasta el apagado o
   la muerte del TCP (~15 min), no hasta el TTL. Opciones: abortar la respuesta N s después de
   la trama final, `TCP_USER_TIMEOUT` en el socket, o `send_timeout` en el proxy inverso (M26).
   **Cerrado en M26 (P13-P13e, P13-I):** cada `send` del stream tiene plazo de 30 s. Al vencer, se libera el sitio del
   registro, la suscripción al hub y sus tareas. Medido con uvicorn real y un cliente que no lee: registro y hub
   vuelven a 0. Lo que queda es el socket. La app devuelve sin completar la respuesta, Uvicorn cierra el
   transporte y, en cuanto el cliente drena lo pendiente, llega EOF (3/3, a 0.00-0.02 s; medido en Windows). Un
   cliente que **nunca** lee mantiene sólo el búfer del kernel y del transporte hasta que muere el TCP; esto es
   inferido, porque asyncio no cierra un transporte con datos pendientes, y no está medido. Eso lo corta el
   `send_timeout` del proxy inverso, y P19 debe decirlo.
10. **Decodificar las fotos grandes en un isolate** en el cliente (A9-L2, R14-M3): una foto de
    10 000 filas son ~4,6 MiB de JSON decodificados en el isolate principal.
11. **Sondeo por job de la descarga externa** (auditoría de C9d, A17-H2): con
    `ExternalDownloadPollRetry` el sondeo lento sigue sin tope, y `_pollsInFlight` no se vacía al
    cambiar la generación. Con el canal y el almacén mandando, el sondeo por job sólo cubre la
    fila sin autoridad: candidato a retirarse entero.
12. **El vídeo de origen en los jobs sueltos** (revisión R18-A1): una descarga suelta pedida desde
    la búsqueda deja una fila con `track_id` y sin `external_video_id` (sólo los items de lote lo
    llevan, `download_rows.py`), así que el cliente no la asocia a la fila externa y su «Try
    again» tiene que ir por search-result con `on_failed=retry`, que vuelve a llamar al proveedor
    y cuenta para el tope diario. Guardar el `video_id` de origen en el job o en `job_requester`
    (migración) y sacarlo en `_row_from_live_job`/`_row_from_failed_job` permitiría reintentar por
    `POST /me/downloads` sin proveedor.
13. **Reintentar un job `failed` compartido** (auditoría de S10, A19-I1; existe desde M13 en
    `POST /me/downloads`): `retry_failed_job` reencola el job de todos, así que vuelve a contar en
    la cuota de los demás solicitantes con fallo sin pasar por su `_enforce_quota`, y su fila pasa
    de `failed` a `queued` sin que hagan nada (delata que otro pidió la pista, roza D-34/D-83).
    Decidir en ADR-0005 §8: pasar a los demás a otro estado al reencolar, o crear un job nuevo.

## 29. Restos de la revisión final de M15 (cola, reparto y pausas, 2026-10-24)

Bajas e informativas de la revisión final (`docs/quality/m15-review.md`, «Revisión final de la
implementación») que no bloquean el paquete. Las que se arreglaron están en F1-F13.

1. **Helpers privados entre routers** (R3): `routes/own_pause.py` importa `_database_unavailable_response`,
   `_rate_limited_response` y `_request_id` de `routes/queue_rotation.py`; esos dos helpers existen en 17
   copias por 12 ficheros. Hacerlos públicos en `problem_json.py`.
2. **`recompute_effective_rank` tras `lock_job`** en la cancelación de un lote (R3): orden job →
   solicitudes, distinto del de ADR-0028 §2.5. Sin ciclo posible (la clave 5 serializa); anotarlo en §2.5
   o recalcular antes de bloquear los jobs.
3. **`read_instance_wait_state` replica condiciones de 0037** (R3): si cambia 0037 hay que cambiar las
   dos. Una prueba que compare las dos con el mismo estado, o sacar la derivación a una función SQL.
4. **El despertar del drenador es por proceso** (R3): con varios procesos `api`, un «Resume all»
   atendido en otro proceso cae al sondeo de 5 s. Hoy `api` es un solo proceso. Lo mismo vale para el
   limitador de 30/min (auditoría).
5. **Fusionar despertares del drenador** (auditoría): cada `resume` que escribe adelanta un turno global;
   acotado (≈15 turnos extra por minuto y usuario).
6. **`CHECK` parciales en `acquisition_scheduler`** (re-revisión): F12 cubre lo que paraba el planificador
   en silencio; faltan `start_interval_ms`, `brake_clean_to_recover`, `unavailable_streak_*`,
   `max_queue_wait_s` y `brake_recovery_interval_factor`.
7. **MusicBrainz dentro de su transacción** (F1, decisión): se subió el `idle_in_transaction` sólo para
   ese turno en vez de sacar la petición HTTP de la transacción, porque el cerrojo consultivo vive
   exactamente esa transacción. Sacarla obligaría a otro modo de serializar a los consumidores.
8. **Desvíos del reaper frente a ADR-0028 §2.4** (R2): selección sólo `state='downloading'`, `UPDATE`s sin
   condición de estado ni de `attempt_no`. Seguros hoy por `FOR UPDATE SKIP LOCKED`; si se añaden las
   condiciones, con un tope de vueltas por pasada (si no, un bucle sin fin).
9. **`_FINISH_JOB_ATTEMPT_SQL` sin `worker_id`** y la rama `rowcount==0` de `_finish_success` que
   confirma (R2): inalcanzables hoy porque el informe en la misma transacción ya ata por `worker_id`.
10. **`_reaper_loop` y `_heartbeat_loop` sólo capturan `SQLAlchemyError`** (R2): otro error mata la tarea
    en silencio.
11. **`stop_grace_period`** del worker en compose (R2): Docker manda SIGKILL a los 10 s y `run_forever`
    espera hasta 600 s a los slots.
12. **Duplicación `_claim_and_process` / `_wait_after_empty_claim`** (R2).
13. **Clasificador de yt-dlp** (R2): las líneas `ERROR:` sin id o de otros extractores siguen contando
    (decisión medida: el 403 real no lleva prefijo); falta `:` en el patrón `HTTP Error NNN`.
14. **Cliente** (R4): duplicación de ~30 líneas entre `pause_all.dart` y `queue_rotation.dart`; la clave
    `rotate:` no alimenta `watchDownloadRowBusy` (sin estado ocupado al rotar); `PauseAllButton` de
    escritorio sin foco ni teclado ni `Semantics`; en móvil `#n` va en la columna final y no delante del
    texto de espera; ruido de formato en `detail_scaffold.dart`, `detail_desktop.dart`, `app_strings.dart`
    y `server_catalog_controller.dart`.
15. **Rendimiento de `ix_job_requester_head`** (R1): la selección ordena por
    `COALESCE(loose_requested_at, requested_at)` y el índice termina en `requested_at`; medir con
    `EXPLAIN` cuando haya volumen.
16. **Riesgo aceptado D3-A-R** (R2, auditoría): un vídeo que siempre da 403 más «Try again» deja que un
    usuario mantenga frenada la instancia. Mitigación posible: contar la señal `rate_limited` una vez por
    job y ventana.
17. **Doble cancelación tras `kill()`** (re-revisión de F14): una segunda cancelación durante el
    `await process.wait()` que sigue al `kill()` de yt-dlp (`youtube_music_audio.py:542-556`) o de ffprobe
    (`publication.py`) corta la espera; puede quedar un zombi o un parcial ya sin escritor. Sólo con un
    apagado impaciente. Arreglo: `asyncio.shield` sobre ese `wait()`. El comentario de `worker.py` que dice
    «el subproceso ya está muerto» debería citar esa dependencia.
18. **Apagado durante `publish_audio`** (re-auditoría de F14, hipótesis): si el apagado cancela el slot
    mientras `to_thread` copia o renombra, el `finally` purga el temporal con el hilo aún vivo. No escribe
    fuera de `tmp_jobs_root` ni deja una fila sin fichero; como mucho, el residuo ya aceptado en F13
    (fichero en el layout final sin fila). Cerrarlo sería esperar al hilo antes de purgar.
19. **ffprobe: 60 s por invocación, hasta tres** (re-auditoría de F14): `probe_audio` llama tres veces,
    así que un ffprobe colgado retiene el slot hasta unos 180 s. Acotado y clasificado como `VALIDATION`;
    un plazo global para `probe_audio` lo dejaría en 60.
20. **Feedback de la app (re-revisión y re-auditoría de V3, 2026-10-25), bajas aceptadas:**
    - `pause_all_optimism.dart` no relee `state` después del `await` de `refreshUnlessReading`: un cambio
      de usuario justo en esa ventana puede dar un «request failed» de más en la sesión siguiente. Sin
      datos cruzados. Arreglo: leer `state` también tras el `await`.
    - «No entró ninguna lectura» cuenta como fallo: si la app pasa a segundo plano justo tras la acción,
      a los dos plazos sale «request failed» aunque la acción salió bien. Arreglo: no avisar si no se
      llegó a intentar leer (`readsStarted`).
    - `rotation_slide.dart` también anima al soltarse la última capa (suelta normal, instantánea, cambio
      de usuario); su cabecera aún dice que eso es instantáneo. Cosmético. `armToken` debería llamarse
      `armSerial` e `int`.
    - Faltan dos pruebas: un reintento con lectura admitida suelta sin aviso; soltar con el mismo orden
      no anima.
21. **Rotar desde listas (revisión de W1, 2026-10-25), bajas aceptadas:**
    - En búsqueda, historial, biblioteca e inicio (listas sin la superposición de descargas) tocar una
      pista en cola **sí** la sube, pero la hoja y el menú sólo ofrecen «Move up in queue» si la página
      ya lo traía. Arreglo: que esas listas usen `watchDownloadOverlay` (una sola fuente).
    - `_rotateFromList` cae a `list.activeBulkId` también cuando la fila del almacén existe pero no es
      rotable (el docstring dice «sólo sin fila»); hoy casi inalcanzable y el servidor responde 409.
    - Clave `inFlight` de una diferida distinta entre la lista y Downloads (doble toque cruzado sin
      deduplicar; inofensivo). Unificar `rotateListItemByStoreRow` y `rotateDownloadRow`.
    - `rotatableStoreRowOf` no mira `availability == queued` y el overlay sí.
    - Pruebas que faltan: la fila del almacén gana a `activeBulkId`, sin permiso no hay acción, y el
      respaldo sin fila del almacén.
22. **Rotar una «Matching…» (revisión y auditoría de D-243, X8/X9, 2026-10-25), bajas aceptadas:**
    - `test_rate_limited_on_the_artist_credit_call_is_503_provider_unavailable` discrimina por accidente:
      sin el `raise`, el clic llega a `engine.begin()` del motor falso y revienta con `AttributeError`. Dar
      al falso un `begin()` que registre y afirmar que no se llamó, o afirmar el valor de Retry-After.
    - La capa optimista de «Pause all» (`_withOptimisticWait`) cambia `queueWait` y conserva
      `queuePosition`; si se solapa con una rotación, `_renumberQueue` le reparte número a una fila pausada
      y las visibles pueden mostrar huecos (#1, #3) hasta la siguiente respuesta del servidor. Arreglo:
      limpiar `queuePosition` al pausar en la capa optimista.
    - `external_video_id` del cuerpo de rotate acepta `{1,64}`; el resto del código fija `{11}`. Inocuo
      (sólo se compara con filas guardadas).
    - Desde X6b, un 429 en el crédito de artista durante un clic de búsqueda da 503 con Retry-After en
      vez de crear el artista sin canal: decidido, igual que un 429 en `get_song_details`.
23. **El vid en la fila del job (X10-X14, 2026-10-25), bajas aceptadas.** Arreglan el parpadeo de 2-4 s
    «Not on your server» + Download al identificarse cada pista de un álbum externo (visto en el emulador).
    Quedan sin cubrir, raros:
    - **Colisión:** `_finish_colliding_item` admite la pista sin darle `track_id` al item, así que su vid
      no se siembra y esa fila externa todavía puede parpadear.
    - **Un item `failed` listado gana a la siembra:** sus vids se registran con `setdefault` antes que
      `video_ids_by_track`, así que con un `failed` y un `active` de lotes distintos para la misma pista
      gana el vid del fallido y la fila del `active` parpadea (X14 lo midió).
    - **Dos `active` de lotes distintos** para la misma clave: gana el más nuevo.
    - `list_own_failed_jobs` no tiene cota temporal; con decenas de miles de fallos el `IN :track_ids`
      expandido rozaría el límite de parámetros de asyncpg (auditoría, sólo afecta a ese usuario). Pasar
      un único array (`= ANY(:ids)`) o acotar los fallidos.
    - La prueba del delta de tiempo real (que el upsert lleve el vid) no se escribió; X14 compara los
      cuerpos de fila de REST y de `read_user`.
24. **El sondeo de respaldo de Descargas (pedido por el owner, 2026-10-25).** En el log del servidor se
    ve `GET /me/downloads` cada 30 s aunque no haya nada descargándose: es el respaldo de M19
    (`MeloraClient/lib/state/sync_fallback_policy.dart`, `kFallbackIntervalChannelOpen`), que corre con el
    canal en tiempo real abierto mientras el contador de Descargas se ve, es decir, casi siempre. Salen
    **dos series** desfasadas 10 s, que parecen ser el contador (`ServerDownloadsSummaryController`) y las
    filas (`ServerDownloadsController`, que no se libera al salir de Descargas porque las páginas de
    álbum usan su almacén). Deducido del código y de los tiempos del log, no confirmado: el log oculta la
    consulta. Coste hoy despreciable (~240 lecturas por hora por app abierta, sin YouTube ni escrituras),
    pero es carga constante que crece con los usuarios conectados. Dos cambios baratos:
    - **Una sola lectura:** sacar el contador de las filas, o pedir las dos cosas en la misma consulta,
      para que sea la mitad de tráfico.
    - **Espaciar el respaldo** (por ejemplo 60–120 s) mientras el canal en tiempo real está abierto y sano;
      los avisos al instante los da el canal, el sondeo sólo cubre un aviso perdido.
    Antes de elegir la cadencia, mirar cómo lo hacen Spotify y otras apps (regla
    `look-at-spotify-first.md`): lo de «canal más relectura de respaldo» lo dije de memoria.
25. **Aislar la decodificación de imágenes (M27 [DA-7], riesgo aceptado por el owner en D-248).**
    - **Situación:** M27 decodifica carátulas en el proceso de la API, en hilos acotados. Un fallo de
      memoria en libwebp/libjpeg/libpng alcanzaría la clave HMAC de los tickets y las credenciales de la
      base de datos.
    - **Arreglo:** un proceso `spawn` con una función en un módulo hoja que no importe ajustes ni motor, el
      entorno limpio (sin las variables con credenciales) y un `RLIMIT_AS` (sólo Linux), o un contenedor
      aparte sin secretos.
    - **Cuándo revisarlo:** los disparadores escritos en la especificación de M27, como aceptar imágenes
      de otra fuente que no sea la CDN de Google, o portadas subidas por el usuario.

## 30. Restos de las revisiones y auditorías de M27 (carátulas, 2026-10-26)

Bajas e informativas que no bloquean el paquete. Las arregladas están en F1–F8 (servidor) y CF1–CF16
(cliente). Los informes están en `docs/quality/m27-*.md`.

**Servidor**

1. **`make_room` mide sin los bytes de quien llama** (`m27-rereview3-server.md`). En un caso de borde, quien
   esperó el candado no desaloja otra vez y su derivado se sirve sin guardar. Arreglo: `make_room(needed_bytes)`.
   A la prueba del candado le falta el caso «sigue lleno, segunda pasada».
2. **El candado de `make_room` no tiene plazo** (H-5, `m27-reaudit3-server.md`). Con la base lenta se
   acumulan esperas, y la ingesta puede superar su lease (sólo duplica trabajo). Arreglo: si el candado
   está ocupado, los derivados se sirven sin guardar; la ingesta espera con un plazo acotado.
3. **Varias fuentes frente al lease.** `_download` recorre todas las `source_urls` con 30 s cada una: con
   dos fuentes se alcanzan los 60 s del lease aunque el retraso de desarrollo sea 0.
4. **La autocuración no tiene freno** (H5, `m27-rereview-server.md`). Si falta el original de forma
   sistemática (p. ej. api y worker con volúmenes distintos), cada vista vuelve a descargar. Contar las
   autocuraciones y pasar a `unavailable` al superar un umbral, o al menos una métrica.
5. **El pool de `ImageCpu` no se cierra** (H6). Arreglo: `aclose()` con `shutdown(wait=False,
   cancel_futures=True)` en el lifespan.
6. Las bajas restantes de la primera revisión del servidor (`m27-review.md`: R-L1/L2/L3, L7 y la
   duplicación R-D1) siguen anotadas allí.

**Cliente**

7. **Reentrada del cierre de sesión.** `onSessionEnded` puede empezar un segundo cierre dentro de la
   ventana, porque `state.tokens` sigue puesto. Si B entra antes de que acabe, ese cierre le echaría y
   borraría su token. La ventana es de milisegundos (`m27-reaudit6-client.md`).
8. **Un refresco que termina después de cerrar sesión** (H3-b, `m27-reaudit4-client.md`).
   `onTokensRefreshed` no tiene guarda de sesión, así que vuelve a poner en memoria el token de acceso y
   el de refresco de A, y una petición encolada sale como A. La revocación del servidor probablemente lo
   neutraliza. Arreglo: una generación de sesión que `signOut` y `onSessionEnded` suban. Es del ciclo de
   autenticación, no de M27.
9. **Estado a medias si el reinicio lanza** (R7-1, `m27-rereview7-client.md`). El cliente queda
   `authenticated` como A con tokens en memoria tras cerrar sesión en el servidor. Asignar el estado
   `authRequired` en el `finally`, o proteger cada paso.
10. **Controladores invalidados que siguen «montados»** (R7-4). Una respuesta de A que sobreviva a todo el
    inicio de sesión de B puede fusionar tickets de A en el almacén de B. Está acotado: el ticket es de una
    sesión cerrada, así que da 401 y se renueva, y las carátulas son catálogo. Arreglo: extender la guarda
    de usuario o la época a esos sitios.
11. **La guarda de usuario no incluye el servidor** (N1, `m27-reaudit7-client.md`). Sólo importa con dos
    servidores clonados con el mismo UUID de usuario. Arreglo: comparar `(server.url, user.id)`.
12. **Peticiones de más en portadas que fallan** (`m27-reaudit3-client.md`). Desde CF7, una portada
    `available` sin bytes cuesta un 404 en cada remontaje, y un fallo genérico hasta 3. Arreglo: una
    retención negativa corta en `_holds`, o fusionar `unavailable` en el almacén.
13. **La prueba de N6 no discrimina** (B-4). Flutter ya descarta el fallo de la portada anterior al cambiar
    de imagen. La guarda `_coverEpoch` queda como seguro barato y sin prueba que la distinga.
14. **Endurecer la api (resto de la auditoría de F9).** Desde D-253 (F18) ya no hay `media-init` ni submontaje,
    así que H1, H2 y R1 de `m27-audit-f9.md` no aplican. Queda de H3, para la api: `cap_drop: [ALL]` y
    `no-new-privileges`. Al borrar la copia antigua `media/artwork` del volumen `media` (la dejó F18 sin tocar),
    hacerlo con el owner.
15. **Restos de D-251 (relleno al arrancar)**, en `m27-d251-review.md` y `m27-d251-audit.md`:
    - falta una prueba de la rama `musicbrainz_lookup` del filtro de artistas del barrido;
    - la regla del canal está escrita a mano en tres sitios: si cambia, derivar el barrido de
      `browse_ids_of_artists`;
    - **decisión de producto pendiente:** si la grabación de una canción es un vídeo, su álbum puede quedarse
      con la miniatura del vídeo, y una recopilación toma la carátula de la primera pista que se rellene;
    - el barrido y `lookup` usan predicados distintos para artistas, aunque siempre termina;
    - filas de usuarios distintos con el mismo `browse_id` cuestan una llamada cada una;
    - la pasada de álbumes es un único `UPDATE`: vigilar el bloqueo en catálogos grandes.
16. **Restos de D-252 (la carátula aparece sola)**, en `m27-d252-review.md` y `m27-d252-audit.md`:
    - **O1:** guardar y quitar una fila externa deja alias permanentes. Recolectar los alias huérfanos o
      limitar el ritmo de guardado;
    - **O2/R4:** el `LIMIT` de los alias va antes del filtro de interés. Pasar el conjunto con interés a la
      consulta;
    - **R5:** el lote más los alias puede llegar a 2×5000. Topar la suma;
    - **R6:** la pasada de álbumes hace una inserción y un NOTIFY por álbum en una sola transacción.
      Agrupar con `unnest`, y corregir la etiqueta «invalid» del desbordamiento;
    - **R9:** V y R ocupan dos entradas en la caché del cliente para la misma imagen.
18. **Portada de álbum con varias ATV sin imagen** (revisión de F27, R1). Si un álbum tiene dos o más pistas
    de audio oficial con grabación y **ninguna** consigue imagen del proveedor, el videoclip no rellena el álbum
    hasta el siguiente arranque (la pasada de álbumes no tiene guarda). D-255 se cumple; sólo es latencia.
    Arreglo, si molesta: persistir «sin imagen» por pista, o pasar a la guarda las pistas ya asentadas sin imagen.
17. **Residuos aceptados** (R6-4, R6-5):
    - una petición de bytes que ya estaba en la red al cerrar sesión termina con el Bearer de A (su
      escritura se descarta);
    - el `rename` puede cruzarse con el barrido final en una ventana mínima.

## 31. Restos de la corrección de álbumes guardados (D-257, 2026-10-27)

1. **`NOT_FOUND` no se dispara con YouTube Music real.** Medido en S0: un `MPREb_` inexistente devuelve
   `200` con un cuerpo que hace fallar `nav` con `KeyError`, y no un 404. S0 sólo cuenta como «no existe»
   un 404 explícito, así que un álbum retirado se queda como `UNAVAILABLE` para siempre: no se marca en
   gris (D-258) y la conversión de §6 no crea la copia mínima. Es seguro (nunca marca de más), pero deja
   sin efecto esa parte de D-258. Arreglo posible: reconocer en el cuerpo `200` la señal concreta de
   «no existe» (un `alerts`/mensaje de error del upstream), medida con red real y con prueba de contrato,
   sin aceptar cualquier `KeyError`. Spec: `saved-album-import.md` §1.3.
2. **Pista canónica duplicada al descargar una posición OMV** (riesgo R6 de la spec, aceptado al cerrar
   S2). Si el matching de una pista OMV de una copia acaba en un `video_id` ATV que ya tiene grabación de
   **otra** pista, `matching/service.py` captura `VideoIdTakenByOtherTrackError`, excluye el id y vuelve
   a decidir; no reutiliza la otra pista, así que quedan dos pistas canónicas hasta una fusión (M24). Con
   la sustitución ATV de `fetch_album` es raro. Spec: `saved-album-import.md` §1.3.
3. **Guardar en la biblioteca que falla no deja marca persistente** (encontrado en C3, anterior a D-257).
   El guardado optimista (canciones, álbumes, artistas, álbumes externos) se revierte con un aviso
   pasajero y nada más: incumple la regla 3 de `.claude/rules/ui-feedback.md` («un error deja marca
   persistente»). Tampoco se ha comprobado que el aviso se anuncie al lector de pantalla (regla 5). Es de
   todas las relaciones, no sólo de D-257. `MeloraClient/lib/state/library_saves_controller.dart`.
4. **Bajos de la revisión y la auditoría del código** (`docs/quality/saved-album-import-review-audit.md`):
   - **A-L4**: dos importaciones de álbumes distintos que crean dos ATV (o dos artistas) compartidas en orden inverso
     pueden interbloquearse (`40P01` ⇒ 503, reintentable). Arreglo: ordenar las altas de pista por `video_id`.
   - **A-L6**: `ALBUM_IMPORT_PROVIDER` duplica `PROVIDER`; `_SELECT_IMPORTED_ALBUM_SQL` duplica
     `_SELECT_PROVIDER_REF_SQL`; el CRC32 de la clave 11 repite el de las claves 5 y 7.
   - **A-L7**: el PUT puede devolver 403 a quien tiene `library.manage.own` sin `downloads.request` (decidido en §2);
     el cliente lo muestra como error genérico.
   - **A-L8**: `_is_http_not_found` depende del texto «Server returned HTTP 404» de ytmusicapi; un cambio de versión lo
     vuelve `UNAVAILABLE` sin aviso (dirección segura).
   - **B-L1**: posición sin `provider_video_id` ⇒ clave `"None"` en `count_cancelled` y `video_id: null` en una fila
     del catálogo.
   - **B-L2**: la página desde la copia no deduplica una `track_id` repetida (la viva sí, el lote también).
   - **B-L3/B-L4, C-L7**: `# type: ignore` en `_copy_rows`, orden de imports en `external_pages.py`, `app.py` y
     `album_refresh_plan.py`; `album_refresh.py` vive en `interfaces/http` sin ser HTTP (moverlo si llega S7).
   - **C-L1**: un `NewEntry` duplicado deja hueco en `track_no` y cuenta en `added`.
   - **C-L2**: la conversión puede devolver un guardado que el usuario quitó durante el arranque (borrar primero con
     `RETURNING` y guardar sólo si había fila).
   - **C-L4**: `needs_refresh` compara `fetched_at` de la base con el reloj de Python.
   - **C-L5**: `assert` en código de producción (`album_refresh_apply.py:183`, `saved_album_conversion.py:241`).
   - **C-L6**: faltan comentarios en `docker-compose.yml` para `MELORA_ALBUM_REFRESH_*`.
   - **C-L8**: la carátula registrada antes de perder la carrera queda huérfana (la recoge el janitor).
   - **D-L1**: `rowAfterDownload`, `applyDownloadResult` y `applyCancelResult` reconstruyen sin `isUpstreamUnavailable`
     (sin efecto hoy).
   - **D-L2**: en escritorio, el chip de «No longer available» tapa la barra de progreso de una descarga en curso.
   - **D-L3 a D-L5**: cast inseguro en `libraryAlbumRoute`, registro sobrante en `_albumTile`, enrutado duplicado en el
     hub.
   - **D-L6**: `mergeLibraryAlbums` no mira los `savedAlbumOverrides` (sólo durante la transición).
   - **Fuera del diff**: búsqueda, la sección «on your server» del artista y Recently played abren la página del
     catálogo de un álbum que es copia (sin marcas).
5. **Bajos de la segunda pasada** (revisión y auditoría de `5d43dee..a281b48`, 2026-10-27):
   - **C-L2 ampliado por A-L5**: `_save_keeping_legacy_date` lee, inserta y borra; con `DELETE … RETURNING` primero
     sería atómico y cerraría también la carrera con la conversión.
   - **F2**: una fila sin `provider_video_id` nunca lo recibe (F4 quitó ese `UPDATE`), así que cada refresco la
     vuelve a ver nueva, la omite y audita `duplicates_skipped=1`. Hoy ninguna copia tiene filas así: la importación
     siempre lo pone.
   - **F1**: falso 429 si otro usuario crea la copia entre la búsqueda y la precomprobación; reintentar lo arregla.
     La precomprobación sin bloqueo deja que N peticiones simultáneas en el tope gasten N lecturas del proveedor
     (sólo las acota el limitador de búsqueda). Las importaciones fallidas no cuentan para el tope.
   - **F3**: las claves de cancelación del lote usan `None` en vez de `"None"` para filas sin `video_id`; sin prueba.
   - **F2**: el comentario «leídas tras el `FOR UPDATE`» exagera: el cerrojo es de `album_provider_ref`.
   - **Cliente B1**: `copyWith(downloadProgress: …)` conserva un progreso viejo si el lookup trae `null`; mejor
     construir la fila desde el lookup. La prueba de la fila sin marca no distingue si el lookup se usó; falta una
     prueba de pantalla de «Download all» oculto con sólo retiradas.
   - **ML1**: el techo de lecturas por proceso es ahora el presupuesto del refresco más 30 de la conversión.
   - **Recently played (`f27822f`)**: si la copia desaparece entre dos lecturas la tarjeta se salta en vez de caer a
     `album`; faltan unitarias de la fusión con la escucha por la copia como más reciente, del salto y de la carátula.

## Dudosos, que el owner decida si son mejoras

- **AT-4 valida que una ruta declare capacidad, no que el valor sea una
  capacidad reconocida** (deuda nº 8 de M1). El texto de entonces decía que eso
  *«llega con la autenticación»*, y la autenticación ya llegó (M3, M5). **No he
  comprobado si se cerró al llegar**, así que no sé si es deuda viva o ya
  resuelta. Es una comprobación de media hora, no un análisis.
- **`src/melora/data/engine.py` sin estrenar** (deuda nº 6 de M1):
  `create_app_engine`, `create_session_factory` y `probe_connection`. El plan
  escrito era *«lo estrena el primer caso de uso con sesión de base de datos; si
  ese milestone no lo usa, se borra»*. Dudo porque la salida correcta puede ser
  **borrar código**, y eso no es una mejora en el sentido de esta lista.
- **`melora api` devuelve 1 para todo fallo de preparación** (deuda nº 5 de M1).
  ADR-0010 §3.3.5 pide un código por caso, pero lo dice para una tabla S4/S5 que
  **no existe**. Se decidió definirlo cuando llegue. Dudo porque arreglarlo
  antes de que exista la tabla es inventarse la tabla.

## Lo que NO está en esta lista a propósito

- **Encadenar la cola** ya está hecho (M18 revirtió D-125).
- **Que el Play grande del álbum suene** ya está hecho (M18).
- **Que las colas pinten las filas de las pistas del servidor** ya está hecho
  (M18, cuarta vuelta de pruebas del owner).
- **Pausar en el cambio de canción** ya está hecho (M18).
- **Los tooltips de escritorio y el árbol de accesibilidad roto de Windows** ya
  están resueltos (**D-123**, confirmado por el owner el 2026-10-13 con la
  prueba más dura de la jornada: cero líneas de `accessibility_bridge`). El
  intento que falló —envolver en `Semantics(container: true)`— se conserva
  documentado en `milestones.md` §M17 **para que nadie lo vuelva a probar**.
- **D-112** (pedir la duración que el estante del *Top result* no da) está
  **implementada** desde el 2026-10-07, aunque el acta de M12 la listara como
  pendiente.
- **D-96** (una sola sesión por dispositivo) y **D-97** (recordar la dirección
  del servidor) están **resueltas** desde el 2026-09-28, aunque el acta de M4
  las deje como «decisiones abiertas».
- **Los tres primeros hallazgos abiertos de las revisiones de M18** están
  cerrados, comprobado en el código el 2026-10-13: la prueba de integración ya
  siembra duraciones distintas, `load_playable_asset_ids` se llama hoy
  `load_playable_assets`, y el comentario de `audio_reference` ya no sobrevende
  la garantía. **Sólo sigue vivo el cuarto**, que está en el bloque 4.
- **La búsqueda** sigue siendo atrezo (**D-127**), y eso es alcance de su propio
  milestone, no una mejora.
- **Last.fm, el motor de descargas por lotes, el progreso pintado, el canal de
  eventos (M19) y la observabilidad de fase 9** son milestones de la hoja de
  ruta. Lo que las actas dicen de ellos —«los lotes son M14», «el progreso
  pintado es M16», «una fila fallida no tiene salida hasta M14»— es planificación
  con destino conocido, no deuda.
- **El análisis histórico de los milestones se queda donde está.** Las actas
  cuentan lo que pasó; esta lista sólo dice qué queda por hacer.

## 32. Restos de la vista única de álbum (D-262..D-264, 2026-10-28)

- Una relectura fallida de la página de álbum conserva la página vieja sin ninguna marca de «no se pudo
  actualizar» (L-1; ui-feedback §3 pide marca persistente). Hoy se comporta como Spotify sin conexión.
- Volver a un álbum vivo sin copia relee YouTube Music cada vez; se podría releer solo las filas vivas.
- El presupuesto global de refrescos de copias lo puede agotar un solo usuario (auditoría, anterior a esto).
- Sin prueba propia: `_readAlbumPage` no adopta `is_saved` si la sesión cambió durante la lectura.
- Las páginas de artista y de género también llevan datos por usuario y no comprueban `pageBelongsToOtherUser`:
  revisar si conservan el valor de otro usuario cuando una lectura lanza.
- Teórico: canónicas que alternan provocarían una redirección por pantalla nueva sin tope en el cliente.
- ~~La Biblioteca sigue pidiendo `GET /me/library/external-albums` (lista de guardados antiguos) cada vez que se
  abre, aunque tras la conversión siempre viene vacía. Retirarla junto con `saved_external_album` en la 0041.~~ Hecho (D-268, `344def8..d49f926`).

## 33. Restos de M16 (progreso de descargas, 2026-10-28)

- Prueba de que una foto idéntica no rearma la caducidad de 5 s, y de que `batchKeys` queda vacío al cambiar de usuario.
- Tope de tiempo (`asyncio.wait_for`) a la medida del disco: un disco colgado retiene un hilo por petición.
- «— · ETA —» aparece desde el inicio de una descarga con bytes conocidos y sin primera velocidad, no sólo tras 5 s
  sin avance; anotarlo en la spec o esperar a la primera lectura.
- La tarjeta de espacio libre redondea justo por debajo de 1 GB a «1000 MB».
- `batchKeys` no suelta la clave de una fila que sale por cambio de identidad (`external|vid` → pista).
- Sin prueba del cableado de los avisos en el shell de escritorio ni de `reduceMotion` (no hay animación).

## 34. Restos de M28 (mosaicos de playlist, 2026-10-28)

Informe: `docs/quality/m28-review-audit.md`.

1. **Relecturas agrupadas (M3a).** Añadir una pista a N playlists con el detalle cerrado hace N `reload()` de la lista,
   una por cola vaciada. Agruparlas en una sola si se nota.
2. **Error de una relectura de fondo (M3c).** Un `reload()` que el usuario no pidió y falla pone `state.error`; hoy no se
   pinta con la lista cargada, pero una pantalla futura que lo pinte mostraría un error espurio.
3. **Fundido 0 ⇒ N en la tarjeta de Home (N3).** `PlaylistCard` rejilla inserta el `PlaylistCover` sólo con teselas, así
   que la primera aparición del mosaico no funde con el degradado.
4. **`resolveArtworkUrl` con plantilla malformada (H1, anterior a M28).** `Uri.resolve` sin protección: usar
   `Uri.tryParse` y devolver `null`, con prueba.
5. **Carátulas de playlist a `null` si falla su carga (A-N2, N2).** Hoy `GET /me/playlists` responde 503 (política de
   M27) y `PATCH` responde `[]`. Si se quiere degradar a «sin portada» en vez de error, es una decisión de toda la
   familia de rutas con carátula, no sólo de playlists.

## 35. Restos de M20 (importar de Spotify, 2026-10-29)

Informe: `docs/quality/m20-review-audit.md` (tres rondas).

1. **Plazo total de la lectura de Spotify en `/preview`, `/album` y `/track`** (re-revisión final, menor 1): con 429
   repetidos los reintentos del proveedor pasan los plazos del cliente (CF8); el usuario ve un error de red aunque el
   servidor acabe bien. Reintentar es seguro.
2. **`_may_request_downloads` duplicado** entre `matching/service.py` (SF6) y `acquisition/bulk_drainer.py`, con
   `PermissionStore` construido por llamada y leído en otra conexión con la transacción abierta: una función común
   que lea por la misma conexión.
3. **Prueba de integración del permiso revocado** en `resolve_queued` (SF6 sólo tiene unitaria con *monkeypatch*).
4. **Agrupar relecturas** de N playlists cerradas tras una ráfaga de escrituras (cliente, C-M3a de M28/M20).
5. **Tope global de vistas previas hacia Spotify** (misma IP para todos; auditoría A-B3).
6. **Estado `unknown` sondea sin fin** si el servidor añade un estado terminal nuevo (C2-N2).
7. **`/track` lee el embed antes de mirar el pick propio** (gasta una lectura de Spotify; S2-N7).
8. **Interrupción de `reading` por `created_at`**, no por el inicio real de la lectura (S2-N5).
9. **Plaza del tope diario si se cancela `resolve_queued` a mitad** (auditoría H3).
10. Menores de servidor de la primera ronda: nombre de constante invertido, métricas de lectura, log si
    `insert_bulk` devuelve `None`, carátulas huérfanas (S-N6..N9).
11. **[Descartado por el owner, 2026-10-29: se queda como está]** ~~Mensaje para enlaces de Spotify de tipo no soportado~~: un enlace de episodio
    (`open.spotify.com/episode/…`) sale como «That does not look like a Spotify link», que no es cierto: es de Spotify
    pero no se importa. Distinguir «no es de Spotify» de «este tipo (episodio, podcast, artista) no se puede
    importar».
12. **`_classify` decide por `uri` antes que por `__typename`** (pruebas de F0): un ítem con `__typename` raro y `uri`
    de pista se trata como pista. Inofensivo hoy; valorar exigir las dos señales.

## 36. Restos de M21 (vincular Last.fm, 2026-10-29)

- **Doble toque en las hojas modales.** `closeMeloraSheet` hace `Navigator.of(context, rootNavigator: true).pop()`; dos
  toques rápidos antes de que la hoja se desmonte cierran también la ruta de debajo. Afecta a «Manage apps» y
  «Disconnect» de la tarjeta de Last.fm (`lastfm_screen.dart`) y probablemente a otras hojas. Proteger con
  `ModalRoute.of(sheetContext)?.isCurrent` o cerrar con el contexto del `builder` de la hoja.
- **SQL del filtro de dueño replicado en la prueba.** `read_account_links` está anidada en `realtime/lifecycle.py` y
  `test_lastfm_t4.py` copia su SQL; sacarla a una función importable para que la prueba use la de producción.
- **Señal de «escuchando» en `RealtimeListener`.** Las pruebas esperan 1 s a que el `LISTEN` esté puesto.
- **Apagar los `LastFmLinkService` de las pruebas.** `test_lastfm_callback.py`, `test_lastfm_link_poll.py`,
  `test_lastfm_t4.py` y la propiedad `_World.service` de `test_lastfm_link.py` (que crea uno por acceso) no llaman a
  `shutdown()`: quedan hilos ociosos hasta el final de la batería.

## 37. Importar playlists de YouTube Music y YouTube (pedida por el owner, 2026-10-30)

Añadir la importación de listas de **YouTube Music** y de **YouTube** por enlace, como la de Spotify de M20
(`docs/specifications/m20-spotify-import.md`, ADR-0032). Está sin investigar ni especificar. Lo que habrá que aclarar:
qué enlaces se aceptan (playlist, álbum, «Mix», lista de reproducción de YouTube con vídeos que no son música), cómo se
identifica cada pista y qué parte del flujo de M20 se reutiliza.

## 38. Restos de D-290 y D-294 (Last.fm, 2026-10-30)

- **Retirar `cb` y la página de *callback*.** Last.fm no redirige en el flujo de escritorio (D-290), así que
  `lastfm_client.py::authorize_url`, `routes/lastfm_callback.py` y su límite son código inerte y un punto público de más.
  Confirmar antes con la medición M15 de `docs/research/lastfm-official/guia-implementacion-m22.md` si la URL llevaba `cb`.
- **Interruptor para pausar el scrobbling sin desvincular** (D-293.14): sin diseño ni necesidad probada.
- **Contradicciones que dejan las enmiendas de ADR-0034 en los documentos de Last.fm** (diseño a futuro, sin efecto en
  M22): `lastfm.md` §11.3 (reserva del 20 %, P0/P1, equidad DRR, «el usuario espera respuesta» en love); `subscriber` como
  persistido en §2.1 paso 8 y dos filas más; sondeo de 30 s en `0012:129` y `0033:202` frente a D-290; «ordenada por fecha
  de amado» en `0012` §5; `dropped_total{reason}` sin `rejected` ni `account_changed` en `0012` §4. Repasar en M23.

## 39. Milestone siguiente: «Sesión: endurecimiento» (D-298)

Hallazgos abiertos de la auditoría de M22 (`docs/quality/m22-review-audit.md`), que no entran en M22:

- **F3 / M3:** B sin recordar deja la credencial de A; entrar por `connect` no aplica D-297; escritura a medias de token e
  información de reanudación.
- **F4:** `SecureTokenStore.clear()` se traga los errores: «olvidar» puede fallar sin saberse.
- **F7:** atar el Bearer al origen del servidor actual, en `onRequest`. Candidata: `listen_outbox.dart:250-253`.
- **`resume`:** la captura de la época va tras `connect`, que además no comprueba la suya: exige diseño propio, por ejemplo un
  contador de intentos. La rama 401 no comprueba la época tras borrar. Hoy no se alcanza desde la interfaz: exige cambiar de
  servidor durante la pantalla de arranque. Un camino nuevo a `resume` lo vuelve real, con la credencial de otro usuario en juego.
- **Orden de escritura y borrado:** «olvidar» confía en que el almacén nativo aplique en orden FIFO una escritura ya lanzada y
  un borrado. Sin verificar en Windows; las pruebas CF-9 y CF-10 no miran el almacén en ese caso.
- **Sesión huérfana:** un `LoginSuccess` descartado por `signIn` deja la sesión viva en el servidor. `_bestEffortLogout` no
  sirve: usaría el Bearer de `state.tokens`.
- **F8, B4:** `copyWith(tokens: null)` no borra: la misma familia que el `errorMessage` de `session_controller.dart:330`.
- **B2, B3, B5, B6:** `RefreshSessionEnded` casi muerta en cola; época tras estampar; aviso si `changeServer` lanza;
  `rememberDevice` durante el bootstrap de `resume`.
- **Por decidir:** tras `changeServer`, el `listen_outbox` y las claves de vista por usuario siguen en el aparato; y la sesión
  queda viva en el servidor si no había Bearer con el que cerrar.

También, de M22: tope de `pending` por usuario en `scrobble_outbox`.

## 40. Lo que queda de sesión tras M29

§39 se resolvió en M29 (`docs/quality/m29-review-audit.md`). Queda, con su motivo:

- **Texto, del owner:** «Sign out everywhere» con la sesión ya muerta no avisa de que otros aparatos pueden seguir dentro.
- **Cola sin servidor en la clave:** `melora.listen_outbox.<userId>`. Un servidor distinto con el mismo `id` recibiría esas escuchas. Exige
  un clon o un servidor hostil que conozca el UUID, y migrar la clave.
- **Sesión terminada y luego salir:** ya no se sabe de quién es la cola, así que no se borra. Queda bajo la clave de ese usuario hasta que vuelva.
- **Aviso de escuchas con la cola sin cargar:** cuenta 0 y borra sin aviso. Ventana corta.
- **Borrado durante un cierre en curso:** en `_revokeAll`, una escucha que se complete en esa ventana puede recrear la cola de ese usuario.
- **Sin comprobar la época tras esperar:** `_signOut`, `changeServer`, `revokeSession` y `_revokeAll` reinician tras su `await`. Exige
  completar otro login durante el borrado; expulsaría a B, sin cruzar datos.
- **`onSessionEnded` no avisa con `retained`,** y `RevokeSessionsFailure` no distingue un 401 de un fallo de red.
- **`artwork_end_to_end_test`:** inestable sin causa conocida. Si vuelve a fallar, guardar la salida completa.
- **Las pruebas de CF-18 no ven si se cancelan las escrituras:** comprueban que el cierre termina. Si alguien vuelve a leer con `ref` dentro del
  `try`, el `catch` se traga el error en debug y siguen en verde. Falta una prueba con una escritura en vuelo.
- **«Change server» con el servidor apagado:** durante unos 2 s se ve el perfil sin nombre ni filas de servidor antes de ir a la conexión.
  Medido en el emulador. Es una espera que parece un fallo (`ui-feedback.md`, punto 4).
- **Escritorio sin «Change server» con la sesión abierta:** sólo está en el login. En móvil está en Profile → Server.
- **Cerrar otra sesión no pide confirmación:** un toque en su fila la cierra al instante, medido en móvil. Sin mirar aún cómo lo hace Spotify.
- **«Users and access» dice `3 accounts · 1 invite pending`, y «Storage» y «Server download queue» también muestran cifras:** en la base hay 2
  cuentas, así que al menos la primera no es real. Las otras sin comprobar.
- **Sesiones abiertas en la base del owner:** 36 sin revocar de 184, ninguna con más de 30 días. Casi todas son de pruebas y caducarán solas.

## 41. Canción que no gusta dentro de un mix (D-303, 2026-10-30)

Fuera de M23: el mix sólo se reproduce, se descarga o se guarda. Spotify separa ocultar en esa lista, apartar 30 días y excluir la lista del
perfil de gustos (`docs/discovery/m23-spotify-mixes.md`). Exige guardar la señal por usuario y que el motor la respete.

## 43. Restos de M23a (señales, 2026-10-31)

- **Decidir antes de que M23b consuma el grafo:** una variante de un nombre que normaliza a la misma clave, con lectura `ok`, fija nombre y filas para todos mientras la clave no tenga otro `ok`; y `autocorrect` puede llevarla a otro artista. Sin exposición de datos, y hoy readiness sólo cuenta filas. Sin medir que Last.fm conteste `ok` a esas variantes. Para el `autocorrect`, adoptar `@attr.artist` sólo si normaliza a la clave de la semilla (toca DM-19).
- **Una mentira autoconsistente de Last.fm aún puede borrar loved:** un `total` pequeño que cuadre con lo devuelto es indistinguible de un `unlove` masivo real. Se recupera en el barrido siguiente, a 7 días. Cerrarlo pediría acotar el borrado frente a lo ya guardado, decisión de producto.
- **Barrido de loved que no cierra:** si la última página sólo trae filas descartadas, da `MALFORMED` y se reintenta esa página. 4 o más descartadas en una página cierran ahí en cada pasada. Sin pérdida de datos, y exigen filas realmente hostiles. Hasta 3 descartadas por página se aceptan, con daño acotado.
- **`_is_data_error` admite `TypeError` y `ValueError`:** un defecto al codificar un parámetro se registra como dato rechazado en vez de subir. Queda visible en `logger.error`.
- **PUT tardío del interruptor:** si el servidor aplica el PUT después de la relectura de conciliación, la app enseña el valor anterior con aviso hasta la siguiente apertura. Sin medir, y requiere agotar el plazo del cliente.

- **Turnos vacíos con un error temporal del grafo:** el aplazamiento vive en memoria, y `_CLAIM_TURN` sigue viendo trabajo. Medido con 3 usuarios aplazados: el sano recibe 1 de cada 4 turnos, con 5 s de espera por cada turno vacío, hasta que vence el aplazamiento (60 s el primero). No hay inanición. Importa con muchos usuarios, y se resuelve persistiendo el aplazamiento (migración) o excluyéndolo del reclamo.
- **Un solo worker:** dos turnos solapados del mismo usuario no corrompen datos, medido, pero gastan cuota y cuentan un fallo dos veces, y un barrido de loved se descarta. Antes de un segundo worker, retener el bloqueo o añadir una concesión. Lo mismo para las cubetas de ADR-0035.
- **Sin permiso, un turno sella `last_turn_at` sin haber leído:** el usuario pasa al final de la cola. Sin efecto con un usuario.
- **`personalization.status_changed` es efímero, no durable:** cumple ADR-0027, que retiró el historial de eventos; la tabla de ADR-0009 §8 quedó sin actualizar. **Medido:** si cae la escucha del servidor, y no el stream del cliente, un cambio perdido no se reavisa hasta la siguiente relectura, porque `on_reconnect` sólo reenvía descargas. Lo mismo les pasa a `account.link_changed` y `lastfm.scrobbling_changed`. En M23a no se ve, porque el texto no cambia entre estados. **Decidir en M23b,** donde sí aparecen mixes: un resync al reconectar, para todos esos canales.

## 42. Bug: una canción recién descargada no suena hasta volver a entrar en el disco (owner, 2026-10-30)

**Hacer después de M23.** Visto por el owner en Windows, sin investigar ni reproducir. Al dar a play a una canción justo después
de descargarla, no suena. Si sale del disco al menú del artista, vuelve a entrar y le da a esa canción, ya suena.

**Arreglado 2026-11-04 (`07f042bc`, `0e916beb`), aceptado por el owner (D-313).** Reproducido en el emulador: tras la descarga la
página del álbum no volvía a consultar sus filas, la fila se pintaba disponible por el almacén de descargas pero sin `assetId`, y tocarla
ponía la interfaz en reproducción sin pedir ticket de audio. Dos causas:
1. Nada escuchaba el fin de una descarga de search-result en `ExternalAlbumLiveRows`: ahora relee con `externalDownloadCompletionsProvider`.
2. La cabecera (`ListHeaderRefresh`) vigilaba la fila por `external|vid`, pero el servidor manda la fila de una pista materializada como
   `track|id|variante` con `external_video_id` nulo: ahora vigila con la misma sustitución que pinta. La prueba antigua lo tapaba porque
   simulaba la fila con `external|vid`, que no es la forma real.

Medido después en el emulador: tres descargas en «Back in Black» y «Who Made Who», relectura al terminar, ticket y audio al tocar.
Revisado y auditado (PASS). Restos, bajos y sin medir: si el servidor emite `track|id|v` antes de resolver la pista por `video_id`, el
lookup vuelve vacío y la cabecera queda como antes; el contador de completadas es global y relee álbumes ajenos a la descarga (una
consulta de base de datos de más, con antirrebote); el servidor podría mandar `external_video_id` en las filas de jobs de search-result,
que haría innecesaria la sustitución del cliente. El artista externo sólo relee con la foto del canal (decidido antes).

## 44. Fragilidades de aislamiento entre usuarios (auditoría, 2026-11-01)

Lo arreglado y la tabla de veredictos están en `docs/quality/cross-user-notifier-audit.md`. Quedan sin tocar, porque hoy no se
alcanzan, y hay que revisarlas **si se añade «cambiar de cuenta» sin cerrar sesión**: `signIn` no rechaza la fase `authenticated`,
varios controladores sólo reaccionan al salir de esa fase, y `desktop_history` depende de `_clearUserScopedState`.

**Hallado por la auditoría de seguridad de esos arreglos, anterior a ellos y sin arreglar:** `_signOut` y `changeServer`
(`session_controller.dart`) no comparan `_sessionEpoch` tras esperar el `logout`, a diferencia de `_revokeAll`. Si durante esos 2 s
un 401 echa a A y B entra, el `_signOut` de A borra la credencial de B y la saca en el cliente, con su sesión viva en el servidor.
Gravedad baja: exige que B complete el login en esa ventana, y no expone datos. Sin reproducir. Arreglo: capturar la época antes
del `logout`, como `_revokeAll`, y añadir la prueba que falta. La tabla de `cross-user-notifier-audit.md` no incluye estos dos
métodos, así que «las cuatro arregladas» no cierra la cuestión en `SessionController`.

Tampoco es defecto hoy, pero tiene la misma forma que la trampa: `DownloadRowActionsInFlight` sube la generación en `build`
(`download_row_support.dart:146`), y un `end()` se alcanza tras una espera. Es seguro porque `begin()` fuerza antes la reconstrucción.

## 45. Restos de M23b (generación de mixes, 2026-11-03)

Hallados en la revisión de M23b (`docs/quality/m23b-review-audit.md`) y dejados fuera a propósito:

- **R2-H5:** `matching/resolver.py` (M20) se traga `RateLimited` de YouTube Music. Para el turno de generación significa que
  la racha de fallos se reinicia y el turno sigue gastando fichas contra un proveedor que ya ha dicho que pare. No se tocó porque
  es código compartido con la ruta interactiva de importar; hay que arreglarlo allí con su propia prueba.
- **R2-H8:** una resolución recordada como `resolved` (R0) no sigue las fusiones de pistas del catálogo. DM-50 ya acepta que la
  siguiente regeneración lo corrija; si las fusiones se vuelven frecuentes, conviene seguir el alias al leer la memoria.
- **R2-H10:** el bucle de generación registra con `exc_info` sólo donde el mensaje no puede llevar nombres de pistas o usuarios;
  en el resto queda el tipo de la excepción. Es una decisión de privacidad del log, no un olvido: revisarla si cuesta depurar.
- **O3:** el tope de tiempo del turno se registra como `attempt_limit`, igual que agotar los diez intentos. Si el operador
  necesita distinguirlos, hace falta un resultado nuevo y, por tanto, una migración.
- **Slot de Daily huérfano:** si bajan los grupos y en ese turno ningún Daily es publicable, `remove_surplus_daily` no corre y el
  slot sobrante queda, vencido, aplazándose cada 24 h. No se ve como fallo (sigue siendo un Daily válido de la generación anterior),
  pero no se retira. Arreglo: retirar los slots que el plan ya no contiene aunque no haya nada publicable.
- **`_ENSURE_SYNC_ROWS` bloquea todas las filas `linked`** en cada reclamo de turno; con muchos usuarios, crear sólo las que falten.
- **Prueba inestable:** `test_events_stream.py::test_el_stream_nuevo_de_la_misma_sesion_desplaza_al_viejo_sin_503` falló una vez
  por `TimeoutError` de asyncio en la batería completa del 2026-11-03 (trozo 2, con carga) y pasó sola tres veces seguidas y en la
  batería anterior. Su plazo es ajustado para la máquina cargada; ampliarlo si se repite.
- **Tope por artista sólo en `append`:** desde `11434667` el publicador respeta el tope al crecer, pero el plan
  (`turn_logic.assemble_mix_tracks`) no sabe qué artistas ya están publicados. Lo que `append` rechaza ocupa sitio de las 25
  planificadas, y el mix puede quedarse por debajo de 25 hasta la regeneración aunque haya candidatas válidas detrás (M1). Y la
  cola puede resolver candidatas que luego no entran (M2). Remedio: aplicar el tope en la planificación contando lo publicado
  (`snapshot.published_tracks` ya trae la clave). Además, `publish_initial`/`publish_regeneration` confían en el tope de la
  selección, que cuenta por clave de Last.fm; si una resolución acaba en un `primary_artist_id` distinto («feat.», dos filas de
  `artist` con el mismo nombre normalizado), una publicación puede llevar 1-2 pistas de más de un artista. Sin medir.
- **`tag_demand` pide etiquetas para mixes llenos** (anterior a `d46a5138`): `tag_demand.py:34-39` usa `filled < TAG_FILL_UP_TO`, y
  en un mix lleno `filled` vale 0. Puede usar `MixProgress.full`. El comentario de `turn_logic.py` que cita `wants_tag_fill` está
  desfasado.
- **Un solo `now` por turno (L5):** `generation_turn` construye la cola con un `_clock()` y decide el final con otro, tras resolver
  hasta 4 min. Si el plazo de un mix lleno cae entre los dos en una regeneración, cola y DM-63 difieren en ese turno. Tomar `now`
  una vez y reutilizarlo.
- **Artistas con nombre de canal de YouTube («Iron Maiden - Topic»)** (hallado probando M23b en el emulador, 2026-11-03): la
  materialización compartida del catálogo (`catalog/search_result_materialization.py`, la misma que usa la búsqueda) da de alta
  el crédito tal como lo trae YouTube Music. Una resolución de Discovery creó el artista «Iron Maiden - Topic» con una pista, y
  sale así en el subtítulo de la tarjeta. No es de M23b: los mixes sólo lo destapan por volumen. Arreglo probable: quitar el
  sufijo « - Topic» al normalizar el crédito antes de casar o crear el artista, y fusionar el que ya existe.
- **Deep Cuts con pocas semillas se repite mucho de semana en semana:** con 16 semillas y tope 2 por artista hay 32 pistas
  posibles en total, así que tras la primera generación la rotación (DM-54) sólo puede traer de vuelta las mismas. No es un
  defecto, es el tamaño del pozo; decisión de producto si se quiere ampliar (más pistas por artista en Deep Cuts, o más rango).
- **R2 sin índice y repetido** (auditoría de `a5785821`, 2026-11-03): `exact_catalog_matches` cruza `track` por
  `(primary_artist_id, title_normalized)` y `track` sólo tiene índice en `id` y un trigrama de título (medido en `melora`). Desde
  `settle_plan` la consulta corre hasta 3 rondas, y `settle_plan` se llama hasta tres veces por usuario y turno (duraciones,
  etiquetas, turno). Con cientos de pistas no se nota; con decenas de miles, añadir el índice (migración) o reutilizar en el
  turno el `SettledPlan` ya calculado para la demanda.
- **`settle_plan` se para a las 3 rondas** (revisión M3, 2026-11-03): si las cadenas de reemplazos muertos pasan de tres capas,
  la última ronda deja muertas nuevas en el plan, que ocupan huecos y topes por artista. No cuelga nada (las de memoria y duración
  nula están en `decided`; las sin nombre, en `unnamed`, que también lo está), pero
  el mix puede salir algo corto. En la simulación con la cuenta del owner convergía en 2-3 rondas. Si se ve, iterar hasta
  converger leyendo sólo las claves nuevas de cada ronda (el universo es finito y `excluded` sólo crece).
- **Cualquier 404 de `/me/mixes/{id}` cuenta como «mix no existe»** (revisión de `f71aaf9f`): `mixes_repository.dart:281-284`
  no mira el `code` del cuerpo, y desde `f71aaf9f` un 404 al releer sustituye a un mix ya pintado. Un 404 que no venga de la API
  (proxy, despliegue a medias) borraría de la vista un mix que existe. Remedio: `notFound` sólo con `code == 'mix.not_found'`.

## 46. Guardas de la base de pruebas fuera del arnés de integración (auditoría de M22b, 2026-11-05)

- **A53:** la batería de concurrencia (`MeloraServer/tests/concurrency/conftest.py`, `concurrency_settings`) no usa la
  guarda A51 de `tests/integration/conftest.py`: sólo hace `assert test_db_name != "melora"` a mano, no compara con
  `MELORA_DB_NAME` ni comprueba `current_database()`, y sobrescribe `MELORA_DB_NAME`. Remedio: reutilizar
  `_refuse_production_database` y `_refuse_unexpected_database`.
- **A54:** los helpers que truncan (`tests/integration/seed_playback.py` `vaciar_catalogo`, `motor_propietario`)
  aceptan cualquier `Settings`; hoy todos sus usos vienen de las fixtures guardadas, pero una prueba futura con
  `load_settings()` borraría la base real. Remedio opcional: que comprueben ellos mismos `current_database()`.

## 47. Restos de la revisión y auditoría del cliente de M23c (2026-11-05)

1. **Ids sin codificar en otras rutas** (patrón de A-c1): `Routes.album`, `artist`, `playlistEdit`, `catalogArtist` y
   `externalArtist` interpolan ids del servidor o de YouTube Music sin `Uri.encodeComponent`. `playlist` y `mix` ya codifican
   (`f9e990b2`). Sólo afecta a navegación interna con un servidor hostil.
2. **Shell fijo a móvil** (patrón de R-c7): `detail_scaffold.dart` (530, 550, 864, 896, 1508), `album_screen.dart:41` y
   `artist_screen.dart:56` pasan `MeloraShell.mobile` fijo. Hoy no tiene efecto visible conocido.
3. **Guarda en vuelo de «Go to radio» como estado de módulo** (`_radiosInFlight`): una petición que nunca termine bloquearía
   esa radio hasta reiniciar la app. Los timeouts de red lo acotan.
4. **Menú «…» de cabecera en escritorio**: abre el diálogo centrado de `showMeloraSheet`, no un menú emergente junto al
   botón como en Spotify.
5. **Generación de sesión en `PlaylistsController`** (R-c14): `go_to_radio.dart` la usa como reloj de sesión. Si aparece un
   tercer consumidor, moverla a `SessionController`.
6. **`signIn` no comprueba que no haya ya sesión** (A-c6, `session_controller.dart:671`): hoy no es alcanzable, pero un
   `authenticated → authenticated` con otro usuario heredaría el estado del anterior. Guardia al entrar o subir la generación
   siempre al entrar en `authenticated`.
7. **Ids `.`, `..` y `new`** (A-c4): `encodeComponent` no los cambia; un servidor hostil podría desviar la navegación a `/` o a
   crear playlist. Validar que tengan forma de UUID, junto con el punto 1.
8. **Reintentos de radios cerradas sin material, sin tope diario** (A-sR1 de M23c): solo afecta a la disponibilidad y está
   acotado a 10/min. Si hiciera falta, contarlos en el tope o exigir un plazo mínimo desde `generated_at`.
9. **`RuntimeError("no converge")` en `radio_request.py`** (A-sR5) daría 500. Con el advisory lock 14 casi no se alcanza.
10. **El worker recalcula «regeneración pedida»** (R-sR2 de M23c) con el estado de ahora y no con el del momento de la petición.
    Una radio que se cierra vacía después de un segundo toque gasta turnos de más. Arreglo: persistir la decisión de la API.
11. **Cierre un turno tarde tras regenerar** (R-sR3): `done_radios_to_close` usa el `full` del snapshot anterior.
12. **Derivación CRC32 → int4 del advisory lock repetida cuatro veces** (R-sR6): unificarla en `data/advisory_lock.py`.
13. **Reapertura de una radio cerrada sin material** (R-sF1..R-sF4, A-sF1 de M23c), todo de severidad baja:
    - el cierre del worker puede pisar una reapertura posterior a su foto. Arreglo: que no cierre si `last_requested_at` es posterior;
    - marca `regeneration` cuando el llenado va por append. Valorar `filling` si la radio no ha vencido;
    - no mueve `next_due_at`, así que puede pasar de append a regenerar a mitad del llenado;
    - no hay tope de reaperturas;
    - hay que actualizar el comentario de `radio_request.py:74` y el docstring «regla única» de `radio_is_stale`, y ordenar los imports de `tests/unit/test_radio_request.py`.
14. **`catalog_artist_id` de artistas ocultos por D-150** (B1 de E1-E3): la búsqueda, la biblioteca externa y la página externa del artista lo emiten sin filtrar por visibilidad, y la radio acepta ese artista. Hay que decidir si se filtran las tres rutas a la vez.
15. **JSON incompleto en `go_to_radio_external_artist_test.dart`** (B2): añadir `on_your_server` y `user_state` para que tenga la forma real.

## 48. Restos de M24a-1a (diario de seguridad y contraseña propia, 2026-11-06)

1. **Requisito previo de M25, no opcional** (R-1, R-2 y R-3 de la re-auditoría de M24a-1a; detalle en
   `docs/quality/m24a-review-audit.md`). Antes de que exista el lector de reconciliación del diario, hace falta una
   migración que:
   - exija que `journal_generation` suba exactamente `+1`;
   - añada un disparador `BEFORE INSERT` en `security_journal_entry` que exija `generation = journal_generation` y
     `journaled_at IS NULL`;
   - permita en `UPDATE` sólo el paso de `journaled_at` de NULL a un valor.

   Sin eso, quien tenga el SQL de `melora_app` puede forjar líneas que `flush` anexa con una cadena válida.
2. **N3 residual, sólo en Windows de desarrollo:** al cancelar la espera del `flock` queda una ventana de microsegundos
   entre comprobar la bandera y `_try_acquire`. Arreglo: que el hilo trabaje sobre un `os.dup` propio.
3. **`checkpoint_ahead` se registra cada 60 s** mientras la cola no alcance al checkpoint. Bastaría con registrarlo una
   vez por proceso.
4. **Falta una prueba** que fije que `/me/password` usa `flush_and_checkpoint` y no `flush`.
5. **El código de la política de contraseña no distingue la causa** (L8/F7). Habría que añadir al `problem+json` un
   `reason_code` (`too_short`, `too_long`, `denylisted`, `contains_product_name`) para que el cliente diga cuál es. En el
   cliente sigue `ChangePasswordPolicyViolation.message`, que ya no se usa.
6. **Fallos de `/me/password` sin auditoría** (B1 de la auditoría): sólo dejan un log INFO. Valorar
   `users.password.change_failed`, sin valores.
7. **Estilo:** `_BUMP_GENERATION_SQL =text(` sin espacio (`writer.py`), el orden del import de `SQLAlchemyError` en
   `cli.py` y la longitud de línea de un docstring de `startup.py`.
8. **Un fallo al pedir las sesiones vacía la lista** (revisión de `07dbf863`, bajo y anterior a ese commit).
   `refreshActiveSessions` sustituye `activeSessions` por una lista vacía ante `SessionListFailure`, así que la pantalla de
   cuenta se queda sin ninguna sesión, ni siquiera la actual, y sin marca de error (ui-feedback, regla 3). Arreglo:
   conservar la lista anterior y marcar el error.
9. **El H4 de break-glass** (contador a 0) sólo se recorre con una base nueva. Lo cubren las pruebas unitarias del
   escritor, no la integración.

### 48b. Restos de M24a-1b (email, perfil y avatar, 2026-11-07)

Aplazados con decisión explícita del orquestador. Todos son bajos o informativos; la revisión y la auditoría finales
dieron PASS.

1. **JPEG CMYK/YCCK multiescaneo por debajo de 8 MP.** El búfer de coeficientes puede llegar a ~64 MiB por petición,
   frente a ~24–48 MiB en 3 componentes. Está acotado. Mejora posible: bajar el umbral cuando `Nf == 4`.
2. **iOS:** `getTemporaryDirectory()` es `Library/Caches`, pero `image_picker` escribe en `tmp/`, así que las copias
   no se borrarían. Hoy no hay objetivo iOS.
3. **Vista previa de capturas muy altas** (`user_avatar.dart`): solo se fija `cacheWidth`, y un PNG de 1080×20000
   decodifica unos 38 MB para una sola vista previa. Arreglo: elegir el lado según la proporción, o acotar el lado largo.
4. **Excepción de `avatar_picker.dart` en `secure_storage_confinement_test.dart`:** se salta también la lista
   `_otherPersistencePackages`. Arreglo: comprobarla quitando solo `path_provider`.
5. **La carpeta `<cache>/<uuid>/` queda vacía** tras borrar la copia del selector. Arreglo: borrar también la carpeta
   padre si es hija directa de la caché y está vacía.
6. **El avatar de un usuario desactivado se sigue sirviendo** a quien tiene `users.read`. Se decide con la ficha de
   M24a-2.
7. **`api` sin `mem_limit` en `docker-compose.yml`.** La presión de memoria del procesado de imágenes cae sobre el
   anfitrión.
8. **Banderas de subdivisión** (🏴 Inglaterra y Escocia, con caracteres de etiqueta Cf) rechazadas en el nombre
   visible. Es una decisión de producto que se puede revisar.
9. **Página «Edit profile» de M0** (revisión de `b82c4978`). Dos restos:
   - el reparto por shell para abrir «cambiar email» está copiado de `_AccountView`, y conviene extraerlo si aparece
     un tercer sitio;
   - la pastilla «Change» es un `GestureDetector` sin semántica de botón ni estado pulsado, y ya era así antes.
10. **«Private session» en «Your account».** El subtítulo es el del cliente («Hide what you play on this device for 6
    hours»); la maqueta 09 dice «Plays are not saved to your history». El texto actual describe lo que hace de verdad.

### 48c. Restos de M24a-2 (usuarios, 2026-11-07)

Aplazados con decisión explícita del orquestador; todos bajos o informativos.

1. **`auth.account_disabled` como oráculo de un token muerto.** Quien conserve un access o refresh token antiguo de
   su propia cuenta puede saber si hoy está desactivada. Para endurecerlo, devolverlo sólo si la revocación de la
   sesión fue `account_disabled` o mientras `session.expires_at` no haya pasado.
2. **Mensaje perdido.** Si caducan a la vez el access token y el refresh token de una cuenta desactivada, el cliente
   va al login con el texto genérico (`refresh_token_expired`) y no con «cuenta desactivada».
3. **`melora_account_events` no está autenticado** dentro de la base: cualquier rol con `CONNECT` puede hacer
   `NOTIFY`. En el servidor sólo provoca reconexiones del stream; el cliente verifica con `/me/bootstrap` antes de
   cerrar la sesión. Falta documentar en ADR-0039 §7 qué roles pueden avisar.
4. **El cierre por `permissions_changed` usa `session_invalid`**, que fuerza a rotar el refresh en cada dispositivo.
   Un motivo propio sería más limpio.
5. **Avisos perdidos durante una reconexión del listener:** el listener no cierra los streams al reconectar. Los
   cubre la revalidación de 30 s, que desde `f2bc60ed` también cierra el stream si el permiso de descargas difiere
   del que tenía al admitirse; la carrera de admisión la cerró `7f9f85fa`.
6. **Ficha de usuario (C2b).** Se desvía de la maqueta en tres cosas:
   - el chip de rol dice «Listener» y no «User»;
   - el botón «⋯» va en el hero y no en la cabecera, porque `SubPage` no tiene hueco a la derecha;
   - hay una línea extra con la última vez visto.
7. **Lista (C1).** Bajo el nombre va el nombre de usuario y no el email, porque la lista no expone emails; el
   «(you)» es propio.
8. **Avatares de la vista de auditoría:** siguen coloreándose por índice y no con `adminAvatarGradient`.
9. **Una petición de stream fallida desplaza el stream bueno de su misma sesión.** Desde `7f9f85fa` el `admit` va
   antes de leer los permisos, y `admit` marca `superseded` en el stream anterior de esa sesión al instante. Si la
   lectura da 503 o 403, la sesión se queda sin stream hasta que el cliente reintente. Sólo afecta a la propia
   sesión, y con la base caída ese stream caería igual en la siguiente revalidación. Remedio si molesta: registrar
   sin desplazar y desplazar sólo cuando la lectura vaya bien.
10. **Códigos de acción sin traducir en el audit log.** Las filas del sistema se ven como
    «The system · catalog.mix_candidate.created»: la vista sólo tiene frases para las acciones de cuentas. Visto en
    el emulador el 2026-11-07.
11. **Falta una prueba de que entrar en frío en «Users and access» hace exactamente un GET.** `ffb47f5e` lo corrige,
    pero la prueba de «cargando» deja pendientes todas las peticiones y pasa igual con una que con dos. Remedio: un
    contador con `expect(requests, 1)`.

### 48d. Restos de M24a-3 (invitaciones, 2026-11-07)

1. **Si falla la emisión de la sesión después del alta, la invitación queda gastada.** `register` crea la cuenta y
   consume la invitación en una transacción y emite la sesión en otra (`42b96961`). Si la segunda falla, la app recibe
   `503` y al reintentar ve `auth.invitation_invalid`. **Aceptado así** (decisión del orquestador): la cuenta existe y
   la persona entra con el login normal. Meter la sesión en la misma transacción obligaría a desmontar
   `LoginService._issue_session` para un caso que sólo aparece con la base cayéndose entre dos sentencias. Remedio si
   molesta: que la app, ante `503` tras registrar, ofrezca «Log in» con el usuario ya escrito.
2. **El cupo de `register` y de `/invite` vive en memoria del proceso `api`**, como el resto de limitadores: se
   reinicia con el contenedor y detrás del túnel es global (ADR-0039, riesgos; revisar con M26).
3. **`invitations.manage` no se puede retirar por la API todavía** (`REVOCABLE_PERMISSIONS` sólo lleva
   `downloads.request`). La revocación A4 por retirada del permiso (`a12cd0c2`) está escrita y probada contra el
   servicio, pero hoy no tiene camino desde la app.
4. **Cliente, pruebas de no persistencia (auditoría B-S2).** Ninguna prueba fija que tras registrarse o cerrar
   sesión el almacén sólo tenga las claves de sesión, sin el código ni la contraseña. Hoy no se guardan (comprobado
   leyendo), pero no hay regresión.
5. **Cliente, campos de contraseña de 04 sin `enableSuggestions: false` ni `autocorrect: false` explícitos**
   (re-auditoría). Dependen de `obscureText` y del comportamiento de cada plataforma.
6. **Cliente, controles inertes que parecen activos** (re-revisión): la flecha de la cabecera de «Invite user» con la
   creación en vuelo es `() {}`, como «Cancel» en escritorio. Revisar en una pasada de §3 si deben verse
   deshabilitados, también en la semántica.
7. **Cliente, «Try again» sin indicación de carga** en el detalle de invitación y en la lista de usuarios: Riverpod
   conserva el error anterior mientras recarga (§3, respuesta ≤ 100 ms).
8. **Cliente, sin prueba de la invalidación con la pantalla ya desmontada** (cerrar sesión durante la creación). El
   código es correcto según la fuente de riverpod 3.3.2.
9. **Cliente, enlace pegado sin esquema** (`host/invite/CODE`): la app no lo acepta y el servidor sí extrae el código.
   Decisión: así se queda; la app pide el enlace entero o el código.
10. **Servidor, `http` a `169.254.*` y `[::ffff:127.0.0.1]` se aceptan como base del enlace.** B5 dice «IP privada
    literal»; el código usa la definición de `ipaddress` (incluye link-local). No hay SSRF (el servidor nunca pide esa
    URL). Decidir si B5 quiere sólo RFC 1918 y escribirlo en ADR-0039 §4.
11. **Servidor, el worker tiene `SELECT` sobre toda `invitation`, `code_hash` incluido.** Por mínimo privilegio,
    un grant por columnas (como 0061) en las que usa la purga. Requiere migración nueva.
12. **Servidor, menores de la revisión:** `_revoke_lost_invitations` lee el actor dos veces en la misma transacción
    (`user_access_change.py`); `preview` daría 500 si el emisor se borrara entre el `SELECT` y `PermissionStore.load`
    (`UnknownUserError`; imposible hasta que exista el borrado de cuentas, M24a-5 — atenderlo allí).
13. **Servidor, `UsernameInvalid` con código canjeable no cuenta como fallo.** Es lo que pide la regla N2 y no cuesta
    Argon2; desde `4b7641a1` lo acota la regla de 5/min por IP.
14. **Servidor, `failed_attempts` cuenta también intentos en vuelo** (`4b7641a1`, `385e8168`). Al llegar al tope la
    invitación se revoca aunque queden reservas en curso, que acaban en `auth.invitation_invalid` (decisión del
    orquestador: sólo pasa con ≥ 10 intentos simultáneos con el mismo código). Una reserva huérfana (petición cortada,
    fallo de Argon2 o de la base, A4 que falla bajo bloqueo) se resuelve de forma perezosa en el siguiente intento;
    sin intento posterior la invitación sigue en «pendientes» hasta caducar. Remedio si molesta: llamar también a
    `_revoke_if_exhausted` en la rama `InvitationInvalid` tras `_redeem`, o que la lista trate `failed_attempts >= max`
    como no pendiente.
15. **Servidor, la autorrevocación no filtra `expires_at`** (`_AUTO_REVOKE_SQL`): una invitación ya caducada puede
    pasar a revocada con una auditoría `failed_attempts`, y la vista previa diría `revoked` en vez de `expired`. Las
    otras dos revocaciones sí filtran. Remedio: `AND expires_at > now()`.
16. **Servidor, cambio de código observable:** desde `385e8168` las cuatro salidas `InvitationInvalid` del canje bajo
    bloqueo gastan cupo de la IP y pueden responder `429` en vez de `400`, igual que un código no canjeable en la
    lectura.
17. **Cliente, `_hostOf` duplicado** (arreglo E1, `e2e8babc`). La etiqueta de respaldo del servidor está repetida
    en `invitations_repository.dart` y en `login_screen.dart`, y solo un comentario las mantiene iguales. Remedio:
    una sola función compartida. La misma regla muestra `::1` sin corchetes y descarta el puerto. Eso es aceptable
    porque es solo una etiqueta, y además coincide con el chip del login.
18. **Cliente, `server_name` hecho solo de espacios** (anterior a E1). Pasa `isNotEmpty` y deja el título «Join ».
    Remedio: `trim()` antes de preferirlo al host. Faltan también pruebas de `server_name: ""`, de `offered_role`
    ausente o desconocido y una de pantalla con «Join 10.0.2.2».
19. **Cliente, nombre declarado sin el host** (auditoría de E1, informativo). Si el servidor declara `server_name`,
    la pantalla muestra solo ese nombre, y un servidor hostil o un intermediario en `http` podría decir
    «Join <otra instancia>». Remedio: mostrar el host junto al nombre declarado, al menos cuando no coincidan.
20. **Cliente, la prueba de E2 cuenta peticiones** (`f59cf803`). No comprueba que la invitación desaparezca de la
    pantalla y solo cubre el camino de desactivar. Remedio: montar «Users and access» con la ficha al lado, en
    escritorio, y servir primero una invitación y después ninguna.
21. **Entorno del owner, `MELORA_PUBLIC_URL=http://127.0.0.1:8000`.** Los enlaces de invitación salen con una
    dirección que solo funciona en el propio PC. Cuando se invite a alguien desde fuera, hay que poner la dirección
    pública o vaciar la variable, y entonces se usa la del cliente.

### 48e. Restos de M24a-4 (reset por un admin, 2026-11-08)

Todo lo que sigue es bajo o informativo. Lo dejaron la revisión y la auditoría de cliente y servidor, y ninguno
bloquea.

**Servidor**

1. **La app tiene `DELETE` sobre `credential_reset` y no lo usa** (0063:79, F1 de la auditoría admin). Es el mismo
   precedente que 0062 con `invitation`. Remedio: una migración nueva que haga `REVOKE DELETE … FROM melora_app`.
2. **Reemitir revoca el anterior sin auditoría propia** (`credential_reset_issue.py:172`). El rastro queda implícito
   en el nuevo `issued`. Remedio opcional: auditar la revocación con la causa `superseded`.
3. **La emisión no recomprueba la sesión bajo bloqueo** (F3). Hay una ventana de milisegundos entre
   `require_session` y el `BEGIN`. Remedio opcional: comprobar `session.revoked_at IS NULL` bajo el bloqueo.
4. **Las reservas perdidas cuentan como fallo** (L2 de la auditoría pública). Una caída o un error de Argon2 después
   de reservar se cuenta como fallo, y con 10 el reset se autorrevoca. Se acepta, igual que en `register` (D-338).
5. **Oráculo 400/429 sobre si un código sigue vivo, y los dos 429 se distinguen.** Es irrelevante con 128 bits, igual
   que en `register`.
6. **`/reset` usa `replaceState('/reset')` absoluto**, que sale del prefijo si hay un proxy con subdirectorio.
   Remedio: `location.pathname+location.search`. Además, el JS aplica `toUpperCase()` sin comprobar que el texto sea
   ASCII. Solo afecta a lo que se muestra.
7. **La purga conserva el nombre `purge_old_terminal_invitations`** y devuelve solo el recuento de invitaciones,
   aunque ya borra también resets.
8. **Falta la integración del camino «perder `users.manage` por permisos»** (`_REVOKE_ISSUED_BY_SQL` no se ha
   ejecutado nunca contra Postgres por esa rama) y la comprobación del actor auditado.
9. **Faltan una prueba unitaria de `load_credential_reset_max_failed_attempts` y el docstring del módulo del canje
   puesto al día con S3.**
10. **Obligación para M24a-6:** el traspaso de propiedad debe llamar a `revoke_credential_resets_on_or_issued_by`
    con el Owner saliente y con el entrante (ADR-0039 §3, l.286).

**Cliente**

11. **Duplicación Copy/Share** (unas 40 líneas, `_share` con su guarda) entre `admin_reset_link.dart` y
    `admin_invite_create.dart`. Hay que extraerla si aparece un tercer «enlace una vez» (M24a-5 o M24a-6).
12. **«Expires in N hours» usa el reloj del dispositivo.** Con el reloj desviado mostraría 23 o 25.
13. **`noticeMessage` dura hasta el siguiente `signIn`.** Si se va del login a «Accept invite» y se vuelve, el aviso
    sigue ahí.
14. **Copy deja el enlace en el portapapeles del sistema** (L1 de la auditoría del cliente): no se marca como
    sensible en Android 13 o superior, y en Windows entra en el historial del portapapeles.
15. **La pantalla del enlace y la de canje no usan `FLAG_SECURE`.** El código puede verse en la miniatura de
    recientes. La invitación tiene la misma postura, y cambiarlo es decisión del owner.
16. **El spinner de la fila gira mientras está abierta la hoja de reauth** (C1b). Es cosmético.

**Tras el arreglo R1** (`af03c8cf`, re-revisión y re-auditoría PASS)

17. **El canje escribe `used_at`, `updated_at` y las revocaciones de sesión con el reloj de la app.** Ninguna de
    esas marcas decide si el reset vale, pero la columna mezcla relojes. Remedio opcional: `now()`.
18. **`now()` es la hora de inicio de la transacción.** Un reset que caduca mientras se espera un bloqueo todavía
    sale vivo, tanto en el canje como en la revocación. Ambos caminos usan la misma definición. Si se quiere una
    frontera estricta: `clock_timestamp()`.
19. **Integración de la caducidad.** Comprobar contra Postgres que `expires_at - created_at` es igual al TTL.

**Tras la batería completa, R2 y el emulador**

20. **Prueba unitaria inestable sin identificar.** Unit+arch dio `1 failed, 7140 passed` una vez, justo después de
    una tanda de integración, y cinco repeticiones seguidas salieron verdes. La salida `-q` no nombró la prueba.
    Remedio: la próxima vez que aparezca, guardar la salida completa con `-rf`.
21. **Recargar `/reset` pierde el código.** Es la consecuencia de quitarlo de la URL con `replaceState`, y es lo que
    se quería. La página sigue mostrando los pasos sin el código. Se podría añadir una línea del estilo «¿No ves el
    código? Vuelve a abrir el enlace».
22. **«Sign out everywhere» actúa sin confirmación** (en «Your account»). En el emulador cerró de un toque todas las
    sesiones del Owner. Pregunta de producto: mirar si Spotify pide confirmación antes de decidir.
23. **El docstring de `USER_SCOPED_TABLES` cita consumidores que no existen** (la prueba de aislamiento D-03 y la
    reconciliación de M25), y el de `_delete_private_state` enumera tablas a mano hasta M21. Lo señaló la revisión
    de R2.
24. **Borrar a un admin invalida sin auditoría los resets que emitió**, por la cascada de `created_by_user_id`. Es
    lo conservador. Si se quiere trazar, hay que auditar `cause=issuer_deleted` antes del borrado (auditoría de R2).

### 48f. Restos de M24a-5 (borrar usuario, 2026-11-08)

1. **Prueba con xids de 32 y 64 bits mezclados.** `test_a2_entry_from_newer_committed_transaction_is_rejected`
   compara `xmin` (32 bits) con `pg_current_xact_id()` (64). Con época > 0 en la base de pruebas fallaría en falso,
   de forma ruidosa. Remedio: comparar `own_xid & 4294967295` (re-revisión de R2).
2. **`"age(" not in body` es una subcadena frágil** en `test_migration_0064_delete_user_account.py`; mejor
   `\bage\(` (re-revisión de R2).
3. **El docstring de A2 subestima el riesgo residual de 32 bits.** Una fila confirmada de hace entre 2^31 y 2^32
   transacciones da `delta >= 0` y el error «in the future» de forma determinista, no sólo cuando los bits bajos
   coinciden. Falla en cerrado y exige que `melora_app` haya confirmado una entrada falsa; ajustar la redacción
   (re-auditoría de R2).
4. **`actor_session_id` no tiene FK**, así que C1 exige una sesión pero no que exista. Es el límite de confianza
   aceptado: `melora_app` ya puede escribir su propia entrada (I2 de la re-auditoría de R1).
5. **El downgrade de 0064 devuelve `TEMPORARY` a `PUBLIC`** sin mirar el estado previo. Documentado como riesgo
   aceptado en la propia migración.
6. **Un rol de consola igual al de la app** (`db_owner.user == db_app.user`) extendería la excepción N1 a la API.
   `load_settings` no lo impide; es de despliegue (revisión de S1a).
7. **La consola borra con el diario caído** (revisión S2-S4, B-3). La spec sólo exige B1 a la API. Si el diario está
   caído, la fila espejo `user_deleted` queda pendiente hasta el vaciado periódico de `api` o hasta el arranque, y el
   checkpoint se atrasa (N2 lo recupera). Decisión: aceptado como operación de operador. Si se quiere igualar a la API,
   basta con el mismo `preflight` antes de abrir la transacción.
8. **0065 amplía lo que un `melora_app` comprometido puede destruir** (auditoría S2-S4, L2). Lo que pesa de verdad es
   el `DELETE` sobre `listen` y `playlist` de **todos** los usuarios: son datos creados por ellos y no se regeneran.
   Afecta sólo a integridad y disponibilidad, no expone datos, y cabe en C2 de ADR-0039. Para cerrarlo habría que mover
   el borrado del estado privado dentro de `delete_user_account` (`SECURITY DEFINER`) y retirar esos GRANT.
9. **Un borrado rechazado no deja rastro** (re-auditoría R1a/R1b, I1). `LastOwner`, `DeletionRefused` y
   `ActionDenied` deshacen la transacción entera, incluida la entrada `users.delete`. Ya era así en `UserStatusService`.
   Para tener rastro de los intentos rechazados haría falta una entrada `failed` en una transacción aparte.
10. **`LastOwner` no se alcanza por la API** (auditoría S2-S4). `can_act_on` rechaza toda acción `DELETE` sobre un
    Owner, así que el `409 users.last_owner` sólo existe por carrera o por la consola. No hay que contar con él como red
    de seguridad de la ruta.
11. **`id` igual a `.` o `..` en el cliente** (auditoría C1, I-1). `Uri.encodeComponent` no codifica esos segmentos y
    Dart los resuelve: `DELETE /api/v1/admin/users/..` acabaría en `/api/v1/admin/users`, con un 405 o un 404 y no
    sobre otro recurso. Pasa igual en todo el repositorio. Remedio: rechazar en el cliente un id que no sea UUID.
12. **La foto del usuario borrado queda en memoria** (auditoría C1, I-2). `otherUserAvatarBytesProvider` no es
    `autoDispose` y no se invalida al borrar. Sólo puede verla el mismo admin, y ninguna pantalla la pide ya.
13. **El toast de borrado puede salir tras cerrar sesión** (re-auditoría R1c, INFO). Si se cierra sesión con el
    `DELETE` en vuelo, al volver el 204 se ve «X was deleted» en la pantalla siguiente. Remedio: comparar el id de la
    sesión capturado al empezar con el de `sessionControllerProvider` antes de mostrarlo.
14. **Velo de escritorio de D07** (re-revisión R1d, nit). El diseño usa `.dimw` `rgba(4,5,10,.7)`, pero el diálogo usa
    `sheetScrim` (.68), que es el valor del móvil. Viene de antes; falta un token de escritorio.
15. **Mensaje de `DatabaseUnavailableError` duplicado** en las dos ramas de `UserDeletionService.delete()`
    (re-revisión R1a, cosmético).
16. **Huecos en la generación del diario en `melora_ci`** (auditoría de las pruebas rehechas, 2026-11-09, baja).
    `test_read_key_versions_ve_los_tombstones_ademas_de_las_dos_tablas` borra sus filas `user_deleted` de
    `security_journal_entry` para aislar la rama `user_tombstone`, pero `journal_generation` no retrocede. Hoy nada
    comprueba continuidad; si un día se añade, esta prueba la rompería.
17. **INSERT en `user_scheduler_state` sólo se prueba con `has_table_privilege`**, que no ve privilegios de columna.
    Ya era así antes de 0065. Cerrable con `has_any_column_privilege(..., 'INSERT')` o una sonda INSERT.

### 48g. Restos de M24a-6 (traspaso de Owner, 2026-11-09)

1. **SQL de revocar sesiones y familias de refresh, ahora en seis copias.** Las tiene `owner_transfer.py` y están
   idénticas en `user_status_change.py`, `login.py`, `password_change.py`, `owner_break_glass.py` y
   `credential_reset_redeem.py`. Candidato a un módulo `session_revocation` que devuelva los ids revocados (revisión
   B3).
2. **Los intentos denegados de traspaso no dejan auditoría.** Contraseña errónea, `NotOwner` y 409 solo dejan una línea
   de log con `request_id`. La spec no lo pide; la auditoría lo señala por ser una operación crítica.
3. **`users.not_available_yet` es código muerto en el cliente.** El servidor ya no lo emite desde S1b.
   Sigue en `admin_users_repository.dart:145`, como valor por defecto, y en `app_strings.dart`.
4. **La revocación de refresh tokens del nuevo Owner no tiene integración.** I1a sembró sesiones, pero no refresh
   tokens.
5. **El limitador de reauth es por proceso.** Con varios workers se permiten más intentos de Argon2. Viene de antes;
   ahora lo comparte también el traspaso.
6. **Un destino sin `subject_digest` da un 500 sin rastro propio** (`owner_transfer.py:~205`). Es un fallo de
   integridad del dato: solo es posible en filas anteriores a 0055 sin rellenar. Bastaría un `logger.error` sin
   identificadores o una excepción con nombre (re-revisión R1, B1).
7. **Los 500 y 422 de los manejadores globales no llevan `no-store`.** Las respuestas que construye la ruta sí lo
   llevan. No llevan datos sensibles (re-revisión R1, B2).
8. **Huecos de integración del traspaso** (revisión de I1a e I1b). Están cubiertos solo en las pruebas unitarias, o
   en ningún sitio:
   - el 503 y el 429 con `Retry-After`;
   - que el limitador sea de verdad compartido con `/auth/reauth`;
   - el sellado de `reauth_at` tras el éxito;
   - A4 con una invitación real;
   - los resets sobre el saliente y los emitidos por el entrante;
   - los `pg_notify`;
   - el valor de `revoke_reason`;
   - `permissions_version` y el diario en la prueba de contraseña errónea.

   Hay además dos aserciones redundantes en `test_owner_transfer.py` (líneas :218 y :271).

### 48h. Restos de M24c-1a (vista de la cola de admin, 2026-11-09)

1. **`no-store` por prefijo.** Una ruta futura con nombre hermano (`/api/v1/admin/downloads-…`) saldría con
   `private`: hay que mantenerla bajo `downloads/` o ampliar `_NO_STORE_PREFIXES` (auditoría R-1).
2. **Rutas en el 500.** `error_handlers.py:342` usa `request.url.path` y el middleware usa `scope["path"]`. Hoy
   coinciden, pero con un `root_path` divergirían: conviene usar la misma fuente (auditoría R-2).
3. **Ver nombres y avatares con `downloads.queue.read`.** Basta ese permiso, sin `users.read`. Hoy los dos van juntos
   en el paquete Admin y no se pueden retirar (D-343 P4). Hay que revisarlo si un día se conceden por separado
   (auditoría H-1).
4. **La tabla de usuarios de M24a (`_UsersTable`) no es 1:1 con la maqueta de escritorio.** Columnas en flex en vez
   de `fr` con gap 14; fila 10/15 y altura 56 en vez de 8/18 y 58; radio 18 en vez de 16; cabecera de 12 en vez de
   10.5; peso 800 en vez de 700. La tabla de la cola de M24c se ajustó en R1d, pero esta se dejó tal cual porque ya
   tiene el APROBADO (re-revisión de M24c-1a, B1).
5. **`AdminState.globalDownloadQueue` es estado de maqueta muerto.** Desde que se retiró `countLiveJobs`, solo lo leen
   `admin_controller.dart` y `mock_admin.dart`.
6. **Ventana de un fotograma al recargar la cola** (auditoría de R1d/R1e, L-a).
   - **El problema.** Mientras `adminDownloadsQueueProvider` se recarga, `async.value` conserva el
     `Loaded` de la sesión anterior. La vista lo pinta y vuelve a sellar `_lastQueue` con la sesión actual.
   - **Por qué hoy no es explotable.** Para cambiar de cuenta hay que pasar por `authRequired`, que desmonta la vista.
   - **Arreglo propuesto.** Que el resultado lleve `serverUrl`/`userId` y que la vista solo lo use si coinciden. Hay
     que añadir una prueba con la vista montada mientras cambia `user.id`.
7. **Timer pendiente en la prueba del perfil de C1a.** Obligó a dividir esa prueba y no se ha encontrado su origen.
   La pantalla no deja peticiones al salir (probado en R1c).

   *Nota (2026-11-10):* el punto 6 se cerró en R1g (`07c19a60`) y R1h (`1d3911c3`), que añadieron el sello de sesión.
   Queda pendiente un retoque: la comparación del sello está escrita dos veces, en la vista y en
   `queueEntrySubtitle`. Va a la pieza de tiempo real del cliente como `AdminQueueReading.isFor`.

### 48i. Restos de M24c-1b (tiempo real de la cola de admin, 2026-11-10)

1. **El freno que vence solo no llega en vivo.** El paso de `slowed_down` a `one_at_a_time` o a `waiting_turn` no
   escribe en `acquisition_scheduler`, así que no hay aviso `melora_scheduler`. Llega con la relectura de unos 30 s
   (auditoría de S2b-3, R1). Para resolverlo haría falta un temporizador en la API hasta `brake_until`.
2. **X→Y→X dentro de 1 s.** El hub de admin guarda un único «último enviado». Si una sesión se anota en medio y la
   cola vuelve a las mismas cifras, esa sesión se queda en Y hasta su relectura de 30 s (re-revisión de R3a). Remedio
   posible: `_last_sent = None` al registrar interés.
3. **Una sesión anotada no recibe nada hasta el próximo aviso.** El hub de admin nace con el primer aviso y no con el
   registro. Lo cubre el `GET` que acaba de hacer (cableado de S2b-2b).
4. **Una relectura que falla de forma transitoria (503) borra también la anotación anterior.** Es fallar cerrado.
   Como mucho se pierden eventos hasta el siguiente `GET` (re-auditoría de R2e).
5. **Un rol desconocido en la guarda general da 500**, no 403/503. Ya era así antes de M24c y no deja pasar nada.
6. **Prueba frágil de la reconexión** (`test_realtime_lifecycle.py`, la de `mark_scheduler_state_dirty`). Que no se
   marque por versión depende de que `await MagicMock()` lance. Conviene que `read_versions` sea un `AsyncMock`.
7. **El disparador en proceso tras una escritura de admin** (§1.4, punto 3) se dejó para M24c-2. Es el único camino que
   entregaría con el listener caído, así que su encargo debe comprobar que el listener está activo antes de entregar.
8. **Inferencia del motivo del freno por su duración.** 300 s frente a 1800 s de `bot_check`. Ya se podía deducir
   antes por `GET /me/downloads`; el tiempo real solo lo hace más preciso (auditoría de S2b-3, informativa).
9. **Cliente: suscripción muerta si el canal se rehace sin cambiar de usuario.** La vista se resuscribe solo cuando
   cambia `userId`. Si el canal se reconstruye por otra vía, la pantalla se queda con la relectura de 30 s
   (revisión de C2b, L2).
10. **Cliente: eventos descartados durante la primera carga.** Mientras no hay lectura buena, un evento se
    descarta; lo recoge el siguiente evento o la relectura (revisión de C2b, L5).
11. **Cliente: L1 de R4a sin prueba propia.** Quitar `_applied = null` en el 403 no tumba ninguna prueba. Faltaría:
    evento aplicado, luego 403, luego una lectura más vieja que el evento (re-revisión de R4a).
12. **Cliente: el repositorio de la cola registra `$error` completo** cuando el cuerpo no cumple el contrato. Un
    `FormatException` de `DateTime.parse` cita la fecha. Conviene registrar solo `runtimeType`, como hace el parser
    del canal (auditoría de C2b).
13. **Sin resalte de las cifras que cambian en vivo.** Es una decisión propia: `ui-feedback.md` regula las acciones
    de la persona, no los cambios remotos, y ni SABnzbd ni Lidarr ni la maqueta lo hacen. Si se quiere, es una
    pieza pequeña.
14. **Prueba del trigger 0066** (revisión de I2):
    - sin tiempo límite fuera de `connect` (B1); envolver en `asyncio.wait_for`;
    - espera fija de 0,5 s, así que un aviso tardío daría un falso verde en las negativas (B2);
    - que el worker no es dueño de la tabla lo dice un comentario, no una afirmación (B3);
    - `PREVIOUS` está fijo en 0065: con una 0067 bajará también los downgrades posteriores (auditoría, B3a).
15. **A→B→A con la lectura de B aún pendiente** (auditoría de R1h, B1, hipótesis): al volver a A puede reaparecer la
    lectura vieja de A. Es dato propio ya autorizado, no una fuga entre cuentas. Remedio, si se quiere: añadir una
    generación de sesión al sello.

### 48j. Restos de M24c-2 (pausa global, 2026-11-10)

1. **La sesión no se vuelve a comprobar dentro de la transacción de pausa.** La relectura del actor (R5a) comprueba
   estado y permiso, pero no que la sesión siga viva. Si en los milisegundos entre la guarda y la transacción alguien
   revoca esa sesión concreta (cierre de sesión o reautenticación), la pausa se aplica igual. La desactivación sí
   la cubre el estado. Las rutas de M24a tienen el mismo hueco (re-auditoría del servidor, hipótesis).
2. **Quien solo puede leer la cola no ve quién la pausó.** El autor y la hora van en el subtítulo del interruptor,
   que se oculta sin `downloads.queue.manage`. La nota azul no lleva autor. Hoy no existe ningún rol con lectura y sin
   gestión (re-revisión del cliente, M4).
3. **La regla «coincide» solo compara `isPaused`.** Una lectura vieja que coincide en el booleano pero trae otro
   autor u otra hora suelta la confirmación. El subtítulo enseña el dato viejo hasta la lectura nueva, que ya está
   lanzada (re-revisión del cliente, M1). Remedio: comparar también `pausedAt`.
4. **La prueba de la hora local se salta en una máquina con zona UTC** (`admin_queue_paused_note_test.dart`).
   Remedio: probar el formateo como función pura con un `DateTime` con desfase.
5. **El canal `melora_scheduler` está escrito en dos sitios**: `realtime/listener.py` (`SCHEDULER_CHANNEL`) y
   `identity/user_deletion.py` (`_SCHEDULER_CHANNEL`). Se repite para no hacer depender `identity` de `realtime`.
   Ninguna prueba los ata.
6. **El comentario de la 0067 es inexacto.** Dice que `admin_paused_by` cambia siempre a la vez que
   `admin_paused_at`, pero el borrado de cuenta lo cambia solo. La migración está aplicada y no se edita. La
   especificación §2.2 lo aclara.
7. **El disparador en proceso de §48i.7 sigue sin hacerse.** La pausa avisa por el trigger de la 0066. Con el
   listener caído, los demás admins lo ven con la relectura de 30 s.
8. **Una lectura que falla tras confirmar no deja marca propia.** El interruptor se queda en lo que confirmó el
   servidor hasta la siguiente lectura buena (R6d).
10. **Evento discrepante con una lectura en vuelo que falla** (revisión final, 1-a). El interruptor se queda en lo
    confirmado mientras el cuerpo pinta el evento, hasta el sondeo de 30 s. Remedio posible: invalidar una vez si una
    lectura actual falla y había un evento discrepante pendiente.
11. **Sin prueba de dos reanudaciones realmente simultáneas.** `test_resume_is_idempotent_two_deletes_audit_once` usa
    `gather` sin forzar el solape. La guarda del `WHERE` lo cubre por construcción (auditoría final, bajo).
12. **El aviso al borrar por consola solo tiene prueba unitaria.** La API y la consola comparten
    `delete_user_in_transaction`, y la integración cubre la API (revisión final, 2-a).
14. **El registro de auditoría pinta `downloads.queue.paused/resumed` en bruto.** Usa la misma vía genérica que las
    acciones de catálogo. Una frase como «joel paused downloads for every account» y «… resumed downloads (paused for
    N min)» es una pieza pequeña del cliente (recorrido §2.8, escenario 7).
13. **Espera fija de 0,5 s en la prueba de la pausa en vivo para el Listener** (`test_admin_queue_pause_realtime.py`).
    En una máquina muy cargada podría perder el aviso (re-revisión del servidor, hallazgo 5).

### 48k. Restos de M24c-3 (concurrencia de 1 a 4, 2026-11-10)

1. **El cliente registra el error en bruto** (`admin_downloads_queue_repository.dart`, `setMaxParallelJobs`). Es un
   `debugPrint` con `$error`, que solo sale en debug. Sigue la convención de la pausa (auditoría I-1, informativo).
   Remedio: registrar solo el tipo, como en el servidor.
2. **El `PUT` del paralelismo no tiene límite de frecuencia.** Lo mismo pasa con la pausa: solo lo usan cuentas con
   `downloads.settings.manage`, y un valor igual no audita ni escribe (auditoría I-2).
3. **Parpadeo 3→2→3 con la regla «coincide».** Si llega una lectura vieja con el valor de antes mientras la
   confirmación sigue pendiente, la fila puede enseñar un instante el valor viejo. Pasa igual en la pausa (re-revisión,
   punto 2).
4. **`code: "missing"` también sale con un cuerpo mal formado** que no es JSON. Es cosmético: el cliente nunca lo
   envía (re-revisión, punto 7 de la primera ronda).
5. **`_parallelShownNow` se asigna dentro de `build`** (`admin_downloads_queue_view.dart`). Funciona porque Save lo
   lee tras cerrar la hoja, pero es estado escrito durante el pintado (re-revisión, punto 3; aceptado como menor).
6. **Cobertura:** el cambio en vivo de un admin lo prueba la integración. No hay prueba de integración del `422` por
   un tipo no entero (`true`, `"3"`, `3.0`), que solo cubren las unitarias del esquema (re-auditoría, notas LOW/INFO).
7. **Sin techo de CPU ni memoria en el contenedor `worker`.** D-230 lo pedía como red de seguridad y nunca llegó al
   compose. Con 4 ranuras (D-349) y `max_parallel_jobs` en 4 pueden coincidir cuatro yt-dlp a la vez. No bloquea:
   `bestaudio` no transcodifica (revisión y auditoría de `2d186473`).
8. **Con una sola cuenta descargando, subir el paralelismo apenas se nota.** Siguen dos frenos de D-230:
   - unos 20 s entre arranques (`start_interval_ms`), y una pista baja en ~10 s, así que rara vez coinciden;
   - una cuenta usa como mucho la mitad de los huecos (`per_user_slot_share` 0,5): con el valor en 3 le toca 1, con
     4 le tocan 2.

   El owner lo vio al probar M24c-3 y decidió dejarlo así de momento (2026-11-11). Ajustes posibles para más adelante:
   - que una cuenta sola use todos los huecos cuando no descarga nadie más (toca la reclamación de la 0037, con
     migración nueva);
   - o llevar el ritmo y el reparto por cuenta a la pantalla de admin.

   Cualquiera de los dos sube el riesgo de que YouTube bloquee el servidor.
9. **Prueba inestable bajo carga:** `tests/unit/test_artwork_fetch_step2.py::TestClaimSql::test_two_workers_process_each_claimed_row_exactly_once`
   falló una vez mientras corrían a la vez las pruebas de Flutter, y pasó 3 de 3 al repetirla sola (2026-11-11).

### 48l. Restos de M24c-4 (ficha de una cuenta, 2026-11-11)

Servidor:
1. **Coste del hub de cuentas** (auditoría H2). Cada ciclo sucio, como mucho uno por segundo, lee en serie todas las
   cuentas que algún admin está mirando, y `notify_progress` recorre las anotaciones en cada aviso. El coste está
   acotado por el número de sesiones de admin. Remedio, si algún día pesa: leer todas las cuentas en una sola
   consulta.
2. **El 404 frente al 200 enseña nombre y usuario de cualquier UUID** a quien tenga `downloads.queue.read`
   (auditoría H3). No importa hoy: los UUID no se pueden adivinar y el permiso es de admin.
3. **Si una cuenta se borra mientras se mira, el hub no avisa** (revisión LOW-3). La ficha se queda congelada hasta el
   siguiente GET, que da 404, como mucho 30 s después.
4. **`unsigned_artwork` está duplicada** en `acquisition/admin_queue_account_event.py`, para respetar la dirección de
   las dependencias, y `_recheck_permission_after_noting` se importa como privada desde otro módulo de rutas
   (revisión LOW-4). Remedio: llevar la primera a `media/artwork_refs.py` y hacer pública o común la segunda.
5. **Ir y volver de cuenta dentro de 1 s puede saltarse la primera foto del hub** (revisión LOW-2). La primera foto
   también es el GET, así que no se ve.
6. **Un 200 sin anotación viva** (re-auditoría INFO-A). Pasa si una petición más nueva de la misma sesión falla y
   olvida su anotación después de que la vieja respondiera: no llegan avisos en vivo hasta el siguiente GET, como
   mucho 30 s. Gana la anotación más reciente, por diseño.
7. **`on_noted()` queda fuera del bloque que olvida** (re-auditoría INFO-B). Hoy no tiene ningún camino de excepción.
8. **La relectura del permiso tras anotar no comprueba si la sesión está revocada** (re-auditorías). Viene de M24c-1
   y vale también para la cola. La entrega solo va a streams vivos de esa sesión.
9. **La prueba de integración de la fila `cancelled` no distingue `IN ('active','paused')` de `<> 'cancelled'`.** Hoy
   son equivalentes, porque `job_requester.state` solo admite esos tres valores (I7a).

Cliente:
10. **Tras un reintento, la barra puede quedarse alta hasta el primer progreso del intento nuevo** (re-revisión LOW-A).
    `AdminAccountJob` no lleva el intento, así que `_keepProgress` conserva el mayor `bytes_done` aunque haya
    cambiado. Remedio: que el servidor mande `attempt` en cada job y que solo se conserve el progreso si coincide.
11. **El anuncio de accesibilidad no dice qué títulos cambiaron** («N downloads appeared or moved»). Con N = 1 podría
    nombrar la pista.
12. **El panel D05 no tiene «tirar para refrescar»**: solo la relectura de 30 s y «Try again».
13. **La fila de cuenta y la X son `GestureDetector`, sin ondulación ni estado de hover**; solo tienen el cursor de
    mano.

### 48m. Restos de M24c-5 («Try again» que no toca a los demás, 2026-11-11)

1. **Crece el histórico de jobs `failed`.** Cada «Try again» que vuelve a fallar deja otra fila `failed`, con sus
   `job_attempt`, en vez de reutilizar la misma. Está acotado: hay un solo job vivo por variante, se aplica la cuota y
   cada fila cuesta un ciclo del worker. Falta una retención o purga de jobs `failed` sin solicitantes vivos.
   (Auditoría, LOW.)
2. **La convergencia sigue delatando que otra cuenta pidió la pista.** Quien se une a un job vivo ajeno recibe `200`,
   `created=false` y el estado de ese job. Ya pasaba antes de M24c-5. Para un D-34 estricto habría que normalizar la
   respuesta. (Auditoría, INFO.)
3. **M24c-6 debe revisar la carrera** entre el reintento de admin (que reencola el job `failed`) y el cierre de filas
   de este «Try again», que no bloquea la fila del job. (Auditoría, INFO.)
4. **Caso límite:** si un usuario ya es solicitante activo del job vivo y conserva una fila sobre un `failed`
   antiguo, el atajo idempotente no la cierra. `merge_download_rows` la oculta mientras viva el job, y el siguiente
   reintento la cierra. (Revisión, INFO.)
5. **Dos aserciones de aislamiento que faltan en las pruebas** (re-auditoría, BAJA):
   - la prueba de dos `failed` propios no comprueba que la fila de B siga intacta;
   - la del reapuntado no compara antes y después el `bulk_download_request` de B.

   Las demás pruebas del fichero ya cubren a B.
6. **Deadlock intermitente al preparar `test_admin_queue_account.py`** (batería completa del 2026-11-11). El
   `TRUNCATE` de la fixture `_clean_queue` (importada de `test_admin_downloads_queue.py`) chocó con otra conexión:
   una pedía `AccessExclusiveLock` y la otra `AccessShareLock`, cada una bloqueada por la otra. Le pasó a una prueba
   distinta en cada ejecución. Falló en la batería y en la primera repetición del fichero a solas; la segunda repetición salió verde. No es de
   M24c-5: el fichero es de M24c-4.

   **Diagnóstico (2026-11-11), causa probable.** Medido en el log de Postgres: B es siempre `_READ_JOB_ATTEMPTS_SQL`
   (`store.py:1086`). Lo demás sale de leer el código:
   - el `GET` de la ficha llama a `on_noted`, que crea `AdminAccountHub`;
   - el hub arranca una tarea de relectura (`admin_account_hub.py:113`);
   - la fixture `client` usa `ASGITransport`, que no ejecuta el lifespan, y nadie llama a `HubRegistry.shutdown()`;
   - la tarea sigue leyendo cuando llega el `TRUNCATE`.

   Arreglo de las pruebas: en el `finally` de `client` (`test_me_password_end_to_end.py:169-170`), `await
   application.state.realtime.hubs.shutdown()`.
   El arreglo de fondo, que `create_app` no cree tareas de hub fuera del lifespan, es una pieza propia.

### 48n. Restos de M24c-6 (reintento masivo de admin, 2026-11-11)

1. **Sin `statement_timeout`.** Con muchos fallidos, la transacción retiene las claves 5 de los usuarios afectados,
   y sus admisiones esperan o reciben `503` mientras dura. La acota el tope de 1000 jobs. (Auditoría, L1.)
2. **El coste de la selección crece con el histórico de `failed`**, porque agrupa todos los fallidos antes de aplicar
   el tope. Es el mismo patrón que `_STATS_SQL`. Va ligado a §48m.1. (Auditoría, L2.)
3. **El recuento y los pares usan filtros distintos:** el recuento usa `<> 'cancelled'` y los pares `IN
   ('active','paused')`. Un F con solo filas `fulfilled` crearía un destino sin solicitantes. Hoy no puede pasar,
   porque nada pone `fulfilled` en `job_requester`. Si alguna vez se usa, hay que alinear los dos. (Revisión, B2.)
4. **Conflicto con una fila previa en el destino.** Con `DO NOTHING`, el usuario conserva su fila de T con su estado
   y su `requested_at`, y se pierde el `requested_at` más antiguo de F, así que puede bajar en su cola. `requesters`
   cuenta esa fila igualmente. Opción si molesta: `DO UPDATE SET requested_at = LEAST(...)` sin tocar el estado.
   (Revisión, B3.)
5. **Posible deadlock con el borrado de usuario:** `user_deletion` bloquea `app_user` sin la clave 5. Postgres lo
   detecta (`40P01`); si cae el admin, recibe `503` y no se aplica nada del lote. Es la misma clase de riesgo que
   cualquier admisión frente al borrado. (Revisión, B4, inferido.)
6. **El log del 503 por la carrera engaña.** Escribe «no se pudo aplicar ni auditar» con `cause=NoneType`, y parece un
   fallo de base cuando es una carrera. Arreglo: registrar `str(exc)` cuando no hay `__cause__`, o usar un mensaje
   propio. (Re-revisión de R13, baja.)
7. **Cliente: filas y botones con semántica nueva.** `settings_group.dart` anuncia como desactivada toda fila `label`
   atenuada y sin toque, lo que hoy incluye también «Coming soon» de 2FA. `AdminFlowButton` expone ahora el estado
   enabled. La batería completa del cliente sigue en verde (4587), pero ninguna prueba fija la fila de 2FA. (Revisión
   del cliente, B4.)
8. **Doble anuncio en vuelo:** la región viva y la etiqueta del botón dicen «Retrying…» las dos. (Revisión del
   cliente, B5.)
9. **Sin permiso de gestión, la fila de reintento parece activa y no responde,** igual que «Maximum parallel jobs».
   Habría que atenuarla o anunciarla como desactivada en los dos casos. (Revisión del cliente, B6.)
10. **El token se fija en el interceptor, no al comprobar la sesión** (re-auditoría del cliente, H-a, informativa,
    anterior a M24c-6). Entre `_isSameSessionWith` y `SessionInterceptor.onRequest` hay al menos una vuelta del bucle
    de eventos. Si en ese tramo cambia solo el usuario, en el mismo servidor, el POST sale con el token del usuario
    nuevo. El servidor lo autoriza según los permisos de ese usuario, y el cliente descarta el resultado. Afecta a
    todas las acciones de admin. Arreglo opcional: estampar la época de sesión en `options.extra` y que el
    interceptor rechace la petición si no coincide.
11. **Márgenes de los párrafos en 07/D07.** Los `<p class="hint">` del HTML no tienen `margin:0` ni reset, así que en
    el navegador suman su margen por defecto (~1em) al `gap`. El cliente reproduce el `gap` y no ese margen, igual que
    la confirmación de pausa de M24c-2, que el owner aprobó con el mismo marcado. Desviación posible frente al 1:1;
    pendiente de que el owner diga si la ve. (Re-revisión del cliente.)
12. **El aviso «nothing left» puede volver a salir sin un intento nuevo.** Pasa si llegan reintentables en directo y
    vuelven a 0. Lo que dice sigue siendo cierto, pero «The failed downloads changed…» suena a algo reciente.
    Alternativa: que el controlador limpie el aviso al ver `retryableFailed > 0`. (Re-revisión de R15, baja.)

### 48o. Restos de M24c-7 (prioridad: «Download next», 2026-11-12)

Cliente (revisión de C7a-C7d):

1. **Efectos dentro de `build`.** Al adoptar una relectura, `_noteChanges` resalta, arma el temporizador y anuncia
   durante `build`. Lo protege la guarda `identical(fetched, _lastFetched)`, pero es frágil si alguien la mueve.
   Alternativa: calcular en `build` y anunciar en un `addPostFrameCallback`. (Revisión, baja.)
2. **Errores de filas que ya no están.** El mapa de errores del controlador de prioridad conserva las entradas de
   jobs que desaparecieron. Es poca memoria y no tiene efecto visible: el proveedor es `autoDispose` y hay uno por
   pantalla. (Revisión, baja.)
3. **Dos anuncios seguidos.** Un job que cambia de grupo y de prioridad en la misma actualización produce el
   anuncio de grupo y el del título; Android puede cortar el primero. (Revisión, baja.)
4. **409 en `DELETE`.** El cliente solo trata como `NotQueued` el 409 de `PUT`. Hoy el servidor nunca devuelve 409
   en `DELETE`, porque quitar la prioridad vale en cualquier estado, pero si cambiara, el cliente acabaría en «Try
   again» sin releer. (Revisión, baja.)

Servidor (revisión de S8a-S8e):

5. **Relectura de más.** Un `PUT`/`DELETE` repetido, que no cambia nada, también marca sucio el hub de cuentas. Solo
   cuesta una relectura sin efecto visible. Se evitaría si el servicio devolviera si hubo cambio. (Revisión, baja.)
6. **`now()` frente a `clock_timestamp()`.** La ficha calcula el olvido del freno con `now()`, el inicio de la
   transacción; la reclamación usa `clock_timestamp()`. Son milisegundos y no tiene consecuencias. (Revisión, baja.)
7. **Marca huérfana.** Si un job priorizado se queda sin solicitantes, `DELETE` da 404 y la marca se queda. No tiene
   efecto, porque la reserva exige un solicitante `active`. (Revisión, informativa.)

Auditoría:

8. **Inferencia de la pausa privada.** Un job cuyos solicitantes lo tienen todos en pausa propia se puede priorizar
   (200), pero la reclamación solo elige solicitantes `active`, así que nunca arranca. Un admin que ve «Next» sin
   arrancar podría deducir la pausa. Es consecuencia de D-345 Q5, y sin prioridad la fila tampoco arrancaría.
   Alternativa: mostrar en ese caso el mismo aviso de espera que D-355. (Auditoría, baja.)
9. **Deriva de la fórmula.** `_DOWNLOAD_NEXT_AVAILABLE_SQL` copia la reserva y el olvido del freno de 0037. Si una
   migración futura cambia la reclamación, el booleano puede quedarse atrás. Solo afecta a la interfaz. La prueba de
   integración de la fórmula la contrasta con la reclamación. (Auditoría, informativa.)

Re-revisión de R16a/R16b:

10. **El anuncio depende de la relectura.** Tras un 200, la fila cambia en el acto por el valor confirmado, pero el
    resaltado y el anuncio de «moved to next» solo salen cuando la cola mostrada cambia (relectura o evento). Si la
    relectura falla, el lector de pantalla no anuncia nada. Alternativa: anunciar desde `Applied` y suprimir el
    duplicado al llegar la relectura. (Re-revisión, observación.)

Re-revisión de R17a/R17b:

11. **Carrera de un frame.** La base del valor confirmado es el `generatedAt` de la cola *mostrada*, no el de la
    *recibida*. Si una relectura con una foto anterior al 200 llega en el mismo frame que el 200, la fila puede
    enseñar un instante la prioridad vieja, hasta que llega la relectura. Alternativa: guardar el último `generatedAt`
    recibido. (Re-revisión, baja.)
12. **Espaciado de las notas.** Con píldora, entre el subtítulo y el motivo o el error hay 8 px (antes 3). Sin píldora,
    el error queda pegado a la barra de progreso: pasa tras un 409 en una fila que ya descarga. Alternativa: un hueco
    fijo según haya píldora. (Re-revisión, cosmética.)
13. **Elipsis en la píldora.** A 360 px y con texto grande (≥1,3), «Remove priority» ocupada puede verse como
    «Remove pri…». La etiqueta para el lector de pantalla sigue completa. Hay que mirarlo a mano con fuente grande.
    (Re-revisión, baja.)

Re-revisión de I9a/I9b:

14. **`DELETE` sobre un job sin solicitantes vivos da 404** y la marca se queda (ver 7). Es coherente con §7.3: no se
    confirma la existencia de jobs que nadie espera. Falta una prueba que lo fije. (Re-revisión, informativa.)

### 48p. Purga del outbox de scrobbles: el lote puede pasar de 500 (visto en la batería de M24c-7, 2026-11-12)

1. **`delete_old_terminals` borró 700 filas con `batch_size=500`.** La prueba
   `test_scrobble_purge.py::test_batches_of_500_take_two_passes_and_the_purge_is_idempotent` falló una vez en la
   batería completa (`assert 700 == 500`) y pasó 3 de 3 veces aislada. No toca M24c-7. Hipótesis, no medida: el
   `DELETE ... WHERE id IN (SELECT ... LIMIT :batch_size FOR UPDATE SKIP LOCKED)` de `scrobble_outbox_store.py` no
   garantiza el `LIMIT` si el planificador reevalúa la subconsulta (depende de las estadísticas que deja la batería).
   El efecto es menor: sólo se borran lápidas ya caducadas, pero el lote deja de acotar la transacción. Arreglo
   probable: materializar los ids en un CTE (`WITH victims AS (SELECT ... LIMIT ... FOR UPDATE SKIP LOCKED) DELETE ...
   USING victims`) y reproducir antes con `EXPLAIN` tras un `ANALYZE` en `melora_ci`. (Batería, media.)

### 48o (cont.). Restos del banco §7.7 y de la re-revisión de I9c (2026-11-12)

15. **El error de prioridad sobrevive a un cambio de estado.** La marca persistente («It already started
    downloading.») dura hasta el siguiente intento sobre ese job (`AdminJobPriorityState.errors`). Si el job vuelve a
    `queued` (por ejemplo, tras un fallo transitorio que reintenta), la fila en cola sigue diciendo que ya empezó. Se vio
    en el banco devolviendo el job a la cola a mano. Alternativa: soltar el error cuando cambia el estado mostrado del
    job. (Banco, baja.)
16. **`brake_decay_s` sin restaurar en el fixture.** `test_job_priority_claim.py` (caso `brake_recovering`) y
    `test_admin_downloads_queue.py:207-216` escriben `brake_decay_s`; el fixture `_scheduler` de
    `test_scheduler_claim.py` no la guarda ni la restaura. Hoy es inocuo porque escriben 3600, el valor por defecto.
    Remedio: añadirla a `_BASE_SETTINGS`. (Re-revisión de I9c, baja.)
17. **El flag de la ficha y la recuperación del freno.** `download_next_available` depende de una caída del freno que
    ocurre con el tiempo. Con la ficha abierta y sin movimiento de jobs ni cambios de ajustes, ningún evento lo
    refresca, así que «Download next» puede seguir desactivado un rato después de que la reserva vuelva. El cambio de
    concurrencia sí refresca en vivo (medido en el banco §7.7). (Re-revisión de R18, baja.)

## 49. Restos de M24b (instancia y proveedores, 2026-11-12)

Auditoría del servidor:

1. **Correlación temporal en `/server/stats`.** Cualquier sesión puede consultar las cifras a menudo y deducir que
   alguien acaba de añadir audio. Es la consecuencia aceptada de D-357.3 (ADR-0042). Si se quiere mitigar: recalcular
   cada N minutos o redondear. (Auditoría, baja.)
2. **Rol `melora_app` escrito a mano en la 0069**, igual que en la 0067 y la 0068. La 0048 lo resuelve con
   `validate_role_name(load_settings().db_app.user)`. Solo importa en un despliegue con otro nombre de rol. Unificar en
   una migración futura, sin tocar las aplicadas. (Auditoría, baja.)
3. **`/server/stats` sin límite de peticiones.** Cada petición hace un `DISTINCT` y un `statvfs`. El coste es bajo con
   una biblioteca personal. (Auditoría, baja.)

Revisión y auditoría del cliente:

4. **Defensa en profundidad del comodín de `AdminScreen`.** Una cuenta con solo `server.status.read` o
   `server.settings.read` vería las filas Users y Queue y abriría sus rutas, y el servidor le daría 403. Ninguna cuenta
   real está en ese caso. Remedio: exigir `usersRead` y `downloadsQueueRead` por sección, como ya hace
   `serverSectionAllowed`. (Re-auditoría, baja.)
5. **D07 de escritorio.** El diálogo usa el texto de la hoja móvil, no «How many days the server keeps the audit log.
   Older entries are deleted.». El aviso de red difiere de D07e. «Cancel» no se atenúa mientras guarda (D07c).
   (Re-revisión, baja.)
6. **D06 de escritorio:** pinta los títulos de grupo «Server» y «Security», que la maqueta no tiene. **D06c:** muestra
   «Measuring…» en vez de un esqueleto. (Re-revisión, baja.)
7. **«Try again» de Storage** con área de 44 px y aspecto de enlace; Settings usa píldora de 48. (Re-revisión, baja.)
8. **Detalles de código:**
   - `TextStyle` directo en `admin_storage_view.dart` (L426, L441, L503);
   - comentario duplicado en `admin_settings_view.dart` (~L632-635);
   - orden de imports en `desktop_settings_screen.dart:38`;
   - `lastfm_cache_repository.dart` no rechaza `total_bytes` ni `private_bytes` negativos.

   (Re-revisión, nit.)
9. **«Streaming quality»** sigue en Settings. No estaba en D-358.5 ni en D-359.2. Decisión del owner si se quiere
   quitar. (C6a, informativa.)

Revisión y auditoría del estado de proveedores y del Test (S3-S5):

10. **Clasificación de Spotify desigual entre estado y Test.** Una importación real con `EMBED_SHAPE_CHANGED` se
    guarda como `unavailable` (`playlist_import_service.py:55`), y el chip dice «Having problems». El Test traduce
    ese código a `provider_changed` («Requires update»). `TOKEN_NOT_FOUND`, `TOKEN_REJECTED` y `REDIRECT_REJECTED` dan
    `unexpected_response`. Hay que alinear las dos tablas o dejarlo escrito como decisión. (Revisión de S4, baja.)
11. **`latency_ms` del Test incluye la lectura del estado** (7 SELECT) y no solo la llamada al proveedor. Medir desde
    `try_start`. (Revisión de S4, baja.)
12. **Tiempo agotado con el hilo vivo.** `asyncio.wait_for` cancela la corrutina, pero no el `to_thread(get_token)`.
    Un 10, 26 o 29 que llegue después de los 10 s no se escribe en la puerta. Es improbable: el `REQUEST_TIMEOUT` del
    cliente es de 3 s y el total, de 8 s. (Revisión y auditoría de S5, informativa.)
13. **Índices para el estado de proveedores.** `max(terminal_at) WHERE state='available'` y el último `failed` recorren
    `acquisition_job` entera, y `playlist_import` igual. Medido el 2026-11-12: 216 jobs y 1 importación. Si crece, un
    índice parcial `ON acquisition_job (terminal_at DESC) WHERE state IN ('available','failed')`. (S3, baja.)
14. **Token de Last.fm vacío visto como red.** `get_token` lanza `LastFmError(UNAVAILABLE)` con `MAYBE_DELIVERED` por
    defecto (`lastfm_client.py` ~L234), igual que un fallo de red. El Test lo traduce a `unreachable` y no a
    `unexpected_response`. Distinguirlo exige tocar `lastfm_client.py`, con efecto en `link_service`. (R4 B7, baja.)
15. **Un 403 o 404 del cliente se ve como «Couldn't reach Melora».** Pasa en Providers y en el Test. No filtra nada,
    pero si se retira el permiso a mitad de sesión, el mensaje engaña. (Auditoría de C3/C4, baja.)
16. **Comprobar al arrancar que el Test tiene las tres sondas.** `build_admin_provider_test_router` no comprueba que
    `set(probes) == set(PROVIDER_IDS)`. Si faltara una, el Test respondería `failed/unexpected_response`, consumiría
    la ventana de 60 s y el fallo no se vería al arrancar. Hoy `app.py` registra las tres. Un `ValueError` al construir
    el router lo cerraría. (Re-revisión y re-auditoría de R4, baja.)
17. **Ocultar la lista ante un 403 depende del orden de los oyentes.** En `admin_providers_view.dart` (~L388-393), si
    `fetched is AdminProvidersForbidden`, la vista sigue mirando el sello. Que no se vea nada depende de que el oyente
    haya vaciado `_lastApplied` antes del `build`, y hoy es así. Forzar `applied = null` en `build` ante `Forbidden`
    lo haría explícito. (Re-auditoría de R5e, defensa en profundidad, baja.)

Fuera de M24b, vista en la batería final:

18. **HECHO (D-362, `2c40c64d` y `2b494b9c`).** **`NOW` de `test_lastfm_loved_item_store.py` se fija al importar.** Es la línea 26,
    `NOW = datetime.now(timezone.utc)`. Si el fichero se ejecuta más de una hora después de recoger las pruebas,
    `NOW + 1 h` ya ha pasado. Entonces fallan `test_next_batch_excluye_not_before_futuro_y_no_pendientes` y
    `test_has_reservable_por_clase`.
    - Pasó en la batería 2 de M24b: duró 2 h 08 y dio 2 rojas de 2763.
    - Ejecutado solo, el fichero da 22 en verde.
    - Viene de M22b.
    - Arreglo: calcular `NOW` en un *fixture* por prueba. (Prueba frágil, media.)
19. **Acciones de auditoría sin frase.** `settings.audit_retention.changed` sale en crudo en la pantalla de auditoría
    de M24a: «scratch-admin · settings.audit_retention.changed». Pasa lo mismo con `toolchain.ytdlp.update`.
    - Es la reserva genérica `auditGeneric` de `admin_audit_view.dart` (~L128).
    - Desde M24b esta acción se hace desde la app, y `change_summary` trae `retention_days_before` y
      `retention_days_after`. Daría para «changed audit log retention from 730 to 365 days».
    - Visto en el banco de M24b. (Texto de interfaz, baja.)
20. **Esqueleto en la relectura de apertura sin probar.** En `admin_providers_test.dart` (~L973-977), la prueba
    ajustada en R6 deja que el GET de apertura termine sin `gate`. «La primera relectura no enseña el esqueleto» solo se
    comprueba en la del tic de 30 s.
    - Por análisis no aparece el esqueleto: `_lastApplied` se rellena de forma síncrona antes de invalidar.
    - Arreglo: `_repo.gate = Completer<void>()` antes de abrir, y comprobar la lista con la lectura pendiente.
    - (Re-revisión de R6, baja.)

## 50. Restos de la revisión y auditoría de M24d-1 (2026-11-14)

Lo que la re-revisión y la re-auditoría del diff de arreglos encontraron y se decidió **no** arreglar en M24d-1.
Lo que sí se arregló no está aquí: está en el propio commit.

- **`item_count` de un mix todavía puede no coincidir con lo que se ve, por otra causa.** M24d-1 arregló la
  divergencia que provocaba la fusión (`count(*)` crudo contra una lista deduplicada). Queda una **anterior y
  distinta**: `interfaces/http/routes/mixes.py:98-100` descarta las pistas sin metadatos (`if track is None:
  continue`), así que `items` puede ser más corto que `item_count` sin que haya ninguna fusión por medio.
  - Arreglo: decidir cuál de los dos manda — que el recuento cuente solo lo que la ruta va a emitir, o que la ruta
    deje de descartar en silencio — y no tener dos definiciones de «cuántas pistas tiene este mix».
  - (Revisión de M24d-1, H6, informativa. Es previo a M24d.)

- **Una `mix_item` huérfana haría que el recuento caiga a 0, y 0 tiene significado.** No hay clave ajena de
  `mix_item.track_id` a `track` (`0047_mix_generation.py` solo crea el índice `ix_mix_item_track`), así que en
  teoría caben filas huérfanas; el `JOIN track` del recuento nuevo las pierde igual que las pierde la lista, pero el
  0 resultante lo interpretan `personalization/mix_save.py:102-109` y `routes/mixes.py:374` como «la generación ya
  no está». Esquina remota y el resultado es razonable; se anota porque el 0 no es un número cualquiera ahí.
  - (Revisión de M24d-1, H6, baja.)

- **Carrera estrecha al guardar un mix como playlist, preexistente.** `_GENERATION_TRACKS` deduplica por pista viva
  **antes** de que se tome el bloqueo; un merge que confirme entre la lectura y el bloqueo deja dos ítems idénticos
  en la playlist guardada. Existía antes de M24d con la resolución por ítem, y el lote no la empeora.
  - Arreglo: deduplicar **después** de resolver el lote, que ahora es un sitio único y barato.
  - (Auditoría de M24d-1, punto 5, baja.)

- **La transacción del merge atascado sigue sin `statement_timeout`.** El `lock_timeout` del lector evita que se
  acumulen conexiones de oyentes esperando, que era la denegación de servicio; no acorta el merge que las bloquea.
  Cada intento de oyente sigue reteniendo su conexión los 2 s del tope.
  - Arreglo: `statement_timeout` al rol `melora_app`, o en el motor del `api` (`data/engine.py` no lo fija hoy; el
    del worker sí lo tiene, 30 s). Hay que decidir el valor mirando la petición más lenta legítima.
  - (Auditoría de M24d-1, §1 residual, baja por diseño.)

- **La prueba del tope mide tiempo de reloj.** `tests/integration/test_merged_track_writers_lock.py` exige
  `1.5 <= elapsed < 6` s: candidata a intermitencia en una máquina cargada. Si parpadea, afirmar el `SQLSTATE` y el
  hecho de que *no* se cuelga, en vez de la ventana.
  - (Auditoría de M24d-1, punto 3, baja.)

- **La prueba del 409 deja un disparador si el proceso muere.** `test_admin_catalog_duplicates.py` crea
  `FUNCTION`/`TRIGGER` con el motor `owner` y los borra en `finally`; si el proceso se mata en medio, el disparador
  queda en `melora_ci` y rompe inserciones posteriores de `catalog_duplicate_dismissal`. Relacionado con §46.
  - (Auditoría de M24d-1, punto 4, baja.)

## 51. Restos del arreglo de los dos defectos del banco de M24d-1 (2026-11-15)

Lo que la auditoría del arreglo (`13c7eda1`) dejó dicho y **no** se arregló. Ninguno bloquea; los tres son de
experiencia, no de seguridad, y la auditoría cerró con PASS sin vulnerabilidades.

- **El aviso de descarte y el toast global viven a la misma altura (158) y el global se pinta encima.** Si queda
  visible el toast «Merged into …» —que lleva su propia acción «Undo»— justo cuando se descarta un par, el «Undo»
  que el usuario ve es el de la **fusión** y no el del descarte: dos acciones distintas en el mismo sitio de la
  pantalla. Y un toast global **sin** acciones es `IgnorePointer`, así que el toque llegaría al «Undo» de abajo,
  que el usuario no ve.
  - Arreglo: o subir el aviso de descarte cuando haya toast global, o suprimirlo mientras lo haya.
  - (Auditoría de `13c7eda1`, punto 3, baja. Caso estrecho: hacen falta los dos a la vez.)

- **El aviso de descarte no suma `viewInsetsOf(...).bottom`**, que el host de toasts del shell sí suma, así que
  con el teclado abierto quedaría más bajo que un toast del shell. En esta pantalla no hay campo de texto, por eso
  no se ve hoy.
  - (Auditoría de `13c7eda1`, punto 3, baja.)

- **`_reconcileBlocks` no tiene tope de páginas.** Está acotado por el cursor keyset del servidor, que no puede
  retroceder, así que hoy son `ceil(n/25)+1` peticiones; pero un servidor que devolviera un cursor que no avanza
  lo convertiría en un bucle de peticiones. El cliente ya confía en su servidor configurado, así que es
  informativo. Un `if (++pages > 20) break;` lo cierra.
  - (Auditoría de `13c7eda1`, punto 1, informativa.)

## 52. El rol del worker puede insertar filas de catálogo ya redirigidas (medido 2026-11-17)

Medido con una sonda que **lo intenta** y deshace siempre la transacción: `melora_worker` puede insertar una fila
nueva de `artist` con `merged_into_id` ya puesto. El motivo es que el `INSERT` es **a nivel de tabla** —no por
columnas— sobre `artist` y sobre `track`, así que alcanza también a las columnas que añadieron 0070 y 0073.

**No es nuevo de M24d-2: viene de M24d-1.** Desde que 0070 creó `track.merged_into_id`, el worker podía insertar
una pista ya redirigida por el mismo motivo, y nadie lo miró. Lo encontró de pasada el agente de los grants de
0073, y lo confirmé midiéndolo.

Qué significa y qué no:

- **No lo puede provocar un oyente**: es el rol de uno de nuestros procesos, no entrada de usuario.
- **Ningún código lo hace hoy**: el worker inserta artistas con un `uuid4()` y sin `merged_into_id`.
- Lo que falla es **dónde vive la invariante**: «solo la fusión redirige» la sostiene el código, no los
  privilegios. Una fila nacida redirigida sería invisible en los listados y resolvería a otra, sin que ninguna
  fusión lo explique ni el deshacer lo pueda revertir.

Arreglos posibles, por coste:

1. Una prueba de arquitectura al estilo de `test_private_track_writers_lock`: ningún `INSERT` fuera de las
   funciones de fusión nombra `merged_into_id`. Barato y pilla la regresión.
2. Cambiar los `INSERT` de tabla por `INSERT` de columnas para el worker en `artist` y `track`. Más fuerte, pero
   toca migraciones en producción y hay que enumerar columnas que luego crecen.

Anotado y no arreglado: no bloquea M24d-2. **Sigue abierto a 2026-11-17**, con el agujero estrechado por el
guardián de S10b-3 y el cierre real (un grant por columnas) decidido y aplazado: ver **§52.1 y §52.2, al final de
este fichero** (quedaron allí por escribirse después de §56). **No leer este apartado como cerrado sin llegar a
§52.2.**

### 52.1 La auditoría de S10b lo midió y es más ancho de lo que decía este apartado

Dado a la auditoría del milestone, que lo confirmó como **problema de consistencia y no de seguridad** —ningún
valor controlable por una petición llega a `merged_into_id`; haría falta código nuevo o un rol comprometido— y
corrigió dos cosas:

- **No es sólo el worker.** Medido: `melora_app`, que es **el rol que procesa entrada de usuario**, tiene
  privilegio de `INSERT` sobre `artist` **incluyendo la columna `merged_into_id`**. El título de este apartado
  atribuía el agujero al worker; existe también en el rol de la API. No cambia la severidad —sigue haciendo falta
  un escritor que nombre la columna— pero sí el alcance.
- **Lo agravante que no estaba dicho:** el worker puede además insertar `artist_provider_ref`, así que una fila
  **nacida redirigida** podría encaminar las escrituras de un canal hacia un artista muerto o hacia un ciclo, y
  el deshacer no podría explicarlo porque **no hubo fusión** en el diario.

Y abarata el arreglo 1: el ladrillo ya existe. `tests/architecture/test_artist_writers_lock.py` (S10b-3) puede
llevar una segunda regla —ningún `INSERT`/`UPDATE` fuera de las funciones de fusión **nombra `merged_into_id`**—
que pilla la regresión **en los dos roles** sin tocar migraciones de producción. Hoy ese escáner excluye a
propósito `INSERT INTO artist` («fila nueva, no tiene `merged_into_id`»), que es justo el caso que este apartado
demuestra posible.

## 53. Los resolvedores de cadena de fusión no agotan su propio tope (medido 2026-11-17)

Leyendo el diff de S10a-1 (`bb51df03`) frente al de pistas, los cuatro resolvedores de cadena tienen el tope
desplazado en uno, y **no todos en la misma cantidad**:

- El de **lote** (`resolve_live_artist_ids`, y con la misma forma `lock_live_track_ids` en
  `platform/live_track.py`) comprueba `if not pending: return` **al principio** de cada vuelta, así que una
  cadena que se termina de resolver en la última vuelta cae al `raise` final **con el resultado ya calculado en
  la mano**, y además con un mensaje que afirma que la cadena no termina cuando sí terminó.
- El **singular** (`resolve_live_artist_id`, y `acquisition/store.resolve_live_track_id`) necesita una consulta
  más que saltos, para ver el `NULL` del final.

**Los números, medidos** por la revisión de `bb51df03` con un banco propio y cadenas de 17 a 21 saltos — y
**corrigen lo que yo había escrito aquí de cabeza**, que daba 20 y 19: el techo efectivo es **19 saltos en la
singular y 18 en el lote**. Una cadena de 19 la singular la resuelve y el lote lanza. O sea que las dos formas
**no se comportan igual ante los mismos datos**, al contrario de lo que afirma el docstring del lote.

Es un recordatorio barato de lo de siempre: leer un bucle y contar sus vueltas de cabeza no es medirlo.

**Por qué no se arregla ahora:** el 20 es un número arbitrario cuyo único cometido es que un dato corrupto no
cuelgue la transacción, y las funciones de fusión comprimen las cadenas a **un** salto, así que el caso sólo se
alcanza con datos ya corruptos — donde fallar explícito es la respuesta correcta de todos modos. Y el de artistas
se escribió igual que el de pistas **a propósito**: cambiar sólo uno de los cuatro dejaría dos semánticas en el
mismo proyecto, que es peor que un desplazamiento de uno.

Si algún día se arregla, se arreglan **los cuatro a la vez** y se documenta el tope como «saltos que se
resuelven», que es lo que uno cree que significa al leerlo.

**Ahora son cinco, y el quinto no tiene el desplazamiento: lo decidí yo y contradice el párrafo de arriba**
(2026-11-17). En el encargo de S10b-1 le dije al agente «no heredes el fallo», y `platform/live_artist.py`
comprueba `if not pending` **al final** de la vuelta con `range(_MAX_MERGE_HOPS + 1)`, así que resuelve los 20
saltos y su tope efectivo es **el mismo en singular y en lote** (la singular delega en el lote). O sea que creé
exactamente las dos semánticas que este apartado llamaba «peor que un desplazamiento de uno».

Lo mantengo así, y el motivo es que el argumento de uniformidad se escribió cuando **ninguno** de los cuatro era
correcto: entonces «cámbialos todos o ninguno» era la postura sensata, porque no había a qué converger. Ahora hay
un ejemplar correcto y escrito, con su comentario explicando el `+1`, así que el arreglo de los otros cuatro pasa
de rediseño a copia. Lo que **no** se puede hacer es dejarlo sin decir: quien lea los cinco verá dos formas, y
sin este párrafo parecerá un descuido en vez de una dirección.

Corolario para cuando se arreglen los cuatro: el de referencia es `platform/live_artist.py`, y el mensaje del
`raise` final de los otros cuatro afirma hoy que la cadena no termina **en casos en que sí termina**, que es la
mitad menos obvia del defecto.

**Precisión medida por la revisión de S10b (2026-11-17), porque este apartado se puede leer mal:** con un banco
de cadenas de 0 a 24 saltos, `live_artist.lock_live_artist_id(s)` resuelve **20** saltos y lanza en el 21, y
`live_track.lock_live_track_id(s)` resuelve **18** y lanza en el 19 — igual en su singular y en su lote. O sea
que el **«19 en la singular»** de arriba es de `acquisition/store.resolve_live_track_id`, **no** de
`lock_live_track_id`, que queda **dos** por debajo de su constante y no uno. Son cinco funciones con tres techos
efectivos distintos para la misma constante de 20.

Y una debilidad de la prueba que lo fijaba, **ya arreglada el mismo día** (`ee7a9046`):
`test_el_tope_es_el_mismo_en_singular_y_en_lote` pasaba al lote una lista de un solo elemento, que es
literalmente lo que hace la singular, así que **no comparaba dos comportamientos**. Ahora hay dos **lotes
mixtos** —20 junto a 0, y 20 junto a 21—, y el segundo comprueba además que el mensaje señala al origen correcto.

Queda un resto de nombre, no de cobertura: esa prueba ya sólo ejercita la singular, así que **su nombre afirma
una comparación que no hace**. El lote lo cubren los dos mixtos.

## 54. Restos de la revisión y la auditoría de S10a-1 (2026-11-17)

Las dos pasaron **sin bloqueantes**. Lo que se cerró en el mismo milestone va en el commit de cierre; aquí queda
lo que se decidió no tocar, con el motivo.

### 54.1 Una adquisición más del pool por cada ficha de artista

`routes/catalog.py`: la resolución del artista vivo abre su propia conexión antes del bloque que la ruta ya
abría, así que cada visita a una ficha de artista hace **dos** adquisiciones del pool en vez de una. No se
fusionan porque el primer uso del id vivo —`get_artist_with_albums`— va por el store del catálogo y ocurre
**antes** de ese bloque, así que juntarlas obligaría a reordenar el handler.

No es un agujero, es presión de pool, y el margen del pool es un recurso compartido entre usuarios. Se anota
porque la ficha de artista es de las rutas más visitadas. Si alguna vez se arregla, el cambio es mover la lectura
del store dentro de la conexión que ya se abre, no añadir una tercera.

### 54.2 El agujero §52 probablemente permite un **ciclo**, no sólo una cadena

Sospecha de la auditoría, **no confirmada contra la base**: un `INSERT` multifila del rol del worker con X→Y e
Y→X pasaría la clave ajena (se comprueba al final de la sentencia) y el `CHECK` sólo prohíbe el autociclo. O sea
que el agujero de §52 no se limita a insertar una fila ya redirigida: permitiría construir un ciclo.

Impacto si se confirma: la ficha de ese artista responde **503 permanente**, a dos consultas por intento. Pequeño
y acotado, y del dominio de §52 y no de la pieza que lo descubrió. **Queda para la auditoría de seguridad del
milestone**, junto con §52, y lo primero que hay que hacer con él es **medirlo**, porque hoy es una hipótesis.

### 54.3 Los ladrillos del sembrador no comprueban la base

`tests/integration/seed_merged_artist.py`: las dos formas y `sembrar` llaman a `exigir_base_de_pruebas`, pero los
ladrillos exportados (`insertar_artista`, `insertar_pista_de`, `insertar_referencia`) no. Una pieza posterior que
los invoque con su propia conexión se salta la guarda.

No se arregla dentro de S10a-1 para no ampliar un encargo en vuelo. Lo barato es mover la comprobación a los
ladrillos; se hará en la primera pieza que necesite tocar el sembrador por otro motivo.

### 54.4 Para cuando el resolver de **lote** llegue a una ruta

Nota de la auditoría para S10a-4 y las siguientes: `resolve_live_artist_ids` consulta con `ANY(:ids)` **sin cota
propia**. En este commit no lo usa ninguna ruta, así que no hay nada que acotar; en cuanto una ruta le pase una
lista de ids **que venga del cliente**, el tope de ese lote hay que mirarlo entonces y no antes.

**CERRADO (2026-11-17).** El caso llegó en S10a-3: `POST /me/listens` le pasa los artistas del contexto de todo
el lote. Medido, y confirmado por las dos puertas: el cuerpo acota a **50 ítems** (`MAX_ITEMS`, más un tope
global de 64 KiB), los ids se deduplican dentro del resolver, y el coste depende de la **profundidad de las
cadenas** y no del número de ítems — una consulta de clave primaria en el caso normal, ~20 en el peor, bajo el
limitador de la ruta. No hubo que inventar ninguna cota ni añadir ninguna.

### 54.5 El oráculo de existencia, decidido: se deja

Antes, un id de artista fusionado y un id inventado respondían **lo mismo** (404); ahora el fusionado responde
200 con `redirected_from`, así que la ruta distingue «existió y se fusionó» de «nunca existió».

Se deja, con dos motivos medidos por la auditoría: los ids de artista de producción son `uuid4`, así que sólo se
puede sondear un id que ya se tenía — y si se tenía, vino de una respuesta de catálogo donde el artista ya era
público; y lo que se filtra es que **un administrador fusionó dos entradas**, sin decir quién ni cuándo, que es
curación del catálogo compartido y no actividad de ningún usuario. Cerrarlo exigiría romper §2.6 a cambio de
nada medible.

## 55. Restos de la revisión y la auditoría del diff completo de S10a (2026-11-17)

Las dos puertas en **PASS** sobre `bb51df03..c553bb46`, sin bloqueantes. Lo que se arregla va en el commit de
cierre; esto es lo decidido y **no** tocado.

### 55.1 Un dato corrupto tumba el lote entero de 50 escuchas: se deja

Si una cadena de artistas está corrupta, el resolver lanza, y como la llamada está dentro de la transacción de
`POST /me/listens`, **se cae el lote de 50 escuchas** en vez de degradar ese ítem a `other`.

Mi primer impulso fue degradar por ítem: una escucha perdida no se puede reenviar. **La revisión me corrigió con
un argumento mejor:** es **la misma semántica que ya tienen las pistas**, y tener dos comportamientos distintos
para el mismo fallo es peor que el fallo. La precondición, además, es dato ya corrupto (§52) y no una condición
alcanzable por un cliente.

Si algún día se cambia, se cambian **las dos clases a la vez**, no sólo los artistas.

### 55.2 El radio de alcance que abrió una instrucción mía

Pedí resolver el salto en `resolve_catalog_artists` como «defensa barata», porque ese id sale al cliente y por
§52 podría hacerle abrir una página que da 404. El efecto secundario, que señaló la auditoría: esa función la
usan **cinco caminos de lectura compartidos** (búsqueda, resumen de biblioteca, seguidos externos, página externa
de artista y el unfollow externo), así que una referencia envenenada daría **503 a cualquiera que pase por ahí**.

**Comprobado por mí**, que era el único hecho que la auditoría dejó sin verificar: los cinco caminos capturan el
error. El de la página externa lo hace a través de `lookup_or_problem`
(`routes/external_pages.py:956-973`), que responde **503 con cuerpo de problema**, no un fallo de servidor. O
sea que el peor caso es una degradación visible y acotada, no una caída.

Se deja. Queda escrito porque la defensa fue mía y su coste también, y porque conviene que quien lea esa función
sepa cuántas rutas dependen de ella.

### 55.3 La dirección inversa del mapeo canal↔artista no concuerda

Sospecha de la revisión, no confirmada: `resolve_catalog_artists` ya salta (canal → artista vivo), pero su
inversa, `channels_of_artist` / `browse_ids_of_artists`, filtra por `artist_provider_ref.artist_id` **sin
salto**. En la forma §52 —una referencia creada sobre un artista ya redirigido— un `followed_external_artist`
podría **sobrevivir** a un unfollow, y el artista seguiría apareciendo como seguido en la página externa.

Fuera del alcance de S10a **porque 0074 reapunta `artist_provider_ref`** al superviviente (§4.4 de la
especificación). O sea que esto sólo es alcanzable por el agujero §52, y lo primero que hay que hacer con él es
lo de siempre: medirlo. Para la pieza de la fusión, no para una de lecturas.

### 55.4 El `PUT` del follow no dice al cliente con qué artista se quedó

La ficha de artista devuelve `redirected_from`; el `PUT` de seguir devuelve sólo la fecha. Un cliente que siguió
con el id viejo se queda ese id en su estado local, y el siguiente listado de seguidos trae el del superviviente:
puede quedar una tarjeta fantasma hasta recargar.

Es contrato de cliente, no defecto de servidor. **Va con las piezas de cliente C7/C8/C10**, que son las que
tienen que decidir si quieren el campo o si les basta recargar.

### 55.5 El historial crudo sigue emitiendo el id del absorbido

`routes/history.py` emite el `context.id` tal cual. Es **coherente** con que las filas de `listen` no se
reescriben y con que la ficha de artista redirige, y el criterio de S10a-4 hablaba sólo de «escuchado hace
poco». No se toca; queda dicho para que no parezca un olvido.

## 56. Restos de S10b-2a (2026-11-17)

### 56.1 La guarda de nombre compara con el absorbido y escribe en el vivo

`catalog/artist_identity.record_youtube_music_ref_if_absent` compara el crédito del canal con el
`name_normalized` del artista primario de la pista **antes** de llamar a `record_ref_for_artist`, que ahora
resuelve al artista vivo. O sea que la guarda juzga un nombre y la escritura va a otra fila, cuyo nombre
normalizado podría diferir.

**No se arregla aquí** porque es otra pieza, y porque con un merge de duplicados los dos nombres *deberían*
coincidir — pero eso **no está verificado**, y es justo la clase de suposición que este milestone ya ha
desmentido dos veces. Quien lo retome tiene dos salidas: mover la guarda detrás de la resolución, o declarar
explícitamente que la guarda es sobre el artista pedido y no sobre el escrito.

### 56.2 Mi inventario de escritores estaba incompleto: faltaba un llamador

§5.1.5 de `m24d-merge.md` dice que medí cinco escritores vivos. El agente de S10b-2a encontró un **tercer**
llamador de `resolve_artist_for_insert` que yo no había nombrado: `catalog/album_refresh_apply.py:255`. No tuvo
consecuencia —el bloqueo dentro de la función lo cubre igual, que es justo la ventaja de haberlo puesto ahí y no
en los llamadores—, pero el inventario que presenté como «medido» no lo era del todo.

Lo que cambiaría la próxima vez: medí los **literales de escritura** (`INSERT`/`UPDATE` sobre columnas de
artista) y eso encuentra los escritores, no los **llamadores** de la función que les da el id. Son dos búsquedas
distintas y hacen falta las dos.

### 56.3 Una sustitución `autouse` del bloqueo, acotada pero contagiosa

`tests/unit/test_artist_backfill.py` sustituye `lock_live_artist_id` por la identidad con una fixture `autouse`,
porque sus 6 pruebas usan una conexión falsa que no responde a la consulta del bloqueo. Está acotada al fichero y
documentada, pero deja a esas 6 sin detectar que el relleno escriba sobre un absorbido (la red de eso está en
`test_confirmed_match_artist_ref.py`).

El riesgo no es el fichero, es la propagación: cualquier prueba unitaria futura que pase por esas funciones con
conexión falsa necesita lo mismo, y repetir la sustitución es más fácil que hacer que el doble responda. El
docstring de la fixture dice qué cuesta y pide lo segundo.

### 56.4 La rama `winner` de `resolve_artist_for_insert` solo tiene red con doble

Las pruebas de integración de S10b-2c cubren el camino `known` (la referencia de canal apunta a un absorbido) y
`record_ref_for_artist`. La rama **`winner`** —la que se alcanza cuando el `INSERT ... ON CONFLICT DO NOTHING` no
inserta porque otra transacción metió la referencia **entre** la comprobación de `known` y el `INSERT`— solo está
cubierta por una prueba unitaria con doble.

**No se forzó a propósito, y la decisión es correcta:** sembrarla sin una carrera real exigiría parchear la
función, y entonces la prueba demostraría que el parche funciona, no que el código lo hace.

Cuando se escriba la prueba de concurrencia de I6 ya habrá dos conexiones montadas, y con ellas esta rama se
alcanza de verdad: A inserta la referencia mientras B está entre las dos sentencias. Apuntado aquí porque **no es
parte de la carrera del MBID** y se perdería si se deja sólo como una línea de I6.

### 56.5 `sembrar` no limpia entre pruebas, y eso no está dicho donde se usa

El sembrador compartido `tests/integration/seed_merged_artist.py` lo usan ya ocho ficheros. La red de
concurrencia del borrado (2026-11-17) descubrió **midiéndolo** que `sembrar` **no limpia entre pruebas**: con un
canal fijo, la segunda siembra del mismo fichero choca con `pk_artist_provider_ref`. Lo resolvió derivando el
canal del uuid del usuario, que es correcto.

**Lo que conviene arreglar** es que ese hecho no está escrito en el sembrador, así que cada fichero nuevo lo
descubre chocando. Dos salidas: decirlo en su docstring (barato), o que `sembrar` limpie lo que siembra (mejor,
pero hay que comprobar que ningún fichero existente depende de que no lo haga).

### 56.6 El rol del worker no sirve para probar las rutas de follow

Medido en la misma pieza: la fixture `engine` que varios ficheros de integración importan de
`test_musicbrainz_t7.py` es **el rol del worker**, y ese rol **no tiene permiso sobre
`followed_external_artist`**, que `delete_external_follows` necesita. Copiarla para probar una ruta de follow da
un fallo de permisos que parece un defecto del código.

La pieza añadió su propia fixture con `create_app_engine`, que es el rol con el que corren esas rutas de verdad.
Conviene que la fixture compartida diga de qué rol es, porque se está importando por comodidad a ficheros cuyo
camino no corre con ese rol.

### 52.2 NO cerrado: el guardián **estrecha** el agujero, y el cierre real es un grant por columnas

**Escribí «CERRADO» y lo retiro**, porque las dos puertas del re-cierre lo midieron y no lo es. Dejo el error
dicho porque es instructivo: el guardián me pareció cierre porque **se pone rojo cuando lo pruebas**, y verlo
saltar demuestra que caza lo que caza, no que cace todo.

**Formas que escriben `merged_into_id` y la regla NO ve** (medido por la revisión y la auditoría ejecutando el
propio escáner; cada una cuenta 0):

| forma | por qué se escapa |
|---|---|
| `UPDATE artist a SET merged_into_id = …` y `UPDATE artist AS a SET …` | el alias rompe el patrón. **Es la forma realista** |
| `UPDATE ONLY artist SET merged_into_id = …` | igual |
| `INSERT INTO artist AS a (id, merged_into_id)` | igual |
| `INSERT INTO "artist" (id, merged_into_id)` | tabla entrecomillada |
| `INSERT INTO artist VALUES (:id, :name, :merged)` | **sin lista de columnas**: no hay nombre que buscar |
| `UPDATE artist SET name = (SELECT … WHERE …), merged_into_id = :b` | el `WHERE` de la subconsulta corta el lookahead |
| `COPY artist (id, merged_into_id) FROM STDIN` | no es `INSERT` ni `UPDATE` |
| f-string con interpolación antes de la columna, o SQL en **dos variables** sumadas | el escáner mira literales, no composición |

Cuenta 1 donde no debería —`UPDATE log SET note = merged_into_id`, que sólo lee— y eso es **fallo cerrado**:
obliga a una entrada en la lista, no deja pasar nada. Tolerable.

Dos cosas más, y la segunda no es del regex:

- **La ceguera a alias la tiene igual la primera regla**, y **predata** esta pieza: el patrón venía así de
  S10b-3. Arreglar una sin la otra dejaría dos criterios.
- **El escáner sólo mira `src/melora`.** `scripts/` y `tools/` quedan fuera, y ya hay un caso real:
  `scripts/seed_real_tracks_for_m12.py` nombra `merged_into_id` (de `track`) y la regla no lo ve.

**Y el punto que de verdad zanja esto:** el agujero de §52 es **de privilegios**, y un escáner estático sobre
nuestro código no puede cerrar un privilegio. El cierre real es sustituir el `GRANT INSERT ON artist` a nivel de
tabla por un **`GRANT INSERT (<columnas sin merged_into_id>)`**, para `melora_app` (migración 0022) y para el
worker (0047). PostgreSQL lo soporta, y entonces el agujero **desaparece** y el guardián pasa a ser la red
secundaria, que es su sitio.

**Decisión (mía, 2026-11-17):** no se hace ahora. Toca privilegios en migraciones de producción y obliga a
enumerar columnas que luego crecen —el motivo que §52 ya daba para no elegir esa vía—, y M24d-2 tiene por delante
la 0074. Pero **no se puede dejar escrito como cerrado**, que es lo que estuvo a punto de pasar: quien lea «ningún
`INSERT` nombra la columna» confiará en una barrera que se salta poniendo un alias. Lo que sí se hace ahora es
**acotar el regex a las formas medidas, extenderlo a `scripts/` y `tools/`, y declarar sus límites en el docstring
de la segunda regla**, que hoy no declara ninguno — justo lo que invita a leerlo como cierre total.

**Lo que la pieza sí consiguió, y era la mitad que importaba**

El guardián de S10b-3 (`tests/architecture/test_artist_writers_lock.py`) lleva una **segunda regla**, por columna
y no por tabla, con su propio contador, su propio mensaje y sus propias pruebas de escáner: ningún `INSERT` ni
`UPDATE` de `src/melora` nombra `merged_into_id` salvo los sitios anotados. Detecta la columna en la lista de
columnas de un `INSERT`, y en un `UPDATE`/`DO UPDATE SET` antes del `WHERE`; un `SELECT`, un
`WHERE merged_into_id IS NULL` o un `INSERT ... SELECT` no cuentan.

**Y cierra el punto ciego que defendía el agujero:** el docstring del guardián decía que los `INSERT INTO artist`
quedaban fuera «porque una fila nueva no tiene `merged_into_id`», que es exactamente el caso que §52 demuestra
posible. Esa afirmación está retirada, y el mensaje de la regla explica la **invariante** y no sólo el nombre de
la columna: una fila nacida redirigida es invisible en los listados y resuelve a otra **sin que ninguna fusión lo
explique**, y el deshacer no la puede revertir porque no hubo fusión en el diario.

**La lista de permitidos no es la que yo le pasé, y la diferencia enseña algo.** Supuse que escribían la columna
`catalog/track_merge.py` y `catalog/merge_undo.py`. Medido: las dos sólo la **leen** — la escritura de la fusión de
pistas vive en las **funciones SQL de las migraciones** 0071/0072, que ya estaban excluidas. Los tres sitios que
escriben hoy en `src` no son de `artist`:

| sitio | qué |
|---|---|
| `catalog/search_result_materialization.py` | un `INSERT INTO track` que nombra la columna dándole `NULL` literal |
| `media/artwork_fetch_store.py` | dos `UPDATE artwork SET merged_into_id`: la fusión de **carátulas** |
| `media/artwork_virtual.py` | un `INSERT INTO artwork` que nombra la columna |

O sea que **`merged_into_id` es un nombre de columna que viven tres tablas** (`track`, `artist`, `artwork`), y la
regla, al ser por nombre, mete a `artwork` en la lista con su motivo. Es conservador a propósito: preferible a
distinguir tablas y equivocarse.

~~Cuando llegue el merge de artistas (0074, S11a) hay que anotar su fichero en `_MERGED_INTO_WRITERS`, y **esa
anotación es el sitio donde alguien tiene que leer el motivo**, no sólo añadir una línea.~~

**RETIRADO el 2026-11-18, al llegar 0074: esta instrucción era falsa.** El guardián **excluye `migrations/`** con
motivo escrito en su propio docstring («escriben la columna por definicion; las funciones SQL de fusion de pistas
viven ahi»), así que 0074 **no se escanea nunca** y no hay nada que anotar. Si hubiera seguido mi propia
instrucción, habría encargado una anotación sobre un fichero que la regla no lee —y la anotación habría afirmado
una protección inexistente, que es exactamente el defecto de §56.1.

Lo que queda en pie es el requisito 3 de S10b, que dice lo mismo desde el otro lado: **el escritor real de
`merged_into_id` de artistas vive en una función SQL de migración y el guardián no lo verá jamás.** Eso está
**cerrado por la vía de estar declarado**, no por la de arreglarlo.

## 57. Restos de S11a-2 (2026-11-18)

**57.1 · El empate de `followed_at` no está probado, y es el caso interesante por lo que *no* escribe.** El paso
10 de 0074 mueve el follow de A a B con `followed_at = LEAST(...)` y escribe la fila `updated` del diario sólo
cuando `r.followed_at < existing.followed_at`. Con fechas **iguales** el `LEAST` deja el valor igual y **no hay
fila `updated`**: correcto, porque no hay nada que reponer, pero significa que el undo tiene que ser correcto
ante un diario con `deleted` y **sin** `updated`. Los datos del agente son fechas a 30 días, así que ese camino
no se ejercita. Lo apuntó él mismo como límite, que es lo que hace útil el informe.

**Decisión: la prueba va en la pieza del undo (S11b), no en S11a-2.** El empate importa por lo que obliga al
undo, no por lo que hace el merge, y probarlo donde no se nota no demuestra nada.

## 58. Restos de S11b-3, el undo de artistas (2026-11-18)

Los dos salen de mi revisión del diff, no del informe del agente. Ninguno bloquea M24d-2.

### 58.1 El `track_artist` movido puede chocar al deshacer, y el motivo por el que se aceptó es el equivocado

El manejador #6 (`track_artist` / `updated`) devuelve `artist_id` al absorbido con
`AND artist_id = <superviviente>`. Si en el momento de deshacer **ya existe** una fila
`(track_id, absorbido, role)`, ese `UPDATE` choca con la PK: `unique_violation` → el manejador de 0074 lo traduce
a `P0M23` y **el merge se queda sin poder deshacerse**, no sólo esa fila.

El agente lo detectó y lo aceptó, y hasta ahí bien; **pero su motivo era «el absorbido ya está fusionado, así que
nada inserta filas para él», y ese motivo es falso en este repositorio**:

- §52 documenta y **mide** que el rol del worker puede insertar filas de catálogo **ya redirigidas**, porque sus
  `INSERT` son a nivel de tabla;
- y el sembrador de pruebas tiene una forma dedicada a ese estado, `sembrar_forma_52` en
  `tests/integration/seed_merged_artist.py`, descrita allí como «A fusionado en B pero **conservando** una fila de
  `track_artist`».

O sea que una fila de `track_artist` sobre un artista fusionado es un estado que el proyecto **ya trata como
alcanzable**, y es justo el que rompe este manejador. Lo que sí es cierto es que **ningún código lo hace hoy**
(el resolver sigue cadenas hasta el superviviente), que es lo que lo deja en «anotado» y no en «bloqueante» —
pero por esa razón y no por la otra.

Lo que hay que decidir cuando se toque (y es una decisión, no una limpieza): si la fila ya está, **o** se salta el
`UPDATE` y el crédito se queda en el superviviente, **o** el undo falla. Hoy falla. Saltarlo en silencio pierde
una restauración; fallar bloquea el deshacer entero. Va **a la auditoría de seguridad del milestone**, con la
familia de §52 y §54.2, que es donde vive la causa.

### 58.2 La guarda de la carátula **infiere** el valor copiado — RESUELTO el 2026-11-18 (D-375), y con una vía menos de las dos

**Cerrado:** el paso 9 registra ahora `copied_artwork_id` en el diario y la guarda del undo compara contra eso, así
que es exacta y no lee nada vivo. Salió gratis porque 0074 aún no estaba aplicada en la base del owner.

**Y la «vía 1» de abajo era falsa**, medido al abrir S11c: desalojar no borra la fila de `artwork` ni toca
`artist.artwork_id` —el conserje no escribe nunca en `artist`—, así que la guarda vieja no se rompía por ahí. Lo
que la rompía era sólo la vía 2. Queda como lección: **de dos vías escritas, una era inventada**, y escribirla
sin medirla casi me hizo diseñar una protección (S11c) contra algo que no pasa.

**Queda la misma forma sin arreglar en el camino de pistas** — y el motivo que escribí primero estaba **mal
atribuido**, corregido el 2026-11-18 tras medirlo. La rama `track` / `artwork_id` sigue releyendo
`track.artwork_id` del absorbido vivo, pero esa guarda vive en el `_UNDO_FUNCTION_SQL` de **0074**, que sigue sin
aplicar: cambiarla sería gratis. **Lo que no es gratis es el otro lado:** el paso de carátula del merge de pistas
está en **0071** (líneas 173-180), que **sí está aplicada**, y journaliza `{artwork_id: NULL}` igual que hacía el
de artistas. Así que hacer exacta la guarda de pistas exige tocar 0071 → migración nueva, **y además** las filas
de diario ya escritas por 0071 no llevarían la clave, con lo que las fusiones de pista anteriores seguirían con
la guarda inferencial de todos modos.

La diferencia importa para decidir: **la ventana de 0074 se cierra cuando se aplique en la base del owner**, y la
de 0071 ya está cerrada. Anotado para que quien toque el undo de pistas lo vea y no lo lea como un olvido.

El detalle original, que es lo que explica por qué se decidió:



El manejador #2 (`artist` / `artwork_id`) devuelve la carátula del superviviente a NULL sólo si sigue teniendo la
del absorbido. Pero el diario del paso 9 del merge guarda **`{artwork_id: NULL}`** — el valor *anterior* de B— y
**no guarda cuál copió**, así que la guarda tiene que releer `artist.artwork_id` del absorbido en el momento de
deshacer. Eso la hace frágil por dos vías, no una:

1. el conserje pudo **desalojar** la carátula del absorbido (§4.7.2 de la especificación, hallazgo 2) — es lo que
   el comentario del código ya anota y lo que arregla **S11c**;
2. y el absorbido pudo **cambiar** de carátula después del merge por cualquier otra vía, que S11c no cubre.

En los dos casos la comparación no casa y la carátula copiada **se queda** en el superviviente: un resto, no una
corrupción.

**El arreglo de raíz es más barato que defenderse de las dos vías: que el paso 9 journalice también el valor
copiado**, y entonces la guarda es exacta y no lee nada vivo. Pero eso cambia el **lado del merge**, que ya está
comitado y probado (S11a-3), así que no se hace de pasada: o entra en S11c junto al conserje, o se decide
dejarlo. Anotado para que S11c lo valore **antes** de diseñar su protección, porque podría hacerla más pequeña.

## 59. Los enums de auditoría no tienen quien los vigile (2026-11-18)

En S12 aparecieron **tres** huecos del mismo tipo, cada uno descubierto al tropezar con él:

| pieza | lo que faltaba | qué habría pasado |
|---|---|---|
| S12-0 | `AuditAction.CATALOG_ARTIST_MERGED` y `…_MERGE_UNDONE` | la ruta no puede ni escribir la fila |
| S12-2 | `CatalogKind.ARTIST` | el resumen no se puede construir |
| S12-3 | `AuditResourceType.ARTIST` | la fusión responde `P0M20`: 0074 exige `resource_type = 'artist'` (línea 140) |

**Por qué ninguno saltó:** `audit_event` **no tiene CHECK** sobre `action` ni sobre `resource_type`, así que la
base acepta cualquier texto; las pruebas de las funciones insertan la auditoría con SQL de dueño, saltándose los
enums; y la prueba de estabilidad del enum **enumera lo que hay**, con lo que detecta un valor añadido pero nunca
uno que falta. O sea que el único detector era ejecutar la ruta, y las rutas llegan al final.

**Propuesta, barata y enforcible:** una prueba unitaria que, para cada miembro de `CatalogKind`, exija que existan
`AuditAction` con los valores `catalog.<kind>.merged` y `catalog.<kind>.merge_undone` y un `AuditResourceType`
`<kind>`. Habría cazado los tres el primer día. No se hace dentro de M24d-2 para no mezclar; queda propuesta.

## 60. Restos de la revisión y la auditoría de M24d-2 (2026-11-18)

Las cuatro puertas (revisión A de la migración, B de servicios, C de rutas, y auditoría) dieron **PASS** salvo C,
que declaró **BLOCK** con razón; los dos bloqueantes están cerrados en `67d4ac77`. Lo que queda **anotado y no
hecho**:

### 60.1 La exigencia de auditoría es integridad, no seguridad

Lo aporta la auditoría y lo adopto tal cual, porque cambia cómo hay que citarla: la guarda H2 —que la función
exija su fila de auditoría en la misma transacción— **protege contra defectos de Melora, no contra un rol de
aplicación comprometido**, porque ese mismo rol puede insertar en `audit_event` el texto de acción que quiera y
satisfacer el predicado. No cambia el modelo de amenaza (el rol ya puede llamar la función); lo que evita es que
alguien la cite como barrera de seguridad en un ADR o en una revisión futura.

### 60.2 El worker puede bloquear un deshacer, y §52 no cubre este caso

El worker tiene `INSERT` sobre `artist_provider_ref`. Si tras una fusión inserta una referencia `musicbrainz` para
el artista **absorbido** —que se quedó sin ninguna—, el deshacer intentará devolver la referencia movida y chocará
con `ux_artist_provider_ref_one_mbid` → `P0M23` → `409 merge.conflict` genérico. Es **disponibilidad**, no fuga, y
es de la familia de §52, pero §52 habla de catálogo redirigido y **no** de bloquear el deshacer. Queda dicho aquí
para que no se busque dos veces.

### 60.3 Un par descartado que luego gana un identificador en conflicto no se puede restaurar

La lista con `?dismissed=true` aplica también la exclusión por identificadores distintos, así que un par
descartado al que después le aparece un identificador en conflicto **desaparece de la lista de descartados** y ya
no hay desde dónde restaurarlo. Es simétrico a lo que hace la lista de pistas con sus predicados, así que puede
ser intencionado; lo anoto porque nadie lo decidió explícitamente.

### 60.4 Dos cosas que **medí** y que no hay que volver a investigar

- **El `lower()` del criterio de identificadores se queda.** La revisión sugería quitarlo por coherencia. Medido:
  Postgres emite los uuid **siempre en minúscula**, y los dos únicos escritores de referencias toman el valor de
  `musicbrainz_lookup.mbid`, así que es un **no-op defensivo**. Quitarlo no arregla nada y abriría el caso de una
  referencia escrita a mano en mayúsculas, que hoy el criterio absorbe.
- **Bajar 0073 con filas de diario de artista ya falla a propósito.** La revisión lo dejó como riesgo inferido;
  lo comprobé: el `downgrade` de 0073 recrea el CHECK sin `artist` **y su propio comentario dice que fallar es lo
  correcto**, «no hay que deshacer a ciegas una fusión de artistas». O sea que el escenario está cubierto por
  diseño, no por suerte.

### 60.5 El mapa de tipos del registro confunde dos conceptos

Lo aporta la re-auditoría. `_ALLOWED_KINDS` de `merge_registry.py` es `{"track": "track", "artist": "artist"}` y su
**valor** se usa para dos cosas: el nombre de la tabla del `JOIN` **y** el literal de `WHERE m.kind = '…'`. Hoy es
correcto porque es la identidad, y la inyección está acotada por construcción (lo interpolado es un valor del
literal del diccionario, no la clave). Pero si una tabla se renombrara —`"artist": "artist_v2"`—, el `WHERE`
compararía el `kind` contra el nombre de la tabla y la página saldría **vacía en silencio**.

No se arregla ahora porque cada cambio en este punto del milestone vuelve a pasar por revisión y auditoría, y el
arreglo —validar el `kind` contra un conjunto y mantener el mapa de tablas aparte— cuesta menos que esa puerta.
Queda para quien añada un tercer tipo, que es cuando la identidad deja de ser gratis.

## 61. Lo que el cliente de M24d-2 duplica (2026-11-19)

Las piezas de cliente de M24d-2 dejan tres duplicaciones, todas por el mismo motivo: **lo que había que reutilizar
era privado del fichero de pistas**, y los encargos tenían prohibido tocarlo para no arriesgar una regresión en la
pantalla que ya funciona.

1. **Los widgets auxiliares de la comparación.** `admin_merge_compare_artists_view.dart` lleva copias locales de
   `_Chip`, `_Fact`, `_FullButton` y `_Banner`, privados de `admin_merge_compare_view.dart`. Las dos pantallas
   **deben verse iguales**, así que esta duplicación es la que más riesgo tiene de divergir a la vista: un retoque
   de estilo en una no llega a la otra.

   **Actualización (C8-2):** la pieza de **escritorio** no copió: hizo públicos tres widgets privados de la
   pantalla de pistas de escritorio (`DesktopMergeButton`, `DesktopMergePersist`, `DesktopColumnsSkeleton`) y los
   reutilizó, ahorrando ~110 líneas. El renombrado es puramente mecánico —nombres y `super.key`— y lo verifiqué
   línea a línea. O sea que **el camino bueno ya está probado en este mismo milestone**, y lo que queda raro son
   las copias del **móvil**: son el caso a arreglar, y existe el ejemplo de cómo.
2. **El formato de fecha.** `_date` era privado en la pantalla de pistas, así que el artista estrena
   `AppStrings.mergeArtistDate` sobre el `_month` que ya existía. Ahora hay dos sitios que formatean la misma
   fecha corta con el mismo formato.
3. **Las constantes de paginación.** `_pageSize` y `_minVisiblePairs` están repetidas en los dos controladores de
   estado (`admin_duplicates.dart` y `admin_duplicate_artists.dart`) porque en el de pistas son privadas. Si
   divergen, las dos pestañas paginan distinto y nadie se entera.
4. **El controlador del historial de artistas** (C7-5b) repite **~200 líneas** del de pistas —`refresh`,
   `loadMore`, `undo` y `_reconcileBlocks`— porque los tipos de fila no están emparentados. Es la copia **más
   grande** de las cinco, y `_reconcileBlocks` es lógica con reglas (deshacer un merge posterior desbloquea los
   anteriores): si se arregla un defecto en una copia y no en la otra, una pestaña se comporta distinto de la
   otra. **Esta es la que conviene unificar primero.**
5. **El segmentado.** `_Tabs` y `_TabButton` del historial son copias de los de la pantalla de duplicados, donde
   son privados.

**El total: cinco copias, todas por la misma causa.** Lo que había que compartir era privado del fichero de
pistas, y a los encargos se les prohibió tocarlo para no arriesgar la pantalla que ya funciona. Fue la decisión
correcta pieza a pieza y deja una factura que conviene pagar junta.

**Cuándo tocarlo:** cuando las pantallas de escritorio existan y el milestone esté cerrado, en un encargo propio
que suba lo compartido a un sitio común y **sin cambiar comportamiento**, con la batería del cliente entera como
red. Hacerlo ahora significa editar la pantalla de pistas en medio del milestone, que es exactamente el riesgo que
los encargos evitaban.

**Lo que no es:** no es un defecto visible hoy. Las dos pantallas están comprobadas contra las maquetas y la
batería pasa. Es deuda con fecha de caducidad conocida.

## 62. El historial de **pistas** tira el motivo del merge (2026-11-19)

Medido al escribir la fila del historial de artistas: el servidor **sí** manda `reason` en cada fila de
`GET /api/v1/admin/catalog/merges`, y **`MergeHistoryEntry`, la fila de pistas, no lo modela**. O sea que el motivo
que un admin escribe al fusionar se guarda, se audita y se devuelve, pero la pantalla de historial de pistas no
puede enseñarlo porque el dato se descarta al parsear.

La fila de artistas (`ArtistMergeHistoryEntry`, M24d-2) **sí** lo modela, así que a partir de ahora los dos
caminos son asimétricos: el mismo campo del mismo endpoint se conserva en uno y se tira en el otro.

**No es un defecto de M24d-2** y no se arregla aquí: es anterior, y añadirlo ahora significaría tocar la fila de
pistas y su pantalla en mitad del milestone. Pero conviene cerrarlo pronto, porque el motivo es justo lo que
explica *por qué* se fusionó algo cuando alguien revisa el historial meses después — que es para lo que se pide.

**Al cerrarlo, decidir también si se enseña**, no sólo si se parsea: el motivo lo escribe un admin y lo leen otros
admins, nunca los oyentes.

## 63. Lo que dejaron las tres revisiones y la auditoría de M24d-2 (2026-11-19)

Las cuatro puertas dieron **PASS**. Esto es lo **no bloqueante** que midieron, con lo que vale cada cosa.

### 63.1 El contador se descuadra si el descarte falla después de deshacerlo (medido)

En los **dos** controladores (`admin_duplicates.dart` y `admin_duplicate_artists.dart`): si el admin pulsa «Undo»
—que ya hace `total + 1`— y **luego** llega el fallo del `dismiss` que estaba en vuelo, el `.then` suma **otra
vez**. Resultado: el contador queda **una unidad alto** y una fila que el usuario ya restauró aparece marcada como
fallida.

**No es regresión de M24d-2:** el código de pistas es idéntico y anterior; la copia de artistas lo hereda. Por eso
está aquí y no se arregló en el milestone — pero conviene cerrarlo **en los dos sitios a la vez**, que es
justamente el argumento de §61.

### 63.2 El controlador de duplicados de artistas es una copia casi línea a línea (medido)

`AdminDuplicateArtistsController` (398 líneas) repite `refresh`, `loadMore`, `_fresh`, `_topUp`, `dismiss`,
`finishLeaving`, `undo`, `retryUndo`, `_undismiss`, `_bringBack`, `_showUndo` y `_cancelUndoFor` del de pistas.
**§61.3 sólo anotaba sus constantes**, así que esto amplía la factura: es comparable en tamaño a la del historial,
que §61.4 marca como la primera a unificar. Y **ya hay divergencia**: `isForbidden` e `isEmpty` existen sólo en el
estado de artistas, así que un `403` en la pestaña de pistas cae en el error genérico y en la de artistas tiene su
propio estado, con el mismo repositorio devolviendo lo mismo para las dos.

### 63.3 Sospecha con receta: una clave huérfana puede dejar la lista «vacía» con filas dentro

`refresh()` conserva `leaving` mientras la lista nueva ya no trae los pares descartados, así que una clave puede
quedarse en `leaving` **sin fila**. Entonces `isEmpty` —que compara `pairs.length == leaving.length`— puede dar
`true` **con un par visible**, y `_topUp` cuenta uno menos y pide página de más.

**Hace falta que un `refresh()` caiga en medio de una animación de salida**, por ejemplo descartar un par mientras
otro fusionado todavía sale. **La prueba que lo zanja**: `leaveAfterMerge(P)` + `dismiss(Q)`, luego
`finishLeaving(P)`, y comprobar `isEmpty == false` y que no queden claves de `leaving` fuera de `pairs`.
**Está sin medir**; se mide antes de arreglarlo.

### 63.4 Un fallo de carga deja pegado el `redirected_from` anterior (medido, patrón heredado)

La rama de fallo de `loadArtist` no limpia `artistDetailArtist`, `artistDetailBrowseId` ni el nuevo
`artistDetailRedirectedFrom`, así que `browseIdForRoute` podría devolver el canal de la carga anterior **mientras
el estado está en error**. Sin síntoma si la pantalla comprueba el estado antes de usarlo, que es lo que hace hoy.
Patrón anterior a M24d-2.

### 63.5 El `403` sólo se dice con su nombre en la lista (medido)

En la lista de candidatos un `403` tiene texto propio; en la **vista previa**, el **historial** y los **descartes**
se colapsa en el fallo genérico. La decisión la sigue tomando el servidor y la acción no ocurre: lo único que se
pierde es el mensaje específico.

### 63.6 Dos aserciones duras en las pantallas de comparar (medido por la auditoría)

`byId[survivorId]!` en las dos pantallas de comparar artistas. Si la vista previa devolviera un
`suggested_survivor_id` que no sea ninguno de los dos del par, el `!` **lanza** y la pantalla rompe en vez de
degradar. Hoy no puede pasar —I7 afirma que el superviviente es uno de los dos—, así que es **endurecimiento**, no
defecto. Se señala porque es **la misma clase de suposición** que causó el defecto del `blocked`.

### 63.7 No hay índice para el recuento nuevo, y la premisa vieja ya caducó (medido)

`0006_catalog.py` dice explícitamente que **no** se añade índice sobre `track.primary_artist_id` porque «ninguna
de las tres consultas de M6 filtra `track` por artista». Esa premisa la invalidó la vista previa y ahora más la
lista: el subselect del recuento corre **~100 veces por página** (las dos caras de hasta 50 pares), y sin índice
cada una es un recorrido de `track`.

**Aceptable hoy y con fecha de caducidad:** con las 13 pistas reales es ruido, pero el coste crece con el tamaño
de `track`, no con el de `artist`. El remedio, ya escrito:
`CREATE INDEX ix_track_primary_artist_live ON track (primary_artist_id) WHERE merged_into_id IS NULL`, parcial
porque es la forma exacta de la consulta, **y actualizar la nota de 0006** para que no siga afirmando lo
contrario. Lo confirma un `EXPLAIN (ANALYZE, BUFFERS)` de la consulta con 100 ids, mirando si el nodo interior
sale como `Seq Scan on track` con `loops=100`.

### 63.8 El aviso de descarte es genérico, y con uno pendiente en cada pestaña se vuelve ambiguo

Lo trajo la re-auditoría. El texto del aviso **no nombra el par ni el tipo**, y sólo se muestra uno a la vez
(manda el de la pestaña abierta). Si el visible caduca y el otro ocupa su hueco, los dos avisos son
**indistinguibles**.

**El efecto está acotado y es reversible**, y esto es lo que lo baja de defecto a mejora: al pulsar «Undo» la vista
**conmuta a la pestaña del par**, así que el admin ve cuál ha restaurado, y el par restaurado es siempre el
correcto —no por cuidado, sino **por construcción**: `undo()` no recibe el par, lo toma del estado de su propio
controlador, así que una acción cruzada entre pestañas es imposible—.

Relacionado y de la misma familia: la clave del aviso es el identificador del par **sin prefijo de tipo**. Si los
dos espacios de identificadores coincidieran en una cadena, lo único que se perdería es la reanimación del aviso
al conmutar de pestaña. **No está medido** si esos formatos pueden colisionar entre tipos.

### 63.9 El `403` de la pestaña de **pistas** sigue mintiendo (medido, anterior a M24d-2)

Con el texto de 06e puesto en artistas, queda a la vista que **pistas no distingue el `403`**: `DuplicatesState`
no tiene `isForbidden`, y en `fetchTrackPairs` cualquier resultado que no sea la página cargada pasa a `failed`.
Así que un `403` en Tracks dice **«Check your connection…»**, que es falso. El repositorio **sí** devuelve el
resultado de prohibido para los dos tipos.

**No es regresión de M24d-2** —pistas nunca lo distinguió— y cerrarlo toca el estado de pistas, fuera de esta
entrega. **La receta, ya medida:** añadir `isForbidden` a `DuplicatesState`, rellenarlo igual que hace
`admin_duplicate_artists.dart`, y sustituir el `isForbidden: false` fijo de `admin_duplicates_view.dart` por el
del estado, **mirando también el escritorio de pistas**, que no se revisó.

### 63.10 Dos huecos de prueba que los arreglos dejaron dichos

1. **El paso del tipo al historial desde el escritorio no tiene prueba.** En móvil sí se comprueba que abrir el
   historial desde Artists lo abre en Artists; en escritorio sólo se comprueba que el historial **acepta** el
   parámetro, no que la vista de duplicados **se lo pase**.
2. **«Merge history» desde Tracks abre en Tracks» no se vio en rojo**, porque es el valor por defecto y no hay
   nada que mutar para romperla. Queda como prueba de contrato, no de vigilancia; conviene saberlo antes de
   confiar en ella.

### 63.11 `load_artist_summaries` no exige artistas vivos (medido, sin consecuencia hoy)

`_ARTIST_SUMMARIES_SQL` no lleva `a.merged_into_id IS NULL` (el de la vista previa sí). Es seguro porque las ids
vienen del CTE de candidatos, que ya exige artistas vivos; pero **quien reutilice esa función desde otro sitio
obtendría absorbidos**.

### 63.12 Abrir el historial en artistas pide además la página de pistas, que nadie ve (medido)

Lo trajo la **re-revisión**. El `IndexedStack` del historial construye **siempre** la pestaña de pistas, sin la
puerta que sí tiene la de artistas, así que abrir el historial con `initialKind: artist` dispara también un `GET`
del historial de **pistas** detrás de una pestaña oculta. La pereza quedó **asimétrica**: existe para artistas y
no para pistas, que antes era siempre la pestaña de entrada y ahora no.

**Impacto:** una petición de más al abrir desde Artists, sin efecto visible. **Y las pruebas nuevas no lo verían**:
afirman que el cursor de artistas se pidió una vez, pero **no** que el de pistas quedara sin pedir —la prueba vieja
de la pestaña por defecto sí lo hace—.

**No se arregla en esta entrega, y el motivo es el gate, no la pereza:** la puerta es una línea, pero cualquier
línea nueva obliga a **otro ciclo de revisión y auditoría** sobre el árbol entregado
(`.claude/rules/milestone-gates.md`), y eso cuesta más que una petición invisible en una pantalla de
administración. **Remedio cuando se toque:** la misma puerta para la pestaña de pistas, y añadir a las pruebas
nuevas la afirmación de que el otro tipo **no** se pidió.

### 63.13 Con dos descartes pendientes, la barra de cuenta atrás se reinicia al conmutar (medido)

También de la re-revisión, y **no es el caso que anota §63.8**: éste no necesita ninguna colisión de
identificadores. La barra del aviso es una animación que arranca al crearse su widget, y la clave del aviso es el
identificador del par **ganador**; así que con un descarte pendiente en **cada** pestaña, cambiar de pestaña cambia
la clave, nace un widget nuevo y la barra **empieza desde el 100 %** aunque a esa ventana le queden décimas.

**Con un solo descarte pendiente no ocurre** —el widget sobrevive al cambio de pestaña, que es justo lo que
arregló el commit—. **Impacto:** la barra miente sobre el tiempo que queda. Sin acción cruzada posible, por lo
dicho en §63.8.

### 63.14 El selector inerte del caso bloqueado se pinta igual que el activo (sospechado)

En móvil, con el caso bloqueado el selector «Keep this one» queda sin acción, pero **el único cambio es
semántico**: visualmente sigue igual que cuando funciona. Un control que parece vivo y no responde choca con
`.claude/rules/ui-feedback.md` §1.

**Hay contexto alrededor** —el aviso de arriba explica que son artistas distintos y «Merge» está apagado—, así que
no es un callejón sin explicación. **La salida barata, si se toca:** atenuar sólo el radio, **sin** tocar las
insignias ni la fila «Added», que están decididas y en móvil se conservan a propósito. No reproducido en pantalla.

## 64. Dos cosas que encontró mi recorrido por el emulador de M24d-2 (2026-11-19)

Ninguna de las dos es del milestone y ninguna se arregló: entran aquí con su medición para cogerlas cuando haya un
milestone abierto que ya vaya a pasar por revisión y auditoría.

### 64.1 El recuento del hub no se rehace al volver a Perfil

**Medido.** Con el servidor en 4 pares, descarté los dos de artistas **por API** y la fila del hub pasó a «2
possible duplicates», correcto. Al **restaurarlos** (también por API) y navegar Home → Perfil dos veces, la fila
**siguió diciendo 2** con el servidor ya en 4.

**Lo que esto significa y lo que no.** El número **no se consulta solo**: se rehace porque alguna acción lo
invalida, y eso ocurre en **nueve sitios**, todos dentro de la aplicación (descartar, deshacer el descarte,
fusionar y deshacer, en los dos tipos y desde las dos pantallas). Por eso bajó a 2 cuando toqué: lo que lo
disparó fue una acción mía en la app, no el cambio por API. Un cambio hecho **desde fuera** —otro administrador,
otro dispositivo, otra sesión— no lo invalida nadie, y el número queda viejo. `duplicatesCountProvider` es
`FutureProvider.autoDispose`, así que se rehace cuando nadie lo mira; la pestaña de Perfil parece mantenerse viva
en la shell de navegación, y entonces nunca deja de mirarse.

**Lo que sí cambió M24d-2 y lo que no.** La pieza hizo dos cosas: que el número **sume los dos tipos**, y que las
acciones **sobre artistas** también lo invaliden (antes no existían). Lo que **no** se tocó es que nada lo refresque
al entrar en Perfil, que es el hueco de arriba. **Salida barata:** invalidar el provider al entrar en esa pantalla.

### 64.2 Un artista sin audio descargado no tiene ficha, y eso es lo que tapa la redirección

**Medido.** Los cuatro artistas de los dos pares reales (Guns N' Roses y Wind Rose, fusionados o no) dan **404**
con «No existe un artista con ese identificador»; Avantasia da 200. **Primero lo atribuí a los álbumes y era
falso:** el 404 lo lanza no encontrar la **fila del artista**, antes de mirar ningún álbum. La condición real es
`artist_visible_sql`: el artista debe tener alguna pista con audio **disponible**. Medido en la base, Guns N'
Roses y Wind Rose tienen **3 pistas y 0 con audio**; Avantasia, 115 y 90.

**No es de M24d-2.** Ese criterio ya estaba en `0be6f34a` (M9), con los mismos dos `state = 'available'` y sin
mención a fusiones; lo único que M24d-2 añadió al predicado es excluir a los artistas **fusionados**.

**Por qué queda anotado.** Es lo que impide ver la redirección del artista absorbido en la instancia del owner, y
conviene saberlo antes de interpretar un 404 ahí como defecto del merge. **No es un enlace roto:** comprobado en
la aplicación, buscar «Guns» no ofrece ese artista entre lo que hay en el servidor, sólo como resultado externo
descargable. O sea que el comportamiento es coherente y probablemente deliberado; si alguna vez se quiere que un
artista con pistas sin descargar tenga ficha, es una decisión de producto del owner, no un arreglo.

### 64.3 El aviso de «Merged into…» se va de la pantalla contigo y tapa dos filas (anterior, medido en los dos tipos)

**Medido.** Al fusionar y volver atrás antes de que el aviso caduque, éste sigue flotando sobre la pantalla de
**Perfil**, encima del panel de administración, tapando «Server settings» y «Audit log» hasta que se retira solo.

**No es de los artistas ni de M24d-2:** repetido con una **pista**, pasa exactamente igual —«Merged into Lay All
Your Love On Me», con su «Undo», en la misma posición—. Es el aviso global de la aplicación, que sobrevive a la
navegación; eso tiene una ventaja real (se puede deshacer después de salir de la pantalla) y el coste de tapar
contenido en una pantalla más llena.

**Por eso no se toca aquí:** cambiarlo toca el sistema de avisos de toda la app, no esta pieza, y antes hay que
decidir qué se quiere —que el aviso muera al salir de su pantalla, o que se aparte del contenido—. Es una decisión
del owner.

## 65. Lo que deja la 0075, el endurecimiento del diario (M25 P1, 2026-11-19)

1. **Un hueco en el espejo del diario es ahora permanente, y eso no estaba dicho en ninguna parte.** R-2 exige
   `generation = journal_generation` en el `INSERT`, así que si alguna vez existe la generación base+2 sin la
   base+1, **la base+1 ya no se puede insertar nunca**: el contador no retrocede y el `INSERT` sólo vale con el
   contador exacto. Y el vaciado se detiene para siempre en el hueco, porque no se lo puede saltar.

   **Hasta dónde llega, medido:** ningún camino de producción puede abrir un hueco. `writer.py:216` sube +1 y
   luego inserta con esa misma generación en la **misma** transacción, y la función de borrado de 0064
   (`:234-242`) hace lo mismo, dos veces en el caso del diario recién nacido.

   > **Corrección mía, del 2026-11-19, después de la revisión y la auditoría: esto estaba dicho más suave de lo
   > que es.** Escribí que hace falta «SQL fuera de la aplicación —o un defecto futuro que suba el contador sin
   > insertar». Lo segundo **no es un defecto futuro: es una capacidad concedida hoy al rol de la aplicación.**
   > Medido en `0056_security_journal.py:115`: `GRANT UPDATE (journal_generation) ON security_journal_state TO
   > melora_app`. Un solo `UPDATE ... SET journal_generation = journal_generation + 1` confirmado desde ese rol
   > cumple R-1 y deja el contador sin fila.
   >
   > Y lo que la 0075 cambia **no es la capacidad** —antes también se podía subir sin insertar— sino que **retira
   > la única reparación**: antes el hueco se rellenaba con un `INSERT`, y ahora R-2 lo prohíbe y ME005 impide
   > bajar el contador. O sea que el enunciado de P9 no es «qué hace el operador si ocurre» sino **«qué hace el
   > operador cuando la aplicación lo provoque»**, y es una denegación de servicio permanente del diario con una
   > sola sentencia. La mitigación que ninguna de las dos revisiones vio evaluada en ningún sitio: exigir la fila
   > en la misma transacción con una restricción `DEFERRABLE` sobre el estado. **Queda para P9, decidido ahí.**
   >
   > **Por qué NO lo meto ya en la 0075, aunque sería más barato, y el coste exacto de esperar (2026-11-19).**
   > Lo consideré en serio, porque `melora` **todavía** no ha visto la 0075 y meterlo ahora ahorraría una batería
   > completa de 2 h 09 min: hacerlo después será **otra migración del diario y otra batería**. Y el diseño parece
   > sano — una restricción `DEFERRABLE INITIALLY DEFERRED` sobre `security_journal_state` que, **al confirmar**,
   > exija que exista la entrada de la nueva generación: los tres caminos legítimos (`stage`, la función de borrado
   > de 0064 y la reproducción de la restauración) insertan en la **misma** transacción, así que la cumplirían.
   >
   > Aun así **no lo hago**, por tres motivos, y el primero es el que manda: la batería completa **ya está
   > corriendo** sobre el árbol comitado, y volver a enmendar la invalidaría, así que el ahorro que busco lo
   > pagaría igual. Segundo, es una decisión de diseño con riesgo real de romper un camino que no he enumerado, y
   > P9 tiene que decidir además **qué hace el operador** cuando ocurra, que es la mitad que falta. Tercero,
   > provocarlo exige inyección de SQL al nivel de la aplicación, y el modelo de amenaza ya da ese caso por
   > perdido para los datos de usuario.
   >
   > **Lo que P9 debe saber para no pagarlo dos veces:** decidir esto cuesta **una batería completa**, así que
   > **se agrupa con cualquier otra migración del diario** que M25 necesite —la de `external_account_unlinked` de
   > P6 es la candidata natural— en vez de ir sola.

   **Por qué se anota en vez de arreglarse:** la alternativa sería permitir rellenar huecos, y eso es exactamente
   lo que R-2 prohíbe para que no se puedan forjar líneas. La rigidez es el objetivo. Lo que falta es **decir qué
   hace el operador si ocurre**, que hoy sería una intervención manual, y encaja en el camino de recuperación de
   la pieza P9 de M25 (`journal rebuild-from-db`).

2. **Cobertura perdida a propósito en `test_security_journal_concurrency.py`.** La prueba
   `test_b2_un_hueco_detiene_el_vaciado_y_uno_posterior_lo_retoma` medía dos cosas y la segunda ya **no es
   posible** (es el punto 1). Se quedó la primera mitad y se renombró a `test_b2_un_hueco_detiene_el_vaciado`.

   **Aceptado por el orquestador**, por dos motivos: lo que medía dejó de existir, no se dejó de comprobar; y el
   recorte está dicho en un comentario dentro de la prueba, no escondido. Lo registro aquí porque una cobertura
   que se quita conviene que deje rastro aunque la decisión sea correcta.

3. **La batería de integración completa no se ejecutó en el encargo.** Son ~3143 pruebas a unos 17/min, unas tres
   horas, y no cabía en el presupuesto del agente, que corrió en su lugar **660** pruebas de los 43 ficheros que
   tocan las tablas del diario: 660 verdes, salida 0. **La completa la lancé yo después**, porque una migración la
   exige (`.claude/rules/server.md`). Lección de encargo: una pieza con migración debe decir **cuánto tarda** la
   batería que exige, o el agente elige por mí sin saberlo.

   **Cerrado el 2026-11-19: 3142 verdes, 1 saltada, salida 0, en 2 h 09 min.** Cero regresiones, así que los 660
   del agente eran una muestra representativa — pero eso se sabe *después*, y no es razón para no correr la
   completa.

4. **Estilo, ajeno a esta pieza:** `writer.py:149` tiene `_BUMP_GENERATION_SQL =text(` sin espacio. Ya estaba
   anotado en §48 punto 7 y sigue ahí.

### Lo que añadieron la revisión y la auditoría de la 0075 (2026-11-19)

Las dos revisiones dieron **PASS con hallazgos** y convergieron, por separado, en los mismos dos límites. Lo que
sigue lo verifiqué yo contra el código antes de aceptarlo; cada punto dice si está **medido** o **inferido**.

5. **Media de R-3 no se implementó. Son DOS cosas distintas y van a dos sitios distintos: el hueco por columna se
   arregla en la 0075; la supresión por marcado prematuro NO la puede cerrar ningún disparador y va a P5.** La
   re-auditoría de
   M24a enunció R-3 con **dos** abusos (`docs/quality/m24a-review-audit.md:131`): *«permite marcar como anexadas
   filas que no se escribieron, **o** devolverlas a NULL»*. La 0075 cierra el segundo y **deja abierto el
   primero**, porque la transición que el atacante necesita (NULL → valor) es la única legítima.

   **Escenario, con las dos mitades medidas por mí:** desde `melora_app` —que tiene `GRANT UPDATE (journaled_at)`,
   `0056:114`— un `UPDATE security_journal_entry SET journaled_at = now() WHERE journaled_at IS NULL` ejecutado
   justo después de un borrado de usuario o un traspaso de Owner hace que el vaciado **ya no vea la fila**
   (`writer.py:368`, el filtro de pendientes es literalmente `journaled_at IS NULL`), así que **el evento
   desaparece para siempre del fichero autoritativo**. Y R-3 hace ese marcado **irreversible para todos los
   roles**, propietario incluido, que ya no puede devolverlo a NULL para reponerlo.

   **Nadie lo detecta hoy, medido:** el arranque sólo rechaza el caso contrario, el fichero **por delante** del
   espejo (`startup.py:96`), y el vaciado igual. La dirección «fichero por detrás de lo que el espejo dice que ya
   se volcó» **no se comprueba en ninguna parte**. Atenuante real: si después llega un `stage` legítimo, el
   vaciado se detiene en el hueco, así que **suprimir una línea puede pasar inadvertido, pero a partir de la
   siguiente actividad el diario se para** — el ataque degenera en la denegación de servicio del punto 1, que al
   menos es visible.

   **Por qué esto no es «anotarlo»:** la especificación de P1 dice que el `UPDATE` debe permitir **sólo** el paso
   NULL → valor. Tal como está construido permite además **cualquier `UPDATE` que no nombre `journaled_at`**,
   porque el disparador es `BEFORE UPDATE OF journaled_at` (`0075:145`) y PostgreSQL no lo dispara si el `SET` no
   toca esa columna. Así que `melora_owner` puede reescribir `payload`, `kind`, `at`, `subject_digest` o
   `generation` de una fila **ya volcada** sin pasar por ningún guarda. **La pieza no cumple su propio requisito
   escrito**, y el momento más barato de todo el proyecto para arreglarlo es ahora: `melora` sigue en 0074 y
   **nunca ha visto la 0075**, así que se corrige la propia migración y no hace falta una 0076.
   La comprobación de arranque simétrica a `startup.py:96` —si el espejo dice que se volcó más de lo que el
   fichero tiene, fallo cerrado— es **trabajo de P5**, y queda apuntada allí.

   **Ensanchar el disparador es seguro, y lo medí antes de encargarlo** en vez de fiarme de que «el único `UPDATE`
   legítimo es el marcado», que las dos revisiones daban por inferido:
   - En todo `src` hay **un solo** `UPDATE` de `security_journal_entry`: `writer.py:371`, el marcado. Las
     migraciones 0056-0074 sólo insertan (`0064:237,243`).
   - El relleno de digests **no toca el diario**: `subject_digest_backfill.py:32` actualiza `app_user`.
   - La **re-seudonimización** de §8.5 apunta a **`audit_event`**, no al diario: `pseudonymize_audit` deja a `null`
     `actor_user_id` y `target_user_id` de esa tabla (ADR-0004 §2.2 y §7, ADR-0006 §13.3). Importaba comprobarlo:
     sin excepción por rol, un disparador ancho **prohibiría para siempre** reescribir una fila del diario, así que
     si la re-seudonimización la tocara, el arreglo rompería un plan ya escrito.
   - La forma que conviene es **comparar la fila entera menos `journaled_at`**
     (`to_jsonb(NEW) - 'journaled_at' IS DISTINCT FROM to_jsonb(OLD) - 'journaled_at'`) y **no** enumerar columnas:
     así una columna que añada una migración futura no queda exenta en silencio.

   **El hueco, EJECUTADO por mí y ya no inferido (2026-11-19, `melora_ci`, transacción deshecha).** Creé una línea
   legítima (subir +1, insertar pendiente, marcarla volcada) y después, como `melora_owner` y con la 0075 puesta,
   **pude reescribir el `payload` de esa fila ya volcada**. Matiz honesto, porque importa más que el titular:
   intentar reescribir `kind` lo frenó una restricción `CHECK` (`23514`), **no** un disparador, y eso abortó la
   transacción, así que `at` y `generation` **no llegaron a probarse** (`25P02`, «transacción ya fallida»). Con
   `payload` basta para probar que el requisito escrito no se cumple; de los otros tres no afirmo nada.

   **Cerrado el 2026-11-19, y medido por mí contra la migración enmendada.** El disparador pasó a `BEFORE UPDATE`
   (comprobado en la base con `pg_get_triggerdef`: ya no lleva `OF`) y la comparación es de **fila entera menos
   `journaled_at`** con `to_jsonb`. Resultado de repetir la misma sonda: el `payload` de la fila ya volcada **ya no
   se puede reescribir** (`ME016`). Y comprobé además que el código nuevo **`ME017` es alcanzable** —salta cuando
   el marcado legítimo intenta **colar** otro cambio a la vez (`SET journaled_at = now(), payload = …`)— porque un
   SQLSTATE inalcanzable es código muerto, y eso es justo lo que yo marcaría en una revisión. Los dos juntos dejan
   **exactamente un `UPDATE` permitido**: NULL → valor sin tocar nada más, que es el requisito escrito.

   **Y el `downgrade` de la 0075 es fiel, medido dos veces** al bajar `melora_ci` a 0074 para poder enmendar la
   migración en el sitio: retira los dos disparadores nuevos, repone el cuerpo de la 0057 **sin** la comprobación
   de `+1`, y deja la versión en 0074. Era la **primera ejecución real** de ese `downgrade`; hasta ahora sólo
   estaba revisado por lectura. Sigue faltando la **prueba automática** del `downgrade`, que los pares de 0064,
   0067 y 0069 sí tienen (punto 9).

6. **La forja hacia delante sigue abierta, y es inherente — pero el docstring afirma que no.** Con el SQL de
   `melora_app` se puede subir el contador +1 e insertar una línea inventada en esa generación: pasa R-1 y R-2
   porque es **byte a byte lo que hace `stage`** (`writer.py:216-232`), y el vaciado la anexa con cadena de
   hashes válida. Los `CHECK` de 0056 limitan el `kind` y la longitud del digest, pero **nada ata el
   `subject_digest` a un usuario real ni el `at` al reloj**.

   Cerrarlo exigiría firmar cada línea con material que la aplicación no tiene, así que **se acepta como
   residual** — es exactamente lo que yo mismo decidí en M24a (*«los tres exigen el SQL del rol `melora_app`; con
   él ese atacante ya puede borrar usuarios… proteger el contador frente a ese rol no es una frontera que tenga
   sentido»*). Lo que **no** es aceptable es la frase del docstring de la 0075 (líneas 7-9): «quien tuviera el SQL
   de `melora_app` podía forjar líneas… **tres disparadores lo cierran**». No lo cierran: cierran el **orden**,
   los **huecos**, la **retroactividad** y la **reescritura**. Se corrige el texto para decir qué cierra y qué no.

7. **El docstring afirma dos cosas más que son falsas.** (a) Línea 21: «Constantes de módulo; la prueba de
   integración **las importa**». **No las importa**: `test_migration_0075_journal_hardening.py:28` las escribe a
   mano (`"ME005", "ME014", "ME015", "ME016"`), y `ME006` no se usa en ninguna. Medido por mí. O se importan —que
   es lo que da valor a tenerlas como constantes— o se corrige la frase. (b) El `downgrade` **retira las tres
   protecciones** y no lo dice en ninguna parte. Ningún camino automático lo ejecuta (`downgrade_to()` no tiene
   llamador en `src`), pero debe quedar escrito que no se ejecuta en una instancia en servicio.

8. **La prueba de integración pasa por el estado que le dejan otras, no por construcción.** En
   `test_migration_0075_journal_hardening.py:68`, el `INSERT` legítimo sólo vale si el contador es **≥ 1** y no
   existe ya fila en la generación actual; sobre una base recién migrada (contador 0) daría `23514` por el `CHECK`
   de generación y la aserción fallaría. Igual de frágil el `offset=-1` de la línea 70. **Es el defecto que mi
   propia memoria me dice buscar primero** («mis datos son el primer sospechoso»): la prueba no es mala por lo que
   mide, sino porque su punto de partida es ambiente. Se arregla fijando un contador conocido en el *fixture* y
   afirmando el estado inicial.

9. **Huecos de cobertura que conviene cerrar con la corrección**, porque son justo los límites del endurecimiento:
   ninguna prueba del `downgrade` (los pares de 0064, 0067 y 0069 **sí** la tienen); ninguna del `UPDATE` que
   esquiva R-3 por no nombrar la columna; ninguna del `+1` desnudo sin `INSERT`; ninguna que afirme que `ME006`
   (inmutabilidad de `id`/`instance_id`) sigue en pie tras sustituir el cuerpo de la función; y ninguna que
   compruebe las ACL, que hoy descansan en que `CREATE OR REPLACE FUNCTION` conserva propietario y permisos
   —cierto, pero **inferido** por las dos revisiones, no ejecutado.

10. **El diario es *append-only* por concesión, no por disparador.** No hay ningún `BEFORE DELETE` ni
    `BEFORE TRUNCATE` en 0056, 0057 ni 0075: lo único que impide a `melora_app` borrar filas es no haber recibido
    nunca `DELETE`/`TRUNCATE`. `audit_event` **sí** tiene guarda de fila (0007/0009), y `0007_audit.py:139-144`
    dejó escrito por qué: el `GRANT` solo no es la garantía. Una migración futura que conceda `DELETE` por
    descuido retiraría la protección **sin que ninguna prueba lo notara**. Lo más barato que lo cierra es una
    prueba que afirme con `has_table_privilege` que `melora_app` no tiene `DELETE` ni `TRUNCATE` sobre las dos
    tablas. **Pieza aparte, no de M25.**

11. **Para P4, antes de implementar el reconciliador: la receta de ADR-0044 §6.3 parece inconsistente consigo
    misma.** Su caso `ON CONFLICT DO NOTHING` sólo sería alcanzable si la fila de la generación `g` ya existe —
    pero entonces el contador ya es ≥ `g`, con lo que el paso 1 (`journal_generation := g`) es un **descenso** y
    ME005 lo rechaza antes; y si esa fila ya tenía `journaled_at`, el paso 3 daría ME016. **Inferido** por la
    revisión, no ejecutado, y lo comparto: hay que decidirlo explícitamente en P4 en vez de descubrirlo
    implementando. Anotado también en el propio ADR.

12. **Para P2/P3: una restauración de sólo datos dispara R-2 en cada fila ya volcada** (`journaled_at` no nulo →
    ME015). Un `pg_restore` completo crea los disparadores **después** de los datos, así que no hay problema; una
    carga de datos sobre un esquema ya migrado **sí** lo tiene. Hay que fijarlo por escrito en P2b/P3.

## 66. Lo que dejan la revisión y la auditoría de P2a (2026-11-19)

Las dos salieron con bloqueo. La de código dio **BLOCK** por tres cosas; la de seguridad dio **PASS para el commit
tal cual** —nada de lo que añade es explotable hoy, porque el rol aún no existe, la imagen no está reconstruida y
ningún código usa el DSN— pero **BLOCK para los dos pasos siguientes**: crear el rol con el DDL escrito, y empezar
P2b sobre `/backups` tal como está montado. Lo que sigue lo verifiqué yo antes de aceptarlo.

### Cerrado cambiando el diseño: el rol de «sólo lectura» abría un camino al superusuario

**Medido por mí en el clúster, sin escribir nada** (la auditoría lo planteó como hipótesis y pedía la medición):
`pg_read_all_data` puede leer `pg_authid` **y su columna `rolpassword`**, y también `pg_shadow`. `PUBLIC` no puede.
O sea los verificadores SCRAM de **todos** los roles, superusuario incluido — atacables sin conexión, y el premio
es escritura y poder desactivar los disparadores de la auditoría. **El «coste dicho» de ADR-0044 §1 («lectura
total, no escritura») era falso.** Y como `pg_authid` es compartido en el clúster, revocar `CONNECT` no lo cierra.

Sustituido por `GRANT SELECT ON ALL TABLES IN SCHEMA public` + `ALTER DEFAULT PRIVILEGES`, en una **migración**.
Esto **matiza mi medición 10**: lo que no cabe en una migración es **crear** el rol; concederle privilegios sobre
los objetos de `melora_owner` sí, porque es su propietario. Detalle completo en ADR-0044 §1.

De paso cierra el otro hallazgo: los `GRANT CONNECT` del script eran **no-ops**, porque `PUBLIC` conserva
`CONNECT` por defecto y no hay ningún `REVOKE ... CONNECT ... FROM PUBLIC` en el repositorio. El rol podía abrir
también `melora_ci` —que esta máquina siembra con correos y hashes de *fixtures*— y `postgres`.

### Pendiente de arreglar en P2a, por orden

1. **`/backups` no se crea ni se asigna al usuario del contenedor, y eso rompería P2b.** Verificado por mí:
   `Dockerfile:70-74` crea `/data/*` y `/keyring` con su `chown` y su `chmod 700` explícitos, y **nada** crea
   `/backups`. Un volumen con nombre montado en una ruta que no existe en la imagen queda `root:root 0755`, así
   que el primer `pg_dump` de P2b fallaría por permisos **y** los artefactos saldrían `0644` en vez de `0600`.
   Las dos revisiones lo encontraron por separado, y `/keyring` —el mismo caso exacto— es el precedente de que
   aquí ya hizo falta. Los `0700`/`0600` de ADR-0044 §3 estaban **prometidos y no implementados**.
2. **Falta la prueba de arquitectura que fije la invariante del `worker`**: ni el montaje `backups` ni la
   contraseña. Hoy eso lo garantiza **un comentario**, y yo lo verifiqué leyendo el YAML. Es la prueba más
   rentable del lote: sin ella, lo único que impide que un encargo futuro le dé la credencial de lectura al
   proceso que ejecuta yt-dlp es la buena memoria de quien lo escriba. Hay precedente para copiar:
   `tests/architecture/test_compose_media_mounts.py` ya parsea el compose.
3. **La prueba de `repr` es vacua para la credencial nueva.** Verificado por mí: el diff añade
   `password="secreta-backup"` al *fixture* pero las aserciones siguen mirando sólo owner, app y worker. La prueba
   se llama «no contiene **ninguna** contraseña». Falta una línea.
4. **`MELORA_BACKUP_DIR` es configurabilidad especulativa que el ADR no decidió, y es peligrosa.** §3 decide el
   destino (`/backups`, fuera de `/data`); esta variable permite ponerlo **dentro** del árbol respaldado —lo que
   §3 prohíbe— o en la capa escribible del contenedor, donde las copias **parecen existir y no sobreviven** a un
   `up --force-recreate`. El precedente del proyecto es el contrario: la raíz del diario no es configurable a
   propósito. Se quita, o se valida al arrancar fallando cerrado.
5. **`MELORA_BACKUP_HOST_PATH` es una desviación real del ADR aprobado, y silenciosa.** ADR-0044 §3 promete
   redirigir el destino a un disco externo **con esa variable, sin cambiar el compose base**, y la variable **no
   existe en ningún fichero del árbol**: mi encargo lo movió al override de desarrollo, que un despliegue real no
   usa. Es el mismo patrón de estrechamiento de alcance que ya me pasó con la pieza P9. Se implementa con una
   línea —`- ${MELORA_BACKUP_HOST_PATH:-backups}:/backups`, que da volumen con nombre si está vacía y *bind* si es
   una ruta— porque es lo que el owner aprobó.
6. **El procedimiento de operador del ADR fallará tal como está escrito.** El script aborta si falta
   `MELORA_DB_BACKUP_PASSWORD`, y `docker compose exec` usa el entorno **fijado al crear el contenedor**: añadir
   la variable al `.env` no basta, hay que **recrear `postgres`** antes. Parece un fallo del script y es del
   procedimiento. Es documentación, y va al paquete de prueba.
7. **Y lo que el paquete de prueba debe decir con precisión:** «sin contraseña el servidor arranca igual» vale
   para un clúster **ya inicializado** (el del owner). En un volumen de datos **vacío** el script aborta y no se
   crea **ni un rol ni la base**, así que no hay servidor — justo el escenario de máquina limpia y el de
   recuperación.

### Requisitos que P2b hereda de la auditoría

- **Nunca pasar el DSN a `pg_dump`.** `backup_database_url` devuelve la contraseña en claro dentro de la URL, y el
  consumidor natural (`--dbname=<URI>`) la pondría en la **línea de órdenes**, visible en la tabla de procesos del
  anfitrión. Argumentos discretos y la contraseña por `PGPASSWORD` en un `env=` **mínimo y explícito** del
  subproceso — no el entorno heredado, que lleva además la contraseña de la aplicación y las variables de
  arranque del Owner — o un `.pgpass` creado `0600` y borrado.
- **Escribir los artefactos con modo explícito** (`0600`) y comprobar el modo del directorio al arrancar, fallando
  cerrado, en vez de confiar en el `umask`.
- **Validar `backup_dir`**: ruta absoluta, existente, fuera de `/data`, escribible.
- `MELORA_DB_BACKUP_PASSWORD` **se queda en el entorno de `api` toda su vida** (el descarte de
  `api_entrypoint.py:205` sólo tira la del Owner), y es inevitable mientras haya copia nocturna. Es el argumento
  más fuerte para la variante `..._FILE` que ese mismo fichero ya propone como deuda.

### Y una decisión pendiente antes de reconstruir la imagen

El metapaquete `postgresql-client` **no** trae sólo `pg_dump`: arrastra `psql`, `pg_dumpall`, `dropdb`,
`dropuser`, `createuser`, `vacuumdb` y, por los envoltorios de `postgresql-client-common`, un **intérprete Perl** —
todo ello en la imagen **expuesta a la red**, que ADR-0010 §3.1 mantiene mínima a propósito. Esto es **inferido**
por la auditoría, no medido, porque la imagen no está reconstruida. La alternativa estrecha es copiar sólo el
binario desde la imagen de `postgres` (más `libpq5`), que además fija cliente = servidor y no trae ni `psql` ni
Perl. **Se decide, y se mide con `dpkg -L`, antes de hornear la imagen**, que está pendiente a propósito.

### Bajos
- `.dockerignore` no excluye `.backups-dev/`: los volcados de desarrollo **en claro** se enviarían como contexto
  de construcción en cada `build`. No llegan a ninguna capa (el Dockerfile no tiene `COPY .`), así que es coste y
  exposición al demonio, no a la imagen.
- El *bind* de desarrollo deja datos privados en claro **dentro del árbol del repositorio**. El `.gitignore` sí lo
  tapa (verificado con `git check-ignore`), pero un `git clean -xfd` se los lleva y la carpeta entra en cualquier
  sincronización de la carpeta del proyecto. Mejor fuera del árbol, que es justo lo que `MELORA_BACKUP_HOST_PATH`
  permitiría.
- Comentarios desactualizados que siguen diciendo «los tres roles»: `docker-compose.yml:20` y `:50-54`,
  `config.py:369`, y la cabecera del script, que lista el nombre del rol entre las variables «requeridas» cuando
  ya tiene valor por defecto.
- Mientras la contraseña no esté en el `.env`, **cada orden de `docker compose` imprime un aviso** de variable no
  definida. Ruido, no defecto, pero es ruido que el owner ve.
- `ruff` **no está instalado** en el entorno virtual, así que ninguna de las dos revisiones pudo comprobar formato.

### Añadido el 2026-11-20: el script crea roles pero no rota contraseñas
`create_role` del script de inicialización usa `CREATE ROLE … WHERE NOT EXISTS`, así que es idempotente **para la
existencia del rol y nada más**. Si la contraseña de un rol cambia en el `.env`, volver a ejecutar el script **no la
actualiza** y nadie avisa: el síntoma aparece después, como un error de autenticación, lejos de la causa.

Hoy esto no es un defecto —los cuatro roles se crean una vez con el valor bueno—, y de hecho **evitó un error**: era
la razón por la que no se podía crear `melora_backup` con una contraseña temporal mientras el owner ponía la suya.
Pero **rotar la contraseña de un rol de base es una operación que M25 va a necesitar de verdad**: si una copia se
filtra, lo que hay que cambiar son exactamente estas credenciales. **Candidato natural a P9** (qué hace el operador),
junto con la recuperación del hueco permanente del diario. Cuando se haga, el script debería usar
`ALTER ROLE … PASSWORD` cuando el rol ya exista, o decir en voz alta que no lo toca.

## 67. Lo que dejan la revisión y la auditoría de la 0076 (2026-11-20)

Las dos dieron **PASS sin nada bloqueante**, y aun así este es el bloque de hallazgos más útil de M25 hasta ahora,
porque dos de ellos son defectos de *pruebas que pasan por el motivo equivocado* y uno es una **afirmación falsa
mía en el ADR**. Lo que ya está arreglado no aparece aquí: está en los commits.

### Arreglado el mismo día
- **La frase del ADR §1 que decía que el rol queda «acotado a una base»**. Es falsa y la escribí yo. Medido:
  `melora_backup` tiene `CONNECT` sobre `melora`, `melora_ci`, `postgres` y `template1`, igual que `PUBLIC`. Lo que
  se acotó es la **lectura**, no la **conexión**. Corregido en el ADR con la medición delante.
- **El disparador de revisión del ADR**, que seguía citando `pg_read_all_data`, el rol descartado.
- **La atribución de la fuga de contraseña** en `01-init-roles.sh`: la causaba el `;`, no `\gexec` (medición 17).

### Cerrado en una segunda pasada, el mismo día: puntos 1, 2, 3, 4, 8, 9, 13 y 14

Queda **abierto sólo el punto 5**. Lo demás se cerró así, y el reparto merece quedar escrito porque es la lección
de método de esta pieza:

- **Partido en dos encargos, no uno.** Siete puntos con la mutación como condición de entrega son **siete rojos
  que ver**, y el coste está en las mutaciones, no en las líneas. Pieza A: el recorrido del catálogo (puntos 1-3 y
  13), cuya mutación es una concesión **por columna** y es local a `melora_ci`, o sea delegable. Pieza B: las
  aserciones sobre el **rol** (puntos 8, 9 y 14), cuyas mutaciones son de **superusuario** sobre un objeto
  **global al clúster** donde vive la base real del owner.
- **Las mutaciones de la pieza B no se delegaron, a propósito.** Un agente que se quedara sin turnos a mitad
  dejaría el rol de copia **real** elevado. Las hice yo en transacciones deshechas (ADR-0044 medición 22) y al
  agente se le dieron **los valores medidos**, con la instrucción explícita de no mutar nada. Cumplió y lo dijo.
- **Lo que el agente no podía probar, lo probé yo.** La pieza A sólo vio en rojo **una** rama. Verifiqué las dos
  que faltaban: con `GRANT USAGE ON SEQUENCE` la nueva prueba se pone roja (**la rama de secuencia del `CASE`**), y
  creando `zz_otro_esquema.tabla_invisible` se pone roja la de lectura nombrando el esquema (**el desfiltrado por
  esquema, que es justo lo que el punto 3 añade**). Las dos revertidas y comprobadas: 0 esquemas `zz`, 0 objetos
  `zz`.
- **Y la pieza B la verifiqué mutando la expectativa, no la base.** Cambiar el valor esperado de cada una de las
  tres aserciones las puso **las tres en rojo, cada una por la suya**; revertidas, 0 restos de `MUTACION` en el
  fichero. Prueba lo mismo que mutar el clúster y no toca un rol global.
- **Riesgo nuevo que P2 introduce, descartado por medición:** la prueba de lectura ahora recorre **todos** los
  esquemas, así que otra prueba de la batería que dejara un objeto suelto la pondría roja. Medido: **ninguna** otra
  prueba hace `CREATE SCHEMA` ni `CREATE TABLE`, y los `ALTER DEFAULT PRIVILEGES` que aparecen son literales de
  cadena en la prueba de arquitectura. Varias sí hacen `downgrade`, pero el *fixture* `autouse` del fichero hace
  `apply_migrations()` antes de cada prueba, así que se recupera solo.
- **No se gastó la batería completa (2 h 12 min) y el motivo es la regla, no la prisa:** `.claude/rules/server.md`
  la exige para una pieza **con migración**, y esta no añade ninguna — el único cambio en la 0076 es su docstring.
  **Recuento para la próxima que se corra:** el fichero pasa de 10 pruebas a **8**, así que `tests/integration`
  pasa de 3153 recogidas a **3151** (medido con `--collect-only`), y la batería debe dar **3150 pasan, 1 saltada**.
  Un número distinto es un hallazgo.
- **El punto 4 se cerró como estaba decidido:** sin tocar las sentencias de la migración, sólo **diciéndolo en su
  docstring** — que el `USAGE ON SCHEMA public` lo hereda de `PUBLIC` y que un `REVOKE ALL ON SCHEMA public FROM
  PUBLIC` rompería el volcado sin que la 0076 ni su `downgrade` tuvieran nada que ver.

### Lo que queda abierto, con el motivo de no haberlo hecho ya

1. **Las aserciones de «no escribe» son un muestreo, y la de «lee» es exhaustiva.** Lo encontraron las dos de forma
   independiente (revisión D2, auditoría O6), lo que sube la confianza. `test_backup_role_grants.py` recorre
   `pg_class` para la lectura pero fija **2 tablas de 78** para la escritura, y usa `has_table_privilege`, que **no
   ve las concesiones por columna** — y este proyecto concede por columna de forma habitual (`0056:114-115`,
   `0069:29`). Una migración futura con `GRANT UPDATE (algo) ON public.playlist TO melora_backup` dejaría las 10
   pruebas **verdes**. Arreglo: invertir la consulta de la lectura, exigiendo 0 filas con
   `has_table_privilege` **o** `has_any_column_privilege` para `INSERT, UPDATE, DELETE, TRUNCATE, TRIGGER,
   REFERENCES`. **Es una prueba, no seis.** Pendiente sólo porque la batería de integración estaba ocupando el
   fichero mientras corría.
2. **El filtro `relkind IN ('r','p','S')` deja fuera vistas y vistas materializadas** (revisión D3, auditoría O7).
   Hoy no hay ninguna, así que la prueba es correcta hoy; pero su docstring promete seguir valiendo «cuando llegue
   la tabla siguiente», y para esos tipos no lo hace. Una vista materializada necesita `SELECT` para que `pg_dump`
   vuelque sus datos. Añadir `'v','m','f'` cuesta una línea, y de paso conviene **medir si
   `ALTER DEFAULT PRIVILEGES … ON TABLES` cubre `'m'`**, que nadie ha comprobado.
   > **MEDIDO el 2026-11-20 (ADR-0044 medición 20a): sí, cubre `'m'` y `'v'`.** Las dos nacieron con `SELECT` =
   > `true` sin conceder nada. Así que añadir los tres `relkind` es seguro y no hace falta tocar la migración.
3. **La prueba filtra por `nspname = 'public'`, así que un esquema nuevo sería invisible** (revisión D4). El fallo
   sería **ruidoso** (`pg_dump` sale con error), no una copia incompleta en silencio, **siempre que el llamador de
   P2b compruebe el código de salida** — requisito que hay que fijar explícitamente en P2b. El arreglo no es
   ampliar la migración (sería privilegio especulativo) sino que la prueba deje de filtrar por esquema y excluya
   sólo los del sistema.
4. **La 0076 depende de un `USAGE ON SCHEMA public` que no concede nadie** (revisión D5): lo hereda de `PUBLIC`. Un
   endurecimiento futuro del estilo `REVOKE ALL ON SCHEMA public FROM PUBLIC` rompería **todo** el volcado sin que
   la 0076 ni su `downgrade` tuvieran nada que ver. **Decidido no amendar la migración ahora**: añadir el `GRANT`
   arrastraría otra batería completa de 2 h 12, y hoy lo vigila `test_backup_role_can_use_schema_public`, que se
   pondría roja. Se agrupa con la próxima migración que toque esta zona, igual que se decidió con el «+1 desnudo»
   de §65. Lo que sí hay que hacer ya es **decirlo en el docstring**, para que no se lea como si la 0076 lo
   concediera.
5. **El nombre del rol está escrito literal en la migración y es configurable en los ajustes** (revisión «frágil 2»,
   auditoría O5). `MELORA_DB_BACKUP_USER` existe en `config.py`, en el compose y en el script, mientras la 0076
   escribe `melora_backup` a mano. Si alguien lo cambiara, la migración **falla ruidosamente** (aceptable) o, si
   ese nombre existiera en el clúster por otro motivo, los `GRANT` **aterrizan en el rol equivocado**.
   **Mi lectura: el problema no es la migración, es la variable.** Es exactamente la configurabilidad especulativa
   que ya retiré en P2a con `MELORA_BACKUP_DIR` —el ADR nunca decidió que el nombre fuera configurable—, y el
   arreglo coherente es **quitar `MELORA_DB_BACKUP_USER`** y hacer el nombre canónico, no enseñar a la migración a
   leerlo. Toca `config.py`, el compose, el script y las pruebas de arquitectura que yo añadí, así que es una pieza,
   no una línea; pero **no arrastra batería de integración**, porque no hay migración nueva.
   > **CERRADO el 2026-11-20. Con esto §67 no deja nada abierto.** `BACKUP_USER_ENV` fuera de `config.py`,
   > `_DEFAULT_BACKUP_USER` pasa a `BACKUP_USER` (ya no es «por omisión» de nada), la línea fuera del compose, una
   > variable interna `BACKUP_ROLE_NAME` en el script y la fila fuera del README. **Batería corta: 7740 pasan, 3
   > saltadas** — 7739 + **la prueba que impide reponerla**: con `MELORA_DB_BACKUP_USER=otro_rol` en el entorno,
   > `load_settings()` debe seguir dando `melora_backup`. Verificado por mí: `grep -i` por todo el repositorio deja
   > sólo la cadena de esa prueba, y `load_settings` ya no lee el entorno para ese campo.
   > **El comentario es la mitad del arreglo:** el nombre vive ahora en **tres** sitios (el script, `config.py` y la
   > 0076 literal) y los tres se señalan entre sí, porque lo que se ha quitado es la variable, no la repetición.
> **Los puntos 6 y 7 se cerraron el mismo día** (ver más abajo cómo). Se dejan escritos porque el *por qué* sigue
> valiendo, y porque la medición 18 del ADR sale de ahí.

6. ~~**El `echo "creado si faltaba"` es incondicional y tapa la señal que hace falta**~~ · **CERRADO** (revisión D7, auditoría O2).
   La medición 13 dice que un rol que ya existe **conserva su contraseña vieja para siempre**; el operador que
   cambie la contraseña y vea esa línea la dará por aplicada, y la copia fallará mucho después con
   *password authentication failed*. Arreglo: decidir el texto con un `SELECT` previo a `pg_roles`, que no imprime
   nada secreto. Va junto con el punto 7.
7. ~~**La contraseña sigue viajando en el `argv` de `psql`**~~ · **CERRADO con `\getenv`.** (auditoría O3) y, si el `CREATE ROLE` **fallara**,
   PostgreSQL registraría la sentencia fallida —con la clave— en el log del servidor (auditoría H2, **no medida**).
   `\o` no cubre ninguno de los dos: el primero lo ve cualquiera con `ps`/`docker top`, el segundo lo escribe el
   servidor. Lo cierra `\getenv` (psql ≥ 15; el contenedor es `postgres:16-alpine`, así que está) leyendo la
   variable dentro del heredoc, sin pasar nada por `-v`, más `PASSWORD :'role_password'` como parámetro.
   **Esto es lo que de verdad cierra el «día del despliegue real»**, más que el `\o` de hoy.
8. **La aserción de `pg_read_all_data` es un proxy de la propiedad que importa** (revisión «frágil 4»). Lo que se
   midió el 2026-11-19 es que el rol **no puede leer `pg_authid.rolpassword`**; la prueba comprueba la pertenencia,
   que hoy es equivalente porque `PUBLIC` no tiene ese `SELECT`, pero una concesión directa sobre `pg_authid`
   dejaría la prueba verde. Atarla al hallazgo real cuesta una línea:
   `has_column_privilege('melora_backup','pg_authid','rolpassword','select') = false`.
9. **La migración afirma cuatro propiedades del rol y la prueba comprueba una** (revisión «frágil 3»): `login`,
   `super=false`, `createrole=false`, `bypassrls=false` sólo las garantiza el script, que **no tiene ninguna
   prueba**. Son una consulta a `pg_roles`.
10. **Para P2b, de la auditoría (O1), y es la observación con más valor de producto:** `session`, `refresh_token`,
    `credential_reset` e `invitation` son **material de sesión que la restauración invalida de todos modos** (D-89
    revoca las sesiones, D-385 las invitaciones). Volcar sus datos no sirve para nada y **sólo engorda lo que se
    filtra**. `pg_dump --exclude-table-data=…` reduce la superficie sin perder nada que el diseño prometa. Se
    decide al escribir P2b, no antes. · **DECIDIDO el 2026-11-20 (D-389): se excluyen los datos de las cuatro.**
    Medido antes de preguntar al owner, y matiza la observación: las cuatro guardan **hashes**, no tokens usables
    (`identity/login.py:107-121`), así que lo que se retira del artefacto son los **metadatos de dispositivo** y la
    posibilidad de que una sesión revocada **resucite si la restauración pasa inadvertida** (§8.3), no credenciales
    en claro. Obliga a enmendar ADR-0004 §8.1.
11. **Para P2b:** nunca pasar la contraseña a `pg_dump` por `argv` (mismo motivo que el punto 7, y ahí el proceso
    vive mucho más que un arranque): `PGPASSWORD` en un `env=` mínimo o `.pgpass` con modo `0600`.
12. **Riesgo estructural que ninguna regla general vigila** (auditoría, apartado 2): la 0076 **no** concede
    privilegios por omisión sobre `FUNCTIONS` —correcto—, pero PostgreSQL concede `EXECUTE` a `PUBLIC` por omisión,
    así que **una función futura que olvide su `REVOKE ALL … FROM PUBLIC` nacerá ejecutable por `melora_backup`**.
    Hoy la disciplina se cumple en 20 de 20 migraciones, vigilada una por una y por ninguna regla general. Lo
    cerraría una prueba de arquitectura que exija un `REVOKE ALL ON FUNCTION … FROM PUBLIC` por cada
    `CREATE FUNCTION`, o un `ALTER DEFAULT PRIVILEGES … REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC`.
    **Y la aserción correcta es «0 `SECURITY DEFINER` ejecutables», no «0 ejecutables»** (medición 16).
13. **Comentarios que contradicen el código**: `01-init-roles.sh:76` dice que el `SELECT` se concede «tabla a
    tabla, igual que a los otros dos», y la 0076 lo hace con `ON ALL TABLES` más privilegios por omisión, que es lo
    contrario. Y el docstring de la prueba dice «todo son consultas de catálogo» cuando una de ellas **escribe
    DDL** (crea y borra una tabla); limpia en `finally`, pero la frase es falsa y la versión en transacción
    deshecha, que es la que usé yo, no deja objetos ni ante un `SIGKILL`.
14. **Nadie comprueba que `pg_default_acl` vuelva a 0 filas tras el `downgrade`** (revisión «frágil 1»). Lo medí yo
    por ejecución, pero no hay prueba que lo vigile.
    > **DECIDIDO el 2026-11-20: no se añade una prueba que haga `downgrade`.** `melora_ci` es una base
    > **persistente y compartida** por los 3152 tests, y un `downgrade` que fallara a mitad la dejaría en 0075,
    > rompiendo la batería entera por un detalle de simetría. La simetría ya la vigila **estáticamente** la prueba
    > de arquitectura (`1d4fc3c0`), que comprueba las cuatro sentencias del `downgrade` leyendo el fichero — y eso
    > cubre el riesgo real, que es que alguien edite la migración, no que PostgreSQL olvide revocar.
    > Lo que **sí** se añade es la mitad de ida: que las entradas de `pg_default_acl` **de `melora_backup`** sean
    > exactamente las dos esperadas y **sólo de `SELECT`**. Se filtra por rol con `aclexplode`, no con un
    > `count(*) = 2` sobre la tabla entera, que se rompería el día que otro rol reciba privilegios por omisión.
    > **Medido hoy:** 2 filas, `defaclobjtype` `'r'` y `'S'`, las dos `melora_owner` → `{melora_backup=r/…}`.

### Lo que las dos revisiones comprobaron y está bien, para no volver a mirarlo
- El `\o /dev/null` **no se traga errores**: psql y el servidor escriben por *stderr*, que `\o` no desvía, y
  `ON_ERROR_STOP=1` más `set -euo pipefail` siguen abortando.
- **No hay `dblink` ni `postgres_fdw`**: la 0001 instala sólo `pg_trgm` y `unaccent`. Ésa es la vía clásica de
  «sólo lectura» a ejecución, y no existe.
- `TEMPORARY` revocado de `PUBLIC` (`0064:288-290`), `CREATE` sobre `public` ya no lo tiene `PUBLIC` en PostgreSQL
  15+, y el servidor es 16.15.
- `GRANT SELECT ON ALL SEQUENCES` da `currval`/`lastval` pero **no `nextval`**, que exige `USAGE` o `UPDATE`.
- El `worker` **no** recibe la contraseña de copia; sólo `postgres` y `api`, que es lo que el ADR promete.
- Ningún secreto en claro ni reversible sin el llavero en ninguna de las 76 migraciones, y ninguna columna con IP
  ni *user-agent*.
- El único material cuya filtración amplía el daño es el ya asumido en §1: los `password_hash` de Argon2id y los
  correos. Las sesiones de Last.fm van cifradas y **el llavero no viaja con la copia** (D-383).

## 68. Lo que dejan la revisión y la auditoría del re-cierre de P2b (2026-11-20)

Las dos dieron **PASS** sobre `4dd15872..HEAD` (los ocho commits que el primer gate no había visto). Coincidieron
por caminos distintos en tres cosas, que es la señal más fuerte que puede dar una revisión doble, y cada una
encontró algo que la otra no vio.

**CERRADOS los siete el 2026-11-20** (`334d5582` los puntos 1, 3, 4 y 5; `93875018` el 2; `49742951` el 6 y el 7),
después de que la batería de integración terminase **verde y cuadrada: 3157 pasadas + 1 saltada = 3158**, que es el
número que se había fijado antes de lanzarla. No se tocó código mientras corría, para no medir un árbol que ya no
existía. El punto 7 se verificó además con el binario real en dos clústeres desechables (medición 30 del ADR-0044).
Se dejan escritos porque el **diagnóstico** sigue valiendo:

1. **Un volcado vacío pasaría por bueno, y lo causó MI arreglo.** Al pedir que el fichero del volcado se
   **precreara** con `0600` dejé muerta la única guarda que había: `if not dump_file.is_file()` ya no puede fallar
   nunca. Un `pg_dump` que salga con **código 0 sin escribir nada** daría un fichero de 0 bytes con su `sha256`, su
   manifiesto válido y su directorio renombrado: **una copia vacía anunciada como buena**, que es exactamente lo
   que el manifiesto promete que no puede pasar. Las unitarias no lo ven porque su doble siempre escribe bytes. El
   arreglo no es «tamaño > 0» sino comprobar la **cabecera mágica `PGDMP`** del formato *custom*.
2. **Al cancelar la tarea, `pg_dump` queda huérfano** (revisión MEDIO 2 y auditoría B-2, las dos). `_run` sólo mata
   al hijo ante un `TimeoutError`; un `CancelledError` —Ctrl-C, el apagado de `api`, un `wait_for` exterior— sale
   sin `kill()`. El proceso sigue vivo escribiendo datos de usuario en el `.partial` **después** de cerrarse la
   transacción, y choca de frente con `.claude/rules/background-tasks.md`. La auditoría añade el agravante: ese
   proceso conserva **`PGPASSWORD` en su entorno**, legible en `/proc/<pid>/environ`. Y la revisión añade que la
   rama real de `_run` **no la ejecuta ninguna prueba**, porque el *harness* sustituye `_run` entero: hace falta una
   unitaria con un proceso real corto.
3. **La raíz del destino nace sin modo** (revisión BAJO 4 y auditoría B-1): `validate_backup_root` hace
   `mkdir(parents=True, exist_ok=True)` sin `mode`. Es la misma clase de defecto que el `0755` ya cerrado en
   `<instance_id>`. Mi cadena medida `700/700/700/600/600` parte de una raíz que **ya existía** (la crea la imagen
   con `0700`), así que hoy no se manifiesta; con un destino del anfitrión cuyo subdirectorio no exista, sí.
4. **`_SAFE_COMPONENT` acepta `.` y `..`** (revisión BAJO 3 y auditoría H-3). **Inexplotable hoy**, y la auditoría
   dice por qué: `instance_id` es un `UUID` creado por la 0056 e inmutable por disparador. Es higiene.
5. **`FileExistsError` crudo** si dos copias caen en el mismo segundo o queda un `.partial` con el mismo sello:
   debería ser un `BackupError`.
6. **La sonda autorreparable sólo se autorrepara mientras la cabeza sea la 0076** (revisión BAJO 6, y es fina). Yo
   pedí usar la 0075 para que el peor caso se curara solo; cuando llegue la 0077, un *kill* a mitad dejaría
   `melora_ci` **dos** revisiones atrás y reaplicaría una migración que nadie ha garantizado idempotente. Se cierra
   con una aserción de la revisión esperada que **obligue a revisar la sonda** cuando cambie.
7. **El log del servidor sólo está tapado en la rama de error** (auditoría H-1): `SET log_min_error_statement =
   'panic'` no cubre un operador que active `log_statement='all'` o `log_min_duration_statement=0`, que registraría
   `CREATE ROLE … PASSWORD '<clave>'` **aunque no falle**. Hoy no se configura en ningún sitio de `MeloraServer`,
   así que no aplica; el cierre son dos `SET` más en la misma sesión.

**Se aplazan con decisión explícita:**

8. **Los `.partial` no se barren nunca** (auditoría B-3, y es el hallazgo operativo con más valor). Un volcado
   fallido o agotado deja datos **completos o parciales de los usuarios** indefinidamente, fuera de toda política
   de retención — lo cual toca lo que Melora promete tras borrar una cuenta. **Va a P7**, que es la pieza de
   retención, y queda anotado aquí para que no se pierda: no es una mejora opcional, es una promesa del producto.
9. **`EXCLUDED_TABLE_DATA` es una lista NEGRA** (auditoría H-4, hallazgo estructural). El rol de copia tiene
   `SELECT` sobre **todas** las tablas más privilegios por omisión, así que **una tabla futura con material de
   sesión entraría en el volcado con datos y nadie se enteraría**. Es la misma forma que el riesgo del §67.12: una
   disciplina que hoy se cumple y que ninguna regla vigila. El cierre propuesto —una prueba de arquitectura que
   obligue a **clasificar cada tabla nueva**— necesita antes una lista canónica de qué cuenta como material de
   sesión, que es una decisión de diseño. **Se decide al escribir P2c o P2d**, no antes.
10. **Endurecer `manifest.py` como entrada de la restauración** (auditoría H-2): hoy no valida que `sha256` sean 64
    hex, ni que `format` sea `custom`, ni aplica a `instance_id` la regla de nombre seguro, y `files`/`journal_export`
    son de forma libre. **Hoy no tiene consumidor**; el sitio donde importa es P3, que construirá rutas y el `argv`
    de `pg_restore` a partir de esos campos. Anotado para P3, y un aviso para P2c y P2d: cuidado con meter secretos
    en esos dos campos libres.
11. **`_fsync_directory` se importa siendo privada** de `manifest.py` (revisión NIT 7). Cosmético; se resuelve
    cuando haya un tercer usuario.

## 69. El re-cierre de los arreglos de §68: las dos PASS otra vez (2026-11-20)

La regla `milestone-gates.md` obliga a revisar el código escrito **después** del gate, así que los tres commits de
arreglos (`334d5582`, `93875018`, `49742951`) volvieron a pasar por revisión y auditoría. **Las dos dieron PASS** y
confirmaron que los siete arreglos están cerrados, no sólo en el camino que recorre la prueba. Lo útil fue, otra vez,
donde **coincidieron** y donde **discreparon**.

**Coincidieron por caminos distintos en dos cosas, y las dos se arreglan:**

1. **Una aserción vacua**, que yo tenía delante al revisar el diff y no vi. `assert harness.calls[-1][0][-1] !=
   "database.dump"` **no puede fallar nunca**: el `argv` del volcado termina siempre en un `--exclude-table-data=…`.
   Comprobado por mí antes de aceptarlo.
2. **El contrato de errores**, roto en **tres** sitios (la auditoría encontró dos que la revisión no): un `OSError`
   crudo escapa donde debería salir un `BackupError`. Uno lo introduje yo al sustituir `is_file()` por la cabecera
   mágica: ese caso **antes sí** daba `BackupError`. Latente, porque todavía no hay llamador.

**Y una convergencia que no esperaba, que es la que decidió el arreglo:** mi aserción de la sonda **desinforma a quien
venga a arreglarla** —el camino que su propio mensaje recomienda dispara el otro cable trampa, con un mensaje que dice
lo contrario de lo que pasó— y la auditoría señaló, aparte, que una **rama** (una 0077 colgando de la 0075) pasaría
las dos aserciones sin que nada avisara. **Los dos agujeros se cierran con el mismo remedio:** dejar de repetir el
encadenado en constantes a mano y **leerlo** de las migraciones.

**Donde discreparon, y por qué elegí a la auditoría.** La revisión pedía un límite de tiempo en la recogida del hijo,
citando `background-tasks.md`. **No se añade**, y el motivo es técnico: `kill()` es `SIGKILL` en POSIX y
`TerminateProcess` en Windows, **ninguno es ignorable**, y es la primera sentencia *síncrona* de `_kill_and_reap`,
antes de cualquier `await` — así que incluso una segunda cancelación llega cuando la señal ya está dada. El único caso
real sería un hijo en estado D, y poner un `timeout` ahí **crearía un camino de fallo nuevo** para cubrir uno que un
`SIGKILL` no deja ocurrir. La regla de las tareas en segundo plano habla de procesos que *no pueden terminar*; éste
siempre termina.

**Aplazados con decisión escrita:**

1. **Un volcado truncado con los 5 bytes buenos sigue pasando por bueno.** Aceptado **por diseño**: la guarda de
   integridad real es el código de salida, y la cabecera sólo cierra el agujero «salió 0 y no escribió nada». La
   verificación estructural (`pg_restore -l`) es **de P3**.
2. **El `0700` de la raíz sólo actúa si la raíz no existe**, y `/backups` **siempre** existe (lo crea el `Dockerfile`
   con `chmod 700`). Con un *bind* del anfitrión manda el modo del anfitrión: el contenido sigue protegido porque
   `<instance_id>` nace `0700`, pero **el listado de la raíz revela qué instancias tienen copias**. Se documenta en
   ADR-0044 §3; si hay que avisar al validar, se decide **en P3**, que es quien tendrá llamador.
3. **Hueco de huérfano *durante* el lanzamiento**: medido en la biblioteca estándar, un `KeyboardInterrupt` que caiga
   en la ventana entre el `fork` y el `_post_init` se relanza **sin matar al hijo**. **No es arreglable desde `_run`**
   (todavía no hay referencia al proceso) y la ventana es de microsegundos. Queda escrito para que no se confunda con
   el que `_kill_and_reap` sí cierra.
### Error de alcance del gate, corregido el mismo día (2026-11-20)

**Dije que la revisión y la auditoría habían pasado «sobre el árbol que se entrega», y era falso.** El segundo gate
leyó `59e91008..49742951`. Después entraron **`37416515`** —que mete tres `try/except` en **producción**, los tres
`SET` del muestreo y el lector `ast` de las migraciones— y **`8d42507a`**, y **nadie los ha revisado**. Es la forma
exacta del fallo de M17 que `milestone-gates.md` existe para evitar: el gate dado por cumplido **por haberlo cumplido
una vez**, no sobre el árbol que se entrega.

No bloquea empezar P2c. **Sí bloquea cualquier paquete de prueba**, y obliga a dos cosas:

1. El gate de P2c lleva en su alcance **`49742951..HEAD -- MeloraServer/`**, no sólo el diff de P2c.
2. La frase queda corregida aquí, porque lo que hace peligroso este fallo es precisamente **contarlo como cerrado**.

4. **Cobertura ejecutada que falta** (CERRADO el 2026-11-20 en `8d42507a`, con las tres mutaciones vistas en rojo): la rama del tiempo agotado con proceso real, el brazo de `ProcessLookupError`, y
   el `shield` ante una segunda cancelación. Hoy se podrían borrar y la batería seguiría verde. Y la prueba del modo
   `0700` **nunca se ha ejecutado en esta máquina**: lleva `skipif` de Windows, así que ese punto está verificado por
   lectura, no medido. Va a un encargo de pruebas aparte, **no al de los arreglos**, porque escribir pruebas de esas
   tres ramas es una pieza entera por sí sola.

## 70. Una prueba intermitente, encontrada sin buscarla (2026-11-21)

`tests/unit/test_artwork_fetch_step2.py::TestClaimSql::test_two_workers_process_each_claimed_row_exactly_once`
**falló una vez** en una tanda completa durante M25 P3-3, y **no tiene nada que ver con M25**. Medido antes de
decir nada: pasa **3 de 3** en solitario, y la siguiente tanda completa dio los **7850** esperados.

**Mecanismo, que está a la vista en la prueba:** espera con un **tope de reloj de 5 s** (`asyncio.timeout(5)`)
sondeando cada 10 ms, con dos trabajadores y `idle_seconds=0.01`. En una tanda de 7850 pruebas compitiendo por CPU
ese tope se puede agotar **sin que nada esté roto**. O sea que no es un defecto del código de producción: es un
plazo de reloj dentro de una prueba, que es la receta clásica de una intermitente.

**Por qué no se ignora:** una prueba así algún día pondrá roja una batería en el peor momento —antes de un cierre—
y costará media hora averiguar que no era nada. Y lo contrario también: acostumbrarse a repetir la batería «porque
a veces falla» es cómo se cuela un fallo real.

**Cierre propuesto:** que la espera sea **por evento** y no por sondeo con plazo, o subir el tope lo bastante para
que no dependa de la carga de la máquina. Es trabajo de un encargo de pruebas, no de M25.

## 71. La revisión de P4 dice BLOCK, y tiene razón en lo gordo (2026-11-21)

Entregué P4 en diez trozos, cada uno con su mutación en rojo y su batería verde, y la revisión **bloqueó**. Lo
importante no es que encontrara defectos: es **qué clase** de defectos, porque son los que ninguna de mis
verificaciones por trozo podía ver. Cada pieza hacía bien su trabajo; lo que falla es **la entrada al conjunto**.

### B1 — La reconciliación NO SE PUEDE ALCANZAR en el caso para el que existe. Verificado por mí leyendo el código.

`platform/security_journal/startup.py:106` se niega a arrancar cuando la cola del diario va **por delante** del
espejo, y su mensaje nombra el caso con todas las letras: *«va por delante del espejo (base restaurada de una
copia anterior); no se arranca»*. Y `writer.py:409` hace lo mismo en el vaciado: *«el diario va por delante del
espejo (base restaurada?); no se marca nada»*.

Como **la preparación del diario corre ANTES de la compuerta** —y eso lo cablee yo, razonando que S2 y S5
necesitan el diario leído—, el escenario real es:

> se hace una copia → se borra un usuario → se restaura → `api` arranca → **falla en la preparación del diario**,
> y la compuerta nunca se evalúa.

O sea que **la señal S2 acaba tratada como S4**, fallo cerrado, cuando ADR-0010 §3.3.3 dice que S2 es «pendiente».
La instancia queda en el lado seguro —no sirve— pero **no hay salida**: la reconciliación de nueve pasos que acabo
de construir no llega a ejecutarse nunca.

**Y lo que lo hace peor es cómo se me pasó.** La prueba de integración que «completa una reconciliación» escribe un
diario con **J_max == H_db**, sin ningún `user_deleted`: el bucle reproduce 0 generaciones y los pasos 3 a 5 no
hacen nada. **Seguiría verde si se borraran los pasos 3 a 7.** Es exactamente el patrón de falsa seguridad que
encontré en P3 —una prueba escrita contra lo que el código hace y no contra lo que promete— y esta vez lo acepté
yo. Las unitarias del cableado tampoco lo ven, porque sustituyen la compuerta y la reconciliación por dobles.

### B2 — Cinco tipos de registro no se reaplican. Omisión mía en el encargo.

La especificación asigna a P4 una tabla con **los nueve tipos** y cómo se reaplica cada uno. El código sólo
interpreta `user_deleted` y `tombstones_overridden`. Yo troceé P4 alrededor del borrado y **nunca encargué** la
reaplicación de `user_disabled`/`user_enabled`, `role_changed`, `permissions_changed` ni `owner_transferred`.

> **Corrección de mi propia cifra (2026-11-21).** Primero escribí «los otros siete tipos», y es más de lo que P4
> debe. Releída la tabla de la especificación, el reparto es: dos no reaplican nada (`journal_initialized` y, en
> cuanto a efecto propio, `tombstones_overridden`, que sólo supera registros anteriores), **uno ya está**
> (`user_deleted`, pasos 3 a 5), **dos son explícitamente de P6** —`credential_changed`, cuyo `payload` **no basta
> ni debe bastar** para restaurar la credencial (D-88 prohíbe hashes en el diario), así que su única reaplicación
> segura es `CREDENTIAL_RESET_REQUIRED`; y `external_account_unlinked`, **cuyo tipo todavía no existe**— y
> **cinco son el hueco real de P4**. Lo digo porque la cifra alta hacía parecer que P4 estaba mucho más lejos de
> cerrarse de lo que está, y porque una prueba de arquitectura afirma hoy que `external_account_unlinked` **no**
> existe: reaplicarlo en P4 rompería esa prueba a propósito y fuera de sitio.

**Nota importante del mismo repaso:** `replay_journal_into_mirror` (paso 8) **sí** reproduce las nueve clases en el
espejo, de una en una. Lo que no se reaplica es su **efecto en las tablas vivas**. O sea que el diario no se pierde
y la cadena queda íntegra; el defecto es de estado, no de trazabilidad. Importa para la severidad: nada es
irrecuperable, porque el registro sigue ahí para reaplicarlo después.

Dos consecuencias, y la segunda es una trampa:

1. Un usuario degradado o desactivado después de la copia **vuelve con el estado de la copia**. La contención le
   revoca las sesiones, pero puede volver a entrar **con su rol anterior**.
2. Si el Owner A transfirió la propiedad a B y luego se borró a A, la base restaurada tiene a **A como único
   Owner**. El paso 5 llama al borrado, y **la guarda del último Owner no se salta en modo reconciliación**: falla
   con `LAST_OWNER` en **cada arranque**, sin salida sin intervención manual.

### M1 — La purga y la contención buscan el tombstone de forma distinta, y mi verificación afina el motivo

La revisión lo atribuyó a una rotación de clave. **Medido, el mecanismo es otro y es más alcanzable:**
`app_user.subject_digest` se rellena **una sola vez** (`subject_digest_backfill.py:33`, con `AND subject_digest IS
NULL`) y **no se recalcula nunca**. El relleno corre **antes** de la compuerta, así que una fila restaurada que
venga con el digest a nulo recibe el de la **versión activa de hoy**, mientras su tombstone lleva la de entonces.

Resultado: la **contención** lo encuentra (recalcula con cada versión del diario) y la **purga** no (une digests
guardados) ⇒ usuario desactivado y paso 5 fallando **de forma permanente**.

**El cierre correcto no es parchear la consulta: es quitar la divergencia.** La contención ya sabe qué tombstone
casó con qué `user_id`; la purga debe recibir **ese emparejamiento** en vez de volver a buscarlo por otro camino.
Dos formas de encontrar lo mismo son exactamente lo que §8.5 prohíbe.

> **Las dos mitades, verificadas literalmente (2026-11-21).** La contención: *«calcula el digest de cada `user_id`
> de `app_user` con cada versión de clave presente en los registros vigentes»* — no lee `app_user.subject_digest`
> **en absoluto**. La purga: `JOIN user_tombstone AS t ON t.subject_digest = u.subject_digest`, o sea **digests
> guardados**. Así que la divergencia es exactamente la que describí, y de paso queda claro que el emparejador de
> la contención es **el bueno**: es inmune al valor que el relleno dejara en la columna.
>
> **Consecuencia para B2**, que es lo que me interesaba al comprobarlo: el reaplicador de los cinco tipos de
> registro tiene que emparejar **como la contención** —recalculando por versión de clave—, no leyendo
> `app_user.subject_digest`. Si lo hiciera por la columna heredaría el mismo defecto que M1 cierra.

#### La divergencia estaba en TRES capas, no en dos (hallazgo del agente de M1, verificado por mí)

Arreglar los pasos 4 y 5 en Python **no cerró M1**: `delete_user_account` en modo reconciliación **también** lee
`app_user.subject_digest` e inserta el tombstone con ese valor y `ON CONFLICT (subject_digest) DO NOTHING`.
Verificado en el cuerpo (líneas 92 y 145) y con los índices: `user_tombstone` tiene `UNIQUE` **en `subject_digest`
y en `pseudonym`**. Con el digest guardado **distinto** no hay conflicto por digest y el `INSERT` choca con el
único del seudónimo → **23505** en cada arranque.

**Y un segundo efecto, más silencioso:** ese `INSERT` **fabrica** un tombstone con `id` nuevo y `now()` cuando no
hay ninguno, en vez de fallar. Por eso M1 pudo retirar del lado Python la comprobación «no tiene tombstone
restaurado» sin que nada se pusiera rojo — y por eso la prueba nueva de la purga **pasaba gracias a la
fabricación**: siembra el usuario sin tombstone. Ese es el aviso que me hizo mirarla: *una prueba verde por el
defecto que vas a quitar*.

**El barrido, que acota el arreglo:** la 0079 es el **único** sitio del camino de reconciliación que lee la columna
guardada. `reconciliation_verify.py` **recalcula** (emparejador bueno, igual que la contención) y la **0078 recibe
el digest como parámetro**. O sea que el patrón correcto ya existe en el proyecto, y eso decide el arreglo: no es
pasarle el digest a la 0079, es que **la 0079 no inserte**. El paso 3, vía 0078, ya puso el tombstone del diario;
que el paso 5 lo ponga otra vez **es** la duplicación. El seudónimo basta como llave porque es único.

**Lección de método:** la primera versión de M1 parecía cerrada —la prueba pasaba, la batería estrecha en verde— y
no lo estaba. Lo que la delató no fue una prueba roja: fue preguntarse **por qué** una prueba estaba verde.

### Lo demás, con su severidad

- **M2.** `claim_reconciliation` acepta `idle` —hace falta, porque una base restaurada llega en `idle`— pero no
  vuelve a comprobar S1/S2 **con la fila bloqueada**. Carrera estrecha: dos réplicas pueden reconciliar dos veces,
  y la segunda **revoca todas las sesiones de una instancia que ya está sirviendo**.
- **L1.** La ficha de exclusión abre y cierra **su propia** transacción, así que el bloqueo de la fila **no se
  mantiene** mientras los pasos 5, 6 y 8 escriben; y las funciones privilegiadas comprueban **el estado**, no
  **quién** la tiene. Hoy queda en el lado seguro por otras comprobaciones, pero la exclusión no es la que el
  docstring promete.
- **L2.** Si el último `mark_reconciled` falla, se reintenta todo y queda un segundo `restore.reconciled`.
- **L3.** La prueba de integración sólo pasa si `melora_ci` no tiene pendientes en el espejo: frágil frente a lo
  que dejen otras pruebas.

### La auditoría también dice BLOCK, y uno de sus dos hallazgos es una REGRESIÓN de este diff

**F2 — ALTA, y es de una línea.** `delete_user_account(uuid, text, boolean)` **no es `STRICT`** (medido en el
catálogo: `proisstrict = f`) y su cuerpo no comprueba `p_reconciling IS NULL`. Con `NULL`:

- `IF p_reconciling THEN` **no entra** ⇒ no se comprueba el guarda de `running`;
- `IF NOT p_reconciling AND NOT EXISTS(...)` vale `NULL` ⇒ **tampoco se exige la entrada `users.delete`**.

O sea que `SELECT delete_user_account('<víctima>', 'deleted-user:<26>', NULL)` como `melora_app`, **con la
instancia sirviendo y sin tocar ninguna otra fila**, borra una cuenta **sin dejar rastro en la auditoría**. Eso
anula entera la protección A2/N1 que la 0064 puso justo contra una aplicación comprometida — y **la regresión la
introduce este diff**, que yo revisé y aprobé.

**F1 — ALTA. La premisa por la que acepté las tres funciones `SECURITY DEFINER` es falsa, y la pregunta la hice yo.**
Se la puse a la auditoría como lo más importante a comprobar, y la respuesta es **sí**: `melora_app` tiene `UPDATE`
sobre `restore_reconciliation.state` (lo concede la 0077, y `has_column_privilege` lo confirma), así que puede

```sql
BEGIN;  UPDATE … SET state='running', claimed_by='x', lease_expires_at=now();
        SELECT delete_user_account(…, true);   -- o restore_journal_tombstone(…)
        UPDATE … SET state='idle', claimed_by=NULL, lease_expires_at=NULL;  COMMIT;
```

y **las funciones leen la fila no comitida de su propia transacción**, así que la ven en `running`. Ninguna otra
réplica llega a verla, y la compuerta sólo se evalúa al arrancar. **La condición «sólo mientras la instancia no
sirve» no la impone nada: es algo que la aplicación se declara a sí misma.**

Lo que gana con eso, y por qué importa: un borrado **completamente silencioso** (antes el camino de dos argumentos
obligaba a dejar al menos una entrada de auditoría, aunque fuese falsificada), y **el `INSERT` arbitrario en
`user_tombstone` que la 0009 le había quitado** — con lo que se puede fabricar un tombstone con el digest de una
cuenta viva y **obstruir el derecho de borrado de esa persona**, u ocupar seudónimos que una reconciliación futura
necesitará.

**La decisión que esto fuerza, y la tomo ahora:** la salida **no** es un guarda mejor ni una cuarta función. Es que
**la reconciliación no corra como `melora_app`**. Los pasos 3, 5 y 6 se ejecutarán con la **conexión del
propietario**, que `_prepare` todavía tiene en memoria cuando la compuerta se evalúa (las credenciales se descartan
**después**, en `api_entrypoint.py:125`, medido por la auditoría). Con eso:

- **no se añade NINGUNA capacidad a `melora_app`** — que es estrictamente mejor que «menos privilegio más tres
  puertas de escape permanentes», que es lo que hay hoy;
- las tres funciones `SECURITY DEFINER` dejan de ser necesarias para la aplicación, y su `GRANT` a `melora_app` se
  retira;
- y `melora_app` pierde el `UPDATE` sobre `restore_reconciliation`: le basta `SELECT` para la compuerta.

Eso **enmienda** la frase de ADR-0004 §8.4 *«con el rol `melora_app`»*, y el motivo queda escrito: esa frase se
eligió por mínimo privilegio, y lo medido demuestra que con las puertas de escape el resultado es **más**
privilegio, no menos.

**F3 — MEDIA, latente.** El `DETAIL` de PostgreSQL puede acabar en el log de arranque con un seudónimo o **la fila
entera** (`Failing row contains (…)`): `hide_parameters=True` oculta los parámetros pero **no** el `DETAIL`, y sólo
el paso 5 sanea sus errores. Cierre: envolver cada paso como hace el 5 (clase y SQLSTATE, `from None`).

**F4 — BAJA**, y coincide con el L1 de la revisión: la ficha no cubre las escrituras de los pasos 5, 6 y 8, y ni
`assert_claim_held` ni el latido miran `lease_expires_at`.

**Y una hipótesis suya que coincide con el B2 de la revisión por otro camino** (las dos la encontraron
independientemente): el **último Owner resucitado** deja el paso 5 fallando en cada arranque. Que dos lecturas
distintas lleguen al mismo sitio es la señal más fuerte de que es real.

**Hipótesis que hay que comprobar y no está en el diff:** que **el worker no evalúa la compuerta**. Lo único que lo
retiene es `depends_on` del compose, que sólo actúa en `compose up`; un worker reiniciado por separado trabajaría
**durante** la reconciliación. Si se confirma, es un agujero del tamaño de B1.

### Y lo que falta de P4 que ninguna de las dos buscó, porque no está en el diff: el worker y las dos defensas

Verificado por mí tras la hipótesis H2 de la auditoría: **sólo `api_entrypoint.py` evalúa la compuerta. El worker
no la mira en absoluto** (`grep` de `restore_gate` en `src/`: ninguna coincidencia fuera de `api`).

Y ADR-0010 **§3.3.2 lo exige con todo detalle**, así que no es una mejora: es alcance de P4 sin hacer.

> *«2. Evaluar la compuerta en solo lectura: marcador S1 y `J_max` del diario, desde el montaje de solo lectura de
> `/data/instance`; y … `restore_reconciliation.state`, desde la base de datos con `melora_worker`. El worker nunca
> reconcilia. 3. Con la compuerta cerrada: no reclama jobs, no ejecuta el scheduler …, no escribe en `/data/media` y
> no llama a proveedores. Mantiene el heartbeat con estado `gated` … 4. Con la compuerta abierta: … la consulta de
> reclamación de jobs y la transacción de exclusión del scheduler exigen `restore_reconciliation.state = 'idle'`.»*

**Lo que eso significa hoy:** un worker reiniciado por su cuenta —`depends_on` sólo actúa en `compose up`—
trabajaría **durante** la reconciliación, con las identidades resucitadas todavía activas y antes de que el paso 4
las desactive. Es un agujero del tamaño de B1.

Y §3.3.1 añade **dos defensas más que tampoco existen**:

- *«Cada proceso de Uvicorn comprueba en su `lifespan` que la compuerta sigue abierta y **termina** si no lo
  está.»*
- *«Los procesos `api` en servicio escuchan con `LISTEN` los cambios de `restore_reconciliation`. Si su estado deja
  de ser `idle` … **dejan de aceptar peticiones y terminan**.»*

**Y el mismo ADR confirma el fondo de B1:** su tabla de señales pone «el diario va por delante» como **S2**, que es
«pendiente», mientras S4 es «diario ausente, ilegible, de otra instancia o corrupto». O sea que `startup.py:106`
**confunde una señal de pendiente con un fallo cerrado**, y §3.3.1 paso 3 reserva el fallo cerrado para S4 y S5.

### Y lo que la revisión NO cubrió, dicho por ella misma

No abrió el paso 6, el paso 7, las migraciones 0077 y 0078 ni el cuerpo de varias pruebas. **Eso también es
información**: el veredicto es parcial, así que no vale como gate completo de P4 aunque se arreglen B1 y B2.

### Ronda dos: lo cerrado y lo medido (2026-11-21)

**La batería completa de integración sobre P4: 2 rojas, 3230 verdes, 2 h 08.** Las dos las produjo una prueba
escrita en P2 **para fallar a propósito con la instrucción puesta**, y las dos eran consecuencia real de las cuatro
migraciones nuevas. Vale la pena anotar que el mecanismo funcionó: ninguna de las dos la habría encontrado leyendo.

1. `restore_reconciliation` sin clasificar → `DATA_IN_DUMP`. Excluir sus filas sería **peor**: `pg_restore --clean`
   dejaría la tabla con cero filas, que es lo que la fila única sembrada existe para evitar.
2. La sonda del lector de instantáneas apuntaba a la 0075 con la cabeza ya en la 0080. **Y arreglarla como pedía el
   mensaje no bastaba:** la autorreparación de esa prueba **reaplica la cabeza**, y la 0080 creaba su función con
   `CREATE FUNCTION` a secas. Medido contra `melora_ci`: la forma antigua falla con `DuplicateFunctionError`, la
   nueva pasa. La 0078, la 0079 y la 0080 pasan a `CREATE OR REPLACE`, que ya era la forma de las otras **13**
   migraciones con funciones del proyecto; las de P4 eran las únicas que se desviaban.

   *Lección transferible:* una prueba que dice exactamente qué valor poner invita a ponerlo sin leer la premisa que
   el propio comentario declara. Aquí la premisa era «la cabeza es idempotente» y había dejado de ser cierta.

**F2 cerrada (`b2424264`).** El rojo que la justifica no es una aserción que cambia: es un **`DID NOT RAISE`** en el
caso de la cuenta real, o sea que con `p_reconciling = NULL` la cuenta **se borraba**. La 0081 pone la guarda sin
copiar el cuerpo: lo importa de la 0079 e inserta la guarda sobre un ancla que exige ser única, con `RuntimeError`
si la 0079 cambia.

**F1: decidido que la reconciliación corra como `melora_owner`** (enmienda a ADR-0004 §8.4, con el motivo escrito).
Cuatro premisas medidas antes de encargarla, y **dos cambiaron el encargo**:

| premisa | lo medido |
|---|---|
| ¿Revocar `EXECUTE` a `melora_app` rompe el borrado en servicio? | **No.** La envoltura de dos argumentos es `SECURITY DEFINER` y de `melora_owner`, así que dentro de ella `current_user` ya es el propietario |
| ¿`PUBLIC` conserva `EXECUTE`? | **No** en ninguna de las cuatro: las tres migraciones lo revocaron. Medido con `has_function_privilege`, no leyendo `GRANT`s |
| ¿Alguna guarda depende del rol que conecta? | **Sí, y sale a favor:** A2/N1 acepta `actor_kind = 'system' AND session_user = '<propietario>'`, y `session_user` **no** cambia dentro de una `SECURITY DEFINER`. La rama de actor `system` estaba escrita desde la 0064 pensando en una conexión de propietario |
| ¿Hay una conexión de propietario viva en la compuerta? | **No.** `apply_migrations()` toma el cerrojo, migra y **lo libera**. Lo que queda son las credenciales. Esto **corrigió una frase falsa** que yo ya había escrito en la enmienda del ADR, y además es bueno: sin el cerrojo de migración, una segunda réplica contiende por el *lease* en vez de morir por `migration_lock_timeout_ms` |

Y un efecto que no buscaba y conviene dejar escrito: **el disparador que sella `occurred_at` y
`retention_days_at_insert` exime al propietario de `audit_event`** (0009, por ADR-0006 §13.6), y `audit/store.py`
omite esas dos columnas **a propósito** «porque las sella la base». Medido: las dos tienen `DEFAULT now()` y
`DEFAULT audit_retention_days()`, **idénticos a lo que pone el disparador**, y son `NOT NULL`. O sea que escribir
auditoría desde la conexión del propietario deja los mismos valores y no hay que tocar `store.py`. **Queda anotado
porque la coincidencia no es evidente**: un cambio futuro en el disparador o en los `DEFAULT` la rompería en
silencio, y nadie lo notaría.

### B1 tiene un SEGUNDO bloqueador, dentro de la propia reconciliación (hallado el 2026-11-21)

Arreglar el rechazo del arranque **no basta**, y esto lo encontré yo siguiendo el aviso de que mi diseño de B1
cubría la mitad de mi propia nota. El apunte de B1 ya nombraba dos sitios (`startup.py:106` y `writer.py:409`) y mi
diseño sólo atacaba el primero. Lo medido al leer el segundo:

**El paso 2 de la reconciliación *es* `flush_and_checkpoint`.** `append_missing_tombstones` no es más que una
llamada a él. Y el vaciado pasa por `_require_tail_matches_mirror`, que lanza `JournalCorrupt` cuando
`tail.last_generation > mirror_generation` — **exactamente la condición del escenario de restauración**. Así que,
incluso con la compuerta alcanzable, la reconciliación **moriría en el paso 2** con `journal_append_failed`, la
compuerta se quedaría cerrada y el arranque fallaría en cada intento.

**Y explica por qué la prueba pasaba:** con `J_max == H_db` el diario no va por delante, así que la guarda **nunca
se dispara**. La prueba vacua y este bloqueador son el mismo agujero visto por los dos lados.

**El mecanismo que hace falta ya existe a medias, y eso es lo útil.** `_append_pending` ya distingue
`row.generation <= last_generation` → *«ya está en el fichero (vaciado interrumpido antes de marcar): sólo se
marca»*. Pero lo valida con `_require_row_is_file_tail`, **contra la última línea**, porque está pensado para un
vaciado interrumpido. En una restauración las filas pendientes están **en medio** del fichero.

Razonamiento sobre las generaciones, que acota el arreglo más de lo que parecía: el contador y la fila se confirman
en la misma transacción, así que `H_db` es la generación máxima del espejo y toda fila pendiente tiene generación
`≤ H_db ≤ J_max`. O sea que en el caso de restauración el paso 2 **no tiene nada que anexar**: todas sus filas
pendientes están ya en el fichero. Su trabajo es **contrastarlas con la línea de su propia generación y marcarlas**.
(Que falten líneas del fichero es otro caso, y es el que P5 convierte en fallo cerrado.)

`read_journal_fields` ya entrega las líneas indexadas por generación —el paso 8 las usa así—, así que la
comparación está disponible sin leer el fichero otra vez.

**Y el arreglo no puede colgarse de la señal «va por delante», que es lo que yo iba a hacer.** Hay un caso con
`J_max == H_db` —el diario **no** va por delante— en el que el volcado trae filas pendientes de un vaciado
interrumpido. Entonces `verify_journal_against_mirror` pasa, `prepare_journal` vacía, la fila pendiente **no es la
última línea** y `startup.py:160` convierte eso en *«está corrupto; no se arranca»*. La compuerta tampoco se evalúa,
y un retorno anticipado condicionado a «va por delante» **no lo cubre**.

Así que la forma correcta es el **orden**, no una excepción: partir la preparación del diario en
**verificar (sólo S4) → compuerta → reconciliar → inicializar y vaciar**. Con eso no hace falta ninguna segunda
llamada ni ninguna bandera, y el paso 2 marca toda fila pendiente `≤ J_max` contra la línea de su propia generación
**sea cual sea la señal que cerró la compuerta**. `_require_tail_matches_mirror` se queda intacta para el vaciado
de servicio, que es donde la guarda sí debe seguir siendo estricta.

**Un tercer bloqueador que busqué y NO existe**, y conviene dejarlo escrito para no volver a buscarlo: ningún paso
del 3 al 7 mueve el contador antes del 8. El cuerpo de la 0079 con `p_reconciling = true` **lee**
`journal_generation` y retorna **sin incrementarlo ni insertar en el espejo**, y su propio docstring da el motivo
(«en una reconciliación esos borrados YA están en el diario: llamarla tal cual duplicaría entradas y rompería la
aserción del paso 8»). Y `stage(` no aparece en `backup/` ni en `reconcile.py`. Eso sí se diseñó bien.

### La pieza del worker, dimensionada antes de encargarla (2026-11-21)

Lo medido, para que el encargo no lo re-derive:

| hecho | estado |
|---|---|
| El montaje de solo lectura que §3.3.2 exige | **ya existe**: `instance:/data/instance:ro` en el servicio `worker` |
| `melora_worker` puede leer `restore_reconciliation` | **No** |
| …`security_journal_state` | **No** |
| …`security_journal_entry`, `user_tombstone` | No, **y no las necesita**: S5 no es del worker y no tiene `k_tombstone` (§3.3.2) |
| Paso 1 de §3.3.2 (versión de esquema) | **ya está**: `worker/main.py:98`, `check_schema_or_raise` |
| El «heartbeat con estado `gated`» de §3.3.2 paso 3 | **localizado, y es más barato de lo que temía**: el latido del worker es una **línea de registro** en `run_idle_loop` (`logger.info("heartbeat: mantenimiento en marcha")`), no una tabla ni un estado persistido. El de `worker.py` es otra cosa: el *lease* de un job. Así que «con estado `gated`» **no necesita ninguna migración de vocabulario** ni toca la prueba de arquitectura de enums |

Así que la migración de permisos de esa pieza son **exactamente dos** `GRANT SELECT`, no cuatro. Y como las dos
tablas del diario están bajo la prueba de arquitectura de escritor único, la lectura de S2 por parte del worker
**tiene que entrar por `platform/security_journal/`**, no por una consulta suelta en el worker.

**Y una decisión que es mía, dicha como mía:** el ADR propone reevaluar «con backoff (de 5 a 30 s [PROPUESTA])».
Busqué ficha D-NN y **no hay ninguna**, así que la marca sólo prueba que nadie tocó la línea. No la subo al owner
porque con la compuerta cerrada **`api` tampoco sirve**: el usuario no ve un worker lento, no ve nada. Es un valor
interno, y me quedo con el 5→30 s que el ADR propone.

**Dato duro para la pieza del worker**, medido hoy: `melora_worker` **no tiene `SELECT`** sobre
`restore_reconciliation`, y ADR-0010 §3.3.2 le exige evaluar S1, S2 y S3 «desde la base de datos con
`melora_worker`». Así que esa pieza necesita una migración de permisos, no sólo código. Y
`test_restore_reconciliation_table.py::test_app_puede_leer_y_actualizar_y_nadie_mas_escribe` afirma hoy
`worker_any: False` y `app_update: True`: **las dos aserciones cambian**, cada una en una pieza distinta.

## 72. La revisión de la ronda dos: APROBADO CON RESERVAS, y lo que verificó limpio importa tanto como lo que halló (2026-11-21)

Los cuatro bloqueantes de la ronda uno (F1, F2, B1, B2) quedan cerrados. Y **las dos preguntas que puse por delante
en el encargo, que eran las que me quitaban el sueño, salen limpias con el trazado hecho**:

- **`ReconciliationFlush` NO es alcanzable desde el camino de servicio.** Único sitio que la construye:
  `append_missing_tombstones`, cuyo único llamador es el paso 2. Los nueve caminos de servicio usan la política
  estricta por omisión. Y el paso 2 sólo corre con la compuerta cerrada **y reevaluada bajo el cerrojo**. Además
  conserva `_require_same_instance`, así que no pierde H1/B2.
- **El rol de propietario no deja capacidad nueva en servicio.** `create_reconciliation_engine` sólo se instancia en
  la preparación y se cierra en su `finally`; `app.state.restore_gate_engine` es el motor de **aplicación**. Y la
  vida de la credencial de propietario en `settings` **no es nueva**: ya la usaban dos llamadas antes de este diff
  (comprobado contra `8d95edf3`). Lo que cambió es que el docstring dejó de mentir.

### Tres hallazgos medios, y el primero tiene camino de fallo irrecuperable

**MEDIA-1.** El paso 4b **confunde «el sujeto ya no existe» con «no puedo evaluar al sujeto»**. El índice de digests
se construye sólo con las versiones del llavero, así que una línea con una `digest_key_version` **ausente** del
llavero no casa nunca y se cuenta como sujeto inexistente, que es un resultado *benigno*. Camino concreto: en un
traspaso, la **degradación** del saliente se omite así, la **promoción** del destino sí se aplica si su digest usa
otra versión que sí está, y entonces se viola el índice único de Owner ⇒ `failed` ⇒ **la compuerta queda cerrada y
cada arranque repite el mismo fallo**, sin salida sin intervención manual. Y **S5 no protege esto**: sólo compara
las versiones de `user_tombstone` contra el llavero, no las de las líneas de rol y estado.

**MEDIA-2.** `role_changed` con `to = "owner"` se acepta en el plan, y el servicio **nunca** puede escribirlo
(`ASSIGNABLE_ROLES` excluye `owner`, «ni desde ni hacia owner»). O sea que sólo puede venir de un diario manipulado
o de un error futuro — y el plan lo aplicaría **sin la degradación emparejada**, con el mismo final permanente que
MEDIA-1. Rechazarlo convierte un error de integridad opaco en un fallo cerrado legible.

**MEDIA-3, y esta es mía.** Las guardas **sí se conservan todas** en la cadena 0079 → 0081 → 0083 (lo verificó paso
por paso), y los `count(ancla) != 1` hacen que editar un anclaje falle ruidosamente. Pero la fragilidad real es
otra: la plantilla se importa **en tiempo de ejecución de la migración**, así que cualquier edición de la 0079 que
**no toque los anclajes** se propaga en silencio. Una instalación nueva que corra 0079→0084 obtendría un cuerpo
**distinto** del de una base ya en 0084, con la misma cabeza de Alembic y sin ninguna migración que lo registre. Es
exactamente el fallo que la inmutabilidad de migraciones evita.

> **Y lo digo entero porque la decisión fue mía:** este diff **edita cuatro migraciones ya escritas** (0077-0080,
> `CREATE FUNCTION` → `CREATE OR REPLACE`). Hoy es inocuo porque la base del owner está en 0074 y sólo `melora_ci`
> las había aplicado, y lo medí antes de hacerlo. Pero la regla de inmutabilidad es la que ha protegido 0033/0034,
> 0040/0041, 0045, 0051-0054 y 0067-0069, y conviene que quede escrito que la salté con un motivo, no por descuido.

### Lo que dijo de las pruebas, que es la parte más afilada del informe

- **Las dos pruebas de la excepción del `lifespan` usan un doble**, así que demuestran que la rama hace lo que dice,
  **no** que una base realmente inalcanzable produzca `OSError` y no `SQLAlchemyError`. La cobertura del
  comportamiento real es **incidental y vive en un fichero de M19** (`test_realtime_lifespan`, motor real con
  `db_port=1`). Si alguien lo cambia, el estrechamiento queda sin red.
- **El primer caso del escenario no ejercita el 4b**: todas sus líneas sintéticas son `user_disabled` de sujetos
  inexistentes, así que `roles == 0` y la comprobación de Owner se salta. La única cobertura real del 4b es el caso
  del traspaso. No es un verde falso, pero **cubre menos de lo que su nombre sugiere**.
- **Efecto no documentado sobre la base compartida:** la contención **revoca TODAS** las sesiones, refrescos e
  invitaciones de `melora_ci`, no sólo las del escenario. La fuga de `user_tombstone` sí estaba medida y anotada;
  ésta no estaba dicha en ninguna parte, y explica rojos raros en una batería completa.

### Menores, con dos que valen más de lo que su etiqueta dice

- **BAJA-1:** el comentario del paso 5 de la 0079 **no entra** en el bloque que la 0083 sustituye, así que sobrevive
  en la función instalada diciendo «si por lo que fuera no estuviera, se inserta» justo encima del `RAISE` que hace
  lo contrario. Quien lea `\sf public.delete_user_account` en producción **lee lo falso**.
- **BAJA-2:** el docstring enumera `external_account_unlinked` como de P6 pero el conjunto no lo contiene. Hoy no es
  defecto porque el tipo no existe; el día que P6 lo cree, un diario que lo traiga deja a `api` sin arrancar. El
  remedio que propone es el bueno: una prueba que exija que **todo** valor de `JOURNAL_KINDS` esté clasificado.
- **BAJA-3:** la rama `not_needed` del bucle de la compuerta es la única que **no espera**; si las dos evaluaciones
  discreparan de forma persistente, giraría a toda velocidad tomando el `flock` del diario.
- **BAJA-4:** `read_journal_fields` lee con `read_bytes()`, sin el `flock` que H2 exige y que `read_journal_tail` sí
  toma. El fallo es cerrado, así que el coste es un **diagnóstico equivocado** («cadena inválida» cuando la causa
  fue un anexado concurrente).
- **BAJA-5:** contención del `flock` entre el worker (cada 5-30 s) y el paso 2 (que lo retiene todo el vaciado). Los
  dos topan a 10 s y tratan el tiempo agotado como «cerrado», así que es benigno.
- **BAJA-6:** deriva documental concreta y en el sitio que más daño hace: ADR-0004 §7.2 y ADR-0010 §3.3.2 siguen
  diciendo que el worker lee `deletion_generation`, y lo que la 0084 concede es **`security_journal_state`**. Es la
  tabla que la próxima persona usará para decidir un `GRANT`.

### Y lo que declaró NO haber abierto, que es lo que hace su veredicto utilizable

No ejecutó nada (se lo prohibí yo, por la batería en paralelo), así que todo «verificado» es lectura. Y no abrió
**la cobertura principal del 4b** (`test_restore_reapply.py`), ni `test_reconciliation_run.py`, ni las pruebas de
concurrencia, ni comprobó si la mutación de B2-d demuestra lo que dice. Lo dice él mismo: **ahí puede quedar el
verde falso**. Eso acota mi confianza con precisión, que es exactamente para lo que pido esa sección.

## 73. La auditoría de la ronda dos: APROBADO CON RESERVAS, y el mejor hallazgo del día es de ella (2026-11-21)

**Ninguna regresión en código de servicio, y F1 y F2 cerradas de verdad**, verificado por camino y no por la prosa
de los docstrings. Y dos cosas que persiguió como regresión **y resultaron falsas**, documentadas por ella misma
para que nadie las reabra: el sello de la auditoría escrita como propietario (los `DEFAULT` coinciden con el
disparador, que es justo el aviso que yo había anotado) y la retirada del rechazo S4 del arranque (la condición es
**literalmente** la de S2, y el vaciado de servicio conserva la política estricta).

### H2 — El hallazgo que ni yo ni la revisión vimos, y deja F1 abierta en silencio

**La 0082 revoca al rol LITERAL `melora_app`; la 0079 concedió al rol CONFIGURADO**
(`validate_role_name(load_settings().db_app.user)`). Si un despliegue usa otro nombre **y** existe un rol llamado
`melora_app`, los cuatro `REVOKE` son **no-ops** y el rol real **conserva** `EXECUTE` sobre las tres funciones y
`UPDATE` sobre `restore_reconciliation`: **F1 sigue abierta exactamente como se encontró en la ronda uno, y sin
ninguna señal**.

Y lo que lo remata: **ninguna prueba afirma hoy que esos dos privilegios sean falsos**. O sea que la pieza que
convierte la decisión de F1 en un límite real **no está cubierta por el único aserto que la mediría**. Mi propia
medición con `has_function_privilege` no podía distinguirlo, porque en mi entorno el rol configurado **es**
`melora_app`.

> **Y aquí hay un error mío que propagué a varios encargos.** Yo escribí «el nombre del rol va literal, norma del
> proyecto (ADR-0044, medición 25)» y los agentes me siguieron. La cita es real pero **la aplané**: lo que la
> medición 25 estableció es que un literal **falla ruidosamente** si el rol no existe —*fail-closed*— y que
> `melora_app` ya aparece literal en las 0067-0069. No estableció una norma general. Medido ahora: **56 migraciones
> usan el rol configurado y sólo 3 el literal**, y las tres son de P4 (0078, 0080, 0082).
>
> **El hallazgo de la auditoría es más fino que la medición 25 y la complementa:** el literal es *fail-closed* para
> un `GRANT` o un `ALTER DEFAULT PRIVILEGES` —que es lo único que la 25 examinó— y **_fail-open_ para un `REVOKE`**,
> porque ahí el no-op silencioso deja el privilegio puesto. Esa asimetría es nueva y es la que importa.

**Arreglo decidido, y cierra dos cosas a la vez:** (1) la 0082 resuelve el rol como lo hizo la 0079 para el `GRANT`
emparejado —concesión y revocación por la misma resolución es lo obvio—, y (2) **una prueba en la cabeza** que
afirme los dos privilegios en falso. Lo segundo es lo que de verdad garantiza el estado final, y además cierra la
trampa de re-ejecución del punto siguiente, que es mía.

### La salvedad del punto 1, y es consecuencia directa de un cambio mío

Pasar `CREATE FUNCTION` a `CREATE OR REPLACE` en la 0078, la 0079 y la 0080 —que hice esta mañana para que la sonda
del lector de instantáneas pudiera autorrepararse— volvió sus `upgrade()` **re-ejecutables**, y esos `upgrade()`
**siguen conteniendo `GRANT EXECUTE … TO <app>`**. Antes, una reejecución moría en «la función ya existe». Ahora un
`alembic upgrade 0080` explícito, o que una de las tres vuelva a ser cabeza en una reparación, **devolvería el
`EXECUTE`** que la 0082 revoca. Es exactamente la trampa que la propia 0082 documenta en su docstring, y vive
dentro del repositorio **por mi cambio**. La prueba en la cabeza la caza.

### H1 — El paso 4b FALLA ABIERTO, y es el mismo defecto que la revisión halló por otro camino

Las dos lecturas llegaron a él independientemente, que es la señal más fuerte de que es real. La auditoría lo
enmarca mejor: **todo el subsistema falla cerrado ante un llavero que no cubre el diario, y el 4b es el único sitio
que falla abierto.** El `missing` del paso 1 se calcula **sólo sobre las líneas `user_deleted`**, y S5 sólo compara
las versiones de `user_tombstone`; ninguno mira las líneas de rol y estado.

Camino concreto suyo, distinto del de la revisión y más fácil de creer: copia en T0 → un admin **desactiva** la
cuenta X en T1 → el llavero rota en T2 y esa versión deja de estar → se restaura en T3. La contención sólo desactiva
**identidades resucitadas**, así que X no entra; el 4b no la encuentra; **X queda activa con la desactivación
perdida**, y la auditoría del cierre lo registra como «1 sujeto inexistente omitido». Igual para una degradación.

### Lo demás

- **H4, un hueco real pero anterior a este diff:** la contención no revoca `credential_reset`, y la tabla **está en
  el volcado**. Así que un reset que un admin revocó a mano después de la copia **vuelve vivo y utilizable**. El
  canje revalida al emisor, así que el de un emisor degradado por el 4b se rechaza; el revocado a mano, no. Y la
  lista de revocaciones de la contención se justifica en su docstring con «el volcado resucita lo revocado
  después», que es **exactamente** este caso. Omisión en esa lista.
- **H6, y es una corrección a mi razonamiento:** mi argumento para la excepción del `lifespan` es **circular**. La
  comprobación existe por la ventana *entre* `_prepare` y el puerto, y la exención asume que el resultado de
  `_prepare` sigue valiendo **en esa misma ventana**. El comentario debe decir «asumo que `_prepare` sigue siendo
  válido», no «`_prepare` lo impide». Verificó además que no hay ningún camino que monte la app y sirva sin pasar
  por `_prepare` (ni fábrica de uvicorn, ni app a nivel de módulo).
- **H8, el único hueco de F3 que queda:** `claim_reconciliation` evalúa ahora la compuerta **fuera** del envoltorio
  saneador, así que un `SQLAlchemyError` de ese tramo sube hasta `DatabaseUnavailableError(str(exc))` y se registra
  crudo. Consecuencia directa del arreglo de M2. Estrecho —esas sentencias son lecturas sin parámetros de usuario—
  pero real.
- **H7, informativo y merece una frase de decisión en el ADR:** la cadena del diario es SHA-256 **sin autenticar**,
  y con el 4b el diario pasa a ser una entrada que **concede rol**. Lo modera que quien lo escribe es `api`, que ya
  puede escribir `app_user.role`, y que el operador está fuera del modelo de amenaza. Lo que **no** se modera es la
  **persistencia**: unas líneas plantadas sobreviven a una restauración desde una copia anterior al compromiso y se
  reaplican **como `melora_owner`** en ese arranque. O sea que el diario se vuelve un canal por el que un
  compromiso pasado se reaplica sobre una base limpia.
- **H9:** el worker no gana nada más que la compuerta. `journal_generation` es un contador global y no recibe las
  tablas con sujetos. Correcto y mínimo.
- **H3 y H5** coinciden con la revisión (emparejar ignorando la versión; la rama sin espera).

### Qué NO auditó

No ejecutó nada: **ninguna de sus afirmaciones está respaldada por una ejecución**. Y **no abrió las ~1700 líneas
de pruebas del diff**, así que no ha comprobado si alguna es vacua ni si alguien vio su rojo. Tampoco ADR-0010
§3.3.1, ADR-0039 §6 ni las especificaciones, así que **no puede decir si el código y los documentos se
contradicen** más allá de la enmienda que sí leyó.

## 74. La compuerta del `lifespan` se abstiene si la base no responde, y eso deja una ventana (2026-11-21)

`_require_open_restore_gate` del `lifespan` (`interfaces/http/app.py`) no opina cuando la base **no se puede
alcanzar** (`OSError` al abrir la conexión) y deja servir. La excepción es correcta y estrecha —un `SQLAlchemyError`
sí propaga—, pero **asume** que el veredicto de `_prepare` sigue valiendo, y esa comprobación existe justamente para
la ventana en la que puede haber dejado de valer. Mi comentario original derivaba la excepción de `_prepare`, que es
**circular**; lo encontró la auditoría (H6) y ya está reescrito como supuesto.

**La ventana que queda, dicha entera:** si la base se vuelve inalcanzable entre que `_prepare` termina y el puerto se
abre, y vuelve con una restauración pendiente, `api` queda sirviendo sin que nadie haya evaluado la compuerta.

**Por qué se acepta por ahora:** con la base inalcanzable en ese instante ninguna petición puede leer ni escribir
nada, y el arranque siguiente vuelve a evaluar. O sea que el daño exige una secuencia muy concreta: caída justo en
esa ventana, vuelta con restauración pendiente, y ningún reinicio.

**Lo que lo cerraría:** reevaluar la compuerta en la **primera conexión que funcione** después de una abstención, en
vez de dar por buena la abstención para toda la vida del proceso. Es más trabajo de lo que vale hoy (el despliegue es
monoproceso y `_prepare` corre antes), así que queda anotado, no hecho.

## 75. Dos ramas del paso 4b sin prueba propia (2026-11-21)

Las anoto porque son justo el tipo de hueco que un verde tapa: el código las tiene, se razonaron, y ninguna prueba
las recorre.

1. **El entrante de un traspaso es una identidad resucitada.** Se omite el traspaso entero y se cuenta en
   `skipped_resurrected`. Es coherente con la atomicidad —promover a quien el paso 5 va a purgar es la trampa
   `LAST_OWNER`, y degradar sólo al saliente es media transferencia otra vez—, pero **no hay prueba**. La rama
   simétrica, el **saliente** resucitado, sí está cubierta de punta a punta por
   `test_restoring_a_backup_older_than_an_ownership_transfer_and_the_old_owners_deletion`.

2. **La ventana del `lifespan` con la base inalcanzable** (§74) no tiene prueba con un motor **real** y un puerto
   inalcanzable. La cobertura de hoy es **incidental** y vive en un fichero de M19, así que un cambio en esa prueba
   podría llevarse la única comprobación de esta rama sin que nadie lo note.

También sigue **sin medir** el código de salida real con Uvicorn arrancado y la compuerta cerrada: está razonado
(`server.started` en falso ⇒ `STARTUP_FAILURE`, R13-M1) y probado por unidad, pero no visto en un contenedor.

## 115. Lo que las dos puertas de M30 encontraron y se decide NO arreglar ahora (2026-12-01)

Las puertas de cierre de M30 (tema claro) devolvieron **BLOCK** la revisión y **PASS** la auditoría. Todo lo que
bloqueaba se arregló dentro del milestone. Esto es lo que **queda abierto a propósito**, con el motivo.

**A. El borrado de preferencias no va por la misma cola que las escrituras.**
`PreferencesStore.write` va encadenado en `_writeChain` del controlador; `PreferencesStore.delete`, que llama
`_forgetUserDeviceData` al cerrar sesión, **no** comparte esa cadena ni la cola `_enqueue` de `SecureTokenStore`.
Con el almacén lento, alguien que cambia un interruptor y cierra sesión acto seguido puede dejar la escritura
aterrizando **después** del borrado, y las preferencias de ese usuario se quedan en el aparato en contra de D-301.

**Por qué no ahora:** lo que sobrevive son tema, idioma e interruptores —ningún secreto— y el arreglo toca la cola
de un almacén que M30 ya ha tocado bastante. **Lo que haría falta:** que el borrado pase por la misma cadena que
las escrituras —como ya hace M29 §3.5 con `_enqueue` para las credenciales—, con una prueba que retenga la
escritura en un `Completer`.

**CORRECCIÓN (2026-12-02): la premisa de «la ventana es de milisegundos» dejó de ser cierta con C5, y la redacción
anterior la daba por buena.** Al hacer que **toda** carga con usuario persista, cada inicio de sesión y cada
reanudación dejan **dos** escrituras en `_writeChain`, cada una con hasta 5 s de plazo. Así que la ventana pasa de
«casi nada» a **hasta ~10 s con el almacén lento**. Lo midió la auditoría, y rectifico el texto en vez de dejar un
motivo que ya no se sostiene.

**Lo que la auditoría también estableció y conviene no perder, porque acota el riesgo:**

- **La escritura automática por sí sola NO recrea la clave.** `_persist` sale en la misma microtarea al final de
  `_load`, y el `delete` de `_forgetUserDeviceData` va detrás de varios `await` (el `logout` HTTP y el borrado de
  credenciales). Y el plugin atiende **en orden de llegada** en Android (un solo `HandlerThread`) y en Darwin (una
  cola en serie). **Sigue haciendo falta que el usuario toque un ajuste** en esa ventana.
- **Sin verificar:** los plugins de **Windows** y **Linux**. Si alguno no respetara el orden de llegada, en esa
  plataforma la escritura automática sí podría adelantar al borrado.
- **Qué quedaría escrito si se recrea:** el mapa **completo** más tema e idioma, no sólo los tres del aparato. No
  hay secretos ni actividad, y la clave va por `userId`, así que **otra cuenta nunca la lee**: sólo la recupera la
  propia cuenta si vuelve a entrar. Incumple D-301 sin exponer nada entre usuarios.

**B. En un aparato en español la app sale en dos idiomas.** `supportedLocales` incluye `es` y están los
`GlobalMaterialLocalizations.delegates`, pero la tabla española está vacía. O sea: los textos del **framework**
(selección de texto, tooltips de Material) en español y los de **la app** en inglés.

**Por qué no ahora:** es consecuencia directa de que el owner aparcara las 1498 cadenas
(*«esperate, vamos primero a terminar con el tema del diseño del tema claro»*), y desaparece sola cuando se
traduzcan. **Queda dicho porque matiza una afirmación mía:** dije que el mecanismo del idioma iba «sin cambio
visible», y en un aparato en español **sí** lo hay. Medido leyendo el código, **no** visto en pantalla.

**C. Las tres ventanas de lectura valen para toda la app, no sólo para el arranque.** Corregido ya en el texto de
ADR-0017; no se cambia el código, porque un almacén lento lo es igual en mitad de la sesión que al arrancar.

**D. La reanudación puede seguir tardando hasta 30 s.** Ahora la espera **se ve** (el control lo dice), pero no se
acorta. Acortarla es otra decisión, y pasa por preguntarse cuánto tiene sentido esperar a un almacén colgado.

## 119. Lo que la revisión del mecanismo del idioma deja abierto (2026-12-03)

Revisión del grupo 1 (mecanismo, `422f8d6f..HEAD`): un bloqueante (la barra lateral de escritorio congelaba sus
rótulos de administración; arreglado) y dos medios de pruebas (lista cerrada de contextos, caída al inglés;
arreglados). Queda abierto a propósito:

**A. Entradas que sobreviven a su getter.** La prueba de claves sólo exige que el literal aparezca en algún
`AppCatalog.of` de `lib/`, no que alguien lea el getter que lo envuelve. El revisor midió unos 55 miembros de
`AppStrings` sin lectores en `lib/`. Por ejemplo, `adminUsersChangeRole` / `'Change role'` y `albumSave`, que sólo
leen las pruebas. **Es código muerto anterior al idioma**: la traducción no lo crea, sólo lo hace visible. Limpiarlo
es un encargo propio.

**B. Texto ya guardado en estado conserva el idioma anterior** hasta que ese estado se reescribe. Son las notas de
`admin_merge_history.dart`, el mensaje de sesión terminada de `account_events_sync.dart` y los avisos en pantalla.
Es texto que ya está en pantalla o pendiente de mostrarse, y se regenera en su siguiente uso, así que no se trata
como defecto. (El revisor dijo que Spotify hace lo mismo; **no está comprobado**, así que no se cita como motivo.)
En la misma clase están los avisos de `lastfm_screen.dart` (`_setNotice`), que guardan el texto ya traducido en el
`State`.

**C. Bajos de las revisiones y la auditoría que no se arreglan en M30:**
- **El «System» del selector de idioma reutiliza el texto del tema** (`appearanceThemeSystem`, «Auto»). Si cambia
  uno, cambia el otro. Una clave propia lo desacoplaría.
- **«Sign out everywhere» se tradujo «Cerrar sesión en todo»**, cuando otras filas dicen «en todos los
  dispositivos». No es más débil, pero sí menos claro: **palabra para que la mire el owner en pantalla**.
- **`compactCount(-123)` daba «-,123» y ahora da «-123».** Es un cambio del inglés, pero sólo se llama con recuentos,
  que nunca son negativos.
- **Defensa en profundidad:** el servidor podría rechazar `{` y `}` en los nombres visibles
  (`account_rules.py:81`). **No sustituye** al relleno en una pasada (ADR-0045, última adenda), porque títulos y
  motivos siguen siendo texto libre.
- **La prueba de encadenados protege la forma que existía, no la clase entera** (auditoría de re-cierre). No ve:
  - `fill(...).replaceAll('{x}', …)`;
  - una variable intermedia;
  - un `switch` sin paréntesis seguido de `.replaceAll`;
  - `replaceFirst`;
  - una interpolación externa dentro de la plantilla.

  Hoy no se da ninguna en `lib/`. La garantía estructural sería exigir `fill` siempre, incluso con un solo
  marcador.
- **Dos definiciones de «marcador».** La prueba de claves usa `\{[^{}]*\}` y `fill` usa `\{(\w+)\}`. Un
  `{start-date}` futuro pasaría la prueba y saldría literal en pantalla. Hoy no hay ninguno; la solución es unificar
  el regex.
- **Suplantación por texto plano, anterior a M30.** Un nombre visible como «Joel disabled account Luis ·» sigue
  pudiendo engañar en la frase del registro de auditoría. Tres remedios posibles:
  - marcar actor y destino visualmente;
  - normalizar los caracteres de control al mostrarlos;
  - validarlos en el servidor.
- **El registro de auditoría muestra en crudo los eventos que el cliente no conoce.** Ejemplos:
  `backup.manual.requested`, `catalog.mix_candidate.created` y el tipo de destino `track`. Pasa igual en inglés,
  así que **no es de la traducción**. Darles frase es trabajo de producto.

## 118. Defectos del INGLÉS que la traducción destapa y no arregla (2026-12-03)

La migración al catálogo no cambia el inglés visible, a propósito. Pero al escribir el español aparecen defectos
del inglés que ya estaban, y conviene apuntarlos en vez de arrastrarlos:

**A. «1 songs».** `toastSongsCount` y `bulkDeferralMessage` dicen «1 songs» / «1 songs will download now» cuando el
número es 1. En español ya concuerdan (contexto `'one'`, ADR-0045 adenda). Arreglarlo en inglés es separar la clave
y tocar las pruebas que fijan el texto viejo.

**B. Tamaños con unidad fija.** `formatBytes` (justo antes de la sección 27-28 de `app_strings.dart`) escribe «MB»
con punto decimal; es la misma clase abierta que los decimales y los miles (`m30-appearance.md`, corrección del
tramo 9).

**C. Más plurales fijos (tramo 21).** En los ajustes del servidor, «1 lines pending» y «kept 1 days». La misma forma
que A.

**D. Decimales con punto en los tamaños (tramo 21).** `_trimmedDecimal`, junto a `storageDiskTotal`,
`storageCacheBytes`, `adminStorageBytes` y `serverFreeSpaceBytes`, escribe el punto decimal en los dos idiomas. Es
la misma clase que B y va al encargo de formato.

**E. El estado de la fila de pista se corta en los mixes, en los dos idiomas (medido en el emulador, 2026-12-03).**
En Daily Mix 1, las filas con botón «Download» muestran «Not on your s…» en inglés y «No está en tu …» en español:
el estado no se lee. El corte es **por diseño** —artista y estado son `Flexible` con elipsis
(`lib/ui/track_row.dart`, `_texts`)—, pero el resultado es que el estado se pierde justo en las filas donde es la
información útil. **No es de la traducción**: en inglés ya pasaba. En español se corta antes porque la etiqueta y
«Descargar» son más largas. Remedios posibles, decisión de producto: abreviar la etiqueta en esa fila, dar
prioridad al estado sobre el artista, o quitar el estado cuando la fila ya lleva el botón de descarga (que dice lo
mismo).

**F. Lo que queda en inglés con la app en español.** Son tres cosas:
- lo que viene del servidor: sus mensajes de error y los códigos crudos de auditoría (§119 C);
- los nombres propios: los títulos de los mixes (D-416), las marcas y el nombre del idioma;
- la casilla de género «Classics» (D-420, decidido por el owner).

Y tres que no son de la app, vistas en el recorrido completo del 2026-12-03: «Powered by Flutter» en Licencias, un
literal fijo de la `LicensePage` de Flutter; las biografías de Last.fm; y los recuentos de oyentes («431K») que manda
el servidor ya formateados. «Recomendaciones en Home» y «ADMIN» **no** son restos: son la traducción del owner
(`traducciones-del-owner.md`). Lo que el recorrido sí encontró, el nombre de dispositivo por defecto, se arregla:
D-421.

Por eso el owner decidió el 2026-12-03 quitar del selector de idioma la frase «la traducción está en curso» (D-419):
la app no avisa de ello. Para afirmar que no hay más casos no basta la prueba de claves, porque sólo ve las cadenas
del catálogo; hizo falta un barrido de literales sueltos (D-420).

## 117. La revisión ADELANTADA del idioma: lo que deja abierto a propósito (2026-12-02)

Pedí una revisión **a los cuatro tramos**, no al final, con un argumento de coste: quedan **veinte y pico** tramos
que van a **copiar el patrón**, así que un defecto de patrón cuesta cuatro ficheros ahora y veinticinco después.
**Valió la pena:** encontró un defecto medio que ninguna prueba cubría —los recuentos pegados a la etiqueta de
estado, que en inglés se sostenían («3 Failed») y en español salían rotos («3 Falló»)—, ya arreglado. Esto es lo
que **no** se arregla:

**A. Una clave inglesa admite UNA traducción, y el español tiene género y número.** Hoy conviven «Saved» →
«Guardado» y «Recently added» usada como sección y como criterio de orden, y **todas se leen bien**. El choque
llegará cuando un tramo necesite «Saved» para una playlist (femenino) o «Cancelled» en plural. **No se inventa el
mecanismo antes de tener el caso**; lo que sí está puesto es la regla: *reutilizar sólo si el español sirve igual
en género y número, y si no, parar y avisar* (`m30-appearance.md` §6.3.bis).
**CERRADA (2026-12-03):** el caso llegó en el tramo 8 (los rótulos de recuento de la importación de Spotify) y el
mecanismo es el contexto de `AppCatalog.of` (ADR-0045, adenda).

**B. Las FECHAS, como los decimales.** `'Updated {date}'` se rellena con `historyDateLabel`, que tiene los días y
los meses en inglés fijo, así que con el español activo sale **«Actualizado Mon, Oct 5»** — y además el orden
día/mes del español es otro. Lo arregla el tramo de Historial, que es donde vive esa función; conviene que sepa
que **también la usa la cabecera de mix**.

**C. Texto ya traducido guardado en el estado.** La cola guarda el texto resuelto de «Playing from», así que si se
cambia de idioma **mientras suena algo**, ese texto se queda en el idioma anterior hasta la siguiente
reproducción. No se guarda en disco. **Es una clase que crece en el tramo 5** (Reproductor y Cola): ahí hay que
guardar **el tipo** y resolver el texto al pintar.

**D. Coste de los getters: aceptable, con un matiz medido.** `AppCatalog.of` es una lectura de un mapa constante.
El único getter de colección que se lee **por fila** es `_primaryActionLabels`, que monta un mapa de 5 entradas por
fila de pista. Es barato; si algún día molesta, un `switch` lo elimina sin perder el idioma.

## 116. El RE-CIERRE de M30: lo que encontró la segunda vuelta y se deja abierto (2026-12-01)

Re-revisión **BLOCK** y re-auditoría **PASS** sobre `70f30558..HEAD`. El bloqueante lo decidió el owner y está
arreglado (**D-411**). Esto es lo demás, que **no** bloquea:

**A. `reducedMotion` se apaga un instante al CERRAR SESIÓN.** `_clearUserScopedState` invalida
`preferencesControllerProvider`, y su `build()` arranca en `defaultPreferences`, o sea apagado, hasta que llega la
lectura de la copia del aparato. `themeModeProvider` y `languageProvider` **no** se invalidan, así que el tema no
parpadea y el movimiento reducido **sí**. Contradice en ese tramo el motivo de D-410.
**Por qué no ahora:** medido que la pantalla de inicio de sesión **no tiene animación propia**, así que lo único
que podría animarse es la transición de ruta. **Lo que haría falta:** que `build()` arranque con el valor vigente,
y una prueba que invalide el controlador como lo hace la sesión de verdad (el doble actual no lo hace, así que la
prueba mide el resultado y no el camino).

**B. La barra de estado del sistema sólo se ajusta en la pantalla de arranque.** Es el **único**
`AnnotatedRegion<SystemUiOverlayStyle>` de `lib`. En las pantallas **sin `AppBar`**, si el tema cambia después
desde Ajustes, los iconos pueden quedarse del color de la paleta anterior. **Inferido leyendo, no medido en el
emulador.** **Lo que haría falta:** una región en la raíz, en `ThemeScope`, que siga a la paleta activa.

**C. Las claves viejas `melora.preferences.<id>` quedan huérfanas** tras el cambio de prefijo: el borrado al
cerrar sesión ya no las alcanza. Sólo afecta a instalaciones de **desarrollo**, porque la clave nació en
`b857bde4`, dentro de este mismo milestone.

**D. Tres pruebas nuevas son más débiles de lo que parecen,** y conviene saberlo antes de confiar en ellas:
- `melora_theme_palette_test` sólo comprueba que `textPrimary` difiere entre paletas; si `textMuted` coincidiera
  en las dos, sus cinco aserciones de `textMuted` serían **vacuas**. Falta `expect(light.textMuted, isNot(dark.textMuted))`.
- `painters_repaint_on_theme_change_test` construye los pintores a mano, así que seguiría verde aunque
  `NavIcon.build` pasara un color fijo.
- `connect_screen_unreadable_store_test` localiza el botón por **orden** (`.first`), lo que daría una roja
  engañosa si se reordena la pantalla.

**E. Los cambios hechos mientras falla la lectura de preferencias se pierden en silencio**, sin reintento ni
aviso. Es anterior a M30 y choca con `ui-feedback.md` §3.

**H. El velo de los diálogos de ESCRITORIO no sigue al tema, y los de móvil sí.** Las hojas de móvil usan
`AppColors.sheetScrim` (68 % en oscuro, **42 %** en claro, que es lo que dice `--scrim` del export de móvil); el
diálogo de escritorio (`melora_sheet.dart`, `_showDesktopModal`) lleva un literal fijo al **70 %** en los dos
temas. O sea que en claro el escritorio atenúa mucho más que el móvil.

**Por qué no se arregla ahora, y es una lección más que una tarea:** lo cambié, y lo revertí. Dos motivos, los
dos míos:

1. **El export de escritorio no define `--scrim`.** Comprobé la variable en el export de **móvil**, donde existe
   pero es para el fondo de una **hoja**, no para este diálogo. Cambiar el escritorio con esa evidencia es
   **diseñar**, que es exactamente lo que el owner me ha corregido tres veces en este milestone.
2. **Habría movido el tema oscuro** del 70 % al 68 % sin prueba que lo cubriera — justo lo que yo acababa de
   exigirle a un agente media hora antes, eligiendo `withAlpha(0x80)` precisamente para que el oscuro quedara
   byte a byte igual.

**Lo que haría falta:** mirar el escritorio en claro (nadie lo ha visto todavía) y, si chirría, decidirlo con el
owner como desviación o pedirle el valor a su diseño.

**I. La prueba de arquitectura sigue sin cubrir los NEUTROS OSCUROS con alfa.** La extensión de hoy prohíbe los
blancos translúcidos (`Color(0xNNFFFFFF)`), pero **no** los RGB neutros de la paleta con alfa —`0A0B14`,
`04050A`, `161832`, `121428`—. Y ésa es precisamente la forma del defecto que me mordió: el botón de volver del
hero llevaba `Color(0x800A0B14)`, que **no era ni opaco ni blanco**, y por eso **ninguna** de las pruebas lo vio.
Hoy quedan dos sitios de esa forma, los dos justificados (`mix_card.dart:112`, una píldora sobre portada, y el
velo de la H). **Lo que haría falta:** una tercera regla con esos dos como excepción comentada.

**G. Una prueba que pasa por el motivo equivocado, encontrada por la auditoría.** «Si falla la lectura de la copia
del aparato no se escribe nada encima» (`test/state/preferences_controller_test.dart`) usa un doble cuyo `read`
lanza en **todas** las lecturas, así que falla la **primera** —la de la cuenta— y **nunca llega** a la del
aparato. El nombre promete un caso que no ejercita: si alguien envolviera sólo `store.read(null)` en un `try` que
devolviera `null`, la prueba seguiría verde. **Lo que haría falta:** que el doble pueda fallar sólo para la clave
`null`. Es la misma forma que el `pytest.raises` sin `match` de `.claude/rules/testing.md`: *«se negó» sólo
demuestra que **algo** falló*.

**F. El PRIMER fotograma de Flutter sale con el tema por omisión**, antes de que se haya leído la preferencia del
aparato. **Medido en el emulador sobre el árbol ya arreglado:** tras ~10 s de pantalla nativa de Android, dos
fotogramas de Melora en oscuro (brillo 19.3 y 19.6) y luego el claro (230.9).

Es una ventana **distinta** de la que arregla `_load`, y por eso sobrevivió a ese arreglo: aquélla era el reinicio
**al reanudar la sesión**, y ésta es **antes de la primera lectura**. Desde D-411 el valor de omisión es
«Automático», así que sólo se nota cuando el tema elegido **difiere** del tema del sistema.

**Por qué no ahora:** la lectura del almacén seguro tarda 10-12 s en su primera llamada en este emulador, así que
acortar la ventana no es un ajuste sino una decisión de arquitectura — sacar el tema a un almacén más rápido,
o retener la pantalla nativa de Android hasta que la preferencia esté leída. **Las dos tocan ADR-0017 y el
arranque, que es lo más delicado que tiene el cliente.**

**Lo que esta entrada enseña, y por eso está escrita así:** la etiqueté mal la primera vez por fiarme del brillo
medio sin abrir los fotogramas, y la conclusión falsa llegó a un mensaje de commit y a un documento antes de que
la comprobara. El brillo **detecta** un cambio; **no identifica** la pantalla.

## 114. Séptima ronda: PASS las dos, y los tres que quedan ABIERTOS por la regla de parada (2026-11-30)

Revisión **PASS** y auditoría **PASS** sobre `d77a82b0`. Puse la **regla de parada por delante del encargo**: *un
hallazgo no bloqueante se registra y NO reabre el ciclo; sólo un BLOCK lo reabre*. Las dos devolvieron no
bloqueantes, así que esto es el registro y aquí se cierra el re-cierre.

**Lo que la auditoría confirmó, y era la pregunta que más pesaba.** La frontera afirma «nada tocado» para cualquier
fallo, y eso sólo vale si es **verdad en todos los caminos**. Lo verificó hoja por hoja: dentro de la llamada
envuelta no hay **ni un escritor** —ni fichero temporal, ni fila de auditoría, ni punto de control apartado, ni
log—, los `SELECT` del espejo **no llevan `FOR UPDATE`**, y `default_checkpoint_file()` es construcción de rutas
pura, **sin `mkdir`**. La afirmación se sostiene.

Y confirmó lo que a mí me parecía el argumento más fuerte de la frontera, con el detalle que lo decide: el
`RecursionError` del codec de `jsonb` **llega crudo y no envuelto en `DBAPIError`** (SQLAlchemy sólo envuelve un
error no-DBAPI cuando el contexto es nulo), así que **no** cae en la rama de base de datos —que daría **1**— sino en
la frontera, que da **2**. Si se hubiera envuelto, la frontera no lo vería.

### Los tres abiertos

**1. Una corrección a mi commit, y el recuento es peor que el del informe.** Escribí que el arreglo de
`read_checkpoint` «cubre a sus **tres** llamadores»; la auditoría dijo cuatro; **medido por mí: son SEIS sitios de
llamada en CUATRO módulos** (`checkpoint.py:221`, `journal_import.py:192` y `:422`, `rebuild.py:196` y `:369`,
`startup.py:460`). Es la novena vez hoy que una afirmación mía sale más estrecha que el dato, y van dos de recuento
—la regla de «contar antes de llamarlo norma» aplica también a los llamadores—.

Lo que importa de ese sexto: `checkpoint.py:221` es `_read_valid_checkpoint`, del camino que **escribe**. Con el
arreglo, un fichero anidado pasa de reventar el vaciado a clasificarse `UNVERIFIABLE`, y entonces
`_set_aside_unverifiable` **lo renombra a `.rejected-*` y el punto de control nuevo lo reemplaza**. O sea que el
arreglo convierte un cuelgue *fail-closed* en una **escritura**. **No es un agujero** —la prueba se conserva con su
nombre apartado, es exactamente lo que ya pasa con un fichero de basura, y quien pueda escribir ese fichero ya
conseguía lo mismo escribiendo basura—, pero mi frase describía menos de lo que el código hace.

**2. El último miembro vivo de la familia, y está en `rebuild`.** `rebuild.py:464` captura
`(JournalFormatError, ValueError, TypeError)` y **le falta `RecursionError`**, mientras su gemela
`_cross_check_against_mirror` (`journal_import.py:730`) ya lo lleva **con mi propio comentario explicando por qué**.
Entrada idéntica (el **volcado restaurado**: no confiable y **sin clave**) y disparador idéntico. Y el bloque del
CLI que valida la reconstrucción **no tiene frontera**, así que sale traza y **1** donde el contrato dice **2**. No
escribe nada: la validación precede a la compuerta y al apartado. **Preexistente, no de este diff.**

**El arreglo es una palabra en una tupla más su prueba gemela**, y no lo hago por la regla de parada que yo mismo
puse antes de preguntar: hacerlo sería la octava ronda con sus dos baterías. Queda especificado para que sea una
pieza de cinco minutos cuando el owner quiera.

**3. La frontera afirma además «repetir no ayuda»**, y para un `MemoryError` eso es un consejo **pesimista** —repetir
podría ayudar—. El daño es un consejo, no un estado falso, y el compromiso ya está escrito en el código.

### Lo que quedó comprobado y no hace falta tocar
`type(exc).__name__` **siempre** es un identificador del código: no hay `pickle`, ni `yaml.load`, ni `eval`/`exec` en
el subsistema ni en las copias, y `json.loads` no instancia clases de usuario. `UNREADABLE` está bien elegido: ya
agrupaba E/S, no-fichero-corriente, exceso de tamaño, JSON inválido y no-dict, la señal de hostilidad es
`INVALID_MAC` —que un atacante sin clave no puede producir— y `.reason` sólo llega a líneas de registro, nunca a una
decisión. Y `startup.py` queda cubierto: su avance del punto de control ya tiene `except Exception` y el contraste de
ventana falla **cerrado**.

## 113. Seis rondas enumerando no convergen: la frontera estructural, y tres afirmaciones mías acotadas (2026-11-30)

La sexta auditoría dio el juicio que hacía falta y no un hallazgo más: *«seis rondas añadiendo tipos a tuplas es
evidencia de que el método no converge»*. Tiene razón, y de ahí sale lo que de verdad cierra la familia.

### Lo que se hace (y por qué entra, con mi propio criterio)

**1. `read_checkpoint` devolvía «inverificable» para todo menos para esto.** Medido: su `json.loads` está dentro de
un `try` cuyo `except` es `(ValueError, KeyError, TypeError)`, y un `RecursionError` **es `RuntimeError`**: escapa.
Y `json.loads(b"[" * 3000)` lanza, con 3 KB bajo un tope de 64 KiB que la propia función ya comprueba.

**No es endurecimiento de la forma del dato, así que no cae en mi clase excluida:** **todas** las demás salidas de
esa función devuelven `_unverifiable(...)`, y el diseño dice que un punto de control ausente o inverificable **NO
rechaza**. O sea que un fichero anidado —que puede venir de un **cierre sucio o de una versión anterior**, sin
atacante— convierte una importación **legítima** en un fallo inexplicado. Y es el camino de **recuperación**: falla
justo cuando se necesita. Arreglarlo cubre de un golpe a sus tres llamadores: importación, arranque y reconstrucción.

**2. La frontera estructural en la consola.** La llamada de **validación** sólo lee (lo dice su docstring), así que
«rechazado, nada tocado» es **verdad para cualquier fallo**. Un `except Exception` **al final** del bloque —después
de los dos que ya clasifican bien— agota la familia **por construcción** en vez de por enumeración, y además tapa un
hueco que no se puede alcanzar desde dentro (ver abajo). **No** se pone alrededor de la importación real: ahí sí se
escribe y un fallo a mitad es **3**, no 2.

### Tres afirmaciones mías que esta ronda acotó

**(a) Mi prueba del borde no demuestra lo que dije.** Medido por la auditoría y confirmado por mí: el borde del
**forjado** y el del **parseo** son el mismo (**2995** los dos), así que **todos** los `False` de la búsqueda vienen
de la rama «no se puede forjar» y las ramas `except JournalImportError` y `pytest.fail` **no se alcanzan nunca**. Mi
frase «que siga verde con ese `pytest.fail` puesto demuestra que no se escapa ninguno» era **infundada**: es verde
por rama muerta. La prueba **sí** pilló la regresión —la banda divergente 2993..2995 es exactamente el rango que
comprueba— pero por la banda, no por el alambre trampa. Anotado en el propio código.

**(b) Y es frágil por donde no mire:** como `low` lo fija el forjado, cualquier cosa que le cueste un marco más baja
el borde y **arrastra la ventana**, y el bucle final seguiría pasando. Las dos puntas ya se afirman; esto queda
escrito para quien lo toque.

**(c) Lo que mi commit declaró cerrado es MÁS ESTRECHO de lo que dije.** Inferido por la auditoría leyendo el
SQLAlchemy instalado: no hay `json_deserializer` configurado, así que el dialecto registra el codec de `jsonb` con
`json.loads` y **el payload se deserializa al TRAER la fila** —antes del MAC y antes del `except` que añadí—. Para
anidamiento ≥ ~2997 mi arreglo **no llega a correr**. Lo que sí cierra, y es real y ancho, es la banda
**~1000..2996**: ahí el escáner de C pasa y la recursión de Python revienta. Sin verificar en ejecución (hace falta
base). **La frontera estructural tapa también ese hueco sin tocarlo**, que es el argumento más fuerte a su favor.

### Lo que NO hace falta tocar, comprobado
El **llavero** no parsea JSON. El **manifiesto** ya captura `RecursionError` explícitamente. Y dentro del cruce con
el espejo la tupla está completa: con el esquema en la mano (`generation`, `at`, `kind`, `payload` NOT NULL, con
CHECK de `kind` y de `generation >= 1`), un `AttributeError` exigiría un `at` que no fuese datetime —imposible en
`timestamptz NOT NULL`— y el `OverflowError` de la conversión de zona no puede ocurrir porque el driver ya devuelve
UTC.

## 112. El re-cierre de P9 encontró el mismo defecto TRES capas seguidas, y aquí está el criterio con el que paro (2026-11-30)

Las dos puertas sobre `d0c3e4cd`: **PASS** las dos. Y las dos vuelven a encontrar **el mismo defecto una capa más
abajo**, que ya es la tercera vez seguida. La secuencia, para que se vea la forma:

1. `parse_line` no comprobaba el **rango** de `generation` → cerrado en `d42dc61d`.
2. `parse_line` no comprobaba el **tipo** de nueve campos → cerrado en `d0c3e4cd`.
3. `parse_line` deja escapar **tres excepciones que no son `JournalFormatError`** → se cierra ahora.

**Lo medido por mí** (stdlib puro, `python -I`), porque esto decide el alcance:

| entrada forjada | lo que lanza | ¿necesita sha válido? |
|---|---|---|
| un entero de >4300 dígitos | `ValueError: Exceeds the limit (4300 digits)...` — **no** es `JSONDecodeError` | **no** |
| `[`×200000 + `]`×200000 | `RecursionError: maximum recursion depth exceeded...` | **no** |
| `"\ud800"` (sustituto solitario) | `UnicodeEncodeError: ... can't encode character '\ud800'` | **no** |

Las tres ocurren **antes** de la comprobación del sha, así que **un atacante no necesita un hash correcto**. Y
`journal_import` sólo captura `JournalFormatError`, así que salen como **traza** y el CLI termina con **1**, que en
este proyecto significa «falló antes de tocar nada, **reintentar puede ayudar**» — para algo que no va a funcionar
nunca. El correcto es **2**. Verificado por mí: `_EXIT_RETRYABLE = 1`, `_EXIT_REFUSED = 2` (`cli.py:669-670`).

### La auditoría le dio la vuelta a mi propia preocupación, con una medición (2026-11-30)

Pregunté expresamente si el `raise ... from error` del arreglo había **movido** la fuga en vez de cerrarla, porque la
causa original **sí** lleva el carácter del atacante. La respuesta, **medida** reproduciendo el comportamiento
anterior:

```
ANTES → "linea 1: 'utf-8' codec can't encode character '\ud800' in position 135: surrogates not allowed"
HOY   → "linea 1: linea ilegible (UnicodeEncodeError)"
```

`validate_chain` **capturaba** ese error —porque `UnicodeEncodeError` **es** un `ValueError`— y **incrustaba
`str(error)` en su mensaje**, que es precisamente el que `JournalReconciliationError` reenvía *prometiendo que está
saneado* y el que el CLI imprime en stderr. Así que antes el carácter del atacante **salía por el camino del CLI**;
hoy sólo queda un punto de código escapado (`\udXXX`, nunca el carácter crudo) en la traza del arranque. **El arreglo
cerró una fuga; no la movió.** Y el `RecursionError`, que antes se escapaba de `validate_chain` entero, ya no.

Tres cosas más que esa auditoría midió y conviene no perder:

1. **El único hueco que queda en `parse_line` es `MemoryError`**, y capturarlo sería **peor**: reetiquetarlo como
   error de formato sería mentir. 60 000 líneas aleatorias y 30 173 autocoherentes: **cero fugas**. Decisión: no se
   toca.
2. **El umbral del `RecursionError` está entre 2000 y 5000 caracteres de `[`**, o sea **dentro** del tope de 64 KB por
   línea de `writer.py`. No es un caso teórico: los dos lectores del escritor lo alcanzan de verdad.
3. **Ninguna pila queda dañada:** 2000 rechazos consecutivos en el mismo proceso, el límite de recursión intacto
   después, y en **hilo trabajador** (que es como lo lee la reconciliación) los tres rechazos limpios con el proceso
   vivo.

**Y un peligro FUTURO que merece quedar escrito, porque hoy no se alcanza y mañana puede:** `repr` de la causa —y su
atributo `object`— llevan **el cuerpo canónico completo de la línea, payload incluido** (medido sembrando un valor
señuelo: aparece entero). Hoy no lo alcanza nadie, porque en `src` no hay ningún `repr(exc)`, `%r`, `{exc!r}` ni
`exc.args`, y el formateador estándar usa `str`. **El día que alguien añada un registro estructurado que serialice
excepciones con `repr`, esa cadena filtra la línea entera.** Es regla a recordar, no arreglo de hoy.

### Y una regresión de diagnóstico que mi propio arreglo causó

`journal_import.py:596-598` tiene `number` **en el alcance** y **no lo pone en el mensaje**, mientras su hermana de
generación duplicada (602-605) sí. Antes, el `str(error)` reenviado daba al menos la **posición** del byte; ahora, en
una exportación de miles de líneas, el operador se queda **sin ninguna coordenada**. Es consecuencia directa de dejar
de reenviar el texto original, así que es mío: se arregla poniendo el número de línea en el mensaje.

### La CUARTA capa, y esta vez la ventana está MEDIDA (2026-11-30)

La revisión de `521e882d` respondió a «¿es ésta la última capa?» **partiendo la respuesta**, que es lo honesto:
dentro de `parse_line`, sí; **fuera, queda una**. Y la dejó marcada como **inferida, no medida**, lo cual importaba
porque de eso dependía si arreglarla era cerrar un agujero o escribir código muerto.

**La medí yo, y existe.** `validate_journal_import_from_rows` parsea la misma exportación **tres veces**, y las tres
a **profundidades distintas de la pila**: el bucle de `_validate_export_shape` (595), un tercer parseo de
`lines[0]` sólo para sacar el `instance_id` (609), y `_reject_conflicting_pseudonyms` (620), que va **más abajo**
(`list()` → marco del generador → `parse_line`). Como `parse_line` puede lanzar `RecursionError` por el anidamiento
del payload, **el veredicto depende de la pila del llamador**:

```
shape pasa hasta profundidad 2995; a 2996 ya no
  2993: shape=pasa  pseudonyms=pasa
  2994: shape=pasa  pseudonyms=JournalFormatError   <-- VENTANA
  2995: shape=pasa  pseudonyms=JournalFormatError   <-- VENTANA
```

Dos unidades de ventana, reales. Y pesa porque el único `except` de la 621 captura `JournalReconciliationError`, no
`JournalFormatError`: el error **se escapa** y el CLI termina con **1** en vez de **2**. Peor, esa llamada ocurre en
la **188**, **antes** de `_verify_export_mac` (190), así que la entrada todavía es forjable **sin la clave**.

**Corrección a lo que escribí arriba: «el veredicto depende de la pila del llamador» es FALSO.** Lo midió la
auditoría del arreglo y lo confirmé yo, y es la sexta vez hoy que una explicación mía resulta más amplia que el
dato:

| medición | resultado |
|---|---|
| anidamiento máximo que `json.loads` acepta a profundidad 0 | **2997** |
| el mismo consumido por un **generador** | **2995** |
| a profundidad de pila extra 1, 10, 100 y 300 | **2997, idéntico** |

O sea: **la profundidad de pila extra no consume nada** del presupuesto del escáner de JSON, y lo que lo consumía
—exactamente **dos** unidades, que son las dos de la ventana— era **el marco del generador**
(`parse_line(line) for line in lines`). El eje es el **anidamiento**, no la pila.

Importa porque con la explicación equivocada se encargó una prueba de regresión que **variaba la profundidad de
pila** con el anidamiento fijo en 200: medía otro borde (el de los marcos de Python, ~992) y **no reproducía el
mecanismo**. Con el código viejo y ese anidamiento, el generador tampoco habría divergido. Reescrita para buscar el
borde sobre el **anidamiento**, y **vista en rojo** restaurando el generador: se escapa un
`JournalFormatError: linea ilegible (RecursionError)` crudo. Ahora sí es guardián.

**Y la misma clase, en otra entrada no confiable:** `_cross_check_against_mirror` no capturaba `RecursionError`, y
`build_line_from_mirror_row` llega a los recorridos del payload de `build_line`, que son recursión de **Python**
(límite ~1000, muy por debajo del borde del escáner). Su entrada no es la exportación sino el **volcado restaurado**,
que en una importación es justo lo no confiable y **no exige clave**. Cerrado, con prueba vista en rojo.

**Y una corrección factual mía, la séptima del día:** escribí en cuatro sitios que el que revienta es
`_reject_forbidden_keys`. **Falso, y medido:** `build_line` ejecuta `_reject_unsupported_types` **antes**, las dos
recursan, así que revienta la **primera** y la segunda **ni se alcanza**. No cambia ningún veredicto; cambia a quién
culpa quien lo lea, que es justo por lo que importa. Hay además un tercer disparador del mismo error en ese camino:
`row.payload` puede llegar como texto y entonces su `json.loads` también recursa.

**Y una vacuidad mía en el arreglo de una vacuidad.** La prueba reescrita bisecaba entre 10 y 100 000 **asumiendo**
que la punta de arriba no pasa, sin afirmarlo: si en algún build no hubiera borde por debajo de 100 000, convergería
a 99 999 y las tres aserciones pasarían **trivialmente sin tocar la ventana**. Es exactamente la clase que esta pieza
cierra en otros sitios, cometida al cerrarla. Ahora **las dos puntas se afirman**.

**El arreglo elegido no es capturar, es parsear una sola vez** y enhebrar los campos. Así la ventana desaparece **por
construcción** y además desaparecen dos parseos redundantes. Capturar habría dejado dos sitios decidiendo sobre la
misma línea, que es la familia de defectos que llevo nueve veces cerrando.

**Y el umbral depende de la máquina y del build**, así que la prueba de regresión **no** puede fijar 2994: en la
imagen Linux sería vacua. Busca la profundidad en ejecución y se omite si en esa máquina no existe.

### El criterio con el que decido, dicho en voz alta porque el re-cierre lleva tres rondas creciendo

**Entra en el re-cierre lo que rompe un contrato que P9 DOCUMENTA.** Los códigos de salida del CLI y «la negativa
sale limpia» son contrato escrito de P9, así que el punto 3 entra: no es endurecimiento, es el contrato incumplido.

**No entra el endurecimiento de la FORMA de los datos** que sólo es alcanzable con **escritura en el volumen de
instancia** — quien la tiene ya puede impedir el arranque con medios triviales, así que no hay escalada. Eso es una
pieza propia, y el owner decide cuándo.

Con ese criterio, lo que queda **abierto** y por qué:

**B. El `at` no se valida, y detona TARDE.** Único consumidor `reconcile.py:646` (`datetime.fromisoformat`), **fuera
de todo `try`**. Lo que lo hace peor que los demás: el paso 8 corre **después de que los pasos 3-6 hayan comitado**
(tombstones restaurados, identidades contenidas, reaplicación, purga, retención), así que un `at` basura deja una
**reconciliación a medias** con la compuerta en `failed` y un mensaje que sólo dice «falló en el paso 8 (ValueError)».
Validado en `parse_line` se negaría en el **paso 1**, antes de escribir nada. Y medido por la auditoría:
`fromisoformat("2026-11-06")` vale y devuelve `tzinfo=None`, así que una fecha **sin zona** entraría en una columna
`timestamptz`. **Sin medir** (hace falta base): qué hace el driver con ella.

**C. El `payload` se exige diccionario, pero el lector sigue sin aplicar las dos comprobaciones del escritor.**
Medido por la auditoría: `{"a": "\u0000"}` y `{"a": NaN}` **pasan el lector entero** y su forma canónica cuadra. Y lo
que de verdad pesa, inferido leyendo el código: una **clave prohibida** (`email`, `username`, `refresh_token`) se
blanquearía en el espejo, y como `build_line_from_mirror_row` reconstruye **con** `build_line` —que sí las
prohíbe—, `rebuild_journal_from_rows` **dejaría de poder reconstruir**: el camino de recuperación inutilizado por una
línea que el lector dejó pasar. Son dos llamadas a funciones que ya existen en el mismo módulo.

**D. La laxitud de `bytes.fromhex`.** Medido: acepta **mayúsculas y espacios**. Y `effective_user_deleted`
(`reconcile.py:181`) compara el texto crudo del digest mientras `_overridden_digests` (`:195`) sólo pasa a minúsculas
los **listados**, así que un `user_deleted` forjado con el digest en mayúsculas no casaría con su
`tombstones_overridden` y el borrado se trataría como **vigente** sin serlo. Va en el mismo saco que B.

**E. Dos notas preexistentes que no son de este diff.** El `except (JournalFormatError, ValueError)` de
`validate_chain` es **redundante** (`JournalFormatError` **es** un `ValueError`) y además reetiqueta como error de
formato cualquier `ValueError` de programación de ese bloque. Y `instance_id` nunca se valida como UUID: hoy es
inofensivo sólo porque el único `uuid.UUID(...)` va **después** de comparar contra el espejo.

### Y una trampa que la auditoría vio en el helper de pruebas nuevo

`overrides={"sha256": ...}` haría que el hash se calcule sobre un cuerpo que **ya lleva** `sha256` y luego se
sobrescriba: la prueba quedaría **vacua en silencio**, negándose por «sha256 no coincide». Y
`overrides={"generation": ...}` pisa el argumento posicional sin avisar. Se cierra con una guarda de una línea, y va
con el punto 3.

## 111. Las dos puertas sobre `d42dc61d`: PASS las dos, cinco hermanas del mismo defecto, y una afirmación mía falsa (2026-11-30)

Revisión **PASS** y auditoría **PASS** sobre el arreglo de la asimetría lector/escritor del diario. Las dos
convergieron, por caminos distintos, en que **el campo que cerré tiene cinco hermanos**: el sha de cada línea se
calcula sobre el contenido **tal cual**, así que **el hash no ata los tipos**, y `parse_line` sólo ataba el conjunto
de claves, `v`, el sha propio, la forma canónica y la generación.

**Medido por mí** (no inferido): `bytes.fromhex(123)` → `TypeError: fromhex() argument must be str, not int`;
`True != 1` es `False`; `1.0 != 1` es `False`.

| campo | qué pasa hoy | dónde revienta |
|---|---|---|
| `subject_digest` no texto | `TypeError` que **se escapa** de `validate_chain` | `format.py:260`, `except` de la 263 |
| `v` booleano o `1.0` | **pasa** como versión soportada | `format.py:213` (compara con `!=`) |
| `payload` no diccionario | `AttributeError` crudo | `reconcile.py:193/595`, `journal_import.py:627` |
| `at` cualquier tipo | `fromisoformat` **fuera de todo `try`** | `reconcile.py:646` |
| `digest_key_version` no hasheable | `TypeError` en un conjunto | `reconcile.py:154` |

**Decisión: se arreglan, y no quedan como «preexistente ajeno».** Las dos puertas recomendaban dejarlo para otra
pieza, y lo que cambia mi decisión es un dato que verifiqué yo: **`journal_import.py:606` llama a `validate_chain`
sobre el fichero IMPORTADO y sólo captura `JournalFormatError`**. O sea que el primero de la tabla sale como **traza
cruda al importar una exportación** y rompe el contrato de salida del CLI que P9 define (2 = rechazado, nada tocado).
No hace falta acceso de escritura al volumen del diario: basta un fichero que el operador importe, que es
exactamente el asunto de P9. Va como pieza propia pero **dentro** del re-cierre.

**Una cosa en la que NO sigo a la auditoría, con motivo.** Propone añadir `TypeError` al `except` de `format.py:263`.
Si el lector ata los tipos, ese `TypeError` deja de ser alcanzable: capturarlo sería código defensivo **muerto** que
además podría tapar un error de programación real. Un solo sitio valida y el resto confía
(`.claude/rules/code-style.md`: nada de abstracciones ni defensas especulativas, y fuera el código muerto).

### Y una afirmación mía que era FALSA, corregida por la auditoría

Escribí —en el plan y en un docstring de prueba— que `flush_and_checkpoint` se llama desde las peticiones «así que una
traza ahí sería un 500». **No lo es.** Lo medí después: los **seis** sitios de petición
(`password_change.py`, `user_access_change.py`, `user_account_deletion.py`, `owner_transfer.py`,
`credential_reset_redeem.py`, `owner_break_glass.py`) envuelven en `except Exception` y registran **sólo
`type(exc).__name__`**. Por esa vía **nunca hubo un 500**.

**El fallo fue de método y es mío:** tomé la afirmación del informe de una auditoría anterior, comprobé que el
llamador **existía** y **no** comprobé qué hace con la excepción. Es el mismo descuido que llevo toda la sesión
cerrando en otros. El motivo **verdadero** del arreglo es el **arranque**: `initialize_and_flush_journal` captura
sólo `JournalCorrupt`, así que cualquier otro tipo cae en el `except Exception` genérico con `logger.exception` y el
operador ve una traza. Corregido en los dos sitios donde lo había escrito.

### Lo que la auditoría aportó y la revisión no, dejado ABIERTO con motivo

1. **Beneficio que el commit no se atribuía:** antes, `_read_tail` hacía `int(fields["generation"])` **fuera** del
   `try` que convierte a `JournalCorrupt`, así que una generación `"abc"` ponía **texto del atacante** en la traza
   del arranque (`logger.exception`). El arreglo no sólo limpia la forma de la negativa: **cierra una fuga de valor
   al registro del operador**. Esto ya está hecho; se anota porque el mensaje de commit no lo reclamaba.
2. **`reconcile.py:153-156` interpola `digest_key_version` tal cual** en un `JournalReconciliationError`, y ese tipo
   está en `_SANITIZED_ERRORS`, que **promete** mensajes sin datos del atacante. Con versiones forjadas como texto,
   el `repr` mete bytes del atacante **sin tope de longitud** en el registro, y una cadena JSON puede llevar saltos
   de línea → **inyección de líneas de registro**. Abierto: es una decisión sobre qué imprimir, no un tipo que atar,
   y no llega a HTTP. Preexistente.
3. **El operador no ve el motivo al negarse el arranque** (`startup.py:159-161` da sólo la clase), así que no puede
   distinguir una escritura truncada de una línea forjada, y la nota con `melora journal import-from-backup` sólo
   sale en las negativas de punto de control. Abierto, no bloqueante, y sin fuga: los textos de `JournalFormatError`
   son fijos o pasan por `_describe_untrusted`.
4. **Hipótesis, no medida y fuera del diff:** `export.py:77` y `checkpoint.py:145` usan el **mismo** `_MAC_LABEL` y el
   mismo mensaje, así que el bloque `journal_export` de un manifiesto sería trasplantable a `journal.checkpoint`. Lo
   frena que el estado resultante es una atestación **auténtica** de un punto anterior y que
   `verify_journal_against_mirror` niega si el espejo va por delante, y `journal_import.py:28-30` indica que la
   reutilización es deliberada. Se anota para que exista la ficha, no como hallazgo.
5. **Dos límites del canario del forjado:** el control positivo no comprueba que la línea pase
   `validate_chain`/`_check_subject`, y no había igualdad **byte a byte** contra `build_line`. Lo segundo entra en la
   pieza en curso; lo primero queda abierto y sólo importaría si alguien usa el helper para sembrar una **cadena**.
6. **Un comentario mío que aplanaba el alcance** (`test_security_journal_checkpoint.py`): dice «los dos lados
   divergen» sin decir **para qué cola**. Con la cola nula y el lector real no divergen: el arranque también niega.
   Es la misma clase de aplanado que mi nota «citar una medición con su alcance». Pendiente de una cláusula.

Y una corrección de recuento, que no cambia la conclusión: el mensaje de `d42dc61d` dice «los seis llamadores
restantes de `parse_line`». Hay **diez** sitios de llamada en `src`. La conclusión —ninguna ruta sin capturar— se
sostiene, por un motivo que el mensaje no da: los seis de `journal_import` que no capturan son **posteriores** a
`_validate_export_shape`, que ya parseó todas las líneas, así que no pueden lanzar.

## 110. Un tope nulo convierte el purgado por lotes en «borra todo», y así salió una roja (2026-11-30)

**Cómo apareció.** La cuarta batería de integración de P9, corrida sola, volvió con
`1 failed, 3395 passed, 1 skipped (2:04:44)`. La roja:
`tests/integration/test_scrobble_purge.py::test_batches_of_500_take_two_passes_and_the_purge_is_idempotent`,
con `assert 700 == 500`: `delete_old_terminals` borró **las 700** filas sembradas aunque el SQL lleva
`LIMIT :batch_size` con 500.

**No es del trabajo de P9**, y está demostrado: el último commit sobre `scrobble_outbox_store.py` es del 2026-10-30,
el del módulo del purgado del 2026-10-30 y el de la prueba del 2026-11-06. Y **no es reproducible**: el fichero entero
da 6/6 verde en 3,18 s aislado.

**Lo medido (sonda propia, todo en transacciones que acaban en `ROLLBACK` sobre `melora_ci`):**

| variante | filas borradas de 700 |
|---|---|
| plan por defecto, sin y con `ANALYZE` | **500** |
| `enable_hashjoin`+`enable_mergejoin`+`enable_material`+`enable_hashagg` apagados | **500** |
| `enable_material`+`enable_hashagg` apagados | **500** |
| `enable_material`+`enable_hashagg`+`enable_sort` apagados | **500** |
| `batch_size = 500` | **500** |
| **`batch_size = None`** | **700** |

O sea: **el `LIMIT` se respeta en los cinco planes que supe forzar** (y en todos el nodo `Limit`/`LockRows` ejecuta
`loops=1`, lo que **refuta** la hipótesis del reescaneo por fila externa), y el **único** mecanismo que encontré capaz
de pasarse del tope es un tope **nulo**: en PostgreSQL `LIMIT NULL` significa *sin límite*. Da exactamente el 700 que
se vio.

**Lo que NO está medido y por tanto no se afirma:** que en esa ejecución el valor llegase nulo. `PURGE_BATCH_SIZE` es
un literal `500` y no hay ningún camino de código localizado que pase `None`. Tengo el **mecanismo**, no el
**disparador**.

**El endurecimiento que propongo, que vale aunque el disparador siga sin explicar.** Hoy un tope nulo o no positivo no
se niega: se convierte silenciosamente en «borra todo lo que cualifique», que es lo contrario de lo que el parámetro
promete. Un purgado por lotes existe precisamente para **acotar** el tamaño de la transacción. Las tres funciones con
esa forma son `delete_old_terminals` y `expire_by_window` (`src/melora/lastfm/scrobble_outbox_store.py`) y
`purge_expired_entries` (`src/melora/audit/retention.py`), y conviene **contarlas antes de llamarlo norma**: son tres
sitios, medidos, no «varios».

Que se nieguen a un `batch_size` nulo o `<= 1` con un error claro, en vez de degradar a sin tope. Y que la prueba de
regresión fije el **motivo** con `match`, no sólo que algo falle (`.claude/rules/testing.md`).

**Por qué no lo arreglé en el momento:** toca código de Last.fm y ensancharía el diff del re-cierre de P9 fuera de su
alcance. Lo decide el owner.

## 109. Cerrado B2, y el tercer hecho que el campo sigue sin distinguir (2026-11-30)

**Lo cerrado.** `checkpoint_reseeded=False` llevaba dos hechos con consecuencias **opuestas** (ausente y benigno
frente a presente, contradictorio y el arranque **se niega**), y el operador leía siempre el benigno: salida **0** y
«arranca ahora». Ya están separados, el caso dañino sale **3** diciendo que hay que **retirar** el fichero —no
borrarlo—, y la auditoría deja de darlo por ausente cuando el fichero está en disco. Medido: **9080 passed,
30 skipped**.

**Lo que queda, y es de la misma familia aunque mucho más leve.** Hay un **tercer** estado que el par de campos
sigue sin distinguir: la resiembra no dejó la cola atestiguada **y** en disco hay un punto de control **USABLE
legítimamente por detrás con el sha correcto**. Ese caso es **benigno** —`classify_checkpoint` lo da por `CORRECT`,
el arranque no se niega— y por eso no bloquea nada. Pero la consola lo describe como **«ausente»** y el apunte de
auditoría escribe `checkpoint_absent=True` **con el fichero presente**. La auditoría miente en un detalle, no en la
consecuencia.

**Por qué no lo arreglo ahora, dicho con su alcance.** No he medido que sea alcanzable: llegar ahí exige que
`write_checkpoint` se niegue en silencio **y** que en un destino que acabábamos de dejar ausente aparezca un
fichero usable y coherente. Arreglarlo exacto pide un **tercer** hecho en los dos resultados y tocar sus
consumidores, y el beneficio es la exactitud de una palabra en un apunte. Queda anotado porque la familia «un campo
para varios hechos» ya ha salido siete veces en esta pieza, y porque el día que alguien añada un cuarto estado
conviene que esto esté escrito y no se redescubra.

**Si se retoma, el sitio:** el campo, no el mensaje. La consola deriva su texto del resultado, así que arreglar el
resultado arregla la consola y el apunte a la vez.

### Ampliación del re-cierre: «ausente» cubre TRES situaciones, no dos (2026-11-30, medido por la auditoría)

Yo había anotado **una** situación de más; la auditoría midió que son **tres**, y en **dos de ellas el fichero está
presente**:

1. la relectura da **`UNVERIFIABLE`** (fichero plantado, de otra instancia, MAC inválida, o un `OSError` al apartar
   el inverificable) — **fichero presente**;
2. la relectura da **`USABLE` por detrás** y el veredicto es `CORRECT` — **fichero presente**;
3. el `except OSError`, donde **no se relee nada** y los dos hechos quedan por omisión — y aquí el destino **sí**
   queda ausente de verdad, porque la escritura es atómica y desenlaza el temporal, así que este caso es exacto.

En los tres el mensaje dice «queda AUSENTE» y el apunte escribe `checkpoint_absent=True`. **No es un agujero**, y
conviene decir por qué con precisión: `UNVERIFIABLE` y un `USABLE` correcto **no niegan el arranque**, así que la
promesa «el arranque no se negará» es **cierta** en los tres. Lo falso es la **palabra** y el **hecho auditado**. El
único caso que sí niega el arranque —`USABLE` contradictorio, que el retorno silencioso `checkpoint_ahead` de
`write_checkpoint` puede dejar— **sí** lo captura ya la bandera nueva.

**Lo que esto corrige de mi propia nota:** dije que llegar al caso presente-pero-benigno exigía que apareciera un
fichero donde acabábamos de dejar ausencia, o sea que no sabía alcanzarlo. La auditoría señala un camino que **no**
requiere eso: el `OSError` **al apartar** el inverificable deja el fichero **en su sitio**. Así que la situación es
alcanzable y mi «no he medido que lo sea» era demasiado prudente en una dirección y poco en la otra.

### Dos restos más del mismo re-cierre, no bloqueantes

- **Un efecto global sin rastro persistente.** Un fallo posterior a cerrar la compuerta deja `pending`, o sea **una
  revocación de todas las sesiones de la instancia en el siguiente arranque**, y la constancia de eso vive **sólo en
  `stderr`**: no hay apunte de auditoría. Es el lado seguro y está razonado, pero un efecto que alcanza a todos los
  usuarios y sólo deja huella en una terminal que nadie guarda merece, algún día, su apunte.
- **La frontera del camino SIN bandera.** El testigo protege el camino con la declaración; el camino sin ella se
  apoya en tres guardas que viven **en la consola** (marcador, estado de reconciliación y declaración tecleada), no
  en el núcleo. Un llamador futuro que reconstruya sin bandera sobre un espejo restaurado resucitaría cuentas sin
  cerrar la compuerta. Hoy **no existe** tal llamador — es la misma forma de defecto que acabamos de cerrar para el
  camino con bandera, y queda anotada para no redescubrirla.

## 108. Re-cierre de las puertas de P9: la auditoría pasa, y lo que decido arreglar igual (2026-11-26)

Segundo re-cierre del día, sobre `a7815f17..c98bafca`. **La auditoría devolvió PASS**, sin ningún camino para
retirar el detector firmado ni para resucitar cuentas sin reconocimiento; la revisión devolvió **un** bloqueante
(un mensaje que manda al operador a una orden que le rechaza, §107 otra vez y **causado por mi propio arreglo**:
está en el plan §0.16). Lo que sigue es lo **no bloqueante**, con lo que decido en cada uno — y **dos cosas que
arreglo aunque nadie las marcara como bloqueantes**, con el motivo.

### Las dos que arreglo igual, y por qué

1. **Un corte DURO en la ventana «apartar → escribir» desarma la frescura en silencio, y nada lo detecta después.**
   Un `SIGKILL`, un corte de luz, o un Ctrl-C cuyo propio intento de devolver el punto de control **falle**, dejan
   el punto de control apartado y el diario sin escribir. El **siguiente** intento entra por «punto de control
   ausente»: N = 0, **ningún** aviso de pérdida, y el apunte de auditoría sin constancia del apartado.
   **Lo arreglo aunque no bloquee porque la reversión que escribí hoy NO puede cubrir este caso** —no hay proceso
   vivo que revierta— y porque **el remedio propuesto es mejor que mi reversión**: que la validación **busque los
   ficheros `.superseded-*`** en el directorio y falle cerrado, ya que su existencia significa, por definición, un
   apartado que no se completó. Convierte un estado indetectable en uno detectado, que es la diferencia entre un
   agujero y un aviso.
2. **`checkpoint_reseeded=True` puede ser FALSO, y ese estado no tiene salida.** Sólo se pone en `False` ante un
   `OSError`, pero `write_checkpoint` tiene **tres retornos silenciosos sin escribir**. Si eso ocurre, el apunte
   afirma «resembrado», la consola no avisa, y el arranque **se niega con el diario ya escrito** — y entonces ni
   importar (exige destino vacío) ni reconstruir (exige diario perdido) sirven: **la exportación está gastada**.
   **Lo arreglo aunque no bloquee porque contradice la invariante que esta orden anuncia** —*«la importación sólo
   escribe si el arranque va a aceptar el resultado»*— y porque el remedio la convierte de **supuesta** en
   **medida**: releer el punto de control tras la resiembra y exigir que atestigüe la cola.

**Lo que las dos tienen en común, y es la lección:** las dos son casos en los que **el código cree saber algo que
no comprobó**. La reversión supone que hay alguien vivo para revertir; la resiembra supone que escribir funcionó
porque no lanzó. En un camino de recuperación, suponer es el defecto.

### Lo que NO arreglo, con el motivo

3. **Los avisos de salida 3 no nombran el punto de control apartado.** En los caminos de «se tocó algo», el texto
   habla sólo del apunte de auditoría, y el operador queda sin saber que el punto de control está apartado y sin
   resembrar. **Lo arreglo** junto a los dos de arriba: son dos frases y es información que el operador necesita
   para no quedarse esperando. (Lo pongo aquí porque vino en la misma lista, no porque se aplace.)
4. **Los ficheros `.superseded-*` son atestaciones con MAC VÁLIDA que contradicen el diario vivo.** Tras una pérdida
   aceptada, el diario se reanuda y **reutiliza** las generaciones, así que reponer un `.superseded-*` en su sitio
   da `TAIL_REPLACED`: un arranque negado **sin salida automática**, con el fichero cargado **en el mismo
   directorio** que el vivo. §106 p1 concluía «más sigilo que capacidad»; con generaciones reutilizadas la capacidad
   nueva es un bloqueo de disponibilidad. **No lo arreglo ahora** porque exige escritura en el volumen del llavero
   —barrera ya aceptada— y porque la mitigación (guardarlos **fuera** de ese directorio, o en una forma no
   reinstalable) es una decisión de diseño sobre dónde vive la prueba, no un parche. **Pero queda dicho que hoy la
   prueba y el arma son el mismo fichero.**
5. **D-404 tiene residuo FUERA de P9, y es el hallazgo que más me hace dudar:** `user delete` y el restablecimiento
   de la contraseña del Owner (*break-glass*) **siguen** usando una confirmación tecleada **sin** guarda de
   terminal, así que una tubería cumple su ceremonia. Es el **mismo** bypass que D-404 cerró para las tres órdenes
   del diario, y una de las dos **borra un usuario**.
   **Decido arreglarlo**, y digo por qué aunque esté fuera del alcance de M25: dejar un bypass **conocido** en una
   orden destructiva, el mismo día en que se cierra en tres órdenes vecinas, no se sostiene — y el mecanismo ya
   está escrito, así que son dos líneas por orden. Lo anoto como ampliación consciente del alcance, no como parte
   de P9.
6. **N = 0 por punto de control ausente es indistinguible de «no hubo pérdida» en el apunte.** Este rango convierte
   N en un **hecho auditado**, así que su fiabilidad hereda la de la presencia de un fichero. Queda cubierto en
   parte por el arreglo 1 (detectar los `.superseded-*`); lo que falta es **registrar el estado del punto de control
   en el apunte siempre**, para que un N = 0 se pueda leer con su contexto. Va con el arreglo 1.
7. **Tres criterios para «el diario está escrito»** (dos copias de la misma función más la guarda del destino
   vacío). Hoy coinciden. No lo arreglo porque unificarlo acopla la consola con el motor en la dirección que el
   comentario evita a propósito, pero es la misma familia de «dos sitios deciden» que ya ha dado cinco defectos
   aquí, así que **si alguno de los tres cambia, hay que mirar los otros dos**.
8. **`last_sha256` se re-deriva** en el camino que escribe aunque la validación ya lo calculó y lo tiró. Trivial y
   sin consecuencia; queda como limpieza. **Resuelto para la reconstrucción** en `12d3bdb6`, donde la validación ya
   lleva lo reconstruido; queda sólo en la importación.

9. **El marcador de restauración se escribe ANTES de `pg_restore`, así que un marcador presente puede significar
   una restauración INTERRUMPIDA** con la base a medias — no una terminada. Lo levantó el agente de la consola y me
   lo pasó a mí, con razón: la declaración del operador («la base sí se restauró») **no distingue** las dos cosas, y
   él puede no saber que su `pg_restore` se cortó.
   **Por qué no bloquea, medido:** la reconstrucción **no** se fía del espejo a ciegas — exige que la cadena valide
   y que el contador del espejo cuadre con lo reconstruido (`rebuild.py`, `_reconstruct`), así que un espejo roto a
   media restauración falla cerrado por ahí. O sea que el caso peligroso de verdad —reconstruir sobre datos
   incompletos **sin** enterarse— ya está cubierto por otra comprobación, aunque no por ésta.
   **Lo que queda abierto es más fino:** un espejo **coherente pero parcial** (una restauración que se cortó justo
   en un límite limpio) pasaría. Cerrarlo exigiría que la orden distinguiera «restauración terminada» de
   «restauración empezada», y hoy el marcador no lleva esa información. Es una decisión de diseño sobre el
   marcador, no un parche.

10. **El apunte de la reconstrucción NO puede registrar todavía la declaración inversa ni N.** Lo declaró el agente
    como defecto abierto, y es el que más me importa de esta lista, porque **D-403 pide que la bandera sea
    «auditada»** y hoy la consola imprime el número con un «NO queda en la auditoría: anótalo». O sea que la
    segunda salida de P9 funciona pero **no deja constancia**, que es justo la mitad que el ADR exige.
    **No lleva migración**, medido: `audit_event.action` es texto libre a propósito y las claves del resumen no
    tienen `CHECK`. Es una pieza pequeña y va antes de cerrar P9, no a esta lista — queda escrito aquí sólo para que
    no se pierda si la jornada se corta.
    **CERRADO el mismo día.** El apunte de la reconstrucción registra ya la declaración inversa, N y el estado del
    punto de control, **reutilizando las claves de su orden hermana** donde significan lo mismo. Y de paso quedó
    arreglado el dato que el agente anterior había dejado fuera: con el punto de control apartado, su generación
    **consta** —bajo la clave del superado, nunca bajo la de «avalado hasta N»— en vez de perderse.

11. **Una clave de auditoría se llama `checkpoint_state_at_import` y también la usa la RECONSTRUCCIÓN**, donde el
    sufijo desentona. El agente lo declaró y eligió **reutilizar** la clave antes que inventar un segundo nombre
    para el mismo hecho, y en eso acertó: dos órdenes hermanas nombrando lo mismo de dos formas es un defecto, no
    una elección — y además rompería cualquier consulta que quiera leer las dos.
    **Yo dije que renombrarla «hoy es gratis» y me equivoqué: lo conté y son 38 referencias en seis ficheros**, sin
    poder usar un editor de flujo por la regla del repositorio. El riesgo que de verdad me preocupaba ya estaba
    evitado, así que no se renombra por un sufijo.
    **Lo que sí es accionable, y es el motivo de apuntarlo:** la ventana para renombrarla sin coste se cierra en
    cuanto la base del owner tenga filas con esa clave, porque entonces dejaría de ser un cambio de código y
    pasaría a necesitar tocar apuntes de auditoría ya escritos. Hoy no hay ninguna (este código es de hoy y no ha
    corrido contra su base). Si alguien quiere el nombre exacto, **ése es el plazo**.

**Lo que la auditoría confirma medido y no hay que volver a mirar:** el apartado tiene **un solo** camino y exige
la bandera; cualquier veredicto **futuro** falla cerrado por construcción (el rechazo es el caso por defecto); la
validación «sin efectos» **no** tiene efectos (no puede renombrar nada); **un solo sitio decide N** y el
reconocimiento se comprueba **en los dos sentidos**; la guarda de terminal cubre la primera pregunta de las tres
órdenes; y el recuento de líneas del manifiesto —que el MAC **no** cubre— **no** puede inflar la comparación con el
punto de control, porque la cadena exige generaciones consecutivas.

## 107. El callejón de las 50 000 líneas sigue sin salida, y el código prometía una que no sirve (2026-11-26)

Salió al arreglar los **dos** mensajes caducados de P9. Un agente avisó de un **tercero** —un comentario, no un
mensaje— y al medirlo resultó ser peor que los dos que arreglamos, porque **nombra una salida que ya existe y que
no sirve para ese caso**.

**El callejón, que es una decisión aceptada de antes** (`startup.py`, comentario de `MAX_ATTESTED_WINDOW_LINES`):
si se pierde **el checkpoint** y el diario ya pasa de **50 000 líneas**, la ventana `(0, cola]` supera el tope, no
se escribe nunca un checkpoint nuevo, y entonces **todas las copias de seguridad se niegan**. Se aceptó porque
50 000 eventos de seguridad son años de uso y porque la alternativa —contrastar sin tope— retendría el cerrojo del
diario.

**Lo que el comentario prometía:** *«la salida es la orden de recuperación de P9, que reconstruye el
diario/checkpoint desde el espejo; hasta que exista, el estado es irrecuperable»*.

**Lo que medí:** las **dos** órdenes de P9 exigen que el diario **NO exista** —`rebuild-from-db` por
`rebuild.require_journal_is_lost` (`rebuild.py:95,107`) y `import-from-backup` por
`journal_import.require_destination_is_empty`—. **Y en este callejón el diario existe y está entero**: lo que se
perdió es el checkpoint. Así que ninguna de las dos se puede ni ejecutar.

**Por qué es un hallazgo y no una errata:** la frase estaba mal **en los dos sentidos a la vez**. Decía «hasta que
exista» de algo que ya existe, y señalaba como remedio algo que **no aplica**. Un lector futuro —o yo mismo al
cerrar M25— habría dado el callejón por resuelto al ver las órdenes implementadas, **sin volver a leer la
condición**. Corregido el comentario para que diga la verdad: sigue sin salida automática.

**No bloquea**, por lo mismo que se aceptó el tope: años de uso para alcanzarlo. **Lo que haría falta** si alguna
vez se quiere cerrar es otra cosa que P9: una orden que **re-atestigüe** un diario presente —reconstruir el
checkpoint desde el fichero y el espejo **sin** reescribir el diario—, o subir el tope aceptando el coste del
cerrojo. Las dos son decisiones del owner, no arreglos.

**La lección, que ya es la tercera del día en la misma familia:** una frase que promete una salida futura **caduca
en silencio cuando la salida llega**, y lo hace **sin que nadie toque esa línea**. Las otras dos de hoy decían «no
está implementado» de algo implementado; ésta además recomendaba el remedio equivocado. Conviene buscarlas por el
patrón —«pendiente», «todavía», «hasta que exista», «aún no»— cada vez que se implementa una orden que alguien
anunció.

**Corrección de esa receta, medida el mismo día (2026-11-26).** Mandé buscar con esos patrones y el agente encontró
**dos** frases caducadas más en `startup.py`: una la cazó el patrón, y **la otra no** — decía *«mientras no exista
P9»* y sólo apareció al buscar **«no exista»**. O sea que mi lista de patrones **no era una lista, era una
enumeración incompleta**, el mismo error de método que la sección de las herramientas prohibidas en
`.claude/rules/agent-boundaries.md`. Lo que hay que buscar no es un vocabulario fijo: es **cualquier frase que hable
de una capacidad en futuro o en negativo**. Y conviene decirlo así en el encargo, con los patrones como ejemplos y
no como la regla, porque un agente honesto busca exactamente lo que se le nombra.

**Lo que SÍ quedó dicho con razón:** dos frases con «pendiente» en `cli.py` **se dejaron**, porque siguen siendo
verdad — la segunda salida de D-403 tiene motor pero **no** tiene bandera en la consola. Distinguir «caducada» de
«todavía cierta» es parte del trabajo, y borrar las dos habría sido el mismo defecto en la otra dirección.

## 106. Segunda pasada de las puertas de P9: lo no bloqueante, y una pregunta que decide si P9 cumple (2026-11-26)

Las dos puertas sobre `273386a3..a7815f17`, adelantadas sobre el diff **ya comitado** mientras se seguía
escribiendo. Devolvieron **tres bloqueantes**, que se arreglan en la jornada y **no** se apuntan aquí: la guarda de
terminal puesta en sólo una de las tres órdenes (D-404), el Ctrl-C posterior al `fsync` en las dos órdenes del
diario, y un mensaje que afirma que no existe la salida que este mismo rango implementó. Lo que sigue es lo que
**no** bloquea, con el motivo.

**Lo que mide esta entrada y la §105 no:** aquí hay, por primera vez, un hallazgo cuyo remedio el informe llamó
«barato» y **no lo es** (H1), y una pregunta que **no es una mejora** sino una incógnita sobre si P9 cumple su
propósito (S2). Las separo a propósito.

1. **Las dos firmas son la MISMA construcción, sin separación de dominio.** Medido por mí, no inferido:
   `journal_import._expected_export_mac` delega en `checkpoint_mac`, y `export.export_journal` (`export.py:77`)
   llama a `checkpoint_mac` con los mismos cuatro campos; la etiqueta `melora.security_journal.checkpoint.v1` está
   **congelada** y es la única. O sea que el bloque `journal_export` de un manifiesto **es** un MAC válido de un
   fichero `journal.checkpoint`, y al revés.

   **No bloquea, y el motivo es que no concede nada nuevo:** quien tenga escritura en el volumen `keyring` ya puede
   **borrar** el punto de control, y un punto de control **ausente no niega el arranque**. Plantar uno que lea
   `USABLE` en vez de `UNVERIFIABLE` es más sigilo que capacidad, y no puede atestiguar una generación mayor que la
   de la exportación que el atacante tenga en la mano.

   **Lo que corrijo del informe:** propuso como «remedio barato» añadir un campo `purpose` al mensaje firmado. **No
   es barato.** La etiqueta está congelada justamente porque cambiar lo que se firma **invalida todos los puntos de
   control y todos los MAC de exportación que ya existen**, incluidos los de las copias que el owner guarda. Hacerlo
   exige subir la versión del formato y aceptar las dos durante una transición, que es otra pieza entera. Queda como
   mejora con ese coste dicho, no como un arreglo de una línea.

2. **La revisión que el código se prometió a sí mismo no consta.** El comentario de `CheckpointReading`
   (`checkpoint.py:78`) dice que la tolerancia a un punto de control **ausente o inverificable** *hay que revisarla
   al cerrar P9* (§105 punto 3), y P9 se está cerrando con la tolerancia intacta. Hoy esa tolerancia es
   **deliberada** —es la salida de ADR-0044 d7 p8 para la máquina limpia, donde el MAC de la exportación hace de
   punto de control—, así que probablemente la revisión concluya «se queda». Pero **concluirlo es parte de cerrar
   P9**, y es **decisión del owner**, no mía: cambia si su servidor arranca en un caso que hoy tolera. Va con las
   demás decisiones de cierre de M25.

3. **Códigos de salida: dos condiciones INDETERMINADAS salen 2 donde el mismo fichero elige 1.** El criterio bueno
   lo fija `_application_services_block`: **1** cuando no se pudo *medir* (la base puede volver), **2** cuando la
   medida dice que no. `_restore_marker_blocks_rebuild` devuelve «bloquea» también cuando la presencia del marcador
   es **indeterminada** (permiso denegado, volumen a medio montar) y el llamante sale **2** con un texto que afirma
   *«Repetir esta orden no la fuerza»* — y arreglar el montaje y repetir **sí** ayudaría. Igual en la importación,
   donde un `OSError` leyendo el volumen de copias cae en el mismo `except` que un manifiesto inválido y sale 2,
   contra lo que dice su propio docstring. **No bloquea** porque ninguna de las dos escribe nada y el operador no
   pierde datos, sólo tiempo; pero es exactamente la clase de mensaje que hace que alguien abandone una
   recuperación que sí tenía salida. Cuesta dos líneas cada uno.

4. **CERRADO el mismo día, y gratis.** La pieza de consola puso una **validación completa antes** de explicar —hacía
   falta para poder enseñar N—, y esa validación **verifica el MAC**. Así que cuando la frase afirma autenticidad,
   la autenticidad **ya está probada**: el defecto desapareció sin tocar el texto. Queda apuntado porque la lección
   es la contraria de la que yo esperaba: **el arreglo salió de atacar otro problema**, no de reescribir la frase.
   Lo que decía el hallazgo, para que se entienda la corrección: ~~una frase afirma autenticidad antes de que nada
   la haya verificado~~. `_JOURNAL_LOSS_EXPLANATION` dice *«La
   exportación es auténtica y completa HASTA SU COPIA»* en el camino que **sólo** ha comprobado el `sha256` contra
   el del **propio manifiesto** —los dos editables a la vez y sin clave—. Lo que prueba autenticidad es el MAC, que
   corría después y sólo en el camino con bandera — **eso es justo lo que cambió**: ahora corre antes, para todos.
   Era la décima aparición del patrón de §100 («la frase que promete más que el código»), y la cura que yo había
   anotado era «ponerlo en futuro». **Se arregló al revés y mejor: haciendo verdadera la frase.**

5. **`JournalImportResult` puede construirse incoherente, al revés que su gemela.** `JournalRebuildResult` ganó un
   `__post_init__` que rechaza el estado imposible (commit `15d83280`), y la de importación no lo tiene; y
   `_require_export_accepted_by_checkpoint` **retorna en silencio** si el `sha256` falta, donde `rebuild.py` hace
   `assert`. Un `USABLE` con `sha256` nulo —que hoy no debería existir— se **saltaría** la única validación del
   punto de control y la consola imprimiría «coincide con la exportación» sin haber contrastado nada: **falla
   abierto donde su gemela falla cerrada.** No bloquea porque el estado no se puede construir hoy, pero es el mismo
   defecto que ya arreglamos una vez en el fichero de al lado.

6. **Residuos menores.** Un `assert export_block is not None` que con `python -O` desaparece y dejaría pasar `None`;
   `_stdin_is_terminal()` como envoltorio de una línea; y dos vocabularios conviviendo para lo mismo
   (`_EXIT_REFUSED` junto a `return 2` literales en las órdenes vecinas).

### La pregunta que NO es una mejora: ¿abre la compuerta un diario importado?

El auditor la dejó sin medir y es la única de la lista que puede decidir si P9 **cumple**. Tras importar con líneas
por encima del espejo, el arranque ve **el espejo por detrás del diario**, que es la señal **S2** de la compuerta de
restauración (`mirror_generation < journal_last_generation`, independiente del marcador). El docstring de la
importación afirma el invariante *«la importación sólo escribe si el arranque va a aceptar el resultado»* **referido
al punto de control**, no a S2.

**MEDIDO EL MISMO DÍA, y la respuesta es que sí: el operador acaba con el servidor arrancado.** Prueba de
integración `tests/integration/test_journal_ahead_of_mirror_gate.py`, ejecutada por mí además del agente. Con el
fichero por delante del espejo y sin marcador:

- `evaluate_restore_gate` devuelve `RECONCILIATION_PENDING` con **S2 como única señal** (ni S1 ni S3);
- `run_reconciliation` **completa**, y su paso 8 (`replay_journal_into_mirror`) repone en el espejo las generaciones
  que faltaban, cada una con su `journaled_at`;
- reevaluada, **la compuerta queda abierta**, y el diario importado **no se reescribe**: sus bytes siguen siendo el
  prefijo del fichero.

Así que el invariante que el docstring afirma del punto de control **también se sostiene para S2**, aunque por otro
mecanismo: no es que la señal no dispare, es que **disparar es el camino correcto** y se cierra sola. La prueba fija
eso, y se la vio roja mutando el rango del paso 8.

**Lo que queda de aquí, y es un aviso al operador, no un defecto:** los pasos 3 y 4 de la reconciliación tienen
efectos propios, y **el paso 4 revoca todas las sesiones y los refrescos de la instancia**. Ocurre también por este
camino. Es razonable tras perder el volumen del diario, pero **el operador debe saberlo antes de correr la orden**,
porque todos sus usuarios tendrán que volver a entrar. Va al mensaje de la orden (pieza de consola).

**Dos cosas que quedaron sin medir y no bloquean:** la ejecución **real** de `api_entrypoint` (el agente simuló su
bucle: evaluar, reconciliar, reevaluar, que es lo que ese bucle hace), y si `verify_security_journal` (la señal S4,
que corre **antes** de la compuerta) rechaza un diario por delante — un comentario del código dice que no, y el
camino real lo cubre la importación, que esta medición no tocó a propósito.

## 105. Lo que las dos puertas de P9 dejaron sin bloquear, con decisión explícita (2026-11-26)

Las dos puertas sobre `41d2cdf4..HEAD` devolvieron **16** hallazgos de revisión y **14** de auditoría. Los
bloqueantes se arreglaron en la jornada (y uno de ellos resultó ser un agujero del **camino normal**, no de P9:
ficha `m25-p9-plan.md` §0.11). Lo que queda aquí es lo que **se decidió no bloquear**, con su motivo — porque un
hallazgo aparcado sin motivo escrito vuelve como si fuera nuevo.

**Endurecimiento del fichero del diario, en la próxima pieza que lo toque:**

1. **`Path.exists` donde el propio proyecto documenta que está mal.** `rebuild.require_journal_is_lost` y
   `journal_import.require_destination_is_empty` usan `exists()` + `st_size`, mientras
   `backup/restore_plan.write_restore_marker` lleva un comentario explicando por qué eso es el check equivocado
   (*«`exists` sigue el enlace y ve "no existe" ante uno colgante»*) y usa `path_presence`. Con el diario como enlace
   colgante, las dos guardas dicen «perdido» y `write_new_journal` escribe **donde apunte el enlace**. **No bloquea
   porque el daño se queda en denegación de servicio:** el lector del arranque usa `open_regular_file_descriptor` y
   rechaza lo que no sea fichero corriente. Remedio: `path_presence`, y `O_NOFOLLOW|O_EXCL` al crear. *(Nota: la
   guarda nueva de `rebuild-from-db` ya usa `path_presence` para el marcador; estas dos siguen con `exists`.)*
2. **`write_new_journal` puede desenlazar un fichero que no creó.** Lee `existed` **antes** del `os.open(O_CREAT)`, y
   si `lock.acquire()` falla, el `finally` desenlaza — incluso si otro proceso creó el fichero en esa ventana, que
   es justo la carrera que la función existe para manejar. Su docstring afirma «se borra sólo si lo creó esta
   llamada», y eso **no está garantizado**. Remedio: decidir `created` desde el propio `open`, y no desenlazar nunca
   sin haber obtenido el cerrojo.
3. **La exportación aportada por el operador se lee sin tope y sin la lectura segura del proyecto.**
   `import_journal_export` hace `export_file.read_bytes()`: sin límite de tamaño y sin comprobar que es un fichero
   corriente, cuando ya existe `platform/safe_read` y `checkpoint.read_checkpoint` lo usa **por este motivo**. Una
   FIFO cuelga la orden; un fichero enorme agota memoria.
4. **`_cross_check_against_mirror` se salta en silencio la validación más fuerte.** Devuelve 0 —ningún contraste
   byte a byte— cuando `state.max_journaled_generation is None`, **sin exigir que `rows` esté vacío**. Con un
   contador restaurado a NULL y filas marcadas presentes, no contrasta nada y no lo dice. Debería fallar cerrado.
5. **La prueba de arquitectura ya no cubre lo que el ADR dice que cubre.**
   `test_overridden_journal_writers_are_confined.py` guarda `append_lines_to_journal` y
   `append_overridden_to_journal`, pero **`write_new_journal` no está en `GUARDED_NAMES`**, y es la que escribe un
   diario entero desde cero. La enmienda de ADR-0039 («una prueba de arquitectura fija quién puede llamar a **las
   dos** funciones que escriben el fichero») **nace caducada**: son tres.

**Documentación que promete más que el código** (la clase dominante del día, y estas son mías):

6. **ADR-0039 §6 y su gemelo de ADR-0044** dicen que la reconstrucción *«se verifica contra el punto de control […]
   y si no cuadra, fallo cerrado sin escribir nada»*, y que *«es demostrable, no un acto de fe»*, **sin excepción
   enumerada**. El código sí la tiene: con el punto de control `ABSENT` o `UNVERIFIABLE` se registra error y **se
   reconstruye igual**, con la declaración tecleada como única premisa. Puede ser lo correcto (ADR-0044 decisión 8),
   pero el invariante que un lector futuro se lleva es **falso**.
7. **La verificación del punto de control es de PREFIJO, y el mensaje y la auditoría la presentan como completa.**
   `classify_checkpoint` da `CORRECT` cuando el punto de control va **por detrás** y el sha de esa generación casa:
   eso prueba el prefijo, no que el espejo esté completo. El código **tiene** el dato para distinguir
   `== last_generation` (prueba completa) de `< last_generation` (sólo prefijo) y **lo tira**:
   `ChangeSummary.journal_rebuilt` guarda un booleano `checkpoint_verified`, no la generación atestiguada. Remedio:
   llevar la generación al mensaje **y** al apunte. *(Esto estaba en la lista de bloqueantes y se baja aquí sólo si
   no entra en M25; si entra, se borra de esta sección.)*
8. **`docs/specifications/m25-backup.md` escribe `melora restore historical` con espacio**, y el código implementa
   `restore-historical`. Es lo que el operador teclea.
9. ~~**ADR-0004 §8.7 cita tablas que no son las que se leen.**~~ **MEDIDO Y RETIRADO (mismo día).** El ADR **ya
   tiene** una tabla de traducción de nombres (enmienda del 2026-11-21: `tombstone_journal_entry` →
   `security_journal_entry`, `deletion_generation` → `journal_generation`, y la ruta del fichero), y dice por qué no
   reescribe el texto: *«un ADR es el registro de una decisión y conviene que se lea como se tomó»*. O sea que la
   deriva está **resuelta a propósito**, y mi apunte era un hallazgo que ya tenía dueño. **Sí** arreglé el único
   sitio donde engañaba de verdad: la **fila operativa** de §8.7, que le dice al operador de dónde se reconstruye el
   diario —ahí la traducción no ayuda, porque se lee como instrucción y no como historia—. **Lección:** antes de
   anotar una deriva de nombres, buscar si el documento ya la mapea; y distinguir el texto que se lee como
   **registro** del que se lee como **instrucción**, porque sólo el segundo tiene que estar al día.

**Decisiones explícitas de no hacer:**

10. **`_group_by_account` empareja `min(digest_key_version)` con el `subject_digest` del primero visto**, así que el
    registro agrupado tiene digest y versión **incoherentes**. Hoy no se usa (sólo se leen `user_id` y
    `generations`), pero `plan_overridden_records` recibe exactamente esa terna: es un arma cargada. **Decisión:
    quitar los dos campos del tipo agrupado** cuando se vuelva a tocar ese código.
11. **`JournalImportResult.mac_verified` es siempre `True` y `freshness_proven` siempre `False`.** Son constantes
    disfrazadas de medición. Se dejan **a propósito**: `freshness_proven` documenta en el tipo lo que ninguna
    validación puede probar, y es más útil ahí que ausente. Queda dicho para que nadie lo lea como un resultado.
12. **La reconstrucción sólo se audita si sale bien.** Un `JournalCheckpointMismatch` —que es precisamente la señal
    de espejo manipulado o de vaciado interrumpido— no deja fila en `audit_event`, sólo texto en `stderr`.
    **Decisión pendiente del owner**, no de código: si un **rechazo** debe dejar apunte.
13. **El apunte de auditoría de la reconstrucción se inserta con el rol propietario** donde bastaría el de
    aplicación. Prioridad baja: con los servicios parados, abrir una segunda conexión con otro rol tiene su propio
    coste.

**Y una afirmación de la auditoría que medí y NO se sostiene — pero que deja algo peor escrito:** dijo que un `api`
en **fase de arranque** (reconciliando) podría no tener ninguna conexión de los roles que la guarda cuenta
(`restore_guard.application_role_names` cuenta `melora_app` y `melora_worker`, **no** el rol propietario, y la
reconciliación conecta como `melora_owner`), así que la guarda devolvería 0 mientras `api` **escribe el diario**. La
auditoría lo infirió leyendo y avisó de que no lo había medido.

**Medido (leyendo, no en contenedor): hoy no es un agujero.** En `api_entrypoint`, `_evaluate_gate(engine, …)` corre
con el motor de **aplicación** **antes** del bucle de reconciliación, y `create_app_engine` usa el **pool por
defecto** (no `NullPool`), así que esa conexión queda **viva en el pool** y `pg_stat_activity` cuenta las conexiones
ociosas. Luego cuando la reconciliación está en marcha, **sí hay** una conexión de `melora_app` y la guarda la ve.

**Lo que hay que apuntar es que eso se sostiene por COINCIDENCIA, no por diseño:** depende del **orden** del
arranque (evaluar la compuerta antes de reconciliar) y de la **elección de pool**. Dos cambios inocentes lo abren en
silencio y sin que ninguna prueba se entere: que la evaluación de la compuerta pase a usar el motor propietario, o
que el motor de aplicación pase a `NullPool`. **Remedio del lado seguro:** incluir el rol propietario en el recuento
(excluyendo el propio backend por `pid`, como ya se hace), o tomar un cerrojo de aviso que el arranque de `api`
también tome. Y medirlo contra un contenedor antes de darlo por cerrado, porque lo de arriba es lectura.

## 104. `pytest --log-level=INFO` encuentra líneas de registro que revientan, y hay que volver a pasarlo (2026-11-25)

**Barrido medido el 2026-11-25 sobre 8755 pruebas.** La batería normal estaba **verde** y con el logging formateando
de verdad salieron **4 rojas**, todas en `tests/unit/test_signal_purge.py` (las de `unlink`), con
`TypeError: %d format: a real number is required, not NoneType` en `lastfm/link_store.py:663`.

**La causa, medida y arreglada en la raíz:** el doble `_Result` de ese fichero tenía `scalar=None` por omisión, y los
`scalar_one()` de esos caminos son `COUNT(*)`, que en producción **siempre** es entero. O sea un doble que emitía una
forma que producción no puede producir — la clase de [[pruebas-con-formas-reales]] —, y la prueba sólo pasaba porque
**pytest no formatea los registros `INFO` por omisión**. Puesto a `0`, las cuatro quedan verdes.

**Cómo salió, que es lo instructivo:** no lo buscó nadie. Una pieza de P9 llamó a `cli.main()` en una prueba, `main`
llama a `configure_logging`, eso reconfiguró el logging **de todo el proceso** y destapó las cuatro. **Y mi propia
memoria tenía el síntoma anotado con la causa equivocada** («mezclar integración y unidad produce 3 rojas espurias en
ese fichero»): el síntoma era real y el mecanismo era otro. Verifiqué la conclusión y no el mecanismo, otra vez.

**El falso positivo que el barrido tiene, para que no se persiga:** `test_admin_user_delete.py::
test_a_refused_deletion_is_500_delete_failed_without_retry_after` afirma que un `user_id` **no** aparece en los
registros, y con el nivel global en `INFO` se cuela la **línea de acceso HTTP del cliente de pruebas**, que lleva la
URL con el id. No es un defecto de Melora. Por eso el barrido **no** se añade a la batería: se pasa a mano.

**Lo que queda por hacer:** repetirlo sobre `tests/integration` (3380 pruebas, ~2 h), que no se ha barrido. Y
repetirlo cada vez que se añada una línea de registro con `%d` sobre un contador.

## 103. La guarda de los volúmenes reales casa por NOMBRE, y un helper de prueba la pone roja (2026-11-25)

Salió en P9 S1: la batería dio una roja en
`tests/architecture/test_session_fixtures_do_not_see_real_volumes.py` por un **helper de prueba llamado `_row`**, que
entró en el grafo de llamadas de esa guarda. Renombrarlo a `_fake_row` la dejó verde.

**Verificado por mí, no copiado del informe:** la guarda resuelve con `_simple_name` y construye el grafo **por
nombre** (`:69`, `:154-161`), y su propio docstring (`:32`) ya admite el límite de la indirección — una función pasada
como valor se le escapa.

**Las dos caras, y la segunda es la que importa:**

- **Falso positivo**, que es el que se vio: un helper de prueba cuyo nombre coincida con un símbolo vigilado la pone
  roja sin que haya nada mal. Barato: se renombra el helper.
- **Falso negativo**, que es el peligroso y ya está en su docstring: la indirección se le escapa, así que una fixture
  que llegue al volumen real **por una función pasada como valor** no la vería.

**Por qué se aplaza:** resolver nombres de verdad exige análisis de alcances, y la guarda cumple su función para el
patrón directo, que es el que se ha dado. Queda anotado para que la próxima roja de esta guarda **se diagnostique
mirando los nombres antes que el código**, que es lo que costó turnos.

**Para los encargos:** cuidado con helpers de prueba llamados `_row`, `execute` y similares.

## 102. Frontera del cliente: dos textos del servidor sin tope de longitud ni bidi (2026-11-25)

Lo encontró la re-auditoría de P8. **Lo que de verdad rompía ya está arreglado** y no era «bajo»: la zona horaria de
la fila nocturna iba en un `Text` suelto dentro de un `Row`, y con una zona **real** —`America/Argentina/Buenos_Aires`,
30 caracteres, que se pone con `MELORA_BACKUP_TIMEZONE`— desbordaba. Medido al verlo en rojo: **246 píxeles en móvil y
18 en escritorio**, o sea en **las dos** shells. No hacía falta ningún servidor hostil.

**Lo que queda aplazado, y ahora sí es bajo:** `rawState` y `rawCode` se pintan sin `maxLines` en `_Notice`. A
diferencia de la zona, van en un bloque y no en un `Row`, así que no desbordan: sólo crecerían a lo alto. Y el
`_singleLine` del cliente no cubre los controles **bidi** (U+202A–202E, U+2066–2069); en el nombre de directorio da
igual porque el servidor hace `ascii()`, pero esos dos no pasan por ahí.

**Por qué se aplaza:** los dos vienen de enumerados cerrados del servidor, así que llegar ahí exige un servidor roto o
más nuevo que el cliente. No hay inyección posible — Flutter pinta texto, nunca marcado.

## 101. El recorte de `baseUrl` está copiado 42 veces en los repositorios del cliente (2026-11-25)

La revisión de P8 lo señaló como **deriva preexistente** —correctamente, no cuenta contra ese diff— estimando «unas
20 copias». **Lo medí y son más: 42 apariciones de `endsWith('/')` en 39 ficheros, todos en
`MeloraClient/lib/data/api/`**, sin ningún helper compartido.

> **CORRECCIÓN (2026-11-25, el re-cierre me pilló la cifra).** Escribí «**41** ficheros» y son **39**. Y el mecanismo
> es identificable, que es lo que esta lista persigue en §100: conté los **ficheros** con un grep (`baseUrl`, que da
> 41) y las **apariciones** con otro (`endsWith('/')`, que da 42), y junté la cifra de uno con la del otro. Dos
> mediciones distintas presentadas como una. Y pasó **en la misma frase donde presumía de dar la cifra medida y no la
> estimada**.

Queda la cifra medida con su **alcance** dicho, porque una estimación aplanada se propaga a los encargos.

**Por qué se aplaza y no se arregla ahora:** cada repositorio nuevo copia el patrón porque es el patrón establecido, y
un agente que se desviara dejaría el fichero 40 distinto de los otros 39 — peor que la duplicación. Unificarlo es un
cambio de 39 ficheros, o sea una decisión del owner, no el efecto colateral de una pieza de P8.

**Lo que NO es:** un defecto de comportamiento. Las 42 copias son idénticas y están probadas por sus repositorios.
Es coste de mantenimiento: una corrección en el recorte habría que hacerla 42 veces.

> **SEGUNDA CORRECCIÓN (2026-11-25).** El párrafo de arriba **seguía diciendo 41** después de que el recuadro anterior
> confesara exactamente esa conflación. Lo pilló la tercera pasada de revisión. Es, literalmente, la lección que escribí
> hoy mismo en el plan de P7 —*«al corregir una frase hay que buscar sus copias, no sólo el sitio donde la vi»*— fallada
> **dentro de la corrección de esa misma frase**, dos párrafos más abajo.

## 100. La frase que promete más que el código: diez veces en un día, y el mecanismo es identificable (2026-11-25)

El trabajo de la ronda 16 se cerró con **tres pasadas completas** de revisión y auditoría, las tres **PASS en
comportamiento**: ni un defecto de lógica, ni una prueba vacua en las dos últimas. **Todo lo que encontraron al final
era de una sola clase: una frase que afirma más de lo que el código cumple.** Y salió **unas diez veces en el día**,
así que ya no es mala suerte, es un modo de fallo mío con causa identificable.

### Las diez, para que el patrón se vea

| dónde | lo que decía | lo que el código hacía |
|---|---|---|
| `README.md:186` | apagar la nocturna deja el botón manual funcionando | quedaba bloqueado para siempre |
| docstring del lector de la marca | «se autocura, porque la próxima pasada la sobrescribe» | con la nocturna apagada no se autocura |
| comentario del intervalo | «una sola regla sin excepciones» | tenía una, y era el agujero que la regla venía a tapar |
| `detail` del 503 | revisa que el **volumen de copias** esté montado | la marca vive en el de **instancia** |
| `detail` del 503 del directorio | montado / espacio / sólo lectura | ninguna de las tres era la causa |
| 409 | «el último **intento**, que pudo no dejar copia» | la copia existía y era perfecta |
| commit del validador | «una comprobación compartida» | faltaba en **dos** lectores más |
| docstring de `is_safe_instance_id` | enumeraba dos llamadores | eran cuatro |
| comentario de la guarda del descriptor | el motivo es un cambio de tipo del fichero | **imposible**: un descriptor no cambia de tipo |
| tabla del plan | «la basura ya no da 503», «el único que no cura una pasada» | el directorio sí da 503, y no es el único |

### Las dos causas, y la segunda es la que no había visto

**1. Corregir una frase no corrige sus copias.** Arreglé la promesa del `README`, y la misma promesa seguía en pie en
un docstring. Arreglé el commit del validador, y la misma enumeración seguía un nivel más abajo. Reescribí la tabla
del plan, y la frase falsa seguía tres párrafos más abajo. **Al corregir una afirmación hay que buscar sus copias con
`grep`, no sólo arreglar el sitio donde la vi.**

**2. Escribo como medido lo que me llega en un informe ajeno.** Ésta es la grave, y me pasó **dos veces el mismo
día**, las dos **dentro de una corrección**:

- Un informe de revisión me dijo que el nombre del directorio de la copia sale de un reloj **posterior** al volcado.
  Lo escribí en el plan como medido. La pasada siguiente lo midió: `database_dump.py:513` toma el instante **antes**
  de conectar y volcar. Mi párrafo razonaba sobre una cota inventada — y lo había escrito **precisamente** para
  anotar «lo que la revisión midió mejor que yo».
- Otro informe dijo que en Windows «un enlace **o junction** a directorio» se clasifica como basura. Lo pasé en un
  encargo y acabó en el docstring de una prueba. Medido después: un *junction* da `S_ISDIR`, así que se clasifica
  **bien**. Hice el hueco de Windows más ancho de lo que es.

**La regla que faltaba, y que ya estaba a medias en mi memoria** («no tomar los informes al pie de la letra»,
«separar lo medido de lo inferido»): en los dos casos **verifiqué la conclusión y no el mecanismo**, que es media
verificación y basta para propagar un hecho falso. *Un hecho que llega en un informe ajeno no se escribe como medido
hasta que uno lo mide — y la conclusión correcta no avala el razonamiento que la acompaña.*

### Y el corolario sobre cuándo parar

El mismo comentario de la guarda del descriptor se corrigió **tres** veces en el día: una por poner la guarda, otra
porque su motivo era imposible, y otra porque el ejemplo del motivo nuevo también lo era. Las correcciones de prosa
**introducen prosa nueva**, así que esta clase no converge sola. La regla práctica que salió: **se para cuando una
pasada no encuentra nada de comportamiento ni ninguna prueba vacua**, y lo que quede de redacción se cierra con una
comprobación acotada —«¿es falsa alguna de estas cinco frases?»— en vez de otra revisión entera.

## 99. La ronda 16, cerrada: la auditoría da PASS y me corrige una afirmación del commit (2026-11-25)

**Estado: PASS de la auditoría, sin hallazgos explotables.** Batería medida por mí tras cerrar las trece piezas:
**8678 passed, 28 skipped** en `tests/unit tests/architecture` (201 s), el mismo número que midió el agente.

### Lo que la auditoría comprobó y no encontró, que es lo que más vale saber

Le pedí explícitamente que buscara la puerta que mis arreglos pudieran haber abierto, porque situaciones que antes
daban **503** ahora **se descartan** y la pulsación **se acepta**. El argumento con el que lo descarta es mejor que
el mío: **quien puede escribir en el volumen de instancia ya podía BORRAR la marca antes del diff**, y una marca
borrada ya daba `None` y ya aceptaba la pulsación. Así que descartar la marca-basura **no añade ninguna capacidad
nueva**; sólo se llega al mismo sitio plantando contenido inválido en vez de borrando. Y para expulsar los siete
puntos de recuperación hacen falta **siete volcados buenos**, cada uno de los cuales reescribe la marca *y* deja una
copia buena: saltarse las **dos** referencias en bucle exige escribir en **los dos** volúmenes, y quien escribe en el
de copias puede borrarlas directamente. No hay escalada.

### La corrección que me importa: mi commit afirmó más de lo que hizo

En `80d929a4` escribí que la validación de `instance_id` pasaba a ser **una** comprobación compartida por los dos
sitios. Es verdad de los dos sitios **que ya la tenían**, pero la auditoría encontró **dos lectores más** que
componen `<raíz>/<instance_id>` **sin validar nada**: `admin_backup.py:131` y `app.py:593`. Lo comprobé y es así.

**No es explotable** —`instance_id` sale de una columna `UUID` y se lee con `str(...)`, así que no puede contener
`/`, `.` ni `..`— pero **mi frase no era cierta**, y el motivo es mi propia lección de la novena ronda escrita otra
vez con otra cara: *endurecer un lector no es endurecer la clase*. Unifiqué la comprobación donde la había en vez de
ponerla donde falta.

### Y una donde la auditoría se equivoca, medido

Señala como «hueco» que una retirada sin fila de auditoría salga con código **0** mientras el caso sin fichero sale
con **3**, y lo llama asimetría llamativa. **No lo es.** La regla que el código implementa, y la leí entera en
`cli.py:555-585`, es: **si queda algún rastro persistente → 0 con aviso; si no queda ninguno → 3**. El código 3 sólo
salta cuando fallan **el fichero y la fila**. Fichero bien + fila fallida sale 0 porque **sí** hay rastro, y
fichero fallido + fila escrita también, por lo mismo. Queda decidido así y escrito aquí para que no vuelva.

### Las cuatro sugerencias que sí valen

**Estado al cerrar el día: la 1 y la 3 IMPLEMENTADAS (`65d0b801`, `83ce32a9`), la 2 RESUELTA como «no se hace» con su
razón escrita, y la 4 SIGUE ABIERTA.** Lo anoto porque la revisión encontró que esta sección no decía qué quedaba
pendiente, y una lista de sugerencias sin estado se relee entera cada vez.

1. **Validar los dos lectores que faltan** (`admin_backup.py:131`, `app.py:593`), para que la afirmación del commit
   sea cierta. **HECHO** (`65d0b801`), y el barrido confirmó que son **cuatro** las composiciones de esa ruta en todo
   el servidor y las cuatro validan.
2. **El tipo de aviso no queda en ningún sitio persistente** si el fichero falla: la fila de auditoría no lo guarda
   y el fichero era el único que lo llevaba. `change_summary` es JSONB y el valor sale de un conjunto cerrado.

   **RESUELTA: se documenta la limitación y NO se mete el tipo en la fila (2026-11-25).** Dos agentes se
   contradijeron sobre si cabía, así que no di por buena ninguna versión y pedí la medición. El resultado:
   **`ChangeSummary` rechaza cadenas** —`_check_summary_fact` sólo admite `bool`, `int`, `datetime` con zona y
   miembros de las enumeraciones de `_ALLOWED_ENUMS`—, así que el primero acertaba en la guarda de tipos y el
   segundo sólo en el almacenamiento. Meterlo exigiría **una enumeración nueva en una lista compartida, una
   `SummaryKey` nueva y un método de fábrica**, todo en `audit/entry.py`: un cambio de alcance general por **un
   dato de un camino raro**. No lo vale.

   **Y la alternativa barata la descarté por el motivo correcto, no por el que yo sospechaba.** La propuesta era
   escribirlo en `AuditEntry.reason`, que acepta texto libre. Mi primera sospecha fue que el borrado por lápida lo
   pondría a `NULL` y el dato se perdería igual; **fui a medirlo y es falso para esta fila**: ese `UPDATE` lleva
   `WHERE target_user_id = :user_id` y la fila de la retirada **no tiene usuario objetivo**, así que no la toca. El
   motivo de verdad es **semántico**, y está escrito en el propio código (`audit/tombstone.py:181-183`): `reason` es
   *«un texto libre sobre la persona»* y *«la justificación de una acción administrativa»*. Meter ahí un
   `kind=confirmado` derivado por la máquina ensucia un campo humano. *Conviene no quedarse con la primera razón que
   confirma lo que uno ya quería hacer.*

   **El alcance real de la pérdida, dicho con precisión:** el tipo sí queda en la **línea de registro** además del
   fichero. Lo que pasa es que el registro de una orden de consola de una sola vez **no es durable**. Así que el
   hueco existe, pero es «cuando falla el fichero, el tipo queda sólo en un sitio no durable», no «no queda en
   ninguna parte».
3. **`os.fdopen` sin cerrar el descriptor si lanza** (`purge_pending_marker.py:493`), que es justo el `try/except`
   que `safe_read` documenta como necesario. Impacto nulo hoy (orden de una sola vez), pero es la clase otra vez.
   **HECHO** (`83ce32a9`), y el barrido encontró que era **el único** de los cinco llamadores sin proteger.
   **Coletilla que llegó después y es la parte interesante:** la segunda auditoría midió que el **motivo escrito en el
   comentario es imposible** —dice que `fdopen` puede fallar «si el nombre pasó a ser un directorio», y un descriptor
   ya verificado como corriente **no cambia de tipo**—, y que la guarda puede **cerrar dos veces** y enmascarar la
   excepción de verdad. Lo encargué **citando `safe_read` como autoridad**, así que copié el patrón **con su
   justificación falsa pegada**: un comentario equivocado en un módulo compartido se propaga a cada copia.
4. **El aviso de la marca descartada no dice POR QUÉ** era basura (no regular, grande, sin zona, no fecha).
   Registrar la clase no filtra nada y ahorra una investigación. **SIGUE ABIERTA.**

## 98. Ronda 16: «una sola regla sin excepciones» tenía una excepción, y la escribí yo (2026-11-25)

**Estado: PASS de la auditoría, sin bloqueos.** Pendiente de arreglar: una MEDIA y dos BAJAS que valen. **No se
tocan hasta que termine la batería de integración**, porque editar `src` a mitad de una medición de 2 h 15 produce
rojas falsas — error que ya cometí una vez.

### La MEDIA: mi propio comentario prometía más de lo que el código cumple

Al implementar la decisión del owner escribí en el código que el intervalo es **«una sola regla sin excepciones»**.
Tiene una, y es exactamente el agujero que la regla venía a tapar:

`_mark_attempt` **captura** el fallo al escribir la marca y la pasada **sigue adelante**. Así que si el volumen de
instancia está lleno o de sólo lectura, la marca **nunca avanza**; y si además el volcado falla de forma persistente
—destino externo desconectado, destino lleno— tampoco hay copia buena nueva. Entonces la referencia se queda vieja
y **cada pulsación se acepta otra vez**, dejando un `.partial` por pulsación.

**Y el remedio obvio choca con otra decisión mía**, que es lo interesante: decidí que **un fallo de la marca no
puede costar la copia**, porque una copia hecha vale más que poder contarla. Eso **sigue siendo cierto para la
nocturna** —desatendida, una vez al día, así que como mucho un resto diario—. El problema es **sólo el camino
manual**, donde se puede pulsar en bucle.

**Así que el arreglo correcto es local y no reabre nada:** que el camino **manual** trate un fallo conocido de la
marca como «no comprobable» y se niegue, mientras la nocturna conserva su comportamiento. *Cuando dos decisiones
mías chocan, casi siempre es que una de las dos estaba enunciada con más alcance del que necesitaba.*

### Las dos BAJAS que no son cosméticas

1. **El historial de retiradas se puede vaciar en silencio.** El filtro de forma acepta **no-fechas**
   (`------------------- retirado tipo=confirmado` encaja) y cualquier `tipo=` en minúsculas, no los seis reales. Y
   peor: la lectura acotada conserva **la cabeza** del fichero mientras las entradas reales están en **la cola**, así
   que sembrar 16 KiB de líneas bien formadas delante **tira el historial verdadero** en la siguiente reescritura.
   Antes, un fichero grande se rechazaba; al hacerlo tolerante abrí esto. Se cierra validando el instante de verdad,
   el tipo contra el conjunto cerrado, y **quedándose con la cola**.
2. **Una marca con fecha futura puede dejar el botón bloqueado para siempre.** Da 503 hasta que una pasada la
   sobrescriba, y el único escritor es una pasada — que sólo arranca por la nocturna o por el botón. Con la nocturna
   **apagada** (que es el valor por omisión **en el código**; el despliegue la enciende), el 503 es **permanente** y
   no hay comando para limpiar la marca. Se cierra usando **la otra referencia** cuando una está en el futuro: una
   marca futura es **basura**, no una incógnita, y la copia buena sigue acotando.

   **Esto no era una BAJA y la etiqueta la puse yo.** Contradice una promesa **escrita** en `README.md:186` —que
   apagar la automática deja el botón manual funcionando— y no se cura sola. Queda reclasificada como **ALTA**.

### Tres correcciones a lo que acabo de escribir aquí arriba (2026-11-25, mismo día)

1. **Me faltaba la mitad del caso: no es sólo «futura», es «ilegible».** Medido en `failure_mark.py`:
   `UnreadableAttemptMarkError` sale de **cinco** sitios, y **cuatro son contenido basura** (no es un fichero
   corriente :106, demasiado grande :112, sin zona horaria :132, no es una fecha :135) frente a **uno** que es un
   fallo de **E/S** (:108). El lector los aplana en una sola clase, y la ruta trata todo como «no comprobable».
   Pero no son lo mismo: el contenido basura **sólo lo cura una pasada** —exactamente igual que la fecha futura, así
   que entra en el mismo bucle—, mientras que un fallo de E/S **lo cura el operador** arreglando el volumen, y ahí
   un 503 honesto es lo correcto. *Mi propio docstring (`admin_backup.py:200-202`) justifica el 503 diciendo «se
   autocura, porque la próxima pasada (la nocturna) la sobrescribe»: es la misma promesa falsa del `README`, escrita
   en el código.*
2. **De las dos salidas que propuse, una no vale, así que no son dos.** Dije «se acota o se usa la otra». **El
   recorte no termina**: se recalcula en cada petición, así que una marca diez días adelantada da «espera 1 h» otra
   vez en cada pulsación, para siempre, con un `Retry-After` que miente. Es el bloqueo permanente del `min(...)`
   original, mejor disimulado. **La única salida que termina es descartar la basura y usar la otra referencia.**
3. **El orden de los arreglos importa, y el que yo tenía era el que rompe.** Si descarto la referencia futura
   **antes** de que el camino manual se niegue cuando la marca no se puede escribir (la MEDIA de arriba), entonces
   «marca futura + volumen de instancia de sólo lectura» pasa de dar 503 a **aceptar todas las pulsaciones**. O sea
   que arreglar primero el bloqueo **sería una regresión**, porque «la pulsación es la cura» sólo es verdad cuando la
   pasada puede reescribir la marca. **La MEDIA va primero, o las dos en el mismo diff**; ninguna de las dos se
   manda a revisión sola.

**Y no hay que elegir un cuarto número para la tolerancia** (era la MEDIA-2 de la ronda): `FUTURE_CLOCK_SLACK` ya
existe en `retention.py` y es lo que usa `decide_backup_health` para decidir `mark_in_future` (`failure_mark.py:174`).
La ruta debe descartar **exactamente** lo que el estado llama futuro, o el estado dirá `ok` mientras el `POST` se
niega. El bloqueo máximo pasa a ser **intervalo + holgura**, y eso va escrito en la tabla.

### Y dos cosas que la auditoría dejó mejor dichas que yo

- **La cabecera del historial está sobredimensionada.** Dice que acredita que «alguien con acceso al servidor» lo
  retiró — pero **exactamente ese alguien** puede falsificar líneas. Lo honesto es decir menos, o encadenar la
  entrada al diario de seguridad, que sí está encadenado por hash.
- **El cuarto camino es más ancho de lo que yo anoté:** los procesos hijos de las pruebas de concurrencia ven **los
  dos** volúmenes reales, no sólo el de copias — y como esas rutas son fijas a propósito, **ninguna variable de
  entorno puede protegerlos**. Hoy es exposición **latente**, no activa. Y la guarda que escribí tiene puntos
  ciegos que conviene saber: sólo ve una llamada **directa**, no dice nada del volumen de instancia, y se le escapa
  un ámbito que no sea literal.

## 97. Rondas 11 a 15: la pieza que añadí para evitar un silencio dejó un camino peor (2026-11-24 y 25)

**Estado: P7 cerrada en código.** Cinco rondas más de puertas, **las cinco con hallazgos**, y lo que mejor resume el
día es que **tres de los defectos venían de arreglos míos del mismo día**.

### Lo que más vale retener: arreglar un silencio puede abrir otro

La decisión **D-398** añadió un comando para retirar el aviso de purgado **sin borrar datos**, porque la única salida
anterior era ejecutar un borrado destructivo. Buen camino nuevo. **Y en el mismo cambio se borró del texto del aviso
la frase «No lo borres a mano».** Así que:

- el camino bueno mejoró;
- y el camino malo **empeoró**: ya nada le decía al operador que no hiciera `rm` del fichero, y entonces **no queda
  rastro de nada** — exactamente lo que la ficha se inventó para evitar.

**La lección no es «acuérdate del texto».** Es que **al añadir el camino correcto hay que comprobar qué pasa con el
incorrecto**, porque mejorar uno puede quitarle las defensas al otro.

Y el remate, también de la auditoría: el comando decía que la retirada «consta en el registro del servidor», y eso
**es falso en el despliegue real** — ese registro va al `stdout` del propio proceso, y el comando se ejecuta en una
orden de una sola vez, así que **no llega al registro del contenedor**. O sea que **prometía un rastro inexistente y
salía con éxito**. Verificado por lectura del arranque del registro, no supuesto.

### El BLOQUEO: pedí una guarda y no mire aguas abajo

Pedí que la compuerta de restauración «fallara cerrada con señal propia». No comprobé **a qué estado se mapeaba**:
caía en «reconciliación pendiente», y ese estado tiene un consumidor que **actúa**. Con el volumen ilegible, `api`
**ejecutaba una reconciliación de restauración espuria** —anexa y restaura tombstones, desactiva identidades,
escribe auditoría—, luego no arrancaba, y con el reinicio automático **lo repetía en cada arranque**.

**La contradicción estaba escrita por mí en el mismo fichero** y no la vi: `refusal_message` **suprime a propósito**
el texto «reconciliación pendiente» para esa señal, mientras el estado afirmaba que lo era. *Cuando un mensaje
contradice a su propio estado, uno de los dos está mal — y conviene mirar cuál actúa.*

### Cinco veces el mismo molde: el estado existe y no llega al mensaje

En dos días lo corregí **cinco** veces en cinco sitios: el aviso decía «si hubo un purgado» para un hecho cierto; el
bucle llamaba «fallo» a una omisión correcta; la compuerta decía «reconciliación pendiente» cuando no podía leer el
volumen; la rama del reloj adelantado era **muda**; y el caso **más fuerte** —purgado debido y aviso escrito— era
**el más callado**. Y una sexta: la pasada decía «hay una restauración en curso» cuando el problema eran los
permisos — **traducción que yo mismo pedí en un encargo**.

### Tres cosas que me corrigieron el criterio, no sólo el código

1. **«Todas las negativas en 409 para que haya un solo camino en el parser»** era demasiado uniforme. Un 409
   significa «conflicto con algo que puedes esperar», y hay casos en que **no hay nada que esperar**: la pantalla
   habría ofrecido un botón inútil. El contrato pasó de tres respuestas a **nueve**.
2. **Para los *surrogates*** dije «añade esa categoría Unicode» y el agente exigió que el valor **se pueda
   codificar**: cubre la clase entera en vez de una categoría más que otra podría esquivar.
3. **Mandé arreglar un agujero en el fichero equivocado.** El origen estaba **un nivel más abajo**, justo en el que
   yo había prohibido tocar. **Tres parches del mismo hueco eran la señal y la vi tarde.** *Cuando un parche aparece
   dos veces, el encargo correcto no es el tercero: es buscar quién lanza.*

### Pruebas: la pregunta que más rindió

Puse en un encargo: **«si al desconectarlo ninguna prueba se pone roja, eso es un hallazgo»**. Lo fue — con el
auditor desconectado **342 pruebas pasaban igual**: nada vigilaba el cableado. La misma pregunta encontró después
que el **lector real del intervalo no tenía ninguna prueba**, así que mutarlo a «devuelve nada» habría dejado la
protección **muerta en producción con la batería entera verde**.

Y el **vicio del directorio vacío** lleva **seis** rondas apareciendo. Ya no basta anotarlo: hay que pedir
explícitamente que la prueba **siembre** lo que debe sobrevivir.

### Y lo que me escribió en los datos del owner, por segunda y tercera vez

Mis pruebas escribieron un fichero en su volumen de instancia, y después se descubrió que **el despliegue
encendería la nocturna en la batería**, lo que habría hecho **un volcado real en `/backups`**. Las dos veces la
causa fue la misma: **una ruta por omisión que no existe en Windows y sí en Linux**. Blindado en tres niveles —la
receta del contenedor, el `conftest` de raíz y la fixture de integración— y queda **un cuarto nombrado**: los
procesos hijos de las pruebas de concurrencia, donde no actúa ninguna guarda de pytest.

## 96. La décima ronda: mi guarda sólo protegía mientras la fecha siguiera siendo futura (2026-11-24)

**Cuarta ronda del día en que las dos puertas convergen solas**, y esta vez el blanco era mi arreglo de la mañana.

### El BLOQUEO, y por qué mi guarda no servía

Puse una guarda de plausibilidad: si la fecha de la copia es futura, no se borra el aviso. La auditoría demostró
que **sólo protege mientras siga siendo futura**:

1. el reloj del servidor va adelantado D, y una copia nace con nombre y manifiesto **coherentes** en T+D;
2. en T+1 real el operador purga, así que el purgado **es obligado** para esa copia;
3. se restaura **una semana después**, cuando el reloj real ya pasó T+D: mi guarda **ya no dispara**;
4. `last_purge (T+1) > backup_started (T+D)` es falso ⇒ se borra el aviso ⇒ éxito y **salida 0**.

**Lo que lo cierra de verdad es una regla, no una guarda: una restauración NO BORRA NINGÚN AVISO, nunca.** Borrar
exige **saber**, y la restauración no puede saber porque toda su evidencia sobre fechas viene de la copia, que es un
límite de confianza. Quien sabe es `purge-data`, que ya lo borra al terminar. Coste aceptado y uniforme: un aviso de
una restauración anterior sobrevive hasta que se ejecute el comando.

**La lección, que es la misma de §95 vista por otro lado:** una guarda que depende de *cuándo se mire* no es una
guarda. Y el remedio correcto fue **quitarle la decisión al código que no puede tomarla**, no añadirle una
comprobación más.

### Un defecto mío por no avisar

Añadí `SKIPPED_RESTORE_PENDING` a la pasada y **no se lo dije a quien escribió el bucle nocturno**, cuyo
`if/elif/else` tenía tres ramas. Resultado: una omisión **correcta y esperada** —hay una restauración en curso, que
es justo lo que la guarda protege— se registraba como **`ERROR backup.nightly_failed (unknown)`**. Alarma falsa,
sin causa, en el camino que se añadió para proteger.

**Lo que lo arregla no es la rama, es la prueba:** ahora está parametrizada sobre **todos** los miembros del enum,
así que **un quinto miembro sin rama rompe la prueba**. Convertir el defecto en imposible vale más que arreglarlo
una vez.

### El contenedor cazó una roja que aquí es verde

Al verificar en producción, `test_an_lstat_that_raises_eacces_is_unreadable_not_a_crash` **falló en Linux y pasaba
en Windows**. No era la prueba: **`os.path.lexists` devuelve `False` ante CUALQUIER `OSError`**, no sólo `ENOENT`.
Así que con el directorio ilegible el código cree que no hay marcador, va a crearlo, choca con el que sí existe y
**suprime el aviso etiquetándolo `unknown`** — la etiqueta que miente, y además la quinta que un commit anterior
decía haber sustituido por cuatro.

**Una guarda de seguridad que falla ABIERTA va en la dirección equivocada.** Y esto es la justificación empírica de
D-394: la diferencia de versión no es teórica, hoy ha escondido un defecto **tres veces**.

### Dos cosas que los agentes resolvieron mejor que mi encargo

1. Para el error de configuración que se saltaba el aviso, yo ofrecí **ensanchar el `except`**. El agente resolvió
   las rutas **al principio**, antes de validar y antes de `pg_restore`: así ese error **no deja nada tocado**,
   mientras mi opción habría fallado con la base ya restaurada. Estrictamente mejor.
2. Para la puerta de arranque de la nocturna yo propuse «hay contraseña de copia configurada». El agente midió que
   **no sirve**: una prueba lee esa contraseña del entorno, así que podría estar presente en la batería — y como la
   primera vuelta copia si no hay ninguna copia, **una prueba habría disparado una copia real**.

### Y el resto de lo que encontraron

- **`NOT_WRITTEN` mezclaba «no lo sé» con «lo sé y no pude dejarlo»**, y el mensaje decía *«Si hubo un purgado…»*
  para el único caso en que la obligación es **cierta**. Un operador que lee eso concluye «no hubo» y no purga.
  Ahora son estados distintos y el texto nombra las dos fechas sin condicional.
- **La rama sin marca de agua era la única que no se veía:** `logger.info`, invisible con el nivel de producción, y
  salida 0. Subida a `warning` con línea en la terminal.
- **Fuga de descriptor en los dos gemelos** si `fdopen` lanza, y **el tercer lector sin endurecer en el mismo
  fichero** — eso último es lo que motivó **D-396**.

## 95. La novena ronda: endurecí un lector y creé su gemelo sin endurecer el mismo día (2026-11-24)

**Estado: en arreglo. BLOQUEO por las dos puertas, convergido otra vez.** Es la **tercera** vez en tres días que
las dos puertas independientes aterrizan en el mismo sitio, y vuelve a valer lo de §79: cuando eso pasa, el sitio es
el defecto.

### El BLOQUEO: mi arreglo de la mañana cerró el caso equivocado

Esta mañana añadí `_check_started_at` para que una fecha disparatada no llegara al comparador del aviso de purgado.
**No basta, y la razón la confirmé yo leyendo el código:** `database_dump.py:490` construye **el nombre del
directorio** a partir de `started`, y `:545` escribe **`started_at`** a partir de `dumped.started`. **Es el mismo
valor.**

O sea que mi comprobación compara **dos proyecciones de un solo dato**. Caza un directorio renombrado o un
manifiesto reescrito a mano — y **no caza un reloj disparatado**, que es el escenario que de verdad importa porque
**no necesita atacante**: una máquina virtual recién restaurada sin NTP produce una copia llamada
`20991231T235959Z` cuyo manifiesto dice lo mismo. **Coherente**, así que pasa; y luego
`last_purge > backup_started` sale falso y se cae en `clear_purge_pending_marker`, que **borra un aviso de purgado
CONFIRMADO y válido**. El operador ve «Restaurada la copia…» y código de salida **0**.

**La lección, y es más general que el defecto:** *validar la coherencia entre dos campos no es validar su
plausibilidad, y si los dos campos salen del mismo sitio, la coherencia no prueba nada sobre el mundo.* Hay que
mirar **de dónde viene cada dato**, no sólo si cuadran entre sí.

**Y el remedio correcto no era el que yo iba a aplicar.** Endurecer `validate_backup` dejaría **irrestaurable una
copia real con el reloj torcido**, que es un daño peor que el defecto. La regla que sí lo cierra es más simple:
**sólo se borra el aviso cuando se SABE que no hace falta** — marca de agua legible, purgado anterior a la copia,
y fecha de la copia plausible. Todo lo demás deja el aviso de «no se pudo determinar». La auditoría añadió, y lo
acepto, que `last_purge is None` («nunca se purgó») cae hoy en el mismo borrado: si el fichero de la marca de agua
**se pierde** con un aviso sin atender, la restauración lo borra. **Borrar es la acción destructiva, así que exige
saber; no saber nunca debe borrar.**

### El gemelo: endurecer uno y crear el otro, el mismo día

Por la mañana cerré en `read_last_purge_watermark` los tres caminos de escape de §93 — `lstat` y fichero corriente
antes de abrir (porque **una FIFO bloquea en el `open`, no en el `read`**), tope de 256 bytes, y la conversión de
fecha dentro del `try`. **`read_attempt_mark`, creado el día anterior, vive en el MISMO directorio con el MISMO
modelo de amenaza y no tenía ninguna de las tres.** Las dos puertas lo vieron por separado.

**Y lo peor está en la función que yo diseñé como la segura.** Medido por mí:

```
mark = 0001-01-01T00:00:00+00:00
mark > now + FUTURE_CLOCK_SLACK  ->  False     (el tope de futuro no la caza)
mark - MANIFEST_NAME_TOLERANCE   ->  OverflowError
```

`decide_backup_health` es **pura e inyectable**, y revienta con una fecha del año 1. Nombrar siete estados no sirve
si la aritmética que los decide puede lanzar.

**Lo que esto obliga a cambiar en cómo trabajo:** cuando un arreglo endurece un lector, **hay que buscar sus
gemelos en el mismo commit y en el mismo directorio**. El patrón no es «arreglar el fichero del hallazgo», es
«arreglar la clase de fichero». Queda un comentario en el código diciendo que los dos lectores son gemelos y que
sus endurecimientos van juntos — porque la tercera aparición sería por olvidarlo otra vez.

### El resto de lo que encontraron

- **`SETTLED` se devolvía aunque el aviso no se hubiera escrito.** El `bool` del módulo del marcador **mezcla** un
  caso benigno (suprimido porque ya hay un confirmado válido: el aviso existe) con tres dañinos (disco lleno, o
  supresión por un fichero ajeno con ese nombre: **no queda aviso**). Los cuatro acababan en «todo bien» y el CLI
  callaba **justo en la rama donde el aviso es prescriptivo**.
- **El aviso se pierde si falla la restauración de ficheros:** el estado viaja sólo dentro del resultado, y
  `restore_files` lanza `OSError`, que el CLI no atrapa. Y cuando sí se imprime el aviso, **el CLI devuelve 0**.
- **Una entrada ilegible aborta el barrido entero**, y como ya está enganchado dentro de la pasada, se lleva la
  pasada por delante. Mismo `EACCES` de 3.12, en código nuevo. **Invisible en la batería local**, que es §94.
- **El lector de `pg_locks` no filtra por base** — ya me lo había autorregistrado, y la auditoría añadió un matiz
  que lo empeora: no es sólo ruido de pruebas, porque si algún día hay otra base en el clúster un `in_progress`
  falso **taparía** un `failed`.
- **El vicio del directorio vacío es REINCIDENTE.** Lo anoté en §93 y las pruebas nuevas volvieron a caer en él:
  arrancan con el directorio de instancia vacío, así que no ejercitan la rama de sustitución ni la de supresión.
- **Dos pruebas que prometen más de lo que miden:** las de la FIFO y el enlace **se resuelven en el `lstat`**, así
  que se puede borrar toda la mitad anti-carrera (`O_NOFOLLOW`, `O_NONBLOCK`, `fstat`) y siguen verdes; y la de
  cancelación **lanza dentro del hilo**, que no es cancelar un `await`.

### Lo que las puertas dejaron limpio, y conviene no volver a mirar

La guarda de la frontera **no deja ningún camino**: los cinco puntos que tocan el marcador están dentro, el último
recurso está envuelto, y `BaseException` propaga de verdad. **La regla nueva no rechaza copias legítimas**:
verificado contra el único escritor del manifiesto, la diferencia real entre nombre y `started_at` es **0**, muy
dentro de los 2 s — el único efecto nuevo es que un directorio **renombrado a mano** se rechaza, con mensaje claro.
El barrido **no puede salirse** del directorio ni borrar una copia buena. Y **cero fugas** en registros y ficheros:
sólo clases de excepción, nombres de directorio y etiquetas fijas.

## 94. Las pruebas corren en Python 3.14 y el servidor en 3.12, y hay comportamientos que difieren (2026-11-24)

**Estado: abierto, y es un riesgo del proyecto entero, no de una pieza.** Salió como agravante de un hallazgo de
§93, y vale más que el hallazgo.

### Lo medido, por mí, en los dos sitios

| | versión | `_ignore_error(EACCES)` | `is_file()` sobre un fichero en un directorio sin permisos |
|---|---|---|---|
| **venv local, donde corre la batería** | **3.14.0** | — (delega en `os.path.*`, que se traga todo) | **`False`, en silencio** |
| **imagen de producción** (`python:3.12-slim`, uid **999**) | **3.12.16** | **`False`** | **`PermissionError` (errno 13)** |

Medido con el contenedor real: `is_file`, `is_symlink` y `exists` **los tres lanzan** `PermissionError`. En 3.12
`Path.exists/is_file/is_symlink` hacen `stat` y relanzan lo que `_ignore_error` no cubre, y `_IGNORED_ERRNOS` sólo
tiene `ENOENT, ENOTDIR, EBADF, ELOOP`; en 3.14 delegan en `os.path.*`.

`pyproject.toml:6` dice `requires-python = ">=3.12"`, así que **3.14 no es una mala configuración**: está permitido.
Lo que no está escrito en ninguna parte es que **el entorno donde se verifica no es el entorno donde se ejecuta**.

### Por qué importa más de lo que parece

**La consecuencia no es «una prueba falla distinto»: es que una clase entera de defecto es invisible aquí.** El
hallazgo de §93 es exactamente eso — tres predicados fuera de un `try` que en producción tumban una restauración y
en el portátil devuelven `False` sin ruido—, y **lo encontró una puerta leyendo, no la batería ejecutando**. Ninguna
de las 8318 pruebas podía verlo.

Y no es sólo `pathlib`. Entre 3.12 y 3.14 cambian cosas que este proyecto usa a diario: comportamiento de
`asyncio`, mensajes y clases de excepción, orden de resolución en algunos módulos de la biblioteca estándar. Cada
diferencia es un sitio donde «verde aquí» no implica «verde allí».

**Agravante que ya está medido aparte:** hay **9 ficheros** con pruebas que se **saltan por plataforma**
(`posix_only` / `skipif win32`), y la receta para ejecutarlas de verdad en Linux ya está escrita
(`m25-p7-plan.md` §4bis). O sea que el proyecto ya tiene **dos** huecos del mismo tipo: la plataforma y la versión.
La receta cubre el primero y **no** el segundo.

### Las salidas, con su coste

1. **Alinear el venv local a 3.12.** Lo que se verifica pasa a ser lo que se ejecuta, y el hueco desaparece de
   golpe. Cuesta recrear el entorno en la máquina del owner y volver a medir los tiempos de las baterías.
2. **Dejar 3.14 y ejecutar en el contenedor las pruebas sensibles a versión.** Barato por prueba, pero exige
   **saber cuáles son sensibles**, y el hallazgo de hoy demuestra que eso no se sabe de antemano — es justo lo que
   se nos escapó.
3. **Las dos versiones, en una pasada de verificación aparte.** Lo correcto y lo más caro: la batería de
   integración son **2 h 15** por pasada.

**Mi recomendación es la 1**, porque las otras dos dependen de adivinar qué es sensible, y hoy ya falló esa
suposición. **Es decisión del owner**, porque le toca el entorno de su máquina.

## 93. La octava ronda: el arreglo que cerraba «un aviso no puede tumbar una restauración» deja tres caminos que sí (2026-11-23)

**Estado: abierto. BLOQUEO por las dos puertas, convergido, y una pieza medida por mí.** La batería completa pasó
verde (3360/1 omitida, 2 h 15 m) y P6/P7 se cerraron por mi criterio; **pero** `b8758f05` nació *después* de la
séptima puerta, así que nadie lo había revisado. Lo mandé a revisión y auditoría en paralelo y **las dos volvieron
con BLOQUEO, y las dos a la misma causa raíz**, por caminos distintos. Eso ya pasó en la §79 y vuelve a valer lo
mismo: cuando dos puertas independientes aterrizan en el mismo sitio, el sitio es el defecto.

### La causa raíz, en una frase

**La garantía «el aviso nunca tumba la restauración» está impuesta por una lista de clases de excepción *dentro* del
módulo, no en la frontera.** `restore.py:137` llama `await asyncio.to_thread(_settle_purge_pending_marker, ...)`
**sin `try`**, y la única red de esa función es `except ValueError` / `UnreadableWatermarkError` / `OSError`.
Cualquier otra clase sale, cruza `to_thread` y aborta la restauración **con la base ya restaurada y los ficheros
—medios, carátulas, avatares— sin restaurar**. Es *exactamente* el estado medio que `b8758f05` dice cerrar para el
caso `OSError`.

### Los tres caminos

1. **`OverflowError` de `astimezone`. Lo medí yo con el intérprete del proyecto**, no me fío del informe:

   ```
   0001-01-01T00:00:00+05:00  futuro? False  → astimezone LANZA OverflowError date value out of range
   9999-12-31T23:59:59-05:00  futuro? True   → astimezone LANZA OverflowError date value out of range
   ```

   `purge_pending_marker.py:128` (`return parsed.astimezone(UTC)`, **fuera** del `try`) y las conversiones de
   `:146` y `:174`. El extremo **superior** sí cae en la comprobación de futuro; el **inferior no está nombrado**, y
   `OverflowError` **no es** `ValueError`. Disparadores: una marca de agua corrupta, o un `started_at` del
   **manifiesto** —que viene del directorio de copia, o sea de un límite de confianza— donde `_require_str` sólo
   comprueba que sea texto y **nadie valida que sea una fecha sensata**.

2. **Los predicados de `pathlib` fuera de todo `try`**, y aquí hay un agravante que vale más que el hallazgo:
   `marker.is_symlink()`, `marker.is_file()` y `marker.exists()` (`:219`, `:241`). En **CPython 3.12** esos
   predicados hacen `stat` y relanzan lo que `_ignore_error` no cubre —y `_IGNORED_ERRNOS` **no incluye `EACCES`**—,
   mientras que en **3.14** delegan en `os.path.*`, que **se traga todo**.

   **El venv de pruebas es 3.14 y producción es `python:3.12-slim`** (`Dockerfile:23,62`). O sea que **ninguna
   prueba local puede ver esta diferencia.** Eso no es un defecto de este commit: es un **riesgo estructural del
   proyecto** y merece ficha propia. Pendiente de medir en el contenedor, que es la única forma de cerrarlo.

3. **El lector de la marca de agua es el único sin tope ni comprobación de enlace.** `:117` hace `read_bytes()`
   pelado, mientras su hermano `_existing_marker_kind` sí rechaza enlaces y lee `readline(256)`. Consecuencias:
   `read_bytes()` **sigue** el enlace; un enlace a algo enorme da `MemoryError`, que **no es `OSError`** (camino 1
   otra vez); y una **FIFO** plantada en ese nombre **bloquea para siempre sin excepción** — la restauración se
   cuelga después de restaurar la base, sin aviso y sin límite de tiempo.

### Lo que es mío y lo digo sin adornos

- **Dos docstrings que escribí afirman una precedencia que el código no implementa.** Dicen «entre avisos del mismo
  tipo no se pisa», y el código sustituye un «no determinado» **sea cual sea** el aviso nuevo — que es el diseño
  **correcto** y el que su propia prueba fija. O sea: el código está bien y **mi texto está mal**, en el fichero que
  este commit sí toca. Es el patrón del día otra vez, pero al revés: **el docstring nombraba menos estados que el
  código.**
- **Mi encargo decía «son dos commits» y el rango `57413dac..b8758f05` contiene uno.** La notación excluye el
  primero. Las dos puertas lo resolvieron auditando los dos de todos modos, pero el error era mío.
- **Sobrevive la quinta etiqueta `existing=unknown`** en la rama `FileExistsError`, que es literalmente la que el
  commit dice haber sustituido por cuatro.
- **«Aviso NO escrito» puede ser falso.** Si `os.replace` triunfa y luego falla el `fsync` del directorio, el aviso
  **está** en disco y correcto, y se informa como fallo; y una sustitución que sí ocurrió **no se registra**, contra
  el invariante que el commit afirma. Sólo en POSIX. Falta el estado «escrito, durabilidad no confirmada».
- **El vicio del directorio vacío no está erradicado:** la prueba de fallo antigua sigue arrancando con `tmp_path`
  vacío, así que **sólo** ejercita la rama de creación — y en la rama de sustitución nadie cubre el fallo del
  `os.open` del temporal ni del `write`/`flush`/`fsync`. Es justo el hueco por el que pasó el defecto de ayer.

### Y el defecto que encontré yo, en otra pieza

`backup_pass_lock_is_held` (el lector de la clave 15, de hoy) consulta `pg_locks` **sin filtrar por base de
datos**, y los cerrojos consultivos son **por base**. En la instancia del owner es inerte —sólo existe `melora`—,
pero las pruebas corren en **cinco bases del mismo clúster**: dos agentes en paralelo pueden verse el cerrojo y
producir un verde o un rojo falso. **No es un fallo de producción, es de aislamiento de pruebas.**

## 92. Siete rondas de puertas, y tres arreglos míos abrieron el hallazgo de la ronda siguiente (2026-11-23)

P6 y P7 pasaron por **siete** rondas de puertas. Las siete encontraron algo, y casi siempre las dos puertas
convergieron **por separado** en el mismo sitio. Pero el dato que de verdad explica el día no es ése: es que
**tres veces el arreglo de un hallazgo abrió el hallazgo siguiente.**

| ronda | el arreglo | lo que abrió |
|---|---|---|
| 3 → 4 | quitar el recuento y comprobar identidad | un corto circuito con lista vacía hacía que el purgado **no vaciara** en la reejecución |
| 5 → 6 | que `flush` se llame siempre | con lista vacía **no hay identidad que comprobar**, así que su fallo no decidía |
| 6 → 7 | que la rama «no se pudo determinar» **avise** | ese aviso **tapaba** al confirmado, porque el fichero es el mismo y no se miraba el tipo |

### Lo que esto dice, y no es «las puertas funcionan»

Las tres regresiones tienen la misma forma: **el código tenía menos estados de los que el problema tiene.** Un
único fichero de marcador para **dos** significados; un único booleano para «completo» cuando hay **tres**
situaciones (verificado, no verificable, y nada que verificar); una única comprobación de identidad para un caso
en que **no hay identidad**. Cada arreglo añadía un caso al problema sin añadir el estado que ese caso necesitaba,
y el caso nuevo se colaba por el hueco.

**La pregunta que lo habría cazado antes, y que a partir de ahora va en los encargos:** *¿cuántos estados
distinguibles tiene este problema, y cuántos nombra el código?* Si el código nombra menos, el arreglo siguiente
caerá en el que no está nombrado.

El remedio, cuando se aplicó, fue siempre **nombrar el estado**: una primera línea que dice el tipo del aviso; una
bandera de «el vaciado falló» separada de «quedan líneas»; una rama explícita para «no hay generaciones propias»
con su comentario de «no unificar los dos criterios».

### Y la otra mitad: lo que hizo invisibles esos huecos

- **Ignorar un valor devuelto.** La precedencia del aviso estaba rota y **no dejaba rastro**, porque el llamador no
  miraba si el aviso se había escrito. El arreglo no es sólo la precedencia: es **registrar lo que de verdad pasó**
  (escrito, sustituido, suprimido, fallido).
- **Pruebas que fijaban la dirección inofensiva.** Había prueba de que el aviso nuevo **no pisa** a uno existente
  —la dirección segura— y ninguna de la peligrosa. Y la que comparaba los dos textos **borraba el fichero entre
  medias**, o sea que no probaba la secuencia real.
- **Un corto circuito que una prueba no puede ver.** `if not generations: return []` es correcto para evitar un
  `IN ()`, y a la vez convierte en vacua cualquier comprobación que dependa de su resultado. Un corto circuito es
  una rama invisible.

### La pregunta de encargo que más ha rendido

No «¿está bien?» sino **«¿este arreglo introduce algo?»**. La planteé a partir de la ronda 5 y cazó las dos
regresiones siguientes, las dos con las dos puertas coincidiendo. Y su complemento, que también funcionó: pedir que
**ataquen el argumento**, no que lo revisen.

## 91. «El almacén va por contenido» era verdad y mi conclusión no, porque el enlace no lee del almacén (2026-11-23)

Medí que el almacén de audio está **direccionado por contenido** (`acquisition/publication.py::_destination_path`
usa `content_sha256`; `artwork` va por hash) y concluí: *el contenido de una ruta no puede cambiar, así que para
enlazar basta la ruta sola; no hay que releer ni comparar nada*. Lo escribí en el plan, en un commit y en dos
encargos.

**La medición era correcta. La conclusión no, y la grieta está en una palabra que no dije:** el enlace **no toma los
bytes del almacén vivo** — los toma de **la copia anterior**. Y esas dos cosas pueden divergir.

Las dos puertas lo encontraron **por separado**, y una lo **midió** con una sonda: con 128 bytes correctos en el
almacén y `b"TRUNC"` en esa misma ruta relativa de la copia anterior, la copia nueva se quedó con `TRUNC`, y el
manifiesto registró **5 bytes** como si fuera el tamaño real. La contabilidad miente sin avisar.

Y no hace falta un corte de luz para producir la divergencia: el repositorio tiene **dos productores documentados**.
`backup/restore.py::_overwrite_file` deja, mientras una restauración interrumpida no se repita, un fichero truncado
en una ruta direccionada por contenido; y `media/artwork_files.py::publish_temp_file` **documenta explícitamente**
el caso «el destino existe pero difiere (truncado, o a medias por una carrera con el janitor)» y lo sustituye.

### Lo que esto se llevó por delante sin que nadie lo hubiera escrito

Hasta ahora **cada copia releía el almacén vivo**. Eso daba, gratis, una **autorreparación con ventana de 7 días**:
un fichero malo en la copia N no contaminaba la N+1, y la N caducaba. Con enlazado, un fichero malo se enlaza hacia
adelante, entra en las 7, **sobrevive al borrado de la copia que lo originó** —el inodo no muere al borrar un
enlace— y nunca se vuelve a comparar con el almacén, que está sano. Nadie lo había documentado como garantía, y por
eso nadie notó que se perdía.

**El remedio es de dos `stat`**, y no es el rehasheo que descarté (aquello era para decidir *qué borrar*): comparar
el tamaño del origen con el de la copia anterior antes de enlazar, y copiar de verdad si difieren. Cero lecturas,
así que sigue cumpliendo lo que el owner pidió en D-391.

### La regla, que es la misma de siempre con otra cara

[[citar-una-medicion-con-su-alcance]] otra vez, y esta vez el alcance que me faltaba no era «cuántos casos» sino
**sobre qué objeto**. Medí una propiedad del **almacén** y la apliqué a una comparación entre **dos copias**. La
pregunta que lo habría cazado en tres segundos: *¿la propiedad que acabo de medir es verdad del objeto que el código
va a mirar, o de otro parecido?*

Y el corolario sobre las pruebas: **ninguna prueba unitaria de las que escribimos lo habría visto**, porque
observaban el parámetro recibido y los contadores —que es lo que yo pedí, para que la caída atrás no enmascarara la
mutación (§89)—, no **los bytes que acaban en la copia**. Observar el camino es necesario y no suficiente: cuando lo
que está en juego es el contenido, hay que afirmar también sobre el contenido.

## 90. Reanudé a un agente para corregirle algo que ya había resuelto, y le hice rehacer trabajo bueno (2026-11-23)

Le encargué comprobar que ninguna generación del purgado siguiera sin volcar, y prescribí el remedio: consultar
`journaled_at IS NULL`. **Mi remedio chocaba con una invariante del repositorio que yo no comprobé antes de
prescribirlo:** `tests/architecture/test_security_journal_single_writer.py` prohíbe que **cualquier** fichero de
`src` fuera del paquete del escritor **nombre** `security_journal_entry`, `security_journal_state` o
`journal.jsonl` — ni en una consulta, ni en un comentario, ni en una cadena.

Lo supe porque **otro** agente, trabajando en otro fichero, mencionó de pasada que en una pasada intermedia había
visto esa prueba roja. Mandé entonces una corrección ampliando el alcance al paquete del diario.

**Y ahí está mi error: el agente ya lo había resuelto, y mejor que yo.** Había encontrado la invariante solo y, en
vez de añadir una función, **reutilizó una que ya existía** (`read_appended_ceiling_bounded`, que vive dentro del
paquete del diario y además trae los límites de tiempo que ya usa el contraste de la copia). Mi mensaje llegó
después y le hizo tirar eso y escribir la función nueva que yo había pedido.

La función nueva es más directa —no depende de la invariante «lo marcado es un prefijo contiguo»— y me la quedo,
porque revertir otra vez sería peor. Pero el trabajo rehecho me lo cobré yo solo.

**Dos reglas, y la segunda es la que de verdad ahorra:**

1. **Antes de prescribir un remedio concreto, comprobar que cabe donde lo mandas.** Una prueba de arquitectura es
   precisamente un sitio donde el repositorio ya decidió algo; prescribir contra ella es hacer trabajar al agente
   contra una pared que yo podía ver con un `grep`.
2. **Antes de reanudar a un agente para corregirle, mirar si ya lo ha resuelto.** Una mención de pasada en el
   informe de **otro** agente no es una medición del estado del árbol. Me costó un ciclo entero de reescritura de
   algo que ya estaba bien, y además perdí la reutilización, que era la opción que mis propias reglas de estilo
   prefieren.

### Hueco abierto que sale de aquí, y es de verdad

La función nueva ejecuta SQL con un `bindparam` expansivo y **no se ejecuta nunca contra una base real**: las
pruebas de integración del purgado doblan ese punto de costura, y las unitarias parchean el seam. O sea que una
consulta en el camino crítico de una **obligación contractual** iría a producción sin haber tocado PostgreSQL. El
corto circuito de la lista vacía (`if not generations: return []`) sí está, comprobado por mí, que es la trampa
clásica de un `IN ()` expansivo. Falta la prueba de integración, y es **pieza inmediata**, no aplazable.

## 89. Una caída atrás puede volver invisible una mutación (2026-11-23)

Al implementar el enlazado de D-391, un agente aplicó la mutación «enlaza aunque el fichero no esté en la copia
anterior» y **su propia prueba siguió verde**. El motivo, que es el interesante: `os.link` sobre una ruta
inexistente lanza `FileNotFoundError`, el código **cae atrás a copiar de verdad**, y el resultado observable —el
fichero está en el destino, con su contenido y su modo— es **idéntico** al del camino correcto.

O sea que la mutación no era invisible por una prueba floja, sino porque **el código tiene una caída atrás que
converge al mismo resultado**. Y eso es exactamente lo que una caída atrás debe hacer.

**La regla que sale:** cuando el código bajo prueba tiene un camino de respaldo que produce el mismo resultado
visible, la prueba de mutación **tiene que observar algo que distinga los dos caminos** — un contador, un registro,
un `st_nlink` —, no el resultado. El agente lo cerró comprobando además que un fichero nuevo **no** registra aviso
de enlace fallido, y con eso la mutación sí sale roja.

Vale la pena generalizarlo porque este repositorio está lleno de caídas atrás deliberadas (el enlace que copia, el
aviso que se registra y no propaga, el vaciado que se reintenta en la pasada siguiente): **en todas ellas, afirmar
sobre el resultado final no demuestra nada sobre el camino.** Y el corolario para los encargos: pedir la mutación
no basta: hay que pedir que la prueba observe **el camino**, o el agente honesto puede verla verde y creerse
cubierto.

Dato de paso, medido en esta máquina: **NTFS soporta enlaces duros**. La prueba del inodo (`st_ino` igual,
`st_nlink == 2`) se ejecutó aquí y pasó, así que el enlazado no se queda en una afirmación comprobada sólo en
Linux — que es la trampa que ya me costó una memoria falsa con los cerrojos del diario.

## 88. La auditoría del arreglo: ocho BAJAs, y una me enmendó un razonamiento que yo había escrito (2026-11-23)

Auditoría de seguridad sobre `602a924e..33c2ef0e` (el arreglo del bloqueo de §87): **APROBADO, cero BLOCK, cero
MEDIA, ocho BAJAs**. Mi criterio de cierre, declarado **antes** de leer el informe, era «sólo BAJAs ⇒ cierro». Aun
así tres de ellas se arreglan, porque son baratas y cambian **el lado** del fallo. Lo que aprendí, por orden de
valor:

### B4 me enmendó, y el argumento correcto no es el que yo había escrito

Yo había razonado —y lo dejé escrito en §87— que el orden «borrar el aviso y **después** escribir la marca de agua»
era el seguro, porque el orden inverso, si la marca falla, dejaría puesto un aviso **falso** que ordena un comando
destructivo de instancia.

La auditoría ve algo más fino: **en ese caso de fallo el operador está siendo invitado a reejecutar el purgado**
(el comando sale con código distinto de 0 y lo dice), así que un aviso de «purgado pendiente» ahí **no es un falso
positivo: es exactamente lo correcto**. Y escribir la marca inmediatamente tras el commit **encoge la ventana** de
hasta ~10 s —el vaciado toma el cerrojo exclusivo del diario con 10 s de límite y hace un `fsync` por línea— a
microsegundos. En esa ventana un `SIGKILL` o un `Ctrl-C` **no** los atrapa ningún `except Exception`, porque son
`BaseException`: base purgada, sin marca y sin mensaje, y la restauración siguiente devuelve las cachés en silencio
y además **borra** el marcador.

O sea que mi argumento era correcto sobre qué residuo es peor y **se equivocaba al suponer que el aviso sobrante
sería falso**. La lección reutilizable: *al comparar dos órdenes, hay que mirar también qué le está diciendo el
programa al operador en el caso de fallo*, porque eso cambia si un residuo es una mentira o un acierto.

### B3: una incoherencia dentro de mi propio commit

La negativa del purgado por `restore-pending` usa `.exists()`, mientras **el fichero de al lado, en el mismo
commit**, usa `os.path.lexists()` **con un comentario que explica exactamente este peligro**. Un `restore-pending`
que sea un enlace simbólico colgante hace pasar la guarda. Arreglo de una palabra. Y el patrón que delata: cuando
un commit introduce una cautela en un sitio, hay que buscar los **otros** sitios con la misma forma; no basta con
arreglar el que te señalaron.

### B6: una alarma que suena en el caso normal enseña a ignorar la de verdad

El purgado compara **cuántas** líneas anexó el vaciado contra cuántas encoló. Pero en `writer._append_pending` las
filas que ya están en el fichero entran por otra rama, se marcan y **no se cuentan**. Con `api` en marcha —o sea,
en operación normal, porque `api` tiene vaciado periódico— `appended` puede ser 0 contra N, y el comando imprime
«las líneas del diario no llegaron al fichero» y sale con error **habiendo ido todo bien**. Un recuento no es una
identidad. La comprobación exacta está disponible y es barata: `stage` devuelve la `generation`, así que basta
consultar `journaled_at IS NULL` para ese conjunto.

### Las otras cinco, y lo que se hace con ellas

- **B1.** Una marca de agua con fecha **futura** (quien escriba el volumen `instance`) hace que **toda**
  restauración ordene el purgado de instancia: un fichero de 30 bytes que induce a destruir datos de todos los
  usuarios. Está por debajo de H7 (ese acceso ya permite otras cosas), es visible —el marcador imprime la fecha
  absurda— y es **autocurativo**, porque el purgado siguiente sobrescribe la marca. Se arregla igual: una fecha muy
  por delante del presente se trata como ilegible, que ya es el lado seguro del diseño.
- **B2.** La dirección «callar» es **más fácil** que la dirección «gritar»: borrar la marca es más barato que
  forjarla y sólo deja una ausencia. Queda escrito como asimetría conocida.
- **B5.** Ejecutar el purgado en el contenedor equivocado (`worker` monta `instance` en `:ro`) confirma en base y
  falla las tres escrituras de fichero. El comando lo dice y reejecutarlo en `api` lo cura, pero **un sondeo de
  escritura antes de tocar la base** evitaría la cadena entera. Anotado; hoy el único sitio que dice en qué
  contenedor ejecutarlo es el **mensaje del camino de fallo**, lo que es poca documentación.
- **B7.** El aviso **casi no tiene canal**: nadie lo lee en el arranque, no sale en `/healthz`, y el resumen final
  de `melora backup restore` **no lo menciona**. Viaja sólo como una línea de log entre otras. Para una obligación
  contractual es un canal fino, y es **trabajo de P7** (la API de administración), ya anotado en `m25-p7-plan.md`.
- **B8.** `started_at` se escribe truncado a segundos, así que un purgado confirmado **dentro del mismo segundo**
  compara como «no posterior». Ventana sub-segundo; se queda como nota.

### Y un límite que hay que decirle al owner, no arreglar

**Los purgados anteriores a este commit no dejaron marca de agua**, así que la primera restauración posterior leerá
«nunca se purgó» y **borrará** el marcador en silencio. Mitigación de una línea: escribir la marca una vez al
desplegar. Entra en las notas de actualización del paquete de prueba.

### Un hecho que vale guardar: el detector depende de Python 3.12

`started_at` se escribe como `...Z`, y `datetime.fromisoformat` **sólo acepta la `Z` desde 3.12**. El proyecto exige
`>=3.12` y la imagen es `python:3.12-slim`, así que hoy funciona; pero en 3.10 u 3.11 **toda** restauración caería
en la rama de «fecha ilegible» y el aviso no aparecería nunca. Es una dependencia implícita entre el formato que
escribe el volcado y el parser que lee la restauración, y merece quedar fijada por una prueba.

## 87. El detector preguntaba lo que su señal no podía contestar, y las dos puertas lo vieron por lados opuestos (2026-11-23)

Re-puerta de P6 sobre `44852539..HEAD`. Revisión: **BLOQUEO**. Auditoría: **APROBADO** con dos MEDIA. Y las dos,
llegando desde lados contrarios, señalaron **el mismo** sitio: el marcador de purgado pendiente se escribía cuando
la reconciliación reaplicaba una línea `external_account_unlinked`, y de ahí concluía «hubo un purgado».

**Esa conclusión no se sostiene, y lo verifiqué eslabón por eslabón:** ese tipo de línea lo escriben **dos** sitios
con payload **idéntico** `{"provider": "lastfm"}` — el purgado de instancia y **la desvinculación normal de un
usuario desde la app** —, y el recuento de la reaplicación los suma juntos. Así que:

- **Falso positivo (el BLOQUEO).** Un usuario cualquiera se desvincula entre una copia y una restauración y aparece
  un marcador que ordena `melora lastfm purge-data --yes`: un borrado de **toda la instancia** —vínculos, `sk`,
  outbox de scrobbles, loves, mixes y recomendaciones de **todos** los usuarios— y con el `--yes` ya puesto, que
  **se salta** la única explicación del alcance que el operador habría leído. El caso común, no el raro.
- **Falso negativo (la MEDIA de las dos puertas).** Un purgado ejecutado cuando nadie tenía vínculo vivo no siembra
  ninguna línea, así que una restauración posterior devuelve las cachés compartidas **sin aviso de ningún tipo**.
  Que es, literalmente, el incumplimiento de los términos que la pieza existía para evitar.

**Lo que esto enseña, y es la parte reutilizable:** el defecto no estaba en el código, que hacía exactamente lo que
decía. Estaba en que **la señal elegida no podía responder la pregunta**. «¿Hubo un purgado de instancia?» no se
puede deducir de un recuento que no distingue el origen de la línea. Un detector construido sobre una señal
ambigua **falla en los dos sentidos a la vez**, y las dos puertas encontraron un sentido cada una: la revisión el
que destruye datos, la auditoría el que incumple un contrato. Ninguna de las dos sola habría mostrado que la raíz
era común.

El remedio (mío): el purgado deja una **marca de agua** con su fecha en el directorio de instancia —que una
restauración **no** se lleva, medido— y quien restaura **compara** esa marca con la hora de la copia. Deja de haber
inferencia: hay una comparación exacta, que además funciona con cero vínculos vivos. Seis precisiones que el
contraste añadió y que valen por sí solas:

1. **Comparar contra `started_at`, no `finished_at`.** `finished_at` se toma **después** de copiar los ficheros, así
   que un purgado confirmado durante la copia parecería anterior a la copia mientras el volcado sí lleva las cachés.
   Medido: `started = clock()` ocurre **antes** de `pg_export_snapshot()`, así que `started_at` es el campo correcto.
2. **El marcador se pone en cuanto `pg_restore` devuelve 0, antes de copiar los ficheros**: las cachés viven en la
   base, así que esperar al final convierte un fallo de copia en un marcador que nunca se escribe.
3. **Hay que ponerlo y quitarlo.** Si al restaurar una copia **posterior** al purgado no se borra un marcador
   antiguo, el aviso falso vuelve — y es otra vez el BLOQUEO.
4. **La marca de agua no es un aviso:** es la única entrada del detector, así que su fallo **no** se tolera como el
   del marcador. Y se **sobrescribe** en cada purgado, al contrario que el marcador, que conserva a propósito la
   fecha de la primera detección.
5. **El marcador ahora puede aparecer con la compuerta de restauración todavía cerrada**, lo que hace alcanzable
   que el operador ejecute el purgado antes de la reconciliación. Por eso el purgado pasa a **negarse** mientras
   exista `restore-pending`.
6. **Del bloque de la reconciliación se quita sólo la escritura del marcador**, no el recuento: la guarda de
   diccionario exacto de `test_restore_close.py` necesita esa clave, y quitarla se habría visto **sólo** en la
   batería de 2 h 20.

### El método que salvó dos horas: la integración que toca lo cambiado, antes de la batería

Al arreglar el bloqueo, el purgado pasó a escribir un fichero en el directorio de instancia **y a no tolerar que
falle** (correcto: es la única entrada del detector). El agente avisó de que alguna prueba podría escribir en el
directorio real. En vez de dejarlo para la batería, busqué **qué pruebas de integración llaman directamente a la
función cambiada** —siete llamadas en un solo fichero— y lancé **ese fichero solo**:

```
MELORA_TEST_DB_NAME=melora_b_ci pytest tests/integration/test_lastfm_purge_data.py -q
→ 9 failed, 1 passed, en 12,64 s
```

**Nueve rojas en doce segundos**, y la causa no era del entorno sino de diseño: `security_journal_directory()`
resuelve a `/data/instance` —la ruta **del contenedor**—, y `purge_instance_lastfm_data` la resolvía **dentro de sí
misma**, sin poder inyectarla. Antes no se notaba porque borrar el marcador **tolera** el fallo. El patrón correcto
ya estaba en el repositorio: `restore()` recibe `instance_directory: Path | None = None`.

**La regla que sale de aquí, y vale para cualquier pieza:** cuando un cambio hace que una función empiece a tocar
el **sistema de ficheros, el reloj o la red**, hay que lanzar los ficheros de integración que la llaman
**directamente** antes de la batería completa. Se encuentran con un `grep` del nombre de la función, cuestan
segundos, y encuentran justo la clase de rotura que de otro modo aparece **dos horas y dieciséis minutos después**
— que es cuando ya no se sabe cuál de los cambios del día la causó.

Corolario: **una dependencia que la función resuelve por dentro no es inyectable, y eso no es un problema de
pruebas: es un problema de diseño** que las pruebas sólo delatan.

### El orden «borrar el aviso y después escribir la marca» es deliberado

El purgado hace: confirmar → vaciar el diario → **borrar el marcador de pendiente** → **escribir la marca de
agua**. Si la marca falla, el marcador ya está borrado, y eso deja un residuo: una restauración futura de una copia
anterior a este purgado podría no avisar. El comando sale con **código distinto de 0** diciéndolo, y volver a
ejecutarlo es idempotente.

**El orden inverso parece más seguro y no lo es.** Escribir la marca antes de borrar el aviso dejaría, cuando la
marca falla, un aviso de «purgado pendiente» que ya es **falso** — y ese aviso ordena un comando **destructivo de
instancia**. Entre un residuo que puede callar un aviso y un residuo que puede provocar un borrado de los datos de
todos los usuarios, se elige el primero: es exactamente la asimetría que enseñó el bloqueo de esta misma pieza.

Lo que no se puede evitar sin una transacción que abarque base y sistema de ficheros: si el proceso **muere** entre
el commit y la escritura de la marca, no hay código de salida que nadie lea. Queda dicho como residuo conocido.

**Queda abierto a propósito, y es trabajo de P7:** nadie **lee** el marcador. Lo escribe la restauración y lo borra
el purgado, y no lo asoma el arranque, ni `/healthz`, ni la API de administración. Hasta que P7 lo asome, el aviso
«que dura hasta que se actúa» sólo existe para quien liste el volumen de instancia a mano, porque el
`logger.warning` del momento no sobrevive a un reinicio. Anotado también en `m25-p7-plan.md` §5.

## 86. P6: un borrado obligado por los términos del proveedor que una restauración deshacía en silencio (2026-11-23)

Las dos puertas de P6 dieron **BLOQUEO** (revisión) y **APROBADO** (auditoría), y entre las dos salieron tres cosas
que valen más que el esquema que la pieza añade.

### 1. El hueco más serio no era de privacidad, era de cumplimiento

La revisión lo marcó como **MEDIA «no verificado a fondo»**. Al medirlo, una de sus dos mitades resultó ser lo más
grave del día: **`melora lastfm purge-data` no es una utilidad.** Su propio docstring dice que es *«la copia de
datos de la que habla la ToS 9.3»*, que alcanza a **todos** los usuarios, y que borra `lastfm_link` con su `sk`, el
pendiente, la cola y los envíos de «me gusta» y la bandeja de scrobbles, **«como `unlink`»**.

No dejaba **ninguna** línea en el diario. Así que ejecutar ese purgado y restaurar después una copia anterior
**devolvía todos los vínculos con sus secretos, y nada los volvía a quitar**: una restauración deshacía en silencio
un borrado **obligado por los términos del proveedor**. Eso no es comodidad del usuario, es cumplimiento.

**Y una distinción que el encargo no hacía y el agente sí:** el conjunto que la purga usa para **avisar** incluye a
quien sólo tenía un **token pendiente**, mientras la línea del diario debe ir **sólo** por quien tenía vínculo. Se
separan con un `DELETE ... RETURNING`, y la mutación que lo demuestra es la que registra tres líneas donde debían
ser dos.

### 2. Registrar el «revincular» como desvincular habría sido activamente incorrecto

Hay un tercer camino que borra el vínculo: el que descarta el viejo al **revincular** con otra cuenta. Parecía el
mismo hueco, y **no lo es**, por un argumento que no vi hasta que el agente lo dijo: si se registrara como
`external_account_unlinked` y luego se restaurara una copia anterior, **la reconciliación borraría también el
vínculo nuevo que el usuario creó a propósito**. O sea que no sería incompleto: sería **peor que no registrarlo**.

**Decisión: no se registra**, porque es un **reemplazo** y no una eliminación. Queda el residuo de que una
restauración anterior al reemplazo devuelve el `sk` de la cuenta antigua; si algún día se cierra, es con un tipo
**distinto** (`external_account_replaced`), no con éste. Revisable al cerrar **P9**.

### 3. El segundo escritor que un docstring prometía, y que era media propiedad de seguridad

La auditoría lo trajo **sin severidad**, como nota informativa, y era lo más importante de su informe: el docstring
de la migración 0087 anunciaba un segundo escritor de `credential_state` **que no existía**. No era un comentario
mentiroso más:

Una base restaurada trae **hashes antiguos**, así que **la contraseña vieja de quien la cambió después de la copia
vuelve a funcionar**. El diario registra `credential_changed` pero su payload **no lleva el hash** y **no debe
llevarlo** (D-88), así que reaplicar no puede restaurar el hash nuevo. Lo único seguro es **marcar** a esos
usuarios. Sin eso, una restauración **reabría credenciales ya sustituidas** y el inicio de sesión decía `ok`.

**Y la marca sólo vale si es fiable**, que es lo que convirtió una BAJA de la auditoría en trabajo: se podía
«cambiar» la contraseña **por la misma** y la marca se limpiaba sin que nada cambiara. Ahora se rechaza. En el
**canje** del restablecimiento **no** se rechaza, y el motivo es bueno: ese endpoint devuelve el mismo error para
todo fallo, así que un rechazo distinguible **filtraría** a quien sólo tiene un código y gastaría un intento — y
además el canje **excluye al Owner como objetivo**, que es justo la señal que esto protege.

### Cerrado por medición, no por argumento

La auditoría preguntó si un **token pendiente** restaurado y caducado podía usarse. Medido: **las cinco** consultas
que lo consumen filtran por `expires_at > now()`. No hay camino. Una pregunta concreta con respuesta medible no se
discute: se mide.

### Y una aserción vacua mía, encontrada por un agente

Al añadir la clave nueva al diccionario exacto del resumen de auditoría le puse valor **0** — y con 0 la aserción
pasa **igual si el recuento viaja que si no**. Convertí en vacua la guarda que estaba cerrando. Ahora los diez
recuentos son valores **distintos**, así que cada uno sólo cuadra si llega el suyo. Es el mismo defecto que llevo
el día señalando en otros (pruebas que afirman el texto del SQL, dobles cuyo `verify` devuelve `True` siempre), y
la forma de equivocarse es siempre la misma: **un valor esperado que coincide con el valor por omisión no
distingue nada.**

## 85. Empaqueté un cambio de integridad dentro de un commit ajeno, y lo encontró una puerta leyendo (2026-11-23)

Error de proceso mío, señalado por la revisión de P6 como hallazgo **MEDIA**, y tiene razón en los dos sentidos.

**Qué hice.** El arreglo del tope del arranque es de **P5**: por encima de `MAX_ATTESTED_WINDOW_LINES` el arranque
ya **no contrasta** el diario con el espejo, sólo lo registra y arranca. Lo metí en el commit de **P6**, que va de
otra cosa, y **no lo mencioné en el mensaje**.

**Por qué importa, y no es formalismo.** La regla del repositorio exige que las dos puertas revisen **el árbol que
se entrega**, y el mecanismo que lo hace posible es que cada cambio esté **dicho**. Un cambio que nadie anuncia es
un cambio que nadie revisa: el revisor tuvo que **descubrirlo leyendo**, y lo reportó como «fuera de alcance y no
anunciado». Si hubiera estado en su propio commit, con su motivo, habría llegado a la puerta como lo que es.

**La decisión en sí se mantiene, y aquí queda su motivo para que no haya que volver a deducirlo.** La revisión la
describe como un debilitamiento de una comprobación de integridad, y lo es. Se eligió a sabiendas porque la
alternativa era peor, y eso se midió el día anterior: negarse era un **callejón determinista** —mismo diario,
vence en cada arranque— con un mensaje que mandaba a reintentar algo que no iba a cambiar, y es exactamente el
«fallando cerrada sin salida» que el docstring de ese módulo dice querer evitar mientras **P9** no exista. Las dos
puertas coincidieron entonces en que el callejón era peor.

**Lo que acota el riesgo, dicho con su alcance:** el tope son 50 000 líneas de eventos de seguridad —años de uso—,
el arranque **no firma nada** (quien firma es el vaciado, y ése sí conserva el tope y se niega a avanzar), y
alcanzar ese estado exige además corromper el checkpoint, que vive en otro volumen. **Revisable al cerrar P9**, con
la orden de recuperación ya disponible.

**La lección, que es sobre mí y no sobre el código:** un cambio que toca integridad **va en su propio commit**,
aunque sea de tres líneas y aunque el árbol esté lleno de trabajo de otra pieza. Lo contrario convierte el gate en
una ceremonia: revisa lo que el mensaje cuenta, no lo que el diff trae.

## 84. P5 cerrada: lo que queda abierto, y la BAJA que corrigió mi propio juicio (2026-11-22)

**Las dos puertas dieron APROBADO** en la quinta y la sexta lectura de la pieza, y la auditoría lo dijo con las
palabras que pedí: *no encuentra ningún estado desde el que se firme algo que el espejo contradiga.* Las dos
construyeron **por separado** la tabla de las cinco comprobaciones cruzada con los tres puntos de firma, y las dos
tablas coinciden.

### La BAJA que importa, porque corrige un juicio mío

Acepté como residuo que el arranque no lleve el tope de ventana que lleva el avance, razonando que «el tope existe
para no retener el cerrojo, y el arranque no tiene cerrojo que proteger, así que su único efecto es un vencimiento
que falla cerrado sin culpar al fichero». **Las dos puertas vieron lo que yo no:**

- el vencimiento es **determinista** —con el mismo diario ocurre en **cada** arranque—;
- el mensaje manda a «comprobar que la base responde y volver a arrancar», o sea a **reintentar algo que no va a
  cambiar**;
- y el escenario es **exactamente** el «fallando cerrada sin salida» que el docstring de ese módulo dice querer
  evitar mientras no exista P9.

O sea que es la **misma categoría que rechacé dos veces el mismo día** —me negué a fallar cerrado ante un
checkpoint ausente precisamente por esto— y la acepté sin reconocerla porque venía disfrazada de residuo menor.
**La lección: un residuo que acepto con un argumento de una línea merece el mismo escrutinio que un hallazgo.**

**Decisión:** se aplica el tope también en el arranque y, si se supera, **se registra el error y se arranca** — el
arranque **no firma**, así que no abre ningún hueco de firma. Entra con **P6**, cuya migración obliga a una batería
completa de todos modos, así que no se desperdicia ninguna medición. El umbral está muy por encima de 50 000
líneas y la instancia del owner tiene **45**, así que no puede alcanzarle entre medias.

### Lo demás que queda abierto de P5, todo BAJA

- **Dos comentarios que prometen de más** (van **quince** en el milestone): el que dice que el contraste de
  `(0, cola]` «sustituye» a la comprobación anterior —la sustituye **en parte**: las líneas sin fila las cubre la
  compuerta de restauración, no este contraste— y el que atribuye al límite de cliente la acotación del cerrojo,
  cuando bajo el cerrojo también se lee el fichero y se firma, acotado por el tope **por línea**.
- **Una consulta vacía inocua** en la lectura del techo, que pide filas de un rango `(0, 0]`.
- **Retención del cerrojo durante la limpieza de la conexión** tras vencer el límite: el `__aexit__` del motor
  contra un servidor colgado no lo cubre ningún límite. Hipótesis sin medir, anterior a esta pieza; se mediría
  deteniendo PostgreSQL con `SIGSTOP` bajo un vaciado.
- **La mitad de «línea nueva sin fila»** y **la carrera estrecha de la fila pendiente**, las dos abiertas **por
  decisión** (ADR-0044 decisión 8) y revisables al cerrar **P9**.

### Nota de despliegue, contestada por una medición previa

Una instancia con diario y **sin** checkpoint contrastaría el diario **entero** en su primer arranque con este
código. **Medido el mismo día en la instancia del owner:** tiene checkpoint en la generación 45 y coincide con el
fichero, así que no le aplica.

## 83. El mismo defecto tres veces en una pieza: la comprobación existe en el arranque y no donde se firma (2026-11-22)

P5 ha pasado por **cuatro** rondas de las dos puertas, con **BLOQUEO** en tres de ellas. Y los tres bloqueos tienen
**la misma forma**, que no vi hasta el tercero:

| ronda | la comprobación existía… | …y faltaba en |
|---|---|---|
| 2ª | el arranque contrasta la ventana contra las filas | el **avance del checkpoint**: el vaciado la firmaba en 60 s |
| 3ª | la copia contrasta el diario entero sin checkpoint | **inalcanzable**: el vaciado recreaba el checkpoint antes |
| 4ª | el arranque rechaza que el espejo vaya por delante del fichero | el **avance** y la **copia**: firman un diario truncado |

**La lección, y es la que vale para el resto del milestone:** en este subsistema hay **tres puntos donde se
produce una firma** —el avance del checkpoint, la exportación de la copia y la validación del arranque— y **toda
comprobación tiene que existir en los tres**. Una comprobación que vive sólo en el arranque no protege nada
mientras el proceso siga vivo, porque **el que firma es el vaciado**, cada 60 segundos.

Y el patrón se repitió **a pesar de** que la segunda ronda lo arregló con una función compartida: la función era
compartida, pero **la lista de comprobaciones no**. El arranque hacía tres cosas y el avance una.

**Lo que esto sugiere para la próxima pieza parecida:** no basta con extraer la comprobación a una función; hay que
poder **enumerar** qué se comprueba en cada punto de firma y que esa enumeración sea la misma. Mientras sea una
lista implícita repartida en tres funciones, seguirá divergiendo — y divergió tres veces.

### El defecto de la cuarta ronda, para que no se pierda

Se puede **truncar el diario por debajo de lo que el espejo ya dio por anexado**, y entonces:

- el vaciado **no se queja**: la guarda sólo rechaza el fichero **por delante** del contador;
- la ventana se contrasta hasta la cola **del fichero**, así que las filas de más arriba **no se consultan**;
- el checkpoint firma la cola truncada y la copia exporta y firma hasta ahí;
- **y el diario deja de anexar en silencio** —la pendiente siguiente no es contigua y se corta sin error ni
  registro— hasta que alguien reinicie.

O sea: borrado de pruebas con checkpoint y MAC de copia válidos, **más** una parada silenciosa del propio diario.
La comprobación que lo detecta es la que P5 añadió en su segunda pieza (el máximo anexado del espejo contra la cola
del fichero), y estaba **sólo en el arranque**.

### Dos cosas más de la misma ronda

- **TOCTOU en mi propio código nuevo:** el checkpoint se lee **dos veces** —una para decidir la ventana y otra
  dentro de la escritura— con hasta 5 s de consulta por medio. Si cambia entre las dos, se firma sin comparar.
  No es explotable dentro de H7 (quien escribe en el llavero ya tiene la clave), pero es gratis cerrarlo pasando
  la primera lectura a la escritura.
- **Un mensaje que manda al operador a reponer un fichero que está bien:** un vencimiento de la consulta a la base
  sale por la misma rama que «el diario no se puede leer», cuyo remedio es «reponga el fichero». Hay que distinguir
  el vencimiento de base de datos.

## 82. Pedirle a la auditoría que ataque el argumento encontró una escalada de propiedad que el ADR ya había decidido cerrar (2026-11-22)

Sexta pasada. Revisión **APROBADO** con nueve hallazgos bajos; auditoría **APROBADO con una condición**. Y la
auditoría, a la que el encargo le pedía explícitamente *atacar* el razonamiento de la decisión 8 en vez de
revisarlo, encontró **una escalada de propiedad**. Lo que sigue está todo verificado por el orquestador, porque
dos de las cosas que trajo cambian de forma al comprobarlas.

### 1. El discriminador que yo había descartado sí existe, para la mitad que importa

Mi decisión 8 decía que no hay forma de detectar una cola por encima de la generación firmada sin un falso
positivo sin salida. **Era falso para una de las dos mitades**, y hay que separarlas:

- **Línea de (G, cola] que TIENE fila en el espejo y se REESCRIBE: se cierra sin falso positivo.** El
  discriminador no es por generaciones sino **por filas**: se reconstruye la línea desde su fila
  (`_build_pending_line`, que ya usa `_require_row_is_in_file`) y se compara. Una base restaurada **no tiene** esas
  filas, así que no se comparan y no salta. Y las filas **nunca se borran** (medido: ningún `DELETE FROM
  security_journal_entry` en `src`).
- **Línea NUEVA por encima de G, sin fila: sigue sin cerrarse**, y ahí mi razonamiento se mantiene entero, porque
  es indistinguible de lo que una restauración legítima deja por encima de su contador.

**Y la ventana no es rara, que era el otro error de mi argumento.** Medido: `owner_break_glass.py` y
`user_deletion.py` llaman a `flush(...)` **sin callback**, o sea que anexan líneas **sin** actualizar el
checkpoint. El ataque concreto: se reescribe la línea del break-glass para que el `owner_transferred` apunte al
digest del atacante; el arranque la ve `CORRECT` porque G no cambió; el vaciado la firma; y una restauración
posterior **reaplica el traspaso**. Eso es escalada, no denegación de servicio.

**Lo que más enseña:** al ir a corregir el ADR encontré que **§7.8 ya prescribía exactamente ese discriminador**
(«por detrás se tolera si el tramo que falta verifica contra filas del espejo»). No era una idea nueva de la
auditoría: era una decisión del propio ADR que la implementación cumplió **más débil**, comparando sólo el sha de
una línea. O sea que el defecto no fue de diseño, fue de **fidelidad al diseño**, y lo encontró un tercero.

### 2. Lo que la auditoría llamó confusión de dominio es deliberado, y el arreglo es otro

Encontró que `export.py:76` firma la exportación con `checkpoint_mac`, **los mismos bytes** que un checkpoint para
los mismos campos, y lo reportó como confusión de dominio con remedio «añadir un `purpose` al MAC».

**Verificado, y la premisa es cierta pero la conclusión no:** §7.8 del ADR dice que ese MAC **hace de checkpoint**
cuando no hay otro, y **sin esa regla el escenario 3 —máquina limpia, sólo copia y llavero— no tendría salida**.
Separar los dominios **rompería una salida diseñada**.

**El defecto real, que sí lo es:** la copia de seguridad **exporta y firma un diario que la guarda del checkpoint
acaba de rechazar**, porque la negativa sólo se registra y el vaciado no la propaga. Así el fichero que el operador
usaría para «reponer el fichero del volumen de instancia» queda envenenado **dentro de la propia copia**, y por
§7.8 ese MAC puede arrancar una máquina limpia con la falsificación. El arreglo es **negarse a exportarlo**.

### 3. Mi arreglo del blanqueo introdujo un cuelgue en caliente

La lectura nueva del sha de la línea G (`_read_line_number`) **no tiene tope**, acumula el búfer entero y corre
**dentro del bucle de eventos con el cerrojo puesto**. Una línea de cientos de megas sin salto por debajo de G
—que el atacante puede poner, porque esta función no parsea las líneas anteriores a G— cuelga **todo el `api`** con
el cerrojo cogido, con coste cuadrático. `_read_tail` sí tiene ventana; la mía no.

**La lección es sobre mí, no sobre el código:** arreglando un hallazgo ALTA abrí un vector de denegación de
servicio en caliente. Es la tercera vez en este milestone que mi arreglo de un defecto crea otro, y las tres las
encontró una puerta.

### 4. Y un error mío propagado a tres sitios por no medir la plataforma que afirmaba

Escribí «en Windows no hay bloqueo entre descriptores del mismo proceso» en un docstring, en un mensaje de commit
y en una memoria, **habiendo medido sólo Linux**. Medido ahora en las dos: **choca en las dos** (`BlockingIOError`
en Linux, `PermissionError` en Windows), y el repositorio **ya tenía una prueba** que lo fijaba y que corre aquí.

La conclusión práctica sí era correcta, pero por otro motivo, y el motivo verdadero es más estrecho y más útil:
`_read_journal_bytes` **se salta el cerrojo en Windows a propósito** —`msvcrt.locking` no tiene modo compartido—,
así que reutilizar `read_journal_fields` bajo el cerrojo exclusivo sale verde aquí y se cuelga en Linux. Con mi
frase, alguien concluiría que ninguna prueba de cerrojo vale en esta máquina; con la verdadera, sabe cuál no vale.

### Lo demás, por cerrar

- **`format.py:137` y `:187`** copian texto de la línea (`{kind!r}`, `{fields['v']!r}`) al mismo cauce saneado que
  el punto 5 de §81 acaba de cerrar. `!r` escapa los saltos, así que no hay inyección, pero sí volcado sin tope.
  Mismo criterio: nombrar sólo lo que pertenece al catálogo y del resto dar tipo o longitud.
- **Un docstring que dice que un módulo no valida cuando sí valida:** `reconciliation_reapply.py` afirma que los
  nombres «ya llegan validados… no este modulo», y `_catalogued` **sí** los valida con `Permission(name)`.
- **La negativa `TAIL_TRUNCATED` propone un remedio que puede no existir:** si el operador repuso el volumen
  `instance` desde un respaldo de disco, no hay fichero más nuevo que reponer, y la única salida real es borrar el
  checkpoint. El mensaje no lo dice y no hay orden que lo haga.
- **Hueco de prueba real:** una restauración (espejo por detrás del fichero) **con checkpoint usable** no la cubre
  nadie; la prueba que parecía cubrirla pasa una ruta de checkpoint que no existe, así que mide el caso «ausente».
- Un comentario falso en una prueba (`test_security_journal_startup.py`) y un mensaje que confunde una espera del
  cerrojo con una cadena inválida.

## 81. La auditoría encontró que el detector de P5 se blanquea a sí mismo cada 60 segundos (2026-11-22)

Quinta pasada de las dos puertas, sobre el cierre de P4 y la primera pieza de P5. Las dos dieron **APROBADO**, y
otra vez **convergieron solas** en un hallazgo —el del mensaje, abajo—. Pero lo que de verdad valió la pasada son
dos hallazgos de la auditoría que **habrían dejado P5 construyendo un detector inútil**, y los encontró porque el
encargo le pedía explícitamente *atacar mi argumento* en vez de revisarlo.

### 1. El vaciado periódico re-firma la cola falsificada (ALTA, previo a P5)

`write_checkpoint` sólo se niega a escribir si el checkpoint actual va **por delante** (`current[0] >
last_generation`). Si la generación es **la misma** y el sha es **distinto**, lo **sobrescribe** con un MAC válido
sobre la cola nueva.

El ataque: con `api` en marcha, se reescribe el contenido de generaciones que ya existen, se recalcula la cadena
—que no lleva clave— y se deja la misma última generación. `_require_tail_matches_mirror` pasa, porque la
generación no supera al espejo y el `instance_id` coincide. **En menos de un minuto el vaciado periódico firma la
falsificación**, y en el arranque siguiente el checkpoint es `USABLE` y el veredicto `CORRECT`.

O sea que el docstring del clasificador promete detectar «trunco por debajo de G y reescribo hasta más de G», y
eso **sólo vale si nadie ha escrito un checkpoint en medio** — y el propio proceso lo escribe cada 60 s. El
detector se desactiva solo.

### 2. La cola **por encima** de G pasa como `CORRECT`, y es justo donde se añade una línea forjada (MEDIA-ALTA)

Que el checkpoint vaya por detrás del fichero se acepta siempre como retraso legítimo. Pero con `api` parada, un
atacante con escritura en `instance` **añade** líneas encadenadas después de G: `owner_transferred`,
`role_changed`, `user_disabled`. El arranque no rechaza un fichero por delante del espejo —a propósito, es S2—, la
compuerta lanza la reconciliación, y **las líneas forjadas se reaplican**. El checkpoint tiene justo el dato que
delataría el ataque (sabe que lo autenticado acaba en G) y **no lo usa**.

**El discriminador que lo cierra, y por qué es exacto:** el retraso legítimo y la cola forjada se distinguen
mirando el espejo. El vaciado **siempre** confirma la fila del espejo antes de anexar la línea al fichero, así que
toda línea legítima tiene su generación ≤ el contador del espejo. Por tanto:

- retraso legítimo ⇒ el fichero va por delante del checkpoint **y el espejo también**;
- cola forjada con `api` parada ⇒ el fichero va por delante del checkpoint **y el espejo no**;
- restauración legítima ⇒ el checkpoint **no** se restaura (vive en otro volumen), así que coincide con el fichero.

Un quinto veredicto con la condición «fichero por delante de G **y** contador del espejo ≤ G» no tiene falso
positivo por esas tres ramas.

### 3. Mi argumento para tolerar un checkpoint ausente o inverificable era falso, y la decisión aun así se mantiene

Escribí —en un docstring y en un mensaje de commit— que «quien pueda plantar un checkpoint inverificable ya tiene
la clave maestra, así que negar el arranque no le quita nada». **Medido: es falso.** La clave puede venir de
`MELORA_SECRET_KEY` en línea o de un fichero montado en cualquier sitio (`keyring.py`, `_obtain_master_key`),
mientras el checkpoint va **siempre** a `/keyring` (`config.py`, `security_journal_checkpoint_directory`). En esas
configuraciones `/keyring` contiene **sólo el checkpoint**, y escribir ahí **no** exige la clave. La barrera real
es **el acceso de escritura a ese volumen**.

**Y sin embargo la decisión no cambia, por un motivo distinto del que yo había dado:** si se pierde el volumen del
llavero y la clave viene en línea, la instancia arrancaría perfectamente y sólo habría perdido el detector.
Negarle el arranque la dejaría **fallando cerrada sin salida**, porque la orden que reconstruiría el diario desde
el espejo es de **P9** y todavía no existe — que es exactamente el agujero que P9 viene a tapar. Así que: ausente o
inverificable se registra a nivel **`error`** con señal de salud, no niega el arranque, **y queda anotado que al
cerrar P9 hay que revisar esta decisión** con la orden de recuperación ya disponible.

La auditoría comprobó además una cosa que acota el riesgo: un atacante con escritura **sólo** en `instance` **no
puede** provocar un checkpoint inverificable, porque el vaciado exige que el `instance_id` del fichero coincida
con el del espejo y firma siempre con la versión de clave del llavero. Necesitaría escribir en la base. Y hoy no
le hace falta, porque los hallazgos 1 y 2 le dan `USABLE` + `CORRECT`.

### 4. La evidencia de un checkpoint inverificable se borra sola (BAJA)

Cualquier estado que no sea `USABLE` lo **reemplaza** el primer vaciado. Así que la huella de la manipulación
desaparece en menos de un minuto. Arreglo: registrar la razón **antes** del vaciado y **renombrar** el fichero
rechazado en vez de pisarlo.

### 5. El mensaje que volcaba texto del atacante: converge con la revisión, y el defecto era de mi encargo

Las dos puertas lo encontraron por separado. La validación nueva de `permissions_changed` nombraba el permiso
ofensor con `', '.join(offending)`, y `offending` son cadenas **sacadas de la línea del diario**: un seudónimo, un
digest en hex, megas de texto, o saltos de línea que **inyectan entradas falsas en el registro**. Y ese error está
en `_SANITIZED_ERRORS`, que se relanza tal cual **con la promesa de que va sin `user_id`, sin digest y sin
seudónimo**.

**El defecto es de especificación, y la especificación la escribí yo:** dije que se podía nombrar el permiso
«porque es un identificador del catálogo». Para un permiso real pero no retirable es cierto; **para un nombre
desconocido es falso**, porque no es del catálogo: es texto del atacante. Y la revisión encontró además que el
mismo cambio **quitó la aserción que lo vigilaba**.

### Lo que se cerró de esta pasada, y la trampa de plataforma que casi se cuela

Los puntos **1** (el blanqueo), **3** (el argumento falso), **4** (la evidencia que se borra) y **5** (el volcado)
quedan cerrados. El punto **2** no se implementa: ver abajo.

**Y una medición que conviene no perder, porque es del entorno y volverá a importar.** El arreglo del punto 1
necesita el sha de una línea **dentro del callback del vaciado**, que corre con el cerrojo exclusivo puesto. La vía
evidente —reutilizar `read_journal_fields`— **abre un segundo descriptor y pide su propio cerrojo**. Medido dentro
del contenedor, sobre un fichero temporal:

| comprobación | Linux |
|---|---|
| leer por el **mismo** descriptor que tiene el cerrojo exclusivo | **funciona** |
| segundo descriptor **del mismo proceso** pidiendo cerrojo compartido | **choca**, `BlockingIOError` |
| anexar tras mover el desplazamiento, con el fichero en `O_APPEND` | funciona |

O sea que esa vía **habría salido verde en toda la batería de esta máquina** —Windows no bloquea entre descriptores
del mismo proceso— **y se habría colgado hasta el límite de tiempo dentro del contenedor**. Es la clase de defecto
que las pruebas locales no pueden ver, así que la trampa fue dicha en el encargo por delante y la comprobación en
Linux la hizo el orquestador, que es quien puede.

**Y el punto 2 queda decidido como NO implementar, con su motivo.** El discriminador que parecía cerrarlo —«fichero
por delante de la generación firmada **y** el espejo no la supera»— tiene un **falso positivo sin salida**: base
restaurada de una copia antigua **con el checkpoint legítimamente atrasado** (fichero en 100, checkpoint en 98,
espejo restaurado a 50). Salta, y salta en la **fase 1**, o sea que **tapa la compuerta de restauración** — que es
exactamente lo que el docstring de S4 prohíbe con un «no volver a meter ese rechazo». Y no tiene arreglo desde
dentro: el único que pone el checkpoint al día es el vaciado, que corre **después**.

La magnitud correcta, por si se retoma, es `última_del_fichero > max(generación_firmada, contador_del_espejo)`:
las líneas que **no autentica nadie**. Eso cierra el falso negativo, pero el solape «retraso + restauración» sigue
saltando. Así que la decisión real es un intercambio —bloquear una restauración legítima, o reaplicar líneas sin
autenticar— y eso **se decide en el ADR**, no en un encargo. Si se implementa, el sitio probablemente no es el
arranque sino donde ya se trata S2 (la compuerta o la reconciliación), que tienen `failed_step` y auditoría en vez
de una negativa muda.

**Pendiente menor, anotado para no perderlo:** con el checkpoint una generación por detrás —que es el estado normal
justo después de anexar— la lectura del sha recorre el fichero **desde el principio** hasta esa línea, en cada
vaciado. Con el diario del owner (19 KB, 45 líneas) no significa nada; con un diario grande es un recorrido por
minuto. Se arregla recordando el sha anterior en memoria, y no corre prisa.

La lección, que no es sobre el saneado: **una excepción en un encargo se aplica al caso que yo tenía en la cabeza,
no al que el código acepta.** Si digo «puedes nombrarlo porque es del catálogo», tengo que comprobar yo que *todo*
lo que llega por ahí es del catálogo. No lo era.

## 80. La cuarta pasada: el arreglo correcto estaba una capa más abajo de donde las dos puertas miraban (2026-11-22)

Cuarta pasada de revisión y auditoría sobre P4, esta vez sobre un diff de cuatro ficheros. Las dos dieron
**APROBADO**, y las dos encontraron **por separado** el mismo hallazgo de severidad media, que es la **tercera vez
en el milestone** que convergen solas.

**El hallazgo.** El invariante final del paso 4b juzgaba sólo `OWNER_ONLY_PERMISSIONS`, que son dos permisos. Un
diario forjado que retirara al único Owner `users.manage`, `users.read`, `users.delete`, `invitations.manage`,
`audit.read` o `server.settings.manage` **se aplicaba y se aceptaba en silencio**: Owner activo, con su rol, y sin
administración utilizable. Irrecuperable salvo `melora break-glass`, porque `permissions.py` impide actuar sobre uno
mismo y que un no-Owner actúe sobre el Owner.

**El arreglo no va en el invariante, y ahí está lo que esta pasada enseña.** Las dos puertas describieron el
defecto como una propiedad del **estado final** —«al Owner le faltan permisos»— porque es donde lo encontraron. Pero
es una propiedad de la **línea del diario**, y se demuestra midiendo quién puede escribirla:

- `REVOCABLE_PERMISSIONS` es `{downloads.request}` y nada más (`identity/permissions.py:271`).
- `check_permission_changes` rechaza con `REASON_PERMISSION_NOT_REVOCABLE` cualquier conjunto que no sea subconjunto
  de ése, y juzga **todos** los permisos que cambian, retirados **y** devueltos (`:397-399`).
- El **único** escritor de líneas `permissions_changed` en el diario es `identity/user_access_change.py`, que llama a
  esa validación en la línea 234 y anexa la línea del diario en la 267.

De donde se sigue: **una línea `permissions_changed` que cambie cualquier otro permiso, a cualquier usuario, no la
pudo escribir Melora.** Es forjada o corrupta, y el fallo cerrado **no puede dar falso positivo** — el mismo
argumento de intersección vacía que ya había cerrado la tercera mitad del invariante, aplicado una capa más abajo y
alcanzando mucho más.

**Y por eso cierra un segundo caso que ninguna de las dos formulaciones alcanzaba.** La auditoría lo encontró
después, como hallazgo aparte: una retirada forjada de `owner.transfer` a un **Admin** pasaba el invariante final
—porque juzga a quien es Owner **al terminar el paso**, y ese Admin no lo es— y lo estropeaba **más tarde**, cuando
un traspaso legítimo lo ascendía a Owner sin la capacidad de traspasar. Veneno latente. Una comprobación por línea
lo cierra sin saber nada del estado final; una comprobación sobre el Owner resultante, por construcción, no puede.

**Lo que no se borra aunque parezca redundante.** Con la validación puesta, la tercera mitad del invariante deja de
ser alcanzable *desde una línea del diario*. No es código muerto: también cubre una fila `granted = false`
**heredada de la copia restaurada**, que no viene de ninguna línea y que una validación por línea no puede ver.

**Lección de método.** Una puerta encuentra el defecto donde lo ve, y lo ve donde estaba mirando. Las dos miraban el
invariante final porque era lo que el diff cambiaba, y las dos propusieron arreglarlo ahí. El remedio es decisión
del orquestador, y esta vez consistió en **bajar una capa** y preguntar quién puede escribir esa línea. La pregunta
que lo resolvió no era «¿qué estado es inaceptable?» sino «¿qué entrada es imposible?».

### Lo que queda abierto de esta pasada

- **`exclusive_revocations` no se expone en ningún sitio**: se calcula, se usa como compuerta de un `if` y no viaja
  en `ReapplyResult`, ni al `logger.info`, ni a la auditoría del paso 8. Con la validación nueva deja de ser
  alcanzable desde el diario, así que el hueco de detección se estrecha mucho, pero el caso de la fila heredada
  seguiría pasando sin señal para el operador.
- **La frontera `>` de la ventana no puede empatar hoy** porque `format.py:216-217` exige generaciones consecutivas
  al validar la cadena. La auditoría lo midió y dejó dicho el condicional que importa: **si alguna vez se reaplicara
  sin verificar la cadena antes**, dos líneas en la misma generación serían explotables por el lado equivocado de la
  comparación. Es una dependencia entre dos módulos que hoy nadie declara.

## 79. Las dos puertas convergieron solas en el mismo defecto, y los arreglos propuestos eran distintos (2026-11-22)

Tercera pasada de las dos puertas sobre P4. Las dos dieron **BLOCK** y las dos encontraron **el mismo** hallazgo
**por separado**, trazando a mano el mismo bucle: la propiedad se **escribe** en la posición del **primer**
traspaso mientras la ventana de protección se ancla al **último**, así que toda entrada entre ambos se aplica
sobre un usuario que el código ya hizo Owner.

**La convergencia independiente es la señal más fuerte de este montaje.** Un hallazgo que dos lecturas separadas
alcanzan por su cuenta no es una interpretación: es el código.

**Y sin embargo propusieron arreglos distintos**, lo que obligó a decidir:

- La **auditoría**: aplicar el traspaso en la posición del **último**.
- La **revisión**: anclar la ventana al **primero** y dejar la escritura donde está.

Elegí el de la auditoría, y el criterio fue la **fidelidad al diario**: con el de la revisión, un
`permissions_changed` sobre el futuro Owner entre los dos saltos quedaría **omitido** en vez de aplicado, y un
`user_disabled` legítimo anterior a la promoción también. Aplicar el traspaso donde está el último salto respeta el
orden de generación de punta a punta: todo lo anterior se aplica sobre el futuro Owner **como no-Owner**, que es lo
que el diario dice en ese momento. La revisión misma admitió que ese arreglo «también cuadra».

**Lección sobre los encargos:** dos puertas que coinciden en el defecto pueden discrepar en el remedio, y el
remedio es decisión del orquestador. Pedirles el hallazgo y el razonamiento —no el parche— es lo que deja esa
decisión donde debe estar.

### Lo que quedó abierto de esa pasada, y en qué acabó

> Reescrito el 2026-11-22 después de la **cuarta** pasada. La versión anterior de este bloque se escribió en
> `78bf2e93` y los dos commits siguientes del mismo diff la dejaron **falsa en dos de sus tres puntos** sin que
> nadie la tocara. Las dos puertas lo detectaron por separado. Queda como ejemplo del defecto que más veces se ha
> repetido en M25: **un documento de estado que no se actualiza en el mismo commit que el código miente con
> confianza**, y es el mismo mecanismo que los comentarios que mentían.

- **La asimetría de los permisos del Owner: cerrada**, y no donde se esperaba. Ver §80: la mitad peor
  (`OWNER_ONLY_PERMISSIONS`) se cerró en el invariante final en `d74dac8f`, y el resto del catálogo —`users.manage`
  entre ellos, que era justo el ejemplo de este punto— se cerró **en el plan del diario**, que es un sitio mejor.
- **El lado `>` de la frontera de la ventana: fijado** por
  `test_frontera_de_la_ventana_una_entrada_en_la_generacion_inmediatamente_posterior_al_traspaso_se_omite`.
  Con un matiz honesto: esa prueba **no discrimina este cambio** (con un solo traspaso, el primero y el último
  coinciden, así que pasa también con el código anterior). Es un pin del lado `>`, no una regresión cubierta.
- **La prueba de la ventana que pasaba sólo por la excepción de «activar nunca se omite»** se **renombró** a lo
  que de verdad discrimina, sin hacerla discriminar más. Decisión consciente: un nombre que promete menos es mejor
  que un nombre que promete lo que la prueba no mira.
- **Los comentarios.** Van **once** en el milestone y sigue siendo el defecto más recurrente de P4. Los reescritos
  en este diff sí describen el código: las dos puertas los verificaron contra su fuente uno por uno. La lista con
  líneas de los cinco últimos **no se guardó en el repositorio**, sólo la referencia a ella — que es, otra vez, el
  mismo defecto en miniatura.

## 78. Seis runners del worker no miran la compuerta de restauración (2026-11-22)

Medido al implementar la defensa de ADR-0010 §3.3.2 punto 4. La compuerta está ahora **en la reclamación de jobs**
(migración 0086, dentro de `melora_claim_jobs`), pero los demás runners del worker **no consultan
`restore_reconciliation` en absoluto**: purgas por retención, outbox de scrobbles, readiness, reconciliación de
medios, MusicBrainz y el actualizador de yt-dlp.

Para ellos la única defensa es la compuerta del **arranque**. Una restauración iniciada con el worker **ya en
marcha** los dejaría operando sobre datos a medio reconciliar hasta el siguiente arranque.

**Por qué se acepta hoy:** ADR-0010 dice que restaurar con procesos en marcha **no está soportado**, y lo que esa
sección promete es sólo que el sistema *falle cerrado* si ocurre. En `api` eso ya se cumple del todo con el
vigilante `LISTEN` (§3.3.1), que **termina el proceso**; en el worker se cumple a medias.

**Lo que lo cerraría:** una comprobación compartida en el punto donde el worker decide ejecutar un turno de
cualquier runner, no seis comprobaciones repetidas. Es una pieza propia y no cabía en P4 sin inventarle el diseño.
Y hay una forma más barata que vale la pena evaluar antes: el worker ya recibe el `NOTIFY` del canal de la 0085 si
se suscribe, igual que `api`, así que podría parar el proceso entero en vez de filtrar runner por runner.

## 77. Las dos puertas adelantadas: **BLOCK** las dos, y lo que enseñan (2026-11-22)

Novedad de método: esta vez revisión y auditoría se lanzaron **sobre lo ya comitado** (`f3a75878..HEAD`) **mientras
se seguía escribiendo**, en paralelo con tres agentes de código. Sale más barato que una pasada enorme al final y
encuentra los defectos antes. Las dos dieron **BLOCK**, y las dos tenían razón.

### Lo que bloqueaba, y lo que tiene en común

**H-A (auditoría) — el «Owner protegido» no estaba protegido de que lo desactivaran.** La guarda estaba sólo en la
rama de `SetRole`; un `user_disabled` sobre el Owner protegido **se aplicaba**. Resultado: `role='owner'` y
`status='disabled'`, único Owner (lo garantiza el índice), **no puede autenticarse**, y nadie más puede tocar un
objetivo Owner. Denegación de administración permanente, con el cristal roto como única salida. Al arreglarlo
apareció **una tercera vía** que la auditoría no había visto: también se le **retiraban los permisos**.

**ALTA-1 (revisión) — un traspaso inaplicable con el Owner de la copia borrado deja la reconciliación en bucle.**
Copia con X como único Owner; después se da de alta a Y, X traspasa a Y y X se borra; se restaura. Y no existe, X
sí y es resucitado ⇒ nada degrada a X ⇒ el paso 5 lo purga y choca con `LAST_OWNER` (`ME008`) **en cada arranque**.

**H-B (auditoría) — la cadena de traspasos no se validaba.** Con el efecto neto, un diario con `A→B` y luego `C→D`
(C nunca fue Owner) producía **D como Owner sin una queja**; antes fallaba cerrado por el índice único. Y el
saliente dejaba de usarse, así que una línea forjada bastaba con un `to_digest`.

**Lo que los tres tienen en común, y es la lección:** son **consecuencias de mis dos rediseños del mismo día**
—atomicidad y efecto neto—, no defectos heredados. Un rediseño que arregla un fallo permanente puede crear otro
por un camino vecino, y **la única forma de verlo fue escribir el escenario intersección**. Los casos sueltos
estaban cubiertos; lo que rompía era la **conjunción** de dos de ellos.

### Lo que enseñó sobre las pruebas

- **Una prueba verde tapaba H-A, con el aviso delante.** `…user_disabled_del_saliente_arranca` afirmaba
  `[0] == "owner"`, o sea **sólo el rol**, nunca el `status`. El agente que la escribió **me avisó** («sospecho que
  deja una instancia con Owner deshabilitado, pero eso no lo he medido») y no actué. El aviso de un agente sobre
  algo que no midió es un hallazgo a medias: hay que terminarlo, no archivarlo.
- **La revisión identificó una mutación que quedaría verde:** `skipped_protected_owner` aparecía en las pruebas
  **una sola vez y con valor 0**, así que borrar su término de la suma no rompía nada (MEDIA-5).
- **Una prueba con nombre imposible** (MEDIA-4): afirmaba omitir un traspaso por versión de clave ausente, pero la
  guarda global del mismo diff hace que eso **falle cerrado antes**; era un duplicado de «el destino no existe».

### Mi medición de los roles literales, corregida a la tercera

Lo he dicho mal **tres veces**. Medido bien, contando las formas **sin comillas** y separando código de prosa: de
**86** migraciones, **59** resuelven el rol configurado y **6 ejecutan un literal** — 0067, 0068, 0069, 0076, 0077
y **0084, que es mía de esta ronda**. La 0082 sólo lo nombra en prosa.

De las seis, **sólo una era peligrosa**: la **0077** concede `SELECT, UPDATE` al literal y su pareja de revocación
es la **0082**, que revoca al **configurado** — el par asimétrico. Las otras cuatro tienen `GRANT` y `REVOKE`
emparejados dentro de la misma migración, así que son autoconsistentes y un literal inexistente las hace reventar,
que es fallo cerrado. **Quedan como deuda, no como defecto.**

La lección de método: un `grep` de `"melora_app"` **entre comillas** no ve `TO melora_app`, y por eso mis tres
recuentos fueron mal. Contar requiere incluir las dos formas y excluir la prosa de los docstrings.

### Abierto, con decisión

- **BAJA-9:** el paso 8 escribe el espejo **sin** `assert_claim_held`, a diferencia de los demás. Preexistente,
  pero el commit `c77fc551` fija por escrito la invariante contraria. **Se arregla.**
- **BAJA-11:** la limpieza del escenario e2e puede dejar `melora_ci` **sin Owner** si un borrado intermedio falla.
  **Se arregla.**
- **H-D:** el lease estricto puede abortar un arranque si el proceso se congela más de 60 s sin que nadie retome.
  **Aceptado:** es transitorio, se recupera al reiniciar el contenedor, y la alternativa es dejar que un reclamante
  sin garantía de exclusión siga escribiendo.
- **MEDIA-3 (revisión):** «queda un Owner» **no** implica «queda un Owner usable», porque el recuento ignora
  `status`. Queda dicho aquí; el arreglo de H-A cierra el camino que lo provocaba.
- **El invariante que ninguna prueba fija:** «gana el último destino de la cadena». En la única prueba de cadena,
  el último aplicable es también el único, así que primero y último **coinciden**. Lo nombró la revisión y es justo
  el tipo de verde que no prueba lo que parece.

## 76. Las revocaciones de la contención son no-ops en el camino de Melora (2026-11-21)

Medido hoy al comprobar el hallazgo H4, y **cambia lo que esas tres líneas significan**.

La contención (fase A, paso 4 de ADR-0004 §8.4) revoca **globalmente** sesiones, refresh tokens e invitaciones
pendientes. Pero `backup/database_dump.py` tiene `EXCLUDED_TABLE_DATA` con `public.session`,
`public.refresh_token`, `public.credential_reset`, `public.invitation` y `public.lastfm_link_pending` (D-389 y
D-390: **se conserva la estructura, no las filas**). O sea que **tras restaurar una copia hecha por Melora esas
tablas están vacías**, y las tres revocaciones no tocan ni una fila.

**Dónde sí sirven:** ADR-0004 §8.4 contempla que **el operador** escriba el marcador S1 tras restaurar un volcado
**propio y completo**, hecho con `pg_dump` por su cuenta. Ahí las tablas vienen pobladas y las revocaciones son la
defensa que corresponde. Así que no son código muerto: son una capa que sólo se activa en el camino ajeno.

**Dos consecuencias que conviene no perder:**

1. **D-385 («una restauración invalida también las invitaciones») quedó en gran parte absorbido por D-389.** Para
   una copia de Melora no hay invitaciones que invalidar, porque no se restauran. La decisión no está mal, pero su
   motivación ya no es la que se escribió.
2. **Riesgo de vacuidad que nombrar antes del re-cierre:** una prueba que siembre filas a mano y compruebe que la
   contención las revoca **no refleja el camino real** de una copia de Melora, donde no hay filas. Mide la capa de
   defensa del volcado ajeno, que es legítimo, pero **no** debe leerse como que el camino principal esté cubierto.
   Si alguien borrara esas tres revocaciones, **ninguna restauración de Melora lo notaría**.

## 120. Lo que las puertas de ADR-0052 (restaurar en una instancia nueva) dejan abierto (2026-12-05)

Revisiones y auditorías sobre `493cfec1..ff71e46b` (comprobaciones previas de `restore`). Lo que queda abierto a
propósito:

**A. El MAC sólo autentica la exportación del diario, no la copia entera.** El volcado de la base, los medios y la
marca de la carpeta no van firmados. Quien pueda escribir en el almacén de copias puede juntar una exportación
auténtica con un volcado suyo y `restore` lo aceptaría. Es el diseño de copias de M25, no algo nuevo de ADR-0052, y el
mensaje de rechazo ya dice sólo lo que se comprueba. Cerrarlo exige firmar los sha256 del manifiesto bajo el mismo
MAC. Va a `deploy/PARAMETERS.md` (P19) como riesgo aceptado mientras tanto.

**B. `check_journal_export` sólo mira con `lstat` el último componente.** Un `file` como `sub/enlace/x`, con un
directorio intermedio que sea un enlace, sale de la carpeta de la copia sin llevar `..`. Hoy queda acotado porque
después se exigen sha256 y MAC con la clave del llavero.

**C. El `search_path` del rol propietario.** `to_regclass('security_journal_state')` no
lleva esquema: quien controle el rol propietario puede esconder la tabla cambiando `search_path`. Para ese rol
equivale a un `DROP`, así que no se arregla.

**D. A7 se deja a propósito.** `read_checkpoint` decide «de otra instancia» antes de verificar el MAC. Invertirlo
haría que el punto de control propio del destino, leído con la clave del origen, saliera como MAC inválido y bloqueara
el caso normal. Manipularlo equivale a borrarlo: frescura no probada y aviso en Administración.

**E. La prueba del enlace en la carpeta de instancia se salta en Windows** (no se pueden crear enlaces sin permiso).
La cubre el e2e en Linux.

**[CERRADO 2026-12-05, R5: lee con `read_regular_file_capped` y el tope `JOURNAL_EXPORT_MAX_BYTES`; ninguna prueba
unitaria ve el `limit` que se pasa al lector, sólo el rechazo posterior por tamaño. Anotado en la revisión (PASS):
el pico de memoria es varias veces el tope (bytes + `decode` + `splitlines`); la lectura reabre por nombre tras el
sha256 de `check_journal_export` (lo leído sí se autentica con la cadena y el MAC); `export.py:61,99` siguen con
`read_bytes()` sobre la copia recién creada con `O_EXCL`; sin prueba propia de enlace ni FIFO en esta ruta.]**
**F. `journal import-from-backup` lee la exportación entera con `read_bytes()`** (`journal_import.py:~128`). Ya gana
la comprobación de tipo y tamaño de `check_journal_export`, pero su propia lectura no está acotada. Se cierra en la
pieza de importación automática, que pasa por ese camino.

**G. El volcado se sigue hasheando con `_hash_file`**, que vuelve a abrir por nombre siguiendo enlaces y sin
`O_NONBLOCK`. La exportación del diario ya se hashea sobre un descriptor abierto con `open_regular_file_descriptor`
(F5c); el volcado, dentro de `validate_backup`, no. Cambiar una FIFO o un enlace a `/dev/zero` en esa ventana cuelga
`restore`: sólo denegación de servicio, y exige escribir en la carpeta de la copia.

**[CERRADO 2026-12-05 por R3 `8b2a1bb6`: la red de la importación automática atrapa ahora la interrupción y sale con 4
y el estado; queda la ventana de «a mitad del apartado», anotada en N.]**
**H. Un Ctrl-C mientras se aparta el diario del destino sale 130 con traza** (anterior a F6, visto en la auditoría
de F6b/F6c). Entre los dos renombrados, o entre el apartado y el `try` de la importación, la interrupción no pasa por
ningún aviso: no dice que la base está restaurada ni qué quedó renombrado. No se pierde nada (se renombra, nunca se
borra), pero el operador puede creer que nada ocurrió y repetir `restore`. Remedio: cubrir ese tramo con el mismo
aviso de «base restaurada, no repitas» que la interrupción posterior al `fsync`.

**I. La promesa «ninguna excepción tras restaurar sale 1» no cubre las líneas de `_restore` que sólo imprimen**
(`purge_notice_message`, `describe_assessment`, los `print` entre `pg_restore` y la importación). Una excepción ahí
sería traza y 1. Improbable porque sólo formatean texto; se anota para no prometer más de lo que el código cubre.

**J. `journal rebuild` tras restaurar no pone el aviso de frescura no probada** (revisión de la pieza 4). El aviso lo
ponen las dos importaciones del diario de la copia (automática y `import-from-backup`), que es lo que dice el ADR
(«si se importa sin el punto de control»). `rebuild` no importa: reconstruye el diario con su propia ceremonia de
pérdida, y el riesgo de cuentas borradas que vuelvan es el mismo o peor. Si se quiere el aviso también ahí es una
decisión de producto, no un arreglo.

**K. Las fechas del aviso no están autenticadas** (auditoría de la pieza 4). `raised_at` y `backup_mark` se leen de
un fichero del volumen de instancia: quien escribe ahí puede falsearlas, lo que ven Owner y Admin y lo que queda en la
fila del descarte. Exige acceso de operador, que también podría borrar el aviso. Límite conocido para PARAMETERS.

**L. «Frescura probada» es más débil de lo que suena** (auditoría de S4). Un punto de control `USABLE` que va por
detrás de la exportación se clasifica como correcto: atestigua que la copia no es más antigua que lo último firmado,
no que no hubiera borrados de cuentas después de la copia. Es lo que el ADR define como frescura atestiguada; se anota
para que PARAMETERS no lo venda como más.

**M. La fila de auditoría de `journal import-from-backup` no dice si la frescura quedó probada** (revisión de S4). La
de la importación automática sí registra `freshness_proven`; la manual no, aunque ahora también pone o retira el
aviso. Paridad pendiente.

**N. `restore --key-file`: lo que se deja a propósito** (revisión y auditorías de la pieza 3, 2026-12-05).

- **SIGTERM (`docker stop`) durante la restauración** mata el proceso sin el mensaje que sí da un Ctrl-C (salida 3 con
  el estado honesto). Puede quedar la base de la copia con la clave de B sin decirlo. `api` lo frena al arrancar con
  la comprobación del valor de control, siempre que la copia lo lleve. Documentarlo en el procedimiento: no parar el
  contenedor `restore` a mano.
- **Ventana mínima entre el `lstat` de `install_key` y el `os.link`.** Cerrarla exige `linkat` sin seguir enlaces,
  que Python no ofrece de forma portable. Hace falta escritura en el llavero para aprovecharla, y con eso ya se puede
  sustituir la clave.
- **Las comprobaciones POSIX no se ejecutan en Windows:** FIFO, `O_NOFOLLOW`, 0600, `fchmod`, propietario y enlace
  duro en un sistema de ficheros real. Van al e2e de Linux.
- **Una copia con `key_version` distinto de 1** no se puede restaurar con `--key-file`: la clave aportada sólo cubre
  la versión 1. Se rechaza con 2, pero el mensaje dice «del llavero».
- **La prueba de escritores del llavero no ve un bind mount** a la ruta del volumen en el anfitrión, ni una variable
  de entorno que resuelva la interpolación permitida (la ruta de copias) a esa ruta.
- **Resto de la sonda de enlace sobre el `secret.key` real.** Sólo queda si el `unlink` falla o el proceso muere entre
  el `link` y el `unlink`. Es otro nombre de la clave en uso (`.secret.key.probe-link-<hex>`, mismo inodo y mismos
  permisos), y el aviso lo llama «fichero temporal». Si la clave se rota, ese nombre conserva la clave retirada.
  Mejora posible: que el aviso diga que contiene la clave y que se borre.
- **El remedio `chown -R` no lleva `-h`/`-P` explícito.** En GNU coreutils, la base actual de la imagen, `-R` ya
  implica `-P` y no sigue enlaces. Escribirlo explícito lo dejaría seguro ante otra base (busybox).
- **`<PUID>:<PGID>` sin valor por defecto en el remedio.** Con el compose publicado el valor es 1000:1000
  (`PUID: ${PUID:-1000}`); el 999:999 del entrypoint sólo aplica a la imagen suelta sin `PUID`. Si se dice, que sea
  el del compose. (Corregido en la revisión de P28: antes decía 999:999 sin matiz.)
- **Orden de mensajes en un caso raro:** si `secret.key` es un fichero montado aparte en el mismo `st_dev` **y** de
  otro propietario, sale primero el remedio de propietario y sólo al repetir la orden el error de montaje.
- **El fallo de la sonda culpa al montaje también ante EEXIST/EPERM.** Afecta al diagnóstico, no a la seguridad.
- **`FOREIGN_OWNER` detectado ya en la instalación** (sólo por una carrera tras la comprobación previa): el mensaje
  mezcla «repite la orden» con «copia el fichero a mano», y repetir la orden vuelve a restaurar la base. No es
  regresión.
- **[CERRADO 2026-12-05, R3]** **Ctrl-C durante la importación automática del diario, antes de escribirlo**, salía
  con 130 y sin mensaje, con la base ya restaurada, porque la red de esa fase sólo atrapaba `Exception`. Ahora atrapa
  `BaseException`, relanza `SystemExit` y sale con 4 (o 3 si el diario ya tiene contenido) con el estado; el README lo
  dice. Quedan ventanas mínimas, anotadas por la revisión:
  - un segundo Ctrl-C dentro de la red sale con 130 sin mensaje (como antes);
  - un Ctrl-C tras escribir la auditoría, en los `print` finales o en `_freshness_proven`, sale con 3 y «revisa el
    estado» aunque todo terminó bien;
  - una `CancelledError` escapada se presentaría como «Interrupción» (el código sí es correcto);
  - un Ctrl-C a mitad de apartar el diario del destino aconseja apartarlo aunque quizá ya se apartó;
  - si el punto de control de la copia no se puede devolver tras una interrupción, la red no lo menciona (anterior a
    este arreglo).

**O. La batería en Linux y la e2e del traslado: lo que se deja a propósito** (revisión y auditoría de
`4051b33e..a178e011`, ambas PASS, 2026-12-06).
- La batería de unidad no corre en Linux en ningún sitio de forma habitual: no hay CI con pytest. Medida a mano en un
  contenedor (imagen e2e, uid 1000, pytest en un volumen aparte) sacó cinco rojas del llavero que Windows no veía
  (arregladas en `a178e011`). Repetirla antes de cada release o montar un CI Linux.
- `_generate_and_write_key`: si el borrado del temporal falla **después** de publicar la clave (`os.link`), queda un
  segundo enlace 0600 a la clave en el llavero y sólo un aviso en el log. En `install_key` la publicación es un
  `os.replace` que consume el temporal; ahí el caso es que fallen el `replace` **y** el borrado, y queda un temporal
  0600 con la clave nueva sin instalar.
- `read_key_source`: si `os.fdopen` fallara tras el `S_ISREG` se perdería el descriptor (no ocurre con un fichero
  regular). `O_NOFOLLOW` sólo protege el último componente de `--key-file`; la ruta la da el operador.
- La e2e elige la copia más reciente por orden de nombre (vale con un solo directorio de instancia) y deja las copias
  exportadas (sin clave) en el `tmp_path` de pytest. No se probó la variante del README con bind-mount de un fichero
  del anfitrión, sólo el volumen con nombre.

## 121. Proxy de confianza (P10, ADR-0049): lo que P19 tiene que decir y lo que queda (2026-12-06)

Revisión y auditoría de `e8eb8453..626e1bbc` (P10): PASS y PASS condicionado. **Condición de la auditoría: P19
(`deploy/PARAMETERS.md`) recoge estas advertencias** sobre `MELORA_TRUSTED_PROXIES`:
- Poner **sólo la IP del proxy tal como la ve `api`** (una IP o un `/32`), no la red entera del compose ni la LAN.
  Si todos los saltos son de confianza, Uvicorn toma el elemento **más a la izquierda**, que pone el cliente.
- Con proxy activo, **no publicar el 8000** a la red (o sólo en `127.0.0.1`, con loopback y la pasarela fuera de la
  lista). En Docker Desktop las conexiones al puerto publicado llegan desde la pasarela del bridge: si esa pasarela
  está en la lista, cualquiera que salte el proxy falsifica su IP.
- El proxy debe **añadir** la IP del cliente (nginx `$proxy_add_x_forwarded_for`; Caddy y Traefik por defecto), no
  reenviar la cabecera del cliente tal cual ni usar sólo `X-Real-IP`; si no, el cliente elige su clave de límite.
- Si el proxy llega por IPv6 o IPv4 mapeada (`::ffff:a.b.c.d`), poner esa forma; ampliar la lista no es el arreglo.
- Cómo comprobarlo: una petición con `X-Forwarded-For: 1.2.3.4` directa al puerto y otra a través del proxy, y mirar
  en el access log qué IP queda.

Abierto (bajo):
- **[CERRADO 2026-12-06, P10b]** A. `0.0.0.0/0` y `::/0` se aceptaban y equivalían al `*` que se rechaza; ahora se
  rechaza el prefijo 0.
- **[CERRADO 2026-12-06, P10b]** B. Faltaba la prueba del camino activado; ahora quitar `trusted_proxies` de
  `load_settings()` o de `run()` pone una prueba en rojo.
- **[CERRADO 2026-12-06]** D. (Revisión y auditoría de D-445 y `ws="none"`, PASS las dos.) Las redes IPv6 que
  incrustan IPv4 (`::ffff:0:0/96`, `::/96`, `64:ff9b::/96`) pasaban el tope /16 y confiaban en todo IPv4 si el proxy
  es de doble pila. Ahora toda red IPv6 que solape con esos tramos se juzga por su prefijo IPv4 equivalente (y por
  eso `::/16` también se rechaza). `2002::/16` (6to4) queda anotado: la dirección 6to4 la tiene el cliente.
  Revisión de `92f660c5` (PASS): tampoco cubre `64:ff9b:1::/48` (NAT64 local, medido: se acepta) ni el tramo SIIT
  `::ffff:0:0:0/96` (inferido); riesgo bajo, porque un IPv4 por doble pila llega como `::ffff:a.b.c.d`, que sí está
  cubierto. Ninguna prueba fija `::/104` (límite), `::/120` ni `::1/128` aceptados (hoy pasan, medido), y la de
  aceptación no comprueba la forma canónica. Para `::/16` el mensaje dice «incrusta IPv4» cuando en realidad lo
  contiene.
  Auditoría de `92f660c5`+`7687a533` (PASS). H1, de severidad baja: `2002::/16` (6to4) y `2001::/32` (Teredo) se
  aceptan, medido. Ninguna de las dos supera el tope /16, pero cualquier host IPv4 puede conseguir dirección en
  ellas, así que vistas en IPv4 equivalen a /0. Explotarlo exige llegar al API por IPv6 nativo con relés que
  funcionen, y 6to4 está desaprobado (RFC 7526); que sea explotable es inferido. Remedio posible: rechazar
  cualquier red que solape con esos tramos. También medido: Uvicorn sólo compara una dirección con redes de su
  misma familia (`::ffff:8.8.8.8 in 8.0.0.0/8` da False), así que una entrada IPv4 no deja colar mapeadas.
- G. (Revisión de P13b.) Cada corte por plazo del stream SSE deja además un ERROR de Uvicorn, «ASGI callable returned
  without completing response.»: esperado; P19 debe decirlo. La prueba de la constante del plazo importa
  `fastapi.sse._PING_INTERVAL`, privado: si FastAPI lo renombra, el `ImportError` tumba la recogida del fichero.
- H. (Revisión y auditoría de `441fe3ca`+`ed70f100`, PASS las dos.) Abierto y de riesgo bajo:
  (1) Con el plazo ya saltado, cualquier `anyio.BrokenResourceError` o `ClosedResourceError` dentro del grupo se
  trata como corte, venga de donde venga, aunque el grupo no traiga el plazo. `src/` no usa anyio fuera de
  `events.py` (medido), así que sólo podría taparse un fallo de una dependencia que coincidiera con el desmontaje.
  Cuando llegan sueltos, en cambio, se relanzan.
  (2) Ninguna prueba cubre un grupo que traiga el corte y un fallo ajeno a la vez: la mutación `if False` en el
  aviso de esa rama sobrevive.
  (3) La prueba del corte con tramas pendientes no comprueba, como sí hace `test_events_close_frames.py`, que el
  generador esté aparcado antes del corte; con una máquina muy lenta podría salir verde sin pasar por ese camino.
  Estable medido: 12/12 en serie y 18/18 con 6 a la vez.
- E. Con `ws="none"`, cada intento de upgrade escribe en `uvicorn.error` «Unsupported upgrade request.» y «No
  supported WebSocket library detected. Please use pip install…»: sin IP, pero el segundo invita a instalar algo que
  ya está y no cambiaría nada. P19 debe decir que es esperado. Ninguna parte de Melora usa WebSockets; el día que se
  añada uno, hay que quitar `ws="none"` (las auditorías de capacidad y sesión ya lo tratan como violación).
- F. Ningún tope por prefijo impide sumar muchas /8 o /16 a propósito; aceptado (las listas de las CDN se acercarían
  a cualquier tope por suma). La red ULA entera (`fd00::/8`) queda rechazada; ningún documento la usaba.
- C. Se aceptan IPv6 con zona (`fe80::1%eth0`), que no coinciden con nada. `pyproject` admite `uvicorn>=0.32,<1.0`:
  las 24 pruebas contra el middleware real son las que vigilan que la semántica no cambie al actualizar.

## 122. Métricas (P14, ADR-0050): lo que P19 tiene que decir y lo que queda (2026-12-06)

Revisión y auditoría de `f191edc9` (P14a): PASS las dos. Los arreglos de la revisión van en P14a2.

- A. **El aislamiento del puerto depende de la red.** El servidor de métricas escucha en el mismo host que el api,
  que dentro del contenedor es `0.0.0.0`. Por eso cualquier contenedor de la red del compose (`worker`, `postgres`, un
  proxy) llega a él **sin autenticación**. Fuera de Docker, con `MELORA_API_HOST=0.0.0.0`, queda abierto a la LAN.
  P19 debe decirlo. Opción futura: `MELORA_METRICS_HOST` aparte.
- B. **Hilos sin tope.** `prometheus_client.start_http_server` usa `ThreadingWSGIServer`, que abre un hilo por
  petición, sin límite ni timeout de socket. Esto está medido en la librería. Lo inferido: un par de la red interna
  con muchas conexiones lentas podría agotar hilos y memoria del proceso `api`. Sólo puede pasar con la variable
  puesta. Aceptado como riesgo bajo. Para cerrarlo haría falta un servidor propio con tope.
- C. El servidor responde a **cualquier** path con la exposición completa; `/favicon.ico` da 200 vacío y no
  registra peticiones. El registro es propio, así que no se exponen métricas de proceso: ni PID, ni argv, ni versión
  de Python. `melora_build_info` muestra la versión a quien llegue al puerto. Esa versión ya la ve cualquier sesión.
- D. Canal lateral: el contador por plantilla y clase de estado deja ver **cuándo** hay logins o reproducciones,
  nunca de quién. Es lo esperado en unas métricas.
- E. Los 413, 426 y 429 que generan los middlewares se cuentan con `route="<unmatched>"` y `4xx`, igual que un 404.
  Un pico de 429 en el login no se distingue de un escaneo. Una petición cancelada no se cuenta.
- F. **Sin `melora_worker_last_heartbeat_age_seconds`** (ADR-0050 la pedía). Medido en P14b: el worker no guarda
  ningún latido. El de mantenimiento es sólo una línea de log, y el de descargas renueva `lease_expires_at` de cada
  job. Se quitó en vez de exportar un NaN permanente. Para tenerla, el worker tendría que guardar el latido, con su
  migración y su GRANT. `melora_metrics_refresh_success_timestamp_seconds` dice si los valores están viejos.
- G. (Auditoría de P14b, PASS.) En una instancia de uno o dos usuarios, lo agregado equivale casi a lo individual.
  Se ve cuándo hay alguien conectado (`melora_sse_connections`), si la cola falla o está llena
  (`melora_download_jobs`) y la hora de las copias. P19 debe decir que el puerto **no se publica fuera de la red
  interna**. `count(*) GROUP BY state` recorre `acquisition_job` entera cada 15 s: hoy es barato, y con una tabla muy
  grande pediría un índice.
- H. (Revisión de P14d, PASS.) Las mutaciones que quitan `previous.exception()` o el `cancel()` de `stop()` sobreviven
  (medido). Las líneas son necesarias, porque `shield` no recoge la excepción de una lectura que falla tarde, pero
  ninguna prueba las fija. Al recuperarse el disco, la marca de éxito sigue parada **hasta un intervalo de copias**
  (~600 s), porque `_failing` sólo se limpia al volver a leer; y el tipo real de un fallo tardío no se registra.
  Arreglo posible: recoger la tarea terminada al principio de cada pasada. Que `stop()` no avise de una excepción
  pendiente depende de un detalle de CPython (`cancel()` desactiva el aviso aunque la tarea ya haya terminado).
  Comparten nombre `TimeoutError` el plazo y el del pool de SQLAlchemy: en el log no se distinguen.

## 123. Endurecimiento de contenedores (D-447, D-448): lo que queda (2026-12-06)

La revisión y la auditoría de `9e204064..213c40c2` dieron PASS. La auditoría midió en contenedores efímeros que el
proceso final de api y worker queda con `CapInh/CapPrm/CapEff/CapBnd/CapAmb = 0` y `NoNewPrivs = 1`. También midió
que el `chown`/`-delete` del entrypoint no sigue symlinks plantados en los volúmenes.

- A. **`postgres` sigue con las capacidades por defecto de Docker** y sin `no-new-privileges`, en los dos composes.
  No publica puertos. Endurecerlo exige decisión del owner y medir cada capacidad quitándola, como en D-447
  (probablemente CHOWN, DAC_OVERRIDE, FOWNER, SETGID y SETUID). Sin medir.
- B. **La imagen trae binarios setuid** (`su`, `mount`, `passwd`, `newgrp`…). Hoy los neutralizan `NoNewPrivs` y el
  conjunto acotado vacío. Si alguien arranca la imagen a mano sin `cap_drop` ni `no-new-privileges`, vuelven a
  contar. Arreglo posible en el Dockerfile: `find / -xdev -perm /6000 -type f -exec chmod a-s {} +`. Encaja con P18a.
- C. **DAC_OVERRIDE en `restore` no está medida por sí sola.** Se mantiene por coherencia. No cambiarla por
  DAC_READ_SEARCH: esa habilita `open_by_handle_at`, y por eso Docker no la concede por defecto.
- D. **`/keyring` no está en los `owned_paths` de `restore`.** Su propietario depende de que api lo haya reasignado
  antes. No es un riesgo de seguridad.
- E. (Revisión.) En `test_events_write_deadline.py`, la prueba del corte con tramas pendientes no comprueba
  `frames.ag_await is None` como hace su hermana de `test_events_close_frames.py`. Si las tramas no llegaran a quedar
  pendientes, pasaría como un corte simple. Ya era así antes de `>= 1`. Además, el comentario del `>= 1` sólo está en
  la hermana.
- F. **A está hecho** (D-449 `f3d9b096`, D-450 `24fa1418`): los dos postgres llevan CHOWN, DAC_OVERRIDE, FOWNER, SETGID
  y SETUID. La auditoría midió que el proceso final queda con `CapEff/CapPrm = 0` y `NoNewPrivs = 1`. `CapBnd` conserva
  las cinco, porque la imagen oficial baja con `gosu` y no vacía el conjunto acotado; no es explotable con
  `NoNewPrivs`.
- G. (Auditoría de D-449, informativo.) Los secretos `dbsecret-*` son `root 0444`. El aislamiento entre servicios va
  por **qué volumen monta cada contenedor**, no por uid: dentro de `api`, cualquier uid lee las contraseñas que `api`
  monta. P19 debe decirlo.
- H. (Revisión y auditoría, bajos.) La prueba de capacidades no mira `userns_mode`, `uts`, `cgroup`, `devices` ni un
  montaje de `docker.sock`. Tampoco exige que los cierres de `setpriv` vayan antes de `--`, ni ve un segundo
  `exec gosu`/`exec "$@"` en otra rama (el de la línea 27 es el camino sin root, legítimo). En el envoltorio del
  publicado, el `kill $pending` de `stop_temporary_server` da EPERM sin CAP_KILL y `|| true` se lo traga: sólo en
  TERM/INT durante la alineación, y `pg_ctl stop` sí funciona.
- I. (Auditoría de P18b, baja, medido.) El entrypoint decide que `/data/media` o `/backups` es un volumen con nombre
  —y entonces les reasigna el propietario de forma recursiva, frenado sólo por `-xdev`— **por la forma de la ruta de
  origen** (`*/volumes/*/_data`, `melora-entrypoint.sh:160-161`). Una carpeta del anfitrión cuya ruta tenga esa forma
  se reasigna entera; medido con una carpeta `…/volumes/fake/_data`: `ajustando propietario … 3 entradas`. Con P18b las
  pistas pueden ser por primera vez una carpeta del anfitrión. Arreglo posible: no reasignar nunca esas dos, o decidir
  por un fichero centinela que la imagen siembra en el volumen nuevo.
- J. (Revisión de P18a/P18b.) Comentarios del `Dockerfile` que ya no cuadran con `ENV PUID=1000`: «Sin esto el punto
  de entrada usaria 999…» y «UID/GID fijos a 999 … no cambia nada en sus volumenes»; `DEFAULT_ID=999` del entrypoint
  sólo se alcanza con `-e PUID=` vacío. `deploy/README.md:113-114` sigue presentando la copia nocturna y su zona; no
  menciona `MELORA_MEDIA_HOST_PATH` (P19).
- L. (Re-revisión de P18c/D-453, PASS; bajos.) El resto del comentario del UID fijo en `Dockerfile:73-80` sigue
  hablando del 999 como si fuera el de ejecución, y conserva una referencia interna (P22). Los `:-true`/`:-4` del
  compose publicado repiten el `ENV` de la imagen sin prueba que los ate. «dueno» sin eñe en el docstring de
  `test_dockerfile_container_defaults.py`. La auditoría (PASS) pide para P19: confiar en un proxy sólo es seguro si el
  puerto de api no se publica fuera del anfitrión, y decir dónde montar el fichero de `MELORA_SECRET_KEY_FILE`.
- M. (Revisión de P19a, `953043d5`: BLOCK por datos falsos del documento, corregidos en P19a2.) Dos restos de
  código, bajos: `MELORA_WORKER_HEARTBEAT_INTERVAL_SECONDS` no tiene mínimo (`config.py:708-711`, `parse_float_env`
  sin `minimum`): 0 o un negativo se aceptan y el bucle del latido, que es también el tic de la purga de auditoría,
  gira sin pausa. Y la prueba `test_parameters_doc_covers_config.py` sólo exige que el nombre aparezca: no mira el
  compose ni `env.example`, ni comprueba la fila, el defecto o la columna «Lee»; no habría visto ningún error de los
  que encontró la revisión.
- K. (Auditoría, informativo.) Con `MELORA_API_HOST=0.0.0.0` en la imagen, un `docker run --network host` suelto
  escucharía en todas las interfaces del anfitrión, y las métricas también si se fija su puerto.
- N. (Revisión de `edd61990..b60cca81`, BLOCK por la causa del código 5 en PARAMETERS.md, corregida junto con los
  bajos B1 y B3.) Queda abierto B2, bajo: la tarjeta del aviso de copias envuelve el título en
  `Semantics(liveRegion: true)` y ninguna prueba lo comprueba, así que quitarlo no tiraría nada. La auditoría (PASS)
  nota además que el aviso se calcula al arrancar y puede quedar desfasado hasta reiniciar `api`; es lo decidido en
  D-454 y la tarjeta lo dice.
- O. (Auditoría de P20/P21, PASS, F1 baja.) `ghcr.io/astral-sh/uv:0.12` y `python:3.12-slim` van por etiqueta, no por
  digest, en el Dockerfile y en el job `compose-e2e`; el riesgo mayor es el del Dockerfile, porque lo publica `images`
  con `packages: write`. Arreglo: fijar `@sha256:` en los sitios a la vez.
- P. (Medido al arreglar F2 de esa auditoría.) `uv.lock` decía `melora-server` 0.1.0 con `pyproject.toml` en 0.24.0;
  corregido. Como `compose-e2e` hace ahora `uv sync --locked`, **subir la versión en `pyproject.toml` sin `uv lock`
  tumba la publicación**: el paso de versión de cada release tiene que incluir el lock.
- Q. (Re-revisión del comprobador de Dart de P22 en `5cd381b8`, PASS, hallazgo bajo, ya existía antes.) Con un `\r`
  suelto (sin `\n` detrás) el comprobador puede dar IDENTICO aunque un `// ignore:` haya cambiado de línea: el
  `LineInfo` del analyzer lo cuenta como salto de línea y el comprobador sólo busca `\n`. Es improbable en un `.dart` y
  la limpieza no lo crea. Remedio: tratar ese `\r` como salto de línea o rechazar el fichero con error.
- R. (Visto en la limpieza de P22, ya existía.) El comentario de `MeloraClient/lib/data/auth/token_store.dart` que
  justifica guardar las claves no secretas en el almacén seguro razona con «Linux no es plataforma de v1» y con que
  `path_provider` sería una dependencia nueva. Las dos premisas han envejecido: `release.yml` compila un cliente de
  Linux y el cliente ya usa `path_provider` para la caché de carátulas. Hay que revisar la decisión o el comentario.
- S. (Visto en la limpieza de P22, ya existía.) `MeloraClient/test_live/catalog_live_test.dart` afirma que toda fila
  del catálogo llega no disponible y sin acciones, que era el estado del servidor cuando aún no había audio ni
  descargas. Contra un servidor actual falla. Los textos de sus `reason:` se limpiaron y ya no delatan que la prueba
  describe otra época: hay que reescribirla contra el contrato vigente o retirarla.
- T. (Auditoría de P22, baja.) Que el e2e de la release (`MeloraServer/tests/e2e/test_release_compose.py`) no vuelque
  un token en un fallo depende de que `release.yml` lo lance con `--tb=short`. En local con el modo por defecto, o si
  alguien añade `-l`, un fallo dentro de `playlist_names` o de `first_sse_event` imprimiría el token de acceso (vida
  corta, pila efímera) como argumento. Remedio: fijar `--tb=short` para `tests/e2e` en la configuración de pytest, o
  pasar el token envuelto en un objeto con `__repr__` enmascarado. **Resuelto en P28** con la segunda opción: los
  helpers de `tests/e2e` reciben token y contraseñas como `Secret` y comparan fuera del `assert`.
- U. (Auditoría de P28, baja, hipótesis.) `_read_key_file` y `_refuse_if_readable_by_others` en
  `MeloraServer/src/melora/platform/keyring.py`, el camino normal de arranque, hacen `path.stat()` y luego
  `path.read_text()` sobre la ruta: siguen enlaces y abren en bloqueante, al contrario que los lectores por
  descriptor del mismo fichero. Quien tenga escritura en `/keyring` podría cambiar el fichero por un enlace o un FIFO
  entre las dos llamadas y colgar el arranque o hacer leer otro fichero; hace falta el uid del servicio o root, así
  que no hay ganancia de privilegio. Remedio: reutilizar `_read_regular_file_bounded` y comprobar dueño y modo sobre
  el `fstat` del descriptor.
- V. (Auditoría de P28, informativa.) El mensaje de error de `MELORA_PUBLIC_URL` muestra tal cual el identificador de
  zona de un host IPv6 (`http://[::1%25zona]`). Sólo filtraría algo si alguien pusiera un secreto en la zona.
  Remedio opcional: mostrar la dirección hasta el `%` o restringir la zona a `[A-Za-z0-9_.-]{1,16}`.
- W. (Medido en P28.) El comentario del envoltorio de postgres («con la del superusuario en fichero, el entorno del
  servidor definitivo tampoco la lleva») es cierto con `postgres:16-alpine`: con `POSTGRES_PASSWORD_FILE`, el proceso
  1 no tiene ninguna variable `POSTGRES_PASSWORD*` ni en el primer arranque ni tras reiniciar (control positivo:
  `PGDATA` sí está). Si se cambia de imagen base, repetir la medición.
- X. (Revisión de P28, baja, ya existía.) En `MeloraServer/tests/e2e/repro_zimaos/media_host_folder_test.py` la salud
  de `api` se lee una sola vez, en el instante en que el worker cae. Si el worker cae antes de que la comprobación de
  salud de `api` pase, la aserción `api == healthy` falla por carrera. No se ha visto fallar. Remedio: esperar la salud
  de `api` por separado antes de muestrear.
- Y. (Re-auditoría de P28, baja/informativa.) Tres restos que no llegan a una capa de la imagen (el `Dockerfile`
  copia rutas concretas):
  - Un fichero para `MELORA_OWNER_PASSWORD_FILE` o `MELORA_SECRET_KEY_FILE` con un nombre libre, dejado dentro de
    `MeloraServer/` y fuera de `secrets/`, entraría en el contexto de build. Remedio: `**/*password*` y `**/*.secret`
    en `.dockerignore`, o decir en la documentación que esos ficheros van fuera de `MeloraServer/`.
  - `.backups-dev/` sólo se excluye en la raíz del contexto.
  - El `RuntimeError` de `ComposeStack.compose` en `tests/e2e/conftest.py` incluye `stdout[-2000:]`; si
    `read_passwords` (`compose exec … cat …/password`) saliera con error tras escribir, la contraseña de prueba
    aparecería en la traza. Improbable; remedio: `check=False` ahí y error sin `stdout`.
  - (Re-revisión de P28.) A `.dockerignore` le faltan `**/*.p12`, `**/*.pfx`, `**/*.jks` y `**/key.properties`, que
    sí están en el `.gitignore` raíz.
- Z. (Re-revisión de P28, baja.) En `MeloraServer/tests/e2e/repro_zimaos/media_host_folder_test.py`, el
  `docker volume rm` del `finally` lleva `timeout`: si salta `TimeoutExpired`, tapa la excepción original de la prueba
  y se salta el `rm -rf` de la carpeta del anfitrión que va detrás. Remedio: capturar `TimeoutExpired` ahí o mover el
  `rm -rf` antes.
- AA. (Revisión y auditoría de la tanda 3 de P28, bajas.)
  - La caché de yt-dlp (`--cache-dir /data/cache/yt-dlp`, `MeloraServer/src/melora/providers/youtube_music_audio.py`)
    va en un volumen que `api` también monta con escritura y reclama en el entrypoint, aunque sólo la usa el worker.
    Si yt-dlp tratara alguna entrada de caché como código, `api` comprometida podría influir en el worker (no medido
    con la versión de la imagen). Remedio: quitar `cache` de `api` o montarlo `:ro` y sacarlo de sus `owned_paths`.
    Además la ruta está fija: un worker fuera de la imagen la crearía en la raíz del disco.
  - `journal_export.file` (`MeloraServer/src/melora/backup/restore_plan.py`) sólo protege el último componente
    frente a enlaces: `sub/x` con `sub` enlazado fuera hace leer y hashear un fichero externo. Impacto casi nulo (el
    hash no se filtra y la importación exige el MAC). Remedio: exigir un único componente.
  - En `check_journal_export`, `except BaseException: os.close(fd)` puede lanzar EBADF si `os.fdopen` ya lo cerró y
    tapar la excepción original. Remedio: el mismo `try/except OSError` que `platform/safe_read.py`.
  - `tests/integration/test_admin_restore_notice_dismiss.py` hace `TRUNCATE audit_event, user_tombstone,
    security_journal_entry` sobre su base: no compartirla con otra prueba que lea esas tablas a la vez.

## 124. ListenBrainz y mixes para todos: lo que queda (2026-12-19)

Milestone ListenBrainz (D-462..D-465). Plan: `docs/plans/listenbrainz-graph-provider.md`.

- A. **Elegir artistas** para quien no tiene historial ni Last.fm (D-464): hoy Inicio explica el vacío. Un selector de
  artistas iniciales sembraría la readiness sin escuchas.
- B. **Daily sin grafo legible** (D-465): Daily 1 queda congelado y no se regenera. Candidato: no promover la
  regeneración de Daily mientras no haya grafo, para no gastar búsquedas de YouTube Music cada 24 h.
- C. (Re-revisión del grafo, N7, baja.) `claim_tag` no tiene ventana de demanda: una etiqueta que entra en
  `graph_tag` se refresca cada 30 días para siempre aunque ningún artista con demanda la tenga ya. El conjunto está
  acotado por el vocabulario. Remedio: `last_used_at` en `graph_tag`, tocado desde `record_tags`.
- D. (Revisión de mixes para todos, 6.) El barrido de readiness crea fila también para cuentas deshabilitadas: el rol
  worker no puede leer `app_user.status` (sólo `id, display_name, role`). Remedio: `SELECT (status)` al worker en una
  migración y filtrar `status = 'active'`.
- E. (Diseño S3e, heredado de antes del milestone.) `_ENSURE_READINESS_ROWS` y `_ENSURE_SYNC_ROWS` de
  `signal_turn_store`, y los escritores de señales y de loved, toman `lastfm_link FOR SHARE` y luego insertan con FK a
  `app_user`: es un ciclo con el borrado de cuenta (que toma `app_user FOR UPDATE`). Son lotes de todos los usuarios y
  no pueden tomar la clave 16; hoy lo corta el detector de interbloqueos con 40P01 y se reintenta.
- F. (Revisión de mixes para todos, 9.) Las semillas que salen sólo del historial local llevan como nombre la clave
  normalizada (el worker sólo ve `artist.name_normalized`), y ese nombre llega a la caché compartida
  `graph_artist.artist_name`. Es una grafía degradada, no una fuga. Remedio: `SELECT (name)` al worker.
- G. (Tercera revisión, 3.) El desalojo LRU (`cache_usage_store`, `DELETE … WHERE ctid IN (…)`) y la purga de
  instancia (`DELETE` de `graph_artist` con `provider = 'lastfm'`) bloquean filas de `graph_artist` en orden
  arbitrario frente al pre-bloqueo ordenado de la demanda del pool y del evaluador. Acaba en un 40P01 detectado, no
  en un cuelgue, y el barrido lo reintenta. Remedio: `SELECT … ORDER BY artist_key, provider FOR UPDATE` antes del
  `DELETE`.
- H. (Tercera revisión, 6.) La confirmación del vínculo de Last.fm retiene las claves 17 (compartida) y 16 durante
  `auth.getSession` (plazo de 3 s), sondeos incluidos. Con Last.fm lento, las operaciones de ese usuario que toman la
  16 pueden dar timeout, y una purga de instancia en cola retrasa a los demás. Remedio: guardar la `sk` cifrada en el
  pendiente tras un canje con éxito y completar después sin volver a canjear ni retener claves durante el HTTP.
- I. (Tercera revisión, N1.) Un usuario en `auth_error` con mixes derivados de Last.fm pero sin filas de señal, sync ni
  loved (una purga previa de `unknown_user` las quitó) no se vuelve a purgar: los mixes se quedan hasta que se
  regeneran con su historial.
- J. (Re-revisión del grafo, 6.) El ritmo de MusicBrainz de 1 petición/s sólo se coordina entre réplicas en la
  resolución (clave 8); el lector de ListenBrainz (`recording_length`) usa el limitador del proceso. Con el compose de
  una sola réplica del worker no se supera. Si algún día hay varias, el lector debe usar la misma coordinación.
- K. (Revisión de LB-fix22, baja, aceptada.) Con ListenBrainz caído de forma sostenida, un usuario `insufficient` con
  semillas pendientes de ListenBrainz se reevalúa cada 15 min en vez de cada 6 h. Está acotado (una evaluación por
  usuario cada 15 min) y termina en cuanto el servicio responde.
- L. (Pruebas finales en emulador y Windows, 2026-12-20.) Textos que no encajan con Last.fm sin Pro y ListenBrainz activo:
  1. El aviso Pro de Proveedores dice que las recomendaciones están en pausa; con ListenBrainz activo siguen
     funcionando.
  2. El aviso dice «Pulsa Test» y el botón se llama «Probar» (escritorio en español).
  3. Inicio muestra «Powered by Last.fm» / «Con tecnología de Last.fm» bajo «Made for you» también a un usuario sin
     Last.fm cuyos mixes salen de ListenBrainz.
  4. El estado vacío de Inicio ofrece «Connect Last.fm» como única salida, aunque escuchar basta.

  **Arreglados el mismo día (LB-txt1..4b, `a088bf3d..2dde63ba`), a petición del owner.** El crédito de Last.fm sigue al
  grafo de la instancia: con Last.fm activo va a todas las cuentas; en pausa, no disponible o retirado, a quien tiene o
  tuvo vínculo. Lo que queda aceptado:
  - Una cuenta sin vínculo con mixes publicados antes de la pausa los ve sin crédito hasta que se regeneran.
  - Con la lectura del estado de Last.fm fallida (`unknown`), una cuenta vinculada pierde el crédito mientras dure.
  - Un reintento de una lista fallida sigue mostrando la tarjeta Pro hasta que responde.
  - Remedio exacto para todo lo anterior: que el servidor diga por mix qué proveedores aportaron (`contributing` ya se
    calcula al generar) y que el cliente acredite por mix.
- M. (Pruebas finales, 2026-12-20.) MusicBrainz responde 503 con `Retry-After: 1` a cerca de la mitad de las peticiones
  también desde el host y con IP pública propia: es externo. LB-fix17 lo absorbe con espera exponencial (5 s→300 s).
  La cadencia de 15 min con semillas pendientes y el adelanto por escucha nueva del barrido (LB-fix18..22) están
  medidos sólo por pruebas de integración, no vistos en un usuario real: la cuenta de prueba ya estaba `ready`.

  **Visto el mismo día con una cuenta nueva (prueba-lb2):** el adelanto llevó `insufficient` → `warming` a los 15 min
  exactos, pero de `warming` a `ready` esperaba 6 h. Arreglado en LB-fix23 (`15a88ebc`, decisión del owner): una escucha
  nueva adelanta también a `warming` si no tiene una bajada a medias (`below_threshold_evals = 0`). Con el worker nuevo,
  prueba-lb2 pasó a `ready` en el primer barrido.
- N. (Revisión y auditoría de LB-fix23, PASS; bajos aceptados.)
  1. La primera de las dos evaluaciones bajo el umbral sí puede adelantarse, así que una bajada de `warming` puede
     completarse hasta unas 6 h antes. La segunda sigue esperando su plazo normal. Si se quiere que la histéresis no se
     acorte nada, el adelanto debe exigir que la última evaluación saliera por encima del umbral.
  2. Escuchar artistas nuevos deja semillas pendientes y baja `expandability_fraction` justo cuando el adelanto evalúa,
     así que el adelanto tiende a contar ese bache pasajero (`below=1`); a las 6 h el grafo suele estar lleno y el
     contador vuelve a 0.
  3. Falta una prueba encadenada (adelanto → evaluación bajo el umbral → la siguiente escucha ya no adelanta); hoy se
     cubre por partes sembrando `below=1` a mano.
- O. (Token de ListenBrainz puesto por el owner, 2026-12-20.) Sin token el servidor nunca había pedido temas top a
  ListenBrainz (0 filas); con token llegaron 3180 de 64 artistas en 3 min. Cuenta nueva prueba-lb3 frente a prueba-lb2:
  1.ª tanda 7 mixes / 309 candidatos frente a 2 / 115; a los 15 min, 9 mixes con Deep Cuts y Discovery.
  1. Sin señales de Last.fm los mixes de artista salían «gloryhammer Mix». Arreglado en LB-fix24 (`b7184c5d`): el nombre
     sale de `graph_artist`/`graph_similar_artist`. Un mix ya publicado sólo cambia de título al regenerarse (7 días en
     los de artista). En la instancia sólo estaban afectados los de la cuenta de prueba, ya borrada.
  2. Las filas `listenbrainz` de `graph_artist` guardadas con el nombre igual a la clave no se reescriben; el lector las
     salta y usa otra fuente.
  3. (Revisión/auditoría de LB-fix24, PASS; bajos.) `graph_similar_artist` no tiene índice por `similar_key` (la rama de
     similares y `mbid_map` recorren la tabla); ninguna prueba ejercita el desempate por repeticiones; las claves de
     pistas entran en la lista aunque nunca sean semilla; el «más repetido» depende de la caché compartida (fuga lateral
     teórica, sin atribución); los nombres de proveedor no se limpian de caracteres de control/bidi (ya pasaba antes).
  4. Una prueba de integración (`test_generation_snapshot_providers`) dependía de que el `.env` de quien ejecuta no
     tuviera token de ListenBrainz: con el token del owner salía roja.
  5. Pendiente de ver: que Deep Cuts y las radios de joel, sin renovar desde principios de diciembre, se renueven ahora
     que hay temas top de ListenBrainz (próximo intento 2026-12-21).
     **Visto 2026-12-21:** a las 10:48 UTC se renovaron Deep Cuts (24 temas, llenándose) y AC/DC Mix (15), parados
     desde el 25-11 y el 30-11. Que los cuatro compartieran hora era diseño: una regeneración agotada sin publicar
     aplaza juntos todos los vencidos 24 h. Las dos radios (Majestica, Avantasia) seguían sin renovar con la
     regeneración aún en curso; el plan tiene 11 mixes y hay 14, así que puede que ya no sean semilla y se retiren al
     cerrar el ciclo. No se ha seguido hasta el final.
