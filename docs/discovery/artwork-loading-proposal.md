# Carátulas: cómo se cargan (propuesta pulida, 2026-10-25)

**Estado:** el owner aprobó las cuatro recomendaciones del §5 (**D-246**). La enmienda de ADR-0007 se
escribe al especificar el milestone de carátulas.

Pule la idea del owner sobre D-245. Fuentes:
- `docs/discovery/artwork-placeholder-research.md` §1–§6, con los enlaces;
- `docs/decisions/0007-artwork.md` (ADR-0007), el diseño de septiembre.

Es una **propuesta**: lo que cambie el ADR se escribirá como enmienda cuando el owner la apruebe.

**Lo que es propio y no copiado.**
- No se encontró ninguna app de música que haga brillar la propia carátula mientras carga. El brillo
  (*shimmer*) se usa en esqueletos grises de listas: Facebook, Fluent y Carbon, con fuente oficial.
- Spotify no tiene fuente oficial sobre qué pinta mientras carga.
- Así que el brillo sobre un BlurHash es **diseño propio** de Melora.

## 1. El recorrido de una carátula

| Paso | Servidor | Cliente |
|---|---|---|
| 0. Nunca vista | — | Iniciales (D-41) |
| 1. Se conoce la URL | Pide la **miniatura diminuta** (~32 px) **sólo en memoria**, calcula el BlurHash y lo guarda | — |
| 2. Hay BlurHash | Pide la **portada buena** y la guarda | BlurHash; a los **300 ms**, si la portada no ha llegado, la **línea brillante** |
| 3. Portada guardada | Avisa al cliente | La portada aparece encima con un fundido de **200 ms**; la línea se para |
| 3'. Tarda o falla | Reintenta con espera creciente (ADR-0007 §10) | A los **5 s** como mucho, la línea se para y el BlurHash queda quieto |
| Siguientes veces | Ya tiene BlurHash y portada | La portada sale de la caché de la app al instante, sin brillo |

## 2. Servidor

### 2.1 La miniatura, sólo en memoria
Se pide reescribiendo el sufijo de tamaño de la URL de YouTube Music (ADR-0007 §2). Pasa por **las mismas
defensas** que la portada buena (ADR-0007 §3):
- sólo `https`, hacia los servidores de imágenes permitidos;
- DNS comprobado y redirecciones controladas;
- tope de tamaño y comprobación de que de verdad es una imagen.

Para la miniatura, el tope de tamaño puede ser mucho menor: unas decenas de KB.

Se decodifica en memoria, se calcula el BlurHash y **se descarta**: nunca toca el disco.

**Medir antes de construir:**
- que el sufijo de tamaño funciona con 32 px;
- que la miniatura llega claramente antes que la portada buena.

Con portadas reales; es una prueba de una tarde.

### 2.2 El BlurHash se guarda siempre
- **Dónde:** una columna nueva en la fila `artwork` (tabla `artwork` del ADR, que aún no existe). Unos 22
  caracteres. Va junto a la identidad de la imagen, así que nunca hay que recalcularlo: una imagen guardada
  no cambia de bytes (ADR-0007 §1).
- **Nunca se borra.** Esto cambia ADR-0007 §8.1, que hoy permite borrar la fila de una carátula temporal
  caducada «si no aporta deduplicación». Con la propuesta:
  - **la fila y su BlurHash se quedan siempre**;
  - lo que caduca es el **fichero** de la portada.

  Coste: unos cientos de bytes por carátula vista; un millón de carátulas son del orden de cientos de MB
  en la base de datos.
- **Ventaja que sale gratis:** si una portada temporal caducó y alguien vuelve a verla, el BlurHash sale
  **al instante** desde la base de datos. Sólo hay que volver a bajar la portada buena, no la miniatura.

### 2.3 Permanente o temporal: lo que ya dice el ADR, y una diferencia
La regla del owner coincide con ADR-0007 §7, con D-59 (7 días para lo temporal) y con D-79 (sólo lo
permanente va al backup).

**Permanente** si **algún** usuario la tiene relacionada con algo suyo:
- like;
- álbum guardado;
- artista seguido;
- playlist;
- historial;
- canción descargada en el servidor;
- mosaico de una playlist.

**Temporal** (7 días sin uso) si sólo se ha visto en una búsqueda o en una página externa.

**La diferencia que el owner tiene que decidir:** el ADR también hace permanente la carátula de **cualquier
entidad del catálogo**, aunque nadie la siga. Una entidad entra en el catálogo cuando se identifica para
descargarla, cuando se abre una página de catálogo, etc.
- Con la regla del owner, al pie de la letra, esas carátulas serían temporales hasta que alguien las
  guarde o siga.
- Ver §5, pregunta 2.

**Una garantía que se mantiene del ADR:** una carátula permanente nunca se borra, aunque se llene el
espacio. Antes se avisa al administrador.

### 2.4 Cómo se entera el cliente
- **Si la carátula ya tiene BlurHash**, viaja en la propia respuesta de la lista o del álbum, dentro del
  objeto `artwork` (`blurhash`, `state`, `url`).
