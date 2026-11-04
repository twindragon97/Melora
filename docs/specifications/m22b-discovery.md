# M22b · Last.fm → Melora: descubrimiento

Fecha: 2026-11-04. Elegido por el owner hoy. Sin código. Alcance: que los **loved tracks** de Last.fm entren en
**Liked Songs**. El sentido Melora → Last.fm existe desde M22. Este documento no reabre nada que ya esté decidido: lo
cita y dice qué ha cambiado desde entonces.

**Ya decidido (D-44, `docs/discovery/open-questions.md:452-459`):** sincronización en ambos sentidos; importar los loved
existentes al vincular; un loved que falta en el catálogo se resuelve en YouTube Music y entra **sin audio** (metadatos
y carátula, `liked = true`); si la confianza no basta, «Needs your pick», y **nunca** se asocia en silencio a una canción
dudosa; anti-bucles; la importación inicial va en segundo plano con progreso. ADR-0012 §5 (`docs/decisions/0012-lastfm-integration.md:201-261`)
lo desarrolla: diff, `pending_resolution`, clases `loved_incremental`/`loved_bulk` y eventos SSE.

## 1. Lo que ya existe y se reutiliza

| Pieza | Dónde | Uso en M22b |
|---|---|---|
| **Instantánea de loved por usuario** `personalization_signal` con `kind='loved'`. PK `(user_id, kind, period, artist_key, title_key)`, con `artist_name`, `title`, `event_at` (fecha del love) y `seen_pass` | `MeloraServer/src/melora/migrations/versions/0046_lastfm_signals.py:109-126`; `m23a-signals.md:122-131` | **Es la instantánea de ADR-0012.** M22b no pide a Last.fm ninguna página más: la lee de aquí |
| Lectura `loved_incremental` (página 1, `limit=200`, cada 6 h, P3) y `loved_full` (todas las páginas, cada 7 d, P5, barrido por `seen_pass`) | `lastfm/signal_turns.py:27-28,44-45,50-51`; `worker/signal_reader.py:635-680`; `m23a-signals.md:99-100` | Detecta los altas (incremental) y las ausencias (full) |
| Regla de borrado del barrido: sólo borra lo no visto si lo leído cuadra con `total` (tolerancia 1 % / 3 filas), tope de 200 páginas | `lastfm/signal_policy.py:21-27`; `signal_store.py:217-245,410-418` | Calibrada para **señales**, no para likes. Ver §4 R1 |
| Estado de cada lectura por usuario: `lastfm_signal_sync` (`last_success_at`, `observed_total`, `page_cursor`, `current_pass`) | `0046_lastfm_signals.py:146-159` | Saber si la última pasada completa terminó bien antes de aplicar un unlove |
| `lastfm_love_sent` PK `(user_id, track_id)` con los nombres enviados | `0045_lastfm_scrobbling.py:222-234`; `m22-scrobbling.md:189` | Base anti-bucles (A6, `guia-implementacion-m22.md:401`) |
| `enqueue_love` / `enqueue_unlove`, llamados **sólo** desde la ruta HTTP de likes | `lastfm/love_enqueue.py:42-53`; `interfaces/http/routes/library.py` | Si M22b escribe el like **por el store, no por la ruta**, no se genera `track.love` de vuelta |
| Tras un `unlove` entregado se **borra** la fila de `love_sent` | `lastfm/love_queue_store.py:78,186-187,209-214` | Consecuencia en P3 y §4 R3 |
| Origen de resolución reservado `LOVED_SYNC = "loved_sync"` | `matching/models.py:84-85` | Para `match_resolution` de M22b |
| Resolución con preguntas: `ResolutionService` → `match_resolution` → «Needs your pick» en Descargas, filas sin pista con `display_snapshot` | `m20-spotify-import.md:31-38` (DM-3), `:52-55` (DM-9); `matching/service.py:220-277` | **El camino que encaja** (D-44 exige Needs your pick para la banda Media) |
| Memoria compartida `mix_candidate_resolution (artist_key, title_key) → track_id / no_match / rejected` y R2 por igualdad exacta | `m23b-generation.md:41,44,267,327` (DM-38, DM-41) | **R0 gratis:** misma clave que `personalization_signal`, es un `JOIN` |
| Tope de instancia de YouTube Music en PostgreSQL, 120/h, reserva atómica, **sin clases** | `personalization/ytm_budget_store.py:18,74-90`; `m23b-generation.md:22` (DM-29: «`loved_*` llegan con M22b») | Presupuesto que manda ADR-0012:243. Hay que añadir la clase `loved_*` |
| Unión `loved ∪ likes` por clave (readiness) | `lastfm/readiness_store.py:56-57,225-227` | Forma de la consulta para medir en S0 cuántos loved ya tienen pista |
| `track_like (user_id, track_id, liked_at)`, alta idempotente que **no reescribe la fecha**, sin columna de origen | `docs/decisions/0024-saves-likes-follows.md:45-61,81` | Destino. El origen va en tabla aparte (ADR-0024:58-61) |
| Tarjeta: «Your loved tracks in sync» en «Coming soon» | `m22-scrobbling.md:391`; D-293.1 | Se enciende al cerrar M22b |

