# M6 — Owner Test Package: el catálogo

Fecha: 2026-09-28 · Estado: **COMPLETO** · **APROBADO (2026-09-30)**

Antes de dártelo he cerrado los dos gates: la revisión de código encontró seis
defectos y la auditoría de seguridad cuatro, y están todos resueltos
(`docs/specifications/m6-catalog.md` §11 a §13). Verificado por mí:
**552 pruebas de servidor, 627 de cliente, 3 en vivo**, analizador limpio.

Formato de `docs/implementation-plan.md` §9, igual que los de M0 a M5.

---

## 0. Qué cambia para ti en este milestone

**Por primera vez vas a ver datos que salen de tu servidor**, no del código de
la app. Artista, álbum y pista, con la lista de canciones de cada álbum.

Y por primera vez el camino de las pruebas **no es el que ya conocías**: entras
por Biblioteca → **Catálogo**. Esa entrada es temporal y está autorizada en el
plan (§8.3): la sustituye el buscador real en M7.

### 0.1 Lo que sigue siendo de ejemplo, a propósito

Todo lo demás. Inicio, Búsqueda, las playlists, Descargas y Administración
siguen con datos de demostración hasta su propio milestone (D-100).

Eso tiene una consecuencia que vas a notar y que conviene decir antes de que la
descubras probando: **la misma pantalla de álbum se comporta distinto según por
dónde entres**. Desde Catálogo trae datos del servidor; desde una tarjeta de
Inicio, datos de ejemplo. No es un fallo, es la decisión D-100 — cada mock se
retira en el milestone que le da un productor real. **Por eso cada caso de
prueba de abajo dice explícitamente por dónde entrar.** Si entras por otro
sitio, el resultado no cuenta.

### 0.2 Lo que todavía no se puede ver, y no es un fallo

- **Ninguna pista tiene audio.** Todo el catálogo sembrado está sin descargar,
  así que **todas** las canciones aparecen como no disponibles. No vas a poder
  comparar una disponible con otra que no lo esté: eso llega en M13.
- **Los botones de descarga están deshabilitados.** `Download` de una pista y
  `Download all` del álbum se ven, con el aspecto del diseño aprobado, y no
  hacen nada, porque la descarga no existe todavía (M13/M14). Es tu propia
  regla del 2026-09-16: visible pero deshabilitado, sin simular que funciona.
- **Follow artist y Save album también están deshabilitados** en las pantallas
  del catálogo real. Son datos privados tuyos y su milestone es M10. En las
  pantallas de ejemplo siguen funcionando como hasta ahora.
- **No hay carátulas.** Las portadas son el degradado con iniciales que ya
  conoces. Lo decidiste tú en D-98: las imágenes reales entran con la
  maquinaria de permisos de bytes que el audio necesita igual, y con su propia
  auditoría.
- **La página de artista no tiene "Similar artists" ni oyentes mensuales.**
  D-99 y D-32: no hay fuente real de ninguno de los dos, y no se inventan.

---

## 1. Preparación (la haces tú una vez)

### 1.1 Declarar el entorno — **imprescindible, y no es opcional**

M6 introduce una variable nueva. Tienes que añadir esta línea a tu `.env` del
servidor:

```
MELORA_ENVIRONMENT=development
```

**Por qué te lo pido a ti y no lo hago yo:** leer o escribir tu `.env` está
bloqueado en mi sesión por una regla de permisos, y no voy a dar la vuelta a
una regla de permisos. Así que esta línea la pones tú.

**Qué significa exactamente.** El comando que siembra el catálogo de
demostración **se niega a ejecutarse** si el entorno declarado no es
`development`. Y el valor por defecto —ausente, vacío, mal escrito, o
`Development` con mayúscula— es `production`, es decir, el que **no** siembra.
Está puesto así a propósito: un olvido de configuración no puede acabar metiendo
datos de mentira en una instancia real, porque eso no se arregla con una
disculpa. Tu instancia es donde quieres ver el catálogo de prueba, así que aquí
declararla `development` es lo correcto.

Cuando el catálogo venga de verdad de YouTube Music, esta línea se quita.

