# ADR-0003: Arquitectura general de MeloraServer

- Status: Accepted
- Date: 2026-09-12
- **Revisión 2026-09-16 (D-94):** se asigna a **Identity & Access** la propiedad de **Restore Reconciliation** y se añade la frontera 13: las purgas de otros módulos se invocan por su API y deben ser idempotentes y ejecutables sin el worker.
- **Revisión de consistencia 2026-09-12 (D-82, listas de canciones y descarga en lote):** el owner fija que **toda** descarga masiva nace de un `TrackList` genérico y pasa por **un único mecanismo reutilizable** (`TrackList → BulkDownloadRequest → relaciones por pista → DownloadJobs compartidos`). Esta revisión precisa **a qué módulo pertenece cada pieza** y **prohíbe explícitamente los motores de descarga por pantalla**. Secciones afectadas: §2 (responsabilidad de Acquisition y nueva nota de agrupación "TrackList no es un módulo"), §4 (frontera 6 precisada y **frontera 12 nueva**), §5 (flujo nuevo "Download all sobre cualquier TrackList"). El modelo de datos y la semántica de estados viven en **ADR-0005 §16**, no aquí.
- Cierra: **DT-Q11** (worker separado frente a mismo proceso).
- Decisiones vinculantes que lo condicionan: **D-01** (código propio, sin GPL de Downtify), **D-02** (descarga como función central), **D-03** (pool global frente a estado privado), **D-05/D-20/D-24** (administración dentro del cliente, permisos validados en cada petición), **D-13/D-14** (motor de recomendación desacoplado), **D-23/D-25/D-26/D-28** (handshake público mínimo, autenticación siempre, sesiones y tokens), **D-29** (secretos de instancia cifrados), **D-33** (matching con "Needs your pick"), **D-34/D-35/D-36** (cola global, visibilidad por usuario, configuración de servidor), **D-39** (formato original, transcodificar solo si hace falta), **D-40** (Spotify aislado), **D-41** (artwork servido por el servidor), **D-43/D-44** (scrobbling y loved tracks desde el servidor), **D-45/D-46/D-47** (atribución solo administrativa, nada social), **D-48** (TLS), **D-82** (TrackList y descarga en lote con un único mecanismo).
- Depende de: ADR-0001, ADR-0002. Condiciona: ADR-0004.

## Context

Discovery enumera 21 candidatos a módulo. Tratarlos todos como módulos reales produciría un sistema con más fronteras que funcionalidad; agruparlos mal rompería invariantes de privacidad que el owner ha fijado de forma explícita (D-03, D-45, D-46, D-47).

Dos restricciones técnicas condicionan la topología:

1. **El ecosistema de adquisición es Python.** ytmusicapi (MIT) y yt-dlp (Unlicense) son las únicas piezas verificadas capaces de buscar y descargar de YouTube Music (`downtify-map.md` §2). Cualquier otro lenguaje obliga a un puente entre procesos.
2. **La adquisición es hostil:** yt-dlp y las APIs internas se rompen a menudo, consumen CPU con ffmpeg y ejecutan trabajo largo y bloqueante. Downtify lo hace en el mismo proceso del API, con cola en memoria, sin cancelación ni reintentos, y lo pierde todo al reiniciar (`downtify-map.md` §7).

El owner prefiere explícitamente un **modular monolith** salvo razón técnica fuerte.

## Options considered

1. **Monolito único, adquisición en el mismo proceso** (modelo Downtify). Rechazada: una actualización o un cuelgue de yt-dlp, o la CPU de ffmpeg, degradan el streaming y la API. No cumple la resiliencia que pide DT-Q11.
2. **Microservicios por dominio** (catálogo, biblioteca, búsqueda, adquisición…). Rechazada: contradice la preferencia del owner, multiplica el coste operativo de quien se autohospeda y no hay ningún requisito de escala independiente que lo justifique.
3. **API en lenguaje no-Python + workers Python.** Viable, pero añade dos runtimes, dos cadenas de build y un contrato entre lenguajes sin beneficio funcional.
4. **Elegida: modular monolith en Python para la API + uno o varios procesos worker Python separados, comunicados por una cola persistente en la base de datos.** Mismo lenguaje y mismo repositorio; fronteras de proceso solo donde aportan resiliencia.

