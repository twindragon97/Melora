# ADR-0045: Patrón de tema e idioma en el cliente (M30)

- Status: **Proposed (2026-12-01)**. Decisiones de producto que lo enmarcan y que **no** se reabren aquí:
  **D-408** (tres opciones de tema con «Automático»; español de España con tuteo; la paleta la propone Claude y la
  aprueba el owner; el idioma sigue al del sistema) y **D-409** (las preferencias se guardan por usuario en el
  aparato, no en el servidor).
- Date: 2026-12-01
- Origen: `docs/specifications/m30-appearance.md`.
- Enmienda: adenda del 2026-12-03 (contexto en el catálogo), al final. Es el primer ADR que fija cómo se resuelven colores y textos en `MeloraClient`.
- Marcas: **[DECISIÓN]** es firme; **[RIESGO]** es un coste aceptado con su disparador de revisión.

## Context

M30 añade un tema claro y el español. Lo que hace que esto sea un ADR y no un ajuste son seis números, todos
**medidos** el 2026-12-01 sobre `47b41db5` y verificados por mí, no estimados:

| hecho | número |
|---|---|
| usos de `AppColors.` | **1530** en **117** ficheros |
| usos de `Theme.of(context)` | **0** |
| usos de `AppStrings.` | **2243** en **124** ficheros |
| cadenas declaradas | **1498** |
| infraestructura i18n (`flutter_localizations`, `intl`) | **ninguna**, ni transitiva |
| líneas `const` que usan `AppColors.` / `AppStrings.` | **38** / **85** |

**El hecho central: la app pinta y escribe con constantes resueltas en compilación, y no consulta el tema ni una sola
vez.** Hoy no existe el punto por donde cambiar ninguna de las dos cosas.

**La asimetría que decide el ADR:** la inmensa mayoría de esos 1530 y 2243 usos **no hay que editarlos**: basta con
cambiar cómo se resuelve el token. Lo que sí hay que tocar es cada sitio donde el valor se congelaba en compilación.

> **CORRECCIÓN (2026-12-01, medida al ejecutar A2a).** La primera versión de este ADR decía «**38 y 85** líneas», y
> era **falso por un factor de diez**. Medido sobre el diff real de A2a: se retiraron **393** `const`, en ~75
> ficheros, y de ellos **sólo 38** tenían `AppColors.` en la **misma línea** — que es exactamente lo que mi `grep`
> contaba.
>
> **Por qué el recuento engañaba, que es lo que hay que recordar:** `const` **se propaga hacia abajo**. En
> `const Column(children: [ … AppColors.x … ])` la palabra está muchas líneas por encima del color, y además había
> **39 `static const TextStyle`** en `AppTypography` y degradados `static final` que capturaban color. Contar
> coincidencias en una línea no mide la constancia de nada.
>
> **La cifra para los textos (85) está viciada por el mismo motivo** y no debe usarse para estimar la pieza del
> idioma: hay que medirla con el analizador, no con `grep`.

Y dos medidas más que abaratan la decisión, tomadas antes de elegir:

- **0 pruebas *golden*.** No hay capturas de referencia que rehacer, que era el coste grande de cambiar colores.
- **201 de 457 ficheros de prueba construyen el tema por la fábrica `MeloraTheme`**, y sólo **8** tocan `AppColors`
  directamente. Si la fábrica sin argumentos sigue significando «oscuro», esas 201 no se enteran.

### El precedente que ya existe en el árbol

`ReducedMotionScope` (M30 A1b-1, `ae6f732d`) resolvió el mismo problema para el movimiento reducido: un
`ConsumerWidget` colocado **una vez** en el `builder` de `MaterialApp.router` observa la preferencia y la propaga por
herencia, sin tocar los 30 sitios que la consumen. **Está probado y en producción.** Este ADR generaliza ese patrón.

## Decision

### [DECISIÓN] 1. Los tokens siguen escribiéndose igual; lo que cambia es cómo se resuelven

`AppColors.page` y `AppStrings.actionPlay` **se siguen escribiendo así** en los 124 ficheros. Dejan de ser
`static const` y pasan a resolverse contra la **paleta activa** y el **idioma activo**.

Quien fija esos dos valores es un `ConsumerWidget` colocado **una sola vez** sobre el navegador, igual que
`ReducedMotionScope`: observa la preferencia y activa la paleta.

> **CORRECCIÓN (2026-12-01, encontrada al implementar A2a).** La primera versión decía: *«el repintado no es un
> problema abierto: es el mecanismo que ya funciona en el árbol»*. **Es falso, y el motivo es exacto:**
> `ReducedMotionScope` repinta porque `MediaQuery` es un **`InheritedWidget`**, y un `InheritedWidget` **avisa** a
> quien lo lee. `AppColors` es **estado global y no avisa a nadie**; además **un subárbol `const` se salta la
> reconstrucción** aunque su padre reconstruya. O sea que observar la preferencia y escribir la paleta **no basta
> para que se repinte lo ya construido**.
>
> **Lo que A2a hizo para cerrarlo:** `ThemeScope`, tras activar una paleta distinta, **marca sucios a todos sus
> descendientes** (lo mismo que hace un *hot reload*). Cuesta un repintado completo del árbol en cada cambio de
> tema, que es una acción rara, y queda **cubierto por una prueba que verifica que un subárbol `const` ya construido
> se repinta** — vista en rojo al quitar el marcado.
>
> **Lo que esto deja abierto para la revisión:** ese marcado escribe estado global **durante el `build`**. Es el
> punto del diff que más conviene mirar.

