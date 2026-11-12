# M24b · Inventario: administración de instancia y proveedores

Fecha: 2026-11-12. Alcance (`docs/implementation-plan.md:137`, regla 6 en `:151`): la UI admin end-to-end que
consulta y modifica la configuración de instancia y de proveedores ya existente desde M13 (adquisición) y M21
(Last.fm). Fuera: usuarios, invitaciones, roles y auditoría (M24a, D-328 §8) y la cola de descargas (M24c).

Abreviaturas:
- **M** = `Melora UI-UX Design/Melora App.dc.html`
- **D** = `Melora App Desktop.dc.html`
- **C** = `MeloraClient/lib`
- **S** = `MeloraServer/src/melora`
- **OQ** = `docs/discovery/open-questions.md`

Cada nota distingue **O** (observado), **I** (inferido) y **?** (desconocido). **[BLOQ]** marca lo que cambia
navegación, datos, permisos o comportamiento.

## 0. Hechos de partida (medidos)

- **O** El prototipo de escritorio **no tiene ninguna subvista de administración**. Sólo tiene `serverStats` (D:L1183)
  en la cabecera de Settings (D:L617-631) y un grupo «Server» de usuario (D:L1188). Las pantallas admin de escritorio de
  M24a y M24c salieron de maquetas propias aprobadas (D-330, D-344), y la sección lateral «Administration» es D-346.
- **O** En móvil hay un hub «Server administration» con cinco filas (M:L1467-1473) que abren subvistas `sub`
  (M:L1269-1340): `admUsers` (M24a), `admQueue` (M24c), `admLibrary`, `admStorage` (CAP-115) y `admSources` (CAP-116).
- **O** El cliente real ya quita «Library and scanning» (D-16) y las copias de seguridad
  (`C:features/admin/admin_screen.dart:16-18`). Las filas «Storage» y «Download sources» existen, pero con datos mock:
  - `C:mock/mock_admin.dart:96-102`: StorageStats mock (1.2 TB, 12 480 pistas, 186 álbumes).
  - `C:mock/mock_admin.dart:151-176`: cuatro `ProviderStatus` mock, uno por estado de D-29.
  - «1 of 4 configured» sale de `C:ui/strings/app_strings.dart:2311` aplicado a ese mock.
- **O** Contratos de servidor que ya existen:
  - `GET /api/v1/admin/status/storage` devuelve `free_bytes`, `total_bytes` y `measured_at` del **volumen** de medios
    (`S:interfaces/http/routes/admin_status.py:50-83`). Ya lo consume `C:data/api/server_storage_repository.dart`.
  - `GET /api/v1/admin/status/security-journal` (`admin_status.py:94`). Sin consumidor en el cliente (grep vacío).
  - `GET|PUT /api/v1/admin/settings/audit-retention` (`admin_settings.py:74-95`). El PUT exige reautenticación reciente.
    Sin UI en el cliente (grep vacío). Su docstring (`:8`) dice que el resto de operaciones críticas «llegan con M24a y
    M24b».
  - Handshake público con `api_version` y, opcionalmente, `server_name` (`S:interfaces/http/routes/server.py:47-54`).
    `server_name` viene del entorno `MELORA_SERVER_NAME` (`S:platform/config.py:46,518,528`) y también lo usan la
    vista previa de invitación (`routes/invitations_public.py:65`) y la política de contraseñas.
  - Ajustes de descargas de M24c (`routes/admin_downloads_settings.py`): pausa global y paralelismo (D-348, D-349/D-350).
    No he leído el fichero, así que el nombre exacto del campo es inferido.
  - Permisos ya declarados (`S:identity/permissions.py:80-83`): `server.settings.read`, `server.settings.manage`,
    `server.status.read` y `providers.credentials.manage`.
  - Llavero: `k_instance_secrets` (`S:platform/keyring.py:94`), pensado para los secretos de instancia (ADR-0012:97).
