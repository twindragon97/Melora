# M27 · Relleno al arrancar (D-251) y carátula que llega sola (D-252)

Diseño de seguimiento de `m27-artwork.md`. Sólo implementa las dos decisiones del owner del 2026-10-26
registradas en `docs/discovery/open-questions.md`. Escrito por `system-architect` sobre `19ebd12f`;
**enmendado el 2026-10-26** con la revisión de diseño (`docs/quality/m27-backfill-live-design-review.md`,
PASS con cambios) y la auditoría de diseño (`docs/quality/m27-backfill-live-design-audit.md`, PASS con
condiciones). Base actual: `361887a`.

**Estado:** F10 hecho (`fe9cdfc`). S-sw1 hecho (`361887a`). El resto, pendiente.

**Recomendación en una línea:** D-251 = una pasada SQL de álbumes + un barrido paginado y filtrado que
alimenta un carril de baja prioridad de la cola existente; D-252 = **id virtual HMAC, servido `pending`
sin URL, que sólo se materializa como alias al rellenar**, más un abanico alias←superviviente acotado en
la relectura del listener. **Sin migración** (0040 sigue libre) y **sin cambios de producción en el
cliente**.

Los textos marcados con su código (H1, C1…) son condiciones de la revisión o la auditoría y son
**vinculantes**.

---

## 0. Hechos de partida (medidos)

| Hecho | Dónde |
|---|---|
| Cola en memoria, `QUEUE_CAPACITY = 500`, descarta la más antigua; `_SETTLED_MEMORY = 2000`; `enqueue` ignora una clave ya `pending` o `settled` | `media/artwork_backfill.py` |
| `run_once` trata una entidad y devuelve 2 s; con `RateLimited` para 600 s sin consumir la entidad; cualquier otro fallo la asienta | `artwork_backfill.py` |
| `run_once` devuelve 2 s **también** cuando `lookup` da `None` (no hubo llamada al proveedor) | `artwork_backfill.py` |
| Toda lectura del relleno exige `artwork_id IS NULL` (`_TRACK_VIDEO_SQL`, `_ARTIST_PENDING_SQL`, `_BROWSE_ID_SQL`) y el `UPDATE` también | `artwork_backfill.py:56-92` |
| F10 (hecho): al rellenar una pista (rowcount 1) rellena sus álbumes `NULL` en la misma transacción | `_FILL_ALBUMS_OF_TRACK_SQL`, `artwork_backfill.py:65-68` |
| S-sw1 (hecho): `_FILL_ALBUMS_FROM_TRACKS_SQL`, sin `RETURNING` todavía | `artwork_backfill.py:71-78` |
| Encolado sólo perezoso: pistas con eslabón propio nulo, artistas con `ar_id is None`; álbumes **nunca** | `media/artwork_refs.py` |
| Biblioteca externa encola sus filas con `artwork_id is None` | `routes/external_library.py:262-264,402-404` |
| La cadena de pista es pista → álbum → artista; si está vacía se sirve `"artwork": null` | `artwork_refs.py:203-238`; `m27-artwork.md` §2.1 |
| Pista resoluble = tiene `track_recording` (de ahí sale `video_id`); artista resoluble = `browse_ids_of_artists` le da canal (`artist_provider_ref` de `youtube_music`, o MusicBrainz resuelto) | `artwork_backfill.py:79-82,148-154`; `catalog/artist_identity.py:252-290` |
| El llavero (`Keyring`) deriva subclaves por propósito con HKDF-SHA256 y etiquetas congeladas; los tickets firman con `derive(KeyPurpose.MEDIA)`; `app.py` ya tiene `keyring_provider` al construir `ArtworkRefs` | `platform/keyring.py:76-211`; `media/ticket.py:128-130`; `interfaces/http/app.py:628,645-647` |
| El llavero sólo conoce hoy `INITIAL_KEY_VERSION = 1` | `keyring.py:67,302-306` |
| La renovación firma ticket para todo id que no sea `unavailable`, desconocidos incluidos | `routes/media_tickets.py:244-254` |
| `artwork` admite filas sin `artwork_source`; `merged_into_id` con `ck_artwork_not_self_alias`; `melora_app` tiene `INSERT` en `artwork` | `migrations/versions/0039_artwork.py` |
| El reclamo del fetcher elige `pending/failed`, `merged_into_id IS NULL`, por `last_accessed_at DESC` | `media/artwork_fetch_store.py:64-81` |
| Janitor, almacenamiento y reclamos sólo evalúan `merged_into_id IS NULL`; el colapso comprime alias | `artwork_fetch_store.py` |
| Interés por sesión, por `artwork_id`, hoy 600 s, tope `MAX_INTERESTS_PER_SESSION = 2000` | `media/artwork_interest.py:23` |
| Los limitadores de la ruta de bytes cuentan **antes** de `_serve`: un `404 pending` gasta cupo | `routes/media_artwork.py:90-119` |
| El cliente con `pending` y `urlTemplate == null` no pide nada | `MeloraClient/lib/ui/artwork_image.dart:375` |
| El listener relee resolviendo **hacia delante** (alias → superviviente); `MAX_PENDING_ARTWORK_IDS = 5000` | `realtime/listener.py:41,272-297` |
| `ArtworkInterest` y `RealtimeListener` se construyen en la misma función | `realtime/lifecycle.py:68,98-104` |
| El hub cruza `{requested_id, artwork_id}` con el interés de cada sesión | `realtime/hub.py:538-580` |
| BD del owner: 163 pistas (26 con carátula), 11 álbumes (0), 8 artistas (1) | encargo |

