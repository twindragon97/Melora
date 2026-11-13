# ADR-0001: Identidad canónica de música y deduplicación de la pool global

- Status: Accepted
- Date: 2026-09-12
- **Revisión 2026-09-12:** incorpora **D-60** (Downtify como baseline de comportamiento del matching de v1, especificado de forma autosuficiente en `docs/specifications/matching-baseline.md`; corpus propio de evaluación **aplazado**; **nunca** datos privados de usuarios como dataset) y el hecho verificado por `integration-researcher` de que **ninguna fuente de v1 entrega ISRC**. Esta revisión **corrige un error de hecho** sobre el scoring de Downtify (§6.0), **alinea** la escalera de resolución (§5) y las bandas de confianza (§6) con el baseline, y añade los **riesgos de reimplementación** (§11).
- **Revisión 2026-09-15 (D-83, D-84; revisión final de consistencia del Architecture Gate):** (1) **§7 separa el estado global de adquisición de la disponibilidad compartida**: `Track.availability` pierde el valor `acquiring`, porque una disponibilidad idéntica para todos revelaba que otro usuario estaba descargando la pista; en la proyección compartida "en vuelo" colapsa en "no disponible", y el estado en vuelo solo existe en Acquisition (visible con permiso administrativo) y en la relación propia del solicitante (ADR-0005 §16.1, D-83); (2) **§5.1 nombra la transición explícita `CandidateMatch` → `ConfirmedCanonicalMapping`** (D-84.3); (3) **§2, §8 y *Consequences* precisan que `content_sha256` deduplica bytes publicados, no identidad, y no sobrevive a un remux** (D-84.5, ADR-0008 §4.6.2); (4) **§8 elimina el pseudocódigo `ensurePlayable(track_id, user_id)`** y remite a la firma canónica y al pipeline `EnsureAvailability` de ADR-0005 §3 (D-84.8). Secciones afectadas: §2, §5.1 (nueva), §7, §8 y *Consequences*.
- **Revisión 2026-10-14 (D-142):** la selección explícita de un resultado externo de la búsqueda añade el peldaño RS a la escalera (§5) y una cuarta vía de confirmación sin `CandidateMatch` (§5.1, `matched_manual` sin expediente), y hace único `(youtube_music, video_id)` en `track_recording`, que hasta ahora solo tenía un índice normal (migración `0011`); ver ADR-0020.
- Cierra: **DT-Q7** (identidad canónica de pista), señalada en `docs/discovery/open-questions.md` §0.1 como "la primera decisión de arquitectura".
- Decisiones vinculantes que lo condicionan: **D-02** (comprobar la pool antes de descargar; contrato de proveedor), **D-03** (pool global compartida frente a estado privado), **D-08** (discografía completa: metadatos conocidos ≠ audio disponible), **D-16** (fuentes de audio no-YouTube en el futuro), **D-33** (matching automático con confianza alta, "Needs your pick" si no), **D-38** (like sin audio), **D-41** (artwork deduplicado, independiente del audio), **D-44** (loved tracks resueltos sin descargar), **D-60** (baseline de matching y calibración aplazada), **D-83** (estado global de adquisición ≠ estado visible para el usuario), **D-84** (candidato ≠ mapeo confirmado; hash ≠ identidad; pipeline `EnsureAvailability`).
- Decisiones que dependen de este ADR: D-09, D-31, D-34, D-45, D-47.
- **Especificación de referencia del resolvedor: `docs/specifications/matching-baseline.md`.** Ese documento es normativo para el comportamiento del matching (entrada, normalización, etapas de búsqueda, filtros duros, score, selección, errores, umbral de duración, bandas y "Needs your pick"). Este ADR fija el **modelo de identidad**; el baseline fija el **algoritmo**. Ante divergencia de detalle, manda el baseline y este ADR se corrige.
- Cumplimiento de licencia: este documento describe **hechos y heurísticas** observados en Downtify (`docs/discovery/downtify-map.md` §6 y §8, `docs/specifications/matching-baseline.md`) y especifica un algoritmo propio. **No se copia ni se traduce código GPL** (D-01).

## Context

La invariante central de Melora es una pool de audio global compartida con estado privado por usuario. Eso convierte la identidad de pista en un problema de corrección, no de comodidad:

- D-02 obliga a comprobar la pool **antes** de descargar, así que hace falta una respuesta determinista a "¿ya tenemos esta canción?" **antes** de tener sus bytes.
- Un match incorrecto no afecta a un usuario: contamina la pool de **todos** (D-33: "ante una duda razonable Melora prefiere preguntar").
- D-38, D-41 y D-44 exigen que exista una pista con metadatos y artwork pero **sin audio**. La identidad no puede derivarse del archivo.
- D-08 exige distinguir en la UI "lo que conocemos" de "lo que se puede reproducir".
- `server.md` prohíbe explícitamente equiparar `title + artist` con identidad y exige distinguir reediciones, remasters, versiones en directo, variantes explicit/clean y duraciones distintas.

Downtify no resuelve nada de esto: deduplica por **nombre de archivo renderizado**, con la opción desactivada por defecto (`overwrite_existing_files: True`), no persiste ningún mapeo Spotify id ↔ videoId y **no obtiene ISRC** (`downtify-map.md` §5 y §8). Su propia docstring lo admite: "Matching is by rendered filename, not by track id".

**Añadido en la revisión 2026-09-12 (D-60).** Que Downtify no tenga identidad canónica **no significa que no tenga algoritmo de matching**: lo tiene, está documentado por completo en `docs/specifications/matching-baseline.md` y el owner lo ha fijado como **baseline de comportamiento de v1**. La regla de producto es: **no cambiar el comportamiento base sin datos que lo justifiquen**, y todo añadido de Melora debe ser configurable y desactivable para poder volver al baseline y comparar. Este ADR distingue por tanto dos cosas que antes mezclaba: el **modelo de identidad** (propio de Melora, sin equivalente en Downtify) y el **resolvedor de candidatos** (baseline heredado + añadidos deliberados).

**Sin ISRC en v1 (hecho verificado por `integration-researcher`).** Ninguna fuente de v1 entrega ISRC: **ni** el proveedor de importación de Spotify (scraping del embed + GraphQL paginado, `matching-baseline.md` §1.2), **ni** YouTube Music vía `ytmusicapi`. No existe ninguna identidad canónica compartida entre ambas fuentes: **todo el matching de v1 es texto + duración**.

