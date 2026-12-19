# Plan: ListenBrainz + MusicBrainz como proveedor del grafo de instancia, y mixes para todos (milestone A)

Estado: **propuesta del system-architect, 2026-12-12, con las respuestas del owner (D-464) aplicadas. Sin código.**

- Fuentes, que aquí no se reabren:
  - ADR-0002, «Enmienda 2026-12-12», sobre todo **E.11**, que manda sobre las [PROPUESTA] de E.3-E.6;
  - D-462, D-463 y **D-464** (que corrige D-463.1: el token es una variable de entorno);
  - `docs/research/listenbrainz-endpoints-medidos.md`.
- Fuera de alcance: el milestone (B), la vinculación por usuario; y elegir artistas al empezar (como Spotify), que va
  a mejoras.
- **LB** = ListenBrainz (incluye Labs); **MB** = MusicBrainz. Para el grafo, el proveedor `listenbrainz` es el
  conjunto LB+MB (D-462.1): una fila en Proveedores, una atribución.

---

## 0. Lo medido en el código (2026-12-12)

| Hecho | Dónde |
|---|---|
| El grafo son **siete** tablas: `lastfm_artist_cache` (con el estado y los plazos por capacidad), `lastfm_similar_artist` (`match` 0-1), `lastfm_artist_tag` (`weight` entero), `lastfm_artist_top_track`, `lastfm_tag_cache`, `lastfm_tag_top_track` y `lastfm_track_duration` (`source` con CHECK de 2 valores). Las claves son `artist_key`, sin proveedor. | `0046:216-262`, `0047:54,210-287` |
| El api tiene `GRANT SELECT` **por columnas** en `lastfm_track_duration`. | `0049:51` |
| `upgrade` puede **reaplicarse** (autorreparación de la restauración). La cabeza es **0088**. | `0087:21-24` |
| Fuera de las migraciones, las tablas aparecen unas 65 veces en 14 ficheros de `src`. En `tests` aparecen 111 veces en 22 ficheros, contando `test_migration_0046/0049`. | grep |
| Escrituras con `ON CONFLICT (artist_key)` y guardadas por `lastfm_link FOR SHARE`. | `lastfm/artist_graph_store.py:72-129` |
| **Las semillas del grafo salen sólo de `personalization_signal` `top_artist`** (Last.fm), y el trabajo se reclama por `link.user_id`. | `artist_graph_store.py:35-63` |
| Un artista sólo local **no expande** (`can_expand = False`). | `personalization/profile.py:8-9,36` |
| **Séptima puerta:** el evaluador de readiness sale si no está `linked`. Además, **la cobertura que calcula lee el grafo** (cuenta similares y etiquetas de las semillas) y fija `last_used_at`. `reason_code` vale `not_linked` por defecto, con CHECK. | `lastfm/readiness_store.py:97-108,154`, `0046:179,196` |
| La demanda de generación nace de readiness `ready` (`_BOOTSTRAP_MISSING`), y el reclamo del turno une `lastfm_link` y devuelve `lastfm_username_key`. | `generation_state_store.py:54-88` |
| La puntuación **suma** `match · peso` sobre las semillas, con un único `MATCH_FLOOR = 0.25`. `_SELECT_POOL_NAMES` ordena por `match` entre filas. | `scoring.py:24,58`, `generation_snapshot_store.py:65-68` |
| La purga de instancia hace `DELETE FROM` **sin filtro** sobre las 7 tablas y `mix_candidate_resolution`, borra todos los mixes y deja a todos `not_linked`. | `lastfm/instance_purge.py:56-67,173-195` |
| **La clave de Last.fm no se configura en Administración ni se guarda cifrada**: son variables de entorno (`LastFmCredentials` con `repr=False`, `load_lastfm_credentials`), y `routes/admin_providers.py` sólo tiene un `GET`. | `platform/config.py:2210-2268` |
| Las variables de Last.fm van vacías y comentadas en `api` y `worker` del compose de la raíz; documentadas en `PARAMETERS.md` §10 y en su error de arranque; y listadas en `_APPLICATION` y en el prefijo prohibido en `postgres` de la prueba de arquitectura del compose. | `docker-compose.yml:86-88,172-173`, `PARAMETERS.md:200-204,557-561`, `test_deploy_compose_minimal.py:27-45` |
| El bucle MB canal→MBID se espacia en su propio bucle (1 s). El adaptador tiene un tope de cuerpo de 1 MiB y respeta `Retry-After`. | `worker/musicbrainz_resolution.py:48,328-336`, `providers/musicbrainz.py:45-48` |
| `artist_provider_ref`: PK `(provider, external_id)`. En `melora` hay 82 de 116 artistas con MBID. | `0030:57-81`, D-462 |
| Cliente: `ProviderReport.fromJson` devuelve `null` con un `id` desconocido; qué hace con ese `null` quien lo llama **no está medido**. `RecommendationsScreen` sólo conoce Last.fm. Textos «Link Last.fm…» en `app_strings.dart:530,549` y `spanish.dart:294`. | `admin_providers_repository.dart:72-75` |
| Cliente: los mixes de género son la familia `MixKind.genre` de Inicio, y el detalle de un mix es `playlist_screen.dart`. | `features/home/mix_families.dart:31`, `features/detail/playlist_screen.dart` |

### 0.1 P0 cerrado (2026-12-12; detalle en `listenbrainz-endpoints-medidos.md`)

Lo que cambia en las piezas:

- **S4, tiempo de espera:** Labs tarda **9-15 s** por petición, y 30 s llegó a caducar. Hace falta un tiempo de espera
  ≥ 60 s para Labs.
- **S4, tope de cuerpo:** `top-recordings-for-artist` **no admite límite** (se ignoran `count` y `limit`) y devuelve
  **1 008 081 bytes** con Led Zeppelin, a un 4 % del tope de 1 MiB de `providers/musicbrainz.py`. El adaptador lleva
  un tope propio y más alto para ese endpoint (p. ej. 8 MiB) y recorta a N después de leer.
- **S2, suelo de LB:** con `score / max` el mínimo de los 100 vecinos ronda **0,28**, así que un suelo de 0,25 no
  filtra nada. El suelo de LB será **≈0,5**, que deja 25-30 vecinos, o un tope por número de vecinos. Es un valor del
  motor y se fija en S2 con esta medición.
- **S5c, lote de metadatos:** se piden **100** grabaciones por lote (200 → 198). Falta `length` en un 7-12 %, que se
  completa con MusicBrainz.
- **S8d, forma del token:** 36 caracteres con **forma UUID**, así que la validación de arranque puede exigirla.
- **MusicBrainz `inc=tags+genres`:** `genres` con `{name, count, id}`, y muchos géneros con un solo voto.

