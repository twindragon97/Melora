# M23b · Generación de mixes, Home y página de mix reales

Fecha: 2026-11-01, enmendada el 2026-11-02 (D-306, D-307). Estado: **para aprobación del owner**. Origen: D-13, D-14, D-303, D-304, D-305, D-306, D-307. Diseño base: ADR-0014 con ADR-0035; lo que se aparta está en ADR-0036 (Propuesta; esta spec presupone su aceptación). Forma de referencia: `m23a-signals.md`. Investigación: `docs/research/m23-lastfm-recommendation-projects.md`.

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
| **DM-28** | Peso completo de [m23a §7.2] en las semillas: `peso(a)` ordena `seed_set_size` = 25, con seguidos y likes. `readiness` y el perfil leen el mismo `peso(a)` | Cierra el aplazamiento de `m23a-review-audit.md:34`. El barrido sólo calentó 10: de la 11 a la 25 entran cuando la caché las tenga, sin bloquear |
| **DM-29** | Resoluciones: tope de instancia en una fila de PostgreSQL con reserva atómica antes de salir a la red. En M23b la única clase con demanda es `mix`; `loved_*` llegan con M22b | [A14 §3.3.1-3.3.2] y [A36 3]. `loved_bulk_resolution_min_share` no tiene consumidor todavía |
| **DM-30** | S16 y S16i (D-64, `purge-data`) son piezas de M23b y **bloquean el cierre de M23** | D-304.3. Con tres cachés nuevas en la cuenta |

### 0.2 Puntos de `improvements.md` §43

| Id | Decisión | Motivo |
|---|---|---|
| **DM-31** | **`autocorrect` (precisa DM-19):** se adopta `@attr.artist` y se guardan filas sólo si `normalize_name(@attr.artist)` es la clave pedida. Si normaliza a otra: `unknown`, 7 d, sin filas, contador agregado | Lo otro guardaría bajo una clave los datos de otro artista, y `autocorrect` con `led zepelin` sí cambia de nombre `[MEDIDO R8]` |
| **DM-32** | **Variante que fija filas:** se acepta. La primera lectura `ok` con `autocorrect=1` deja el nombre canónico de Last.fm, y las siguientes piden con él (CF6). Ningún nombre de la caché llega a la interfaz: lo visible sale del catálogo, y cada candidato debe pasar por banda Alta | Un mal grafo baja la calidad de una recomendación, no contamina el catálogo ni expone nada. Sin evidencia de que Last.fm conteste `ok` a estas variantes: no merece una tabla de alias |

### 0.3 Generación

| Id | Decisión | Motivo |
|---|---|---|
| **DM-33** | **`track.getSimilar` no entra en el algoritmo de M23b** `[OWNER D-307.2]`. S0 lo mide sobre las canciones reales del owner (§15.1). Su incorporación sería una enmienda aparte, que decide el owner con el dato | Vacío con HTTP 200 en pistas recientes `[MEDIDO R1]`; otros tres proyectos lo reportan en octubre de 2026 `[T]`; [A35 1] lo saca de M23 |
| **DM-34** | `artist.getTopTracks` es lectura nueva: `limit=50`, `autocorrect=1`, 30 d, P4, caché compartida | No está en `READ_METHODS` (`lastfm_client.py:81-88`). Deep Cuts necesita más de las 20 de A14. A `limit=50` es lo único medido con calidad entera, y baja a partir de ahí `[MEDIDO R3]`. [A36 2] |
| **DM-35** | **Un solo salto** en M23b, aunque A14 admite dos | 25 semillas × 20 similares bastan para Discovery en la cuenta medida, un segundo salto multiplica lecturas, y ningún proyecto leído da dos (investigación §4) |
| **DM-36** | **El generador nunca llama a Last.fm.** Las señales, el grafo y las etiquetas los trae el bucle de M23a por listas de deseados; el motor es sólo caché | Es [A14 §3.2.1] llevado al extremo, y mantiene una sola puerta. Prueba de arquitectura |
| **DM-37** | Sin tabla de candidatos diferidos: los pendientes se recalculan de señales y caché, y la selección determinista los mantiene estables entre turnos | [A36 1]. Menos Last.fm Data por usuario y nada que purgar |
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

### 0.4 Enmienda de D-307 (propias, 2026-11-02)

La regla, `similitud de Last.fm × peso de escucha` con suelo, es del owner `[OWNER D-307.1]`. Lo que sigue es cómo se aplica, y es decisión mía.

| Id | Decisión | Motivo |
|---|---|---|
| **DM-51** | Un artista similar suma por todas las semillas que lo citan: `Σ match(s,a) · peso(s)`, sin normalizar ni amortiguar | Es la regla del owner tal cual. Un artista citado por varias de sus semillas le encaja más. Sólo ordena artistas |
| **DM-52** | **Artista propio:** no hay `match` que sustituir por otro número. Su puntuación es `peso(a)`, sin factor | Last.fm no da similitud de un artista consigo mismo, y un componente nuevo sería inventar lo que D-307 quitó |
| **DM-53** | **La puntuación ordena artistas; las pistas de cada artista van en el orden de Last.fm** (`rank` de `artist.getTopTracks`). Las conocidas, por lo que las ha escuchado él. La lista se llena por turnos entre artistas | Así Last.fm elige las canciones representativas. Intercalar artistas es la práctica común (investigación §4), y sustituye a dos reglas de diversidad |
| **DM-54** | **La rotación se conserva, como regla de selección y sin número:** lo de las 2 generaciones anteriores va al final de su cola. En Discovery, también los artistas | Sin ella, una selección determinista repetiría la misma lista y A9 fallaría. No excluye, así que sigue valiendo [A14 §7.3] en cuentas pequeñas |
| **DM-55** | `match_floor` = **0,25** `[SUPOSICIÓN]`, en Discovery, adyacentes de Daily y similares de «Because you played». No se aplica a la agrupación | DiscoveryLastFM usa 0,46 `[C]`; los mínimos medidos a `limit=50` van de 0,055 a 0,455 `[MEDIDO R2]`, y aquí sólo se guardan las 20 primeras. S0 mide cuántos quedan a cada umbral |
| **DM-56** | Empate exacto: por clave, alfabético. Sale `cycle_seed` | La rotación ya da la variedad, y la semilla sólo existía para desempatar una puntuación con muchos empates |
| **DM-57** | Relleno por etiquetas sólo en **Daily y Discovery**, y sólo hasta **12** pistas. Deep Cuts no | `tag.getTopTracks` da lo popular de una etiqueta: en Deep Cuts dejaría de ser la cola de sus artistas. No llega a 25 para que el material normal siga mandando |
| **DM-58** | El generador pide el relleno con `needs_tag_fill` en `mix_generation_state`; el bucle de señales lo lee y trae las etiquetas | Cumple DM-36. Sin bandera habría que leer etiquetas siempre, y el relleno es para casos raros |

## 1. Alcance

