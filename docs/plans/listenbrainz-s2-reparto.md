# S2 — Lectura por proveedor y combinación: reparto en piezas

Diseño de implementación de la pieza S2 de `listenbrainz-graph-provider.md` (§1.1-§1.3), hecho el 2026-12-12 sobre
el árbol en `f4f17ed4`. S2a (`graph_provider_access`) ya está hecho; el resto se reparte en S2.1-S2.9. Rutas relativas
a `MeloraServer/src/melora/` salvo `tests/…`.

## 0. Alcance que S2 añade a la lista del plan

Sitios que suman o comparan entre proveedores y que no figuraban:

- `personalization/daily.py:142` ordena `own + similar_artists` por `.score` (único lector de `.score`).
- `personalization/because.py:55-61` (`candidate_artist_keys`) ordena por `match` con un suelo único; `choose_seed`
  (`:47`) mira si `similar.get(k)` está vacío.
- `personalization/genre_mix.py` (`select_genre_tags`) suma `count·peso` por género: mezclaría el `weight` de Last.fm
  (0-100) con los votos de MB. Llamado desde `generation_snapshot_store.py:239` y `batch_plan.py:219,297`.
- `personalization/daily_groups.py:43-56`: afinidad `max(match_ab, match_ba, jaccard)` contra 0,25; con LB (mínimo
  ≈0,28) cualquier arista agruparía.
- Puertas `len(similar.get(k)) >= MIN_SIMILARS_TO_GROUP`: `artist_mix.py:49`, `radio_mix.py:99`,
  `daily_groups.py:85`, `generation_report.py:179`.
- `radio_graph_demand.py:35` ordena vecinos por `-match`.
- `generation_report.py:155-158` calcula `best_match` con `max` entre filas.
- El relleno por etiquetas lee por `lastfm/tag_cache_store.py:25` y `:29` (`tag_fill_plan.py:81,86`), no por el
  snapshot.
- Pisadas silenciosas en el store: `_read_similar` (`:371`) sobrescribe la misma `similar_key`;
  `_SELECT_ARTIST_NAMES` (`:82`) devolverá dos filas por artista; `_read_tag_tracks` (`:343`) se queda con el último
  nombre.

## 1. Forma de los datos

### 1.1 `personalization/provider_merge.py` (nuevo, puro)

```python
def provider_index(provider: str) -> int  # posición en GRAPH_PROVIDERS; desconocido -> ValueError
def merge_ranked(ranked: Sequence[Sequence[T]], *, key: Callable[[T], Hashable]) -> tuple[T, ...]
    # Turnos: [0] de cada lista en su orden, luego [1]…; un repetido cuenta en su primera aparición.
def merge_by_rank(by_provider: Mapping[str, Sequence[R]], *, rank: Callable[[R], int],
                  key: Callable[[R], Hashable]) -> tuple[R, ...]
    # Ordena por (rank, provider_index, posición original) y quita repetidos de `key` quedándose con el primero.
```

### 1.2 `personalization/scoring.py`

```python
MATCH_FLOORS: Mapping[str, float] = MappingProxyType({LASTFM: 0.25, LISTENBRAINZ: 0.5})
MATCH_FLOOR = MATCH_FLOORS[LASTFM]  # se conserva
SimilarGraph = Mapping[str, Mapping[str, float]]  # un proveedor, sin cambios

@dataclass(frozen=True, slots=True)
class ProviderSimilar:
    by_provider: Mapping[str, SimilarGraph]  # sólo legibles; ordenado por GRAPH_PROVIDERS; desconocido -> error
    def graphs(self) -> tuple[tuple[str, SimilarGraph], ...]
    def neighbours(self, artist_key: str, provider: str | None = None) -> frozenset[str]  # unión, sin puntuaciones
SimilarInput = SimilarGraph | ProviderSimilar
def provider_similar(similar: SimilarInput) -> ProviderSimilar  # dict plano = {LASTFM: similar}
def score_similar_by_provider(seeds, similar: SimilarInput, *, excluded=frozenset(),
        match_floors=MATCH_FLOORS) -> tuple[tuple[str, tuple[ScoredArtist, ...]], ...]
def rank_similar_artists(seeds, similar: SimilarInput, *, excluded=frozenset(),
        match_floors=MATCH_FLOORS) -> tuple[ScoredArtist, ...]  # merge_ranked de lo anterior, key=artist_key
def ranked_neighbours(similar: SimilarInput, artist_key: str, *,
        match_floors: Mapping[str, float] | None = None) -> tuple[str, ...]  # (-match, key) por proveedor, intercalado
```

