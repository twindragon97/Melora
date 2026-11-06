# M10 v2 — Lo construido (contratos y comportamiento reales)

Fecha: **2026-10-18**. Commits `f62f324`..`49e1d76` (código) sobre el diseño
`docs/specifications/m10-v2-design.md`. Donde el diseño y este documento
difieren, **manda este**: describe el código. Decisiones: D-209 a D-215
(`docs/discovery/open-questions.md`).

Anexo de varios documentos que no se reescribieron enteros; cada uno apunta a
la sección que le toca:

| documento | sección de aquí |
|---|---|
| `m7-search.md` §3.1 y §3.1.1 | §1, §2, §3 |
| `m6-catalog.md` (tabla de rutas, `GET /api/v1/artists/{artist_id}`) | §4 |
| `m10-saves.md` §2.3 y cabecera | §5, §6 |
| `m10-external-library.md` §7.5 | §7 |

---

## 1. Búsqueda: artistas sin duplicados, contrato aditivo

`GET /api/v1/search`: `artists` **conserva** las dos secciones
`{on_your_server, not_on_your_server_yet}` (un cliente antiguo sigue
funcionando; enmienda §8.3 del diseño). Lo que cambia es la composición
(`routes/search.py`, `merge_artist_sections`):

- Un artista externo cuyo `browse_id` resuelve a un artista del catálogo
  (`resolve_catalog_artists`, ADR-0025 §5) lleva además
  `catalog_artist_id: uuid`. Campo **opcional**: si no hay identidad, no viene.
- Ese artista del catálogo **no** se repite en `on_your_server`.
- Un artista del catálogo con canal de YouTube Music
  (`browse_ids_of_artists`, ADR-0025 §7) que el proveedor no devolvió pasa a
  `not_on_your_server_yet` como `{browse_id, name, catalog_artist_id}`,
  **delante** de los resultados del proveedor.
- Un artista del catálogo sin canal se queda en `on_your_server` como antes.

Cliente: un artista con `browse_id` abre la página externa; sin él, la ruta del
catálogo (§7). Canciones y álbumes no cambian.

**Matiz frente a `m7-search.md` §3.1** («con `external.status` distinto de `ok`,
los bloques `not_on_your_server_yet` vienen vacíos»): para **artistas** ya no
es cierto. Con el proveedor caído, un artista del catálogo con canal sigue
saliendo en `artists.not_on_your_server_yet`, porque viene de la base de datos.
Canciones y álbumes sí siguen vacíos.

## 2. Páginas externas: `video_id` en las filas del catálogo

Toda fila **del catálogo** que emiten las páginas externas (álbum, `top_tracks`
y `on_your_server` del artista, género) y la consulta de §3 lleva además
`video_id` (el de `track_recording`; puede faltar si la pista no tiene mapeo).
Aditivo. El cliente lo usa para casar filas al sondear.

### 2.1 `GET /api/v1/external/artists/{browse_id}`

- `?language=` opcional, patrón `^[a-z]{2}(-[A-Z]{2})?$`. Mal formado → **422**.
  Bien formado y fuera de la lista blanca, o ausente → `en`. Lista blanca
  (`SUPPORTED_LANGUAGES`, `providers/catalog.py`): **sólo `en`**. Añadir un
  idioma exige antes la prueba de contrato del adaptador en ese idioma. El
  cliente manda el idioma de Settings → Appearance (hoy siempre `en`).
- `artist.description: string | null`: texto plano normalizado en el adaptador
  (sin caracteres de control salvo `\n`, espacios colapsados, párrafos a 2
  saltos como mucho, tope de **2000** caracteres en límite de palabra con `…`,
  vacío → `null`). Sin enlaces (`descriptionRuns` se ignora). No se registra en
  los logs.
- `artist.catalog_artist_id: string (UUID) | null` (M23c E2): el artista del
  catálogo al que pertenece el canal, o `null` si no tiene pareja. Mismo nombre
  y formato que en búsqueda y biblioteca externa; permite pedir su radio.
- `on_your_server`, **siempre presente** cuando la página carga:

  ```
  "on_your_server": { "tracks": [<fila del catálogo>…],   # hasta 5
                      "albums": [<resumen de álbum>…],    # hasta 10
                      "total_tracks": int }
  ```

  Sin identidad de catálogo para el canal: `{tracks:[], albums:[],
  total_tracks:0}` (no `null`, y **sin** `artist_id`, a diferencia del diseño
  B.5). Pistas y álbumes donde el artista es **principal**; artista oculto no
  aporta nada; pista visible si no está fundida y tiene audio, solicitud viva
  propia o fila en alguna página de álbum (D-150). Orden de pistas: con audio
  primero, luego título normalizado e id; álbumes: fecha, título, id
  (`interfaces/http/artist_on_server.py`). Catálogo compartido: no expone
  actividad ajena. Sin «See all».
