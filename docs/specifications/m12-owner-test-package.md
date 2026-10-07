# M12 — Owner Test Package: «Needs your pick»

Fecha: 2026-10-06
Estado: **APROBADO el 2026-10-06**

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
| **Thunderstruck** — AC/DC | **te pregunta siempre**: es la que abre la ventana |
| **Bohemian Rhapsody** — Queen | se identifica sola, sin preguntarte |
| *Esta Canción No Existe…* | dice que no, en vez de inventarse algo |

> **Por qué `Thunderstruck` pregunta siempre.** Su duración en el catálogo va
> **10 segundos desviada a propósito** — 302 en vez de los 292 reales. Pasa el
> filtro duro, cuyo límite son 15 s, pero degrada por «la duración no coincide
> con exactitud», así que nunca alcanza banda Alta.
>
> El caso anterior era `Clandestino`, elegido porque era la única de 30 que
> preguntaba de verdad. Dejó de hacerlo en cuanto YouTube Music reordenó sus
> resultados: hoy su grabación de estudio no aparece ni entre las 30 primeras
> filas. **Un caso de prueba que depende del orden de relevancia de un tercero
> no se puede repetir**, y uno que no se puede repetir no verifica nada. Éste
> depende solo de un número nuestro.

Van marcadas como filas de demo, así que el reset de la semilla se las lleva
cuando quieras. Ya están puestas en tu instancia y verificadas contra el
servidor: `Clandestino` devolvió «hay que preguntar» y `Bohemian Rhapsody` se
resolvió sola.

---

## 2. Tu parte, paso a paso

Abre la app:

```
C:\Users\Joel\Documents\Melora\MeloraClient\build\windows\x64\runner\Release\melora_client.exe
```

### Cómo llegar al catálogo de verdad

**Importante:** las playlists del menú lateral —*Rock Classics*, *Gym*, *Late
Night*, *Guitar Legends*— son **maquetas de M0**. Sus canciones no existen en tu
servidor, así que ahí no funciona nada de esto. El botón «Choose» que viste en
*Master of Puppets* es de la maqueta.

El catálogo real está aquí:

1. Menú lateral → **Library**.
2. Arriba, el botón **«Catalogue»** («Browse everything on this server»).
3. Sale la lista de artistas **de tu servidor**. Deberías ver seis: los cuatro
   inventados de la demo —*Nebula Choir*, *Midnight Ferris*, *Coral Static*,
   *Iron Larkspur*— y los tres que añadí para esta prueba: **AC/DC**,
   **Queen** y *Artista Que No Existe 98765*.

> Si solo ves cuatro, dímelo: significa que el script de las pistas de prueba no
> llegó a tu base, y sin él nada de lo de abajo se puede probar.

---

### M12-CLIENTE-1 · La ventana de elección

**Esto es lo que M12 construye.** Los pasos:

1. En la lista de artistas, pulsa **AC/DC**.
2. Pulsa su álbum **The Razors Edge**.
3. En la lista de canciones, busca **Thunderstruck** y pulsa su botón
   **Download**.
4. Sale una confirmación: *«Download this track?»*. Pulsa **Download**.
5. **Espera unos segundos.** Melora está preguntando a YouTube Music; medido,
   unos 2 segundos. Durante ese rato la app no dice nada: es el hueco conocido
   del §4.

**Lo que tiene que pasar:** se abre una ventana, y su título depende de cuántas
versiones haya:

- con **varias**: «We found several versions».
- con **una sola**: «We're not sure about this one», y debajo «Melora found this
  version but it has something off».

Lo normal es que salga la segunda, y no es un fallo: la mayoría de las preguntas
no son un empate entre dos grabaciones, son **una candidata con algo flojo**. El
prototipo solo tenía el primer texto porque daba por hecho que siempre hay
varias; decir «varias» delante de una era mentir, y se arregló cuando el owner
lo vio en pantalla.

Mírala con calma, porque esto es lo que hay que juzgar:

| Qué | Dónde | Qué sería un fallo |
|---|---|---|
| Una o más versiones, cada una con su título | en el centro | que no salga ninguna |
| Debajo de cada título: `artista — tipo · duración`, p. ej. `AC/DC — Official Audio · 4:52` | segunda línea de cada fila | que ponga «320 kbps», que era del prototipo y no se sabe hasta descargar |
| Si YouTube Music no da la duración, el subtítulo sale **sin ella** (`AC/DC — Video`) y una de las razones es «its length isn't known» | segunda línea | que se invente una duración |
| Una etiqueta a la derecha que diga **High match**, **Medium match** o **Low match** | borde derecho de cada fila | **que salga un porcentaje** («98 %»): eso lo prohíbe D-33 |
| Debajo, en gris, **por qué** Melora duda: «it's a video, not the official audio», «the length doesn't match exactly» | bajo cada fila | que no salga nada —entonces «Medium» no dice qué falla— **o que salga en español**: la interfaz está en inglés, y que el servidor decidiera el idioma fue un fallo real |
| Un botón **«None of these»** | debajo de las versiones | que no esté |
| Un desplegable **«Show N rejected versions»**, cerrado | lo último | que no esté, o que salga abierto |
| Un botón **«Cancel»** | abajo a la derecha | **que salgan dos** (eso lo acabas de encontrar y está arreglado) |

6. Pulsa **«Show N rejected versions»**. Se despliega una lista en gris con las
   que Melora descartó y, debajo de cada una, el motivo en español llano:
   *«Rejected: the title is different»*, *«Rejected: the length is too
   different»*.
7. **Esas también se pueden pulsar.** Es a propósito: están ahí por si el filtro
   se equivocó. Si pulsas una, se elige esa.
8. Vuelve a cerrar el desplegable y **elige una de las versiones de arriba**.

**Lo que tiene que pasar:** la ventana se cierra y sale un aviso abajo diciendo
que se eligió la versión.

> **Si en el paso 5 no se abre ninguna ventana**, eso sí es un fallo: la
> desviación de 10 segundos está en nuestro catálogo, no en YouTube Music, así
> que esta canción tiene que preguntar siempre. Dímelo.

---

### M12-CLIENTE-2 · La que no te pregunta

1. Vuelve a **Library → Catalogue**.
2. Pulsa **Queen** → álbum **A Night at the Opera** → canción **Bohemian
   Rhapsody** → **Download** → confirma.

**Lo que tiene que pasar:** **no se abre ninguna ventana.** Sale un aviso de que
la descarga se ha pedido, y ya. Melora la ha identificado sola.

Es el caso normal: de 30 canciones reales medidas, 28 acaban así. Si M12 te
preguntara por todo, sería inservible.

---

### M12-CLIENTE-3 · La que no existe

1. **Library → Catalogue** → **Artista Que No Existe 98765** → su álbum → la
   canción → **Download** → confirma.

**Lo que tiene que pasar:** un aviso que dice **«Melora couldn't find any
version of this track.»**

`Pass criteria`: ese texto, o uno que diga claramente que **no la encontró**.

> **Fallo si dice «Melora identified this track on its own».** Esa frase para
> una canción que no existe es exactamente el fallo que la revisión encontró
> (CR-4) y que se arregló: la app daba por identificada una canción que no había
> encontrado. Si vuelve a salir, es que la corrección no funciona.

---

## 2.0 Dónde se quedó la prueba (2026-10-06)

El owner probó **M12-CLIENTE-1** y encontró cuatro cosas, todas arregladas:

1. Dos botones «Cancel» en el mismo diálogo, en tres pantallas distintas.
2. Pulsar descargar **no disparaba la identificación**: el cable entre la
   pantalla y el servidor no estaba puesto. Sin eso, M12 no se podía usar.
3. «Melora couldn't identify this track right now» para una canción
   perfectamente identificada: el servidor devolvía `id: null` cuando la
   pista ya tenía identidad y el cliente reventaba al parsearlo.
4. El desplegable de descartadas no se abría: la hoja era una foto fija.

Y dos más que salieron de sus capturas: el título decía «varias versiones»
delante de una sola, y el porqué salía en español dentro de una interfaz en
inglés.

Después de arreglarlos, el owner probó los tres casos enteros y los tres se
comportaron como dice este documento. **APROBADO el 2026-10-06.**

## 2.1 Qué te pido que me digas

- Si los tres se comportan así: **APROBADO**.
- Si algo va distinto, dime **en qué paso** y qué viste.
- Y mira los textos con mala idea. Tres de los dieciocho hallazgos de esta tanda
  eran frases que afirmaban algo que el código no hacía, y las tres las
  encontró alguien leyendo, no ejecutando.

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
