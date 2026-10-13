# M18 — Paquete de prueba del owner

> Preparado el 2026-10-13. Lo tuyo sigue siendo **escuchar y mirar el reloj**:
> M18 trata de que lo que ves coincida con lo que oyes, y eso no lo aprueba
> ninguna prueba automática.

## 1. Lo que M18 añade, en una frase

**Los controles dicen la verdad.** En M17 la música sonaba pero la app no
podía tocarla: el reloj era un cronómetro inventado y la pausa movía el icono
sin callar el audio. Ahora pausa, barra de progreso y reloj hablan con el
motor real.

## 1.1 Lo que probaste y lo que encontraste

Tu prueba del 2026-10-13 confirmó pausa, reanudación y barra en Windows, y
encontró un defecto al final de la canción: salía un aviso de fallo, la
animación de la carátula seguía moviéndose y el botón se quedaba en pausa,
*«como si esperara a otra canción»*.

**Era un solo defecto con tres caras** (D-126): la app decidía que la canción
había terminado comparando la posición contra la duración **del catálogo**, que
es más larga que el audio de verdad —medido, 9 segundos de más en
*Thunderstruck*—. Así que la condición nunca se cumplía: la canción no
terminaba nunca para la app, el vigía veía la posición congelada, lo tomaba por
un corte de red y acababa avisando.

Arreglado en dos partes:

| antes | ahora |
|---|---|
| el final se **calculaba** comparando números | el motor **avisa** cuando termina, y la app reacciona a eso |
| la fila mostraba la duración del **catálogo** | muestra la duración **medida del fichero** que tienes descargado |

Y al implementarlo salió **una tercera puerta al mismo defecto que tú no
habías visto**: con «repetir una» activado, al terminar la canción la app
decía «reproduciendo» pero no sonaba nada, porque reiniciaba el reloj sin
pedirle al motor que volviera a empezar. También arreglado. Por eso no te pasé
la build cuando dijiste que probabas: habría llegado con ese hueco dentro.

## 2. Dos avisos para que no los confundas con fallos

1. **La canción siguiente no arranca sola.** Encadenar la cola quedó
   explícitamente fuera de M18 (D-125). Al terminar una pista, la
   reproducción para — eso es lo correcto hoy.
2. **Las teclas de medios y el panel de Windows no están cableados**
   (ADR-0018 §7, sin medir). Usa los controles de la app.

## 3. Qué probar

Con el servidor arrancado y una pista **real** (no las ficticias del catálogo:
*Highway to Hell* o *Thunderstruck* valen).

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 1 | Le das a una pista real | suena, y la animación sobre la carátula se mueve |
| 2 | Pausa | **el sonido se calla de verdad**, y el reloj se para |
| 3 | Reanudar | sigue desde donde estaba, no desde el principio |
| 4 | Mueves la barra a la mitad | el audio salta ahí, y el reloj coincide con lo que oyes |
| 5 | Dejas que la canción **termine sola** | se para limpiamente: **sin aviso de fallo**, la animación se detiene y el botón queda en «reproducir» |
| 6 | Activas «repetir una» y dejas que termine | **vuelve a empezar y suena** |
| 7 | Compruebas la duracion de la fila | es la del fichero, no la del catalogo: **Thunderstruck 4:52** (antes 5:02) y **Highway to Hell 3:28** (antes 3:29) |

Las dos plataformas: **Windows** y **Android**.

## 4. Lo que cierra M18

Que los siete puntos de arriba te salgan bien en las dos plataformas, y tu
**APROBADO**. El 5 y el 6 son los nuevos; del 2 al 4 ya los confirmaste en
Windows, conviene repetirlos porque el código cambió debajo.

## 5. Cómo lanzarlo

