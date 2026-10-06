# M12 — «Needs your pick»: elegir cuando Melora duda

Fecha: 2026-10-06
Estado: **implementado; los dos gates cerrados; pendiente del APROBADO del owner**

Decisiones de producto: **D-110** (seis), más D-33, D-34, D-83 y §13.3 del
contrato de matching, que es normativa.

---

## 0. Qué resuelve, en una frase

M11 decide cuál de las grabaciones de YouTube Music es la canción pedida, o
reconoce que duda. M12 es **lo que pasa cuando duda**: enseña los candidatos con
su banda de confianza y por qué no está seguro, y la persona elige.

Es el milestone que vuelve visible todo M11. Hasta ahora el expediente se
escribía y nadie lo veía nunca.

---

## 1. Lo que ya existe, y no se vuelve a hacer

### 1.1 Del servidor (M11)

| Pieza | Qué da |
|---|---|
| `match_resolution` | el objetivo buscado, el estado, quién lo pidió, la etapa que resolvió |
| `match_candidate` | los candidatos con desglose por componente, banda, etapa, degradaciones, y los descartados con su motivo |
| `store.read_state` | el estado de un expediente **de un usuario**; exige `requested_by_user_id` en la firma, no por defecto (hallazgo M11-7, anti-IDOR) |
| `store.is_pending` | una sola respuesta a «¿sigue pendiente?», ya preparada para los estados que M12 añade |
| `store.record_confirmed_match` | afirma que una pista **es** una grabación, separado a propósito de guardar el expediente |
| migración `0012` | `UPDATE` acotado a `state`, `resolved_by_stage`, `updated_at`; sin `DELETE` |
| estados `resolved_manual`, `dismissed`, `expired` | ya admitidos por el `CHECK` de `0011` |

Lo que **no** existe: ninguna ruta, ningún trabajo de fondo, y nada en
producción que llame a `resolve()`.

### 1.2 Del cliente (M0)

`MeloraClient/lib/features/downloads/needs_pick_screen.dart`, 171 líneas, ya
construido como prop:

- `showNeedsPickSheet(...)` — la hoja inferior del prototipo móvil.
- `NeedsPickScreen` — la misma selección como pantalla, por deep link; los dos
  routers ya la enrutan.
- La confianza **ya sale en banda** (`needsPickConfidenceLabel`), con el
  comentario que cita D-33. M0 resolvió el conflicto del porcentaje por su
  cuenta, antes de que se preguntara.
- Colores: verde la Alta, ámbar la Media, rojo claro la Baja -- esta última no
  estaba en el prototipo.

Lo que le falta, todo de D-110: el botón «Ninguna de éstas», el desplegable de
descartadas, y el subtítulo correcto -- hoy pone el álbum donde va el tipo.

Y consume **mocks**: `catalogController.candidatesOf(trackId)` y
`downloadsController.choosePick(...)`.

---

## 2. Lo que M12 entrega

### 2.1 Servidor: tres rutas y un disparador

**El disparador es el problema de verdad.** Hoy nada crea un expediente, así que
antes de poder elegir hay que decidir qué hace que Melora intente identificar
una pista. El prototipo lo dice: **pulsar descargar**. Así que:

| Ruta | Qué hace |
|---|---|
| `POST /api/v1/tracks/{track_id}/resolution` | pide identificar esa pista. Ejecuta `resolve()`, guarda el expediente y devuelve el resultado: resuelto solo, o la lista de candidatos para elegir |
| `GET /api/v1/resolutions/{id}` | el expediente, **solo si es del usuario** |
| `POST /api/v1/resolutions/{id}/choice` | la elección: un `video_id` de los candidatos, o «ninguna de éstas» |

Las tres bajo autenticación y con el aislamiento de D-34. `GET` y `POST
/choice` pasan por `read_state`, que ya exige el usuario en la firma.

### 2.2 Qué significa elegir (D-110 punto 3)

En una transacción:

1. `record_confirmed_match(track_id, video_id, confidence='matched_manual')`.
2. `state = 'resolved_manual'`, `updated_at = now()` -- las dos columnas que
   `0012` dejó escribibles a propósito.
3. Entrada de auditoría. Es una afirmación de identidad sobre la **pool global**
   (D-03), así que deja rastro como cualquier acción que afecta a todos.

**No encola ninguna descarga.** §13.3 punto 5 y D-110 punto 3: resolver
identidad y descargar son dos pasos distintos, y el segundo es M13.