`score_similar_artists` no cambia (un proveedor). Docstring: en una lista intercalada `ScoredArtist.score` **no es
comparable**. Proveedor sin suelo ⇒ `KeyError` (falla cerrado).

Los mix-modules reciben `similar: SimilarInput` y llaman a `provider_similar()` al entrar: las pruebas de unidad que
pasan dicts planos siguen verdes. No existe estructura «ya combinada» con `match`: lo combinado que viaja es la lista
intercalada (`rank_similar_artists`) y el conjunto de vecinos (`neighbours`, existencia).

### 1.3 Material ya combinado en el snapshot

- `TopTrack` (`deep_cuts.py:53`), `TagTrack` y `ArtistTag` (`tag_fill.py`) ganan `provider: str = LASTFM` como último
  campo con valor por defecto.
- `snapshot.top_tracks[artist] = merge_by_rank(…, key=title_key)`; `snapshot.tag_tracks[tag] = merge_by_rank(…,
  key=(artist_key, title_key))`.
- **El `rank` de cada proveedor se conserva, no se renumera.** Los consumidores ordenan por `(rank, title_key)`, así
  que sale por rondas. Las ventanas `<=10` y 11-50 pasan a ser por proveedor (hasta el doble de candidatas por
  artista; los topes por artista lo limitan). Renumerar rompería Deep Cuts.

### 1.4 Etiquetas

`snapshot.artist_tags` sigue siendo `dict[artist, tuple[ArtistTag, ...]]`, ordenado por (proveedor fijo, `weight`
desc, `tag_key`).
- `choose_fill_tags` (firma igual): elige por proveedor con `Σ count·peso`, luego `merge_ranked` key=`tag_key`, toma
  `count`.
- `select_genre_tags` (firma igual): algoritmo actual por proveedor, `merge_ranked` key=`genre_key`; un `genre_key`
  repetido une sus `tag_keys` (los del primero antes, sin repetir); al final la deduplicación por Jaccard de semillas
  sobre la lista intercalada. `GenreCandidate.score` no se lee fuera: documentarlo.

### 1.5 Usos estructurales

- Puertas `>= MIN_SIMILARS_TO_GROUP` (`select_artist_seeds`, `select_radio_seed`, `choose_seed`): vecinos de la
  **unión** legible, sin suelo.
- `group_seeds`: `grouping_provider(seeds, similar) -> str | None` = primer proveedor en orden fijo con al menos
  `DAILY_GROUP_MIN_SEEDS` semillas con `>= MIN_SIMILARS_TO_GROUP` vecinos en él; si no, el primero con alguna; si no,
  `None`. Afinidad y grupos sólo con ese grafo. `DAILY_GROUP_AFFINITIES = {lastfm: 0.25, listenbrainz: 0.5}` (LB
  inferido, sin medir). Con sólo Last.fm, idéntico a hoy.
- `select_daily`: por proveedor `sorted(own + similar_p, key=(-score, key))`, luego `merge_ranked(key=artist_key)`;
  sin proveedores, sólo `own`.
- `because`: `candidate_artist_keys = (seed_key, *ranked_neighbours(similar, seed_key, match_floors=MATCH_FLOORS))`;
  `choose_seed` usa `neighbours`.
- `radio_graph_demand`: `ranked_neighbours(similar, seed)` sin suelo.

### 1.6 `GenerationSnapshot`

```python
similar: ProviderSimilar  # mismo nombre de campo
top_tracks / artist_tags / tag_tracks  # mismo tipo, contenido combinado
readable: Mapping[str, tuple[str, ...]] = field(default_factory=lambda: {c: GRAPH_PROVIDERS for c in GRAPH_CAPABILITIES})
fetchable: Mapping[str, tuple[str, ...]] = field(default_factory=...)
contributing: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # capacidad -> proveedores con ≥1 fila
```

