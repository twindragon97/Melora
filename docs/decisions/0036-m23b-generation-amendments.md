# ADR-0036: Generación de M23b, enmiendas a ADR-0014

- Status: Accepted (D-308, 2026-11-02). **Punto 12 enmendado por ADR-0038 (D-323, 2026-11-05):** las etiquetas pasan a ser material de los Genre mix, no sólo relleno.
- Date: 2026-11-01. **Revisión 2026-11-02 (D-306, D-307):** puntos 1 y 6 revisados; añadidos 10 a 13. **Revisión 2026-11-02 (D-310):** añadido el punto 14.
- Enmienda: ADR-0014 (§2, §3.1, §3.3, §3.3.1, §3.3.3, §3.3.6, §5, §6.2, §6.4, §7.1, §7.2, §7.3) y ADR-0009 §8. Lo que no se menciona sigue vigente.
- Origen: `docs/specifications/m23b-generation.md`, `docs/research/lastfm-official/mediciones-m23.md`, `docs/research/lastfm-official/mediciones-m23b.md`, `docs/research/m23-lastfm-recommendation-projects.md`, D-303, D-304, D-306, D-307, D-309, D-310.

## Context

ADR-0014 se escribió sin catálogo real ni medición. En la cuenta real casi todo candidato hay que resolverlo contra YouTube Music, y un mix tiene mínimo de 12 pistas sin suelo de audio (D-303.2). Algunas partes de A14 hacen que el primer mix no llegue, o añaden maquinaria que una alternativa más simple evita.

El owner objeta además a la puntuación (D-307): usa Last.fm porque no quiere un motor de recomendaciones propio, y lo que busca es conocer artistas y canciones nuevos de su estilo. Ningún proyecto leído mide que una fórmula compuesta mejore un orden `match × peso` (investigación §6.2).

S0 destapó un hueco (D-309): `artist.getTopTracks` no trae duración, y sin duración el comparador nunca da banda Alta (`scoring.py:203-204`, `:269`). Como sólo la banda Alta entra en un mix, ni Discovery, ni Deep Cuts, ni ningún artista nuevo publicarían nada. Repetida la medición con `track.getInfo`, el owner eligió esa fuente (D-310).

## Decision

1. **Sin tabla de candidatos diferidos** (A14 §3, §3.3.6, §6.4). Los pendientes se recalculan de señales y caché con una selección determinista, estable entre turnos, y la memoria compartida de `mix_candidate_resolution` evita repetir. Desaparecen `deferred_candidates_max` y `deferred_candidates_evicted`. A14 ya reconocía que el candidato «se puede regenerar a partir de sus señales».

2. **Top tracks de artista: 50, no 20** (A14 §2), porque Deep Cuts usa los puestos 11-50 y a `limit=50` la calidad medida es entera `[MEDIDO R3]`. La cuota de 20 MB pasa de ~13 000 a ~4 700 artistas (A14 §3.1). `[SUPOSICIÓN]` sobre ~55 B por fila.

3. **El tope de instancia es una cubeta de fichas persistente, no una ventana deslizante** (A14 §3.3.1): una fila, con capacidad 20 y 120/h. Admite 140 en la peor hora, y a cambio no hace falta guardar el historial de reservas. La reserva sigue siendo atómica, previa a la red y válida con varios workers. El reparto por clases (§3.3.2) se aplica cuando haya otra clase: M22b.

4. **R2 por igualdad exacta de claves, sin trigram** (A14 §6.2). Un fallo cuesta una resolución, no un error: el `video_id` reutiliza la grabación. Un trigram en banda Alta escribiría una afirmación de identidad sobre el catálogo compartido con menos pruebas.

5. **`mix_new_resolutions_per_run` es por turno, y una tanda puede tener varios turnos** (A14 §3.3 regla 2, §3.3.3). Mientras un usuario tenga demanda, repite cada 5 min, dentro del tope de instancia. Con «10 por tanda», y tandas diarias, un mix de 12 no saldría nunca en un catálogo pequeño (`m23-mixes-inventory.md` §5.1). También se añade el llenado: publicar a 12 y crecer por el final hasta 25.

6. **Retirado el 2026-11-02.** Decía que el desglose de puntuación no se persistía. Ya no hay desglose: lo sustituye el punto 10. El número se conserva para que las citas no cambien de sentido.

7. **`personalization.*` es efímero, como cumple ADR-0027;** se corrige la tabla de ADR-0009 §8. Para no perder avisos: `on_reconnect` del servidor avisa a todas las conexiones abiertas, y el cliente relee al reabrir su stream.