## Decision

### 1. Topología de procesos

```
                 MeloraClient (Flutter, Android/Windows)
                              | HTTPS (D-48)
                              v
  +----------------------------------------------------+
  |  melora-api  (modular monolith, N procesos)         |
  |  HTTP + realtime + dominio + streaming              |
  +----------------------------------------------------+
        |  lectura/escritura            ^  eventos
        v                               |
  +------------------+          +-------------------------+
  |   PostgreSQL     |<-------->|  melora-worker (1..N)   |
  | (estado + cola)  |  claim   |  adquisición +          |
  +------------------+          |  transcodificación      |
        |                       +-------------------------+
        v                                  |
  +---------------------------+            |
  | Almacenamiento de medios  |<-----------+
  | (audio, artwork, cache)   |
  +---------------------------+
```

- **`melora-api`**: todo el dominio, la API HTTP, el canal de eventos en tiempo real y el servicio de streaming/artwork. Sin trabajo largo bloqueante.
- **`melora-worker`**: adquisición (`AudioSource`), validación, transcodificación (ffmpeg) y generación de derivados de artwork. **No expone HTTP a clientes ni toca tablas de datos privados** salvo la asociación job↔solicitante, que gestiona a través del API del módulo de adquisición.
- **Scheduler**: no es un tercer proceso. Es un componente *dentro* de `melora-worker`, con bloqueo de exclusión en base de datos (*advisory lock*, clave 3 del registro canónico `docs/specifications/advisory-lock-keys.md`), que ejecuta lo periódico (regeneración de mixes, sincronización de loved tracks, resincronización manual diferida, limpieza de cachés, reconciliación de ficheros, **drenaje de solicitudes diferidas por cuota**, ADR-0005 §5.7). Evitar un proceso más es una decisión deliberada de coste operativo para self-hosting.
- **Sin broker de mensajes, sin Redis, sin almacenamiento de objetos en v1.** La cola vive en PostgreSQL (ADR-0004). Servicios totales a desplegar: `api`, `worker`, `postgres`.

**Runtime:** Python (3.12+) para API y workers. Motivo: las dos librerías imprescindibles son Python, un solo lenguaje elimina un contrato entre procesos heterogéneos, y D-01 solo prohíbe copiar código GPL, no usar Python (mutagen, GPL-2.0+, se evita; el tagging de ficheros no es un requisito de v1 porque el catálogo vive en base de datos). **El framework web concreto, el empaquetado y la política de actualización de yt-dlp se deciden en ADR-0010 (Server Runtime and Web Framework), aprobado por el owner el 2026-09-12. Esta decisión fija el runtime y la topología, no el framework.**

### 2. Módulos reales y agrupaciones

Trece módulos. Cada uno posee sus tablas y expone un API de módulo; nadie lee las tablas de otro.

