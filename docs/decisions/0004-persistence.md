# ADR-0004: Persistencia, base de datos y almacenamiento de medios

- Status: Accepted
- Date: 2026-09-12
- **Revisión 2026-09-15/16 (D-88 a D-94):** el diario de tombstones se generaliza a **Security Reconciliation Journal**, con cadena de hashes y **checkpoint de confianza**; se corrige la formulación del keyring (D-91); se fijan la retención de invitaciones (D-92), la restauración histórica (D-93) y las fases de reconciliación (D-94).
- Decisiones vinculantes que lo condicionan: **D-03** (pool global frente a estado privado), **D-06** (bootstrap del Owner desde `.env`, después la BD manda), **D-24** (exactamente un Owner activo; borrado de usuario sin borrar la pool), **D-26/D-28** (refresh rotatorios, revocación, sesiones), **D-29** (secretos de instancia cifrados), **D-33** (matching y correcciones), **D-34/D-35** (cola global con solicitantes), **D-36/D-39** (calidad de origen, se guarda el stream original), **D-41** (artwork deduplicado por hash, servido por el servidor), **D-43/D-44** (outbox de scrobbles, estado de sincronización), **D-45** (atribución de descargas), **D-47** (novedades personales), **D-85** (cuarta categoría `InstanceState`; auditoría seudonimizada y con retención propia), **D-86** (tombstones de borrado y restauración sin resucitar identidades).
- Depende de: ADR-0001, ADR-0002, ADR-0003. Coordina con: ADR-0006 §10 y §13 (llavero, `k_tombstone`, `user_tombstone`, `pseudonymize_audit`) y ADR-0010 §3.3 (arranque).
- Revisión 2026-09-15 (D-84, revisión final de consistencia del Architecture Gate): añade la **clasificación de datos de primer nivel** (§2.1); explicita que la ruta direccionada por contenido deriva del hash del **fichero publicado**, que un remux produce otra ruta y que la ruta no identifica la pista (§3); y alinea la retención (§5, D-58) y los backups (§8, D-79) con decisiones ya tomadas. Aplica también D-58, D-59, D-64, D-66, D-69 y D-79.
- **Revisión 2026-09-15 (D-85 y D-86, última pasada del Architecture Gate):** la clasificación de §2.1 pasa de tres a **cuatro** categorías con **`InstanceState`**, que recibe invitaciones, ajustes de instancia, credenciales y secretos de instancia, configuración de proveedores, administración, **auditoría** y **`user_tombstone`**; **cierra el caso frontera F9** y los puntos 8 y 9 de "Qué queda abierto". Añade §2.2 (backup, caducidad y eliminación de usuario para `InstanceState`), §6.1 (**secretos de instancia cifrados en los backups y supervivencia del llavero y de `k_tombstone`**, pendiente de confirmación del owner), §7.1 (**roles de base de datos** para los disparadores de la auditoría; cierra el residuo 11 de ADR-0006 en su parte de roles) y reescribe §8 con el **diseño completo de D-86**: diario de tombstones fuera del volcado, orden de generaciones frente al punto del backup, detección de restauración, secuencia y alcance de la reconciliación **por digest**, re-seudonimización de la auditoría restaurada, restauración histórica peligrosa y pérdida del diario o del llavero. **Se alinea con el esquema de `user_tombstone` y con `pseudonymize_audit` fijados en ADR-0006 §13, sin redefinir sus campos.** La integración en el arranque de `api` y `worker` está en ADR-0010 §3.3.
- **Enmienda 2026-10-26 (M27, carátulas).** Fuentes: ADR-0029, las enmiendas de ADR-0007 y `docs/specifications/m27-artwork.md`.
  1. **§3, derivados:** se llaman `<perfil>.webp`, con los perfiles de `media/artwork_profiles.py`. Se generan de forma perezosa en la primera petición (`media/derivatives.py`) y nunca se amplían. El original sigue en `<h[0:2]>/<h>/original.<ext>`.
  2. **§4, persistencia:**
     - Toda carátula nace `temporary_ttl`.
     - La promoción a `persistent` ocurre en la pasada horaria de limpieza (`media/artwork_janitor.py`), no al escribir, y resuelve el alias `merged_into_id`.
     - Una `persistent` nunca se desaloja.
     - Una `temporary_ttl` caduca a los 7 días de `last_accessed_at` (constante `ARTWORK_TTL_SECONDS`, no configurable) o por LRU bajo presupuesto.
  3. **Al desalojar** se borran los ficheros, pero la fila, sus `artwork_source` y el `blurhash` no se borran nunca. La fila vuelve a `pending` con `content_hash = NULL` y `evicted_at`.
  4. **§8.1, backup:** entran los `**/original.<ext>` de las filas `persistent`. No entran los derivados ni los originales `temporary_ttl`; D-79 no cambia.
  5. **«Qué queda abierto» 4, presupuesto:** las carátulas tienen presupuesto de instancia, `MELORA_ARTWORK_STORAGE_BUDGET_BYTES` (10 GiB) y `MELORA_ARTWORK_MIN_FREE_BYTES` (1 GiB), y se comprueba antes de publicar.
  6. **Montaje:** la `api` escribe sólo en `/data/artwork`, en su propio volumen `artwork` (enmienda 2026-10-27, D-253; ADR-0010).

## Context

MeloraServer debe persistir a la vez: cuentas y material de sesión, un catálogo global compartido, bibliotecas privadas estrictamente aisladas, playlists ordenadas, candidatos y decisiones de matching, una cola de trabajos que sobreviva a reinicios y sea reclamada por procesos distintos, credenciales cifradas, artwork deduplicado, historial de reproducción y permisos.

La topología de ADR-0003 (`melora-api` + `melora-worker` como procesos separados) es la restricción dominante: **hay más de un proceso escribiendo de forma concurrente y continua** (progreso de jobs, eventos de reproducción, outbox de scrobbles).

Además, Melora es software self-hosted: cada servicio extra es fricción de despliegue para el usuario final, así que la elección debe minimizar el número de servicios, no solo optimizar la base de datos.

## Options considered

### 1. SQLite (WAL) como base principal
A favor: cero servicios adicionales, backup trivial (copiar ficheros), excelente para un nodo y pocos usuarios, FTS5 disponible.
En contra, evaluado contra los requisitos reales:
- **Un solo escritor.** WAL permite N lectores y 1 escritor. Con `api` y `worker` en procesos separados escribiendo progreso de jobs, historial y outbox, la contención (`SQLITE_BUSY`) es estructural, no un caso raro.
- **No hay `SKIP LOCKED`.** Una cola persistente con reclamación atómica exige serializar la transacción de claim; funciona, pero convierte la cola en un punto de serialización global.
- **Sin similitud por trigram nativa.** El matching de ADR-0001 (R2: buscar candidatos locales por título normalizado) necesita búsqueda difusa indexada. FTS5 cubre tokens, no similitud ni `unaccent` de forma equivalente.
- Sin tipo JSON indexable equivalente a JSONB para payloads de proveedor y descriptores de variante, ni índices GIN.
- Migraciones y concurrencia de escritura durante un `ALTER` en una instancia viva son más frágiles.

### 2. PostgreSQL
A favor: concurrencia multiproceso real (MVCC), `SELECT … FOR UPDATE SKIP LOCKED` para una cola correcta sin broker, `pg_trgm` + `unaccent` para el matching, JSONB con GIN, índices únicos parciales y por expresión para las invariantes (un Owner activo, un asset por hash, un `provider_id` por proveedor), `LISTEN/NOTIFY` como transporte de eventos sin Redis, migraciones y backup maduros.
En contra: un contenedor más que operar, más consumo de memoria base, y el self-hoster debe cuidar backups de la BD además de los medios.

### 3. PostgreSQL + Redis (caché y cola) + almacenamiento de objetos
Rechazada: tres servicios adicionales sin ningún requisito que los justifique en v1. Redis solo se justificaría por throughput de cola o caché distribuida, y una instancia self-hosted no los alcanza.

### 4. Soportar PostgreSQL **y** SQLite
Rechazada: obliga a programar contra el mínimo común denominador (sin `SKIP LOCKED`, sin trigram, sin JSONB), duplica el coste de pruebas y garantiza divergencias de dialecto. El coste recae sobre el proyecto, y el beneficio (un contenedor menos) no compensa perder las dos capacidades que el diseño necesita.

## Decision

### 1. PostgreSQL 16+ como única base de datos soportada

La justificación es técnica y se apoya en tres capacidades que el diseño usa de verdad:

1. **Concurrencia multiproceso.** Es consecuencia directa de ADR-0003, no una preferencia. Con API y workers separados, el modelo de un escritor de SQLite deja de servir.
2. **Cola persistente sin broker.** `FOR UPDATE SKIP LOCKED` permite reclamación atómica, heartbeat y expiración. Esto **elimina** un servicio (Redis/RabbitMQ) en lugar de añadirlo: para el self-hoster, Postgres sustituye dos piezas.
3. **Búsqueda difusa indexada.** `pg_trgm` + `unaccent` sostienen el nivel R2 de ADR-0001 (buscar en el catálogo local antes de ir al proveedor). Sin eso, cada resolución tendría que salir a la red, lo que contradice el espíritu de D-02 (comprobar la pool primero).

Complementariamente: índices únicos parciales para las invariantes del owner (D-24: un solo Owner activo), JSONB para payloads de proveedor y `VariantDescriptor`, y `LISTEN/NOTIFY` como transporte interno de eventos en despliegues de un nodo.

**Dónde deja de servir SQLite, dicho explícitamente:** sirve mientras haya un solo proceso, pocos usuarios y ninguna escritura concurrente del worker. Deja de servir en el momento exacto en que la adquisición pasa a un proceso separado con progreso persistido, que es la decisión ya tomada en ADR-0003 por resiliencia. Si el owner prefiriera revertir esa decisión (adquisición dentro del API, cola en memoria), SQLite volvería a ser defendible **a costa de perder la resiliencia de los jobs**. Es un intercambio real y se deja registrado.

**Servicios totales en v1: `melora-api`, `melora-worker`, `postgres`.** Sin Redis, sin broker, sin motor de búsqueda externo, sin almacenamiento de objetos.

**Pruebas:** se ejecutan contra PostgreSQL efímero, no contra SQLite, para evitar divergencia de dialecto.

### 2. Qué vive en la base de datos

| Área | Contenido |
|---|---|
| Identidad | usuarios, hash de contraseña (KDF moderno), permisos y asignaciones, invitaciones (token **hasheado**, caducidad, uso único; categoría `InstanceState`, §2.1), sesiones/dispositivos (D-28), refresh tokens **solo como hash** con familia y estado de rotación (D-26) |
| Catálogo | `track`, `artist`, `album`, `album_track`, `track_artist`, `external_identity`, `artwork` (**metadatos y hash, no bytes**), variante y `variant_key` |
| Matching | `match_candidate_set`, candidatos con score, componentes, banda y razones, decisiones y `normalizer_version`, correcciones administrativas, `track_alias` (merges) |
| Medios | `audio_asset` (`content_sha256` **del fichero publicado**, `storage_ref`, codec, bitrate, sample rate, canales, duración medida, estado), `track_asset` (enlace, `is_primary`, `bound_by`) |
| Adquisición | `acquisition_job`, `job_requester` (**atribución, D-45**), intentos, errores, heartbeat y lease del worker |
| Biblioteca privada | likes, álbumes guardados, follows, playlists, `playlist_item` con orden, origen de importación y estado de resincronización |
| Reproducción | historial, sesiones de reproducción/now playing, `scrobble_outbox` con clave de idempotencia y estado de reintento (D-43) |
| Integraciones | enlace de cuenta por usuario con **material de sesión cifrado** (D-42), estado de sincronización de loved tracks con origen y timestamp (anti-bucles, D-44), salud de proveedores |
| Administración | ajustes de instancia, configuración de proveedores, credenciales de proveedor **cifradas** (D-29), auditoría `audit_event` (ADR-0006 §13), `user_tombstone` (ADR-0006 §13.2) y su posición en el diario, estado de la reconciliación de restauración (§8). Todo `InstanceState` (§2.1, D-85) |
| Caché de proveedor | respuestas normalizadas de búsqueda/artista/álbum con TTL (evita repetir peticiones contra YouTube Music) |

#### 2.1 Clasificación de datos de primer nivel (D-84, D-85)

Todo dato que MeloraServer persiste o cachea, en la base de datos o en disco, pertenece a **una** de las **cuatro** categorías: las tres fijadas por el owner en D-84 más **`InstanceState`**, añadida por **D-85**. Esta clasificación gobierna qué se cachea, cómo caduca, qué entra en backups (D-79), qué consume presupuesto externo (D-64), qué se borra al eliminar un usuario (D-24) y qué se borra al desvincular una cuenta (D-66). **Generaliza** a todo el sistema la separación que ADR-0012 §8 hacía solo para Last.fm.

