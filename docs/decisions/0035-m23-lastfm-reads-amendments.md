# ADR-0035: Lecturas de Last.fm para M23, enmiendas por lo medido

- Status: Accepted (D-304)
- Date: 2026-10-31
- Enmienda: ADR-0014 (§2, §4.1, §4.4, §5, §6.1, §7.4 y abiertos 2-5 y 8), ADR-0012 (§6, §7) y `docs/specifications/integrations/lastfm.md` (§6.2, §6.3, §11.3.C).
- Enmendado el 2026-12-11 (D-459): el error 33 en lectura y `personalization.reason_code`; ver «Enmienda 2026-12-11 (D-459)» al final.
- Enmendado el 2026-12-12 (D-462/D-463/D-464): el punto 8 queda derogado; ver «Enmienda 2026-12-12» al final.
- Origen: `docs/research/lastfm-official/mediciones-m23.md` (R1-R7, medido por el owner el 2026-10-31), `docs/discovery/m23-lastfm-reads.md` §5, y D-303. Lo que no se menciona aquí sigue vigente.
- Aplicación: `docs/specifications/m23a-signals.md`. Los puntos 1, 2 y 5 se aplican de verdad a partir de M23b o M23c, porque M23a no genera mixes.

## Context

Los ADR se escribieron con la documentación de Last.fm, sin medir. La medición desmiente o concreta varias cosas, y D-303 decidió otras. Sin corregirlo, una implementación de M23 se apoyaría en un método que devuelve vacío sin avisar. Hay además dos huecos: métodos sin clase de prioridad, y un reparto 20/80 que M22 aplazó sin decir cómo se aplica.

## Decision

1. **Radio se construye por artista, no por pista.** `track.getSimilar` devuelve vacío con HTTP 200 y sin error en pistas recientes `[MEDIDO R1]`, y el corte no es limpio (*bad guy*, 2019). No se apoya nada obligatorio en él, y en M23 no se implementa: sale del puerto `RecommendationProvider` la operación `getSimilarTracks`. Radio usa `artist.getSimilar` + `artist.getTopTracks` desde el artista de la semilla. **Deja de ser similitud por pista**, y así hay que decirlo.

2. **Género por etiquetas de artista.** `user.getTopTags` no es perfil: mide cuánto etiqueta el usuario `[OFICIAL]`, y en la cuenta real trae 1 elemento `[MEDIDO R6]`. No se lee y sale de las señales. `genre` usa las etiquetas de los artistas top del usuario, ponderadas por `count` `[MEDIDO R4]`, y de ahí `tag.getTopTracks`. `tag_coverage` lee `artist.getTopTags`.

3. **`mbid` no es identidad.** Pista: 19 % en `user.getTopTracks` `[MEDIDO R6]`, y `artist.getTopTracks` cae de 100 % a 4 % según se pagina `[MEDIDO R3]`. Ni se guarda ni se envía. La identidad es la clave normalizada de ADR-0001; dos homónimos comparten clave, y se acepta.

4. **`match` en una sola escala.** `artist.getSimilar` y `track.getSimilar` dan 0..1 `[MEDIDO R1, R2]`; el 10,95 del ejemplo oficial no aparece. Sin normalización, con `CHECK` en la columna, y un valor fuera de rango descarta la fila.

5. **Daily de 1 a 6, y sin suelo de reproducibles** `[OWNER D-303.6, D-303.2]`. Daily numerados según los grupos claros de gustos, con tope `daily_mix_max` = 6, configurable; los define M23b. `mix_min_items` = 12 sigue, y un mix se publica aunque ninguna pista tenga audio: **no existe `min_available_items`**, lo que cierra A14 abierto 5. Nombres, D-303.6 (abierto 2). Refresco manual: no, D-303.7 (abierto 3). Desglose al usuario: «sólo el estado», D-303.10, con la pregunta de M23a P1 pendiente (abierto 4).

