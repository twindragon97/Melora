# M30 · Apariencia: tema claro e idioma español (ficha de implementación)

Milestone pedido por el owner el **2026-12-01**, justo tras el APROBADO de M25 (D-407). Decisiones suyas en
**D-408**. Reúne cuatro cosas que él pidió juntas, y las reúne **a propósito**: tres de ellas obligan a mirar cada
pantalla, y mirarlas una vez en cuatro combinaciones es más barato que dos veces en dos.

## 0. Lo medido antes de planificar, que es lo que decide el coste

Todo contado el 2026-12-01 sobre `47b41db5`, con `grep -rno` sobre `lib`:

| hecho | número | consecuencia |
|---|---|---|
| usos directos de `AppColors.` | **1530** en **117** ficheros | la app pinta con constantes de compilación |
| usos de `Theme.of(context)` | **0** | **no hay ningún punto por donde cambiar el tema hoy** |
| usos directos de `AppStrings.` | **2243** en **124** ficheros | mismo patrón para el texto |
| cadenas declaradas | **1498** (`app_strings.dart`, 3506 líneas) | el volumen de la traducción |
| infraestructura i18n | **ninguna** | ni `flutter_localizations`, ni `intl`, ni delegates, ni `supportedLocales` |
| líneas `const` con `AppColors.` | **38** | el obstáculo real del cambio de patrón |
| líneas `const` con `AppStrings.` | **85** | ídem |

**La asimetría que hace esto viable, y que no se ve sin contar:** los usos son 1530 y 2243, pero los que están
dentro de una expresión `const` son **38 y 85**. O sea que el patrón se puede cambiar **sin tocar los call sites**,
salvo ese ~3% al que hay que quitarle el `const`.

**Lo que esto NO es.** No es «activar el tema claro»: `MeloraTheme._build` fija `brightness: Brightness.dark`
(`melora_theme.dart:23`) y `AppColors` no tiene ninguna paleta clara. Y el HTML de diseño —fuente visual de verdad
según `CLAUDE.md`— **sólo tiene oscuro**.

**Y «Reduced motion» YA EXISTE** (`settings_screen.dart:710`, con `Preference.reducedMotion` usado en 6 sitios). Lo
que falta, y es lo que el owner pidió, es **la explicación de qué hace**. Es la única de las cuatro peticiones que no
abre trabajo de arquitectura.

## 1. Lo que dijo la investigación sobre Spotify, porque la regla lo exige

`look-at-spotify-first.md` obliga a mirar Spotify antes de inventar. Resultado, con su fuente:

**Spotify NO tiene tema claro oficial.** La petición lleva años abierta en su foro de ideas y la respuesta ha sido
que no. Todo lo que circula son soluciones de terceros: una extensión de Firefox para el reproductor web, CSS
propio, `spicetify`, o invertir colores desde el sistema operativo.

**Consecuencia para esta ficha, dicha como corresponde:** aquí **no hay referencia que copiar**, así que la paleta
clara es **una decisión de diseño propia** y se dice como propia. Quien sí tiene tema claro es **Apple Music** y
**YouTube Music**, y ésos son la referencia de *estructura* (tres opciones con «Automático»), no de color.