| # | Módulo | Absorbe de la lista de Discovery | Responsabilidad |
|---|---|---|---|
| 1 | **Identity & Access** | Auth, Users/Permissions | Cuentas, contraseñas (hash), login, access/refresh rotatorios (D-26), sesiones y dispositivos (D-28), invitaciones (D-06), bootstrap del Owner, catálogo de permisos y evaluación de permisos efectivos (D-05, D-24) |
| 2 | **Catalog** | Catalog, Metadata | `Track`/`Artist`/`Album`/`ExternalIdentity`/registros de `Artwork`, variantes, disponibilidad derivada (ADR-0001) |
| 3 | **Resolution & Matching** | Matching | Escalera de resolución, scoring, `MatchCandidateSet`, cola "Needs your pick", correcciones administrativas (D-33). **Independiente de la descarga** (§0.1-2) |
| 4 | **Media** | Streaming, Transcoding, Artwork | `AudioAsset`, layout de almacenamiento direccionado por contenido, servicio de rangos/streaming, política y caché de transcodificación (D-39), almacenamiento, derivados y mosaicos de artwork (D-41) |
| 5 | **Acquisition** | Download Queue, Acquisition Workers | Jobs, solicitantes, prioridades, reintentos, cancelación, protocolo con el worker, validación e ingesta del asset (D-02, D-09, D-34, D-35). **Y el lote (D-82): `BulkDownloadRequest`, las relaciones de solicitud por pista, su orden relativo, el estado de adquisición por pista y el progreso agregado (ADR-0005 §16). Es el único módulo que crea jobs** |
| 6 | **Library** | Library, Playlist | Estado privado: likes, álbumes guardados, follows, playlists e ítems, "recently added", origen de playlist importada (D-03, D-10, D-12, D-18, D-31) |
| 7 | **Discovery & Search** | Search | Orquestación de búsqueda (catálogo local + `MusicCatalogProvider`), páginas de artista/álbum con discografía completa y estado de disponibilidad (D-08), detección de URL de Spotify en la búsqueda (D-30) |
| 8 | **Personalization** | Recommendation Engine, Mix Generator | Perfil musical, estrategias de mix, generación y regeneración, "guardar como playlist" (D-13, D-14; enmendado 2026-12-12, ver final). **Nunca dispara descargas** |
| 9 | **Playback & History** | Playback History, Scrobbling | Eventos de reproducción, cola/now playing del lado servidor, historial privado, reglas de scrobble y **outbox** idempotente con backoff (D-43) |
| 10 | **Integrations** | (contenedor) | `integrations/youtube_music`, `integrations/spotify_import`, `integrations/lastfm`. Un submódulo por proveedor = un dominio de fallo (ADR-0002, D-40) |
| 11 | **Administration** | Administration | Configuración de servidor, credenciales de proveedor cifradas (D-29), vistas globales de cola con atribución (D-45), gestión de usuarios e invitaciones, mantenimiento, estado del sistema |
| 12 | **Realtime** | Realtime Events | Canal autenticado **por usuario**: progreso de sus descargas, "Needs your pick", cambios de estado de cuenta vinculada (D-15). Transporte concreto en ADR-0009 |
| 13 | **Platform (shared kernel)** | — | Configuración, criptografía/secret box, reloj, ids, taxonomía de errores, logging con redacción, métricas, rate limiting (D-23), migraciones |

**Agrupaciones justificadas:** Metadata no es un módulo porque sin la persistencia del catálogo es un adaptador (va a Catalog + Integrations). Artwork y Transcoding no son módulos porque comparten el problema real de Media: bytes, almacenamiento, derivados y servicio HTTP. Scrobbling no es un módulo porque su lógica de decisión es de Playback y su entrega es de la integración Last.fm. Mix Generator es un conjunto de estrategias dentro de Personalization. Spotify Import no es un módulo de dominio: el **protocolo** es un submódulo de Integrations y el **flujo** (vista previa → confirmar → resolver → crear playlist → resumen) es un caso de uso que orquesta Library + Resolution + Acquisition.

**`TrackList` tampoco es un módulo (D-82).** Es un **contrato de lectura compartido**, no un dueño de datos, y se reparte así:

| Pieza | Dueño | Por qué |
|---|---|---|
| **El contenido y el orden** de un `TrackList` | El módulo que posee esa lista: **Library** (playlist, liked songs, álbumes guardados), **Discovery & Search** (página de álbum, página de artista, resultados de búsqueda), **Personalization** (mixes) | Cada lista tiene su propia regla de contenido y de orden; no hay una tabla "listas" común y crearla sería inventar un dueño falso |
| **La identidad de cada pista y su disponibilidad** (`available` / `metadata_only`) | **Catalog** (ADR-0001) | Es el dato compartido de la pool, sin atribución (frontera 3) |
| **El estado de adquisición por pista del solicitante** y el lote | **Acquisition** (ADR-0005 §16) | Es estado privado por usuario y vive donde vive la atribución |
| **La composición de las tres cosas** en lo que el cliente ve | **read model de `melora-api`**, por petición y por usuario | Es una proyección, no una tabla; evita que Catalog o Library guarden estado de descarga |