## Options considered

1. **Cadena `title + artist` normalizada (de facto, Downtify).** Rechazada: colisiona original con remix, live, remaster, radio edit y versión clean, exactamente lo que `server.md` prohíbe.
2. **Id de proveedor como clave primaria** (`videoId` de YouTube o track id de Spotify). Rechazada: el mismo tema tiene N videoIds (audio oficial, vídeo, re-subidas), los ids desaparecen cuando se borra el vídeo, y ata el dominio a un proveedor concreto, lo que contradice D-02 y D-16.
3. **ISRC como clave primaria.** Rechazada como clave: ninguna de las dos fuentes de v1 lo entrega de forma fiable, y el ISRC no es ni único por grabación ni estable entre reediciones. Se conserva como **señal de alto peso** cuando aparezca.
   - **Corrección 2026-09-12:** la redacción anterior ("no lo entrega *de forma fiable*") era demasiado suave. Verificado por `integration-researcher`: **en v1 el ISRC no está disponible en absoluto**, ni de forma fiable ni de forma poco fiable, en ninguna de las dos fuentes. Todo lo que este ADR construye sobre ISRC (nivel R1, campo `Track.isrc`) es **estructura latente para el futuro, no un camino ejecutable en v1**.
4. **Fingerprint acústico (Chromaprint/AcoustID).** Rechazada en v1: exige el audio ya descargado, lo que contradice frontalmente D-02 (comprobar la pool antes de descargar), D-38 y D-44 (identidad sin audio); añade una dependencia y un servicio externo al despliegue self-hosted. El modelo deja sitio para añadirlo después como verificación posterior a la descarga.
5. **Elegida:** identificador interno opaco + grafo de identidades externas + **descriptor de variante estructurado** + escalera de resolución con umbrales, y "Needs your pick" cuando la confianza no basta.

## Decision

### 1. Tres planos explícitamente separados

| Plano | Entidad | Qué es | Qué NUNCA es |
|---|---|---|---|
| Identidad lógica | `Track`, `Artist`, `Album` | La grabación/versión concreta, con id interno opaco y estable | No es un archivo ni un id de proveedor |
| Asset concreto | `AudioAsset` | Un fichero de audio real en la pool, con sus datos técnicos | No define la identidad; es intercambiable y sustituible |
| Metadata externa | `ExternalIdentity` (+ payload de proveedor) | Cómo llama cada proveedor a esa identidad | No es la verdad del catálogo; es una arista hacia un proveedor |

Consecuencia directa: **una `Track` puede existir con `AudioAsset = null`** (estado `metadata sí / artwork sí / audio no`, D-38, D-41, D-44) y un `AudioAsset` puede ser reemplazado (mejor calidad, corrección administrativa) sin que cambie ningún dato privado del usuario.

### 2. Modelo canónico (conceptual, no ejecutable)

`Track` (identidad de **grabación/versión**, no de "obra")
- `id` (UUID opaco, generado por Melora, inmutable)
- `title` (título base normalizado para mostrar), `title_normalized` (clave de búsqueda)
- `primary_artist_id`, artistas vía `TrackArtist`
- `variant` (`VariantDescriptor`, ver §3), `variant_key` (cadena determinista derivada)
- `duration_ms_canonical` (mejor estimación conocida), `isrc` (nullable; **siempre null en v1**, ver §5 R1)
- `artwork_id` (nullable), `metadata_source_provenance`
- `availability` (derivado y **compartido**, ver §7; **no** contiene estado de adquisición), `created_at`, `merged_into_id` (nullable, ver §9)

`Artist`: `id`, `name`, `name_normalized`, `disambiguation`, `artwork_id`, identidades externas.
`Album` (**edición/release**, no "grupo de canciones"): `id`, `title`, `title_normalized`, `primary_artist_id`, `release_date`, `release_type` (album/single/ep/compilation), `edition` (standard/deluxe/remaster/…), `total_tracks`, `artwork_id`.
`AlbumTrack`: `album_id`, `track_id`, `disc_no`, `track_no`. **Relación N:M deliberada**: la misma grabación puede aparecer en el álbum original y en un recopilatorio. Un remaster es otra grabación → otra `Track`.
`TrackArtist`: `track_id`, `artist_id`, `role` (`primary` | `featured` | `remixer` | `performer`), `position`.

`AudioAsset`
- `id`, `content_sha256` (**único**; hash del **fichero publicado**, calculado después del remux de ingesta; deduplica bytes almacenados y **nunca** es identidad de pista, §8 nivel 3, ADR-0008 §4.6.2), `storage_ref`, `byte_size`
- `container`, `codec`, `bitrate_bps`, `sample_rate_hz`, `channels`, `duration_ms_measured`
- `source_kind` (`youtube_music` | `local_library` | …, D-16), `source_ref` (p. ej. videoId), `acquired_at`, `acquired_by_source_id`
- `state` (`downloading` | `validating` | `available` | `quarantined` | `missing` | `superseded`). `downloading` y `validating` son estado **interno** de Media y **no** se proyectan a la disponibilidad compartida (§7).
- `TrackAsset`: `track_id`, `asset_id`, `is_primary`, `bound_by` (`auto` | `admin`), `bound_at`. Permite reasignar sin perder historia (D-33: los administradores pueden corregir después).

`Artwork` (D-41, campos ya fijados por el owner)
- `id`, `source`, `source_url`, `local_storage_reference`, `hash`, `mime_type`, `width`, `height`, `kind` (`cover` | `artist` | `generated_mosaic`), `persistence` (`temporary_ttl` | `persistent`)
- Referenciado por `Track`, `Album`, `Artist`, `Playlist`. **Nunca una copia por pista.**

`ExternalIdentity`
- `entity_type` (`track` | `album` | `artist`), `entity_id`
- `provider` (`youtube_music` | `spotify` | `lastfm` | futuros), `provider_entity_type`, `provider_id`
- `confidence` (`asserted` | `matched_auto` | `matched_manual`), `first_seen_at`, `last_verified_at`, `payload_snapshot` (opcional, para auditar)
- **Únicos:** `(provider, provider_entity_type, provider_id)` apunta como máximo a una entidad; una entidad puede tener **N** identidades del mismo proveedor (varios videoIds para la misma grabación).
- Junto con `TrackAsset`, es el plano de los **mapeos confirmados** (`ConfirmedCanonicalMapping`, §5.1).

