# ADR-0024 — Likes, álbumes guardados y artistas seguidos

- Estado: **aceptado** (2026-10-18, M10), con las enmiendas de §3, §4 y §5 ya
  insertadas en ADR-0011 y ADR-0001 (por anclas de texto). Lo aprobó el
  orquestador con la especificación `docs/specifications/m10-saves.md`.
- Especificación: `docs/specifications/m10-saves.md`.
- Decisiones del owner que lo motivan: D-185, D-186, D-187, D-188, D-189,
  D-190, D-191, D-192, D-193, D-194, D-195, D-196, D-197, D-198 (y D-03,
  D-12, D-18, D-38, D-99).
- Enmienda: **ADR-0011 §10.6** (`like` en todos los estados del catálogo),
  **ADR-0011 §8** (significado de `user_state`), **ADR-0001 §9** (merge con
  likes únicos).

## Contexto

M10 construye el estado privado **no ordenado a mano** del usuario: likes de
pista, álbumes guardados y artistas seguidos. Varios ADR ya lo daban por hecho
sin haberlo construido:

- ADR-0003 L73/L88: el módulo Library posee likes, álbumes guardados, follows y
  el contenido/orden de Liked Songs.
- ADR-0004 L67/L81/L111: son `UserPrivateState` por usuario. ADR-0006 L156:
  borrar un usuario los borra.
- ADR-0001 L284: el merge reescribe likes «respetando restricciones de
  unicidad»; ADR-0023 §3 dejó claro que la excepción de duplicados es sólo para
  playlists.
- ADR-0011 §8 y §10.4 definen `user_state {is_liked, added_at, in_library}`
  sin decir qué significan `added_at` e `in_library`; el servidor los emite
  fijos (`track_row.py` L377).
- ADR-0011 §10.6 L462 pone `like` sólo en filas `available`; D-38 y D-186
  permiten dar like a una pista sin audio.
- ADR-0012 L222-241: Last.fm escribirá likes (M21/M22) con su propio estado de
  sincronización.

Spotify (`docs/discovery/library-saves-research.md`): Liked Songs es una
colección única por usuario ordenada **sólo** por fecha (§1, oficial por
`timestamped_ids`); guardar un álbum no likea sus canciones (§3, oficial);
seguir es una relación usuario → artista sin efecto sobre canciones (§4,
oficial); todo esto es privado (§6).

## Decisión

### 1. Tres relaciones privadas, únicas y tipadas

`track_like (user_id, track_id, liked_at)`, `saved_album (user_id, album_id,
saved_at)`, `followed_artist (user_id, artist_id, followed_at)`, con clave
primaria `(user_id, <entidad>_id)` e índice `(user_id, fecha DESC, id DESC)`
para el listado y otro por la entidad. Migración `0027_library_saves`.

- `user_id` → `app_user` **`ON DELETE CASCADE`** (D-24, ADR-0006 L156), y las
  tres en `USER_SCOPED_TABLES` y en el `TRUNCATE` del bootstrap de pruebas.
- Entidad → `track`/`album`/`artist` **`ON DELETE RESTRICT`**, como `listen` y
  `playlist_item`. Un like no puede perderse en silencio: un merge (M24) que
  borrase A antes de reescribir sus likes fallaría con `RESTRICT` y los
  perdería sin error con `CASCADE`.
- `melora_app`: `SELECT, INSERT, DELETE`, **sin `UPDATE`**: el alta idempotente
  es `INSERT … ON CONFLICT DO NOTHING` y nada de M10 reescribe una fecha.
- **Sin columna de origen.** El estado de sincronización con Last.fm de
  ADR-0012 L235 (`local_state`, `last_known_remote_state`, `origin`,
  `revision`) es una tabla propia por `(user_id, identidad)`; M21 la crea sin
  tocar `track_like`.

**Alternativas descartadas:**

- *Una tabla polimórfica de «guardados»* `(user_id, kind, entity_id, saved_at)`,
  que es hacia donde va la Web API de Spotify en 2026 (research §7, punto 4):
  pierde las FK reales hacia `track`/`album`/`artist` (no hay FK polimórfica en
  Postgres), con lo que el `RESTRICT` y el borrado coherente pasarían a
  depender del código. Tres tablas pequeñas con la misma forma cuestan tres
  bloques de SQL literal, no una abstracción.
- *Liked Songs como playlist de sistema*: arrastraría duplicados (D-175),
  orden manual, borrado blando (D-180) y salir en «Add to playlist», y habría
  que prohibir cada cosa caso a caso (Q2 del discovery). ADR-0003 L88 y
  ADR-0011 L386 ya la tratan como lista propia (`kind: liked_songs`).
- *Columna `origin` ahora*: no tiene productor hasta M21 y ADR-0012 la pone en
  otra tabla; sería una columna muerta.