Consecuencia práctica: **cualquier lista de pistas del producto es "compatible con lote" sin trabajo adicional**, porque lo único que el lote necesita del `TrackList` es una secuencia ordenada de `(track_id, variant_key)`. Playlists, mixes, álbumes, liked songs, listas de artista, resultados de búsqueda y selecciones manuales entran por la misma puerta.

### 3. Dependencias permitidas

```
        Identity & Access  <-- (todos, solo para permisos/identidad)
                  |
  Discovery&Search  Personalization  Playback&History  Administration
        |   \            |                 |                 |
        v    v           v                 v                 v
     Catalog  Resolution&Matching   Library            (APIs de módulo)
        |            |                 |
        v            v                 v
      Media      Acquisition        Catalog
        \            /
         v          v
        Platform (shared kernel)

  Integrations  <--- solo a través de los PUERTOS declarados por el dominio (ADR-0002)
```

Reglas:
- El sentido de las dependencias es **descendente**. No hay ciclos. Si dos módulos se necesitan mutuamente, se comunican con un evento de dominio, no con una llamada cruzada.
- Los módulos altos (Search, Personalization, Playback, Administration) orquestan; los bajos (Catalog, Media, Acquisition, Library) poseen datos.
- **Nadie llama "hacia arriba" para descargar (D-82):** Library, Discovery & Search y Personalization **no crean jobs**; la pantalla envía a Acquisition la lista ordenada de pistas y Acquisition decide. Acquisition **no conoce** qué pantalla originó el lote más allá de un `source_kind` opaco (ADR-0005 §16.2), y por tanto no depende de Library ni de Discovery.

### 4. Fronteras que no se pueden cruzar

1. **El dominio no importa `integrations/*`.** Solo los puertos de ADR-0002. Verificado con una prueba de arquitectura.
2. **Nadie lee las tablas de otro módulo.** Ni joins entre esquemas de módulos distintos en consultas de aplicación. El acceso es por API de módulo.
3. **Catalog y Media nunca almacenan ni exponen quién solicitó algo.** La atribución vive **solo** en Acquisition y solo se lee con permiso administrativo (D-03, D-45, D-47). Un endpoint de catálogo no puede devolver `requested_by` bajo ninguna forma. **Esto incluye el lote de D-82: `BulkDownloadRequest` y sus relaciones por pista son tablas de Acquisition y ninguna tabla de Catalog, Library o Media las referencia.**
4. **Realtime no hace broadcast.** Todo evento va dirigido a un usuario concreto (o a un canal administrativo con permiso). El fallo de Downtify —difundir el progreso a todos los clientes sin auth— está explícitamente prohibido.
5. **La ruta de streaming no llama a ningún proveedor externo.** Reproducir un asset disponible depende solo de Media + almacenamiento.
6. **Personalization no puede crear jobs de adquisición** (D-13). Marca pistas como no disponibles y deja que el usuario decida (D-09).
   > **Precisión D-82 (2026-09-12):** un mix **es** un `TrackList` y por tanto admite "Download all". No hay contradicción: lo que D-13 prohíbe es que **Personalization** dispare adquisición por su cuenta al generar o regenerar un mix. Cuando el usuario pulsa "Download all" sobre un mix, el lote lo crea **Acquisition** a petición explícita del usuario, con el mismo camino que una playlist. Personalization sigue sin depender de Acquisition y sin poder encolar nada.
