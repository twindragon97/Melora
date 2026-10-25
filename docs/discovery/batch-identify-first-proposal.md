# Descarga en lote por fases: identificar antes de descargar — propuesta

Estado: **propuesta para que decida el owner** (2026-10-25). No hay código. La redactó
`system-architect` leyendo el código y los documentos; lo que **no** está medido va
marcado como *[inferencia]*.

---

## 1. La idea del owner, en fases

Literal (2026-10-25): al pulsar «Download all», primero identificar en paralelo todas
las pistas de la lista, guardar lo identificado (p. ej. 1 h si se cancela; hasta acabar si
no), y así poder subir cualquier pista en la cola. Sólo para lotes; las descargas
sueltas no cambian.

Reformulada:

| Fase | Qué pasa | Qué ve el usuario |
|---|---|---|
| **F0. Foto** | «Download all» registra el lote y sus items (ya existe, ADR-0005 §16.4) | todas las filas aparecen pedidas |
| **F1. Identificar** | para cada pista, decidir qué vídeo de YouTube Music es (pista del catálogo) o dar de alta la pista (álbum externo) | «Matching…» y, al terminar, «Queued» |
| **F2. Ordenar** | cualquier fila del lote se puede tocar para subirla | toca y sube |
| **F3. Descargar** | el planificador de M15 descarga con su ritmo y su freno | «Downloading», «Available» |
| **F4. Retener** | lo identificado no se pierde si cancela y vuelve a pedir | volver a pulsar no vuelve a esperar «Matching…» |

Las tres cosas que pide son: **F1 más rápida**, **F2 para todas las filas** y **F4**.

---

## 2. Cómo funciona hoy

### Qué es identificar y qué es materializar

Un item de lote que necesita al proveedor está `deferred` con uno de dos motivos
(`bulk_store.py:751-755`):

- **`identity`** — la pista existe en el catálogo pero no tiene vídeo. `_identify`
  (`bulk_drainer.py:599`) llama a `ResolutionService.request` (`matching/service.py:267`),
  que hace **varias búsquedas seguidas** en YouTube Music (`search_tracks` hasta tres
  veces, `search_albums`, `duration_of`; `matching/resolver.py:313-337, 462, 621`). El
  propio código lo cifra en «seis llamadas» en el peor caso (`matching/store.py:341`).
  Resultado: auto, pick o sin coincidencias.
- **`materialization`** — pista **externa** sin fila en el catálogo (el caso del álbum de
  Hammerfall abierto desde el artista: `track_id` nulo y `external_video_id`). `_materialize`
  (`bulk_drainer.py:661`) llama a `get_song_details` y después a
  `prepare_materialization_plan`, que **sólo** llama a la red si el canal del artista es
  nuevo (`catalog/search_result_materialization.py:179-186`). Después, la transacción del
  item da de alta pista y grabación y la admite (`_finish_materialization`, `:715`).

Cuando un item tiene identidad, `_admit_*` crea la solicitud y el job pasa a `queued`.
Desde ese momento lo gobierna el planificador de M15 (ADR-0028).

### El ritmo

- `provider_min_interval_seconds = 6` (`bulk_drainer.py:132`), **global para el
  drenador** y en memoria del proceso `api` (`:216-223`). `_call_provider` espera lo que
  falte para 6 s **antes de cada llamada** (`:909-924`).
- Un turno toma hasta `batch = 10` items por usuario, uno por usuario y vuelta, y los
  trata **en serie** (`:245-269`, `:341-389`). Entre turnos, 5 s o un `wake()`.
- **Hallazgo:** `_materialize` mete en `_call_provider` también
  `prepare_materialization_plan` (`:694-696`). Esa espera de 6 s se paga **aunque no haya
  llamada a la red**, que es lo normal a partir de la segunda pista de un mismo artista.
  O sea que una pista externa cuesta **≥ 12 s** cuando debería costar ~6 s.

Estimación para el caso medido (22 externas, un usuario) *[inferencia por el código, no
cronometrado]*: dos turnos de 10 × 12 s ≈ 120 s y uno de 2 ≈ 24 s → **~4,5 min hasta que
la última sale de «Matching…»**. La primera se admite a los ~12 s, que encaja con «1 en
cola y 21 en Matching» al principio.

### Ya se identifica antes de descargar

