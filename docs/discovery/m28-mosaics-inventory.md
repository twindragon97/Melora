# M28 · Mosaicos de playlists — inventario de discovery

Fecha: 2026-10-28. Origen: **D-276**. Contexto: ADR-0007 §6/§6.1, D-10, D-13, D-41, D-247.5, D-248,
`docs/specifications/m27-artwork.md` [DA-6], `docs/discovery/artwork-size-inventory.md`.

Leyenda: **O** observado (con cita), **I** inferido, **D** desconocido. «html M» = `Melora UI-UX Design/Melora App.dc.html`,
«html E» = `Melora App Desktop.dc.html`.

---

## 0. Hallazgo principal

**O: ninguno de los dos prototipos dibuja un mosaico en ningún sitio.** Toda portada de playlist es un
**degradado con iniciales** o un **degradado con el título escrito dentro**; las tarjetas de mix son un
degradado con insignia, título y subtítulo encima. El mosaico viene de **D-10** («la portada es automática: un
mosaico generado con las portadas de las canciones o los álbumes», `open-questions.md:137`) y de ADR-0007 §6, no
del HTML.

Consecuencia: **el HTML no puede ser la fuente 1:1 de cómo se ve un mosaico** (separación entre celdas, radio,
sombreado, si el título sigue encima de una imagen real). Eso es una decisión del owner y no un detalle que otro
agente pueda sacar después del HTML (pregunta Q1).

Las filas M14 y E10 de `artwork-size-inventory.md` que dicen «(**mosaico**)» son **I** (aplicación de D-10), no
observación del HTML.

## 1. Lo que muestran los prototipos

### 1.1 Móvil (html M)

| Superficie | Tamaño (lógicos) | Qué dibuja | Cita |
|---|---|---|---|
| Home «Your playlists», carrusel | 150 × 150, radio 18 | Degradado `c.grad` + sombreado inferior + **título dentro de la portada** (800 17 px), subtítulo «24 songs» debajo | html M:204-213; datos 1399-1402 (Gym `G.mix`, Rock Classics `G.puppets`, Late Night `G.night`) |
| Home «Made for you» (mixes) | 212 × 238, radio 22 | Degradado + brillo + insignia («Daily mix 1»), título y subtítulo encima | html M:162-169; datos 1393-1394 |
| Cabecera de playlist | 128 × 128, radio 18 | Degradado `G.puppets` + reflejo + iniciales «RC» (800 36 px); el *hero* de fondo es otro degradado morado | html M:325-331; datos 1179-1186 |
| Hub de Library, fila «Your playlists» | 48 × 48, radio 14 | Degradado + **icono** «≡» (no es una playlist concreta, es la entrada a la lista) | html M:404-405; datos 1460 |
| Hub de Library, fila «Liked songs» | 48 × 48 | Degradado `G.gnr` + **icono ♥** | html M:1458 |
| Library «Recently added», rejilla 2 col. | ≈161, `aspect-ratio:1` | Sólo **álbumes** (`this.card(...)`), no playlists | html M:416-419; datos 1464 |
| Hoja «Añadir a playlist» | 44 | Degradado + iniciales (GY, RC, LN) | html M:1354-1360 |

Orden de pistas de la playlist de ejemplo (html M:1184): Master of Puppets, Sweet Child O' Mine, Kashmir,
Thunderstruck, Welcome to the Jungle, Bohemian Rhapsody. **Las cuatro primeras son de cuatro álbumes distintos**, así
que el prototipo no discrimina entre «primeras cuatro pistas» y «primeros cuatro álbumes distintos».

### 1.2 Escritorio (html E)

| Superficie | Tamaño | Qué dibuja | Cita |
|---|---|---|---|
| Barra lateral, «Your playlists» | 30 × 30, radio 8 | Degradado + iniciales (10,5 px) | html E:84-90; datos 1150-1153 |
| Home, accesos rápidos | 48 × 48, radio 9 | Degradado + iniciales. **En el HTML son pistas/álbumes** (`card(id)`), no playlists | html E:122-125; datos 1157 |
| Home «Made for you» (mixes), `minmax(230,1fr)` × 216 | radio 16 | Como en móvil: degradado + insignia + título + subtítulo | html E:139-146; datos 1158-1163 |
| Cabecera de detalle | 196 × 196, radio 14 | Degradado + reflejo + iniciales (58 px) | html E:424-429; datos 1084-1090 |
| Library, rejilla `minmax(168,1fr)` | 168-225 | Pestañas **albums / artists / liked / history**: **no hay pestaña de playlists** en el HTML | html E:552-563; 1092-1095 |
| Modal «añadir a playlist» | 44 | Degradado + iniciales | html E:815 |
| Liked songs | — | Es una **pestaña** de Library, sin portada propia | html E:1092 |