| Categoría | Qué es | Criterio de pertenencia |
|---|---|---|
| **`ExternalProviderData`** | Lo recibido de un proveedor externo (YouTube Music, Spotify, Last.fm), tal como llega o normalizado sin decisión propia | Su origen es una respuesta de proveedor |
| **`DerivedMeloraData`** | Lo calculado o decidido por Melora: identidad canónica, decisiones de matching, medidas técnicas, derivados de medios, estado técnico de jobs, rankings, readiness, scores, mixes | Su origen es un cálculo o una decisión de Melora |
| **`UserPrivateState`** | Lo privado de cada usuario: cuenta, sesiones, biblioteca (likes, playlists, álbumes guardados, artistas seguidos), historial y actividad, preferencias, solicitudes, vínculos con cuentas externas y sus credenciales | Pertenece a un `user_id` y nace de su acción o de su actividad |
| **`InstanceState`** (D-85) | Lo que pertenece a la instancia como tal: configuración del servidor, invitaciones, credenciales y secretos de instancia, configuración de proveedores, datos de administración, **auditoría** y **tombstones** de borrado (`user_tombstone` y su diario, §8.2) | Existe para operar o gobernar la instancia entera, no para un usuario concreto. **Los datos administrativos de toda la instancia no van en `UserPrivateState`** (D-85), aunque una fila mencione a un usuario como actor, creador u objetivo |

**El ámbito es un eje ortogonal.** La categoría dice **de dónde sale** el dato; el ámbito (**compartido** de instancia o **por usuario**) dice **de quién es**. `UserPrivateState` es siempre por usuario. **`InstanceState` es siempre de instancia.** `ExternalProviderData` y `DerivedMeloraData` pueden tener cualquiera de los dos ámbitos: la caché de búsqueda es externa y compartida, los loved tracks remotos de un usuario son externos y por usuario, el catálogo es derivado y compartido, un mix es derivado y por usuario. **Regla dura: todo dato por usuario lleva `user_id` (§7) y se borra con el usuario, sea cual sea su categoría.** Una fila de `InstanceState` que **menciona** a un usuario no es por eso un dato por usuario: esa mención se trata como fija §2.2 (la auditoría se **seudonimiza** con `pseudonymize_audit`, ADR-0006 §13.3; las invitaciones del usuario se borran). `user_tombstone` **no guarda el `user_id` en claro** (ADR-0006 §13.2), así que tras un borrado ninguna tabla conserva el identificador del usuario eliminado.

**Política por categoría** (reglas por defecto; las excepciones están nombradas en la tabla de frontera):

| | `ExternalProviderData` | `DerivedMeloraData` | `UserPrivateState` | `InstanceState` (D-85) |
|---|---|---|---|---|
| **¿Cacheable? ¿Cómo caduca?** | Sí; por defecto **es caché**. TTL propio, acotado por las cabeceras HTTP del proveedor cuando respetarlas es obligación contractual (Last.fm: se aplica la más restrictiva, ADR-0012 §8), y desalojo LRU bajo presupuesto. Se vuelve a obtener bajo demanda | Si es **regenerable** (derivados de artwork por tamaño, mosaicos, transcodificaciones): caché sin TTL, con desalojo por presupuesto de tamaño o invalidación por clave. Si **no** es regenerable sin coste o sin intervención humana (identidad canónica, decisiones y correcciones de matching, estado técnico de jobs): persistente, sin TTL, con retenciones propias cuando existan (§5) | **Nunca es caché** y nunca se desaloja por presión de almacenamiento. Vive hasta que el usuario lo cambia, hasta su retención específica (sesiones D-26, atribución y lotes D-58, historial UI-Q61, outbox de scrobbles ADR-0012 §4) o hasta que se elimina el usuario | **Nunca es caché.** Caducidad **por almacén** (§2.2): ajustes y configuración sin caducidad; credenciales hasta que se sustituyen, borran o purgan; invitaciones por `expires_at`; **auditoría con retención propia** (ADR-0006 §13.5); tombstones y diario **al menos tanto como el backup restaurable más antiguo** (§8.2) |
| **¿Entra en backups? (§8, D-79)** | **No** mientras sea caché: tabla de caché de proveedor, artwork `temporary_ttl`, `/data/tmp`. **Sí** cuando ha sido promovido a contenido persistente (fronteras F2 y F10) | **Sí** lo que vive en PostgreSQL y no es regenerable. **No** los regenerables en disco: derivados por tamaño, mosaicos (con la condición de ADR-0007 §8.6) y `/data/cache/transcode` | **Sí**, siempre: es irremplazable. Los secretos van cifrados en el volcado y la clave maestra no viaja con él (§6, ADR-0006) | **Sí** lo que vive en PostgreSQL, con los secretos **cifrados y sin el llavero** (§6.1, **confirmada por el owner el 2026-11-19, D-383**). **El Security Reconciliation Journal no vive en el volcado**: vive en su propio volumen y se **exporta junto a** cada backup (§8.2). **Nunca** el llavero ni `/data/toolchain` |
| **¿Consume presupuesto externo? (D-64)** | **Sí, si procede de Last.fm**, sea compartido o por usuario (aviso a 40 MB, objetivo interno de 50 MB, techo externo de 100 MB; ADR-0012 §8). Para YouTube Music y Spotify no existe hoy un presupuesto de datos decidido; su obtención sí queda sujeta a la salud y el backoff de ADR-0002 §6 | **No**, salvo que incorpore literalmente un campo de Last.fm (F1) | **No**, salvo que incorpore literalmente un campo de Last.fm (F1) | **No.** Las credenciales de aplicación de Last.fm son de la instancia, no datos recibidos de Last.fm |
| **Al eliminar un usuario (D-24)** | Se borra lo que es **por usuario** (caché personal de Last.fm, loved tracks remotos, `name`/`subscriber`). Lo **compartido no se toca** | Se borra lo que es **por usuario** (mixes, readiness, perfil agregado). Lo **compartido no se toca**: catálogo, identidades, decisiones, assets y medios de la pool sobreviven (§3) | **Se borra todo**, de forma transaccional, sin referencias colgantes ni sesiones o tokens válidos (D-24, D-84.9) | **No se borra.** La auditoría **se seudonimiza** y conserva su propio reloj de retención (D-85, ADR-0006 §13.3 y §13.5); las invitaciones en que el usuario es creador o consumidor se borran; **se obtiene o crea su `user_tombstone`** y se anexa al diario (§8.2) |
| **Al desvincular una cuenta externa (D-66)** | Se borra lo que es **por usuario** y procede de ese proveedor. La caché compartida no se toca (ADR-0012 §10.7) | Se invalida o se borra lo que es **por usuario** y se alimentaba de ese proveedor (mixes y readiness; ADR-0012 §10.6, ADR-0014). Lo compartido no se toca | Se borra **solo** lo que pertenece al vínculo: credencial o sesión, tokens de vinculación pendientes, estado de sincronización y colas de escritura hacia ese proveedor. **El estado propio de Melora se conserva**: likes, historial y playlists (ADR-0012 §10.8) | **No se toca**, salvo la entrada de auditoría del evento de desvinculación. Las credenciales **de instancia** del proveedor siguen configuradas |

**Asignación de los almacenes de este ADR:**

| Almacén (sección) | Categoría | Ámbito | Nota |
|---|---|---|---|
| Usuarios, hash de contraseña, asignaciones de permisos (§2) | `UserPrivateState` | por usuario | — |
| Sesiones/dispositivos, refresh tokens como hash (§2, §4) | `UserPrivateState` | por usuario | Nunca en caché en claro |
| Invitaciones (§2) | **`InstanceState`** | instancia | F9 resuelta por D-85; caducidad y borrado en §2.2 |
| `track`, `artist`, `album`, `album_track`, `track_artist`, variante y `variant_key` (§2) | `DerivedMeloraData` | compartido | F1 |
| `external_identity` (§2) | `ExternalProviderData` | compartido | F2: persistente |
| Fila `artwork`: hash, estado, `persistence` (§2) | `DerivedMeloraData` | compartido | Los bytes, en F10 |
| `match_candidate_set` y candidatos (§2) | `ExternalProviderData` (el candidato) + `DerivedMeloraData` (score, componentes, banda, razones) | compartido | F3 |
| Decisiones, `normalizer_version`, correcciones administrativas, `track_alias` (§2) | `DerivedMeloraData` | compartido | F4 |
| `audio_asset`, `track_asset` (§2) | `DerivedMeloraData` | compartido | Hash y medidas calculados por Melora |
| `acquisition_job`, intentos, errores, heartbeat, lease (§2, §5) | `DerivedMeloraData` | compartido | Estado técnico: retención propia (D-58) |
| `job_requester`, lotes de descarga, `user_scheduler_state` (§2, §5, ADR-0005) | `UserPrivateState` | por usuario | Atribución y lotes: 30 días (D-58) |
| Likes, álbumes guardados, follows, playlists, `playlist_item` (§2) | `UserPrivateState` | por usuario | — |
| Origen de importación y estado de resincronización (§2) | `UserPrivateState` | por usuario | F5 |
| Historial, sesiones de reproducción/now playing (§2) | `UserPrivateState` | por usuario | Retención UI-Q61 |
| `scrobble_outbox` (§2) | `UserPrivateState` | por usuario | F6; retención propia en ADR-0012 §4 |
| Enlace de cuenta con material de sesión cifrado (§2) | `UserPrivateState` | por usuario | F7 |
| Estado de sincronización de loved tracks (§2) | `UserPrivateState` | por usuario | F8 |
| Salud de proveedores (§2) | `DerivedMeloraData` | compartido | Observación técnica |
| Ajustes de instancia y configuración de proveedores no secreta (§2) | **`InstanceState`** | instancia | F9 resuelta por D-85 |
| Credenciales y secretos de instancia cifrados: cookies y PO tokens de YouTube (D-29), API key y shared secret de Last.fm (D-42) (§2, §6) | **`InstanceState`** | instancia | Cifrados; backups en §6.1 |
| `audit_event` (§2, ADR-0006 §13) | **`InstanceState`** | instancia | Retención propia (ADR-0006 §13.5); **seudonimizada, nunca borrada**, al eliminar un usuario |
| `user_tombstone` (ADR-0006 §13.2) | **`InstanceState`** | instancia | F11. Campos fijados en ADR-0006; **sin `user_id` en claro** |
| `tombstone_journal_entry` y contador `deletion_generation` (§8.2) | **`InstanceState`** | instancia | Posición de cada tombstone en el diario; no añade campos a `user_tombstone` |
| Security Reconciliation Journal, `/data/instance/security-journal/` (§8.2) | **`InstanceState`** | instancia | Fuera del volcado; exportado junto a cada backup |
| Estado de la reconciliación de restauración, `restore_reconciliation` (§8.4) | **`InstanceState`** | instancia | Nunca se da por bueno si llega en un volcado (§8.3) |
| `/data/toolchain/ytdlp/…` y su puntero `current` (ADR-0010 §4.2) | **`InstanceState`** | instancia | Administración de la instancia; sin backup: tras restaurar se usa la versión fijada en la imagen hasta reinstalar |
| Caché de proveedor: tabla + LRU en proceso (§2, §4) | `ExternalProviderData` | compartido | Caché con TTL |
| `/data/media/audio/…` (§3) | `ExternalProviderData` promovido | compartido | F10 |
| `/data/artwork/…/original.<ext>` con `persistence = persistent` (§3, §4) | `ExternalProviderData` promovido | compartido | F10; backup sí (D-79) |
| Artwork con `persistence = temporary_ttl` (§4) | `ExternalProviderData` | compartido | Caché: TTL (D-59), sin backup |
| `/data/artwork/…/<size>.webp` y `/data/media/generated/mosaic/…` (§3, §4) | `DerivedMeloraData` | compartido | Regenerables; sin backup (mosaicos, con condición) |
| `/data/cache/transcode/…` (§3, §4) | `DerivedMeloraData` | compartido | Regenerable; sin backup |
| `/data/tmp/jobs/<job_id>/…` (§3, §4) | `ExternalProviderData` | compartido | Transitorio; nunca en backup |

Los almacenes definidos en otros ADR usan esta misma taxonomía: en ADR-0014 §3, `personalization_profile` es `ExternalProviderData` por usuario en sus campos copiados de Last.fm, `similar_graph_cache` es `ExternalProviderData` compartido, `personalization_readiness` y `mix`/`mix_item` son `DerivedMeloraData` por usuario, y los candidatos diferidos son `ExternalProviderData` por usuario. ADR-0012 §8 conserva su nomenclatura A/B/C con la equivalencia escrita allí. La auditoría y `user_tombstone` de ADR-0006 §13 y las invitaciones de ADR-0006 §7 son `InstanceState` (D-85).

**Casos frontera:**