- **O** La configuración de los proveedores vive hoy **en variables de entorno**, no en base:
  - **Last.fm.**
    - Variables: `MELORA_LASTFM_API_KEY` / `MELORA_LASTFM_SHARED_SECRET` (`S:platform/config.py:1867-1926`).
    - Sin ellas, el worker apaga el sondeo (`S:worker/main.py:228`) y el cliente recibe `409 lastfm_not_configured`
      (`C:data/api/lastfm_repository.dart:284`).
    - M21 dejó abierta la pregunta de arquitectura «entorno frente a base cifrada»
      (`m21-lastfm-link-inventory.md:160-161`). D-288.4 sólo decidió la experiencia («a Owner/Admin se le dice dónde
      configurarla»), y la implementación se quedó en entorno.
  - **YouTube Music.** Sin credenciales. Hay un hueco comentado para cookies o PO token
    (`S:providers/youtube_music_audio.py:490-491`, `S:acquisition/models.py:184`).
  - **Spotify import.** Sin credenciales: lee el *embed* público (`S:providers/spotify_import.py:52`). Sus tunables van
    por entorno (`config.py:1734-1757`, `:1984-1986`).

## 1. Inventario

| id | Qué muestra el prototipo / fuente | Clasificación | Notas |
|---|---|---|---|
| B01 | Hub «Server administration», insignia Admin y lead «You manage music.melora.io. These controls affect every account» (M:L961; filas M:L1467-1473) | clear | **O** Ya existe desde M24a/M24c. M24b sólo cambia las filas Storage y Sources. En escritorio se entra por la barra lateral (D-346). |
| B02 | Nombre de la instancia en el lead («music.melora.io»), en «Connected server · music.melora.io · v1.6» (D:L1188) y en la fila Server del perfil (M:L1483) | ambiguous | **O** `server_name` existe, pero sólo por entorno (`MELORA_SERVER_NAME`), y viaja en el handshake. **?** ¿Se edita desde la app? Ver P3. |
| B03 | Versión del servidor «v1.6» (D:L1188) | ambiguous | **O** El handshake da `api_version` (`server.py:47`), que es la versión del contrato y no la del producto. **?** No hay versión de producto expuesta. |
| B04 | Tarjeta `serverStats`: «12,480 tracks / 186 albums / 1.2 TB on disk». En móvil está en la cabecera del perfil (M:L1465). En escritorio está en Settings (D:L1183) y la ve **cualquier** usuario | ambiguous **[BLOQ]** | **O** Las cifras son de maqueta. **O** No hay contrato para los recuentos de pistas y álbumes de la instancia: `admin/status/storage` sólo da libre y total. **I** Son agregados de instancia. M16 decidió que el consumo global es cosa de admin (`admin_status.py:6-7`; M16 Q4 en `m16-progress-inventory.md:133-137`), pero el prototipo los enseña a todos. Cambia permisos. Ver P2. |
| B05 | Fila «Storage and backups · 1.2 TB used · 812 GB free» (M:L965; CAP-115, UI-Q66) | clear | **O** `GET /admin/status/storage` da total y libre, así que «usado» = total − libre del **volumen** entero, no sólo de Melora. **I** El texto debe dejar claro que es el disco. |
| B06 | Barra de disco segmentada «Music 960 GB / Artwork 24 GB / Backups 216 GB» sobre «1.2 TB / 2 TB» (M:L1318-1322) | missing backend contract | **O** Sólo se miden libre y total. Para el desglose hay que medir audio y carátulas (sumando en base o recorriendo el disco). «Backups» depende de M25. Ver P4. |
| B07 | Copia nocturna (toggle «At 03:00, external disk»), «Last backup today 03:00» y «Back up now» (M:L1324-1327) | future | **O** Es de M25 (`implementation-plan.md:139`). El cliente ya lo oculta. |
| B08 | «Download sources»: lista «Priority order» con *Primary provider* (FLAC y 320), *Secondary provider* (320 only) y *Archive mirror* (off), cada una con on/off (M:L1332-1336; CAP-116) | ambiguous | **O** UI-Q42/D-02: en v1 hay una sola fuente (YouTube Music) y la descarga no se puede desactivar. **I** La pantalla real es una **lista de estados de proveedor** (D-29), no de prioridades. El mock del cliente mezcla cuatro filas: catálogo YTM, audio YTM, Spotify import y Last.fm. Ver P1. |
| B09 | Estado de cada proveedor (Configured / Not configured / Requires update / Auth error) y «última comprobación» (D-29; `C:mock/mock_admin.dart:151-176`, `C:domain/admin.dart:187`) | missing backend contract **[BLOQ]** | **?** No hay endpoint de estado ni comprobación de salud. Falta decidir qué es «Auth error» en cada proveedor y cuándo se comprueba: bajo demanda, periódicamente o cuando falla un trabajo. Ver P5. |
| B10 | Credenciales de Last.fm de instancia (api key + shared secret). No están en el prototipo; las piden D-29 y ADR-0012:97 | missing backend contract **[BLOQ]** | **O** Hoy van por entorno (ver §0). **I** Para M24b habría que llevarlas a la base, cifradas con `k_instance_secrets`: sólo escritura (nunca se devuelven), actualizar, borrar y auditar. **?** Qué manda si hay valor en entorno y en base. **?** Si cambiar la clave invalida las `sk` de los usuarios. Ver P6 y P7. |
| B11 | Credenciales de YouTube Music (cookies / PO token). No están en el prototipo; D-29 dice «sin credenciales mientras sea posible» | future | **O** El adaptador no lo soporta, sólo tiene el hueco comentado. **I** Si entra, es subir un fichero de cookies, con su propia superficie de seguridad. **?** No he leído `m15-concurrency-research.md:390-416`, que trata el caso que pide credenciales. Ver P8. |
| B12 | Spotify import como «proveedor» (fila `provider-spotify-import` del mock del cliente) | ambiguous | **O** No usa credenciales (*embed*). **I** Sólo tendría sentido un estado de salud (p. ej. `embed_shape_changed`, `S:providers/playlist_import.py:26`). Ver P1. |
| B13 | «Minimum quality · 320 kbps» (M:L1337) | unsupported/unknown | **I** YouTube Music no da FLAC ni MP3 320. El audio real es Opus/AAC de ~128-256 kbps, y ADR-0002 guarda el bitrate **medido**. Un mínimo de 320 dejaría casi todo sin descargar. Ver P9. |
| B14 | «Add source» (M:L1339) | future | **O** D-02: las fuentes nuevas son nuevos `DownloadProvider` y no se configuran en v1. |
| B15 | «Library and scanning»: carpeta `/srv/music`, escaneo automático cada 6 h, vigilar cambios, «Scan now» y «Tracks 12,480 · Last scan 2 h» (M:L1305-1315) | future | **O** D-16 lo deja fuera de v1, y ya está retirado del cliente. |
| B16 | «Store a transcoded copy · MP3 320 next to the original» (M:L1312) | future | **I** No hay decisión, y duplicaría el almacenamiento. Va con B15. |
| B17 | Retención de la auditoría. No está en el prototipo; el endpoint ya existe (`admin_settings.py`) | clear | **O** Contrato completo, con reautenticación y el mínimo fijado en base. **I** Sólo falta la fila de UI, y encaja como «ajuste de servidor» de M24b. Ver P10. |
| B18 | Salud del diario de seguridad. No está en el prototipo (`GET /admin/status/security-journal`) | clear | **O** El contrato existe y no tiene consumidor. **I** Se mostraría como alarma o estado en el hub. Ver P10. |
| B19 | Registro público abierto o cerrado. No está en el prototipo (D-06 «deshabilitado por defecto», OQ:100,111) | ambiguous **[BLOQ]** | **O** No hay ajuste en el servidor (grep `registration_open\|public_registration` vacío) ni flujo de alta sin invitación. Cambia permisos y alta. Ver P11. |
| B20 | «Download quality · FLAC / 320 · Best the server can find» en Settings > Downloads **de usuario** (M:L1488, D:L1186) | unsupported/unknown | **I** Parece por usuario, pero la calidad de adquisición es de instancia porque la pool es compartida (ADR-0002). Tiene el mismo problema que B13. |
| B21 | «Simultaneous downloads · 2» en Settings de usuario (M:L1488, D:L1186) y «Maximum parallel jobs» (M:L1300) | clear (fuera de M24b) | **O** Ya resuelto en M24c-3 (D-349, D-350). Queda por decidir si la fila de usuario desaparece o remite a la de admin. |
| B22 | «Streaming quality FLAC/320» y caché del dispositivo (M:L1258-1262) | clear (fuera de M24b) | **O** Es por dispositivo, no administración. |
| B23 | Aviso «Server problems · Server offline or disk full», preferencia de usuario (M:L1244) | future | **I** Necesitaría un umbral de «disco lleno» en la instancia, que sería un ajuste de M24b. **?** No hay canal de notificaciones push. |
| B24 | Purgar todos los datos de Last.fm de la instancia (`m22-scrobbling-inventory.md:57`, marcado «future (M24b)») | future | **O** ADR-0012 §10 (L395-415) define la purga **por usuario** al desvincularse. La purga de **instancia** sólo la dispara §12, cuando cambia el modelo de negocio (L443, L535). **I** Un botón de admin para purgarlo todo sería nuevo y destructivo sobre datos privados. Ver P7. |
| B25 | Tunables de entorno: límites de Spotify import, tasas de Last.fm, `MELORA_WORKER_SLOTS` (`config.py:1734-1986`) | unsupported/unknown | **I** No están en el prototipo. Exponerlos convierte la configuración de despliegue en estado de base. Ver P12. |
| B26 | Diseño de escritorio de Storage y Sources | ambiguous **[BLOQ]** | **O** No existe en D. Con el precedente de D-330 y D-344, hacen falta maquetas de móvil y escritorio aprobadas antes de implementar. Ver P13. |
| B27 | Caché y retención de instancia. **No aparece en ningún prototipo** | ambiguous | **O** Siguen sin cerrar D-41 (TTL, límites, limpieza y promoción de la caché temporal) y D-45 (retención de la atribución de descargas), en OQ:1031-1032. **O** ADR-0012 §9 pide que la caché de Last.fm (aviso a 40 MB, tope de 50 MB) sea una «métrica visible en Administración» (L345-348), y que el outbox de scrobbles avise al admin (L192-197). Ver P14. |