**I:** donde el cliente Flutter muestra playlists en la rejilla de Library de escritorio
(`desktop_library_screen.dart:314`) o en los accesos rápidos (`desktop_home_screen.dart:277`), es una ampliación ya
aceptada en milestones anteriores, no algo del HTML.

### 1.3 Superficies afectadas y perfil (D-247.5: P1-P4)

| Sitio | Lógicos | Perfil (inventario) |
|---|---|---|
| Barra lateral E1 | 30 | P1 |
| Filas (Library, búsqueda, hoja/modal, accesos rápidos): M3, M4, M5, E3, E5, E6 | 44-56 | P1 |
| Home «Your playlists» M14 | 150 | P3 |
| Cabecera M15 / E11 | 128 / 196 | P3 |
| Rejilla de Library E10 | 168-225 | P3 |
| Mixes M18 / E14 | 212 × 238 / ≥230 × 216 | (P4) — **fuera de M28**, ver §2.4 |

## 2. Lo que existe tras M27

### 2.1 Servidor

- **O:** el resumen de playlist devuelve `artwork: None` fijo — `MeloraServer/src/melora/interfaces/http/routes/playlists.py:277-287`
  (`playlist_summary_body`, docstring «`artwork` es `null` en M9») y :303 («el `artwork` del resumen sigue a
  `null` (mosaicos: M28)»). El detalle sí carga carátulas para **las filas** (:454-455, `artwork.load(... track_ids)`).
- **O:** objeto `artwork` del cable (spec M27 §2.1): seis claves `artwork_id`, `state`, `blurhash`, `inherited`,
  `url`, `expires_at` — `interfaces/http/track_row.py:502-519`. Ids virtuales sin URL salvo `available` (:522-538).
- **O:** perfiles `p1`=192, `p2`=320, `p3`=480, `p4`=720, `p5`=1200 — `media/artwork_profiles.py:11-17`.
- **O:** `MediaResource.MOSAIC = "mosaic"` ya existe en `media/ticket.py:71`; ADR-0006 §9 reserva `res=mosaic`
  (TTL 24 h, `0006:262,268`) y su enmienda M27 deja «`mosaic` sigue como estaba: llega con M28» (`0006:610`).
- **O:** **no existen** `mosaic_components`, `mosaic_key_current` ni `kind = generated_mosaic` en el código ni en
  migraciones; `migrations/versions/0039_artwork.py:44` dice «`generated_mosaic` llega con los mosaicos». Hace
  falta migración en la opción A.
- **O:** `playlist_item` ya promociona a `persistent` todos los eslabones de la cadena de portada de sus pistas
  (`m27-artwork.md:463`).
- **O:** ADR-0009:249 reserva el evento durable por usuario `playlist.artwork_changed` (`playlist_id`,
  `artwork_ref`); M27 añadió `artwork.changed` (`0009:5`, `0009:400`: «sigue siendo diseño: llega con M28»).
- **O:** ruta prevista `GET /media/mosaic/{mosaic_key}/{profile}` (ADR-0007:245). Conflicto abierto: ADR-0011 §7:189
  la pone **sin** `{profile}` (`artwork-adr-vs-code.md:233`).

### 2.2 Cliente

- **O:** `PlaylistSummary.fromJson` **no lee** `artwork` — `MeloraClient/lib/data/api/playlists_repository.dart:18-48`.
- **O:** todas las portadas de playlist son el degradado del mock: `mock_catalog.coverGradientForList(playlist.id)`
  en `desktop_sidebar.dart:274`, `desktop_library_screen.dart:314`, `library_index_screens.dart:293`,
  `library_hub_screen.dart:378`, `detail_scaffold.dart:1548`, `desktop_home_screen.dart:277`,
  `home_screen.dart:530` (y `home_screen.dart:405`).
- **O:** `PlaylistCard` (`ui/playlist_card.dart:19-25`) documenta que el mosaico de D-10/D-41 se sustituye por el
  degradado porque es lo que dibuja el diseño; la variante `grid` pinta el **título dentro** de la portada (:85-98),
  fiel a html M:210.
- **O:** `HeroHeader` recibe la portada como `Widget artwork` del llamador (`ui/hero_header.dart:21,34,65`): el
  cambio en la cabecera es local al llamador.

### 2.3 Lo que ya decidió ADR-0007 §6/§6.1 (O, `0007-artwork.md:120-180`)

- Clave `sha256(layout_version ‖ kind ‖ tile_count ‖ h_1…h_n)` con `content_hash` de las componentes.
- 4 ⇒ 2×2; 3 o 2 ⇒ «composición adaptada» (**sin diseñar**, `artwork-size-inventory.md:117`); 1 ⇒ portada única;
  0 ⇒ «artwork genérico de Melora».
