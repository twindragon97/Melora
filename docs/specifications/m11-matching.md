# M11 — Matching: resolver una pista a una grabación concreta

Fecha: 2026-10-03 · Estado: **plan, pendiente de implementación**

Milestone **técnico** (plan §5): se prueba de forma operativa, provocando fallos
y verificando garantías. **No se inventa una integración Flutter**: el resultado
visible de M11 es «Needs your pick», y eso se valida en pantalla en **M12**
(plan §224).

---

## 0. Qué resuelve, en una frase

Melora sabe que existe una canción —título, artistas, álbum, duración— y necesita
decidir **qué grabación concreta de YouTube Music es esa canción**, o reconocer
que no está seguro y preguntar.

Importa más de lo que parece: la pool de audio es **global y compartida** (D-03),
así que un acierto equivocado no estropea la biblioteca de un usuario, sino la de
todos. De ahí la regla de producto de D-33: **ante una duda razonable, Melora
prefiere preguntar.**

---

## 1. Lo que ya está decidido, y no se vuelve a decidir aquí

M11 es inusual: llega con el algoritmo **ya especificado**. Este documento
planifica la implementación, no rediseña nada.

| Qué | Dónde | Autoridad |
|---|---|---|
| El algoritmo completo: entrada, normalización, etapas, filtros, score, selección, errores, umbrales, bandas | `matching-baseline.md` | **Normativo.** Ante divergencia de detalle, manda él |
| El modelo de identidad: qué es una pista canónica, `variant_key`, candidato ≠ mapeo | ADR-0001 | Normativo para identidad |
| La frontera de proveedor | ADR-0002 §2.1 (`MusicCatalogProvider`) | Normativo |
| Que el rescate por álbum verifica artista y duración en **sus dos saltos** | **D-108** | Decidido el 2026-10-03 |
| Que no hay ISRC en v1: todo el matching es **texto + duración** | ADR-0001, verificado | Hecho |

**No se copia ni se traduce código de Downtify** (D-01, GPL-3). Se implementa un
algoritmo propio a partir de hechos y heurísticas documentados.

---

## 2. Las tres piezas, y por qué están separadas

### 2.1 El puerto: `MusicCatalogProvider`

Primer proveedor real de Melora. Hoy no existe `providers/` en el servidor.

Para M11 bastan tres capacidades (las demás llegan con M7 y M13):

```
search_tracks(query, limit)      -> candidatos de canción
search_albums(query, limit)      -> resultados de álbum (browse_id, título, artista, año)
get_album(browse_id)             -> metadatos del álbum + lista de pistas
```

Reglas de ADR-0002 §2.1 y §5 que M11 debe cumplir desde el principio:

- Ningún tipo, campo crudo ni excepción de `ytmusicapi` cruza la frontera. El
  resolvedor ve un modelo interno.
- Errores **tipados**: `UpstreamUnavailable`, `RateLimited`, `UpstreamChanged`.
  **Prohibido convertir un fallo de proveedor en «no existe»** (invariante 3).
- Artwork: solo **referencias** (URL y dimensiones), nunca bytes, y el fetch lo
  hará el servidor, nunca desde una URL del cliente (D-41, y el SSRF de Downtify
  que no se reproduce).

### 2.2 El resolvedor: puro, sin red

Invariante 6 del contrato (`matching-baseline.md` §14): **el resolvedor no conoce
Spotify ni YouTube Music.** Recibe un objetivo y una interfaz de candidatos.

Esto no es purismo: es lo que permite el banco de regresión de §6, que es la
única forma honesta de probar un algoritmo heurístico sin red y sin corpus.

```
resolve(target, provider) -> Resolution
  target:     {título, artistas[], álbum?, duración_s?, explicit?, ids_externos?}
  Resolution: {elegido?, banda, score, desglose[], alternativas[],
               descartados[{candidato, motivo}], etapa_que_resolvió, estado}
  estado ∈ {resuelto_auto, necesita_elección, sin_candidatos,
            fallo_transitorio, metadatos_insuficientes}
```

### 2.3 La persistencia: candidatos ≠ identidad

D-84, y ADR-0001 §8 fija la forma. Dos cosas distintas que no se mezclan:

- **`MatchCandidateSet` / `PendingResolution`**: el expediente de una decisión.
  Candidatos con su desglose, descartados con su motivo, etapa que resolvió,
  estado (`awaiting_pick` | `resolved` | `dismissed` | `expired`). **Nada de lo
  que contiene es todavía identidad.**
- **El mapeo confirmado**: identidad canónica ↔ grabación, con `confidence`
  (`asserted` | `matched_auto` | `matched_manual`), `first_seen_at`,
  `last_verified_at`.

Migración nueva (`0011`). Reglas que M5b ya dejó aprendidas y que se aplican
aquí sin discusión: privilegios mínimos por rol, y nada de `UPDATE` para la
aplicación donde no haga falta.

**Visibilidad (D-34 y D-83):** si dos usuarios piden la misma pista comparten la
misma tarea de resolución, pero cada uno ve solo sus propias solicitudes. El
estado en vuelo no debe permitir inferir qué está pidiendo otro.

---

## 3. Las etapas, y qué cambia respecto al baseline

| Etapa | Qué hace | Estado en M11 |
|---|---|---|
| Cortocircuitos | Entrada vacía o insuficiente | §1.3 tal cual |
| A–D | Búsqueda por texto, variantes limitadas | §3.1–§3.2 + el [MEL] de §4.3 (fusión de etapas, se conservan los N mejores en vez de cortar en la primera) |
| **E** | **Rescate por álbum** | **Endurecida por D-108** (ver §4) |
| Filtros duros | Sin vídeo, palabras negativas, título, artista | §5 |
| Score | 0–100 por componentes, explicable | §6.3 |
| Selección | Mayor gana, desempate determinista | §7.3 |
| Bandas | Alta / Media / Baja, nunca un porcentaje a la UI | §13.2 |
| Desvío | Alta → automático; Media/Baja → «Needs your pick» | §13.3 |

Los añadidos de Melora (§13.4: NFKC y acentos, parser de etiquetas de versión,
umbral de duración, explicit/clean, score explicable) **entran en M11**, todos
**configurables**, con un **modo baseline** que los apaga para poder comparar
cuando haya corpus (§15).

---

## 4. La etapa E endurecida (D-108)

Lo que se encontró leyendo Downtify: son **dos** saltos sin verificar.

**Salto 1 — aceptar el álbum.** El baseline lo acepta por igualdad estricta de
título y **nunca mira el artista del resultado**, aunque lo haya puesto en la
consulta. Un álbum homónimo de otro artista entra entero.
→ Se añade el filtro duro de artista (§5.4) sobre el `artist` del resultado. Si
no trae artista, no se acepta por título solo.

**Salto 2 — elegir la pista.** El baseline devuelve la primera cuyo título
encaja.
→ Se aplican filtro de artista, umbral de duración, léxico negativo y descarte
si `isAvailable` es falso. Y se puntúan todas las supervivientes con la selección
de §7.3, en vez de quedarse con la primera.

