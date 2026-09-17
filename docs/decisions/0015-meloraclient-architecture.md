# ADR-0015: Arquitectura de MeloraClient

- Status: **Proposed**
- Date: 2026-09-16
- Milestone que lo motiva: **M0** (`docs/implementation-plan.md` §4). Se propone conforme a **D-62**
  ("si aparece otro tema que necesite ADR propio, se propone el siguiente número").
- Especificación operativa derivada: **`docs/specifications/m0-client-architecture.md`**.

## Context

Los catorce ADR existentes cubren MeloraServer: identidad canónica, proveedores, persistencia,
trabajos, autenticación, artwork, streaming, tiempo real, runtime, contrato de API, Last.fm, licencia
y personalización. **Ninguno describe el cliente.** M0 consiste precisamente en construir toda la
interfaz de MeloraClient con datos simulados, y eso exige fijar antes cuatro cosas que
`.claude/rules/architecture.md` obliga a registrar en un ADR por ser dependencias o modelos
estructurales: **gestión de estado**, **enrutado**, **selección de shell** y **frontera entre capas**.

Las restricciones ya decididas que condicionan el cliente son:

- **D-07** — v1 soporta Android y Windows; la arquitectura debe admitir más plataformas después.
- **D-17** — móvil con una pila de navegación **por pestaña**; desktop con historial global tipo
  navegador; **deep links desde el principio**; cambiar de ruta no reinicia el reproductor.
- **D-22** — el shell se elige **por plataforma** y esa elección vive en **un único punto**
  (`LayoutResolver`); dentro de desktop hay adaptación al ancho; **el estado de sesión, reproducción,
  cola, usuario y biblioteca está desacoplado del shell visual**.
- **D-15** — vincular o desvincular una cuenta externa **invalida selectivamente** el estado
  dependiente y refresca las pantallas afectadas **sin reiniciar la app**; el patrón debe servir para
  cualquier integración futura.
- **D-82 / D-83** — un modelo común de `TrackList` con estado por pista, `PlaybackState` separado de
  la disponibilidad, y **proyección por usuario** del estado global de adquisición.
- **D-05 / D-24** — la administración vive dentro de MeloraClient y se muestra según permisos
  efectivos, sabiendo que **ocultar en el cliente no es una medida de seguridad**.

## Options considered

### Gestión de estado

1. **Riverpod.** Providers componibles, invalidación selectiva de primera clase (`ref.invalidate`),
   independiente del árbol de widgets, testeable sin `WidgetTester`.
2. **BLoC.** Muy extendido, disciplina de eventos/estados, pero mucho más ceremonial para un cliente
   con ~30 pantallas y bastante estado compartido de solo lectura; la invalidación en cascada de
   D-15 hay que construirla a mano.
3. **`ChangeNotifier` + `provider`.** Lo más simple, pero el estado global de reproducción, cola,
   descargas y sesión acaba en un puñado de notificadores grandes, y la invalidación selectiva
   vuelve a ser manual.

### Enrutado

1. **`go_router`.** Rutas declarativas, `StatefulShellRoute` para pilas por pestaña, deep links y
   enlace con el historial de la plataforma.
2. **`Navigator` imperativo.** Suficiente para el prototipo, insuficiente para D-17: las pilas por
   pestaña y el historial de desktop habría que reimplementarlos.
3. **`auto_route`.** Capaz, pero exige `build_runner`, que este proyecto evita en el cliente.

## Decision

1. **Estado: Riverpod 3** (`flutter_riverpod ^3.3.2`), un `Notifier` por dominio, todos bajo
   `lib/state/`. La invalidación selectiva de **D-15** se implementa con `ref.invalidate` sobre los
   providers derivados, que es el mecanismo nativo, no con un bus de eventos propio.
2. **Enrutado: `go_router ^17.5.0`.** En móvil, un `StatefulShellRoute` con **cinco ramas**, una por
   pestaña, cada una con su pila y su posición de scroll. En desktop, una pila global con atrás,
   adelante, botones laterales del ratón y `Alt+←`/`Alt+→`. Las rutas se declaran una sola vez en
   `app/routing/routes.dart` y admiten deep links desde M0.
3. **Shell: `LayoutResolver` como único punto de decisión.** Resuelve `MobileShell` en Android y
   `DesktopShell` en Windows, y dentro de desktop aplica los cortes de ancho de D-22
   (≥1280 completo · <1280 panel derecho en overlay · <1100 sidebar compacto · mínimo 960×600).
   Ningún otro fichero consulta `Platform.` ni `MediaQuery` para decidir estructura.
