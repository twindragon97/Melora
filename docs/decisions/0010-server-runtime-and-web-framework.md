# ADR-0010: Runtime del servidor, framework web, empaquetado y cadena de adquisición

- Status: **Accepted** (era `Proposed`; pasa a `Accepted` con **D-68**, que confirma la única pregunta de arquitectura que este ADR elevaba. Los residuos del §"Qué queda abierto" que siguen vivos son de implementación y operación, no de arquitectura)
- Date: 2026-09-12
- **Revisión 2026-10-15 (decisión del owner: yt-dlp siempre a la última estable):** §4.2 se invierte. La imagen deja de ser la versión por defecto y pasa a ser el **respaldo**; un **actualizador automático** del worker instala la última estable de yt-dlp desde PyPI al arrancar y una vez al día, con prueba de humo `--simulate`, conmutación atómica de `current`, retención de dos versiones y vuelta a la activa si algo falla. Se acepta perder la verificación por hash de lo descargado. Interruptor `MELORA_YTDLP_AUTO_UPDATE`, encendido por defecto. §4.3 punto 3 cierra su [VERIFICAR] (EJS es el paquete local `yt-dlp-ejs`, fijado con hash en la imagen junto a Deno). §3.2 añade el volumen `toolchain`. La UI de administración y la reversión con un clic quedan para M24b.
- **Revisión 2026-09-16 (D-88 a D-94):** se añaden las **fases de arranque tras una restauración**, con validación del journal y su checkpoint, revocación total de sesiones, reconciliación, purgas idempotentes sin worker y validación de invariantes antes de abrir el socket.
- **Revisión 2026-09-12 (decisiones del owner):** incorpora **D-68**, por la que el owner **confirma FastAPI** como framework web, junto con **Python 3.12+**, **Uvicorn** y **PostgreSQL 16+**. En consecuencia, §1.3 deja de estar redactado como recomendación pendiente de confirmar y pasa a **decisión tomada**; el punto 1 del §"Qué queda abierto" se marca resuelto conservando el rastro; y §1.4 se refuerza con el detalle práctico del confinamiento de FastAPI en `interfaces/http/` (qué puede importar el framework, qué no puede importar el dominio y cómo se verifica), más un §1.5 nuevo con la prueba de arquitectura correspondiente.
- **Revisión 2026-09-15 (D-86, última pasada del Architecture Gate):** integra la **reconciliación de restauración** de ADR-0004 §8 en el arranque. §3.3 se reescribe: `api` separa una **fase de preparación** (migraciones → compuerta de restauración y reconciliación por digest → bootstrap del Owner) del lanzamiento de Uvicorn, y **no abre el socket** hasta que la compuerta está abierta; `worker` evalúa la compuerta en solo lectura y **no reclama jobs ni ejecuta el scheduler** mientras esté cerrada. Se definen la señalización de reconciliación pendiente, el comportamiento del healthcheck, el fallo cerrado a mitad, y la exclusión entre réplicas **sin clave nueva de advisory lock**. Ajusta §2.3 (compuerta y `k_tombstone`), §3.1 (healthcheck) y §3.2 (volumen `instance` y llavero fuera de los volúmenes). No toca la pila decidida por D-68.
- Cierra: el hueco que ADR-0003 §58 dejó **sin ADR asignado** (framework web, servidor ASGI, empaquetado, imagen y política de actualización de yt-dlp/ytmusicapi) y **DT-Q10** (política de actualización de la cadena de adquisición y aceptación o rechazo del solver EJS remoto).
- Decisiones vinculantes que lo condicionan: **D-54** (runtime **Python 3.12+** aprobado para API y workers; **el framework web no está decidido y no se da FastAPI por bueno por el hecho de que Downtify lo use** — esta reserva se conserva como registro del método exigido: *comparar, no heredar*; el resultado de esa comparación es §1.2–§1.3 y ahora está confirmado por D-68), **D-68** (**el owner confirma FastAPI, Python 3.12+, Uvicorn y PostgreSQL 16+**), **D-55** (**PostgreSQL obligatorio en v1**; SQLite fuera; no se degrada la arquitectura para conservarlo: API separada del worker, jobs persistentes, concurrencia correcta, `SKIP LOCKED`, integridad transaccional e indexación para matching), **D-01** (código propio; nada de GPL copiado ni enlazado sin evaluación), **D-02** (la adquisición desde YouTube Music es función central y obligatoria), **D-05/D-24** (autorización por capacidades comprobada en el servidor en cada petición), **D-06** (bootstrap del Owner desde `.env`, después manda la BD; `.env` nunca versionado), **D-23/D-25** (handshake público mínimo con rate limiting; autenticación siempre), **D-29** (secretos de instancia cifrados, nunca en logs), **D-33** (matching), **D-36** (concurrencia y límites como configuración de servidor), **D-40** (el proveedor de Spotify puede romperse y debe fallar de forma visible), **D-48** (TLS obligatorio fuera de red local; jamás desactivar la validación de certificados), **D-86** (tras restaurar, API y worker no sirven antes de terminar la reconciliación de tombstones).
- Depende de: ADR-0003 (topología `api` + `worker` + módulos), ADR-0004 (PostgreSQL, layout de `/data`, migraciones, roles de base de datos §7.1, backups y reconciliación de restauración §8), ADR-0005 (modelo de jobs), ADR-0006 (Argon2id, tickets, rate limiting, clave maestra y `k_tombstone` §10, tombstones y seudonimización §13), ADR-0008 (carril de transcodificación, servicio de bytes con `Range`).
- Evidencia externa usada: `docs/specifications/integrations/youtube-music.md` §4.2 y §6 (PO Tokens, `remote_components: ['ejs:github']`, ritmo de roturas), `downtify-map.md` §2 y §7.

---

## Context

ADR-0003 fijó la topología (un monolito modular `melora-api` más `melora-worker`) y el runtime Python, pero dejó escrito, con todas las letras, que **el framework web, el empaquetado y la política de actualización de yt-dlp quedaban sin ADR asignado**. D-54 y D-62 cierran esa laguna: el runtime es Python 3.12+ y este ADR es el lugar donde se elige lo demás.

D-54 añade una instrucción explícita que condiciona el método: **el framework debe compararse, no heredarse**. Que Downtify use FastAPI es un dato sobre Downtify, no un argumento sobre Melora, y `downtify-map.md` §7 documenta que su forma de usarlo —cola en memoria dentro del proceso del API, sin cancelación, sin persistencia— es precisamente lo que ADR-0003 rechazó. Si FastAPI resulta ser la elección correcta, tendrá que serlo por sus propias razones.

D-55 elimina la última ambigüedad de infraestructura: PostgreSQL es obligatorio y **no se acepta degradar la arquitectura** para mantener viva la opción SQLite. Eso convierte a `docker compose` con tres servicios en la unidad de despliegue real, y hace que el coste de operación para el autohospedado sea un criterio de diseño, no una nota al pie.

Y queda el problema que `youtube-music.md` §6 califica de "problema de despliegue de primer orden": **yt-dlp y ytmusicapi se rompen a menudo**, y *"fijar versiones en una imagen inmutable y no poder actualizarlas rápido **es** el modo de fallo probable"*. Con D-02 haciendo de la descarga una función obligatoria, una cadena de adquisición rota es una aplicación rota.

**Añadido en la revisión de 2026-09-12.** El owner ha revisado la comparación del §1.2 y **ha confirmado FastAPI (D-68)**, junto con Python 3.12+, Uvicorn y PostgreSQL 16+. La pila del servidor deja de estar sujeta a confirmación. Lo que sigue vivo es el **compromiso de confinamiento** que hizo defendible la elección: FastAPI se aceptó en parte porque su eventual sustitución sería una tarea acotada, y esa propiedad solo se conserva si el framework no se filtra fuera de la capa HTTP. Por eso esta revisión desarrolla §1.4 y añade §1.5.

**Añadido en la revisión de 2026-09-15.** D-86 exige que, tras restaurar un backup, **ni la API ni el worker sirvan** hasta reaplicar los borrados de usuario posteriores al backup. ADR-0004 §8 define qué es esa reconciliación y cómo se detecta; este ADR define **dónde encaja en el arranque de cada proceso**, qué ve un healthcheck mientras tanto y qué pasa si falla.

---

## 1. Framework web: comparación

### 1.1 Qué tiene que soportar de verdad

Los criterios no son genéricos: salen de los ADR ya aprobados.

| # | Requisito | Origen |
|---|---|---|
| C1 | Respuestas de fichero con `Range`, `206`, `ETag`, `HEAD` y control fino de cabeceras | ADR-0008 §5.2 |
| C2 | Canal en tiempo real por usuario (WebSocket o SSE) | ADR-0003 módulo 12, ADR-0009 |
| C3 | Validación estricta de entrada en la frontera de confianza, con errores estables | `.claude/rules/security.md`, ADR-0011 |
| C4 | Comprobación de capacidad **declarativa y obligatoria por ruta**, imposible de olvidar | D-05, ADR-0006 §1 |
| C5 | Rendimiento suficiente para decenas de usuarios, con el cuello real en Postgres, ffmpeg y red | ADR-0003 |
| C6 | Madurez y continuidad: Melora es software autohospedado que alguien mantendrá durante años | contexto del producto |
| C7 | Peso y superficie de la dependencia (tamaño de imagen, transitivas, CVE) | D-55, self-hosting |
| C8 | Ergonomía de pruebas: cliente de pruebas ASGI y aislamiento por módulo | `.claude/rules/testing.md` |
| C9 | Encaje con un monolito modular de 13 módulos sin acoplar el dominio al framework | ADR-0003 §2 y §4 |
| C10 | Licencia compatible | D-01 |

### 1.2 Las tres opciones

**FastAPI** (sobre Starlette + Pydantic v2, MIT/BSD)

- C1: hereda de Starlette respuestas de fichero con soporte de rangos; en cualquier caso Melora implementa su propio manejador (§1.4). Suficiente.
- C2: WebSocket de primera clase. SSE requiere una dependencia adicional o un generador propio: trivial pero no incluido.
- C3: Pydantic v2 con núcleo en Rust; validación declarativa, OpenAPI generado.
- C4: se hace con dependencias (`Depends`). Funciona, pero es una **convención**: nada impide escribir una ruta y olvidar la dependencia de capacidad. Requiere una prueba de arquitectura que lo verifique.
- C5: sobrado para el perfil objetivo.
- C6: **el más maduro y con más comunidad del ecosistema ASGI con diferencia.** Enorme volumen de documentación, patrones probados y respuestas públicas. Para un proyecto autohospedado con mantenimiento a largo plazo y apoyo intensivo de asistentes de IA, esto reduce defectos de forma medible.
- C7: arrastra Starlette y `pydantic-core` compilado. No es ligero, pero es un conjunto acotado y muy auditado.
- C8: `TestClient` sobre httpx, ASGI en proceso, sin sockets. Excelente.
- C9: neutral. Se comporta bien si se confina a la capa HTTP.

**Litestar** (independiente, no usa Starlette; MIT)

