# ADR-0014: Personalización, perfil musical y generación de mixes

- Status: Accepted
- Date: 2026-09-12
- **Revisión 2026-12-12 (D-462/D-463/D-464, ADR-0002 E.11-E.12):** mixes, radio y recomendaciones sin Last.fm vinculado; D-14 deja de condicionar este ADR. Ver «Enmienda 2026-12-12» al final.
- **Revisión 2026-11-05 (ADR-0038, D-323):** §7.3 (solape entre mixes, hasta 5 pistas entre familias) y §11 (idempotencia de «Save as playlist»), enmendados por M23c.
- **Revisión 2026-10-31 (ADR-0035, D-303, mediciones-m23):** Radio por artista, género por etiquetas de artista, `mbid` fuera, `match` 0..1, sin suelo de reproducibles, 1-6 Daily, evaluación en el barrido inicial, prerrequisito de una señal de Last.fm y `max` en lugar de suma. Cierra los abiertos 2, 3, 5 y 8; el 4 queda con M23a P1.
- **Revisión 2026-09-16 (D-88, D-94):** invalidación de mixes y perfil al reaplicar una desvinculación, readiness a `insufficient` y prohibición de regenerar durante la reconciliación.
- **Revisión 2026-09-15 (umbrales, D-64 y D-84.13):** corregido el etiquetado de los umbrales de caché de Last.fm, que figuraban como "objetivo 40 MB / techo duro 50 MB". Los valores vinculantes son **40 MB de aviso**, **50 MB de objetivo interno** y **100 MB de techo externo** del ToS, que nunca se alcanza; coinciden con ADR-0012 §8.
- **Revisión 2026-09-15 (Architecture Gate, punto 6 · D-84 — limitar el fan-out antes de resolver contra YouTube Music).** §3.3 se amplía con un **tope global por instancia** de resoluciones de fondo contra YouTube Music, su reparto por clases y por usuario (el mismo esquema de D-67), la regeneración de varios mixes por usuario, el escalonado al cruzar a `ready`, el consumo de la importación de loved tracks, la contrapresión y la confirmación de las invariantes D-13 y D-83 (§3.3.1–§3.3.7). En consecuencia se ajustan §4.3, §4.4, §8.1, §10, §12, *Consequences* y *Validation*. Además se alinea el vocabulario de estados con la revisión vigente de ADR-0009 §8 (`insufficient`·`warming`·`ready`, con `not_linked` como `reason_code`) y se actualizan los conflictos 2, 4 y 5, que habían quedado desfasados.
- **Hueco arquitectónico.** La personalización era la única capacidad de producto con módulo asignado (ADR-0003 §2, módulo 8 *Personalization*) y puerto asignado (ADR-0002 §2.4, `RecommendationProvider`) pero **sin ADR propio**. Este documento lo cierra.
- Decisiones vinculantes que lo condicionan: **D-03** (estado privado por usuario), **D-09** (una pista no disponible solo se descarga cuando el usuario lo pide), **D-13** (mixes: privados, autogenerados, de solo lectura, regenerados, "Guardar como playlist"; **generar un mix nunca descarga**), **D-14** (recomendaciones y mixes **exigen** proveedor externo vinculado; las señales locales solo enriquecen; enmendado 2026-12-12, ver final), **D-15** y **D-66** (vinculación/desvinculación y purga reactivas), **D-33** (matching con bandas y "Needs your pick"), **D-38/D-41** (una pista puede tener metadatos y artwork sin audio), **D-44** (loved tracks), **D-46** (nada social), **D-47** (novedades siempre personales), **D-49** ("Personalization warming up", prohibido fabricar mixes de relleno, métrica configurable), **D-50** (atribución de Last.fm), **D-56/D-57** (equidad entre usuarios como patrón del sistema), **D-64** (presupuesto de caché de Last.fm: **50 MB por instancia**), **D-67** (presupuesto centralizado de API de Last.fm: **20 % interactivo / 80 % de fondo repartido con equidad**), **D-74** (`personalizationReadiness` como métrica compuesta de cobertura, sin números mágicos; umbrales concretos en **este** ADR), **D-81** (alcance mínimo de este ADR), **D-83** (proyección por usuario del estado de descarga: `DOWNLOADING` ajeno se enmascara), **D-84** (limitar el fan-out de resoluciones antes de resolver contra YouTube Music; ver conflicto 4).
- Depende de: **ADR-0001** (identidad canónica, escalera de resolución, bandas), **ADR-0002** (`RecommendationProvider` orientado a señales), **ADR-0003** (módulo Personalization y su frontera 6: *no puede crear jobs de adquisición*), **ADR-0004** (PostgreSQL, cachés, layout), **ADR-0005** (scheduler dentro de `melora-worker`, equidad por usuario, proyección por pista §16.1), **ADR-0009** (SSE: `personalization.status_changed`, `personalization.invalidated`), **ADR-0012** (loved tracks §5, API Budget Manager §7).
- Especificaciones normativas de referencia: **`docs/specifications/integrations/lastfm.md`** (§6 señales, §7 límites, §11.2 caché, §11.3 presupuesto de API, §11.5 borrado) y **`docs/specifications/matching-baseline.md`** (coste y comportamiento del matching).
- Cierra el residuo 4 de ADR-0009 ("la métrica concreta y su valor de arranque los decide el ADR de personalización").

---

## Context

### El hecho que define el problema

**Last.fm no tiene endpoint de recomendaciones.** `user.getRecommendedArtists` devolvió HTTP 404 el 2026-09-12 y no aparece en el índice oficial de métodos (`lastfm.md` §6.1). Last.fm aporta **señales de gusto y un grafo global de similitud**; **todo el motor de mixes es de Melora**. Vincular Last.fm no "trae recomendaciones": habilita las materias primas.

Esto no contradice D-13 —que ya describe un `Recommendation Engine` propio— pero convierte la personalización en el único módulo de Melora que debe **construir** su resultado en vez de traducirlo, y lo hace bajo tres restricciones simultáneas que son más duras que el propio algoritmo:

1. **Presupuesto de caché (D-64): 50 MB por instancia** para *cualquier* dato devuelto por la API de Last.fm. La definición contractual de "Last.fm Data" es amplísima (ToS 4.3.4, `lastfm.md` §11.2.A/B). El grafo de similares es lo que más crece y es, según R11, el techo real de escalado.
2. **Presupuesto de API (D-67): centralizado por instancia**, con **20 % reservado a lo interactivo** y **80 % de fondo repartido con equidad** entre usuarios. El error 29 de Last.fm es **por IP**, así que todos los usuarios de la instancia comparten el límite (`lastfm.md` §11.3.A). La generación de mixes es tráfico de clase P4: vive entero dentro del 80 % y compite con scrobbles y sincronización de loved.
3. **Matching contra YouTube Music (D-33, R5).** Last.fm devuelve **nombres, no identificadores reproducibles**. Cada candidato externo que no exista ya en el catálogo exige una resolución completa (ADR-0001 §5), que con la fusión de etapas A+B cuesta ~2 llamadas a YouTube Music y puede terminar en banda Media/Baja. Un mix de 25 pistas resueltas desde cero son ~50 búsquedas en un proveedor frágil.

D-74 añade la restricción de producto: **prohibido el número mágico** ("20 scrobbles = listo"). El motor debe producir `personalizationReadiness ∈ {insufficient, warming, ready}` a partir de una **cobertura compuesta de señales**, y no generar nada mientras sea `insufficient`. D-49 prohíbe además fabricar mixes de relleno para que la interfaz no se vea vacía.

### La tensión central

Un mix de calidad quiere muchos candidatos, muchos similares y mucha exploración. Los tres presupuestos quieren lo contrario. **La decisión de diseño dominante de este ADR no es el algoritmo de ranking: es que la generación sea barata, cacheable, diferible y sesgada hacia lo que ya está resuelto.**

---

## Options considered

1. **Generación bajo demanda, al abrir Home.** Rechazada. Viola la recomendación oficial de Last.fm de no golpear la API en la carga de pantalla (`lastfm.md` §11.3.H), convierte cada apertura de la app en N llamadas a Last.fm más M búsquedas en YouTube Music, hace la latencia de Home dependiente de dos redes externas y garantiza el error 29 con pocos usuarios activos.
2. **Cron nocturno que regenera todos los mixes de todos los usuarios.** Rechazada explícitamente por `lastfm.md` §11.3.E: *thundering herd* → 29 garantizado. Además concentra todo el coste de matching en una ventana.
3. **Pedir a Last.fm el mix ya hecho.** **Imposible**: no existe el endpoint (§6.1).
4. **Filtrado colaborativo con la actividad agregada de los usuarios de la instancia.** Rechazada por privacidad, no por coste: convertiría la actividad de unos usuarios en señal para otros, que es exactamente lo que D-46 y D-47 prohíben. Es una tentación real y se prohíbe de forma explícita en §9.
5. **Un único umbral numérico de "señales suficientes"** (p. ej. scrobbles ≥ N). Rechazada por D-74, y con razón técnica propia: un usuario con 10 000 scrobbles de un solo artista no es personalizable, y uno con 40 loved tracks variados sí. El volumen no es la señal; la **cobertura** lo es.
6. **Elegida: motor propio, *cache-first*, planificado por obsolescencia con cursor y equidad, con readiness compuesta de seis dimensiones, generación sesgada hacia identidades ya resueltas y publicación atómica que nunca degrada un mix existente.**

---

## Decision

### 1. Reparto de responsabilidades

