# M23b · Generación de mixes, Home y página de mix reales

Fecha: 2026-11-01. Estado: **para aprobación del owner**. Origen: D-13, D-14, D-303, D-304, D-305. Diseño base: ADR-0014 con ADR-0035; lo que se aparta está en ADR-0036 (Propuesta; esta spec presupone su aceptación). Forma de referencia: `m23a-signals.md`.

**Marcas.** `[MEDIDO Rn]` mediciones-m23 · `[MEDIDO]` otra medición citada · `[OFICIAL]` documentación del fabricante · `[OWNER D-n]` vinculante · `[A14 §n]`, `[A35 n]`, `[A36 n]` ADR · `[DM-n]` decisión propia, revisable · `[A MEDIR]` sin medir, con comportamiento seguro por defecto · `[SUPOSICIÓN]` valor de arranque propio, sin datos · `[a verificar en X]` dato no leído al escribir: la pieza X lo comprueba al empezar y, si contradice la spec, para y avisa.

**Abreviaturas de pantallas.** `M:` = `Melora UI-UX Design/Melora App.dc.html`, `D:` = `Melora App Desktop.dc.html`.

## 0. Decisiones de esta spec

### 0.1 Herencias que se cierran

| Id | Decisión | Motivo |
|---|---|---|
| **DM-22** | `generation_not_available` desaparece: la migración 0047 convierte las filas a `initial_generation_pending` y lo quita del `CHECK`. `publish(engine_state, has_published_mix)` da `ready/ready` sólo con un mix publicado | Cierra DM-2 y [A35 13]. 0046 no se toca. `readiness_policy.py:137-143` y `link_service.py:99` son los dos sitios |
| **DM-23** | `personalization.invalidated {scope, mix_ids}` por el camino de M23a, tras confirmar, con un único emisor (`personalization_notify.py`). Sólo avisa: el cliente relee | [A14 §8.1, §9.5] |
| **DM-24** | Tras cada caída de la escucha del servidor, `on_reconnect` avisa a todas las conexiones abiertas: `account.link_changed` con `{"provider":"lastfm","state":null}`, `lastfm.scrobbling_changed` con `{}` y `personalization.invalidated {scope:"all"}`. Además el cliente relee al reabrir su stream | Cierra improvements §43: el fallo medido es que cae la escucha **y el stream del cliente sigue vivo**, así que releer sólo al reconectar el cliente no lo arregla. Los dos primeros eventos ya son «sólo avisa», de modo que la app instalada se beneficia sin cambiar. El parser exige `provider` como cadena (`realtime_events.dart:245-248`): sin él, el aviso se perdería |
| **DM-25** | Se retira `MeloraClient/lib/mock/mock_mixes.dart` en la misma pieza que `MixScreen` real; una prueba de arquitectura impide reimportarlo | D-100. `playlist_screen.dart:33,445` es su último uso |
| **DM-26** | **DM-20 se cierra: no hace falta más que la página 1 de recientes.** `discovery` excluye con `top_artist` `overall` y `1month` (hasta 200 cada uno), más `recent_artist`, loved, likes y seguidos | `top_artists_1month` ya cubre la ventana de 30 días de un usuario muy activo, cuyo `recent` se corta a 200 filas. Sin llamadas nuevas |
| **DM-27** | **DM-21 se cierra:** en la clase `mix`, orden: sin ningún mix publicado; después sesión usada en 30 días; después el resto; a igualdad, `last_turn_at` más antiguo. No se aplica a los turnos de señales | [A14 §3.3.2]. Fuente de actividad: la última sesión, nunca `listen`, para no contradecir el interruptor `[a verificar en S12]`. Si no existe el dato, queda sólo el primer criterio y se dice en el informe |
| **DM-28** | Peso completo de [m23a §7.2] en las semillas: `peso(a)` ordena `seed_set_size` = 25, con seguidos y likes. Los perfiles usan además `seed_score` (§3.1). `readiness` sigue leyendo `peso(a)` | Cierra el aplazamiento de `m23a-review-audit.md:34`. El barrido sólo calentó 10: de la 11 a la 25 entran cuando la caché las tenga, sin bloquear |
| **DM-29** | Resoluciones: tope de instancia en una fila de PostgreSQL con reserva atómica antes de salir a la red. En M23b la única clase con demanda es `mix`; `loved_*` llegan con M22b | [A14 §3.3.1-3.3.2] y [A36 3]. `loved_bulk_resolution_min_share` no tiene consumidor todavía |
| **DM-30** | S16 y S16i (D-64, `purge-data`) son piezas de M23b y **bloquean el cierre de M23** | D-304.3. Con dos cachés nuevas en la cuenta |

### 0.2 Puntos de `improvements.md` §43

| Id | Decisión | Motivo |
|---|---|---|
| **DM-31** | **`autocorrect` (precisa DM-19):** se adopta `@attr.artist` y se guardan filas sólo si `normalize_name(@attr.artist)` es la clave pedida. Si normaliza a otra: `unknown`, 7 d, sin filas, contador agregado | Lo otro guardaría bajo una clave los datos de otro artista, y `autocorrect` con `led zepelin` sí cambia de nombre `[MEDIDO R8]` |
| **DM-32** | **Variante que fija filas:** se acepta. La primera lectura `ok` con `autocorrect=1` deja el nombre canónico de Last.fm, y las siguientes piden con él (CF6). Ningún nombre de la caché llega a la interfaz: lo visible sale del catálogo, y cada candidato debe pasar por banda Alta | Un mal grafo baja la calidad de una recomendación, no contamina el catálogo ni expone nada. Sin evidencia de que Last.fm conteste `ok` a estas variantes: no merece una tabla de alias |

### 0.3 Generación