8. **Quick picks y «Because you played» son superficies de recomendación del motor, guardadas aparte** (`recommendation_set`, `recommendation_item`). No estaban en A14; D-303.3 las pide. No gastan resoluciones propias.

9. **El alta de pistas desde la generación la firma un actor de sistema** y no consume el tope diario por usuario. Precisa A14 §9.4: un registro con usuario delataría sus gustos, incluso en un dato de administración.

10. **La puntuación es similitud de Last.fm × peso de escucha, con suelo** `[OWNER D-307.1]` (A14 §6.1, §7.1, §7.2, §3.3 regla 1). Un artista similar puntúa `Σ match · peso` sobre las semillas con `match >= match_floor`; uno propio, `peso`. La puntuación ordena artistas, y las pistas van en el orden de Last.fm. Salen `affinity`, `novelty`, `recency_fit`, `availability_bonus`, `tag_fit`, la escala de 0 a 100 y su desglose. **Con `availability_bonus` cae el sesgo estructural hacia lo ya resuelto:** el gasto contra YouTube Music lo contienen el tope de instancia, el del turno y la memoria.

11. **La rotación pasa a ser una regla de selección, y sigue sin excluir** (A14 §7.2, precisa §7.3): lo de las 2 generaciones anteriores va al final de su cola, y en Discovery también sus artistas. Sale `min_distinct_artists`, cubierto por el tope por artista y los turnos.

12. **Relleno por etiquetas** `[OWNER D-307.3]` (A14 §3.3.6, §5). `tag.getTopTracks` se adelanta a M23c, sólo para Daily y Discovery con todos sus candidatos normales agotados y hasta 12 pistas; Discovery conserva su exclusión de artistas conocidos. Precisa «nunca se rellena» de A14 §3.3.6 y D-49, que apuntan a lo que no sale de los gustos: esto sale de las etiquetas de sus semillas. Es P4 (ADR-0035 punto 6) y cuenta en `charts` (A14 §3.1). El Genre de M23c sigue aparte.

13. **`track.getSimilar` no cambia aquí.** ADR-0035 punto 1 sigue vigente: no entra en M23b. S0 lo mide sobre las canciones del owner con un criterio escrito (spec §15.1). Si se cumple, decide el owner, y su incorporación es **otra enmienda**, no este ADR.

14. **La duración de un candidato sale de `track.getInfo`, se guarda y el comparador no cambia** `[OWNER D-310]` (A14 §6.2, §3.1, §3.2.1). Revisión 2026-11-02. Cómo se aplica (spec §0.5, DM-59 a DM-65):
    - **La pide el bucle de señales, no el generador,** con una lista de deseados pura: los 20 primeros pendientes sin decidir tras R0 y R2 de cada usuario con demanda. El generador sigue sin llamar a Last.fm (spec DM-36), y no hay tabla de peticiones por usuario: la selección determinista del punto 1 las recalcula.
    - **Se guarda en una caché compartida,** `lastfm_track_duration`, sin `user_id`, con la clave de `mix_candidate_resolution`, en la categoría `graph` de A14 §3.1. La duración es un hecho de la grabación, no del usuario. 30 d con valor, 7 d con nula `[SUPOSICIÓN]`.
    - **Sin duración no se gasta YouTube Music.** Un candidato sin consultar se salta y espera; uno que Last.fm no tiene (~10 % medido) cuenta como decidido, sin reserva, porque nunca podría ser Alta. Un turno que sólo espera duración no consume turnos de ciclo.
    - **`tag.getTopTracks` aporta la suya** cuando viene rellena, y ahorra la llamada.
    - `autocorrect=0`, como en la medición.
