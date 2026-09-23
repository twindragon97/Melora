# M0 — Repaso visual del móvil

Fecha: 2026-09-17 · Estado: **M0 aprobado por el owner el 2026-09-23**
`M0.status` = `ACCEPTED` · `UI_GATE` = `PASSED`

> Nota de lectura: este documento nació como la lista de lo que había que
> rehacer del móvil. Se quedó como historia de todo el repaso visual de M0:
> §1-§5 son el diagnóstico de septiembre, §6 el resultado y las desviaciones
> deliberadas (incluidas las de escritorio del 23), §7 la revisión de código y
> §8 la auditoría de seguridad.

El owner probó M0 en Android el 2026-09-17 y lo rechazó visualmente:

> "no hay ningún menú que se parezca al diseño, tiene que ser una versión 1:1 del
> diseño que tienes de referencia"

Este documento recoge la causa, lo que **no** hay que tocar y la lista priorizada
de lo que sí.

---

## 1. Causa

Las pantallas se implementaron a partir de `docs/discovery/ui-map.md`, que es un
**resumen derivado** de los prototipos, en lugar de leer los HTML originales.

`ui-map.md` §4 avisa de ello literalmente —"los detalles finos siguen en el
HTML"— y `.claude/rules/flutter-client.md` fija que la verdad visual son los dos
ficheros de diseño. El resumen basta para saber **qué** pantallas y estados
existen; no basta para saber **cómo** se ven.

Resultado: estructura y comportamiento correctos, acabado de Material genérico.

**Regla para el repaso y para todo lo que venga después:** antes de escribir o
corregir una pantalla, leer su rango de líneas en
`Melora UI-UX Design/Melora App.dc.html`. `ui-map.md` da las referencias `M:Lx`
de cada pantalla y componente; sirve como índice para localizar el rango, no
como sustituto.

---

## 2. Lo que NO hay que rehacer

Esto está cerrado y verificado; tocarlo solo añadiría riesgo:

- `lib/domain/` — modelo, derivación de acciones y proyección de privacidad.
- `lib/state/` — los once controladores, incluida la semántica de `Download all`.
- `lib/mock/` — catálogo determinista y cobertura de estados.
- La navegación: rutas, pilas por pestaña y deep links.
- Los 276 tests en verde. **Deben seguir pasando al terminar el repaso.**

El trabajo es de **presentación**: composición, espaciado, tipografía, cromo y
acabado de cada pantalla.

---

## 3. Defectos observados

Numerados por prioridad. Los tres primeros son los que hacen que la app no se
parezca al diseño; el resto son errores concretos.

### P1 — Transversales, afectan a todas las pantallas

1. **Portadas.** *Corregido el 2026-09-21.* La versión del jueves de esta nota
   pedía añadir carátulas reales, y era un error: **el prototipo no tiene ninguna
   imagen**, dibuja todas las portadas como degradados con dos iniciales. Por
   decisión del owner, M0 las muestra **exactamente como el prototipo**: mismos
   tamaños, degradados, tipografía y radios. Las carátulas reales llegarán con el
   servidor, porque `D-41` las hace servir desde MeloraServer.
   → El problema no es que haya iniciales, es que las actuales no se parecen a
   las del diseño.
2. **Plus Jakarta Sans.** **Resuelto el 2026-09-21**: empaquetada en
   `MeloraClient/assets/fonts/` con sus cinco pesos y la licencia OFL al lado.
3. **Cromo genérico de Material.** `AppBar`, `ListTile`, `Slider`,
   `NavigationBar` y `BottomSheet` se usan tal cual. El diseño tiene sus propias
   cabeceras, filas y barra de navegación.
   → Sustituir por los componentes del design system, y ampliarlo donde falte.

### P2 — Errores concretos

4. **Desbordamiento en los carruseles de Home.** `BOTTOM OVERFLOWED BY 16 PIXELS`
   en *Recently played* y *Quick picks*: las alturas de `_HorizontalSection` se
   calcularon a ojo en vez de sacarlas del diseño.
5. **Texto de marcador visible en la interfaz.** La pantalla de Last.fm muestra
   `[PLACEHOLDER] Last.fm attribution — pending verification by
   integration-researcher before M21`. Ese aviso es una nota **para nosotros**:
   debe vivir en un comentario de código, nunca en pantalla. Hasta que
   `integration-researcher` verifique el texto oficial, no se muestra nada.