7. **Los workers no atienden clientes ni leen datos privados.** Reciben jobs, devuelven resultados y eventos de progreso. No conocen likes, playlists ni historial. **Tampoco conocen lotes:** el worker reclama jobs, no `BulkDownloadRequest`.
8. **Autorización solo en el servidor y por petición** (D-05): validar access token → identificar usuario → cargar permisos efectivos persistidos → comprobar permiso → 403. Jamás confiar en un `role` enviado por el cliente. La ocultación en la UI no es seguridad.
9. **La importación de Spotify no comparte transacción ni destino de escritura directa con Catalog.** Produce un modelo normalizado que el pipeline de resolución consume (D-40).
10. **Ningún secreto sale del servidor ni entra en un log.** Las credenciales de Last.fm por usuario y las de instancia de YouTube se cifran en reposo; la API devuelve estados, no secretos (D-29, D-42).
11. **Sin superficie social.** No existe ningún endpoint que devuelva datos de un usuario a otro usuario (D-46).
12. **No existen motores de descarga por pantalla (D-82, NUEVO 2026-09-12).** Está **prohibido** crear `PlaylistDownloadEngine`, `AlbumDownloadEngine`, `MixDownloadEngine`, `SearchDownloadEngine` o cualquier variante por superficie de UI, tanto en el servidor como en el cliente. Hay **un** mecanismo: `TrackList → BulkDownloadRequest → relaciones por pista → DownloadJobs compartidos` (ADR-0005 §16). Reglas verificables:
    - **Un solo punto de entrada** en el API de Acquisition para el lote y **uno** para la pista suelta, que es el caso degenerado del lote (lote de tamaño 1).
    - Ningún módulo distinto de Acquisition contiene lógica de estados de descarga, de reintento, de orden de cola ni de deduplicación.
    - `source_kind` es **una etiqueta de procedencia**, nunca una rama de comportamiento: el código no puede tener un `if source_kind == 'playlist'` que cambie estados, prioridades ni política de reintentos.
    - La prueba de arquitectura falla la build si aparece un símbolo `*DownloadEngine` fuera de Acquisition, o si Library/Discovery/Personalization importan el modelo de jobs.
    - Motivo: la duplicación por pantalla es exactamente lo que rompe la deduplicación (D-02/D-09) y la equidad (D-56), porque cada motor traería su propia cola y su propio criterio.

### 5. Flujos principales y a quién pertenecen

**Reproducir una pista no disponible (D-09):** Search/Catalog devuelve `metadata_only` → el cliente confirma → Acquisition `ensurePlayable` (ADR-0001 §8): si hay job activo, asocia al solicitante; si no, crea job → worker lo reclama → `AudioSource` descarga → validación (duración, codec, hash) → Media ingesta el asset → Catalog pasa a `available` → Realtime notifica **a cada solicitante por separado**.

**"Download all" sobre cualquier `TrackList` (D-82):** la pantalla (playlist, mix, álbum, liked songs, artista, resultados de búsqueda o selección manual) entrega a Acquisition la **secuencia ordenada** de `(track_id, variant_key)` tal como el usuario la ve → Acquisition crea **un `BulkDownloadRequest` y N relaciones por pista** (nunca un job monolítico), tomando el orden visible como **orden relativo inicial del lote** → por cada pista aplica `ensurePlayable`, que converge con el job compartido si ya existe → las que ya están en la pool se cierran sin job, las dudosas quedan en "Needs your pick" y las fallidas anteriores **no se reintentan solas** → Realtime envía progreso por pista y el agregado del lote **solo a ese usuario**. La semántica exacta por estado, la idempotencia, la consolidación de prioridades con lotes solapados y la cancelación están en **ADR-0005 §16**. Ni Library ni Discovery & Search ni Personalization participan en la ejecución: solo aportan la lista.

**Importar playlist de Spotify (D-30, D-31):** Search detecta la URL → `PlaylistImportProvider` devuelve el modelo normalizado → vista previa → confirmación (con la casilla "descargar lo que falte", **la única vía de descarga masiva automática en v1**, §0.1-3) → Resolution resuelve pista a pista contra la pool y contra el proveedor → Library crea la playlist con las resueltas → las dudosas van a "Needs your pick" **sin bloquear el resto** → Acquisition encola las faltantes si procede, **como un `BulkDownloadRequest` más** (`source_kind = playlist_import`), no como un camino paralelo → resumen final (encontradas, descargadas, ya existentes, pendientes, needs-pick, fallidas).

**Loved tracks de Last.fm (D-44):** el scheduler lanza un job de sincronización con progreso → por cada loved track, Resolution resuelve identidad **sin descargar** → Library marca `liked = true` → lo dudoso va a "Needs your pick" (sin job de descarga) → el estado de sincronización por pista (origen del cambio, timestamp, último estado conocido) evita bucles.

