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