- C1: tiene su propia respuesta de fichero con rangos. Equivalente.
- C2: WebSocket **y SSE integrados**, más una abstracción de canales publicación/suscripción. El mejor de los tres aquí.
- C3: serialización con msgspec, y admite además Pydantic o attrs. Rápido y estricto.
- C4: **`guards` por capa (aplicación → router → controlador → handler)**. Esto es objetivamente el mejor encaje con D-05 y con las reglas de objetivo de ADR-0006 §2: la comprobación se declara en la capa y **no se puede olvidar en una ruta hija**. Es la ventaja técnica más real de Litestar para Melora.
- C5: en microbenchmarks de serialización suele ir por delante; **irrelevante en la práctica**, porque el coste dominante de Melora es la base de datos, ffmpeg y la red.
- C6: proyecto serio y activo, pero **comunidad y material público mucho menores**, y con un historial de cambios de nombre (Starlite → Litestar) y ruptura entre mayores. En un proyecto a largo plazo mantenido por poca gente, eso es riesgo real.
- C7: núcleo moderado, más subpaquetes propios. Comparable a FastAPI.
- C8: cliente de pruebas propio, correcto.
- C9: su arquitectura por capas y su inyección de dependencias explícita encajan muy bien con 13 módulos.

**Starlette a secas** (BSD)

- C1, C2: primitivas suficientes y muy directas.
- C3, C4: **no aporta nada**. Habría que construir validación, generación de contrato, taxonomía de errores e inyección de dependencias a mano.
- C6, C7: máxima madurez y mínimo peso. Es la base de FastAPI, así que su riesgo de continuidad es el menor de los tres.
- C9: total libertad.
- **Problema decisivo:** ADR-0011 exige un contrato de API versionado y estable. Construir eso sobre Starlette significa reimplementar la mitad de un framework y mantenerlo. Se paga complejidad propia para ahorrar una dependencia que no es el problema.

### 1.3 Decisión: FastAPI — **confirmada por el owner (D-68)**

**FastAPI es el framework web de Melora.** No es una recomendación ni una propuesta pendiente de validar: **D-68 (2026-09-12) la confirma**, junto con el resto de la pila del servidor. Redactado como decisión firme:

| Pieza | Decisión (D-68) | Estado |
|---|---|---|
| Framework web | **FastAPI** (Starlette + Pydantic v2) | **Decidido** |
| Runtime | **Python 3.12+** (3.12 fijado en la imagen, §3.5) | **Decidido** (ya lo era por D-54; D-68 lo reafirma) |
| Servidor ASGI | **Uvicorn** (§2.1) | **Decidido** |
| Base de datos | **PostgreSQL 16+** (§3.5, ADR-0004) | **Decidido** (ya lo era por D-55; D-68 lo reafirma) |

Cambiar cualquiera de estas cuatro piezas requiere **un ADR nuevo que supersede a este y una decisión del owner que revoque D-68**, no una preferencia de implementación.

La elección se justificó —y se sigue justificando— sin apoyarse en Downtify:

1. **Litestar gana en un criterio (C4, guards por capa) y empata en casi todos los demás.** Es una ventaja real pero **acotada y sustituible**: la misma garantía se obtiene con una dependencia de router obligatoria más una prueba de arquitectura que recorra las rutas registradas y falle la build si alguna carece de declaración de capacidad. Melora ya necesita pruebas de arquitectura para las fronteras 1–11 de ADR-0003, así que el mecanismo existe de todos modos. **Esa prueba deja de ser una promesa y pasa a ser un entregable obligatorio: §1.5, AT-4.**
2. **FastAPI gana en C6, que es el criterio de mayor peso para este producto concreto.** Melora es software autohospedado, con un solo responsable, pensado para vivir años y actualizarse con dependencias hostiles (§4). Cuando algo se rompa a las dos de la mañana, la diferencia entre un ecosistema enorme y uno mediano se nota. Este proyecto se construye además con asistencia intensiva de modelos de lenguaje, cuyo conocimiento de FastAPI es sustancialmente más profundo y más verificado: es un factor de tasa de defectos, no una moda.
3. **C5 no desempata.** El cuello de botella está en Postgres, ffmpeg y la red (ADR-0003 lo asume explícitamente). Elegir por microbenchmarks de serialización sería optimizar lo que no duele.
4. **Starlette a secas queda descartado** por C3 y C4: ahorra una dependencia a cambio de mantener código propio de infraestructura, lo que contradice `.claude/rules/architecture.md` ("preferir la arquitectura más simple", donde "simple" significa menos cosas que mantener, no menos dependencias).
5. **Nota explícita sobre Downtify (D-54):** que Downtify use FastAPI no ha entrado en la valoración. De hecho, su manera de usarlo —trabajo largo y cola en memoria dentro del proceso del API, `downtify-map.md` §7— es un antipatrón que ADR-0003 ya rechazó, y ningún patrón suyo se importa.
6. **Sobre Litestar, para que quede rastro:** la alternativa no se descarta por ser peor, sino por ser peor *para este proyecto en C6*. D-68 cierra la comparación; si el escenario del *revisit trigger* se materializa (rutas sin comprobación de capacidad llegando a producción pese a AT-4), la vuelta a esta discusión es legítima y §1.4–§1.5 la abaratan deliberadamente.

### 1.4 Confinamiento: qué significa exactamente que "FastAPI vive en `interfaces/http/`"

Como la ventaja de Litestar es real, la decisión se toma de forma que revertirla sea barato. Estas cuatro reglas eran ya parte de la decisión y **D-68 las mantiene como condición de la confirmación**, no como buenas intenciones:

1. **El framework vive solo en `interfaces/http/`.** Los 13 módulos de ADR-0003 exponen **API de Python plana**: funciones y tipos del dominio, sin `Depends`, sin modelos de petición, sin objetos del framework. La capa HTTP traduce.
2. **Nada del dominio importa `fastapi`, `starlette` ni `pydantic` como contrato de dominio.** Verificado con la misma prueba de arquitectura que impide al dominio importar `integrations/*` (frontera 1 de ADR-0003).
3. **Melora implementa su propio manejador de `Range`** para audio y artwork (ADR-0008 §5.2), porque debe validar el ticket, elegir T0/T1/T2 y fijar `Cache-Control: private`. Por tanto C1 **no** ata el proyecto al framework.
4. **Toda ruta declara su capacidad requerida**; una prueba recorre el registro de rutas y falla si alguna no lo hace o no está en la lista cerrada de endpoints públicos de ADR-0006 §11.

#### 1.4.1 La regla, en términos de importaciones

| Capa | Qué **puede** importar | Qué **no puede** importar |
|---|---|---|
| `interfaces/http/` (routers, dependencias, esquemas de petición/respuesta, manejadores de error, middleware) | `fastapi`, `starlette`, `pydantic`, `uvicorn` (solo el arranque); y las **API planas** de los módulos de dominio | Nada del dominio se le prohíbe; es la capa que traduce. Lo que sí se le prohíbe es **contener reglas de negocio**: si una función de aquí decide algo que no sea de transporte, está en el sitio equivocado |
| Módulos de dominio (los 13 de ADR-0003) | Tipos propios, `dataclasses`/`enum`, la capa de datos, utilidades estándar | **`fastapi`, `starlette`, `pydantic`, `uvicorn`, y cualquier objeto de petición/respuesta HTTP.** Tampoco `Request`, `Response`, `HTTPException`, `Depends`, `BackgroundTasks`, `UploadFile` ni `status` |
| Capa de datos / persistencia | SQLAlchemy, asyncpg | Igual que el dominio: nada del framework web |
| `melora-worker` | Lo suyo y el dominio | **Nada del framework web en absoluto.** El worker no sirve HTTP (§2.3); si aparece un `import fastapi` en su árbol, es un error de diseño |

#### 1.4.2 Qué se traduce y dónde

| Concepto | Dentro del dominio | En `interfaces/http/` |
|---|---|---|
| Entrada | Tipos propios, ya validados y normalizados | Modelo Pydantic que valida en la frontera de confianza y **construye** el tipo de dominio |
| Salida | Tipos propios | Modelo Pydantic de respuesta, versionado según ADR-0011 |
| Error | **Excepciones de dominio** con significado (`NotFound`, `Conflict`, `CapabilityDenied`, `UpstreamChanged`…) | Un **mapeo único y central** de excepción de dominio a código HTTP y a cuerpo de error estable. El dominio **nunca** lanza `HTTPException` |
| Autorización | El dominio recibe el **sujeto y sus capacidades** ya resueltos, como datos | `Depends` resuelve sesión, usuario y capacidades, y **declara** la capacidad requerida por ruta |
| Trabajo largo | Se encola como job (ADR-0005) | Solo encola y responde; **nunca** `BackgroundTasks` para trabajo real (es el antipatrón de Downtify, §Context) |
| Streaming de bytes | Media decide T0/T1/T2 y devuelve un plan de lectura | El manejador propio de `Range` emite `206`/`416`/`ETag` (ADR-0008 §5.2) |

**Consecuencia práctica y comprobable:** debe ser posible ejercitar cualquier caso de uso de Melora **sin levantar la aplicación HTTP**, llamando a la API plana del módulo desde una prueba. Si un caso de uso no se puede probar sin `TestClient`, el confinamiento está roto en ese punto. Esta es la formulación operativa del confinamiento y la que hace que "cambiar de framework sería reescribir la capa HTTP, no el producto" sea verdad y no un eslogan.

La fase de preparación de §3.3 cumple la misma regla: migraciones, reconciliación de restauración y bootstrap del Owner son **API plana** de los módulos, invocada por el punto de entrada `melora api` **antes** de construir la aplicación FastAPI; ninguna de ellas depende del framework.

### 1.5 Cómo se verifica el confinamiento (pruebas de arquitectura)

Las reglas del §1.4 no valen nada si no se comprueban en la integración continua. Se añaden a la batería de pruebas de arquitectura que ADR-0003 ya exige para las fronteras 1–11:

| # | Prueba | Falla si |
|---|---|---|
| **AT-1** | Análisis estático del grafo de importaciones de los módulos de dominio y de la capa de datos | Aparece `fastapi`, `starlette`, `pydantic` o `uvicorn` en cualquier módulo fuera de `interfaces/http/` |
| **AT-2** | Análisis del árbol del worker | Aparece cualquier importación del framework web |
| **AT-3** | Búsqueda de `HTTPException` y de tipos de petición/respuesta del framework | Se lanzan o se construyen fuera de `interfaces/http/` |
| **AT-4** | Recorrido del **registro de rutas** de la aplicación en arranque | Alguna ruta no declara capacidad requerida y no está en la **lista cerrada** de endpoints públicos de ADR-0006 §11. Es la prueba que sustituye a los `guards` por capa de Litestar (§1.3, punto 1) y **su debilitamiento anula la garantía de D-05** |
| **AT-5** | Prueba de uso de al menos un caso de uso representativo por módulo **sin cliente HTTP** | El caso de uso no se puede ejercitar sin `TestClient`, señal de que hay lógica en la capa HTTP |

AT-4 es la más importante de las cinco: es la única compensación del único criterio en el que Litestar era objetivamente mejor. **No puede marcarse como `skip` ni relajarse sin una decisión explícita del owner**, y su deterioro es literalmente el primer *revisit trigger* de este ADR.

