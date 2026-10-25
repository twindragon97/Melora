# Carátulas: la miniatura frente a la portada, medido (2026-10-25)

Medición para D-245/D-246 (`docs/discovery/artwork-loading-proposal.md` §2.1). Se hizo con un script de
usar y tirar, sin tocar el repositorio:
- `ytmusicapi` sin autenticar: 7 búsquedas, de Sabaton, AC/DC y Avantasia;
- unas 150 descargas de imágenes de `yt3.googleusercontent.com` y `lh3.googleusercontent.com`;
- todas respondieron 200.

## Formato de la URL

- **Álbumes:** `https://yt3.googleusercontent.com/<id>=w544-h544-l90-rj`. `ytmusicapi` da los tamaños 60,
  120, 226 y 544.
- **Artistas:** mismo esquema con `-p` (recorte cuadrado), por ejemplo `=w60-h60-p-l90-rj`. Sólo da 60 y 120.
- **Reescribir el tamaño funciona:** se cambia todo lo que va tras el último `=`. Los identificadores no
  llevan `=`, así que `url.split("=")[0] + "=" + sufijo` es seguro.
- Devuelve **exactamente** el tamaño pedido, sin agrandar: si se pide más de lo nativo, devuelve lo nativo.
  Ejemplo: `w2000` dio 1440 px en una portada.
- **Formato:** `-rj` (o sin sufijo de formato) devuelve JPEG y `-rw` devuelve WebP. La cabecera `Accept`
  no cambia nada.
- **Artistas sin `-p`:** no son cuadrados (32×18, 544×313…). Hay que conservar `-p` o añadir `-c`.
- **Caché del proveedor:** `cache-control: public, max-age=86400`.

## Tamaño en bytes

| Sufijo | Resultado |
|---|---|
| `w32-h32-l90-rj` | 32 px, ~1,1 KB (JPEG) · `-rw`: 782 B |
| `w544-h544-l90-rj` | 544 px, ~113–125 KB |
| `w640-h640-l90-rj` | 640 px, ~149 KB |
| `w1000-h1000-l90-rj` | 1000 px, ~266 KB |
| `w2000`/`s0` | el tamaño nativo (1440 px en una portada), ~410–850 KB |

## Tiempos

**Con la conexión ya abierta** (10 portadas × 3 repeticiones; la 2.ª y la 3.ª salen de la caché de Google,
así que la mediana es optimista):

| Tamaño | Mediana | p90 |
|---|---|---|
| 32 px | 31 ms | 160 ms |
| 544 px | 32 ms | 34 ms |
| máximo | 42 ms | 423 ms |

**Con conexión nueva en cada petición** (10 portadas distintas, casi todas en frío):

| Tamaño | Mediana | p90 |
|---|---|---|
| 32 px | 109 ms | 118 ms |
| 544 px | 194 ms | 205 ms |

**Sondas sueltas en frío:**
- 150–250 ms la de 32 px;
- 280–330 ms la de 640 o 1000 px;
- unos 330 ms la máxima.

**Límites de peticiones:** ningún indicio a este volumen tan pequeño (sin 429/403/5xx, sin degradación).
No se forzó.

## Qué significa para D-245

- **La miniatura funciona**: `=w32-h32-l90-rj` para álbumes y `=w32-h32-p-l90-rj` para artistas. JPEG, ~1 KB.
- **No es mucho más rápida que la portada buena:**
  - en frío ahorra unos **85–100 ms**;
  - con la conexión abierta, casi nada.

  Lo que domina es el coste fijo de ir a Google (TLS y viaje de ida y vuelta), no los ~120 KB de más.
  Que llegue «mucho antes» que la portada buena es cierto **sólo** si, después de descargarla, la portada
  buena tarda en procesarse y servirse. Ese tiempo es nuestro, no de Google, y lo ponen los derivados WebP,
  la escritura y el aviso por tiempo real.
- **Consecuencia en el cliente:** con el retraso de 300 ms antes de la línea brillante (D-246), cuando todo
  va bien la línea **apenas se verá**. Es lo que se buscaba: no destellar cuando es rápido. El difuminado
  luce sobre todo cuando la portada tarda (red lenta, Google lento, cola del servidor), en las listas largas
  que piden muchas a la vez y al volver a ver una portada temporal caducada, porque el BlurHash sale de la
  base de datos sin esperar a nadie.
- La portada de 544 px es la que `ytmusicapi` ya da; el tamaño a guardar lo decide D-78.
