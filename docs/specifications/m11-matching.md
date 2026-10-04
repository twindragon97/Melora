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