**Coste real, medido y no estimado:** **393** `const` retirados en ~75 ficheros. Uno a uno, con Edit, mirando cada
uno —nunca con una sustitución masiva (`agent-boundaries.md`)—.

### [DECISIÓN] 2. Se descarta `Theme.of(context)` en los call sites, y queda dicho por qué

La alternativa idiomática de Flutter —`Theme.of(context)` y `AppLocalizations.of(context)`— se **considera y se
descarta**: obliga a tocar **1530 + 2243** sitios en 117 y 124 ficheros, y a tener `BuildContext` donde hoy no lo
hay (funciones libres, `State` sin contexto a mano).

No se descarta por ser peor diseño —es mejor— sino porque el cambio mecánico es **veinte veces** el del patrón
elegido y no compra nada que M30 necesite. **Queda abierta como migración progresiva**: `Theme.of` sigue disponible
y es lo que debe usar el código nuevo que lo tenga fácil.

### [DECISIÓN] 3. Se añade `flutter_localizations` (SDK), y **no** se generan clases ARB

Hace falta `flutter_localizations` —que es del **SDK de Flutter**, no un paquete de terceros— para que los widgets
del propio framework (fechas, menús, selección de texto, `MaterialLocalizations`) hablen español y para resolver el
idioma del sistema.

**Lo que NO se adopta es el flujo de ARB con clases generadas** (`gen-l10n`), porque sustituiría `AppStrings` por
`AppLocalizations.of(context)` en los 2243 sitios, que es justamente lo que la decisión 2 descarta. El catálogo
sigue siendo `AppStrings`, con una tabla por idioma detrás.

### [DECISIÓN] 4. Por omisión, las pruebas corren en oscuro y en inglés

> **SUPERADA EN PARTE (2026-12-01, D-411).** Lo de **las pruebas** sigue vigente: `MeloraTheme.mobile()` sin
> argumentos sigue significando oscuro, y por eso los 201 ficheros que la usan no cambiaron. Lo que **ya no** es
> cierto es la parte de producto: **el tema por omisión de la app pasó de `dark` a `system`**, así que quien no ha
> elegido nada sigue al tema del sistema anfitrión. Ver **D-411** y **D-412**.


`MeloraTheme.mobile()` sin argumentos **sigue significando oscuro**, así que los 201 ficheros que la usan no cambian.
Para probar el tema claro o el español habrá un ayudante explícito. **Una prueba que no diga nada sobre tema o idioma
debe seguir viendo exactamente lo de hoy.**

> **Matiz medido en A2a, para que esta decisión no diga más de lo que cumple.** Las 201 pruebas que construyen el
> tema **no se tocaron** y siguen verdes. Pero **una** prueba sí hubo que editar:
> `test/widget/lastfm_card_test.dart:231`, un `const Color green = AppColors.success;` que pasó a `final`. **No es
> que viera otro color** —sigue viendo el mismo—: es que el token dejó de ser constante de compilación y esa línea
> ya no compilaba. La decisión se cumple en lo que importa (lo que la prueba *ve*), pero no es literalmente cierto
> que no se tocara ninguna.

## Consequences

### [RIESGO] El estado activo es global, y eso tiene un precio real

La paleta y el idioma activos viven en estado global de la clase, fijado por el ámbito raíz. Consecuencias que se
aceptan **dichas en claro**:

1. **No se pueden pintar dos temas a la vez** en el mismo árbol. Nadie lo necesita hoy —no hay vista previa lado a
   lado— pero si M30 quiere enseñar una muestra de la paleta clara **dentro** de la app en tema oscuro, este patrón
   no la da y habría que resolver esa pantalla con `Theme.of`.
2. **Una prueba que cambie el valor global y no lo reponga contamina a las siguientes.** Mitigación obligatoria: el
   ayudante de pruebas lo repone siempre, y el valor por omisión es el de hoy.
3. **Sólo el ámbito raíz escribe ese estado.** Si aparece un segundo escritor, la decisión se rompe en silencio.

**Disparador de revisión:** si hace falta pintar dos temas simultáneos, o si aparece una contaminación entre pruebas
que cueste más de una tarde, se reabre este ADR a favor de la decisión 2.

### [RIESGO] El español ocupa más y va a desbordar

No es una hipótesis: es el motivo por el que el owner pidió revisarlo en el emulador. Los botones estrechos y las
filas con valor a la derecha son los primeros sospechosos. **La revisión de desbordes es una pieza propia**, no un
remate de la traducción.

### Lo que este ADR NO decide

