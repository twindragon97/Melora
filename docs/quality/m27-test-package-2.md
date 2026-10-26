# M27 · Paquete de prueba 2 del owner: carátulas de lo que ya tenías

Responde a tu primera prueba (2026-10-26):

> *«en home no me muestra las caratulas… las canciones que ya estan en mi servidor no tiene imagen pero las
> que no si que muestran su imagen»*

**Causa, medida en tu base:**
- Sólo 26 de 163 canciones y 0 de 11 álbumes tenían carátula.
- El relleno sólo buscaba al abrir una página, a una cada pocos segundos.
- Los álbumes no se rellenaban nunca.

**Tus decisiones:**
- **D-251:** todo se rellena al arrancar el servidor.
- **D-252:** una carátula que llega con la página abierta aparece sola.

**Qué cambia:**
- **F10:** al encontrar la carátula de una canción, se pone también en sus álbumes que no la tenían.
- **D-251:**
  - Al arrancar, cada álbum toma la carátula de su primera canción que tenga una.
  - Después, un barrido en segundo plano busca lo demás: una consulta a YouTube cada 2 s, con el mismo
    freno de siempre.
  - Lo que abres va delante.
- **D-252:**
  - Una fila sin carátula llega con un identificador «virtual», firmado por el servidor.
  - Cuando el relleno encuentra la carátula, el servidor avisa por el canal en tiempo real y la portada
    aparece en la página abierta, con el fundido de siempre.
  - **No ha hecho falta cambiar el cliente.**

**Medido en tu servidor:**

| | Antes | Unos 6 min después de arrancar |
|---|---|---|
| Canciones con carátula | 26 / 163 | **159 / 163** |
| Álbumes | 0 / 11 | **8 / 11** |
| Artistas | 1 / 8 | 6 / 8 |
| Artistas seguidos y álbumes guardados | — | todos |

Lo que falta no tiene de dónde sacar la imagen, porque ninguna de sus canciones tiene grabación de YouTube.
Son *A Night at the Opera*, *Led Zeppelin III* y los datos de prueba «Artista/Álbum Que No Existe».

Tras reconstruir con D-252, ninguna página de tu servidor devuelve ya una fila sin carátula: lo que todavía
no la tiene sale como «pendiente».

**Árbol entregado:** `main` hasta `2b6f801`. El código del servidor llega hasta `e0ae832`.

**Servidor:** imagen reconstruida hoy con todo lo anterior. No hay migración nueva.

**Cliente:** sin cambios de código desde el paquete 1; sólo hay pruebas nuevas. Sirve el mismo `.exe` de
*release*.

**Revisión y auditoría:**
- el diseño de D-251/D-252 pasó una revisión y una auditoría propias;
- la auditoría obligó a firmar el identificador virtual con una clave del servidor, para que nadie pudiera
  enterarse de lo que abren los demás;
- D-251, D-252 y los arreglos F11–F15 pasaron cada uno su revisión y su auditoría en **PASS**;
- lo que queda está en `improvements.md` §30.

**Medido por mí antes de entregar:**
- servidor: **3706** pruebas unitarias y de arquitectura en verde;
- servidor: la batería de integración completa, **1433 en verde y 1 saltada**, y las 107 de carátulas y relleno repetidas sobre el árbol final;
- cliente: **2672** pruebas en verde;
- una prueba de extremo a extremo con la escucha real de la base de datos: la sesión A recibe la carátula
  sola y la sesión B no recibe nada.

## Escenarios

| # | Qué hacer | Qué tiene que pasar |
|---|---|---|
| **D1** | Abre **Home** | Los álbumes de tu servidor tienen portada, salvo los 3 de arriba, que muestran iniciales |
| **D2** | Abre la página de **AC/DC** (o de cualquier artista tuyo) | Las canciones de «On your server» tienen portada |
| **D3** | Reinicia la api (`docker compose -f docker-compose.yml -f docker-compose.dev.yml restart api`) y, enseguida, abre una página de tu servidor y **déjala abierta** | Si alguna fila sale con iniciales, en unos segundos o minutos su portada **aparece sola**, sin salir de la página. Como casi todo ya tiene carátula, es probable que no veas ningún caso; con los de prueba no puede pasar, porque no tienen imagen |
| **D4** | Lo del paquete 1 (C1–C8) | Sigue igual |

## Qué necesito de ti

- Para D1–D4: **bien**, o qué viste.
- Una decisión de producto que ha salido, no urgente:
  - si la grabación de una canción es un videoclip, su álbum puede quedarse con la miniatura del vídeo en
    lugar de la portada;
  - una recopilación toma la carátula de la primera canción que se rellene.

  Te lo planteo con opciones cuando quieras.
- Si todo va bien, tu **APROBADO** de M27.