**Entra** `[OWNER D-303, D-307]`: Daily (1 a 6, numerados), Discovery y Deep Cuts, con la puntuación de Last.fm × escucha; relleno por etiquetas en cuentas pequeñas; Home real con «Made for you», Quick picks y «Because you played X» en ambas shells; página de mix real; `personalization.invalidated` y resync; resoluciones de fondo con tope; D-64 y `purge-data`.

**No entra:**
- Guardar como playlist (el control sigue oculto), Artist, Genre, Radio (M23c).
- Acción de «no me gusta» (improvements §41); refresco manual (D-303.7); desglose de readiness al usuario (D-303.10); M22b; hub «Made For You» o mixes en Biblioteca (D-303.8); notificaciones de lanzamientos.
- `track.getSimilar`: sólo se mide (§15.1).
- **Las estaciones de `www.last.fm/player/station`** `[OWNER D-307.4]`. Son la única vía en que Last.fm elige las canciones, pero las condiciones las excluyen: la API sólo *as documented* (API ToS 2.6), y sin scripts ni *scraping* en el sitio (Site ToS 6.3, 6.7). No están documentadas, pueden romperse sin código de error, y con una clave registrada para el mismo sitio 9.2 permite cancelar el acceso, scrobbling incluido (investigación §3.3).

**Just Landed se retira** `[OWNER D-303.4]`: está sólo en `D:1162` y nunca llegó al cliente, así que no hay código que quitar. Queda como desviación del prototipo.

**Invariantes:**
1. **Generar nunca descarga** (D-13, D-81): ningún `DownloadJob`, ningún lote, ningún `match_resolution`.
2. **Sin Last.fm, nada** (D-14): las señales locales sólo enriquecen.
3. **Nada de otro usuario entra en la selección** [A14 §9.2]. La única lectura de la pool es `Track.availability` en Quick picks y al pintar, **nunca** el estado de jobs en curso [A14 §3.3.7].
4. **Sin red en la carga de pantalla:** las rutas nuevas sólo leen tablas.
5. **Sólo banda Alta** entra en un mix [A14 §6.2].
6. **Sin mixes por debajo de 12** (D-49). El relleno por etiquetas de D-307.3 es el único admitido: sale de las etiquetas de sus propias semillas, y sólo para un usuario que ya ha pasado `readiness`.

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

**Quién decide qué.** Last.fm decide quién se parece a quién (`match`) y qué canciones representan a un artista (`rank`). Melora sólo multiplica por lo que el usuario escucha y arma la lista. Todo es función pura de perfil y caché, salvo la resolución. Los números son configuración y `[SUPOSICIÓN]` si no se dice otra cosa.

### 3.1 Perfil

- **`peso(a)`:** el de m23a §7.2, sin cambios (`max`, no suma; DM-8). Ya recoge el mes en curso, porque toma el mayor de `overall`, `1month`, escuchas en 30 días y locales.
- **Semillas:** las 25 de mayor `peso(a)`. Sólo expanden las que tienen similares en caché.
- **Locales** [A14 §6.1.4]: suben el peso y aportan pistas conocidas con su `track_id`, a coste cero, pero un artista sólo local no pide similares.
- **`use_listening_history = false`:** `listen` no se lee en absoluto (ni peso, ni conocidas, ni exclusiones). Likes y seguidos siguen (D-304.2). Se aplica en la siguiente generación, sin regenerar. Spotify avisa de algo parecido: excluir del perfil tarda hasta 48 h, y en Discover Weekly quizá a la semana siguiente `[O, página de ayuda, m23-spotify-mixes.md §2]`.
- **Conocidas:** unión por `(artist_key, title_key)` de `top_track`, `loved`, `recent_track`, likes y, con el interruptor, `listen`.
- **`familiaridad(pista)`:** el mayor de `playcount` de `top_track`, escuchas recientes y, con el interruptor, `listen`.

### 3.2 Regla común `[OWNER D-307.1]`

```text
artista similar:  puntuación(a) = Σ match(s,a) · peso(s)    sobre las semillas s con match(s,a) >= match_floor (0,25)
artista propio:   puntuación(a) = peso(a)
```

`match` va de 0 a 1 `[MEDIDO R2]`. Por debajo del suelo un artista no entra, aunque falten candidatos: para eso está el relleno de §3.6.

**Montar la lista** `[DM-53]`:
1. Artistas de mayor a menor puntuación; a igualdad, por clave.
2. Cola de cada artista: conocidas por `familiaridad`; las demás por `rank` de Last.fm.
3. **Rotación** `[DM-54]`: lo que estuvo en las 2 generaciones anteriores del mismo mix va al final de su cola. En Discovery, además, los artistas que salieron en ellas van detrás de los que no.
4. Por turnos: una pista de cada artista, hasta el objetivo o el tope.

**Lo que queda de diversidad y deduplicación** [A14 §7.3, §7.4]: objetivo 25, mínimo 12.
- `max_tracks_per_artist`: Daily **3**, Discovery 2, Deep Cuts 2. Daily pasa a 3 porque un grupo de gustos tiene pocos artistas: con 2, 25 pistas exigen 13 artistas.
- Deduplicación por `track_key` antes de resolver y entre mixes de la tanda; por `track_id` después; por variante [A14 §7.4.3] si la hay `[a verificar en S6 qué expone `catalog/normalization.py`; sin variante, sólo las dos primeras]`.
- Entre dos mixes de un usuario, como mucho 1 pista común, también con los ya publicados. Se asignan en orden: Daily por `slot`, Discovery, Deep Cuts.

**Lo que sale** `[OWNER D-307.1]`: `affinity`, `novelty`, `recency_fit`, `availability_bonus`, `tag_fit`, sus rangos, el total de 0 a 100, el desglose, y por consecuencia `recencia`, `seed_score`, `cycle_seed` y el mínimo de artistas distintos, que el tope por artista y los turnos ya cubren. **Sin `availability_bonus` desaparece el sesgo hacia lo ya resuelto** [A14 §3.3 regla 1]: ver §7.2 y §13.

### 3.3 Daily: grupos de gustos

Spotify: cada Daily Mix sale de un grupo distinto de gustos, van ordenados por cuánto de la escucha representan, hasta 6, y más cuanto más variado es el gusto `[O, 2018]`. Numeración «1…6»: **sin fuente** (`m23-spotify-mixes.md` §4), decisión del owner igualmente (D-303.6).

**Agrupación:** voraz, con enlace medio, para que no encadene todo en un solo grupo. Los datos son de Last.fm (`match` y sus listas de similares), pero el método, no: Spotify no publica el suyo y Last.fm no da grupos. **Es solución propia, por necesidad de D-303.6** (investigación §6.2).

```text
afinidad(a,b) = max(match(a→b), match(b→a), jaccard(similares(a)+a, similares(b)+b))
para cada semilla con >= 5 similares, de mayor a menor peso(a):
    unir al grupo de mayor afinidad media si esa media >= daily_group_affinity (0,25)
    si no, abrir un grupo nuevo
un grupo es claro si tiene >= daily_group_min_seeds (2, D-309) y >= daily_group_min_share (10 %) del peso total
los no claros, y las semillas sin similares, se reparten por mayor afinidad o van al grupo 1
ordenar por peso sumado; quedan los daily_mix_max (6) primeros; los demás se reparten igual
```