| Id | Decisión | Motivo |
|---|---|---|
| **DM-33** | **`track.getSimilar` no se usa** ni como refuerzo | Vacío con HTTP 200 en pistas recientes `[MEDIDO R1]`, [A35 1] |
| **DM-34** | `artist.getTopTracks` es lectura nueva: `limit=50`, `autocorrect=1`, 30 d, P4, caché compartida | No está en `READ_METHODS` (`lastfm_client.py:81-88`). Deep Cuts necesita más de las 20 de A14. A `limit=50` es lo único medido con calidad entera, y baja a partir de ahí `[MEDIDO R3]`. [A36 2] |
| **DM-35** | **Un solo salto** en M23b, aunque A14 admite dos | 25 semillas × 20 similares bastan para Discovery en la cuenta medida, y un segundo salto multiplica lecturas |
| **DM-36** | **El generador nunca llama a Last.fm.** Las señales y el grafo los trae el bucle de M23a por una lista de artistas deseados; el motor es sólo caché | Es [A14 §3.2.1] llevado al extremo, y mantiene una sola puerta. Prueba de arquitectura |
| **DM-37** | Sin tabla de candidatos diferidos: los pendientes se recalculan de señales y caché, con la semilla de ciclo que los hace estables | [A36 1]. Menos Last.fm Data por usuario y nada que purgar |
| **DM-38** | Memoria compartida `mix_candidate_resolution` de `(artist_key, title_key)` a `track_id` o no-coincidencia, con caducidad | Es la R0 de A14. Lo resuelto para A no se vuelve a pagar para B, y una fila no dice de quién salió |
| **DM-39** | Se usan `rank_candidates` + `decide`, **no** `resolve_queued` ni `request`. No se crea `match_resolution`. Todo lo que no sea banda Alta se descarta y se cuenta | `resolve_queued` deja `needs_choice` (`service.py:652-664`), y [A14 §6.3] prohíbe crear preguntas desde la generación |
| **DM-40** | El alta de una pista la firma un actor de sistema, no el usuario, y **no** consume `_ensure_under_cap`. **El camino actual no lo permite:** `materialize_planned_on` y su vecino llaman siempre a `_ensure_under_cap` (`search_result_materialization.py:189,360`) con un `user_id`. S9 añade una entrada de fondo para esto y comprueba qué admite `audit_event` como actor de sistema `[a verificar en S9]`. Si la tabla no admite actor sin usuario, **S9 para y avisa**; nunca pasa el usuario para salir del paso | Una auditoría con el usuario convertiría el catálogo en un registro de los gustos de cada uno. El tope diario es de acciones del usuario; aquí manda el de instancia |
| **DM-41** | R2 por igualdad exacta de claves, sin trigram | [A36 4]. Un fallo sólo cuesta una resolución, que después reutiliza la grabación por `video_id` |
| **DM-42** | `mix_new_resolutions_per_run` = 10 **por turno**, y un usuario con demanda repite turno cada `mix_turn_interval` = 5 min hasta llenar | Con 10 por tanda diaria, un mix de 12 no saldría nunca en un catálogo pequeño (`m23-mixes-inventory.md` §5.1). El límite real es el de instancia. [A36 5] |
| **DM-43** | Publicación por etapas: a 12 se publica un mix nunca publicado, y crece por el final hasta 25 sin reordenar. Una regeneración construye aparte y cambia de golpe | D-303.2 (se publica con 12) y [A14 §8.2]. Crecer por el final no altera lo que ya se escucha |
| **DM-44** | `mix_id` estable por `(user_id, kind, slot)` | Una regeneración conserva enlaces y recientes |
| **DM-45** | La fecha «Updated» es el `generated_at` de la generación. No hay marca aparte de obsoleto ni estado «actualizándose» | D-303.10: «sólo» la fecha discreta. Crecer no cambia la fecha |
| **DM-46** | Con mixes publicados, Home enseña «Made for you» aunque el estado baje a `warming`, `insufficient` o `auth_error`. La tarjeta de espera sale sólo sin mixes. Con `auth_error` añade arriba la tarjeta de reconectar que ya existe | [A14 §8.1, §8.3]: bajar de umbral no borra mixes |
| **DM-47** | El título y la insignia los pone el cliente desde `kind` y `slot`; el servidor nunca manda texto | Idioma y copy en un solo sitio. Nombres de D-303.6 y P7 |
| **DM-48** | Quick picks y «Because you played» se seleccionan en servidor y se guardan aparte de los mixes, **sin gastar ninguna resolución propia** | D-303.3 (servicio aparte). Sus candidatos sólo cuentan si ya tienen `track_id` |
| **DM-49** | `chosenByUser` **sigue sin enviarse** en M23b; queda anotado en `improvements.md` | D-293.10 pedía revisarlo. La guía oficial llama a un mix *some other recommendation service* (`guia-implementacion-m22.md:539`), así que lo correcto sería `0`. Es opcional, sin efecto observado, y exige llevar el contexto por `listen` y la cola. Es una inexactitud conocida, no un descuido |
| **DM-50** | Abierto 9 de A14: si se fusiona un `Track`, los `mix_item` no se reescriben; se corrige en la siguiente regeneración | Vida máxima 14 d `[a verificar en S14 si la fusión ya existe y deja alias]` |

## 1. Alcance

**Entra** `[OWNER D-303]`: Daily (1 a 6, numerados), Discovery y Deep Cuts; Home real con «Made for you», Quick picks y «Because you played X» en ambas shells; página de mix real; `personalization.invalidated` y resync; resoluciones de fondo con tope; D-64 y `purge-data`.

**No entra:** Guardar como playlist (el control sigue oculto), Artist, Genre, Radio (M23c); acción de «no me gusta» (improvements §41); refresco manual (D-303.7); desglose de readiness al usuario (D-303.10); M22b; hub «Made For You» o mixes en Biblioteca (D-303.8); notificaciones de lanzamientos.

**Just Landed se retira** `[OWNER D-303.4]`: está sólo en `D:1162` y nunca llegó al cliente, así que no hay código que quitar. Queda como desviación del prototipo.

**Invariantes:**
1. **Generar nunca descarga** (D-13, D-81): ningún `DownloadJob`, ningún lote, ningún `match_resolution`.
2. **Sin Last.fm, nada** (D-14): las señales locales sólo enriquecen.
3. **Nada de otro usuario entra en el ranking** [A14 §9.2]. La única excepción admitida es `Track.availability`, que es estado de la pool, **nunca** de jobs en curso [A14 §3.3.7].
4. **Sin red en la carga de pantalla:** las rutas nuevas sólo leen tablas.
5. **Sólo banda Alta** entra en un mix [A14 §6.2].
6. **Sin relleno** (D-49): un mix por debajo de 12 no se publica.

## 2. Herencia de estados

| Vínculo | Motor | ¿Mix publicado? | `state` | `reason_code` |
|---|---|---|---|---|
| Sin vínculo | n/a | n/a | `insufficient` | `not_linked` |
| Vinculado | `insufficient` | indiferente | `insufficient` | `insufficient_signals` |
| Vinculado | `warming` | indiferente | `warming` | `warming` |
| Vinculado | `ready` | no | `warming` | `initial_generation_pending` |
| Vinculado | `ready` | **sí** | `ready` | `ready` |

- **Cuándo se publica `ready`:** en la transacción que publica el primer mix, nunca al cruzar el umbral [A14 §3.3.4].
- **Cruce a `ready` del motor:** deja demanda `initial` con `not_before = ahora + jitter(0, initial_generation_jitter = 30 min)`. No genera en línea.
- **Un solo camino para publicar el par:** `publish_state(connection, user_id)` recalcula, escribe si cambió y deja el `NOTIFY` para después del *commit*. Lo llaman el evaluador y el publicador de mixes.
- **El owner, ya `ready`:** la migración 0047 cambia su `reason_code`. El generador crea la fila que falta al empezar un turno (`ON CONFLICT DO NOTHING`), como el arranque de M23a.
- **Mismo texto** en `insufficient`, `warming` e `initial_generation_pending` `[OWNER D-303.10]`: el cliente decide por `state`.

## 3. Algoritmo

Todo es función pura de perfil + caché + semilla de ciclo, salvo la resolución. Todos los números son configuración y `[SUPOSICIÓN]` si no se dice otra cosa.

### 3.1 Perfil

```text
peso(a)       = el de m23a §7.2, sin cambios (max, no suma; DM-8)
recencia(a)   = min(1, escuchas_30d(a) / 10)      # top_artist 1month, recent_artist y, si procede, listen
seed_score(a) = log(1 + peso(a)) * (1 + recencia(a))
```

- **Semillas:** las 25 de mayor `peso(a)`. Sólo expanden las que tienen similares en caché.
- **Locales** [A14 §6.1.4]: suben el peso y aportan pistas conocidas con su `track_id`, a coste cero, pero un artista sólo local no pide similares.
- **`use_listening_history = false`:** `listen` no se lee en absoluto (ni peso, ni conocidas, ni exclusiones). Likes y seguidos siguen (D-304.2). Se aplica en la siguiente generación, sin regenerar. Spotify avisa de algo parecido: excluir del perfil tarda hasta 48 h, y en Discover Weekly quizá a la semana siguiente `[O, página de ayuda, m23-spotify-mixes.md §2]`.
- **Conocidas:** unión por `(artist_key, title_key)` de `top_track`, `loved`, `recent_track`, likes y, con el interruptor, `listen`.
- **`familiaridad(pista)`:** el mayor de `playcount` de `top_track`, escuchas recientes y, con el interruptor, `listen`.