Conviene decirlo claro porque cambia el planteamiento: **F1 y F3 ya son fases separadas**.
El drenador identifica a ~6-12 s por pista y el planificador arranca descargas a ~20 s
±25 % (ADR-0028, D-230). La identificación **ya va por delante** de las descargas; en el
caso medido las 22 estarían identificadas en ~4,5 min y las descargas aún irían por la
quinta o sexta *[inferencia]*. Lo que falta no es la fase, es que **durante esos minutos
no se puede tocar nada** y que la fase es más lenta de lo que debería.

### Dónde queda guardada una identificación: para siempre

- Identidad de pista del catálogo: `track_recording` (pool compartida, D-03).
  `confirmed_identity_of` (`matching/store.py:332`) la consulta **antes** de llamar al
  proveedor, en el drenador (`bulk_drainer.py:609`) y en el resolvedor
  (`matching/service.py:325-336`). No caduca.
- Pista externa: la materialización inserta `track` + `track_recording` con
  `matched_manual` (`search_result_materialization.py:65-69`). Tampoco caduca, y la
  siguiente vez `find_visible_catalog_tracks` la encuentra sin proveedor
  (`bulk_drainer.py:673-677`).
- Un pick pendiente queda en su expediente de `resolution` y se reutiliza
  (`matching/service.py:278-303`).

**Conclusión sobre F4:** el «guardar 1 hora» **ya está cubierto, y mejor**: lo positivo se
guarda para siempre, compartido entre usuarios, y volver a pulsar «Download all» tras
cancelar no repite ninguna llamada. **No hace falta una caché nueva.** Lo único que no se
guarda es el lote en sí (sus items quedan `cancelled`), y eso es correcto (§16.11).

### Al cancelar un lote a medias (ADR-0005 §16.11)

Se cancelan sólo las relaciones de ese lote; las diferidas se descartan sin gastar cuota;
los jobs compartidos siguen para otros; lo que ya está en `validating` termina. Lo ya
identificado o dado de alta **se queda** en el catálogo, y la materialización ya contó en
el tope diario de resultados externos (100 por usuario y 24 h,
`platform/config.py:1314`).

### Por qué una fila «Matching…» no se puede subir

`Q` excluye explícitamente los `deferred` con motivo de *matching*
(`queue_rotation.py:107-131`, `MATCHING_DEFERRED_REASONS`), conforme a ADR-0028 §5.1 R-L3.
Además, la ruta por lote rota por `track_id` (§6), y una externa en «Matching…» **no tiene
`track_id` todavía**: hoy ni siquiera se puede nombrar.

---

## 3. Restricciones

1. **YouTube no publica límites.** Lo medido por terceros va sobre extracción de vídeo
   (~300 vídeos/h como invitado, ~1 cada 12 s; `m15-concurrency-research.md` §1 y §5.2).
   Para búsqueda y catálogo de YouTube Music **no hay cifra**; sólo sabemos que salen por
   la misma IP *[inferencia, ADR-0028 §4.4]*.
2. **Cuánto pide ya el drenador.** A 6 s y con hasta ~6 búsquedas por identificación, el
   pico es **~10 identificaciones/min ≈ hasta ~60 peticiones/min**, más que las descargas
   (3/min). «Lanzar en paralelo todas» en un álbum de 22 sería **~130 peticiones en unos
   segundos**; en una playlist de 500, **~3000**. Es exactamente el patrón ráfaga que la
   investigación de M15 desaconseja.
3. **El freno no lo ve.** El drenador tiene su propio freno en memoria ante `RateLimited`
   (60 s, doblando hasta 30 min; `bulk_drainer.py:102-103`, `:937-946`). **No** informa al
   freno de instancia (`melora_scheduler_report`) ni lo lee; ADR-0028 §4.4 lo dejó fuera
   de M15. Y no detecta «not a bot» en búsqueda. Un bloqueo provocado por búsquedas no
   frenaría las descargas, y al revés.
4. **Una sola réplica de `api`.** Ritmo, freno y cursor viven en memoria (m14 §3.4).
   Cualquier concurrencia se acota dentro de ese proceso.
5. **Multiusuario.** El drenador reparte un item por usuario y vuelta
   (`_drain_round_robin`). Cualquier aceleración de un lote debe mantener ese reparto: si
   un usuario lanza 500, otro con 22 no puede quedar detrás.
6. **Tope diario de externas** (100/24 h). Identificar antes **no** lo cambia: ya se cobra
   al materializar, antes de descargar.
7. **Privacidad (D-83).** Identificar escribe en la pool compartida, como hoy. Ninguna
   opción añade estado visible a otros.

---

## 4. Opciones