**Consecuencia:** cambiar de framework sería reescribir la capa HTTP, no el producto. Si Litestar demuestra ventaja decisiva, el cambio es una tarea acotada —y requeriría revocar D-68 con un ADR que supersede a este.

---

## 2. Servidor ASGI y modelo de concurrencia

### 2.1 Servidor

**Uvicorn**, confirmado por D-68. Alternativas consideradas: Hypercorn (aporta HTTP/2 y HTTP/3; Melora no los necesita y su rendimiento en HTTP/1.1 es inferior) y Granian (Rust, prometedor, pero considerablemente menos maduro; no es donde conviene gastar el presupuesto de riesgo de un proyecto que ya depende de yt-dlp).

Configuración:

- `--workers` gestionado por el propio Uvicorn; por defecto `min(4, núcleos)`, mínimo 2, configurable. Los procesos no comparten estado en memoria salvo cachés reconstruibles (ADR-0006 §5), así que escalar es seguro.
- `uvloop` + `httptools` en Linux.
- Keep-alive y timeouts **calibrados para respuestas largas**: el servicio de audio de ADR-0008 mantiene conexiones abiertas durante minutos. Un timeout de escritura agresivo cortaría la reproducción.
- **Sin gunicorn.** Un supervisor menos que explicar y que actualizar.
- **El proceso escucha siempre en HTTP dentro del contenedor**; el TLS de D-48 lo termina el proxy inverso o el despliegue (§3.4). El servidor **detecta el esquema efectivo** únicamente a partir de cabeceras de un proxy **declarado en configuración** (misma regla que ADR-0006 §11 aplica a `X-Forwarded-For`), nunca confiando a ciegas.
- **Confinamiento (§1.4):** la única parte del código que conoce Uvicorn es el punto de entrada `melora api`. Ningún módulo lo importa.
- **Uvicorn no se lanza hasta que termina la fase de preparación** (§3.3.1). Ningún proceso de Uvicorn ejecuta migraciones ni reconciliación.

### 2.2 Reglas de concurrencia (obligatorias)

Python asíncrono falla siempre por el mismo sitio: alguien bloquea el bucle de eventos. Estas reglas son verificables y no negociables:

| Regla | Motivo |
|---|---|
| **R1.** Todo I/O de la ruta HTTP es asíncrono | Un solo bloqueo congela a todos los clientes del proceso |
| **R2.** **Argon2id se ejecuta en un pool de hilos acotado por semáforo** | 64 MiB y ~200–500 ms por verificación (ADR-0006 §4). En el bucle sería una denegación de servicio trivial desde el endpoint de login |
| **R3.** **`ytmusicapi` es síncrono**: se invoca siempre en un pool de hilos acotado, con **timeout duro** y cortacircuitos por proveedor | ADR-0002 aísla el proveedor; una llamada colgada no puede consumir todos los hilos ni bloquear la búsqueda |
| **R4.** **`yt-dlp` no se importa jamás en el proceso `api`**, y en el worker se ejecuta como **subproceso**, nunca en proceso | Aislamiento de caídas, fugas de memoria y cuelgues; permite actualizarlo sin reiniciar el worker (§4) y ejecutarlo con menos privilegios |
| **R5.** **ffmpeg siempre como subproceso**, con `-threads 1`, prioridad rebajada y timeout | ADR-0008 §6.3, y evita cualquier enlace con binarios GPL (D-01) |
| **R6.** El hashing de ficheros y cualquier lectura grande van a pool de hilos | Ficheros de decenas de MB |
| **R7.** Las respuestas de bytes se emiten por trozos, sin cargar el fichero en memoria | ADR-0008 §5.2 |
| **R8.** El pool de conexiones a Postgres se dimensiona por proceso; `procesos × tamaño_pool` debe caber en `max_connections` | Fallo clásico al subir `--workers` |

### 2.3 Convivencia de `api` y `worker`

Misma base de código, mismo repositorio, **entrypoints distintos** (`melora api` / `melora worker`), tal como fija ADR-0003.

| Aspecto | Decisión |
|---|---|
| Comunicación | **Solo a través de PostgreSQL** (D-55): cola con `FOR UPDATE SKIP LOCKED`, lease con heartbeat, y `LISTEN/NOTIFY` para avisos de baja latencia. **Sin broker, sin Redis, sin HTTP entre ellos** |
| Despertar al worker | `LISTEN/NOTIFY` al encolar, con *polling* de respaldo con backoff por si se pierde una notificación. La corrección nunca depende de `NOTIFY` |
| Carriles de concurrencia | `download` y `transcode` separados, con prioridad para `transcode` (ADR-0008 §5.4) y tope global por núcleos. Límites = configuración de servidor (D-36) |
| Scheduler | Componente **dentro** del worker, con *advisory lock* de exclusión (ADR-0003 §55; clave 3 del registro `docs/specifications/advisory-lock-keys.md`). No es un tercer servicio. **No ejecuta nada mientras la compuerta de restauración esté cerrada** (§3.3.2) |
| Privilegios de base de datos | **Roles distintos** (`melora_owner`, `melora_app`, `melora_worker`; ADR-0004 §7.1). El worker **no necesita acceso a las tablas privadas** (frontera 7 de ADR-0003); la restricción se aplica con permisos de PostgreSQL, no solo por disciplina de código. Es defensa en profundidad ante un yt-dlp comprometido |
| Secretos | El worker recibe **solo** la subclave que necesita para las credenciales de proveedor (`k_instance_secrets`, ADR-0006 §10). **No** recibe `k_user_secrets`, `k_media` ni **`k_tombstone`**: el worker nunca reconcilia, solo comprueba la compuerta, y para eso no necesita ninguna clave |
| Migraciones | Las aplica **solo `api`**, en su fase de preparación, bajo *advisory lock* (ADR-0004 §7; clave 1 del mismo registro). El worker **comprueba** la versión de esquema al arrancar y **se niega a arrancar** si no coincide |
| **Reconciliación de restauración (D-86)** | La ejecuta **solo `api`**, en su fase de preparación, tras las migraciones y antes del bootstrap del Owner (§3.3). **`api` no abre el socket y `worker` no reclama jobs ni ejecuta el scheduler** hasta que la compuerta está abierta (ADR-0004 §8.3) |
| Escalado | Más contenedores `worker`; `api` escala por `--workers` o por réplicas |
| Apagado | Apagado ordenado: `api` deja de aceptar y drena respuestas en curso; el worker termina o devuelve a la cola el job activo y libera el lease |
| Framework web | **Solo en `api`.** El worker no importa FastAPI ni Uvicorn (§1.4.1, verificado por AT-2) |

---

## 3. Empaquetado y distribución

### 3.1 Dos imágenes desde un Dockerfile

Un solo Dockerfile multi-etapa produce **dos artefactos**:

| Imagen | Contiene | No contiene |
|---|---|---|
| `melora-api` | Python 3.12, dependencias de la aplicación, el binario de Melora | **ffmpeg, yt-dlp, runtime de JavaScript** |
| `melora-worker` | Todo lo anterior **más** ffmpeg, la cadena de adquisición aislada (§4) y el runtime de JS que yt-dlp pueda necesitar | — |

**Por qué dos y no una sola imagen compartida:** el proceso expuesto a la red no debe contener un intérprete de JavaScript, un descargador que ejecuta código de terceros ni un ffmpeg invocable. Es reducción de superficie de ataque con coste de construcción casi nulo, y encaja con el aislamiento que ya exige ADR-0003. El precio es publicar dos etiquetas en lugar de una.

Reglas de imagen:

- Base slim oficial de Python 3.12 y **construcción multi-etapa**: las herramientas de compilación no llegan a la imagen final.
- **Ejecución como usuario no root**, con `/data` como único punto escribible.
- Sistema de ficheros raíz de solo lectura donde sea viable; `/data/tmp` es el único scratch del worker.
- **Multi-arquitectura `amd64` y `arm64`** (NAS y SBC son objetivo real). `armv7`/32 bits **no soportado**.
- Sin secretos en capas ni en argumentos de construcción (`.claude/rules/security.md`).
- `HEALTHCHECK` sobre el endpoint de liveness de ADR-0006 §11 para `api`; para el worker, comprobación de heartbeat. **Durante la fase de preparación y la reconciliación de restauración, ambos informan "no disponible"** (§3.3.4).
- Etiquetas: versión exacta inmutable, más `stable`. **No se publica `latest` como etiqueta recomendada**: invita a actualizaciones no intencionadas.

### 3.2 `docker-compose` de referencia (tres servicios, D-55)

```
services:
  postgres   # postgres:16-alpine, volumen propio, healthcheck pg_isready
  api        # melora-api,    depends_on: postgres (service_healthy), publica un puerto
  worker     # melora-worker, depends_on: postgres (service_healthy) y api (migraciones aplicadas y compuerta abierta)

volumes:
  pgdata           -> datos de PostgreSQL
  media            -> /data/media     (audio + artwork; ADR-0004 §3)
  cache            -> /data/cache     (transcodificaciones y derivados; desechable, fuera del backup)
  instance         -> /data/instance  (Security Reconciliation Journal y marcador de restauración; ADR-0004 §8.2; nunca destino de una restauración)
  toolchain        -> /data/toolchain (entornos de yt-dlp instalados por el actualizador, §4.2; solo worker; InstanceState sin backup)
  # /data/tmp puede ser efímero

# llavero (MELORA_SECRET_KEY_FILE): fichero del anfitrión montado en api y worker,
# FUERA de pgdata, media, cache e instance (ADR-0004 §6.1)
```

- `api` y `worker` montan `media` y `cache`; `api` monta `media` en **solo lectura** y además el volumen `artwork` en `/data/artwork` en lectura y escritura (D-253; la enmienda de F9 de abajo queda sustituida), y el worker monta `media` en lectura y escritura. La publicación de assets es del worker (ADR-0004 §3).
  - *Enmienda 2026-10-26 (M27 F9):* la excepción del artwork se implementa con un segundo montaje del mismo volumen `media` con `volume.subpath: artwork` sobre `/data/media/artwork` (lectura y escritura); el audio sigue en solo lectura. Docker exige que el subpath exista, así que un servicio `media-init` (misma imagen, `mkdir -p`) corre antes que `api`.
  - *Enmienda 2026-10-27 (D-253, sustituye a la de F9):* las carátulas tienen su propio volumen con nombre `artwork`, montado en `/data/artwork` (lectura y escritura) en `api`; `media` sigue en solo lectura y `media-init` desaparece. Un volumen anidado bajo `/data/media:ro` falla en Docker Engine 29.8.0 (`make mountpoint "/data/media/artwork": mkdirat ...: read-only file system`), por lo que el volumen va fuera de `/data/media`. El worker no lo monta.