**Scrobbling (D-43):** el cliente envía eventos de reproducción → Playback mantiene historial y now playing y **decide** si cumple las reglas de scrobble → escribe en el outbox con clave de idempotencia → el worker entrega vía `ScrobbleSink` con backoff. Si Last.fm cae, la reproducción no se entera.

### 6. Concurrencia y resiliencia

- Los jobs se reclaman de forma atómica (ADR-0004), con heartbeat y expiración, de modo que un worker muerto libere su trabajo.
- Reintentos con backoff exponencial y límite por job; los fallos permanentes quedan en estado terminal con motivo legible, nunca en silencio.
- Concurrencia máxima y pacing son **configuración de servidor** (D-36), aplicada por los workers. **El tamaño de un lote no es concurrencia** (D-82): un lote grande produce muchas solicitudes, no muchos slots (ADR-0005 §16.7).
- Los ficheros parciales viven en un directorio temporal por job y solo se publican con un movimiento atómico tras validar. La pool nunca ve un asset a medias.
- Cancelación cooperativa: el worker comprueba el estado del job y aborta; si quedan otros solicitantes, la descarga continúa (D-35).
- Escalar = arrancar más `melora-worker`. La API también puede escalar a N procesos porque no guarda estado en memoria.

### Restore Reconciliation: propiedad y frontera (D-94)

**Módulo propietario: Identity & Access** (módulo 1). Es el que posee cuentas, sesiones, permisos, tombstones y auditoría, es decir, exactamente el estado que la reconciliación debe dejar coherente. Asignarlo a Administración lo habría convertido en un módulo operativo con acceso a todo, y asignarlo al worker habría contradicho D-94.

**No depende del worker normal.** Se ejecuta en la **fase de preparación del arranque o en mantenimiento** (ADR-0010), antes de que exista una API sirviendo o un worker reclamando jobs. Es la única función de Melora que corre con la instancia cerrada al tráfico.

**Frontera 13 (nueva).** Restore Reconciliation **no lee ni escribe tablas de otros módulos**. Invoca purgas e invalidaciones **solo a través de la API de cada módulo**, y esos módulos deben exponerlas **idempotentes y ejecutables sin el worker**: Library, Acquisition (ADR-0005), Integrations y Last.fm (ADR-0012), Personalization (ADR-0014) y Media. Un módulo que solo sepa purgar desde una tarea de fondo **incumple esta frontera**.

**Invariante de cierre.** La fase no termina correctamente hasta validar que existe **exactamente un Owner** (D-88). Si la validación falla, **fallo cerrado**: no se abre tráfico ni se reclaman jobs.

## Rationale

El único punto donde la resiliencia justifica de verdad una frontera de proceso es la adquisición: es trabajo largo, hostil, con dependencias que se rompen solas y con consumo de CPU. Todo lo demás es estado de negocio coherente y transaccional, que se sirve mejor con un monolito modular. Mantener el mismo lenguaje en los dos lados elimina el coste que normalmente se paga por separar procesos, y la cola en base de datos evita añadir un broker que el self-hoster tendría que operar.

**Sobre D-82:** poner el lote en Acquisition y dejar `TrackList` como contrato de lectura es lo que impide que la arquitectura crezca una dimensión por cada pantalla. Si cada superficie tuviera su motor, la deduplicación global (D-02, D-09) y la equidad (D-56) dejarían de ser propiedades del sistema para ser propiedades de cada motor, es decir, dejarían de existir. La frontera 12 lo convierte en algo verificable por una prueba de arquitectura y no en una convención de estilo.

## Consequences

### Positive
- Tres servicios en el despliegue, un lenguaje, un repositorio.
- Actualizar yt-dlp o reiniciar workers no interrumpe la reproducción ni la API.
- Las fronteras de privacidad son estructurales, no convenciones: la atribución simplemente no existe en los módulos que sirven catálogo.
- Los jobs sobreviven a reinicios, se pueden cancelar y se pueden reintentar, al contrario que en Downtify.
- **Añadir una pantalla con lista de pistas no añade arquitectura**: "Download all" funciona en cuanto la pantalla puede producir una secuencia ordenada de pistas (D-82).
- El camino a extraer un servicio real en el futuro está abierto: los módulos ya tienen API y datos propios.