### A. La del owner tal cual: identificar todo en paralelo + caché de 1 h

- Al crear el lote, lanzar todas las identificaciones a la vez; guardar el resultado en
  una tabla con caducidad; descargar después.
- **Pros:** la lista sale de «Matching…» lo antes posible, en el mejor caso segundos.
- **Contras:** la ráfaga del punto 3.2, sin freno compartido; **riesgo alto de bloqueo de
  IP**, que dura horas o días y tumba también las descargas y la búsqueda de todos los
  usuarios. La caché de 1 h **duplica** lo que `track_recording` ya guarda para siempre.
  Rompe el reparto entre usuarios.
- **Coste:** ~6-8 piezas (tabla nueva y migración, ADR, ejecutor concurrente, caducidad,
  pruebas de concurrencia).
- **Riesgo:** alto. No recomendada.

### B. Ajustada: fase de identificación con concurrencia acotada y freno compartido

- Lo mismo que hoy, pero: (1) quitar la espera vacía de `prepare_materialization_plan`;
  (2) 2 identificaciones a la vez como mucho, con el ritmo global intacto; (3) el
  drenador informa y lee el freno de instancia (ADR-0028 §4.4: función gemela, sin
  esquema nuevo); (4) instrumentar cuánto tarda y cuántas peticiones hace cada
  identificación, para decidir el ritmo **con datos**.
- **Pros:** más rápido sin ráfaga; un bloqueo por búsqueda frena todo, que es lo correcto.
- **Contras:** la concurrencia **no sube el ritmo** si el ritmo global sigue en 6 s; sólo
  solapa la latencia de red. Bajar de 6 s **no tiene fuente que lo respalde** hoy. Y sin la
  parte de tocar (C), F2 sigue sin existir.
- **Coste:** ~5-6 piezas, más un ADR (enmienda de ADR-0028 §4.4).
- **Riesgo:** medio.

### C. La barata: tocar una fila en «Matching…» la pone la primera

- **C1.** `Q` incluye las filas en «Matching…» (enmienda de ADR-0028 §5.1 R-L3). Tocarla
  rota igual que hoy: recibe la `position` más baja del lote. Como el drenador **ya**
  identifica en orden de `position` (`bulk_store.py:742-745`), esa fila es la siguiente en
  identificarse, y al admitirse ya está la primera en la cola de descarga. **No hace falta
  una segunda cola ni un concepto nuevo**: la misma rotación ordena las dos fases.
- **C2.** La rotación por lote acepta el item por id (o por `external_video_id`), porque una
  externa en «Matching…» no tiene `track_id`.
- **C3.** Tras rotar, `drainer.wake()`, y el drenador **relee** el siguiente candidato de
  proveedor del usuario en vez de usar la lista tomada al empezar el turno. Sin esto, el
  toque puede tardar hasta un turno entero (~2 min con externas) en notarse.
- **C4.** Quitar la espera vacía de `prepare_materialization_plan` (§2): las externas pasan
  de ≥ 12 s a ~6 s por pista. En el caso medido, de ~4,5 a ~2,5 min *[inferencia]*.
- **Pros:** da lo que el owner quiere ver —tocar cualquier fila y que suba— sin cambiar
  el ritmo ni el riesgo con YouTube. Reutiliza la rotación de M15, ya probada.
- **Contras:** «Matching…» sigue existiendo durante unos minutos en listas largas (en una
  de 500 externas, ~50 min, ver pregunta 2). La fila tocada tarda ~6-12 s en pasar a
  «Queued», no es instantáneo.
- **Coste:** ~4 piezas de servidor (C1+C2, C3, C4, prueba de integración aparte) y 1 de
  cliente (que tocar «Matching…» llame a rotar, con la misma capa optimista de hoy).
- **Riesgo:** bajo. El único cambio de comportamiento con YouTube (C4) **reduce** esperas
  que no protegían nada, porque no había llamada.

### Comparación

| | A | B | C |
|---|---|---|---|
| Tocar cualquier fila | sí, tras la ráfaga | no (si no se suma C) | **sí** |
| Tiempo en «Matching…» (22 externas) | segundos | ~2,5 min | ~2,5 min, y la tocada ~10 s |
| Peticiones a YouTube | ráfaga | igual que hoy | igual que hoy |
| Riesgo de bloqueo | **alto** | medio-bajo | **bajo** |
| Caché nueva | sí, redundante | no | no |
| Piezas | 6-8 | 5-6 | **4 + 1** |