15. **El generador materializa desde el worker, y el worker gana escritura en el catálogo compartido** (orquestador, 2026-11-02; spec §6 «GRANT»). Revisión 2026-11-02. La spec lo justificaba con que «el corredor de M20 ya materializa»: **es falso** `[MEDIDO]`. El corredor de M20 (`PlaylistImportRunner`) y el drenador masivo (`BulkDrainer`) corren en el *lifespan* de la API con `app_engine` (`interfaces/http/app.py:1009-1029`). Hoy nada materializa desde el worker, que sólo tiene la fuente de audio de YouTube Music y no el proveedor de catálogo (`worker/main.py:296-340`). La decisión se mantiene por otro motivo:
    - **La API no puede leer las señales:** M23a le concede sólo `SELECT (user_id)` sobre `personalization_signal` y `lastfm_signal_sync` (0046, `_API_SIGNAL_COLUMNS`), a propósito. Un generador en la API rompería ese invariante, además del «api: ninguno sobre caché, duraciones, memoria ni presupuesto» de la spec §6.
    - **Lo que el worker gana es catálogo compartido, no datos privados:** ADR-0004 §7.1 le prohíbe las tablas privadas, y `artist`, `track`, `track_artist`, `track_recording`, `artwork` y `artwork_source` son compartidas (D-03). Es el mismo criterio con el que M13 y la 0046 movieron el límite, y `test_catalog_schema.py` lo documenta tabla por tabla.
    - **El proveedor de catálogo se construye sin estado** (`providers/factory.py:27`, sin credenciales), así que el worker puede tener el suyo.
    - **El alta la firma `AuditActor.system()`** (`audit/entry.py:493`; precedente en `catalog/album_refresh_apply.py:318`), con una acción de auditoría propia. Usa una entrada nueva junto a `materialize_planned_on`, sin `user_id` ni `_ensure_under_cap` (DM-40).
    - **Alcance real de la escritura (auditoría F4, 2026-11-03):** el worker escribe en el catálogo compartido y en lo personal **generado** por él (`mix`, `mix_item`, `mix_generation_state`, `recommendation_set`, `recommendation_item`), nunca en las preferencias del usuario. Y con el mínimo: `track_recording` sólo `INSERT`; `artwork`/`artwork_source` `INSERT` y `SELECT` por columnas; `ytm_background_budget` `SELECT, UPDATE`. La API sólo `SELECT (user_id), DELETE` sobre `mix_generation_state`.

## Options considered

- **Mantener candidatos diferidos por usuario.** Rechazada: es una copia de Last.fm Data por usuario, con purga y tope propios, de algo derivable.
- **`resolve_queued` para reutilizar M20.** Rechazada: deja `needs_choice`, y A14 §6.3 prohíbe preguntas desde la generación.
- **Resolver al abrir el mix, con filas sin `track_id`, como la importación de Spotify.** Rechazada: `mix_item` dejaría de ser dato de Melora (A14 §3), y la pantalla dependería de la red.
- **Reenviar sólo desde el cliente al reconectar.** Rechazada: el fallo medido en `improvements.md` §43 es que cae la escucha del servidor mientras el stream del cliente sigue vivo.
- **Subir `mix_new_resolutions_per_run` sin repetir turnos.** Rechazada: sólo traslada el corte y deja ráfagas por usuario.
- **Conservar la puntuación de A14.** Rechazada por el owner (D-307.1).
- **Estaciones de `www.last.fm/player/station`.** Rechazada por el owner (D-307.4): API ToS 2.6 y Site ToS 6.3 y 6.7 las excluyen, y 9.2 pondría en riesgo la clave y el scrobbling.
- **Rotación que excluye la generación anterior.** Rechazada: exige un caso de reserva para cuentas pequeñas que mandar al final de la cola no necesita, y acortaría el ciclo a 2 listas.
- **Relleno también en Deep Cuts.** Rechazada: lo popular de una etiqueta no es la cola de sus artistas.
- **Aceptar sin duración, con título y artista exactos y audio oficial.** Rechazada por el owner (D-310): `H` parecido (70-74 %), pero rebaja la comprobación de identidad sobre el catálogo compartido para un solo llamador.
- **Combinar las dos.** Rechazada por el owner (D-310): sin medir.
- **Que el generador llame a `track.getInfo`.** Rechazada: abriría una segunda puerta a Last.fm, fuera de los turnos de señales y de su equidad.
- **Tabla de peticiones de duración por usuario, o una bandera como la del relleno.** Rechazada: la duración hace falta siempre, la bandera haría perder un turno cada vez, y la tabla sería Last.fm Data privada derivable de la selección.
- **Guardar la duración en las tablas de señales de la 0046** o como columna de `lastfm_artist_top_track`. Rechazada: la 0046 es inmutable y por usuario, y la lista de artista se reescribe a los 30 d y no cubre conocidas ni etiquetas.
- **Generador en el *lifespan* de la API, como el corredor de M20.** Rechazada (punto 15): la API tendría que leer el contenido de las señales de Last.fm y las cachés, que M23a le cierra a propósito.
- **Generador en el worker y sólo la materialización en la API.** Rechazada: partiría un turno entre dos procesos, con un traspaso por tabla que [A36 1] ya descartó.
- **Usar la `duration` de `user.getTopTracks`.** Aplazada: cambia el parser y la tabla de M23a por un ahorro pequeño.