6. **Búsqueda: la lista de recientes queda cortada** bajo los chips de filtro; se
   ve media fila de "thunderstruck". Problema de scroll y de orden de
   composición.
7. **Mini-player.** Es una barra pegada al borde; el diseño lo define como
   píldora flotante **por encima** de la barra de navegación, con barra de
   progreso de 3 px (`M:L692-705`).
8. **Saludo de Home fijo.** Siempre dice "Good morning" porque no se resuelve
   contra la hora. Con el reloj del mock congelado a las 9:41 debe salir el
   saludo de mañana de forma **deliberada**, no por accidente.
9. **Tarjetas de mix.** El mosaico 2×2 de iniciales resulta ilegible. Hay que
   reproducir cómo lo compone el prototipo, y revisar tamaño
   (212×238 en móvil) y la posición de la insignia.
10. **Botón destructivo.** "Unlink" es un rectángulo rojo a todo el ancho; el
    diseño tiene un destructivo propio.

### P3 — Repaso pantalla por pantalla

Una vez resueltos P1 y P2, recorrer las 28 pantallas de
`m0-client-architecture.md` §9.1 contra su rango en el HTML, comparando
composición, espaciados, radios y tamaños. Es el grueso del trabajo.

---

## 4. Orden de ataque propuesto

1. Portadas como el prototipo y tipografía (P1.1 y P1.2) — cambian el aspecto de todo
   y probablemente resuelvan varios P2 por el camino.
2. Componentes de cromo propios (P1.3).
3. Los P2 restantes.
4. Repaso pantalla por pantalla (P3), en bloques pequeños y contra el HTML.
5. Solo entonces, el escritorio.

**No empezar el escritorio antes de que el móvil esté aprobado.** Es el mismo
error a doble escala.

---

## 5. Decisiones del owner (2026-09-21)

- **Fuente:** empaquetar Plus Jakarta Sans. Hecho.
- **Portadas:** iguales que el prototipo, no carátulas reales ni generadas.

## 6. Resultado (2026-09-22)

Todas las pantallas móviles se rehicieron leyendo el HTML (commits `141015a` y
`90a254e`) y se comprobaron en el emulador Android. `flutter analyze` sin
avisos; 300 tests en verde, incluido un test de humo que construye cada
pantalla rehecha en un móvil de 412×915 sin desbordamientos.

Diferencias con el prototipo que son **deliberadas**, por decisión ya tomada:

- Perfil: las cifras de instancia solo las ve quien puede leer ajustes del
  servidor (`D-03`); no existe "This device" (`D-04`).
- Ajustes y subvistas: sin FLAC, copias offline, avisos de lanzamientos, perfil
  público ni "Share what I play" (§9.4). Cada ajuste vive en un solo sitio
  (petición del owner, 2026-09-22): el idioma, visible pero deshabilitado,
  solo en Appearance, y "Download finished" solo en Notifications, aunque el
  prototipo repite ambos en Settings.
- Mini-player: la barra de progreso se separa 12 px de los lados y 9 px del
  borde inferior, con extremos redondeados; el prototipo la lleva de borde a
  borde (petición del owner, 2026-09-22).
- Reproductor: "Add to playlist" y "Queue" van a 32 px de los controles y el
  bloque se centra bajo la cabecera; el prototipo los ancla al fondo y en
  móviles altos dejaba un hueco grande (petición del owner, 2026-09-22). En
  móviles bajos la portada encoge para que todo quepa.
- Barra de navegación: iconos de casa, lupa, pila, descarga y persona en lugar
  de los cuadrados y círculos del prototipo, con el mismo estado activo
  (contorno blanco de 2 px y relleno de degradado azul-rosa) (petición del
  owner, 2026-09-22).
- Hero de listas: "Download all" desaparece si no tiene nada que pedir, y
  "Shuffle" es un interruptor (el mismo aleatorio del reproductor) que decide
  el orden de "Play", en lugar de una acción que reproduce barajado
  (petición del owner, 2026-09-22).
- Administración: sin "Library and scanning" (`D-16`) ni copias de seguridad.
- Last.fm: las ventajas son las de `D-14`; sin atribución hasta que se
  verifique el texto oficial (`D-50`).
- Importación de Spotify y editor de playlists no existen en el prototipo
  móvil: se componen con sus piezas (cabecera, cajas de campo, grupos, filas).

Errores encontrados y corregidos por el camino: cuatro textos con la variable
perdida ("Listener since ", " match"…), invitaciones caducadas contadas como
pendientes, e iniciales visibles detrás del ecualizador de la pista que suena.