| # | Caso | Regla |
|---|---|---|
| **F1** | **Campo copiado literalmente de una respuesta de proveedor dentro de una tabla propia** | La **columna** hereda la categoría de su origen, y la fila se trata con la política **más restrictiva** de sus columnas: ante la duda, `ExternalProviderData` (mismo criterio que ADR-0012 §8). **Excepción nombrada:** los metadatos del catálogo canónico (título, artistas, duración) adoptados tras un mapeo confirmado (`ConfirmedCanonicalMapping`, D-84.3) son `DerivedMeloraData` persistente aunque su texto coincida con el del proveedor, porque son el resultado de la decisión de identidad de Melora y no caducan. El payload crudo del proveedor guardado junto a ellos (JSONB) sigue siendo `ExternalProviderData`. **Last.fm no admite esa excepción**: un campo literal suyo (`name`, `url`, `mbid`) sigue siendo `ExternalProviderData` y cuenta para D-64 en cualquier tabla. La excepción clasifica ciclo de vida; **no es una interpretación de los términos** de YouTube Music ni de Spotify [SUPOSICIÓN] |
| **F2** | `external_identity` | El identificador lo emite el proveedor (`ExternalProviderData`), pero es la memoria de identidad del catálogo: **persistente, sin TTL, en el backup**, fuera de D-64 salvo que sea un identificador de Last.fm, y nunca se borra con un usuario |
| **F3** | Candidatos de matching | Mezclan hechos del proveedor y cálculo propio en la misma fila. Siguen la retención de candidatos resueltos (abierta, "Qué queda abierto" 3). Un `CandidateMatch` **no** es un `ConfirmedCanonicalMapping` (D-84.3) y no activa la excepción de F1 |
| **F4** | Elección de un usuario en "Needs your pick" | La acción es de un usuario, pero su resultado (el mapeo confirmado) es `DerivedMeloraData` **compartido**. La fila compartida no puede depender del `user_id` para su integridad: si se conserva quién eligió, esa relación es `UserPrivateState` y se borra con el usuario |
| **F5** | Origen de importación de una playlist | Contiene identificadores del proveedor (URL o ID de Spotify), pero registra una acción del usuario: `UserPrivateState`. No es caché y no caduca por TTL |
| **F6** | `scrobble_outbox` | Contiene nombres de artista y pista con la forma que espera Last.fm, pero se construye desde la identidad canónica y desde reproducciones locales: `UserPrivateState`, fuera de D-64 (ADR-0012 §8, categoría B). Tiene su **propia** retención (ADR-0012 §4), independiente de la de atribución de D-58 |
| **F7** | `session_key` de Last.fm | La emite el proveedor, pero es una credencial del usuario: `UserPrivateState` con tratamiento de secreto (§6). Nunca es caché y se borra al desvincular. En cambio, `name` y `subscriber`, que llegan en la misma respuesta, **sí** son `ExternalProviderData` por usuario y cuentan para D-64 (ADR-0012 §8) |
| **F8** | Estado de sincronización de loved tracks | `last_known_remote_state` refleja Last.fm, pero expresado sobre identificadores propios: `UserPrivateState` (ADR-0012 §8, categoría B). El conjunto remoto `(artista, pista, uts)` es `ExternalProviderData` por usuario y sí cuenta para D-64 |
| **F9** | Invitaciones, ajustes de instancia, credenciales de proveedor de la instancia y auditoría administrativa | **RESUELTO por D-85 (2026-09-15).** Son **`InstanceState`**: no se reciben de un proveedor, no los calcula Melora y no son privados de un usuario, sino datos de la instancia. **No** van en `UserPrivateState` aunque mencionen a un usuario. Política en §2.2: entran en el backup (secretos cifrados y sin el llavero, §6.1), no se borran al eliminar un usuario, las invitaciones del usuario eliminado se borran y **las entradas de auditoría cuyo actor u objetivo es un usuario eliminado se seudonimizan** (ADR-0006 §13.3), con retención propia (ADR-0006 §13.5). Rastro: la versión anterior de esta fila dejaba la clasificación y el destino de la auditoría abiertos ("Qué queda abierto" 8, ahora cerrado) |
| **F10** | Bytes de audio y originales de artwork persistentes | Llegan de un proveedor (`ExternalProviderData`), pero una vez publicados son contenido de la pool: **persistentes, en el backup, fuera de D-64 y nunca borrados con un usuario**. Un remux de ingesta no cambia su categoría, porque conserva la misma esencia (D-69); solo cambia su hash y, por tanto, su ruta (§3) |
| **F11** | `user_tombstone` y su diario (§8.2) | Nacen del borrado de un usuario, pero no son datos **del** usuario: son la memoria de la instancia de que ese usuario **no debe volver** y de su seudónimo. `InstanceState`. Guardan `subject_digest = HMAC-SHA256(k_tombstone, user_id)` y un seudónimo aleatorio, **nunca el `user_id` en claro** ni datos personales (ADR-0006 §13.2). No se borran con el usuario ni con la retención de la auditoría: borrarlos anularía D-86 |

#### 2.2 `InstanceState`: backups, caducidad y eliminación de usuarios (D-85)

| Almacén | ¿Entra en el backup? | Caducidad | Al eliminar un usuario (D-24) |
|---|---|---|---|
| Ajustes de instancia | **Sí** | Sin caducidad; cambian por acción administrativa auditada | No se tocan. Quién los cambió consta en la auditoría, no en el ajuste |
| Configuración de proveedores no secreta | **Sí** | Sin caducidad | No se toca |
| Credenciales y secretos de instancia | **Sí, cifrados y sin el llavero** (§6.1, **confirmada por el owner el 2026-11-19, D-383**) | Hasta que se sustituyen o se borran, o hasta la purga de Last.fm de ADR-0012 §10 (ToS 9.3) | No se tocan |
| Invitaciones | **Sí** (solo el hash del token, ADR-0006 §7) | `expires_at` (ADR-0006 §7). Las filas **terminales** (usadas, caducadas o revocadas) se purgan a los **30 días** (**D-92**, resuelta el 2026-09-15; la marca `[PROPUESTA]` era obsoleta, retirada el 2026-11-19), configurable: no aportan nada que no esté ya en la auditoría | **Se borran todas las filas en que el usuario es creador o consumidor**, en cualquier estado. La traza de que existieron queda solo en la auditoría seudonimizada. Esto **amplía** ADR-0006 §3, que hoy solo borra las pendientes (cambio reportado a ese ADR) |
| `audit_event` | **Sí** | **Retención propia**, definida en ADR-0006 §13.5: `audit.retention_days`, propuesta de 730 días con mínimo duro de 180 [PROPUESTA, ADR-0006], y regla de que acortarla nunca acorta entradas ya escritas | **No se borra: se seudonimiza** con `pseudonymize_audit` (ADR-0006 §13.3), que es idempotente y reaplicable tras restaurar (§8.5). Las entradas seudonimizadas siguen el mismo reloj que las demás |
| `user_tombstone` (BD), `tombstone_journal_entry` y diario (§8.2) | BD: **sí**, dentro del volcado. Diario: **fuera** del volcado, **exportado junto a** cada backup | **Al menos tanto como el backup restaurable más antiguo** (§8.2); en v1, sin caducidad. La retención de la auditoría **no** los borra (ADR-0006 §13.5) | Se obtiene o crea el tombstone y se anexa un registro al diario |
| `restore_reconciliation` (§8.4) | Sí, como parte del volcado, pero **nunca se confía** en el valor restaurado (§8.3) | Se sobrescribe en cada reconciliación | — |
| `/data/toolchain` (ADR-0010 §4.2) | **No** | Gestionado por ADR-0010 §4.2 | — |

**Retención de la auditoría (D-85).** Es **propia e independiente** de las de `UserPrivateState` (sesiones D-26, atribución y lotes D-58, historial UI-Q61, outbox ADR-0012 §4): eliminar un usuario no la acorta ni la alarga, y ninguna de esas retenciones la gobierna. El mecanismo, los valores propuestos, el permiso para cambiarla y la purga los fija ADR-0006 §13.5; este ADR no los redefine. Tras una reconciliación de restauración se aplica esa misma retención a las filas restauradas (ADR-0006 §13.4, requisito 4; §8.4 paso 6).

### 3. Qué vive en el sistema de ficheros

**El audio y el artwork nunca se guardan en PostgreSQL** (D-39, D-41). La base de datos guarda referencia, hash y metadatos; los bytes viven en disco.

```
/data/media/audio/<sha256[0:2]>/<sha256[2:4]>/<sha256>.<ext>    # direccionado por el sha256 del fichero publicado
/data/artwork/<hash[0:2]>/<hash>/original.<ext>
/data/artwork/<hash[0:2]>/<hash>/<size>.webp              # derivados por tamaño
/data/media/generated/mosaic/<mosaic_key>.webp                  # mosaicos de playlist/mix (D-41)
/data/cache/transcode/<asset_sha256>/<perfil>.<ext>             # caché de transcodificación (D-39)
/data/tmp/jobs/<job_id>/…                                       # descargas en curso
/data/instance/security-journal/journal.jsonl                   # Security Reconciliation Journal (D-86, D-88, §8.2); volumen propio, nunca destino de una restauración
/data/instance/restore-pending                                  # marcador de restauración pendiente (§8.3)
```

Motivos: el direccionamiento por contenido implementa la deduplicación de bytes de ADR-0001 §8 (solo de bytes idénticos) sin ninguna lógica extra; el layout no depende de "Artista - Título" (que Downtify usa y que no vale para una pool global compartida); el nombre no revela nada del catálogo; y el sistema de ficheros es mucho mejor que una BD sirviendo rangos de ficheros grandes.

**Hash, ruta e identidad (D-69, D-84.5; desarrollo completo en ADR-0008 §4.6.2):**
- `audio_asset.content_sha256` se calcula **sobre el fichero publicado**, es decir, después del remux de ingesta si lo hubo, y **nunca** sobre los bytes crudos descargados. La ruta del audio en la pool deriva de ese hash y de nada más.
- **Un remux cambia los bytes y, por tanto, el hash: produce otra ruta.** Un fichero publicado no se reescribe en su sitio. Si alguna vez se remuxeara un asset ya publicado (caso que hoy no se contempla), sería un asset nuevo, con hash nuevo, en una ruta nueva y publicado de forma atómica (ADR-0008 §4.6.2, regla 4).
- **La ruta no identifica la pista.** Dos rutas distintas pueden contener la misma pista con la misma variante, por ejemplo dos remuxes no idénticos de la misma esencia. La deduplicación funcional es **`track_id + variant_key`** (ADR-0001 §8 y §5 de este ADR); el hash solo deduplica bytes idénticos. Ningún componente puede deducir qué pista es a partir de una ruta o de un hash, ni usar el hash como criterio de deduplicación de catálogo: eso contradiría D-69 y exigiría un ADR nuevo (ADR-0008 §4.6.2).
- Un duplicado de bytes ocasional es desperdicio de disco que la reconciliación detecta, no un fallo de identidad.

**Reglas de integridad:**
- La BD es la fuente de verdad de identidad y estado; el disco es la fuente de los bytes.
- Publicación atómica: descarga en `/data/tmp`, validación, `rename` al layout definitivo, y solo entonces `state = available`. Un asset a medias nunca es visible.
- Un job de reconciliación marca `missing` los assets cuyo fichero no está, en vez de borrar filas de catálogo (la identidad y los datos privados sobreviven y la pista puede volver a adquirirse). **No confundir** con la *reconciliación de restauración* de §8.4, que es otra operación.
- Borrar un usuario (D-24) **nunca** borra medios de la pool.
- Los directorios de medios se pueden montar en un volumen distinto; no se asume que estén en el mismo disco que Postgres.
- `/data/instance` es un **volumen propio**, distinto del de PostgreSQL, del de medios y del de caché (ADR-0010 §3.2). Ninguna restauración lo sobrescribe (§8.2). **No** aloja el llavero (§6.1). Requiere un sistema de ficheros local con bloqueo de fichero POSIX fiable **[SUPOSICIÓN: verificar en los volúmenes Docker objetivo]**; NFS y SMB no se soportan para este volumen.

### 4. Caché y almacenamiento temporal

| Capa | Dónde | Política |
|---|---|---|
| Respuestas de proveedor (búsqueda, artista, álbum) | Tabla de caché en Postgres + LRU en proceso | TTL corto; se purga con el scheduler |
| Artwork de resultados de búsqueda | Filesystem, `artwork.persistence = temporary_ttl` | TTL; **promoción a persistente** cuando la pista entra en el catálogo o en la biblioteca de alguien (D-41) |
| Artwork de catálogo, de pistas descargadas | Filesystem, `persistent` | Sin caducidad; se recolecta cuando nadie lo referencia |
| Mosaicos de playlist/mix | Filesystem, regenerable | Determinista por composición; se invalida al cambiar las primeras portadas (D-41) |
| Transcodificaciones | `/data/cache/transcode` | Caché con presupuesto de tamaño y desalojo LRU; **derivado, nunca fuente de verdad**; puede borrarse entera sin pérdida |
| Scratch de jobs | `/data/tmp/jobs/<job_id>` | Se limpia al terminar o fallar, y al arrancar el worker |
| Sesión/tokens | Solo Postgres (hasheados) | Nunca en caché en claro |

No hay caché distribuida: con un nodo, la LRU en proceso más las tablas de caché bastan, y evitan un servicio más.

La categoría de cada capa (§2.1) está en la tabla de asignación: solo `ExternalProviderData` y `DerivedMeloraData` regenerable pueden ser caché; `UserPrivateState` e `InstanceState` nunca lo son.