«Ninguna de éstas» escribe `state = 'dismissed'` y **no** toca
`track_recording`: no afirma nada sobre la identidad, que es justo lo que el
usuario está diciendo.

### 2.3 Cliente: cambiar el mock por el servidor, y completar la hoja

1. `candidatesOf` y `choosePick` pasan a hablar con las tres rutas.
2. El subtítulo pasa a `artista — tipo · duración` (D-110 punto 5): el tipo es
   «Official Audio» cuando `video_type` es el audio oficial, y «Video» cuando
   no. Cuando el proveedor no lo dijo, se omite el segmento en vez de inventarlo.
3. Botón **«None of these»**, que llama a `/choice` sin candidato.
4. Desplegable cerrado **«Ver N descartadas»** con el motivo de cada una, y cada
   una elegible (§5.2: una bloqueada por palabra negativa sigue siendo elegible
   a mano).
5. Las degradaciones que M11 ya guarda se enseñan como texto bajo la banda:
   «la duración no coincide con exactitud», «no es el audio oficial, es un
   vídeo». Es lo que de verdad ayuda a elegir, y no cuesta nada porque ya está
   escrito.

### 2.4 Lo que M12 NO entrega

- **Bandeja de pendientes ni contador** (D-110 punto 2). Efímero, como el
  prototipo.
- **Descarga** (M13).
- **Tarea compartida entre usuarios** (D-110 punto 6). Una por solicitante.
- **Corrección administrativa** de una asociación equivocada: §13.3 punto 6, y
  es M24a.
- **Búsqueda manual ni pegar un enlace.** No está en los prototipos y nadie lo
  ha pedido; «ninguna de éstas» es la salida.

---

## 3. Los riesgos que ya se ven

### 3.1 `resolve()` en una petición HTTP

Identificar una pista cuesta entre dos y seis llamadas a YouTube Music, con un
*timeout* de 15 s cada una. Ponerlo dentro de un `POST` hace que la petición
pueda tardar decenas de segundos, y el cliente tiene su propio *timeout*.

M11 ya acotó lo peor -- un pool de hilos propio y un semáforo, para que el
proveedor no se coma los hilos del login (M11-3) -- pero eso protege al
servidor, no a la petición.

Hay que decidirlo en el plan de implementación, no al escribir el código. La
opción honesta para M12 es **que la ruta sea síncrona y lo diga**: el prototipo
abre la hoja al pulsar descargar, y una espera con indicador es fiel a eso.
Mover la resolución a un trabajo de fondo es lo correcto a largo plazo y arrastra
la cola de trabajos, que es M15.

### 3.2 El expediente puede ser viejo

Entre que se guarda y que alguien elige, YouTube Music puede haber cambiado. Un
`video_id` elegido puede ya no existir. La elección tiene que aceptar que el
candidato elegido sea inválido y decirlo, no fallar con un error genérico.

### 3.3 Elegir dos veces

Dos dispositivos con la misma hoja abierta pueden elegir distinto. El `UPDATE`
va condicionado al estado pendiente, así que la segunda elección no cambia nada
y el segundo dispositivo tiene que enterarse -- que es el mismo problema que
D-107 y lo resuelve M19. Mientras tanto: la segunda elección devuelve el estado
real y la hoja se cierra con lo que de verdad pasó.

---

## 4. Orden de trabajo

1. ADR o nota de contrato para las tres rutas (ADR-0011 manda la forma).
2. Servidor: las rutas, con sus pruebas de aislamiento por usuario.
3. Servidor: la elección, transaccional y auditada.
4. Cliente: cambiar el mock por el servidor.
5. Cliente: «ninguna de éstas», el desplegable y el subtítulo.
6. Revisión, auditoría de seguridad, paquete de pruebas del owner.

---

## 5. Lo que hay que mirar con lupa, por lo que ya pasó

- **El aislamiento por usuario**, en cada ruta y con prueba negativa ejecutada.
  `read_state` lo exige en la firma, pero las rutas son nuevas y M11-7 nació
  exactamente de aquí.
- **Los estados nuevos** (`resolved_manual`, `dismissed`) ya están en el `CHECK`
  de `0011`, y **AT-11** lo comprueba. Si se añade cualquier otro, AT-11 falla
  antes que producción -- que es el defecto de `video_search` otra vez (§13 de
  `m11-matching.md`).
- **Los controles positivos.** Una prueba de aislamiento que afirme «da error»
  sin afirmar **cuál** aprueba por el motivo equivocado, como pasó con los cinco
  `CHECK` de `match_candidate`.
