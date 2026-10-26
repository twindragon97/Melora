# M27 · Relleno al arrancar (D-251) y carátula que llega sola (D-252)

Diseño de seguimiento de `m27-artwork.md`. Sólo implementa las dos decisiones del owner del 2026-10-26
registradas en `docs/discovery/open-questions.md`. Escrito por `system-architect` sobre `main` en
`19ebd12f` + F10 sin comitar (`artwork_backfill.py` modificado).

**Recomendación en una línea:** D-251 = una pasada SQL de álbumes + un barrido paginado que alimenta un
carril de baja prioridad de la cola existente; D-252 = **opción (c), id virtual determinista que sólo
se materializa como alias al rellenar**, más un abanico alias←superviviente en la relectura del
listener. **Sin migración** (0040 sigue libre) y **sin cambios en el cliente**.

---

## 0. Hechos de partida (medidos)

| Hecho | Dónde |
|---|---|
| Cola en memoria, `QUEUE_CAPACITY = 500`, descarta la más antigua; `_SETTLED_MEMORY = 2000`; `enqueue` ignora una clave ya `pending` o `settled` | `media/artwork_backfill.py:37,43,96-102` |
| `run_once` trata una entidad y devuelve 2 s; con `RateLimited` para 600 s sin consumir la entidad; cualquier otro fallo la asienta | `artwork_backfill.py:191-219` |
| `run_once` devuelve 2 s **también** cuando `lookup` da `None` (no hubo llamada al proveedor) | `artwork_backfill.py:203-219` |
| Toda lectura del relleno exige `artwork_id IS NULL` (`_TRACK_VIDEO_SQL`, `_ARTIST_PENDING_SQL`, `_BROWSE_ID_SQL`) y el `UPDATE` también | `artwork_backfill.py:56-82` |
| F10: al rellenar una pista (rowcount 1) rellena sus álbumes `NULL` en la misma transacción | `artwork_backfill.py:65-68,159-169` |
| Encolado sólo perezoso: pistas con eslabón propio nulo (`t_id is None`), artistas con `ar_id is None`; álbumes **nunca** | `media/artwork_refs.py:277-280,306-309,283-296` |
| Biblioteca externa encola sus filas con `artwork_id is None` | `routes/external_library.py:262-264,402-404` |
| La cadena de pista es pista → álbum → artista; si está vacía se sirve `"artwork": null` | `artwork_refs.py:203-238`; spec §2.1 |
| El bucle arranca en `_start_artwork_backfill` | `interfaces/http/app.py:314-319,629,829` |
| `artwork` admite filas sin `artwork_source`; `kind ∈ {cover, artist}`, `merged_into_id` con `ck_artwork_not_self_alias`; `melora_app` tiene `INSERT` en `artwork` y `UPDATE (artwork_id)` en las cinco tablas | `migrations/versions/0039_artwork.py:69-104,152-156` |
| El reclamo del fetcher elige `pending/failed`, `merged_into_id IS NULL`, por `last_accessed_at DESC` | `media/artwork_fetch_store.py:64-81` |
| Una fila reclamada sin fuentes activas → `has_no_sources` → `_give_up` (estado final + aviso) | `media/artwork_ingest.py:549-551,576-578` |
| Janitor, almacenamiento y reclamos sólo evalúan `merged_into_id IS NULL`; el colapso comprime alias (`_COMPRESS_ALIASES_SQL`) | spec §1.11; `artwork_fetch_store.py:106-113,177-180` |
| Interés por sesión, por `artwork_id`, 600 s; se anotan las servidas `pending` o sin BlurHash | `media/artwork_interest.py:23,27-59`; `interfaces/http/artwork_serving.py:93-101,193-194` |
| La renovación anota también ids **desconocidos** (salen `pending`, L1) y los firma | `routes/media_tickets.py:231-249` |
| El listener relee cada id avisado resolviendo **hacia delante** (alias → superviviente), nunca hacia atrás | `realtime/listener.py:272-297` |
| El hub cruza `{requested_id, artwork_id}` con el interés de cada sesión y manda el id anotado | `realtime/hub.py:538-580` |
| Cliente: `ArtworkImage` busca por id en el almacén; `pending` sin BlurHash pinta iniciales | `MeloraClient/lib/ui/artwork_image.dart:62,167-178` |
| BD del owner: 163 pistas (26 con carátula), 11 álbumes (0), 8 artistas (1) | encargo |

---

## 1. D-251 — Relleno al arrancar

### 1.1 Pasada de álbumes (SQL puro, sin cola, sin proveedor)