### 2. Escrituras idempotentes por id, sin `If-Match`

`PUT` y `DELETE` sobre `/api/v1/me/library/{tracks|albums|artists}?id=<uuid>`.
`PUT` de algo ya presente responde 200 con la **fecha original** (no la sube);
`DELETE` de algo ausente responde 204. Sin `If-Match` ni `revision`: la
colección no tiene orden propio ni campos editables que una escritura
concurrente pueda pisar, y repetir cualquiera de las dos operaciones da el
mismo estado final. Sin `Idempotency-Key` por el mismo motivo (ADR-0011 L105
la pide para creaciones con efectos no repetibles, que esto no es).

- **El id va en la query**, no en la ruta: la especificación de M9 prohíbe
  `track_id` en la ruta porque la ruta se registra junto a la petición y la
  query se tapa entera (M8 §1.1). Spotify usa la misma forma desde 2026
  (`?uris=`). Medido por el orquestador el 2026-10-18 en el registro del api
  de desarrollo: las líneas de acceso salen como `GET /api/v1/search?<redactado>`
  (`entrypoints/api_entrypoint.py`, configuración del registro de acceso).
- **Permiso: `library.manage.own`** para las tres relaciones, el que ya exige
  `like` (`track_row.py` L227). El catálogo de permisos está congelado
  (ADR-0006 §1): seguir y guardar son la misma capacidad («gestionar mi
  biblioteca») y no justifican uno nuevo. La lectura sólo exige sesión, como
  las playlists (M9): retirar el permiso de gestión no debe esconder la
  biblioteca propia.
- **Visibilidad al escribir, nunca al leer, sin oráculo:**
  - like: el predicado de `is_track_addable_by_user` (D-186: sin audio sí;
    D-188: nunca externas), que gana la cláusula «o ya likeada por ti» para
    que se siga cumpliendo su invariante («se puede actuar sobre lo que puede
    salir como fila para el usuario»), ahora que Liked es una de esas filas. La
    ingesta de `listen` sigue sin usarlo (H1 de M8).
  - seguir artista: `artist_visible_sql`, el predicado de su página (D-193)
    (desde M10 v2, sólo desde la página de reserva: §10).
  - guardar álbum: la misma comprobación que su página, **existencia**. Se
    midió que `melora_app` sólo tiene `SELECT` sobre `album` (`0006`; `0022`
    concede `INSERT` sólo sobre `artist, track, track_artist`) y que el único
    `INSERT INTO album` del servidor es la semilla de demo: ningún usuario crea
    álbumes navegando, así que todo álbum es catálogo compartido y guardar no
    expone más que verlo (coherente con `docs/improvements.md` §25 nota 6). No
    se introduce un predicado `album_visible_sql` sin variación real; si la
    página de álbum gana un filtro, guardar lo hereda en el mismo cambio.
  - Inexistente, no visible o fusionada ⇒ el mismo 404 con el mismo cuerpo.

    > **Enmienda 2026-11-13 (M24d, ADR-0043).** «Fusionada» deja de dar 404:
    > el id antiguo **resuelve a la superviviente** y la acción se aplica sobre
    > ella. Inexistente y no visible siguen dando el mismo 404. Además,
    > `contains` responde con **las claves que se pidieron** y el valor de la
    > superviviente, porque el cliente instalado descarta una clave que no haya
    > pedido.

    Una relación que ya existe no se vuelve a comprobar (es mía y ya la vi), y
    `DELETE` nunca comprueba visibilidad. Los listados y `contains` muestran lo
    propio aunque haya dejado de verse.

### 3. `like` en todos los estados del catálogo (enmienda de ADR-0011 §10.6)

`like` se anuncia en los siete estados de una pista del catálogo, entra en
`SERVED_ACTIONS` en una pieza posterior a la que crea su `PUT`, y sigue atada
a `library.manage.own`. Una sola acción significa «puede dar y quitar like»; el
sentido lo decide el cliente con `user_state.is_liked`. Ninguna fila externa la
anuncia. Las páginas de álbum y artista ganan `user_state` (`is_saved` /
`is_followed` y su fecha) y `available_actions` (`save_album` /
`follow_artist`), aditivos.

> **Texto a insertar en ADR-0011**, como nota en blockquote justo después de la
> nota de `add_to_playlist` de §10.6 (tras L469, antes de la nota de
> `matching` de L471):
>
> > **`like` en todos los estados de catálogo (M10, 2026-10-17, D-186, D-188,
> > ADR-0024 §3).** Las filas `not_available`, `matching`, `needs_pick`,
> > `queued`, `downloading` y `failed` también anuncian `like`: un like no
> > depende del audio (D-38, L425). Es **una** acción para los dos sentidos; el
> > cliente elige «Like» o «Unlike» con `user_state.is_liked`. Exige
> > `library.manage.own`. Una fila externa **nunca** la anuncia. Las páginas de
> > álbum y de artista anuncian `save_album` y `follow_artist` con el mismo
> > permiso.
>
> Y en la fila `available` de la tabla (L462), al final: «(`like`, en todos
> los estados desde M10: ver nota de abajo).»

