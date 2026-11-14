# Guía de feedback al usuario (clientes de Melora)

**Obligatoria** antes de tocar la UI/UX de `MeloraClient` (móvil y escritorio). Pedida por el owner el
2026-10-25 tras probar M15: rotar la cola y «Resume all» no daban ninguna señal, y la barra
indeterminada parecía teletransportarse. Se escribió tras investigar guías y estudios publicados, y
cómo lo hacen Spotify y otras apps.

Cómo se lee:
- Cada regla dice de dónde sale.
- **[propia]** es una decisión de Melora, no un estándar.
- **[medido]** procede de estudios con usuarios; el resto son guías oficiales o de expertos.
- Ante una decisión de producto que esta guía no cubra, se sigue `.claude/rules/look-at-spotify-first.md`.

## 1. Principios

1. **El usuario siempre sabe qué ha pasado con lo que acaba de hacer.** La primera heurística de NN/g
   es «visibility of system status»: feedback adecuado y lo antes posible.
2. **Tres límites de tiempo [medido]** (Miller 1968, Card 1991, recogidos por NN/g):
   - **0,1 s** se percibe instantáneo;
   - **1 s** no rompe el hilo;
   - **10 s** pierde la atención.
3. **La confirmación por defecto es el cambio visible en el propio sitio, no un aviso aparte.** Apple
   (HIG, Feedback): «people expect their action to succeed; they only need to know when it doesn't». NN/g
   pide mostrar que la orden se aceptó. Las dos cosas se cumplen si el elemento cambia al instante.
4. **Un aviso que se cierra solo se pasa por alto [medido].** NN/g observó a una usuaria esperando 5 min
   por un error que desapareció a los 5 s. También observó un aviso lejos del botón que provocó
   añadidos repetidos. El feedback va **pegado al elemento**.
5. **Con indicador de progreso, la gente aguanta unas 3 veces más [medido]** (Nebraska-Lincoln y Nah
   2004, citados por NN/g).

## 2. Reglas