6. **Clases de los métodos sin clase, y el 20/80 aplicado.**
   - Clases: `artist.getTopTracks`, `artist.getTopTags`, `tag.*`, `chart.*`, `geo.*`, `user.getWeeklyTrackChart` y `user.getRecentTracks` página 1 con ventana: **P4**. `user.getRecentTracks` histórico: P5, como estaba.
   - Reparto: dos cubetas en memoria del worker, que se llenan a `0,2·r` y `0,8·r`. El fondo nunca toca la interactiva; la interactiva, vacía, sí usa la de fondo. Dentro del fondo, prioridad estricta por umbral de fichas.
   - AIMD: `r` persiste en `lastfm_instance_state`, arranca en 1 req/s, sube 0,05 cada 300 éxitos hasta 2 y se reduce a la mitad con un 29 de cualquier proceso. **Todo es presupuesto interno, no un límite de Last.fm.**
   - `api` no reserva cubeta: sus límites de M22 siguen, y su parte es el hueco que el fondo deja.
   - Equidad: turno de cuanto fijo al usuario servido hace más tiempo, sin tabla de déficit. Equivale a DRR de pesos iguales. La prioridad por actividad (A14 §3.2.6) se aplaza a M23b.

7. **Evaluación en el barrido inicial.** Hasta tener sondeadas las 10 semillas, `readiness` se evalúa en cada turno, no cada 6 h, y también al cambiar `Use my history`. Motivo: 5 llamadas cada 6 h tardarían un día en dar el primer estado real. El resto de A14 §4.4 sigue.

8. **Nuevo prerrequisito duro:** al menos una señal de Last.fm guardada. Sin él, un perfil ilegible con muchos datos locales llegaría a `ready` sólo con esos datos, contra D-14. (enmendado 2026-12-12, ver final)

9. **Señales locales sin doble cuenta.** Peso por `max(Last.fm, Melora)`, no por suma, porque Melora ya scrobblea. Precisa la frase de A14 §2 «suman sobre el mismo eje».

10. **`Use my history` en servidor** `[OWNER D-303.5]`. Apagado, el motor no lee `listen`; Last.fm sigue. La preferencia sobrevive a desvincular. Alcance sobre likes y seguidos, pendiente de M23a P2.

11. **Lecturas por POST, sin firma ni `sk`,** medido en R8, con la `api_key` en el cuerpo y fuera de la URL y de los registros, por prueba. Error en el cuerpo antes que el código HTTP `[MEDIDO R5]`. El error 6 se decide por método; los parámetros vacíos no salen. **Lectura `user.*` con perfil privado: `[A MEDIR]`,** y el comportamiento por defecto es conservar los datos, no reintentar con `sk` y no tocar el vínculo.

12. **`autocorrect=1` sólo en `artist.*`;** la semilla no se reescribe (cierra A14 abierto 8). Efecto `[A MEDIR]`.

13. **M23a publica `warming` con `reason_code = generation_not_available`** para un motor `ready`, porque aún no hay generación. **M23b lo retira** y vuelve a `initial_generation_pending` de A14 §4.3. `state = ready` no se publica mientras no haya un mix.

## Options considered

- **`track.getSimilar` con vía alternativa por artista.** Rechazada: un doble camino para un resultado que hay que justificar igual, y `[MEDIDO R1]` no da un corte con el que decidir.
- **Cubetas compartidas en PostgreSQL entre `api` y worker.** Exacta y válida con varios workers, pero una escritura por petición para un reparto cuyo tráfico interactivo es mínimo. Se reconsidera con un segundo worker, igual que el resto de ADR-0014.
- **Publicar `ready` del motor.** Rechazada: el cliente lo interpreta como «hay mixes» y hoy enseñaría la maqueta.

## Consequences

- Radio pierde la similitud por pista; es una pérdida real frente a D-13 en lo que el usuario oiría, no sólo de implementación.
- El 20/80 es aproximado frente a `api`, y deja de ser cierto con más de un worker: hay que revisarlo entonces.
- `ADR-0002 §2.4` conserva `getSimilarTracks` y `getTags` por usuario en su texto; manda este ADR.

## Validation / revisit trigger

- Un 29 recurrente, o más de un worker: cubetas en base.
- `artist.getSimilar` se degrada como `track.getSimilar`: reabrir proveedor (`m23-lastfm-reads.md` §4).
- Una medición del perfil privado que contradiga el punto 11.

