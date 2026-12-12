# Plan: ListenBrainz + MusicBrainz como proveedor del grafo de instancia, y mixes para todos (milestone A)

Estado: **propuesta del system-architect, 2026-12-12. Sin código.**

- Fuentes, que aquí no se reabren:
  - ADR-0002, «Enmienda 2026-12-12», sobre todo **E.11**, que manda sobre las [PROPUESTA] de E.3-E.6;
  - D-462 y D-463;
  - `docs/research/listenbrainz-endpoints-medidos.md`.
- Fuera de alcance: el milestone (B), la vinculación por usuario.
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
| **La clave de Last.fm no se configura en Administración ni se guarda cifrada**: son variables de entorno, y `routes/admin_providers.py` sólo tiene un `GET`. Existe `platform/field_encryption.py` con keyring; quién lo usa hoy **no está medido**. | `platform/config.py:2210-2268` |
| El bucle MB canal→MBID se espacia en su propio bucle (1 s). El adaptador tiene un tope de cuerpo de 1 MiB y respeta `Retry-After`. | `worker/musicbrainz_resolution.py:48,328-336`, `providers/musicbrainz.py:45-48` |
| `artist_provider_ref`: PK `(provider, external_id)`. En `melora` hay 82 de 116 artistas con MBID. | `0030:57-81`, D-462 |
| Cliente: `ProviderReport.fromJson` devuelve `null` con un `id` desconocido; qué hace con ese `null` quien lo llama **no está medido**. `RecommendationsScreen` sólo conoce Last.fm. Textos «Link Last.fm…» en `app_strings.dart:530,549` y `spanish.dart:294`. | `admin_providers_repository.dart:72-75` |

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

**Regla de lectura (E.11, E.3.4, Q2):** toda lectura del motor lleva `provider = ANY(:working)`. Lo de un proveedor que
no funciona ni se lee ni se borra.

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
- **Duración** (no es una puntuación): la del proveedor que aportó el candidato y, si falta, la de otro proveedor que
  funcione.
- **Cobertura de readiness:** se cuenta en **cualquier** proveedor que funcione (existe o no existe), sin sumar pesos.
- `generation_report` registra qué proveedores aportaron.

### 1.3 Proveedor «funcionando», por capacidad (función pura `working_graph_providers`)

| proveedor | capacidad | funciona si |
|---|---|---|
| `lastfm` | todas | clave configurada **y** `pro_required_since IS NULL` **y** sin parada |
| `listenbrainz` | similares (Labs), etiquetas (MB), material por etiqueta | sin fallo sostenido en `listenbrainz_instance_state` |
| `listenbrainz` | material por artista | **token configurado** (E.11) y sin fallo sostenido |

[PROPUESTA, Q3] La salud de LB sólo decide **qué se pide**; lo ya guardado de LB se lee hasta que caduque.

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
  jitter, sin `lastfm_link`.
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

- `candidate_memory_store.durations()` lee `graph_track_duration` con la regla de 1.2.
- En LB la duración viene de `top-recordings` y de `metadata/recording`. Si falta, el lector pide MB
  `recording/<mbid>`.
- `NULL` es «el proveedor no la tiene»; sin fila es «sin consultar». Igual que hoy.

### 1.7 Token de instancia (D-463.1; ver Q1)

D-463.1 parte de que la clave de Last.fm se configura en Administración y cifrada. **No es así** (§0): es una variable
de entorno. El plan sigue lo decidido —**configurado por el admin y cifrado** (ADR-0002 §5.5)— y deja la variable de
entorno como simplificación que el owner puede elegir (Q1).

- **Almacén:** tabla `instance_provider_secret`, migración 0092.
  - Columnas: `provider` PK, `ciphertext`, `updated_at`, `updated_by`.
  - Se cifra con `field_encryption` y el keyring.
  - En las copias va **cifrado**. Al restaurar sigue valiendo si el keyring viaja (ADR-0052). La enmienda lo fija.
- **API:**
  - `PUT /api/v1/admin/providers/listenbrainz/token`: sólo entrada, nunca se devuelve. Responde
    `{configured: true}`.
  - `DELETE` para quitarlo.
  - Permiso de Administración (el mismo que gestiona proveedores, o uno nuevo, según la enmienda).
  - Limitador, y fila de auditoría **sin** el valor.