**Coste en red: ninguno.** Los datos ya vienen en las dos respuestas que la etapa
E pide igualmente — confirmado contra la documentación de `ytmusicapi`, no solo
contra el uso que hace Downtify.

**Consecuencia en la banda:** §13.2 degradaba todo lo que viniera de la ruta de
álbum «sin verificación de artista». Con la verificación puesta, esa degradación
concreta deja de aplicarse: un candidato que pasó artista, duración y
disponibilidad es tan fiable como uno del camino principal.

**Lo rechazado se guarda** con su motivo, para que M12 pueda ofrecerlo. Endurecer
no cuesta falsos negativos: convierte un acierto dudoso en una pregunta.

---

## 5. Configuración

Invariante 5: **umbrales y pesos son configuración, no constantes.** Como mínimo:
umbral de duración y su excepción, cortes de banda, pesos del score, número de
candidatos que se conservan, y el interruptor de modo baseline.

> **Y tienen que llegar al contenedor.** La lección de AT-9 (M6) y de CR-F2
> (M5b): un ajuste documentado que `docker-compose.yml` no pasa es un ajuste que
> no existe. AT-9 lo comprueba automáticamente, y cubrirá estos en cuanto se
> declaren en un módulo que escanee. Si se declaran en un módulo nuevo, **hay que
> añadirlo a `_SETTINGS_MODULES`**, o AT-9 no los verá.

---

## 6. Cómo se prueba, y por qué así

`matching-baseline.md` §15.2 punto 2 lo dice y es el corazón de la estrategia:

> Un **banco de regresión determinista, sin red**: pares (objetivo, lista de
> candidatos sintéticos) que fijen cada regla de §2, §5, §6 y §10, más un caso
> por cada entrada de FP-1…FP-9 y FN-1…FN-10. Esto se puede escribir **hoy**, sin
> corpus, y debería acompañar a la implementación.

Eso es M11. Un algoritmo heurístico sin banco de regresión es un algoritmo que
nadie puede cambiar sin miedo.

Y una obligación propia de este proyecto, después de diez casos de
comprobaciones ciegas: **cada regla del banco se verifica rompiendo la regla que
dice proteger** y comprobando que el caso falla. Un banco de regresión verde
sobre un resolvedor roto es exactamente el fallo que llevamos arrastrando.

Además:
- Pruebas del puerto con respuestas grabadas, **sin red en la batería**.
- Una prueba de que un fallo del proveedor produce `fallo_transitorio` y **no**
  `sin_candidatos` (invariante 3).
- Una prueba de que ninguna decisión automática ocurre fuera de banda Alta
  (invariante 2).
- Una prueba de que el desglose guardado **reproduce** la decisión (invariante 4).

---

## 7. Lo que M11 NO entrega

- **La pantalla de «Needs your pick»**: es M12. M11 deja el expediente escrito y
  consultable, no la interfaz.
- **Descargar nada**: es M13. Resolver identidad y adquirir audio son dos pasos
  distintos (D-33/D-44); puede haber resolución sin descarga.
- **Calibrar los umbrales**: el corpus está aplazado por decisión del owner
  (D-60). M11 entrega las hipótesis de partida **como configuración**, no como
  verdades.
- **Qué pasa si el vídeo elegido desaparece** de YouTube Music: pertenece al
  pipeline de adquisición (§17.7 del baseline).
- **La caducidad de una tarea sin resolver** (§17.3) y **cuántos candidatos se
  muestran** (§17.5): son preguntas de M12. M11 conserva 5 y guarda el estado
  `expired` en el modelo sin aplicar política.

---

## 8. Orden de trabajo

1. El puerto y su adaptador de YouTube Music, con errores tipados y respuestas
   grabadas para pruebas.
2. Normalización y equivalencia (§2), reutilizando `catalog/normalization.py` de
   M6 donde encaje, sin romper `variant_key` — está congelado y AT-8 lo vigila.
3. El resolvedor puro: filtros, score, selección, bandas.
4. La etapa E endurecida (D-108).
5. Persistencia: migración `0011`, expediente y mapeo confirmado.
6. El banco de regresión, verificado rompiendo cada regla.
7. Configuración y su llegada al contenedor (AT-9).
8. Gates: revisión, seguridad, y el paquete de pruebas en dos partes — la mía
   ejecutada antes de entregarla.

---

## 9. La auditoría de seguridad: BLOCK, y qué encontró (2026-10-03)

Devolvió **BLOCK** con dos roturas de invariante confirmadas **ejecutando**. Las
dos eran de la misma familia: *confiar en que el proveedor devuelve algo
razonable*.

| # | Qué se pudo hacer de verdad | Estado |
|---|---|---|
| **M11-1** | `"duration": "²:30"` lanzaba un `ValueError` **crudo** que cruzaba la frontera del proveedor. `str.isdigit()` es `True` para caracteres que `int()` rechaza. Lo grave no es el `ValueError`: `resolver.py` solo captura `ProviderError`, así que el fallo no acababa en `TRANSIENT_FAILURE` sino en excepción sin manejar -- **sin expediente, sin estado y sin reintento posible**. Rompía la invariante 3 y ADR-0002 §2.1 | Cerrado |
| **M11-2** | El `limit` que se pide es una petición, no un límite aplicado: la auditoría pidió 5 candidatos y recibió 200 000, con un `video_id` de dos millones de caracteres y un título de 1 MB que costaba **0,81 s de CPU en el bucle de eventos**. Y un `NUL` o una cadena enorme abortan la transacción que el expediente comparte con la operación del usuario | Cerrado |
| **M11-3** | `asyncio.to_thread` usa el executor **por defecto**, que `identity/passwords.py` usa para Argon2. Unas decenas de búsquedas colgadas lo agotaban y **nadie podía iniciar sesión**: una escalada de «el matching va lento» a «el servidor no autentica» | Cerrado: executor propio, semáforo y timeout |
| **M11-6** | `melora_app` tenía `DELETE` y `UPDATE` sin restricción sobre el expediente, **sin ningún consumidor**. `UPDATE` permitía reatribuir un expediente a otro usuario, que es peor que borrarlo: borrar se nota | Cerrado: migración `0012` |
| **M11-7** | `read_state` no pedía el usuario. Un primitivo de IDOR listo para usar en cuanto M12 exponga una ruta | Cerrado: el usuario es obligatorio en la firma |
| **M11-8** | `MELORA_MATCHING_BAND_HIGH_MIN=0` dejaba a **cualquier** candidato en banda Alta: una variable de entorno apagaba la invariante 2 | Cerrado: suelo de 50 y aviso al arrancar en modo baseline |
| **M11-9** | `get_album` aceptaba cualquier cadena como `browse_id`. No alcanzable hoy; sería inyección de parámetro el día que una ruta lo acepte del cliente | Cerrado: formato validado |

### 9.1 M11-5 y M11-4: lo que no se cierra con código

**M11-5.** El docstring de `0011` decía que quitarle `DELETE` sobre
`track_recording` a la aplicación impedía contaminar la pool global. **No es
cierto**: conserva `UPDATE`, y un `UPDATE` sin `WHERE` reapunta el `video_id` de
todas las pistas, que es el mismo daño y sin dejar rastro. El `UPDATE` hace falta
para el `ON CONFLICT DO UPDATE`, y no hay granularidad útil porque la columna
peligrosa es justo la que se actualiza.

