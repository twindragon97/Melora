# Matching baseline — especificación funcional de Melora

> **Estado:** especificación de arquitectura (D-33, D-60). Fase: previa a implementación.
> **Objetivo:** que `server-engineer` pueda implementar el resolvedor de identidad *pista de Spotify → vídeo de YouTube Music* **sin abrir el código de Downtify**. Si una regla de este documento obliga a consultar `downtify/`, el documento tiene un hueco: repórtalo.

## Nota legal (D-01) — innegociable

- Downtify es **GPL-3.0**. MeloraServer no será GPL. Por tanto: **estudiar el comportamiento sí, copiar o traducir el código no.**
- Este documento es una **descripción funcional** escrita desde cero. No contiene código de Downtify ni transcripciones línea a línea.
- Las referencias tienen formato `ruta:símbolo` y sirven solo como **trazabilidad de la observación**, no como invitación a copiar.
- Las listas de términos (§5.2, §2.4) se documentan como **datos funcionales imprescindibles** para reproducir el comportamiento, no como expresión creativa. Aun así, Melora las trata como **punto de partida a revisar**, no como copia a preservar.
- Quien implemente esto **no debe tener `downtify/` abierto** mientras escribe código.

## Cómo leer las marcas

| Marca | Significado |
|---|---|
| **[OBS]** | Comportamiento **observado** en Downtify 2.11.0. Es el baseline. |
| **[MEL]** | **Añadido deliberado de Melora.** No existe en Downtify. Requiere decisión o calibración. |
| **[GAP]** | Downtify **no hace nada** en ese punto y eso es un problema conocido. |

Regla de oro del owner: **no cambiar el comportamiento base sin datos que lo justifiquen.** Todo lo marcado **[MEL]** debe ser configurable y debe poder desactivarse para volver al baseline.

---

## 1. Input

### 1.1 Qué entra

El matching recibe **un único objeto de pista** (el "song dict" canónico) y devuelve **un identificador de vídeo de YouTube Music** más la fila de resultado que lo respalda.

Campos del objeto de entrada y **quién los usa realmente** *(evidencia: `downtify/providers.py:find_match`, `downtify/providers.py:_pick_best`)*:

| Campo | Origen | ¿Lo usa el matching? |
|---|---|---|
| `name` (título) | Spotify | **Sí.** Construye la consulta y es **filtro duro**. |
| `artists[]` (lista) | Spotify | **Sí.** Construye la consulta y es **filtro duro**. |
| `album_name` | Spotify | **Sí.** Solo para puntuar, y como llave del último recurso por tracklist. |
| `duration` (segundos) | Spotify | **Sí, solo para puntuar.** Nunca descarta. **[GAP]** |
| `explicit` (bool) | Spotify | **No. Se ignora por completo.** **[GAP]** |
| `year` / `release_date` | Spotify | No. |
| `track_number`, `album_track_total` | Spotify (álbumes) | No. |
| `cover_url`, `url`, `artist` (string unido) | Spotify | No. |
| `song_id` | Spotify | No en el matching; sí en la cola. |
| `source` | interno | **Sí, como cortocircuito** (ver 1.3). |

### 1.2 De dónde viene

Del proveedor de importación de Spotify (scraping del embed + GraphQL paginado; ver `docs/discovery/downtify-map.md` §5). Consecuencias que condicionan todo el algoritmo:

- **No hay ISRC.** Ni en el embed ni en el GraphQL usados. No existe ninguna identidad canónica compartida entre Spotify y YouTube Music. **Todo el matching es texto + duración.** **[OBS]**
- La duración viene de Spotify en milisegundos y se normaliza a **segundos enteros**.
- En playlists resueltas por el embed (camino degradado), los artistas se obtienen **partiendo un subtítulo por comas**, lo que puede producir nombres sucios o incompletos.
- **[MEL]** Melora **debe** conservar en su modelo interno los identificadores de Spotify y, si en algún momento consigue ISRC por otra vía, usarlo como atajo de identidad *antes* de cualquier heurística de texto. Hoy no está disponible.

### 1.3 Cortocircuitos antes de buscar

*(evidencia: `downtify/downloader.py:Downloader.download`, líneas 420-441)*

1. Si el objeto ya trae un identificador de vídeo explícito, **no hay matching**: se usa ese vídeo.
2. Si la fuente es YouTube, el propio identificador de la pista **es** el vídeo.
3. Si hay vídeo conocido pero faltan álbum o carátula, se hace una búsqueda **solo para enriquecer metadatos**, y se acepta únicamente la fila cuyo identificador de vídeo coincide exactamente con el ya elegido. Nunca cambia de vídeo. *(`downtify/providers.py:find_match_for_video`)*
4. Si no hay título **ni** artistas, se aborta de inmediato sin llamar a la red.

**[MEL]** El punto 1 es una **superficie de confianza**: en Downtify el cliente puede mandar un identificador de vídeo arbitrario y el servidor lo descarga sin verificar nada. En Melora, un identificador de vídeo propuesto por un cliente **no es autoritativo**: debe pasar por la misma validación de título/artista/duración antes de asociarse a una identidad del catálogo global.

---

## 2. Normalización

Esta es la sección donde más se aleja Downtify de lo que uno esperaría. **La normalización es mínima.**

### 2.1 Normalización de textos libres (títulos y álbumes) **[OBS]**

*(evidencia: `downtify/providers.py:_norm_compact_title`)*

Solo se aplican **tres** operaciones, en este orden:

1. Conversión a texto.
2. **Plegado de mayúsculas** (casefold, no un simple `lower`: "ß" se convierte en "ss").
3. **Colapso de cualquier secuencia de espacios en blanco a un solo espacio**, y recorte de extremos.

**Lo que NO se hace, y hay que asumirlo como cierto:**

| Operación | ¿Se hace? | Consecuencia directa |
|---|---|---|
| Quitar acentos / normalización Unicode (NFKC/NFKD) | **No** | "Café" ≠ "Cafe". Falso negativo. |
| Unificar apóstrofes (`'` vs `’`) | **No** | "Don't" ≠ "Don’t". **Falso negativo muy frecuente.** |
| Unificar guiones (`-` vs `–` vs `—`) | **No** | "Song - Live" ≠ "Song – Live". |
| Quitar puntuación | **No** | "Hello!" ≠ "Hello". |
| Quitar o normalizar paréntesis y corchetes | **No** (en la comparación general) | "(Live)" ≠ "- Live". Ver §10. |
| Quitar "feat." del título | **No** en la comparación | Se tolera solo por la regla de prefijo (§2.3). |
| Quitar artículos, emojis, marcas tipo "★" | **No** | Cualquier adorno del título rompe la igualdad exacta. |

### 2.2 Normalización de artistas **[OBS]**

*(evidencia: `downtify/providers.py:_artists_overlap`)*

Aún más pobre: **solo minúsculas** (`lower`, no casefold), y comparación por **igualdad exacta de cadena completa** entre conjuntos.

- No se quitan acentos, ni puntuación, ni espacios dobles.
- No se unifica "&" con "and", ni "feat." dentro del nombre.
- No hay comparación parcial ni por prefijo: "Tyler, The Creator" ≠ "Tyler The Creator".
- **Asimetría notable:** los títulos usan `casefold` y los artistas `lower`. Es una inconsistencia real del baseline.

### 2.3 Regla de equivalencia de nombres (el corazón del algoritmo) **[OBS]**

*(evidencia: `downtify/providers.py:_names_match`, reutilizada por `_titles_match` y `_albums_match`)*