Fuentes: [hilo de ideas de Spotify](https://community.spotify.com/t5/Live-Ideas/All-Platforms-Light-Mode-option/idi-p/730341/highlight/true) ·
[extensión de terceros](https://addons.mozilla.org/addon/spotify-light-mode/) ·
[tema CSS de terceros](https://github.com/najafi-saeed/spotify-theme)

## 2. Decisiones del owner (D-408)

1. **Tema: Oscuro, Claro y Automático**, siguiendo el ajuste del sistema.
2. **Español de España con tuteo.** Es el trato de Spotify y YouTube Music en España y encaja con el tono corto y
   directo que ya tienen los textos en inglés.
3. **La paleta clara la propongo yo y él la aprueba**, derivada de la oscura, conservando la identidad (el degradado
   azul→magenta se queda) y con **contraste AA comprobado** en cada par texto/fondo. Se le enseña **en el emulador
   sobre pantallas reales** antes de extenderla a todas.
4. **El idioma sigue al del sistema**, y se puede forzar desde Apariencia.

## 3. El problema de arquitectura, que necesita ADR antes de código

El patrón actual —`static const Color` y `static const String` leídos directamente— no puede cambiar en caliente.
Hay dos salidas y **no son equivalentes**:

- **La idiomática de Flutter:** `Theme.of(context)` y `AppLocalizations.of(context)`. Obliga a tocar **los 1530 y
  2243 call sites**, y además a tener `BuildContext` donde hoy no lo hay.
- **La pragmática:** convertir los miembros en **getters** que leen el modo y el idioma activos, dejando
  `AppColors.page` y `AppStrings.actionPlay` **escritos igual** en los 124 ficheros. Cuesta quitar el `const` en las
  ~123 líneas medidas.

**Lo que hay que resolver en el ADR, y es el riesgo real de la opción pragmática:** un getter que lee estado global
**no provoca reconstrucción**. Cambiar el tema no repintaría nada hasta que algo reconstruyera por otro motivo. La
salida es reconstruir desde la raíz al cambiar (el estado vive en un provider y la raíz lo observa), y eso hay que
**medirlo**, no suponerlo: si el parpadeo al cambiar es feo, la decisión cambia.

**ADR pendiente:** patrón de temas e i18n, con esa medición dentro. No se escribe código de producción antes.

## 3.bis Lo que A1 y A1b descubrieron, y que cambia el plan (2026-12-01)

Tres hallazgos de las dos primeras piezas, los tres **medidos**, y los tres cambian lo que había escrito arriba.

### 3.bis.1 «Reduced motion» no hacía nada, y el arreglo resultó ser más barato que mi plan

El interruptor se guardaba y **ningún sitio lo leía**: las ~27 pantallas obedecían al ajuste del **sistema**, con
**30 copias** inlineadas del mismo comprobante. Yo planifiqué convertir los 30 sitios. El diseño que salió es mejor:
**`ReducedMotionScope`** se monta **una vez** en el `builder` de `MaterialApp.router` y, si la preferencia está
activa, fuerza `MediaQuery.disableAnimations` sobre todo el árbol. Así **los 30 sitios ya obedecen sin tocarlos**, y
también los widgets del propio framework.

**Consecuencia para el ADR (A0), que se simplifica:** el riesgo que yo había marcado como bloqueante —«un getter que
lee estado global no provoca reconstrucción»— **ya tiene solución probada en el árbol**: un `ConsumerWidget` alto que
observa la preferencia y propaga por herencia. El tema y el idioma pueden seguir el mismo patrón.

**Y lo que queda de A1b-2 es limpieza, no arreglo.** Medido después: de los 29 comprobantes que quedan, **29 usan la
forma completa**. El único que parecía incompleto es **un comentario** (`download_progress_bar.dart:82`), y es
correcto. Así que sustituirlos por `isReducedMotion` no cambia ningún comportamiento: vale por la duplicación, no
por un defecto.

### 3.bis.2 BLOQUEANTE: las preferencias no se guardan, y el tema las necesita

Medido en el emulador: el interruptor se enciende, se reinicia la app y **vuelve a salir apagado**. No es un
defecto nuevo — lo dice el propio `preferences_controller.dart`: *«En M0 viven en memoria; con el servidor se
persistirán por usuario»*. **Las cuatro** preferencias se olvidan al cerrar.

**Por qué esto bloquea M30 y no es un extra:** un selector de tema que vuelve a oscuro en cada arranque no sirve, y
el de idioma igual. Así que persistir pasa a ser **requisito previo**, antes del mecanismo.

**Decisión del owner (D-409): guardar en el aparato ahora, y el servidor más adelante.** Es además lo correcto para
tema e idioma, que son **de este aparato**: el móvil puede querer oscuro y el escritorio claro.

### 3.bis.2b Lo que la primera versión de A2-0 enseñó sobre revisar a los agentes

La primera entrega guardaba con **una sola clave de aparato** compartida entre cuentas y, para que eso funcionara,
**quitaba `invalidate(preferencesControllerProvider)` del cierre de sesión**. Contradice el invariante de `CLAUDE.md`
—*«… y preferencias están acotadas a un usuario»*—. Además dejaba `main()` esperando al almacén seguro **hasta 5 s**
antes de pintar.

**Lo que lo destapó no fue desconfiar, sino leer entero el precedente que el propio informe citaba.** Decía «seguí el
patrón de `PlaylistViewSortStore`», y ese patrón (a) guarda con `playlistViewSortStoreKey(userId)`, **por usuario**, y
(b) **no aparece en `main.dart` ni una vez**: se lee perezosamente. O sea que el precedente contradecía las dos
decisiones que de él se derivaban.

**Y el agente marcó él mismo el cambio no pedido**, que es lo que permitió verlo a tiempo. Sin esa confesión yo habría
comitado una fuga entre cuentas.

**Queda abierto, anotado y sin decidir** (lo marcó el propio informe, y es correcto que lo decida el owner):

1. **La copia del aparato refleja el último cambio de cualquier cuenta** y **no** se borra al olvidar el aparato. Sólo
   gobierna la pantalla de inicio, donde no se muestran ajustes, así que el efecto práctico es pequeño — pero es la
   misma forma de fuga que se acaba de cerrar.
2. **`PreferencesStore.read` no lleva plazo**, a diferencia de `write` y `delete`. El motivo **válido** es que nadie
   espera esa lectura en serie; el otro que se dio —evitar editar 13 ficheros de prueba— es de conveniencia y **no
   sostendría la decisión solo**. Si algún día alguien espera esa lectura, no hay plazo que la corte.

### 3.bis.3 Defecto encontrado de paso: la fila de idioma dice una frase rota y caducada

En pantalla se lee *«Coming soon: more languages once M0 ships English-only text»*: dos fragmentos pegados, y
menciona **M0**, que se entregó hace meses. Lo arregla A4, que es quien toca esa fila — pero queda anotado aquí
porque **es visible para el usuario hoy**.

## 4. Reparto en piezas (una por encargo, `agent-boundaries.md`)

| pieza | qué | por qué en este orden |
|---|---|---|
| **A0** | **ADR** del patrón | ya **simplificado** por 3.bis.1: el repintado está resuelto |
| **A1** | La explicación de «Reduced motion» · **HECHA** (`b6b0db1a`) | |
| **A1b-1** | `ReducedMotionScope` · **HECHA** (`ae6f732d`) | el interruptor ya hace algo |
| **A1b-2** | Sustituir los 29 comprobantes por `isReducedMotion` | **limpieza**, sin cambio de comportamiento. No bloquea |
| **A2-0** | **Persistir las preferencias por usuario** (D-409) · **HECHA** (`b857bde4`) | verificada en el emulador: encendida, app matada, sigue encendida |
| **A2a** | El mecanismo del **tema**, con paleta clara = copia de la oscura · **HECHA** (`71e4526b`) | cero cambio visual, verificado en el emulador |
| **A2a-fix** | «Tardó» deja de significar «no hay credencial» · **HECHA** (`b31aa597`, `0d5a77bb`) | **no era de M30**: defecto viejo que el recorrido destapó |
| **A2b** | El mecanismo del **idioma** | mismo patrón, con la cifra de `const` **medida con el analizador**, no con `grep` |
| **A3** | La paleta clara y el selector de tres opciones, con contraste AA | se le enseña al owner **antes** de extenderla |
| **A4** | `flutter_localizations` + catálogo de dos idiomas, **sin traducir** | el español entra con las cadenas en inglés y se ve que nada se rompe |
| **A5** | Las **1498** traducciones | la pieza larga, y la única puramente mecánica |
| **A6** | **Revisión en el emulador**, cuatro combinaciones | es lo que el owner pidió explícitamente y es la parte cara |

## 4.bis Los diez tokens que el diseño no define en claro (propuesta para B4)

El export del owner da **27** tokens por tema, y `AppPalette` tiene **65**. Diez no tienen equivalente y hay que
juzgarlos. **No los decidí por analogía: miré cómo se usan**, que es lo que fija el criterio.

| token | usos | qué es | valor claro propuesto | por qué |
|---|---|---|---|---|
| `failedLight` | **28** | color de **texto** de error | `#B3253A` | ~5,6:1 sobre blanco: pasa AA |
| `blueNote` | 8 | **texto/icono**, estado elegido | `#1C5DD6` | es el `--blue` claro del propio diseño |
| `keepGreen` | 7 | **texto** «se conserva» | `#0A7F5D` | es el `--green` claro del diseño |
| `desktopChrome` | 7 | cromo de escritorio | `#F1F3F9` | entre `page` y `surface`, como en oscuro |
| `textStrong` | 6 | texto fuerte | `#22263F` | entre `tx1` y `tx2`, más cerca de `tx1` |
| `deleteBullet` | 3 | viñeta destructiva | `#C62339` | |
| `deleteLabel` | 2 | **texto** destructivo | `#B3253A` | mismo criterio que `failedLight` |
| `surfaceSunken` | 2 | superficie hundida | `#EDEFF6` | más oscura que `surface`, como en oscuro |
| `errorSoft` | 1 | error suave | `#C52B3C` | |
| `dangerFill` | 1 | **relleno** peligroso | `#B81F30` | va texto blanco encima: hay que oscurecerlo |

**La distinción que ordena la tabla:** los que son **texto** se oscurecen hasta pasar AA sobre blanco; los que son
**relleno** se oscurecen para que el blanco de encima se lea; los que son **superficie** se derivan de la rampa.
Cuatro de ellos (`blueNote`, `keepGreen`) salen directamente del diseño, así que ésos no son juicio mío.

## 5. Trampas medidas, para que vayan en los encargos

1. **`app_strings.dart` NO se formatea nunca** (`flutter-client.md`): lo incumplieron tres agentes el mismo día.
   Y esta pieza lo va a tocar entero, así que la regla hay que repetirla en cada encargo.
2. **El español ocupa ~20% más que el inglés.** El desbordamiento no es una posibilidad teórica: es el motivo por
   el que el owner pidió la revisión. Las pantallas con texto en botones estrechos son las primeras sospechosas.
3. **`const` retirado no es gratuito:** cada `const` que se quita es una reconstrucción más. Las ~123 líneas hay que
   mirarlas una a una, no con una sustitución masiva — y **nunca con `sed -i` ni heredocs** (`agent-boundaries.md`).
4. **Las pruebas fijan cadenas literales en inglés.** Convertir `AppStrings` en getters no las rompe, pero cambiar
   el idioma activo en una prueba sí. Hay que decidir el idioma por omisión **en las pruebas** y dejarlo fijo.
5. **El tema afecta a las capturas de las pruebas de widget**, que hoy construyen con `MeloraTheme.mobile()`.

## 6. El plan del idioma, escrito para que sobreviva a un corte de sesión (2026-12-02)

El 2026-12-01 la sesión se cortó por el límite de 5 horas y se llevó por delante varios agentes. **Este plan vivía
sólo en la conversación**, así que queda aquí para que cada encargo lo cite en vez de re-derivarlo.

### 6.1 El patrón, fijado por el primer tramo (Inicio)

- **La clave es la cadena inglesa**, no un identificador: `static String get x => AppCatalog.of('…')`. Si no hay
  entrada en la tabla, **se ve el inglés**, nunca un hueco.
- **Las cadenas con valores dentro llevan marcadores en la clave** —`'Ready when you are, {name}'`,
  `'{count} songs'`— y se rellenan después con `replaceAll`. **El inglés que se ve no cambia.**

  **Y esa regla ya ha costado una vuelta, así que va con una advertencia práctica:** al dar cadena propia a los
  recuentos (§6.3.bis 2.bis), el primer intento cambió el inglés de **«1 Queued»** a **«1 queued»** y de
  **«1 Needs your pick»** a **«1 to pick»** — una mejora de redacción, pero un cambio— y **tumbó 29 pruebas** que
  fijaban el texto antiguo en toda la batería. Se revirtió el inglés, se quedó el español, y las 29 volvieron a
  verde solas.

  **Dos cosas que hay que llevar a cada encargo a partir de aquí:**
  - **El agente ejecutó sólo sus ficheros y no vio ninguna de las 29.** Para una cadena que **ya se mostraba**, la
    batería entera es la única medición que vale, y la ejecuto yo.
  - **Antes de recomponer un texto visible, buscar el literal antiguo en `test/`.** Eso habría enseñado las 29
    antes de tocar nada.

  **Y de paso se destapó una prueba tautológica:** la que cubría esa línea construía lo esperado **con la misma
  función que medía** (`'4 ${AppStrings.availabilityLabel(...)}'`), así que habría pasado con cualquier
  concatenación, rota incluida. La nueva fija el texto literal. Van varias pruebas vacuas encontradas en este
  proyecto y **todas tenían esta forma: la expectativa calculada con el código bajo prueba**.

  **Fleco anotado aquí para que no se pierda:** «4 On your server» es inglés raro, con mayúscula a mitad de frase.
  **Se queda como está** porque el encargo del owner es el español; arreglarlo es una mejora aparte.
- **Las funciones de cada sección se convierten DENTRO de su tramo**, no en un tramo aparte al final. Si se dejan
  para después, cada pantalla queda con islas en inglés.
- **Quitar `const` en los sitios de llamada es obligatorio y mi estimación se quedó corta:** dije 40 en toda la
  app y **sólo Inicio pidió 11 en 4 ficheros**, porque `grep` no ve un `const` que envuelve varias líneas. **40 es
  un suelo.** El compilador los señala todos, así que no es una trampa silenciosa, pero sí trabajo.

### 6.2 El orden de los tramos (D-414: las pantallas del owner primero)

1. ~~Inicio~~ + la infraestructura. **HECHO** (T1, con el selector de idioma, que estaba muerto).
2. **HECHO (T2). La estructura compartida**, que no es una pantalla: las **líneas 27-196** — estados de
   disponibilidad, acciones de pista, confianza de coincidencia, primitivas del *design system*, filas y tarjetas,
   y la **navegación**. Sin esto Inicio se sigue viendo a medias, y lo digo **medido sobre la captura**, no a ojo:
   «Only yours» es `sectionOnlyYours` (línea **105**) y las etiquetas de la barra inferior son `navSearch`,
   `navLibrary`, `navDownloads` y `navProfile` (**188-191**), todas dentro de ese rango.

   **Corrección a una versión anterior de este plan:** decía «y lo que va después de la 2865». Eso son unas **660
   líneas** y es un tramo propio, no la cola de éste. Y «Powered by Last.fm» no está ahí: es `lastFmPoweredBy`,
   línea **1607**, o sea que cae en el tramo de Last.fm. **Definir un tramo por un número recordado en vez de
   medido es como se cuelan los tramos imposibles.**
3. **HECHO (T3).** Búsqueda, Biblioteca y sus índices. 4. **HECHO (T4).** Álbum, Artista, Lista.

5. **HECHO (T5).** Favoritos, Historial y Crear/Editar lista — **adelantado al Reproductor a propósito**, porque
   arreglaba el «Actualizado Mon, Oct 5» que se colaba en una pantalla ya dada por hecha.

### 6.2.bis El reparto de lo que queda, MEDIDO (2026-12-02)

Contadas las constantes por sección, no estimadas. **Quedan 1036**, y el tamaño que ya se ha demostrado manejable
en un encargo es de **~60-70** (T3 hizo ~60, T4 hizo 69).

| sección | líneas | constantes | encargo |
|---|---|---|---|
| 17. Descargas | 977-1195 | 42 | **HECHO (T6)** |
| 19-20. Reproductor y Cola | 1195-1244 | 17 | **HECHO (T6)** — §117 C sigue abierto |

**T6, comprobado contra su diccionario (2026-12-03).** Su español sustituyó al nuestro en tres cadenas con el
**mismo inglés**: «Nada en descarga», «Busca una pista…» y «La cola está vacía» (su `queueEmptyTitle` es «Nothing
queued»). Y una adaptada: su `serverNoteSub` nombra «music.melora.io» y el nuestro «your server», así que va su
frase con «tu servidor». **El encargo de T6 no citaba las líneas de su diccionario; los siguientes las citan.**
Quedan **977** constantes; la única `const` en 17-20 es un código del protocolo, no texto.
| 23. Ajustes | 1554-1603 | 23 | T9, con el primer trozo de Perfil |
| 24. Last.fm | 1603-1775 | 70 | **HECHO (T7, 2026-12-03)** — 69; `Last.fm` se queda `const` (marca). Quedan 908 |
| 25. Importar de Spotify | 1775-1908 | 68 | **HECHO (T8, 2026-12-03)** — quedan 841. **Primer choque real de §6.3.bis 2**: la cuadrícula de recuentos (número y rótulo debajo, en líneas separadas) reutilizaba «Failed»/«Needs your pick»/«Not found», que ya son estados de fila («Falló»…), y bajo un número hace falta plural. **Arreglado** con contexto `'count'` (ADR-0045, adenda): Encontradas, Descargadas, Ya en tu servidor, Pendientes, Por elegir, Sin encontrar (nuestra, por aprobar), Fallidas |
| 21-22. Perfil | 1244-1554 | 143 | **dos** encargos. **Primer trozo HECHO (T9, con Ajustes, 2026-12-03)**: 58 convertidas, quedan 783. «Oyente desde» y «En línea» son suyas (`profileMeta`, `online`). Queda de `// Subvistas de perfil` en adelante (~106). **Subvistas HECHAS (T10, 2026-12-03)**: 54, quedan 729; suyas «Nombre visible», «Cambiar contraseña», «Verificación en dos pasos», «Acceso». **Por preguntarle: «Correo electrónico» para Email** (seis entradas). Queda de `editProfileTitle` en adelante (52), que **reutiliza** `'Display name'`. **HECHO (T11, 2026-12-03): Perfil completo**, quedan 677. Suyas: Sesiones activas, Cerrar sesión en todo, Tema, Oscuro/Claro, Reducir movimiento, Licencias de código abierto… «Auto» → «Automático» es nuestra (chip de tema e idioma; **por ver si cabe**) |
| 23. Ajustes | — | 23 | **HECHO (T9)** |
| 1-3. Arranque, Conectar, Entrar, Aceptar invitación | 255-395 | 71 | **HECHO (T12, 2026-12-03)**: 70, quedan 607; el ejemplo de URL sigue `const`. Casi todo literal suyo. El rol no administrador es **«Oyente»** (su `listener`), con contexto `'role'`. Contexto nuevo: `'password'` para Ver/Ocultar. Queda «Reset password sin sesión» (20) |
| Reset password + 27-28 hasta «Bloque B5» | 430-512, 3300-3518 | 73 | **HECHO (T13, 2026-12-03)**: quedan 534. Suyas «Añadida a tus favoritos», «Quitada de favoritos» (su escritorio), «Tus playlists son privadas…». Contextos de número (`'one'`…) fijados en ADR-0045. Queda de «Bloque B5» en adelante (~162) y Administración (366) |
| 27-28 desde «Bloque B5» hasta «M24d 03» | 3611-3790 | 64 | **HECHO (T14, 2026-12-03)**: 61, quedan 473 (`appName`, el atajo `Ctrl K` y `—` siguen `const`). Suyas: Pistas, Formato, Duración, «Busca canciones, artistas, álbumes», `serverSideline`. `'Compare'` ya existe: el tramo siguiente la **reutiliza** |
| M24d 03-04 y 06: comparar y fusionar | 3820-3928 | 61 | **HECHO (T15, 2026-12-03)**: 59, quedan 414; «YouTube Music», «MusicBrainz», «feat.» y el contador `n / 500` siguen como están. **Pendiente:** `_month` (línea ~3985, fechas del registro de fusiones) tiene los meses en inglés fijo: va con el tramo que lo cubre. Por revisar con él: «Conservar esta opción» (Keep this one) |
| M24d 05 hasta el final + 26. Administración, portada | 3958-fin, 2227-2269 | 63 | **HECHO (T16, 2026-12-03)**: quedan 352. `_month` ya sigue el idioma (reutiliza las claves de `historyDateLabel`). Suyas: «Invitar usuario», «Usuarios y accesos», «1 cuenta / {count} cuentas». Contexto nuevo **`'column'`** («Fusión» en la cabecera frente al botón «Fusionar»), añadido a la lista de ADR-0045 tras parar el agente. Queda Administración desde «Registro de auditoría» (línea ~2270, 340) |
| 26. Auditoría, invitaciones, detalle de cuenta | 2277-2478 | 71 | **HECHO (T17, 2026-12-03)**: 66, quedan 286; siguen `const` los cinco códigos `auditOwn…` (eligen frase, no se muestran). Las frases de invitación que pegaban «a/an» + rol son ahora una clave por frase (inglés idéntico, comprobado en el diff). **Fechas pendientes, fuera del tramo:** `_months` de `admin_user_detail.dart:60` (meses en inglés en «joined») y `auditWhen` de `admin_audit_view.dart` (orden «nov 4» en vez de «4 nov»): van con el encargo de formato |
| 26. Invitaciones pendientes, crear invitación, cola | 2577-2767 | 69 | **HECHO (T18, 2026-12-03)**: quedan 217. Suyas: «Cola de descargas del servidor», «La cola del servidor está vacía», «Trabajos por cuenta», «Ajustes de la cola», «Afecta a todas las cuentas», «Invitado». Contexto `Invite@@column`. **Fecha pendiente:** `adminInviteCreatedAt` («Nov 4, 18:12»), al encargo de formato. `adminInvited` no lo llama nadie (ya era así antes de M30) |
| 26. Pausas y avisos de la cola | 2813-2950 | 55 | **HECHO (T19, 2026-12-03)**: quedan 162. Suyas: «Trabajos en paralelo», «Reintentar los fallidos», `admStorageLead`. La estadística «Failed» de la cola del servidor iba a «Falló»: corregida a «Fallidas» (`'count'`). **Clase nueva de trampa, encontrada por el agente:** `serverAdminEntries` era una lista **global `final`** con títulos traducibles, que se habría quedado con el idioma del primer acceso; pasa a getter. Barrido hecho: no hay otra lista o `static final` global con textos |
| 26. Almacenamiento y copias de seguridad | 3004-3212 | 70 | **HECHO (T20, 2026-12-03)**: quedan 92. Suyas: «Última copia», «hace N d» (de «hace 2 h»), «Desactivada» (de su *Off*, en femenino por la copia: **a revisar en pantalla**). Mías a revisar: «Copias de seguridad» como grupo, «Hacer copia ahora», «Copia nocturna», «Caché de Last.fm», «Congelada». Lo que viene del servidor (estado, código, motivo, errores, zona horaria) sale tal cual; los tamaños y las horas, al encargo de formato |
| 26. Ajustes del servidor y «Test» | 3290-3596 | 72 | **HECHO (T21, 2026-12-03)**: quedan **20, todas `const` a propósito** (códigos de conmutación `auditOwn*`, «—», «Español», marcas, URL de ejemplo, atajo). **Con esto el texto está migrado entero.** Suyas: «Proveedores», «Propietario», «hace 1 día». Mías a revisar: «Ajustes del servidor», «Diario de seguridad», «Conservación del registro de auditoría», «Listas de éxitos» (Charts), «Probar», «Ralentizado», «Con límite de peticiones», estados de invitación en femenino. Defectos del inglés y decimales: `improvements.md` §118 C-D |
| Formato | — | — | **HECHO (2026-12-03)**: números con coma decimal y punto de miles desde 5 cifras (`30133cea`). Que 4 cifras vayan sin separador lo indica el [DPD](https://www.rae.es/dpd/números). **El punto es elección nuestra:** la RAE recomienda un espacio fino («12 480») y desaconseja el punto por ambiguo ([DPD, punto](https://www.rae.es/dpd/punto)). Lo decide el owner; fechas cortas «4 nov, 18:12» con una sola fuente de meses (`7ff8dd93`). Las horas `HH:MM` de 24 h valen igual en los dos idiomas y no se tocan |
| Puertas | — | — | **PASADAS (2026-12-03)** sobre `422f8d6f..f09c727a`, en cuatro encargos: mecanismo **BLOCK** (barra lateral congelada, `70d8ecc7`), T1-T11 PASS, T12-T21 PASS y auditoría PASS. La auditoría encontró la suplantación por marcadores, arreglada en una pasada (`7759caa0`, ADR-0045). Los medios están arreglados (`f09c727a`, `350f8737`). **Re-cierre** sobre `f09c727a..350f8737`: revisión PASS y auditoría PASS. Lo abierto, en `improvements.md` §119 |
| Desbordes | — | — | **HECHO (2026-12-03)**: la prueba de humo móvil (16 pantallas) y `routes_test` (57 rutas) corren también en español (`506ef5c1`). La de humo encontró un desborde de 69 px en la espera de la cola del servidor, arreglado con `Expanded`. **Matiz medido en el re-cierre:** la prueba de humo usa la fuente de pruebas, el doble de ancha que Plus Jakarta Sans. Con la fuente real ese texto ocupa 196 px y **no desbordaba** en el aparato, así que el arreglo es defensivo (escala de texto grande, pantallas estrechas). La de humo es **más estricta** que la realidad. `routes_test` sí carga la fuente real, pero no llega a ver ese estado. Re-cierre sobre `350f8737..506ef5c1`: revisión PASS y auditoría PASS |

**O sea unos quince encargos más**, coherente con el «veinte y pico» que le dije al owner. **Administración es un
tercio de todo lo que queda** y va al final porque es lo que él menos mira.

**Y la regla que sale de medirlo:** los tramos se parten **por número de constantes**, no por pantalla. Una
pantalla «pequeña» como Perfil tiene 143.
7. Perfil y Ajustes. 8. Favoritos, Historial, Crear/Editar lista. 9. Arranque, Conectar, Entrar.
10. Last.fm y la importación de Spotify. 11. **Administración al final**: son ~1090 líneas, la sección más grande
    con diferencia, y la que el owner menos mira.

**Los tramos van EN SECUENCIA, nunca en paralelo:** todos editan `app_strings.dart` y `spanish.dart`.

**Cuántos tramos son de verdad, medido en vez de estimado (2026-12-02).** Los tres primeros convirtieron **127**
constantes de 1268, y quedan **1141**. A ese ritmo **no son ocho tramos: son del orden de veinte y pico**. Los
números que lo explican: el tramo 3 gastó **62 llamadas** para ~110 líneas, y **Administración sola tiene ~1090
líneas**, con Perfil en ~310. O sea que los tramos grandes **hay que partirlos por líneas medidas**, no por
pantalla, o se quedarán sin turnos — que es exactamente lo que `agent-boundaries.md` lleva avisando desde M13.

### 6.3 Glosario y lo que NO se traduce

- **La voz la fija el diseño del owner** (bloque `es`, líneas 982-1046 del export móvil): **de tú**, cercana y
  directa. **Si una cadena existe en su diccionario, se usa su palabra literal**, no una propia.
- **Se quedan en inglés:** los **títulos de los mixes** (D-416), y los nombres propios del producto que ya
  conviven en castellano — «Playlist», «Scrobbles», «Last.fm».
- **Ojo con el par que se parece:** las **etiquetas del tipo** de mix sí se traducen («MIX DIARIO»); los
  **títulos** no. Ver D-416.

**Términos fijados, para que diez tramos no los traduzcan de diez maneras.** La voz de los tramos 1 y 2 **está
aprobada por el owner** (2026-12-02) y es la referencia:

| inglés | español | nota |
|---|---|---|
| Home / Search / Library / Downloads / Profile | Inicio / Buscar / Biblioteca / Descargas / Perfil | la barra inferior |
| Queue | cola | |
| Liked songs | Favoritos | coherente con M22b |
| Playlist | playlist | **no** «lista de reproducción» |
| Settings | Ajustes | |
| Mix | mix | el **tipo** se traduce, el **título** no (D-416) |
| Only yours | Solo tuyo | **mía**, no del diseño; aprobada |
| ETA | Quedan | **mía**; aprobada |
| Clear | Vaciar | vale para vaciar búsquedas **y** la cola; el tramo 5 **reutiliza** esta entrada |
| Good evening | Buenas noches | **mía**: su diseño sólo trae un saludo y la app tiene tres |
| Single | Sencillo | **nuestra**, aprobada 2026-12-02 |
| Follow / Following | Seguir / Siguiendo | **nuestra**, aprobada; el estado, como Spotify |
| Saved | Guardado | **nuestra**, aprobada |
| Needs your pick (recuento) | por elegir | **nuestra**, aprobada |
| Failed (recuento) | fallidas | **nuestra**, aprobada |
| Mon, Oct 5 | lun, 5 oct | **nuestra**: abreviado para que quepa igual que el inglés |
| Powered by Last.fm · Sync now · Medium match · None of these | Con tecnología de Last.fm · Sincronizar ahora · Coincidencia media · Ninguna de estas | **nuestras, aprobadas 2026-12-03 con las capturas delante** (también «4 necesitan que elijas», «8 no se pudieron añadir», «Mostrar 30 versiones rechazadas»). Sin ver aún: Reproductor, Cola y la cuadrícula de la importación |
| Owner (rol) · Admin · User (rol) | Propietario · Admin · Oyente | **Propietario aprobado por el owner 2026-12-03**; Admin y Oyente son suyos (`admin`, `listener`) |
| Email | Correo electrónico (campo) · correo (en botones: «Cambiar correo») | **aprobada por el owner 2026-12-03** |
| track / song | pista / canción | **suya** (dlEmptySub, queueEmptySub dicen «pista»). El tramo 6 puso «canción» para *track* en 10 cadenas; corregido antes de comitar (2026-12-03) |

**Las cinco de «nuestra, aprobada» las confirmó el owner el 2026-12-02**, y con un matiz que conviene no repetir:
se las pregunté diciendo «con las capturas delante» y **esas capturas no se las había mandado** — decidió con mi
descripción. Se las envié después, con la oferta de revertir cualquiera. **Antes de pedirle que apruebe algo
visual, comprobar que lo ha visto.**

**Se quedan en inglés, literalmente sin traducir:** los **títulos de mix** (D-416), «Scrobbles», «Last.fm» y
«English» (el nombre del idioma). **«Playlist» NO está en esta lista:** se usa tal cual *porque en español ya se
dice así*, igual que en el diccionario del owner («Tus playlists»), no porque se deje sin traducir. La diferencia
importa: «Playlist» sí tiene entrada en la tabla, los títulos de mix no.

### 6.3.ter Dónde está el español del owner: en TRES sitios, no en uno

Los tramos 1, 2 y 3 citaban **sólo el diccionario de móvil**. Hay dos fuentes más, y el inventario completo está
extraído en **`docs/design/melora-claude-design/traducciones-del-owner.md`** — **cítalo en cada encargo**:

1. El diccionario de **móvil** (`Melora App.dc.html`, `es` en 982-1046).
2. El diccionario de **escritorio** (`Melora App Desktop.dc.html`, `es` desde 888).
3. **110 parejas EN LÍNEA**, fuera de los diccionarios (`s.lang === 'es' ? … : …`), que es la fuente que faltaba y
   cubre ajustes, Last.fm, perfil, historial y la cola — justo los tramos que quedan.

**Lo que costó no tenerlo:** el tramo 3 tradujo «All», «Songs» y «Artists» como propias. **Acertó palabra por
palabra**, pero por casualidad: el owner ya las había escrito. Corregida la atribución en `spanish.dart`.

### 6.3.bis Trampas que descubrió el tramo 2, para los ocho que quedan

1. **La prueba de claves exige un LITERAL dentro de `AppCatalog.of(`.** Un ternario dentro
   (`AppCatalog.of(c ? 'a' : 'b')`) la pone roja a propósito. El ternario va **fuera**:
   `c ? AppCatalog.of('a') : AppCatalog.of('b')`.
2. **`spanishTable` es un `const Map`, así que una clave repetida es un ERROR DE COMPILACIÓN.** A partir del tramo
   3 hay que **comprobar si la clave ya existe** y reutilizar la entrada en vez de añadirla: «Download», «Search»,
   «Settings», «Library», «Play» y «Album» ya están puestas.

   **Pero reutilizar tiene un límite, y la revisión adelantada lo señaló antes de que doliera: una clave inglesa
   admite UNA sola traducción, y el español tiene género y número.** «Saved» → «Guardado» funciona para un álbum y
   **no** para una playlist; «Cancelled» → «Cancelada» para una descarga y no para un pedido. Hoy ninguna choca,
   pero la regla de «reutiliza si existe» empuja justo hacia ese choque.

   **La regla completa, entonces: reutilizar SÓLO si el español sirve igual en género y número.** Si no sirve,
   **se para y se avisa**, no se fuerza ni se duplica la clave. Cuando aparezca el primer choque real se decidirá
   el mecanismo de desambiguación —la revisión propone un parámetro de contexto en `AppCatalog.of` que la prueba de
   claves sepa leer— **pero no se inventa antes de tener el caso**, que es como se añaden mecanismos que luego
   nadie usa. **El caso llegó en el tramo 8 y el mecanismo existe desde el 2026-12-03** (ADR-0045, adenda):
   `AppCatalog.of('Failed', context: 'count')`. Un tramo que necesite otra traducción para el mismo inglés usa
   contexto, no fuerza la reutilización.

2.bis. **Un recuento NO es una etiqueta de estado, aunque el inglés lo disimule.** `_summaryLine` pegaba un número
   a la etiqueta de la fila y en español salía **«3 Falló»**, **«1 Elige una versión»**, **«2 Cancelada»**. En
   inglés («3 Failed») se sostenía, y por eso llevaba ahí desde siempre sin molestar. **Los recuentos llevan cadena
   propia con singular y plural**, como `artistAlbumCount`. Lo encontró la revisión adelantada, no una prueba:
   **ninguna cubría la frase compuesta**.
3. **Un `const` que se quita no es sólo para que compile.** Varias listas (`_sidebarEntries`, `_tabs`,
   `_primaryActionLabels`) se evaluaban **una sola vez**, así que **no se actualizarían al cambiar de idioma con la
   app abierta**. Convertirlas en getters arregla un defecto, no sólo un error del compilador.
4. **Un valor por omisión de parámetro no puede ser dinámico.** El patrón que funcionó (`restricted_state.dart`):
   el parámetro pasa a `String?` y se resuelve con `?? AppStrings.…` dentro del `build`, dejando el constructor
   `const`.
5. **Verificar las atribuciones «del diseño», no creerlas.** El tramo 2 marcó «Only yours» → «Solo tuyo» como
   sacada del diccionario del owner, y **no lo es**: su diccionario traduce *«Only you can see this»*, que es otra
   cadena. Comprobé las demás y **cuatro de cuatro eran correctas**, así que fue un caso aislado — pero «viene de
   su diccionario» es justamente la afirmación que me permite no revisar la voz, así que **se comprueba**.

5.bis. **Y el reverso, que es un fallo MÍO y más caro: la regla no es que coincida el INGLÉS, es que sea el MISMO
   ELEMENTO.** Mis encargos pedían el inglés «literal y para el mismo referente», y por eso el tramo 4 **descartó**
   la palabra del owner para la sección de artistas similares: nuestra cadena dice «Fans also like» y la suya
   «Similar artists», así que tradujo «A sus fans también les gusta». Pero es **la misma sección de la misma
   pantalla** —el getter se llama `artistSimilarArtists` y el diseño titula esa sección con `similarArtists`—, así
   que su palabra, «Artistas similares», es la que manda. Y de regalo es **más corta**, que en una cabecera
   importa.

   **Lo que va en los encargos a partir de ahora:** si el **elemento de pantalla** es el mismo pero el inglés
   difiere, **se propone la palabra del owner y se dice que el inglés no coincide** — no se descarta en silencio.
6. **Medir DESPUÉS del último cambio.** El tramo 2 entregó una medición tomada antes de su última edición. No
   rompió nada, pero una medición que no cubre el árbol que se entrega no es una medición.

### 6.3.quater El orden de las palabras se traduce con la PLANTILLA (T5, 2026-12-02)

El tramo 5 resolvió las fechas de una forma que conviene reutilizar, porque el problema no era traducir palabras
sino **reordenarlas**: en inglés «Mon, Oct 5» y en español «lun, 5 oct».

**Cómo:** la clave es la plantilla inglesa `'{weekday}, {month} {day}'` y **el valor español reordena los
marcadores**: `'{weekday}, {day} {month}'`. Los nombres de día y mes son sus propias claves (`'Mon'`, `'Oct'`…).

**Y funciona con la red de seguridad puesta** porque la prueba de marcadores compara **conjuntos, no orden** — una
decisión que su autor justificó en su día y que aquí demuestra para qué servía.

**Lo que esto generaliza:** cuando el español cambie el **orden** de una frase, no hay que partirla ni concatenar
a mano: **se reordenan los marcadores en el valor**. Vale igual para «Encontradas {count} canciones» frente a
«{count} songs found».

**Decisión de forma, por si el owner la quiere otra:** se eligió el formato **abreviado** («lun, 5 oct») y no
«lunes, 5 de octubre», porque ocupa lo mismo que el inglés en una cabecera de móvil. **Cambiarlo es tocar sólo el
español**, no el código.

### 6.3.quinquies Dos trampas más, del tramo 6 (2026-12-02)

1. **La herramienta `Edit` normaliza las comillas curvas** (`“` frente a `“`) según el estilo del fichero, y
   puede cambiar el texto que le pasas **sin avisar**. Y eso choca con la prueba de claves, que lee **el código sin
   resolver los escapes** mientras **la tabla se importa ya resuelta**: o sea que **el código necesita el carácter
   literal**, no el escape. En la tabla da igual.

   **Lo que funcionó:** editar en **dos pasos** — primero sustituir el trozo por un marcador sin comillas
   (`QQ{title}ZZ`) y luego ese marcador por el carácter literal. Y **comprobarlo con `grep`** después: un solo
   `Edit` lo deshace.

2. **Una palabra suelta pegada a otra es una trampa de género.** `needsPickConfidenceLabel` recibía «High» y lo
   pegaba a «Coincidencia», lo que en español daba **«Coincidencia Alta»**, con mayúscula a mitad de frase. La
   solución fue hacer **clave de la frase entera** («High match» → «Coincidencia alta»), lo que además deja al
   traductor decidir el **orden**.

   **El efecto colateral que hay que recoger:** eso dejó **tres getters muertos** (`matchConfidenceHigh/Medium/Low`)
   y sus tres entradas. **Van retirados.** Es la segunda vez en este milestone que un cambio deja código muerto
   —la primera fue `monthlyListenersLabel`—, así que **al cambiar la forma de una cadena, comprobar quién usaba la
   anterior**.

### 6.4 Lo que falta por cerrar del propio mecanismo

- ~~No hay prueba de cobertura de claves.~~ **Hecha** (`test/architecture/translation_keys_match_test.dart`), y es
  la pieza que más va a rentar en los diez tramos que quedan. Comprueba las **dos** direcciones: ninguna clave del
  código sin entrada en la tabla, y ninguna entrada de la tabla sin usar. Vista en rojo en las dos.

  **Tres detalles suyos que conviene conocer antes de confiar en ella:**
  - **No lee línea a línea.** Lee cada fichero entero y parsea el literal carácter a carácter, aceptando comilla
    simple y doble, el prefijo `r`, los escapes y los literales adyacentes que el formateador parte en dos. Eso es
    deliberado: **un `grep` de una línea no ve una clave multilínea**, y en este proyecto esa clase de medición ya
    ha fallado dos veces.
  - **Un `AppCatalog.of(` cuyo argumento no sea un literal la hace fallar**, para que nadie meta una clave dinámica
    sin que se note.
  - **Hay una lista explícita de «inglés a propósito»** —los cinco títulos de mix de D-416 y `English`, el nombre
    del idioma— **con una cuarta prueba que falla si esa lista se queda obsoleta**: si una de ellas desaparece del
    código o recibe traducción, salta. Se mantuvo la lista en vez de sacar esas cadenas de `AppCatalog.of` porque
    así la decisión queda **escrita donde alguien la va a leer**, y revertir D-416 es añadir una entrada y quitar
    una línea.
- **Los números:** `'1 song'` / `'{count} songs'` resuelve el singular, pero nadie ha mirado el **cero** ni la
  concordancia en español más allá de eso.

- **LOS FORMATOS NUMÉRICOS: un caso arreglado y una clase ABIERTA.** Lo encontró el tramo 4 y **no es una
  cadena**: `monthlyListenersLabel` escribía la coma de los miles **a mano**, así que en español salía
  «1,234,567 oyentes al mes» cuando el diseño del owner escribe «12.480». **Arreglado**, con el separador saliendo
  de `AppCatalog.active`.

  **Y aquí me pasé afirmando DOS veces, así que quedan las dos correcciones:**

  1. Escribí que era «el único sitio» y que «la clase está cerrada». **Falso.** Es el único que agrupa **miles**,
     pero hay **al menos seis** que imprimen **decimales** con `toStringAsFixed(1)` —tamaños de descarga,
     velocidad, «44.1 kHz», «1.2 TB»— y **en español el decimal es coma**. La clase sigue **abierta**.
  2. **Peor: lo arreglé en código MUERTO y lo conté como un defecto visible resuelto.** `monthlyListenersLabel`
     **no lo llama nadie en `lib/`** — sólo la prueba que escribió el propio tramo 4. Y no es un descuido
     pendiente de cablear: **D-52/D-32 ya decidieron que el cliente no muestra ese dato** porque la fuente no es
     fiable, y está escrito en la cabecera de `artist_screen.dart`.

     El «436K» que **sí** se ve en pantalla viene de la ficha de artista **externo** —lo confirman sus dos
     secciones, «Acerca de» y «En tu servidor», que son suyas y de ninguna otra— y el servidor lo manda **ya
     formateado como texto** (`search_responses.dart:456`, `_optionalText`). O sea que es **la misma clase que los
     títulos de mix (D-416)**: texto del servidor que ninguna traducción del cliente alcanza.

     **Desenlace: la función se RETIRÓ.** No tiene sentido mantener un formateador de miles que nadie llama, así
     que se fue junto con su entrada en la tabla y sus dos aserciones. O sea que **el separador de miles ya no está
     «arreglado»: está fuera**, y el único formateo de números que queda en el cliente son los decimales, que
     siguen abiertos.

     **CORRECCIÓN (2026-12-03, tramo 9): esa última frase era falsa.** `AppStrings.compactCount` (Perfil, cifras
     del servidor) **sí** agrupa miles con coma — «12,480», donde el español pide «12.480», como en el propio
     diccionario del owner. Lo encontró el agente del tramo 9 y lo dejó sin tocar, a propósito. O sea que la clase
     abierta es **formato numérico** (miles y decimales), no sólo decimales; se resuelve en un encargo propio.

     **Lo que esto enseña, y es la parte útil:** antes de arreglar algo que un agente reporta como visible,
     **comprobar que se ve**. Un `grep` de quién lo llama cuesta un comando. Yo lo arreglé, escribí la corrección
     del separador en tres sitios y lo conté en un commit — y sólo lo descubrí **mirando la pantalla**, porque el
     número que salía no era el que yo había arreglado.

  **Lo que enseña para los tramos que quedan:** traducir no es sólo cambiar cadenas. **Los formatos** —miles,
  decimales, fechas— también cambian de idioma, y **la prueba de claves no los ve**, porque no hay clave que
  descuadrar. Si un tramo toca algo que imprime un número o una fecha, **se mira aparte**.
