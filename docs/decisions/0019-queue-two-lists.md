# ADR-0019: La cola de reproducción son dos listas, no una

- Status: Proposed
- Date: 2026-10-13

## Context

`QueueController` es, por diseño, **la única fuente de verdad del orden de
pistas y del índice actual** del cliente: `PlaybackController` la consulta, y
las dos pantallas de cola, el reproductor completo, el miniplayer y la barra de
escritorio se pintan de lo que ella dice. Su modelo es **una sola lista**
(`QueueState.trackIds` + `currentIndex`).

Tres hechos medidos el 2026-10-13 dicen que ese modelo ya no sostiene el
producto:

1. **El owner decidió el modelo de Spotify** (D-138: *«pues vamos a hacer lo
   mismo que Spotify»*), que son **dos listas con prioridades distintas**: la
   cola manual del usuario, que se consume una vez y **no** la baraja el
   aleatorio, y el **contexto** (álbum/playlist), que sí se baraja. Y decidió
   además **encadenar al terminar una pista**, lo que **revierte D-125**.
2. **Con una sola lista, tres controles de usuario mienten.** `playNext` y
   `addToQueue` insertan en la misma lista que el álbum, así que «Play next»
   **modifica el álbum** que el usuario está escuchando; el aleatorio baraja
   también lo que el usuario encoló a mano; y «Clear» borra las dos cosas a la
   vez porque no las distingue.
3. **La interfaz ya insinúa las dos listas y no las tiene.** El hueco vacío de
   la cola móvil dice *«Nothing queued — Use Add to queue on any song to line
   it up here»*, escrito para la lista del usuario, mientras su contenido y el
   panel de escritorio listan el **contexto** bajo el mismo título «Next up».
   Una palabra con dos significados según la pantalla — el mismo patrón que ya
   costó encontrar en D-130 y D-136.

Esto **es una decisión de arquitectura**, no un ajuste de pantalla: cambia el
estado central del que dependen todas las superficies de reproducción, cambia
la API pública de `QueueController`, mueve la decisión de «qué suena ahora» de
`PlaybackController` a la cola, y redefine el significado de `currentIndex`,
del aleatorio y de las dos repeticiones. Sin ADR se volvería a litigar.

## Options considered

1. **Una lista, y unificar el texto.** Arreglar el pintado de las filas
   (D-136) y hacer que las dos pantallas digan lo mismo, dejando el modelo como
   está.
2. **Dos listas: contexto + cola del usuario**, con el aleatorio aplicándose
   solo al contexto y la cola manual con prioridad al avanzar.
3. **Dos listas con una tercera de historial**, para que «anterior» pueda
   recuperar una pista encolada ya consumida.

## Decision

**Opción 2.** `QueueState` pasa a tener:

- `trackIds` + `currentIndex` → **el contexto** y el punto de reanudación
  dentro de él (mismo significado que hoy tiene la única lista, así que el
  nombre y la firma de `setQueue` se conservan);
- `userQueueTrackIds` → la cola manual, FIFO;
- `userQueueNowPlayingTrackId` → la pista manual que suena, ya **extraída** de
  la lista.

`currentIndex` **nunca** apunta a la cola manual: cuando suena algo de ella,
sigue marcando la pista del contexto interrumpida, que es el punto de
reanudación. Al avanzar, la cola manual tiene **prioridad** sobre el contexto,
y `repeat == all` da la vuelta **al contexto** solo después de drenarla. El
aleatorio reescribe **solo** el contexto. La decisión de qué suena a
continuación se muda a `QueueController.advance`/`retreat`.

El detalle completo —modelo, orden, aleatorio, repeticiones, pantallas, etapas
y lo que queda fuera— está en
**`docs/specifications/queue-two-lists.md`**, y se implementa en **cinco
etapas** empezando por encadenar al terminar, que es independiente del resto.

## Rationale

- **Es el requisito, no una interpretación.** El owner eligió el modelo tras
  que se le confirmara cómo funciona; la opción 1 requeriría volver a
  preguntarle qué significa entonces «Add to queue».
- **La opción 1 no arregla los tres controles que mienten.** Con una lista,
  «Play next» no puede dejar de alterar el álbum y el aleatorio no puede dejar
  de barajar lo encolado a mano: son la misma lista. Unificar el texto solo
  haría la mentira coherente.
- **La opción 3 añade una lista para un caso que nadie pidió** y contradice
  «se consume una vez». El comportamiento de «anterior» se define sin ella.
- **El coste de migración es bajo y está medido.** `setQueue` tiene ~50
  llamadas en pruebas y `.trackIds` ~30 asserts; conservando ambos nombres con
  su significado (el contexto), **ninguno se toca**. Lo que cambia de firma
  —`jumpTo`, `removeAt`, `reorder`, `clear`— son ~27 usos en un único fichero
  de pruebas y dos sitios por pantalla.
- **Simplifica `PlaybackController`.** La aritmética de índices y el `wrapAtEnd`
  salen de él; el final natural de pista y «siguiente» pasan a compartir un
  único algoritmo, que es lo que D-137(c) echaba en falta.

## Consequences

### Positive

- «Play next» deja de modificar el álbum que está sonando.
- El aleatorio deja de tocar lo que el usuario encoló a mano **sin cambiar
  `setShuffle`**: ya reescribía solo `trackIds`.
- «Next up» deja de significar dos cosas según la pantalla, y el texto del
  hueco vacío de la cola móvil pasa a ser cierto.
- El final natural de pista y «siguiente» comparten algoritmo, así que no
  pueden volver a divergir.
- Móvil y escritorio muestran la misma estructura de tres secciones.

### Negative / trade-offs

- `jumpTo`, `removeAt`, `reorder` y `clear` cambian de firma (sección
  obligatoria): rotura compilada, no silenciosa, acotada a un fichero de
  pruebas y a las dos pantallas.
- **«Clear» cambia de significado:** vacía solo la cola manual, así que
  desaparece la forma de cortar el resto del álbum. Pendiente de confirmar con
  el owner (Q1 de la especificación).
- El nombre de la fuente aparecerá **dos veces** en P1 —encabezado «Next from
  \<álbum\>» y tarjeta «Playing from»— a propósito, para que el owner decida
  viéndolo (Q2).
- Una pista encolada a mano, una vez consumida, **no se puede recuperar** con
  «anterior».
- La semilla fija de barajado (`20260916`) deja de valer y la fuente de azar
  pasa a inyectarse, como ya se hace con `playbackSchedulerProvider`.
- La cola manual **depende por completo** de `QueueController._tracksById`
  para resolver pistas del servidor: **no existe** un resolutor global por id
  (requisitos R1/R2 de la especificación). Cualquier vía de encolado futura que
  no traiga la `Track` queda inservible hasta que exista.

## Validation / revisit trigger

- Si el owner responde Q1/Q2/Q3/Q5 en contra de lo propuesto, cambia la
  especificación, **no** esta decisión: las dos listas y la prioridad siguen.
- **Se revisa esta ADR** si aparece cualquiera de estas tres: autoplay/radio al
  agotar el contexto (añade una tercera fuente de pistas), **persistencia o
  sincronización de la cola** entre dispositivos (la mueve a estado de
  servidor, ADR-0009), o controles del sistema con su propia cola nativa
  (ADR-0018 §7).
- **Nota de fuente.** La estructura de tres secciones y la prioridad de la cola
  manual aparecen consistentes en todas las fuentes consultadas y se adoptan
  como decisión; **no hay documentación oficial de Spotify** para esa pantalla,
  así que las **etiquetas exactas** son propuesta revisable y pueden variar
  entre versiones y plataformas.