Dados dos nombres ya normalizados según §2.1:

1. Si alguno está vacío → **no coinciden**.
2. Si son **idénticos** → coinciden.
3. En caso contrario, se toma el **más corto** y el **más largo**:
   - si el más corto tiene **menos de 4 caracteres** → **no coinciden** (evita que "U" case con "Unplugged");
   - si el más largo **no empieza exactamente** por el más corto → **no coinciden** (**no hay contención**: "Storm" no casa con "A Perfect Storm");
   - se toma la **cola** (el sufijo del más largo que sobra) y, si esa cola contiene alguna **palabra calificadora de versión** (§2.4) **como palabra completa**, → **no coinciden**. Si no la contiene → **coinciden**.

Es decir: **se toleran sufijos cosméticos** ("(Deluxe)", "(Remastered 2023)", "(Anniversary Edition)", "(Radio Edit)", "(feat. X)") y **se rechazan sufijos que indiquen otra grabación**.

La regla es **simétrica**: da igual cuál de los dos nombres sea el de Spotify.

### 2.4 Palabras calificadoras de versión **[OBS]**

Se buscan **con frontera de palabra** dentro de la cola sobrante:

`live`, `remix`, `cover`, `karaoke`, `acoustic`, `unplugged`, `demo`, `instrumental`, `tribute`.

*(evidencia: `downtify/providers.py:_VERSION_QUALIFIER_WORDS`, `_VERSION_QUALIFIER_RE`)*

Notas de semántica exacta:
- La frontera de palabra evita el falso positivo clásico: "Storm (Olive Edition)" **sí** coincide con "Storm", porque "Olive" no es la palabra "live".
- **No están** en la lista: `remaster`/`remastered`, `radio edit`, `edit`, `extended`, `mix`, `club`, `version`, `mono`, `stereo`, `deluxe`, `bonus`, `sped up`, `slowed`. Todos ellos se consideran **cosméticos** y se toleran. Esto es deliberado en Downtify, y es también una fuente de falsos positivos (§12).

### 2.5 Tratamiento de "feat." (existe, pero **no** donde importa) **[OBS] [GAP]**

Downtify tiene dos utilidades de artista invitado, y es crítico saber **dónde se aplican**:

- **Extraer el invitado del título:** detecta un sufijo final `(feat. X)`, `[ft. X]`, `(featuring X)` (paréntesis o corchetes, sin distinguir mayúsculas) y añade X a la lista de artistas. *(`downtify/providers.py:_extract_title_featuring_artist`)*
- **Partir un nombre combinado:** si YouTube Music devuelve **un solo** artista con forma "Principal feat. Invitado", lo parte en dos, **pero solo si el prefijo coincide con un artista ya conocido del álbum**. Separadores reconocidos: `" feat. "`, `" feat "`, `" featuring "`, `" ft. "`, `" ft "`, `" & "`. *(`downtify/providers.py:_split_combined_featuring_artist`, `_FEATURING_ARTIST_SEPARATORS`)*

**El detalle que hay que retener:** ninguna de las dos se ejecuta durante el filtrado de candidatos. Se usan al **construir objetos de pista** a partir de resultados (`_result_to_song`) y al expandir **tracklists de álbum** (`_album_track_song`). El filtro duro de artistas compara la lista **cruda** que devuelve YouTube Music. Por tanto, si YouTube Music entrega "A & B" como un único artista y Spotify dice `["A", "B"]`, **el candidato correcto se descarta**.

### 2.6 Normalización propuesta para Melora **[MEL]**

Melora debe implementar un normalizador **en dos niveles**, porque el baseline mezcla ambos:

- **Nivel "estricto"** (para detectar que dos cosas son *la misma grabación*): plegado de mayúsculas + Unicode NFKC + unificación de apóstrofes y guiones a una forma canónica + colapso de espacios. Conserva puntuación estructural (paréntesis) porque hace falta para el parser de calificadores.
- **Nivel "laxo"** (para comparar el *núcleo* del título): partiendo del estricto, además se eliminan acentos, se quita toda la puntuación y se eliminan los bloques de calificador ya extraídos.

Y un **parser de calificadores** **[MEL]** que, en lugar de mirar "la cola sobrante", extraiga de forma estructurada del título: *núcleo* + *lista de etiquetas* (live, remix + nombre del remixer, acoustic, remaster + año, radio edit, extended, demo, instrumental, karaoke, cover, feat. + invitados). Debe reconocer las tres sintaxis habituales: `Título (Etiqueta)`, `Título [Etiqueta]` y `Título - Etiqueta`. Esto resuelve de un golpe la fragilidad principal del baseline (§10).

Normalización de artistas **[MEL]**: plegado + NFKC + supresión de puntuación + unificación de "&"/"and"/"+" + partición por separadores de artista invitado, **siempre**, no solo en la ruta de álbum. La comparación debe ser por **conjunto de artistas normalizados**, con coincidencia parcial permitida (ver §6.3).

---

## 3. Búsqueda

### 3.1 Construcción de la consulta **[OBS]**

Una sola forma: **todos los nombres de artista unidos por espacios, después el título**, y recorte de extremos. *(evidencia: `downtify/providers.py:find_match`)*

- No se limpia el título antes de buscar: sufijos como "- Remastered 2023" viajan dentro de la consulta y **degradan la relevancia** del buscador de YouTube Music. Es una causa reconocida de fallos.
- No se entrecomilla nada ni se usa sintaxis de operadores.
- Con muchos artistas, la consulta se alarga y empeora la relevancia.
- Si la consulta queda vacía, se aborta.

### 3.2 Orden de intentos **[OBS]**

La secuencia es fija y **no hay reintentos con variantes de consulta**. La misma cadena se usa en todas las etapas.

| # | Etapa | Llamada | Límite | Se detiene si… |
|---|---|---|---|---|
| A | **Top result** | búsqueda **sin filtro** | 5 | algún candidato pasa los filtros y puntuación → **devuelve ya**. |
| B | **Canciones** | búsqueda con filtro de canciones | 10 | algún candidato pasa → devuelve. |
| C | **Vídeos** | búsqueda con filtro de vídeos | 10 | **solo se ejecuta si B devolvió una lista vacía**, no si B devolvió resultados que fallaron los filtros. |
| D | **Primero aceptable** | ninguna llamada nueva; recorre la lista de B (o C) | — | el primer candidato que pase **título + artista** (sin palabras negativas, sin duración, sin álbum). |
| E | **Tracklist del álbum** | búsqueda con filtro de álbumes (20) + lectura del álbum | — | se encuentra una pista del álbum cuyo título coincide. |

Racional documentado de la etapa A: la búsqueda sin filtro es la **única** que incluye la tarjeta "Top result" de YouTube Music, y a veces resuelve pistas que el estante de canciones **omite por completo**.

**Consecuencia importante:** la etapa A puede ganar con un candidato peor que uno que existía en B, porque **nunca se llega a mirar B** si A produce algo aceptable. El algoritmo **no** fusiona los conjuntos de candidatos.

### 3.3 Último recurso por álbum (etapa E) **[OBS]**

*(evidencia: `downtify/providers.py:_find_match_via_album`, `_album_browse_id_from_search`)*