**No reutilizable tal cual:**
- La generación de M23b usa `rank_candidates` + `decide` y **descarta** la banda Media (`m23b-generation.md:42`, DM-39). D-44 la quiere en Needs your pick: hay que ir por `ResolutionService` como M20.
- **Bifurcación de arquitectura para ADR** (no de producto). **Las dos opciones amplían un rol:**
  - (a) Un *runner* en el proceso `api`, como M20 (`m20-spotify-import.md:31-38`, advisory lock; clave a decidir). El rol
    `api` sólo lee `user_id` de `personalization_signal` (`0046_lastfm_signals.py:77,289`) y de `lastfm_love_sent` sólo
    consulta existencia (`love_enqueue.py:26`): necesitaría `SELECT` de `artist_name`, `title`, `event_at` y escritura en
    `lastfm_love_sent`. Ya tiene `ResolutionService` y la materialización.
  - (b) En el `worker`: tiene `SELECT` sólo de `user_id, track_id` en `track_like` (`0046_lastfm_signals.py:18,69`) y
    necesitaría `INSERT`/`DELETE`, más construir `ResolutionService`, que hoy no tiene (`m20-spotify-import.md:35-37`).
  - Me inclino por (a): tiene precedente, y lo que amplía es lectura de datos de Last.fm del propio usuario, no escritura
    en la biblioteca desde el proceso que guarda las `sk` (`0045_lastfm_scrobbling.py:24-25`). Decisión del ADR.
- Hay **dos ritmos de YouTube Music**: 1 búsqueda/s de M20 (`m20-spotify-import.md:56-58`, DM-10) y 120/h de fondo de M23b. ADR-0012:243-249 asigna los loved al de **fondo**, con suelo `loved_bulk_resolution_min_share` 25 % (`0014-personalization-and-mix-generation.md:169,450`).

## 2. Flujo propuesto

1. **Leer:** nada nuevo a Last.fm. Un turno de M22b toma de `personalization_signal` (`kind='loved'`) las claves sin estado de M22b.
2. **Resolver** cada clave: R0 en `mix_candidate_resolution`, R2 contra el catálogo y R3 sólo si hace falta (`ResolutionService`, origen `loved_sync`, unidad del tope 120/h, clase `loved_bulk`/`loved_incremental`). Alta ⇒ se materializa sin audio. Media ⇒ «Needs your pick». Sin candidatos ⇒ `no_match`. Sin presupuesto ⇒ `pending_resolution` (ADR-0012:251-255).
3. **Escribir el like** en una transacción: `INSERT … ON CONFLICT DO NOTHING` en `track_like` **por el store**, nunca por la ruta HTTP; *upsert* en `lastfm_love_sent` con los nombres **tal como los lista Last.fm**; y fila en la tabla nueva de estado `(user_id, artist_key, title_key)` con `track_id`, `origin = lastfm` y el estado de resolución. Antes de escribir, comprobar que la clave sigue en la instantánea y el vínculo sigue `linked` (ADR-0012:229).
4. **Sin bucle:** al no pasar por `enqueue_love` no sale `track.love`. La fila de `love_sent` hace que un unlike posterior en Melora sí envíe `unlove` (D-294.1).
5. **Unlove remoto** (si el owner lo aprueba, P2): sólo a partir de un `loved_full` cerrado con éxito, y nunca por un solo barrido (ver §4 R1). Se quita el like sólo si su origen es `lastfm` o el owner elige la otra opción de P2.
6. **Conflicto local** (P3): un unlike en Melora deja una marca por clave para que el siguiente barrido no vuelva a importarla.

## 3. Preguntas para el owner

Cada una lleva opciones, la recomendada primero. **Referencia de producto:** Spotify no importa loved de Last.fm (no
verificado: `docs/research/lastfm-scrobbling-2026-10.md:176`). Entre los que se miraron, **ninguno hace sincronización
bidireccional con propagación de unlove** (`:161-162`): Navidrome la rechaza porque el unlove no deja rastro (`:164-167`,
tercero); NaviSync importa Last.fm → Navidrome con dos umbrales de coincidencia y no trata el unlove (`:168-170`, tercero);
Plex no sincroniza (`:171`, foro); el plugin de Jellyfin está archivado (`:172-173`, no verificado). **A investigar:**
MusicBee, Plexamp por separado, y las herramientas Spotify → Last.fm de terceros. Ninguna fuente oficial cubre el caso.