### 5. Cola de trabajos

Tabla `acquisition_job` con: estado (`requested → resolving → queued → downloading → validating → available | failed | cancelled`, alineado con `server.md`), prioridad, `attempts`, `next_attempt_at`, `locked_by`, `lease_expires_at`, motivo de fallo.

- Reclamación: `SELECT … WHERE state='queued' AND next_attempt_at <= now() ORDER BY priority, created_at FOR UPDATE SKIP LOCKED LIMIT n`. La reclamación exige además que la **compuerta de restauración** esté abierta (§8.3, ADR-0010 §3.3): con una reconciliación pendiente no se reclama nada.
- Lease con heartbeat: si un worker muere, el lease expira y el job vuelve a la cola.
- **Convergencia:** índice único parcial sobre `(track_id, variant_key)` para jobs activos ⇒ una petición concurrente se asocia como `job_requester` en vez de crear un job nuevo (D-09, D-34).
- Cancelar = borrar el `job_requester` del que cancela; si no queda ninguno, el job se cancela (D-35).
- Retención de jobs terminados y de la **atribución** (D-45, **concretada por D-58**; sustituye al valor de arranque de 90 días que proponía la versión anterior de este ADR): la atribución (`job_requester`) y los lotes de descarga caducan a los **30 días** tras el estado terminal, configurable por el Owner; el **estado técnico** del job tiene una retención propia e independiente. El detalle está en ADR-0005 §14. **Ninguna de esas dos retenciones gobierna el outbox de scrobbles**, que tiene su propio reloj (ADR-0012 §4).

### 6. Secretos en reposo

- Contraseñas: KDF moderno con parámetros configurables (algoritmo concreto en ADR-0006). **Nunca** reversible.
- Refresh tokens e invitaciones: solo hash; el valor en claro existe únicamente en tránsito.
- Credenciales de instancia (cookies/PO tokens de YouTube, D-29) y material de sesión de Last.fm por usuario (D-42): cifrado autenticado (AEAD) por campo, con clave derivada de un secreto de despliegue (`MELORA_SECRET_KEY` o fichero de clave), separados por ámbito (instancia frente a usuario).
- La gestión y rotación de esa clave maestra queda **explícitamente diferida** por D-29 ("la arquitectura decidirá después cómo se guarda y se gestiona la clave"); se cierra en ADR-0006.
- Redacción obligatoria en logs; ningún secreto se devuelve al cliente después de guardarse: solo estados.

#### 6.1 Secretos de instancia en los backups y supervivencia del llavero — **CONFIRMADA POR EL OWNER (2026-11-19, D-383)**

> **Confirmación.** La opción A queda confirmada por el owner el **2026-11-19**, con su coste dicho delante:
> perder el llavero deja los secretos sin descifrar y los tombstones **inservibles para siempre**, y el servidor
> no arranca tras una restauración sin la `digest_key_version` vigente (señal **S5** de §8.3, fallo cerrado
> deliberado). **La opción C queda cerrada**, y no se reabre porque Melora pase a gestionar las copias (D-382).

El dilema es real y no tiene solución gratuita: un backup de secretos cifrados **sin** la clave no permite restaurarlos, y un backup **con** la clave junto a los datos anula el cifrado, porque quien obtiene el artefacto obtiene ambas cosas. Y desde D-86 hay una exigencia más: el llavero contiene, por derivación, **`k_tombstone`** (ADR-0006 §10), sin la cual la reconciliación de restauración **falla cerrada** y el servidor no arranca (ADR-0006 §13.4, requisito 3). El llavero, por tanto, **tiene que sobrevivir a la restauración igual que el diario**, pero sin viajar con los backups.

| Opción | Qué implica | Valoración |
|---|---|---|
| **A. Ciphertext en el volcado; llavero fuera de todo backup, conservado aparte** | El volcado lleva los campos cifrados tal cual. El llavero vive fuera de cualquier volumen que una restauración sobrescriba, y el operador guarda una copia **por un canal y un soporte distintos** de los backups | **Elegida.** Es la única que conserva el cifrado, permite restaurar los secretos y mantiene disponible `k_tombstone` |
| B. Excluir las columnas cifradas del volcado | Tras restaurar siempre hay que reconfigurar credenciales y revincular Last.fm | Rechazada: un `pg_dump` delegado al anfitrión (UI-Q66) no excluye columnas sin herramientas propias, pierde secretos que la opción A conserva y **no resuelve** la necesidad de `k_tombstone` |
| C. Incluir el llavero en el backup, envuelto con una frase de paso del operador | La frase de paso es otro secreto que hay que custodiar aparte: no ahorra custodia y añade criptografía propia que mantener | Rechazada en v1; se puede revisitar si Melora gestiona backups (UI-Q66) |
| D. Llavero junto a los datos | Anula el cifrado y, con el diario exportado al lado, permitiría re-enlazar seudónimo e identidad con un solo artefacto (ADR-0006, Consequences) | **Rechazada** |

**Reglas de la opción A:**
1. **Ningún artefacto de backup de Melora contiene el llavero ni la clave maestra.** El backup de ficheros cubre `/data/media`, los originales persistentes del volumen `artwork` (`/data/artwork/**/original.*`, D-253) y la exportación del diario (§8.1), **nunca la raíz `/data` entera**.
2. **Dónde vive el llavero:** en el fichero montado de `MELORA_SECRET_KEY_FILE` (ADR-0010 §3.2), en una ruta del anfitrión **fuera** de `pgdata`, `media`, `cache` e `instance`. Hoy ADR-0006 §10 genera por defecto `/data/secret.key` si no hay clave: esa ubicación queda dentro de `/data`, donde un backup ingenuo del volumen la metería junto a los datos. Se reporta a ADR-0006 para que el valor por defecto quede fuera de toda ruta respaldada o restaurada.
3. **La restauración nunca sustituye el llavero vivo.** Si se pierde, se recupera de la copia del operador, **no** de un backup. Cada rotación obliga a refrescar esa copia.
4. **Generar una clave nueva sin avisar rompe D-86:** si la base de datos ya contiene tombstones o ciphertexts, la ausencia del llavero en un arranque que no es el primero debe **fallar cerrado** en lugar de generar otra clave; una clave nueva haría inservibles los `digest_key_version` existentes. Cambio reportado a ADR-0006 §10.
5. El **manifiesto** de cada backup registra qué `key_version` y qué `digest_key_version` necesita, **nunca las claves**, para que el operador sepa qué versiones del llavero debe conservar.
6. **Ninguna versión del llavero se destruye mientras un backup retenido la necesite**, y las de `k_tombstone` referenciadas por algún tombstone **no se retiran nunca** (ADR-0006 §10). Esto amplía la rotación de ADR-0006 §10, que para los ciphertexts solo mira la base de datos viva. Cambio reportado.
7. **Restaurar sin el llavero correcto:**
   - si el diario no contiene tombstones que la reconciliación necesite aplicar o verificar, los campos que no se puedan descifrar pasan a `needs_update` (ADR-0006 §10): se reintroducen las credenciales de instancia y los usuarios revinculan Last.fm. Degradación funcional, no fallo de seguridad;
   - si hay tombstones y falta su `digest_key_version`, **fallo cerrado**: el servidor no arranca (ADR-0006 §13.4, requisito 3). La recuperación manual es el residuo 12 de ADR-0006.
8. El Security Reconciliation Journal (§8.2) **no contiene secretos** y **sí** viaja junto a los backups; nunca comparte ruta con el llavero.

### 7. Migraciones y despliegue de esquema

- Migraciones versionadas, **hacia delante**, en el repositorio, revisables en diff.
- Se aplican en un paso explícito con bloqueo de aviso (advisory lock, clave 1 del registro canónico `docs/specifications/advisory-lock-keys.md`) para que N procesos `api` no compitan; los workers no migran.
- Prohibido el patrón de Downtify (`ALTER TABLE` envuelto en try/except, `monitor.py`).
- Toda tabla de datos por usuario, sea cual sea su categoría de §2.1, lleva `user_id` (directo o por cadena de propiedad) y su índice, para que el aislamiento de D-03 y el borrado de D-24 sean verificables con pruebas.
- **Registro de tablas por usuario (D-86).** Las tablas con `user_id` se declaran en un registro único del esquema, que usan tres consumidores: la prueba de aislamiento de D-03, la prueba de borrado de D-24 y el **paso de verificación de la reconciliación de restauración** (§8.4, paso 7). Una tabla por usuario que no esté en el registro hace fallar la build. `audit_event` se verifica aparte, por seudonimización (sus columnas `actor_user_id` y `target_user_id` quedan a `null`, ADR-0006 §13.3); `user_tombstone` no tiene `user_id` y no necesita excepción.

  **Enmienda 2026-11-13 (M24d S1a-bis).** El registro tiene ahora **dos listas**, y la build sigue fallando si una
  columna `user_id` del esquema no está en ninguna: `USER_SCOPED_TABLES`, que la rutina de borrado recorre
  explícitamente **como `melora_app`**, y `CASCADE_DELETED_USER_TABLES`, cuyas filas mueren por la cascada de su FK
  hacia `app_user`. La exención existe porque el recorrido explícito necesita `DELETE` **y `SELECT` sobre la columna
  del `WHERE`**, y hay tablas a las que la app no puede tener lectura sin romper el aislamiento: hoy,
  `catalog_merge_moved_row` (ADR-0043), donde conviven filas privadas de varias cuentas. Una exención no se declara
  sola: exige una prueba de que la FK es de una sola columna, desde la columna declarada, con
  `confdeltype = 'c'`, y otra de que al borrar una cuenta sus filas quedan en cero. **Los dos consumidores de
  lectura —la prueba de aislamiento de D-03 y la verificación de §8.4 paso 7— recorren la unión de las dos listas**,
  no solo la primera; el consumidor de borrado recorre solo la primera, porque la segunda ya se borró.
- Convención de claves: UUID opacos para entidades expuestas por la API; nada de ids secuenciales que revelen el tamaño del catálogo o el ritmo de descargas (D-23, D-47). Los UUID de usuario **nunca se reutilizan**: es lo que permite que un `subject_digest` identifique sin ambigüedad a quien no debe volver (§8.2).

#### 7.1 Roles de base de datos (cierra la parte de roles del residuo 11 de ADR-0006)

ADR-0006 §13.6 exige que la aplicación no pueda desactivar los disparadores que hacen *append-only* la auditoría. Se consigue separando propietario y usuario del esquema:

| Rol | Quién lo usa | Privilegios |
|---|---|---|
| `melora_owner` | **Solo** el paso de migraciones de `api` (ADR-0010 §3.3), bajo la clave 1 | Propietario del esquema, las tablas y los disparadores. Es el único que puede `ALTER TABLE … DISABLE TRIGGER`. No es superusuario |
| `melora_app` | `api` en servicio y el bootstrap del Owner. **No** la reconciliación de restauración: la ejecuta el propietario, por la enmienda de §8.4 (M25 P4) | DML sobre sus tablas; **no** es propietario de ninguna; **sin** `TRUNCATE` sobre `audit_event` (el `TRUNCATE` no dispara disparadores de fila); sin `TRIGGER` ni `ALTER`; no superusuario, así que tampoco puede fijar `session_replication_role` para saltarse disparadores. El disparador de ADR-0006 §13.6 limita sus `UPDATE` y `DELETE` sobre `audit_event` |
| `melora_worker` | `worker` | Sin acceso a las tablas privadas (ADR-0010 §2.3). Lectura de `restore_reconciliation` y de `deletion_generation` para la compuerta (§8.3). Sobre `audit_event`, solo `INSERT` y el `DELETE` que el disparador admita para la purga por retención (ADR-0006 §13.5), sin `UPDATE` |

Las credenciales de `melora_owner` solo las recibe la fase de preparación de `api` (ADR-0010 §3.3), que las descarta antes de lanzar Uvicorn. Como ambas viven en el mismo contenedor, la separación protege frente a fallos y abusos **de la aplicación** (inyección SQL, código defectuoso), no frente a quien controla el contenedor o el anfitrión, que ADR-0006 §13.6 deja fuera del modelo de amenaza. La restauración de un volcado la ejecuta el operador con un rol privilegiado, también fuera de este modelo.

### 8. Backup y recuperación

> **Nombres reales de la implementación (enmienda, 2026-11-21).** Todo §8 y la fila de `melora_worker` en §7.2 usan
> el vocabulario con el que se escribió la decisión. ADR-0039 §6 renombró dos piezas y la ruta cambió, así que lo que
> hay implementado es esto, y es lo que vale al leer código:
>
> | En este ADR | En la implementación |
> |---|---|
> | contador `deletion_generation` | columna `journal_generation` de la fila única `security_journal_state` |
> | `tombstone_journal_entry` | `security_journal_entry` |
> | `/data/instance/security-journal/journal.jsonl` | `/data/instance/journal.jsonl` |
>
> No se reescribe el texto de abajo a propósito: un ADR es el registro de una decisión y conviene que se lea como se
> tomó. Esta tabla es lo que evita que el lector busque una columna que no existe. Cierra el punto 7 del catálogo de
> divergencias de ADR-0044 y el hallazgo BAJA-6 de la auditoría de M25 P4.