4. **Capas con dependencia en un solo sentido:**
   `features/ → state/ → domain/` y `features/ → ui/ → domain/`.
   `domain/` no importa Flutter y contiene el modelo común de `TrackList` de D-82, la derivación de
   acciones a partir de estado más permisos, y la **proyección por usuario** de D-83. Ninguna
   pantalla reimplementa esas reglas.
5. **Sin generación de código** en el cliente: ni `build_runner`, ni `freezed`, ni
   `riverpod_generator`, ni `json_serializable`. Modelos escritos a mano.
6. **Tokens visuales centralizados** en `app/theme/`. Prohibido un color, radio o tamaño literal
   fuera de ahí.

## Rationale

- Riverpod es la única de las tres opciones donde **la invalidación selectiva que exige D-15 es una
  primitiva del framework** y no código propio. Como D-15 pide además que el patrón valga para
  cualquier integración futura, conviene que sea el mecanismo estándar y no una invención de Melora.
- `StatefulShellRoute` cubre literalmente D-17: pila y estado por pestaña en móvil, historial global
  en desktop, con un solo grafo de rutas para las dos plataformas. Lo alternativo es reimplementarlo.
- Un único `LayoutResolver` es la traducción directa de D-22, que prohíbe repartir comprobaciones de
  plataforma por la app. Además es lo que permite añadir después `TabletShell` o `TVShell` sin tocar
  la lógica de negocio.
- La frontera `domain/` sin Flutter es lo que hace que las reglas de D-82 y D-83 —las más fáciles de
  romper por accidente y las de peor consecuencia, porque una de ellas es una fuga de privacidad—
  sean **testeables sin levantar UI** y estén escritas en un único sitio.
- Evitar codegen mantiene el ciclo de edición corto durante M0, que es un milestone de iteración
  visual rápida con el owner, y cumple `.claude/rules/code-style.md`.

## Consequences

### Positive

- El estado compartido vive fuera del shell, así que cambiar de layout, rotar o redimensionar no
  pierde ni duplica sesión, reproducción, cola ni biblioteca (**D-22**).
- Las reglas de disponibilidad, acciones y privacidad tienen un solo dueño y test unitario propio.
- Los deep links funcionan desde M0, así que M20 (importación) y M21 (Last.fm) no tendrán que
  rehacer el enrutado para el retorno de una integración externa.
- La administración se dibuja a partir de permisos efectivos, y como es solo UX, no crea ninguna
  expectativa de seguridad en el cliente (**D-05**).

### Negative / trade-offs

- Riverpod 3 cambió API respecto a 2.x: `Ref` ya no es genérico y `StateProvider` /
  `StateNotifierProvider` son legacy. El código copiado de ejemplos antiguos no compila, y hay que
  vigilarlo en revisión.
- Sin `freezed`, los `copyWith`, `==` y `hashCode` se escriben a mano. Es repetitivo y es una fuente
  real de errores silenciosos en comparaciones de estado; se cubre con tests de dominio.
- `go_router` impone su propio modelo de navegación: los diálogos y hojas que deban sobrevivir a un
  cambio de ruta tienen que decidirse explícitamente como ruta o como overlay.
- M0 introduce un panel de demostración (`M0 demo states`) que es andamiaje y **debe retirarse**
  cuando exista backend real. Queda registrado como deuda explícita.

## Validation / revisit trigger

Se reconsidera esta decisión si:

1. El owner rechaza en el `UI_GATE` la estructura de navegación, y la corrección exige un modelo de
   rutas distinto del de `go_router`.
2. Al conectar el backend real (M2 en adelante) resulta que la invalidación de Riverpod no basta
   para el flujo de eventos SSE de ADR-0009 y hace falta una capa de sincronización propia.
3. El coste de mantener `copyWith`/`==` a mano supera al de introducir `build_runner`, medido en
   errores de comparación de estado detectados en revisión o en tests.
4. Aparece un tercer shell (tablet, TV o desktop táctil) y `LayoutResolver` por plataforma deja de
   ser suficiente, momento en el que D-22 ya previó pasar a una estrategia híbrida.

## Pendiente de confirmación del owner

Recogido también en `docs/specifications/m0-client-architecture.md` §13. No bloquea M0:

1. Empaquetar la fuente **Plus Jakarta Sans** (SIL OFL) en `assets/fonts/` para fidelidad
   tipográfica. Mientras tanto se usa la fuente del sistema con los mismos pesos y tamaños.
2. **Idioma de la UI.** M0 entrega inglés, centralizado en un catálogo de textos preparado para
   añadir castellano.
3. **Cromo de ventana en Windows.** El prototipo dibuja semáforos de macOS; M0 usa el cromo nativo
   de Windows.