### 3.2 Puntuación común [A14 §7.2]

`total = affinity + novelty + recency_fit + availability_bonus + tag_fit − rotación`

| Componente | Rango | Cálculo |
|---|---|---|
| `affinity` | 0-40 | Artista semilla: `40 · s/s_max`. Artista similar: `40 · Σ(s · match) / Σ(s)` sobre las semillas que lo citan, con `match` 0..1 `[MEDIDO R2]` |
| `novelty` | 0-25 | Por estrategia (§3.3-3.5) |
| `recency_fit` | 0-15 | `15 · recencia(artista)`; en Deep Cuts, `15 · (1 − recencia)` |
| `availability_bonus` | 0-10 | 10 si `Track.availability = available`, por memoria o catálogo. **Bonificación, jamás filtro** |
| `tag_fit` | 0-10 | Solape ponderado por `count` entre las etiquetas del artista y las de las semillas |
| rotación | −15 / −8 | La pista estuvo en la generación anterior / la previa del mismo mix. **Penaliza, no excluye** |

**Empates:** por un hash de `(ciclo, artist_key, title_key)`, donde `ciclo` es la semilla de la demanda. Es estable entre turnos de un mismo ciclo y cambia en el siguiente. Da variedad sin necesidad de un borrador guardado.

**Orden final:** de mayor a menor, separando pistas del mismo artista en lo posible.

**Diversidad y tamaños** [A14 §7.3, §7.4]: objetivo 25, mínimo 12.

| Regla | Daily | Discovery | Deep Cuts |
|---|---|---|---|
| `max_tracks_per_artist` | **3** | 2 | 2 |
| Mínimo de artistas distintos | **36 %** de las pistas | 48 % (12 de 25, como A14) | 48 % |

Daily pasa a 3 porque un grupo de gustos tiene pocos artistas: con 2, 25 pistas exigen 13 artistas, y la cuenta medida no los tiene por grupo. Son valores de configuración, no invariantes.

**Deduplicación:** por `track_key` antes de resolver y entre mixes de la tanda; por `track_id` después; por variante según [A14 §7.4.3] `[a verificar en S6 qué expone `catalog/normalization.py`; sin variante disponible, sólo los dos primeros]`. Entre dos mixes de un usuario, como mucho 1 pista común, también con los ya publicados. Se asignan en orden: Daily por `slot`, Discovery, Deep Cuts.

### 3.3 Daily: grupos de gustos

Spotify: cada Daily Mix sale de un grupo distinto de gustos, van ordenados por cuánto de la escucha representan, hasta 6, y más cuanto más variado es el gusto `[O, 2018]`. Numeración «1…6»: **sin fuente** (`m23-spotify-mixes.md` §4), decisión del owner igualmente (D-303.6).

**Agrupación:** voraz, con enlace medio, para que no encadene todo en un solo grupo. Spotify no publica método: **es solución propia**.

```text
afinidad(a,b) = max(match(a→b), match(b→a), jaccard(similares(a)+a, similares(b)+b))
para cada semilla con >= 5 similares, de mayor a menor seed_score:
    unir al grupo de mayor afinidad media si esa media >= daily_group_affinity (0,25)
    si no, abrir un grupo nuevo
un grupo es claro si tiene >= daily_group_min_seeds (3) y >= daily_group_min_share (10 %) del seed_score total
los no claros, y las semillas sin similares, se reparten por mayor afinidad o van al grupo 1
ordenar por seed_score sumado; quedan los daily_mix_max (6) primeros; los demás se reparten igual
```

Siempre hay al menos un grupo si hay semillas: es el mínimo de D-303.6. El `slot` es el orden del grupo hoy, no una identidad del grupo: si cambia el reparto, Daily 2 puede cambiar de contenido, igual que un Daily de un día para otro.

**Composición** de cada Daily: `daily_known_share` = **60 %** conocidas de los artistas del grupo y 40 % adyacentes: las 10 primeras de `artist.getTopTracks` de esos artistas que no conoce, y de sus similares más afines. Spotify dice «canciones ya escuchadas más recomendaciones nuevas», con descubrimiento limitado `[O, 2018]`; **sin proporción oficial** (`m23-spotify-mixes.md` §3), así que el 60 % es propio. `novelty`: `25` conocida, `15` adyacente de artista conocido, `5` de artista similar.

**Una cuenta de 21 artistas** `[MEDIDO R6]`: 21 en `overall`, 9 en `3month`, 4 en `7day`, 9 semillas de 10 con grafo. **Previsión `[A MEDIR]`: 1 a 3 Daily; no llegará a 6, y es lo correcto.** Lo mide `show` (§10). Si salen 3 Daily y uno no alcanza 12 pistas, no se publica y los siguientes suben de número. Si `show` da un solo grupo con 21 artistas de rock muy afines, también es correcto, y `daily_group_affinity` es lo que se recalibra, sin ADR.

### 3.4 Discovery

Spotify: Discover Weekly tiene 30 canciones, los lunes `[O]`, enfocado a primeras escuchas `[O-b]`; garantía de no oídas, sólo en una guía `[T]`. Melora: 25, cada 7 d.

- **Artistas:** similares de un salto de las semillas, con `affinity` de §3.2.
- **Excluye** todo artista en `top_artist` (ambos periodos), `recent_artist`, loved, likes, seguidos y, con el interruptor, `listen` `[DM-26]`.
- **Material:** las `discovery_artist_pool` = 40 mejores → sus 10 primeras de `artist.getTopTracks`, excluyendo pistas conocidas.
- **`novelty`:** `25 − 2 · (rank − 1)`, con suelo 0: lo más accesible de un artista nuevo.
- **Precondiciones** [A14 §5]: `expandability` (dura), `artist_breadth`.

### 3.5 Deep Cuts

Sin referente en Spotify `[sin fuente]`: es propio, de A14 y del prototipo (`D:1161`).

- **Artistas:** las semillas, por `seed_score`.
- **Material:** puestos **11 a 50** de `artist.getTopTracks`.
- **Excluye** las que el usuario ya reproduce: `familiaridad >= deep_cuts_known_plays` (3). Una amada poco oída puede salir.
- **Filtro de calidad:** R3 sólo midió `mbid`, y `[A MEDIR]` si hay directos y remasters en la cola. Release Radar deja fuera reediciones, acústicas, karaoke y directos `[O]`. Deep Cuts excluye esos títulos por el clasificador que ya exista `[a verificar en S7c]`; S0 mide cuántos hay.
- **`novelty`:** `25 · familiaridad_del_artista`, con el artista normalizado a la semilla mayor.
- **Precondición:** `affinity_depth`. Con pocos artistas no se llega a 12 con 2 por artista y no se publica.

### 3.6 Frescura y repetición

| | Daily | Discovery | Deep Cuts |
|---|---|---|---|
| Regeneración [A14 §8.1] | 24 h | 7 d | 14 d |
| Con `jitter` | +10 % | +10 % | +10 % |
| Spotify | Diaria `[O, 2018]` | Cada lunes `[O]` | Sin referente |

Los que vencen dentro de `regeneration_coalesce_window` = 6 h van en la misma tanda. **Nada de cron:** cursor y `jitter`.

**Lo que no dispara nada** [A14 §8.1]: un like, una escucha, el interruptor o un cambio de hora. **Sin refresco manual** (D-303.7).