- **Proveedor caído o limitado** (cuerpo vacío de `m7-search.md` §3.1.1): el
  cuerpo **no** trae `on_your_server`, `user_state` ni `available_actions`;
  el cliente los trata como ausentes.

### 2.2 `GET /api/v1/external/albums/{browse_id}`

Sin cambios de contrato salvo el `video_id` de §2. El cliente (D-209, D-214)
pinta en **toda** página de álbum de YouTube Music, guardado o no: Play y
Shuffle (suenan sólo las filas disponibles; Play nunca descarga), el recuadro
de estado (`_StatusCard`) con el resumen de todas las filas, Download por fila
(fila externa → `POST /me/downloads/search-result`; fila del catálogo sin audio
→ `POST /me/downloads`) y Save/Saved. **Download all deshabilitado** («Coming
soon», `supportsBulkDownload:false`), como en las playlists: queda para D-210
(`docs/roadmap.md`, «Pendiente decidido»). Sin edición de pistas.

## 3. `POST /api/v1/catalog/track-rows/lookup` (nuevo)

```
POST /api/v1/catalog/track-rows/lookup
{ "video_ids": ["…", …] }   # 1..200, cada uno ^[A-Za-z0-9_-]{11}$, sin repetidos
→ 200 { "rows": { "<video_id>": <fila del catálogo> | null } }
```

- Sólo base de datos, sin proveedor. Misma composición que las filas de la
  página de álbum externo (visibilidad, disponibilidad, acciones y `user_state`
  **del que llama**); pista no visible o sin materializar → `null`.
- Sesión obligatoria. Cuerpo inválido (vacío, >200, formato, repetidos, campos
  extra) → 422.
- Limitador por usuario: `MELORA_TRACK_ROWS_LOOKUP_RATE_LIMIT_PER_MINUTE`
  (por defecto **60**, rango 1-6000; `platform/config.py`, pasado en
  `docker-compose.yml`). Lleno → **429** `rate_limited` con `Retry-After`. El
  diseño A.5 decía «sin cupo propio»: lo añadió la auditoría (`04d180d`).
- Cliente: tras un `POST` de descarga correcto, un tick inmediato; después
  sondeo mientras haya filas vivas (incluidas las ya en curso al abrir la
  página), con contador de generación y pausa en segundo plano. Cada fila que
  vuelve sustituye a la que había; las `null` se quedan como estaban.

## 4. `GET /api/v1/artists/{artist_id}` (catálogo)

Añade, aditivos:

- `youtube_music_browse_id: string | null`, de `browse_ids_of_artists`
  (ADR-0025 §7).
- `on_your_server: {tracks, albums, total_tracks}` con la misma forma, topes
  (5/10) y reglas que §2.1.

Cliente, ruta `/catalog/artist/:id` (`CatalogArtistScreen`): con
`youtube_music_browse_id` hace `context.replace` a la página externa (Atrás no
vuelve al resolutor); sin él pinta la **página de reserva** (D-212): nombre,
sus pistas y álbumes en el servidor y Follow de catálogo, sin «Similar
artists». Todo punto de entrada que abría un artista del catálogo pasa por
ahí.

## 5. Contexto de escucha `external_album` (D-215, migración 0031)

- `0031_listen_external_album`: octavo `context_kind` `external_album`, columnas
  `context_external_album_browse_id` y `context_external_album_title`
  (foto del título: no hay fila en `album` con que unir). CHECK de coherencia:
  `external_album` exige las dos no nulas y las demás columnas de contexto
  nulas; cualquier otro contexto, las dos nulas. El `downgrade` falla si hay
  escuchas con ese contexto.
- Ingesta: `context: {"kind":"external_album", "id":"<browse_id>",
  "title":"…"}`; `id` con el formato de álbum de YouTube Music
  (`ALBUM_BROWSE_ID_PATTERN` / `is_album_browse_id`, en `providers/catalog.py`);
  `title` de 1 a 500 caracteres, rechazado si contiene cualquier carácter de
  categoría Unicode C.
- `GET /me/recently-played`: `{"kind":"external_album", "external_album":
  {"browse_id","title"}, "last_played_at"}`.
- Cliente: reproducir desde la página de álbum externo registra ese contexto;
  la cola muestra «Playing from» con el título; la tarjeta de recientes abre la
  página externa.

## 6. `m10-saves.md`: qué cambia

El álbum de YouTube Music (guardado o no) tiene los controles de playlist de
§2.2. Save sigue siendo sólo añadirlo a la biblioteca (D-207, D-214).

## 7. `m10-external-library.md` §7.5: Library → Artists

Las tarjetas no cambian de fusión (D-205). Una tarjeta de un artista del
catálogo sin pareja externa abre `/catalog/artist/:id`, que ahora resuelve
(§4): si el artista ya tiene canal, la página viva; si no, la de reserva.
Seguir desde el catálogo (D-193) sólo sobrevive en la página de reserva
(ADR-0024 §10).