### Negative / trade-offs
- El worker duplica parte del entorno (Python, ffmpeg, deno para los challenges de YouTube), lo que hace la imagen más pesada.
- La cola en base de datos tiene un techo de rendimiento; suficiente para una instancia self-hosted, no para miles de jobs por segundo.
- Un monolito modular se degrada si nadie vigila las fronteras: hacen falta pruebas de arquitectura que fallen la build.
- Elegir Python fija un ecosistema que no es el más rápido para servir streaming con mucha concurrencia; aceptable para self-hosting de decenas de usuarios, no para un servicio masivo.
- Trece módulos son más ceremonia que un CRUD; es el precio de las invariantes de privacidad.
- **El estado por pista que ve el usuario es una composición de tres módulos** (Catalog + Acquisition + la lista de origen) y se calcula por petición. Es el precio de no guardar estado de descarga dentro del catálogo ni de las playlists; si esa composición resulta cara en listas largas, se resuelve con un read model en el API, nunca duplicando el estado en Library o Catalog.

## Qué queda abierto

1. **Framework web, ASGI, empaquetado, imagen y política de actualización de yt-dlp/ytmusicapi** (DT-Q10) → **ADR-0010** (Server Runtime and Web Framework), aprobado el 2026-09-12.
2. **Formato de tokens, catálogo exacto de permisos, y cómo se autentican las URLs de artwork y de streaming** (tensión §0.1-4: cabecera de autenticación frente a URL firmada de corta duración) → ADR-0006.
3. **Transporte de tiempo real** (WebSocket frente a SSE frente a polling, UI-Q27) → ADR-0009. **Contrato de API y versionado cliente/servidor** (UI-Q29) → **ADR-0011** (API Contract and Versioning), aprobado el 2026-09-12.
4. **Modelo de job en detalle**: estados, prioridades, equidad entre usuarios y reintentos → ya resuelto en ADR-0005. **El lote y el estado por pista (D-82) → ADR-0005 §16.** La **matriz de compatibilidad real de codecs en Android y Windows** que D-39 exige verificar antes de decidir cuándo transcodificar → ADR-0008.
5. **Protocolo real de Last.fm**, seguridad del callback público y anti-bucles de la sincronización → investigación ya entregada en `docs/specifications/integrations/lastfm.md`; el ADR que la formaliza es **ADR-0012** (Last.fm Integration), aprobado el 2026-09-12.
6. **Qué muestra Home sin Last.fm** (residuo D-14) y **de dónde salen los géneros de Browse** (residuo D-13). (enmendado 2026-12-12, ver final)
7. **Notificaciones push del sistema** (UI-Q28) y observabilidad/backup (fase 9).
8. **Contrato HTTP y eventos del lote (D-82)**: el recurso de `BulkDownloadRequest`, su progreso agregado y la acción "Cancel Download All" no están en **ADR-0011** (que solo define `POST /me/downloads` por pista) ni en **ADR-0009** (que solo define eventos `download.*` por job). Hay que añadirlos en esos dos ADR antes de congelar `/api/v1`; la semántica ya está fijada en ADR-0005 §16 y no vuelve a decidirse.

## Validation / revisit trigger

Se revisa si:
- el worker resulta insuficiente y la transcodificación satura el nodo, lo que justificaría separar transcodificación de adquisición;
- la cola en base de datos muestra contención medible bajo carga realista de una instancia (decenas de usuarios), lo que justificaría un broker;
- aparece una necesidad real de escalar un módulo por separado, único motivo admisible para extraer un servicio;
- la elección de Python demuestra ser un cuello de botella en streaming concurrente;
- una prueba de arquitectura detecta que las fronteras 1–12 se están violando de forma sistemática, **incluida la aparición de lógica de descarga fuera de Acquisition (frontera 12)**;
- la composición del estado por pista en listas largas resulta ser el coste dominante de una pantalla de detalle, lo que justificaría un read model materializado en el API (nunca estado de descarga en Catalog o Library).