**Repetición:** ventana de 2 generaciones, sólo penalización. Spotify no publica regla de repetición de Daily, y hay quejas de usuarios de que se repiten `[T-b]`. En una cuenta pequeña se repetirá: excluir produciría inanición [A14 §7.3]. **Un mix sin cambios** (misma lista exacta) no se publica de nuevo ni avisa.

### 3.7 Quick picks

Salen de `GET /me/recommendations/home`, no de un mix `[OWNER D-303.3]`. **No hay fuente sobre Quick picks de otro servicio:** el nombre es de YouTube Music y `m23-spotify-mixes.md` no lo cubre. **Propio.**

- **Candidatos:** todas las conocidas y adyacentes de §3.3 que **ya tengan `track_id`**, por memoria o catálogo. Sin resoluciones nuevas `[DM-48]`.
- **Puntuación** de §3.2 con `novelty` 25 en las escuchadas hace más de 7 días y 0 en las de hoy.
- **Sin repetir** lo de los mixes publicados mientras queden al menos `quick_picks_size` = 10 sin repetir; si no, se admiten.
- **Con audio primero**, según **P1**.
- **Se guardan 10;** el cliente pinta 4 en móvil (`M:1396`) y 5 en escritorio (`D:1164`). Con menos de 4, la sección no sale.
- **Renovación:** con la tanda de Daily.

### 3.8 «Because you played X»

**Sólo con semilla real** `[OWNER D-303.3]`.

- **X:** el artista con más escuchas en 30 días entre las semillas con grafo, según el interruptor. No se repite el de la generación anterior si hay otro.
- **Tarjetas:** hasta 3 álbumes del catálogo, de X y sus similares, a partir de pistas ya materializadas, según **P2**. Como el prototipo (`M:1398`: un álbum de AC/DC, otro de Metallica y otro de Led Zeppelin). `[a verificar en S13 que materializar deja el álbum enlazado]`
- **Mínimo:** 3 álbumes de al menos 2 artistas. **Si no, no hay sección.**
- **Insignia «New»** del prototipo (`M:185`): sólo durante 7 días desde que cambió X. Propio: el prototipo la deja siempre, y siempre sería falso.
- **Nombre de X:** de la señal del propio usuario. Es Last.fm Data privada, y se purga con el resto.

## 4. Resoluciones: flujo de un turno

Un turno es de un usuario con demanda, el primero por DM-27. El bucle es único en el worker y resuelve de una en una, sin `mix_generation_concurrency`: un worker secuencial ya cumple el tope de 2.

1. **Selección sin red:** perfil + caché + `ciclo` → para cada mix de la tanda, candidatos ordenados.
2. **R0:** se consulta `mix_candidate_resolution` por lotes, ignorando `normalizer_version` antigua y filas caducadas. **R2:** igualdad exacta de `normalize_name` y `title_normalized`.
3. **Siguiente candidato sin decidir** de la lista, por este reparto: nunca publicados primero, después los más vencidos [A14 §3.3.3].
4. **Reserva** una unidad (§7.2). Sin reserva: fin del turno, con lo que haya.
5. **`rank_candidates` sin transacción**, después `decide`.
6. **Transacción corta:**

| Resultado | Qué se hace |
|---|---|
| Alta | Materializa por `video_id` (metadatos y artwork, nunca audio), por la entrada de fondo de S9 y con actor de sistema `[DM-40]`. Memoria `resolved` |
| Media, Baja, o vídeo rechazado por D-153 | No escribe en catálogo. Memoria `rejected`, 30 d. Contador agregado |
| `NO_CANDIDATES` | Memoria `no_match`, 30 d |
| `TRANSIENT_FAILURE` | **Sin memoria**: no es una no-coincidencia [A14 §6.2]. Se reintenta en otro turno |
| `RateLimited` | Disyuntor (§7.2) y fin del turno |
| Falta metadato | Memoria `rejected`, 30 d |

7. **Publicar lo que esté listo** (§5).
8. **Plazos:** queda demanda → siguiente en `mix_turn_interval`. Si no, `next_due_at`.

**Fin de un ciclo:** todos los mixes de la tanda con 25 pistas, sin candidatos o, en una regeneración, tras `regen_fill_max_turns` = 6 turnos. Agotado sin 12 pistas: conserva el anterior si existe; si no lo hay, reintenta a los `mix_retry_after` = 24 h **con la memoria caducando sola**, sin martillear.

**Lo que no ocurre:** ningún slot bloqueado esperando presupuesto, ningún `match_resolution`, ningún `DownloadJob` [A14 §3.3.6-7].

## 5. Publicación

Con `lastfm_link` `FOR SHARE` y `lastfm_username_key` igual al capturado al empezar el turno; si no, **se descarta** todo (defensa de M23a §6).

- **Primera vez, 12 o más que cumplen diversidad:** crea la generación con `generated_at = now`. Publica `ready`.
- **Mix en llenado (`filling`):** añade al final de la generación vigente, sin reordenar y sin tocar `generated_at`. Termina en 25 o sin candidatos.
- **Regeneración:** escribe una generación nueva aparte y cambia `current_generation` en la misma transacción **sólo si** cumple mínimo y diversidad. Si no, conserva la anterior y **no** avisa [A14 §8.2].
- **Daily sobrante:** si en un ciclo completo salen menos grupos con mix que `slot` publicados, los últimos se borran y su id da `404`.
- **Limpieza:** se borran generaciones anteriores a `current_generation − 2`.
- **Después del `commit`:** `personalization.invalidated` con los ids tocados y `publish_state`.

**Parada por `auth_error`, error 26 o desvinculación:** se detiene la generación; se sirven los mixes ya publicados, salvo que la desvinculación los borra [A14 §8.3, §10].

## 6. Esquema: migración 0047

`down_revision = "0046_lastfm_signals"`, que no se edita. Valores en tuplas literales para la prueba de arquitectura. **Batería completa con `MELORA_DB_NAME=melora_ci` explícito.** Las nuevas con `user_id` se añaden al `TRUNCATE` de `tests/integration/test_owner_bootstrap.py` y a `S:data/user_scoped_tables.py`; `identity/user_deletion.py` las nombra.

**`mix`** (almacén 4, privado): `id uuid` PK; `user_id` FK `app_user` `CASCADE`; `kind` en `_MIX_KINDS = ("daily","discovery","deep_cuts")`; `slot smallint`, 1..6 en `daily` y 0 en los demás, con `CHECK`; `current_generation integer`; `generated_at timestamptz`; `is_filling boolean`; `next_due_at timestamptz`; `UNIQUE (user_id, kind, slot)`. M23c amplía `_MIX_KINDS` con su propia migración.

**`mix_item`:** PK `(mix_id, generation, position)`; `mix_id` FK `CASCADE`; `track_id` FK `track` `CASCADE`. Referencia `track_id`, así que **no es Last.fm Data** [A14 §3]. Sin puntuación [A36 6]. Índice por `(mix_id, generation)`.

**`mix_generation_state`:** PK `user_id`, FK `CASCADE`; `demand` en `_MIX_DEMANDS = ("none","initial","filling","regeneration")`; `cycle_seed bigint`; `cycle_turns integer`; `not_before timestamptz`; `last_turn_at` NULL; `last_outcome` NULL en `_MIX_OUTCOMES = ("published","no_candidates","budget_exhausted","provider_down")`.

**`recommendation_set`:** PK `(user_id, surface)`, FK `CASCADE`; `surface` en `_RECOMMENDATION_SURFACES = ("quick_picks","because_you_played")`; `seed_artist_key`, `seed_artist_name`, `seed_changed_at`, NULL salvo `because_you_played`, con `CHECK`; `generated_at`.