El control de verdad es un registro append-only de los cambios de `video_id` --un
disparador que escriba en `audit_event`, o una función `SECURITY DEFINER`--, y
eso pertenece a **M24a**, que es donde nace la corrección administrativa. El
docstring está corregido para decir lo que el esquema da, en vez de dejar una
garantía falsa. M5b costó nueve hallazgos de ese patrón exacto.

**M11-4.** Los logs de M11 están limpios: registran el tipo de la excepción y
nunca su mensaje, y ninguna consulta ni `user_id` aparece en ninguno. Queda un
vector residual: `raise ... from exc` conserva el mensaje de `ytmusicapi` en
`__cause__`, y un manejador aguas arriba que registre la traza encadenada
escribiría la URL con la consulta dentro --es decir, **qué música busca el
usuario**. No está confirmado como fuga: depende del manejador global, que la
auditoría no llegó a revisar. **Pendiente de comprobar.**

### 9.2 Lo que la auditoría no llegó a auditar

El manejador global de excepciones (lo que decide si M11-4 es fuga o riesgo), la
batería completa, `ytmusicapi` instalado (si fija timeout de red), y una
comparación de licencia frente a `downtify/`.

### 9.3 Y una prueba mía que no probaba nada

La regresión que escribí **para** el hallazgo M11-3 pasaba igual con el executor
compartido: ocho llamadas colgadas no agotan un pool de 32 hilos, así que el
ataque no llegaba a ocurrir. Lo descubrí ejecutándola contra el código
vulnerable. Ahora satura el pool de verdad (`min(32, cpu+4) × 2`) y falla cuando
debe.

Es el mismo patrón por undécima vez, y esta vez dentro de la prueba escrita para
arreglar un fallo de seguridad.

---

## 10. La revisión de código: BLOCK, y la divergencia que yo mismo negué (2026-10-04)

También **BLOCK**. Los dos bloqueantes son la misma familia: *la verificación de
artista desaparece cuando el objetivo no trae artistas, y nada lo degrada*.

| # | Qué se pudo hacer de verdad | Estado |
|---|---|---|
| **CR-1** | Con un objetivo **sin artistas**, el filtro duro se satisface por vacuidad (§5.4, correcto) y el score máximo alcanzable es `30+0+25+10+10+0+5 = 80`, que es **exactamente** `high_min`. Medido: una grabación de «Karaoke Allstars Tribute Group» se asociaba **sola**, en banda Alta, con cero degradaciones. Y mi comentario afirmaba que ese candidato «difícilmente llega a banda Alta» | Cerrado: `band_of` degrada cuando el componente de artista es 0 |
| **CR-2** | `_pick_album` verificaba solo `if verify_album_rescue and target_artists`, y la degradación de `_rank` miraba **la bandera** en vez de si la verificación ocurrió. Con un objetivo sin artistas, un álbum de tributo homónimo se aceptaba por título solo y resolvía en banda Alta -- por la vía que D-108 declaraba endurecida | Cerrado: la degradación depende del hecho, no de la bandera |
| **CR-3** | **La fusión de etapas no existía, y el docstring la presentaba como la diferencia nº1 con Downtify.** `_gather` cortocircuitaba igual (`if not seen`), y las dos llamadas eran el mismo estante (`filter="songs"`) con distinto límite: faltaban la etapa **A** (sin filtro, la única con la tarjeta *Top result*) y la **C** (vídeos) -- lo que además hacía inimplementable la degradación de §13.2 para candidatos del estante de vídeos | Cerrado: las cuatro etapas, fusionadas |
| **CR-4** | Los **pesos del score** no eran configuración, pese a que la invariante 5 los lista. Tampoco `same_version_tag_s` («su excepción», §13.1), `exact_s` ni `runner_up_margin` | Cerrado: un JSON parcial para los pesos, y variables para el resto |
| **CR-6** | `ARTIST_MISMATCH` y `NO_VIDEO_ID` **no aparecían en ninguna prueba**. La mitad «artista» de la invariante 1 estaba cubierta solo de refilón | Cerrado: pruebas directas |
| **CR-7** | La prueba de la invariante 4 tenía su aserción clave vacía: `sum(partes) >= total` se cumple con el cálculo roto, porque la suma real es 105 y el recorte deja 100 | Cerrado: desglose componente a componente |
| **CR-8, CR-9, CR-10, CR-12, CR-13, CR-14, CR-16, CR-18, CR-19, CR-20** | Nombres que prometían más de lo que probaban, una corrección de seguridad sin regresión, `"rate"` como subcadena clasificando mal cualquier fallo con «generate» o «moderate», estados representables sin sentido, descartados repetidos entre etapas, un comentario que decía `con X` donde el código pone `with`, un parámetro sin productor ni consumidor, una constante duplicada en dos módulos, y aserciones vacías por tipado | Cerrados |
| **CR-11** | **Ninguna escritura real del expediente pasaba por el rol de la aplicación.** Si a `melora_app` le faltara `INSERT`, la batería seguiría verde y el fallo saldría al desplegar | Cerrado |

### 10.1 CR-5: lo que el modo baseline no apaga

`baseline_mode` apaga la **capa de decisión** -- umbral de duración,
degradaciones, bandas, guarda del segundo candidato -- y **no la capa de texto**:
siguen activos la normalización laxa, el parser de etiquetas, la partición de
artistas y el léxico negativo extendido. Están entretejidos en `text.py` y
revertirlos sería otro resolvedor, no una bandera.

Así que la comparación con el modo activo es **«Melora con decisiones de
Downtify» frente a «Melora»**, no «Downtify» frente a «Melora». Para calibrar
umbrales (§15.4) sirve; para medir el efecto de la normalización, no. El
docstring prometía lo segundo y ahora dice lo primero.

### 10.2 Lo que esto enseña, y van doce

Tres de los hallazgos son el mismo patrón en tres sitios: **un docstring que
promete lo que el código no hace**. El de `scoring.py` decía que un candidato sin
artista «difícilmente» llega a banda Alta -- la aritmética decía *exactamente*. El
de `resolver.py` presentaba la fusión de etapas como implementada. El de
`settings.py` decía que el modo baseline vuelve al comportamiento de Downtify.

Los tres los escribí yo, convencido de cada uno. Y los tres habrían pasado
cualquier lectura: lo que los destapó fue **ejecutar** -- un probe con un objetivo
sin artistas, una traza de llamadas al proveedor. La diferencia entre «lo he
leído y parece correcto» y «lo he ejecutado y hace esto» sigue siendo el único
método que funciona aquí.

---

## 11. Primera ejecución contra YouTube Music real (2026-10-04)

Todo lo demás de la batería corre **sin red** a propósito (§6), y eso es lo
correcto para fijar reglas -- pero no demuestra que el conjunto funcione contra el
proveedor de verdad. `scripts/resolve_real_tracks.py` lo ejercita entero:
adaptador real, red real, cuatro etapas, filtros, score y bandas.