- **El worker** lo lee descifrado al empezar cada turno, sin caché en memoria más allá del turno.
- **Test:** Labs con un MBID fijo y, con token, `top-recordings` con `count` mínimo.
  - Resultado: `ok`, o `failed` con `labs_unavailable`, `token_rejected` o `rate_limited`.
  - Mismo permiso y limitador que el Test de Last.fm.

### 1.8 API de usuario y cliente

- `GET /admin/providers` gana la fila `listenbrainz` (aditivo).
- **[PROPUESTA]** `GET /api/v1/me/recommendation-providers`, para todos los usuarios: `[{id, state:
  active|paused|unavailable, capabilities[]}]`, sin secretos ni salud detallada.
- **Perfil → Recommendations** lista Last.fm (si está configurado) y ListenBrainz (si está activo).
  - La pantalla ListenBrainz es informativa («servicio del servidor, sin cuenta»).
  - Lleva la atribución «Datos de ListenBrainz y MusicBrainz (MetaBrainz Foundation); etiquetas CC BY-NC-SA 3.0» (versión según `recommendation-providers-terms.md` §1.1; confirmarla en C2), con
    enlaces.
- **Home y radio:** se sustituyen los textos que exigen vincular Last.fm. «Connect Last.fm» pasa a ser una opción. El
  vacío sin historial, Q5, mirando antes cómo lo hace Spotify.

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
- **Servidor:** P0 → PA → S1a → S1i → S1b → S2 → S6 → S6i → S7 → S4 → S5a → S5b → S5c → S5i → S3a → S3b → S3i → S8c →
  S8ci → S8a → S8b → S8i.
- **Cliente:** C1 → C2 → C3. C1 empieza tras S8c/S8a y puede solaparse con S8i.
- **Cierre.**

