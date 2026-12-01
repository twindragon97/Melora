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

## 4. Reparto en piezas (una por encargo, `agent-boundaries.md`)

| pieza | qué | por qué en este orden |
|---|---|---|
| **A0** | **ADR** del patrón, con la medición del repintado | nada depende de menos cosas, y todo lo demás depende de él |
| **A1** | La explicación de «Reduced motion» | es lo único entregable sin el ADR; cierra ya una de las cuatro peticiones |
| **A2** | El mecanismo: provider de tema + idioma, raíz que reconstruye, los ~123 `const` retirados | sin paleta ni traducción todavía: sólo que **se pueda** cambiar |
| **A3** | La paleta clara y el selector de tres opciones, con contraste AA | se le enseña al owner **antes** de extenderla |
| **A4** | `flutter_localizations` + catálogo de dos idiomas, **sin traducir** | el español entra con las cadenas en inglés y se ve que nada se rompe |
| **A5** | Las **1498** traducciones | la pieza larga, y la única puramente mecánica |
| **A6** | **Revisión en el emulador**, cuatro combinaciones | es lo que el owner pidió explícitamente y es la parte cara |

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
