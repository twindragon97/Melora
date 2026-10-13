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