Siempre hay al menos un grupo si hay semillas: es el mínimo de D-303.6. El `slot` es el orden del grupo hoy, no una identidad del grupo: si cambia el reparto, Daily 2 puede cambiar de contenido, igual que un Daily de un día para otro.

**Composición** de cada Daily, con `daily_known_share` = **60 %**. Spotify dice «canciones ya escuchadas más recomendaciones nuevas», con descubrimiento limitado `[O, 2018]`; **sin proporción oficial** (`m23-spotify-mixes.md` §3), así que el 60 % es propio.

| Parte | Artistas y puntuación | Pistas |
|---|---|---|
| 60 % conocidas | Los del grupo, por `peso(a)` `[DM-52]` | Las suyas, por `familiaridad` |
| 40 % adyacentes | Los del grupo por `peso(a)`, y sus similares con `Σ match · peso` sobre las semillas del grupo, con suelo | Las 10 primeras de `artist.getTopTracks`, por `rank`, que no conozca |

Si una parte no llega, la otra ocupa su sitio. Las dos se intercalan, 3 a 2.

**Una cuenta de 21 artistas** `[MEDIDO R6]`: 21 en `overall`, 9 en `3month`, 4 en `7day`, 9 semillas de 10 con grafo. **Medido en S0 (D-309): 2 Daily, de 19 y 2 semillas, con cualquier afinidad entre 0,15 y 0,35; no llegará a 6, y es lo correcto.** Lo que limita es la concentración del peso, no la afinidad. Lo mide `show` (§10). Si un Daily no alcanza 12 pistas ni con relleno, no se publica y los siguientes suben de número.

### 3.4 Discovery

**Es la pieza que responde a lo que pide el owner: conocer artistas y canciones nuevos de su estilo** (D-307). Spotify: Discover Weekly tiene 30 canciones, los lunes `[O]`, enfocado a primeras escuchas `[O-b]`; garantía de no oídas, sólo en una guía `[T]`. Melora: 25, a los 7 días de la anterior `[OWNER D-306.4]`.

- **Artistas:** similares de un salto de las semillas, por `Σ match · peso`, con suelo.
- **Excluye** todo artista en `top_artist` (ambos periodos), `recent_artist`, loved, likes, seguidos y, con el interruptor, `listen` `[DM-26]`.
- **Material:** los `discovery_artist_pool` = 40 mejores → sus 10 primeras de `artist.getTopTracks`, por `rank`, excluyendo pistas conocidas. Por turnos salen hasta 25 artistas distintos, cada uno con su canción más representativa.
- **Precondiciones** [A14 §5]: `expandability` (dura), `artist_breadth`.

### 3.5 Deep Cuts

Sin referente en Spotify `[sin fuente]`, ni en ningún código leído (investigación §4): es propio, de A14 y del prototipo (`D:1161`).

- **Artistas:** las semillas, por `peso(a)` `[DM-52]`.
- **Material:** puestos **11 a 50** de `artist.getTopTracks`, por `rank`. Más hondo es más de cola, y lo decide Last.fm.
- **Excluye** las que el usuario ya reproduce: `familiaridad >= deep_cuts_known_plays` (3). Una amada poco oída puede salir.
- **Filtro de calidad:** R3 sólo midió `mbid`, y `[A MEDIR]` si hay directos y remasters en la cola. Release Radar deja fuera reediciones, acústicas, karaoke y directos `[O]`. Deep Cuts excluye esos títulos por el clasificador que ya exista `[a verificar en S7c]`; S0 mide cuántos hay.
- **Precondición:** `affinity_depth`. Con pocos artistas no se llega a 12 con 2 por artista y no se publica: **sin relleno** `[DM-57]`.

### 3.6 Relleno por etiquetas `[OWNER D-307.3]`

**Cuándo:** un Daily o Discovery con todos sus candidatos normales decididos, y por debajo de `mix_min_items` = 12 pistas en banda Alta. **Hasta dónde:** hasta 12, no hasta 25 `[DM-57]`. Hasta entonces no se pide nada.

| | Daily | Discovery |
|---|---|---|
| Semillas de las etiquetas | Las del grupo | Todas |
| Artistas admitidos | Cualquiera | **Sólo no conocidos**: las exclusiones de §3.4 siguen, sin excepción |

- **Etiquetas:** las `tag_fill_tags` = 3 con mayor `Σ count(s,t) · peso(s)`, de `artist.getTopTags` de esas semillas, que ya está en caché. Trae `count` `[MEDIDO R4]`.
- **Fuera:** `tag_fill_denylist`, con `seen live` de partida `[SUPOSICIÓN]`: es de uso, no de estilo. S0 enseña las reales.
- **Material:** `tag.getTopTracks`, `limit=50`. 50 filas, sin `count` `[MEDIDO R4]`; sólo medido con una etiqueta, y **su forma no está en R8**: la mide S0.
- **Orden:** por turnos entre etiquetas, en su orden, y dentro de cada una por el orden de Last.fm. Tope por artista y deduplicación, los de §3.2.
- **Resolución:** las mismas reglas y el mismo presupuesto (§4, §7.2).
- **Cómo llega** `[DM-36, DM-58]`: el generador pone `needs_tag_fill = true`; el bucle de señales lee las etiquetas que falten o venzan, y el generador sigue en el siguiente turno. Si tras `regen_fill_max_turns` no alcanza, el mix no se publica.
- **Caché:** compartida, categoría `charts`, TTL corto de 7 d [A14 §2, §3.1], y P4 [A35 6]. §6 y §7.1.

**Es lo popular de una etiqueta, no algo personal:** por eso es relleno y no material normal. Sólo lo usa mymusicreco, evidencia débil (investigación §2.2).

### 3.7 Frescura y repetición

| | Daily | Discovery | Deep Cuts |
|---|---|---|---|
| Regeneración [A14 §8.1] | 24 h | 7 d `[OWNER D-306.4]` | 14 d |
| Con `jitter` | +10 % | +10 % | +10 % |
| Spotify | Diaria `[O, 2018]` | Cada lunes `[O]`: **Melora se aparta** | Sin referente |

Los que vencen dentro de `regeneration_coalesce_window` = 6 h van en la misma tanda. **Nada de cron:** cursor y `jitter`.

**Lo que no dispara nada** [A14 §8.1]: un like, una escucha, el interruptor o un cambio de hora. **Sin refresco manual** (D-303.7).

**Repetición** `[DM-54]`: una lista no se parece a la de las 2 generaciones anteriores mientras queden pistas. Con señales quietas, **gira en un ciclo de unas 3 generaciones**. Spotify no publica regla de repetición de Daily, y hay quejas de usuarios de que se repiten `[T-b]`. En una cuenta pequeña se repetirá: excluir produciría inanición [A14 §7.3]. **Un mix sin cambios** (misma lista exacta) no se publica de nuevo ni avisa.

### 3.8 Quick picks