### Recuento

27 capacidades: **17 salen del prototipo** (B01-B08, B13-B16, B20-B23, B26) y **10 de contratos o decisiones
previas** (B09-B12, B17-B19, B24, B25, B27).

| clasificación | ids | dentro de M24b |
|---|---|---|
| clear (6) | B01, B05, B17, B18, B21, B22 | 4; B21 y B22 son de otro sitio |
| ambiguous (8) | B02, B03, B04, B08, B12, B19, B26, B27 | 8 |
| missing backend contract (3) | B06, B09, B10 | 3 |
| future (7) | B07, B11, B14, B15, B16, B23, B24 | 0 |
| unsupported/unknown (3) | B13, B20, B25 | — |

Bloqueantes: B04, B09, B10, B19 y B26.

## 2. Preguntas para el owner

Spotify no tiene servidor propio, así que para administrar la instancia la referencia son apps autoalojadas (Jellyfin,
Navidrome, Plex). Lo que digo de ellas sale de mi conocimiento general y **no lo he verificado en esta sesión**. Hay que
contrastarlo y guardar los enlaces antes de fijar la especificación (`look-at-spotify-first.md`).

**P1 · Qué es «Download sources» en v1.** [BLOQ: datos y navegación]
- (a) **Recomendada.** Una pantalla «Providers» con una fila por integración real: YouTube Music (búsqueda y audio), Spotify import y Last.fm. Cada fila muestra su estado (D-29). Sin prioridad, sin on/off y sin «Add source». Es lo que ya insinúa el mock del cliente.
- (b) Copiar el prototipo, con lista de prioridad y una sola fila activa. Promete algo que D-02 descarta.
- (c) Sólo YouTube Music, y Last.fm en otro sitio.
- Referencia autoalojada (no verificada): Jellyfin lista los proveedores de metadatos con orden y on/off. Aquí no aplica porque hay una sola fuente.