- «Válida» = cadena del §5 en `available`; una pista sin portada se **salta**, no deja hueco. **No dice nada de
  deduplicar**: dos pistas del mismo álbum darían dos celdas iguales (I).
- Ventana `mosaic_scan_limit` = 50.
- Fichero `/data/media/generated/mosaic/<key>.webp`, fila `artwork` `generated_mosaic` con `mosaic_components`;
  `mosaic_key_current` en la playlist; generación perezosa.
- Disparadores A (mutación, síncrono), B (portada de un ítem, asíncrono, debounce 60 s en el worker), C (mix), D, E.
- Componentes `persistent` en la misma transacción que publica la clave (§7, :195-199); mosaicos fuera del backup
  con esa condición (§8.6).
- Alternativa «el cliente genera los mosaicos» **rechazada** (:33) por trabajo repetido y resultados divergentes.
- Portada subida: fuera de v1 (D-10); el modelo la admitiría con `Playlist.artwork_id`.
- Privacidad: se sirve con la misma autorización; nada público (:137).

### 2.4 Alcance

- **O:** no hay código de mixes en el servidor; los mixes son **M23** (`implementation-plan.md:135`). M28 sólo puede
  tocar **playlists**. Las filas M18/E14 siguen aplazadas.
- **O:** «Liked songs» no tiene portada de mosaico en ningún prototipo (icono ♥ en móvil, pestaña en escritorio).

## 3. Opciones para producir el mosaico

**Esto es arquitectura: cualquier opción distinta de A enmienda ADR-0007 y la decide el owner.**

### A. ADR-0007 §6 tal cual (imagen compuesta en el servidor)

- Hace: migración (`generated_mosaic`, `mosaic_components`, `mosaic_key_current`), composición con Pillow en
  `image_cpu`, P1-P4 perezosos, ruta `/media/mosaic/{key}/{profile}` con ticket `res=mosaic`, disparadores A/B con
  debounce en el worker, limpieza §8.3 a 7 días, comprobación de reconciliación §8.5, evento.
- A favor: una petición y una decodificación por portada; la decisión ya está tomada y auditada; BlurHash propio del
  mosaico posible.
- En contra: es la pieza más grande (worker, GC, ruta y ticket nuevos, migración); resolver el conflicto
  `{profile}` ADR-0011/0007; BlurHash del mosaico inexistente hasta generarlo (opciones a/b/c en
  `artwork-placeholder-research.md:114-120`); más superficie de decodificación en la API ([DA-7] aceptado).

### B. Composición elegida por el servidor, dibujada por el cliente

- El servidor calcula la composición **al leer** (ADR §6.1 «regla base»: la composición es la verdad y recalcularla
  es una consulta indexada sin imagen, `0007:143-145`) y devuelve en el resumen y en el detalle **≤4 objetos
  `artwork` ordenados** (los mismos de §2.1). El cliente los coloca en 2×2 con `ArtworkImage`.
- A favor (O): las componentes ya son `persistent` por `playlist_item` (`m27-artwork.md:463`), así que la condición
  §7/§8.6 se cumple sin trabajo; no hay fichero, ni GC, ni ruta, ni ticket `mosaic`, ni conflicto de `{profile}`;
  `artwork-placeholder-research.md:116-118` (opción a) ya proponía esta forma para el BlurHash; cada celda reutiliza
  la caché del cliente por `(artwork_id, perfil)`, que las filas de la playlist ya llenan.
- **I (lectura mía, no establecida):** la razón del rechazo en ADR-0007:33 («resultados divergentes») desaparece si
  el servidor elige las componentes; queda la de «trabajo repetido», que aquí es maquetar 4 imágenes, no componer.
- En contra: 4 peticiones/decodificaciones por portada (barra lateral 4 × P1; Home 150 px ⇒ celdas de 75 ⇒ P1;
  cabecera 196 ⇒ celdas de 98 a 2× ⇒ P2); se pierde compartir un fichero entre playlists (irrelevante sin fichero);
  enmienda de ADR-0007 §6 y ADR-0006 (`res=mosaic` quedaría sin uso); la frescura sigue necesitando un evento cuando
  cambie la composición por disparador B.

### C. Cliente puro con las primeras filas del detalle

- Descartable: los listados (`/me/playlists`) no llevan filas, y cada cliente decidiría distinto.

## 4. Spotify primero

**No tengo acceso web en este encargo**, así que no hay fuentes ni enlaces. Lo siguiente es **conocimiento previo
sin verificar**, y sólo sirve para formular la pregunta:

- (sin verificar) Spotify compone un 2×2 con las portadas de **álbumes distintos** de las primeras pistas cuando hay
  al menos cuatro; con menos, muestra **una sola portada** (la de la primera pista); sin pistas, un icono genérico de
  nota musical sobre gris.