---

## 1. D-251 — Relleno al arrancar

### 1.1 Pasada de álbumes (SQL puro, sin cola, sin proveedor) — **hecha en S-sw1**

Cubre el hueco que F10 no cubre: un álbum `NULL` cuyas pistas **ya** tienen carátula nunca verá un
relleno de pista.

- Toma la carátula de la **primera pista de la tracklist que tenga carátula** (L2): `WHERE
  t.artwork_id IS NOT NULL` y `ORDER BY at.album_id, at.disc_no, at.track_no` (única por
  `ux_album_track_position`, así que es determinista). Idempotente; nunca pisa una existente.
- Corre una vez al arrancar, antes del barrido, dentro de la tarea `artwork-backfill`. Un fallo de BD se
  registra y no detiene el bucle.
- **S-live2** le añade `RETURNING album.id, album.artwork_id` para aliasar cada álbum rellenado (§2.3).

### 1.2 Barrido paginado y filtrado, no encolado masivo

No se mete todo en la cola (500 de capacidad, descarta la más antigua). En su lugar:

- **Cursor por clave** (*keyset*) por tipo, en orden `TRACK → ARTIST → FOLLOWED_EXTERNAL_ARTIST →
  SAVED_EXTERNAL_ALBUM`, página 100. Pistas primero porque cada relleno de pista rellena su álbum (F10).
- **M1 — sólo entidades resolubles**, filtradas en la propia lectura:

  | Tipo | Condición, además de `artwork_id IS NULL AND id > :after ORDER BY id LIMIT :page` |
  |---|---|
  | `track` | `EXISTS (SELECT 1 FROM track_recording r WHERE r.track_id = track.id)` |
  | `artist` | tiene canal: `EXISTS` sobre `artist_provider_ref` con `provider = 'youtube_music'`, **o** referencia `musicbrainz` con `musicbrainz_lookup.status = 'resolved'` (la misma regla que `_BROWSE_REFS_OF_ARTISTS_SQL`). Alternativa equivalente: leer la página y descartar los ids que no salgan de `browse_ids_of_artists`, avanzando el cursor igualmente |
  | `followed_external_artist`, `saved_external_album` | `browse_id IS NOT NULL` |

- **Coste aceptado:** una entidad resoluble cuyo proveedor no devuelve imagen se asienta y se vuelve a
  intentar en el siguiente arranque: ~2 s por entidad y reinicio. Se acepta sin migración (no hay
  columna para recordar «el proveedor no tiene imagen»).
- La página siguiente se carga **sólo cuando el carril `sweep` está vacío**. El cursor nunca retrocede en
  una pasada.
- Terminado el último tipo, el barrido acaba y **no se repite** hasta el próximo arranque.
- Las tablas externas son por usuario, pero el barrido sólo lee ids para un proceso interno; no sale
  nada por la red.

### 1.3 «Lo servido va primero»: dos carriles

`ArtworkBackfillQueue` pasa a tener dos `OrderedDict`:

| Carril | Quién mete | Tope | `peek()` |
|---|---|---|---|
| `served` (el actual) | `ArtworkRefs`, `external_library.py` | 500, descarta la más antigua | **primero** |
| `sweep` | el cursor de §1.2 | una página (100) | sólo si `served` está vacío |

- `enqueue` del camino servido: si la clave está en `sweep`, **se mueve** a `served`. Si está asentada
  en **cualquiera** de las dos memorias, se ignora (una entidad que el barrido ya intentó no se repite
  por servirse; esperará al próximo arranque, como hoy cualquier asentada).
- `enqueue_sweep`: ignora una clave que esté en cualquiera de los dos carriles o asentada en cualquiera
  de las dos memorias.
- `settle` la quita del carril donde esté y la apunta en la memoria **de ese carril**. `__len__` suma
  ambos.
- **L3 — memoria propia del barrido:** el carril `sweep` tiene su propio conjunto de asentadas (mismo
  tope de 2000), separado de `_settled` del servido, para que un barrido grande no expulse las
  asentadas por servir y provoque re-encolados.

### 1.4 Ritmo y freno

- Sin cambios: 1 llamada cada 2 s, 600 s con `RateLimited`, la entidad se queda.
- `run_once` devuelve **0 sólo cuando `lookup` devuelve `None`** (no hubo llamada al proveedor). Todo
  camino que haya llamado al proveedor —éxito, sin imagen, fallo— sigue devolviendo 2 s; el freno sigue
  devolviendo 600 s.
- Coste en la BD del owner: ~137 pistas + 7 artistas a 2 s ≈ 5 min en el peor caso.

### 1.5 Fuera de alcance (anotado, no decidido)

- Rellenar las **pistas hermanas** con la carátula del álbum: decisión de producto, no se toma aquí.

---

## 2. D-252 — La carátula que llega con la página abierta aparece sola

### 2.1 Opciones descartadas

**(b) Fila `artwork` provisional al servir — descartada.** El fetcher la reclamaría en el acto
(`last_accessed_at DESC`), sin fuentes → `_give_up` → `unavailable`; y con la entidad apuntando a la
provisional, el relleno se apaga (`artwork_id IS NULL` en todas sus lecturas) y además taparía la
herencia del álbum. Demasiada superficie.

**(a) Interés por entidad y evento nuevo — descartada por coste de cliente** (evento nuevo, mapa
entidad → carátula, ~23 ficheros, y conocer la relación pista-álbum).

### 2.2 Elegida: id virtual HMAC, servido sin URL, materializado como alias al rellenar

**Idea.** Donde hoy la cadena da `null`, el servidor sirve un objeto `artwork` con un id virtual `V`
(§2.3) en `state: "pending"`, `blurhash: null`, **`url: null` y `expires_at: null`** (H1). **No se
escribe nada al servir.** Cuando un relleno fija la carátula real `R` de esa entidad, en la misma
transacción se inserta `V` como **alias** de `R` y se avisa por `melora_artwork`.

**H1 — `V` se sirve sin URL ni ticket.** Motivo: los limitadores de la ruta de bytes cuentan antes de
servir, así que cada `404 pending` de un `V` gastaría cupo. Comportamiento del cliente, ya existente
(`artwork_image.dart:375`): `pending` con `urlTemplate == null` → **iniciales, ninguna petición, sin
brillo**. Al llegar `artwork.changed` con `V available` y URL, `mergeArtwork` lo actualiza y la imagen se
carga. Enmienda correspondiente en `m27-artwork.md` §2.1 (tabla, fila `url`; ver §4).

**Regla de serialización de `V` (H1 + C2), en todos los caminos.** Un id con `uuid.version == 8` es
siempre virtual (§2.3). En **toda** serialización de carátula —listas (`ArtworkRefs`,
`external_library`), renovación (`POST /media/tickets`) y `artwork.changed` del hub— un id v8 cuyo
estado resuelto **no** sea `available` sale con `url: null` y `expires_at: null`, y no se firma ticket.
Sólo con `available` lleva URL firmada. Sin esta regla, la renovación (que hoy firma todo lo que no es
`unavailable`) o un evento `V pending` tras el alias darían al cliente una URL, y el cliente haría la
petición de respaldo que H1 quiere evitar.

