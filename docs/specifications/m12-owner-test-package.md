# M12 — Owner Test Package: «Needs your pick»

Fecha: 2026-10-06
Estado: **mi parte EJECUTADA; pendiente la tuya y tu APROBADO**

Esta vez **sí hay algo que ver**, al contrario que en M11.

---

## 0. Qué hace M12, en una frase

Cuando Melora no está segura de qué grabación de YouTube Music es la canción que
le pides, **te pregunta** en vez de arriesgarse. M12 es esa ventana.

El motor que decide es M11, que ya aprobaste. Lo que se ha construido aquí es lo
que pasa cuando duda: te enseña las versiones que encontró, con qué confianza y
**por qué** duda, y eliges tú.

---

## 1. Antes de empezar: tu catálogo no sirve para esto

Las 45 pistas que tienes son de la semilla de demo y los grupos son inventados
—*Nebula Choir*, *Midnight Ferris*—, así que ninguna existe en YouTube Music y
todas darían «no se encontró». **Con ese catálogo la ventana no se abre nunca.**

Ya lo he resuelto: te he añadido tres pistas reales a tu catálogo de desarrollo,
elegidas **por lo que hacen**, medido contra YouTube Music real:

| Pista | Qué debería pasar |
|---|---|
| **Clandestino** — Manu Chao | **te pregunta**: es la que abre la ventana |
| **Bohemian Rhapsody** — Queen | se identifica sola, sin preguntarte |
| *Esta Canción No Existe…* | dice que no, en vez de inventarse algo |

Van marcadas como filas de demo, así que el reset de la semilla se las lleva
cuando quieras. Ya están puestas en tu instancia y verificadas contra el
servidor: `Clandestino` devolvió «hay que preguntar» y `Bohemian Rhapsody` se
resolvió sola.

---

## 2. Tu parte

Busca las tres pistas en el catálogo de la app y pulsa **descargar** en cada una.

### M12-CLIENTE-1 · La ventana (Clandestino)

`Pass criteria`: se abre una hoja que dice **«We found several versions»** con
una o varias versiones. Cada una trae:

- su título y, debajo, `artista — tipo · duración`;
- una etiqueta de confianza que dice **High / Medium / Low** —y **nunca** un
  porcentaje: eso es D-33, el porcentaje fingiría una precisión que no existe—;
- debajo, **por qué** Melora no está segura: «la duración no coincide con
  exactitud», «no es el audio oficial, es un vídeo».

Y al final, dos cosas que el prototipo no tenía y que pediste:

- un botón **«None of these»**;
- un desplegable **«Show N rejected versions»**, cerrado, con las que descartó y
  el motivo de cada una. **Esas también se pueden elegir**: están ahí justo para
  cuando el filtro se equivoca.

Elige una versión. `Pass criteria`: la hoja se cierra y sale un aviso.

### M12-CLIENTE-2 · Lo que no pregunta (Bohemian Rhapsody)

`Pass criteria`: **no** se abre ninguna ventana. Melora la identifica sola. Es
el caso normal: de 30 canciones reales, 28 acaban así.

### M12-CLIENTE-3 · Lo que no encuentra (la canción inventada)

`Pass criteria`: te dice que **no encontró ninguna versión**. No que la ha
identificado, y no una ventana vacía.

> Este caso existe porque la app **mentía** aquí hasta que la revisión lo
> encontró: decía «Melora identified this track on its own» para una canción que
> no había encontrado. Si ves ese texto, es un fallo.

---

## 2.1 Qué te pido que me digas

- Si los tres se comportan así: **APROBADO**.
- Si algo va distinto, dime **qué** y **dónde**. Y con especial atención a los
  textos: tres de los hallazgos de esta tanda fueron frases que decían algo que
  el código no hacía.

> Si `Clandestino` se identifica sola en vez de preguntarte, **no es un fallo
> tuyo ni mío**: YouTube Music cambia su orden de relevancia sin avisar y esa
> canción estaba justo en el límite. Dímelo y busco otra que pregunte.

---

## 3. Mi parte: ejecutada el 2026-10-06

### 3.1 Los dos gates: 18 hallazgos

| | Veredicto | Hallazgos |
|---|---|---|
| Auditoría de seguridad | APPROVE WITH FINDINGS | 4 |
| Revisión de código | **BLOCK** | 14 |

Todos cerrados. Los cuatro que más te afectan:

- **Una conjetura podía borrar tu decisión.** Si tú elegías una versión a mano y
  después alguien volvía a pulsar descargar en esa pista, Melora la re-resolvía
  y **sobreescribía tu elección** con lo que YouTube Music devolviera ese día —
  en la biblioteca de todos los usuarios y sin dejar rastro. Ahora tu decisión
  gana siempre, y eso lo impone la base de datos, no el código.
- **Las descartadas no se podían elegir**, y el requisito estaba escrito en la
  cabecera del propio fichero que lo incumplía.
- **La app decía haber identificado canciones que no había encontrado.**
- **Abrir la ventana para una canción mientras otra resolvía te enseñaba los
  candidatos de la otra**, y «None of these» descartaba la equivocada.

Detalle completo en `m12-needs-your-pick.md` §6.

### 3.2 Lo ejecutado contra tu servidor

- Las tres rutas responden por HTTP: identificar, leer y elegir.
- **2,2 segundos** por identificación contra YouTube Music real.
- El expediente guarda y devuelve las descartadas con su motivo —32 en una
  prueba—, que es lo que el desplegable enseña.
- `1247 passed` en el servidor, `651` en el cliente, los dos `analyze` limpios.
- Migraciones `0014` y `0015` aplicadas a tu instancia.

### 3.3 Lo que mi ejecución NO prueba

Nada de esto descarga audio todavía: eso es **M13**. Elegir una versión confirma
**qué grabación es**, y ahí se para. Si esperabas oír la canción al elegirla, no
es un fallo: es el siguiente milestone.

---

## 4. Lo que queda abierto, dicho para que no parezca olvido

- **No hay bandeja de pendientes** (decisión tuya, D-110 punto 2). Si cierras la
  ventana sin elegir, nada te recuerda que esa pista sigue sin resolver.
- **Los expedientes no se purgan.** Cada identificación escribe uno, también
  cuando falla, y la aplicación no puede borrarlos a propósito. Hace falta una
  función de purga; queda anotado y no es urgente con un usuario.
- **La IP de origen** que decidiste guardar (D-109) sigue esperando a M26, por
  lo que ya hablamos: hoy la API te ve siempre como la pasarela de Docker.
- **Dos de las 30 canciones medidas** siguen sin resolverse bien —*Clandestino*
  y *Entre Dos Tierras*—, las dos con catálogos desordenados y muchos directos.
  Las dos caen del lado seguro: preguntar, o no inventar.