- (sin verificar) Permite **subir una portada** personalizada en playlists propias.
- (sin verificar) «Liked Songs» tiene una portada fija (degradado con corazón), nunca mosaico.

**Recomendación:** encargar a `integration-researcher` la verificación (oficial frente a terceros, con enlaces) antes
de cerrar Q2, Q3 y Q4.

## 5. Brecha

| Pieza | Clasificación | Evidencia |
|---|---|---|
| Aspecto del mosaico (celdas, separación, radio, título encima en Home) | **ambiguo** (bloqueante) | §0; html M:207-211 |
| Qué portadas entran (pistas vs álbumes distintos) | **ambiguo** (bloqueante) | D-10 «canciones o álbumes»; ADR-0007 §6 sin dedupe |
| Composición con 1-3 portadas | **ambiguo** (bloqueante) | ADR «adaptada», sin diseñar (`artwork-size-inventory.md:117`) |
| 0 portadas / playlist vacía | **ambiguo** | ADR «genérico de Melora» vs prototipo y cliente: degradado + iniciales |
| Dónde se compone (A/B) | **ambiguo** (bloqueante, ADR) | §3 |
| `artwork` del resumen de playlist | **falta contrato de backend** | `playlists.py:277-287`; cliente no lo lee (`playlists_repository.dart:29-38`) |
| Evento de cambio de portada de playlist | **falta contrato de backend** | `playlist.artwork_changed` reservado (`0009:249`) vs `artwork.changed` de M27 |
| Sustituir `coverGradientForList` en las 8 llamadas | **claro** una vez exista el contrato | §2.2 |
| Liked Songs sin mosaico | **claro** (I, pendiente de confirmar) | html M:1458, html E:1092 |
| Mixes | **futuro** (M23) | `implementation-plan.md:135` |
| Portada subida | **futuro** (fuera de v1, D-10) | `open-questions.md:138` |

Riesgo de contrato (I): el campo nuevo debe ser **aditivo** y no cambiar ningún discriminador por presencia de clave
en el cliente instalado (ya pasó con un campo nuevo antes).

## 6. Preguntas para el owner

1. **Q1 · Bloqueante (visual).** Los prototipos no tienen mosaico. ¿Cómo se ve?
   - Recomendación: 2×2 sin separación, mismo radio que la portada actual de cada sitio; en la tarjeta de Home
     (150) se **mantiene el título encima** con el sombreado inferior que ya tiene (html M:209-210).
   - Opciones: (a) lo recomendado; (b) 2×2 sin título encima en Home (el título sólo debajo, como las demás
     tarjetas); (c) pedir un diseño nuevo antes de especificar.
2. **Q2 · Bloqueante (datos).** ¿Qué portadas entran?
   - Recomendación: las **primeras cuatro portadas distintas** (por `content_hash`) en el orden de la playlist,
     saltando pistas sin portada.
   - Opciones: (a) distintas; (b) primeras cuatro pistas tal cual, aunque se repita el álbum (ADR-0007 literal).
3. **Q3 · Bloqueante (comportamiento).** Con 1-3 portadas distintas:
   - Recomendación: **una sola portada** (la primera), sin composiciones de 2 o 3, a confirmar con Spotify.
   - Opciones: (a) una sola; (b) composiciones adaptadas de 2 y 3 (hay que diseñarlas).
4. **Q4 · Playlist vacía o sin portadas.**
   - Recomendación: seguir con **degradado + iniciales**, que es lo que dibujan el prototipo y el cliente.
   - Opciones: (a) degradado + iniciales; (b) un genérico de Melora (icono de nota), como dice el ADR.
5. **Q5 · Bloqueante (arquitectura, requiere ADR).** ¿Dónde se compone?
   - Recomendación: **B** (el servidor elige ≤4 componentes, el cliente las coloca), por el ahorro de §3; enmienda
     ADR-0007 §6.
   - Opciones: (a) A, el ADR tal cual; (b) B con enmienda; (c) decidirlo tras un informe de `system-architect`.
6. **Q6 · Liked Songs.** ¿Se queda con su portada fija (♥ sobre degradado)? Recomendación: **sí**, sin mosaico.
7. **Q7 · Alcance.** ¿Mixes fuera de M28 (llegan con M23)? Recomendación: **sí**.
8. **Q8 · No bloqueante (contrato).** ¿Evento propio `playlist.artwork_changed` (ADR-0009) o basta con que el
   cliente relea la playlist al recibir `artwork.changed` / `playlist.changed`? Recomendación: decidirlo en la spec
   según la opción de Q5; con B probablemente basta el evento de playlist existente más `artwork.changed`.
9. **Q9 · Investigación.** ¿Autorizas encargar a `integration-researcher` cómo lo hace Spotify (con enlaces) antes
   de cerrar Q2-Q4? Recomendación: **sí**.