Valores por defecto sólo para las pruebas de unidad; producción los rellena siempre.

### 1.7 Grafo conocido (por capacidad)

- `seed_graph_known` (protege de borrado): alguna fila con `similar_status IS NOT NULL` y `provider =
  ANY(readable[similar_artists])`. Si nadie responde, sigue desconocido y no se borra.
- `radio_graph_known`: (`similar` conocido en algún legible **o** `fetchable[similar_artists]` vacío) **y**
  (`top_tracks` conocido en algún legible **o** `fetchable[artist_top_tracks]` vacío). Sin esto, con Last.fm sin Pro y
  LB sin token la radio `on_demand` no cerraría nunca.
- SQL: una fila por artista con `bool_or(provider = ANY(:rs) AND similar_status IS NOT NULL)` e ídem `top_tracks`;
  la regla de `fetchable` en Python: `known_radio_graph(rows, fetchable) -> frozenset[str]`.

### 1.8 De dónde sale `readable`

- `lastfm/gate_store.py`: extraer `async def read_gate_state(connection) -> GateState` (reutiliza `_SELECT_STATE`,
  `_state_of`); `PostgresGateStore.read_state` la usa.
- `PostgresGenerationSnapshotStore.__init__(self, engine, *, lastfm_key_configured: bool)`, keyword obligatorio sin
  valor por defecto.
- Función pura `graph_inputs(gate: GateState, *, lastfm_key_configured: bool) -> GraphProviderInputs` con
  `listenbrainz_token_configured=False` (lo sustituye S8d).
- Cableado con `load_lastfm_credentials() is not None` (memoizada, `platform/config.py:2233`) en
  `worker/generation_loop.py:63`, `worker/main.py:305,315,321,331`, `personalization/generation_report.py:130`.

### 1.9 SQL del store (`generation_snapshot_store.py:60-98`)

Parámetros `:readable` (el de la capacidad) y `:order` = `list(GRAPH_PROVIDERS)`. Con `readable[c]` vacío se devuelve
`{}` sin consultar. `contributing[c]` = proveedores con al menos una fila leída.
- `_SELECT_SIMILAR`: + `provider`, filtro `similar_artists`, a `ProviderSimilar`.
- `_SELECT_POOL_NAMES`: filtro `similar_artists`; `ORDER BY similar_key, array_position(CAST(:order AS text[]),
  provider), match DESC, artist_key`.
- `_SELECT_GRAPH_KNOWN` / `_SELECT_SIMILAR_KNOWN`: según 1.7.
- `_SELECT_TOP_TRACKS`: + `provider`, filtro `artist_top_tracks`, `merge_by_rank` por artista.
- `_SELECT_ARTIST_NAMES`: `DISTINCT ON (artist_key)`, filtro `artist_top_tracks`, orden por proveedor fijo.
- `_SELECT_ARTIST_TAGS`: + `provider`, filtro `artist_tags`, `ORDER BY artist_key, array_position(…), weight DESC,
  tag_key`.
- `_SELECT_TAG_TRACKS`: + `provider`, filtro `tag_tracks`, `merge_by_rank` por etiqueta; nombre del primero en orden
  fijo.
- **Caducidad: pieza S2.10, después de S5a.** Medido: hoy **ninguna** lectura del grafo filtra por caducidad; las
  columnas `*_next_due_at` de `graph_artist` sólo deciden cuándo **refrescar**, y lo vencido de Last.fm se sigue
  leyendo. O sea que «lo caducado no se lee, igual que hoy con Last.fm» del plan principal es inexacto en su segunda
  mitad. D-464.2 sí exige que lo caducado de LB no se lea, pero «caducado» para LB no tiene columna ni plazo hasta que
  S5a defina qué escribe el lector. S2.10 añade el filtro a las lecturas de S2.6 y S2.7 sólo para `listenbrainz`
  (Last.fm queda como hoy) y su caso de integración.

## 2. Piezas