Salen de `GET /me/recommendations/home`, no de un mix `[OWNER D-303.3]`. **No hay fuente sobre Quick picks de otro servicio:** el nombre es de YouTube Music y `m23-spotify-mixes.md` no lo cubre. **Propio.**

- **Candidatos:** todas las conocidas y adyacentes de §3.3 que **ya tengan `track_id`**, por memoria o catálogo. Sin resoluciones nuevas `[DM-48]`.
- **Con audio primero** y, si faltan, con Download `[OWNER D-306.1]`.
- **Dentro de cada parte:** el mismo montaje de §3.2, con la lista anterior al final de su cola.
- **Sin repetir** lo de los mixes publicados mientras queden al menos `quick_picks_size` = 10 sin repetir; si no, se admiten.
- **Se guardan 10;** el cliente pinta 4 en móvil (`M:1396`) y 5 en escritorio (`D:1164`). Con menos de 4, la sección no sale.
- **Renovación:** con la tanda de Daily.

### 3.9 «Because you played X»

**Sólo con semilla real** `[OWNER D-303.3]`.

- **X:** el artista con más escuchas en 30 días entre las semillas con grafo, según el interruptor. No se repite el de la generación anterior si hay otro.
- **Tarjetas** `[OWNER D-306.2]`: hasta 3 álbumes del catálogo, de X y de sus similares con suelo, a partir de pistas ya materializadas, sin gastar búsquedas. Como el prototipo (`M:1398`: un álbum de AC/DC, otro de Metallica y otro de Led Zeppelin). `[a verificar en S13 que materializar deja el álbum enlazado]`
- **Mínimo:** 3 álbumes de al menos 2 artistas. **Si no, no hay sección.**
- **Insignia «New»** del prototipo (`M:185`): sólo durante 7 días desde que cambió X. Propio: el prototipo la deja siempre, y siempre sería falso.
- **Nombre de X:** de la señal del propio usuario. Es Last.fm Data privada, y se purga con el resto.

## 4. Resoluciones: flujo de un turno

Un turno es de un usuario con demanda, el primero por DM-27. El bucle es único en el worker y resuelve de una en una, sin `mix_generation_concurrency`: un worker secuencial ya cumple el tope de 2.

1. **Selección sin red:** perfil + caché → para cada mix de la tanda, candidatos ordenados.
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

**Fin de un ciclo:** todos los mixes de la tanda con 25 pistas, sin candidatos o, en una regeneración, tras `regen_fill_max_turns` = 6 turnos. **Sin candidatos y bajo 12:** Daily y Discovery piden relleno (§3.6). Agotado también sin 12: conserva el anterior si existe; si no lo hay, reintenta a los `mix_retry_after` = 24 h **con la memoria caducando sola**, sin martillear.

**Lo que no ocurre:** ningún slot bloqueado esperando presupuesto, ningún `match_resolution`, ningún `DownloadJob` [A14 §3.3.6-7].

## 5. Publicación

Con `lastfm_link` `FOR SHARE` y `lastfm_username_key` igual al capturado al empezar el turno; si no, **se descarta** todo (defensa de M23a §6).

- **Primera vez, 12 o más que cumplen el tope por artista:** crea la generación con `generated_at = now`. Publica `ready`.
- **Mix en llenado (`filling`):** añade al final de la generación vigente, sin reordenar y sin tocar `generated_at`. Termina en 25 o sin candidatos.
- **Regeneración:** escribe una generación nueva aparte y cambia `current_generation` en la misma transacción **sólo si** cumple mínimo y tope. Si no, conserva la anterior y **no** avisa [A14 §8.2].
- **Daily sobrante:** si en un ciclo completo salen menos grupos con mix que `slot` publicados, los últimos se borran y su id da `404`.
- **Limpieza:** se borran generaciones anteriores a `current_generation − 2`.
- **Después del `commit`:** `personalization.invalidated` con los ids tocados y `publish_state`.

**Parada por `auth_error`, error 26 o desvinculación:** se detiene la generación; se sirven los mixes ya publicados, salvo que la desvinculación los borra [A14 §8.3, §10].

## 6. Esquema: migración 0047

`down_revision = "0046_lastfm_signals"`, que no se edita. Valores en tuplas literales para la prueba de arquitectura. **Batería completa con `MELORA_DB_NAME=melora_ci` explícito.** Las nuevas con `user_id` se añaden al `TRUNCATE` de `tests/integration/test_owner_bootstrap.py` y a `S:data/user_scoped_tables.py`; `identity/user_deletion.py` las nombra.

**`mix`** (almacén 4, privado): `id uuid` PK; `user_id` FK `app_user` `CASCADE`; `kind` en `_MIX_KINDS = ("daily","discovery","deep_cuts")`; `slot smallint`, 1..6 en `daily` y 0 en los demás, con `CHECK`; `current_generation integer`; `generated_at timestamptz`; `is_filling boolean`; `next_due_at timestamptz`; `UNIQUE (user_id, kind, slot)`. M23c amplía `_MIX_KINDS` con su propia migración.

**`mix_item`:** PK `(mix_id, generation, position)`; `mix_id` FK `CASCADE`; `track_id` FK `track` `CASCADE`. Referencia `track_id`, así que **no es Last.fm Data** [A14 §3]. Sin puntuación: no hay desglose [A36 10]. Índice por `(mix_id, generation)`.

**`mix_generation_state`:** PK `user_id`, FK `CASCADE`; `demand` en `_MIX_DEMANDS = ("none","initial","filling","regeneration")`; `needs_tag_fill boolean NOT NULL DEFAULT false`; `cycle_turns integer`; `not_before timestamptz`; `last_turn_at` NULL; `last_outcome` NULL en `_MIX_OUTCOMES = ("published","no_candidates","budget_exhausted","provider_down")`.

**`recommendation_set`:** PK `(user_id, surface)`, FK `CASCADE`; `surface` en `_RECOMMENDATION_SURFACES = ("quick_picks","because_you_played")`; `seed_artist_key`, `seed_artist_name`, `seed_changed_at`, NULL salvo `because_you_played`, con `CHECK`; `generated_at`.

**`recommendation_item`:** PK `(user_id, surface, position)`, FK compuesta a `recommendation_set` `CASCADE`; `track_id` NULL, `album_id` NULL, con `CHECK` de que `quick_picks` lleva sólo pista y `because_you_played` sólo álbum, y ambas FK `CASCADE` `[a verificar en S1 la tabla de álbum]`.