#### 8.1 Qué entra en el backup

- **Tres artefactos más un manifiesto:** volcado lógico de Postgres, copia del árbol `/data/media` **más los originales persistentes del volumen `artwork`** (`/data/artwork/**/original.*`, sin los `<perfil>.webp`; D-253), y **exportación del Security Reconciliation Journal** (§8.2), acotados por la categoría de §2.1 y por D-79. El manifiesto registra la instancia (`instance_id`), la generación de borrado máxima contenida en el volcado y las `key_version` y `digest_key_version` requeridas (§6.1). **El llavero no forma parte de ningún artefacto** (§6.1).
- **Entra en el backup:** todo `UserPrivateState`; el `DerivedMeloraData` que vive en PostgreSQL y no es regenerable; el `ExternalProviderData` promovido a contenido persistente (`external_identity`, audio de la pool y originales de artwork `persistent`, D-79); el **`InstanceState` que vive en PostgreSQL** (ajustes, configuración de proveedores, invitaciones como hash, `audit_event`, `user_tombstone`, `tombstone_journal_entry`). Los secretos van cifrados y el llavero se conserva por separado (§6.1, ADR-0006).
- **No entra en el backup:** los datos de la tabla de caché de proveedor, el artwork `temporary_ttl`, los derivados por tamaño, los mosaicos regenerables **mientras sus componentes sean persistentes** (condición verificable de ADR-0007 §8.6), `/data/cache`, `/data/tmp`, `/data/toolchain` y el llavero.
- > **Dos correcciones pendientes de enmienda, anotadas aquí para que nadie implemente desde este párrafo**
  > (ADR-0044, «lo que este ADR reporta a ADR-0004», puntos 11 y 12; la enmienda formal va cuando M25 cierre):
  > **(a)** los **datos** de `session`, `refresh_token`, `credential_reset`, `invitation` y `lastfm_link_pending`
  > **no entran** en el volcado, sólo su estructura (**D-389**, 2026-11-20; la quinta, **D-390**; `lastfm_link` sí
  > entra), así que «todo `UserPrivateState`» y «invitaciones como
  > hash» tienen esa excepción. **(b)** el manifiesto registra **conjuntos** de versiones requeridas, no dos
  > escalares: la regla 6 de §6.1 no se puede cumplir con un escalar en cuanto una rotación deja filas en dos
  > versiones.
- Se documenta que restaurar la BD sin los medios deja assets en `missing`, recuperable volviendo a adquirirlos; y que restaurar medios sin BD **no** reconstruye la identidad (los nombres son hashes del fichero publicado, no identidades de pista).
- Restaurar un volcado anterior a la eliminación de un usuario **reintroduciría** su `UserPrivateState` y su identidad real en la auditoría. La versión anterior de este ADR lo dejaba abierto ("Qué queda abierto" 9); **D-86 lo cierra**: el restore normal **no resucita** cuentas, con el mecanismo de §8.2–§8.7.

#### 8.2 Diario de tombstones: dónde vive y por qué sobrevive (D-86)

**El problema, sin magia.** Día 1: el backup contiene al usuario A. Día 5: se elimina A. Día 10: se restaura el backup del día 1. Un tombstone guardado **solo** en PostgreSQL vuelve atrás con el volcado y **no puede** saber que A se eliminó el día 5. Un tombstone solo protege si **sobrevive con independencia del backup restaurado** (ADR-0006 §13.4, requisito 1).

**Alternativas evaluadas para la copia autoritativa:**

| Opción | ¿Sobrevive a restaurar el volcado? | Valoración |
|---|---|---|
| Solo `user_tombstone` en PostgreSQL | **No**: se restaura con el volcado | Insuficiente por sí sola; se conserva como **espejo transaccional** |
| Dentro de `/data/media` | **No** si también se restauran los medios; mezcla datos de identidad con bytes de la pool | Rechazada |
| Junto al llavero | Sí, pero el diario debe viajar con los backups y el llavero no (§6.1); juntos permitirían re-enlazar seudónimo e identidad | Rechazada |
| Servicio externo o almacenamiento remoto | Sí | Rechazada en v1: un servicio más, contra §1 |
| **Diario append-only en un volumen propio (`/data/instance`), fuera del volcado, que ninguna restauración sobrescribe, y exportado junto a cada backup** | **Sí** | **Elegida** |

**Decisión.**
- **Copia autoritativa:** `/data/instance/security-journal/journal.jsonl`, en el volumen `instance` (ADR-0010 §3.2), distinto de `pgdata`, `media` y `cache`, y distinto de la ruta del llavero. **Por qué sobrevive:** la restauración de Melora sustituye exactamente dos cosas, la base de datos y el árbol `/data/media`; el volumen `instance` **no es destino de ninguna restauración**, y el procedimiento documentado, tanto gestionado por Melora como delegado al anfitrión (UI-Q66), lo prohíbe expresamente. Se recomienda ubicarlo en un disco distinto del de PostgreSQL.
- **Espejo en la base de datos:** `user_tombstone`, **con los campos que fija ADR-0006 §13.2 y sin añadir ninguno**, más dos piezas propias de este ADR: `tombstone_journal_entry(generation PK, tombstone_id → user_tombstone.id, journaled_at)` y un contador `deletion_generation` en una fila única de instancia. Es el registro transaccional del borrado; **no** es la garantía frente a la restauración.
- **Exportación:** cada backup incluye una copia del diario (§8.1). Su papel es la recuperación ante la pérdida del volumen `instance`, no la restauración normal. **Las exportaciones de backups más recientes conocen borrados posteriores a volcados más antiguos**: al restaurar un volcado viejo tras perder el volumen, conviene aportar el diario del backup **más reciente** disponible.
- **Vida del diario: al menos tanto como el backup restaurable más antiguo.** Un registro de borrado es necesario mientras exista algún backup restaurable **anterior** a ese borrado. Con backups delegados al anfitrión Melora no sabe cuál es el más antiguo, así que **en v1 el diario no caduca**. Cada registro ocupa del orden de 300 bytes. La compactación solo sería admisible si Melora gestionara los backups y su retención (UI-Q66).

**Formato mínimo** (JSON Lines, un registro por línea). Los campos del tombstone se copian **tal cual** de `user_tombstone` (ADR-0006 §13.2) y no se redefinen; el diario solo añade versión de formato, tipo, instancia, generación y suma de control. **Sin `user_id` en claro, nombre, email, username, rol ni ningún otro dato personal.**

```
{"v":1,"kind":"journal_initialized","instance_id":"<uuid>","generation":0,"at":"<RFC 3339 UTC>","sha256":"<hex>"}
{"v":1,"kind":"user_deleted","instance_id":"<uuid>","generation":42,
 "tombstone":{"id":"<id>","subject_digest":"<hex>","digest_key_version":<n>,"pseudonym":"deleted-user:<base32>","deleted_at":"<RFC 3339 UTC>"},
 "sha256":"<hex>"}
{"v":1,"kind":"tombstones_overridden","instance_id":"<uuid>","generation":57,"subject_digests":["<hex>","…"],"at":"<RFC 3339 UTC>","sha256":"<hex>"}
```

(Cada registro ocupa una sola línea; el salto del segundo ejemplo es solo de legibilidad.)

- El registro lleva el **seudónimo**, no solo el digest: sin él, la reconciliación tendría que generar uno nuevo y el seudónimo dejaría de ser estable (ADR-0006 §13.3). Es aleatorio y no contiene datos personales.
- `subject_digest` solo se puede comparar con un `user_id` **teniendo `k_tombstone`**; una exportación del diario sin el llavero no permite re-enlazar identidades.
- `generation` es un entero **monótono de la instancia**, que no retrocede con una restauración (abajo). **Todo orden se decide por generación**, nunca por `deleted_at`, que es informativo: los relojes mienten.
- `sha256` es la suma del registro sin ese campo. Detecta escrituras rotas y corrupción; **no** pretende detectar manipulación por quien controla el anfitrión, que es de confianza.
- `instance_id` impide aplicar el diario de otra instancia.
- Un usuario resucitado y eliminado de nuevo recibe un registro `user_deleted` **nuevo**, con generación mayor y **el mismo tombstone** (ADR-0006 §13.3, `ON CONFLICT DO NOTHING`).
- `tombstones_overridden` solo lo escribe la restauración histórica peligrosa (§8.6).
- Tipos adicionales, como la desvinculación de Last.fm o la purga de ToS 9.3, **no están decididos** ("Qué queda abierto" 12).

**Escritura en un borrado normal (D-24):**
1. **Verificación previa** de que el diario es escribible y de que `k_tombstone` está disponible. Si no, el borrado **no empieza** y se informa del motivo.
2. **Transacción en PostgreSQL**, con el orden interno que fija ADR-0006 §13.3 (entrada `users.delete` → obtener o crear el tombstone → `pseudonymize_audit` → borrar `UserPrivateState` y la fila del usuario), más: incrementar `deletion_generation` → G (la fila única serializa los borrados, que son raros) e insertar `tombstone_journal_entry(G, tombstone_id, journaled_at = NULL)`; commit.
3. **Anexar** el registro al diario con bloqueo exclusivo de fichero, `O_APPEND` y `fsync`.
4. Marcar `journaled_at`.
5. El borrado se da por completado ante el administrador **solo tras el paso 3**. Si el paso 3 falla después de haber pasado el 1, el borrado ya es irreversible: se eleva una **alarma de salud** en Administración y `api` reintenta el anexado en bucle y en cada arranque.

**Ventana residual, dicha con honestidad:** entre el commit (2) y el anexado (3) hay milisegundos en los que el borrado solo consta en la base de datos. Si en ese instante se pierden a la vez la base de datos y la ocasión de reintentar (fallo de disco inmediato seguido de una restauración), ese borrado no queda en el diario. Se acepta: es la alternativa a escribir primero en el diario un borrado que quizá nunca llegue a producirse, lo que haría que una restauración posterior eliminara a un usuario vivo.

**Orden de la generación frente al punto del backup.** El volcado lleva dentro el contador `deletion_generation` con el valor **H_b** que tenía en su instantánea (`pg_dump` usa una sola instantánea). Tras restaurar, la base de datos vale **H_db = H_b**, mientras que el diario vale **J_max ≥ H_b**. Los registros con `generation > H_b` son exactamente los **borrados posteriores al backup**. La reconciliación no necesita confiar en ese corte: aplica **todos** los tombstones vigentes de forma idempotente; los de generación `≤ H_b` deberían ser no-ops, y si alguno encuentra datos (incoherencia) **se aplica igualmente** y se eleva una alarma. Al terminar, `deletion_generation := max(H_db, J_max)`, de modo que la generación nunca retrocede y los borrados nuevos no reutilizan números.

#### 8.3 Cómo se sabe que hay una reconciliación pendiente

La **compuerta de restauración** está abierta solo si no se cumple ninguna de estas señales:

| Señal | Qué detecta | Resultado |
|---|---|---|
| **S1.** Existe el marcador `/data/instance/restore-pending` | Una restauración declarada. Lo escribe `melora restore` o, con backups delegados al anfitrión, el operador como **primer paso obligatorio** del procedimiento documentado, **antes** de tocar la base de datos | Reconciliación pendiente |
| **S2.** `H_db < J_max` | La base de datos va por detrás del diario: se ha restaurado o retrocedido **y** hubo borrados después del backup | Reconciliación pendiente |
| **S3.** `restore_reconciliation.state` en `pending`, `running` o `failed` | Una reconciliación a medias. El valor restaurado de un volcado nunca abre la compuerta por sí solo: S1 y S2 se evalúan siempre | Reconciliación pendiente |
| **S4.** Diario ausente, ilegible, con `instance_id` distinto o con corrupción que no sea una última línea truncada, **y** la base de datos indica que el diario ya se había inicializado | El diario se ha perdido o no pertenece a esta instancia | **Fallo cerrado**, que exige acción del operador (§8.7). No se reconcilia a ciegas |
| **S5.** Con reconciliación pendiente, falta en el llavero alguna `digest_key_version` que usan los tombstones vigentes | No se puede buscar por digest | **Fallo cerrado**: el servidor no arranca (ADR-0006 §13.4, requisito 3) |

- Una última línea truncada (caída durante un anexado) se ignora, se registra y se vuelve a anexar desde el espejo de la base de datos si corresponde.
- `H_db > J_max` con el diario íntegro indica que el diario va por detrás (la ventana de §8.2): se anexan los registros que falten y la compuerta sigue abierta.
- **Límite honesto de la detección:** una restauración hecha **sin** el marcador S1, de un volcado **sin** borrados posteriores, no se detecta. **Eso no resucita ninguna identidad**, porque no hubo borrados que deshacer, pero sí revierte otros estados de seguridad ("Qué queda abierto" 11). Por eso S1 es obligatorio en el procedimiento.

#### 8.4 Secuencia de reconciliación (D-86)