- **Ejecutar contra el proveedor real** antes de cerrar. Las dos veces que M11
  tuvo un fallo que las pruebas no veían, el doble era más amable que YouTube
  Music.

---

## 6. Los dos gates (2026-10-06)

| | Veredicto | Hallazgos |
|---|---|---|
| Auditoría de seguridad | APPROVE WITH FINDINGS | 4 |
| Revisión de código | **BLOCK** | 14 |

Los dos coincidieron en el más grave, y era además el que había aparecido
**ejecutando las rutas contra la instancia real** antes de que ninguno de los
dos informes llegara. Las tres vías lo encontraron por separado, que es la
primera vez que pasa en este proyecto.

### 6.1 F1 / CR-1 — una conjetura podía pisar una decisión humana

`record_confirmed_match` hacía `ON CONFLICT (track_id) DO UPDATE` sin condición,
y `request` solo cortaba cuando había un expediente **pendiente**. Como 28 de
cada 30 pistas se resuelven solas, casi nunca hay pendiente: cada nuevo
`POST /resolution` volvía a resolver y sobreescribía la identidad.

Lo peor: un `matched_manual` que una persona había revisado quedaba degradado a
`matched_auto` apuntando a lo que YouTube Music devolviera ese día. Cualquier
usuario deshacía la revisión de otro pulsando descargar otra vez, en la pool
**compartida** (D-03), y **sin dejar rastro**, porque el camino automático no
escribía auditoría.

Cerrado con tres piezas:

- La precedencia `asserted` > `matched_manual` > `matched_auto` la aplica ahora
  **la base**, con la función `confidence_rank` de la migración `0015`. Así no
  depende de que cada llamador se acuerde, que es justo lo que falló.
- `request` consulta `track_recording` antes de buscar: si la pista ya tiene
  identidad, no se vuelve a resolver. Es más seguro **y** ahorra las dos a seis
  llamadas al proveedor.
- La afirmación automática deja entrada de auditoría
  (`matching.identity.asserted`), con el mismo criterio de «no es best effort»
  que `choose` — y solo si la afirmación quedó en pie, porque un rastro de algo
  que la precedencia rechazó es peor que no tener rastro.

### 6.2 CR-2 — el requisito que yo mismo había escrito y luego incumplí

§5.2 lo dice con todas las letras: *«un candidato bloqueado por palabra negativa
sigue siendo elegible a mano»*. D-110 punto 4 lo repite. **El docstring de
cabecera de `needs_pick_screen.dart` lo repite otra vez**, y 230 líneas más
abajo el widget decía lo contrario. Y no era solo la pantalla: el servicio
filtraba los descartados al construir el conjunto aceptado, así que una elección
de una descartada se habría rechazado con un `422` aunque la interfaz la
ofreciera.

Había además un parámetro `selectable` que nunca se usaba con `false`: código
muerto que delataba el camino abandonado a medias.

El razonamiento de aquella versión -- «el filtro duro ya dijo por qué no
encajan» -- es exactamente el que no vale: el desplegable existe **para el caso
en que el filtro se equivocó**.

### 6.3 CR-3 — «no lo dijo» llegaba como «no lo es»

El servidor colapsaba `video_type` (que es `str | None`) en un booleano, así que
«el proveedor no se pronunció» llegaba al cliente como «no es audio oficial», y
la pantalla pintaba «Video» para una grabación de tipo desconocido. El
comentario del cliente prometía omitir el segmento en ese caso y **no podía**,
porque el contrato ya había destruido la diferencia.

Es el patrón de S5 otra vez: la capa de arriba prometiendo lo que la de abajo
había borrado.

### 6.4 CR-4 — la app decía haber identificado una canción que no encontró

El cliente trataba `needs_your_pick == false` como «identificada». Pero
`no_candidates`, `transient_failure` e `insufficient_metadata` también llegan
con ese `false`, así que en los tres la pantalla decía *«Melora identified this
track on its own»*. Para el fallo transitorio, además, escondía que reintentar
sí sirve.

El campo `state` llegaba del servidor, se parseaba, y no se usaba nunca.

### 6.5 CR-5 — decidir sobre una canción mirando otra

El controlador era un provider global que no guardaba a qué pista pertenecía su
contenido. Abrir la hoja para B mientras A resolvía enseñaba los candidatos de
**A**, y un toque en «None of these» allí descartaba la resolución de la otra
canción. El servidor estaba a salvo -- valida pertenencia y candidato --, pero
la persona tomaba una decisión sobre algo que no estaba mirando.