- **`instance`** se monta en **lectura y escritura en `api`** (anexa al diario y borra el marcador tras reconciliar) y en **solo lectura en `worker`** (solo evalúa la compuerta). No entra en el volcado; su diario se **exporta** junto a cada backup y el volumen **nunca** se sobrescribe al restaurar (ADR-0004 §8.2). Debe ser un sistema de ficheros local con bloqueo POSIX (ADR-0004 §3).
- **`toolchain`** (añadido en la revisión de 2026-10-15) se monta **solo en `worker`**, en lectura y escritura; `api` no lo monta, porque no lleva yt-dlp (§3.1). Es estado reconstruible: no entra en el backup y su pérdida solo significa que el worker vuelve a la versión de la imagen hasta la siguiente pasada del actualizador (§4.2). Montado en el compose del repositorio desde el 2026-10-15 (`b642af9`).
- La clave maestra se entrega por **fichero montado** (`MELORA_SECRET_KEY_FILE`, ADR-0006 §10), no por variable de entorno, para no exponerla en `docker inspect`. **El llavero no vive en ningún volumen de datos** y ninguna restauración lo sustituye, porque sin él la reconciliación de restauración falla cerrada (ADR-0004 §6.1, ADR-0006 §13.4).
- Las credenciales de `melora_owner` (ADR-0004 §7.1) solo se entregan a `api`, también por fichero montado; `worker` recibe solo las de `melora_worker`.
- El `.env` **nunca** se versiona; el repositorio lleva `.env.example` sin credenciales (D-06).
- **Sin `network_mode: host`** y sin exponer PostgreSQL fuera de la red del compose.
- Ajustes de arranque de PostgreSQL documentados para máquinas pequeñas (`shared_buffers`, `work_mem`, `max_connections` coherente con R8).
- `restart: unless-stopped` en `api` y `worker`: un fallo de la fase de preparación termina el contenedor y el reinicio **vuelve a intentarlo desde el principio**, lo que es seguro porque la reconciliación es idempotente (§3.3.5).

### 3.3 Arranque, migraciones y reconciliación de restauración

**Revisado el 2026-09-15 (D-86).** La versión anterior era: "`api` arranca → toma *advisory lock* → aplica migraciones → libera → inicia el bootstrap del Owner de ADR-0006 §7 (también bajo lock) → empieza a servir" y "`worker` arranca → comprueba versión de esquema → si no coincide, **falla ruidosamente**". Ambas reglas se conservan dentro de la secuencia nueva.

#### 3.3.1 Secuencia de `api`

`melora api` tiene dos partes: una **fase de preparación** en un único proceso, **sin Uvicorn y sin socket**, y después el servidor HTTP.

**Fase de preparación** (API plana de los módulos, §1.4.2):
1. Conectar como `melora_owner`, tomar la **clave 1**, aplicar migraciones, liberar la clave y **descartar las credenciales** de `melora_owner` (ADR-0004 §7, §7.1). Las migraciones van primero porque un volcado antiguo trae un esquema antiguo y la reconciliación necesita el esquema actual.
2. Conectar como `melora_app` y **evaluar la compuerta de restauración** (señales S1–S5 de ADR-0004 §8.3; resumen en §3.3.3).
3. **Si hay reconciliación pendiente**, reclamarla y ejecutarla **por digest** (ADR-0004 §8.4, pasos 0–8) **con el rol `melora_owner`, no con `melora_app`** (enmienda de ADR-0004 §8.4, M25 P4: de otro modo habría que dar a la aplicación `EXECUTE` permanente sobre tres funciones `SECURITY DEFINER` y `UPDATE` sobre la reclamación, y con ese `UPDATE` podría ponerse en `running` y saltarse la guarda). La **evaluación** del paso 2 sí sigue siendo con `melora_app`, porque en servicio la hace él. O esperar sin servir mientras otra réplica la tenga reclamada con un lease vigente. **S4 (diario perdido o ajeno) y S5 (falta la versión de `k_tombstone`) terminan la preparación con fallo cerrado** y un código de salida propio de cada caso.
4. **Espejo del diario**, también en arranques limpios: anexar los tombstones con `journaled_at` nulo (ADR-0004 §8.2).
5. **Bootstrap del Owner** bajo la **clave 2** (ADR-0006 §7). Va después de la reconciliación porque esta puede purgar a quien era Owner en el volcado (ADR-0004, "Qué queda abierto" 11).

**Servidor HTTP:**
6. Solo con la compuerta abierta, el punto de entrada lanza Uvicorn. Cada proceso de Uvicorn comprueba en su `lifespan` que la compuerta sigue abierta y **termina** si no lo está. *Implementado en M25 P4 (`_require_open_restore_gate` en `interfaces/http/app.py`, misma evaluación que la preparación). Con el despliegue monoproceso actual **no es el arreglo del peligro multiproceso** de abajo: es defensa en profundidad para la ventana entre que la preparación termina y el puerto se abre, y para el día que se añada `workers=`. Un `lifespan` que falla deja `server.started` en falso y `api_entrypoint.run` sale con `STARTUP_FAILURE` (R13-M1).*
7. Servir.

**Por qué una fase de preparación separada y no el `lifespan`:** con `--workers`, Uvicorn abre el socket en el proceso supervisor antes de que los procesos hijos ejecuten `lifespan` **[VERIFICAR con la versión fijada: resuelto el 2026-11-21 por el orquestador, y lo que se verificó es que NO APLICA HOY, no que Uvicorn se comporte distinto: el despliegue es de un solo proceso, `uvicorn.Config` en `api_entrypoint.py` no lleva `workers=`. El comportamiento de Uvicorn con `--workers` sigue sin medirse.]**. El kernel aceptaría conexiones que nadie atiende, y además N procesos repetirían migraciones y reconciliación. Con la preparación fuera, **el puerto no existe** hasta que es seguro servir: no hay API parcial, ninguna ruta que exceptuar de AT-4 y ningún endpoint público nuevo.

**Defensa mientras se sirve:** los procesos `api` en servicio escuchan con `LISTEN` los cambios de `restore_reconciliation`. Si su estado deja de ser `idle` (otra réplica detectó una restauración al arrancar), **dejan de aceptar peticiones y terminan**. Restaurar con procesos en marcha no está soportado; esta regla solo garantiza que, si ocurre, el sistema falle cerrado.

> **IMPLEMENTADO (M25 P4, 2026-11-22).** Hasta entonces esta línea describía algo que no existía. Cómo quedó:
>
> - La migración **0085** instala un disparador `AFTER UPDATE OF state` sobre `restore_reconciliation` que emite
>   `pg_notify('restore_reconciliation_state', NEW.state)`. **La carga útil es sólo el estado**, sin ningún dato
>   personal.
> - `realtime/restore_state_watch.py` escucha ese canal en una conexión dedicada. Un `idle` no hace nada;
>   **cualquier otro valor pide la parada, incluido uno desconocido** (fallo cerrado). Si la conexión se cae,
>   reintenta con espera creciente de 1 a 30 s.
> - La parada es **ordenada y no una excepción**: una excepción en una tarea de fondo no detiene a Uvicorn, así que
>   el vigilante activa un `asyncio.Event` que el servidor espera, y éste pone `should_exit = True` y cierra
>   también los *streams* SSE (sin eso agotarían el margen de cierre). `api` sale con el **código 4**, distinto del
>   0 y del 3 de `STARTUP_FAILURE`, de modo que el contenedor reinicia y **el arranque vuelve a pasar por la
>   compuerta**, que es la garantía real.
> - Interruptor propio `MELORA_RESTORE_WATCH_ENABLED`, activado por omisión, **y deliberadamente separado del de
>   tiempo real**: las pruebas apagan el de tiempo real para no dejar conexiones `LISTEN` vivas, así que colgar
>   esta defensa de esa capa la habría dejado apagada en toda la batería y nunca ejercitada.
>
> **Límite conocido:** las notificaciones emitidas mientras la conexión está caída **no se recuperan**, porque el
> vigilante no vuelve a leer el estado al reconectar. No se considera un hueco porque la corrección **nunca**
> depende de `NOTIFY`: la garantía es la comprobación de la compuerta en el arranque, y ésta es defensa en
> profundidad.

#### 3.3.2 Secuencia de `worker`

1. Comprobar la versión de esquema; si no coincide, **fallar ruidosamente** con un mensaje claro y no operar nunca contra un esquema desconocido (regla anterior, sin cambios).
2. **Evaluar la compuerta en solo lectura:** marcador S1 y `J_max` del diario, desde el montaje de solo lectura de `/data/instance`; y `security_journal_state.journal_generation` y `restore_reconciliation.state`, desde la base de datos con `melora_worker` (el `SELECT` sobre las dos lo concede la 0084). **El worker nunca reconcilia** y no tiene `k_tombstone` (§2.3).
3. **Con la compuerta cerrada:** no reclama jobs, **no ejecuta el scheduler** (purgas por retención, outbox de scrobbles, readiness, reconciliación de medios), no escribe en `/data/media` y no llama a proveedores. Mantiene el heartbeat con estado `gated` y reevalúa con backoff (de 5 a 30 s; decidido por el owner-orquestador el 2026-11-21: con la compuerta cerrada `api` tampoco sirve, así que el usuario no ve un worker lento sino nada, y conviene reaccionar pronto a la apertura).
4. **Con la compuerta abierta:** funcionamiento normal. Como defensa en profundidad, la consulta de reclamación de jobs exige `restore_reconciliation.state = 'idle'` (ADR-0004 §5). Una restauración que llegue a producirse con el worker en marcha lo deja sin trabajo que reclamar en lugar de trabajar sobre datos a medio reconciliar.

   > **Corrección medida (M25 P4, 2026-11-22).** Este punto decía además «y la transacción de exclusión del
   > scheduler», y **eso era falso por dos lados**:
   >
   > 1. La compuerta en la reclamación **no estaba implementada**: la función instalada `melora_claim_jobs` no
   >    mencionaba `restore_reconciliation`. La añade la migración **0086**, dentro de la propia función, después de
   >    tomar la clave 4 y **antes** de leer o bloquear `acquisition_scheduler`: si no hay ninguna fila en `idle`
   >    devuelve la centinela y no escribe nada, y si la fila **no existe** cierra la compuerta (fallo cerrado).
   > 2. **No existe ninguna «transacción de exclusión del scheduler»** aparte de ésa. No hay clave de aviso de
   >    clase 3 ni ningún runner que haga de planificador; la única exclusión real es la clave 4 **dentro** de
   >    `melora_claim_jobs`. Así que la frase nombraba dos mecanismos donde hay uno.
   >
   > **Lo que queda sin cubrir, dicho sin maquillar:** los demás runners del worker —purgas por retención, outbox
   > de scrobbles, readiness, reconciliación de medios, MusicBrainz, el actualizador de yt-dlp— **no consultan
   > `restore_reconciliation` en absoluto**. Para ellos la única defensa es la compuerta del **arranque** (punto 2).
   > Una restauración iniciada con el worker ya en marcha los dejaría operando sobre datos a medio reconciliar
   > hasta el siguiente arranque. Se acepta porque este mismo ADR dice que restaurar con procesos en marcha **no
   > está soportado**, y porque añadir la comprobación a seis runners es una pieza propia; queda anotado en
   > `docs/improvements.md` en vez de fingir que está hecho.

#### 3.3.3 Cómo se sabe que hay reconciliación pendiente

Resumen de ADR-0004 §8.3, que es la definición canónica:

| Señal | Comprobación | Resultado |
|---|---|---|
| S1 | Existe `/data/instance/restore-pending` (lo escribe `melora restore` o el operador como primer paso del procedimiento) | Pendiente |
| S2 | `security_journal_state.journal_generation` de la BD `<` generación máxima del diario | Pendiente |
| S3 | `restore_reconciliation.state` ∈ {`pending`, `running`, `failed`} | Pendiente |
| S4 | Diario ausente, ilegible, de otra instancia o corrupto, con la BD indicando que ya existía | **Fallo cerrado** |
| S5 | Con reconciliación pendiente, falta en el llavero alguna `digest_key_version` de los tombstones | **Fallo cerrado** |

La compuerta está abierta solo si no se da ninguna. `api` evalúa las cinco; `worker` evalúa S1, S2 y S3, porque S4 y S5 ya impiden que `api` abra la compuerta.

> **Alcance exacto de S5, medido el 2026-11-21.** S5 compara el llavero contra las `digest_key_version` de las filas
> de **`user_tombstone` de la base de datos**, no contra las que aparecen en **las líneas del diario**. O sea que una
> línea de tipo `role_changed`, `owner_transferred`, `account_disabled` o `permissions_changed` cuya versión de clave
> no esté en el llavero **pasa la compuerta**: su digest no se calculó sobre un tombstone, así que S5 no lo ve.
>
> Eso **no** es un hueco abierto, pero la defensa está en otro sitio y conviene que esté dicho: la cubre el **paso 4b
> de ADR-0004 §8.4**, que falla cerrado si la versión de clave de una entrada no está en el llavero. Tiene que fallar
> ahí y no omitir la entrada, porque sin la clave «el sujeto ya no existe» y «no se puede evaluar» son
> indistinguibles, y tratarlos igual devolvería activo a un usuario desactivado después de la copia.
>
> No se amplía S5 para cubrirlo: exigiría leer y parsear el diario entero en cada evaluación de la compuerta —que
> corre en servicio y en cada arranque del worker— para una comprobación que el 4b ya hace con el diario ya leído.

#### 3.3.4 Healthcheck y disponibilidad durante la reconciliación

- **`api`:** mientras dura la preparación **no hay socket**, así que el `HEALTHCHECK` sobre el endpoint de liveness falla. El contenedor aparece como `starting` durante `start_period` y después como `unhealthy`. **No se añade ningún endpoint público** (la lista cerrada de ADR-0006 §11 queda intacta) ni se sirve una API parcial.
- **Semántica honesta de la sonda:** en v1 el endpoint de liveness solo existe cuando se sirve, así que para Docker actúa como sonda de **disponibilidad**. La información de "vivo pero reconciliando" no se expone por red: queda en los logs y en `restore_reconciliation` (paso, heartbeat del lease, recuentos, código de error sin datos personales), pensado para consultarse con una orden `melora restore status` de solo lectura. **Nota del 2026-12-04:** esa orden **no existe** en v1 (la CLI de `restore` sólo acepta el directorio de la copia y `--yes`); el estado se consulta en los logs de `api` y en la tabla `restore_reconciliation`. Las formas `docker compose run --rm api melora restore status` y `docker compose --profile restore run --rm restore status` no la ejecutan: la primera añade los argumentos al `ENTRYPOINT` de `api` y la segunda toma `status` como directorio de copia.
- **`worker`:** el `HEALTHCHECK` exige heartbeat reciente **y** estado distinto de `gated`, de modo que el worker aparece `unhealthy` mientras espera. **El proceso no termina**: espera.
- **Compose:** `start_period` generoso en `api` **[SUPOSICIÓN: calibrar con restauraciones reales]**. No se recomienda ningún mecanismo que reinicie contenedores `unhealthy` (tipo *autoheal*); si se usa, el reinicio es seguro, porque la reconciliación se retoma desde el principio, pero alarga la indisponibilidad. Si `api` sigue `unhealthy` al vencer `start_period`, `docker compose up` puede dar por fallida la dependencia de `worker`: volver a ejecutarlo más tarde es seguro, y el propio worker se protege con la compuerta.
- **Clientes:** ven el servidor inaccesible (conexión rechazada o `502` del proxy), igual que durante cualquier arranque. Un modo de mantenimiento con `503` y `Retry-After` exigiría cambiar ADR-0006 §11 y ADR-0011; **no entra en v1**.

#### 3.3.5 Qué pasa si falla a mitad

- **Fallo cerrado, sin servir:** la preparación persiste `restore_reconciliation.state = failed` con el paso y un código de error, **termina con código distinto de cero y nunca lanza Uvicorn**. La compuerta sigue cerrada y el worker sigue en `gated`.
- **Reintento seguro:** `restart: unless-stopped` reinicia el contenedor y la reconciliación vuelve a empezar desde el paso 0. Todos los pasos son idempotentes (ADR-0004 §8.4) y la fase A, si llegó a confirmarse, ya dejó revocadas las sesiones de las identidades resucitadas.
- **Réplica muerta a mitad:** el lease de `restore_reconciliation` caduca (60 s [PROPUESTA]) y otra réplica, o el reinicio, la retoma. La ficha de exclusión impide que un reclamante caducado siga escribiendo.
- **Fallos no transitorios** (S4, S5, residuos en la verificación del paso 7): el bucle de reinicios no los arregla, pero es inofensivo. El código de salida y el mensaje remiten a la acción del operador (ADR-0004 §8.7).
- **Sin atajos:** no existe ninguna opción de configuración ni variable de entorno para saltarse la reconciliación ni para abrir la compuerta por tiempo. Las únicas salidas excepcionales son las órdenes explícitas y peligrosas de ADR-0004 §8.6 y §8.7, que exigen `api` y `worker` parados y quedan auditadas.

#### 3.3.6 Exclusión entre réplicas y bloqueos: sin clave nueva de advisory lock

- **No se registra ninguna clave nueva.** La reconciliación abarca muchas transacciones y lee un fichero, lo que choca con las reglas 2 y 3 del registro `docs/specifications/advisory-lock-keys.md` (bloqueo siempre transaccional y nunca sostenido durante E/S). La exclusión se hace con la **reclamación de una fila única con lease y ficha de exclusión** (ADR-0004 §8.4, paso 0), el mismo patrón que los leases de jobs.
- **Orden de adquisición** dentro de cada transacción de purga: primero el bloqueo de fila de `restore_reconciliation` (la ficha) y después, en orden ascendente, los advisory locks que tome la rutina de borrado de D-24 (regla 5 del registro). Con el worker detenido por la compuerta, las claves 4 y 5 solo pueden competir entre réplicas de `api` en preparación.
- Las claves 1 (migraciones) y 2 (bootstrap) no cambian. La reconciliación se ejecuta **entre** la liberación de la 1 y la toma de la 2, sin sostener ninguna de las dos.

#### 3.3.7 Migraciones

Las migraciones son **hacia delante** y revisables en diff (ADR-0004 §7). Prohibido el patrón de Downtify de `ALTER TABLE` dentro de `try/except`.

### 3.4 TLS y proxy inverso

D-48 exige HTTPS fuera de red local. Melora **no implementa TLS en el proceso de aplicación**: se documenta un perfil opcional de compose con un proxy inverso con certificado automático, y se documenta el caso "solo red local por HTTP", en el que el cliente avisa de que la conexión no está cifrada (D-48). **Ninguna opción, en ningún punto, desactiva la validación de certificados**, tampoco en las llamadas salientes a proveedores.

### 3.5 Gestión de dependencias y versiones

| Decisión | Detalle |
|---|---|
| Manifiesto | `pyproject.toml` (PEP 621) |
| Resolutor y lockfile | **`uv`**, con `uv.lock` **completo y con hashes**. Construcciones reproducibles y muy rápidas, lo que importa porque la cadena de adquisición se reconstruye a menudo (§4). Alternativa documentada si `uv` decepciona: `pip-tools`. Poetry se descarta por su peor encaje con instalaciones en imagen |
| Fijado | **Todo fijado**, aplicación y transitivas. Nada de rangos abiertos en producción |
| Python | **3.12** fijado en la imagen (**D-54 y D-68**: 3.12+). Subir a 3.13 solo cuando todas las dependencias con extensiones nativas tengan ruedas estables para las arquitecturas soportadas |
| PostgreSQL | **16+** (ADR-0004, confirmado por **D-68**) |
| Actualizaciones | Automatizadas por *pull request* con ejecución de la batería de pruebas; **nunca aplicadas en runtime**, salvo la excepción acotada de §4 |
| Licencias | Comprobación automática en la integración continua: se rechaza cualquier dependencia **GPL enlazada** (D-01). ffmpeg y yt-dlp se usan como **procesos externos**, no como bibliotecas |

**Línea base de dependencias** (formaliza lo que ADR-0004 y ADR-0006 daban por supuesto):

| Pieza | Elección | Licencia | Motivo |
|---|---|---|---|
| Framework HTTP | FastAPI (+ Starlette, Pydantic v2) | MIT / BSD | §1.3, **confirmado por D-68** |
| Servidor ASGI | Uvicorn | BSD | §2.1, **confirmado por D-68** |
| Driver de PostgreSQL | asyncpg | Apache-2.0 | Asíncrono y rápido; soporta `LISTEN/NOTIFY` |
| Acceso a datos | SQLAlchemy 2.0 (Core/ORM asíncrono) | MIT | **SQL crudo permitido y esperado** en las rutas calientes: claim con `SKIP LOCKED`, búsqueda con `pg_trgm`, índices parciales |
| Migraciones | Alembic | MIT | Requisito de ADR-0004 §7; es la herramienta madura del ecosistema |
| Hash de contraseñas | enlace con libargon2 | Apache-2.0 / CC0 | ADR-0006 §4 exige implementación nativa |
| Metadatos YouTube Music | ytmusicapi | MIT | Compatible con D-01 |
| Descarga | yt-dlp | Unlicense | Compatible con D-01; **como subproceso** (§4) |
| Audio | ffmpeg | **como binario externo** | D-01: sin enlace, sin obra derivada |
| Tagging de ficheros | **ninguno** | — | mutagen es GPL-2.0+; ADR-0003 §58 ya descartó necesitarlo: el catálogo vive en la base de datos |

---

## 4. Política de actualización de la cadena de adquisición (cierra DT-Q10)

### 4.1 El problema, dicho sin rodeos

`youtube-music.md` §6 lo documenta: toda la integración se apoya en APIs internas sin garantías, yt-dlp publica versiones muy a menudo **porque el origen se rompe**, y *"fijar versiones en una imagen inmutable y no poder actualizarlas rápido **es** el modo de fallo probable"*. Las dos posturas puras son malas:

- **Solo versiones fijas en imagen:** reproducible y auditable, pero cuando YouTube cambia algo un martes, el usuario autohospedado se queda sin descargas hasta que alguien publique una imagen nueva. Con D-02 haciendo obligatoria la descarga, eso es una avería de producto.
- **Actualización automática en runtime:** siempre al día, pero convierte cada arranque en una instalación no reproducible desde la red, y regala al proyecto un vector de cadena de suministro dentro del proceso que ya ejecuta código de terceros.