La ejecuta **solo la fase de preparación de `api`**, **después de las migraciones** (un volcado antiguo trae un esquema antiguo) y **antes** del bootstrap del Owner y de lanzar el servidor HTTP, con el rol **`melora_owner`**, sobre un motor propio que esa fase abre para la reconciliación y cierra al terminar. Integración en el arranque de `api` y `worker`: ADR-0010 §3.3. **Ni `api` sirve ni `worker` reclama jobs ni ejecuta el scheduler hasta que termina con éxito.**

> **Enmienda (M25 P4, 2026-11-21).** Esta línea decía «con el rol `melora_app` (§7.1)», y la auditoría de P4 demostró que esa elección **no se puede defender**. Los pasos 3, 5 y 6 necesitan capacidades que `melora_app` no tiene en servicio, así que implementarlos como `melora_app` obligaba a darle `EXECUTE` permanente sobre tres funciones `SECURITY DEFINER` y `UPDATE` sobre `restore_reconciliation`. Y la guarda que lo justificaba —«sólo funcionan con la reconciliación reclamada»— **no impone nada**: `melora_app`, con ese `UPDATE`, puede poner `state = 'running'` él mismo y llamar a las tres funciones **en la misma transacción**, porque leen la fila sin confirmar. O sea que la guarda la controla quien debía quedar limitado por ella.
>
> La reconciliación corre, por tanto, como `melora_owner`. Lo que la fase de preparación tiene en memoria son sus **credenciales** (`settings.owner_database_url`, que ya usa para leer las versiones de clave y el valor de comprobación), **no una conexión viva**: `apply_migrations()` toma el cerrojo de aviso, migra y lo **libera** antes de seguir. Esto importa para la exclusión entre réplicas: al no sostener el cerrojo de migración, una segunda réplica **no muere por `migration_lock_timeout_ms`**, sino que contiende por el *lease* de `restore_reconciliation`, que es el mecanismo previsto en el paso 0. La compuerta se sigue evaluando con el motor de la aplicación, porque en servicio la evalúa `melora_app` (y el `worker`, ADR-0010 §3.3).
>
> Así el privilegio **no se añade a la superficie permanente de `api` en servicio**: existe sólo durante el arranque, que es exactamente la ventana en la que la reconciliación es legítima. Es el mismo criterio de §7.1 (menor privilegio por fase), aplicado donde antes se había saltado.
>
> **Dos efectos del cambio de rol, los dos medidos (2026-11-21) y ninguno adverso:**
>
> 1. **La exigencia de auditoría de §13.6 no se debilita; se cumple por el camino previsto.** La comprobación A2/N1 de `delete_user_account` acepta `e.actor_kind = 'system' AND session_user = '<propietario>'`, y `session_user` es el rol de la **conexión** y no cambia dentro de una función `SECURITY DEFINER`. O sea que la rama de actor `system` estaba escrita desde la 0064 pensando en una conexión de propietario, que es justo lo que la reconciliación es.
> 2. **El disparador que sella `occurred_at` y `retention_days_at_insert` exime al propietario de `audit_event`** (0009, por §13.6), y `audit/store.py` omite esas dos columnas a propósito «porque las sella la base». Medido: las dos tienen `DEFAULT now()` y `DEFAULT audit_retention_days()`, **idénticos a lo que pone el disparador**, y las dos son `NOT NULL`. Así que una entrada escrita desde la conexión del propietario queda con los mismos valores. No hace falta cambiar `store.py`; queda anotado porque la coincidencia no es evidente y un cambio futuro en el disparador o en los `DEFAULT` la rompería en silencio.
>
> Consecuencia: `melora_app` **no** recibe `EXECUTE` sobre `delete_user_account/3`, `restore_journal_tombstone` ni `restore_purge_expired_audit`, y **no** recibe `UPDATE` sobre `restore_reconciliation`; la tabla la lee (`SELECT`) porque la compuerta de ADR-0010 §3.3 se evalúa en servicio. La fila de §7.2 que atribuye a `melora_app` «la reconciliación de restauración (§8.4)» queda corregida por esta enmienda.

0. **Reclamar la reconciliación.** Fila única `restore_reconciliation` reclamada con `SELECT … FOR UPDATE` en una transacción breve (`state = running`, `claimed_by`, `lease_expires_at`, con heartbeat). Otras réplicas de `api` esperan sin servir. Si el lease caduca, otra réplica la retoma; es seguro porque cada paso es idempotente. Cada transacción de los pasos 3 a 6 vuelve a bloquear esa fila y comprueba `claimed_by` como **ficha de exclusión**, de modo que un reclamante caducado no puede escribir.
1. **Leer y validar el diario** (S4) y **comprobar el llavero** (S5). Fusionar con cualquier exportación aportada por el operador: unión por `generation`; dos registros distintos con la misma generación, o dos seudónimos distintos para el mismo `subject_digest` ⇒ fallo cerrado.
2. **Espejo BD → diario:** anexar los tombstones de la base de datos que falten en el diario.
3. **Restaurar los tombstones en la base de datos** (una transacción): por cada registro vigente (los `user_deleted` no superados por un `tombstones_overridden` posterior), `INSERT INTO user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at) … ON CONFLICT (subject_digest) DO NOTHING` con los valores **del diario**, y su `tombstone_journal_entry`. Así `pseudonymize_audit` lee el mismo seudónimo que se usó en el borrado original (ADR-0006 §13.3).
4. **Fase A, contención por digest** (una transacción): calcular `HMAC-SHA256(k_tombstone[v], user_id)` para cada `user_id` de la tabla de usuarios restaurada y cada versión `v` presente en los tombstones vigentes, y compararlo con los `subject_digest`. **La búsqueda es por digest, nunca por `user_id`** (ADR-0006 §13.4). Las coincidencias son las **identidades resucitadas**: se marcan no autenticables y se **revocan sus sesiones y refresh tokens**. Los `user_id` resueltos solo viven en memoria. Si una ejecución falla después de este paso, la instancia queda en el lado seguro.
4b. **Reaplicar el estado de seguridad del diario** (M25 P4), **en una transacción propia**, después de la del paso 4 y antes de las del paso 5 (que son una por identidad resucitada). Como los demás, vuelve a comprobar `claimed_by` como ficha de exclusión. Por cada entrada con `generation` por encima del contador de la base, en **orden de generación**: estado de cuenta (`account_disabled`/`account_enabled`), rol (`role_changed`, `owner_transferred`) y diferencia de permisos (`permissions_changed`). Dentro de una misma generación las **degradaciones van antes que las promociones**, porque `ux_app_user_single_owner` no admite dos Owner ni un instante. Falla cerrado si tras reaplicar no queda ningún Owner **y** este paso tocó algún rol (si no tocó ninguno no puede haberlo causado, y exigirlo sin más hacía fallar cualquier base que todavía no tenga Owner, porque la compuerta se evalúa **antes** del bootstrap).

    **De las identidades resucitadas** —las que el paso 4 marcó para purgar— se omite el cambio de estado y la diferencia de permisos **enteros**, porque el paso 5 va a borrar a esa identidad y escribir en ella es trabajo que se deshace. Del **rol** se omite sólo la **promoción a Owner**: promover a quien se va a purgar reintroduciría la trampa `LAST_OWNER`, mientras que una degradación sí se aplica, porque dejarla sin aplicar es lo que crea esa misma trampa.

    **El traspaso de propiedad es atómico:** si cualquiera de las dos mitades no se puede resolver, no se aplica ninguna. Media transferencia es peor que ninguna, porque deja cero Owner y convierte cada arranque en un fallo permanente; omitir las dos deja la base coherente —el saliente sigue siendo Owner— y la instancia arranca. El caso que lo motiva es corriente: una copia anterior al **alta** del destino, que el diario no registra, así que el destino no existe en la base restaurada. Si además el saliente se borra más adelante en el diario, la purga del paso 5 choca con `LAST_OWNER` (`ME008`): un fallo ruidoso y específico que sí necesita al operador.

    **Versiones de clave.** Si la `digest_key_version` de una entrada no está en el llavero, el paso falla cerrado: sin esa clave, «el sujeto ya no existe» y «no se puede evaluar» son indistinguibles, y tratarlos igual devolvería activo a un usuario desactivado después de la copia. La señal S5 de ADR-0010 §3.3.3 **no** cubre esto, porque mira las versiones de los tombstones de la base y no las de las líneas del diario. El destino de un `owner_transferred` es el único caso en que la versión se **asume** (la línea no la trae: se usa la del sujeto saliente) y la resolución prueba todas las del llavero; ahí la protección es la atomicidad del párrafo anterior, no esta comprobación.

   **Por qué existe:** sin este paso, restaurar una copia anterior a un traspaso de propiedad deja al Owner saliente como único Owner en `app_user` mientras el diario dice que fue borrado, y la purga del paso 5 falla con `LAST_OWNER` **en cada arranque**, dejando la instancia sin servir indefinidamente.

   **La numeración `4b` es deliberada y no se renumera:** los pasos 0 a 8 están congelados en el cuerpo SQL de la 0079 que reutilizan la 0081 y la 0083, en los mensajes de commit y en el registro de revisión. Renumerar convertiría un número estable en una referencia ambigua.

   > **Decisión sobre el modelo de amenaza (H7 de la auditoría de 2026-11-21).** Con este paso, el diario deja de ser sólo un registro de borrados y pasa a ser **una entrada que concede rol**. Su cadena es SHA-256 **sin autenticar**, así que se decide y se deja dicho: se acepta, porque quien lo escribe es `api`, que ya puede escribir `app_user.role` por sí misma, y porque quien controla el contenedor o el anfitrión está fuera del modelo de amenaza (§7.2, ADR-0006 §13.6).
   >
   > Lo que **no** queda cubierto por esa moderación, y es la parte que importa: la **persistencia**. Unas líneas plantadas en el fichero sobreviven a una restauración desde una copia anterior al compromiso y se reaplican **como `melora_owner`** en ese arranque. O sea que el diario se vuelve un canal por el que un compromiso pasado se reaplica sobre una base limpia, y la restauración —que es la herramienta de recuperación— es justo lo que lo activa.
   >
   > Se acepta **para M25** y no se cierra aquí porque autenticar la cadena exige una clave que no esté en el mismo volumen que el diario, lo que es una decisión de gestión de claves propia. Queda como requisito explícito para cuando el diario se use para algo más que rol y estado.

5. **Fase B, purga** (una transacción por identidad resucitada): ejecutar la **misma rutina de borrado de D-24**, idempotente, sobre el alcance completo de §8.5, con el orden de ADR-0006 §13.3: `pseudonymize_audit(tombstone)` **antes** de borrar la fila del usuario (las referencias de auditoría usan `ON DELETE RESTRICT`, así que otro orden falla). En modo reconciliación no se escribe una entrada `users.delete` por identidad: la reconciliación se audita una sola vez en el paso 8. Los jobs que se quedan sin solicitantes se tratan según ADR-0005 §7.3 con cambios solo de base de datos; el worker los verá al abrir la compuerta.
6. **Retención de la auditoría restaurada:** se aplica ADR-0006 §13.5 a las filas del volcado ya caducadas (ADR-0006 §13.4, requisito 4).
7. **Verificación, en fallo cerrado:** repitiendo el cálculo de digests, ninguna fila de usuarios, ninguna tabla del registro de §7 (**la unión de sus dos listas**) y ninguna columna `actor_user_id` o `target_user_id` de `audit_event` conserva un `user_id` cuyo digest coincida con un tombstone vigente. Cualquier residuo ⇒ `failed`.
8. **Cierre:** `deletion_generation := max(H_db, J_max)`; `state = idle` con `last_reconciled_at`; borrar el marcador S1; auditar la reconciliación con actor `system` y **solo recuentos**. Solo entonces la compuerta queda abierta.

**Si falla a mitad:** `state = failed` con el paso y un código de error sin datos personales; la compuerta sigue cerrada; la fase de preparación termina con código distinto de cero; el siguiente arranque vuelve a empezar desde el paso 0. **Nunca** se abre la compuerta por tiempo agotado ni por reintentos fallidos.

**Decidido (D-89 y D-385):** cuando la compuerta se cierra por S1 o S2, se revocan en la fase A **todas** las sesiones y refresh tokens de la instancia, y se invalidan **todas** las invitaciones pendientes. Motivo: el volcado resucita sesiones cerradas e invitaciones revocadas después del backup, también de usuarios no eliminados. Coste: todos los usuarios vuelven a iniciar sesión tras una restauración y las invitaciones en vuelo hay que reemitirlas.

> **Corrección de la redacción anterior (2026-11-19, D-385).** Esta parte decía «D-86 no lo exige; se propone», y eso hizo creer dos veces que la revocación de sesiones estaba por decidir. **No lo estaba: D-89 la exige desde el 2026-09-15** —«ninguna sesión emitida antes de la restauración sobrevive»— y este mismo ADR la recoge como **fase 4** de la secuencia de D-94. Lo único que faltaba era la mitad de las invitaciones, que **D-385 confirma**.

#### 8.5 Alcance de la reconciliación