**H2 — `INTEREST_TTL_SECONDS = 1800`** (antes 600). Motivo: sin ticket no hay renovación que refresque
el interés de `V`, y vaciar el carril servido puede tardar ~1000 s (500 × 2 s) más 600 s por cada freno
por 429. Con 600 s la anotación caducaría antes del relleno y el evento no llegaría. Sigue acotado por
`MAX_INTERESTS_PER_SESSION = 2000`.

Por qué funciona sin tocar lo demás:

| Pieza existente | Qué hace con `V` |
|---|---|
| Interés al servir | `needs_interest("pending", None)` es verdadero → se anota `V` |
| Firma | **No se firma nada para un `V` no `available`** en ningún camino (regla anterior, C2) |
| `touch` al servir | `V` desconocido: no-op. Tras el alias: toca la fila alias, que nadie evalúa |
| Espera acotada | `V` no tiene fuente de miniatura → no espera |
| Ruta de bytes | **Nunca recibe un `V` no `available`**: no hay URL (C2). Con `available`, resuelve el alias como cualquier otro |
| Fetcher, janitor, almacenamiento | Filtran `merged_into_id IS NULL`: el alias es inerte |
| Colapso por hash | `_COMPRESS_ALIASES_SQL` re-apunta `V` si `R` pierde un colapso: nunca hay dos saltos |
| Listener + hub | Aviso de `V` → relectura con alias resuelto → `requested_id = V` → la sesión que anotó `V` recibe el estado de `R` con `artwork_id = V` |
| Cliente | Cero cambios de producción |
| Migración | Ninguna. **0040 sigue libre** |

**Qué entidades llevan `V`** — exactamente las que hoy salen a `null`:

| Payload | `kind` de derivación | `kind` del alias |
|---|---|---|
| Pista con cadena vacía | `track` | `cover` |
| `track.album` y álbum con cadena vacía | `album` | `cover` |
| Artista sin carátula | `artist` | `artist` |
| Biblioteca externa con `artwork_id None` | `followed_external_artist` / `saved_external_album` | `artist` / `cover` |

Una pista cuya cadena **no** está vacía (hereda) se sirve como hoy.

**M2 — dónde se acuña `V` (lista cerrada):**

1. `ArtworkRefs.resolve_for_tracks`, `resolve_for_albums`, `resolve_for_artists`, **sólo en la
   instancia con cola** (`app.py:646`).
2. `routes/external_library.py`, en las dos ramas de `artwork_id None` (`:262`, `:402`).

**Excepciones (no acuñan `V`, y es correcto):**

- Todo camino por `resolve_for_artwork_ids`: la renovación de `POST /media/tickets` y la relectura del
  listener (`lifecycle.py:103`, instancia sin cola). Trabajan sobre ids ya servidos (y aplican la regla
  de serialización de arriba).
- S-bf1 (materialización): puede rellenar una entidad sin aliasar; aparece al recargar, como hoy.
- `display_snapshot`: puede guardar un `V` servido; es inocuo (se resuelve por alias cuando exista y no
  cuenta como referencia). S-live1 lo comprueba.
- **Álbum creado después del arranque cuyas pistas ya tienen carátula:** se sirve con `V pending`, se
  anota interés, pero ningún relleno lo toca (F10 sólo actúa al rellenar una pista y la pasada de §1.1
  sólo corre al arrancar). Espera al siguiente reinicio, que lo rellena y lo aliasa. Aceptado.
  **Más general (revisión de D-252, R3):** ningún álbum se encola; el `V` de un álbum sólo se rellena por
  F10 (al rellenar una de sus pistas) o por la pasada del arranque. Lo mismo vale para `track.album`
  cuando la pista ya tiene carátula propia. Inocuo: sin peticiones, y el interés caduca.
- **Rotación de la clave (auditoría de D-252, O3):** un `V` servido antes de rotar no se aliasa (el
  relleno usa el `V` de la versión activa); aparece al recargar. Las filas alias antiguas quedan inertes.
- **Alias por clave primaria (auditoría de D-252, O1):** guardar y quitar repetidamente una fila externa
  sin carátula deja un alias permanente por cada clave primaria rellenada. Lo frena el ritmo del
  proveedor; aceptado y anotado en `improvements.md` §30.

### 2.3 Derivación de `V` (C1) y alias en todos los caminos que rellenan