### 0.2 Lo que S1a dejó para S2/S7 (revisión de `216cae71`)

Lecturas que todavía no filtran por `provider`. Hoy no rompen; romperán en cuanto haya filas `listenbrainz`. Cada pieza
las cierra todas en su ámbito:
- `lastfm/artist_graph_store.py:58` (`GRAPH_WORK_PENDING_SQL`) y `:67-71` (`_SELECT_CACHED`).
- `lastfm/tag_cache_store.py:25`, `:29` y `:33`.
- `lastfm/readiness_store.py:97-103` y `:108` (`_TOUCH_SEEDS`).
- `personalization/generation_snapshot_store.py:61-96` (ocho consultas).
- Los JOIN a la tabla de duraciones solo por `(artist_key, title_key)`: `candidate_memory_store.py:53` y
  `generation_report.py:72`.
- `lastfm/cache_usage_store.py:53` (`_children`).
- `lastfm/instance_purge.py:56-66`: hace `DELETE` sin filtro, y el comentario de `:55` está desfasado.

---

## 1. Diseño

### 1.1 Esquema unificado (D-463.2): columna `provider` y nombres neutrales

`provider text NOT NULL DEFAULT 'lastfm'`, con CHECK sobre la tupla literal `_GRAPH_PROVIDERS = ("lastfm",
"listenbrainz")`. Entra en todas las PK y en las FK compuestas.

| hoy | nombre final | PK nueva | columnas nuevas |
|---|---|---|---|
| `lastfm_artist_cache` | `graph_artist` | `(provider, artist_key)` | `external_id` (MBID) |
| `lastfm_similar_artist` | `graph_similar_artist` | `(provider, artist_key, similar_key)` | `similar_external_id` |
| `lastfm_artist_tag` | `graph_artist_tag` | `(provider, artist_key, tag_key)` | — |
| `lastfm_artist_top_track` | `graph_artist_top_track` | `(provider, artist_key, title_key)` | `external_id` (`recording_mbid`) |
| `lastfm_tag_cache` | `graph_tag` | `(provider, tag_key)` | — |
| `lastfm_tag_top_track` | `graph_tag_track` | `(provider, tag_key, artist_key, title_key)` | `external_id` |
| `lastfm_track_duration` | `graph_track_duration` | `(provider, artist_key, title_key)` | `_TRACK_DURATION_SOURCES` gana `top_recordings`, `recording_metadata` y `musicbrainz_recording` (tupla literal) |

**Dos migraciones**, para que cada pieza deje la batería verde:
- **0089:** columna, PK/FK compuestas y CHECK, con los nombres de hoy. El `DEFAULT 'lastfm'` hace de migración de
  datos, y lo existente sigue funcionando.
- **0090:** sólo el renombrado de tablas y constraints. Los `GRANT` se conservan, porque van con el OID. Reemite el
  `GRANT SELECT (columnas)` de 0049 incluyendo `provider`.

Ambas son **idempotentes** (`IF EXISTS` / `IF NOT EXISTS`, y `DROP CONSTRAINT IF EXISTS` antes de cada `ADD`). El
`downgrade` de 0089 **aborta** si hay filas `provider <> 'lastfm'`. **Nunca se editan migraciones existentes.**

**No se tocan** `lastfm_cache_usage` (es contabilidad de Last.fm) ni `mix_candidate_resolution` (es la resolución de
Melora en YouTube Music por nombre).

**Regla de lectura (D-464.2; sustituye a E.3.4 para LB):** toda lectura del motor lleva `provider = ANY(:readable)`, y
lo de un proveedor fuera de `readable` ni se lee ni se borra. `readable` **no es** lo mismo que «funcionando» (1.3):
- **Last.fm:** se lee sólo si funciona. **Sin Pro no se lee nada suyo**: ni aristas, ni material por artista, ni
  etiquetas, ni material por etiqueta, ni duraciones. Sigue guardado y vuelve a leerse cuando haya Pro (D-463.4).
- **ListenBrainz:** se lee **siempre** lo guardado que no haya caducado, funcione o no el servicio. Su salud sólo
  decide **qué se pide** (1.3, 1.5). Lo caducado no se lee, igual que hoy con Last.fm.

### 1.2 Combinación sin sumar puntuaciones (D-463.3)

- **Similares:**
  - `score_similar_artists` se aplica **por proveedor**, con su propio suelo (`MATCH_FLOOR` pasa a ser un mapa; el de
    LB sale de P0).
  - `merge_ranked` **intercala por rango** (1.º de A, 1.º de B, 2.º de A…), en un orden de proveedor fijo y
    determinista.
  - Un artista repetido cuenta en su **primera** aparición. Nunca se comparan ni se suman puntuaciones entre
    proveedores.
- **Material por artista:** se intercala por `rank`, sin repetir `title_key`.
- **Etiquetas:** `tag_fill` elige por `weight` **dentro** de cada proveedor. La misma `tag_key` en dos proveedores son
  dos datos distintos, y su material se intercala.
- **Nombres del pool:** `DISTINCT ON (similar_key)`, ordenado por proveedor fijo y después por `match` dentro de él.
- **Duración** (no es una puntuación): la del proveedor que aportó el candidato y, si falta, la de otro proveedor
  **legible** (`readable`).
- **Cobertura de readiness:** se cuenta en **cualquier** proveedor legible (existe o no existe), sin sumar pesos.
- `generation_report` registra qué proveedores aportaron.

### 1.3 Qué se pide y qué se lee (función pura `graph_provider_access`)

Devuelve dos conjuntos por capacidad: `fetchable` (el worker pide) y `readable` (el motor lee, 1.1).

| proveedor | capacidad | se pide si | se lee si |
|---|---|---|---|
| `lastfm` | todas | clave configurada **y** `pro_required_since IS NULL` **y** sin parada | igual que «se pide» (D-464.2) |
| `listenbrainz` | similares (Labs), etiquetas (MB), material por etiqueta | sin fallo sostenido en `listenbrainz_instance_state` | siempre, lo no caducado |
| `listenbrainz` | material por artista | **token configurado** (1.7) y sin fallo sostenido | siempre, lo no caducado |

Un proveedor «aporta» a efectos de Proveedores y de `/me/recommendation-providers` si alguna capacidad suya está en
`fetchable` o tiene filas legibles.

### 1.4 Nombre de Melora ↔ MBID

- **Orden de búsqueda:**
  1. `graph_artist.external_id` (provider `listenbrainz`), aprendido de un vecino de Labs o de una lectura anterior;
  2. `artist_provider_ref` (`musicbrainz`) unido a `artist` por `name_normalized = artist_key`.