### 4.2 Decisión: la imagen fijada es el respaldo; la última estable se instala sola cada día

**Revisado el 2026-10-15 (decisión del owner).** La versión anterior se titulaba *"fijado por defecto, con una vía de actualización rápida, controlada y auditada"*: la imagen era la versión por defecto, la actualización la iniciaba un administrador con una versión concreta verificada por hash, y la instalación automática existía pero apagada de fábrica. El owner la invierte con estas palabras: *«asegúrate que el paquete que usas para las descargas de youtube esté siempre en la última versión... no le definas una versión ya que lo van actualizando para arreglar errores que da youtube»*, y elige entre opciones: **el worker instala la última estable de yt-dlp desde PyPI al arrancar y una vez al día; si falla la instalación o la prueba de humo, sigue con la versión de la imagen.** Lo hace sabiendo lo que cuesta: **se pierde la verificación por hash** de lo que se descarga y **se confía en PyPI a través de TLS**. De las dos posturas de §4.1 se elige, por tanto, la segunda, acotada por las reglas de abajo; la primera queda como red de seguridad.

Se distingue, y esta distinción es el núcleo de la política:

| Componente | Cómo se ejecuta | Cómo se actualiza |
|---|---|---|
| **yt-dlp** | **Subproceso** en un entorno virtual **propio y aislado**, separado del entorno de la aplicación (R4) | **Se actualiza solo** a la última estable de PyPI, al arrancar el worker y cada día (punto 3); la versión de la imagen es el respaldo |
| **ytmusicapi** | **Importado en proceso** | **Solo con la imagen.** Cambiarlo exige reinicio; va en `uv.lock` y se actualiza reconstruyendo. Su ritmo de rotura es mucho menor |

Mecanismo para yt-dlp:

1. **La imagen incluye una versión fijada y verificada por hash** (`MeloraServer/toolchain/ytdlp-requirements.txt`, con `--require-hashes`; no va en `uv.lock`, que es del entorno de la aplicación), junto con `yt-dlp-ejs` y el runtime Deno, también fijados con hash (§4.3). **Ya no es la versión por defecto, sino el respaldo**: es la que corre si no hay un `current` válido, si el actualizador está apagado (punto 6) o si ninguna versión descargada ha pasado la prueba de humo. Con ella el sistema sigue funcionando sin ninguna salida a PyPI.
2. `/data/toolchain/ytdlp/<versión>/` aloja los entornos descargados y `current` es un enlace simbólico al activo. `_resolve_binary_path` (`MeloraServer/src/melora/providers/youtube_music_audio.py`) lee `current/bin/yt-dlp` **en cada adquisición**, y si no existe usa `/opt/toolchain/ytdlp/bin/yt-dlp` de la imagen. Implementado el 2026-10-15 (`af0a9f0`…`a437ba5`): además, `current` sólo se usa si `valid_current_dir` lo acepta (hijo directo de la raíz, nombre de versión, `.ready` y `bin/yt-dlp` dentro); si no, la imagen.
3. **Actualizador automático.** Es una **tarea del scheduler del worker** (§2.3, clave 3 de advisory lock): su primera pasada ocurre al arrancar y después cada 24 horas. Ser tarea del scheduler le da gratis dos propiedades: **un solo instalador** aunque haya varias réplicas de worker compartiendo el volumen, y **ninguna instalación con la compuerta de restauración cerrada** (§3.3.2). Que la primera pasada sea del scheduler y no un paso de §3.3.2 evita que un PyPI lento retrase el arranque del worker. Cada pasada:

   a. **Consulta la última estable** en PyPI (API JSON del proyecto `yt-dlp`), **siempre con validación TLS** (D-48), sin `--trusted-host` ni índices alternativos, y con un timeout explícito. Si no es **estrictamente más nueva** que la activa (`current`, o la imagen si no hay `current`), termina sin hacer nada. Si la imagen es más nueva que `current` —porque se reconstruyó con un pin más reciente—, retira `current` y gana la imagen.

   b. **Qué instala.** Un entorno virtual nuevo, creado con el Python de la imagen, directamente en `/data/toolchain/ytdlp/<versión>/`: un venv queda anclado a su ruta (los guiones de `bin/` llevan el intérprete con ruta absoluta), así que no se puede construir en un directorio temporal y renombrarlo después. En su lugar, **un directorio sin el marcador `.ready` se considera incompleto** y se borra en la siguiente pasada. Dentro van **`yt-dlp==<versión>` y `yt-dlp-ejs`, nada más**: con `--no-deps` (nada entra sin decidirlo; si faltara algo, la prueba de humo lo detecta), con `--only-binary :all:` (instalar no ejecuta código de construcción de nadie) y **sin extras**. El extra `default` de yt-dlp arrastraría brotli, certifi, mutagen —GPL, §3.5—, requests, urllib3 y websockets: más superficie instalada sin hash para nada que Melora use. **`yt-dlp-ejs` no va a la última, sino a la versión compatible**: la que declare en sus metadatos (`Requires-Dist`) la versión de yt-dlp recién instalada, porque los dos se publican acoplados y la última de EJS puede ir por delante de la de yt-dlp. **Resuelto el 2026-10-15:** yt-dlp la declara dentro del extra `default` (`yt-dlp-ejs==0.8.0` en la 2026.8.19); el actualizador la lee de `requires_dist` en la API JSON de PyPI sin instalar el extra. Si no apareciera, se instala la última de `yt-dlp-ejs` y la puerta es la prueba de humo. **Deno no lo toca el actualizador**: sigue fijado en la imagen. Si una yt-dlp nueva exigiera un Deno más reciente, la prueba de humo falla y la instancia sigue con la activa hasta que se publique una imagen nueva (punto 7).

   c. **Prueba de humo: `--simulate`, no descarga.** Se ejecuta el binario nuevo con `--simulate --no-playlist -f bestaudio` y un `--print` del formato elegido (identificador, códec de audio y si trae URL) contra un **vídeo público conocido** ("Qué queda abierto" 3), con timeout explícito y **sin PO Token ni cookies**: la prueba no toca secretos de instancia. Pasa si: el código de salida es 0; `--version` coincide con la versión instalada; el formato elegido es solo audio y trae una URL `https://`; y no aparece ningún aviso de fallo al resolver el reto n/sig ni de runtime de JavaScript ausente **[PROPUESTA: los textos de esos avisos son de yt-dlp y pueden cambiar entre versiones; se fijan en la prueba del actualizador y se revisan]**. La URL resultante se comprueba y se descarta: está firmada y lleva la IP del servidor, así que **nunca va al log**.

      **Por qué en lugar de la descarga real** que pedía la versión anterior de este punto: para construir las URL de los formatos, yt-dlp ya tiene que resolver el reto n/sig, es decir, **ejercita el runtime de JavaScript y EJS**, que es justo lo que una versión nueva rompe o arregla. Y lo hace sin bajar bytes, sin ffmpeg y sin una petición diaria de medios desde la misma IP, que es lo que con el tiempo acaba en `403` o en bloqueos. Lo que se pierde: no se comprueban duración, códec ni bitrate de un fichero real, ni los fallos que solo aparecen al pedir los bytes. Se acepta porque el primer job real que falle sigue elevando `UpstreamChanged` (punto 5), y porque cada adquisición ya informa del códec que eligió de verdad.

   d. **Conmutación.** Solo si la prueba pasa: se escribe `.ready`, se crea un enlace temporal que apunta a `<versión>` y se **renombra sobre `current`** (`os.replace`, atómico en el mismo sistema de ficheros). Un job en curso ya resolvió la ruta del binario al lanzar su subproceso y su entorno no se borra mientras pueda estar en uso (punto e), así que **ningún job cambia de versión a mitad**: el siguiente job toma la nueva.

   e. **Retención: dos entornos descargados**, el activo y el anterior, más la versión de la imagen, que siempre está. El que queda por detrás del anterior se borra en la **siguiente** conmutación con éxito, nunca en la misma, de modo que todo entorno borrado lleva al menos una cadencia completa (24 h, o un reinicio del worker, que corta sus jobs) sin ser `current`: más que el timeout de cualquier job. El anterior es lo que hará posible revertir con un clic en M24b.

   f. **Respaldo cuando algo falla.** Si PyPI no responde, la instalación falla o la prueba de humo falla, se borra el directorio nuevo, **`current` no se toca** y la instancia **sigue con la versión activa**: la de la imagen en un volumen vacío o recién restaurado, o el `current` anterior, que ya pasó su propia prueba de humo. **Confirmado por el owner el 2026-10-15 (D-160):** sigue la versión activa, no la de la imagen; un fallo pasajero de PyPI no hace retroceder a una versión más antigua. No hay reintento en bucle: el siguiente intento es la siguiente pasada.

   g. **Registro.** Cada pasada deja una línea de log con versión de partida, versión candidata, resultado y causa, sin URLs ni secretos. Cada pasada que **instala algo o falla** deja además un evento de **auditoría** (ADR-0006 §13) con **actor sistema** (sin usuario), versión de partida, versión candidata y resultado: `switched`, `pypi_unreachable`, `install_failed` o `smoke_failed`. "Sin novedades" va solo al log, para no llenar la auditoría con una fila diaria. **Resuelto el 2026-10-15:** `audit_event` admite `actor_kind = 'system'` y el rol del worker tiene `INSERT` (migración `0007`); la acción es `toolchain.ytdlp.update`, con resultados `switched`, `retired`, `retired_yanked`, `pypi_unreachable`, `install_failed` y `smoke_failed`. Probado con Postgres real (`tests/integration/test_ytdlp_updater_hook.py`).

4. **Ya no hay comprobación de novedades "solo informativa" ni instalación automática apagada de fábrica**: las dos se sustituyen por el actualizador del punto 3, encendido por defecto. La actualización **iniciada por un administrador** —con versión concreta elegida a mano, permiso `server.maintenance.run` y reautenticación reciente de ADR-0006 §8— no desaparece: pasa a M24b como un segundo disparador de **la misma tubería** del punto 3 (instalación, prueba de humo, conmutación, auditoría con el administrador como actor).
5. **Señal proactiva:** los fallos `UpstreamChanged` de ADR-0005 ya elevan una alarma de salud de proveedor. Esa alarma **sugiere la actualización de la cadena** en Administración (M24b), conectando el síntoma con el remedio en vez de dejar al usuario adivinando.
6. **Interruptor y modo sin red (aislado):** la variable de entorno **`MELORA_YTDLP_AUTO_UPDATE`**, con valor por defecto **`true`** por decisión del owner, enciende o apaga el actualizador. Con `false` no se ejecuta ninguna pasada, **no hay ninguna salida a PyPI** y la instancia usa **solo la versión de la imagen**: `_resolve_binary_path` debe ignorar `current` cuando el interruptor está apagado (implementado el 2026-10-15; acepta `false`, `0`, `no` y `off`, y un valor desconocido enciende y avisa una vez en el log), porque "apagado" tiene que significar "lo que viene en la imagen" y servir también para salir de una versión descargada que pasó la prueba de humo pero rompe las descargas reales. Sigue siendo posible operar Melora sin ninguna salida a PyPI.
7. **Publicación de imágenes con pins refrescados a ritmo alto** (semanal, y extraordinaria ante una rotura conocida). Con el actualizador encendido, la imagen es el respaldo, y conviene que el respaldo no envejezca; con el interruptor apagado, es la única vía de actualización.