`MatchCandidateSet` / `PendingResolution` (ver §8): `id`, `request_kind` (`user_play` | `import` | `loved_sync` | `admin`), `requested_by_user_id`, `source_reference`, `candidates[]` (cada uno con score interno, banda High/Medium/Low, **desglose por componente** y razones), `discarded_candidates[]` (candidato + motivo del filtro duro que lo eliminó), `resolved_by_stage`, `state` (`awaiting_pick` | `resolved` | `dismissed` | `expired`). **No requiere ningún job de descarga.** La forma exacta del registro es la del contrato mínimo de `matching-baseline.md` §14. Es el plano de los **candidatos** (`CandidateMatch`, §5.1): nada de lo que contiene es todavía identidad.

### 3. `VariantDescriptor`: la pieza que hace que la identidad sea correcta

Estructura fija derivada del título, del proveedor y del álbum:

| Campo | Valores | Origen |
|---|---|---|
| `version_type` | `original`, `radio_edit`, `extended`, `remix`, `live`, `acoustic`, `instrumental`, `remaster`, `demo`, `edit`, `cover`, `rerecording` | parseo del título + metadatos |
| `explicitness` | `explicit`, `clean`, `unknown` | flag del proveedor |
| `version_label` | texto normalizado del calificador (`"kygo remix"`, `"live at wembley 1985"`) | paréntesis/corchetes del título |
| `remaster_year` | año o null | título/álbum |
| `is_official_audio` | bool | tipo de ítem de YouTube Music (`ATV` frente a vídeo) |

`variant_key = sha1(version_type + "|" + normalize(version_label) + "|" + explicitness + "|" + remaster_year)`.

**Regla dura e innegociable: dos candidatos con `variant_key` distinto NUNCA se deduplican automáticamente**, aunque coincidan título, artista y duración. `explicit` y `clean` son variantes distintas, igual que original y remaster. Una diferencia de variante solo puede unificarse con una acción administrativa explícita (§9).

`is_official_audio` es **preferencia**, no identidad: un mismo `Track` puede tener un asset procedente del audio oficial y, más tarde, uno mejor.

**Relación con el baseline (D-60).** El `VariantDescriptor` es un **añadido deliberado de Melora [MEL]**: Downtify no tiene noción de variante. Lo que sí tiene es una lista de *palabras calificadoras de versión* (`live`, `remix`, `cover`, `karaoke`, `acoustic`, `unplugged`, `demo`, `instrumental`, `tribute`) que aplica sobre la "cola sobrante" del título (`matching-baseline.md` §2.3–§2.4). Consecuencias heredadas que este ADR asume y documenta:

- `remaster`/`remastered`, `radio edit`, `extended`, `deluxe`, `version`, `mono`/`stereo` **no** son calificadores en el baseline: se toleran como cosméticos. Melora **los extrae igualmente** al `VariantDescriptor` (para poder cambiar de política sin reimplementar) pero **por defecto los trata como cosméticos**, como el baseline (`matching-baseline.md` §10.3, §10.5, §10.6).
- Una consecuencia directa y aceptada: `version_type = remaster` se **registra** pero no separa identidad por defecto. Que un remaster sea "otra grabación" (§2, `AlbumTrack`) se sostiene cuando la fuente lo declara como release distinto; no se infiere del sufijo del título.
- `explicitness` **no existe en el baseline** (`matching-baseline.md` §10.4): Downtify no lo consulta nunca. Que en Melora sea parte de `variant_key` es un añadido **[MEL]**, y por eso la penalización por desacuerdo explicit/clean es penalización y degradación de banda, **nunca** descarte duro (el dato falta a menudo).

### 4. Normalización (especificación propia)

Determinista, versionada (`normalizer_version`), aplicada por igual a catálogo local y a candidatos de proveedor:

1. Unicode NFKC, minúsculas, colapso de espacios, comillas y guiones unificados.
2. Se **extraen** (no se borran) los segmentos entre `()` `[]` y tras ` - ` que casen con el léxico de variantes → alimentan `VariantDescriptor`.
3. Se eliminan marcadores de plataforma sin valor semántico: `official video`, `official audio`, `lyric video`, `hq`, `hd`, `full album`, `m/v`, `visualizer`.
4. `feat.`/`ft.`/`con` → se extraen a artistas `featured`, no forman parte de `title_normalized`.
5. Se conserva el texto residual como `title_normalized`; se genera además `title_tokens` para similitud.
6. Artistas: normalización análoga, `&`/`and`/`,`/`x` como separadores, alias conocidos persistidos en `ExternalIdentity`.

**Léxico negativo** (hecho reutilizable observado en Downtify `_NEGATIVE_KEYWORDS`, reimplementado): `karaoke`, `instrumental`, `cover`, `tribute`, `sped up`, `slowed`, `nightcore`, `8d`, `reverb`, `ai cover`. Un candidato que los contenga y cuyo origen no los pida queda **descartado**, no penalizado.

**Precisiones del baseline (D-60), normativas para el implementador:**

- Todo lo anterior es **añadido de Melora [MEL]**. El baseline normaliza con **tres** operaciones (casefold, colapso de espacios, recorte) para títulos y con **minúsculas** para artistas, sin NFKC, sin acentos, sin apóstrofes ni guiones unificados (`matching-baseline.md` §2.1–§2.2). Esa pobreza es la causa de los falsos negativos FN-1…FN-6 del baseline, y corregirla es una mejora esperada, **no** un cambio de comportamiento base.
- El léxico negativo del baseline es **condicional y asimétrico**: solo descarta si el término aparece en el título del candidato **y no** en el título de origen. Melora conserva esa condicionalidad, añade **frontera de palabra** y aplica la lista sobre el título **normalizado** (`matching-baseline.md` §5.2).
- **Un candidato descartado por léxico negativo no desaparece en silencio**: sigue disponible como opción manual en "Needs your pick", con el motivo del descarte. Esto es requisito de D-33 y sustituye al "queda descartado" seco de la redacción original.

### 5. Escalera de resolución de identidad

Se ejecuta siempre en este orden y se detiene en el primer nivel concluyente:

| Nivel | Señal | Resultado | Origen |
|---|---|---|---|
| **R0** | `ExternalIdentity(provider, provider_id)` ya conocido | **Match determinista.** Sin score, sin ambigüedad. | **[MEL]** — Downtify no persiste ningún mapeo (`downtify-map.md` §8) |
| **R1** | `isrc` presente en ambos lados **y** `variant_key` compatible **y** `\|Δduración\| ≤ 4 s` | Match de confianza alta | **[MEL]**, **inactivo en v1**: ninguna fuente entrega ISRC |
| **R2** | Catálogo local: candidatos por similitud trigram de `title_normalized` + solapamiento de artistas | Scoring (§6) contra la pool existente → reutiliza `Track` | **[MEL]** — el baseline no tiene catálogo propio que consultar |
| **R3** | Proveedor de catálogo (`MusicCatalogProvider`, ADR-0002): búsqueda de candidatos **según las etapas A–E del baseline** | Scoring (§6) → Alta ⇒ `Track` nueva o existente; Media/Baja ⇒ `Needs your pick` | **[OBS]** en su estructura, **[MEL]** en sus correcciones |
| **R4** | Sin candidatos que pasen los gates | `no_match`: se registra, se informa, **no se inventa** una pista | **[OBS]** |

**R3 en detalle: el baseline es normativo** (`matching-baseline.md` §3.2). Las etapas son, en orden: **A** top result sin filtro (5 candidatos), **B** filtro de canciones (10), **C** filtro de vídeos (10, solo si B vino vacía), **D** primer aceptable de la lista ya obtenida, **E** rescate por tracklist de álbum. Melora conserva las cinco etapas y las corrige en tres puntos, todos **[MEL]** y configurables:

1. **No cortocircuitar en A.** Se **fusionan** los conjuntos A y B (deduplicados por identificador de vídeo) antes de puntuar, en vez de devolver el primer aceptable de A. Motivo: la etapa A gana con frecuencia con un vídeo suelto sin álbum que puntúa mejor que la pista de álbum correcta (FP-5, FP-8 del baseline).
2. **Conservar los N mejores**, no solo el ganador: "Needs your pick" necesita una lista que enseñar, y el baseline la descarta.
3. **La etapa E verifica artista y duración.** En el baseline es la ruta más permisiva: acepta la primera pista del tracklist cuyo título coincida, **sin comprobar artistas, duración ni palabras negativas** (`matching-baseline.md` §3.3, §9.11, FP-7). Melora la conserva —resuelve casos reales que la búsqueda de texto no encuentra— pero le aplica los mismos gates duros que al resto y **nunca** permite que su resultado sea banda Alta sin verificación de artista.

**Cortocircuito previo a R3 (baseline §1.3), con matiz de seguridad:** si la entrada ya trae un identificador de vídeo, el baseline lo usa sin verificar nada. En Melora **un identificador de vídeo propuesto por un cliente no es autoritativo**: pasa por los mismos gates de título/artista/duración antes de asociarse a una identidad del catálogo global. Solo un identificador que ya viva en `ExternalIdentity` (R0) o que provenga de una elección manual registrada (`matched_manual`) es autoritativo.

La resolución de identidad es **independiente de la descarga** (§0.1, tensión 2). Su salida es siempre una de: `MATCHED(track_id)`, `NEEDS_PICK(candidate_set_id)`, `NEW_TRACK(track_id)` o `NO_MATCH(reason)`. A efectos del contrato de `matching-baseline.md` §14, `NO_MATCH` se subdivide además en `sin_candidatos`, `fallo_transitorio` y `metadatos_insuficientes`: **un fallo de proveedor nunca es un `no_match`** (§11, riesgo 4).

#### 5.1 `CandidateMatch` ≠ `ConfirmedCanonicalMapping`: transición explícita (D-84) — NUEVO (2026-09-15)

Los dos planos ya estaban separados estructuralmente en §2. Esta subsección les pone nombre y reúne en un solo sitio la única forma de pasar de uno a otro, que antes estaba repartida entre §5, §6.3 y §9.

| Plano | Registro (§2) | Qué afirma | Quién puede usarlo |
|---|---|---|---|
| **`CandidateMatch`** | cada candidato de un `MatchCandidateSet` / `PendingResolution`, con score, banda, desglose y razones | "podría ser esta pista" | "Needs your pick", auditoría y recalibración. **Nunca** R0, **nunca** la clave de convergencia de un job (§8), **nunca** la reproducción |
| **`ConfirmedCanonicalMapping`** | `ExternalIdentity` (con `confidence`) y `TrackAsset` (con `bound_by`) | "es esta pista" | R0 (§5), convergencia de jobs (§8), reproducción |

Un `CandidateMatch` solo se convierte en `ConfirmedCanonicalMapping` por una de estas tres vías:

1. **Automática**, **solo en banda Alta** (§6.3) y dentro de la misma variante (§3) ⇒ `ExternalIdentity(confidence = matched_auto)`; el `MatchCandidateSet` pasa a `resolved`.
2. **Manual**, vía **"Needs your pick"** ⇒ `ExternalIdentity(confidence = matched_manual)`; el conjunto pasa a `resolved`. Es el único camino para las bandas Media y Baja. El pick de fuente de ADR-0005 §10 desemboca en el mismo registro.
3. **Administrativa**, mediante rebind, merge o split (§9), con permiso y auditoría; corrige un mapeo ya confirmado (`TrackAsset.bound_by = admin`).

Un candidato que no pasa por ninguna de las tres vías **sigue siendo candidato** (`awaiting_pick`, `dismissed` o `expired`) y **no produce identidad**, por alto que sea su score. Confirmar es idempotente: repetir la misma elección no crea una segunda `ExternalIdentity` (único `(provider, provider_entity_type, provider_id)`, §2) ni reabre el conjunto.

### 6. Scoring, gates duros y umbrales

#### 6.0 Corrección de hecho (revisión 2026-09-12)

**Downtify SÍ tiene un score explícito.** Si alguna redacción anterior de este ADR daba a entender lo contrario —al describir su matching solo como "dedup por nombre de archivo"—, queda corregida aquí. El baseline (`matching-baseline.md` §6.1) documenta la fórmula exacta, que es una **distancia** (gana el mínimo), no una puntuación acotada:

1. **Base — duración:** `|Δduración|` en segundos si ambas se conocen y ninguna es 0; **constante 5** si falta cualquiera de las dos.
2. **Ajuste por álbum** (solo si ambos lados declaran álbum): **−25** si los álbumes se consideran equivalentes, **+15** si no; **sin ajuste** si el candidato no trae álbum.
3. **Ajuste por título base exacto:** **−2** si el texto anterior al primer paréntesis coincide.
4. **Gana la puntuación más baja**; en caso de empate gana el primero en el orden de relevancia del proveedor.

Consecuencia que hay que retener: **acertar el álbum vale 40 segundos de duración** (25 de premio frente a 15 de castigo). El álbum es, con mucho, la señal dominante cuando se conoce.

Lo que Melora **conserva** de esa heurística: que el álbum es una señal fuerte y que la duración es la señal de base. Lo que **cambia**, y por qué:

| Aspecto | Baseline **[OBS]** | Melora **[MEL]** | Motivo |
|---|---|---|---|
| Escala | distancia sin acotar, menor gana | **0–100 por componentes, mayor gana** | Una distancia sin cota no se puede mapear a Alta/Media/Baja (D-33) |
| Unidades | mezcla segundos con constantes | componentes homogéneos | Explicabilidad y calibración |
| Duración ausente | constante 5 (mejor que un desvío real de 6 s) | contribuye **0** y **nunca banda Alta** | Premiar candidatos incompletos es un falso positivo conocido (FP-6) |
| Peso del álbum | 40 s equivalentes | componente acotado a 10 puntos, con umbral de duración por encima | Evitar que el álbum rescate una toma en directo o una regrabación (FP-4) |
| Explicabilidad | solo logs | desglose por componente **persistido** | "Needs your pick" y la corrección administrativa son inútiles sin el porqué |

#### 6.1 Gates duros

Si falla uno, el candidato se descarta; no se compensan con puntuación. **Orden y semántica normativos en `matching-baseline.md` §5.**

1. **Solapamiento de artistas** **[OBS]**: al menos un artista normalizado en común (o alias conocido). Matiz heredado que hay que respetar: si la lista de artistas de origen está **vacía**, el gate se satisface por vacuidad. Matiz **[MEL]**: la partición de artistas combinados ("A & B" como una sola entrada) se aplica **siempre**, no solo en la ruta de álbum, corrigiendo FN-4.
2. **Coincidencia de título** **[OBS]**: regla de equivalencia del baseline (§2.3) — igualdad normalizada, o **prefijo** (no contención) con el más corto de **≥ 4 caracteres**, y la cola sobrante sin calificador sustantivo de versión.
3. **Duración** **[MEL]**: **el baseline no tiene ningún umbral de duración; Melora sí.** Valores normativos en `matching-baseline.md` §13.1, que **sustituyen al `|Δ| ≤ 10 s`** que proponía la redacción anterior de este ADR:

   | Δ (segundos) | Efecto |
   |---|---|
   | Δ ≤ 3 | sin efecto; contribuye al máximo del componente |
   | 3 < Δ ≤ 15 | permitido, pero **degrada la banda al menos a Media** |
   | Δ > 15 | **descarte duro**, salvo excepción |
   | duración desconocida en cualquiera de los dos lados | **nunca banda Alta**; contribuye 0 |

   **Excepción:** si ambos lados declaran la misma etiqueta sustantiva que justifica la diferencia (extended, live, remix con el mismo remixer), el descarte duro sube a **60 s** y el resultado **no puede ser Alta**. El valor de 15 s es una **hipótesis sin datos** y debe vivir en configuración (§10 abierto 1).
4. **Léxico negativo** (§4), con frontera de palabra y conservando la condicionalidad del baseline. El descartado sigue ofreciéndose en "Needs your pick" con su motivo.
5. **Compatibilidad de variante** **[MEL]**: `version_type` y `explicitness` no pueden contradecirse (`live` frente a `original` es contradicción; `unknown` no lo es). El desacuerdo explicit/clean **penaliza y degrada**, no descarta.

#### 6.2 Score compuesto

**Escala normativa: 0–100, mayor es mejor**, calculado **solo sobre candidatos que pasen los gates duros**, con desglose por componente persistido. La tabla de componentes y puntos es la de `matching-baseline.md` §6.3 (núcleo del título 0–30 · artistas 0–25 · duración 0–25 · álbum 0–10 · etiquetas de versión −40…+10 · explicit/clean 0 o −15 · audio oficial 0 o +5).

> **Sustitución explícita (2026-09-12):** esta escala **sustituye** al "score compuesto 0..1" con pesos 0.35/0.25/0.20/0.10/0.07/0.03 que proponía la redacción anterior de este ADR. No es un cambio de intención —los componentes y su orden de importancia son los mismos— sino la unificación en una sola escala con el documento de referencia, para que no existan dos especificaciones del mismo número. Los pesos siguen siendo **hipótesis de partida sin datos**.

#### 6.3 Bandas de confianza (D-33)

**Sustituyen** a los umbrales `auto_accept ≥ 0.86` / `needs_pick 0.55–0.86` / `no_match < 0.55` de la redacción anterior, reexpresados en la escala 0–100 y con las degradaciones obligatorias del baseline (`matching-baseline.md` §13.2):

| Banda | Condición |
|---|---|
| **Alta** | score ≥ 80 **y** núcleo de título idéntico **y** solape de artista **y** Δ ≤ 3 s **y** etiquetas de versión compatibles **y** sin desacuerdo explicit/clean **y** ningún segundo candidato a menos de 5 puntos con etiqueta sustantiva distinta |
| **Media** | score 55–79, o score alto con alguna degradación activa |
| **Baja** | score < 55, o ningún candidato superó los gates duros |

**Degradaciones obligatorias** (bajan de Alta sea cual sea el score): duración desconocida; desacuerdo explicit/clean; candidato encontrado solo por la ruta de álbum; candidato procedente de la búsqueda de vídeos; álbum de origen conocido y álbum del candidato distinto.

Solo la banda **Alta** produce asociación automática. **Media** y **Baja** van a "Needs your pick" sin bloquear el resto de la cola (D-33).

**Desempate determinista** (el baseline depende del orden de relevancia del proveedor, que es opaco y cambiante, y por eso **no es determinista entre ejecuciones**): score descendente → audio oficial → menor Δ duración → álbum coincidente → orden original del proveedor.