- **Homónimos:** si salen **dos o más MBID distintos**, no se elige ninguno y la capacidad queda no disponible para esa
  semilla. Nunca se rellena.
- **Sin MBID** no hay grafo LB (D-463.4). Buscar el MBID por nombre queda fuera.
- **Vecinos de Labs:**
  - `similar_key = normalize(nombre)` con el normalizador del catálogo, y `similar_external_id = MBID`;
  - al expandirlos se usa ese MBID sin pasar por el catálogo.

### 1.5 Worker: demanda y lector LB/MB

- **Demanda sin usuario, desde el evaluador de readiness y no desde la generación.** Generar exige `ready`, y `ready`
  exige cobertura de grafo: pedir desde la generación sería un bloqueo circular.
  - El evaluador ya recorre las semillas y toca `last_used_at`.
  - Ahí inserta las filas `graph_artist` (`provider='listenbrainz'`, estados `NULL`) que falten, con
    `ON CONFLICT DO NOTHING`.
  - El turno de generación hace lo mismo con los vecinos del pool y con las etiquetas (`graph_tag`).
- **Lector** (`worker/listenbrainz_reader.py`): reclama filas pendientes o vencidas con `FOR UPDATE SKIP LOCKED` y
  jitter, sin `lastfm_link`, y sólo de las capacidades en `fetchable`.
  - **Por artista:**
    - Labs `similar-artists`: `score / max(score)` de la propia respuesta;
    - `top-recordings-for-artist` con `Authorization: Token`: título, `length` y `recording_mbid`, recortado a N
      (límite en la petición si existe, según P0);
    - MB `artist?inc=tags+genres`: el recuento como `weight`.
  - **Por etiqueta:**
    - `lb-radio/tags`, y después `POST /1/metadata/recording/` por lotes;
    - lo que quede sin título se descarta.
- **Limitador por servicio, 1 req/s por proceso:**
  - `platform/service_pacer.py`, con uno para `listenbrainz` (api + labs) y otro para `musicbrainz`;
  - el bucle canal→MBID pasa a usar el de `musicbrainz`;
  - 429/503 con `Retry-After` se respetan, con tope.
- **Salud:** `listenbrainz_instance_state` (una fila), con fallos y `failing_since` por capacidad.
- User-Agent `Melora/<versión> ( https://github.com/twindragon97/Melora )`. **El token nunca va a un log.**

### 1.6 Duración (ADR-0038:63)

- `candidate_memory_store.durations()` lee `graph_track_duration` con las reglas de 1.1 y 1.2.
- En LB la duración viene de `top-recordings` y de `metadata/recording`. Si falta, el lector pide MB
  `recording/<mbid>`.
- `NULL` es «el proveedor no la tiene»; sin fila es «sin consultar». Igual que hoy.

### 1.7 Token de instancia: variable de entorno (D-464.1)

`MELORA_LISTENBRAINZ_TOKEN`, como la clave de Last.fm. **Ningún secreto nuevo en la base**: ni tabla, ni formulario,
ni `PUT`/`DELETE`. Lo configura quien despliega, en el compose.

- **Carga** (`platform/config.py`): `load_listenbrainz_token() -> ListenBrainzToken | None`, junto a
  `load_lastfm_credentials`.
  - Vacía o ausente ⇒ `None`: «material por artista» no se pide (1.3); lo demás de LB sí.
  - **Validación de forma al arrancar:** sin espacios ni caracteres de control y con longitud acotada; si no, el
    proceso no arranca con un mensaje que nombra la variable y **nunca el valor**. Que el token tenga forma de UUID es
    [inferido, sin medir]: P0 lo comprueba con el token real antes de endurecer la regla.
  - Dataclass congelada con el valor en `field(repr=False)`, como `LastFmCredentials`.
- **Nunca** en un log, un `repr`, el texto de una excepción, una respuesta HTTP ni una fila de auditoría. Sólo sale en
  la cabecera `Authorization: Token …` del adaptador (S4).
- **Quién la lee:** `worker` (lector) y `api` (Test de Proveedores). Los dos servicios la llevan.
- **Despliegue (S8d):**
  - compose de la raíz: `MELORA_LISTENBRAINZ_TOKEN: ""` en `api` y `worker`, con un comentario de una línea como el
    de Last.fm («Token de ListenBrainz (opcional).»);
  - `PARAMETERS.md`: apartado junto al §10 (qué abre el token, cómo se obtiene en el perfil de ListenBrainz, que vacío
    es válido y qué se pierde), y el error de forma en la sección de errores de arranque;
  - `test_deploy_compose_minimal.py`: la variable en `_APPLICATION` y `MELORA_LISTENBRAINZ_` en
    `_FORBIDDEN_IN_POSTGRES_PREFIXES`.
- **Copias y traslado:** no le afectan, no está en la base; viaja con el compose, como la de Last.fm.
- **Administración** sólo muestra si está **configurado** (sí/no), sin valor ni longitud.
- **Test:** Labs con un MBID fijo y, con token, `top-recordings` con `count` mínimo.
  - Resultado: `ok`, o `failed` con `labs_unavailable`, `token_rejected` o `rate_limited`.
  - Mismo permiso y limitador que el Test de Last.fm.

### 1.8 API de usuario y cliente

- `GET /admin/providers` gana la fila `listenbrainz` (aditivo), con `token_configured: bool`.
- **[PROPUESTA]** `GET /api/v1/me/recommendation-providers`, para todos los usuarios: `[{id, state:
  active|paused|unavailable, capabilities[]}]`, sin secretos ni salud detallada.
- **Perfil → Recommendations** lista Last.fm (si está configurado) y ListenBrainz (si está activo).
  - La pantalla ListenBrainz es informativa («servicio del servidor, sin cuenta»).
  - Lleva la atribución «Datos de ListenBrainz y MusicBrainz (MetaBrainz Foundation); etiquetas CC BY-NC-SA 3.0»
    (versión según `recommendation-providers-terms.md` §1.1; confirmarla en C2), con enlaces.
- **Atribución al pie de los mixes de género (D-464.3):** el detalle de un mix `MixKind.genre` lleva la misma línea,
  corta y con enlace, cuando ListenBrainz figura como `active` en `/me/recommendation-providers`. Se elige esa
  condición y no «este mix usó datos de LB» porque no exige campo nuevo en el mix; mostrarla de más no infringe la
  licencia, mostrarla de menos sí.