Orden: S2.1 → S2.2a → S2.2b → S2.3 → S2.4 → S2.5a → S2.5b → S2.6 → S2.7 → S2.8 → S2.9; S2.10 tras S5a. **En
secuencia**, no en paralelo: todas corren la batería de unidad entera y una mutación a medias de una da rojas falsas a
otra. Cada una deja la batería verde.

- S2.2 se parte en **S2.2a** (Daily y Discovery) y **S2.2b** (Artist mix y radio, más las anotaciones).
- S2.5 se parte en **S2.5a** (`read_gate_state`, `graph_inputs`, constructor y campos del snapshot, con sus pruebas
  de unidad) y **S2.5b** (cableado de producción y las construcciones de integración: encontrarlas con
  `grep -rn "PostgresGenerationSnapshotStore(" src tests`, no fiarse de un recuento).
- S2.9 añade el caso (7): Last.fm sin Pro y **cero** filas LB (el estado real de la instancia del owner hasta S5) ⇒ un
  turno de generación no borra ni vacía los mixes ya publicados.

| Pieza | Ficheros | Pruebas y mutación |
|---|---|---|
| **S2.1** Primitivas puras | `provider_merge.py` (nuevo), `scoring.py` (1.1, 1.2) | `test_personalization_provider_merge.py` (nuevo) y casos en `test_personalization_scoring.py`: A=`{s:{a1:.30,a2:.26}}`, B=`{s:{b1:.95,a2:.90}}` ⇒ `(a1,b1,a2)` (sin empates: `_ordered` desempata por clave) (mutaciones «sumar» y «ordenar por score», rojas); suelos por proveedor (LB `.40` fuera, Last.fm `.30` dentro; mutación «un solo suelo»); repetido en su primera posición; `merge_by_rank` A`[t1@1,t2@2]` B`[t2@1,t3@2]` ⇒ `t1@1(A),t2@1(B),t3@2(B)`; dict plano = lastfm; desconocido ⇒ `ValueError`; `ranked_neighbours` |
| **S2.2** Mixes que puntúan | `daily.py:118-143`, `discovery.py:53-65,84-100`, `artist_mix.py:38-53,76-105`, `radio_mix.py:82-100,123-147`; anotación en `radio_on_demand.py:68`, `batch_plan.py:178,203,260`; `match_floor` → `match_floors` | dos proveedores en `test_personalization_daily.py`, `_discovery.py`, `test_artist_mix.py`, `test_radio_mix.py`; mutaciones: Discovery «sumar»; Daily «ordenar por score tras intercalar»; Artist mix 3+3 vecinos elegible (≥5), «sólo el primer proveedor» rojo |
| **S2.3** Usos estructurales | `daily_groups.py`, `because.py:38-79`, `radio_graph_demand.py:19-39` | arista LB 0,3 no agrupa (mutación «max entre proveedores con 0,25»); Last.fm con ≥2 elegibles agrupa con Last.fm; `candidate_artist_keys` intercala (mutación «ordenar por match global»); orden intercalado en `test_radio_graph_demand.py` |
| **S2.4** Etiquetas y material con proveedor | `deep_cuts.py:53`, `tag_fill.py`, `genre_mix.py:58-100` | LB `rock` 500 y Last.fm `pop` 100 ⇒ `(pop, rock)` (mutación «sumar»); misma `tag_key` en dos sale una vez; género en los dos una vez con unión de `tag_keys`; un proveedor ⇒ idéntico a hoy |
| **S2.5** `readable` cableado (inerte) | `gate_store.py` (`read_gate_state`), store (constructor, `graph_inputs`, campos), cableado 1.8; `lastfm_key_configured=True` en las 8 construcciones de integración (`test_generation_snapshot_store.py:65`, `test_generation_turn_e2e.py`, `test_genre_mix_integration.py` ×3, `test_personalization_generation_cli.py` ×2 con monkeypatch, `test_suggested_radio_integration.py`) | unidad de `graph_inputs` (Pro, parada, sin clave ⇒ sin Last.fm; LB siempre); mutación `lastfm_pro_required=False` a fuego |
| **S2.6** Lecturas del snapshot | `generation_snapshot_store.py` según 1.7 y 1.9; funciones puras `fold_similar`, `fold_top_tracks`, `fold_tag_tracks`, `known_radio_graph`, `contributing_of` | `known_radio_graph` con `fetchable[top]` vacío ⇒ conocido (mutación «exigir `top_tracks_status`»); `fold_similar` no pisa claves; nombres del primero en orden fijo |
| **S2.7** Relleno por etiquetas | `tag_cache_store.py:25,29` (`readable` keyword), `tag_fill_plan.py:81,86`, `tag_demand.py:53` con `readable=(LASTFM,)` explícito | fakes reciben el `readable` del snapshot (mutación «pasar `GRAPH_PROVIDERS`»); integración de `tag_cache_store` con una fila LB excluida |
| **S2.8** Informe | `generation_report.py:153-179`: `group_seeds` con `ProviderSimilar`; `best_match` → `similar_candidates` y `above_floor` por proveedor; `unassigned` con el proveedor del agrupado; campo `providers` y línea en el render (sólo recuentos y nombres de proveedor) | render y `above_floor`; mutación «`MATCH_FLOOR` para LB» |
| **S2.9** Integración (test-verifier) | `tests/integration/test_generation_snapshot_providers.py` | (1) `pro_required_since` + sólo filas lastfm ⇒ todo vacío, `seed_graph_known` vacío, `contributing` sin lastfm; una aserción por consulta; mutación «quitar `provider = ANY`» en cualquiera. (2) + filas LB ⇒ se leen. (3) `stop_reason` y sin clave ⇒ como 1. (4) dos legibles: repetido una vez en su primera posición; nombre del pool de lastfm aunque LB tenga más `match`; `title_key` y `(artist,title)` una vez; `artist_names` de lastfm. (5) radio `on_demand` con Last.fm sin Pro y LB sólo `similar_status` ⇒ conocida. (6) `plan_for` sobre snapshot sólo LB ⇒ Discovery con candidatos |