**El score nunca se expone como porcentaje** (D-33). La API devuelve la banda `high` / `medium` / `low` y las razones legibles del match. Cada decisión se persiste (score, componentes, `normalizer_version`, versión del algoritmo) para poder auditar y recalibrar.

**Modo baseline.** El sistema debe poder ejecutarse con el umbral de duración desactivado y la banda forzada a Alta, para comparar su comportamiento con el del baseline sobre los mismos datos. Es un requisito de D-60 ("no se cambia arbitrariamente el comportamiento antes de tener datos que lo justifiquen"), no una curiosidad.

### 7. Disponibilidad compartida frente a estado global de adquisición (D-08, D-38, D-83)

> **Corrección 2026-09-15 (D-83).** La versión anterior incluía en `Track.availability` el valor `acquiring` ("existe un job de adquisición activo para esa `Track`"). Esa disponibilidad es **compartida e idéntica para todos los usuarios**, así que exponía a cualquiera que otro usuario estaba descargando la pista. Se separan dos conceptos que no son lo mismo.

**(a) Disponibilidad compartida — `Track.availability`.** Es **derivada**, nunca un campo editable a mano, **idéntica para todos los usuarios**, y es la única disponibilidad que puede viajar con los metadatos del catálogo compartido. Depende **solo del audio de la pool**, nunca de jobs ni de solicitudes:

| Estado | Condición |
|---|---|
| `metadata_only` | No hay `TrackAsset` con asset `available`, **exista o no un job de adquisición en vuelo** |
| `available` | Hay un asset `available` enlazado y presente |
| `unavailable` | El asset enlazado está `missing` o `quarantined` |

**Regla: en la proyección compartida, "en vuelo" colapsa en "no disponible".** Una pista que se está descargando para otros usuarios es, para la disponibilidad compartida, indistinguible de una que nadie ha pedido. `available`, en cambio, es visible para todos, porque que el audio exista en la pool no revela quién lo pidió.

**(b) Estado global de adquisición.** Es el estado del job no terminal de `(track_id, variant_key)` (ADR-0005 §2). Vive **solo** en Acquisition (`acquisition_job`). **No** es un campo de `Track`, **no** se deriva hacia Catalog, y los estados internos `downloading`/`validating` de `AudioAsset` (§2) tampoco salen de Media. Solo es visible:

- para **administradores con permiso de gestión de descargas** (`downloads.queue.read`), junto con la atribución (D-45);
- para un **usuario normal, únicamente a través de su propia solicitud**: el estado en vuelo solo existe en la relación propia del solicitante con el job, dentro de la proyección por usuario de ADR-0005 §16.1.

Consecuencia de D-83: un usuario sin solicitud propia y sin audio en la pool ve la pista **no disponible**, con acción Download, aunque exista un job en curso para otros. Si la pide, **se añade como solicitante del job existente, sin job nuevo**, y a partir de ese momento ve su progreso.

`metadata_only` es un estado **normal y esperado**, no un error (D-38, D-41, D-44).

### 8. Comprobación y deduplicación de la pool global (D-02)

Se separan dos preguntas que Downtify confunde: *¿qué pista es?* (identidad, §5) y *¿su audio ya está en la pool o hay que conseguirlo?* (adquisición).

```
resolveIdentity(sourceDescriptor) -> MATCHED | NEEDS_PICK | NEW_TRACK | NO_MATCH   # §5
```

> **Corrección 2026-09-15 (D-84).** La versión anterior mostraba aquí un pseudocódigo `ensurePlayable(track_id, user_id)` que **no coincidía** con la firma de ADR-0005 §3 (le faltaban `variant_key`, `origin`, `bulk_id` y `on_failed`). Se elimina para que exista **una sola firma canónica**. La comprobación de la pool, la creación de la solicitud o la adhesión a un job existente y el pick de fuente forman el pipeline único e idempotente **`EnsureAvailability`**, cuya única entrada y firma canónica están en **ADR-0005 §3**. Este ADR aporta a ese pipeline la etapa de identidad (§5 y §5.1) y la clave de convergencia (`track_id` + `variant_key`, abajo).

**Cuatro niveles de deduplicación, en orden de autoridad:**

1. **Por identidad externa (R0)** — `(provider, provider_id)` único. Determinista.
2. **Por identidad canónica (R1–R3)** — el resultado de la escalera; solo deduplica en banda **Alta**.
3. **Por bytes almacenados (`AudioAsset.content_sha256` único)** — deduplica **bytes**, **no identidad**. El hash se calcula sobre el **fichero publicado**, después del remux de ingesta (ADR-0008 §4.6.2): si dos videoIds distintos acaban en un fichero publicado byte a byte idéntico, la pool guarda **un** blob con dos `source_ref`. **No sobrevive a un remux**: dos remux distintos de la misma esencia pueden producir bytes distintos y, por tanto, **dos blobs**. Eso es un desperdicio de disco que detecta y purga el mantenimiento, no un fallo de identidad. El hash **nunca** se usa para decidir si Melora "ya tiene" una pista: eso lo deciden los niveles 1–2 y la clave `track_id` + `variant_key`.
4. **Por artwork (D-41)** — `Artwork` se deduplica por `(source, source_url)` y por `hash` de contenido; las pistas de un álbum comparten fila. Política de TTL, persistencia y limpieza en ADR-0007 (D-59).

**Idempotencia (D-09, D-31, D-34):** la clave de convergencia de un job es `track_id` + `variant_key`, que es también la **deduplicación funcional** de la pool; el hash del nivel 3 no interviene. N peticiones de N usuarios sobre la misma `Track` producen **un** job con N `JobRequester`. Cancelar solo retira la asociación del que cancela (D-35). La atribución vive en el job, **nunca** en `Track` ni en `AudioAsset` (D-03, D-45, D-47), y tiene retención propia (ADR-0005 §14, D-58).

### 9. Correcciones administrativas: rebind, merge, split (D-33)

Operaciones explícitas, con permiso, auditadas y reversibles en la medida de lo posible:

- **Rebind:** cambiar el `AudioAsset` primario de una `Track`. No toca datos privados.
- **Merge:** `Track A → Track B` cuando se demuestra que son la misma grabación. Se reescriben las referencias privadas (likes, ítems de playlist, historial, loved-sync) hacia `B` respetando restricciones de unicidad, `A.merged_into_id = B.id` y se conserva una fila `TrackAlias` para que los ids antiguos de la API sigan resolviendo.