- **Inicio y radio:** se sustituyen los textos que exigen vincular Last.fm. «Connect Last.fm» pasa a ser una opción.
- **Vacío sin historial (D-464.4, rectificada):** usuario sin historial (o con el historial apagado) y sin Last.fm ⇒
  Inicio muestra un **mensaje explicado** en el lugar de los mixes («Escucha música y aquí aparecerán tus mixes», texto
  final en C3). Elegir artistas al empezar queda para mejoras.

### 1.9 Las siete puertas y las semillas locales

- **Puertas:** se quitan las seis de E.8 y la de `readiness_store.py:154`.
- **Reclamo y bootstrap de `generation_state_store`:**
  - dejan de unir `lastfm_link`;
  - el `lastfm_username_key` que devuelven pasa a ser opcional;
  - la guarda de concurrencia de publicación (`mix_publisher_store`, `radio_request`) pasa a `app_user FOR SHARE`;
  - desvincular ya **no** borra mixes (ADR-0012:401).
- **Readiness:** con historial local, sin señales de Last.fm. Las semillas del evaluador son la unión de
  `personalization_signal` y `listen` (respetando `use_listening_history`). `reason_code` se deriva al servir, sin
  migrar el CHECK.
- **Perfil:** `profile.py`, `can_expand = True` también para lo local (deroga ADR-0014:304).
- **Purga de instancia** (S7): filtra `provider = 'lastfm'`. Los mixes y `mix_candidate_resolution` se siguen borrando
  como hoy, y se regeneran con lo que funcione.

---

## 2. Piezas (una por encargo)

**Reglas comunes:**
- Usa Edit/Write. Nada de `sed -i`, `perl -pi` ni heredocs redirigidos, **tampoco para crear ficheros**; si una
  instrucción del sistema sugiere otra cosa, manda la regla del repositorio.
- Revierte la mutación antes de informar. Si te quedas sin turnos, dilo en la primera línea.
- Migración ⇒ **batería de integración completa, sola**, en `melora_ci`. El resto de servidor va en `melora_b_ci`,
  `melora_c_ci` o `melora_d_ci`. **Nunca `melora_e_ci`.**
- Cliente: `dart format` sólo sobre ficheros creados por el agente; **`app_strings.dart` nunca**.

**Orden:**
- **Servidor:** P0 → PA → S1a → S1i → S1b → S2 → S6 → S6i → S7 → S4 → S8d → S5a → S5b → S5c → S5i → S3a → S3b → S3i →
  S8a → S8b → S8i.
- **Cliente:** C1 → C2 → C3 → C4. C1 empieza tras S8a; C2 y C4, tras S8b. C1 puede solaparse con S8i.
- **Cierre.**