## 3. Riesgos

- `ScoredArtist.score` sigue existiendo en listas intercaladas: un sort futuro por `score` violaría la regla.
- La unión de vecinos LB (~100 por artista) vuelve elegibles para Artist mix y radio a casi todas las semillas con
  datos LB.
- `DAILY_GROUP_AFFINITIES[listenbrainz]` y la elección del proveedor de agrupado, sin medir.
- Una **parada** de Last.fm (`suspended`, que sólo se levanta a mano; `invalid_key` y `bad_signature`, que limpia el
  arranque) deja ilegible su grafo entero mientras dure, como pide §1.3 del plan. Ninguna es transitoria por sí sola,
  y `seed_graph_known` vacío impide borrar mixes durante la parada.
- Un género que sale en los dos proveedores une sus `tag_keys` pero conserva `seed_keys`, nombre y `score` del
  primero (S2.4, `dc20417e`); el Jaccard de semillas usa sólo las del primero. Revisable si se ven géneros duplicados
  con LB real.
- Deep Cuts de LB depende de que S4 recorte a N ≥ 11.
- Con Last.fm ilegible y LB sin token no hay material por artista hasta S8d (esperado).
- Las demandas del worker (`pool_demand`, `radio_demand`, duraciones) calcularán demanda Last.fm sobre vecinos LB; la
  puerta de Last.fm las bloquea igualmente.

**Auditoría de 0089/0090 (2026-12-12, PASS).** Sin vulnerabilidades. Lo anotado:
- La purga de Last.fm (`instance_purge.py:56-67`) borraría también filas LB: es S7, y debe cerrarse **antes** de que
  exista un escritor LB (S5b).
- Lecturas sin filtro en `artist_graph_store._SELECT_CACHED` y `tag_cache_store` (`_SELECT_CACHE_STATE`, más las de
  S2.7): S2.7 y S7.
- Decidido no tocar 0089: su downgrade suelta `external_id`/`similar_external_id` sin comprobar (datos públicos
  recuperables) y no bloquea las tablas entre la comprobación y los `ALTER` (sólo importa con un escritor LB vivo
  durante un downgrade, que se hace con el worker parado).

**Revisión de S2.1-S2.8: FAIL, arreglado.** ALTA 1 (sin grafo se borraban Daily 2..N y se vaciaba «Because») →
`6b766362`; ALTA 2 (LB «pedible» sin lector ⇒ radios `on_demand` colgadas) → `dde72940`
(`listenbrainz_reader_enabled=False` hasta que exista el lector); MEDIA 3 (semilla sin fila) → `dde72940`; bajas →
`d615cae5`.

