# ADR-0036: Generación de M23b, enmiendas a ADR-0014

- Status: Proposed
- Date: 2026-11-01
- Enmienda: ADR-0014 (§2, §3.1, §3.3, §3.3.1, §3.3.3, §3.3.6, §6.2, §6.4, §7.1) y ADR-0009 §8. Lo que no se menciona sigue vigente.
- Origen: `docs/specifications/m23b-generation.md`, `docs/research/lastfm-official/mediciones-m23.md`, D-303, D-304.

## Context

ADR-0014 se escribió sin catálogo real ni medición. En la cuenta real casi todo candidato hay que resolverlo contra YouTube Music, y un mix tiene mínimo de 12 pistas sin suelo de audio (D-303.2). Algunas partes de A14 hacen que el primer mix no llegue, o añaden maquinaria que una alternativa más simple evita.

## Decision

1. **Sin tabla de candidatos diferidos** (A14 §3, §3.3.6, §6.4). Los pendientes se recalculan de señales y caché con una semilla de ciclo, que los hace estables entre turnos, y la memoria compartida de `mix_candidate_resolution` evita repetir. Desaparecen `deferred_candidates_max` y `deferred_candidates_evicted`. A14 ya reconocía que el candidato «se puede regenerar a partir de sus señales».

2. **Top tracks de artista: 50, no 20** (A14 §2), porque Deep Cuts usa los puestos 11-50 y a `limit=50` la calidad medida es entera `[MEDIDO R3]`. La cuota de 20 MB pasa de ~13 000 a ~4 700 artistas (A14 §3.1). `[SUPOSICIÓN]` sobre ~55 B por fila.

3. **El tope de instancia es una cubeta de fichas persistente, no una ventana deslizante** (A14 §3.3.1): una fila, con capacidad 20 y 120/h. Admite 140 en la peor hora, y a cambio no hace falta guardar el historial de reservas. La reserva sigue siendo atómica, previa a la red y válida con varios workers. El reparto por clases (§3.3.2) se aplica cuando haya otra clase: M22b.

4. **R2 por igualdad exacta de claves, sin trigram** (A14 §6.2). Un fallo cuesta una resolución, no un error: el `video_id` reutiliza la grabación. Un trigram en banda Alta escribiría una afirmación de identidad sobre el catálogo compartido con menos pruebas.

5. **`mix_new_resolutions_per_run` es por turno, y una tanda puede tener varios turnos** (A14 §3.3 regla 2, §3.3.3). Mientras un usuario tenga demanda, repite cada 5 min, dentro del tope de instancia. Con «10 por tanda», y tandas diarias, un mix de 12 no saldría nunca en un catálogo pequeño (`m23-mixes-inventory.md` §5.1). También se añade el llenado: publicar a 12 y crecer por el final hasta 25.

6. **El desglose de puntuación no se persiste** (A14 §7.1), siguiendo A14 §3: «se persiste el resultado, no el cálculo». Era una contradicción del propio ADR. La calibración usa contadores agregados.

7. **`personalization.*` es efímero, como cumple ADR-0027;** se corrige la tabla de ADR-0009 §8. Para no perder avisos: `on_reconnect` del servidor avisa a todas las conexiones abiertas, y el cliente relee al reabrir su stream.

8. **Quick picks y «Because you played» son superficies de recomendación del motor, guardadas aparte** (`recommendation_set`, `recommendation_item`). No estaban en A14; D-303.3 las pide. No gastan resoluciones propias.

9. **El alta de pistas desde la generación la firma un actor de sistema** y no consume el tope diario por usuario. Precisa A14 §9.4: un registro con usuario delataría sus gustos, incluso en un dato de administración.

## Options considered

- **Mantener candidatos diferidos por usuario.** Rechazada: es una copia de Last.fm Data por usuario, con purga y tope propios, de algo derivable.
- **`resolve_queued` para reutilizar M20.** Rechazada: deja `needs_choice`, y A14 §6.3 prohíbe preguntas desde la generación.
- **Resolver al abrir el mix, con filas sin `track_id`, como la importación de Spotify.** Rechazada: `mix_item` dejaría de ser dato de Melora (A14 §3), y la pantalla dependería de la red.
- **Reenviar sólo desde el cliente al reconectar.** Rechazada: el fallo medido en `improvements.md` §43 es que cae la escucha del servidor mientras el stream del cliente sigue vivo.
- **Subir `mix_new_resolutions_per_run` sin repetir turnos.** Rechazada: sólo traslada el corte y deja ráfagas por usuario.

## Consequences

- El tope por usuario deja de limitar el gasto de un usuario solo, que puede usar las 120/h. Lo acepta una instancia doméstica; el tope de instancia sigue protegiendo al proveedor.
- Sin diferidos, una señal nueva cambia la lista de pendientes entre ciclos. Se pierde nada más que el orden.
- La memoria compartida revela a quien lea la base qué candidatos se probaron. Es el mismo residuo que A14 §9.3 ya acepta, y no se alcanza por API.
- La cubeta admite un exceso acotado, y 120/h sigue siendo hipótesis sin datos.

## Validation / revisit trigger

- `[A MEDIR]` S0: parte en banda Alta y llamadas por resolución. Por debajo del 30 %, se reabren el presupuesto y P10 de D-303.
- `RateLimited` recurrente: bajar el tope y revisar la cubeta.
- Más de un worker: revisar el bucle de turnos y las cubetas de ADR-0035.
- `artist.getTopTracks` medido con colas sucias: bajar el límite y revisar el punto 2.

## Anexo: textos a sustituir si se acepta

| Documento | Línea | Nuevo |
|---|---|---|
| ADR-0014, cabecera | (añadir) | ``**Revisión 2026-11-01 (ADR-0036):** sin candidatos diferidos, top 50 de artista, cubeta de instancia, R2 exacta, resoluciones por turno con llenado, desglose sin persistir y superficies de Home.`` |
| ADR-0014, §2, top del artista | `top 20` | `top 50 (ADR-0036)` |
| ADR-0014, §3.3, regla 2 | `por usuario **y por tanda**` | `por usuario y por turno (ADR-0036)` |
| ADR-0014, §6.4 | La sección | `Retirada por ADR-0036: los pendientes se recalculan.` |
| ADR-0009, §8 | `personalization.*` «durable» | `efímero, ADR-0027; resync en ADR-0036` |