Ya tienes las dos builds compiladas (`flutter analyze` limpio, 794 pruebas
verdes, exit 0 las dos).

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraClient
$env:VCToolsVersion = "14.44.35207"; flutter run -d windows
```

Para Android, el APK está en
`MeloraClient\build\app\outputs\flutter-apk\app-debug.apk`.

## 6. Una cosa que arreglé antes de pasártelo

Al preparar esta prueba medí la API corriendo y **seguía respondiendo sin la
duración medida**, aunque el arreglo estaba commiteado: tu stack de Docker
**hornea el código del servidor dentro de la imagen**, así que un commit no
llega hasta reconstruirla. Ya está reconstruida (`api` y `worker`) y medida:
la API manda 208409 ms y 292883 ms, los números reales de los dos ficheros.

Si no lo hubiera medido, habrías probado y habrías visto el defecto igual que
antes, con el código bien.

## 7. Re-prueba tras la revisión (2026-10-13)

Diste el APROBADO y **después** pasó el milestone por revisión y auditoría, que
es el orden equivocado y ya está corregido como regla
(`.claude/rules/milestone-gates.md`). Esas revisiones encontraron un defecto
**alto** y, al arreglarlo, **dos regresiones del propio arreglo**. El árbol que
aprobaste y el de ahora no son el mismo, así que hay que volver a mirar — pero
sólo esto, que es corto.

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 1 | Con una pista real sonando, pulsa **«siguiente»** (y luego «anterior») | **el audio viejo se calla**, y la pausa sigue funcionando después. Antes el audio viejo seguía sonando para siempre y la pausa ya no podía callarlo: sólo cerrar la app |
| 2 | Pulsa una canción y **enseguida otra** | suena **la segunda**. No debe quedarse en silencio diciendo «reproduciendo», ni oírse un golpe corto de la primera |
| 3 | «Repetir una» con pista real | sigue volviendo a sonar al acabar (ya lo probaste, pero el código de debajo cambió) |
| 4 | Pulsa el **botón grande de Play de un álbum** del servidor | **no suena** —hueco conocido, no es el defecto— y la barra **se queda en 0:00**. Lo que **no** debe pasar: que la barra avance sola los tres minutos y al final **salte a la siguiente canción**. Eso era la regresión |
| 5 | Pausa, barra y final de pista | como en la primera prueba: siguen bien |

**Dos cosas que ya sé y no hace falta que reportes:**

1. **La pantalla de búsqueda muestra duraciones del catálogo simulado.** Vi
   5:02 en vez de 4:52 y lo anoté como defecto; el owner corrigió que la
   búsqueda **es atrezo todavía** y su número no es un contrato. Queda como
   requisito del milestone que la implemente (**D-127**).

2. **Tras un fallo de reproducción el botón de play no hace nada** (y el
   «Resume» de la home de escritorio tampoco). La alternativa es que **play
   reintente**, que es lo que uno espera, y es trabajo nuevo: **lo decides tú**.

**Lo que ya verifiqué yo, para que no lo repitas:** que en **Android** la música
sigue sonando pasados los 15 segundos —a los 12, 26 y 38 s, con la barra
avanzando y sin un solo error en el log—, porque una revisión avisó de que
podía pararse ahí y resultó ser una deducción de la documentación, no un hecho.

## 8. Re-prueba del 2026-10-13, segunda vuelta (tras conducir el emulador)

Entre la §7 y esto pasó lo importante del día: **conduje la aplicación yo** en
un emulador Android, por el camino real (Biblioteca → Catálogo → AC/DC →
Highway to Hell), y encontré un defecto que ninguna revisión de código había
visto y que tu prueba no podía ver **porque la hiciste en Windows**.

### Lo que ya verifiqué yo en Android, y no necesitas repetir

| comprobación | resultado medido |
|---|---|
| Duración de la fila del álbum | **3:28**, la del fichero (no 3:29 del catálogo) |
| La música suena | sí; audio activo a nivel de sistema, avanzando |
| Carga en frío | **2 segundos** desde el toque |
| Pausa | congela la barra |
| Reanudar | sigue desde el mismo punto |
| Reproductor a pantalla completa | pista, controles y **0:24 / 3:28** |
| Arrastrar la barra | salta a **1:49** y el audio sigue |

### El defecto que arreglé (D-130)

Con la música sonando, abrir el **reproductor a pantalla completa** mostraba
«Nothing is playing right now», sin controles. El miniplayer sí la mostraba.
Causa: esa pantalla buscaba la pista **sólo en el catálogo simulado de M0**,
donde una del servidor no está. Es el mismo defecto de **D-122**, en los tres
ficheros que aquel arreglo no alcanzó: reproductor móvil, cola móvil y panel de
cola de escritorio.

**Por eso tu prueba lo dejó pasar:** en Windows la barra inferior sí estaba
arreglada; el reproductor grande de **Android** estaba vacío para toda pista
real, y ahí viven la barra grande, repetición, aleatorio y siguiente/anterior.

### Lo que te queda por probar, y es poco

En **Android**, que es donde no habías mirado:

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 1 | Pista real sonando → abre el reproductor grande | sale la pista con sus controles, **no** «nothing is playing» |
| 2 | Desde ahí, pulsa **«siguiente»** | el audio viejo **se calla** |
| 3 | Abre la **cola** con música sonando | muestra la pista que suena, no un hueco |
| 4 | «Repetir una» y deja que acabe | vuelve a empezar y suena |

Y en **Windows**, sólo esto, porque el panel de cola también cambió:

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 5 | Abre el panel de cola con música sonando | muestra la pista que suena |

### Dos cosas bajadas de prioridad, no las reportes

1. **D-129** —que una carga lenta deja el reproductor muerto— la medí en el
   emulador **saturado**. En el nuevo la carga tarda 2 s, siete veces menos que
   el límite, así que la mecánica sigue siendo real pero no es algo que vayas a
   encontrar. Queda como refuerzo pendiente.
2. **El play muerto tras un fallo** sigue sin arreglar, y sigue siendo tu
   decisión si quieres que **play reintente**.