**Recomendación: C ahora.** B(3) —que el drenador use el freno de instancia— como pieza
aparte después, porque protege a todos aunque no acelere nada. B(2), la concurrencia,
sólo cuando haya datos de B(4).

---

## 5. Encaje con Spotify y otras apps

- **Spotify no identifica**: su catálogo y su audio son el mismo sistema, así que
  «descargar» una lista es copiar ficheros que ya sabe cuáles son. No hay fase F1 que
  imitar. Tampoco expone una cola de descargas reordenable *[conocimiento general, no
  verificado en esta tarea]*.
- **Downtify** (`downtify/`, leído): **no separa** identificar y descargar. Cada pista
  hace búsqueda y descarga dentro del mismo hueco (`downloader.py:396-446`, `find_match`
  en `:426`), con un semáforo de **3 a la vez por defecto** (`main.py:263-267`,
  `api.py:103`) y un retardo opcional entre pistas de **0 s por defecto**
  (`api.py:93`, `:516-517`). O sea: búsqueda concurrente acotada a 3, sin ritmo global.
  Es un uso monousuario; no es una referencia de seguridad frente a bloqueos.
- **spotDL / Lidarr:** no se consultaron fuentes en esta tarea. *[Recuerdo general, por
  verificar]*: spotDL busca y descarga por pista con un pool de hilos fijo (pequeño, del
  orden de 4); Lidarr limita por indexador. Ninguno lanza «todo en paralelo». Si el owner
  quiere la referencia exacta, es un encargo para `integration-researcher`.
- **Patrón común** en todo lo anterior y en `m15-concurrency-research.md`: concurrencia
  fija y pequeña, nunca proporcional al tamaño de la lista. C y B lo respetan; A no.

---

## 6. Preguntas para el owner

1. **¿Basta con que tocar una fila en «Matching…» la ponga la primera (opción C), en vez
   de identificar todo de golpe?**
   Recomendación: **sí**. Da lo que se ve —tocar cualquier fila y que suba— sin la ráfaga
   que puede bloquear la IP para todos.
2. **En listas muy largas, ¿aceptas que «Matching…» dure lo que tenga que durar
   (~6 s por pista, ~50 min para 500 externas) mientras lo tocado vaya primero?**
   Recomendación: **sí, por ahora**. Bajar de 6 s no tiene fuente que lo respalde; lo
   sensato es medir primero (B4) y decidir con datos.
3. **¿Descartamos la caché de 1 hora?**
   Recomendación: **sí**. Lo identificado ya se guarda para siempre y compartido; volver a
   pulsar tras cancelar no repite llamadas (§2).
4. **¿Qué texto y qué gesto tiene una fila en «Matching…» que se puede tocar?**
   Recomendación: **el mismo que una en cola** (tocar = subir), sin texto nuevo; la fila
   pasa a «Queued» la primera en unos segundos. Si prefieres una pista visual (p. ej. el
   mismo aviso que ya sale al rotar), dilo.
5. **¿Que el drenador use el freno de instancia (B3) entra ya o va a mejoras?**
   Recomendación: **pieza aparte tras C**, en el mismo milestone si C entra en M15; es
   la que de verdad protege de un bloqueo provocado por búsquedas.
6. **Sueltas:** confirmo que **no cambian** (como pediste). Una suelta ya va antes que
   todo lo de lotes (D-228), así que no lo necesita.

---

## 7. Encaje con los milestones

- M15 está en **prueba del owner** (`docs/quality/m15-test-package-2.md`; último commit
  `8236fc8`, W1). El problema nace de esa prueba y la opción C **toca lo mismo que M15**
  (la rotación de ADR-0028 §5.1 y el drenador), con 4+1 piezas.
- `docs/roadmap.md` no tiene un milestone de identificación ni de búsqueda con freno; la
  extensión del freno a búsqueda está listada como fuera de M15 en ADR-0028 §4.4 y
  «Qué queda abierto» punto 5 (M24c).

Propuesta:

- **C (C1-C4 + cliente) dentro de M15**, como enmienda de R-L3 en ADR-0028, si el owner
  la quiere antes del APROBADO. Pasa por revisión y auditoría como el resto
  (`.claude/rules/milestone-gates.md`).
- **B3 (freno compartido) y B4 (medición)**: dentro de M15 sólo si el owner lo pide; si
  no, a `docs/improvements.md` junto a M24c.
- **A**: no.

Si el owner prefiere cerrar M15 tal como está, C cabe entero como milestone corto propio
justo después, sin depender de nada nuevo.