| Pieza | Dónde vive | Qué hace | Qué NUNCA hace |
|---|---|---|---|
| `RecommendationProvider` | puerto de dominio (ADR-0002 §2.4) | devuelve **señales** normalizadas con metadatos de frescura | decidir qué va en un mix |
| Adaptador `LastFmRecommendationProvider` | `integrations/lastfm/` | traduce, normaliza, cachea, **contabiliza bytes y aplica el presupuesto de API**; única puerta de salida a `ws.audioscrobbler.com` | exponer tipos, campos crudos o errores de Last.fm al dominio |
| Motor de personalización | módulo **Personalization** (ADR-0003 §2, #8) | perfil, readiness, candidatos, ranking, diversidad, dedup, estrategias, regeneración, "Guardar como playlist" | **crear jobs de adquisición** (frontera 6 de ADR-0003) |
| Resolución | módulo **Resolution & Matching** (ADR-0001) | convierte `(artista, título)` en `track_id` o no lo convierte | descargar nada |
| Copia editable | módulo **Library** | la playlist resultante de "Guardar como playlist" | mantener vínculo vivo con el mix |

**Confirmación de ADR-0002 §2.4, con una única precisión.** El puerto sigue siendo de señales (`getTopArtists`, `getLovedTracks`, `getSimilarArtists`, `getSimilarTracks`, `getTags`, `getRecentScrobbles`) y sigue devolviendo `NotLinked` cuando no hay cuenta. Se precisa la **forma** de cada operación, porque la generación *cache-first* lo exige:

```
SignalRequest  { allow_network: bool, deadline, max_calls }
SignalResult   { data, as_of, completeness: full|partial|cache_only, from_cache: bool }
```

El motor puede invocar el puerto con `allow_network = false` y obtener una respuesta útil. Esto no es una optimización: es lo que permite que una generación se ejecute **sin consumir presupuesto** cuando la caché está caliente, y lo que permite reportar honestamente `last_generated_at` y "Recomendaciones actualizándose" en lugar de un vacío (`lastfm.md` §11.3.F).

### 2. Ingestión y normalización de señales

**Qué se ingiere y a qué se reduce.** Ninguna respuesta cruda de Last.fm se persiste (`lastfm.md` §11.2.D.3). Cada señal se proyecta en el acto al modelo mínimo que alguna estrategia usa de verdad:

| Señal | Método Last.fm | Proyección persistida | Descartado en el parser |
|---|---|---|---|
| Artistas top | `user.getTopArtists`, `period ∈ {1month, overall}` (**solo 2 de los 6**) | `(artist_key, playcount, rank, period)`, top 200 | imágenes, url, bio, mbid si no se usa |
| Pistas top | `user.getTopTracks`, mismos periodos | `(track_key, playcount)`, top 200 | resto |
| Loved tracks | `user.getLovedTracks` | `(artist_key, title_key, uts)` — **conjunto completo**, exigido por D-44 para detectar *unloves* | todo lo demás |
| Historial | `user.getRecentTracks` | **NO se persiste.** Se consume en streaming y se reduce a agregados (frecuencia y recencia por artista y por pista) | el crudo, íntegro |
| Similares y tags por artista | `artist.getSimilar`, `artist.getTopTags` | `(artist_key, similar_key, match)` top 20 y `(artist_key, tag_key, weight)` top 10, con `weight` = `count` medido — **caché compartida de instancia** | imágenes, url, listeners |
| Top del artista | `artist.getTopTracks` | `(artist_key, title_key, rank)` top 20 | playcount global, listeners |
| Exploración por tag | `tag.getTopTracks` | `(tag_key, artist_key, title_key)` top 50, **TTL corto** | resto |

**Normalización: el mismo normalizador que la identidad, sin excepción.** Las claves se derivan con el normalizador de **ADR-0001 §4** y su `normalizer_version`. Motivo, que es de corrección y no de estilo: si Personalization normalizara por su cuenta, un `artist_key` de Last.fm dejaría de casar con el `artist_key` del catálogo y cada candidato saldría a la red aunque ya estuviera resuelto. Consecuencias obligatorias:

- `artist_key = normalize_artist(name)`, `track_key = (artist_key, normalize_title(title))`.
- Toda entrada de caché lleva su `normalizer_version`. Un cambio de normalizador **invalida las claves**, no las hace coincidir mal en silencio.
- Se usa `autocorrect=1` en las llamadas de Last.fm y se persiste el nombre **corregido**, nunca el escrito por el usuario (R6 de `lastfm.md`: `track.love`/`unlove` se direccionan por nombre).
- Los agregados de historial se calculan sobre la clave normalizada, de modo que el historial local de Melora y los scrobbles de Last.fm suman sobre el mismo eje en lugar de duplicarse.

**Señales locales (D-14, complementarias y nunca suficientes).** Likes, historial de reproducción propio, álbumes guardados, artistas seguidos y saltos/completados de la cola. Entran al perfil **solo si hay proveedor vinculado**, y siempre como *peso adicional* sobre un `artist_key`/`track_key` ya existente o como semilla nueva; jamás como sustituto del grafo de similitud, que es lo único que Melora no puede calcular por sí mismo. Los datos locales **no son Last.fm Data** y no consumen el presupuesto de D-64. (enmendado 2026-12-12, ver final)

### 3. Dónde vive el perfil musical: qué se persiste y qué se recalcula

Cuatro almacenes con ciclo de vida, clase de privacidad y contabilidad de presupuesto **distintos**. Separarlos no es orden: es lo que permite desvincular a un usuario sin destruir la caché de la instancia (`lastfm.md` §11.5.C.1) y lo que mantiene los mixes fuera del cap de 50 MB.

| # | Almacén | Dueño | Privacidad | ¿Last.fm Data? | Vida |
|---|---|---|---|---|---|
| 1 | `personalization_profile` — proyección de señales por usuario (§2) | Personalization | **privado por usuario** (D-03) | **Sí**, los campos copiados de Last.fm | TTL de refresco; **purga total** al desvincular |
| 2 | `similar_graph_cache` — similares y tags por artista | `integrations/lastfm` | **no personal**, compartida en la instancia | **Sí** | TTL + LRU; **sobrevive** al desvincular de un usuario |
| 3 | `personalization_readiness` — cobertura, dimensiones, estado, historia corta | Personalization | privado por usuario | **No** (derivado de Melora) | mientras haya vinculación |
| 4 | `mix` / `mix_item` — resultado publicado | Personalization | privado por usuario | **No**, ver regla ↓ | hasta regeneración o desvinculación |

**Regla que mantiene los mixes fuera del presupuesto de D-64:** `mix_item` referencia **`track_id` de Melora**, nunca la cadena devuelta por Last.fm. Un mix publicado es, por construcción, dato de Melora. La única excepción son los **candidatos diferidos** (descriptores `(artist_key, title_key)` aún no resueltos, §6.4): sí son Last.fm Data, sí cuentan, y por eso están acotados a `deferred_candidates_max` = **200 por usuario**.

**Qué se recalcula siempre, en memoria, y nunca se persiste:** el ranking, las restricciones de diversidad, la deduplicación y la selección final. Son deterministas dados el perfil y la caché, son baratos y persistirlos solo añadiría una segunda verdad que se desincronizaría. **Se persiste el resultado, no el cálculo.**

**Qué no se persiste jamás** (§11.2.D.4 de `lastfm.md`): imágenes, bios, wikis, `url` redundantes y el historial crudo de `user.getRecentTracks`. Las imágenes de Last.fm tampoco se usan, ni por URL (ToS 5.1.8) (enmienda ADR-0034 / D-294.8, 2026-10-30).

#### 3.1 Reparto concreto de los 50 MB (D-64)

El adaptador contabiliza **bytes serializados reales, no estimados**, etiquetados por categoría y por `user_id`, y aplica dos umbrales: **aviso 40 MB** (purga LRU) y **tope interno duro de 50 MB** (limpieza, desalojo y rechazo del crecimiento de la caché; el techo externo del ToS son 100 MB y nunca se alcanza) (se deja de persistir nada nuevo; se sigue sirviendo sin guardar). El margen del 20 % absorbe la imprecisión de medida, igual que el esquema 80/100 que proponía `lastfm.md` §11.2.D, ahora **reescalado al presupuesto más estricto que fija D-64**.

| Categoría | Cuota | Prioridad de conservación | Comprobación de capacidad |
|---|---|---|---|
| Loved tracks (conjunto completo, D-44) | 20 % = **10 MB** | **máxima** (sin el conjunto no se detectan *unloves*) | ~70 B/entrada ⇒ **~150 000** loved en la instancia |
| Perfil de gusto por usuario | 30 % = **15 MB**, con cuota derivada `15 MB / n_usuarios_vinculados` | alta | ~72 KB/usuario (200+200+50 entradas × 2 periodos) ⇒ **~200 usuarios** holgados |
| Grafo de similares y tags por artista | 40 % = **20 MB** | media — **primer candidato a purga** | ~1,5 KB/artista (20 similares + 10 tags) ⇒ **~13 000 artistas** |
| Charts y `tag.getTopTracks` | 10 % = **5 MB**, TTL corto | **mínima** — regenerable barato | — |

**Por qué el presupuesto cabe.** El número que decide es el de la tercera fila. Un usuario con 200 artistas semilla expandidos a 20 similares cada uno toca como mucho ~4 000 artistas distintos, y el solapamiento entre usuarios de una misma instancia es alto (es música popular, no un grafo aleatorio). Con capacidad para ~13 000 artistas, una instancia doméstica de decenas de usuarios opera con la caché **caliente de forma permanente**, que es justo la condición que hace barata la generación en el presupuesto de API. El riesgo real no es quedarse sin espacio: es que una purga LRU agresiva enfríe el grafo y traslade el coste al presupuesto de D-67. Por eso la prioridad de conservación pone el grafo por encima de los charts y por debajo del perfil.

**Orden de desalojo LRU, normativo:** charts → grafo de similares → perfil de gusto → loved tracks. **Una purga por presupuesto nunca puede bajar el `readiness` de un usuario**, porque readiness se calcula sobre el almacén 1 y sobre la fracción **cacheada** del grafo, que se conservan por delante de todo lo regenerable (§4.4).

#### 3.2 Cómo encaja la generación en el presupuesto de API (D-67)

Clasificación (`lastfm.md` §11.3.C): la personalización es **P4** (perfil, similares, tags) y **P5** (backfill y resync completo). Ambas viven **enteras dentro del 80 % de fondo** y ninguna toca el 20 % interactivo, que queda para vinculación (P0), love/unlove y now-playing (P1). Reglas:

1. **Cache-first, siempre.** Una generación se ejecuta primero con `allow_network = false`. Solo si el resultado no alcanza el mínimo de calidad (§7.4) se permite red.
2. **Tope duro por ejecución:** `lastfm_calls_per_generation` = **30**. Alcanzado el tope, la ejecución **termina con lo que tenga** y deja los huecos como candidatos diferidos. Nunca espera.
3. **Equidad dentro de la clase:** round-robin ponderado por `user_id` (DRR), como exige D-67, y cuota horaria por usuario de ~`1/N` del presupuesto de su clase. Es el mismo principio que ADR-0005 §5 aplica a las descargas, aplicado aquí al recurso escaso distinto (llamadas, no slots).
4. **Cursor persistente y jitter, nunca cron.** El scheduler de `melora-worker` (ADR-0003 §1) recorre usuarios en round-robin con cursor y desfase por usuario. **Prohibido** disparar "todos los usuarios a las 03:00".
5. **Troceado y reanudable.** Una generación cede el turno entre etapas y guarda cursor; un resync completo de loved tracks (P5) se ejecuta por páginas.
6. **Prioridad por actividad:** dentro de P4, un usuario activo hoy va antes que uno inactivo hace semanas.
7. **Una sola puerta de salida.** Ningún módulo llama a Last.fm sin pasar por el cliente central con presupuesto. Es una invariante verificable con una prueba de arquitectura (un único componente con acceso HTTP a ese host).

**Coste real de un ciclo, para que el número se pueda auditar.** Con la caché caliente, una regeneración diaria de un usuario cuesta **0–3 llamadas** (solo refresco de perfil cuando vence su TTL: 24 h para el periodo corto, 7 d para `overall`). En frío —usuario recién vinculado— cuesta hasta el tope de 30 y se reparte en varias ejecuciones. A 1 req/s sostenido, el 80 % de fondo son ~69 000 llamadas diarias de presupuesto teórico; el cuello real no es ese número sino la prohibición de ráfagas, y por eso la defensa es el cursor y el tope por ejecución, no el volumen agregado.

#### 3.3 El presupuesto que nadie había contado: YouTube Music

Los presupuestos de D-64 y D-67 son de Last.fm. **El coste dominante de un mix es el otro**: resolver candidatos contra YouTube Music (R5). Se acota con cuatro reglas:

1. **Sesgo estructural hacia lo ya resuelto.** El ranking incluye un componente de disponibilidad (§7.2) y la selección prefiere, a igualdad razonable, candidatos que resuelven en **R0** (`ExternalIdentity` conocida) o **R2** (catálogo local por trigram): **coste de red cero**.
2. **Tope duro de resoluciones nuevas por tanda de usuario:** `mix_new_resolutions_per_run` = **10** por usuario **y por tanda** (§3.3.3), no por mix. Son ~20 llamadas a YouTube Music por tanda, en la misma cola con pacing por proveedor de ADR-0002 §5.7.
3. **Tope global por instancia** (§3.3.1). El tope por usuario y por tanda **no basta**: multiplicado por muchos usuarios y muchas regeneraciones sigue siendo una tormenta. Ninguna resolución de red originada en segundo plano sale sin haber reservado antes una unidad del presupuesto global.
4. **Los candidatos no resueltos no bloquean.** Se difieren (§6.4), no se esperan.

Consecuencia aceptada: **un mix recién creado en una instancia con catálogo pequeño se llena despacio**, a lo largo de varias regeneraciones. Es preferible a saturar un proveedor frágil o a publicar un mix construido con matches dudosos.

##### 3.3.1 Tope global de instancia para resoluciones de fondo

- **Unidad:** una **resolución de red**, es decir, una ejecución de la etapa R3 de ADR-0001 §5 (~2 llamadas a YouTube Music). R0 y R2 cuestan cero y **no consumen** presupuesto; por eso el sesgo de la regla 1 es también la primera defensa del tope.
- **Alcance:** todas las resoluciones **no originadas por una acción explícita del usuario** que proceden de la personalización y de la sincronización de loved tracks de D-44. Quedan **fuera** de este presupuesto las resoluciones que siguen a una acción del usuario (búsqueda, reproducir o descargar un ítem `metadata_only` por D-09, "Choose version", importación de Spotify de D-31): se rigen por sus propios ADR y comparten con el fondo solo el pacing por proveedor. Cuando ese pacing está saturado, **el fondo cede**.
- **Parámetro:** `ytm_background_resolutions_per_hour`, ventana deslizante **por instancia**, configurable por el admin. **Propuesta de arranque, no invariante: 120 resoluciones/hora** (~240 llamadas/hora, del orden de una llamada cada 15 s de media). Es una hipótesis sin datos, igual que el resto de §12.
- **Aplicación distribuida:** la reserva de una unidad es atómica en PostgreSQL y se hace **antes** de salir a la red. Con `melora-worker` 1..N (ADR-0005, marco de ejecución), la garantía tiene que ser la misma con un worker que con varios; un contador en memoria de proceso no sirve. Una llamada que falla con `fallo_transitorio` **sí** consume su unidad, porque ya golpeó al proveedor.
- **Reacción a `RateLimited` de YouTube Music:** *circuit breaker* sobre **todo** el presupuesto de fondo, con backoff exponencial y jitter; el fondo es lo primero que se detiene y lo último que se recupera. Es la misma reacción que D-67 fija ante el error 29 de Last.fm, aplicada al otro proveedor.

##### 3.3.2 Reparto del tope global: el esquema de D-67, sin inventar otro

Se reutiliza **exactamente** la estructura de D-67 (ADR-0012 §7, `lastfm.md` §11.3.E): **cola jerárquica por clase y, dentro de cada clase, round-robin ponderado (DRR) por `user_id`, con cuota por usuario de ~`1/N` del presupuesto de la clase por ventana**, donde N es el número de usuarios con demanda pendiente en esa clase. Nunca FIFO global. El reparto es *work-conserving*: lo que un usuario o una clase no usa lo aprovechan los demás.

Las clases replican el orden de D-67 para el mismo tipo de trabajo:

| Clase de resolución | Trabajo | Equivale en D-67 a | Orden |
|---|---|---|---|
| `loved_incremental` | loves nuevos detectados por la pasada incremental (ADR-0012 §5) | P3 | 1.º (volumen pequeño y explícito del usuario) |
| `mix` | generación inicial y regeneración de mixes | P4 | 2.º |
| `loved_bulk` | importación inicial al vincular, pasada completa y "Sincronizar ahora" | P5 | 3.º, con suelo antiinanición |

**Suelo antiinanición de `loved_bulk`:** mientras tenga demanda, recibe al menos `loved_bulk_resolution_min_share` del tope global. **Propuesta de arranque: 25 %.** Sin este suelo, una instancia con muchos usuarios regenerando mixes dejaría indefinidamente sin resolver la importación de alguien. Es el mismo principio que la regla antiinanición de ADR-0005 §5.6, no un esquema nuevo de equidad.

**Dentro de la clase `mix`**, la prioridad por actividad de D-67 se mantiene, y un usuario **sin ningún mix publicado** se ordena antes que uno que solo regenera. Esto es orden dentro del turno, no crédito extra: sigue sujeto a la misma cuota por usuario.

##### 3.3.3 Regeneración periódica de varios mixes por usuario

- Los mixes de un usuario que vencen dentro de `regeneration_coalesce_window` se generan juntos en una **tanda**. **Propuesta de arranque: 6 h.** Así, seis tipos de mix con intervalos distintos no se convierten en seis ejecuciones con seis topes.
- **Una tanda es un único turno DRR** del usuario en la clase `mix`, y `mix_new_resolutions_per_run` se aplica **a la tanda completa**, no a cada mix. El reparto dentro de la tanda va primero a los mixes nunca publicados y después a los más vencidos.
- Los candidatos se deduplican por `track_key` **entre todos los mixes de la tanda antes de resolver** (§7.4, paso 1). Una misma pista candidata en `daily` y en `radio` consume una sola unidad.
- Cada identidad resuelta persiste su `ExternalIdentity` y pasa a costar cero (R0) para cualquier tanda posterior, sea de este usuario, de otro o de la sincronización de loved. Compartir identidades es legítimo: el catálogo es global (ADR-0001), y el hecho de que una pista ya esté resuelta no dice quién la hizo resolver.

##### 3.3.4 Estampida al cruzar readiness (`warming` → `ready`, D-74)

- **Cruzar a `ready` no ejecuta la generación en línea.** Deja al usuario con demanda `initial_generation` en la clase `mix`, con `not_before = ahora + jitter` en `[0, initial_generation_jitter]`. **Propuesta de arranque: 30 min.** Desde ahí se atiende por el DRR de §3.3.2, dentro del tope global.
- **Concurrencia acotada:** como mucho `mix_generation_concurrency` tandas en curso en toda la instancia. **Propuesta de arranque: 2.**
- **Cruces masivos previstos, y todos pasan por la cola:** recalibración de umbrales o pesos de §4.1, cambio de `normalizer_version` o de versión del motor (§8.1), restauración o migración de la instancia, y activación de las credenciales de Last.fm de la instancia. **Un cambio de configuración de readiness no reevalúa a todos los usuarios de golpe**: se aplica en el ciclo normal del cursor (`readiness_eval_interval`).
- **La primera generación es *cache-first* y tiende a R0/R2**, así que en un catálogo con cierta cobertura puede publicar mixes sin consumir tope. El warming previo (§4.3) ha dejado caliente el grafo, que es presupuesto de Last.fm y no de YouTube Music.
- **Estado visible durante la espera:** el evento `personalization.status_changed { state: ready }` se emite **al publicarse el primer mix**, no al cruzar el umbral, porque ADR-0009 §8 lo define como "Melora ya ha generado la personalización". Hasta entonces el usuario sigue en `warming` con `reason_code = initial_generation_pending` (§4.3).

##### 3.3.5 Importación inicial y sincronización de loved tracks (D-44)

La planificación de la sincronización es de **ADR-0012 §5**. Aquí se fija solo su consumo del presupuesto de resolución:

- La importación inicial, la pasada completa y "Sincronizar ahora" resuelven por la clase `loved_bulk`; los loves nuevos, por `loved_incremental`. **No hay atajo**: miles de pistas importadas pasan por la misma reserva atómica y el mismo DRR por usuario, de modo que la importación de 20 000 loved de un usuario no bloquea ni la de otro ni los mixes de la instancia.
- **Presupuestos separados:** paginar `user.getLovedTracks` gasta presupuesto de Last.fm (P5/P3, D-67); resolver las pistas gasta este tope de YouTube Music. Agotar uno no consume el otro.
- **Readiness no espera a las resoluciones.** `explicit_preference` y el resto de dimensiones leen los descriptores `(artist_key, title_key)` del almacén 1, que no necesitan `track_id`. La "primera sincronización de loved" que dispara la evaluación inmediata de §4.4 es la **paginación completa** de Last.fm, no la resolución de todas sus pistas.
- Un loved sin presupuesto queda **pendiente de resolución** y se reintenta en turnos posteriores. No es `FAILED` ni `NEEDS_PICK`, no se marca como like con un match dudoso y no se descarta.

##### 3.3.6 Contrapresión: qué pasa cuando se agota el tope

Si se agota el tope global, la cuota del usuario en su clase, o el breaker está abierto:

- **Tanda de mix:** termina en el acto con lo que tenga (R0, R2 y lo ya resuelto). Los candidatos pendientes pasan a candidatos diferidos (§6.4) con motivo `budget_exhausted`. Después se publica de forma atómica (§8.2): si no llega a `mix_min_items`, **no se publica** y se conserva el mix anterior marcado como obsoleto. **Nunca** se rellena (D-49), nunca se relaja la banda Alta (§6.2) y nunca se baja `mix_min_items` para poder publicar.
- **El trabajo se difiere, no se pierde:** el usuario conserva su demanda en la cola de su clase y vuelve a tener turno cuando la ventana se recarga.
- **Desbordamiento de diferidos** (`deferred_candidates_max`): se desaloja el candidato de menor puntuación y se incrementa un contador agregado (`deferred_candidates_evicted`) visible al admin. No es un descarte silencioso: queda contabilizado, y el candidato no es dato del usuario, porque se puede regenerar a partir de sus señales.
- **Loved:** los ítems quedan pendientes (§3.3.5), el job sigue informando de su progreso y la importación no falla por falta de presupuesto.
- **Nunca:** bloquear un slot del worker esperando presupuesto, crear un `PendingResolution` (§6.3), crear un `DownloadJob` o descartar trabajo sin contabilizarlo.
- **Lo que ve el usuario:** "Recomendaciones actualizándose" con `last_generated_at`, o `warming` con `initial_generation_pending` si aún no tiene ningún mix. **Lo que ve el admin:** agotamientos del tope, estado del breaker y profundidad de la cola por clase, siempre como contadores agregados y nunca por usuario (§6.3, observabilidad).

##### 3.3.7 Invariantes que este presupuesto no puede romper

1. **Generar o regenerar un mix nunca dispara descargas (D-13, D-81).** Consumir presupuesto de resolución significa escribir identidad, metadatos y referencias de artwork (ADR-0001, ADR-0007), nunca crear un `DownloadJob`. Tampoco lo hacen el agotamiento del tope, los reintentos de candidatos diferidos ni la resolución de loved tracks (D-44: "sin descargar el audio"). Se garantiza con la frontera 6 de ADR-0003 como prueba de arquitectura.
2. **Una pista que se descarga solo para otros se muestra como no disponible (D-83).** Los `mix_item` se pintan con la proyección por usuario de ADR-0005 §16.1 **con el enmascaramiento de D-83**. Si el job global está en descarga pero este usuario no tiene relación activa con él, la fila es `NOT_AVAILABLE` con acción **Download**, sin progreso. Solo después de pulsar, cuando el usuario se añade como solicitante del job existente, pasa a `DOWNLOADING`. Por coherencia con §9.2, **`availability_bonus` (§7.2) solo se lee de `Track.availability = available`**, nunca del estado de jobs en curso, y ninguna decisión de generación, orden de resolución o reparto del tope usa ese estado. Si lo usara, el ranking revelaría actividad ajena.

### 4. `personalizationReadiness` (D-74)

#### 4.1 Definición

**Seis dimensiones de cobertura**, cada una normalizada a `[0, 1]` con una función saturante `d = min(1, observado / objetivo_d)`, combinadas en una **cobertura compuesta 0–100**. Cada objetivo es configuración de servidor.

| Dim. | Qué mide | Cómo se mide | Peso | Objetivo de arranque |
|---|---|---|---|---|
| `artist_breadth` | **variedad de artistas** | nº de artistas distintos con peso por encima del suelo de ruido (`≥3` reproducciones/scrobbles, o seguido, o con ≥1 loved/like) | 20 | 15 artistas |
| `affinity_depth` | que el gusto esté **consolidado**, no disperso | suma de pesos de los 5 artistas principales | 20 | 25 interacciones |
| `explicit_preference` | preferencia **declarada** | loved tracks (Last.fm) + likes (Melora), unificados por clave normalizada | 15 | 10 ítems |
| `temporal_recency` | que el perfil refleje el gusto **actual** | eventos de escucha (scrobbles + reproducciones locales) en los últimos 30 días | 15 | 20 eventos |
| `expandability` | **artistas similares resolubles**: si el grafo se puede expandir | fracción de las 10 semillas principales con ≥5 similares disponibles | 20 | fracción 0,6 |
| `tag_coverage` | **tags o géneros** utilizables | fracción de las 10 semillas principales con ≥3 tags | 10 | fracción 0,5 |

`coverage = Σ peso_d · d_d` ∈ [0, 100].

**Prerrequisitos duros**, que ninguna puntuación compensa:

- `expandability_fraction ≥ 0,30` — sin grafo expandible **no hay mix posible**, por muchas escuchas que haya.
- `distinct_seed_artists ≥ 5`.
- al menos **4 de 6** dimensiones estrictamente mayores que 0.

**Umbrales de arranque:**

| Estado | Condición |
|---|---|
| `insufficient` | `coverage < 35` **o** algún prerrequisito duro incumplido |
| `warming` | `35 ≤ coverage < 65` y prerrequisitos cumplidos |
| `ready` | `coverage ≥ 65` y **todos** los prerrequisitos cumplidos |

**Histéresis, obligatoria:** promocionar exige cruzar el umbral; degradar exige caer por debajo de `umbral − readiness_hysteresis` (**5** puntos) en **dos evaluaciones consecutivas**. Sin esto, un usuario en la frontera generaría eventos SSE e invalidaciones de mixes en bucle.

#### 4.2 Por qué esto no es un número mágico disfrazado

La objeción de D-74 no es a que existan números —los umbrales tienen que ser numéricos— sino a que **una sola magnitud decida**. Aquí:

- **Ningún origen basta por sí solo.** El máximo alcanzable con scrobbles y nada más es 55 (`artist_breadth` + `affinity_depth` + `temporal_recency`), por debajo de 65. Hacen falta al menos dos familias de señal.
- **Hay rutas distintas al mismo estado.** Un usuario de 40 loved tracks variados y poco historial llega a `ready`; uno con 10 000 scrobbles de un único artista **no**, porque `artist_breadth` y `expandability` se quedan cortos. Eso es exactamente lo que "20 scrobbles = listo" no sabe distinguir.
- **La dimensión que manda es la que decide la viabilidad técnica**, no la del entusiasmo: `expandability` es prerrequisito duro porque mide si el grafo de similitud —lo único que Melora no puede calcular— responde para ese usuario.
- **Todo es configuración**, incluidos objetivos, pesos, umbrales e histéresis. Los valores anteriores son **hipótesis de partida sin datos**, en la misma categoría explícita que los umbrales de ADR-0001 §6 y los valores de arranque de ADR-0005 §5, y se recalibran con instancias reales.

#### 4.3 Mapeo con el estado de producto y con ADR-0009

`personalizationReadiness` es la métrica **interna del motor**. Lo que se observa por SSE es el `state` y el `reason_code` de ADR-0009 §8, que usa el mismo vocabulario (`insufficient`·`warming`·`ready`) pero **no siempre el mismo valor**: la falta de vinculación viaja como `reason_code`, y `ready` solo se anuncia cuando ya existe un mix publicado. El mapeo es normativo:

| ¿Vinculado? | `readiness` del motor | `personalization.status_changed.state` | `reason_code` | ¿Se generan mixes? |
|---|---|---|---|---|
| No | n/a | `insufficient` | `not_linked` | **No** (D-14) (enmendado 2026-12-12, ver final) |
| Sí | `insufficient` | `insufficient` | `insufficient_signals` | **No** (D-74) |
| Sí | `warming` | `warming` | `warming` | **No se publica ninguno** |
| Sí | `ready`, sin ningún mix publicado todavía | `warming` | `initial_generation_pending` | Sí, **en la cola escalonada** de §3.3.4 |
| Sí | `ready`, con al menos un mix publicado | `ready` | `ready` | Sí |

**Qué hace `warming` si no publica nada.** Es un estado operativo real, no cosmético: es la fase en la que el motor **calienta** el perfil y el grafo de similares del usuario dentro de su cuota de fondo, de modo que el paso a `ready` produzca mixes **de inmediato** en vez de arrancar de cero. Distinguirlo de `insufficient` importa porque en `insufficient` ni siquiera merece la pena gastar presupuesto expandiendo el grafo.

Para el usuario vinculado, `insufficient` y `warming` reciben el trato honesto de D-49 que describe ADR-0009 §8: contenido **no presentado como personalizado** (biblioteca reciente, álbumes guardados, artistas seguidos, historial propio, accesos a búsqueda y biblioteca). El cliente distingue `not_linked` por su `reason_code` para mostrar "Vincular Last.fm" (enmendado 2026-12-12, ver final). **Prohibido, sin matices, fabricar un `Daily Mix` de relleno.**

#### 4.4 Cuándo y cómo se evalúa

- Evaluación **planificada**, nunca en la carga de pantalla: como máximo cada `readiness_eval_interval` = **6 h** por usuario, salvo en el barrido inicial (ADR-0035 punto 7), dentro del cursor de P4.
- `expandability` y `tag_coverage` se calculan **primero contra el grafo cacheado**. Solo si hay menos de 10 semillas cacheadas se gastan hasta `readiness_probe_calls` = **5** llamadas por evaluación. Mientras el sondeo esté incompleto, la dimensión contribuye **su fracción cacheada real, nunca una estimación optimista**. Esto rompe el círculo "no sé si puedo expandir sin gastar presupuesto en averiguarlo" sin inventar datos.
- Evaluación **inmediata y fuera de turno** en dos casos: al completarse una vinculación y al completarse la primera sincronización de loved tracks, entendida como la **paginación completa** de Last.fm y no como la resolución de todas sus pistas (§3.3.5). Son los dos momentos en que el perfil cambia de forma discontinua. Que la evaluación sea inmediata no hace inmediata la generación.
- Se persiste el **desglose por dimensión**, no solo el estado. Sin desglose, ni el admin ni una futura calibración pueden explicar por qué un usuario no arranca.
- Un cruce de umbral emite `personalization.status_changed` (ADR-0009 §8) según el mapeo de §4.3. El cruce al alza hacia `ready` **encola** la primera generación en el escalonado de §3.3.4; **no la ejecuta en línea**. El `state = ready` se emite al publicarse el primer mix.

### 5. Estrategias de mix (D-13)

Seis tipos, con **identificador interno estable** y precondiciones propias. Los **nombres visibles quedan abiertos** (D-13: "los nombres y algoritmos concretos se decidirán más adelante").

| id interno | Semillas y expansión | Precondiciones (dimensiones > 0) |
|---|---|---|
| `daily` | top artists del periodo corto → `artist.getTopTracks` + pistas ya conocidas del usuario; mezcla conocido/adyacente | `affinity_depth`, `temporal_recency` |
| `discovery` | `artist.getSimilar` de las semillas, **excluyendo** todo artista presente en top artists, historial y biblioteca | `expandability` (**dura**), `artist_breadth` |
| `deep_cuts` | cola de `artist.getTopTracks` de artistas muy escuchados, excluyendo lo que el usuario ya reproduce mucho | `affinity_depth` |
| `artist` | un artista semilla concreto + sus similares de primer salto | `expandability` + ≥1 semilla por encima del umbral |
| `genre` | `artist.getTopTags` de los artistas top, por `count` → `tag.getTopTracks` | `tag_coverage` (**dura**) |
| `radio` | `artist.getSimilar` + `artist.getTopTracks` desde el artista de la semilla, **por artista** | `expandability`, `explicit_preference` |

**Una estrategia cuyas precondiciones no se cumplen simplemente no produce mix.** Así la prohibición de relleno de D-49 es un mecanismo, no una advertencia en la documentación.

Los mixes son **privados por usuario**, **de solo lectura mientras sean del sistema** (no se reordenan, no se borran ítems, no se añaden) y se **regeneran periódicamente**. Toda la escritura pasa por "Guardar como playlist" (§11).

### 6. Generación de candidatos

#### 6.1 Expansión

1. **Semillas**: artistas y pistas del perfil, ponderados por `playcount`, recencia, follows y likes. Tope `seed_set_size` = **25**.
2. **Expansión de un salto** por `artist.getSimilar`, con el `match ∈ [0,1]` de Last.fm como peso. **Máximo dos saltos**, con decaimiento `hop_decay` = **0,5** por salto. Motivo: a partir del tercer salto el grafo de Last.fm degenera en popularidad global y el resultado deja de ser personal — pagando presupuesto por ello.
3. **Material**: `artist.getTopTracks` de los artistas seleccionados, `tag.getTopTracks` para `genre`.
4. **Aporte local** (D-14, solo enriquece): likes, historial y follows suben el peso de semillas ya existentes y añaden semillas nuevas, pero **no generan expansión por sí mismos**. (enmendado 2026-12-12, ver final)

#### 6.2 Resolución canónica contra YouTube Music (D-33, ADR-0001)

Cada candidato es `(artist_key, title_key)` y debe convertirse en un `track_id`. Se usa **la escalera de ADR-0001 §5 sin modificaciones**, en este orden de coste, y toda resolución de red reserva antes su unidad del tope global (§3.3.1):

| Resultado | Coste | Qué hace el mix |
|---|---|---|
| **R0** identidad externa conocida | 0 | se incluye |
| **R2** catálogo local (trigram) en banda **Alta** | 0 | se incluye |
| **R3** proveedor, banda **Alta** | ~2 llamadas a YTM | se incluye; se persiste la `ExternalIdentity` para que la próxima vez sea R0 |
| **R3** banda **Media** o **Baja** | ~2 llamadas | **se excluye del mix**; se cuenta en las métricas agregadas |
| `NO_MATCH(sin_candidatos)` | ~2 llamadas | se excluye; se marca el candidato como no resoluble con caducidad |
| `NO_MATCH(fallo_transitorio)` | — | **no es un no-match**: se difiere y se reintenta (ADR-0001 §11, riesgo 4) |

**Solo la banda Alta entra en un mix.** No se relaja el umbral "porque es solo una recomendación": una asociación automática en banda Media escribiría en el **catálogo global compartido** y contaminaría a todos los usuarios de la instancia, que es exactamente lo que D-33 evita.

#### 6.3 "Needs your pick": cuándo aplica y cuándo no

**La generación de un mix nunca crea un `PendingResolution`.** Un pick es una tarea que se le pone al usuario; generarlos desde un proceso de fondo que el usuario no ha pedido llenaría la cola de D-33 de trabajo no solicitado y haría inutilizable la única red de seguridad del matching. Un candidato ambiguo se **descarta silenciosamente del mix** y se contabiliza.

"Needs your pick" aparece en esta ruta **solo como consecuencia de una acción del usuario**:

- el usuario pulsa reproducir sobre un ítem `metadata_only` → flujo normal de **D-09** → Acquisition → y es *ese* flujo el que puede producir un pick de fuente (ADR-0005 §10) o de identidad;
- el usuario guarda el mix como playlist y pide descargar lo que falte, pista a pista (D-09).

Es una asimetría deliberada respecto a D-33 ("ante la duda, preguntar") y conviene que quede escrita: **descartar un candidato de un mix no contamina nada**; asociarlo mal, sí. Preguntar solo tiene valor cuando hay una acción del usuario detrás.

**Observabilidad**: tasa de candidatos descartados por banda y por etapa, como **contadores agregados** (`matching-baseline.md` §15), visibles al admin. Nunca por usuario, nunca como dataset.

#### 6.4 Candidatos diferidos

Los candidatos que no se pudieron resolver porque se agotó `mix_new_resolutions_per_run`, el tope global o la cuota del usuario en su clase (§3.3), o por `fallo_transitorio`, se guardan como descriptores para la próxima ejecución: cola por usuario, máximo `deferred_candidates_max` = **200**, con caducidad de **30 días**. Cuentan contra el presupuesto de D-64, y por eso están acotados. El desbordamiento sigue §3.3.6.

### 7. Ranking, diversidad y deduplicación

#### 7.1 Escala

**0–100, mayor es mejor, componentes homogéneos, desglose persistido** — la misma convención que ADR-0001 §6.2, para que el proyecto tenga **una sola** forma de puntuar y no dos escalas incompatibles.

#### 7.2 Componentes

| Componente | Rango | Qué mide |
|---|---|---|
| `affinity` | 0–40 | peso de la semilla × `match` de Last.fm × `hop_decay^salto` |
| `novelty` | 0–25, **con signo según la estrategia** | inverso de la familiaridad del usuario. `daily` y `deep_cuts` premian lo familiar; `discovery` y `radio` premian lo desconocido |
| `recency_fit` | 0–15 | encaje con la ventana temporal de la estrategia |
| `availability_bonus` | 0–10 | la pista ya está en la pool con audio disponible (`Track.availability = available`; **nunca** el estado de un job en curso, §3.3.7) |
| `tag_fit` | 0–10 | solape entre los tags de la pista/artista y los del usuario |

**`availability_bonus` es bonificación y jamás filtro.** Si fuera filtro, un mix de una instancia nueva estaría vacío y se violarían D-38 y D-13, que exigen que una pista sin audio pueda mostrarse. Siendo bonificación, cumple dos funciones a la vez: mejora la experiencia y **contiene el coste de matching** de §3.3.

#### 7.3 Diversidad (restricciones duras aplicadas en la selección)

| Regla | Valor de arranque | Por qué |
|---|---|---|
| `max_tracks_per_artist` | 2 | un mix no es la discografía de un artista |
| `min_distinct_artists` | 12 sobre 25 ítems | evita el colapso sobre la semilla dominante |
| `max_cross_mix_repeat` | 1 ítem entre dos mixes del mismo usuario en la misma tanda | impide que `daily` y `discovery` sean la misma lista |
| `rotation_window` | 2 generaciones anteriores del mismo mix **penalizan, no excluyen** | excluir provoca inanición en perfiles pequeños; penalizar no |

#### 7.4 Deduplicación

1. Por `track_key` normalizado **antes** de resolver: colapsa las grafías distintas que devuelve Last.fm, también entre los mixes de una misma tanda (§3.3.3).
2. Por `track_id` **después** de resolver.
3. Por `variant_key` (ADR-0001 §3): **nunca** dos variantes de la misma grabación en un mix — ni original y remaster, ni explicit y clean.
4. Contra la propia biblioteca según la estrategia: `discovery` excluye lo que el usuario ya tiene; `daily` no.

**Tamaño**: `mix_target_items` = **25**, `mix_min_items` = **12**. Por debajo del mínimo, **el mix no se publica** (D-49).

### 8. Regeneración, invalidación y caducidad

#### 8.1 Qué dispara una regeneración

| Disparador | Alcance | Evento SSE |
|---|---|---|
| **Obsolescencia planificada** por tipo: `daily` 24 h, `discovery` 7 d, `deep_cuts` 14 d, `genre` 7 d, `artist` 7 d, `radio` 24 h — todos con jitter por usuario y cursor round-robin, **agrupados en tandas** (§3.3.3) | los mixes vencidos del usuario | `personalization.invalidated { scope, mix_ids }` al publicarse |
| **Vinculación confirmada** (D-15) | evaluación de readiness + primera generación **encolada** (§3.3.4) si `ready` | `account.link_changed`, después `personalization.status_changed` |
| **Cruce de umbral de readiness** (con histéresis, §4.1) | al alza: primera generación **encolada** (§3.3.4). A la baja: se deja de regenerar, **los mixes existentes no se borran** | `personalization.status_changed` según §4.3 |
| **Recalibración de la configuración de readiness** | reevaluación en el ciclo normal del cursor, **nunca masiva**; los cruces resultantes siguen §3.3.4 | `personalization.status_changed` por usuario, escalonado |
| **Desvinculación** (D-15, D-66) | **invalidación dura inmediata**, §8.2 (enmendado 2026-12-12, ver final) | `account.link_changed`, `personalization.status_changed { insufficient, reason_code: not_linked }`, `personalization.invalidated` |
| **Error 9 de Last.fm** (sesión revocada) | §8.3 | `account.link_changed{auth_error}` |
| **Cambio de `normalizer_version`** o de la versión del motor | invalidación de la caché del grafo y regeneración diferida de todos los mixes, escalonada por el cursor y **dentro del tope global de §3.3.1** | al publicarse cada uno |

**Explícitamente NO disparan regeneración:** un like, una reproducción, un follow ni ninguna otra señal local suelta. Se acumulan en el perfil y se incorporan en la siguiente ejecución planificada. Motivo: una ráfaga de likes provocaría una ráfaga de regeneraciones y de matching, y el beneficio percibido es nulo frente a esperar unas horas.

#### 8.2 Publicación atómica: sombra y cambio

Una regeneración **construye la lista nueva aparte** y solo sustituye la publicada si supera `mix_min_items` y las restricciones de diversidad. Si no lo consigue:

- **se conserva el mix anterior** y se marca **obsoleto** (`last_generated_at` visible, "Recomendaciones actualizándose"),
- **no** se emite `personalization.invalidated`,
- **nunca** se publica una versión degradada ni se deja un hueco vacío.

Esta regla es la traducción operativa de D-49: preferir un mix de ayer a un mix malo de hoy.

#### 8.3 Invalidación por desvinculación y por revocación

**Desvincular (D-15, D-66, `lastfm.md` §11.5.C.1):**

- se **borran** todos los mixes del sistema de ese usuario —no se ocultan—, su `personalization_profile`, sus loved importados, su readiness, sus candidatos diferidos y su demanda pendiente en las colas de resolución de §3.3.2 (enmendado 2026-12-12, ver final);
- el estado pasa a `insufficient` con `reason_code = not_linked` y la UI vuelve a "Vincular Last.fm" (enmendado 2026-12-12, ver final);
- **la caché compartida del grafo no se toca**: no contiene datos del usuario y la instancia sigue siendo licenciataria. Esto es posible **solo** porque los almacenes 1 y 2 de §3 están físicamente separados;
- **las playlists creadas con "Guardar como playlist" sobreviven íntegras**: son de Library, son del usuario y no son datos de Last.fm.

**Error 9 (sesión revocada en Last.fm).** No es una desvinculación pedida por el usuario y el usuario puede revincular en un minuto. Se marca el enlace como `auth_error`, **se detiene la regeneración**, los mixes existentes se muestran obsoletos con aviso, y la purga completa se ejecuta si no hay revinculación en `relink_grace_period` = **7 días**. Valor de arranque, configurable.

### 9. Privacidad

1. **Todo es privado por usuario (D-03).** Perfil, readiness, mixes e ítems se almacenan bajo `user_id`. Ningún endpoint devuelve el mix de otro usuario, ni su readiness, ni su perfil (ADR-0003 frontera 11).
2. **Nada social (D-46).** Se prohíbe de forma explícita —y no solo por omisión— que el ranking use **cualquier** señal derivada de la actividad de otros usuarios de la instancia: nada de popularidad interna, co-ocurrencia entre bibliotecas, "lo más descargado aquí", estado de descargas en curso ni filtrado colaborativo. Las únicas entradas admisibles son **las señales propias del usuario** y **los datos globales o no personales del proveedor externo**. Es la tentación técnica más natural de un motor de recomendaciones y la que convertiría la pool compartida en un canal lateral de actividad ajena (D-47).
3. **La caché compartida no es personal por construcción**: está indexada por `artist_key` y deriva del grafo global de Last.fm, nunca de los usuarios de Melora. Un acierto de caché no revela quién la pobló. Se acepta como residuo teórico que un observador con acceso a la base de datos podría inferir intereses agregados de la instancia; no es un vector alcanzable desde la API y no justifica particionar la caché, lo que destruiría su razón de ser.
4. **Sin atribución**: un `mix_item` nunca lleva quién solicitó, descargó o reprodujo la pista (ADR-0003 frontera 3, D-45).
5. **Los eventos llevan referencias, no contenido** (ADR-0009 §2): `personalization.invalidated` transporta `scope` y `mix_ids`, nunca la lista de pistas.
6. **Atribución a Last.fm (D-50)**: las pantallas de mixes y recomendaciones cuyo contenido derive de datos de Last.fm llevan el crédito y los enlaces de retorno a las páginas de catálogo de Last.fm, usando el campo `url` que devuelve la propia API. El texto y el logotipo exactos siguen **pendientes de confirmación externa** (`lastfm.md` §11.4).
7. **Purga**: el borrado de un usuario (D-24) arrastra los cuatro almacenes personales; la purga de instancia (ToS 9.3, §11.5.C.3) arrastra además la caché compartida y deja la personalización en `insufficient` con `reason_code = not_linked` para todos. (enmendado 2026-12-12, ver final)
8. **El reparto del tope de resolución no es observable por los usuarios.** Ningún usuario ve la profundidad de las colas, su posición ni cuántos usuarios compiten por el presupuesto, por la misma razón que ADR-0005 §5.8 no publica posiciones globales.

### 10. Degradación

| Situación | Comportamiento |
|---|---|
| **Sin proveedor vinculado** (D-14) | Personalización **no disponible**. Sin mixes, sin recomendaciones, sin "versión solo local". Home muestra el aviso de vinculación (enmendado 2026-12-12, ver final) |
| **`insufficient` / `warming`** (D-49) | Trato honesto de ADR-0009 §8 + contenido **no presentado como personalizado**. Cero relleno |
| **Last.fm indisponible** (errores 8/11/16) | Se sirven los mixes persistidos con su `last_generated_at`. **Nunca** un vacío ni un error al usuario (`lastfm.md` §11.3.F) |
| **Presupuesto de API agotado** | El trabajo P4/P5 se aplaza; se sirve la caché **aunque esté vencida**; la UI indica "actualizándose" |
| **Error 29 (rate limit)** | Circuit breaker global de instancia; la personalización es **la primera clase que se detiene** y la última en recuperarse |
| **Error 26 (API key suspendida)** | Parada total de la integración. Los mixes quedan congelados y obsoletos; el estado sigue siendo `ready` porque los datos existen, pero no se regenera. Alerta al admin |
| **Presupuesto de caché en el objetivo interno (50 MB)** | Se deja de persistir dato nuevo de Last.fm; la generación continúa con lo cacheado. **El readiness no baja por esta causa** (§3.1) |
| **Tope global de resolución agotado** (§3.3.1) | Contrapresión de §3.3.6: la tanda termina con lo resuelto, lo demás se difiere, se publica solo si alcanza el mínimo o se conserva el mix anterior. Loved pendientes, sin fallar |
| **YouTube Music degradado o `RateLimited`** | Breaker del presupuesto de fondo (§3.3.1). Los candidatos no resueltos se difieren; el mix se publica con lo que tenga si alcanza el mínimo, o se conserva el anterior. Un `fallo_transitorio` **nunca** marca un candidato como irresoluble |
| **Perfil sin señales tras una purga** | Vuelta a `insufficient` con el mismo estado y el mismo mensaje, sin caso especial |

### 11. "Guardar como playlist" (D-13)

- Crea en **Library** una playlist **normal y editable**, propiedad del usuario, con una **copia** —no una referencia— de los ítems del mix en el instante de guardar. Misma semántica de copia que la importación de Spotify (D-31).
- **La copia no dispara ninguna descarga.** Los ítems `metadata_only` se copian tal cual y siguen el flujo normal de D-09 si el usuario los reproduce (D-13, frontera 6 de ADR-0003).
- **No hay vínculo vivo.** Una regeneración posterior del mix **no** altera la copia. Se conserva un marcador de procedencia mínimo y privado (`created_from_mix_kind`, `created_at`) para trazabilidad, sin sincronización.
- Nombre por defecto propuesto por el servidor a partir del tipo de mix y la fecha, **editable** por el usuario.
- Artwork: mosaico generado según D-41 y ADR-0007, como cualquier otra playlist.
- La operación debe ser **idempotente frente a reintentos del cliente** (doble pulsación, reintento de red) según el mecanismo que fije ADR-0011: no puede producir dos playlists.
- El mix **sigue siendo de solo lectura** después de guardarse. Guardar no lo "desbloquea".

### 12. Configuración (todo lo numérico de este ADR)

Todos los valores de arranque de este ADR viven en **configuración de servidor** (D-36), no como constantes, y son **hipótesis sin datos**: objetivos y pesos de las seis dimensiones, umbrales 35/65, `readiness_hysteresis`, `readiness_eval_interval`, `readiness_probe_calls`, `seed_set_size`, `hop_decay`, `mix_target_items`, `mix_min_items`, restricciones de diversidad, `lastfm_calls_per_generation`, `mix_new_resolutions_per_run`, `deferred_candidates_max`, intervalos de regeneración por tipo, cuotas de las cuatro categorías de caché, umbrales 40/50 MB y `relink_grace_period`.

Añadidos por la revisión 2026-09-15 (§3.3), todos **propuestas iniciales, no invariantes**: `ytm_background_resolutions_per_hour` (120), `loved_bulk_resolution_min_share` (25 %), `regeneration_coalesce_window` (6 h), `initial_generation_jitter` (30 min), `mix_generation_concurrency` (2) y los parámetros de backoff del breaker de fondo de YouTube Music.

---

### Reconciliación tras restaurar (D-88, D-94)

Al reaplicar una **desvinculación** se **invalidan** los mixes, las recomendaciones y el perfil musical derivados de esa cuenta, y `personalizationReadiness` vuelve a **`insufficient`**. Es coherente con D-14: sin proveedor externo vinculado, la personalización se considera no disponible. (enmendado 2026-12-12, ver final)

**No se regenera nada durante la reconciliación.** El worker todavía no existe en esa fase (ADR-0010) y la generación consume presupuesto de API externa (D-67). La regeneración se reanuda con el arranque normal, **escalonada** como cualquier otra (§3.3), de modo que una restauración no provoca una tormenta de peticiones contra Last.fm ni contra YouTube Music.

Las operaciones de invalidación son **idempotentes y ejecutables sin el worker**, invocadas por la API del módulo (ADR-0003, frontera 13).

## Rationale

- **El motor tenía que ser de Melora porque no hay alternativa**: el endpoint de recomendaciones de Last.fm no existe. Aceptarlo por escrito evita que alguien lo busque de nuevo dentro de seis meses.
- **La restricción de diseño dominante no es la calidad del mix, son los presupuestos.** Por eso la decisión estructural es *cache-first + tope por ejecución + cursor con equidad*, y el algoritmo de ranking es deliberadamente convencional. Un ranking mejor con una política de red peor daría un producto peor.
- **La readiness compuesta responde a D-74 en su fondo, no en su forma**: no basta con no escribir "20 scrobbles"; hace falta que ninguna señal aislada pueda decidir, y que dos usuarios muy distintos puedan llegar por caminos distintos. Las seis dimensiones y los prerrequisitos duros son lo que produce esa propiedad.
- **El sesgo hacia identidades ya resueltas resuelve dos problemas con una sola palanca**: acota el coste contra YouTube Music (R5, el mayor riesgo operativo de D-13/D-14) y mejora el mix, porque una pista reproducible vale más que una que no lo es.
- **Un tope por usuario no protege a un proveedor compartido.** La credencial y el pacing de YouTube Music son de instancia (D-29, ADR-0002 §5), así que el único límite que de verdad protege al proveedor es uno de instancia. Repartirlo con el mismo esquema de D-67 evita tener dos teorías de equidad para dos presupuestos del mismo tipo.
- **Publicar de forma atómica y conservar el mix anterior** es la única manera de cumplir "prohibido el relleno" sin dejar la pantalla vacía cuando la red falla.
- **Separar físicamente la caché personal de la compartida** es lo que hace que desvincular a un usuario sea barato y correcto a la vez: purga completa de lo suyo, sin tirar el trabajo de la instancia.
- **No crear picks desde la generación** protege la única red de seguridad del matching (D-33) de convertirse en un buzón de trabajo que nadie pidió.

## Consequences

### Positive

- Home no llama a ninguna red externa: lee mixes persistidos. Cumple la recomendación oficial de Last.fm y hace la pantalla rápida y offline-tolerante.
- Los tres presupuestos tienen un número, un mecanismo de aplicación y una comprobación de capacidad, en vez de una intención.
- La carga de fondo sobre YouTube Music tiene un techo de instancia independiente del número de usuarios, de mixes y de loved tracks importados.
- `personalizationReadiness` es explicable: se persiste el desglose por dimensión, así que "por qué no tengo mixes" tiene respuesta.
- Apagar Last.fm o purgar sus datos no toca el motor (`lastfm.md` §11.6.D): es desconectar un adaptador.
- Las invariantes de privacidad son estructurales: sin señales de otros usuarios en el ranking, no hay canal lateral que auditar.
- Los mixes no consumen el presupuesto de 50 MB porque referencian `track_id`, lo que deja el presupuesto entero para las señales.
- Un cambio de `normalizer_version` invalida claves en vez de producir coincidencias erróneas silenciosas.

### Negative / trade-offs

- **Un mix recién creado se llena despacio** en instancias con catálogo pequeño, por el tope de resoluciones nuevas por tanda. Es visible para el usuario y es el precio de no saturar YouTube Music.
- **Con el tope global, el tiempo desde `ready` hasta el primer mix crece con el número de usuarios** que compiten a la vez, y una importación masiva de loved tracks puede tardar días en resolverse del todo. El usuario ve `initial_generation_pending` o loved pendientes, no un error.
- **Los umbrales se estrenan sin calibrar.** Un 65 demasiado alto deja a usuarios legítimos en warming; demasiado bajo produce mixes pobres, que es el fallo que D-49 quiere evitar. Solo se corrige con datos reales.
- **`warming` no produce nada visible**, así que para el usuario se parece mucho a `insufficient`. Es honesto pero puede percibirse como que la app no hace nada.
- La calidad del mix depende del grafo de similitud de Last.fm, que está sesgado hacia música anglosajona y popular. Melora no puede corregirlo y no debe fingir que lo corrige.
- **El presupuesto de caché y la calidad están en tensión directa**: una purga LRU agresiva enfría el grafo y traslada el coste al presupuesto de API. Con muchos usuarios, las dos restricciones se refuerzan en la peor dirección.
- Cuatro almacenes con contabilidad de bytes por categoría es más maquinaria de la que un motor de recomendaciones necesitaría si no existiera el cap contractual.
- Descartar candidatos ambiguos en silencio pierde pistas resolubles que un humano habría acertado. Se acepta a cambio de no contaminar el catálogo global ni inundar la cola de picks.
- La histéresis hace que el paso a `ready` pueda tardar hasta dos ciclos de evaluación (hasta 12 h) desde que las señales existen.

## Qué queda abierto

1. **Fuente de géneros de los tiles de Browse** — residuo de D-13, **sigue abierto** y también listado en ADR-0002 §6.4 y ADR-0003 §6.6. Este ADR sí añade una restricción que lo acota: D-13 exige que los tiles sean **independientes** de los mixes personalizados, y `user.getTopTags`/`tag.*` son datos de Last.fm por usuario o globales; usarlos ataría Browse a Last.fm y lo dejaría vacío para usuarios no vinculados. **La fuente debe ser no-Last.fm**, previsiblemente `MusicCatalogProvider`. Necesita su propia decisión.
2. **Nombres visibles definitivos de los seis tipos de mix** y su copy. Los identificadores internos de §5 son estables; los nombres, no.
3. **Refresco manual de un mix por el usuario.** No aparece en D-13 ni en los prototipos; sería comportamiento de producto nuevo y **no se inventa aquí**. Si se acepta, necesita límite por usuario y consumo contra su cuota de fondo y contra el tope global de §3.3.1.
4. **Si se muestra al usuario el desglose de readiness** ("te faltan artistas variados") o solo el estado. Hay una tensión real entre transparencia y empujar al usuario a scrobblear para desbloquear una función.
5. **Si debe existir un suelo de ítems disponibles por mix** (`min_available_items`). Hoy no existe: solo la bonificación de ranking sesga hacia lo reproducible. Un suelo mejoraría la primera impresión pero podría vaciar los mixes en instancias nuevas. Decisión de producto.
6. **Calibración** de objetivos, pesos, umbrales, ventanas y del tope global de resolución y su reparto con instancias reales. Igual que en ADR-0001 §10.1: **nunca** se usarán datos privados de usuarios como dataset; la observabilidad es de contadores agregados.
7. **Qué muestra exactamente Home en `insufficient` (incluido `not_linked`) y en `warming`** más allá de lo que autoriza D-49 (residuo de D-14, también listado en ADR-0003 §6.6). Es diseño de UI, no de motor.
8. **Política ante un `artist_key` que Last.fm corrige a otro artista** (`autocorrect`, R6): cuándo se reescribe la semilla del perfil y cuándo se conserva la original.
9. ~~**Efecto de un `merge` administrativo de `Track`** (ADR-0001 §9) sobre los mixes publicados que apuntan al id antiguo. `TrackAlias` lo resuelve en lectura; queda por decidir si además se reescriben los `mix_item` o se espera a la siguiente regeneración.~~ **Cerrado (2026-11-13, M24d, ADR-0043 decisión 5).** No hay `TrackAlias`: se resuelve en lectura con `merged_into_id`, de un salto. Los `mix_item` y los `recommendation_item` **no se reescriben**: se espera a la siguiente regeneración. Lo único que se vigila es que la superviviente no salga dos veces en un mix que ya contenía las dos.

## Conflictos detectados con artefactos existentes

Se registran aquí en lugar de resolverlos en silencio:

1. **`lastfm.md` §11.6.D y §11.5.C.1 contra D-14.** Ambos pasajes afirman que el motor debe conservar *"una ruta de funcionamiento solo con señales locales"* y que al desvincular se *"recalcula con señales locales"*. **D-14 y ADR-0002 §2.4 lo prohíben**: sin proveedor vinculado la capacidad es *no disponible* y no hay fallback local. **Manda D-14.** (enmendado 2026-12-12, ver final) La intención legítima de §11.6.D —que apagar Last.fm no obligue a rehacer el motor— se cumple igual: el motor sigue intacto, simplemente no tiene entrada.
2. **Vocabulario de estados — resuelto (revisión 2026-09-15).** La versión original de este ADR mapeaba la readiness a la tripleta provisional `not_linked | warming_up | available`. ADR-0009 §8 ya la ha sustituido por `insufficient`·`warming`·`ready`, con `not_linked` como `reason_code`. Este ADR adopta ese vocabulario en §4.3, §8 y §10. Queda una precisión que ADR-0009 no contradice pero conviene que registre: `state = ready` se emite al publicarse el primer mix, y hasta entonces se usa `reason_code = initial_generation_pending` (§3.3.4).
3. **Presupuesto de caché.** `lastfm.md` §11.2.D recomendaba **80 MB objetivo / 100 MB duro** (el cap del ToS). **D-64 fija 50 MB por instancia**, que es más estricto y por tanto seguro respecto al ToS. Este ADR aplica D-64 y reescala los umbrales a **40/50 MB**. La recomendación del documento de integración queda **superada**, no contradicha.
4. **Trazabilidad de decisiones — actualizado (revisión 2026-09-15).** D-63 a D-83 ya están registradas en `docs/discovery/open-questions.md` §0. **D-84 no lo está**: solo aparece citada en ADR-0005 §15. Hasta que el owner la registre, §3.3.1–§3.3.7 de este ADR son la única constancia de su alcance en cuanto a personalización.
5. **ADR-0012 — actualizado (revisión 2026-09-15).** El fichero ya existe. Contrastado con sus §5 (loved tracks), §6 (señales) y §7 (API Budget Manager), no hay contradicción con lo que este ADR consume. Sin embargo, ADR-0012 §5 no dice que la resolución de loved tracks consuma un presupuesto de YouTube Music; la dependencia se fija en §3.3.5 y debe reflejarse en ADR-0012.
6. **Proyección `DOWNLOADING` frente a D-83 (revisión 2026-09-15).** ADR-0005 §16.1 deriva `DOWNLOADING` y `MATCHING` del estado del job sin exigir relación del usuario, y ADR-0011 mantiene abierta como pregunta 13 la decisión que D-83 ya ha tomado. §3.3.7 aplica D-83 a los `mix_item`, pero la proyección común de TrackList vive en esos dos ADR, que deben corregirse.

## Validation / revisit trigger

Se revisa esta decisión si:

- la proporción de usuarios vinculados que permanecen en `warming` más de dos semanas supera un umbral tolerable — indicaría que 65 está mal calibrado o que alguna dimensión es inalcanzable en la práctica;
- el tiempo mediano entre el cruce a `ready` y el primer mix publicado, o la profundidad de la cola `loved_bulk`, crecen de forma sostenida, lo que indicaría que `ytm_background_resolutions_per_hour` o su reparto por clases están mal dimensionados;
- YouTube Music devuelve `RateLimited` de forma recurrente pese al tope global, lo que indicaría que el tope es demasiado alto o que el pacing interactivo necesita reserva propia;
- la caché compartida alcanza su cuota de 20 MB de forma sostenida con desalojo continuo, lo que confirmaría R11 (el cap, y no el rate limit, como techo real) y obligaría a elegir entre menos similares por artista o más llamadas;
- el error 29 aparece de forma recurrente pese al cursor y a los topes, lo que indicaría que el reparto 20/80 de D-67 no basta y que la personalización necesita una cuota absoluta propia;
- la tasa de candidatos descartados por banda Media/Baja supera ~30 %, lo que haría que los mixes fueran sistemáticamente más pobres que el material disponible y reabriría la pregunta de si conviene un pick opt-in desde el mix;
- aparece un segundo `RecommendationProvider`, lo que validaría o refutaría que el perfil, la readiness y el grafo de similitud sean modelables de forma agnóstica;
- Last.fm reintroduce recomendaciones personalizadas por API, lo que permitiría comparar el motor propio contra una referencia externa;
- se detecta cualquier señal derivada de la actividad de otros usuarios influyendo en un mix, o un `mix_item` que muestre `DOWNLOADING` a un usuario sin solicitud propia: sería un fallo de la frontera de privacidad de §9.2 o de D-83 y exigiría corrección inmediata, no revisión.

## Enmienda 2026-12-12 (D-462/D-463/D-464)

Disparador: desde ~2026-12-01 Last.fm exige Pro para leer (D-459). Decisiones: D-462 (ListenBrainz + MusicBrainz como
grafo de instancia; mixes para todo usuario con historial en Melora; **deroga D-14**), D-463 (aporta cada proveedor que
funcione, sin sumar puntuaciones; esquema unificado; radio y recomendaciones abiertas igual que los mixes) y D-464 (token
por entorno, regla de lectura, atribución, vacío en Inicio). Contexto en ADR-0002 E.11-E.12; diseño en
`docs/plans/listenbrainz-graph-provider.md`. Lo no mencionado sigue vigente. Se cumple además el disparador de revisión
«aparece un segundo `RecommendationProvider`».

1. **D-14 deja de condicionar este ADR** (cabecera, §2, conflicto 1). Mixes, radio y recomendaciones se generan para todo
   usuario con historial, tenga o no `lastfm_link = linked`; se quitan las siete puertas (las seis de ADR-0002 E.8 y
   `readiness_store.py:154`). Las señales locales entran al perfil sin proveedor vinculado. Sigue valiendo que no
   sustituyen al grafo de similitud, que es de instancia (Last.fm o ListenBrainz), no del usuario. El conflicto 1 se
   invierte: la ruta con sólo señales locales existe.
2. **§6.1 paso 4, derogado:** el aporte local **sí** genera expansión (`can_expand = True` también para lo local).
3. **§4.1 y §4.3, readiness:** la fila «No vinculado → no se generan mixes» deja de valer: la falta de vínculo ya no es
   puerta. Las semillas del evaluador son la unión de `personalization_signal` y `listen`, respetando
   `use_listening_history`; no hace falta ninguna señal de Last.fm (deroga ADR-0035 punto 8). `expandability` y
   `tag_coverage` se cuentan en cualquier proveedor legible, sin sumar pesos; el prerrequisito duro de `expandability`
   sigue. `reason_code` se deriva al servir, sin migrar el CHECK; el valor concreto para un usuario sin vínculo lo fija
   la pieza S8b del plan. «Vincular Last.fm» deja de ser el destino de Inicio y radio: Last.fm pasa a ser una opción.
   Usuario sin historial (o con el historial apagado) y sin Last.fm: Inicio muestra un mensaje explicado en el lugar de
   los mixes (D-464.4).
4. **§8.1 y §8.3, desvincular:** ya **no borra mixes**; se regeneran con lo que funcione. Sí siguen borrándose los datos
   **de Last.fm** del usuario (señales importadas, loved importados, diferidos y demanda de Last.fm), porque son datos de
   esa cuenta; la readiness se recalcula con lo que quede (historial local y el grafo de instancia). Consecuencia de
   D-462.2, decidida por el orquestador.
5. **§9.7, purga de instancia de Last.fm:** borra del grafo compartido sólo `provider = 'lastfm'`; lo de ListenBrainz
   no se toca. Los mixes y `mix_candidate_resolution` se siguen borrando y se regeneran con lo que funcione; ya no deja
   a todos en `not_linked`.
6. **§10, fila «Sin proveedor vinculado»:** derogada.
7. **Reconciliación tras restaurar:** su justificación («coherente con D-14») cae. Reaplicar una desvinculación ya no
   invalida los mixes, igual que el punto 4.
8. **Grafo de dos proveedores (§2, §3, §6.1, §7.2):** las tablas del grafo pasan a `graph_*` con `provider`; las
   puntuaciones de proveedores distintos nunca se suman ni se comparan; similares y material se intercalan por rango, y
   la duración es la del proveedor del candidato o, si falta, la de otro legible (plan §1.1, §1.2).
   `lastfm_cache_usage` sigue contando sólo Last.fm.