Debe cubrir **todo** lo que limpia el borrado normal de D-24, y por construcción usa **la misma rutina**. Cada ADR propietario garantiza que su parte es **idempotente** y que se puede invocar **sin el worker en marcha**.

| Almacén | Categoría | ADR propietario |
|---|---|---|
| Fila de usuario, hash de contraseña, asignaciones de permisos | `UserPrivateState` | ADR-0006 §3 |
| Sesiones, dispositivos, refresh tokens, `reauth_at`; los MediaTicket caen solos al depender de la sesión | `UserPrivateState` | ADR-0006 §3, §5, §9 |
| Likes, álbumes guardados, artistas seguidos, playlists e items, origen de importación, historial, now playing, preferencias | `UserPrivateState` | este ADR §2 |
| Relación "quién eligió" de F4, si se conserva | `UserPrivateState` | este ADR §2.1 |
| `job_requester` (activos, pausados e históricos), `bulk_download_request` y `bulk_download_item` (incluidas las diferidas), `user_scheduler_state` | `UserPrivateState` | ADR-0005 §14 |
| `scrobble_outbox` en cualquier estado, cola `track.love`/`unlove`, vinculación y `session_key` de Last.fm, tokens de vinculación pendientes, estado de sincronización de loved, caché personal (`name`, `subscriber`, loved remotos), estado de equidad por usuario del API Budget Manager | `UserPrivateState` / `ExternalProviderData` por usuario | ADR-0012 §7, §10 |
| Vínculos con otras cuentas externas, si existen | `UserPrivateState` | ADR-0002 |
| `personalization_profile`, `personalization_readiness`, `mix`/`mix_item`, candidatos diferidos | `ExternalProviderData` / `DerivedMeloraData` por usuario | ADR-0014 §3 |
| `user_event` (outbox de tiempo real) | `UserPrivateState` | ADR-0009 |
| Invitaciones en que el usuario es creador o consumidor | `InstanceState` | §2.2, ADR-0006 §7 |
| **`audit_event`: re-seudonimización** | `InstanceState` | **ADR-0006 §13.3–§13.4** |
| Medios de la pool, catálogo, decisiones de matching | compartidos | **No se tocan** (D-24) |

**La trampa principal: la auditoría restaurada.** Las filas de `audit_event` del volcado antiguo vuelven con la **identidad real** del usuario eliminado, porque se escribieron antes de su borrado. La reconciliación **debe volver a seudonimizarlas**, y puede hacerlo porque ADR-0006 §13.3 define `pseudonymize_audit(tombstone)` con las propiedades que esto exige:
- **Idempotente:** tras aplicarla no quedan filas con ese `user_id`, así que repetirla no cambia nada.
- **Reaplicable a partir del tombstone:** resuelve el `user_id` transitorio **por digest** sobre las filas restauradas, sin depender de la fila de usuario borrada ni de ninguna tabla de correspondencias.
- **Seudónimo estable:** nunca genera seudónimos; lee el del tombstone, que la reconciliación restaura **desde el diario** con su valor original (§8.4, paso 3).
- **Falla cerrada** si falta la versión de `k_tombstone` (§8.3, S5).

**Invocación:** la fase B llama a `pseudonymize_audit(tombstone)` por cada tombstone vigente con identidad resucitada, dentro de la transacción de purga de esa identidad y antes de borrar la fila del usuario; el paso 7 verifica el resultado. El borrado normal de D-24 llama a **la misma** operación con el mismo tombstone.

#### 8.6 Restauración histórica ignorando tombstones (acción peligrosa y separada)

El restore normal **favorece no resucitar**. Restaurar cuentas eliminadas solo es posible con una acción **explícita, peligrosa y separada**:
- **Solo por línea de órdenes en el anfitrión** (`melora restore-historical --ignore-tombstones`, con guion: es lo que
  el operador teclea), **nunca por la API ni la UI**: con la compuerta cerrada la API no sirve, y la autoridad sobre una restauración es de quien controla el anfitrión, el `.env` y el llavero.
- Exige `api` y `worker` **parados**, la bandera explícita, escribir el `instance_id` como confirmación y **seleccionar las cuentas concretas** que se quieren resucitar entre las identidades del volcado que coinciden por digest con un tombstone (o `all`, con una segunda confirmación). Necesita `k_tombstone` para calcular esas coincidencias.
- **Anexa primero** un registro `tombstones_overridden` con los `subject_digest` elegidos y una generación nueva, y después audita la acción. **Los tombstones no se borran** (ni del diario ni de `user_tombstone`): quedan superados solo para esos digests y solo hasta esa generación. Si una cuenta resucitada se vuelve a eliminar, su registro nuevo tiene generación mayor y vuelve a aplicarse.

> **CORRECCIÓN (2026-11-25, M25 P9, medido).** Esta frase decía además que el registro nuevo **«reutiliza su
> seudónimo»**, y **es falso**. Medido resucitando una cuenta y volviéndola a eliminar: el seudónimo del tombstone
> nuevo **no coincide** con el del registro anterior, ni comparado con lo que devuelve el borrado ni con la fila que
> queda. La causa es que el borrado pasa **siempre** un `generate_pseudonym()` nuevo y **no hay de dónde reutilizar
> el anterior**; no existe ningún mecanismo que lo recupere.
>
> Se corrige **la frase y no el código**, porque reutilizar el seudónimo volvería a **enlazar** los dos borrados de la
> misma persona en la auditoría, y eso es peor para su privacidad que dejarlos sin correlacionar. Lo que la frase
> quería decir —y sigue siendo cierto— es que el tombstone **vuelve a aplicarse**: el override lo superó sólo hasta
> su generación.
>
> **Segunda imprecisión del mismo punto:** «los tombstones no se borran (ni del diario **ni de `user_tombstone`**)»
> sugiere que queda una fila en esa tabla, y **en toda invocación real no la hay**. Un candidato a resucitar existe en
> `app_user` de la copia restaurada, así que su borrado es **posterior** a la copia y su fila de `user_tombstone`
> nunca llegó a esa base: la habría insertado el paso 3, que al estar superado el registro **no la inserta**. Lo
> cierto es que **no se borra nada**, y que **el que persiste es el del diario**.
- Las cuentas resucitadas vuelven **desactivadas** (D-24, reversible) y sin sesiones, para que el Owner decida reactivarlas (**D-93**, resuelta el 2026-09-15: «quedan deshabilitadas o pendientes de revisión hasta que el operador confirme explícitamente su reactivación»; la marca `[PROPUESTA]` que había aquí era obsoleta, retirada el 2026-11-19 con D-385).
- La auditoría de esas cuentas conserva la identidad real del volcado: es una consecuencia de privacidad que la acción asume y que su texto de confirmación dice sin eufemismos. La restricción de fila de ADR-0006 §13.1 (identidad y seudónimo no pueden coexistir) no se ve afectada, porque esas filas del volcado nunca se seudonimizaron.
- El resto de la reconciliación (otros tombstones, verificación, cierre) se ejecuta igual.

#### 8.7 Qué pasa si se pierde el diario o el llavero

| Situación | Qué hace Melora | Consecuencia |
|---|---|---|
| Se pierde el volumen `instance`, la base de datos está intacta y **no** se ha restaurado | S4 ⇒ **fallo cerrado**. Melora no puede distinguir este caso del siguiente | El operador ejecuta `melora journal rebuild-from-db`, declarando que la base de datos **no** se ha restaurado. El diario se reconstruye desde su espejo sin pérdida |
| Se pierde el volumen `instance` **y** se restaura un volcado antiguo | S4 ⇒ **fallo cerrado** | El operador aporta la exportación del diario del backup **más reciente** que tenga. Los borrados posteriores a esa exportación **no se pueden conocer**: esas cuentas **resucitarán**, con su identidad real en la auditoría. Melora no puede saber cuáles; solo puede obligar a reconocerlo de forma explícita (`--accept-journal-loss`, auditado) y el administrador puede volver a eliminarlas a mano |
| Se pierde el volumen `instance` y **no queda ninguna** exportación | S4 ⇒ **fallo cerrado** | Igual que el caso anterior con J_max = H_db: todo borrado posterior al volcado resucita tras el reconocimiento explícito |
| Solo se trunca la última línea | Se ignora y se vuelve a anexar desde el espejo | Sin pérdida |
| Se trunca la cola del diario (varias líneas) y se restaura a la vez un volcado antiguo | **No es detectable**: la suma por registro no detecta que falten registros al final | Resucitan los borrados perdidos. Mitigación: disco distinto para `instance` y exportación del diario con cada backup, idealmente fuera del anfitrión |
| Diario intacto, pero se pierde el llavero (o la versión de `k_tombstone` que usan los tombstones) y hay reconciliación pendiente | S5 ⇒ **fallo cerrado**; el servidor no arranca (ADR-0006 §13.4) | Sin `k_tombstone` no se puede saber qué identidades restauradas corresponden a tombstones. Se recupera el llavero de la copia del operador (§6.1); si no existe, el procedimiento manual es el residuo 12 de ADR-0006. Una salida conservadora es restaurar un backup **posterior** a todos los borrados, que no necesita reconciliación |

**En resumen:** D-86 protege mientras sobrevivan **alguna** copia del diario posterior al borrado **y** el llavero con la versión de `k_tombstone` correspondiente. Si se pierden todas las copias del diario, ese borrado no puede reaplicarse y la cuenta vuelve; si se pierde el llavero, la reconciliación no puede ejecutarse. En ambos casos Melora garantiza **no fingir lo contrario**: no sirve tráfico hasta que el operador actúa de forma explícita.

#### 8.8 Coherencia con D-79

D-79 decide solo sobre el artwork, y se mantiene intacto: el artwork persistente **sí** entra en los backups; la caché temporal o de búsqueda **no**; los derivados redimensionables **no**; los mosaicos regenerables **no** mientras sus componentes sean persistentes (ADR-0007 §8.6). D-85 y D-86 añaden al backup el `InstanceState` de PostgreSQL y la exportación del diario, y excluyen de forma explícita el llavero y `/data/toolchain`; no alteran ninguna de las cuatro reglas de D-79. La reconciliación de restauración **no** borra medios ni artwork: el artwork de la pool es compartido (D-24), igual que el audio.

### Security Reconciliation Journal (D-88, D-90; generaliza el diario de tombstones de D-86)

**Contrato de la entrada.** `security_sequence` (entero monotónico y único) · `occurred_at` · `event_type` · `subject` (el `user_id` opaco; **para `user_deleted`, el `subject_digest` de ADR-0006 §13, nunca el `user_id`**) · `payload` (solo campos operativos **no secretos**) · `previous_hash` · `entry_hash`.

**Tipos de evento:** `user_deleted`, `user_disabled`, `user_enabled`, `role_changed` (`new_role`), `owner_transferred` (`from`, `to`), `credential_changed`, `external_account_unlinked` (`provider`).

**Nunca contiene** contraseñas, hashes de contraseña, session keys, tokens, secretos externos, emails ni usernames (D-88). Cada entrada se escribe **en la misma transacción** que el cambio de seguridad que la origina (ADR-0006): si falla una, falla la otra.

**Dónde vive.** `/data/instance/security-journal/journal.jsonl`, en el volumen `instance`, que ninguna restauración sobrescribe, y se exporta junto a cada backup. No caduca en v1: debe vivir **al menos tanto como el backup restaurable más antiguo**.

**Checkpoint de confianza (D-90).** `last_sequence`, `last_hash` y un MAC con una clave del keyring. **Vive en el almacenamiento del keyring, no junto al journal:** si compartieran ubicación, un borrado conjunto de ambos sería indetectable, que es justo el caso contra el que protege.

**Limitación que este ADR no oculta (D-90).** Una cadena de hashes **por sí sola no detecta el truncamiento del final**: quien borre las últimas N entradas deja una cadena internamente válida. **Solo el checkpoint externo lo detecta.** Si el final del journal no coincide con el checkpoint ⇒ **fallo cerrado**. Si se pierde el journal ⇒ **fallo cerrado**; los borrados ausentes de toda copia solo resucitan tras un **reconocimiento explícito del operador**.

**Reaplicación.** Determinista por `security_sequence`, **idempotente** y reproducible: ejecutarla dos veces da el mismo resultado que una. **Prevalece el estado de seguridad más reciente** por sujeto y dimensión, de modo que un Admin degradado después del backup **no vuelve a ser Admin**. Las entradas cuyo sujeto no existe en la base restaurada (cuentas creadas después del backup) **se omiten de forma determinista y se registran**.

### Fases de la reconciliación tras restaurar (D-94; detalle operativo en ADR-0010)

1. Base de datos restaurada.
2. Validación de migraciones y esquema.
3. **Validación del journal:** cadena de hashes y checkpoint.
4. **Revocación de TODAS las sesiones** (D-89): de acceso, familias de refresh tokens y "Remember this device".
5. Reconciliación de seguridad (reaplicación del journal).
6. **Seudonimización de auditoría** —idempotente, ADR-0006 §13— y purgas por módulo.
7. **Validación de invariantes**, incluido **exactamente un Owner**.
8. Arranque normal de API y worker.