- **La primera vez** (§5, pregunta 1):
  - **a)** esperar las miniaturas con un tope corto antes de contestar;
  - **b)** mandar el BlurHash por el canal en tiempo real (M19) en cuanto exista;
  - **c)** las dos.

  Propuesta: **c**.
- **Cuando la portada buena está lista**, un aviso por el canal en tiempo real, con la carátula y su nuevo
  estado. La app no sondea imagen por imagen.
- Si el canal está caído, el respaldo de 3 s de ADR-0007 §10 sigue valiendo: al pedir los bytes de una
  carátula pendiente, el servidor espera como mucho 3 s.

### 2.5 Coste para YouTube
Dos peticiones por carátula nueva (miniatura y portada) en vez de una. Sólo la **primera** vez que el
servidor ve esa carátula; después nunca más.

Son peticiones a los servidores de imágenes de Google, no a la API de YouTube Music.
- **Por comprobar:** si deben compartir el freno de 429 de las búsquedas o llevar su propio ritmo.

## 3. Cliente

### 3.1 La línea brillante
Diseño propio; los parámetros salen de la investigación §6.
- **Retraso:** el BlurHash se ve al instante y la línea **sólo aparece si a los 300 ms la portada no ha
  llegado**. Nunca aparece si la portada ya estaba en la caché de la app. Así no hay destellos cuando todo
  va rápido.
- **Movimiento:**
  - una pasada de 1,2 s a velocidad constante, una pausa de 0,4 s, y otra vez;
  - la banda mide ~25–30 % del ancho, inclinada unos 20°;
  - va de izquierda a derecha, y al revés en idiomas que se escriben de derecha a izquierda.
- **Color:**
  - una banda **blanca translúcida que ilumina** el BlurHash, sin borrarlo;
  - en portadas muy claras, una banda oscura muy suave.

  Hay que verlo con portadas reales antes de dar las cifras por buenas.

  Ojo: las librerías y recetas habituales (`shimmer`, la receta oficial de Flutter, `skeletonizer`)
  **sustituyen** los colores en vez de pintar encima, así que **borrarían el BlurHash**. Se escribe a mano;
  son unas 50 líneas.
- **Cuándo se para:** al llegar la portada (fundido de 200 ms), o **a los 5 s como mucho**. Entonces queda
  el BlurHash quieto. El tope de 5 s es lo que exige la norma de accesibilidad WCAG 2.2.2 para animaciones
  que no se pueden parar.
- **Rendimiento:**
  - un solo reloj para toda la lista, así que todas las líneas van sincronizadas;
  - sólo se repintan las carátulas que siguen cargando.

### 3.2 Accesibilidad
- **Con movimiento reducido** (`disableAnimations` o `reduceMotion`): sin línea y sin fundido, BlurHash
  quieto y luego la portada. Es lo que hacen todos los sistemas de diseño consultados.
- **Lector de pantalla:** la línea es decoración y no se anuncia. Cada carátula sigue diciendo de qué
  álbum o artista es.

### 3.3 Una vez cargada, no vuelve atrás
La caché de imágenes de la app va **por carátula y tamaño, no por dirección**. Si fuera por dirección, al
renovarse el pase (`?t=`) se volverían a descargar todas las portadas y volverían a brillar. Un hilo de
foros de Spotify describe exactamente ese bucle de «Loading…» como queja.

## 4. Lo que esto cambia del diseño de septiembre (ADR-0007)
- §2/§3: la **miniatura en memoria** como primer paso de la ingesta, con sus propias defensas.
- §1: la columna del **BlurHash** en `artwork`.
- §8.1: la **fila no se borra nunca**; caduca el fichero.
- §9: `blurhash` en el objeto `artwork` del JSON y el aviso por el canal en tiempo real.
- §10: el respaldo de 3 s sigue igual.
- Nueva dependencia en el servidor para decodificar imágenes y calcular el BlurHash. Hoy
  `pyproject.toml` no tiene ninguna; un ADR la registrará.

## 5. Lo que decide el owner
1. **La primera vez:** cómo llega el BlurHash (a, b o c). Propuesta: **c**.
2. **Carátulas del catálogo que nadie sigue:**
   - **permanentes**, como dice el ADR: más espacio, pero nunca hay que volver a bajarlas;
   - o **temporales** hasta que alguien las guarde o siga: tu regla al pie de la letra; menos espacio.

   Propuesta: **temporales**, porque el BlurHash se queda siempre y volver a bajarlas es barato.
3. **Si la carga tarda más de 5 s o falla:**
   - BlurHash **quieto**, la propuesta, porque representa bien la portada;
   - o volver a las **iniciales**.
4. **Con movimiento reducido** no se distingue «cargando» de «falló» (las dos cosas son el BlurHash
   quieto). Choca con R7/R11 de la guía de feedback (D-240). Opciones:
   - dejarlo escrito como **excepción** para las carátulas (la propuesta);
   - o un texto fijo «Loading cover» sólo en las carátulas grandes (reproductor y cabecera).
5. **El tamaño de la portada buena (D-78):** se propone al especificar el milestone, tras medir las
   pantallas.