### 4. Significado de `user_state` (enmienda de ADR-0011 §8)

`user_state` es propiedad del par `(usuario, pista)`, igual en cualquier lista:

- `is_liked`: existe el like.
- `added_at`: `liked_at`, o `null`. La fecha de alta en una playlist ya viaja en
  el sobre de cada ítem de playlist (M9); que `added_at` cambiase de
  significado según la lista haría el campo ambiguo.
- `in_library`: liked **o** en alguna playlist viva del usuario. Se conserva y
  se define porque la evolución de `/api/v1` es sólo aditiva (ADR-0011 L42) y
  un `false` permanente mentiría. Su coste es una subconsulta `EXISTS` por
  pista dentro de la misma consulta por página que el like.

Se compone en **todas** las listas que emiten filas de catálogo, con **una**
consulta por página (`unnest(:ids)` + `LEFT JOIN track_like` + `EXISTS` sobre
`playlist_item`/`playlist`), llamando al módulo Library y sin unir con tablas
del catálogo (frontera 2 de ADR-0003). `track_list_item_body` recibe
`user_state` como argumento obligatorio: una lista nueva que no lo componga
falla en vez de emitir `false`.

> **Texto a insertar en ADR-0011**, como nota en blockquote justo después del
> bloque de `user_state` de §8 (tras L325):
>
> > **Significado de los tres campos (M10, 2026-10-17, ADR-0024 §4).**
> > `user_state` es del par `(solicitante, pista)` y vale lo mismo en cualquier
> > lista. `is_liked`: hay like. `added_at`: la fecha del like, o `null`; la
> > fecha de alta en una playlist va en el sobre del ítem, no aquí.
> > `in_library`: `is_liked` o la pista está en alguna playlist **viva** del
> > solicitante. Se compone con una consulta por página.

### 5. Merge con likes únicos (enmienda de ADR-0001 §9)

Si A y B tienen like del mismo usuario, el merge `A → B` conserva **uno**, con
la **fecha más antigua** (`LEAST`), en la misma transacción que el resto del
merge: el usuario likeó «esa canción» desde la primera fecha, y conservarla
mantiene su posición en Liked. M10 no implementa el merge (llega en M24).

> **Texto a insertar en ADR-0001**, como nota en blockquote justo después de la
> nota de M9 del punto «Merge» de §9 (tras L290):
>
> > **2026-10-17 (M10, ADR-0024 §5).** Los likes son relación única
> > `(user_id, track_id)`. Al fusionar `A → B`, cada like de A se reescribe a B
> > y, si el usuario ya tenía like en B, se conserva **uno** con
> > `liked_at = LEAST(a, b)`, en la misma transacción (`INSERT … SELECT … ON
> > CONFLICT DO UPDATE SET liked_at = LEAST(…)` y después `DELETE` de los de
> > A). `track_like.track_id` es `ON DELETE RESTRICT`: el merge tiene que
> > hacerlo explícitamente. Este ADR no define merge de álbumes ni de
> > artistas; si M24 lo trae, la misma regla vale para `saved_album` y
> > `followed_artist`.
>
> Y en L340, al final de la viñeta de `merge`: «(Para likes, regla en
> ADR-0024 §5.)»

### 6. Listados con cursor, resumen y consulta de like

`GET /me/library/{tracks|albums|artists}` paginan por **keyset** `(fecha DESC,
id DESC)` con el cursor opaco de `/me/history` (ADR-0011 L83: las listas
mutan mientras se paginan). El cursor se mueve de `playback` a
`melora/platform/pagination.py` sin cambiar su formato, porque `library` no
importa `playback`. Un cursor manipulado sólo desplaza la página dentro de los
datos del propio usuario. Las vistas alternativas (título, artista, álbum, A-Z,
por artista) son **del cliente** y se recuerdan en el dispositivo (D-187,
D-184); el cliente carga todas las páginas al abrir.

`GET /me/library/summary` devuelve `liked_tracks` (incluidas las sin audio),
`playlists` (vivas), `saved_albums` y `followed_artists` del solicitante: los
contadores del hub, sidebar y perfil (D-197) dejan de derivarse en el cliente.