**`recommendation_item`:** PK `(user_id, surface, position)`, FK compuesta a `recommendation_set` `CASCADE`; `track_id` NULL, `album_id` NULL, con `CHECK` de que `quick_picks` lleva sólo pista y `because_you_played` sólo álbum, y ambas FK `CASCADE` `[a verificar en S1 la tabla de álbum]`.

**Caché compartida, sin `user_id`** (almacén 2, categoría `graph`):
- `lastfm_artist_top_track`: PK `(artist_key, title_key)`, FK `lastfm_artist_cache` `CASCADE`; `title`; `rank integer > 0`.
- `lastfm_artist_cache`, columnas nuevas: `top_tracks_status` NULL en `_ARTIST_CACHE_STATUSES`; `top_tracks_next_due_at` NULL.
- `mix_candidate_resolution`: PK `(artist_key, title_key)`; `normalizer_version integer`; `outcome` en `_CANDIDATE_OUTCOMES = ("resolved","no_match","rejected")`; `track_id` NULL, FK `track` `CASCADE`; `checked_at`; `expires_at` NULL; `CHECK ((outcome = 'resolved') = (track_id IS NOT NULL))`.
- `ytm_background_budget`, una fila: `id = 1` con `CHECK`; `tokens double precision`; `refilled_at`; `breaker_open_until` NULL; `rate_limited_streak integer`.

**Datos:** `UPDATE personalization_readiness SET reason_code = 'initial_generation_pending' WHERE reason_code = 'generation_not_available'`, y se cambia el `CHECK` a una tupla sin ese valor. El `downgrade` deshace ambos.

**GRANT.**
- `api`: `SELECT, DELETE` en `mix`, `mix_generation_state`, `recommendation_set`; `SELECT` en `mix_item`, `recommendation_item`. **Ninguno** sobre caché, memoria ni presupuesto.
- worker: todo lo anterior más escritura; `SELECT, INSERT, UPDATE, DELETE` en las compartidas; lo que necesite la materialización `[a verificar en S1; el corredor de M20 ya materializa]`.

**Por qué no hay cubeta ni tabla de candidatos por usuario:** [A36 1, 3].

## 7. Presupuesto

### 7.1 Last.fm `[SUPOSICIÓN salvo lo citado]`

Todo P4, por el `LastFmPacer` y en turnos de `signal_calls_per_turn` = 5. Nada interactivo, ninguna llamada nueva en la pantalla.

**Lista de deseados** (`wanted_artists`, función pura): `similar` y `tags` de las 25 semillas; `top_tracks` de las 25 semillas y de los 40 de `discovery_artist_pool`. Sólo lo que falte o venza.

| Momento | Llamadas | Tiempo a 0,8 req/s |
|---|---|---|
| En frío, cuenta del owner (10 semillas ya hechas) | 15×2 + 25 + 40 = **95** | ~2 min de cupo, repartidos en ~19 turnos |
| Caliente, por día | 65 + 25×2 artistas a 30 d ≈ **4** | Despreciable |
| Una generación | **0** `[DM-36]` | |

`lastfm_calls_per_generation` = 30 queda sin efecto, porque nunca se alcanza: el turno de 5 es más estricto. **Capacidad:** top tracks sube el coste de ~1,5 KB a ~4,3 KB por artista, y la cuota de 20 MB pasa de ~13 000 a **~4 700 artistas** [A36 2]. Basta para una instancia doméstica.

### 7.2 YouTube Music

Reserva atómica por fila:

```sql
UPDATE ytm_background_budget
SET tokens = LEAST(cap, tokens + rate * elapsed) - 1, refilled_at = now()
WHERE id = 1 AND LEAST(cap, tokens + rate * elapsed) >= 1
  AND (breaker_open_until IS NULL OR breaker_open_until <= now())
```

- **`ytm_background_resolutions_per_hour` = 120** [A14 §3.3.1], capacidad 20. Máximo real: 140 en la peor hora [A36 3]. Configurable por el admin.
- **Coste de una resolución:** A14 dice ~2 llamadas; el propio servicio dice **de dos a seis** (`service.py:9`). A 120/h son entre 240 y 720 llamadas por hora: `[A MEDIR]` en S0.
- **Espaciado:** `ytm_background_min_interval_seconds` = 5 entre resoluciones. **Cede ante lo interactivo:** `[a verificar en S8]` si existe un pacing común del proveedor (A14 cita ADR-0002 §5.7); si no existe, se dice en el informe y queda este espaciado.
- **Una llamada que falla consume** su unidad [A14 §3.3.1].
- **`RateLimited`:** `breaker_open_until = now() + min(6 h, 5 min · 2^racha)` con `jitter`, para todo el fondo. Sin efecto en lo interactivo.
- **Equidad:** un turno de hasta 10 por usuario en el orden de DM-27. Con varios usuarios, turnos alternos ~1/N, sin tabla de déficit, como DM-13.

**Tiempo hasta el primer mix, con la cuenta del owner:** casi todo será R3. Depende de `H`, la parte en banda Alta, que **no está medida**:

| `H` `[A MEDIR]` | Resoluciones para 12 | Primer mix | Para 3 mixes de 25 | Llenos en |
|---|---|---|---|---|
| 100 % | 12 | 2 turnos, ~5 min | 75 | ~35 min |
| 60 % | 20 | 2 turnos, ~5 min | 125 | ~1 h |
| 30 % | 40 | 4 turnos, ~15 min | 250 | ~2 h |

Más el `jitter` inicial, hasta 30 min. **Después,** una regeneración de Daily gasta poco: la rotación pide unas pocas pistas nuevas y lo demás ya es R0.

## 8. API

Rutas bajo sesión, sólo del usuario de la sesión, errores en el `problem` existente. **Sólo leen tablas.**

**`GET /api/v1/me/mixes`** (orden del servidor: Daily por `slot`, Discovery, Deep Cuts)

```json
{ "mixes": [ {
    "id": "uuid", "kind": "daily", "slot": 1,
    "generated_at": "2026-11-01T10:00:00Z",
    "item_count": 25,
    "artist_names": ["AC/DC", "Metallica", "Led Zeppelin"],
    "artwork": []
} ] }
```

- `artist_names`: los 3 más presentes en el mix, del catálogo. `artwork`: 0, 1 o 4 teselas con la misma forma y regla que `PlaylistSummary` (`artwork_refs.py`, `MOSAIC_TILES`, `MOSAIC_SCAN_LIMIT`), con su propia consulta `[a verificar en S14 el ticket de artwork]`.
- Sin mixes, o sin vínculo: `200` con lista vacía.

**`GET /api/v1/me/mixes/{id}`:** lo mismo + `"items": [ <fila> ]`, con **la misma proyección de fila que el detalle de playlist** (`TrackListItemResponse`, `routes/playlists.py:494`). Así, D-83 sale gratis: un job ajeno se ve `NOT_AVAILABLE` con Download. De otro usuario o inexistente: **`404` idéntico**. Sin paginar: máximo 25.

**`GET /api/v1/me/recommendations/home`**

```json
{ "quick_picks": [ <fila> ],
  "because_you_played": { "seed_artist_name": "AC/DC", "is_new": true, "albums": [ <tarjeta de álbum> ] } }
```

`because_you_played` es `null` sin semilla o sin mínimo. La tarjeta, la del catálogo que ya usa el cliente `[a verificar en S15]`.

**«Download all»:** motor único con `BulkSourceKind.MIX` (`acquisition/models.py:247`). `[a verificar en S15 cómo llega hoy el origen]`: el servidor **comprueba que el mix es del usuario** antes de crear el lote; un id ajeno da el mismo `404`. Es acción del usuario, no generación.