**Re-revisión de los arreglos (`717871e5..d615cae5`): FAIL por M1, pendiente (S2-F4).** ALTA 1, ALTA 2, MEDIA 3 y
bajas, cerradas. Queda:
- **M1 (MEDIA):** `_renew_quick_picks` (`generation_turn.py:512-542`) no lleva la guarda `similar_graph_readable`;
  sin grafo, un Daily 1 regenerado sólo con lo conocido entra en `_renew_recommendations` y `save_quick_picks`
  (`recommendation_store.py:74-89`) borra el conjunto antes de insertar ⇒ Quick picks se reduce o desaparece.
- **Decisión del owner D-465:** sin grafo legible el **Daily 1 se congela** (no se regenera). S2-F4 = no regenerar
  Daily sin grafo + guarda en Quick picks (o en `_renew_recommendations` entera) + prueba de unidad gemela de la de
  Because.
- **BAJA (prueba vacua):** en `test_daily_slots_and_because_survive_a_full_turn_when_the_graph_cannot_be_read` la
  aserción de Because no discrimina (`_seed_user` sólo siembra `top_artist`, el Daily 1 no tiene candidatos y no se
  llega a `_renew_because`). S2-F4i (test-verifier): sembrar `top_track` del usuario para que haya Daily 1 con
  candidatos conocidos; con D-465 debe quedar **intacto**, y Quick picks y Because también.
- **BAJA (anotada):** con Last.fm sano pero ninguna fila de similares para ninguna semilla, antes se quitaban los Daily
  sobrantes y se renovaba Because; ahora se congelan. Aceptado por D-465.
- **Batería completa tras S2: sin medir** el 2026-12-12 (se paró al ~5 %). **Medida el 2026-12-19 tras S2-F4i
  (`70c61eb4`): 3467 passed, 1 skipped, en 2 h 04 min, sola sobre `melora_ci`.** S2 queda cerrado.

**S2-F4 (`5f84a596`): revisión PASS y auditoría PASS.** Sin grafo se suprimen las `OP_REGENERATION` de Daily y
`_renew_recommendations` sale sin tocar Quick picks ni Because; `OP_INITIAL` y `OP_APPEND` (sólo añade al final) siguen.
Sin bucle: la demanda llega a `none` y `defer_overdue_regenerations` aplaza 24 h. Anotado, no bloqueante: mientras
falte el grafo, cada 24 h hay hasta 6 turnos de resolución YTM para un Daily que no se publica (acotado; lo resuelto
queda en memoria) → candidato a mejoras: no promover la regeneración de Daily sin grafo.

**Auditoría de S2 (`d5b09067..d615cae5`): PASS.** Para la pieza que **active el lector de ListenBrainz** (S5):
- **H1, obligatorio revisarlo entonces.** `similar_graph_readable` es todo o nada («algún proveedor aportó alguna
  fila»). Con Last.fm ilegible y filas LB sólo de algunas semillas, el plan vería menos grupos y podría borrar Daily
  2..N o recalcular «Because» con un grafo parcial; y una fila LB con `similar_status` y sin vecinos marcaría la
  semilla como conocida y su Artist/Radio podría borrarse. Hoy no ocurre (no hay lector). Remedio: guarda por semilla
  o por cobertura.
- H2: `tag_demand.py` lee etiquetas de Last.fm con `readable=(LASTFM,)` sin mirar la puerta; sólo decide qué pedir y la
  petición sí pasa por la puerta. Revisable en S7.
- H3: los valores por defecto de `readable`/`fetchable` en `GenerationSnapshot` son «todos»; sólo los usan pruebas.

**Fuera de S2:** `generation_report.py:69-74` y `candidate_memory_store.durations` (S6); `generation_report.py:52-57`
(puerta de readiness); `tag_cache_store.py:33`, escrituras y `tag_demand.py` (S7); `artist_graph_store`,
`readiness_store`, `cache_usage_store`, `instance_purge`; caducidad LB.