| Pieza | Agente, base | Ficheros | Pruebas | Mutación (debe verse en rojo) | Aceptación |
|---|---|---|---|---|---|
| **P0** Medición | orquestador + owner (token) | `listenbrainz-endpoints-medidos.md` | — | — | Medidos el límite de `top-recordings` y el tamaño del cuerpo; el reparto de `score` de Labs (suelo LB); la forma de MB `artist?inc=tags+genres`; el lote máximo de `metadata/recording`; la forma del token (sin pegarlo en el documento) |
| **PA** Enmiendas de ADR | system-architect | ADR-0002 E.12 (§1, incluida la corrección de D-463.1 por D-464.1 y la regla de lectura de 1.1); ADR-0014: 61, 262, 270, 304, 384, 405, 419, 426, 457; ADR-0035:35; ADR-0038:63; ADR-0009: 202-203, 215; ADR-0003: 75, 202; ADR-0012:401; leer las coincidencias pendientes de E.9 | — | — | Cada línea de E.9 con su enmienda o con «sin cambio» razonado |
| **S1a** 0089 columna y claves | server-engineer, `melora_ci` | `0089_graph_provider.py`; `ON CONFLICT (provider, …)` y `provider='lastfm'` en las escrituras de `artist_graph_store`, `tag_cache_store`, `track_duration_store` y `loved_duration_demand` | unidad + arquitectura (tuplas literales) | `ON CONFLICT` sin `provider` | `upgrade` dos veces sin error; batería completa verde |
| **S1i** Integración 0089 | test-verifier, `melora_ci` | `test_migration_0089.py` | datos con `lastfm`, grants, doble `upgrade`, `downgrade` aborta con filas LB, dos proveedores con la misma clave conviven | quitar `provider` de la PK | batería completa |
| **S1b** 0090 renombrado | server-engineer, `melora_ci` | `0090_graph_rename.py`; las ~65 apariciones de `src` fuera de migraciones; las 111 de `tests` **salvo** las que verifican el esquema en la revisión 0046/0049 (comprobarlo antes de tocar) | `test_migration_0090.py`; clasificación de copias con los nombres nuevos | dejar un nombre viejo en `src` | batería completa verde; grep sin `lastfm_(similar_artist\|artist_cache\|…)` fuera de migraciones y de sus pruebas |
| **S2** Lectura por proveedor y combinación | server-engineer, `melora_b_ci` | `scoring.py`, `generation_snapshot_store.py`, `tag_fill.py`, `generation_report.py`, `graph_provider_access` (1.3) | intercalado determinista; un repetido cuenta una vez; **un `match` alto en A no adelanta a nadie en B**; Last.fm en `pro_required` ⇒ no se lee **ninguna** de sus filas (aristas, material, etiquetas, material por etiqueta); LB con fallo sostenido ⇒ lo no caducado se lee y lo caducado no | sumar puntuaciones entre proveedores; y, aparte, leer el material de Last.fm sin Pro | unidad verde con las dos mutaciones vistas |
| **S6** Duraciones | server-engineer, `melora_c_ci` | `candidate_memory_store.py`, `candidate_memory.py` | unidad de 1.6 con `readable` | ignorar el proveedor del candidato | unidad verde |
| **S6i** | test-verifier, `melora_c_ci` | prueba del store | duración del proveedor propio; otra de respaldo; ninguna de Last.fm sin Pro; la de LB caído sí | leer todos los proveedores | — |
| **S7** Purga por proveedor | server-engineer, `melora_ci` | `instance_purge.py` (`WHERE provider='lastfm'`, texto de la explicación), `cache_usage_store.py`, `readiness_store` (cobertura por proveedores legibles) y su ampliación en `test_lastfm_purge_data.py` (la integración ya existe y la pieza es pequeña) | la purga deja intactas las filas LB | quitar el `WHERE` | integración del fichero verde |
| **S4** Adaptador y limitador | server-engineer | `providers/listenbrainz.py` (recibe el token como parámetro), `platform/service_pacer.py`, `musicbrainz_resolution.py` | cuerpos de ejemplo de la investigación: `score` normalizado ≤ 1, `Retry-After`, sin token ⇒ ninguna llamada a `top-recordings`, el token no sale en `repr`, log ni texto de excepción | no dividir por el máximo: la prueba afirma el **valor** | unidad verde |
| **S8d** Token por entorno | server-engineer | `platform/config.py` (`load_listenbrainz_token`, 1.7), `docker-compose.yml` de la raíz, `deploy/PARAMETERS.md`, `test_deploy_compose_minimal.py` | vacía ⇒ `None`; forma inválida ⇒ no arranca y el mensaje no contiene el valor; `repr` sin el valor; arquitectura del compose | quitar `repr=False` (la prueba busca el valor en `repr`) | unidad + arquitectura verdes |
| **S5a** Estado LB | server-engineer, `melora_ci` | `0091_listenbrainz_state.py` (`listenbrainz_instance_state`, grants del worker, `DATA_IN_DUMP`), su store | unidad | saltarse el CHECK de capacidad | batería completa |
| **S5b** MBID y demanda | server-engineer, `melora_b_ci` | `listenbrainz/mbid_map.py` (1.4), y la demanda en `readiness_store` y el turno de generación (1.5) | homónimo ⇒ `None`; vecino con MBID aprendido; demanda sin `user_id` | elegir el primer MBID de un homónimo | unidad verde |
| **S5c** Lector | server-engineer, `melora_b_ci` | `worker/listenbrainz_reader.py`, registro en `worker/main.py` con el token de S8d; si no cabe, se parte en S5c-1 (artista) y S5c-2 (etiqueta) | dobles del adaptador; sólo pide lo `fetchable` | escribir con `provider='lastfm'` | unidad verde |
| **S5i** | test-verifier, `melora_ci` | `test_listenbrainz_reader*.py` | semilla con MBID ⇒ filas LB; sin MBID u homónimo ⇒ nada; sin token ⇒ similares sí, material no; Last.fm en `pro_required` + LB ⇒ mix | quitar la normalización del `score` | — |
| **S3a** Readiness y semillas | server-engineer, `melora_c_ci` | `readiness_store.py` (fuera `:154`; semillas de `listen`), `readiness_policy.py`, `profile.py` | sin vínculo y con escuchas ⇒ evalúa; historial apagado ⇒ no lee `listen` | `can_expand=False` en lo local | unidad verde |
| **S3b** Las seis puertas | server-engineer, `melora_c_ci` | los seis sitios de E.8 y el reclamo/bootstrap de `generation_state_store` (1.9) | unidad de las consultas | restaurar una puerta | unidad verde |
| **S3i** | test-verifier, `melora_ci` | integración | sin Last.fm y con escuchas ⇒ `ready`, mix, radio y recomendaciones; usuario borrado durante la publicación ⇒ no publica; desvincular ⇒ no borra mixes | volver a poner la puerta del evaluador | — |
| **S8a** Proveedores y Test | server-engineer, `melora_d_ci` | `provider_status_reader.py` (fila LB con `token_configured`), `admin_providers.py`, `provider_probes.py`, `admin_provider_test.py` | formas JSON; `reason` del Test; la respuesta nunca contiene el token | `ok` con 401 | unidad verde |
| **S8b** API de usuario | server-engineer, `melora_d_ci` | `/me/recommendation-providers`, `link_service.py` (`reason_code` derivado) | formas aditivas | exponer salud detallada | unidad verde |
| **S8i** | test-verifier, `melora_ci` | integración de S8a y S8b con un doble HTTP | `ok`, `token_rejected`, `labs_unavailable`; sin token ⇒ `token_configured: false`; vista de usuario y de admin | — | — |
| **C1** Administración | flutter-client-engineer | repositorio y fila ListenBrainz (estado, «token configurado sí/no», Test); sin formulario; **antes, medir el `null` de §0** | parser con la forma real; widget de la fila | mostrar `token_configured: true` como «no configurado» | móvil y escritorio |
| **C2** Recommendations | flutter-client-engineer | lista para N proveedores desde `/me/recommendation-providers`; pantalla ListenBrainz con atribución y enlaces; `ui-feedback-guide.md` §3 | parser + widget | ocultar LB cuando está activo | móvil y escritorio |
| **C3** Inicio y radio | flutter-client-engineer | `home_screen.dart`, `desktop_home_screen.dart`, la radio y sus cadenas; vacío explicado de 1.8 | widget: sin Last.fm y con mixes, no sale «Vincula Last.fm»; sin historial y sin mixes ⇒ el mensaje explicado | volver a exigir `linked` | móvil y escritorio |
| **C4** Atribución en mixes de género | flutter-client-engineer | `playlist_screen.dart` (y su equivalente de escritorio, medirlo antes): pie con la atribución para `MixKind.genre` (1.8) | widget: género + LB activo ⇒ pie; otro tipo de mix o LB no activo ⇒ sin pie | mostrar el pie en un mix que no es de género | móvil y escritorio |

**Cierre:**
- `code-reviewer` y `security-auditor` sobre el diff comitado (la auditoría mira en especial S4 y S8d: el token no
  sale por ningún camino).
- Re-cierre de lo que se arregle después.
- Paquete de prueba (incluye el arranque con un token mal formado y el arranque sin token).
- Registro en MetaBrainz antes de publicar (D-462.4).
- Ficha D-NNN.
- Anotar en `improvements.md` «elegir artistas al empezar, como Spotify» (D-464.4 rectificada).

---

## 3. Riesgos

- **R1.** El renombrado (S1b) es un diff grande. Va en pieza propia, después de que S1a deje la batería verde.
- **R2.** Labs no tiene garantía: si cae, no se piden similares nuevos; lo guardado se usa hasta que caduque y después
  «similares» queda no disponible, sin relleno.
- **R3.** El primer llenado es lento: unas 2 peticiones LB y 1 MB por artista, así que 25 semillas con 20 vecinos son
  unos 8-10 min. Se ve en Proveedores.
- **R4.** El limitador es por proceso: con dos workers, el ritmo se duplicaría.
- **R5.** Las semillas sin MBID (34/116) y los homónimos no aportan nada de LB.
- **R6.** `top-recordings` puede pasar del tope de 1 MiB (P0).
- **R7.** Intercalar los rangos de dos proveedores puede sonar distinto a lo de antes. Lo valida el owner en el
  paquete.
- **R8.** La demanda desde el evaluador es un supuesto razonado sobre §0. Si al implementar S5b aparece otra
  dependencia circular, se para y se vuelve al arquitecto.
- **R9.** El token en el entorno lo ve quien lee el compose o inspecciona el contenedor: el mismo nivel que la clave de
  Last.fm, y es una cuenta del admin sin datos de usuarios. Cambiarlo exige editar el compose y reiniciar `api` y
  `worker`.