### 6.6 F2 — la ruta más cara del servidor no tenía límite

`POST /resolution` cuesta entre dos y seis llamadas a YouTube Music con 15 s de
espera máxima cada una, y no tenía ningún límite de peticiones. Un usuario
autenticado en bucle encolaba sin tope en el semáforo del proveedor -- cuatro
hilos por proceso --, así que la descarga de cualquier otro usuario esperaba
detrás; podía provocar que YouTube Music limitara la IP de toda la instancia; y
escribía un expediente por intento en una tabla que la aplicación **no puede
purgar** (`0012` le quitó `DELETE` a propósito y la función de purga no existe
todavía).

El límite va por usuario y dentro de la ruta, no en el middleware, porque ése
empareja la ruta exacta y ésta lleva un parámetro en el camino: no era un olvido
de una línea, era un mecanismo que no sirve para esta forma de ruta.

### 6.7 Lo demás

| # | Qué | Estado |
|---|---|---|
| F3 | De una elección manual no quedaba **qué** se eligió: el expediente guarda todos los candidatos y `track_recording` es mutable | Cerrado: `chosen_video_id` en `0015`, escrito en la misma transacción |
| F4 | `aclose()` no se llamaba nunca: no había `lifespan` en toda la capa HTTP, y el comentario afirmaba lo contrario | Cerrado con un `lifespan` de verdad |
| CR-10 | Cualquier violación de integridad se interpretaba como la carrera del índice, así que un fallo real salía como `503 base de datos no disponible` | Cerrado: se discrimina por el nombre de la restricción |
| CR-11 | `_lost_the_race` declaraba `-> ChoiceOutcome` y nunca retornaba | Cerrado: `NoReturn` y renombrada |
| CR-12, CR-13, CR-14 | Huecos de prueba: `_translate` del cliente, `MatchTargetSource`, y dos pruebas que afirmaban «da error» sin decir cuál | Cerrados |

### 6.8 Y tres correcciones a lo que yo había escrito

Las tres son afirmaciones mías que no se sostenían, y las tres las encontró la
revisión leyendo:

- **CR-7.** Escribí que «las cinco canciones que no se resolvían solas eran
  errores míos». La tabla de `m11-matching.md` §14.1 dice que corregir las
  duraciones bajó de 5 a **3**: explicaban dos, no cinco. Y una de las que
  seguían fallando destapó un defecto real del motor. Exageré en la dirección
  que me dejaba mejor, y se imprimía además por consola a quien ejecutara la
  medición.
- **CR-8.** «Ninguna llamada agotó su *timeout*» no se podía rastrear a ningún
  artefacto: el script de medición cuenta salidas, no latencias. Sustituido por
  el único número que sí existe: 2,2 s por la ruta HTTP, de una sola ejecución.
- **CR-9.** El docstring decía que de varios álbumes se toma «la edición
  original». El `ORDER BY` no hace eso: ordena por posición *dentro* de cada
  álbum, así que gana cualquier disco donde la pista sea la primera.

### 6.9 Y van dieciocho

El patrón que más se repite en este proyecto sigue siendo el mismo:
**afirmaciones que el código no sostiene**, y la mayoría escritas por mí. CR-2
es el caso extremo -- el requisito estaba escrito en la cabecera del fichero que
lo incumplía --, y CR-7, CR-8 y CR-9 son tres números o garantías que nadie
podía rastrear.

Lo nuevo de esta tanda es sobre el **método**: la verificación por mutación me
engañó **cuatro veces** en una sesión, cada una por un motivo distinto.

1. El arnés degradaba la base con el código ya mutado, así que la mutación nunca
   llegaba al esquema (§13.4 de `m11-matching.md`).
2. Mi fixture hacía `DELETE` sobre una tabla append-only, así que las pruebas
   erraban por la fixture y parecían detectar nueve mutaciones sin haber probado
   nada.
3. Una mutación cambiaba un `WHERE` por uno siempre cierto, así que el `UPDATE`
   tocaba toda la tabla: lo que rompía era el efecto colateral, no la guarda
   (CR-6).
4. Cinco mutaciones salieron «ciegas» no porque las pruebas lo estuvieran, sino
   porque yo había corregido cinco hallazgos **sin escribir sus pruebas**.

La conclusión operativa: una mutación no detectada tiene al menos cuatro causas
posibles, y solo una de ellas es «la prueba está ciega». Mirar **por qué**
cuesta minutos y haberlo dado por bueno habría costado los cuatro.