1. Requiere **título y nombre de álbum** no vacíos; si falta el álbum, se rinde.
2. Construye pistas de título de álbum: el álbum del candidato (si lo hubiera) y el álbum de Spotify, deduplicados sin distinguir mayúsculas.
3. Busca álbumes con la consulta "artista principal + títulos de álbum", límite 20. El **artista principal** es el primero de la lista de Spotify.
4. Acepta un álbum **solo si el título del resultado, normalizado, es exactamente igual** a alguna de las pistas de título. Aquí **no** se aplica la tolerancia de prefijo de §2.3: es igualdad estricta. Un álbum devuelto como "X (Deluxe)" cuando se buscaba "X" **no se acepta**.
5. Lee la lista completa de pistas del álbum y devuelve la **primera** cuyo título pase la regla de equivalencia (§2.3).
6. El resultado se **cachea** por "artista principal + título de álbum".

**Lo que la etapa E NO comprueba:** artistas, duración y palabras negativas. Es la ruta más permisiva de todo el algoritmo.

> **Corregido el 2026-10-03 (D-108).** Son **dos** saltos sin verificar, no
> uno: el punto 4 acepta el álbum comparando **solo el título** -- el artista
> va en la consulta pero nunca se comprueba en el resultado --, así que un
> álbum homónimo de otro artista entra entero y todas sus pistas pasan a ser
> candidatas. Tampoco se mira `isAvailable`, que Downtify sí comprueba en la
> ruta de playlists. D-108 verifica los dos saltos; los datos necesarios ya
> vienen en estas dos respuestas, así que no cuesta ninguna llamada extra.

### 3.4 Reintentos y tolerancia a fallos **[OBS] [GAP]**

- **No hay reintentos propios, ni backoff, ni jitter, ni timeout propio.** Cada llamada al buscador va envuelta en un captura-todo: si falla, se registra y se **continúa con una lista vacía**, como si no hubiera resultados.
- **Un fallo de red es indistinguible de "no existe la canción".** Una caída momentánea de YouTube Music produce el mismo resultado que una pista inexistente: la pista se marca como error.
- Los reintentos que existen en el sistema son los internos del descargador, y actúan **después** del matching, no durante él.

**[MEL]** Melora debe separar los dos modos de fallo (§8.4): "no encontrado" es un resultado del dominio; "proveedor caído" es un fallo transitorio que merece reintento con backoff y **no** debe marcar la pista como irresoluble.

**[MEL]** Variantes de consulta que Melora debería probar antes de rendirse (ninguna existe en el baseline):
1. artistas + núcleo del título **sin calificadores**;
2. artista principal solo + título completo;
3. artista principal + núcleo del título;
4. título entre comillas + artista principal.

Cada variante añade coste de red: limitar a 2 variantes adicionales como máximo y solo cuando el intento previo no produjo ningún candidato que pasara los filtros duros.

---

## 4. Candidatos

### 4.1 Qué se obtiene **[OBS]**

Filas de resultado del cliente de YouTube Music. Los campos que el algoritmo lee son:

| Campo | Uso |
|---|---|
| identificador de vídeo | obligatorio; sin él, el candidato se descarta |
| título | filtros y puntuación |
| lista de artistas (objetos con nombre e identificador de canal) | filtro duro de artista |
| álbum (objeto con nombre e identificador) | puntuación y enriquecimiento |
| duración (en segundos o como texto "m:ss"/"h:mm:ss") | puntuación |
| tipo de resultado (`song`, `video`, `album`, `artist`…) | filtro previo en la etapa A |
| tipo de vídeo (audio oficial vs videoclip) | **solo** en la expansión de álbumes, **no** aquí |
| marca de explícito | se copia a los metadatos; **no** se usa para decidir |
| año, miniaturas | enriquecimiento |

Parseo de duración textual: "m:ss" y "h:mm:ss"; cualquier otra forma o texto no numérico produce **0**, que el algoritmo interpreta como "duración desconocida". *(evidencia: `downtify/providers.py:_parse_duration`)*

### 4.2 Cuántos **[OBS]**

- Etapa A: **5**, de los cuales solo se conservan los de tipo canción o vídeo (la tarjeta superior puede ser un artista o un álbum, y entonces se descarta).
- Etapas B y C: **10** cada una, y son excluyentes entre sí en la práctica.
- Etapa E: hasta 20 álbumes y después **todas** las pistas del álbum elegido.

El universo real de candidatos por pista es, por tanto, **muy pequeño: 5 o 10**. Cualquier discusión sobre "elegir bien" está limitada por lo estrecho que es este conjunto.

### 4.3 Propuesta Melora **[MEL]**

Fusionar los conjuntos A y B (deduplicados por identificador de vídeo) **antes** de puntuar, en vez de cortocircuitar en A, y conservar **los N mejores candidatos** (no solo el ganador) porque "Needs your pick" (§13.3) necesita una lista que enseñar. Downtify descarta esa información: solo devuelve uno.

---

## 5. Filtros (descartes duros)

Se aplican **en este orden** a cada candidato, dentro de la fase de puntuación. Cualquiera que falle elimina al candidato por completo; no resta puntos. *(evidencia: `downtify/providers.py:_pick_best`)*

### 5.1 Sin identificador de vídeo **[OBS]**
Descarte inmediato.

### 5.2 Palabras negativas **[OBS]**

Términos observados (datos funcionales, no expresión creativa — ver nota legal):

`karaoke`, `instrumental`, `cover ` *(con espacio final)*, `cover)` *(con paréntesis de cierre)*, `tribute`, `guitar lesson`, `sped up`, `slowed`, `reverb`, `nightcore`, `8d audio`, `1 hour`, `bass boosted`.

**Semántica exacta, que importa mucho:**

1. La comparación es **subcadena simple sobre el título en minúsculas**. **No hay frontera de palabra** (a diferencia de §2.4).
2. Es **asimétrica y condicional**: el candidato se descarta solo si el término aparece en el título del candidato **y no aparece** en el título de origen. Si Spotify dice "Instrumental", los candidatos con "instrumental" son legítimos y pasan.
3. La comparación sobre el título de origen es también subcadena simple sobre minúsculas, sin la normalización de §2.1.
4. El término "cover" aparece **dos veces** con delimitadores distintos precisamente porque no hay frontera de palabra: es un parche para reducir falsos positivos, pero **incompleto**: un título que termine en "cover" sin nada detrás no se detecta, y "Undercover " **sí** se detecta por error.
5. Solo se mira el **título**. No se mira el nombre del canal, ni la descripción, ni el álbum.

**[MEL]** Melora debe: usar frontera de palabra, aplicar la lista sobre el título **normalizado**, extender la lista (`slowed + reverb`, `speed up`, `lyrics video`, etc., con cuidado), y sobre todo **no descartar en silencio**: un candidato bloqueado por palabra negativa debe seguir disponible como opción manual en "Needs your pick", marcado con el motivo.

### 5.3 Filtro duro de título **[OBS]**

Si el título de origen no está vacío, el candidato debe pasar la regla de equivalencia de §2.3. Esto es lo que impide que la duración o el álbum "rescaten" a una canción distinta del mismo artista.

Si el título de origen está vacío, **este filtro no se aplica** (situación rara, pero posible con metadatos degradados).

### 5.4 Filtro duro de artista **[OBS]**

Debe existir **al menos un nombre de artista idéntico** (tras minúsculas) entre el conjunto de Spotify y el conjunto del candidato.

- Si la lista de artistas de origen está **vacía**, el filtro se considera **satisfecho por vacuidad**. Es deliberado, para no bloquear rutas sin contexto de artista; pero significa que una pista con artistas mal extraídos pasa **sin ninguna verificación de artista**.
- Basta **uno** de varios: un objetivo con colaboración casa con un candidato que solo acredite a uno de ellos.
- Los artistas del candidato se leen como objetos con nombre; entradas mal formadas se ignoran.

