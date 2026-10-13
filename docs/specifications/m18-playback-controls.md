# M18 — Pausa, seek y posición real

> Estado: **plan**, escrito el 2026-10-13 tras cerrar el Discovery.
> Decisiones que lo fijan: **D-124** (la posición la manda el controlador,
> alimentado por el motor), **D-125** (el corte), **D-119** (M18 es la
> *experiencia* del player).
> Depende de: ADR-0018 (motor de audio y sus consecuencias medidas),
> ADR-0008 §5.2 (política ante `401` y `Range`).

## 1. Lo que el Discovery midió, y cambia el encargo

M18 **no es construir el player**. Medido el 2026-10-13:

| ya existe | medida |
|---|---|
| Pantalla de player, pantalla de cola, miniplayer | `features/player/`, `features/shell/` |
| Barras de progreso **interactivas** | con gestos en barra de escritorio, player y miniplayer |
| Pausa, seek, siguiente, anterior, aleatorio, repetición | `state/playback_controller.dart` |
| El motor sabe pausar y buscar | `AudioEngine` expone `pause()`, `seek()`, `position`, `playing` |

**Lo que falta está en medio:** `playback/real_audio_playback.dart` sólo ofrece
`play()` y `dispose()`, y el controlador avanza la posición con un `Timer`
propio. Así que M18 es **sustituir la simulación por el motor real detrás de
una interfaz ya hecha** — justo la costura donde vivieron los cuatro defectos
de M17.

### 1.1 El hallazgo que simplifica el plan

**Los seis sitios de la interfaz que controlan la reproducción pasan por los
métodos del controlador**, ninguno habla con el motor:

```
togglePlayPause  ->  desktop_home_screen:233, player_screen:428,
                     desktop_playback_bar:153, mobile_shell:367
seek             ->  desktop_playback_bar, player_screen
```

Dos de ellos están pasados **como referencia** (`onTap: controller.togglePlayPause`),
así que una búsqueda de `togglePlayPause()` con paréntesis **se los deja
fuera** — conviene saberlo antes de creer que son menos.

**Consecuencia:** si el controlador hace lo correcto, **ningún fichero de
interfaz hay que tocar**. El cambio se acota a `real_audio_playback.dart` y
`playback_controller.dart`.

## 2. Qué entra y qué no

**Entra:** que **pausa**, **seek** y el **reloj** digan la verdad sobre el
audio que suena.

**Fuera** (D-125): la cola real (siguiente/anterior encadenando pistas) y los
controles del sistema —teclas de medios, panel de Windows, notificación de
Android—, que ADR-0018 §7 declaró **sin medir**.

## 3. Piezas, una por encargo

| # | Pieza | Agente |
|---|---|---|
| ~~P1~~ | ~~`RealAudioPlayback` expone `pause`, `resume` y `seek`, y publica la **posición**~~ | `flutter-client-engineer` | **Hecha el 2026-10-13.** 771 pruebas, `analyze` limpio |
| ~~P2~~ | ~~El controlador toma la **posicion** del motor para pistas reales **y conserva el ticker para los mocks de M0**~~ | `flutter-client-engineer` | **Hecha el 2026-10-13** (`5ab1cce`). 788 pruebas |
| ~~P2b~~ | ~~El final de pista **se escucha** (`ProcessingState.completed`) en vez de calcularse, y la duracion mostrada es la **medida del fichero**~~ | `flutter-client-engineer` | **Hecha el 2026-10-13** (D-126, `c7422d6` `ec5fbb8` `133849c`). 794 pruebas |

> **Corregido el 2026-10-13: este plan pedía una cosa imposible.** P1 y P2
> decían «posición **y duración** del motor», y **`AudioEngine` no expone
> duración** — mi propia medición del Discovery sólo listó `play`, `pause`,
> `seek`, `position` y `playing`, y escribí «duración» de todas formas.
>
> Lo cazó el agente de P1 al implementarlo, y además dio la respuesta correcta:
> la duración ya le llega al controlador desde **`Track.duration`**, para
> pistas reales y simuladas por igual, sin pasar por el motor. Así que P2 toma
> **sólo la posición** de aquí.
>
> Queda escrito porque es el patrón que este proyecto lleva cazándose: una
> frase que afirma algo que la medición de al lado no sostiene.
| P3 | Verificación de extremo a extremo y paquete de prueba del owner | yo + owner |

**P2 es la delicada**, y no por el código: por los dos modos. Las pantallas que
todavía viven del catálogo simulado de M0 dependen del ticker, así que
desmontarlo a lo bruto las rompe. El controlador tiene que distinguir «pista
real» de «mock» y nadie de la interfaz debe notar la diferencia.

## 4. Riesgos ya medidos que estas piezas deben respetar

Vienen de M17 y de ADR-0018, y están escritos para que no se re-deriven:

1. **El vigía de estancamiento puede pelearse con la pausa.**
   `RealAudioPlayback` detecta cortes comparando si la posición avanza. Al
   pausar, la posición **deja de avanzar a propósito**. Hoy el vigía mira
   `engine.playing` antes de actuar, pero cualquier cambio en esa lógica tiene
   que mantener esa condición: una pausa no es un estancamiento, y tratarla
   como tal provocaría una recarga y un salto de pista a los cinco segundos.
2. **Un seek tras seis horas puede dar `401`.** El ticket caduca, y ADR-0008
   §5.2 exige **refrescar la referencia y reintentar el mismo `Range`** sin
   reiniciar la pista ni perder la posición. Un seek que reinicie la canción
   sería un defecto visible.
3. **`load()` no se comporta igual en los dos motores** (ADR-0018 §6):
   `media_kit` reinicia la posición a 0 y ExoPlayer la conserva. Tras cualquier
   recarga, **siempre `seek`** a la posición guardada.
4. **Los errores del motor no llegan a Dart** (ADR-0018 §6, medido). No se debe
   construir pausa ni seek sobre la suposición de que un fallo se notificará.
5. **Toda carga está acotada en el tiempo** (ADR-0018 §6.1): 15 s, y el
   vencimiento entra por el camino de fallo. Un seek que dispare una recarga
   hereda ese límite.

## 5. Lo que cierra M18

- Que el owner **pause y la música se calle**, mueva la barra y el audio salte
  donde dice, y el reloj coincida con lo que oye. Audible, como M17.
- Y una consecuencia que vale por sí sola: con pausa de verdad, **cerrar la
  ventana deja de ser la única forma de parar la música**, que es lo que en M17
  obligó a arreglar el cierre sucio.