## Anexo: textos a sustituir en otros documentos

Aplicado el 2026-10-31.

**`docs/specifications/integrations/lastfm.md`**

| Línea | Fragmento actual | Nuevo |
|---|---|---|
| §6.2, pistas similares | `Devuelve \`match\`` | ``Devuelve `match` 0..1 [MEDIDO R1]; **vacío con HTTP 200 y sin error en pistas recientes**, no se usa (ADR-0035)`` |
| §6.2, tags del usuario | `` `limit`; devuelve `name`, `count`, `url` `` | ``Ídem; mide lo que el usuario etiqueta, 1 elemento en la cuenta real [MEDIDO R6]: **no es perfil de género**, no se usa (ADR-0035)`` |
| §6.2, tags de un artista | `Devuelve tags con su peso` | ``Devuelve tags con `count` [MEDIDO R4]; el ejemplo oficial no lo muestra`` |
| §6.2, nota final | (añadir) | ``**Medido [R1, R3, R6]:** `mbid` poco fiable, no es identidad. Error 6 con HTTP 200 en pista o artista desconocido; `user.*` de usuario inexistente da 404 y 6, salvo `user.getTopTags`, que da 200 vacío. `error` del cuerpo antes que el código HTTP.`` |
| §6.3, Genre | ``**Genre Mix:** `user.getTopTags` + `artist.getTopTags` → `tag.getTopTracks`.`` | ``**Genre Mix:** `artist.getTopTags` de los artistas top del usuario, por `count` → `tag.getTopTracks`. `user.getTopTags` no sirve (ADR-0035).`` |
| §6.3, Radio | ``**Melora Radio:** mezcla de las anteriores con `track.getSimilar`.`` | ``**Melora Radio:** `artist.getSimilar` + `artist.getTopTracks` desde el artista de la semilla: similitud **por artista**. `track.getSimilar` vacío en pistas recientes [MEDIDO R1] (ADR-0035).`` |
| §6.3, Deep Cuts | (añadir al final) | ``Profundidad: `mbid` y calidad caen con la página [MEDIDO R3].`` |
| §11.3.C, fila P4 | `` `user.getTop*`, `artist.getSimilar`, `track.getSimilar`, `tag.*` `` | `` `user.getTop*`, `user.getRecentTracks` página 1 con ventana, `user.getWeeklyTrackChart`, `artist.*`, `tag.*`, `chart.*`, `geo.*` (ADR-0035)`` |

**`docs/decisions/0012-lastfm-integration.md`**

| Línea | Fragmento actual | Nuevo |
|---|---|---|
| §6, implementa | `` `getTopArtists`, `getLovedTracks`, `getSimilarArtists`, `getSimilarTracks`, `getTags`, `getRecentScrobbles` `` | `` `getTopArtists`, `getTopTracks`, `getLovedTracks`, `getSimilarArtists`, `getArtistTags`, `getRecentScrobbles` (enmienda ADR-0035, 2026-10-31: sin `getSimilarTracks` ni etiquetas por usuario) `` |
| §6, usuario sin señales | `estado \`warming_up\` de **D-49**` | ``estado `warming` de **D-49** (vocabulario de ADR-0009 §8)`` |
| §7, fila P4 | `` `user.getTop*`, `artist.getSimilar`, `track.getSimilar`, `tag.*` `` | Como en `lastfm.md` §11.3.C |
| §7, reparto | (añadir tras «Aplazado a M23…») | ``Aplicación en M23: ADR-0035 punto 6.`` |

**`docs/decisions/0014-personalization-and-mix-generation.md`**