- **R10.** Un usuario nuevo sin historial ni Last.fm no ve mixes hasta que escucha algo; es lo decidido (D-464.4).

## 4. Preguntas para el owner

Todas respondidas en **D-464** (2026-12-12):

- **Q1 — el token:** variable de entorno `MELORA_LISTENBRAINZ_TOKEN` (D-464.1). Caen S8c, S8ci y el formulario de C1;
  entra S8d. Aplicado en 1.7.
- **Q2 — Last.fm sin Pro:** no se lee nada suyo (D-464.2). Aplicado en 1.1, 1.3, S2 y S6i.
- **Q3 — LB caído:** lo guardado se lee hasta que caduque (D-464.2). Aplicado en 1.1, 1.3, S2 y S6i.
- **Q4 — atribución:** pantalla ListenBrainz y pie de los mixes de género (D-464.3). Aplicado en 1.8, C2 y C4.
- **Q5 — sin historial y sin Last.fm:** mensaje explicado en Inicio (D-464.4, rectificada por el owner); elegir
  artistas al empezar va a mejoras. Aplicado en 1.8 y C3.

Sin preguntas nuevas.

## 5. Notas de implementación (lo que una pieza deja a otra)

- **S4a `88b9dfa0` / S4b `43b0c50a`:** `ListenBrainzAdapter(client, pacer, version, musicbrainz_pacer=None)` con
  `similar_artists`, `top_recordings(token=…)`, `artist_tags`, `tag_recordings`, `recording_metadata`,
  `recording_length`. Sin `musicbrainz_pacer` crea uno propio.
- **Para S5c — ritmo de MusicBrainz compartido:** `worker/musicbrainz_resolution.py` **no** se pasó al `ServicePacer`
  (espera 1 s *después* de pedir, dentro de la transacción y con el cerrojo de la clave 8; cambiarlo altera la
  carrera entre réplicas). Así que hoy hay **dos** ritmos independientes hacia MusicBrainz en el mismo worker: el
  lector LB y la resolución canal→MBID. Juntos pueden pasar de 1 req/s. S5c debe crear **un** `ServicePacer` de
  MusicBrainz y hacer que la resolución canal→MBID llame también a `wait_turn()` **antes** de su petición (además de
  su espera posterior), sin tocar el cerrojo.
- **Auditoría `928b2343..c607a9bb`: PASS.** Para **S5c** (donde se crea el `httpx.AsyncClient` y se lee el token):
  cliente con `follow_redirects=False` explícito en `stream` (prueba con un 302 ⇒ sin segunda petición) y
  `trust_env=False` (un `HTTPS_PROXY` no debe ver el token); `_parse_similar_artists` debe normalizar el MBID del
  vecino con `_normalized_mbid` y descartar los inválidos; docstring de `listenbrainz.py:7` dice «token del usuario»
  y es de instancia; opcional: retirar del entorno también el token mal formado antes de lanzar. Auditoría corta
  del diff de S5c.
- **Revisión `86ef7c32..c607a9bb`: PASS.** Herencias:
  - **S3a:** la cobertura de readiness cuenta filas de **cualquier** proveedor, también Last.fm sin Pro; un usuario
    con filas viejas de Last.fm llega a `ready` con grafo legible vacío. Filtrarla por legibles (`read_gate_state` +
    `graph_provider_access`) dentro de S3a.
  - **S5c:** al encender `listenbrainz_reader_enabled`, `fetchable[track_duration]` incluirá `listenbrainz` y el
    resolvedor de «loved» esperará duraciones que su demanda (`loved_duration_demand.py:26`, sólo Last.fm) no pide:
    alinear (que el lector LB atienda también esas claves, o que el resolvedor sólo mire si Last.fm es pedible).
    `failing_capabilities` debe recibir `now` de la base, no de Python. `_require_mbid` lanza `ValueError`: el lector
    valida antes o lo captura.
- **S6:** sin ningún proveedor que pueda pedir duraciones (hoy: Last.fm sin Pro y lector LB apagado), `Unqueried`
  se trata como `NoDuration` en memoria; si no, el turno quedaba en `awaiting_duration` para siempre.
- **Revisión `17368103..448e34e6` (2026-12-19): FAIL.** No rompe nada hoy (el lector no está registrado), pero
  **bloquea encender `listenbrainz_reader_enabled`**. `4cbddc2b` (S5c-2, etiquetas) quedó fuera del rango y comparte
  los defectos 1 y 2; la re-revisión empieza en `448e34e6`. Orden de arreglo:
  1. **Arriendo aparte (defecto 2, alta).** El reclamo escribe `*_next_due_at = now() + arriendo`, que es la columna
     con la que S2.10 decide la caducidad: lo caducado vuelve a leerse al reclamarlo, y con LB caído cada reintento
     lo renueva. Migración **0092** con una columna de arriendo propia en `graph_artist` (por capacidad, o común si
     no bloquea las otras) y en `graph_tag`; el reclamo filtra y escribe sólo esa columna. Comprobar antes si los
     permisos del worker son por columna.
  2. **Sin rastreo transitivo (defecto 1, alta).** El escritor deja como pendientes LB a todos los vecinos (~100 por
     artista) y el reclamo los atiende: recorre el grafo entero y relega los refrescos de las semillas. Fue error del
     encargo, no del agente: §1.5 pone la demanda de vecinos en el **turno de generación** y sólo para el **pool**. Se
     quitan las filas de vecinos del escritor, el reclamo prioriza los refrescos vencidos de filas con demanda y los
     `executemany` van ordenados por clave (defecto 6).
  3. **`mbid_map` aprende de `graph_similar_artist.similar_external_id`** y regla de homónimos (defecto 7): un MBID
     aprendido de un vecino que choca con un MBID único del catálogo da `None`.
  4. **Demanda de los vecinos del pool desde el turno de generación** (lo que S5b dejó sin cablear). Sin ella, tras
     el paso 2 LB sólo tendría datos de las semillas.
  5. **Readiness cuenta LB caducado** (defecto 3): las subconsultas de `_SELECT_SEEDS` llevan `own_row_fresh` /
     `child_row_fresh`. Sobre el resultado de S3a.
  6. **Caducidad probada en todas las lecturas** (defecto 4): un caso caducado/sin plazo por consulta, cada uno con su
     mutación vista en rojo (top tracks, tag tracks con padre `graph_tag`, nombres del pool, nombres de artista,
     `top_tracks_known`, las dos de `tag_cache_store`).
  7. **Test del admin** (defecto 8): un plazo de LB sale como `labs_unavailable` con `token_configured`, y la
     ventana del limitador no deja empezar un segundo Test con el primero en curso. **Salud tras escribir**
     (defecto 9): `record_success` después de `_write`.
  8. Las pruebas de S5i que afirmen vecinos pendientes se adaptan al diseño nuevo.
  9. Re-revisión y auditoría del diff; sólo entonces se enciende el interruptor.

  Hechos: 1 `fe34bd8e` (0092), 2 `ea44ce46` (ventana de demanda 45 días; `claim_tag` sin ventana porque `graph_tag`
  no tiene `last_used_at`: sus pendientes sólo nacen de artistas con demanda), 3 `572fda64`, 5 `739db622`, 6
  `2f9c2187`, 7 `fc0c59de`, 8 dentro de 1 y 2. Falta el 4 (demanda del pool desde el turno de generación, que además
  debe tocar `last_used_at` de esos vecinos para que entren en la ventana).