Razón documentada: las colisiones de título entre artistas distintos son frecuentes, y sin este filtro el "menos malo por duración" gana.

### 5.5 Lo que NO se filtra **[GAP]**

- **La duración no descarta nunca.** No hay umbral, ni absoluto ni relativo. Una versión de 9 minutos puede ganar frente a un objetivo de 3 minutos si es el único que pasa título y artista.
- **Explicit/clean no se comprueba.**
- **El año no se comprueba.**
- **El tipo de vídeo (audio oficial frente a videoclip) no se comprueba en esta ruta.**

---

## 6. Scoring y heurística

**Downtify sí tiene una puntuación explícita**, aunque es peculiar: es una **distancia** (menor es mejor), no acotada, y mezcla segundos con constantes arbitrarias. *(evidencia: `downtify/providers.py:_pick_best`)*

### 6.1 La fórmula observada **[OBS]**

Sobre cada candidato **que ya ha pasado todos los filtros duros**:

1. **Base — duración.**
   - Si se conocen **ambas** duraciones y ninguna es cero: la puntuación parte de la **diferencia absoluta en segundos**.
   - Si falta cualquiera de las dos: la puntuación parte de la **constante 5**.
   *(Es decir: "no sé la duración" se trata exactamente igual que "se desvía 5 segundos". Un candidato sin duración es tratado como bastante bueno.)*

2. **Ajuste por álbum.** Solo se aplica si el álbum de origen no está vacío **y** el candidato trae un nombre de álbum no vacío:
   - si los álbumes se consideran equivalentes (§2.3 aplicada a álbumes): **resta 25**;
   - si no: **suma 15**;
   - si el candidato **no** trae álbum (típico de resultados de vídeo), **no se aplica ningún ajuste**: ni premio ni castigo.

3. **Ajuste por título exacto.** Si el texto del título del candidato **antes del primer paréntesis de apertura**, en minúsculas y recortado, es idéntico al equivalente del título de origen: **resta 2**.
   - Ojo: este cálculo usa minúsculas crudas y recorte, **sin** el colapso de espacios de §2.1. Diferencias de espacios internos hacen que el premio no se conceda.

4. Gana la puntuación **más baja**.

### 6.2 Qué significan realmente esos pesos **[OBS]**

- Acertar el álbum vale **40 segundos** de diferencia de duración (25 de premio frente a 15 de castigo). El álbum es, con diferencia, la señal dominante cuando se conoce.
- Un título base exacto vale **2 segundos**. Es casi simbólico; sirve para desempatar entre un "Song" y un "Song (Deluxe Version)" con la misma duración.
- La duración es una señal **continua y sin techo**, así que en ausencia de álbum la decisión es puramente de duración.
- Un candidato **sin álbum** tiene ventaja estructural sobre un candidato con **álbum equivocado** (0 frente a +15). Se justifica como "no castigar injustamente a los resultados de vídeo", pero en la práctica **favorece a los vídeos sueltos** frente a ediciones legítimas con nombre de álbum distinto (recopilatorios, ediciones regionales).

### 6.3 Score propuesto para Melora **[MEL]**

El score de Downtify **no sirve** para lo que Melora necesita, por tres razones: no está acotado (no se puede mapear a Alta/Media/Baja), mezcla unidades, y no modela señales que D-33 exige (versión, explicit, tipo de vídeo).

Propuesta: **score acotado 0–100, mayor es mejor**, calculado **solo sobre candidatos que pasen los filtros duros**.

| Componente | Puntos | Regla |
|---|---|---|
| Núcleo del título | 0–30 | 30 si los núcleos normalizados (nivel laxo, §2.6) son idénticos; 20 si uno es prefijo del otro con ≥ 4 caracteres; 0 en otro caso. |
| Artistas | 0–25 | 25 si los conjuntos normalizados coinciden por completo; 18 si coincide el artista principal; 10 si solo coincide un secundario; 0 si no hay solape (y entonces el filtro duro ya lo habría descartado). |
| Duración | 0–25 | 25 si Δ ≤ 2 s; 20 si Δ ≤ 5 s; 12 si Δ ≤ 10 s; 5 si Δ ≤ 15 s; 0 si Δ > 15 s **o** si falta alguna duración. |
| Álbum | 0–10 | 10 si equivalentes; 5 si el candidato no declara álbum; 0 si son distintos. |
| Etiquetas de versión | −40 … +10 | +10 si el conjunto de etiquetas (§2.6) coincide exactamente; 0 si el candidato añade solo etiquetas cosméticas (remaster, deluxe, radio edit); **−40 si hay desacuerdo en una etiqueta sustantiva** (live, remix, acoustic, instrumental, demo, cover, karaoke) en cualquiera de las dos direcciones. |
| Explicit/clean | 0 o −15 | −15 si Spotify marca explícito y el candidato está marcado como no explícito, o viceversa, **y** el dato existe en ambos lados. Nunca descarta por sí solo. |
| Tipo de vídeo | 0 o +5 | +5 si es audio oficial en lugar de videoclip. |

El resultado se **recorta a 0–100**. La ponderación exacta es una **hipótesis de partida sin datos**; debe vivir en configuración y calibrarse (§15). Lo que **no** es negociable es la forma: acotado, por componentes, explicable y registrable.

**Explicabilidad obligatoria [MEL]:** cada candidato debe llevar el desglose por componente. "Needs your pick" y las correcciones administrativas son inútiles si el servidor no puede decir *por qué* eligió.

---

## 7. Selección

### 7.1 Cómo se elige el ganador **[OBS]**

1. Se recorre la lista de candidatos **en el orden en que la devolvió el buscador** (orden de relevancia de YouTube Music).
2. Se conserva el de menor puntuación, sustituyendo al actual **solo si la puntuación es estrictamente menor**.
3. Por tanto, **en caso de empate gana el primero en el orden de búsqueda**, es decir, el que YouTube Music considera más relevante. No hay ningún otro criterio de desempate: ni año, ni tipo de vídeo, ni popularidad, ni longitud del título.
4. El ganador de la etapa A **corta el proceso**: no se consultan las etapas B, C, D ni E.
5. Si ninguna etapa produce ganador, el resultado es "sin coincidencia".

### 7.2 Consecuencias **[OBS]**

- La calidad del resultado depende fuertemente del **orden de relevancia** de YouTube Music, que es opaco y cambia con el tiempo. **El algoritmo no es determinista entre ejecuciones.**
- No existe el concepto de "segundo mejor". Downtify nunca guarda alternativas.
- No existe umbral de aceptación: **si algo pasa los filtros, se descarga**. Bueno o malo.

### 7.3 Selección propuesta para Melora **[MEL]**

1. Calcular score de todos los candidatos fusionados.
2. Ordenar por score descendente; desempatar por: audio oficial > menor Δ duración > álbum coincidente > orden original del proveedor. El desempate debe ser **determinista**.
3. Mapear el score del ganador a una **banda de confianza** (§13.2).
4. **Alta** → asociación automática.
5. **Media o Baja** → "Needs your pick" (§13.3), con los 3–5 mejores candidatos y su desglose.
6. **Regla de duda razonable (D-33):** aunque el ganador esté en banda Alta, si el segundo candidato está **a menos de 5 puntos** y difiere en una etiqueta sustantiva de versión, **también se pregunta**. La pool de audio es global: un error contamina a todos los usuarios.