| Línea | Fragmento actual | Nuevo |
|---|---|---|
| Cabecera | (añadir) | ``**Revisión 2026-10-31 (ADR-0035, D-303, mediciones-m23):** Radio por artista, género por etiquetas de artista, `mbid` fuera, `match` 0..1, sin suelo de reproducibles, 1-6 Daily, evaluación en el barrido inicial, prerrequisito de una señal de Last.fm y `max` en lugar de suma.`` |
| §2, tags del usuario | La fila entera | Eliminarla |
| §2, similares y tags | `` `(artist_key, tag_key, weight)` top 10 `` | ``igual, con `weight` = `count` medido`` |
| §4.4, primer punto | `como máximo cada \`readiness_eval_interval\` = **6 h**` | ``…, salvo en el barrido inicial (ADR-0035 punto 7)`` |
| §5, `genre` | `` `user.getTopTags` ∩ `artist.getTopTags` → `tag.getTopTracks` `` | `` `artist.getTopTags` de los artistas top, por `count` → `tag.getTopTracks` `` |
| §5, `radio` | `` mezcla de las anteriores con `track.getSimilar` desde las pistas semilla `` | `` `artist.getSimilar` + `artist.getTopTracks` desde el artista de la semilla, **por artista** `` |
| §6.1, paso 2 | `` `artist.getSimilar` / `track.getSimilar` `` | `` `artist.getSimilar` `` |
| Abiertos 2, 3, 5, 8 | | Cerrados por ADR-0035 puntos 5 y 12. El 4 depende de M23a P1 |

## Enmienda 2026-12-11 (D-459): el error 33 en lectura

Desde ~2026-12-01 Last.fm devuelve `error: 33` («Pro Required», medido como HTTP 403 con el código en el cuerpo) a las lecturas cuando el dueño de la clave de API no tiene Last.fm Pro (`docs/research/lastfm-pro-alternatives.md`). Plan: `docs/plans/lastfm-pro-required-notice.md`. El estado de instancia «Pro requerido», la sonda y el Test de Administración están en la enmienda 2026-12-11 de ADR-0034 §2; aquí sólo lo que toca a las lecturas.

- **El 33 en lectura no es `UNREADABLE` y no cuenta como fallo.** Antes caía en `UNREADABLE` (reintento silencioso cada 24 h, contado como fallo). Ahora tiene su propio tipo, `LastFmReadErrorKind.PRO_REQUIRED` (`lastfm_client.py:470-471`), y `plan_read_error` lo planifica como `transient`, con espera `failure_backoff(1)`, **`counts_as_failure = False`**, `gate_error_code = 33` y fin de turno (`signal_turns.py:139-141`). No suma fallo ni al usuario ni a la semilla, y vale igual para señales, grafo, etiquetas y duraciones, que comparten `plan_read_error`.
- **Marca la puerta, no la para.** El lector traduce ese `gate_error_code` a `record_pro_required()` (`signal_reader.py:810-811`), nunca a `record_auth_failure`. Con «Pro requerido» puesto, `SignalReader` **no reclama a ningún usuario**: sólo intenta la sonda única. Scrobble y Now Playing siguen.
- **`personalization.reason_code = "lastfm_pro_required"`, derivado al servir.** Con `state = "insufficient"` y la instancia en «Pro requerido», `link_service` sustituye el `reason_code` publicado por `"lastfm_pro_required"` al construir la vista de `GET /api/v1/me/integrations/lastfm` (`link_service.py:177-189`). No se toca el CHECK de `personalization_readiness.reason_code` (0046), ni lo guardado, ni el `NOTIFY`: el evento `personalization.status_changed` sigue diciendo `insufficient_signals`, consecuencia aceptada. `state` no cambia, así que el contrato es aditivo.

## Enmienda 2026-12-12 (D-462/D-463/D-464)

Contexto y decisiones en ADR-0002 E.11-E.12; diseño en `docs/plans/listenbrainz-graph-provider.md` §1.9.

- **Punto 8, derogado.** Ya no hace falta una señal de Last.fm guardada. Su motivo era D-14, y D-462.2 la deroga: hay mixes para todo usuario con historial en Melora, tenga o no Last.fm vinculado. Las semillas del evaluador de readiness son la unión de `personalization_signal` y `listen`, y la cobertura de grafo se cuenta en cualquier proveedor legible (Last.fm sólo si funciona; ListenBrainz en lo guardado no caducado). Los demás prerrequisitos duros de ADR-0014 §4.1 siguen.
- **Punto 10, alcance ampliado:** con `Use my history` apagado, `listen` tampoco aporta semillas al evaluador.
- **Enmienda D-459, `reason_code`:** se sigue derivando al servir, sin migrar el CHECK de 0046.