**Estilo móvil aprobado por el owner el 2026-09-22.** Siguiente paso: el
escritorio, **solo cuando el owner lo autorice**. El escritorio no se
empieza hasta que lo apruebe (§4).

### Desviaciones de escritorio (2026-09-23)

Probando la versión de Windows, el owner pidió estas cuatro. Las tres primeras
son ajustes a una ventana real; la cuarta se aparta del prototipo a propósito.

- **Nada de animación al cambiar de pantalla.** La transición por defecto de
  Material deja 300 ms la pantalla anterior superpuesta sobre la nueva.
- **Columnas acotadas.** Ajustes y sus subvistas fijan su ancho (1200 px) y
  dejan de estirarse: el prototipo está dibujado sobre una ventana de 1440,
  donde esos bloques ya llenan el hueco, y maximizados dejaban un vacío más
  ancho que el propio contenido. A 1440 no cambia nada. El resto de pantallas
  —Inicio, Búsqueda, Biblioteca, detalle— sí ocupan todo el ancho.
- **Tamaño mínimo de ventana: 1000×760.** Medido, no elegido a ojo. El ancho
  lo marca el shell, que se desborda por debajo de 820; el alto lo marca la
  tarjeta de acceso, que necesita ~708 px para enseñar entera la pantalla de
  conexión (por debajo se cortaba "Scan QR code"). No se sube más a propósito:
  con 1100 y 1280 de ancho como cortes, un mínimo mayor dejaría el sidebar de
  iconos y el panel superpuesto como código inalcanzable (`D-22`). Lo impone
  el runner de Windows (`windows/runner/win32_window.cpp`, `WM_GETMINMAXINFO`).
- **Artistas en Biblioteca**: nombre centrado bajo el círculo y sin la línea
  "Artist" debajo. Esto en realidad *acerca* la app al prototipo
  (D:L533-535); la rejilla estaba reutilizando la ficha de álbum.
- **Una sección por fila.** El prototipo pone dos secciones en la misma fila
  en dos sitios —Home con "Quick picks" y "Recently played" (D:L152-215), y
  el reposo de Búsqueda con recientes y Browse (D:L235)—. En una ventana real
  se lee como si la pantalla estuviera partida en dos, así que ambas se
  apilan. De paso, Home y Búsqueda se leen igual en móvil y en escritorio.

---

## 7. Revisión de código de M0 (2026-09-22)

Revisión con el agente `code-reviewer` sobre el cliente completo: los trece
controladores de `lib/state/`, enrutado, capas e imports, y barrido de
temporizadores, `dispose`, casts y literales. No encontró nada catastrófico:
no hay red, ni audio, ni secretos, ni código que prepare backend; `domain/` es
Dart puro; ningún `Platform.` fuera de `layout_resolver.dart`; y todos los
`TextEditingController`, `FocusNode` y `AnimationController` se liberan.

### Corregido

| # | Qué era | Dónde |
|---|---|---|
| F1 | El pulso de progreso simulado (`Timer.periodic`) no se cancelaba nunca: seguía latiendo tras desecharse el contenedor y llamaba a un `Notifier` muerto | `state/downloads_controller.dart` |
| F2 | **Cerrar sesión no borraba los datos privados**: "me gusta", playlists, historial, descargas, cola, Last.fm, preferencias y última búsqueda sobrevivían y los veía quien entrara después (`D-03`, `D-83`) | `state/session_controller.dart` |
| F3 | Una pista fuera del catálogo (duración cero) entraba en bucle infinito a 1 Hz con `RepeatMode.one` | `state/playback_controller.dart` |
| F9 | `/import/spotify` estaba registrada en dos ramas; entrar desde Biblioteca cambiaba de pestaña | `app/routing/mobile_router.dart` |
| F10 | `go` dentro de una rama vaciaba su pila: tras crear una playlist, el "atrás" saltaba a Home | `app/routing/navigate.dart` (nuevo), editor de playlists, menú de pista |
| F11 | Un id de álbum colgante reventaba dentro de `build` | `features/home/home_screen.dart` |
| F12 | Comentario que describía un hueco de dominio ya inexistente | `state/session_controller.dart` |
| — | **Encontrado al escribir las pruebas**: en móvil, "Nueva playlist" caía en "esta playlist no existe", porque `/playlist/new` lo capturaba el `/playlist/:id` de otra rama | `app/routing/mobile_router.dart` |