- **La paleta clara concreta.** La propone Claude y la aprueba el owner sobre pantallas reales (D-408.3).
- **El tono de las 1498 traducciones** más allá de «España, tuteo» (D-408.2).
- **Sincronizar preferencias por cuenta en el servidor**: D-409 lo deja fuera, para más adelante.

## Validation / revisit trigger

1. **Antes de extender la paleta a toda la app**, enseñarla en el emulador sobre pantallas reales (D-408.3).
2. **Medir que el cambio de tema no parpadea** en el aparato, igual que se midió la persistencia de A2-0. Si parpadea,
   el ámbito raíz está mal colocado.
3. **Comprobar que las 201 pruebas que construyen el tema siguen verdes sin tocarlas.** Si hay que editarlas, la
   decisión 4 no se cumplió.

## Adenda (2026-12-03): contexto en el catálogo

**[DECISIÓN]** `AppCatalog.of(english, {String? context})`. Una clave inglesa admitía **una** traducción, y el
español tiene género y número. El primer choque real llegó en el tramo 8: la cuadrícula de recuentos de la
importación de Spotify pinta un número con un rótulo debajo, y sus rótulos eran las mismas cadenas que los estados
de fila — «Failed» es «Falló» en una fila y tiene que ser «Fallidas» bajo un recuento.

- En inglés el contexto **se ignora**: siempre se ve el inglés pelado, así que el inglés visible no puede cambiar.
- En español se busca la clave compuesta `'<inglés>@@<contexto>'` en **la misma** tabla `const`, para que una clave
  duplicada siga siendo error de compilación. `@@` no lleva llaves, así que no se confunde con un marcador `{…}`.
- El contexto **tiene que ser un literal**. `translation_keys_match_test.dart` trata (inglés, contexto) como la
  unidad en las dos direcciones: una llamada sin su entrada compuesta, una entrada compuesta huérfana y un contexto
  no literal son **rojas** (las tres vistas en rojo al implementarlo).
- **Sin entrada compuesta, la búsqueda cae al inglés, no a la traducción pelada.** Es a propósito: caer a «Falló»
  bajo un número sería el defecto que esto arregla, y la prueba de claves impide que llegue a pasar.
- Primer y único consumidor: contexto `'count'` en los siete rótulos de esa cuadrícula. Los recuentos de
  `hero_header.dart` y `detail_scaffold.dart` **no** se migran: ya llevan cadena propia con el número dentro y
  funcionan.

**[RIESGO]** Un contexto es una etiqueta libre; si aparecen muchos distintos para lo mismo («count», «counter»…),
fijar la lista. Disparador: el tercer contexto distinto.

**Lista fijada (2026-12-03, disparada en el tramo 13 con siete contextos).** Son dos clases, y no se añade una
tercera sin decidirlo aquí:

1. **Uso del texto en pantalla:** `'count'` (rótulo bajo un recuento, plural), `'role'` (nombre de un rol de
   cuenta), `'password'` (Ver/Ocultar de un campo de contraseña), `'column'` (cabecera de columna de una tabla,
   donde el inglés usa un verbo como sustantivo: «Merge» → «Fusión» frente al botón «Fusionar»; añadido en el
   tramo 16 tras parar el agente, como pide la regla).
2. **Número cuando el inglés no distingue singular y plural:** `'one'` para un único número que vale 1; y para
   dos números, `'one one'`, `'one many'` y `'many one'`, con la clave pelada como caso «varios y varios». Sólo se
   usa cuando **el inglés visible es el mismo en todos los casos** (p. ej. `toastSongsCount` dice «1 songs»); si
   el inglés ya tiene una frase por caso, cada caso lleva **su propia clave**, sin contexto (modelo: `profileMeta`).

Que el inglés diga «1 songs» es un defecto **anterior** a M30 y queda fuera: arreglarlo cambiaría el inglés visible,
que esta migración no toca (`improvements.md`).

## Adenda (2026-12-03): los marcadores se rellenan en UNA pasada

**El defecto, encontrado por la auditoría de seguridad y verificado.** El patrón de los tramos era
`AppCatalog.of('{actor} disabled account {target}').replaceAll('{actor}', actor).replaceAll('{target}', target)`.
Antes de M30 esa frase era una interpolación (`'$actor disabled account $target'`), que no se puede reinyectar.
Con `replaceAll` encadenados, **un valor insertado por el primero lo vuelve a examinar el segundo**. Un Admin cuyo
nombre visible sea `{target}` aparece en el registro de auditoría con el nombre de su víctima en cada evento. Los
nombres visibles admiten llaves, y pasa **en los dos idiomas**. Es una regresión de este milestone, no un riesgo
teórico.

**[DECISIÓN]** Una frase con **dos o más** marcadores se rellena con una función de **una sola pasada** del catálogo
(una sustitución por expresión regular sobre un mapa de valores). El texto insertado no se vuelve a mirar nunca.
Con un solo marcador, `replaceAll` sigue valiendo, porque no hay segunda pasada. Una prueba de arquitectura impide
volver a encadenar dos `replaceAll('{…}')` sobre el mismo texto.

Rechazar `{` y `}` en los nombres del servidor **no** sustituye a esto: títulos, motivos y metadatos del catálogo
siguen siendo texto libre.