```
'Bohemian Rhapsody' — Queen            RESUELTO  banda high, score 100
"Don't Stop Me Now" — Queen            RESUELTO  banda high, score 100
'Smells Like Teen Spirit' — Nirvana    RESUELTO  banda high, score 100
'...No Existe... 12345' — '...98765'   NO_CANDIDATES
'Bohemian Rhapsody (Live Aid)' — Queen NO_CANDIDATES
```

> Esta ejecución **dejó de reproducirse** poco después, y no por culpa de
> YouTube Music: una regresión propia la bajó a «pregunta, 75». Está en §12.5,
> con la corrección y la ejecución de nuevo verde. Se deja la tabla original
> porque la §12.5 se lee contra ella.

Las tres fáciles resuelven solas y con el desglose completo. La inventada se
rechaza en vez de forzar una respuesta. Y el apóstrofo tipográfico ya no es un
falso negativo (FN-2), que era uno de los objetivos de §2.6.

### 11.1 El directo no resuelve, y se deja así a propósito

`Bohemian Rhapsody (Live Aid)` no encuentra nada, con 34 descartes por título.
La causa es la regla de prefijo del baseline (§2.3), comprobada:

| Candidato | Pasa el filtro |
|---|---|
| `Bohemian Rhapsody (Live at Live Aid)` | No |
| `Bohemian Rhapsody (Live)` | No |
| `Bohemian Rhapsody (Live Aid, 1985)` | No |

El sufijo del directo tiene que coincidir **carácter a carácter** desde el
principio, y en la práctica nunca coincide. Es un falso negativo heredado y
conocido (`matching-baseline.md` §12.2).

**Por qué no se arregla.** La tentación es obvia: el parser de §2.6 ya extrae
núcleo y etiquetas, así que el filtro podría comparar «mismo núcleo + mismas
etiquetas sustantivas» y aceptar los tres. Y sería un error, porque entonces
`(Live Aid)` casaría con `(Live at Wembley)`: **dos directos distintos de la
misma canción son dos grabaciones distintas**, y aceptarlos como la misma
contamina la pool global -- justo el daño que D-33 existe para evitar.

Así que el filtro se queda, y el resultado es el seguro: no inventar nada. Los
candidatos descartados se conservan con su motivo (§13.3.3), así que M12 podrá
ofrecerlos como «encontré éstos, los rechacé por el título» y el usuario tendrá
la última palabra.

Queda como entrada para la calibración de §15: distinguir «mismo directo» de
«otro directo» necesita comparar lugar y fecha, y eso es una señal que hoy no se
extrae.

---

## 12. La re-auditoría de seguridad: BLOCK otra vez, y el agujero lo abrí arreglando otra cosa (2026-10-04)

La auditoría de §9 se hizo sobre la delta anterior. Después llegaron las 20
correcciones de §10, y una de ellas era estructural -- la fusión de las cuatro
etapas (CR-3) --, así que volvió a pasar por seguridad. **BLOCK**: cuatro
hallazgos, y el primero es nuevo, creado por mi propia corrección.

Repitiendo después la ejecución real de §11 apareció un quinto, S5, que no es de
seguridad pero es peor para lo que M11 existe: había estropeado el camino
principal. Está en §12.5.

| # | Qué se pudo hacer de verdad | Estado |
|---|---|---|
| **S1** | La degradación de §13.2 para candidatos de vídeo miraba **el estante que trajo el candidato**, no **qué era el candidato**. La etapa A que añadí en CR-3 es la búsqueda *sin filtro*, que devuelve vídeos mezclados con canciones -- es justo lo que la hace valiosa, porque incluye la tarjeta *Top result*, que para cualquier tema con videoclip **es** el videoclip. Así que la misma subida no oficial se degradaba por un estante y se asociaba **sola, en banda Alta**, por el otro | Cerrado: la degradación la decide `video_type` del candidato |
| **S2** | Los tres umbrales de duración eran configurables con `minimum=0` y sin relación entre ellos. Con `exact_s` por encima de `tolerated_s`, la degradación por duración **desaparece del todo** y todo lo que pasa el filtro duro queda elegible para banda Alta. Con `same_version_tag_s` por debajo de `tolerated_s`, la excepción de §13.1 se invierte: los candidatos que *comparten* etiqueta sustantiva acaban con un límite más estricto que los que no | Cerrado: la cadena tiene que ser monótona o no arranca |
| **S3** | El suelo de `MATCHING_BAND_HIGH_MIN` (M11-8) protege **un lado** de la comparación `total >= high_min`. Los pesos son el otro, y no estaban acotados: `artists_secondary: 20` -- defecto 10, `artists_primary` 18 -- sube un candidato acreditado **solo al artista invitado y no al principal** de 75/Media a 85/Alta | Cerrado: se acota el orden de las cadenas, no los valores |
| **S4** | `runner_up_margin: 0` hacía que un punto de ventaja contara como «gana con claridad», y la guarda del empate entre un estudio y un directo dejaba de preguntar | Cerrado: `minimum=1` |
| **S5** | La deduplicación entre etapas se quedaba con **la primera** aparición de cada vídeo, y el estante `top` devuelve los mismos `video_id` sin duración y sin álbum. Como la etapa A corre primero, el candidato canónico era el empobrecido: medido contra YouTube Music real, dos de las tres canciones de §11 dejaron de resolver solas y pasaron a preguntar con 75 | Cerrado: se fusionan las filas y se vuelve a filtrar la fusión |
| **H4** | El docstring de `providers/youtube_music.py` seguía diciendo que cada llamada va por `asyncio.to_thread`, que es **exactamente** lo que M11-3 prohibió por agotar los hilos del login | Cerrado |

### 12.1 S1: la medición

Lo que confirmó el hallazgo no fue leer el código, fue pasar **el mismo vídeo**
por los dos estantes:

```
el MISMO video por el estante videos  -> needs_choice   banda medium | ['encontrado en el estante de vídeos...']
el MISMO video por el estante top     -> resolved_auto  banda high   | []
```

Sin configurar nada y sin comprometer nada: basta con que YouTube Music lo ponga
arriba. Y la pool de audio es compartida (D-03), así que la grabación equivocada
no estropea una biblioteca, estropea la de todos los usuarios del servidor.

La corrección es además el diseño más simple: `video_type` es el campo que de
verdad dice qué es la grabación, y no depende de adivinar qué significó un
estante de una API reconstruida por ingeniería inversa. La etapa se sigue
guardando, pero como dato para las métricas de §15.5, no como regla.

**Y es una desviación del texto normativo, dicha a propósito.**
`matching-baseline.md` §13.2 escribe la degradación como «candidato que
venía de la búsqueda de vídeos». La implementada es **más amplia por un lado y
más estrecha por el otro**: degrada un vídeo lo encuentre quien lo encuentre,
y **no** degrada un audio oficial por el hecho de haber salido en el estante de
vídeos. La redacción del baseline da por equivalentes «estante» y «es un
vídeo», y dejó de serlo en el momento en que la etapa A trajo las dos cosas
mezcladas. La intención de §13.2 -- que una grabación que no es el audio
oficial no se asocie sola -- se cumple mejor así, y la literalidad no se
cumplía en absoluto.