---

## 8. Errores

### 8.1 Consulta vacía **[OBS]**
Sin título y sin artistas: se devuelve "sin coincidencia" sin tocar la red.

### 8.2 Fallo del proveedor de búsqueda **[OBS] [GAP]**
Excepción capturada, registrada, y se continúa con **lista vacía**. El flujo sigue a la etapa siguiente. Efecto neto: un incidente de red se convierte en "no encontrado".

### 8.3 Sin coincidencia aceptable **[OBS]**
1. La función de matching devuelve vacío.
2. El descargador lanza un error de ejecución con el mensaje "no se encontró coincidencia de YouTube para <título>". *(`downtify/downloader.py`, línea 439)*
3. La capa de API marca el trabajo con estado **error**, guarda el mensaje, **lo difunde por WebSocket a todos los clientes conectados** y vuelve a lanzar la excepción. *(`downtify/api.py`, bloque de manejo de excepciones del trabajo de descarga)*
4. **No hay reintento, ni cola de pendientes, ni intervención del usuario.** La pista simplemente falla y desaparece del flujo.
5. El único "reintento" es indirecto: el vigilante de playlists no marca la pista como descargada, así que en la siguiente pasada lo intentará otra vez con exactamente la misma consulta, y lo más probable es que vuelva a fallar.

### 8.4 Modos de fallo y respuesta propuesta **[MEL]**

| Modo de fallo | Downtify | Melora |
|---|---|---|
| Entrada sin título/artista | error de la pista | rechazo en el importador, antes de encolar; la pista se marca como **metadatos insuficientes** |
| Proveedor caído / 5xx / timeout | "no encontrado" → error | **fallo transitorio**: reintento con backoff exponencial y jitter, tope de intentos, y estado **pendiente**, nunca "irresoluble" |
| Rate limit / bloqueo antibot | "no encontrado" → error | pausa del resolvedor completo (circuit breaker), no penalizar pistas individuales |
| Candidatos existen pero ninguno pasa los filtros | error de la pista | **"Needs your pick"** con los descartados y su motivo |
| Candidatos pasan pero la confianza es Media/Baja | se descarga igual | **"Needs your pick"** |
| Ganador claro | se descarga | se asocia y se encola la descarga |
| Asociación incorrecta detectada después | no existe | corrección administrativa sobre la identidad, sin re-descargar toda la biblioteca (D-33) |

**[MEL]** El estado de resolución de identidad debe ser **persistente** y **separado del trabajo de descarga** (tensión ya detectada en `docs/discovery/open-questions.md`, revisión de coherencia, punto 2): se puede necesitar resolver una identidad sin descargar audio.

---

## 9. Casos ambiguos (dónde la heurística es frágil)

Ordenados por impacto estimado. Todos son consecuencia directa de reglas ya descritas.

1. **Apóstrofes y comillas tipográficas.** "Don't" frente a "Don’t" son cadenas distintas y el filtro duro de título las rechaza. Afecta a una parte nada despreciable del catálogo anglosajón. **Falso negativo sistemático.**
2. **Acentos y diacríticos.** "Corazón" frente a "Corazon". Mismo efecto. Afecta especialmente a catálogo en español, portugués y francés.
3. **Calificador con formato distinto.** "Song - Live" frente a "Song (Live)" **no coinciden**: ninguna es prefijo de la otra. Downtify lo asume y lo documenta como estrictez deliberada. Es la causa más común de fallo en pistas en directo.
4. **Artista combinado en una sola entrada.** YouTube Music devuelve "A & B" como un artista; Spotify da dos. El solape exacto falla. La utilidad que partiría el nombre **no se aplica en este punto**.
5. **Nombre de artista con puntuación distinta.** "Tyler, The Creator" frente a "Tyler The Creator"; "P!nk" frente a "Pink".
6. **Títulos cortos.** Con menos de 4 caracteres solo vale la igualdad exacta; cualquier sufijo lo rompe ("Sun" frente a "Sun (Radio Edit)" falla por longitud).
7. **Palabra negativa por subcadena.** Cualquier título que contenga "cover " o "reverb" dentro de otra palabra ("Undercover ", "Reverberation") se descarta por error.
8. **Etapa A gana con un candidato peor.** Un vídeo sin álbum en la tarjeta superior puntúa 5 (o su Δ) y corta el proceso antes de ver el estante de canciones, donde estaba la versión de álbum correcta.
9. **Candidato sin duración.** Recibe la constante 5 y puede **ganar** a un candidato correcto cuya duración difiera 8 segundos.
10. **Álbum recopilatorio o edición regional.** El candidato correcto declara un álbum distinto → +15. Un vídeo suelto sin álbum → 0. Gana el vídeo suelto.
11. **Ruta de álbum sin verificación de artista.** La etapa E acepta la primera pista del tracklist cuyo título coincida, sin comprobar artistas, duración ni palabras negativas. En un álbum de varios artistas o en un recopilatorio mal resuelto, puede devolver otra grabación.
12. **Resolución de álbum por igualdad estricta.** La etapa E exige igualdad exacta del título de álbum, así que precisamente las ediciones "(Deluxe)" que §2.3 tolera en otros sitios **no** se resuelven aquí. Inconsistencia interna del baseline.
13. **Explicit frente a clean.** Invisible para el algoritmo. Ver §10.4.
14. **Versión en directo del mismo álbum.** Un álbum en directo cuyo nombre no contiene "Live" no activa ningún calificador: el álbum coincide, se resta 25 y gana la toma en directo.

---

## 10. Tratamiento por tipo de versión

### 10.1 Remix **[OBS]**
`remix` es calificador de versión. Un objetivo sin remix **nunca** acepta un candidato con "(… Remix)", y viceversa: un objetivo "X (Y Remix)" no acepta "X" a secas. Correcto en espíritu, pero **la comparación sigue siendo textual**: no se compara *qué* remix. No hay noción de "remixer" como entidad. **[MEL]** Melora debe extraer el nombre del remixer como parte de la etiqueta y compararlo.

### 10.2 Live **[OBS]**
`live` es calificador, con frontera de palabra (por eso "Olive" no dispara). Simétrico: el estudio no acepta el directo y el directo no acepta el estudio. **El punto débil es el formato** (§9.3). También se aplica a **álbumes**: un álbum "X - Live" no se considera equivalente a "X".

### 10.3 Remaster **[OBS]**
**No es calificador**: se considera cosmético. "Song" y "Song - Remastered 2023" se consideran la misma grabación, **en ambas direcciones**. Es una decisión razonable (suele ser la misma toma) pero implica que Melora **no puede distinguir** la versión remasterizada de la original si el usuario quisiera. **[MEL]** Melora lo mantiene como cosmético por defecto (banda Alta no penalizada), pero **registra la etiqueta** para poder cambiar de política sin reimplementar.

### 10.4 Explicit y clean **[OBS] [GAP]**
**No se consulta en ningún punto del matching.** El dato existe en ambos lados (Spotify lo marca, YouTube Music lo marca) y solo se usa para rellenar metadatos. Riesgo real: descargar la versión censurada de una pista explícita, o al revés, y que quede en la pool **global** para todos los usuarios. Las versiones limpias suelen tener duración casi idéntica, así que la puntuación por duración no las distingue, y el título rara vez lo indica.

**[MEL]** Melora incluye el desacuerdo explicit/clean como **penalización** (§6.3) y como **motivo de degradación de banda**, nunca como descarte duro (el dato falta a menudo).