`GET /me/library/tracks/contains?ids=` (máx. 50) responde si cada pista está
likeada; lo necesita el corazón del reproductor, que guarda un `Track` sin la
fila de origen. Sólo consulta los likes del solicitante, **sin** comprobar
visibilidad: una pista likeada que dejó de verse responde `true` (sigue siendo
suya, igual que sigue en Liked) y un id inexistente responde `false` porque
trivialmente no está. Sin oráculo: sólo revela los likes propios. Es una
adición a las rutas que fijó el orquestador, con la forma de Spotify
(`/me/library/contains`).

### 7. Liked Songs como contexto de escucha (D-196)

`listen` gana el contexto **`liked_songs`** (migración
`0028_listen_liked_songs_context`), **sin id**: hay una Liked por usuario y es
la del `user_id` de la escucha, así que no hay nada que referenciar ni cuya
propiedad comprobar. El CHECK de coherencia exige todas las columnas de
contexto con id a `NULL`; `parse_context` rechaza un `id`. `GET
/me/recently-played` gana `{"kind": "liked_songs", "liked_songs":
{"track_count": n}}`, tratado explícitamente: la regla de M8 manda los
contextos sin id al álbum de la pista, y Liked no es ese álbum. Es la misma
forma que el contexto `playlist` de M9 (ADR-0023 no la fijó como ADR; la fija
`m9-playlists.md` §2.3), más simple por no llevar id.

Alternativa descartada: enviar la escucha como `other` y dejar Liked fuera de
«Recently played»; el owner pidió lo que hace Spotify (D-196).

### 8. Cliente: optimista con vuelta atrás (D-195)

Un único controlador con superposición optimista por entidad sobre lo que dice
el servidor; si una escritura falla se deshace **sólo** esa y se avisa; las
relecturas al abrir no pisan escrituras en vuelo; se invalida al cerrar sesión.
Reemplaza el atrezo de `library_controller.dart` (T1/T9/T10 del discovery).

### 9. Externos en biblioteca (D-199, D-200, D-203 a D-205; 2026-10-17)

- **Seguir un artista de YouTube Music** es una cuarta relación privada,
  `followed_external_artist (user_id, provider, browse_id, name, followed_at)`,
  acceso directo a la página viva. Listado propio que el cliente mezcla con
  el del catálogo. **Seguir es por identidad** (ADR-0025): si el canal es de
  un artista del catálogo (id exacto de YTM o MBID común), hay una sola
  tarjeta que abre la página viva, el estado es la unión de las dos
  relaciones, dejar de seguir borra las dos y el resumen no cuenta dos veces.
  Sin identidad confirmada se ven las dos.
- **Guardar un álbum de YouTube Music** es una quinta relación privada,
  `saved_external_album`, acceso directo a la página viva; **no** toca el
  catálogo (D-207, que sustituye a D-200). Sin deduplicar contra álbumes
  del catálogo.
- Migraciones `0029_external_library` y `0030_artist_identity`. Detalle:
  `m10-external-library.md`.

### 10. Seguir desde el catálogo, sólo en la página de reserva (M10 v2, 2026-10-18; D-211, D-212)

La página de artista es la de YouTube Music y allí se sigue con
`followed_external_artist`. `followed_artist` (D-193, comprobación con
`artist_visible_sql` de §2) sólo se alcanza desde la página de reserva de un
artista sin canal conocido. La semántica de unión de §9 no cambia: cuando ese
artista gana canal, las dos relaciones son una sola identidad. Ver ADR-0025 §7.

## Consecuencias

- Positivas: likes sin audio, idempotencia sin infraestructura nueva, un
  predicado de visibilidad por entidad, `user_state` veraz en toda fila sin
  N+1, Liked como contexto propio, y el merge de M24 con una regla escrita.
- Negativas:
  - Cada página de cualquier lista paga una consulta más (likes + `EXISTS` de
    playlist).
  - Liked grande ⇒ muchas páginas al abrir (200 filas por página).
  - **Riesgo para M21:** un `DELETE` físico no conserva cuándo se quitó un
    like; la regla de conflicto de ADR-0012 L238 («gana el más reciente por
    timestamp») necesitará que el servicio de likes anote los cambios locales en
    la tabla de sincronización de Last.fm. M10 no la crea; M21 tiene que
    engancharse al `PUT`/`DELETE` del servicio, no a la tabla.
  - Guardar un álbum depende de que la página de álbum no tenga filtro; si lo
    gana, los dos sitios cambian juntos (un comentario en cada uno lo recuerda).

## Revisar si

- Un usuario real llega a decenas de miles de likes y abrir Liked se nota
  (servir vistas ordenadas desde el servidor).
- Llega SSE (M19): `library.changed` con `scope` `likes|saved_albums|follows`.
- M21 necesita el origen de un like en la propia fila.
- Algún camino de usuario empieza a crear álbumes, o la página de álbum gana un
  filtro de visibilidad (entonces sí, un predicado único para página y guardar).