### 12.2 S2, S3 y S4: el mismo rastrillo, pisado el día que se quitó

Los tres son la misma forma, y es la de M11-8: **una variable de entorno que
apaga una garantía**. M11-8 puso un suelo a `BAND_HIGH_MIN` porque con el corte
en cero cualquier candidato era banda Alta. La delta de §10 creó cuatro mandos
nuevos para cumplir la invariante 5 (CR-4) y ninguno llevaba el mismo cuidado.

Lo que S3 enseña y S2 no: no basta con poner un suelo al umbral si **el otro
operando de la comparación** también es configurable. El suelo miraba
`high_min`; la forma barata de cruzarlo era subir un peso. Y no hacía falta un
valor absurdo: 20 donde el defecto es 10 es una calibración plausible.

La corrección no acota los valores, que sería calibrar desde la configuración y
cerrar la invariante 5. Acota **el orden**: una coincidencia parcial tiene que
valer menos que la completa del mismo componente, y una penalización tiene que
penalizar. Y unos pesos ajustados se **anuncian** al arrancar, por el mismo
motivo que `baseline_mode`: una instancia que puntúa distinto y no lo dice es
indistinguible de una normal una vez que el proceso corre.

### 12.3 Verificación

Las cuatro correcciones se verificaron **rompiéndolas a propósito**: 11
mutaciones, y cada una tiene que hacer fallar la prueba que dice protegerla.

Las mutaciones van en los dos sentidos. Quitar la guarda contesta «¿se detecta
el agujero?». Ponerla demasiado estricta -- `minimum=2` en el margen,
desigualdad estricta en la cadena de duración, rechazar cualquier ajuste de
pesos -- contesta la otra mitad: «¿se detecta que la invariante 5 quedó
cerrada?». Sin la segunda, una validación que rechazara todo pasaría la mitad de
estas pruebas.

```
[S1]         detectada: la degradación por vídeo no existe            (3 failed)
[S1-inv]     detectada: degrada también a quien no declaró tipo       (1 failed)
[S2]         detectada: la cadena de duración no se valida            (2 failed)
[S2-inv]     detectada: la cadena exige desigualdad estricta          (1 failed)
[S3]         detectada: los pesos no se acotan                       (10 failed)
[S3-inv]     detectada: se acota el orden pero se prohíbe calibrar    (1 failed)
[S3-dur]     detectada: la cadena de duración falta en _WEIGHT_CHAINS (2 failed)
[S3-log]     detectada: unos pesos ajustados no se anuncian           (1 failed)
[S3-log-inv] detectada: se anuncia en cada arranque                   (1 failed)
[S4]         detectada: el margen puede ser cero                      (1 failed)
[S4-inv]     detectada: el mínimo del margen sube a 2                 (1 failed)
```

### 12.4 Lo que la re-auditoría dejó mirado y no encontró

- **Los privilegios de `0012`** se comprueban ejecutando contra `melora_ci`, con
  negativos *y* positivos: que `melora_app` no pueda borrar ni reatribuir un
  expediente, y que sí pueda marcar uno como resuelto. Es lo que faltaba en la
  primera versión de esas pruebas (CR-11).
- **El coste de la prueba de saturación.** Levanta `min(32, cpu+4) × 2` hilos en
  un pool propio del proveedor y los libera al salir. Es un pico acotado y
  liberado, no una fuga; y por debajo de ese número la prueba no demuestra nada,
  que es cómo nació.
- **`scripts/resolve_real_tracks.py`** imprime texto que viene del proveedor.
  Los caracteres de control ya se eliminan en el límite (`_text` filtra toda la
  categoría Unicode `C`), así que una secuencia ANSI en el nombre de un artista
  no llega a la terminal. El saneado está en el sitio correcto: el adaptador.

### 12.5 S5: la deduplicación se quedaba con la copia más pobre

Encontrado **repitiendo la ejecución real de §11** después de corregir S1, y es
una regresión mía de CR-3. Lo que apareció:

```
'Bohemian Rhapsody' — Queen     PREGUNTA  75   («duración desconocida en algún lado»)
"Don't Stop Me Now" — Queen     PREGUNTA  75   («duración desconocida en algún lado»)
```

Las tres fáciles resolvían solas con 100 de 100 en §11. Dos dejaron de hacerlo.

La causa no es el proveedor. El estante `top` devuelve **los mismos `video_id`**
sin duración y sin álbum:

```
top:    BSTsnWoslP4  dur=None  album=None                    'Bohemian Rhapsody'
songs:  BSTsnWoslP4  dur=355   album='A Night At The Opera'   'Bohemian Rhapsody'
```

La etapa A corre primero y `_absorb` se quedaba con la primera aparición, así
que el candidato canónico era el empobrecido: la duración puntuaba 0 y degradaba
la banda a Media. El estante que añadí para **mejorar** el recall estaba
estropeando el camino principal.

**La corrección no es «quedarse con la última».** Es fusionar rellenando solo
ausencias -- lo que una aparición ya dijo no se reescribe, o el resultado
volvería a depender del orden de las etapas, que es el problema del baseline que
§7.2 documenta -- y **volver a pasar los filtros duros sobre la fila fusionada**.
Esto último no es un detalle: una fila sin duración pasa el filtro de §13.1 por
vacuidad, y si el veredicto se congelara en esa primera aparición, completar los
datos habría cambiado un fallo de precisión por un agujero.

Verificado con cuatro mutaciones, una por cada forma de equivocarse:

```
[S5-no-fusiona]    detectada: la primera aparicion gana, como antes          (2 failed)
[S5-sobrescribe]   detectada: la ultima aparicion gana                       (1 failed)
[S5-sin-refiltrar] detectada: el veredicto se congela en la primera fila     (1 failed)
[S5-disponible]    detectada: un no-disponible declarado despues se ignora   (1 failed)
```

Y la ejecución real repetida después de la corrección, que además mejora sobre
§11: `Smells Like Teen Spirit` ya no elige la *Devonshire Mix*, porque la
grabación de `Nevermind` recupera su duración y su álbum y gana limpiamente.

```
'Bohemian Rhapsody' — Queen            RESUELTO  banda high, score 100
"Don't Stop Me Now" — Queen            RESUELTO  banda high, score 100
'Smells Like Teen Spirit' — Nirvana    RESUELTO  banda high, score 100
'...No Existe... 12345' — '...98765'   NO_CANDIDATES
'Bohemian Rhapsody (Live Aid)' — Queen NO_CANDIDATES
```

### 12.6 Por qué la batería no podía ver S5

El doble del proveedor devolvía filas **completas en todos los estantes**, y esa
era exactamente la diferencia que importaba. Una prueba no encuentra lo que su
doble no sabe imitar, y el doble imitaba un proveedor más amable que el real.

Es la segunda vez en M11 que el mismo doble oculta un problema: CR-8 fue que
todos los estantes salían de la misma lista, así que la prueba de la fusión de
etapas no probaba nada. Las dos veces, lo que lo destapó fue **ejecutar contra
YouTube Music de verdad**, y es la razón por la que `scripts/resolve_real_tracks.py`
existe aunque sus resultados no se puedan afirmar.