### 10.5 Radio edit **[OBS]**
**No es calificador**: "Song" casa con "Song (Radio Edit)". La única defensa es la duración, y como la duración **no descarta**, un radio edit de 3:20 puede quedarse en lugar del corte de álbum de 5:10 si es el único candidato válido. **Este es probablemente el falso positivo más frecuente del baseline.** **[MEL]** Con el umbral de duración de §13.1, este caso pasa a ser detectado.

### 10.6 Extended / club mix / versión ampliada **[OBS]**
Tampoco son calificadores. Mismo problema que el radio edit, en la dirección contraria.

### 10.7 Varios artistas **[OBS]**
- En la consulta: **todos** los artistas concatenados, lo que puede degradar la relevancia.
- En el filtro: basta **uno** común.
- En la puntuación: **no influye** en absoluto. Un candidato que acredita a los cinco artistas correctos no puntúa más que uno que acredita a uno solo.
- Problema práctico: el artista invitado que YouTube Music mete en el título en vez de en la lista de artistas (§2.5) no ayuda al filtro.

### 10.8 Duración **[OBS] [GAP]**
Resumen, porque es la diferencia principal con Melora:
- Señal **continua**, en segundos, **sin techo**.
- **Nunca descarta.**
- Duración ausente ⇒ constante 5, que es **mejor** que una desviación real de 6 segundos.
- Una diferencia de álbum invierte 40 segundos de señal de duración.

### 10.9 Audio oficial frente a videoclip **[OBS]**
YouTube Music distingue el audio subido por el artista (portada estática, la publicación real) del videoclip, que a menudo usa otra edición (intro hablada, mezcla alternativa). Downtify **prefiere el audio oficial** cuando detecta un videoclip: hace una segunda búsqueda y acepta la alternativa solo si pasa título y artista; si no la encuentra, se queda con el original, y cachea la decisión. *(evidencia: `downtify/providers.py:_prefer_official_audio_track`)*

**Matiz que corrige el mapa §6 de discovery:** esta preferencia **solo se aplica al expandir tracklists de álbum de YouTube Music** (`downtify/providers.py:_album_track_song`). **No** interviene en la resolución de una pista de Spotify. **[MEL]** Melora debe aplicarla también en la ruta principal, como componente de score (§6.3), no como descarte.

---

## 11. Casos que Downtify resuelve bien

Reconocer los aciertos del baseline es tan importante como sus fallos: son las reglas que Melora **debe conservar**.

1. **No aceptar "el primer resultado" a ciegas.** Incluso en la ruta de rescate (etapa D), exige título y artista. Es la decisión de diseño más valiosa de todo el algoritmo.
2. **Rechazar en vez de descargar audio equivocado.** La filosofía explícita es que es mejor fallar una pista que embeber la grabación equivocada bajo los metadatos correctos.
3. **Colisiones de título entre artistas distintos.** El filtro de artista las corta limpiamente; sin él, el "menos malo por duración" elegiría un artista ajeno.
4. **Contención de subcadena.** Exigir **prefijo** y no contención evita que "Storm" case con "A Perfect Storm".
5. **Nombres cortos.** El mínimo de 4 caracteres evita colisiones absurdas.
6. **Frontera de palabra en los calificadores.** "Olive Edition" no se confunde con "Live".
7. **Reediciones cosméticas.** "(Deluxe)", "(Anniversary Edition)", "(Remastered)" no impiden el match: es el caso mayoritario en catálogo real.
8. **Directo frente a estudio en ambas direcciones.** Con el formato correcto, funciona.
9. **El álbum como señal decisiva.** Cuando se conoce, separa la toma de estudio de la recopilación o la regrabación aunque duren casi lo mismo: la duración sola no bastaría.
10. **Karaoke, nightcore, sped up, 8D.** El filtro de palabras negativas elimina la fuente más común de audio incorrecto en YouTube, y lo hace de forma **condicional** para no romper las pistas legítimamente instrumentales.
11. **La tarjeta "Top result".** Resuelve pistas que el estante de canciones **omite por completo**; es un hallazgo empírico real y no obvio.
12. **El rescate por tracklist de álbum.** Cuando la búsqueda de texto simplemente no devuelve la pista correcta, ir al álbum la encuentra. Es una idea excelente que Melora debe conservar (corrigiendo su permisividad, §9.11).
13. **No cambiar de vídeo al enriquecer.** Si ya hay un vídeo objetivo, el enriquecimiento no puede desviarlo a un karaoke mejor posicionado.
14. **Preferir audio oficial sobre videoclip** (aunque solo en la ruta de álbumes): reconoce que el videoclip suele ser otra edición.
15. **Enriquecer sin sobrescribir.** Los datos de Spotify mandan; YouTube Music solo rellena huecos. *(`downtify/providers.py:enrich_from_match`)*

---

## 12. Limitaciones, falsos positivos probables y falsos negativos probables

### 12.1 Falsos positivos probables (se descarga la grabación equivocada)

| # | Escenario | Causa |
|---|---|---|
| FP-1 | **Radio edit / versión recortada** en lugar del corte de álbum | "radio edit" es cosmético y la duración no descarta (§10.5) |
| FP-2 | **Extended / club mix** en lugar del original | mismo motivo (§10.6) |
| FP-3 | **Versión limpia** de una pista explícita | explicit no se compara (§10.4) |
| FP-4 | **Toma en directo** cuyo álbum coincide y cuyo título no dice "Live" | el premio de álbum (−25) domina (§9.14) |
| FP-5 | **Vídeo suelto sin álbum** en lugar de la pista de álbum correcta | el candidato sin álbum no recibe castigo (§6.2) |
| FP-6 | **Candidato sin duración declarada** vence a uno correcto | constante 5 (§9.9) |
| FP-7 | **Otra pista del mismo álbum** vía la ruta de tracklist | esa ruta no verifica artista ni duración (§9.11) |
| FP-8 | **Videoclip con intro hablada** en vez del audio de álbum | la preferencia por audio oficial no se aplica en esta ruta (§10.9) |
| FP-9 | **Regrabación** tipo "Taylor's Version" y similares | el sufijo no está en la lista de calificadores |

### 12.2 Falsos negativos probables (la pista falla existiendo)

| # | Escenario | Causa |
|---|---|---|
| FN-1 | Apóstrofe tipográfico frente a recto | sin normalización Unicode (§9.1) |
| FN-2 | Acentos distintos entre fuentes | ídem (§9.2) |
| FN-3 | "- Live" frente a "(Live)" | estrictez de formato (§9.3) |
| FN-4 | Artista combinado "A & B" | solape exacto (§9.4) |
| FN-5 | Puntuación en el nombre del artista | sin normalización (§9.5) |
| FN-6 | Títulos de 1–3 caracteres con cualquier sufijo | mínimo de 4 (§9.6) |
| FN-7 | Título legítimo que contiene "cover" o "reverb" | subcadena sin frontera (§9.7) |
| FN-8 | Álbum "(Deluxe)" en la ruta de rescate | igualdad estricta (§9.12) |
| FN-9 | Caída momentánea del proveedor | se convierte en "no encontrado" (§8.2) |
| FN-10 | Consulta contaminada por el sufijo del título ("- Remastered 2023") | no se limpia la consulta (§3.1) |

### 12.3 Limitaciones estructurales