- **S3c (pieza nueva, sale de S3a `de13f25b`):** hoy sólo `signal_turn_store.py:37` crea la fila de
  `personalization_readiness`, al vincular, y sólo el lector de señales de Last.fm llama al evaluador. Un usuario que
  nunca vinculó no tiene fila y **nadie lo evalúa**. Además el barrido inicial exige `top_artists` de Last.fm leídos
  (`_sweep_facts`: `top_artist_signals_read >= 2`), que un usuario sin vínculo nunca tiene: sólo afecta a la cadencia
  de evaluación y al texto de `personalization_commands`, no al estado. S3c: crear la fila para todo usuario (con
  historial o no; `ON CONFLICT DO NOTHING`), evaluarlo periódicamente sin Last.fm, dar el barrido por hecho sin
  vínculo, y que desvincular no borre su readiness (hoy `signal_purge.py`). Ojo: S3a observó que el evaluador puede
  evaluar a un recién desvinculado si gana la carrera a la purga.
- **Nombre de las semillas locales:** el rol worker sólo ve `artist.name_normalized`, así que el nombre de una semilla
  que sale de `listen` es su clave normalizada (llega a `graph_artist.artist_name` de la fila LB). Comprobar en S3i/C3
  si ese nombre se muestra en algún sitio («Because you like …»); si sí, conceder `SELECT (name)` al worker en una
  migración o resolverlo en la API.
- **Hecho después (2026-12-19):** S3b `c8796897`, S3i `2f90d38d`, S3c `03d19a49`; cliente C-fixB `e13bbe87`, C-fixC
  `139d7fbb`, C-fixD `16635779` (re-revisión cliente PASS, auditoría cliente PASS). En curso: LB-fix4 (demanda del
  pool), S3d (al vincular, `next_eval_at = now()`).
- **Re-revisión mitad A (grafo LB, `4cbddc2b`..`739db622`): FAIL**; 8 de 9 defectos cerrados. Abierto, bloquea el
  interruptor:
  - **N1 (media):** `mbid_map.choose_mbid` da prioridad para siempre al `graph_artist.external_id` guardado, que es
    copia de la primera resolución: si un vecino aportó A antes de que el catálogo aprendiera B, A gana siempre.
    Arreglo: el guardado es una fuente más del conjunto de distintos (o se revalida), y si cambia o queda `None` se
    retira la fila y sus hijas. Prueba «vecino primero, catálogo después».
  - **N2 (media):** se perdió la espera posterior de MusicBrainz con el cerrojo consultivo (clave 8): con dos réplicas
    del worker se supera 1 req/s. Reponerla, o decidir y documentar una sola réplica.
  - **N3-N5** (lector: salud tras escribir en etiquetas y duraciones; fila que siempre falla reclamada cada hora;
    `except ValueError` amplio): pieza LB-fix8.
  - **N6 (baja):** `ServicePacer.wait_turn` no recalcula tras dormir.
  - **N7 (baja):** `claim_tag` sin ventana de demanda: anotado como decisión (coste acotado por el vocabulario) →
    `improvements.md`.
  - Heredado: alinear `loved_duration_demand` con `fetchable[track_duration]`, en la pieza del interruptor.

## S3e: cerrojo por usuario (system-architect, 2026-12-19; sin código)

**Decisión del owner primero: la purga de instancia (hallazgo 3).** Propongo **no** alinearla. Es una propuesta y
decide él. Motivos:
- la purga existe por los términos de Last.fm («ToS 9.3», `m23a-signals.md:270`);
- §1.9 de este plan ya dejó escrito «los mixes se siguen borrando»;
- un mix generado con datos de Last.fm es derivado de lo que la purga debe retirar.

No leí la línea de M23b en la que los mixes entraron en la purga.

Dos preguntas para el owner:
- **(a)** ¿La purga de instancia conserva lo generado, como al desvincular? Si dice que sí, sobran la clave 17 y la
  época en esa purga.
- **(b)** ¿Revincular otra cuenta y la gracia de `auth_error` deben seguir borrando lo generado? Si dejan de hacerlo,
  el hallazgo 2 desaparece y la migración también.

**Mecanismo.**
1. **Clave consultiva 16, por usuario.** `pg_advisory_xact_lock(16, objid)`, con el CRC32 de la clave 5. Una colisión
   sólo serializa a dos usuarios sin relación.
   - La toma, **como primera sentencia**, toda transacción que escriba con más de una sentencia, o tras otro
     cerrojo, en `personalization_readiness`, `mix*`, `mix_generation_state` o `recommendation_*` de un usuario.
   - En el borrado va **antes** de `app_user FOR UPDATE`. Después, la FK del worker reabriría el ciclo.
   - Bajo la 16, el orden entre esas tablas deja de importar.
   - Se descarta anclar en una fila: `FOR UPDATE` no bloquea una fila inexistente, y el borrado se lleva el ancla.
2. **Clave 17, global.** `pg_advisory_xact_lock_shared(17, 0)` justo antes de la 16. La purga de instancia la toma
   exclusiva antes de `LOCK TABLE lastfm_link`. Tomar N claves 16 no tendría tope.