### 12.7 Estado al cerrar la re-auditoría

- `1186 passed, 3 skipped` contra `melora_ci`.
- Las cinco correcciones verificadas por mutación: 15 mutaciones, todas
  detectadas, en los dos sentidos (quitar la guarda y apretarla de más).
- S2, S3 y S4 comprobados **dentro del contenedor**, no solo en el host: las
  tres configuraciones hostiles impiden cargar los ajustes (AT-9).
- Imagen reconstruida, API arranca y responde, esquema en
  `0012_matching_privileges`.

### 12.8 Y van catorce

S1 y S5 son el caso más claro de la serie: **la corrección de un hallazgo abrió
otros dos**. Añadir el estante sin filtro era correcto y sigue siéndolo. Lo que
falló fue no volver a mirar qué dependía de las suposiciones que acababa de
romper, y eran dos:

- «estante de vídeos» y «es un vídeo» eran lo mismo (S1),
- las filas de cualquier estante traen los mismos campos (S5).

Las dos eran ciertas hasta que añadí un estante que devuelve vídeos mezclados
con canciones y con menos metadatos, y ninguna estaba escrita en ningún sitio
donde se pudiera comprobar: vivían en código que no toqué.

La lección operativa, que es nueva: **cuando una corrección añade una fuente de
datos, hay que volver a mirar a todo lo que consume esa fuente**, no solo a lo
que se editó. Y hay que volver a ejecutar contra el proveedor real, porque el
doble imita un proveedor más amable que el de verdad.

---

## 13. El defecto que se escapó a los tres gates (2026-10-06)

Encontrado **al empezar M12**, leyendo qué le había dejado M11. No lo vio la
auditoría de seguridad, ni la revisión, ni la re-auditoría.

`_STAGES` en la migración `0011` era `("search", "album_rescue")`. La revisión
(CR-3) encontró que la fusión de etapas no existía y que faltaban dos de las
cuatro búsquedas del baseline; al añadirlas llegó `Stage.VIDEO_SEARCH`, y la
migración ya estaba escrita.

**Consecuencia:** cualquier expediente con un candidato del estante de vídeos
falla al guardarse, con una violación de `ck_match_candidate_stage`. Y como
`store.save` va a propósito en la misma transacción que la operación que lo
motivó -- para que no queden expedientes huérfanos ni acciones sin rastro --, lo
que se cae no es el expediente: es la operación entera.

No había datos mal porque nada en producción llamaba todavía a `resolve()`. El
agujero era **latente**, y se abría en el momento en que M12 conectara la
primera ruta. Y no era un caso raro aplazable: la etapa C solo corre cuando el
estante de canciones no devuelve **nada**, es decir en las pistas difíciles, que
son exactamente las que acaban en «Needs your pick».

### 13.1 Por qué ninguna prueba lo vio

Dos pruebas correctas con un hueco justo entre ellas:

- La del resolvedor afirma `resultado.chosen.stage is Stage.VIDEO_SEARCH`, y es
  correcta -- pero corre **sin base de datos**.
- Las de integración sí escriben contra PostgreSQL, y **ninguna fabricaba un
  candidato de esa etapa**. El ayudante `_scored` fijaba
  `stage=Stage.SEARCH`, así que ninguna prueba *podía* pedir la que fallaba.

El valor existía en Python, no existía en el esquema, y nadie comparaba las dos
listas.

### 13.2 El arreglo general: AT-11

La migración `0013` amplía los dos constraints -- `stage` en `match_candidate` y
`resolved_by_stage` en `match_resolution`, que tenían el mismo hueco --, pero
eso solo cierra este caso.

**AT-11** (`tests/architecture/test_enums_match_check_constraints.py`) compara
cada enum del dominio con la tupla de su migración. Añadir un miembro sin tocar
el esquema es ahora un fallo de esa prueba, no un fallo en producción tres
milestones después. Importa ya: M12 va a usar `dismissed` y `expired`, que
`0011` dejó preparados, y va a tocar `request_kind`.

Dos detalles del diseño de AT-11:

- **No compara por igualdad**, sino que exige que Python no produzca nada que el
  esquema rechace. El esquema puede ir por delante -- `0011` ya dejó tres
  estados para M12 --, y exigir igualdad prohibiría preparar una migración por
  adelantado, que es justo lo que hay que poder hacer.
- **No nombra la migración.** La primera versión ataba cada enum a un archivo
  concreto, y eso es un mantenimiento esperando a fallar: `0013` tuvo que
  reemplazar el constraint de `0011`, y la próxima vez habría que acordarse de
  volver aquí. Busca la definición vigente, la de la migración más reciente que
  la define.

### 13.3 Y el control positivo que escribí para no estar ciego, estaba ciego

La contraprueba -- «una etapa inventada sigue rechazándose», que existe para que
`0013` no pueda arreglar el defecto *quitando* el constraint -- afirmaba
`sqlstate == '23514'`, o sea **alguna** violación de `CHECK`. Y
`match_candidate` tiene cinco:

```
ck_match_candidate_stage
ck_match_candidate_band
ck_match_candidate_discard_reason
ck_match_candidate_scored_xor_discarded
ck_match_candidate_score_range
```

La fila que insertaba no traía ni puntuación ni motivo de descarte, así que
saltaba el XOR, **no** el de la etapa. Medido: con `0013` mutado para que el
constraint fuera `stage IS NOT NULL`, la prueba seguía verde.

Arreglado completando la fila para que solo la etapa esté mal, y afirmando el
**nombre del constraint** en vez de la clase de error. En una tabla con cinco
`CHECK`, «alguna violación de CHECK» es una aserción que casi cualquier fila mal
formada satisface.

Y faltaba la contraprueba del otro constraint: con `0013` mutado para ampliar
solo uno de los dos, **ninguna prueba fallaba**.

### 13.4 Y el arnés de mutación también mentía

Dos de las tres mutaciones salieron «ciegas» en la primera pasada, y no era
culpa de las pruebas: el arnés degradaba la base **con el código ya mutado**, así
que el `downgrade()` mutado no restauraba el estado previo a `0013` y la base se
quedaba con los constraints buenos de la ejecución anterior. La mutación nunca
llegaba al esquema.

Corregido degradando con el código bueno, mutando después, y dejando que la
fixture aplique la migración mutada. Con eso, las tres se detectan.

Vale la pena dejarlo escrito porque es un modo de fallo nuevo: hasta ahora una
mutación no detectada significaba «la prueba está ciega». Aquí significaba «el
arnés no aplicó la mutación», y las dos cosas se parecen desde fuera. Una
mutación que no llega al código bajo prueba no demuestra nada, igual que una
prueba verde no demuestra que el código esté bien.

### 13.5 Y van quince

El patrón no es nuevo, pero su sitio sí: **el límite entre dos capas que cada una
prueba bien**. Lo mismo que S5 -- donde el doble del proveedor era más amable que
el proveedor real --, aquí el dominio y el esquema estaban cada uno comprobado y
nadie comprobaba que coincidieran.

Las tres veces que esto ha pasado en M11, lo que lo destapó fue cruzar el
límite: ejecutar contra YouTube Music real, escribir contra PostgreSQL real,
comparar el enum con la migración.