> **2026-10-17 (M9, D-175, ADR-0023 §3).** Una playlist **sí** puede contener
> dos veces la misma pista. Al fusionar `A → B`, los ítems de playlist se
> reescriben de A a B conservando todos (id, posición, `added_at`): no hay
> unicidad que respetar en `playlist_item`. La restricción de unicidad de
> este punto sigue valiendo para likes y demás relaciones únicas.
>
> **2026-10-18 (M10, ADR-0024 §5).** Los likes son relación única
> `(user_id, track_id)`. Al fusionar `A → B`, cada like de A se reescribe a B
> y, si el usuario ya tenía like en B, se conserva **uno** con
> `liked_at = LEAST(a, b)`, en la misma transacción (`INSERT … SELECT … ON
> CONFLICT DO UPDATE SET liked_at = LEAST(…)` y después `DELETE` de los de
> A). `track_like.track_id` es `ON DELETE RESTRICT`: el merge tiene que
> hacerlo explícitamente. Si M24 trae merge de álbumes o artistas, la misma
> regla vale para los álbumes guardados y los artistas seguidos.
>
> **2026-11-13 (M24d, ADR-0043).** Al implementarlo cambian dos cosas de este
> punto:
>
> - **No hay `TrackAlias`.** Los ids antiguos resuelven con `merged_into_id`,
>   comprimido a un salto, como ya hace `artwork`. Una tabla aparte duplicaría
>   esa columna sin un caso que la pida.
> - **El historial no se reescribe.** `listen` se lee con un salto
>   (`COALESCE(merged_into_id, id)`) y sigue siendo solo inserción. Lo mismo
>   vale para `mix_item` y `recommendation_item`, que además se sustituyen al
>   regenerar. Lo que sí se reescribe son las relaciones únicas y visibles:
>   likes, ítems de playlist, love de Last.fm y lo guardado.
>
> El merge de artistas existe desde M24d-2, con la regla de los likes para los
> artistas seguidos. Los álbumes siguen fuera.

- **Split:** separar identidades fusionadas por error; genera una `Track` nueva y deja las referencias privadas en la original salvo reasignación explícita.
- Toda corrección queda en un log de auditoría con actor, motivo y estado anterior.

**Ningún merge automático entre `variant_key` distintos.** Lo automático solo ocurre en banda Alta y dentro de la misma variante.

La corrección administrativa **es la única red de seguridad de v1**, porque sin ISRC ni huella acústica el matching descansa en texto y duración. Corregir una asociación afecta a la identidad del catálogo global, no solo a la copia de un usuario (`matching-baseline.md` §13.3.6).

### 10. Procedencia de metadatos

Cada campo de catálogo guarda su origen y su `last_verified_at`. El proveedor primario (v1: YouTube Music, D-32) escribe; los enriquecedores **rellenan huecos sin sobrescribir** (concepto observado en Downtify `enrich_from_match`, reimplementado). Si Spotify aporta datos durante una importación, entran como `ExternalIdentity` + relleno de huecos, **nunca** como verdad que machaque el catálogo, para que la caída del scraper (D-40) no degrade el catálogo.

Regla heredada del baseline que se conserva íntegra: **el enriquecimiento nunca cambia de vídeo**. Si ya hay un candidato elegido y solo faltan álbum o carátula, la búsqueda de enriquecimiento acepta únicamente la fila cuyo identificador coincide con el ya elegido (`matching-baseline.md` §1.3.3, §11.13). Esto impide que enriquecer desvíe la identidad hacia un karaoke mejor posicionado.

### 11. Riesgos conocidos de la reimplementación (D-60)

El baseline es un punto de partida con fallos **documentados**. Reimplementarlo sin estas cuatro correcciones reproduce falsos positivos y falsos negativos ya conocidos. Son riesgos de implementación, no hipótesis:

1. **El peso del álbum es la señal dominante.** Acertar el álbum vale 40 segundos de duración (§6.0). Copiar ese peso **sin el umbral de duración** de §6.1 reproduce FP-4 (una toma en directo del mismo álbum gana porque el premio de álbum domina) y FP-1/FP-2 (radio edit y extended en lugar del corte de álbum, que son probablemente los falsos positivos más frecuentes del baseline). El umbral de duración **[MEL]** no es un adorno: es lo que sostiene el peso del álbum.
2. **La ruta de rescate por álbum (etapa E) no verifica artista.** Acepta la primera pista del tracklist cuyo título coincida, sin comprobar artistas, duración ni palabras negativas. En un álbum de varios artistas o en un recopilatorio mal resuelto devuelve **otra grabación** (FP-7). Melora conserva la etapa —es una idea valiosa que resuelve casos reales— pero le aplica los gates duros y le prohíbe la banda Alta (§5, corrección 3).
3. **Tratar la duración ausente como valor fijo premia a los candidatos incompletos.** La constante 5 del baseline hace que un candidato **sin duración declarada** gane a uno correcto que difiera 6 segundos (FP-6). En Melora, duración desconocida contribuye **0** y **excluye la banda Alta** (§6.1 gate 3).
4. **Convertir un fallo de red en "no encontrado" envenena cualquier métrica de calidad.** El baseline captura la excepción del buscador y continúa con lista vacía, de modo que una caída momentánea de YouTube Music es indistinguible de una canción inexistente (`matching-baseline.md` §8.2, FN-9). Además de perder pistas resolubles, **corrompe toda medición futura**: la tasa de "no encontrado" deja de significar nada y cualquier calibración hecha sobre esos datos estaría sesgada. Melora separa los modos de fallo: `sin_candidatos` es un resultado del dominio; `fallo_transitorio` es un fallo de infraestructura con backoff, circuit breaker y estado pendiente, y **nunca** marca una pista como irresoluble.

Riesgos secundarios que el implementador debe tener presentes: el conjunto de candidatos del baseline es **diminuto** (5 o 10), su resultado **no es determinista entre ejecuciones** porque depende del orden de relevancia opaco del proveedor, y la consulta se construye **sin limpiar el título**, de modo que un sufijo como "- Remastered 2023" degrada la relevancia de la propia búsqueda (FN-10).

## Rationale