`/data/toolchain` es `InstanceState` sin backup (ADR-0004 §2.1) y vive en el volumen `toolchain`, montado **solo en el worker** (§3.2). Tras restaurar, o con un volumen nuevo, el worker usa la versión de la imagen hasta que la primera pasada del actualizador vuelve a instalar la última estable; no hace falta ninguna acción de un administrador.

**Qué queda para M24b** (UI de administración; nada de esto cambia el mecanismo de arriba, solo añade disparadores y vistas):

- ver la versión activa, la anterior y la de la imagen, y el historial de auditoría del actualizador;
- **revertir con un clic** a la versión anterior conservada (punto 3e), que es un `os.replace` de `current` hacia ella, auditado con el administrador como actor;
- forzar una pasada del actualizador ahora, sin esperar a la cadencia diaria;
- instalar una versión concreta elegida a mano (el antiguo punto 3), con `server.maintenance.run` y reautenticación reciente;
- enlazar la alarma de `UpstreamChanged` (punto 5) con esas acciones.

### 4.3 El solver EJS remoto: rechazado por defecto

`youtube-music.md` §4.2 documenta que Downtify activa `remote_components: ['ejs:github']`, es decir, **yt-dlp descarga en tiempo de ejecución un solver de JavaScript desde GitHub y lo ejecuta**. El propio documento lo marca como riesgo R7 y la auditoría lo señaló como riesgo de seguridad. Es, literalmente, ejecución de código descargado en el momento dentro del componente que más contacto tiene con una red hostil.

**Decisión, por orden:**

1. **Por defecto, `remote_components` está desactivado.** Melora no descarga ni ejecuta componentes remotos en tiempo de ejecución sin decisión explícita.
2. **El runtime de JavaScript se instala en la imagen del worker**, con versión fijada, para que la resolución de *challenges* no dependa de descargar nada. Solo en `melora-worker`; `melora-api` no lleva intérprete de JS (§3.1).
3. **Si el componente resulta imprescindible, se fija en tiempo de construcción**: se descarga la versión concreta durante el build, se verifica su hash, se incluye en la imagen y se apunta yt-dlp a la copia local. Así deja de ser código remoto y pasa a ser una dependencia auditada más. **Resuelto el 2026-10-15** (era un [VERIFICAR]): el componente EJS se distribuye como paquete de PyPI, **`yt-dlp-ejs`**, que yt-dlp usa en local sin descargar nada en tiempo de ejecución. Se fija con hash en la imagen del worker, junto con el runtime **Deno**, también fijado con hash. Los entornos que instala el actualizador de §4.2 llevan su propio `yt-dlp-ejs`, instalado desde PyPI **sin hash** (§4.2 punto 3b, decisión del owner): sigue sin ser `remote_components`, porque es código instalado y probado **antes** de ejecutarse, con la misma confianza que el propio yt-dlp, no código bajado en mitad de una extracción.
4. **Si no hubiera forma de fijarlo**, la descarga remota solo se habilita con un **interruptor de administrador explícito** (`MELORA_YTDLP_ALLOW_REMOTE_COMPONENTS`), apagado de fábrica, documentado sin eufemismos como *"permite que la herramienta de descarga obtenga y ejecute código de un tercero en tiempo de ejecución"*, auditado al activarse, y acotado por:
   - ejecución **solo** en el contenedor `worker`, como usuario no root;
   - **sin acceso a la clave maestra de usuario ni a las tablas privadas** (§2.3);
   - **sin acceso a la red interna** más allá de lo necesario;
   - validación TLS obligatoria; **jamás** `nocheckcertificate`, que es exactamente lo que hace Downtify (`downloader.py:508`) y que D-48 y `.claude/rules/security.md` prohíben.
5. **PO Tokens y cookies** (`youtube-music.md` §4.2) siguen la ruta de D-29: configuración de instancia cifrada, nunca en logs, nunca devuelta al cliente, gestionada desde Administración. Este ADR solo añade que se entregan al subproceso por **fichero temporal o entrada estándar**, **nunca como argumentos de línea de órdenes**, porque los argumentos son visibles para cualquier proceso de la máquina.

---

## 5. Requisitos mínimos de hardware e impacto en el autohospedaje

D-55 sube el suelo respecto a un hipotético SQLite; ese coste se acepta y se documenta con honestidad.

| Perfil | CPU | RAM | Disco | Comportamiento esperado |
|---|---|---|---|---|
| **Mínimo** | 2 núcleos x86-64 o ARM64 | **2 GB** | SSD para Postgres + volumen de medios | Funciona. 1 descarga simultánea, 1 transcodificación, logins en serie **[SUPOSICIÓN: medir, §6]** |
| **Recomendado** | 4 núcleos | **4 GB** | SSD | 2–3 descargas simultáneas, transcodificación sin afectar a la reproducción |
| **Cómodo** | 4+ núcleos | 8 GB | SSD + volumen grande | Varias familias de usuarios; margen para importaciones masivas de Spotify |

Reparto aproximado de memoria en el perfil mínimo **[SUPOSICIÓN: verificar con medidas reales]**: PostgreSQL ~512 MB, `api` ~300–400 MB por proceso, `worker` ~400–600 MB con ffmpeg y yt-dlp activos.

**Factores que de verdad mueven la aguja:**

- **Argon2id a 64 MiB por verificación** (ADR-0006 §4): con 2 GB de RAM, la concurrencia de verificación debe estar acotada a 2–4. Es la razón de R2.
- **ffmpeg** es el mayor consumidor de CPU; ADR-0008 §6.3 ya acota su carril y le rebaja la prioridad.
- **yt-dlp** es intensivo en red y moderado en CPU, pero puede consumir bastante memoria en ficheros grandes.
- En **ARM64** todo lo anterior es más lento; los valores por defecto de concurrencia se calculan a partir de los núcleos detectados, no se fijan a mano.

**Almacenamiento.** A ~128 kbps, una pista de 4 minutos ocupa del orden de 4 MB **[SUPOSICIÓN: aritmética de bitrate, no medición]**; 10 000 pistas rondan los 40 GB, más artwork (deduplicado por hash, ADR-0007) y la caché de transcodificación, acotada por presupuesto (ADR-0008 §6.2). El volumen de medios debe poder montarse en un disco distinto al de Postgres (ADR-0004 §3). El volumen `instance` es diminuto (del orden de cientos de bytes por usuario eliminado), pero conviene ubicarlo en un disco distinto del de PostgreSQL (ADR-0004 §8.2).

**Impacto real en el autohospedaje.** Con `docker compose` y tres servicios, el despliegue está al alcance de cualquiera que ya use contenedores: una orden, un fichero y unos pocos volúmenes. Lo que se pierde frente a SQLite es el escenario "un binario y un fichero", y con él parte del público menos técnico; y el backup pasa a tener varias piezas (volcado de base de datos, árbol de medios y exportación del diario, más el llavero conservado aparte; ADR-0004 §8). D-55 acepta ese coste de forma expresa, y a cambio se conservan jobs persistentes, concurrencia correcta, `SKIP LOCKED` e indexación para matching.

---

### Arranque tras una restauración: fases y compuerta (D-88 a D-94)

Secuencia obligatoria, **antes de abrir el socket HTTP y antes de que el worker reclame ningún job**:

1. **Base de datos restaurada**, detectada por el marcador de restauración pendiente.
2. **Migraciones y validación de esquema** (advisory lock, clave 1 del registro).
3. **Validación del Security Reconciliation Journal** (ADR-0004): cadena de hashes **y** checkpoint de confianza. Si el final del journal no coincide con el checkpoint ⇒ **fallo cerrado**.
4. **Revocación de TODAS las sesiones** (D-89): acceso, familias de refresh tokens y "Remember this device".
5. **Reaplicación del journal**: reconciliación de seguridad, determinista e idempotente, con el estado más reciente prevaleciendo.
6. **Seudonimización de auditoría** y **purgas por módulo**, invocadas a través de la API de cada módulo (ADR-0003, frontera 13), idempotentes y **ejecutables sin el worker**.
7. **Validación de invariantes**: **exactamente un Owner**, ninguna sesión viva y ninguna identidad eliminada presente.
8. Solo entonces **Uvicorn abre el socket** y el worker pasa a reclamar jobs.

- **Propietario:** Identity & Access (ADR-0003). **No es una tarea del worker**, y por eso la fase corre con la instancia cerrada al tráfico.
- **Fallo en cualquier fase ⇒ fallo cerrado:** el proceso termina con código distinto de cero, el healthcheck responde `unhealthy`, no se sirve tráfico y el worker no reclama. El reintento es **idempotente** y vuelve a empezar desde la fase 1.
- **Keyring ausente (D-91):** sin él no se puede validar el checkpoint ni descifrar los secretos de instancia, así que la fase 3 **falla cerrada**. No existe modo degradado.
- **Restauración histórica (D-93):** exige modo mantenimiento explícito y advertencia prominente, y deja las identidades afectadas **deshabilitadas o pendientes de revisión**. Nunca se abre tráfico con un antiguo Admin u Owner reactivado automáticamente.

## Rationale

Las tres elecciones de este ADR siguen el mismo criterio: **gastar el presupuesto de riesgo donde no queda más remedio y ser conservador en todo lo demás.** Melora ya asume un riesgo grande e inevitable en la cadena de adquisición, que se rompe sola cada pocas semanas. Ese es el sitio donde hay que invertir ingeniería: aislamiento en subproceso, entorno separado, actualización con prueba de humo y reversión, y rechazo por defecto de la ejecución de código remoto. En el resto —framework, servidor ASGI, empaquetado— lo valioso es que sea aburrido, conocido y fácil de arreglar a las dos de la mañana, porque el mantenedor de una instancia autohospedada no tiene equipo de guardia.

FastAPI se elige con esa vara de medir, no por inercia. Litestar es técnicamente algo mejor en la dimensión que más le importa a Melora (las comprobaciones de capacidad por capa), y se dice sin adornos; lo que inclina la balanza es la madurez del ecosistema en un producto de vida larga y mantenimiento escaso, más el hecho de que la ventaja de Litestar se puede replicar con una prueba de arquitectura que el proyecto necesita construir de todas formas. Y para que la elección no sea una condena, el framework queda confinado a la capa HTTP.

**Añadido en la revisión de 2026-09-12.** Con D-68 el owner cierra esa comparación y la pila del servidor deja de ser provisional. Que la decisión sea firme hace más importante, no menos, el confinamiento: aceptar FastAPI con los ojos abiertos significa aceptar también AT-4, la prueba que suple lo único en lo que la alternativa era mejor. Un FastAPI confinado y verificado es la elección barata de mantener; un FastAPI filtrado por los 13 módulos sería una decisión irreversible tomada por omisión, que es exactamente lo que `.claude/rules/architecture.md` pide evitar.

Separar las imágenes de `api` y `worker` es el mismo razonamiento aplicado al reparto de superficie de ataque: el proceso que mira a la red no tiene por qué contener un intérprete de JavaScript ni un descargador que ejecuta código ajeno.