---

## 14. Medir la tasa de preguntas, y el fallo que escondía (2026-10-06)

El owner preguntó, hablando de M12: *"si le doy a descargar una playlist esta
ventana se abrirá 30-40 veces"*. La respuesta honesta era «no lo sé». Los
umbrales son hipótesis sin calibrar (D-60) y nadie había contado nunca.

`scripts/measure_ask_rate.py` cuenta: 30 canciones conocidas contra YouTube
Music real, repartidas en las cuatro salidas del contrato.

### 14.1 La progresión, que es el resumen

| | resuelta sola | pregunta | no encontrada |
|---|---|---|---|
| medición inicial | 21 (70%) | **7 (23%)** | 2 (6%) |
| sin la degradación del álbum (D-111) | 25 (83%) | 3 (10%) | 2 (6%) |
| con mis duraciones corregidas | 27 (90%) | 2 (6%) | 1 (3%) |
| con el separador de invitados arreglado | **28 (93%)** | **1 (3%)** | 1 (3%) |

Para una playlist de 40: **una o dos ventanas**, no nueve y desde luego no
cuarenta.

### 14.2 Los tres hallazgos, en orden de importancia

**1. El álbum bloqueaba en vez de ordenar (D-111).** 4 de las 7 preguntas
iniciales eran solo por el álbum, las cuatro con 95 de 100 y con título, artista
y duración exactos: YouTube Music sirviendo el tema desde un remaster o un
grandes éxitos. Downtify usa el álbum para preferir una candidata, nunca para
rechazarla; Melora lo había convertido en una duda que bloquea. Detalle completo
en D-111.

**2. Mis propias duraciones explicaban dos de las cinco, y eso también enseña
algo.** Las cinco duraciones de mi lista de prueba estaban mal:

```
With or Without You   puse 236 s   son 296   (un minuto entero)
Entre Dos Tierras     puse 325 s   son 351
Clandestino           puse 150 s   son 185
Lose Yourself         puse 326 s   son 322
Imagine               puse 183 s   son 187
```

`With or Without You` es el caso instructivo: Melora rechazó la grabación
correcta por durar 60 segundos más de lo pedido, que es **exactamente lo que
debía hacer**. Ahí la medición se equivocó, no el motor, y vale la pena dejarlo
escrito porque una tasa medida con datos malos habría llevado a «calibrar»
umbrales que no estaban mal.

**Pero corregir las cinco duraciones solo bajó de 5 a 3**, no a 0: la tabla de
§14.1 lo dice. Las otras tres no eran mías, y una de ellas -- `With or Without
You` otra vez, ya con su duración buena -- es la que destapó el defecto del
punto 3. Una versión anterior de esta sección decía que «las cinco eran errores
míos», que contradecía la tabla de arriba y exageraba en la dirección que me
dejaba mejor. Lo encontró la revisión de M12 (CR-7).

**3. El separador de artistas invitados se comía el título.** Y éste solo
apareció porque, corregidas las duraciones, quedó un caso que ya no tenía
excusa: `With or Without You` puntuaba 75 sobre 100 y caía a banda Media **sin
una sola degradación**, solo por no llegar al corte de 80.

La causa: `parse_title('With or Without You').core` devolvía **cadena vacía**.
`_FEATURING` se aplicaba al título entero y su `.+$` se comía todo lo que
viniera detrás del marcador, en cualquier posición:

```
'With or Without You'                 -> núcleo VACÍO
'Dancing With Myself'                 -> 'dancing'
'Gone With The Wind'                  -> 'gone'
'With a Little Help from My Friends'  -> núcleo VACÍO
'Feat of Clay'                        -> núcleo VACÍO
```

Con el núcleo vacío, el componente de título puntúa 0 en vez de 30. Treinta
puntos de cien, perdidos en cualquier canción cuyo título contenga « with » --
que son muchas -- o la palabra «feat» en prosa.

El comentario del patrón decía que era para «un `feat.` suelto, sin paréntesis,
al final del título», pero el patrón no exigía ni lo uno ni lo otro. Es otra vez
un comentario que describía la intención y no el código.

**El arreglo es asimétrico a propósito.** Dentro de un paréntesis se sigue
reconociendo todo, incluido `with`, porque `Título (with X)` es la convención
real de un crédito. En el texto corrido, `with` sale y `feat`/`feats` exigen el
punto. El razonamiento: perder un crédito escrito sin paréntesis cuesta **un
dato**; comerse el título cuesta **la canción**.

### 14.3 Por qué ninguna prueba lo vio

51 pruebas de `text.py`, y ninguna miraba un título con « with » o «Feat» en
prosa. Todas las de `parse_title` usaban títulos con etiquetas o con créditos
bien formados -- los casos que el parser existe para resolver --, nunca un
título normal que **contiene por casualidad** una palabra que el parser trata
como marcador.

Es el mismo hueco que S5 y que el `video_search` de §13: el código estaba
probado para lo que hace, no para lo que puede confundir. Y las tres veces lo
destapó salir del banco de pruebas -- allí contra YouTube Music real, aquí
contra títulos de canciones de verdad.

Cerrado con siete títulos en prosa, cinco créditos de verdad como control
positivo, y la asimetría afirmada de frente. Cuatro mutaciones, todas
detectadas, incluida la que «arregla» el problema dejando de reconocer
cualquier crédito.

### 14.4 Lo que sigue abierto, con sus nombres

> **Corregido el 2026-10-07 en §15.** Las dos duraciones de abajo eran mías y
> estaban mal, así que el diagnóstico de este apartado era falso. Se deja el
> texto original porque la corrección sólo se entiende viéndolo.

De las 30, dos no acaban bien:

- **Clandestino** (Manu Chao): sobrevive una sola candidata, un vídeo sin
  duración declarada. La grabación de estudio de 185 s **existe en el catálogo**
  -- se ve consultando el estante de canciones directamente -- y no llega a
  candidata. Sin diagnosticar.
- **Entre Dos Tierras** (Héroes del Silencio): unas veces no encuentra nada y
  otras encuentra la grabación correcta degradada por no ser el audio oficial.
  Varía entre ejecuciones, que es el orden de relevancia de YouTube Music
  cambiando.

Las dos son casos de un catálogo desordenado, con muchas versiones en directo, y
las dos acaban en el lado seguro: preguntar o no inventar. Quedan anotadas para
la calibración de §15, no como fallos a tapar hoy.

### 14.5 Lo que esta medición no dice

Treinta canciones conocidas no son un corpus. Son tres órdenes de magnitud menos
que lo que D-60 necesita, y están sesgadas hacia lo que yo elegí: rock y pop de
catálogo, con un puñado en español. Un corpus real tendría temas oscuros,
ediciones regionales, singles sin álbum y música sin etiquetar, que es donde
esto se romperá.

Lo que la medición sí hace es convertir «no lo sé» en «3% con estas treinta»,
que es suficiente para decidir si M12 es una ventana para casos raros o un peaje
en cada importación. Era lo que había que saber.

## 15. La etapa de álbum estaba apagada, y lo encontró una pregunta (2026-10-07)