- Cumple literalmente D-02: la pool se comprueba con identidad lógica **antes** de tocar la red de descarga, porque R0/R2 no necesitan el audio.
- Cumple `server.md`: la variante es parte de la clave, así que remaster, live, radio edit y explicit/clean no colapsan nunca entre sí.
- Cumple D-33 en su parte más importante: ante ambigüedad, **preguntar** es el comportamiento por defecto, porque el coste de un error se reparte entre todos los usuarios de la instancia.
- Cumple D-38/D-41/D-44 sin casos especiales: la identidad no depende del fichero, así que "metadatos sí, artwork sí, audio no, liked true" es un estado normal del modelo.
- Cumple D-16: `AudioAsset.source_kind` admite `local_library` sin tocar la identidad, y R0 funciona igual con identificadores de otras fuentes.
- Cumple D-60: el resolvedor parte del comportamiento observado de Downtify, ya documentado de forma autosuficiente, y solo se aparta de él en los puntos donde el propio baseline tiene un fallo documentado o donde una decisión del owner (D-33) lo exige. Cada desviación está marcada **[MEL]** y es desactivable.
- Evita las dos trampas de Downtify que sí son estructurales: dedup por nombre de fichero (colisiones y duplicados) y ausencia de mapeo persistente proveedor ↔ pista (retrabajo en cada ejecución).

## Consequences

### Positive
- Una respuesta determinista y barata a "¿ya la tenemos?" sin descargar nada.
- La pool nunca guarda dos veces un mismo fichero publicado byte a byte (hash de contenido), aunque el matching se equivoque de videoId. **No** garantiza un único blob por grabación: dos remux de la misma esencia pueden diferir en bytes (§8, nivel 3); la unicidad por pista la da `track_id` + `variant_key`.
- Los errores de matching son **corregibles** sin perder datos privados (merge/rebind con alias).
- El algoritmo es auditable: cada decisión guarda score, componentes y versión.
- Añadir un proveedor nuevo es añadir aristas `ExternalIdentity`, no migrar el catálogo.
- Al haber una sola especificación del algoritmo (`matching-baseline.md`), el implementador no necesita abrir `downtify/`, lo que además refuerza el cumplimiento de D-01.

### Negative / trade-offs
- Más "Needs your pick" que en Downtify (que simplemente falla o acierta por suerte). Es deliberado (D-33) y aumenta la fricción de la primera importación grande.
- **Sin ISRC en ninguna fuente de v1**, la identidad descansa por completo en texto y duración: habrá falsos negativos (misma grabación duplicada como dos `Track`). Se mitiga con merge administrativo, no se elimina. El nivel R1 queda como estructura latente sin uso.
- El `VariantDescriptor` depende del parseo de títulos, que es ruidoso en contenido de YouTube; algunas variantes quedarán como `unknown` y, por regla, forzarán pregunta en vez de dedup.
- `merge` obliga a reescribir referencias privadas: operación transaccional no trivial, con riesgo de colisión de unicidad (misma pista dos veces en una playlist) que hay que resolver explícitamente. (Para playlists, resuelto por ADR-0023 §3: no hay colisión.) (Para likes, regla en ADR-0024 §5.)
- Mantener candidatos y scores persistidos ocupa espacio y debe tener retención.
- Los umbrales y pesos se estrenan **sin calibrar**, porque el corpus queda aplazado (D-60). Se compensa con el banco de regresión determinista de `matching-baseline.md` §15.2.2, que sí puede escribirse hoy, y con observabilidad agregada.

## Qué queda abierto

1. **Valores definitivos de umbrales y pesos.** **Actualizado 2026-09-12 (D-60):** el corpus propio de evaluación queda **aplazado** por decisión del owner hasta tener implementación y casos reales; ya no es un compromiso pendiente de negociar. Lo que sí es exigible desde ya: (a) umbrales y pesos viven en **configuración**, no como constantes; (b) el **banco de regresión determinista sin red** de `matching-baseline.md` §15.2.2 acompaña a la implementación; (c) **nunca se usarán datos privados de usuarios como dataset** —ni bibliotecas, ni playlists, ni historial, ni loved tracks, ni las elecciones concretas de "Needs your pick"—; (d) la observabilidad en producción es de **contadores agregados**, como alarma de deriva, no como material de entrenamiento.
2. **Obtención de ISRC.** **Actualizado 2026-09-12:** verificado que **no está disponible en ninguna fuente de v1**. Queda abierto si se añade un enriquecedor externo (p. ej. MusicBrainz) en fase posterior; requeriría su propio ADR.
3. **Fingerprint acústico** como verificación *posterior* a la descarga (detectar que dos assets son el mismo audio o que el audio no corresponde a la pista): fuera de v1, el modelo lo admite.
4. **Retención** de `MatchCandidateSet` resueltos/descartados y de los logs de decisión.
5. **Política de sustitución de asset** (si aparece una fuente mejor, ¿se reemplaza el asset primario?). Relacionado con D-36/D-39, se cierra en el ADR de adquisición.
6. **Semántica de re-sincronización de playlist importada** frente a reordenado manual (residuo de D-31 y D-10); depende de esta identidad pero se decide en el ADR de importación.
7. **Residuos heredados de `matching-baseline.md` §17** que este ADR no cierra: si "Needs your pick" caduca y qué pasa con una tarea que nadie resuelve (ADR-0005 §10 fija `pick_ttl` para el pick de fuente; falta el de identidad), cuántos candidatos se muestran (propuesta 3–5) y si se muestran los descartados, y qué ocurre cuando el vídeo asociado desaparece de YouTube Music.

## Validation / revisit trigger

Se revisa esta decisión si:
- la tasa de `needs_pick` en importaciones reales supera ~20 % de las pistas, o
- aparecen duplicados en la pool (dos `Track` `available` que resultan ser la misma grabación) por encima de un umbral tolerable, o
- se detecta contaminación: un `AudioAsset` enlazado a la `Track` equivocada llegando a usuarios, o
- alguna fuente empieza a entregar ISRC fiable, lo que permitiría activar R1 por encima de las heurísticas, o
- se adopta una fuente lossless o local (D-16), que cambiaría la política de asset primario, o
- el modo baseline y el modo Melora divergen de forma sistemática en una dirección inesperada sobre datos reales, lo que indicaría que algún añadido **[MEL]** está mal calibrado, o
- se retoma el corpus de evaluación aplazado por D-60, momento en el que los umbrales de §6 se fijan con datos en vez de con hipótesis.