**P2 · Quién ve las cifras de instancia (pistas, álbumes, disco).** [BLOQ: permisos]
- (a) **Recomendada.** Sólo Admin/Owner, coherente con M16 Q4. Un Listener ve en su cabecera sus propios contadores de biblioteca (D-03).
- (b) Todos, como pinta el prototipo de escritorio.
- (c) Todos ven pistas y álbumes, y el disco sólo el admin.
- Referencia (no verificada): Navidrome y Jellyfin enseñan los recuentos a todos, y el disco sólo en el panel de admin.

**P3 · Nombre de la instancia.** Ya existe por entorno (`MELORA_SERVER_NAME`).
- (a) **Recomendada.** Se queda en entorno y la app lo muestra en solo lectura, con el host como respaldo.
- (b) Se edita desde la app (Jellyfin y Plex tienen «Server name» editable, no verificado). Hace falta pasarlo a base, y afecta al login, a la invitación y a la política de contraseñas.

**P4 · Barra de disco.**
- (a) **Recomendada.** Libre y total del volumen y, si sale barato, el desglose de audio y carátulas de Melora sumado desde la base. Sin «Backups» hasta M25.
- (b) Sólo libre y total, como ahora.
- (c) El desglose completo del prototipo, recorriendo el disco.

**P5 · Cómo se sabe el estado de un proveedor.** [BLOQ: comportamiento]
- (a) **Recomendada.** El estado sale de la configuración (configurado o no) y del último fallo real observado (p. ej. el último trabajo con error de autenticación), más un botón «Test» bajo demanda.
- (b) El servidor sondea periódicamente.
- (c) Sólo configurado o no configurado.