**Añadido en la revisión de 2026-09-15.** La forma más simple de garantizar que "la API no sirve antes de reconciliar" es que **el puerto no exista** hasta entonces. Por eso la reconciliación no vive en el `lifespan` ni tras un middleware de mantenimiento, sino en una fase de preparación previa a Uvicorn: no hay que exceptuar rutas, no se amplía la lista de endpoints públicos y un error en la lógica de la compuerta no puede dejar pasar peticiones, porque no hay nada escuchando. El worker se protege por su lado con una comprobación de solo lectura que no necesita claves, de modo que el proceso que ejecuta código de terceros sigue sin tener acceso a `k_tombstone`.

**Añadido en la revisión de 2026-10-15.** El owner prefiere que las descargas no se queden rotas esperando una imagen a conservar la verificación por hash de yt-dlp, y es una preferencia coherente con D-02: lo que de verdad se rompe es el origen, y yt-dlp publica precisamente para seguirle. El riesgo que se acepta queda acotado por lo que ya existía: yt-dlp corre como subproceso, en el worker, sin claves de usuario ni tablas privadas (§2.3), y una versión que no pasa la prueba de humo no llega a usarse.

---

## Consequences

### Positive
- Se cierra la laguna que ADR-0003 §58 dejó abierta y se resuelve DT-Q10, la última pregunta de la auditoría sin respuesta.
- **Con D-68, la pila del servidor queda decidida (FastAPI + Python 3.12+ + Uvicorn + PostgreSQL 16+) y el trabajo de implementación puede empezar sin ambigüedad de plataforma.**
- Una cadena de adquisición rota **se arregla sola** en, como mucho, un día desde que yt-dlp publica el arreglo, o al reiniciar el worker, sin esperar a una imagen nueva ni a un administrador; la imagen sigue siendo reproducible y hace de respaldo (revisión de 2026-10-15).
- El proceso expuesto a Internet no contiene ffmpeg, ni yt-dlp, ni intérprete de JavaScript.
- El solver EJS remoto deja de ser un comportamiento por defecto heredado y pasa a ser una decisión consciente, apagada de fábrica y auditada.
- El framework está confinado, y ahora el confinamiento es **comprobable en CI** (§1.5): cambiarlo sería una tarea acotada, no una reescritura.
- Un solo lenguaje, un repositorio, tres servicios y un `docker compose` comprensible.
- Los privilegios distintos de base de datos para el worker convierten la frontera 7 de ADR-0003 en una restricción del motor, no en una convención.
- **Tras una restauración, ni la API ni el worker pueden operar sobre identidades resucitadas**: la API no tiene socket y el worker no reclama ni planifica. El fallo a mitad deja la instancia cerrada, nunca abierta.
- La reconciliación no añade endpoints públicos, no afecta a AT-4 y no necesita claves nuevas de advisory lock.

### Negative / trade-offs
- Publicar y mantener **dos imágenes** en lugar de una.
- El mecanismo de cadena de adquisición sustituible (entorno propio, prueba de humo, reversión, auditoría) es **código de infraestructura real** que hay que escribir y mantener; es la parte más cara de este ADR.
- **La versión de yt-dlp que corre de verdad ya no se verifica por hash ni es reproducible**: se confía en PyPI a través de TLS, y dos instancias pueden ejecutar versiones distintas el mismo día. Un paquete malicioso publicado en PyPI que pase la prueba de humo llegaría a ejecutarse en el worker. El owner lo acepta de forma expresa (revisión de 2026-10-15); lo acotan el aislamiento de §2.3, `--only-binary`, `--no-deps` y el interruptor del §4.2 punto 6.
- El worker necesita salida a PyPI para mantenerse al día; sin ella funciona igual, pero con la versión de la imagen.
- La prueba de humo necesita un vídeo público conocido y estable: si desapareciera, todas las actualizaciones fallarían la prueba y la instancia se quedaría en la versión activa. Y como es `--simulate`, no detecta fallos que solo aparecen al descargar los bytes.
- Pydantic v2 y `pydantic-core` engordan la imagen; el peso no es un punto fuerte de la elección.
- FastAPI no impone la comprobación de capacidad por ruta: **la garantía depende de una prueba de arquitectura** (AT-4), y si esa prueba se debilita, la garantía desaparece. **D-68 no elimina este riesgo: lo asume de forma explícita.**
- El confinamiento del §1.4 tiene un coste visible en código: modelos de petición/respuesta en la capa HTTP y tipos de dominio separados, con una capa de traducción que hay que escribir y mantener. Es el precio de la reversibilidad.
- `uv` es joven; si su comportamiento cambia, habría que migrar a `pip-tools`.
- El suelo de 2 GB de RAM excluye equipos muy modestos, en parte por Postgres (D-55) y en parte por Argon2id (ADR-0006).
- Uvicorn con `uvloop` está pensado para Linux: **el despliegue nativo en Windows no se soporta en v1**, solo en contenedor. Windows es plataforma de cliente (D-07), no de servidor.
- **Durante una reconciliación la instancia es inaccesible** y los clientes no reciben ninguna explicación: solo ven el servidor caído. La información de progreso solo está en el anfitrión.
- Un volumen más (`instance`) con montajes distintos en `api` y `worker`, y un fichero de credenciales más (`melora_owner`) que entregar solo a `api`. Y otro (`toolchain`), solo en el worker.
- El healthcheck de Docker no distingue "reconciliando" de "roto": ambos son `unhealthy`, y un `start_period` corto puede hacer que `docker compose up` abandone el arranque del worker.

---

## Qué queda abierto

> El punto 12 (calibración del `start_period` del `api` y compañía) está
> indexado en [`docs/improvements.md`](../improvements.md) §6, junto al arranque
> en frío que lo motiva. El resto de esta lista es fase 9 de la hoja de ruta o
> detalle de implementación, y por eso no entra en la lista de mejoras.

1. ~~**Confirmación del owner de la recomendación de framework.**~~ → **RESUELTO por D-68 (2026-09-12): FastAPI confirmado**, junto con Python 3.12+, Uvicorn y PostgreSQL 16+. La alternativa Litestar queda documentada en §1.2 y §1.3 punto 6 como registro de la comparación, no como opción viva; reabrirla exigiría revocar D-68 con un ADR que supersede a este.
2. ~~**[VERIFICAR] si la versión fijada de yt-dlp admite una ruta local para el componente EJS** (§4.3, punto 3).~~ → **RESUELTO (2026-10-15):** EJS es el paquete local de PyPI `yt-dlp-ejs`, fijado con hash en la imagen junto a Deno. No hace falta el interruptor del punto 4.
3. **Qué vídeo público se usa en la prueba de humo** del actualizador (§4.2 punto 3c) y qué hacer si deja de estar disponible. Propuesta: configurable, con un valor por defecto documentado; si desaparece, todas las pasadas fallan la prueba con `smoke_failed` y la instancia sigue en la versión activa, que es un fallo visible en la auditoría y no una avería.
4. **Cadencia real de publicación de imágenes** con pins refrescados, y quién la opera.
5. **Medición del perfil mínimo** de §5: las cifras de memoria y el suelo de 2 GB son suposiciones aritméticas, no medidas.
6. **Observabilidad concreta** (métricas, formato de trazas y logs con redacción obligatoria de ADR-0003 módulo 13): pertenece a la fase 9 del roadmap.
7. **Copias de seguridad gestionadas por Melora frente a delegadas al anfitrión** (UI-Q66) y **dónde se configura la carpeta raíz de medios** (UI-Q67), ambos residuos vivos de ADR-0004.
8. **Perfil opcional de proxy inverso con TLS automático** en el compose: se documenta, pero qué proxy exacto se recomienda queda por decidir.
9. **Licencia del propio proyecto** → ADR-0013. Este ADR solo garantiza que ninguna dependencia GPL queda enlazada (D-01).
10. **Herramienta concreta para AT-1…AT-5** (§1.5): analizador de importaciones propio o de terceros. Es detalle de implementación de las pruebas, no de arquitectura; lo que no es negociable es que las cinco existan y bloqueen la build.
11. **[VERIFICAR] el momento en que Uvicorn abre el socket con `--workers`** en la versión fijada (§3.3.1). No cambia la decisión, porque la fase de preparación va antes de lanzar Uvicorn en cualquier caso, pero confirma el motivo.
12. **Calibración** de `start_period` de `api`, del lease de `restore_reconciliation` (60 s propuestos) y del backoff del worker en `gated` (5–30 s propuestos), con restauraciones reales.
13. **Modo de mantenimiento visible para el cliente** (`503` con `Retry-After` en el handshake) durante la reconciliación: fuera de v1; exigiría cambiar ADR-0006 §11 y ADR-0011.
14. **Procedimiento operativo de restauración** (escribir el marcador S1, no sobrescribir `instance` ni el llavero, `melora restore status` —orden que en v1 no existe, ver arriba—): documentación de operación, fase 9 del roadmap.

---

## Validation / revisit trigger

Se revisa esta decisión si:

- la prueba de arquitectura que obliga a declarar capacidad por ruta (AT-4) resulta insuficiente y aparecen rutas sin comprobación en producción: sería el argumento decisivo para migrar a Litestar, y exigiría revocar D-68;
- FastAPI o Pydantic introducen una ruptura mayor cuyo coste de migración supere al de cambiar de framework;
- el intérprete de Python se convierte en cuello de botella medible sirviendo audio concurrente, escenario que ADR-0003 ya identificó como *revisit trigger*;
- **el confinamiento del §1.4 se erosiona** —importaciones del framework apareciendo en módulos de dominio, lógica de negocio migrando a los routers—, porque en ese momento la reversibilidad que justificó aceptar el punto débil de FastAPI deja de existir;
- el mecanismo de actualización de la cadena de adquisición resulta poco usado o poco fiable, lo que aconsejaría simplificarlo y depender solo de imágenes con pins frescos;
- **una versión de yt-dlp instalada por el actualizador pasa la prueba de humo y rompe las descargas reales**, o aparece un incidente de cadena de suministro en yt-dlp o en PyPI: obligaría a endurecer la prueba de humo o a volver a fijar versiones (revisión de 2026-10-15);
- yt-dlp deja de ser viable (endurecimiento de PO Tokens, SABR, bloqueos sistemáticos: riesgos R1 y R2 de `youtube-music.md` §8), lo que afectaría a D-02 mucho antes que a este ADR;
- aparece un requisito de despliegue sin contenedores, que obligaría a definir una distribución nativa;
- el suelo de hardware demuestra ser un obstáculo real de adopción entre usuarios autohospedados, que es el *revisit trigger* que ADR-0004 ya dejó anotado para PostgreSQL;
- **una restauración real deja la instancia inaccesible durante un tiempo inaceptable**, o los orquestadores de los usuarios reinician en bucle contenedores `unhealthy` durante la reconciliación, lo que obligaría a exponer un estado de mantenimiento o a revisar la sonda;
- **se observa algún proceso `api` sirviendo o algún `worker` reclamando con la compuerta cerrada**: sería un defecto de §3.3, no una revisión opcional.