**P1. Un loved que el servidor no tiene.** D-44 ya decidió que se identifica y entra sin audio, con Needs your pick si
la coincidencia es dudosa. Hay que confirmarlo o reabrirlo, porque ahora sabemos que cada uno puede gastar una búsqueda
de YouTube Music.
- **A (recomendada, D-44 tal cual):** se identifica, aparece en Liked Songs sin audio, con «Download» como cualquier
  pista sin asset; Media ⇒ Needs your pick. Es lo único que hace NaviSync (tercero) y no descarga nada sin pedirlo.
- B: igual, pero lo dudoso se queda en `no_match` sin preguntar. Menos ruido en Descargas, pero se pierden loved.
- C: además se descarga el audio. Choca con D-13/D-81 (generar nunca descarga) y gasta disco sin pedirlo.

**P2. Un unlove en Last.fm, ¿quita el like en Melora?** D-44 dice que sí. Desde entonces sabemos que no hay fecha de
unlove (`c-loved-user-library.md:237`), que una pasada puede omitir una pista viva (`:247-252`) y que una mentira
autoconsistente de Last.fm puede borrar loved (`improvements.md:1678`).
- **A (recomendada):** importar primero, en una entrega aparte (M22b-1); el unlove después (M22b-2), sólo sobre likes
  con origen `lastfm` y sólo tras **dos** `loved_full` seguidos sin la clave o confirmación con `track.getInfo`. Con la
  pasada completa cada 7 días, **un unlove tarda hasta unos 14 días en verse en Melora**. Nadie de los mirados lo hace,
  y el riesgo es borrar likes reales.
- B: como D-44, también sobre likes creados en Melora, con la misma confirmación.
- C: nunca quitar: Last.fm sólo añade.

**P3. Quitó el like en Melora y en Last.fm sigue loved.** Pasa si el `unlove` fue rechazado o se envió con nombres que
no coinciden con los que lista Last.fm (R4). `love_sent` se borra tras un `unlove` entregado
(`love_queue_store.py:209-214`), así que hoy no queda rastro. Sin estado nuevo, el siguiente barrido **lo volvería a
importar**. ADR-0012:238 («gana el más reciente») no aplica: el unlove no tiene fecha.
- **A (recomendada):** gana Melora. Se guarda una marca «quitado aquí» por clave y no se reimporta mientras siga loved;
  si el usuario lo vuelve a amar en Last.fm, no se ve (no hay fecha nueva fiable). Propia.
- B: gana Last.fm: se reimporta. Fiel a «en sync», pero un unlike que no se queda es justo el fallo que `ui-feedback.md`
  prohíbe («lo optimista nunca se revierte en silencio»).
- C: al quitar el like en Melora, también se envía `unlove` aunque no haya `love_sent`. Contradice D-294.1.

**P4. ¿Todos los loved o sólo los nuevos?** D-44 dice importar los existentes. En sentido contrario, el owner eligió
«sólo cambios posteriores» (D-293.4, `guia-implementacion-m22.md:247`).
- **A (recomendada):** todos. Son 61 en su cuenta (`m23a-signals.md:251`), y es la razón de la ventaja de la tarjeta.
- B: sólo los amados después de activar. Simétrico con D-293.4, pero deja fuera casi todo.
- C: preguntar al activar (una hoja con las dos opciones).

**P5. Fecha del like importado (`liked_at`).** Liked Songs ordena por fecha. ADR-0024:81 no reescribe una fecha.
- **A (recomendada):** la del love en Last.fm (`event_at`). Los antiguos quedan abajo, como en el perfil de Last.fm. Si
  ya existía el like en Melora, se queda su fecha.
- B: la de importación. Los 61 tapan arriba los likes recientes.

**P6. ¿Cada cuánto?** Ya existe: alta cada 6 h y pasada completa cada 7 d (`signal_turns.py:44-45`).
- **A (recomendada):** reutilizar esos ritmos, más un botón «Sync now» con límite por usuario (ADR-0012:210).
- B: sólo los ritmos actuales, sin botón.
- C: más frecuente (ADR-0012:209 decía 60 min para usuarios activos): más cupo de Last.fm, sin dato que lo pida.

**P7. Qué se ve.**
- **A (recomendada):** tarjeta: «Your loved tracks in sync» deja de ser «Coming soon» y muestra el estado (al día /
  N por añadir / N necesitan tu elección), sin lenguaje de error (ADR-0012:258-261). Liked Songs: **sin marca de origen**
  por fila. Un like es un like, y Spotify no marca de dónde vino un «Me gusta». Las dudosas salen en Needs your pick.
