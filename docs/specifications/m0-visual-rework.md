# M0 — Repaso visual del móvil

Fecha: 2026-09-17 · Estado: **pendiente, se retoma el lunes 2026-09-22**
`M0.status` = `REWORK_REQUIRED` · `UI_GATE` = `PENDING`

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

1. **No hay ninguna carátula: todo son iniciales.** El mock no trae imágenes, así
   que `ArtworkImage` cae siempre al respaldo. El efecto es exactamente el que
   `D-41` prohíbe: la app entera parece el *placeholder* del prototipo, que la
   propia decisión dice que **no** es el diseño deseado.
   → Añadir artwork real a `assets/images/` para el catálogo mock y servirlo
   desde ahí. Las iniciales deben quedar en las tres o cuatro pistas marcadas a
   propósito en `intentionallyMissingArtworkIds`, y en ningún sitio más.
2. **Falta Plus Jakarta Sans.** `AppTypography.fontFamily` sigue en `null`, así
   que se usa la fuente del sistema y todos los pesos y anchos bailan respecto
   al diseño. Es además la causa del desbordamiento de la tarjeta de mix que ya
   se parcheó en B4b.
   → Empaquetar el fichero (SIL OFL, redistribuible) y cambiar la constante.
   **Pendiente de tu visto bueno**, ya te lo pregunté y sigue sin respuesta.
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
9. **Tarjetas de mix.** El mosaico 2×2 de iniciales resulta ilegible. Con
   carátulas reales (punto 1) se arregla solo, pero hay que revisar tamaño
   (212×238 en móvil) y la posición de la insignia.
10. **Botón destructivo.** "Unlink" es un rectángulo rojo a todo el ancho; el
    diseño tiene un destructivo propio.

### P3 — Repaso pantalla por pantalla

Una vez resueltos P1 y P2, recorrer las 28 pantallas de
`m0-client-architecture.md` §9.1 contra su rango en el HTML, comparando
composición, espaciados, radios y tamaños. Es el grueso del trabajo.

---

## 4. Orden de ataque propuesto

1. Artwork real y tipografía (P1.1 y P1.2) — cambian el aspecto de todo de golpe
   y probablemente resuelvan varios P2 por el camino.
2. Componentes de cromo propios (P1.3).
3. Los P2 restantes.
4. Repaso pantalla por pantalla (P3), en bloques pequeños y contra el HTML.
5. Solo entonces, el escritorio.

**No empezar el escritorio antes de que el móvil esté aprobado.** Es el mismo
error a doble escala.

---

## 5. Decisión pendiente que bloquea el punto 1

Empaquetar **Plus Jakarta Sans** en `assets/fonts/`. Licencia SIL OFL, se puede
redistribuir. Sin ella no hay fidelidad tipográfica posible. Pendiente de
respuesta del owner desde el 2026-09-16.