## Enmienda 2026-10-21 (M15, ADR-0028) — frontera 7

La frontera 7 sigue en pie. Precisión: `melora_worker` ejecuta tres funciones `SECURITY DEFINER`
de `melora_owner` (`melora_claim_jobs(p_worker_id, p_max, p_lease_ttl)`,
`melora_scheduler_report(p_worker_id, p_job_id, p_attempt_no, p_outcome)` y
`melora_renew_lease(p_worker_id, p_job_id, p_attempt_no, p_lease_ttl)`) que leen `job_requester` y
escriben `user_scheduler_state`, `acquisition_scheduler` y la lease **en su nombre** dentro de la base.
El worker no gana ningún permiso sobre tablas privadas y pierde los de tabla entera sobre las de jobs:
sin `INSERT` sobre `job_attempt` (el intento lo crea la reclamación) y con `UPDATE` sólo por columnas
—en `acquisition_job`, `state, phase, attempts, lease_recoveries, next_attempt_at, failure_class,
failure_reason, resulting_asset_id, terminal_at, bytes_done, bytes_total, progress_updated_at`; en
`job_attempt`, `ended_at, error_class, error_detail, bytes_done, source_ref`—. No puede escribir
`locked_by`, `lease_expires_at`, `scheduler_outcome`, `started_at`, `attempt_no`, `job_id` ni
`worker_id`: la lease la ponen la reclamación y `melora_renew_lease`, y la suelta un disparador al salir
el job de `downloading`/`validating`; un intento cerrado no se puede modificar. Las funciones sólo le
devuelven datos técnicos (`job_id`, `track_id`, `variant_key`, `attempts`, `attempt_no`,
`retry_after_ms`, un booleano del latido y un nombre de evento de salud sin datos de usuario): ningún
`user_id`, lote ni dato de reparto. Es el mismo patrón que los disparadores de 0033/0034.

Las funciones validan sus argumentos y no se pueden usar fuera del intento propio:
`melora_scheduler_report` y `melora_renew_lease` no hacen nada (el informe lanza un error) salvo que el
job esté en `downloading` o `validating` con `locked_by = p_worker_id` —el informe exige además la lease
viva— y que el intento `p_attempt_no` sea de ese worker y siga abierto; como varios slots de un proceso
comparten `worker_id`, el `attempt_no` es lo que los distingue. El informe admite **un solo informe por
intento** (`job_attempt.scheduler_outcome`). Sus `RAISE` llevan mensajes constantes, sin datos de
usuario ni argumentos. El propietario de las funciones no puede ser superusuario (la migración lo
comprueba).

## Enmienda 2026-10-24 (M15, revisión final): frontera 12

La frontera 12 («el origen es una etiqueta de procedencia, nunca una rama de comportamiento») tiene una
excepción declarada: `store.LOOSE_ORIGINS` decide si una solicitud es suelta (ADR-0028 §5.2, D-228) y si
volver a pedir una pista en pausa la reanuda (D-239). Ver la enmienda del mismo día en ADR-0005.

## Enmienda 2026-12-12 (D-462/D-463/D-464)

Contexto y decisiones en ADR-0002 E.11-E.12; diseño en `docs/plans/listenbrainz-graph-provider.md`.

- **Módulo 8, Personalization:** la cita a D-14 queda sin efecto (D-462.2 la deroga). Genera mixes, radio y
  recomendaciones para todo usuario con historial, tenga o no proveedor vinculado; el grafo de similitud es de instancia
  (Last.fm y ListenBrainz + MusicBrainz). Sigue sin disparar descargas.
- **Residuo 6, primera mitad («Qué muestra Home sin Last.fm»), acotado por D-464.4:** con historial, los mixes del grafo
  de instancia; sin historial (o con el historial apagado) y sin Last.fm, un mensaje explicado en el lugar de los mixes,
  con el texto final pendiente de la pieza C3 del plan. La segunda mitad (géneros de Browse) no cambia.