**Caché compartida, sin `user_id`:**
- `lastfm_artist_top_track` (`graph`): PK `(artist_key, title_key)`, FK `lastfm_artist_cache` `CASCADE`; `title`; `rank integer > 0`.
- `lastfm_artist_cache`, columnas nuevas: `top_tracks_status` NULL en `_ARTIST_CACHE_STATUSES`; `top_tracks_next_due_at` NULL.
- `lastfm_tag_cache` (`charts`): PK `tag_key`; `tag_name`; `normalizer_version`; `status` NULL en `_ARTIST_CACHE_STATUSES`; `next_due_at`; `last_used_at`.
- `lastfm_tag_top_track` (`charts`): PK `(tag_key, artist_key, title_key)`, FK `lastfm_tag_cache` `CASCADE`; `artist_name`; `title`; `rank integer > 0`.
- `mix_candidate_resolution` (`graph`): PK `(artist_key, title_key)`; `normalizer_version integer`; `outcome` en `_CANDIDATE_OUTCOMES = ("resolved","no_match","rejected")`; `track_id` NULL, FK `track` `CASCADE`; `checked_at`; `expires_at` NULL; `CHECK ((outcome = 'resolved') = (track_id IS NOT NULL))`.
- `ytm_background_budget`, una fila: `id = 1` con `CHECK`; `tokens double precision`; `refilled_at`; `breaker_open_until` NULL; `rate_limited_streak integer`.

**Datos:** `UPDATE personalization_readiness SET reason_code = 'initial_generation_pending' WHERE reason_code = 'generation_not_available'`, y se cambia el `CHECK` a una tupla sin ese valor. El `downgrade` deshace ambos.

**GRANT.**
- `api`: `SELECT, DELETE` en `mix`, `mix_generation_state`, `recommendation_set`; `SELECT` en `mix_item`, `recommendation_item`. **Ninguno** sobre caché, memoria ni presupuesto.
- worker: todo lo anterior más escritura; `SELECT, INSERT, UPDATE, DELETE` en las compartidas; lo que necesite la materialización `[a verificar en S1; el corredor de M20 ya materializa]`.

**Por qué no hay cubeta ni tabla de candidatos por usuario:** [A36 1, 3].

## 7. Presupuesto

### 7.1 Last.fm `[SUPOSICIÓN salvo lo citado]`

Todo P4 [A35 6], por el `LastFmPacer` y en turnos de `signal_calls_per_turn` = 5. Nada interactivo, ninguna llamada nueva en la pantalla.

**Listas de deseados** (funciones puras):
- `wanted_artists`: `similar` y `tags` de las 25 semillas; `top_tracks` de las 25 semillas y de los 40 de `discovery_artist_pool`. Sólo lo que falte o venza.
- `wanted_tags`: sólo con `needs_tag_fill`, las de §3.6. Sólo lo que falte o venza.

| Momento | Llamadas | Tiempo a 0,8 req/s |
|---|---|---|
| En frío, cuenta del owner (10 semillas ya hechas) | 15×2 + 25 + 40 = **95** | ~2 min de cupo, repartidos en ~19 turnos |
| Caliente, por día | 65 + 25×2 artistas a 30 d ≈ **4** | Despreciable |
| Relleno, **sólo si se pide** | Como mucho `3 × (grupos + 1)`: **12** con 3 Daily y Discovery; menos, porque las etiquetas se repiten. TTL 7 d. **0** si el material normal basta | ~15 s |
| Una generación | **0** `[DM-36]` | |

`lastfm_calls_per_generation` = 30 queda sin efecto, porque nunca se alcanza: el turno de 5 es más estricto. **Capacidad:** top tracks sube el coste de ~1,5 KB a ~4,3 KB por artista, y la cuota de 20 MB pasa de ~13 000 a **~4 700 artistas** [A36 2]. Basta para una instancia doméstica. **Etiquetas:** ~4,5 KB cada una en los 5 MB de `charts`: ~1 100 etiquetas, y es la primera categoría que se desaloja [A14 §3.1].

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

**Tiempo hasta el primer mix, con la cuenta del owner.** La simplificación **no cambia esta tabla**: casi todo será R3 igualmente, y manda `H`, la parte en banda Alta, que **no está medida**:

| `H` `[A MEDIR]` | Resoluciones para 12 | Primer mix | Para 3 mixes de 25 | Llenos en |
|---|---|---|---|---|
| 100 % | 12 | 2 turnos, ~5 min | 75 | ~35 min |
| 60 % | 20 | 2 turnos, ~5 min | 125 | ~1 h |
| 30 % | 40 | 4 turnos, ~15 min | 250 | ~2 h |

Más el `jitter` inicial, hasta 30 min. Un relleno añade hasta `12/H` resoluciones a ese mix.

**Lo que sí cambia, en la regeneración:**
- **Con la rotación, un Daily pide otras 25 pistas en cada una de sus 2 primeras regeneraciones:** en total, hasta `75/H` resoluciones por Daily en sus 3 primeros días. Con `H` = 60 % y 3 Daily, ~125 al día, cerca de una hora de cupo. Después el ciclo ya está en memoria y baja a casi cero, salvo por señales nuevas.
- **Ya no hay sesgo hacia lo resuelto** [A14 §3.3 regla 1]. Para el owner apenas importa, porque casi nada está resuelto; en un catálogo grande sí se dejan de ahorrar resoluciones. Contienen el gasto sólo el tope de instancia, el del turno y la memoria.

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

**Atribución** `[OWNER D-306.3]`: «Powered by Last.fm» con enlace general, en la cabecera de «Made for you» y en la página de mix. Sin logo y sin guardar URL. **El owner acepta expresamente que se queda corto de la letra de D-65,** que habla de las URL de la API. El hueco de `mix_card.dart:106` queda sin valor: no va en cada tarjeta.

## 10. Comprobación y aislamiento

**`melora personalization show`** añade, sólo recuentos:

```text
mixes:   daily 2 (25, 18)  discovery 25  deep_cuts 25  demand filling  last_outcome budget_exhausted
groups:  2 clear, seeds (13, 5), unassigned 3
similar: candidates 212  above_floor 96
fill:    daily 0  discovery 0  tag_tracks_used 0
resolve: resolved 91  rejected 31  no_match 7
home:    quick_picks 10  because_you_played 3
```

**`melora personalization generate --user <login>`** sólo pone `not_before = now()`. No es refresco de usuario: es el `evaluate` de la generación, para quien administra el servidor y para el paquete de prueba, y respeta presupuesto y disyuntor.

**Registros:** sin nombres de artista, pista, etiqueta ni usuario de Last.fm. **Contadores agregados** por instancia: descartes por banda, agotamientos, disyuntor [A14 §6.3].

**Pruebas de aislamiento:**
1. Dos usuarios con señales distintas: los mixes de A no cambian al alterar los de B.
2. `GET /me/mixes/{id}` de otro: `404` idéntico al inexistente. Lote `mix` de otro: igual.
3. El evento llega sólo a sus conexiones; el resync, a cada conexión con eventos sin datos.
4. Las compartidas no tienen `user_id`; `api` no tiene `GRANT` sobre ellas.
5. Una fila de la memoria no dice quién la provocó; el alta de pista no lleva `user_id` en auditoría `[DM-40]`.
6. Un job ajeno en curso no cambia el orden del mix ni la fila que se ve [A14 §3.3.7]. El selector de mixes no lee `Track.availability`.

**Pruebas de arquitectura:** `personalization/` no importa `acquisition/`, `providers/lastfm_client` ni escribe en `match_resolution`; las rutas nuevas no importan proveedores; `mock_mixes` no vuelve; `publish()` sin mix nunca da `ready`; `track.getSimilar` y `/player/station` no aparecen en `src`.