> **Corrección (2026-09-30).** La primera vez que intentaste sembrar, el
> comando no existía: `invalid choice: 'seed'`. **Tu `.env` estaba bien.** Lo
> que faltaba era mío: añadí `MELORA_ENVIRONMENT` al código y **no** a
> `docker-compose.yml`, y Compose lee `.env` solo para sustituir dentro de su
> propio fichero, así que la variable no llegaba nunca al contenedor. Para el
> proceso el entorno era siempre `production`, y el subcomando solo se
> registra en desarrollo: la guarda hacía lo correcto con la información que
> tenía.
>
> Al comprobarlo aparecieron **trece variables más** en el mismo estado, todas
> documentadas en el README y ninguna configurable de verdad. Arregladas las
> catorce, con una comprobación nueva (AT-9) que no deja repetirlo.

### 1.2 Reconstruir **los dos** servicios

Hay migración nueva (`0006`), así que vale la misma lección que te costó un
susto en M5: si reconstruyes solo `api`, el worker se queda con una imagen que
espera el esquema anterior y entra en bucle de reinicio — **haciendo lo
correcto**, que es negarse a arrancar contra un esquema que su código no
conoce.

```bash
docker compose up -d --build api worker
```

### 1.3 Sembrar el catálogo de demostración

```bash
docker compose exec api melora seed --demo-catalog
```

Debe imprimir un resumen con **4 artistas, 7 álbumes y 45 pistas**. Los datos
son fijos: el mismo comando produce siempre exactamente el mismo catálogo, y
ejecutarlo dos veces no duplica nada.

Si te dice que el entorno no es `development`, falta el paso 1.1.

Para dejarlo como estaba, en cualquier momento:

```bash
docker compose exec api melora seed --reset-demo-catalog
```

Ese comando borra **exactamente** lo que sembró y nada más, y sí funciona en
cualquier entorno: negarme a limpiar te dejaría con datos de ejemplo dentro y
sin forma soportada de quitarlos.

---

## 2. Casos de prueba

Seis casos. Los dos últimos son los que de verdad demuestran M6: que el
catálogo sale del servidor y no del código, y que la semilla es reversible.

---

### M6-A · La entrada Catálogo lista los artistas del servidor

> **Corregido el 2026-09-30.** El paso 1 decía solo *"entre las filas"*, que
> es la forma de **móvil**, y el owner estaba en escritorio, donde es un botón
> de la cabecera. Tuvo que preguntar si se refería a eso. Es la segunda vez que
> un caso mío describe algo que no coincide con lo que la app enseña -- la
> primera fue M5-E, que afirmaba que la app mostraba el rol del usuario y no lo
> mostraba. Melora tiene dos shells deliberadamente distintos, así que un caso
> que nombra un elemento de interfaz **tiene que decir su forma en los dos**.

| Campo | Contenido |
|---|---|
| `Test ID` | M6-A |
| `Name` | Biblioteca → Catálogo |
| `Purpose` | Comprobar que existe el camino nuevo y que lo que lista sale del servidor. Es la puerta de entrada a todo lo demás: si esto falla, los otros cinco casos no se pueden ejecutar. |
| `Preconditions` | Servicios en marcha, semilla aplicada (§1.3), sesión iniciada en la app con tu cuenta. |

**Steps y Expected:**

1. Abre **Biblioteca**.
   → Aparece la entrada **Catalogue**, y **su forma depende del shell**:
   en **escritorio** es un botón con borde en la cabecera, a la izquierda de
   *Only yours*; en **móvil** es una fila más de la lista, con su icono y su
   subtítulo. Las dos llevan al mismo sitio.
2. Pulsa **Catalogue**.
   → Se abre una pantalla titulada **Catalogue** con **4 artistas**, en
   círculos, ordenados por nombre: **Coral Static**, **Iron Larkspur**,
   **Midnight Ferris** y **Nebula Choir**.