Cubre el hueco que F10 no puede cubrir: un álbum `NULL` cuyas pistas **ya** tienen carátula nunca
verá un relleno de pista. En la BD del owner son los 11 álbumes.

```sql
UPDATE album a
SET artwork_id = pick.artwork_id
FROM (
  SELECT DISTINCT ON (at.album_id) at.album_id, t.artwork_id
  FROM album_track at JOIN track t ON t.id = at.track_id
  WHERE t.artwork_id IS NOT NULL
  ORDER BY at.album_id, at.disc_no, at.track_no, t.id
) pick
WHERE a.id = pick.album_id AND a.artwork_id IS NULL
RETURNING a.id, a.artwork_id
```

- Elige la carátula de la **primera pista de la tracklist** (`disc_no`, `track_no`; índice
  `ux_album_track_position`, `0006_catalog.py:74`). Determinista e idempotente.
- Corre **una vez al arrancar, antes del barrido**, dentro de la tarea `artwork-backfill`
  (`app.py:314`), no en una tarea nueva del *lifespan*.
- Con el `RETURNING`, cada álbum rellenado recibe su alias virtual (§2.3) en la misma transacción.
- Si la BD no responde: se registra y el barrido sigue (no es bloqueante).

### 1.2 Barrido paginado, no encolado masivo

No se mete todo en la cola: con 500 de capacidad y descarte de la más antigua, una biblioteca grande
se comería las entradas servidas. En su lugar:

- **Cursor por clave** (*keyset*) sobre cada tipo, en orden `TRACK → ARTIST → FOLLOWED_EXTERNAL_ARTIST →
  SAVED_EXTERNAL_ALBUM`:
  `SELECT id FROM <tabla> WHERE artwork_id IS NULL AND id > :after ORDER BY id LIMIT :page` (página 100).
  Pistas primero porque cada relleno de pista rellena su álbum (F10).
- La página siguiente se carga **sólo cuando el carril de barrido está vacío**. La capacidad deja de
  importar y `_SETTLED_MEMORY` sigue siendo honesto: el cursor nunca vuelve atrás en una pasada.
- Terminado el último tipo, el barrido acaba. **No se repite** hasta el próximo arranque (D-251 dice
  «al arrancar»).
- Las tablas externas son por usuario, pero el barrido sólo lee ids para un proceso interno: no sale
  nada por la red. Es lo mismo que ya hace el encolado perezoso.

### 1.3 «Lo servido va primero»: dos carriles

`ArtworkBackfillQueue` pasa a tener dos `OrderedDict`:

| Carril | Quién mete | Tope | `peek()` |
|---|---|---|---|
| `served` (el actual) | `ArtworkRefs`, `external_library.py` | 500, descarta la más antigua | **primero** |
| `sweep` | el cursor de §1.2 | una página (100) | sólo si `served` está vacío |

- `enqueue` del camino servido: si la clave está en `sweep`, **se mueve** a `served` (hoy el dedup la
  ignoraría porque ya está `pending`, `artwork_backfill.py:98`). Si está `settled`, se ignora como hoy.
- `enqueue_sweep`: ignora una clave que esté en cualquiera de los dos carriles o `settled`.
- `settle` la quita del carril donde esté. `__len__` suma ambos.
- No es *push-to-front* sobre una sola lista: dos carriles dejan explícito qué se descarta al llenarse
  (sólo el servido, como hoy) y la prueba es trivial.

### 1.4 Ritmo y freno

- Sin cambios: 1 llamada cada 2 s, 600 s con `RateLimited`, la entidad se queda.
- **Un cambio pequeño:** cuando `lookup` devuelve `None` (pista sin `video_id`, artista sin canal,
  entidad ya rellena) no hubo llamada al proveedor, así que `run_once` devuelve **0** en vez de 2 s.
  Sin esto, un barrido sobre filas sin identificador gasta 2 s por fila sin hacer nada.
- Coste en la BD del owner: ~137 pistas + 7 artistas a 2 s ≈ 5 min en el peor caso. Los álbumes no
  cuestan ninguna llamada: los rellenan F10 y la pasada SQL de §1.1.

### 1.5 Fuera de alcance (anotado, no decidido)

- Rellenar las **pistas hermanas** con la carátula del álbum ahorraría llamadas, pero la miniatura
  propia de una pista no siempre es la portada (sencillos, vídeos). Es una decisión de producto: no
  se toma aquí.

---

## 2. D-252 — La carátula que llega con la página abierta aparece sola

### 2.1 Opciones descartadas

**(b) Fila `artwork` provisional al servir — descartada** por dos hechos medidos:

1. El fetcher la reclamaría casi en el acto: `_CLAIM_SQL` ordena por `last_accessed_at DESC`
   (`artwork_fetch_store.py:64-81`) y servir hace `touch`. Sin fuentes → `has_no_sources` →
   `_give_up` (`artwork_ingest.py:550,576-578`) → estado final → el cliente recibe `unavailable`.
2. Con la entidad apuntando ya a la provisional, todo el relleno se apaga: `lookup` y `_FILL_SQL`
   exigen `artwork_id IS NULL` (`artwork_backfill.py:56-82`). Además una provisional `pending` en el
   eslabón propio de una pista **taparía** la carátula heredada de su álbum (`pick_artwork`,
   `artwork_refs.py:203-225`), y crearía escrituras en cada GET.

Arreglar eso exigiría tocar el reclamo, el relleno, F10, S-bf1 y la cadena. Demasiada superficie.

**(a) Interés por entidad y evento nuevo — descartada por coste de cliente.** Funciona, pero el
cliente tendría que parsear un evento nuevo, mantener un mapa entidad → carátula y pasar una clave de
entidad a `ArtworkImage` en ~23 ficheros, porque las filas son modelos inmutables en muchos
*providers*. Y la herencia (álbum relleno por F10 → pistas que heredan) obligaría al cliente a conocer
la relación pista-álbum.

### 2.2 Recomendada: (c) id virtual determinista, materializado como alias al rellenar

**Idea.** Donde hoy la cadena da `null`, el servidor sirve un objeto `artwork` con un id
**determinista derivado de la entidad**, `V = uuid5(NS_MELORA_ARTWORK, "<tipo>:<entity_id>")`, en
`pending` y sin BlurHash. **No se escribe nada al servir.** Cuando un relleno fija la carátula real
`R` de esa entidad, en la misma transacción se inserta `V` como **alias** de `R` y se avisa por
`melora_artwork`. Desde ahí, todo el camino existente funciona.

Por qué funciona sin tocar lo demás (cada punto, medido):

| Pieza existente | Qué hace con `V` |
|---|---|
| Interés al servir | `needs_interest("pending", None)` es verdadero → se anota `V` (`artwork_serving.py:93-101,194`) |
| `touch` al servir | `V` desconocido: no-op. Tras el alias: toca la fila alias, que nadie evalúa |
| Espera acotada | `V` no tiene fuente de miniatura → `thumbnail_sources` no lo devuelve → no espera (`artwork_wait.py:94-98`) |
| Ruta de bytes y renovación | Desconocido = `pending` (L1, spec §2.2; `media_tickets.py:231-249`); tras el alias, la ruta resuelve el salto (spec §2.5) |
| Fetcher, janitor, almacenamiento | Filtran `merged_into_id IS NULL`: el alias es inerte |
| Colapso por hash | `_COMPRESS_ALIASES_SQL` re-apunta `V` si `R` pierde un colapso: nunca hay cadena de dos saltos |
| Listener + hub | Aviso de `V` → relectura con alias resuelto → `requested_id = V` → la sesión que anotó `V` recibe el estado de `R` con `artwork_id = V` (`listener.py:287-297`, `hub.py:550-564`) |
| Cliente | `ArtworkImage` busca `V` en el almacén; `artwork.changed` lo actualiza; `mergeArtwork` ya trata `pending → available` (`artwork_store.dart:109-135`). **Cero cambios** |
| Migración | Ninguna: usa columnas de `0039`. **0040 sigue libre** |

**Qué entidades llevan `V`** — exactamente las que hoy salen a `null`:

| Payload | Tipo de `V` | `kind` del alias |
|---|---|---|
| Pista con cadena vacía (`track`) | `track` | `cover` |
| `track.album` y álbum con cadena vacía | `album` | `cover` |
| Artista sin carátula | `artist` | `artist` |
| Biblioteca externa con `artwork_id None` (`external_library.py:262,402`) | `followed_external_artist` / `saved_external_album` | `artist` / `cover` |

Una pista cuya cadena **no** está vacía (hereda del álbum) se sirve como hoy: ya tiene imagen, y su
propio relleno se ve al recargar. Es deliberado: evita tapar una herencia disponible con un `pending`.

### 2.3 El alias se inserta en **todos** los caminos que rellenan

Un único ayudante, p. ej. `attach_virtual_alias(conn, entity_kind, entity_id, artwork_id)` en
`media/`, con una constante de espacio de nombres y una única función de derivación (Postgres no tiene
`uuid5` sin extensión, así que `V` se calcula en Python). Lo llaman:

1. `fill_if_null` (`artwork_backfill.py:159-169`) cuando el `UPDATE` de la entidad cambia 1 fila;
2. el F10 de esa misma transacción: cambiar `_FILL_ALBUMS_OF_TRACK_SQL` a `RETURNING id` y aliasar
   cada álbum rellenado;
3. la pasada de álbumes de §1.1, con su `RETURNING`.

Sentencia (en la transacción del relleno):

```sql
INSERT INTO artwork (id, kind, merged_into_id)
SELECT :virtual_id, r.kind, COALESCE(r.merged_into_id, r.id)
FROM artwork r WHERE r.id = :artwork_id
FOR SHARE
ON CONFLICT (id) DO NOTHING
```

- `COALESCE` + `FOR SHARE` sobre `R`: si un colapso está convirtiendo `R` en alias a la vez, la
  sentencia espera y lee el destino nuevo. Así se respeta «un alias nunca es destino de otro alias»
  (`0039_artwork.py:15-17`). Que PostgreSQL acepte `FOR SHARE` en un `INSERT … SELECT … ON CONFLICT`
  lo confirma T-live; si no, se separa en `SELECT … FOR SHARE` + `INSERT` dentro de la misma
  transacción.
- Después, `notify_artwork_changed(conn, [V])`. Enmienda a §1.10: el relleno pasa a ser uno de los
  emisores del único módulo emisor (`media/artwork_notify.py`).
- **Hueco conocido, aceptado:** S-bf1 (materialización) puede rellenar una entidad existente sin pasar
  por aquí. Esa fila aparece al recargar, como hoy.

### 2.4 Lo que falta para que funcione: abanico superviviente → alias en el listener

**Sin esta pieza D-252 no se cumple.** En el relleno, `upsert_sources` crea `R` normalmente en
`pending`, así que el aviso de `V` llega `pending` y el hub no borra el interés. Cuando el fetcher
publica `R`, avisa `R`; la relectura da `requested_id = R`; la sesión anotó `V`; **no hay cruce**. El
cliente se quedaría en iniciales para siempre.

Arreglo, en `realtime/listener.py:_flush_artwork_batch` (`272-297`): antes de releer, ampliar el lote
con los alias de cada id avisado,

```sql
SELECT id FROM artwork WHERE merged_into_id = ANY(:ids)
```

(índice parcial `ix_artwork_merged_into`, `0039_artwork.py:109-112`). Cada alias sale como un
`ArtworkChange` propio con `requested_id = alias`. Coste: una consulta por lote de 250 ms; los alias
son pocos.

Cierra también un hueco latente igual en los alias del colapso por hash cuyo superviviente cambie
después (p. ej. llega su BlurHash).

### 2.5 Seguridad

- **Nada privado sale del servidor.** `V` se deriva de ids que la propia respuesta ya contiene; el
  interés sigue siendo por sesión (D-46/D-47/D-83) y la URL se firma por stream.
- **Ids de tablas por usuario** (`followed_external_artist`, `saved_external_album`): `V` deriva de un
  id aleatorio del propio usuario. Para obtener un ticket de `V` hay que conocer ese id, y la renovación
  ya firma cualquier id desconocido como `pending` (L1), así que no hay oráculo nuevo: lo que revela un
  alias es una imagen pública de un artista o álbum.
- **Recomendación menor para el auditor:** si se quiere que `V` no sea calculable desde fuera, derivarlo
  con HMAC bajo una clave del servidor en vez de `uuid5`. No lo considero necesario; se deja decidido
  como `uuid5` salvo objeción del `security-auditor`.
- Filas alias: nunca se borran (ADR-0007 §1); crecen como mucho una por entidad rellenada (cientos).

### 2.6 Límites conocidos, efectos visibles y riesgos

- **Interés 600 s frente a freno 600 s.** `INTEREST_TTL_SECONDS` (`artwork_interest.py:23`) y
  `RATE_LIMIT_BRAKE_SECONDS` (`artwork_backfill.py:39`) valen lo mismo. Una entidad servida cuyo
  relleno quede detrás de un freno por 429 puede perder el interés justo antes del relleno, y entonces
  no llega evento: la carátula aparece al reabrir el stream o con la renovación (R-M4), no sola.
  Con lo servido primero es raro. **Decisión del orquestador:** aceptarlo o subir el TTL; aquí no se
  decide.
- **Volumen de *fetch-through*.** Hoy una cadena vacía es `null` y el cliente no pide nada. Con `V`,
  cada una de esas filas es `pending` y el cliente lanza su petición de respaldo
  (`artwork_image.dart:248,360-363`) → N `404 pending` por página. **S-live1 debe comprobar** si esos
  404 cuentan en el límite por sesión y por usuario de la ruta de bytes (T2) y si una página con 50
  `V` puede dejar sin cupo un *fetch-through* real. Si es así, la ruta debe responder a un id
  desconocido sin consumir cupo, o el límite debe excluir los `404 pending`.