**Borrado.** **Desvincular y otra cuenta:** en la transacción de `unlink` y `_discard_data_of_previous_account`, `DELETE` de `mix`, `mix_generation_state`, `recommendation_set`; `personalization.invalidated {all}` después. **Gracia de `auth_error`** (`signal_purge.py`): lo mismo a los 7 d. **Eliminar usuario:** `CASCADE`. **Se conservan:** catálogo, memoria, caché y lo descargado. **Reconciliación tras restaurar** [A14]: ejecutable sin worker, sin regenerar.

**S16 (D-64):** cada hora `lastfm_cache_usage`, con `kind = 'loved'`, otras señales + `recommendation_set`; `graph` = similares + etiquetas de artista + `lastfm_artist_top_track` + `mix_candidate_resolution`; y `charts` = `lastfm_tag_cache` + `lastfm_tag_top_track`. 40 MB: desaloja primero `charts`, después `graph` por `last_used_at`, y la memoria por `checked_at` [A14 §3.1]. Sobre cuota o 50 MB: no se persiste nada nuevo de esa categoría y se deja de pedir. Nunca baja `readiness` por sí solo. **`melora lastfm purge-data --yes`:** borra lo anterior, mixes y recomendaciones incluidos, deja `not_linked` para todos, auditado, con recuentos; no toca settings ni credenciales del entorno.

## 11. Configuración

Todo en `platform/config.py`, hipótesis de arranque: `match_floor` 0,25, `daily_mix_max` 6, `daily_group_affinity` 0,25, `daily_group_min_seeds` 2 (D-309), `daily_group_min_share` 0,10, `daily_known_share` 0,6, `discovery_artist_pool` 40, `deep_cuts_rank_from` 11, `deep_cuts_rank_to` 50, `deep_cuts_known_plays` 3, `artist_top_tracks_limit` 50, `tag_top_tracks_limit` 50, `tag_fill_tags` 3, `tag_fill_denylist` `["seen live"]`, `tag_cache_ttl` 7 d, `mix_target_items` 25, `mix_min_items` 12, `max_tracks_per_artist` de §3.2, `mix_new_resolutions_per_run` 10, `mix_turn_interval` 300 s, `regen_fill_max_turns` 6, `mix_retry_after` 24 h, `regeneration_coalesce_window` 6 h, `initial_generation_jitter` 30 min, `ytm_background_resolutions_per_hour` 120, capacidad 20, `ytm_background_min_interval_seconds` 5, `quick_picks_size` 10.

## 12. Piezas

Una por encargo. `server-engineer` implementa con pruebas unitarias; `test-verifier` escribe la integración después. Unitarias = `tests/unit tests/architecture`. Toda mutación se revierte antes de informar, y la prueba se entrega con su rojo pegado. El cliente no pisa el subtree del servidor y puede solaparse; dos del mismo lado no.

| Id | Pieza | Quién | Depende de |
|---|---|---|---|
| **S0** | Guion para el owner (§15), sólo lecturas y sin escribir en base, con `track.getSimilar` | server-engineer + owner | — |
| **S1** | Migración 0047, tuplas, registros, `TRUNCATE`; batería completa | server-engineer | — |
| **S2** | `artist.getTopTracks` y `tag.getTopTracks` en `READ_METHODS`, parsers con *fixture* de S0 | server-engineer | S0 |
| **S3** | Grafo: top tracks en caché, `wanted_artists`, guarda de `autocorrect` `[DM-31]` | server-engineer | S1, S2 |
| **S3i** | Integración de S3 | test-verifier | S3 |
| **S3b** | Etiquetas: `wanted_tags`, bandera `needs_tag_fill`, caché `charts`, en el bucle de señales | server-engineer | S3 |
| **S3bi** | Integración: sin bandera no hay ninguna lectura `tag.*`; con ella, sólo lo que falte | test-verifier | S3b |
| **S4** | Perfil puro: `peso` en semillas, conocidas, interruptor | server-engineer | — |
| **S5** | Agrupación Daily pura, con tabla de casos (uno de 21 artistas) | server-engineer | S4 |
| **S6** | Regla común pura: `match × peso`, suelo, turnos entre artistas, rotación, tope por artista, deduplicación | server-engineer | S4 |
| **S7a** | Selector Daily | server-engineer | S5, S6 |
| **S7b** | Selector Discovery | server-engineer | S6 |
| **S7c** | Selector Deep Cuts y filtro de títulos | server-engineer | S6, S0 |
| **S7d** | Relleno por etiquetas: elegir etiquetas y candidatos; Discovery sin artistas conocidos, hasta 12 | server-engineer | S7a, S7b |
| **S8** | `ytm_background_budget`: reserva, disyuntor, espaciado | server-engineer | S1 |
| **S8i** | Integración: reservas concurrentes nunca exceden | test-verifier | S8 |
| **S9** | Resolver candidatos: memoria, R2, `decide`, entrada de fondo de materialización sin `_ensure_under_cap`, actor de sistema `[DM-40]` | server-engineer | S1, S8 |
| **S9i** | Integración: Alta materializa sin audio; Media no escribe; transitorio sin memoria; **sin `match_resolution` ni job; sin `user_id` en la auditoría del alta** | test-verifier | S9 |
| **S10** | Publicador: primera vez, llenado, regeneración, Daily sobrante, guarda de vínculo | server-engineer | S1 |
| **S10i** | Integración: carrera con `unlink`, cambio atómico, conservar anterior | test-verifier | S10 |
| **S11** | `publish()` con mix, `publish_state`, retirar DM-2/DM-3, emisión de `invalidated` | server-engineer | S10 |
| **S11i** | Integración: pares de §2, `ready` sólo con mix | test-verifier | S11 |
| **S12** | Bucle de turnos: demanda, tandas, orden DM-27, plazos, `jitter`, pedir relleno | server-engineer | S3b, S7a-d, S9, S11 |
| **S12i** | Integración: dos usuarios se alternan; el owner ya `ready` arranca; una cuenta corta pide relleno, publica a 12 y no llama a Last.fm desde el generador | test-verifier | S12 |
| **S13** | Quick picks y Because: selección y guardado | server-engineer | S6, S12 |
| **S14** | Rutas de mixes | server-engineer | S10 |
| **S15** | Ruta de recomendaciones; origen `mix` en «Download all» con comprobación | server-engineer | S13, S14 |
| **S15i** | Integración de S14-S15, aislamiento, D-83 | test-verifier | S15 |
| **S17** | Resync en `on_reconnect` con las formas de DM-24 | server-engineer | S11 |
| **S18** | Borrado: `unlink`, otra cuenta, gracia, usuario | server-engineer | S10 |
| **S18i** | Integración de S18 | test-verifier | S18 |
| **S19** | `show` y `generate` | server-engineer | S12 |
| **S16** | Contabilidad D-64 con `graph` y `charts`, LRU, `purge-data` | server-engineer | S3b, S9 |
| **S16i** | Integración de S16 | test-verifier | S16 |
| **C1** | Repositorio, modelos, parser y proveedores de mixes | flutter-client-engineer | S14 |
| **C2** | Tarjeta de mix con mosaico y Home móvil | flutter-client-engineer | C1 |
| **C3** | Home escritorio | flutter-client-engineer | C1 |
| **C4** | `MixScreen` real, «Updated», **retirar `mock_mixes`** | flutter-client-engineer | C1 |
| **C5** | Quick picks, ambas shells, con audio primero | flutter-client-engineer | S15 |
| **C6** | Because you played, ambas shells | flutter-client-engineer | S15 |
| **C7** | Eventos, relectura al reabrir, atribución de D-306.3 | flutter-client-engineer | C1, S17 |
| **R** | Revisión y auditoría sobre el diff completo, con re-cierre tras arreglos | code-reviewer, security-auditor | todo |
| **O** | Reconstruir `api` y `worker`, paquete de prueba | orquestador | R |

