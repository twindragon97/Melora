# Mejoras pendientes

Lista de trabajo **decidido pero aplazado**. El owner la abrió el 2026-10-13 al
cerrar M18: *«apúntalo como mejoras y lo dejamos para eso»*.

**Qué entra aquí y qué no.** Entra lo que ya está analizado y no es un defecto
que rompa lo entregado: piezas decididas sin fecha, refuerzos ante casos que
hoy no se alcanzan, y preguntas de producto con su documento ya escrito. **No**
entra un defecto vivo que afecte a lo que el owner usa: eso se arregla en su
milestone.

Cada entrada apunta a su ficha en `docs/discovery/open-questions.md`, que es
donde está el análisis. Esto es un índice de prioridades, no un sitio donde
repetirlo.

**Antes de este fichero ya había un sitio, y conviene no acabar con tres.** Lo
aplazado se anotaba en secciones dentro del acta de cada milestone
(`docs/quality/milestones.md`), tituladas *«Pendiente, dicho para que no
parezca olvido»* —hay tres, de M5b, M11 y M12— y *«Pendiente operativo, no de
ningún milestone»*. **Esas secciones se quedan donde están**, porque el
análisis pertenece al milestone que lo descubrió; lo que cambia es que **desde
aquí se apunta a ellas**, para que haya **una sola lista** que mirar.

El owner lo señaló el 2026-10-13: *«no tenías ya un documento de mejoras
futuras cuando ayer te dije que apuntaras la mejora?»*. Mi comprobación de
entonces buscó **ficheros** con ese nombre y no encontró ninguno, así que dije
que no había sitio. Lo había: no era un fichero, era una convención.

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

## 2. Que el encadenado no pueda girar en bucle

**Ficha D-139.** Es la que recomiendo hacer antes que las demás.

El código no mira **cuánto audio sonó de verdad** antes del final, así que un
fichero **corrupto o truncado** con «repetir todo» haría girar la cadena
—pedir permiso, cargar, «terminada», pedir permiso— a velocidad de red.

**Por qué va primera:** no protege de un caso teórico sino de un fichero roto,
y el owner va a seguir bajando música real. El dato que hace falta ya existe
(`_lastKnownPosition`, el mismo que usa el vigía de cortes).

**Y una pieza de servidor que sale de la misma ficha:** `POST
/api/v1/media/tickets` es **el único endpoint de capacidad sin límite de tasa**.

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

## 4. Refuerzos de casos hoy inalcanzables

- **D-136** — que la cola del móvil **conserve el hueco** de una fila sin pista
  en vez de descartarla. Hoy es inalcanzable (todas las vías de encolado pasan
  la pista), pero si se descarta una fila los índices se desalinean y **quitar
  una fila quita otra**. El panel de escritorio ya lo hace bien.
- **D-132** — el interceptor pone el `Bearer` **sin comprobar el host**. No
  explotable hoy; es una propiedad del interceptor, y cualquier dirección
  rancia futura la reabre.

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

---

## Lo que NO está en esta lista a propósito

- **Encadenar la cola** ya está hecho (M18 revirtió D-125).
- **Que el Play grande del álbum suene** ya está hecho (M18).
- **La búsqueda** sigue siendo atrezo, y eso es alcance de su propio milestone,
  no una mejora.