3. **Época** (migración **0093**, o la siguiente libre). `mix_generation_state.purge_epoch bigint NOT NULL DEFAULT 0`,
   con CHECK ≥ 0 e idempotente.
   - **Las purgas no borran la fila.** En lugar de `DELETE`: `UPDATE … SET purge_epoch = purge_epoch + 1,
     demand = 'none', not_before = now(), cycle_turns = 0`.
   - `'none'` basta porque las tres purgas borran readiness en la misma transacción. Medido: `purge_and_publish` va
     antes de `delete_generated_data` en `link_store` y en `signal_purge`, y la de instancia borra readiness entera.
     El cruce a `ready` vuelve a pedir `initial` (`_REQUEST_INITIAL` actualiza cuando la demanda es `'none'`).
   - Sin fila no hay turno en vuelo, y la fila sólo muere con la cuenta, así que no hay ABA.
   - La existencia de la fila no sirve de ficha: `request_initial_on` y `_BOOTSTRAP_MISSING` la recrean.
   - **Dónde viaja.** `_CLAIM_NEXT` devuelve `s.purge_epoch` y `ClaimedTurn` la lleva. La guarda es un tipo **propio
     del turno de generación**, `TurnGuard(user_id, purge_epoch)`, no un campo de `LinkGuard`: `LinkGuard` lo
     construye también el turno de señales (`signal_turn_store`), que no pasa por el reclamo.
   - **Quién la compara**, bajo 17 y 16: `append`, `publish_regeneration`, `close_*`, `remove_*`, `defer_*`,
     `save_quick_picks`, `save_because` y `_RECORD_TURN` (con `AND purge_epoch = :epoch`). Si falta la fila o la
     época no coincide, devuelven el mismo «no publicado» que `when_account_gone`.
   - **GRANT.** A `melora_app` le faltan `SELECT (purge_epoch)` y `UPDATE (purge_epoch, demand, not_before,
     cycle_turns)`. Hoy tiene `SELECT (user_id)` y `DELETE` (0047:347), `SELECT (demand)` (0052) y las columnas de
     `_MIX_STATE_API_UPDATE_COLUMNS` (0051). Se concede lo que falte de esa lista. `melora_worker` ya tiene la tabla
     entera por `_WORKER_FULL_TABLES` (0047:350): comprobar que la incluye. La purga de instancia corre como
     `melora_owner`.
4. **`lock_timeout`.** El ayudante actual deja `SET LOCAL lock_timeout` puesto toda la transacción. El de 16 y 17 debe
   **restaurar** el valor previo. Si no, el borrado fallaría con 55P03 ante cualquier espera de fila. Si vence:
   - en el api, 503;
   - en el worker, «no publicado», y reintenta en el turno siguiente.

**Orden:** `14 (sólo radio) → 17 compartida (exclusiva: purga de instancia) → 16(usuario) → app_user (FOR UPDATE
borrado, FOR SHARE radio, lectura simple worker) → lastfm_link → tablas de personalización del usuario, sin orden entre
sí`.

**Ficheros y funciones.**
- **`data/advisory_lock.py`:** `acquire_personalization_user_lock` (16) y `acquire_personalization_instance_gate`
  (17, compartida o exclusiva). `personalization` no importa `acquisition`, así que la derivación se replica o se sube
  a `data`.
- **`docs/specifications/advisory-lock-keys.md`:** filas 16 y 17, y el orden de la fila 14 reescrito. Comprobar si
  alguna prueba de arquitectura compara el registro con el código; no lo verifiqué.
- **Migración 0093** y `test_migration_0093.py`.
- **`personalization/generation_state_store.py`:** `_CLAIM_NEXT`, `ClaimedTurn` y `_RECORD_TURN`.
- **`personalization/mix_publisher_store.py`:** cada método público que abre transacción.
- **`personalization/recommendation_store.py`:** `save_quick_picks` y `save_because`.
- **`personalization/generation_turn.py`:** la `TurnGuard`. El fichero está sucio en el árbol por otro agente.
- **`lastfm/readiness_store.py`:** la transacción de evaluación.
- **`personalization/radio_request.py`:** 14, 17, 16, y luego `_USER_EXISTS`.
- **`identity/user_account_deletion.py::_transaction`:** 17 y 16 del objetivo antes de `_LOCK_USER_SQL`.
- **`identity/user_deletion.py`, borrado por consola:** leer el `id` por `username` sin cerrojo, tomar 17 y 16, hacer
  `FOR UPDATE` y comprobar que el `id` es el mismo.
- **`lastfm/signal_purge.py`:** `delete_generated_data` incrementa la época en vez de borrar. `PostgresSignalPurger`
  toma 17 y 16 antes de `_LOCK_LINK`.
- **`lastfm/link_store.py`:** la transacción que llama a `_discard_data_of_previous_account` y la de desvincular toman
  17 y 16 al principio.
- **`lastfm/instance_purge.py`:** 17 exclusiva antes de `_LOCK_LINKS`. `_DELETE_GENERATION_STATE` pasa a ser el
  incremento masivo de la época.
- **Exentos**, por ser sentencias sueltas sin cerrojo previo:
  - `_PROMOTE_DUE` y `_BOOTSTRAP_MISSING`;
  - el `next_eval_at` de S3d;
  - el reclamo de `signal_turn_store`, que es `FOR UPDATE SKIP LOCKED` y `_STAMP_TURN`;
  - `worker/readiness_sweep.py`: un 23503 por un borrado concurrente se registra y reintenta (comprobar que hoy no
    tira el bucle).
- **Heredado, fuera de alcance.** `_ENSURE_READINESS_ROWS` y `_ENSURE_SYNC_ROWS` de `signal_turn_store`, igual que los
  escritores de señales y de loved, hacen `lastfm_link FOR SHARE` y luego insertan con FK a `app_user`. Es el mismo
  ciclo con el borrado y ya existía antes de S3b. Son lotes de todos los usuarios, así que no pueden tomar la 16.
  Hoy lo resuelve el detector con 40P01: se anota en `improvements.md`.

**Pruebas de integración** (test-verifier, `melora_ci`). En cada una, el caso verde termina **sin 40P01 ni 55P03**, y
la mutación vista en rojo da **exactamente** el sqlstate esperado.
1. **Borrado frente a `publish_regeneration`.** Coreografía con dos conexiones en el orden del worker (`mix FOR
   UPDATE` y luego readiness) contra el `delete_user_in_transaction` real, más una carrera de las funciones reales ×N.
   - Mutación: quitar la 16 del borrado. Da 40P01.
2. **Borrado frente a `save_quick_picks`** con un conjunto previo. Igual que la 1.
3. **Revincular a mitad de turno.** Reclamo, `_discard_data_of_previous_account`, y después las publicaciones y
   `_RECORD_TURN`. Ni mix ni quick picks reaparecen, y la demanda queda en `'none'`.
   - Mutación: quitar la comparación de época.
4. **Época frente a existencia.** Reclamo, purga, `request_initial_on` y el turno viejo, que se descarta.
5. **Gracia de `auth_error`** a mitad de turno. Igual que la 3.
6. **Purga de instancia** frente a una publicación, si se mantiene la 17.
7. **Radio** frente al borrado.
8. **`test_migration_0093`:** el `DEFAULT`, los GRANT y un doble `upgrade`, más las baterías de migración de
   `server.md`.