- **Sin identidad canónica.** Sin ISRC ni huella de audio, todo descansa en texto y duración. Ningún ajuste de pesos elimina esa fragilidad.
- **No determinista.** Depende del orden de relevancia del proveedor, que cambia con el tiempo.
- **Conjunto de candidatos diminuto** (5 o 10).
- **Sin bucle de aprendizaje.** No hay registro de aciertos ni de correcciones.
- **Sin explicabilidad.** El resultado es un identificador de vídeo; la traza queda solo en los logs.
- **Sin coste controlado.** Cada pista puede lanzar hasta 4 búsquedas y una lectura de álbum, sin límite de tasa propio.

---

## 13. Diferencias que Melora necesita de partida

Las tres son **añadidos deliberados de Melora [MEL]**. Ninguna existe en Downtify. Todas deben ser **configurables**, y el sistema debe poder ejecutarse en "modo baseline" (umbral desactivado, banda siempre Alta) para poder comparar comportamientos con datos reales.

### 13.1 Umbral de duración

**Baseline [OBS]:** no hay ninguno. La duración solo puntúa.

**Melora [MEL]:**

| Δ (segundos) | Efecto |
|---|---|
| Δ ≤ 3 | sin efecto; contribuye al máximo del componente |
| 3 < Δ ≤ 15 | permitido, pero **degrada la banda** al menos a Media |
| Δ > 15 | **descarte duro**, salvo excepción (ver abajo) |
| duración desconocida en cualquiera de los lados | **nunca banda Alta**; contribuye 0 (no 5, corrigiendo §6.1) |

- **Excepción:** si ambos lados declaran la misma etiqueta sustantiva de versión que justifica la diferencia (extended, live, remix con el mismo remixer), el descarte duro sube a **60 s** y el resultado no puede ser Alta.
- Valor inicial de 15 s: **hipótesis sin datos**, elegida para cubrir fades, silencios finales y diferencias de masterizado, y para detectar radio edits (que suelen recortar ≥ 30 s). **Debe calibrarse** (§15).
- Alternativa a evaluar en calibración: umbral relativo `max(5 s, 4 % de la duración)`, que trata mejor las pistas largas.

### 13.2 Bandas de confianza en vez de porcentaje (D-33)

**Baseline [OBS]:** no hay ninguna noción de confianza. Si pasa los filtros, se descarga.

**Melora [MEL]:** hay un **score interno** (§6.3) pero **nunca se muestra como porcentaje**. La interfaz solo ve **Alta / Media / Baja**.

| Banda | Condición propuesta |
|---|---|
| **Alta** | score ≥ 80 **y** título núcleo idéntico **y** solape de artista **y** Δ ≤ 3 s **y** etiquetas de versión compatibles **y** sin desacuerdo explicit/clean **y** sin segundo candidato a menos de 5 puntos con etiqueta sustantiva distinta |
| **Media** | score 55–79, o score alto con alguna condición de degradación activa |
| **Baja** | score < 55, o ningún candidato superó los filtros duros |

**Degradaciones obligatorias** (bajan de Alta sea cual sea el score): duración desconocida; desacuerdo explicit/clean; candidato que solo se encontró por la ruta de álbum sin verificación de artista; candidato que no es el audio oficial.

> **Enmienda (D-111, 2026-10-06).** Esta lista decía también «álbum de origen conocido y álbum del candidato distinto», y se retira **con datos**: de 30 canciones reales, 7 preguntaban y 4 eran solo por eso, las cuatro con 95 de 100 y con título, artista y duración exactos. YouTube Music sirve el tema desde otra edición y eso no es otra grabación. Downtify usa el álbum para **ordenar** (`-25` si coincide, `+15` si no) y siempre descarga al ganador; Melora había convertido esa preferencia en una duda que bloquea. El álbum sigue puntuando. Lo que preocupaba a Downtify -- separar el estudio del directo o de una regrabación con duración casi igual -- lo paran antes el filtro duro de título (§5.3) y el parser de etiquetas (§2.6), que Downtify no tiene.
>
> La otra diferencia con el texto original: «candidato que venía de la búsqueda de vídeos» se implementa como «candidato que no es el audio oficial», por el hallazgo S1 (`m11-matching.md` §12.1). El estante no dice qué es el candidato; `video_type` sí.

El umbral exacto **se fija en arquitectura y pruebas y podrá ajustarse después** (D-33). Debe ser un valor de configuración del servidor, no una constante compilada.

### 13.3 Desvío a "Needs your pick"

**Baseline [OBS]:** no existe. O acierta en silencio, o la pista falla con estado de error.

**Melora [MEL]:**

1. Banda **Alta** → asociación automática de identidad y encolado de la descarga.
2. Banda **Media** o **Baja** → la pista pasa al estado **"Needs your pick"**, y **el resto de la cola sigue** (D-33). No se bloquea nada.
3. La tarea guarda: el objetivo normalizado, los **3–5 mejores candidatos** con su desglose de score y su banda, y los candidatos **descartados por filtro duro** con el motivo textual (palabra negativa, título, artista, duración).
4. El usuario elige, o marca "ninguno de estos".
5. La elección **resuelve la identidad**; la descarga se encola después. Resolver identidad y descargar son **dos pasos distintos** (D-33/D-44): puede haber resolución sin descarga (por ejemplo, un loved track de Last.fm).
6. Un administrador puede **corregir después** una asociación equivocada, y esa corrección afecta a la identidad del catálogo global, no solo a la copia del usuario.
7. La visibilidad sigue D-34: cada usuario ve sus propias solicitudes; si dos usuarios piden la misma pista, comparten la misma tarea de resolución.

**Regla de producto de D-33:** *ante una duda razonable, Melora prefiere preguntar*, porque la pool de audio es global y un falso positivo contamina a todos los usuarios. Esto invierte deliberadamente la política de Downtify, que prefiere fallar en silencio.

### 13.4 Tabla resumen: baseline frente a Melora

| Aspecto | Downtify **[OBS]** | Melora **[MEL]** |
|---|---|---|
| Normalización de texto | casefold + espacios | + NFKC, apóstrofes, guiones, acentos (nivel laxo) |
| Calificadores de versión | subcadena en la "cola sobrante" | parser estructurado de etiquetas |
| Artistas | igualdad exacta en minúsculas | conjunto normalizado, partición de invitados siempre |
| Consulta | una sola, sin limpiar | variantes limitadas si no hay candidatos |
| Candidatos | corta en la etapa A | fusión de etapas, se conservan los N mejores |
| Duración | solo puntúa, sin techo | umbral duro + degradación de banda |
| Explicit/clean | ignorado | penalización y degradación |
| Audio oficial frente a vídeo | solo en la ruta de álbum | componente de score en la ruta principal |
| Score | distancia sin acotar, menor gana | 0–100 por componentes, mayor gana, explicable |
| Empates | primero por relevancia del proveedor | desempate determinista documentado |
| Sin coincidencia fiable | error de la pista | "Needs your pick" |
| Fallo del proveedor | igual que "no encontrado" | transitorio, con backoff y circuit breaker |
| Corrección posterior | no existe | corrección administrativa de la identidad |
| Trazabilidad | solo logs | decisión persistida y auditable |

---

## 14. Contrato mínimo de implementación (para `server-engineer`)

Resumen operativo, para no tener que releer todo el documento:

- **Entrada:** `{título, artistas[], álbum?, duración_s?, explicit?, ids_externos?}`.
- **Salida:** `{candidato_elegido?, banda, score, desglose[], candidatos_alternativos[], candidatos_descartados[{candidato, motivo}], etapa_que_resolvió, estado}` donde `estado ∈ {resuelto_auto, necesita_elección, sin_candidatos, fallo_transitorio, metadatos_insuficientes}`.
- **Invariantes:**
  1. Nunca asociar audio sin que el candidato haya pasado **título** y **artista**.
  2. Nunca asociar automáticamente en banda distinta de Alta.
  3. Nunca convertir un fallo de proveedor en "no existe".
  4. Toda decisión automática debe ser **reproducible** a partir del desglose guardado.
  5. Los umbrales y pesos son **configuración**, no constantes.
  6. El resolvedor no conoce Spotify ni YouTube Music: trabaja sobre el modelo interno y sobre una interfaz de proveedor de candidatos (coherente con D-40).

---

## 15. Qué haría falta para calibrar

El corpus propio queda **aplazado** por decisión del owner. Esta sección define qué haría falta cuando se retome, para que no haya que reinventarlo.

### 15.1 Restricción innegociable

**Nunca se usarán datos privados de usuarios como dataset.** Ni bibliotecas, ni playlists, ni historial, ni loved tracks, ni las elecciones concretas que un usuario hizo en "Needs your pick". Cualquier corpus debe construirse con material público o sintético y con consentimiento explícito si algún día incluyera aportaciones humanas.

### 15.2 Qué hace falta

1. **Un corpus etiquetado** de N pistas (orden de magnitud: 300–1000) con la asociación correcta verificada a mano, deliberadamente sesgado hacia los casos difíciles: directos, remixes, remasters, explicit/clean, radio edits, colaboraciones, títulos con acentos y apóstrofes, títulos cortos, recopilatorios y artistas con nombres colisionantes.
2. **Un banco de regresión determinista**, sin red: pares (objetivo, lista de candidatos sintéticos) que fijen cada regla de §2, §5, §6 y §10, más un caso por cada entrada de FP-1…FP-9 y FN-1…FN-10. Esto se puede escribir **hoy**, sin corpus, y debería acompañar a la implementación.
3. **Métricas:**
   - *precisión de auto-aceptación*: de las asociaciones en banda Alta, cuántas son correctas. **Objetivo principal**, porque un falso positivo contamina la pool global.
   - *cobertura*: qué porcentaje se resuelve sin preguntar.
   - *tasa de "Needs your pick"*: si es demasiado alta, el producto cansa; si es demasiado baja, el umbral es laxo.
   - *falsos negativos*: pistas que existían y quedaron sin resolver.
   - *coste*: llamadas al proveedor por pista resuelta.
4. **Procedimiento de calibración:** barrer los umbrales (el de duración de §13.1 y los cortes de banda de §13.2) **offline** contra el corpus, y elegir el punto que maximice la precisión de auto-aceptación sujeto a un techo de tasa de "Needs your pick". No calibrar en producción.
5. **Observabilidad en producción** (sin datos personales): distribución de bandas, tasa de desvío manual, tasa de "ninguno de estos", tasa de correcciones administrativas y etapa que resolvió cada pista, todo como **contadores agregados**. Sirve como alarma de deriva cuando YouTube Music cambie su relevancia, no como dataset de entrenamiento.
6. **Señales externas a evaluar en el futuro:** ISRC (si alguna vía lícita lo proporciona), MusicBrainz como tercera opinión de identidad, y huella acústica. Cualquiera de ellas cambia el problema mucho más que ajustar pesos, y cada una requiere su propia ADR.

---

## 16. Trazabilidad (símbolo → regla)

Lista completa de los puntos de observación, para poder re-verificar una regla concreta **sin releer el módulo entero**. Solo para auditoría: no es material a copiar.

| Regla de este documento | Evidencia |
|---|---|
| Orden de etapas de búsqueda, construcción de la consulta, límites 5/10/10 | `downtify/providers.py:find_match` |
| Filtros duros, fórmula de puntuación, selección del mínimo | `downtify/providers.py:_pick_best` |
| Lista de palabras negativas y su semántica | `downtify/providers.py:_NEGATIVE_KEYWORDS` |
| Regla de equivalencia de nombres (prefijo, mínimo 4, cola) | `downtify/providers.py:_names_match` |
| Normalización de texto (casefold + espacios) | `downtify/providers.py:_norm_compact_title` |
| Palabras calificadoras de versión y frontera de palabra | `downtify/providers.py:_VERSION_QUALIFIER_WORDS`, `_VERSION_QUALIFIER_RE` |
| Aplicación de la regla a títulos y a álbumes | `downtify/providers.py:_titles_match`, `_albums_match` |
| Filtro de artista y su vacuidad | `downtify/providers.py:_artists_overlap` |
| Parseo de duración textual y valor 0 | `downtify/providers.py:_parse_duration` |
| Rescate por tracklist de álbum | `downtify/providers.py:_find_match_via_album` |
| Resolución de álbum por igualdad estricta y caché | `downtify/providers.py:_album_browse_id_from_search`, `_album_title_hints`, `_primary_artist_for_search` |
| Preferencia de audio oficial y su ámbito limitado | `downtify/providers.py:_prefer_official_audio_track`, invocada solo desde `_album_track_song` |
| Manejo de artista invitado (y dónde NO se aplica) | `downtify/providers.py:_extract_title_featuring_artist`, `_split_combined_featuring_artist`, `_FEATURING_ARTIST_SEPARATORS` |
| Enriquecimiento sin sobrescribir | `downtify/providers.py:enrich_from_match` |
| Enriquecimiento sin cambiar de vídeo | `downtify/providers.py:find_match_for_video` |
| Cortocircuitos y error "no se encontró coincidencia" | `downtify/downloader.py:Downloader.download` (líneas 420-441) |
| Estado de error del trabajo y difusión por WebSocket | `downtify/api.py` (manejo de excepciones de `_run_download`) |
| Reintento implícito del vigilante | `downtify/monitor.py:check_playlist` |
| Ausencia de ISRC y forma del objeto de pista | `downtify/spotify.py:_track_dict`, `_track_dict_from_graphql_item` |

**Comportamientos confirmados además por la propia batería de pruebas de Downtify** (leída como documentación de intención, no ejecutada): `downtify/tests/test_providers.py` contiene casos nombrados para la tolerancia de "(Deluxe)" y "(Remastered)", el rechazo de "(Live)" frente a "- Live", el rechazo de remixes, la no colisión de nombres cortos, el rechazo por contención, el dominio de la señal de álbum sobre la de duración, y el rechazo total cuando solo existe la toma de estudio para un objetivo en directo.

---

## 17. Decisiones pendientes que este documento deja abiertas

1. Valores definitivos del umbral de duración (§13.1) y de los cortes de banda (§13.2). **Requieren datos.**
2. Pesos definitivos del score (§6.3). Hipótesis de partida, no medidos.
3. Si "Needs your pick" caduca, y qué ocurre con una tarea que nadie resuelve.
4. Si un candidato descartado por palabra negativa debe poder elegirse manualmente (propuesta: sí, con aviso).
5. Cuántos candidatos se muestran (propuesta: 3–5) y si se muestran los descartados.
6. Si la ruta de rescate por álbum debe incorporar verificación de artista y duración (propuesta: sí; es el mayor riesgo de falso positivo del baseline).
7. Persistencia del mapeo identidad ↔ vídeo, y qué ocurre cuando el vídeo elegido desaparece de YouTube Music. Fuera del alcance de este documento; pertenece al pipeline de adquisición.