| Pieza | Agente, base | Ficheros | Pruebas | Mutación (debe verse en rojo) | Aceptación |
|---|---|---|---|---|---|
| **P0** Medición | orquestador + owner (token) | `listenbrainz-endpoints-medidos.md` | — | — | Medidos el límite de `top-recordings` y el tamaño del cuerpo; el reparto de `score` de Labs (suelo LB); la forma de MB `artist?inc=tags+genres`; el lote máximo de `metadata/recording` |
| **PA** Enmiendas de ADR | system-architect | ADR-0002 E.12 (§1); ADR-0014: 61, 262, 270, 304, 384, 405, 419, 426, 457; ADR-0035:35; ADR-0038:63; ADR-0009: 202-203, 215; ADR-0003: 75, 202; ADR-0012:401; seguridad del secreto de instancia (§1.7); leer las coincidencias pendientes de E.9 | — | — | Cada línea de E.9 con su enmienda o con «sin cambio» razonado |
| **S1a** 0089 columna y claves | server-engineer, `melora_ci` | `0089_graph_provider.py`; `ON CONFLICT (provider, …)` y `provider='lastfm'` en las escrituras de `artist_graph_store`, `tag_cache_store`, `track_duration_store` y `loved_duration_demand` | unidad + arquitectura (tuplas literales) | `ON CONFLICT` sin `provider` | `upgrade` dos veces sin error; batería completa verde |
| **S1i** Integración 0089 | test-verifier, `melora_ci` | `test_migration_0089.py` | datos con `lastfm`, grants, doble `upgrade`, `downgrade` aborta con filas LB, dos proveedores con la misma clave conviven | quitar `provider` de la PK | batería completa |
| **S1b** 0090 renombrado | server-engineer, `melora_ci` | `0090_graph_rename.py`; las ~65 apariciones de `src` fuera de migraciones; las 111 de `tests` **salvo** las que verifican el esquema en la revisión 0046/0049 (comprobarlo antes de tocar) | `test_migration_0090.py`; clasificación de copias con los nombres nuevos | dejar un nombre viejo en `src` | batería completa verde; grep sin `lastfm_(similar_artist\|artist_cache\|…)` fuera de migraciones y de sus pruebas |
| **S2** Lectura por proveedor y combinación | server-engineer, `melora_b_ci` | `scoring.py`, `generation_snapshot_store.py`, `tag_fill.py`, `generation_report.py`, `working_graph_providers` | intercalado determinista; un repetido cuenta una vez; **un `match` alto en A no adelanta a nadie en B**; Last.fm en `pro_required` no se lee | sumar puntuaciones entre proveedores | unidad verde con la mutación vista |
| **S6** Duraciones | server-engineer, `melora_c_ci` | `candidate_memory_store.py`, `candidate_memory.py` | unidad de la regla de 1.6 | ignorar el proveedor del candidato | unidad verde |
| **S6i** | test-verifier, `melora_c_ci` | prueba del store | duración del proveedor propio, otra de respaldo, y ninguna de un proveedor que no funciona | leer todos los proveedores | — |
| **S7** Purga por proveedor | server-engineer, `melora_ci` | `instance_purge.py` (`WHERE provider='lastfm'`, texto de la explicación), `cache_usage_store.py`, `readiness_store` (cobertura por proveedores que funcionan) y su ampliación en `test_lastfm_purge_data.py` (la integración ya existe y la pieza es pequeña) | la purga deja intactas las filas LB | quitar el `WHERE` | integración del fichero verde |
| **S4** Adaptador y limitador | server-engineer | `providers/listenbrainz.py`, `platform/service_pacer.py`, `musicbrainz_resolution.py` | cuerpos de ejemplo de la investigación: `score` normalizado ≤ 1, `Retry-After`, sin token ⇒ ninguna llamada a `top-recordings`, el token no sale en `repr` ni en el log | no dividir por el máximo: la prueba afirma el **valor** | unidad verde |
| **S5a** Estado LB | server-engineer, `melora_ci` | `0091_listenbrainz_state.py` (`listenbrainz_instance_state`, grants del worker, `DATA_IN_DUMP`), su store | unidad | saltarse el CHECK de capacidad | batería completa |
| **S5b** MBID y demanda | server-engineer, `melora_b_ci` | `listenbrainz/mbid_map.py` (1.4), y la demanda en `readiness_store` y el turno de generación (1.5) | homónimo ⇒ `None`; vecino con MBID aprendido; demanda sin `user_id` | elegir el primer MBID de un homónimo | unidad verde |
| **S5c** Lector | server-engineer, `melora_b_ci` | `worker/listenbrainz_reader.py`, registro en `worker/main.py`; si no cabe, se parte en S5c-1 (artista) y S5c-2 (etiqueta) | dobles del adaptador | escribir con `provider='lastfm'` | unidad verde |
| **S5i** | test-verifier, `melora_ci` | `test_listenbrainz_reader*.py` | semilla con MBID ⇒ filas LB; sin MBID u homónimo ⇒ nada; sin token ⇒ similares sí, material no; Last.fm en `pro_required` + LB ⇒ mix | quitar la normalización del `score` | — |
| **S3a** Readiness y semillas | server-engineer, `melora_c_ci` | `readiness_store.py` (fuera `:154`; semillas de `listen`), `readiness_policy.py`, `profile.py` | sin vínculo y con escuchas ⇒ evalúa; historial apagado ⇒ no lee `listen` | `can_expand=False` en lo local | unidad verde |
| **S3b** Las seis puertas | server-engineer, `melora_c_ci` | los seis sitios de E.8 y el reclamo/bootstrap de `generation_state_store` (1.9) | unidad de las consultas | restaurar una puerta | unidad verde |
| **S3i** | test-verifier, `melora_ci` | integración | sin Last.fm y con escuchas ⇒ `ready`, mix, radio y recomendaciones; usuario borrado durante la publicación ⇒ no publica; desvincular ⇒ no borra mixes | volver a poner la puerta del evaluador | — |
| **S8c** Secreto de instancia | server-engineer, `melora_ci` | `0092_instance_provider_secret.py`, su store con `field_encryption`, `PUT`/`DELETE` y auditoría | el valor nunca sale en respuesta, log ni auditoría; sin permiso ⇒ 403 | devolver el token en la respuesta | batería completa |
| **S8ci** | test-verifier, `melora_ci` | integración | guardar ⇒ cifrado en la base; borrar ⇒ capacidad no disponible; restaurar con keyring | guardarlo en claro | — |
| **S8a** Proveedores y Test | server-engineer, `melora_d_ci` | `provider_status_reader.py`, `admin_providers.py`, `provider_probes.py`, `admin_provider_test.py` | formas JSON; `reason` del Test | `ok` con 401 | unidad verde |
| **S8b** API de usuario | server-engineer, `melora_d_ci` | `/me/recommendation-providers`, `link_service.py` (`reason_code` derivado) | formas aditivas | exponer salud detallada | unidad verde |
| **S8i** | test-verifier, `melora_ci` | integración de S8a y S8b con un doble HTTP | `ok`, `token_rejected`, `labs_unavailable`; vista de usuario y de admin | — | — |
| **C1** Administración | flutter-client-engineer | repositorio, fila ListenBrainz, formulario del token (sólo entrada, oculto, sin rellenar), Test; **antes, medir el `null` de §0** | parser con la forma real; widget del formulario | mostrar el token tras guardar | móvil y escritorio |
| **C2** Recommendations | flutter-client-engineer | lista para N proveedores desde `/me/recommendation-providers`; pantalla ListenBrainz con atribución; `ui-feedback-guide.md` §3 | parser + widget | ocultar LB cuando está activo | móvil y escritorio |
| **C3** Home y radio | flutter-client-engineer | `home_screen.dart`, `desktop_home_screen.dart`, la radio y sus cadenas | widget: sin Last.fm y con mixes, no sale «Vincula Last.fm» | volver a exigir `linked` | — |