> Las referencias a «§15.x» del resto de este documento apuntan a
> `matching-baseline.md`, no aquí. Esta sección es la decimosexta vuelta a la
> misma lección y se numera a continuación de §14.

El owner no reportó un fallo. Preguntó una cosa razonable: *"me preocupa el caso
de Clandestino, puedes mirar como downtify realiza las busquedas quiero
asegurarme que no estés haciendo algo mal"*. Mirar cómo busca Downtify destapó
dos cosas, y la segunda es peor que la primera.

### 15.1 El adaptador leía un campo que YouTube Music no manda

Medido contra la API cruda, dos consultas distintas:

```
claves de una fila de álbum:
  ['artists', 'browseId', 'category', 'duration', 'isExplicit',
   'playlistId', 'resultType', 'thumbnails', 'title', 'type', 'year']
  title='Clandestino'    artist=None  artists=[{'name': 'Manu Chao', ...}]
  title='Back In Black'  artist=None  artists=[{'name': 'AC/DC', ...}]
```

No existe `artist`. `_album_ref_from_row` leía `row.get("artist")`, de modo que
`AlbumRef.artist` salía **siempre vacío**.

De dónde salió el singular: Downtify lee `result.get('artists')` y **fabrica él**
la clave `artist` uniendo los nombres (`providers.py:224`,
`'artist': ', '.join(artists)`). Leí la forma de *salida* de Downtify y la anoté
como la forma de *entrada* de la API. El comentario del adaptador, el docstring
de `AlbumRef` y el de `artist_set` afirmaban los tres lo mismo, y los tres
estaban mal.

### 15.2 La consecuencia: la etapa E no aceptaba ningún álbum

Y aquí mi primer diagnóstico fue del revés. Le dije al owner que la verificación
de D-108 «no podía comprobar nada» y que todo salía degradado. Él respondió
*"espera espera, creo que ya estas alucinando"*, y tenía razón: ejecutándolo, el
código hace lo contrario.

```
verify_album_rescue=True:   elegido=None          verificado=True
verify_album_rescue=False:  elegido='Clandestino' verificado=False
```

`_pick_album` hace `continue` cuando el álbum no trae artista -- descarta --, así
que con la verificación puesta, que es el valor por defecto, **la etapa E no
aceptaba ninguno**. Estuvo apagada todo M11.

Lo retorcido es el único caso que seguía pasando: con un objetivo sin artistas
`can_verify` es falso y el álbum entra por título solo. Es decir, la ruta
funcionaba **sólo en el caso que D-108 quería cerrar**.

No fue un falso positivo, fue un falso negativo. La dirección importa: un
agujero habría metido álbumes de tributo; esto sólo apagó un último recurso. Pero
la diferencia la decidió la suerte, no el diseño.

### 15.3 Por qué ninguna prueba lo vio, y esta vez no vale la excusa de siempre

En §12.6 y §13.1 la explicación fue «el doble no ejercita la traducción». Aquí no
sirve, porque **la prueba de la traducción existía y pasaba en verde**:

```python
"browseId": "MPREb_IInSY5QXXrW",
"title": "(What's The Story) Morning Glory?",
"artist": "Oasis",          # un campo que la API no manda nunca
...
assert album.artist == "Oasis"
```

Escribí la fila a mano, con la clave que creía, y la prueba confirmó mi creencia
en lugar de comprobar la realidad. Una prueba cuya entrada se inventa no prueba
la traducción: prueba que sé copiar mi propio error dos veces.

La contraprueba de D-108 (`test_la_etapa_E_acepta_el_album_del_artista_correcto`)
tampoco podía verlo: construye `AlbumRef` con el artista ya puesto, saltándose
justo el paso roto.

**La regla que sale de aquí:** la entrada de una prueba de traducción se
**captura** del proveedor, no se escribe de memoria. Queda fijada con una
regresión que pone la fila real, otra con varios artistas, y una tercera que
falla si alguien vuelve a leer el singular. Comprobado por mutación: cambiar la
clave de vuelta a `artist` pone dos pruebas en rojo.

### 15.4 Y van dieciséis

Quince veces lo mismo, y la dieciséis añade un matiz nuevo. Las anteriores eran
«el código no hace lo que dice el comentario». Esta es **«el dato de prueba no es
el dato real»**, y es más difícil de ver porque la batería está verde.

Es el mismo error que las cuatro duraciones mal sembradas de §15.5. En los dos
casos inventé el dato de entrada y luego interpreté el resultado como un fallo
del motor. El motor estaba bien las cuatro veces.

### 15.5 Cuatro duraciones mías, y el motor tenía razón las cuatro

`Clandestino` no fallaba por el orden de relevancia ni por nada del motor:

| | sembrado | real | qué es el número sembrado |
|---|---|---|---|
| Clandestino | 185 | **150** | la versión de `Audio Imago`, otro artista |
| Entre Dos Tierras | 351 | **369** | ninguna grabación real |

Las dos medidas contra el álbum y contra el estante de canciones, que coinciden.
Los 185 s eran los de una **versión ajena**, así que el objetivo describía una
grabación que no era la buscada y el motor rechazaba la correcta por 35 segundos
de diferencia. Haciendo exactamente lo que debe.

Con las dos corregidas, y la etapa E viva por primera vez:

| | resuelta sola | pregunta | no encontrada |
|---|---|---|---|
| §14.1, última fila | 28 (93%) | 1 (3%) | 1 (3%) |
| con las dos duraciones corregidas | **29 (96%)** | **1 (3%)** | 0 |

La única pregunta que queda está **justificada**: ofrece `TyA-oz7lSrc`, Manu Chao,
149 s, con 95 de 100, y pregunta porque es un videoclip y no el audio oficial.
Encuentra la grabación correcta y duda de la etiqueta, que es el comportamiento
pedido.

### 15.6 Lo que esto destapó, y es una decisión del owner

Investigando esa última pregunta apareció algo que **no se ha tocado**. La
grabación perfecta -- `b4tTvUmxdeE`, Manu Chao, 150 s, audio oficial -- es la
**primera** fila del estante de canciones... pero sólo si la consulta es
`"Clandestino Manu Chao"`. Con la del baseline, `"Manu Chao Clandestino"`,
no aparece en las veinte primeras y la primera fila es *Me Gustas Tu*, otra
canción:

```
'Manu Chao Clandestino'  -> songs[0] = 'Me Gustas Tu'       (otra canción)
'Clandestino Manu Chao'  -> songs[0] = 'Clandestino' 150 s ATV  (la buena)
```

§3.1 pone los artistas primero porque es lo que hace Downtify, y está copiado
fielmente: `query = f'{artists_q} {title}'` (`providers.py:854`). O sea que el
3% restante es heredado del buscador, no nuestro.

Invertir el orden resolvería este caso. **No se cambia**, porque D-60 prohíbe
tocar el comportamiento base sin datos, y un caso no son datos: cambiar la
consulta cambia qué devuelve el buscador para las treinta, y para las otras
veintinueve lo que hay ahora funciona. Queda como **D-114**, con el dato medido,
para decidirlo con corpus en la calibración.