**`personalization.invalidated`:** `data: {"scope": "mixes"|"all", "mix_ids": []}`. Sólo identificadores.

### 8.1 Cliente instalado

Los mixes viajan por rutas nuevas que la app instalada nunca llama, y un evento desconocido da `null` (`realtime_events.dart:265`). **Pero sí le llega `state = ready`,** cosa que ya no puede evitarse: `personalizedMixesProvider` devuelve `[]` y Home pasa a su versión sin tarjeta de espera y sin mixes. **No rompe nada, y hasta actualizarla el owner no ve mixes.** Por eso `O` entrega cliente y servidor juntos. **API y worker se reconstruyen juntos antes de cualquier prueba.**

App nueva contra servidor viejo: `404` en las rutas nuevas se trata como lista vacía, sin error. **`kind` desconocido se ignora, sin lanzar:** evita repetir el fallo de discriminador que ya rompió el cliente una vez, y M23c añadirá tres.

## 9. Cliente

Fidelidad: del HTML, no de este resumen. **Léase `docs/architecture/ui-feedback-guide.md` antes de tocar.**

**Tarjeta de mix.** Móvil: `M:164-169`, 212×238, radio 22, padding 16. Escritorio: `D:139-146`, rejilla `minmax(230px,1fr)`, alto 216, radio 16. **Mosaico debajo de la capa de degradado del HTML, y título encima** `[OWNER D-303.9]`; con 0 carátulas, el degradado (`M:165`). El degradado de reserva sale de `mock_catalog` y hay que moverlo, porque ya no es maqueta.

| Campo | Daily | Discovery | Deep Cuts |
|---|---|---|---|
| Insignia | `Daily mix` | `Discovery` | `Deep cuts` |
| Título | `Daily Mix <slot>` | `Discovery Mix` | `Deep Cuts` |
| Subtítulo | 3 artistas | 3 artistas | 3 artistas |

Sin «Riff Engine», «Slow Burn» ni «built from your week» (P7).

**Home** (`home_screen.dart`, `desktop_home_screen.dart`):
- `personalizedMixesProvider` y `recommendationsProvider` pasan a repositorio, en el orden del servidor. Sale `_mixOrder`.
- **Sólo en Home** (D-303.8): todas las publicadas, carrusel en móvil y rejilla en escritorio.
- **Quick picks:** `M:174-179` con `TrackRow`; `D:151-164`, en su columna.
- **«Because you played»:** móvil `M:181-201`, tarjetas de 126 con aro y `rise`. **Escritorio no tiene diseño:** se usa el estante de álbumes de escritorio con su título de 19 px. **Desviación pedida por D-303.3.**
- **Espera y carga:** sin mixes, la tarjeta de espera de hoy [DM-46]. Si la primera carga falla, Home sigue en lo demás y lo reintenta al reabrir, sin parecer vacío definitivo; si ya había datos, se mantienen.

**Página de mix** (`MixScreen`):
- Lee `GET /me/mixes/{id}`; misma anatomía de playlist (`DetailScaffold`) y de sólo lectura.
- Metadatos: «Made for <nombre> · N songs · Updated <fecha>».
- Filas en estados mezclados (D-13), con Download, y «Download all».
- **«Save as playlist» sigue oculto** (M23c).
- `404`: «This mix could not be found».
- **Sin audio:** una pista sin audio se comporta como en cualquier TrackList, y Play de la cabecera lo mismo `[a verificar en C4 con un mix de 25 pistas sin audio]`: es el caso normal del owner.

**Modelo:** `Mix` gana `slot`, `artistNames`, `artwork` e `itemCount`; `trackIds` llega sólo con el detalle. Pruebas con `fromJson` y la forma que emite el servidor (`pruebas con formas reales`).

**Tiempo real:** `personalization.invalidated` y `status_changed` invalidan mixes, recomendaciones y estado, con espera aleatoria de hasta 2 s si `scope = "all"`. También al reabrir el stream `[DM-24]`. Un mix abierto se relee **sin interrumpir lo que suena**: la cola ya tiene sus pistas.

**Accesibilidad:** la aparición de mixes se anuncia como cambio de región; `disableAnimations` y `reduceMotion` paran `rise`.

**Atribución:** según **P3**. Hueco ya en `mix_card.dart:106`.

## 10. Comprobación y aislamiento

**`melora personalization show`** añade, sólo recuentos:

```text
mixes:   daily 2 (25, 18)  discovery 25  deep_cuts 25  demand filling  last_outcome budget_exhausted
groups:  2 clear, seeds (13, 5), unassigned 3
resolve: resolved 91  rejected 31  no_match 7
home:    quick_picks 10  because_you_played 3
```

**`melora personalization generate --user <login>`** sólo pone `not_before = now()`. No es refresco de usuario: es el `evaluate` de la generación, para quien administra el servidor y para el paquete de prueba, y respeta presupuesto y disyuntor.

**Registros:** sin nombres de artista, pista ni usuario de Last.fm. **Contadores agregados** por instancia: descartes por banda, agotamientos, disyuntor [A14 §6.3].

**Pruebas de aislamiento:**
1. Dos usuarios con señales distintas: los mixes de A no cambian al alterar los de B, salvo disponibilidad de la pool.
2. `GET /me/mixes/{id}` de otro: `404` idéntico al inexistente. Lote `mix` de otro: igual.
3. El evento llega sólo a sus conexiones; el resync, a cada conexión con eventos sin datos.
4. Las compartidas no tienen `user_id`; `api` no tiene `GRANT` sobre ellas.
5. Una fila de la memoria no dice quién la provocó; el alta de pista no lleva `user_id` en auditoría `[DM-40]`.
6. Un job ajeno en curso no cambia el orden del mix ni la fila que se ve [A14 §3.3.7].

**Pruebas de arquitectura:** `personalization/` no importa `acquisition/`, `providers/lastfm_client` ni escribe en `match_resolution`; las rutas nuevas no importan proveedores; `mock_mixes` no vuelve; `publish()` sin mix nunca da `ready`.

**Borrado.** **Desvincular y otra cuenta:** en la transacción de `unlink` y `_discard_data_of_previous_account`, `DELETE` de `mix`, `mix_generation_state`, `recommendation_set`; `personalization.invalidated {all}` después. **Gracia de `auth_error`** (`signal_purge.py`): lo mismo a los 7 d. **Eliminar usuario:** `CASCADE`. **Se conservan:** catálogo, memoria, caché y lo descargado. **Reconciliación tras restaurar** [A14]: ejecutable sin worker, sin regenerar.

**S16 (D-64):** cada hora `lastfm_cache_usage`, con `kind = 'loved'`, otras señales + `recommendation_set`, y `graph` = similares + etiquetas + `lastfm_artist_top_track` + `mix_candidate_resolution`. 40 MB: desaloja `graph` por `last_used_at`, y la memoria por `checked_at`. Sobre cuota o 50 MB: no se persiste nada nuevo de esa categoría y se deja de pedir. Nunca baja `readiness` por sí solo. **`melora lastfm purge-data --yes`:** borra lo anterior, mixes y recomendaciones incluidos, deja `not_linked` para todos, auditado, con recuentos; no toca settings ni credenciales del entorno.

## 11. Configuración