- B: marca «From Last.fm» en la fila, como «Imported from Spotify» de M20 (D-283.3, que es de playlist, no de fila).
- C: un filtro en Liked Songs por origen.

**P8. Cupo de YouTube Music.** El tope de fondo es de 120/h por instancia, compartido con los mixes. R0 y R2 cuestan
cero. En el peor caso, los 61 loved del owner cuestan 61 búsquedas: unos **30 min** con el tope entero libre, y unas
**2 h** si los mixes ocupan todo menos el suelo del 25 % (30/h). S0-1 dice cuántas son de verdad.
- **A (recomendada):** el tope común de 120/h con suelo del 25 % para loved (ADR-0012:243-245, ADR-0014:169).
- B: tope aparte para loved. ADR-0012:243 lo rechaza («no existe un presupuesto propio»).
- C: sólo R0/R2, nada de YouTube Music: los loved que no estén se quedan fuera.

## 4. Riesgos técnicos

- **R1. Borrar por ausencia.** `loved_full` borra filas de `personalization_signal` con una tolerancia pensada para
  señales (`signal_policy.py:21-27`). Si M22b quitara likes al ver desaparecer una fila, heredaría la mentira
  autoconsistente (`improvements.md:1678`) y la pasada que omite una pista viva (`c-loved-user-library.md:247-252`).
  Mitigación: el unlove nunca se deriva de un solo barrido (P2).
- **R2. Barrido que no cierra** con filas descartadas (`improvements.md:1679`): no borra nada, pero retrasa los unloves.
- **R3. Anti-bucles incompleto.** `love_sent` sólo existe mientras hay un love enviado y se borra al entregar un unlove
  (`love_queue_store.py:209-214`). No sirve como `last_known_remote_state` (ADR-0012:235-238). Hace falta una tabla
  propia por `(user_id, artist_key, title_key)` (ADR-0012:255), en `USER_SCOPED_TABLES` y en el `TRUNCATE` del bootstrap.
- **R4. Nombres corregidos.** Si Last.fm lista un nombre distinto del enviado, la clave del loved no coincide con lo
  enviado y se importaría como otra pista (`lastfm-scrobbling-2026-10.md:180-181`). No medido.
- **R5. Un solo worker:** dos turnos solapados descartan un barrido (`improvements.md:1684`). Con escrituras en
  `track_like`, el solape importa más: idempotencia por `ON CONFLICT` y lock.
- **R6. Retención (ToS 4.3.4):** la licencia es «temporary», y ADR-0012 guarda el conjunto completo mientras dure el
  vínculo (`d-terms-limits-catalog.md:241`, C4). M22b añade estado por clave. Proponer: borrarlo al desvincular, como el
  resto (`m23a-signals.md:266`; `lastfm/signal_purge.py:32`).
- **R7. Permisos y proceso.** Ver la bifurcación de §1. Toca ADR-0034 en cualquiera de las dos.
- **R8. Privacidad:** la tabla de estado es privada, y la materialización en el catálogo compartido no dice de quién
  salió (mismo residuo aceptado en `m23b-generation.md:80`).
- **R9. La instantánea puede dejar de llenarse en silencio.** Al reutilizar `personalization_signal`, M22b hereda sus
  paradas: por encima de la cuota de la categoría `loved` del tope D-64, «no se persiste nada nuevo de ella y se deja de
  pedir» (`m23a-signals.md:272`); y un turno «sin permiso» sella `last_turn_at` sin leer (`improvements.md:1685`; **a
  verificar** qué permiso es). `Use my history` **no** afecta, porque sólo toca `listen` (`m23a-signals.md:259`). Con
  M22b, esas paradas pararían la sincronización: la tarjeta tiene que decirlo.

### S0: medir contra la cuenta del owner antes de especificar

Las preguntas abiertas de `c-loved-user-library.md:286-300` §11 que M22b necesita: **3** (orden y si un love repetido
reordena), **4** (paginación completa), **6** (campo de loved en `track.getInfo`, para confirmar unloves), **7** (nombres
corregidos). M23a ya ha medido parte de 4 y 5 con `limit=200` y `total` (`signal_reader.py:663-672`). Además:
1. Cuántos de sus 61 loved ya tienen `track_id` por `mix_candidate_resolution` o por igualdad exacta con el catálogo
   (consulta con la forma de `readiness_store.py:56-57`). Da el coste real de P8.
2. Si los nombres de `getLovedTracks` coinciden con los de `lastfm_love_sent` para las pistas que M22 ya amó (R4).
3. Si una pista materializada sin asset se pinta bien hoy en Liked Songs, en las dos shells, y qué hace su play.
4. Repetir el `loved_full` dos veces seguidas y comprobar que el conjunto es idéntico (base de R1).