## Consequences

- El tope por usuario deja de limitar el gasto de un usuario solo, que puede usar las 120/h. Lo acepta una instancia doméstica; el tope de instancia sigue protegiendo al proveedor.
- Sin diferidos, una señal nueva cambia el orden de los pendientes entre ciclos; no se pierde ninguno.
- La memoria compartida revela a quien lea la base qué candidatos se probaron. Es el mismo residuo que A14 §9.3 ya acepta, y no se alcanza por API. La caché de duraciones añade el mismo residuo, no otro.
- La cubeta admite un exceso acotado, y 120/h sigue siendo hipótesis sin datos.
- Sin `recency_fit`, un artista muy oído hace años pesa más que uno de este mes. Sin amortiguar, un artista dominante reparte primero sus similares.
- En un catálogo grande ya no se ahorran resoluciones, ni suben las pistas con audio.
- Con señales quietas, las listas giran en un ciclo de unas 3 generaciones.
- Sin puntuación persistida ni compuesta, «por qué salió esta pista» se responde con `match`, `peso` y `rank`.
- Una llamada a Last.fm más por candidato a resolver, una sola vez: ~143 en frío para la cuenta del owner (spec §7.1).
- ~10 % de los candidatos nunca entran en un mix porque Last.fm no da su duración.
- Si el bucle de señales va lento, el generador encadena turnos vacíos y el mix tarda, sin gastar YouTube Music.
- El bucle de señales depende de la selección pura de `personalization/` para saber qué pedir.

## Validation / revisit trigger

- `[MEDIDO]` S0, M3 repetida con duración (D-310): `H_A` 64 % en conocidas y 80 % en adyacentes, por encima del 30 %; el presupuesto y P10 de D-303 no se reabren. Se vuelve a mirar con el `H` real de `show`: por debajo del 30 %, se reabren.
- `RateLimited` recurrente: bajar el tope y revisar la cubeta.
- Más de un worker: revisar el bucle de turnos y las cubetas de ADR-0035.
- `artist.getTopTracks` medido con colas sucias: bajar el límite y revisar el punto 2.
- El owner rechaza Discovery en A6 por estar fuera de su estilo: revisar `match_floor` antes que la regla.
- Una cuenta real usa el relleno y el resultado se percibe como ajeno: revisar el punto 12.
- `track.getSimilar` cumple el criterio de la spec §15.1 y el owner lo decide: enmienda aparte, que corrige también ADR-0035 punto 1.
- Duraciones nulas por encima del ~20 % en `show`, o turnos `awaiting_duration` que retrasan el primer mix más allá de una hora: revisar el punto 14, empezando por `duration_prefetch` y la fuente de `user.getTopTracks`.

## Anexo: textos a sustituir si se acepta

| Documento | Línea | Nuevo |
|---|---|---|
| ADR-0014, cabecera | (añadir) | ``**Revisión 2026-11-02 (ADR-0036, D-307, D-310):** sin candidatos diferidos, top 50 de artista, cubeta de instancia, R2 exacta, resoluciones por turno con llenado, puntuación `match × peso` con suelo, rotación como regla de selección, relleno por etiquetas, superficies de Home y duración de candidatos por `track.getInfo`.`` |
| ADR-0014, §2, top del artista | `top 20` | `top 50 (ADR-0036)` |
| ADR-0014, §3.3, regla 1 | La regla | `Retirada por ADR-0036 punto 10: sin sesgo hacia lo resuelto; lo contienen el tope y la memoria.` |
| ADR-0014, §3.3, regla 2 | `por usuario **y por tanda**` | `por usuario y por turno (ADR-0036)` |
| ADR-0014, §3.3.6 | `**Nunca** se rellena (D-49)` | `Nunca se rellena con nada ajeno a sus gustos (D-49); el relleno por etiquetas es de ADR-0036 punto 12` |
| ADR-0014, §6.4 | La sección | `Retirada por ADR-0036: los pendientes se recalculan.` |
| ADR-0014, §7.1 y §7.2 | Las secciones | `Sustituidas por ADR-0036 punto 10: match × peso, con suelo; las pistas, en el orden de Last.fm.` |
| ADR-0014, §7.3, `min_distinct_artists` y `rotation_window` | Las filas | `Sin mínimo; rotación como regla de selección (ADR-0036 punto 11)` |
| ADR-0009, §8 | `personalization.*` «durable» | `efímero, ADR-0027; resync en ADR-0036` |