Cada uno tiene su prueba de regresión, y todas fallan contra el código
anterior. Cobertura de navegación nueva: `test/navigation/routes_test.dart`
(todas las rutas de los dos shells, y que ninguna acabe en una pantalla de "no
se encuentra"), `back_stack_test.dart` y `desktop_history_test.dart` (F6).

### Revisado y descartado

- **F4** — `QueueController.removeAt` sobre la pista en curso deja la cola y el
  reproductor descoordinados, pero la interfaz solo permite quitar entradas de
  "Next up", nunca la que suena, y el comportamiento está probado. Se documentó
  el acoplamiento en el método en vez de cambiarlo.
- **F5** — Las solicitudes de descarga terminadas siguen en la lista del
  usuario a propósito: Descargas es "lo que he pedido", no "lo que está
  corriendo ahora".

### Deuda aceptada, antes de escribir código de M1

- **F7** — 55 literales `Color(0x…)` en `features/shell/desktop_shell.dart`
  (155 en todo `lib/` fuera de `app/theme/`) incumplen la invariante de que el
  color vive en `app/theme/`. Migrarlos ahora tocaría el acabado que el owner
  está a punto de probar, así que se hace después de la prueba de aceptación.
- **F8** — `desktop_shell.dart` tiene 2109 líneas y mezcla cromo de ventana,
  barra de título, sidebar, panel derecho y mini-reproductor. Hay que partirlo
  como ya está partido el móvil.

Queda pendiente pasar `security-auditor` sobre el material de sesión y la
proyección de privacidad de `D-83`, con foco en F2.

---

## 8. Auditoría de seguridad de M0 (2026-09-22)

Con el agente `security-auditor`, sobre material de sesión, proyección de
privacidad y límites de entrada.

**Limpio:** ni red, ni disco, ni telemetría, ni SDK de terceros en `lib/`; el
único `dart:io` es el de `layout_resolver.dart`. Nada con pinta de secreto real
en `lib/mock/`; Last.fm no guarda token ni session key, solo el nombre de
usuario. La proyección de `D-83` falla cerrada por las cinco vías revisadas
(estado, progreso, resumen agregado, búsqueda y solicitantes). `D-28` se cumple:
ninguna sesión guarda IP ni ciudad, tampoco en el mock.

### Corregido

| Sev | Qué era | Dónde |
|---|---|---|
| Alta | La limpieza de cierre de sesión no alcanzaba a los mixes y recomendaciones: `ref.read` no crea dependencia y esos providers no son auto-dispose, así que el siguiente usuario veía la personalización del anterior **junto a** la tarjeta "vincula Last.fm" | `state/session_controller.dart` |
| Media | **Los solicitantes del mock usaban el nombre de usuario (`joel`) y las pantallas proyectan con `User.id` (`user-joel`)**: nadie era nunca solicitante de sus propias descargas. No se notaba porque el rol `owner` ve la cola global igualmente; con rol `listener` las descargas propias se veían como ajenas | `mock/mock_catalog.dart`, `state/downloads_controller.dart` |
| Media | El rango privado de `D-48` se comprobaba con `startsWith` sobre el texto del host, así que `http://10.0.0.1.attacker.com` pasaba por red local y se aceptaba sin cifrar | `state/session_controller.dart` |
| Media | Una dirección sin esquema se daba por segura por defecto; ahora se normaliza a **https** explícito antes de decidir nada | `state/session_controller.dart` |
| Baja | El panel de estados de demostración (rol forzado, secciones en error) sobrevivía al cierre de sesión | `state/session_controller.dart` |
| Baja | La URL de importación no se validaba: se aceptaba cualquier cadena. La regla pasó a `domain/spotify_import.dart` y ahora la usan la búsqueda, el controlador y la pantalla, que avisa bajo el campo | `domain/`, `state/import_controller.dart`, pantalla de importación |

El identificador de solicitante ya no es una constante: sale de la sesión
iniciada, que es lo que pedía "multiusuario desde el principio".

### Revisado y descartado

- **Rutas de administración sin guarda.** `admin_screen.dart` ya comprueba los
  permisos y, sin ellos, enseña un aviso que **no revela** qué contiene la
  sección. Añadir además un `redirect` en el router habría metido una
  dependencia `app/ -> features/` a cambio de nada.

Quedan como deuda las dos de calidad de §7 (literales de color y tamaño de
`desktop_shell.dart`).