**Orden:** S0 → S1 → S2 → S3 → S3b; S4 → S5 → S6 → S7; S8 → S9; S10 → S11 → S12; S13-S15; S17-S19; S16 al final, **sin recorte posible** (D-304.3). C1 en cuanto esté S14. S1, S4, S5 y S6 pueden ir sin S0, pero **S9 no debe empezar sin los recuentos de S0**. **Si M23b se alarga,** caen primero C6 y su parte de S13: la sección se oculta sin semilla de todas formas, a costa de dejar D-303.3 para después, y sólo con permiso del owner.

## 13. Riesgos

- **Sin fuente de duración (D-309):** `artist.getTopTracks` no la trae, y sin ella no hay banda Alta. **S9 está bloqueado** hasta que el owner decida con la segunda medición de M3 (`mediciones-m23b.md`).
- **`H` sin medir:** es lo que manda sobre el tiempo hasta el primer mix (§7.2). Por eso S0 va primero. Un `H` muy bajo dejaría mixes sin llenar, y [A14] prevé revisar a partir de un 30 % de descartes.
- **Sin mirar lo reciente:** sin `recencia`, un artista muy oído hace años pesa más que uno de este mes. Un Daily puede no sonar a «lo de esta semana». Es efecto directo de `peso`; si A6 lo enseña, el arreglo es cambiar el peso, no volver a los componentes.
- **Un artista dominante:** sin amortiguar, sus similares llenan Discovery antes que los de otras semillas, y un grupo pequeño puede no alcanzar el 10 %. S0 lo enseña por tamaños.
- **Suelo sin calibrar:** a 0,25, una semilla de nicho puede quedarse sin similares; más alto, Discovery encoge y entra el relleno. S0 da los recuentos.
- **Ciclo de 3 listas:** con señales quietas, Daily y Discovery giran entre unas 3 generaciones, y el `discovery_artist_pool` de 40 acota cuántos artistas nuevos ve el owner hasta que escuche otros. Subirlo cuesta 1 llamada por artista.
- **Sin sesgo hacia lo resuelto:** en un catálogo grande no se ahorran resoluciones, y las pistas con audio no suben. Para el owner, efecto casi nulo.
- **Relleno de etiquetas:** es popularidad, no gusto; etiquetas como `seen live` son ruido, y la lista de exclusión es corta `[A MEDIR]`.
- **`track.getSimilar`:** posible degradación en curso, sin causa conocida (investigación §5). Una foto no garantiza nada: por eso el criterio pide repetirla.
- **Alta de pista sin usuario:** si `audit_event` no admite un actor de sistema, S9 necesita una columna o valor nuevo, que irá en 0047 antes de aplicarse `[DM-40]`.
- **Un Home casi todo Download:** aceptado por D-303.2. Si cansa, se reabre P10, no esta spec.
- **Consumo real en YouTube Music:** hasta 720 llamadas/h con un proveedor frágil. Lo acotan el tope, el disyuntor y el espaciado, y `[a verificar en S8]` si compite con lo interactivo.
- **Calidad con una cuenta pequeña:** los grupos y el 60 % son hipótesis, y una cuenta de 21 artistas apenas los pone a prueba. Se calibra después, sin ADR.
- **Materialización que crece:** la pool se llena de filas sin audio de lo que nadie pidió, y algunas se ven en búsqueda `[a verificar en S9]`. A14 lo acepta (D-38, D-41). La revisión debe comprobar que esas filas no desordenan las pantallas del catálogo.
- **Grafo sesgado:** Last.fm favorece lo anglosajón y popular. Melora no lo corrige [A14].
- **Homónimos:** dos artistas con la misma clave comparten filas [A35 3].
- **`chosenByUser`:** inexactitud conocida [DM-49].
- **D-65:** atribución por debajo de su letra, aceptada por el owner en D-306.3. Si Last.fm publica requisitos, se sustituye.
- **Un solo worker:** lo de `improvements.md` §43 sobre turnos solapados vale igual aquí; antes de un segundo worker hay que revisar el orden, el espaciado y las cubetas.
- **`state = ready` en la app instalada:** Home vacía sin tarjeta hasta actualizar (§8.1).

## 14. Aceptación

**Lo que comprueba el owner**, con `api` y `worker` reconstruidos y la app nueva. El orquestador le da los comandos en PowerShell.

| # | Qué hace | Qué debe ver |
|---|---|---|
| A1 | Espera hasta una hora tras arrancar y abre Home | «Made for you» con tarjetas reales: al menos un Daily, y Discovery y Deep Cuts si `show` los da. «Powered by Last.fm» en la cabecera. Sin «Riff Engine» ni «Just Landed». Sin tarjeta de espera. Comparar tarjetas con el prototipo en móvil y escritorio |
| A2 | Mira varias veces en la primera hora | Las tarjetas aparecen o suben de pistas sin reiniciar la app |
| A3 | Abre un Daily | Página de playlist de sólo lectura, «Updated <fecha>», «Powered by Last.fm», sin «Save as playlist». Filas de sus artistas, con Download la mayoría. No se puede editar |
| A4 | Comprueba que **generar no descargó nada** | Pantalla de descargas igual que antes. Nadie pidió audio |
| A5 | Pulsa Download en una fila, y luego «Download all» en otro mix | Se descarga, suena, y sigue visible en estado correcto. Otro usuario no la ve «descargándose» |
| **A6** | **Lo que busca: conocer artistas y canciones nuevos de su estilo.** Abre Discovery y escucha o mira; luego Deep Cuts y Daily | **Discovery:** ningún artista que ya escuche, y del estilo de lo suyo. Anota cuántos de los 25 le encajan: es el dato con el que se calibra. **Deep Cuts:** canciones de sus artistas que no conocía. **Daily:** mayoría conocidas, con alguna nueva, de un mismo estilo. Si Discovery le parece ajeno a su estilo, **eso es un fallo de aceptación**, aunque todo lo demás esté bien |
| A7 | Reproduce desde un mix mientras se regenera, u orquestador lo fuerza | No se corta lo que suena |
| A8 | Mira Quick picks y «Because you played» en las dos shells | 4 filas en móvil, 5 en escritorio, primero las que suenan. La sección de Because nombra un artista que **de verdad** ha escuchado, o no sale |
| A9 | Al día siguiente | Daily con fecha nueva y **otras pistas**, mientras queden. Discovery igual, hasta los 7 días |
| A10 | Apaga `Use my history`, espera a la siguiente generación | Sigue habiendo mixes, de Last.fm |
| A11 | Desvincula | Mixes y secciones fuera, sin reiniciar; «Personalise your Home». Abrir un enlace viejo de mix: «could not be found». Lo descargado sigue en su biblioteca |
| A12 | Revincula | Vuelve la tarjeta de espera, y después los mixes |
| A13 | Con otro usuario, sin Last.fm | Ni mixes ni secciones, y nada del owner |