**C1 — derivación, única y vinculante.** Un solo módulo, `media/artwork_virtual.py`, con una sola
función `virtual_artwork_id(keyring, kind, entity_id) -> UUID`:

```
K   = HMAC-SHA256(keyring.derive(KeyPurpose.MEDIA), b"melora.artwork.virtual.v1")
mac = HMAC-SHA256(K, f"{kind}:{entity_id}".encode("ascii"))     # entity_id = str(UUID), minúsculas
b   = bytearray(mac[:16])                                       # 128 bits
b[6] = (b[6] & 0x0F) | 0x80                                     # versión 8
b[8] = (b[8] & 0x3F) | 0x80                                     # variante RFC 4122/9562
V   = UUID(bytes=bytes(b))
```

- **K no es un secreto nuevo.** Sale del material de claves existente (la subclave `MEDIA` del llavero,
  la misma de los tickets) con una **etiqueta fija congelada**, igual que `_CHECK_VALUE_LABEL`. No se
  añade un `KeyPurpose` (los cinco están fijados por ADR-0006 §10 y por vectores). No va en el repo ni
  se genera en cada arranque: es tan persistente como el llavero. Los bits se fijan a mano porque
  `uuid.UUID(..., version=8)` no se admite en Python 3.12 (`requires-python >= 3.12`).
- **`kind` ∈ {`track`, `album`, `artist`, `followed_external_artist`, `saved_external_album`}**,
  cadenas congeladas.
- **Se deriva de la clave primaria de la fila, nunca de `browse_id`** (compartido entre usuarios).
- Siempre con la versión **activa** del llavero, al servir y al rellenar. `V` no guarda la versión.
- Un `V` v8 nunca coincide con un id real de `artwork` (v4); por eso `version == 8` identifica un
  virtual en la regla de serialización de §2.2.
- Se calcula en Python; quien lo necesita recibe `keyring_provider` (`ArtworkRefs` con cola,
  `external_library`, `ArtworkBackfill`).
- Pruebas obligatorias: un vector fijo (clave conocida → `V` conocido) que congela la etiqueta; bits de
  versión y variante; `kind` distinto → `V` distinto; clave distinta → `V` distinto.

**Si K rota** (hoy teórico: el llavero sólo conoce la versión 1). Las entidades aún sin carátula pasan a
servirse con un `V'` nuevo. Si la rotación cae entre servir `V` y rellenar, el relleno aliasa `V'` y la
sesión que anotó `V` no recibe evento: la carátula aparece al recargar. Las filas `V → R` ya creadas
quedan como alias inertes. No se pierde nada ni se expone nada.

**Alias.** Un único ayudante, `attach_virtual_alias(conn, kind, entity_id, artwork_id)`, en
`artwork_virtual.py`. Lo llaman:

1. `fill_if_null` cuando el `UPDATE` de la entidad cambia 1 fila;
2. F10 en esa misma transacción: `_FILL_ALBUMS_OF_TRACK_SQL` pasa a `RETURNING id` y se aliasa cada
   álbum rellenado;
3. la pasada de álbumes de §1.1, con su `RETURNING`.

```sql
INSERT INTO artwork (id, kind, merged_into_id)
SELECT :virtual_id, r.kind, COALESCE(r.merged_into_id, r.id)
FROM artwork r WHERE r.id = :artwork_id
FOR SHARE
ON CONFLICT (id) DO NOTHING
```

- `COALESCE` + `FOR SHARE` respetan «un alias nunca es destino de otro alias». L4: si PostgreSQL no
  acepta `FOR SHARE` ahí, se separa en `SELECT … FOR SHARE` + `INSERT` en la misma transacción; T-live
  lo comprueba.
- Después, `notify_artwork_changed(conn, [V])`. El relleno pasa a ser emisor del único módulo emisor
  (`media/artwork_notify.py`).

### 2.4 Abanico superviviente → alias en el listener (C3)

**Sin esta pieza D-252 no se cumple.** El aviso de `V` suele llegar con `R` aún `pending`; cuando el
fetcher publica `R` avisa `R`, la relectura da `requested_id = R` y la sesión anotó `V`: no hay cruce.

Arreglo en `realtime/listener.py:_flush_artwork_batch`: antes de releer, ampliar el lote con los alias
de cada id avisado, **acotado y filtrado por interés**:

```sql
SELECT id FROM artwork WHERE merged_into_id = ANY(:ids) LIMIT :max   -- :max = MAX_PENDING_ARTWORK_IDS
```

- Los ids avisados se trocean en lotes de como mucho `MAX_PENDING_ARTWORK_IDS`; el total de alias
  añadidos por lote del listener tampoco pasa de ese tope.
- Se deduplican y **sólo se conservan los alias con interés registrado** (`ArtworkInterest`, la misma
  instancia del hub; `lifecycle.py` la pasa al `RealtimeListener`). Un alias sin interés no se relee.
- L1: el número de alias por `R` está acotado por las entidades que lo referencian (decenas, no
  «pocos»); el tope anterior manda en cualquier caso.
- Cada alias conservado sale como un `ArtworkChange` propio con `requested_id = alias`. Índice parcial
  `ix_artwork_merged_into`.

Cierra también el hueco latente de los alias del colapso por hash cuyo superviviente cambie después.

### 2.5 Seguridad

- **C1:** `V` no es calculable desde fuera (HMAC con clave del servidor). Una sesión sólo tiene un `V`
  si el servidor se lo ha servido, así que la renovación (que anota interés en ids desconocidos) no
  vuelve a abrir el canal de «ver lo que abren otros» (R-M2).
- `V` se deriva de la **clave primaria** de la fila, nunca de `browse_id`. Las filas por usuario tienen
  ids `uuid4` que no salen en las respuestas, y el `V` de una fila de otro usuario no se puede obtener.
- El interés sigue siendo por sesión (D-46/D-47/D-83); el hub cruza sólo con el interés propio y no
  delata cuántos alias hay.
- **C2:** un `V` no `available` no genera ninguna petición a la ruta de bytes ni consume su cupo, por
  ningún camino (regla de serialización de §2.2).
- Filas alias: nunca se borran (ADR-0007 §1); como mucho una por entidad rellenada.

### 2.6 Límites conocidos y efectos visibles

- **`V → R1` obsoleto.** `ON CONFLICT DO NOTHING` deja `V → R1` si la entidad, después, pasa a otra
  carátula `R2` (p. ej. se vacía y se vuelve a rellenar). Una sesión con `V` vería la imagen vieja hasta
  recargar (al recargar recibe el id real). Es una imagen vieja, no un problema de seguridad. Aceptado.
- **Ráfaga de NOTIFY** en la pasada de álbumes: lo que pase del tope se ve al recargar.
- **Color del degradado de iniciales.** Con objeto `artwork` presente la semilla pasa a ser el id
  (`artwork_image.dart:214`), no `fallbackText`: una fila con iniciales puede cambiar de color, estable
  después. **Decírselo al owner** en el paquete de prueba.
- Una entidad sin imagen en el proveedor deja `V` `pending` indefinido: iniciales, como hoy, sin
  peticiones. El interés caduca a los 30 min.
- Álbum creado tras el arranque: §2.2, M2.

---

## 3. Piezas (una por encargo, en orden) y criterios que posee cada una

Ninguna lleva migración. Todas de servidor salvo T-c2 (prueba de cliente, sin producción).

