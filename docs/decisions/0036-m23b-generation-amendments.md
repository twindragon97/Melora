# ADR-0036: Generación de M23b, enmiendas a ADR-0014

- Status: Accepted (D-308, 2026-11-02)
- Date: 2026-11-01. **Revisión 2026-11-02 (D-306, D-307):** puntos 1 y 6 revisados; añadidos 10 a 13.
- Enmienda: ADR-0014 (§2, §3.1, §3.3, §3.3.1, §3.3.3, §3.3.6, §5, §6.2, §6.4, §7.1, §7.2, §7.3) y ADR-0009 §8. Lo que no se menciona sigue vigente.
- Origen: `docs/specifications/m23b-generation.md`, `docs/research/lastfm-official/mediciones-m23.md`, `docs/research/m23-lastfm-recommendation-projects.md`, D-303, D-304, D-306, D-307.

## Context

ADR-0014 se escribió sin catálogo real ni medición. En la cuenta real casi todo candidato hay que resolverlo contra YouTube Music, y un mix tiene mínimo de 12 pistas sin suelo de audio (D-303.2). Algunas partes de A14 hacen que el primer mix no llegue, o añaden maquinaria que una alternativa más simple evita.

El owner objeta además a la puntuación (D-307): usa Last.fm porque no quiere un motor de recomendaciones propio, y lo que busca es conocer artistas y canciones nuevos de su estilo. Ningún proyecto leído mide que una fórmula compuesta mejore un orden `match × peso` (investigación §6.2).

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

## Consequences

- El tope por usuario deja de limitar el gasto de un usuario solo, que puede usar las 120/h. Lo acepta una instancia doméstica; el tope de instancia sigue protegiendo al proveedor.
- Sin diferidos, una señal nueva cambia el orden de los pendientes entre ciclos; no se pierde ninguno.
- La memoria compartida revela a quien lea la base qué candidatos se probaron. Es el mismo residuo que A14 §9.3 ya acepta, y no se alcanza por API.
- La cubeta admite un exceso acotado, y 120/h sigue siendo hipótesis sin datos.
- Sin `recency_fit`, un artista muy oído hace años pesa más que uno de este mes. Sin amortiguar, un artista dominante reparte primero sus similares.
- En un catálogo grande ya no se ahorran resoluciones, ni suben las pistas con audio.
- Con señales quietas, las listas giran en un ciclo de unas 3 generaciones.
- Sin puntuación persistida ni compuesta, «por qué salió esta pista» se responde con `match`, `peso` y `rank`.

## Validation / revisit trigger

- `[A MEDIR]` S0: parte en banda Alta y llamadas por resolución. Por debajo del 30 %, se reabren el presupuesto y P10 de D-303.
- `RateLimited` recurrente: bajar el tope y revisar la cubeta.
- Más de un worker: revisar el bucle de turnos y las cubetas de ADR-0035.
- `artist.getTopTracks` medido con colas sucias: bajar el límite y revisar el punto 2.
- El owner rechaza Discovery en A6 por estar fuera de su estilo: revisar `match_floor` antes que la regla.
- Una cuenta real usa el relleno y el resultado se percibe como ajeno: revisar el punto 12.
- `track.getSimilar` cumple el criterio de la spec §15.1 y el owner lo decide: enmienda aparte, que corrige también ADR-0035 punto 1.

## Anexo: textos a sustituir si se acepta

| Documento | Línea | Nuevo |
|---|---|---|
| ADR-0014, cabecera | (añadir) | ``**Revisión 2026-11-02 (ADR-0036, D-307):** sin candidatos diferidos, top 50 de artista, cubeta de instancia, R2 exacta, resoluciones por turno con llenado, puntuación `match × peso` con suelo, rotación como regla de selección, relleno por etiquetas y superficies de Home.`` |
| ADR-0014, §2, top del artista | `top 20` | `top 50 (ADR-0036)` |
| ADR-0014, §3.3, regla 1 | La regla | `Retirada por ADR-0036 punto 10: sin sesgo hacia lo resuelto; lo contienen el tope y la memoria.` |
| ADR-0014, §3.3, regla 2 | `por usuario **y por tanda**` | `por usuario y por turno (ADR-0036)` |
| ADR-0014, §3.3.6 | `**Nunca** se rellena (D-49)` | `Nunca se rellena con nada ajeno a sus gustos (D-49); el relleno por etiquetas es de ADR-0036 punto 12` |
| ADR-0014, §6.4 | La sección | `Retirada por ADR-0036: los pendientes se recalculan.` |
| ADR-0014, §7.1 y §7.2 | Las secciones | `Sustituidas por ADR-0036 punto 10: match × peso, con suelo; las pistas, en el orden de Last.fm.` |
| ADR-0014, §7.3, `min_distinct_artists` y `rotation_window` | Las filas | `Sin mínimo; rotación como regla de selección (ADR-0036 punto 11)` |
| ADR-0009, §8 | `personalization.*` «durable» | `efímero, ADR-0027; resync en ADR-0036` |