**Lo que mide el orquestador y le entrega en el paquete:**
- Batería completa en verde: `tests/unit`, `tests/architecture`, integración con `melora_ci`, `flutter test`, `analyze`.
- `show` antes y después de A1 con los recuentos, grupos, suelo, relleno y resoluciones reales, y `H` real.
- **Resultado de `track.getSimilar` contra el criterio de §15.1,** con la decisión pendiente del owner si se cumple.
- **Si se usó relleno:** en qué mixes, y que en Discovery ningún artista sea conocido. Una cuenta sintética corta en `melora_ci` lo ejercita siempre, porque la del owner puede no necesitarlo.
- **Ningún job nuevo tras generar:** recuento antes y después.
- Llamadas reales a YouTube Music por resolución y por hora, frente a 120/h.
- `RateLimited` simulado: se abre el disyuntor, se conservan los mixes, y lo interactivo sigue.
- Aislamiento y borrado de §10 en verde.
- `purge-data` en `melora_ci`.
- Rutas de la pantalla de cada escenario, también Home desde el arranque y el mix desde Home (`humo por pantallas`).
- Revisión y auditoría cerradas sobre el diff que se entrega.

## 15. Medición que debe ejecutar el owner `[A MEDIR]`

Es la pieza S0: un guion en `MeloraServer/tools/`, ejecutable desde PowerShell como los de M22 y M23a, con comando exacto en la entrega. **Sólo lee, no escribe en base.** Una llamada por segundo a Last.fm y una cada 5 s a YouTube Music. Unos 20 min. Sólo recuentos y tamaños; la única excepción son las etiquetas de la fila 6, que salen por pantalla y no se guardan.

| # | Medición | Para qué | Si sale mal |
|---|---|---|---|
| 1 | `artist.getTopTracks` `limit=50`, `autocorrect=1`: forma, en 3 artistas grande, medio y pequeño | Parser y *fixture*; no está en R8 | S2 se adapta |
| 2 | Cuántas filas traen menos de 50, y cuántos títulos de los puestos 11-50 parecen directo, remaster o similar | §3.5 | Se endurece el filtro o se baja a 30 |
| 3 | Resolver contra YouTube Music ~50 pares de sus `top_track` y ~50 de similares que no escucha, **sin materializar**. Sólo recuentos por banda y por salida | **`H`**, en sus dos casos | Con `H` < 30 %, se sube el presupuesto o se reabre el mínimo |
| 4 | Llamadas a YouTube Music por resolución: media y máxima | Coste real de §7.2 | Se baja `ytm_background_resolutions_per_hour` |
| 5 | Con sus señales reales, sólo tamaños: grupos Daily con afinidad 0,15, 0,25 y 0,35; y similares de sus semillas que quedan con suelo 0,10, 0,25 y 0,46 | §3.3 y DM-55 | Se ajustan `daily_group_affinity` y `match_floor` |
| 6 | `tag.getTopTracks` `limit=50`, forma, con las 3 etiquetas que elegiría §3.6 para cada grupo; y por pantalla, los nombres de esas etiquetas | Parser, `tag_fill_denylist` | Se amplía la lista |
| 7 | `track.getSimilar` sobre sus canciones reales (§15.1) | D-307.2 | Sigue fuera |

### 15.1 `track.getSimilar` sobre las canciones del owner `[OWNER D-307.2]`

**Qué se pide.** `limit=20`, sin `autocorrect`, sobre todas las distintas de `top_track` y `loved`: como mucho unas 260 llamadas, ~5 min. R1 usó una lista elegida a mano; ésta es la primera medida con su historial.

**Qué imprime, sólo recuentos**, por separado para `top_track` y `loved`:
- Total, con ≥ 10 filas, con 1-9, vacías con HTTP 200, con error, y media de filas.
- **Edad de las vacías:** Last.fm no da el año en estas listas y no se harán más llamadas para averiguarlo. Se cruza con el año del álbum **si la pista ya está en el catálogo** `[a verificar en S0]`, por tramos antes de 2015, 2015-2019 y 2020 en adelante, y el resto como `desconocida`, que serán casi todas. **No se concluirá nada sobre la edad si `desconocida` pasa del 50 %.**
- **Tipo:** cuántas vacías traen un marcador en el título (directo, remaster, feat.).

**Criterio `[SUPOSICIÓN]` para proponer incorporarlo.** Tienen que cumplirse los tres:
1. Al menos el **70 %** de sus canciones distintas da **≥ 10 filas**.
2. Al menos el **50 %** en cada fuente por separado, para que no lo sostenga sólo una.
3. Repetida a los **7 días o más**, el primer porcentaje no cae más de **10 puntos**. Otros proyectos apuntan a un cambio reciente, quizá en curso (investigación §5), y una sola foto no lo descarta.

**Si se incorporara,** sería con estas condiciones mínimas:
- **Caída a artista** en cada semilla vacía: `artist.getSimilar` + `artist.getTopTracks`, como hoy.
- **TTL corto para vacíos:** 24 h, frente a 30 d con filas. No se fija un vacío.
- **Sólo pistas candidatas de Last.fm,** con el mismo suelo y las mismas exclusiones.

**Cómo se decide.** Cumplir el criterio **no lo incorpora**: el orquestador lleva el dato al owner, y si él lo decide es **una enmienda aparte**, que además ha de corregir [A35 1], con su coste de una lectura por semilla. Este diseño no depende de ello: con el criterio incumplido no cambia nada.

## 16. Preguntas del owner: cerradas

**Sin preguntas abiertas.** Las de este documento las resolvió el owner el 2026-11-02, todas con la opción A (D-306).

| Pregunta | Decisión | Dónde |
|---|---|---|
| P1. Quick picks | Primero las que suenan y, si faltan, con Download hasta 4 o 5 (D-306.1) | §3.8 |
| P2. «Because you played X» | Álbumes de X y similares, del catálogo y sin búsquedas; con menos de 3, no sale (D-306.2) | §3.9 |
| P3. Atribución | «Powered by Last.fm» con enlace general, cabecera y página de mix. **Corto de D-65, aceptado expresamente** (D-306.3) | §9 |
| P4. Discovery | A los 7 días de la anterior, no un día fijo. **Se aparta de Spotify,** que lo hace cada lunes (D-306.4) | §3.4, §3.7 |

Lo que queda a expensas de un dato no es pregunta todavía: `track.getSimilar`, en §15.1.