- **Color del degradado de iniciales.** Con objeto `artwork` presente, la semilla pasa a ser el id
  (`artwork_image.dart:214`: `fallbackSeed ?? artwork?.id ?? …`) en vez de `fallbackText`. Una fila que
  hoy sale con iniciales puede cambiar de color, y una entidad que nunca tenga imagen se quedará
  `pending` con ese color estable. Es un cambio visual pequeño: **decírselo al owner** en el paquete
  de prueba.
- Una entidad sin imagen en el proveedor deja `V` desconocido: `pending` indefinido, que el cliente
  pinta igual que hoy (iniciales). El interés caduca a los 10 min.
- *Fetch-through* de un `V` pendiente: una petición, `404 pending` con `Retry-After`; D-250 ya no lo
  trata como fallo.
- `display_snapshot` puede guardar `V`. Es inocuo: se resuelve por alias cuando exista, y el snapshot
  no cuenta como referencia (spec §1.11). Comprobarlo en la pieza S-live1.

---

## 3. Piezas (una por encargo, en orden)

Ninguna lleva migración. Todas de servidor. Ninguna de cliente.

| # | Agente | Pieza | Ficheros | Pruebas | Depende |
|---|---|---|---|---|---|
| S-sw1 | server-engineer | Pasada de álbumes de §1.1 (sin alias todavía) y su llamada al inicio de la tarea `artwork-backfill` | `artwork_backfill.py`, `app.py:314` | unitarias | — |
| T-sw1 | test-verifier | Integración: álbumes `NULL` con pistas con carátula → rellenos con la de la primera pista; idempotente; un álbum ya relleno no cambia | `tests/integration/test_artwork_backfill.py` | rojo visto | S-sw1 |
| S-sw2 | server-engineer | Dos carriles en `ArtworkBackfillQueue` (§1.3) + `run_once` devuelve 0 si `lookup` es `None` (§1.4) | `artwork_backfill.py` | unitarias: servido antes que barrido; promoción de barrido a servido; tope sólo en servido | — |
| S-sw3 | server-engineer | Cursor paginado del barrido (§1.2) que rellena el carril `sweep` cuando se vacía | `artwork_backfill.py` | unitarias con almacén falso | S-sw2 |
| T-sw3 | test-verifier | Integración: BD sembrada con los cuatro tipos `NULL`; orden pista → artista → externos; una entidad servida a mitad pasa delante | `test_artwork_backfill.py` | rojo visto | S-sw3 |
| S-live1 | server-engineer | Id virtual en `ArtworkRefs` (pista, álbum, artista con cadena vacía) y en `external_library.py`; función de derivación única; comprobar el cupo de la ruta (§2.6) y `display_snapshot` | `artwork_refs.py`, `routes/external_library.py`, nuevo `media/artwork_virtual.py` | unitarias: misma entidad → mismo `V`; cadena no vacía no cambia | — |
| S-live2 | server-engineer | `attach_virtual_alias` + llamadas en `fill_if_null`, F10 y pasada de álbumes (§2.3), con aviso | `artwork_backfill.py`, `artwork_virtual.py` | unitarias | S-live1, S-sw1 |
| S-live3 | server-engineer | Abanico superviviente → alias en `_flush_artwork_batch` (§2.4) | `realtime/listener.py`, lectura en `artwork_refs.py` | unitarias: aviso de `R` produce cambio con `requested_id = V` | — |
| T-live | test-verifier | Integración de extremo a extremo: servir fila `NULL` (recibe `V pending`) → relleno → el stream recibe `V pending` → publicar `R` → el stream recibe `V available` con URL; otra sesión no recibe nada | `tests/integration/test_artwork_events.py` | rojo visto (mutación: quitar §2.4) | S-live2, S-live3 |

Después: `code-reviewer` y `security-auditor` sobre el diff completo (regla `milestone-gates.md`),
reconstruir la imagen `api` y paquete de prueba del owner.

## 4. Documentación que hay que enmendar

- `m27-artwork.md` §1.10 (el relleno pasa a emitir avisos; abanico de alias en la relectura), §1.12
  («al servirlas se encolan» → más barrido al arrancar y carril de prioridad), §2.1 (`artwork` ya no es
  `null` cuando la entidad puede rellenarse), fila S-bf2 de §8 (~1005).
- `docs/architecture/overview.md` si describe la cola de relleno.