3. Fíjate en que no hay ningún indicador de carga permanente ni mensaje de
   error.
   → La lista aparece cargada; los cuatro nombres son inventados y no coinciden
   con ningún artista de los datos de ejemplo (AC/DC, Metallica, Guns N' Roses).

`Pass criteria`: la fila existe, se abre, y los artistas son los sembrados, no
los de ejemplo.

---

### M6-B · La página de artista, con su discografía

| Campo | Contenido |
|---|---|
| `Test ID` | M6-B |
| `Name` | Artista real |
| `Purpose` | Comprobar la página de artista con datos del servidor, y que **no** enseña nada que no tenga dato detrás (D-99). |
| `Preconditions` | M6-A superado. |

**Steps y Expected:**

1. Desde Catálogo, toca el primer artista.
   → Se abre su página, con la portada circular y su nombre.
2. Mira la línea bajo el nombre.
   → Dice **"N albums · M songs"**. **No** dice oyentes mensuales: se
   retiraron en M0 y D-99 lo confirmó.
3. Baja hasta el final de la página.
   → Hay una sección **Albums** con sus álbumes. **No** hay sección
   "Similar artists": no existe ninguna fuente real de similitud todavía, así
   que la sección no se dibuja en vez de salir vacía.
4. Mira el botón de seguir del hero (el del icono de persona).
   → Se ve, y está **deshabilitado**. Seguir a un artista es un dato privado
   tuyo y su milestone es M10 (D-99). En escritorio, el ratón encima te dice
   el motivo.

`Pass criteria`: los tres puntos de arriba, y ninguna cifra o sección que no
tenga dato real detrás.

---

### M6-C · El álbum y su lista de canciones

| Campo | Contenido |
|---|---|
| `Test ID` | M6-C |
| `Name` | Álbum real y controles deshabilitados |
| `Purpose` | El corazón de M6: pista a pista, con su disponibilidad, y con los controles de funciones que aún no existen visibles pero apagados (tu regla del 2026-09-16). |
| `Preconditions` | M6-B superado. |

**Steps y Expected:**

1. Toca uno de los álbumes del artista.
   → Se abre el álbum. La cabecera dice el tipo (**Album**, **Single** o
   **EP**) y debajo **"Artista · Año · N songs · M min"**.
2. Mira la lista de canciones.
   → Salen todas, con su título y su duración, en el orden del disco.
3. Mira el control de descarga de una canción cualquiera. En **escritorio**
   está en la última columna de la tabla; en **móvil**, a la derecha de la
   fila.
   → Se ve la píldora **Download**, **apagada**. No se puede pulsar. La
   descarga es M13.
4. Mira el botón **Download all** de la cabecera.
   → Se ve y está **deshabilitado**. La descarga masiva es M14. En
   escritorio, si dejas el ratón encima, te dice por qué.
5. Mira el botón de guardar álbum, el del icono de biblioteca en la
   cabecera.
   → Se ve y está **deshabilitado**. Guardar es un dato privado tuyo, M10.
   Igual que el anterior: en escritorio el motivo sale al pasar el ratón.
6. Pulsa **Play**.
   → Aparece un aviso de que no hay nada que reproducir todavía. **Esto es
   correcto**: ninguna pista tiene audio, y reproducir no descarga (D-09). No
   es un fallo ni un botón roto: te lo dice en vez de no hacer nada.
7. Vuelve atrás y entra en **otro** álbum. Tres de los cuatro artistas tienen
   más de uno; si has caído en el que tiene uno solo (**Iron Larkspur**), vuelve
   a Catálogo y elige otro artista.
   → Sus canciones son distintas. (Si las dos listas fueran idénticas,
   estaríamos mirando datos de ejemplo.)

`Pass criteria`: los siete puntos. En particular, que **ningún** control
parezca operativo y no haga nada.

---

### M6-D · La semilla es determinista e idempotente

| Campo | Contenido |
|---|---|
| `Test ID` | M6-D |
| `Name` | Sembrar dos veces |
| `Purpose` | Que el catálogo de prueba sea reproducible: la misma orden produce siempre el mismo resultado, y repetirla no duplica nada. Sin esto, cualquier prueba futura sobre el catálogo sería irrepetible. |
| `Preconditions` | Semilla ya aplicada. |

**Steps y Expected:**

1. Apunta cuántos artistas ves en Catálogo y los títulos de los álbumes del
   primero.
2. Ejecuta otra vez `docker compose exec api melora seed --demo-catalog`.
   → Imprime el mismo resumen: 4 artistas, 7 álbumes, 45 pistas.
3. Vuelve a Catálogo en la app y recarga (sal de la sección y entra).
   → **Exactamente** los mismos 4 artistas, sin duplicados, y los mismos
   álbumes con los mismos títulos.

`Pass criteria`: nada se duplica y nada cambia.

---

### M6-E · La semilla se puede retirar y la app lo dice bien

| Campo | Contenido |
|---|---|
| `Test ID` | M6-E |
| `Name` | Reset del catálogo de demostración |
| `Purpose` | Que puedas dejar tu instancia como estaba, y que un catálogo vacío se vea como **vacío** y no como un error. La diferencia importa: un estado vacío mal dibujado es un fallo que ya me has encontrado dos veces. |
| `Preconditions` | Semilla aplicada. |

**Steps y Expected:**

1. Ejecuta `docker compose exec api melora seed --reset-demo-catalog`.
   → Imprime lo que ha retirado.
2. En la app, entra en Biblioteca → Catálogo (sal y entra si ya estabas).
   → Sale un estado **vacío** que dice que este servidor no tiene catálogo
   sembrado. **No** un mensaje de error, **no** una pantalla en blanco y **no**
   un cargando eterno.
3. Vuelve a sembrar con `melora seed --demo-catalog`.
   → El catálogo vuelve, igual que antes (es el mismo lote fijo).

`Pass criteria`: el reset deja la instancia limpia, el vacío se ve como vacío,
y sembrar otra vez lo devuelve idéntico.

---

### M6-F · Los datos vienen del servidor, no de la app

| Campo | Contenido |
|---|---|
| `Test ID` | M6-F |
| `Name` | Apagar el servidor y mirar la diferencia |
| `Purpose` | **El caso que demuestra el milestone.** El plan exige comprobar que lo que ves sale del servidor real y no de los datos de ejemplo de M0 (§8). La forma limpia de demostrarlo es quitar el servidor de en medio y ver qué deja de funcionar y qué no. |
| `Preconditions` | Semilla aplicada, app abierta y con sesión. |

**Steps y Expected:**

1. Entra en Biblioteca → Catálogo y comprueba que ves los 4 artistas.
2. Sin cerrar la app, para la API: `docker compose stop api`.
3. Sal de Catálogo y vuelve a entrar.
   → Primero ves **los artistas que ya tenías**, con un **Checking…** al lado
   del título: la app conserva lo último que sabía mientras vuelve a
   preguntar, y te dice que lo está comprobando en vez de dártelo por bueno.
   → Cuando la petición falla, esos artistas **desaparecen** y sale el mensaje
   de que **el servidor no está disponible**, con opción de reintentar. Es un
   mensaje distinto del de "no hay catálogo" del caso M6-E: uno es transitorio
   y el otro no.

   > **Por qué se ve así, y no en blanco desde el principio (2026-09-30).** El
   > owner vio el contenido un par de segundos antes del error y preguntó si
   > debía funcionar así. La primera versión conservaba lo anterior **sin**
   > avisar, y eso presentaba como confirmado algo que no lo estaba. La
   > respuesta no era volver a vaciar la pantalla en cada entrada -- eso
   > parpadea con el esqueleto de carga cada vez que vuelves de un artista --,
   > sino decir la verdad: esto es lo que tenía, lo estoy comprobando.
4. Ve a **Inicio**.
   → Sigue enseñando sus tarjetas de siempre, porque son datos de ejemplo y no
   dependen del servidor. **Esa diferencia es la prueba**: si el catálogo
   viniera de los mocks, seguiría funcionando igual que Inicio.
5. Arranca la API otra vez: `docker compose start api`. Espera unos segundos y
   reintenta en Catálogo.
   → Los artistas vuelven.

`Pass criteria`: el catálogo falla cuando el servidor no está y vuelve cuando
vuelve, mientras las pantallas de ejemplo siguen igual.

---

## 3. Qué te pido que me digas

- Si los seis casos pasan: **APROBADO**, y cierro M6.
- Si algo no cuadra, dime **qué caso** y **qué viste**, aunque no estés seguro
  de que sea un fallo. En M5 el caso que estaba mal escrito era mío, no tuyo, y
  lo encontraste tú diciendo exactamente eso.

No voy a avanzar a M7 —la búsqueda— hasta que me des tu aprobado.