Todo en `platform/config.py`, hipótesis de arranque: `daily_mix_max` 6, `daily_group_affinity` 0,25, `daily_group_min_seeds` 3, `daily_group_min_share` 0,10, `daily_known_share` 0,6, `discovery_artist_pool` 40, `deep_cuts_rank_from` 11, `deep_cuts_rank_to` 50, `deep_cuts_known_plays` 3, `artist_top_tracks_limit` 50, `mix_target_items` 25, `mix_min_items` 12, tablas de §3.2, `mix_new_resolutions_per_run` 10, `mix_turn_interval` 300 s, `regen_fill_max_turns` 6, `mix_retry_after` 24 h, `regeneration_coalesce_window` 6 h, `initial_generation_jitter` 30 min, `ytm_background_resolutions_per_hour` 120, capacidad 20, `ytm_background_min_interval_seconds` 5, `quick_picks_size` 10.

## 12. Piezas

Una por encargo. `server-engineer` implementa con pruebas unitarias; `test-verifier` escribe la integración después. Unitarias = `tests/unit tests/architecture`. Toda mutación se revierte antes de informar, y la prueba se entrega con su rojo pegado. El cliente no pisa el subtree del servidor y puede solaparse; dos del mismo lado no.

| Id | Pieza | Quién | Depende de |
|---|---|---|---|
| **S0** | Guion para el owner (§15), sólo lecturas y sin escribir en base | server-engineer + owner | — |
| **S1** | Migración 0047, tuplas, registros, `TRUNCATE`; batería completa | server-engineer | — |
| **S2** | `artist.getTopTracks` en `READ_METHODS`, parser con *fixture* de S0 | server-engineer | S0 |
| **S3** | Grafo: top tracks en caché, `wanted_artists`, guarda de `autocorrect` `[DM-31]` | server-engineer | S1, S2 |
| **S3i** | Integración de S3 | test-verifier | S3 |
| **S4** | Perfil puro: `peso` en semillas, `seed_score`, conocidas, interruptor | server-engineer | — |
| **S5** | Agrupación Daily pura, con tabla de casos (uno de 21 artistas) | server-engineer | S4 |
| **S6** | Puntuación y diversidad puras, comunes | server-engineer | S4 |
| **S7a** | Selector Daily | server-engineer | S5, S6 |
| **S7b** | Selector Discovery | server-engineer | S6 |
| **S7c** | Selector Deep Cuts y filtro de títulos | server-engineer | S6, S0 |
| **S8** | `ytm_background_budget`: reserva, disyuntor, espaciado | server-engineer | S1 |
| **S8i** | Integración: reservas concurrentes nunca exceden | test-verifier | S8 |
| **S9** | Resolver candidatos: memoria, R2, `decide`, entrada de fondo de materialización sin `_ensure_under_cap`, actor de sistema `[DM-40]` | server-engineer | S1, S8 |
| **S9i** | Integración: Alta materializa sin audio; Media no escribe; transitorio sin memoria; **sin `match_resolution` ni job; sin `user_id` en la auditoría del alta** | test-verifier | S9 |
| **S10** | Publicador: primera vez, llenado, regeneración, Daily sobrante, guarda de vínculo | server-engineer | S1 |
| **S10i** | Integración: carrera con `unlink`, cambio atómico, conservar anterior | test-verifier | S10 |
| **S11** | `publish()` con mix, `publish_state`, retirar DM-2/DM-3, emisión de `invalidated` | server-engineer | S10 |
| **S11i** | Integración: pares de §2, `ready` sólo con mix | test-verifier | S11 |
| **S12** | Bucle de turnos: demanda, tandas, orden DM-27, plazos, `jitter` | server-engineer | S7a-c, S9, S11 |
| **S12i** | Integración: dos usuarios se alternan; el owner ya `ready` arranca | test-verifier | S12 |
| **S13** | Quick picks y Because: selección y guardado | server-engineer | S6, S12 |
| **S14** | Rutas de mixes | server-engineer | S10 |
| **S15** | Ruta de recomendaciones; origen `mix` en «Download all» con comprobación | server-engineer | S13, S14 |
| **S15i** | Integración de S14-S15, aislamiento, D-83 | test-verifier | S15 |
| **S17** | Resync en `on_reconnect` con las formas de DM-24 | server-engineer | S11 |
| **S18** | Borrado: `unlink`, otra cuenta, gracia, usuario | server-engineer | S10 |
| **S18i** | Integración de S18 | test-verifier | S18 |
| **S19** | `show` y `generate` | server-engineer | S12 |
| **S16** | Contabilidad D-64, LRU, `purge-data` | server-engineer | S3, S9 |
| **S16i** | Integración de S16 | test-verifier | S16 |
| **C1** | Repositorio, modelos, parser y proveedores de mixes | flutter-client-engineer | S14 |
| **C2** | Tarjeta de mix con mosaico y Home móvil | flutter-client-engineer | C1 |
| **C3** | Home escritorio | flutter-client-engineer | C1 |
| **C4** | `MixScreen` real, «Updated», **retirar `mock_mixes`** | flutter-client-engineer | C1 |
| **C5** | Quick picks, ambas shells | flutter-client-engineer | S15 |
| **C6** | Because you played, ambas shells | flutter-client-engineer | S15 |
| **C7** | Eventos, relectura al reabrir, atribución según P3 | flutter-client-engineer | C1, S17 |
| **R** | Revisión y auditoría sobre el diff completo, con re-cierre tras arreglos | code-reviewer, security-auditor | todo |
| **O** | Reconstruir `api` y `worker`, paquete de prueba | orquestador | R |

**Orden:** S0 → S1 → S2 → S3; S4 → S5 → S6 → S7; S8 → S9; S10 → S11 → S12; S13-S15; S17-S19; S16 al final, **sin recorte posible** (D-304.3). C1 en cuanto esté S14. S1, S4, S5 y S6 pueden ir sin S0, pero **S9 no debe empezar sin los recuentos de S0**. **Si M23b se alarga,** caen primero C6 y su parte de S13: la sección se oculta sin semilla de todas formas, a costa de dejar D-303.3 para después, y sólo con permiso del owner.

## 13. Riesgos

- **`H` sin medir:** es lo que manda sobre el tiempo hasta el primer mix (§7.2). Por eso S0 va primero. Un `H` muy bajo dejaría mixes sin llenar, y [A14] prevé revisar a partir de un 30 % de descartes.
- **Alta de pista sin usuario:** si `audit_event` no admite un actor de sistema, S9 necesita una columna o valor nuevo, que irá en 0047 antes de aplicarse `[DM-40]`.
- **Un Home casi todo Download:** aceptado por D-303.2. Si cansa, se reabre P10, no esta spec.
- **Consumo real en YouTube Music:** hasta 720 llamadas/h con un proveedor frágil. Lo acotan el tope, el disyuntor y el espaciado, y `[a verificar en S8]` si compite con lo interactivo.
- **Calidad con una cuenta pequeña:** los grupos y el 60 % son hipótesis, y una cuenta de 21 artistas apenas los pone a prueba. Se calibra después, sin ADR.
- **Materialización que crece:** la pool se llena de filas sin audio de lo que nadie pidió, y algunas se ven en búsqueda `[a verificar en S9]`. A14 lo acepta (D-38, D-41). La revisión debe comprobar que esas filas no desordenan las pantallas del catálogo.
- **Grafo sesgado:** Last.fm favorece lo anglosajón y popular. Melora no lo corrige [A14].
- **Homónimos:** dos artistas con la misma clave comparten filas [A35 3].
- **`chosenByUser`:** inexactitud conocida [DM-49].
- **Un solo worker:** lo de `improvements.md` §43 sobre turnos solapados vale igual aquí; antes de un segundo worker hay que revisar el orden, el espaciado y las cubetas.
- **`state = ready` en la app instalada:** Home vacía sin tarjeta hasta actualizar (§8.1).