| # | Agente | Pieza | Ficheros | Criterios propios | Depende | Estado |
|---|---|---|---|---|---|---|
| F10 | server-engineer | Álbumes de la pista en la misma transacción | `artwork_backfill.py` | — | — | **hecho** `fe9cdfc` |
| S-sw1 | server-engineer | Pasada de álbumes §1.1 (sin alias) | `artwork_backfill.py`, `app.py` | L2 | — | **hecho** `361887a` |
| T-sw1 | test-verifier | Integración de §1.1 | `test_artwork_backfill.py` | rojo visto | S-sw1 | comprobar si `361887a` ya la cubre («integración del relleno 14») |
| S-sw2 | server-engineer | Dos carriles §1.3 + memoria propia del barrido + `run_once` = 0 **sólo** con `lookup` `None` | `artwork_backfill.py` | L3, §1.4 | — | **hecho** `a7ed9d1` |
| S-sw3 | server-engineer | Cursor paginado con filtros de resolubilidad | `artwork_backfill.py` | M1 | S-sw2 | **hecho** `81e928a` (+ F11 `0b7d150`, F12 `04340b5`, F13 `4dc1642`) |
| T-sw3 | test-verifier | Integración: cuatro tipos `NULL`; orden; una servida a mitad pasa delante; una pista sin `track_recording`, un externo sin `browse_id` y un artista sin canal **no** se encolan | `test_artwork_backfill.py` | M1 (rojo visto) | S-sw3 | **hecho** dentro de `81e928a` (prueba directa de `sweep_page`) |
| S-live0 | server-engineer | `virtual_artwork_id` (§2.3) con K derivada de `MEDIA` + etiqueta congelada | nuevo `media/artwork_virtual.py` | C1 (vector, bits v8, separación por `kind` y por clave) | — | **hecho** `195ed12` |
| S-live1 | server-engineer | Acuñar `V` en los caminos de M2; regla de serialización de §2.2 en listas, renovación y `artwork.changed`; `INTEREST_TTL_SECONDS = 1800`; comprobar `display_snapshot` | `artwork_refs.py`, `routes/external_library.py`, `routes/media_tickets.py`, serialización del hub, `artwork_interest.py`, `app.py` | H1, H2, M2, **C2** (pruebas: una lista con `V` no firma ticket para `V` y lleva `url`/`expires_at` `null`; renovación con `V` antes del alias → `url: null`; evento `V pending` tras el alias → sin URL; `V available` → con URL; los limitadores de la ruta de bytes no cambian) | S-live0 | **hecho** en dos mitades: `97aacd9` (regla) y `ad53c03` (acuñar) |
| S-live2 | server-engineer | `attach_virtual_alias` + llamadas en `fill_if_null`, F10 y pasada de álbumes, con aviso | `artwork_backfill.py`, `artwork_virtual.py` | §2.3, L4 | S-live0, S-sw1 | **hecho** `a617500` (+ F15 `e0ae832`) |
| S-live3 | server-engineer | Abanico acotado y filtrado por interés en `_flush_artwork_batch` | `realtime/listener.py`, `realtime/lifecycle.py` | **C3**, L1 | — | **hecho** `76d2e08` |
| T-live | test-verifier | Extremo a extremo con el arnés `_World` (LISTEN real → lote → relectura): servir fila `NULL` → `V pending` sin URL → relleno → el stream recibe `V pending` sin URL → publicar `R` → el stream recibe `V available` con URL; otra sesión no recibe nada | `tests/integration/test_artwork_events.py` | **M3** (mutación: quitar §2.4 lo pone en rojo, salida pegada, mutación revertida), L4 | S-live1, S-live2, S-live3 | **hecho** `639987f` |
| T-c2 | test-verifier | Prueba de widget: `ArtworkImage` con `pending` y `urlTemplate == null` no llama al cargador, pinta iniciales y no muestra brillo (si ya existe una equivalente, citarla y no duplicar) | `MeloraClient/test/…` | C2 (lado cliente) | — | **hecho** `f7dfdb5` |

S-live1 es la pieza más ancha; si al lanzarla no cabe en un encargo, partirla en S-live1a (acuñar `V`
en listas + TTL) y S-live1b (regla de serialización en renovación y evento).

Después: `code-reviewer` y `security-auditor` sobre el diff completo (`milestone-gates.md`),
reconstruir la imagen `api` y paquete de prueba del owner.

## 4. Documentación que hay que enmendar

- `m27-artwork.md` §2.1, fila `url` (línea ~528): **pendiente, texto ya decidido**. Sustituir la regla
  por: «Plantilla con el literal `{profile}`. Presente si `state ∈ {available, pending}`, **salvo un id
  virtual (`m27-backfill-live.md` §2.2) que no esté `available`, que lleva `url: null` y
  `expires_at: null`**; `null` si `unavailable`. Con `pending` y `url: null` el cliente pinta iniciales
  y no pide nada».
- `m27-artwork.md` §2.1, línea «Si la cadena no da nada, se manda `"artwork": null`»: pasa a «… se
  manda un id virtual `pending` sin URL si la entidad puede rellenarse (ver `m27-backfill-live.md`
  §2.2)».
- `m27-artwork.md` §1.10 (el relleno emite avisos; abanico de alias), §1.12 (barrido al arrancar y
  carril de prioridad), fila S-bf2 de §8; TTL del interés donde se cite 600 s.
- `docs/architecture/overview.md` si describe la cola de relleno.