**P6 · Credenciales de Last.fm de instancia.** [BLOQ: datos y seguridad] Esto reabre la pregunta de arquitectura que M21 dejó en entorno (m21 P5, D-288.4).
- (a) **Recomendada.** Se guardan en base, cifradas con `k_instance_secrets`, y se editan desde la app con reautenticación reciente y auditoría. El entorno sigue valiendo como semilla, y si hay valor en base manda la base. Nunca se devuelven al cliente.
- (b) Siguen en entorno, y la app sólo muestra el estado e indica dónde configurarlas (lo de D-288.4, sin cambios).
- (c) Sólo en base, eliminando el entorno.

**P7 · Qué pasa al cambiar o borrar la clave de Last.fm, y la purga de instancia.** [BLOQ: datos privados]
- (a) **Recomendada.** Cambiar la clave no borra nada, pero avisa de que los vínculos de los usuarios pueden dejar de valer. Borrar la clave apaga la integración, como ocurre hoy sin entorno. M24b no trae purga masiva: la de ADR-0012 §10 sigue siendo por usuario, y la de instancia queda para el disparador de §12.
- (b) Borrar la clave también desvincula a todos los usuarios.
- (c) Añadir «Purge all Last.fm data» con doble confirmación.

**P8 · Cookies o PO token de YouTube Music.**
- (a) **Recomendada.** Fuera de M24b (D-29: sin credenciales mientras funcione). Se abre cuando haga falta.
- (b) Incluir ya la subida del fichero de cookies.

**P9 · Calidad mínima y calidad de descarga.**
- (a) **Recomendada.** Quitar «Minimum quality» y la «Download quality» de usuario. Como mucho, mostrar a título informativo el formato real que da la fuente.
- (b) Un ajuste de instancia «preferir la mejor calidad disponible», sin mínimo.
- (c) Un mínimo configurable, con el riesgo de dejar pistas sin descargar.

**P10 · Ajustes de servidor que ya tienen contrato.**
- (a) **Recomendada.** M24b añade una pantalla «Server settings» con la retención de la auditoría (B17) y el estado del diario de seguridad (B18).
- (b) Dejarlos sin UI.

**P11 · Registro público.** [BLOQ: permisos]
- (a) **Recomendada.** Fuera de v1: sólo invitaciones (D-06), sin interruptor.
- (b) Un interruptor «Allow sign-up without invite», apagado por defecto.

**P12 · Tunables de despliegue (límites, ranuras, tasas).**
- (a) **Recomendada.** Se quedan en entorno y no se exponen.
- (b) Exponer una selección, en solo lectura.

**P13 · Diseño.** [BLOQ: navegación]
- (a) **Recomendada.** Como en M24a y M24c: maquetas HTML de móvil y escritorio de Storage, Providers y Server settings, aprobadas antes de implementar.
- (b) Implementar directamente sobre la anatomía de las subvistas móviles.

**P14 · Caché y retención de instancia.**
- (a) **Recomendada.** En M24b sólo se muestran métricas (el tamaño de la caché de Last.fm frente a su tope, ADR-0012 §9). D-41 y D-45 se deciden aparte y se quedan sin ajuste editable.
- (b) Cerrar ya D-41 y D-45 y hacerlos editables en «Server settings».
- (c) Nada de caché en M24b.

## 3. Sin verificar en este inventario

- No he leído `routes/admin_downloads_settings.py` (nombre exacto de los campos de M24c).
- No he leído `m15-concurrency-research.md:390-416` (el caso de D-29 que pide credenciales de YouTube).
- Las referencias a Jellyfin, Navidrome y Plex salen de conocimiento general y no están contrastadas.