**Cualquier fallo ⇒ fallo cerrado**, sin abrir socket ni reclamar jobs.

Una **desvinculación de cuenta externa** posterior al backup se reaplica eliminando de nuevo la credencial restaurada: **fail safe**, el usuario vuelve a enlazar (ADR-0012). Nunca se reconstruyen secretos ausentes del backup, y el journal no los guarda.

### Keyring: formulación correcta (D-91)

El keyring debe ser **persistente, gestionado por el operador y excluido de los backups y restauraciones de Melora**, y sobrevivir a reinicios, a la recreación del contenedor y a actualizaciones del servidor: por ejemplo un montaje dedicado de secretos, el almacenamiento de secretos del host o una ruta persistente dedicada. **No se exige que esté "fuera de todos los volúmenes"**: esta revisión retira esa formulación por incompatible con un despliegue Docker normal.

Los backups llevan los secretos **cifrados**; la restauración **nunca** reemplaza el keyring; su ausencia ⇒ **fallo cerrado**. El operador conserva una **copia segura separada**. Perderlo implica no poder descifrar los secretos de instancia, no poder validar ni reaplicar la reconciliación protegida, y que toda restauración que lo necesite falle cerrada. **No se destruye ninguna versión de clave** que aún haga falta para descifrar un backup restaurable o para validar el journal y su checkpoint.

### Invitaciones y restauración histórica (D-92, D-93)

**Invitaciones terminales** (usadas, caducadas, revocadas): retención de **30 días**. Las asociadas a un usuario eliminado **se eliminan**. La información administrativa permanece en la **auditoría seudonimizada**: las filas de invitación no son el registro de auditoría.

**Restauración histórica peligrosa**, separada de la normal: exige **acción explícita del operador, modo mantenimiento y advertencia prominente**, y no puede invocarse por accidente. **No abre tráfico con cuentas antiguas o reactivadas:** las identidades potencialmente afectadas quedan **deshabilitadas o pendientes de revisión** hasta que el operador confirme explícitamente su reactivación. **Nunca** devuelve acceso automático a un antiguo Admin u Owner, y se mantiene **exactamente un Owner**.

## Rationale

La elección no es "Postgres porque es popular": es la única de las opciones evaluadas que satisface simultáneamente la concurrencia multiproceso que impone ADR-0003, una cola persistente correcta **sin añadir un broker**, y la búsqueda difusa que necesita el matching de ADR-0001. El coste operativo real para el self-hoster es un contenedor, y a cambio se evitan Redis y un motor de búsqueda. Sacar audio y artwork de la base de datos mantiene los volcados pequeños, permite servir rangos de forma eficiente y hace que la deduplicación por contenido sea una propiedad del layout en lugar de código.

Clasificar cada almacén en una de las categorías de D-84 y D-85 convierte cinco políticas que antes se decidían dato a dato (caché, caducidad, backup, presupuesto externo y borrado) en una consecuencia de la categoría y el ámbito. Así, un almacén nuevo solo necesita declarar ambos y justificar una excepción si la tiene. La cuarta categoría, `InstanceState`, evita dos errores simétricos: meter la auditoría en `UserPrivateState` (y borrarla con el usuario, perdiendo la traza de lo que hizo un administrador) o dejarla sin categoría (y sin política).

El Security Reconciliation Journal fuera del volcado es la pieza más pequeña que hace cumplible D-86. Cualquier diseño que guarde la memoria de los borrados **dentro** de lo que se restaura es incapaz, por construcción, de conocer borrados posteriores. Separarlo en un volumen que ninguna restauración sobrescribe, exportarlo con cada backup, copiar en él el tombstone de ADR-0006 con su seudónimo y reutilizar la **misma** rutina de borrado de D-24 como reconciliación reduce el problema a tres garantías verificables: que el diario sobreviva, que el llavero sobreviva y que la rutina de borrado sea idempotente. Buscar por digest en lugar de por `user_id` es lo que permite que ni la base de datos viva ni el diario conserven el identificador en claro.

## Consequences

### Positive
- Tres servicios en total; el despliegue cabe en un `docker compose` comprensible.
- La cola sobrevive a reinicios y a la muerte de un worker; Downtify pierde los jobs.
- La deduplicación de bytes y de artwork es estructural (direccionamiento por contenido), no una comprobación que se puede desactivar.
- Las invariantes del owner se expresan como restricciones de base de datos (un Owner activo, un job activo por pista y variante, un asset por hash), no como comprobaciones en el código.
- Volcados pequeños y backup de medios independiente.
- Borrar un usuario, desvincular una cuenta y decidir qué entra en el backup se pueden comprobar con pruebas contra la tabla de asignación de §2.1.
- Ningún dato de la instancia queda sin categoría: F9 está cerrada.
- Restaurar un backup antiguo **no resucita** cuentas eliminadas mientras sobrevivan el diario y el llavero, y la instancia no sirve tráfico con datos o identidades de cuentas eliminadas ni un instante.
- La reconciliación reutiliza la rutina de borrado de D-24 y `pseudonymize_audit` en lugar de duplicarlas, y el paso de verificación convierte el registro de tablas por usuario (§7) en una comprobación en fallo cerrado.
- Los disparadores *append-only* de la auditoría quedan protegidos por roles de base de datos, no por disciplina de código (§7.1).

### Negative / trade-offs
- Un servicio más que con SQLite: fricción real para el self-hoster menos técnico, y backups en dos piezas, que ahora son **tres artefactos y un manifiesto**, más el llavero conservado aparte.
- La BD y el filesystem pueden divergir (ficheros huérfanos, assets `missing`); hace falta un trabajo de reconciliación y su mantenimiento.
- La cola en base de datos es suficiente pero no ilimitada; si el perfil de carga cambiara mucho, habría que revisarla.
- Depender de `pg_trgm`/`unaccent` ata el matching a extensiones de PostgreSQL; portar a otro motor sería caro.
- Renunciar a SQLite elimina el escenario "un único fichero, cero configuración", atractivo en self-hosting.
- El cifrado por campo complica consultas y rotación de clave.
- Como un remux cambia el hash, la misma pista puede ocupar disco dos veces con rutas distintas; se acepta como desperdicio acotado (ADR-0008 §4.6.2).
- Las filas mixtas (F1, F3) obligan a tratar la fila entera con la política más restrictiva de sus columnas, lo que puede adelantar purgas o engordar la contabilidad de D-64.
- **Un volumen más** (`instance`) y **un artefacto más** (el llavero, fuera de los backups) que el operador debe entender, conservar en cada restauración y no sobrescribir nunca. Un error de operación con cualquiera de los dos es exactamente el modo de fallo que reintroduce la resurrección o impide arrancar.
- Tras una restauración con borrados posteriores, la instancia **no está disponible** hasta terminar la reconciliación, y con la propuesta de §8.4 todos los usuarios vuelven a iniciar sesión.
- La pérdida simultánea de todas las copias del diario obliga a un reconocimiento explícito y **no evita** la resurrección de los borrados que no consten en ninguna copia.
- La opción A de §6.1 hace depender la recuperación de los secretos **y la propia reconciliación** de que el operador custodie el llavero aparte, con todas sus versiones.
- Dos roles de base de datos más que configurar en el despliegue (§7.1).

## Qué queda abierto

1. **Gestión y rotación de la clave maestra de cifrado** (diferido explícitamente por D-29) → ADR-0006. **Añadido 2026-09-15:** la rotación debe conservar las versiones que un backup retenido necesite, el valor por defecto de la ubicación de la clave debe salir de `/data`, y la ausencia de clave en un arranque que no es el primero debe fallar cerrado en lugar de generar otra (§6.1).
2. **KDF concreto y parámetros**, formato de tokens, y si las URLs de artwork/streaming se autentican por cabecera o por URL firmada (§0.1-4) → ADR-0006.
3. **Retenciones definitivas:** historial de reproducción (UI-Q61), estado técnico de jobs terminados (UI-Q55), candidatos de matching resueltos y presupuesto de la caché de transcodificación. Ya cerradas: la **atribución de descargas** y los lotes (D-58, ADR-0005 §14) y el TTL del artwork temporal (D-59, ADR-0007). La retención del **outbox de scrobbles** es propia y se fija en ADR-0012 §4. La de la **auditoría** es propia (D-85) y su mecanismo y valores propuestos están en ADR-0006 §13.5.
4. **Presupuesto de almacenamiento y cuotas**: no hay límite por usuario ni por instancia en v1; queda abierto si se necesita.
5. **Equidad y prioridad en la cola** cuando un job tiene varios solicitantes y uno de ellos repriorizar (tensión práctica entre D-34 y D-35, ver la nota elevada al owner).
6. **Copias de seguridad gestionadas por Melora frente a delegadas al anfitrión** (UI-Q66) y **dónde se configura la carpeta raíz de medios** (UI-Q67). D-86 funciona con ambas; con backups delegados, el marcador S1 (§8.3) y la conservación del volumen `instance` y del llavero dependen del procedimiento documentado.
7. **Índices y plan de consulta concretos** para las páginas calientes (biblioteca, búsqueda local, cola), que se fijarán con datos reales.
8. ~~**Datos de instancia sin categoría (F9).**~~ → **RESUELTO por D-85 (2026-09-15):** son `InstanceState` (§2.1); la auditoría cuyo actor u objetivo es un usuario eliminado se **seudonimiza**, no se borra, y tiene retención propia (§2.2). Mecanismo en ADR-0006 §13.
9. ~~**Backups frente a eliminación de usuario.**~~ → **RESUELTO por D-86 (2026-09-15):** tombstones en un diario que sobrevive a la restauración, llavero conservado fuera de los backups y reconciliación por digest obligatoria antes de servir (§6.1, §8.2–§8.7).
10. ~~**Confirmación del owner**~~ — **cerrado entero el 2026-11-19.** Las cuatro piezas de esta lista están decididas: opción A del llavero (§6.1) por **D-383**; purga de invitaciones terminales a los 30 días por **D-92**; revocación global de sesiones tras una restauración detectada por **D-89**, y la de invitaciones pendientes por **D-385** (§8.4); cuentas resucitadas por la restauración histórica desactivadas por **D-93** (§8.6). Tres de las cuatro llevaban desde el 2026-09-15 marcadas como propuesta **estando ya decididas**; ver D-385.
11. **Otros estados de seguridad que una restauración revierte y D-86 no cubre:** sesiones cerradas, invitaciones revocadas, usuarios desactivados, degradaciones de rol, cambios de contraseña y transferencias de Owner posteriores al backup. §8.4 propone la revocación global de sesiones e invitaciones; los demás casos necesitan decisión del owner. Caso particular: si la reconciliación purga a quien era Owner en el volcado (un ex-Owner eliminado tras transferir), la instancia queda sin Owner activo y se aplica el bootstrap de ADR-0006 §7.
12. **Otros borrados que una restauración deshace:** la desvinculación de Last.fm (D-66) y la purga de instancia de ToS 9.3 (ADR-0012 §10). El formato del diario admite tipos nuevos (`kind`), pero no está decidido si se añaden; la purga de ToS 9.3 es una obligación contractual.
13. **Copia del diario fuera del anfitrión:** Melora v1 no la automatiza; se recomienda en la documentación de operación.

## Validation / revisit trigger

Se revisa si:
- se revierte la separación de procesos de ADR-0003, único escenario que devolvería a SQLite a la mesa;
- la contención de la cola o el tamaño del catálogo obligan a un broker o a un motor de búsqueda dedicado;
- el matching con `pg_trgm` resulta insuficiente frente a la calidad exigida por D-33;
- aparece una necesidad real de multi-nodo o de almacenamiento remoto de objetos, que cambiaría el layout de medios;
- el coste operativo de PostgreSQL se demuestra un obstáculo de adopción para los usuarios self-hosted objetivo;
- aparece un almacén que no puede asignarse a una categoría de §2.1 sin una excepción nueva, o un proveedor con presupuesto de datos u obligación de borrado propios, distinto de Last.fm;
- una restauración real resucita una cuenta eliminada con el diario y el llavero intactos, o la verificación del paso 7 de §8.4 encuentra residuos que la rutina de D-24 no borra: sería un defecto del alcance de §8.5, no una revisión opcional;
- el volumen `instance` o el llavero resultan difíciles de conservar en la práctica (operadores que los sobrescriben o los pierden al restaurar), lo que obligaría a replantear dónde viven, por ejemplo con copia automática fuera del anfitrión;
- Melora pasa a gestionar los backups (UI-Q66), lo que permitiría escribir el marcador S1 automáticamente, compactar el diario según la retención real de backups y revisar la opción C de §6.1.


## Enmienda 2026-10-27 (D-253)

Las carátulas viven en su propio volumen Docker `artwork`, montado en `/data/artwork`, fuera de `/data/media` (un volumen anidado bajo `media:ro` falla en Docker 29.8.0 con `mkdirat ... read-only file system`). Las rutas del layout pasan de `/data/media/artwork/` a `/data/artwork/` (misma estructura bajo la raíz). **Las copias de seguridad deben incluir el volumen `artwork`** (los originales persistentes, D-79), además de `media`.