## 14. Aceptación

**Lo que comprueba el owner**, con `api` y `worker` reconstruidos y la app nueva. El orquestador le da los comandos en PowerShell.

| # | Qué hace | Qué debe ver |
|---|---|---|
| A1 | Espera hasta una hora tras arrancar y abre Home | «Made for you» con tarjetas reales: al menos un Daily, y Discovery y Deep Cuts si `show` los da. Sin «Riff Engine» ni «Just Landed». Sin tarjeta de espera. Comparar tarjetas con el prototipo en móvil y escritorio |
| A2 | Mira varias veces en la primera hora | Las tarjetas aparecen o suben de pistas sin reiniciar la app |
| A3 | Abre un Daily | Página de playlist de sólo lectura, «Updated <fecha>», sin «Save as playlist». Filas de sus artistas, con Download la mayoría. No se puede editar |
| A4 | Comprueba que **generar no descargó nada** | Pantalla de descargas igual que antes. Nadie pidió audio |
| A5 | Pulsa Download en una fila, y luego «Download all» en otro mix | Se descarga, suena, y sigue visible en estado correcto. Otro usuario no la ve «descargándose» |
| A6 | Compara Daily con Discovery | Discovery sin ningún artista que él escuche; Daily con mayoría conocidas. Cuenta si hay más de una repetida entre mixes |
| A7 | Reproduce desde un mix mientras se regenera, u orquestador lo fuerza | No se corta lo que suena |
| A8 | Mira Quick picks y «Because you played» en las dos shells | 4 filas en móvil, 5 en escritorio. La sección de Because nombra un artista que **de verdad** ha escuchado, o no sale |
| A9 | Al día siguiente | Daily con fecha nueva y pistas cambiadas en parte. Discovery igual, hasta los 7 días |
| A10 | Apaga `Use my history`, espera a la siguiente generación | Sigue habiendo mixes, de Last.fm |
| A11 | Desvincula | Mixes y secciones fuera, sin reiniciar; «Personalise your Home». Abrir un enlace viejo de mix: «could not be found». Lo descargado sigue en su biblioteca |
| A12 | Revincula | Vuelve la tarjeta de espera, y después los mixes |
| A13 | Con otro usuario, sin Last.fm | Ni mixes ni secciones, y nada del owner |

**Lo que mide el orquestador y le entrega en el paquete:**
- Batería completa en verde: `tests/unit`, `tests/architecture`, integración con `melora_ci`, `flutter test`, `analyze`.
- `show` antes y después de A1 con los recuentos, grupos y resoluciones reales, y `H` real.
- **Ningún job nuevo tras generar:** recuento antes y después.
- Llamadas reales a YouTube Music por resolución y por hora, frente a 120/h.
- `RateLimited` simulado: se abre el disyuntor, se conservan los mixes, y lo interactivo sigue.
- Aislamiento y borrado de §10 en verde.
- `purge-data` en `melora_ci`.
- Rutas de la pantalla de cada escenario, también Home desde el arranque y el mix desde Home (`humo por pantallas`).
- Revisión y auditoría cerradas sobre el diff que se entrega.

## 15. Medición que debe ejecutar el owner `[A MEDIR]`

Es la pieza S0: un guion en `MeloraServer/tools/`, ejecutable desde PowerShell como los de M22 y M23a, con comando exacto en la entrega. **Sólo lee, no escribe en base, no guarda nombres,** a una llamada cada 5 s. Unos 10 min.

| Medición | Para qué | Si sale mal |
|---|---|---|
| `artist.getTopTracks` `limit=50`, `autocorrect=1`: forma, en 3 artistas grande, medio y pequeño | Parser y *fixture*; no está en R8 | S2 se adapta |
| Cuántas filas traen menos de 50, y cuántos títulos de los puestos 11-50 parecen directo, remaster o similar | §3.5 | Se endurece el filtro o se baja a 30 |
| Resolver contra YouTube Music ~50 pares de sus `top_track` y ~50 de similares que no escucha, **sin materializar**. Sólo recuentos por banda y por salida | **`H`**, en sus dos casos | Con `H` < 30 %, se sube el presupuesto o se reabre el mínimo |
| Llamadas a YouTube Music por resolución: media y máxima | Coste real de §7.2 | Se baja `ytm_background_resolutions_per_hour` |
| Grupos Daily con sus señales reales, sólo tamaños, con afinidad 0,15, 0,25 y 0,35 | §3.3 | Se ajusta `daily_group_affinity` |

## 16. Preguntas para el owner

**P1. Quick picks con el catálogo casi sin audio: ¿sólo canciones que suenen ya?** D-303.2 fijó «sin mínimo» para mixes, no para esto.
**Otras apps:** Spotify y YouTube Music no tienen este caso, porque todo su catálogo suena. **Sin fuente sobre Quick picks.** Autoalojados: Plexamp enseñó canciones ausentes y **hay quejas de usuarios** `[T, foro]`, mientras Navidrome se limita a lo que tiene `[O, sólo lo dice de la similitud; descartar lo ausente es inferencia]`.
- **A (recomendada):** primero las que suenan y, si faltan, con Download hasta 4 o 5. La sección casi siempre sale y, con el tiempo, suena más.
- **B:** sólo las que suenan. «Rápido» significa de verdad rápido, pero con pocas descargas la sección no sale.
- **C:** como los mixes, por puntuación, con Download donde toque. Más variedad, pero casi toda sin audio al principio.

**P2. «Because you played X»: ¿qué álbumes enseña?** El prototipo mezcla X con parecidos (`M:1398`), en una sección sin dato verificado sobre Spotify: no la cubre `m23-spotify-mixes.md`.
- **A (recomendada):** álbumes de X y de sus similares, de lo que ya está en el catálogo, sin gastar búsquedas. Si no hay 3, no sale; con su catálogo, saldrá cuando se llenen los mixes.
- **B:** sólo de similares, sin X: más descubrimiento, pero menos veces.
- **C:** buscar álbumes en YouTube Music para que siempre salga: más completa, y gasta presupuesto del proveedor frágil para una sección secundaria.

**P3. Atribución en mixes.** D-50 y D-65 exigen crédito visible y enlaces de retorno con las URL de la API, sin logo. D-288.8 puso «Powered by Last.fm» con enlace. M23a no guarda URL.
**Spotify:** no aplica.
- **A (recomendada):** «Powered by Last.fm» con enlace general, en la cabecera de «Made for you» y en la página de mix. Discreto, y sin guardar URL. **Se queda corto de la letra de D-65**, que habla de las URL de la API; hay que aceptarlo expresamente.
- **B:** además, en cada tarjeta, en el hueco de `mix_card.dart`. Más visible y más ruido.
- **C:** enlaces por artista con la URL de Last.fm en la página de mix. Cumple la letra, pero suma una columna y un enlace por fila que el prototipo no tiene.

**P4. ¿Discovery cambia un día fijo?**
**Spotify:** Discover Weekly, cada lunes `[O]`; Daily, diaria `[O, 2018]`; hora no publicada. ListenBrainz renueva el lunes a medianoche de cada cuenta `[T-b]`.
- **A (recomendada):** a los 7 días de la anterior, sea qué día sea. Más simple, encaja con el reparto sin cron de A14, y como hay fecha visible no engaña.
- **B:** cada lunes, repartido en unas horas. Da ritual, como Spotify. Exige guardar la zona horaria de cada usuario, porque el servidor no la tiene, y no llena nada hasta el lunes siguiente.