**Cierre:**
- `code-reviewer` y `security-auditor` sobre el diff comitado.
- Re-cierre de lo que se arregle después.
- Paquete de prueba.
- Registro en MetaBrainz antes de publicar (D-462.4).
- Ficha D-NNN.

**Si Q1 = variable de entorno:** caen S8c, S8ci y el formulario de C1. S8a lee `MELORA_LISTENBRAINZ_TOKEN` como
`load_lastfm_*`.

---

## 3. Riesgos

- **R1.** El renombrado (S1b) es un diff grande. Va en pieza propia, después de que S1a deje la batería verde.
- **R2.** Labs no tiene garantía: si cae, «similares» queda no disponible, sin relleno.
- **R3.** El primer llenado es lento: unas 2 peticiones LB y 1 MB por artista, así que 25 semillas con 20 vecinos son
  unos 8-10 min. Se ve en Proveedores.
- **R4.** El limitador es por proceso: con dos workers, el ritmo se duplicaría.
- **R5.** Las semillas sin MBID (34/116) y los homónimos no aportan nada de LB.
- **R6.** `top-recordings` puede pasar del tope de 1 MiB (P0).
- **R7.** Intercalar los rangos de dos proveedores puede sonar distinto a lo de antes. Lo valida el owner en el
  paquete.
- **R8.** La demanda desde el evaluador es un supuesto razonado sobre §0. Si al implementar S5b aparece otra
  dependencia circular, se para y se vuelve al arquitecto.
- **R9.** Un secreto nuevo en la base (S8c) es superficie nueva. La auditoría de seguridad es obligatoria.

## 4. Preguntas para el owner

- **Q1 — el token.** La clave de Last.fm **no** se configura en Administración ni está cifrada: es una variable de
  entorno. El plan sigue D-463.1 (formulario en Administración y cifrado, S8c/S8ci/C1). La alternativa es una variable
  de entorno, igual que Last.fm: tres piezas menos y ningún secreto en la base, pero hay que editar el compose en
  ZimaOS. **Recomiendo la variable de entorno por simplicidad**, y mantengo lo decidido si no lo cambia. Bloquea S8c,
  S8a y C1.
- **Q2 — sin Pro, ¿tampoco se leen el material, las etiquetas ni las duraciones guardadas de Last.fm, además de las
  aristas?** Recomiendo **sí**: nada de un proveedor que no funciona. Bloquea S2 y S6.
- **Q3 — LB caído con datos guardados.** Recomiendo **usarlos hasta que caduquen**: E.3.4 venía de los términos de
  Last.fm. Bloquea S2.
- **Q4 — atribución.** Recomiendo ponerla en la pantalla ListenBrainz **y** al pie de los mixes de género, que
  muestran etiquetas CC BY-NC-SA. Bloquea C2.
- **Q5 — sin historial (o con el historial apagado) y sin Last.fm.** Recomiendo un vacío explicado en Home, tras mirar
  cómo lo hace Spotify. Bloquea C3.