| # | Regla | Fuente |
|---|---|---|
| R1 | **Toda acción tiene respuesta visible en ≤ 100 ms** en el propio control: estado pulsado, cambio de estado o de texto. Aunque el servidor no haya contestado | NN/g (límites, progress indicators) |
| R2 | **Interfaz optimista** para acciones del usuario sobre su propio estado que son reversibles y casi nunca fallan (reordenar, pausar, reanudar, likes). Se aplica el cambio al instante y la respuesta del servidor lo concilia. Se cancelan o ignoran las lecturas viejas que lleguen después, para que no lo pisen | React `useOptimistic`, TanStack Query |
| R3 | **Nunca se revierte en silencio.** Si el servidor rechaza, se vuelve al estado anterior **y se dice**, junto al elemento o en un snackbar con «Retry» | Apple HIG («show people when a command can't be carried out»), TanStack |
| R4 | **Un error deja marca persistente** en el elemento (icono y texto), no sólo un toast | NN/g [medido], WCAG 1.4.1 |
| R5 | **Snackbar** para efectos que no se ven en pantalla, o para ofrecer una acción (Undo o Retry). **Uno a la vez: el nuevo sustituye al anterior al instante**, sin cola. Es una queja documentada de los usuarios de Spotify [propia frente a Spotify]. Sin acción, 4 s (valor de Flutter); con acción, no se cierra solo | Material (Snackbar), Flutter `SnackBar` |
| R6 | **Indicadores:** nada por debajo de 1 s. **Indeterminado sólo mientras no se conozca el total**; en cuanto se conozca, se pasa a determinado sin cambiar de forma. Cada indicador lleva un texto concreto («Waiting», «Validating»), nunca «Loading». Un indicador nunca queda quieto: quieto parece colgado | NN/g, Apple HIG, Material |
| R7 | **Una espera nunca se parece a un fallo ni a una pausa.** «En cola o empezando» tiene texto propio y movimiento. «Paused» y «Failed» tienen el suyo. Si una espera se alarga más de lo previsto, se dice | Apple HIG; Steam, Play Store, qBittorrent, Spotify «Waiting to download» |
| R8 | **Reordenar:** el elemento se anima hasta su nuevo sitio (los que se apartan, en ~100 ms con easing), **queda resaltado un momento** y se mantiene a la vista, desplazando la lista si hace falta. Se anuncia la posición nueva. La duración del resaltado es [propia] | NN/g (drag-and-drop) |
| R9 | **Acción con efecto diferido**, como reanudar cuando la descarga tarda en arrancar. La señal tiene dos tiempos: (a) **al instante**, el control cambia y los elementos pasan a un estado de espera; (b) **cuando llega el efecto**, cada elemento pasa solo a su estado real | NN/g, Apple HIG; Steam |
| R10 | **Accesibilidad.** Cada cambio de estado provocado por el usuario se anuncia sin mover el foco: widget `Semantics` o `SemanticsService.sendAnnouncement`; `announce` está obsoleto desde Flutter 3.35. Nada depende sólo del color ni sólo del movimiento | WCAG 4.1.3, 1.4.1 |
| R11 | **Movimiento reducido.** Toda animación en bucle o decorativa se detiene con `MediaQuery.disableAnimationsOf` **y** con `AccessibilityFeatures.reduceMotion`, porque «Reducir movimiento» de iOS sólo llega por ahí. Debe quedar un estado quieto que siga diciendo qué pasa, con su texto | WCAG 2.2.2, 2.3.3; Flutter API |
| R12 | **Un tipo de indicador por tipo de actividad** en toda la app. Las dos plataformas (móvil y escritorio) se diferencian en la forma, no en el significado | Material (ProgressIndicator) |

## 3. Comprobación antes de entregar un cambio de UI

- [ ] Cada acción nueva o cambiada responde en ≤ 100 ms, en el propio control (R1).
- [ ] Si es optimista: lecturas viejas ignoradas, reversión con aviso y prueba del caso de fallo (R2, R3).
- [ ] Los errores dejan marca persistente, no sólo un toast (R4).
- [ ] Los snackbars se sustituyen entre sí, sin cola, y con un texto concreto (R5).
- [ ] Ningún estado de espera se confunde con pausa ni con fallo (R7).
- [ ] Hay anuncio de accesibilidad y la información no depende sólo del color (R10).
- [ ] Las animaciones se paran con `disableAnimations` y con `reduceMotion` (R11).
- [ ] Prueba de widget del feedback: la señal aparece, se revierte si falla, y lo hace igual en móvil y
      en escritorio.

## 3 bis. Desviaciones aceptadas

Cosas que la guía pide y el cliente aún no cumple, con el motivo. Revisar si el owner cambia de idea.

- **M22, respecto al prototipo:** las cinco desviaciones de `m22-scrobbling.md` §9.8 (línea de estado, ventajas, aviso de
  reintento, «Recently scrobbled» oculta sin datos, y el subtítulo). Se enseñan en el paquete de prueba.
- **M24d, estado `e` de la pantalla 02 (duplicados), apuntado por el agente que la implementó:** el aviso de
  «Undo» tras descartar un par **se cierra solo a los 5 s**, y **R5 dice que un aviso con acción no se cierra
  solo**. Se acepta porque lo pide la maqueta y §1 de `m24d-merge.md`, y porque la acción es **reversible por
  otra vía**: el par descartado se puede restaurar desde la sección «Dismissed». O sea que perder el aviso no
  deja al admin sin salida, que es lo que R5 protege. **Si la sección «Dismissed» no se implementa (depende de
  Q2), esta desviación deja de estar justificada** y el aviso tendría que dejar de cerrarse solo.
- **M24d, esqueleto de carga de 02:** es **estático**, sin movimiento (R6/R7), igual que el resto de esperas
  del cliente. Misma carencia anterior a M15 que ya recoge la entrada de R7 de abajo. Lo mismo vale para el
  anillo de «Undoing…» de la pantalla 05.
- **M24d, el aviso «Merged into {B}» con «Undo» (pantalla 05a):** se cierra solo a los **8 s**, la duración
  estándar de un aviso con acción en este cliente, y **R5 dice que un aviso con acción no se cierra solo**.
  Misma justificación que la entrada de 02 de arriba: **la acción es reversible por otra vía** —el merge se
  puede deshacer desde el registro, donde además el bloqueo deja **marca persistente**—, así que perder el
  aviso no deja al admin sin salida. **La marca persistente de un error sí se cumple**, en el registro.
- **M24d, hueco conocido de 05, apuntado por quien la implementó:** si el admin **sale del registro mientras
  un undo está en vuelo**, ese undo no relee la lista de candidatos, porque su controlador ya está destruido.
  El par no reaparece hasta un refresco manual. No es pérdida de dato —el undo sí ocurre— y se acepta por
  ahora; si molesta, el arreglo es lanzar la relectura desde el contenedor y no desde el controlador de la
  pantalla, como ya se hace con el «Undo» del aviso.
- **R7:** «Waiting to start» y las demás esperas de la cola son **sólo texto, sin animación**. La
  carencia afecta a todos los estados de espera y es anterior a M15. Una pieza aparte añadirá
  movimiento a todos si el owner lo quiere.
- **R8:** el anuncio de una rotación dice «Downloads next» y no la **posición numérica** nueva. Lo que
  importa al usuario es la posición relativa: la siguiente de su lote. **Decidido por el owner
  (D-244, 2026-10-25): se queda así.**
- **Carátulas (R7/R11), decidido por el owner (D-246, 2026-10-25):** mientras carga una carátula se ve su
  BlurHash con una línea brillante que se para a los 5 s como mucho. Con movimiento reducido no hay línea,
  así que «cargando», «tarda» y «falló» se ven igual: el BlurHash quieto. Se acepta porque el BlurHash ya
  representa la portada y una carátula que no llega no impide nada. Detalle en
  `docs/discovery/artwork-loading-proposal.md` §3.

  **Cómo lo concreta M27** (`docs/specifications/m27-artwork.md` §3.5 y §3.6, aprobada en D-248; añadido
  el 2026-10-25). Es lo que hay que cumplir al tocar una carátula:
  - **Qué se pinta en cada estado:**
    - id que el almacén no conoce, `artwork` nulo o sin BlurHash: las **iniciales** (D-41);
    - `pending` con BlurHash: el **BlurHash** (D-245);
    - portada lista: la portada, con un **fundido de 200 ms** sobre el BlurHash;
    - `unavailable`, o la portada tarda o falla: **BlurHash quieto** si lo hay; si no, iniciales. Nunca
      se vuelve del BlurHash a las iniciales (D-246.3).
  - **La línea brillante** [propia]: aparece a los **300 ms** si la portada no ha llegado; es una pasada
    lineal de **1200 ms** con una pausa de **400 ms**, invertida en RTL; se apaga al llegar la portada,
    con el `404` del *fetch-through* o a los **5 s** como mucho, y **no se vuelve a encender** en los
    reintentos ni ante un `429`. Sin tiempo mínimo visible (O2): la portada sale en cuanto llega, aunque
    corte la pasada a medias.
  - **Movimiento reducido (R11, D-246.4):** con `disableAnimations` **o** `reduceMotion` no hay línea
    brillante y la portada sale **en seco**, sin fundido. Tampoco hay fundido si la imagen llega de forma
    síncrona (`wasSynchronouslyLoaded`).
  - **Accesibilidad:** cada carátula va en un `RepaintBoundary` y con `ExcludeSemantics`, y se conservan
    las etiquetas semánticas que hay hoy.

## 4. Lo que hacen las apps de referencia

Las fuentes de Spotify son foros y prensa, porque su sistema de diseño (Encore) no es público. La
**estructura** coincide entre fuentes; los **textos** pueden variar entre versiones.

- **Spotify, «Add to queue»:** sale un mensaje breve de confirmación abajo, sin «Undo» documentado. En
  Android, al deslizar una fila aparece una marca en la propia fila. Los usuarios piden que el mensaje
  se renueve en cada acción en vez de esperar su turno.
- **Descargas en Spotify:** cada pista muestra un círculo que gira mientras descarga y una flecha verde
  al terminar. El estado intermedio es «Waiting to download». No hay «Pause all».
- **Apple Music:** un círculo de progreso por fila, que se va llenando.
- **Steam:** un único botón que alterna entre «Pause all» y «Resume all» al instante, y un estado
  «Queued» distinto de «Downloading».
- **Play Store y qBittorrent:** el estado intermedio («Pending», «Queued») es distinto de la pausa.
- **Material:** el indeterminado lineal va en un solo sentido, con dos tramos que entran y salen
  recortados por los bordes, así que nunca se ve un salto. **GTK** documenta el rebote («a block bounces
  back and forth»).

## 5. Fuentes

Oficiales y de investigación:
- NN/g: heurísticas, tiempos de respuesta, indicadores de progreso, indicadores y notificaciones,
  drag-and-drop.
  https://www.nngroup.com/articles/ten-usability-heuristics/ ·
  https://www.nngroup.com/articles/response-times-3-important-limits/ ·
  https://www.nngroup.com/articles/progress-indicators/ ·
  https://www.nngroup.com/articles/indicators-validations-notifications/ ·
  https://www.nngroup.com/articles/drag-drop/
- Apple HIG: https://developer.apple.com/design/human-interface-guidelines/feedback ·
  https://developer.apple.com/design/human-interface-guidelines/progress-indicators
- Material Components (Android y Web, ProgressIndicator y Snackbar):
  https://github.com/material-components/material-components-android/blob/master/docs/components/ProgressIndicator.md ·
  https://github.com/material-components/material-components-android/blob/master/docs/components/Snackbar.md
- Flutter: https://api.flutter.dev/flutter/material/LinearProgressIndicator-class.html ·
  https://api.flutter.dev/flutter/material/SnackBar-class.html ·
  https://api.flutter.dev/flutter/widgets/MediaQueryData/disableAnimations.html
- Microsoft: https://learn.microsoft.com/en-us/windows/apps/design/controls/progress-controls
- GTK: https://docs.gtk.org/gtk4/method.ProgressBar.pulse.html
- WCAG 2.2: https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html (4.1.3) ·
  https://www.w3.org/WAI/WCAG22/Understanding/use-of-color.html (1.4.1) ·
  https://www.w3.org/WAI/WCAG22/Understanding/pause-stop-hide.html (2.2.2) ·
  https://www.w3.org/WAI/WCAG22/Understanding/animation-from-interactions.html (2.3.3)

Terceros:
- React `useOptimistic`: https://react.dev/reference/react/useOptimistic
- TanStack Query, Optimistic Updates:
  https://tanstack.com/query/latest/docs/framework/react/guides/optimistic-updates
- Spotify:
  - ayuda oficial de la cola: https://support.spotify.com/us/article/play-queue/
  - foros: https://community.spotify.com/t5/Live-Ideas/Queue-Confirmation-Message-Should-Refresh-for-Each-Added-Song/idi-p/7338371 ·
    https://community.spotify.com/t5/Android/Waiting-to-Download/td-p/1124246 ·
    https://community.spotify.com/t5/Android/Download-progress-indicator-is-not-updating/m-p/5224458
- Steam: https://steamcommunity.com/discussions/forum/1/38596747571326537
