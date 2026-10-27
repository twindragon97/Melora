# M27 · Paquete de prueba 3: carátulas en todas las pantallas

Responde a tu segunda prueba (2026-10-27): *«esto sigue igual»*. En la página de artista abierta desde la
búsqueda y en la tarjeta *Ghostlights* de «Recently played» no salían carátulas.

**Qué pasaba:** las carátulas estaban en tu base, pero varias pantallas no las enviaban. Yo había medido las
páginas del catálogo, no las que tú abres desde la búsqueda. Desde ahora mido **todas** las pantallas de
cada escenario contra tu servidor antes de entregarte nada.

**Arreglado:**

| Pieza | Pantalla |
|---|---|
| F16 | Artista abierto desde la búsqueda: «On your server» |
| F17 | Home → «Recently played»: tarjeta de un álbum de YouTube (*Ghostlights*) |
| F19 | Álbum abierto desde la búsqueda (canciones que ya tienes); canciones populares del artista abierto desde la búsqueda; página de género |
| F20 | La fila que el cliente recibe al terminar una descarga ya no pierde la portada |
| F22 | Género: las canciones de YouTube traen su carátula |
| F23 | Álbum abierto desde la búsqueda: las canciones de YouTube heredan la portada del álbum |

**Además, lo que pediste (D-253):** `media-init` ha desaparecido. Las carátulas tienen su propio volumen de
Docker (`artwork`, montado en `/data/artwork`). El audio sigue en sólo lectura para la API. Tus 189 ficheros
se copiaron al volumen nuevo. **La copia antigua sigue dentro del volumen `media`, en `artwork/`**; cuando
estés conforme la borramos juntos.

Tus copias de seguridad tienen que incluir también el volumen `artwork`. Está escrito en ADR-0004.

**Medido en tu servidor** (script contra la API real, tras reconstruir):

| Pantalla | Carátulas |
|---|---|
| Home → Recently played | 3/3 |
| Historial | 20/20 |
| Biblioteca externa (álbumes y artistas) | 6/6 |
| Artistas y álbumes de tu servidor | todas; los datos de prueba, en «pendiente» |
| Búsqueda «Avantasia» / «Sabaton» | 59/59 · 51/51 |
| Artista abierto desde la búsqueda (Avantasia / Sabaton) | 42 + 2 cargándose · 41/41 |
| Álbum abierto desde la búsqueda (Avantasia / Sabaton) | 15/15 · 14/14 |
| Género *rock* | 52/52 |
| Listas | sin carátula **a propósito**: los mosaicos son M28 |

**Árbol entregado:** `main` hasta el commit de este paquete. El código del servidor llega hasta `2b7dab1`.

**Revisión y auditoría:**
- F16–F24 pasaron revisión y auditoría, todas en **PASS**.
- F21 y F24 impiden que la carpeta de carátulas apunte a un sitio peligroso.
- Lo que queda está en `improvements.md` §30.

**Medido por mí:**
- servidor: 3722 pruebas unitarias y de arquitectura en verde;
- servidor: batería de integración completa, **1445 en verde y 1 saltada**, sobre el árbol final;
- cliente: 2672 pruebas en verde, sin cambios de código;
- servidor reconstruido.

## Escenarios

| # | Qué hacer | Qué tiene que pasar |
|---|---|---|
| **E1** | Home | *Back in Black*, *Highway to Hell* y *Ghostlights* con portada |
| **E2** | Busca «Avantasia» y abre el artista | «On your server» con portada en canciones y álbumes; las canciones populares también |
| **E3** | Desde ahí abre un álbum que **no** tengas | Todas las filas con la portada del álbum |
| **E4** | Busca «Sabaton»: artista y un álbum | Igual que E2 y E3 |
| **E5** | Abre un género (p. ej. *Rock*) | Todas las canciones con portada |
| **E6** | En Docker Desktop | Ya no aparece `media-init` |
| **E7** | Lo de los paquetes 1 y 2 | Sigue igual |

## Qué necesito de ti

- Para E1–E7: **bien**, o qué viste.
- Si todo va bien, tu **APROBADO** de M27.
