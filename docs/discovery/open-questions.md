# Open questions — Discovery Gate (propietario único)

Fecha: 2026-09-11 · Estado: **sin preguntas bloqueantes abiertas** · Discovery Gate **cerrado el 2026-09-12**, a la espera de la aprobación del owner para activar `system-architect` (ver §0 y §0.1). Las 48 preguntas bloqueantes están resueltas en §0, así que el gate de `.claude/rules/discovery-first.md` ya no bloquea; la implementación sigue pendiente de la aprobación explícita del owner y de los ADR correspondientes. · **Architecture Gate cerrado el 2026-09-16** (D-95): ADR-0001 a ADR-0012 y ADR-0014 en `Accepted`, ADR-0013 en `Proposed`. Implementación bloqueada hasta que el owner apruebe `docs/implementation-plan.md`.
Criterio: una pregunta es **[bloqueante]** si la respuesta cambia la navegación, los datos, los permisos o el comportamiento visible, y no hay un valor por defecto seguro.
Evidencia: `M:Lx` = móvil, `D:Lx` = desktop. CAP-### remite a `feature-matrix.md`.
Los IDs UI-Q# son estables; no se renumeran.
**Las fichas abiertas cuyo trabajo está aplazado** —y los residuos que dejan
algunas fichas ya resueltas— están indexados en
[`docs/improvements.md`](../improvements.md), que es la lista única de mejoras.
El análisis se queda aquí; allí sólo están la prioridad y el puntero.
Los IDs DT-Q# vienen de `downtify-reuse-matrix.md` (evidencia en `downtify-map.md`). Consolidado por la sesión principal (2026-09-11): las duplicadas se fusionan y conservan los dos IDs; los datos de Downtify aparecen como **Cruce Downtify**.

---

## 0. Decisiones resueltas

> Las toma el owner del producto y son vinculantes para la arquitectura y la implementación. Los detalles técnicos se fijarán en ADR durante la fase de arquitectura **sin contradecir estas decisiones**: nombres de variables, algoritmo de hash, formato de tokens y catálogo exacto de permisos.

### D-01 · DT-Q1: licencia y relación con Downtify (resuelta el 2026-09-11)
- `MeloraServer` se reescribe desde cero, con código propio.
- Downtify es solo una referencia técnica y funcional. **No se copia ni se traduce código GPL de Downtify** dentro de MeloraServer.
- Se pueden reutilizar conceptos, flujos, ideas de arquitectura y librerías externas con licencia compatible.
- Impacto:
  - En `downtify-reuse-matrix.md`, la columna "Adapt" pasa a significar "reimplementar a partir de la especificación, sin copiar".
  - Las librerías GPL (p. ej. mutagen, GPL-2.0+) necesitan una evaluación de compatibilidad en el ADR de stack antes de usarse.
  - yt-dlp (Unlicense) y ytmusicapi (MIT) son candidatas compatibles.
- Residuo, no bloqueante: la licencia concreta de Melora sigue sin fijar. No copiar código GPL ya evita que Melora sea obra derivada de Downtify.

### D-02 · DT-Q4: descargas desde YouTube Music (resuelta el 2026-09-11)
- Descargar es una función principal y obligatoria de MeloraServer. No es opcional ni se puede desactivar por configuración.
- En v1 la única fuente es YouTube Music. Buscar, identificar y descargar desde YouTube Music es parte central del servidor.
- La arquitectura de proveedores queda desacoplada desde el principio:
  - Contrato común `DownloadProvider`.
  - En v1 solo existe `YouTubeMusicDownloadProvider`.
  - Las fuentes futuras se añaden como proveedores nuevos, sin rehacer el motor de adquisición.
- El resto de Melora (búsqueda, matching, descarga, validación, almacenamiento) depende del contrato común, **nunca directamente de YouTube Music**.
- **Antes de cualquier descarga** se comprueba la pool global compartida, para no volver a descargar una canción que ya exista.
- Impacto:
  - Resuelve UI-Q42 para v1: hay una sola fuente, y la pantalla "Download sources" solo mostrará ese proveedor. Cómo se presenta es un detalle de UI.
  - Contexto para UI-Q52: con YouTube Music como única fuente, FLAC y 24/96 no se pueden conseguir en v1.
  - La comprobación previa en la pool convierte DT-Q7 (identidad canónica) en un requisito.
- Residuo abierto: quién puede pedir descargas, si todos los usuarios o solo los que tengan un permiso concreto. Se decide en el bloque de Descargas (UI-Q49, UI-Q50).

### D-03 · UI-Q2: biblioteca privada frente a pool global (resuelta el 2026-09-11)
- "Your Library" es **exclusivamente** la biblioteca privada del usuario.
- La **Global Music Pool**, compartida en la instancia, contiene canciones, álbumes, artistas y archivos de audio.
- **Cada usuario** tiene aparte sus datos privados: likes, playlists, historial, artistas seguidos, preferencias y datos de Last.fm.
- Que una canción esté en la pool global no la añade a la biblioteca de ningún usuario.
- Impacto:
  - Los contadores de "Your library" son del usuario; el "Albums 186" del prototipo no aplica.
  - Aporta contexto a UI-Q60 y UI-Q63.

### D-04 · UI-Q48: reproducción offline (resuelta el 2026-09-11)
- La reproducción offline en el dispositivo queda **fuera de v1**. En v1 se reproduce por streaming desde MeloraServer.
- Cliente y servidor deben quedar preparados para añadir más adelante la reproducción offline y el almacenamiento local, sin rehacer el sistema principal.
- No hay que confundir dos cosas distintas:
  - El servidor **sí** guarda el audio descargado de YouTube Music.
  - Lo que queda fuera de v1 es la copia local en el móvil o el escritorio.
- Impacto (inferido):
  - En v1 se ocultan o se marcan como futuras las filas "Keep offline copies" y "Offline copies 38" (M:L1258-1260).
  - "Saved to your server, not your phone" sigue siendo correcto.

### D-05 · UI-Q16 y UI-Q65: administración dentro de MeloraClient (resuelta el 2026-09-11)
- **No habrá** interfaz web de administración ni panel aparte. Toda la administración vive en MeloraClient, tanto en móvil como en escritorio.
- La sección de administración se muestra según los permisos efectivos que devuelve el servidor. Los diseños de móvil y de desktop deben incluirla.
- Ocultar opciones en el cliente **no es una medida de seguridad**.
- MeloraServer comprueba los permisos en **cada** petición administrativa:
  1. Valida el access token.
  2. Identifica al usuario.
  3. Obtiene sus permisos efectivos de sus propios datos persistidos.
  4. Comprueba el permiso requerido y permite la operación o responde `403 Forbidden`.
- Nunca se autoriza a partir de datos enviados por el cliente, como un campo `role` en el cuerpo de la petición.
- La autorización se basa en **permisos o capacidades explícitos**. Los roles externos (Owner, Admin, Listener) son conjuntos de permisos.
- Ejemplo indicativo (el catálogo definitivo irá en un ADR):

| Rol | Permisos |
|---|---|
| Owner | `*`, incluidas las operaciones reservadas al propietario |
| Admin | `users.read`, `users.invite`, `users.disable`, `downloads.manage`, `server.settings.read`, `server.settings.write` |
| Listener | `library.read`, `playlist.manage-own`, `playback.use`, `profile.manage-own` |

- Alcance funcional por rol:

| Rol | Qué puede hacer |
|---|---|
| Listener | Biblioteca, búsqueda, reproducción, playlists, likes, historial y ajustes personales |
| Admin | Lo del Listener, más usuarios, invitaciones, configuración del servidor, descargas, almacenamiento, proveedores y algunas funciones de mantenimiento |
| Owner | Lo del Admin, más las operaciones reservadas al propietario |

- Impacto:
  - Resuelve en parte UI-Q31. Falta la matriz exacta, por ejemplo si un Admin puede gestionar a otros Admins.
  - Contexto para UI-Q34: como no existe un "Melora dashboard", el QR de emparejamiento tendría que generarse dentro de MeloraClient.
  - Añade al desktop una sección de administración que no está diseñada (relacionado con UI-Q19).

### D-06 · UI-Q30: Owner inicial e invitaciones (resuelta el 2026-09-11)
- **Bootstrap:** en el primer arranque, si no hay ningún Owner en la BD, MeloraServer lee la configuración del `.env`, la valida y crea el Owner. Los nombres de variable son conceptuales (`MELORA_OWNER_USERNAME`, `MELORA_OWNER_EMAIL`, `MELORA_OWNER_PASSWORD`); los definitivos se fijan en arquitectura.
- La contraseña se guarda **solo como hash**, con el algoritmo que se defina para el proyecto (ADR).
- Las variables del Owner **solo sirven para el bootstrap**. Después, la BD es la fuente de verdad: cambiar el `.env` y reiniciar **no** modifica el Owner ni restablece su contraseña.
- El Owner gestiona su cuenta desde MeloraClient.
- El registro público está **deshabilitado por defecto**.
- Las altas son por invitación: el Owner, o un usuario con permiso, crea una invitación, se genera un token y el nuevo usuario se registra con él.
- Las invitaciones:
  - se pueden revocar;
  - caducan;
  - son de un solo uso por defecto;
  - pueden fijar el rol inicial si quien las crea tiene permiso para asignarlo.
- El `.env` real nunca se versiona. El proyecto solo incluye un `.env.example` sin credenciales reales.
- Residuos abiertos, para el bloque de Autenticación:
  - Cómo se entrega el token: enlace para compartir, código o email (este último exige SMTP).
  - La recuperación de contraseña (UI-Q37).
  - Si existe un ajuste para activar el registro público. Es inferido: "deshabilitado por defecto" sugiere que se puede activar.

### D-07 · UI-Q1: plataformas de v1 (resuelta el 2026-09-12)
- **Soporte oficial en v1:** Android y Windows.
- La arquitectura sigue siendo multiplataforma, para añadir más adelante Linux, macOS e iOS.
- El cliente de TV queda fuera de v1, pero nada debe impedir una versión específica para TV en el futuro. Por ejemplo, el modelo de sesión y de dispositivo debe ser genérico.

### D-08 · UI-Q3: páginas de artista y álbum (resuelta el 2026-09-12)
- Muestran la **discografía completa** que da la fuente de metadatos o de búsqueda correspondiente.
- Distinguen con claridad qué pistas ya están en la pool global y cuáles necesitan descarga.
- Las disponibles se reproducen al momento; las que faltan muestran la acción de descarga.
- Impacto:
  - El catálogo debe distinguir entre "metadatos conocidos" y "audio disponible en la pool".
  - La fuente de metadatos y de búsqueda sigue abierta en UI-Q40 / DT-Q3.

### D-09 · UI-Q4: tocar una pista que no está disponible (resuelta el 2026-09-12)
- Si ya está en la pool global, se reproduce directamente.
- Si no está, se muestra una **confirmación** para descargarla.
- Si ya se está descargando, se muestra el estado y el progreso de esa descarga, **sin crear otra**.
- El comportamiento es **idéntico en móvil y en escritorio**.
- Impacto:
  - Las peticiones de descarga deben ser idempotentes y deduplicadas contra la pool y contra los jobs en curso.
  - Sigue abierto quién puede pedir descargas (residuo de D-02).

### D-10 · UI-Q5: gestión de playlists en v1 (resuelta el 2026-09-12)
- Incluye: crear con nombre, renombrar, borrar, añadir y quitar canciones, reordenar a mano y añadir una descripción.
- La portada es automática: un mosaico generado con las portadas de las canciones o los álbumes.
- Las portadas personalizadas y las playlists colaborativas quedan **fuera de v1**.
- Impacto: faltan los diseños de crear y editar playlist en móvil y en desktop.

### D-11 · UI-Q6: acciones por pista (resuelta el 2026-09-12)
- Conjunto estándar:
  - Play next
  - Add to queue
  - Add to playlist
  - Like / Unlike
  - Go to album
  - Go to artist
  - Estado o acción de descarga
- En móvil se accede con `⋯` y con pulsación larga; en escritorio, con clic derecho y con `⋯`.
- Las acciones administrativas solo aparecen si el usuario tiene los permisos correspondientes. El servidor valida el permiso en **cada** petición; lo que se ve en la UI nunca es una medida de seguridad (coherente con D-05).
- Impacto: faltan los diseños del panel del móvil y del menú contextual del desktop.

### D-12 · UI-Q7: seguir artistas (resuelta el 2026-09-12)
- Entra en v1: Follow / Unfollow, una sección de artistas seguidos y su uso como señal para las recomendaciones.
- Es un dato **privado por usuario**.
- La detección automática de lanzamientos nuevos y sus notificaciones quedan para una fase posterior.
- Impacto: en v1 desaparece el aviso "New release from artists you follow" (M:L944).

### D-13 · UI-Q8: mixes personalizados (resuelta el 2026-09-12)
- Los mixes son playlists autogeneradas por usuario, basadas **principalmente en Last.fm**. El objetivo es emular, a grandes rasgos, los mixes personalizados de Spotify.
- Señales principales de Last.fm: artistas favoritos, loved tracks, historial o scrobbles, artistas similares, tags o géneros y afinidades.
- Señales complementarias de Melora: likes, historial local, artistas seguidos y comportamiento dentro de la app.
- Propiedades de un mix:
  - es **privado por usuario**;
  - se genera automáticamente;
  - es **de solo lectura** mientras sea un mix del sistema;
  - se regenera periódicamente;
  - ofrece "Guardar como playlist", que crea una copia normal y editable.
- Deben poder existir varios tipos o estrategias de mix, por ejemplo Daily Mix, Discovery Mix, Deep Cuts, Artist Mix, Genre Mix y Melora Radio. Los nombres y algoritmos concretos se decidirán más adelante.
- Flujo conceptual:
  1. Last.fm y las señales locales forman el perfil musical del usuario.
  2. El Recommendation Engine selecciona artistas y canciones, evita la repetición excesiva, mezcla lo conocido con descubrimiento y aplica la estrategia del mix.
  3. Sale el mix generado.
- El motor **no se acopla directamente a Last.fm**. Consume la abstracción `RecommendationProvider`, cuyo proveedor de v1 es `LastFmProvider`, y admite proveedores futuros.
- Si un mix incluye una canción que no está en la pool global, se marca como no disponible y se puede descargar por el flujo normal de YouTube Music (D-09). **Generar un mix nunca provoca descargas automáticas.**
- Los tiles de Browse pueden seguir representando géneros o categorías, **independientes** de los mixes personalizados.
- Residuos abiertos:
  - La fuente de metadatos de género para los tiles de Browse (arquitectura).
  - "Just Landed" y la privacidad, que sigue en UI-Q60.

### D-14 · UI-Q9: las recomendaciones exigen un proveedor externo (resuelta el 2026-09-12)
- Las recomendaciones personalizadas y los mixes **requieren** que el usuario tenga vinculado un proveedor externo de recomendaciones. En v1, ese proveedor es Last.fm.
- Sin Last.fm vinculado, Melora **no** genera recomendaciones ni mixes solo con datos locales. Para ese usuario, el sistema de recomendaciones se considera no disponible.
- Las señales locales (likes, historial, artistas seguidos, comportamiento) solo enriquecen el perfil cuando ya hay un proveedor externo vinculado.
- En Home y en cualquier pantalla que dependa de Last.fm se muestra un estado claro de "requiere vincular una cuenta". Por ejemplo, "Personaliza tus recomendaciones", con la lista de funciones que se habilitan y el botón `[ Vincular Last.fm ]`.
- El botón lleva a Ajustes → Cuentas vinculadas → Last.fm, o inicia directamente la vinculación si la UX final lo considera mejor.
- El motor no se acopla a Last.fm (ver D-13).
- Impacto:
  - Queda pendiente definir qué más muestra Home a un usuario sin Last.fm, aparte del aviso: por ejemplo, reproducido recientemente o sus playlists.
  - El flujo real de vinculación sigue en UI-Q43.

### D-15 · Refresco reactivo de las cuentas vinculadas (resuelta el 2026-09-12, junto con UI-Q9)
- **Al vincular:** cuando MeloraServer confirma la vinculación de Last.fm, MeloraClient actualiza el estado de la cuenta, invalida las cachés y consultas que dependen de Last.fm, vuelve a pedir los datos y refresca las pantallas afectadas. Todo **sin reiniciar la app**.
- Pantallas que como mínimo se refrescan:
  - Home: recomendaciones, mixes, descubrimiento personalizado y los avisos de vinculación.
  - Perfil y Ajustes: el estado de Last.fm.
  - Browse o Discover: el contenido personalizado, cuando lo haya.
  - Las pantallas de mixes, radio y recomendaciones.
- Una pantalla que mostraba "Vincula Last.fm…" pasa a mostrar su contenido automáticamente.
- El refresco se hace con **gestión reactiva del estado e invalidación selectiva**, no reiniciando toda la app.
- **Al desvincular:** se invalida el estado dependiente, se limpian los datos y cachés propios de Last.fm, se refrescan las pantallas y se vuelve al estado "Vincular Last.fm".
- El patrón debe ser **reutilizable para cualquier integración externa futura**: cualquier cambio de estado de una cuenta vinculada se propaga automáticamente por MeloraClient.
- Impacto: resuelve en parte UI-Q47, porque al desvincular se limpian los datos y cachés propios de Last.fm. Queda por concretar qué datos derivados se conservan en el servidor.

### D-16 · UI-Q10: música ya existente en el disco del servidor (resuelta el 2026-09-12)
- Importar o escanear archivos que ya estén en el disco del servidor queda **fuera de v1**.
- En v1, la única fuente de adquisición de audio es YouTube Music.
- Desde el principio hay una abstracción de origen de audio: `AudioSource`, con `YouTubeMusicDownloadProvider` en v1 y `LocalLibrarySource` en el futuro. Así se podrá añadir una fuente local sin rehacer el catálogo ni la identidad de las pistas.
- Impacto:
  - Cada asset guarda su origen.
  - La identidad canónica (DT-Q7) debe admitir fuentes que no sean YouTube Music.
  - La relación de nombres entre `AudioSource` y `DownloadProvider` (D-02) se precisará en arquitectura.
  - En v1 se ocultan o se marcan como futuras las filas "Music folder", "Scan automatically" y "Watch for file changes" (M:L1309-1311). Esto es inferido.

### D-17 · UI-Q13: navegación (resuelta el 2026-09-12)
- **Móvil:** una pila de navegación independiente por pestaña. Cada pestaña recuerda su estado y su posición al cambiar entre ellas. El botón atrás de Android retrocede dentro de la pila actual, siguiendo las convenciones de Android.
- **Desktop:** historial global tipo navegador, compatible con el botón atrás, el botón adelante, los botones laterales del ratón y Alt+← / Alt+→.
- La navegación admite **deep links desde el principio**: invitaciones, enlaces internos y retorno de integraciones externas como Last.fm.
- Cambiar de ruta **no** debe reiniciar innecesariamente el reproductor, la cola ni el estado global de reproducción.

### D-18 · UI-Q14: índices de biblioteca y álbumes guardados (resuelta el 2026-09-12)
- El hub de biblioteca del móvil abre pantallas índice independientes para Playlists, Álbumes y Artistas.
- Cada índice admite al menos ordenar por recientes, alfabético y por artista cuando tenga sentido.
- Los álbumes se añaden **explícitamente** con una acción "Guardar álbum" o "Quitar de biblioteca" en la página del álbum.
- Un álbum guardado es **información privada por usuario**, igual que los likes, las playlists y los artistas seguidos. Amplía la lista de D-03.
- Un álbum **no** se considera guardado solo porque al usuario le guste una canción suya.
- "Recently added" son los elementos que ese usuario ha añadido hace poco a su biblioteca privada.
- Impacto: resuelve la parte de "Recently added" de UI-Q60. Siguen abiertos "Just Landed" y "Added 3 days ago".

### D-19 · UI-Q18: conexión y login en desktop (resuelta el 2026-09-12)
- El desktop usa el mismo flujo conceptual que el móvil: introducir la URL del servidor → validar que es un MeloraServer → mostrar el login → autenticarse.
- La interfaz es **específica de desktop**, no una copia de la pantalla móvil.
- En v1, cada instalación de MeloraClient tiene **un único servidor activo**. "Change server" cierra la sesión actual y permite conectar con otra instancia.
- En desktop, la URL se escribe a mano.
- El sistema queda preparado para métodos de conexión más cómodos en el futuro, **no obligatorios en v1**: emparejamiento por QR, descubrimiento automático en la red local y varios servidores guardados.
- Un dispositivo ya autenticado podrá tener más adelante una opción "Conectar otro dispositivo". El contenido exacto del QR y su seguridad se deciden en UI-Q34.

### D-20 · UI-Q19: Settings y Administración (resuelta el 2026-09-12)
- En desktop hay **dos áreas separadas**:
  - **Settings personales:** Cuenta, Seguridad, Privacidad, Notificaciones, Cuentas vinculadas (con Last.fm), Reproducción, Apariencia y Ayuda.
  - **Administración:** una entrada propia en el sidebar, visible **solo** si el usuario autenticado tiene permisos administrativos.
- Administración puede contener, entre otras cosas: gestión de usuarios, invitaciones, cola de descargas, almacenamiento, configuración del servidor, estado del sistema, gestión de fuentes y proveedores y funciones de mantenimiento.
- Mostrar u ocultar secciones según los permisos es **solo una decisión de UX**. MeloraServer valida los permisos de cada petición administrativa por su cuenta (D-05).
- En móvil se mantiene la misma separación conceptual, adaptada a su diseño.
- Last.fm queda organizado en Ajustes → Cuentas vinculadas → Last.fm, en las dos plataformas.
- Impacto: cierra el hueco de diseño que señalaba D-05, es decir, que el desktop no tenía administración.

### D-21 · UI-Q20: playlists en el desktop (resuelta el 2026-09-12)
- Se elimina la entrada fija "Playlist" del sidebar.
- Se mantiene la lista rápida de playlists del sidebar y se añade una pestaña **Playlists** dentro de "Your Library".
- La vista completa permite al menos buscar, ordenar y navegar, y sirve para bibliotecas grandes.
- El sidebar sigue siendo un acceso rápido a playlists relevantes, recientes o seleccionadas.
- Los dos accesos muestran **exactamente los mismos datos privados** del usuario; no son dos sistemas de playlists distintos.

### D-22 · UI-Q21: selección de shell y adaptación al ancho (resuelta el 2026-09-12)
- En v1, el shell se elige **por plataforma**: Android usa el diseño móvil y Windows el de desktop.
- Dentro del desktop hay adaptación al ancho de ventana. Cifras de referencia iniciales:
  - A partir de unos 1280 px, desktop completo.
  - Por debajo de unos 1280 px, el panel secundario puede pasar a overlay o drawer.
  - Por debajo de unos 1100 px, el sidebar puede compactarse a iconos.
  - Tamaño mínimo aproximado: 960 × 600.
- Las cifras definitivas se ajustarán en la implementación visual, comparando con el diseño original.
- La elección de shell debe estar **centralizada en un único punto** (`LayoutResolver` → `MobileShell` / `DesktopShell`), nunca repartida en comprobaciones de plataforma por toda la app.
- La arquitectura debe permitir añadir en el futuro otros shells (`TabletShell`, `TVShell`, `DesktopTouchShell`) o pasar a una estrategia híbrida de plataforma y tamaño, sin rehacer la lógica de negocio.
- El estado de sesión, reproducción, cola, usuario y biblioteca debe estar **desacoplado del shell visual**, para que cambiar de layout no pierda ni duplique ese estado.

### D-23 · UI-Q26: información pública del servidor (resuelta el 2026-09-12)
- Sin autenticación, MeloraServer expone **solo** lo mínimo para comprobar que es una instancia compatible: `product_id`, `api_version`, `minimum_client_version`, `server_name` (opcional) y `authentication_required = true`.
- **No** devuelve estadísticas de biblioteca, número de canciones, usuarios, almacenamiento ni ninguna otra información interna.
- Este endpoint público y el de login llevan **rate limiting**, por ser de los pocos accesibles sin sesión.

### D-24 · UI-Q31: roles, permisos y baja de usuarios (resuelta el 2026-09-12)
- Tres roles iniciales: Owner, Admin y Listener, implementados **internamente sobre un catálogo de permisos**. La autorización real nunca depende solo de comparar nombres de roles.
- Un **Admin**: gestiona usuarios Listener; **no** puede modificar, degradar, desactivar ni eliminar a otros Admin; **no** puede modificar al Owner; **no** puede concederse permisos superiores; **no** puede transferirse el rol Owner.
- Solo el **Owner** concede o retira el rol Admin.
- La **transferencia de Owner** está permitida, es exclusiva del Owner actual y exige una reautenticación reciente.
- La instancia tiene **siempre exactamente un Owner activo**.
- Existen dos operaciones distintas:
  - **Desactivar usuario:** reversible. No puede iniciar sesiones nuevas ni usar las existentes mientras esté desactivado, pero sus datos se conservan.
  - **Eliminar usuario:** explícita, destructiva, solo con el permiso correspondiente y con confirmación.
- Al eliminar un usuario se borran sus datos privados: playlists, likes, historial, álbumes guardados, artistas seguidos, preferencias, vinculaciones personales, datos de Last.fm, mixes, sesiones y refresh tokens.
- **El audio de la pool global compartida no se elimina automáticamente**, porque otros usuarios pueden estar usándolo.
- La eliminación mantiene la integridad referencial y no deja sesiones ni tokens válidos del usuario eliminado.

### D-25 · UI-Q32: autenticación siempre obligatoria (resuelta el 2026-09-12)
- La autenticación es **siempre obligatoria**. No hay modo anónimo en v1.
- Únicos endpoints accesibles sin sesión: discovery o handshake del servidor, login, refresh de sesión cuando corresponda, registro por invitación y los callbacks públicos estrictamente necesarios.
- Todo lo demás exige identidad autenticada: biblioteca, búsquedas, reproducción, streaming, playlists, likes, recomendaciones, descargas, administración, configuración y datos de usuario.
- El estado "Authentication required" del cliente significa solo que el servidor se ha encontrado y falta iniciar sesión.

### D-26 · UI-Q33: sesiones y tokens (resuelta el 2026-09-12)
- Access tokens de corta duración y refresh tokens **rotatorios**. Referencias iniciales:
  - Access token: unos 15 minutos.
  - Con "Remember this device": el refresh token va al almacenamiento seguro y dura unos 90 días, renovándose con el uso.
  - Sin "Remember this device": el refresh token vive **solo en memoria** y la sesión termina al cerrar la app por completo.
- Las duraciones definitivas serán **configurables desde el servidor** y se documentarán en la fase de arquitectura.
- En cada uso correcto de un refresh token: se valida, se emiten un access token y un refresh token nuevos, y se **invalida el anterior**.
- El servidor debe detectar, cuando sea técnicamente viable, la reutilización de un refresh token ya rotado y **revocar la sesión afectada**.
- Cerrar sesión **revoca la sesión en el servidor**; no basta con borrar los tokens del cliente.
- "Remember this device" solo determina si el refresh token puede persistir en el almacenamiento seguro del dispositivo.

### D-27 · UI-Q34: contenido del QR (resuelta el 2026-09-12)
- En v1, el QR contiene **únicamente la URL de MeloraServer**.
- **Nunca** incluye contraseña, access token, refresh token, credenciales ni ningún token permanente.
- Su propósito en v1 es evitar escribir la dirección a mano: un dispositivo autenticado muestra el QR, el nuevo lo escanea, obtiene la dirección y hace un login normal.
- La arquitectura queda preparada para un emparejamiento seguro futuro (token de un solo uso, caducidad muy corta, confirmación en un dispositivo ya autenticado y registro de auditoría), pero ese flujo **queda fuera de v1**.

### D-28 · UI-Q35: sesiones activas (resuelta el 2026-09-12)
- Cada sesión guarda y muestra solo lo necesario para reconocer el dispositivo: nombre del dispositivo, plataforma, fecha de creación y última actividad.
- **No** se usan ciudad, geolocalización ni GeoIP.
- La IP **no** se persiste como metadato visible de sesión, salvo que en el futuro lo justifique una necesidad concreta de seguridad o auditoría.
- Desde MeloraClient el usuario puede cerrar una sesión concreta, todas las demás o todas.
- Al cerrar una sesión, MeloraServer **revoca inmediatamente** sus refresh tokens.
- Si el usuario cambia la contraseña o hace una operación de seguridad sensible, la arquitectura debe permitir revocar otras sesiones cuando corresponda.

### D-29 · DT-Q6: credenciales de YouTube a nivel de instancia (resuelta el 2026-09-12)
- Las credenciales, cookies, PO tokens y demás secretos que necesite YouTube Music son **configuración de la instancia**, no credenciales de cada usuario. Es coherente con que la descarga alimente la pool global compartida.
- Melora intenta primero usar YouTube Music **sin credenciales**, mientras sea técnicamente posible.
- Si luego hacen falta, las configura un usuario con permisos administrativos desde la sección de Administración de MeloraClient.
- Los secretos deben: guardarse cifrados en MeloraServer; no aparecer nunca en logs; no devolverse completos al cliente después de guardarlos; poder actualizarse; poder eliminarse; y mantenerse separados de credenciales personales como las de Last.fm.
- La interfaz solo muestra estados (Configurado, No configurado, Requiere actualización, Error de autenticación), **nunca el secreto**.
- La arquitectura decidirá después cómo se guarda y se gestiona la clave con la que se cifran los secretos persistentes.

### D-30 · UI-Q38: importar playlists de Spotify (resuelta el 2026-09-12)
- Dos vías de entrada: pegar una URL de Spotify en la búsqueda global, y un botón "Importar playlist" en la sección de playlists.
- Si la búsqueda detecta una URL compatible de Spotify, abre el flujo de importación **en lugar de** buscar.
- Antes de importar se muestra una vista previa: portada, nombre, autor o propietario cuando esté disponible, número de canciones e información básica.
- Flujo: URL → obtener metadatos → vista previa → confirmar → resolver canciones contra YouTube Music → importar la playlist → descargas, "Needs your pick" y errores → resumen final.
- El resumen final indica: encontradas, descargadas, ya existentes, pendientes, "Needs your pick" y fallidas.

### D-31 · UI-Q39: copia frente a sincronización (resuelta el 2026-09-12)
- En v1, una playlist importada es una **copia** dentro de Melora, no una sincronización continua en segundo plano.
- La playlist conserva su origen de Spotify para permitir un **"Volver a sincronizar" manual**. La sincronización periódica automática podrá añadirse más adelante.
- Durante la importación hay una opción **"Descargar las canciones que falten", activada por defecto**.
- Comportamiento: importar → resolver canciones → comprobar la pool global → reutilizar las que ya existen → descargar automáticamente las que faltan.
- El usuario puede desmarcarla si solo quiere la estructura de la playlist, sin descargar el audio ahora.
- Una resincronización manual detecta canciones nuevas, canciones eliminadas y cambios de orden, y muestra los cambios antes de aplicar operaciones destructivas cuando corresponda.

### D-32 · UI-Q40 y DT-Q3: fuente de búsqueda y metadatos (resuelta el 2026-09-12)
- En v1, **YouTube Music** es la fuente principal de búsqueda y de metadatos musicales.
- **Spotify se usa solo para importar playlists por URL**, nunca como motor general de búsqueda.
- Estructura conceptual:
  - Search, Artist y Album → `MetadataProvider` → `YouTubeMusicMetadataProvider`.
  - URL de playlist de Spotify → `PlaylistImportProvider` → `SpotifyScraperImportProvider`.
- El sistema de metadatos queda abstraído (`MetadataProvider`, con `YouTubeMusicMetadataProvider` en v1), para admitir fuentes futuras.
- Si el prototipo muestra información que YouTube Music no da de forma fiable, como ciertas estadísticas sociales, esa información **se elimina o se sustituye por datos reales**. No se inventan valores.

### D-33 · UI-Q41 y DT-Q8: matching y "Needs your pick" (resuelta el 2026-09-12)
- El matching contra los candidatos de YouTube Music es **automático cuando la confianza es alta**.
- Si no es fiable, la pista pasa a **"Needs your pick"**, donde el usuario elige entre candidatos **sin bloquear el resto de la cola**.
- **Downtify se usa como referencia funcional y técnica**, no como código. Hay que estudiar: cómo construye las búsquedas, cómo normaliza títulos y artistas, qué candidatos obtiene, con qué criterios los compara, cómo trata la duración, cómo distingue versiones, cómo detecta remix, live, remaster, explicit y clean, cómo decide la mejor coincidencia, qué hace cuando hay varias opciones válidas y qué hace cuando no encuentra ninguna fiable.
- La intención es **reproducir o mejorar su comportamiento**, no copiar su implementación: referencia de comportamiento → análisis del algoritmo → especificación propia de Melora → implementación nueva. No se copia código GPL (D-01). Las heurísticas útiles se reimplementan y se documentan como parte del algoritmo de Melora.
- Melora puede mejorar el enfoque usando, cuando estén disponibles: título normalizado, artista o artistas, álbum, duración, versión, explicit o clean, live, remix, remaster, identificadores externos y metadatos adicionales de YouTube Music.
- Internamente hay un **score**, pero **no se muestra como una probabilidad exacta**. En la interfaz se muestra Alta, Media o Baja, no "87,4 %".
- El umbral de selección automática se define en arquitectura y pruebas, y podrá ajustarse después.
- Como la pool de audio es global, **ante una duda razonable Melora prefiere preguntar** antes que meter una versión incorrecta que afectaría a todos.
- Los administradores podrán **corregir después** una asociación incorrecta entre la identidad de una canción y su asset.

### D-34 · UI-Q49: visibilidad de las descargas (resuelta el 2026-09-12)
- Cada usuario ve **solo sus propias solicitudes**. La cola real del servidor es global, pero eso es un detalle interno.
- Si dos usuarios piden la misma canción, **no se crean dos descargas**: la segunda petición se asocia al trabajo existente.
- El segundo usuario ve el progreso como parte de sus solicitudes, pero **no sabe quién más la pidió** ni cuántos la esperan.
- Los administradores pueden tener una vista global de la cola cuando tengan el permiso correspondiente.

### D-35 · UI-Q50: control de la cola (resuelta el 2026-09-12)
- Un usuario normal gestiona **solo sus propias solicitudes**.
- `Listener` tiene por defecto el permiso **`downloads.request`**, que un usuario autorizado puede retirar.
- Un Listener puede: solicitar una descarga, cancelar su solicitud y repriorizar sus propias solicitudes cuando sea técnicamente posible.
- Al cancelar, solo se elimina **su** asociación con el trabajo: si quedan otros solicitantes, la descarga continúa; si no queda ninguno, el trabajo puede cancelarse.
- Son operaciones administrativas: pausar toda la cola, reordenar la cola global, cancelar trabajos globalmente y cambiar la concurrencia.

### D-36 · UI-Q51: calidad y concurrencia (resuelta el 2026-09-12)
- **Configuración del servidor:** número máximo de descargas simultáneas, formato y calidad almacenados, configuración del `DownloadProvider`, límites y comportamiento de los workers.
- **Preferencias del usuario:** calidad de streaming y comportamiento en wifi o datos móviles cuando corresponda.
- Como la pool es global, **no se guardan calidades distintas** solo porque los usuarios tengan preferencias distintas.
- Guardar varias variantes podrá evaluarse en el futuro si aparece una necesidad real; queda fuera de v1.

### D-37 · UI-Q52: información de calidad honesta (resuelta el 2026-09-12)
- La interfaz **no afirma** que algo es FLAC, lossless o 24/96 cuando la fuente real no lo ofrece. Se eliminan del prototipo los textos y las opciones que prometan formatos inalcanzables.
- El reproductor puede mostrar **dinámicamente los datos técnicos reales** del asset: codec, bitrate, sample rate, canales y formato o contenedor.
- Si en el futuro se añade una fuente lossless, la misma interfaz mostrará FLAC, 24 bits o 96 kHz **solo cuando sea cierto**.

### D-38 · UI-Q53: like sin audio descargado (resuelta el 2026-09-12)
- Se puede dar Like a una canción aunque **no** esté descargada.
- El Like es **una propiedad privada del usuario** y **no provoca** una descarga automática.
- Un estado válido es: metadatos sí, artwork sí, audio no, liked true.
- En "Liked Songs", las canciones sin audio se marcan claramente como pendientes de descargar.
- Podrá existir más adelante una preferencia "Auto-download liked songs", **desactivada por defecto** y no necesaria para v1.

### D-39 · UI-Q54 y DT-Q5: formato almacenado y transcodificación (resuelta el 2026-09-12)
- Melora guarda el audio **en el formato original** de la fuente siempre que sea posible (opus, m4a o el que entregue YouTube Music). **No** se convierte todo a MP3, para no añadir una segunda pérdida de calidad.
- Se transcodifica **solo** cuando el cliente no es compatible con el formato, o cuando el usuario pide una calidad de streaming inferior.
- Modelo: asset original → si es compatible, stream directo; si no lo es o se pide otro bitrate, pasa por el transcodificador.
- Se podrá usar caché de transcodificación si resulta beneficioso.
- La arquitectura debe **comprobar la compatibilidad real** de los formatos en Android y Windows antes de decidir cuándo hace falta transcodificar.

### D-40 · DT-Q2: importación de Spotify sin credenciales (resuelta el 2026-09-12)
- En v1, Melora importa playlists de Spotify con un enfoque **funcionalmente similar al de Downtify**: recibe una URL pública, obtiene los datos por scraping o por los endpoints internos de Spotify, **sin exigir** que el admin cree una aplicación oficial de Spotify, y después resuelve cada pista contra YouTube Music.
- Downtify es referencia para entender el flujo, los endpoints, los parámetros y los mecanismos. **No se copia su código GPL**; la implementación es propia (D-01).
- Todo queda tras la interfaz `PlaylistImportProvider`, con `SpotifyScraperImportProvider` en v1. **La lógica específica de Spotify no debe filtrarse al resto de MeloraServer.**
- El proveedor devuelve un modelo interno normalizado: `playlist_id`, título, descripción, propietario, artwork y `tracks[]`; cada track con título, artistas, álbum, duración, artwork, identificadores de Spotify y posición.
- Se asume explícitamente que **este método puede romperse** cuando Spotify cambie su web o sus endpoints. Por eso:
  - toda la lógica del scraper y de la API privada vive en **un único módulo o proveedor**;
  - los cambios de Spotify deben resolverse tocando solo ese proveedor, siempre que sea posible;
  - su fallo **no debe afectar** al catálogo, la reproducción, Last.fm ni las descargas de YouTube Music;
  - debe haber errores claros y observables cuando el formato cambie o deje de funcionar;
  - **nunca** debe fallar en silencio ni crear playlists incompletas como si la importación hubiera ido bien.
- Si deja de funcionar, MeloraClient informa claramente: "La importación desde Spotify está temporalmente no disponible".
- Queda abierta la posibilidad de añadir después otros proveedores, incluido uno basado en la API oficial de Spotify. **La API oficial no es un requisito para usar la importación en v1.**
- Riesgo aceptado: este mecanismo usa superficies no documentadas de Spotify, con el consiguiente riesgo respecto a sus términos de servicio y de roturas frecuentes. Enlaza con DT-Q10.

### D-41 · Sistema de artwork y portadas (decisión nueva, 2026-09-12)
> Decisión transversal: afecta a búsqueda, catálogo, almacenamiento, API, playlists, recomendaciones y UI. Amplía y sustituye lo que UI-Q57 había respondido solo por evidencia.

- **El artwork es parte de los metadatos de una canción y no depende de que el audio esté descargado.** Un estado válido es: metadatos sí, artwork sí, audio no. Es intencionado.
- Al resolver una canción en YouTube Music, Melora puede **obtener y cachear su artwork** aunque nadie haya pedido aún el audio. El audio solo se descarga cuando se solicita.
- Así tienen portada: búsqueda, artista, álbum, playlist, mix, recomendaciones y biblioteca, aunque las canciones todavía no se puedan reproducir.
- **Las imágenes las sirve MeloraServer.** Una vez cacheada o almacenada, MeloraClient la pide **a MeloraServer**, no a YouTube Music. Los clientes no deben pedir repetidamente las mismas imágenes a la fuente original. Así, según Melora conoce más contenido, bajan las peticiones repetidas a YouTube Music.
- Las respuestas JSON llevan **una URL o referencia** al artwork servido por Melora, **nunca los bytes** de la imagen.
- **Deduplicación:** no se guarda una copia por canción. Muchas pistas de un álbum comparten portada, así que `Artwork` es un recurso reutilizable al que apuntan varias pistas y el álbum. Campos conceptuales: `id`, `source`, `source_url`, `local_storage_reference`, `hash`, `mime_type`, `width`, `height`. La deduplicación puede usar identificadores conocidos o hashes del contenido.
- **Política de caché**, dirección inicial:
  - Artwork de resultados de búsqueda: caché temporal con TTL.
  - Artwork del catálogo: persistente.
  - Artwork de pistas descargadas: persistente.
  - Artwork de playlists y mixes: cacheado y regenerable.
  - Los TTL definitivos, los límites de almacenamiento, la limpieza y la promoción de caché temporal a persistente se deciden en arquitectura.
- **Aclaración sobre los prototipos:** las filas de canciones muestran hoy un bloque con dos iniciales. **No es una decisión de diseño**, sino una limitación de la herramienta con la que se hicieron. La implementación real muestra la portada en búsqueda, álbum, artista, playlists, mixes, historial, cola, biblioteca, recomendaciones y reproductor. Las iniciales quedan **solo como fallback** cuando no haya artwork, esté cargando, falle la descarga o la imagen guardada sea inválida.
- **Artwork de playlists y mixes:** si no hay portada personalizada, se genera automáticamente un mosaico con las cuatro primeras canciones con artwork válido. Es el comportamiento por defecto de todos los mixes generados (Daily Mix, Discovery Mix, Deep Cuts, Artist Mix, Genre Mix y Melora Radio).
  - 4 portadas → mosaico 2×2; 3 o 2 → composición adaptada; 1 → portada única; 0 → artwork genérico de Melora.
  - El mosaico es **determinista** para la misma composición.
  - Lo genera, cachea, invalida y sirve **MeloraServer**; los clientes no reconstruyen las mismas imágenes una y otra vez.
  - Si cambian las primeras canciones relevantes, el artwork se invalida y se regenera cuando corresponda.
- Esta lógica forma parte del **sistema general de artwork**; no se implementa por separado en cada pantalla.

### D-42 · UI-Q43: vinculación de Last.fm (resuelta el 2026-09-12)
- La vinculación se gestiona **principalmente desde MeloraServer**.
- Las **credenciales de aplicación** de Last.fm son configuración de instancia, guardadas de forma segura en el servidor. **El secreto nunca se envía a MeloraClient.**
- La **sesión o token personal** de Last.fm es de cada usuario y se guarda **cifrada** en MeloraServer.
- Flujo: el cliente pulsa "Vincular Last.fm" → el servidor inicia la autorización → el cliente abre el navegador del sistema → el usuario autoriza en Last.fm → callback en MeloraServer → el servidor completa la vinculación → el cliente recibe o consulta el nuevo estado → invalida el estado dependiente → refresca automáticamente las pantallas afectadas (D-15).
- Después del gate, **`integration-researcher` debe verificar el protocolo real** de autenticación de Last.fm con documentación oficial antes de implementar nada. **No se asume OAuth 2.0.**
- El usuario nunca debe tener que cerrar y reabrir MeloraClient.

### D-43 · UI-Q44: scrobbling desde el servidor (resuelta el 2026-09-12)
- **MeloraServer** envía los scrobbles y el estado "Now Playing". Los clientes **no** envían eventos directamente a Last.fm.
- MeloraClient manda a MeloraServer los eventos de reproducción suficientes para mantener el historial privado, el progreso, el "Now Playing" y los scrobbles.
- La sesión o credencial personal de Last.fm **nunca sale del servidor**.
- **El servidor decide** cuándo una reproducción cumple las reglas para contar como scrobble.
- Si Last.fm falla o no responde, hay una **cola de reintentos con backoff**.
- El sistema debe ser **idempotente** cuando corresponda, para no duplicar scrobbles por reintentos o eventos repetidos.

### D-44 · UI-Q45: loved tracks bidireccionales (resuelta el 2026-09-12)
- Los likes de Melora y los loved tracks de Last.fm se sincronizan **en ambos sentidos**. Al vincular la cuenta, Melora puede **importar los loved existentes** y convertirlos en likes de la biblioteca privada.
- Like en Melora → Love en Last.fm; Unlike → Unlove. Los cambios detectados en Last.fm se reflejan en Melora.
- La sincronización es **completamente privada por usuario**.
- Para un loved track que no esté en el catálogo: resolver identidad → buscar candidatos en YouTube Music → matching → guardar metadatos y artwork → `liked = true`, **sin descargar el audio**. Estado resultante: metadatos sí, artwork sí, audio no, liked true (coherente con D-38 y D-41).
- Si el matching no tiene confianza suficiente, se usa el mismo pipeline **"Needs your pick"** (D-33). **Nunca** se asocia en silencio un loved track a una canción dudosa.
- **Anti-bucles:** la arquitectura debe registrar identidad canónica, estado sincronizado, origen del cambio, timestamp o versión y último estado conocido, para no propagar indefinidamente el mismo cambio.
- La primera importación masiva es un **trabajo en segundo plano con progreso**. Los errores individuales no bloquean el resto: lo que falle o necesite selección manual se aparta y la sincronización continúa.

### D-45 · UI-Q58: atribución de descargas (resuelta el 2026-09-12)
- Los administradores pueden ver **quién ha solicitado cada descarga**, pero solo en las vistas administrativas y con el permiso correspondiente.
- Los usuarios normales **nunca** ven quién solicita descargas ni qué descargan otros (coherente con D-34).
- En la sección de **Privacidad** se indica claramente que los administradores de una instancia self-hosted pueden consultar esa atribución por motivos operativos.
- Hay que distinguir con claridad: **atribución de un DownloadJob ≠ historial de reproducción**. Ver la atribución no da acceso al historial privado de escucha.
- El tiempo de conservación de la atribución se decide en arquitectura.

### D-46 · UI-Q59: nada social en v1 (resuelta el 2026-09-12)
- En v1 **no hay funciones sociales ni visibilidad entre cuentas**.
- Se eliminan del prototipo los ajustes "Visible to other accounts" y "Share what I play", porque no tendrían ninguna función real.
- Un usuario **no puede** consultar de otro: historial, qué está escuchando, likes, playlists privadas, artistas seguidos ni actividad.
- La arquitectura deja abierta la puerta a funciones sociales futuras, que deberían ser opt-in, explícitas, privadas por defecto y revocables.
- **No deben existir ajustes ni pantallas sociales sin funcionalidad real en v1.**

### D-47 · UI-Q60: novedades siempre personales (resuelta el 2026-09-12)
- "Recently added", "Just Landed" y bloques equivalentes son **personales por usuario** en v1.
- **No existe** ninguna sección que muestre lo último descargado por todos los usuarios del servidor.
- "Recently added" son los elementos que ese usuario ha añadido hace poco a su biblioteca privada.
- "Added 3 days ago" se refiere a **cuándo lo añadió ese usuario a su biblioteca**, no a cuándo entró el audio en la pool global.
- "Just Landed", si se mantiene, se reinterpreta como contenido nuevo o relevante **para ese usuario**: recomendaciones nuevas, contenido descubierto, elementos añadidos hace poco a su biblioteca o contenido afín a sus gustos. **Nunca** como las últimas descargas globales de otros.
- En una instancia pequeña no debe poder deducirse qué música descarga cada persona. La pool sigue siendo compartida internamente, pero **su actividad no se convierte en una función social**.

### D-48 · UI-Q64: TLS y red local (resuelta el 2026-09-12)
- En v1: **HTTPS obligatorio** para conexiones remotas o no locales; **HTTP permitido solo** para direcciones privadas o locales.
- MeloraClient distingue entre conexiones locales y remotas. Si se usa HTTP en red local, **la interfaz avisa** de que la conexión no está cifrada.
- **Nunca** se desactiva la validación TLS para que algo funcione. No debe existir ninguna opción equivalente a "ignorar errores de certificado", "desactivar verificación TLS" o "aceptar todos los certificados".
- Para una conexión remota: HTTP se rechaza; HTTPS válido se permite.
- La arquitectura queda preparada para admitir después certificados propios o una CA privada, importados de forma explícita y controlada, para usar certificados autofirmados sin rebajar la seguridad global.

---

### D-49 · Estado "Personalization warming up" (resuelta el 2026-09-12)
- Con Last.fm vinculado pero **señales insuficientes**, Melora entra en un estado explícito de calentamiento: Last.fm conectado → señales insuficientes → `Personalization warming up`.
- La UI explica que todavía no hay datos suficientes para generar recomendaciones personalizadas fiables.
- Mientras tanto, Home puede mostrar contenido **que no se presente como personalizado**: biblioteca reciente, álbumes guardados, artistas seguidos, historial propio y accesos a búsqueda y biblioteca.
- **Prohibido generar falsos `Daily Mix`** ni recomendaciones de baja calidad solo para rellenar la interfaz.
- Cuando haya señales suficientes, Melora genera automáticamente los mixes y recomendaciones y **refresca la UI sin reiniciar la app** (D-15).
- **No se fija un número rígido de señales.** La arquitectura define una métrica de cobertura o confianza **configurable**.
- Cierra el residuo de D-14 sobre qué ve un usuario sin personalización disponible.

### D-50 · Atribución obligatoria de Last.fm (resuelta el 2026-09-12)
- Se incluye. Como mínimo en Ajustes → Cuentas vinculadas → Last.fm, y también en las pantallas de mixes y recomendaciones cuando los términos de Last.fm lo exijan.
- `integration-researcher` debe documentar el **texto, marca o logo exactos** que Last.fm exige oficialmente. **No se inventa** ninguna frase legal ni de atribución.

### D-51 · Uso no comercial (resuelta el 2026-09-12)
- Melora v1 es **self-hosted, personal y no comercial**. La restricción se documenta expresamente.
- Si en el futuro hubiera uso comercial, monetización o distribución comercial, **habrá que revisar antes** los términos y la integración de Last.fm.

### D-52 · monthlyListeners (resuelta el 2026-09-12)
- Se muestra el número de oyentes mensuales **cuando `ytmusicapi` lo proporcione**; si no está disponible, simplemente no se muestra. Es metadata **opcional y nullable**.
- **Ninguna funcionalidad depende de él.** No se usa para matching, identidad de pistas, recomendaciones, descargas ni likes.
- Es solo información visual que enriquece la ficha del artista. **Nunca se inventa ni se estima.**
- Se documenta que procede del **comportamiento observado de `ytmusicapi`**, no de una API pública oficial de Google.
- Matiza D-32: lo que YouTube Music sí entrega de forma observable puede mostrarse.

### D-53 · Importación parcial de Spotify (resuelta el 2026-09-12)
- La importación **continúa aunque falten campos secundarios**. `owner`, `description` y `artwork` **no** son obligatorios.
- Mínimos conceptuales para considerar una playlist importable: playlist identificable, título utilizable, tracks y orden de tracks.
- La UI puede informar de que parte de la metadata no estaba disponible.
- Una playlist de 100 canciones **no debe fallar entera** solo porque Spotify deje de devolver la descripción o el propietario.
- Matiza D-30 y D-40.

### D-54 · Runtime del servidor (resuelta el 2026-09-12)
- **Python 3.12+** aprobado para la API y los workers de MeloraServer, por el ecosistema que se va a usar: yt-dlp, ytmusicapi, matching, workers, scraper de Spotify y Last.fm.
- Se evita introducir otro lenguaje entre API y worker si no hay una ventaja técnica clara.
- **El framework web concreto sigue sin decidir** y se decide en ADR-0010. **No se asume FastAPI** solo porque lo use Downtify: hay que comparar alternativas razonables y justificar la recomendación.

### D-55 · PostgreSQL obligatorio (resuelta el 2026-09-12)
- PostgreSQL es **dependencia obligatoria** de Melora v1. **SQLite queda fuera de v1.**
- No se degrada la arquitectura para mantener compatibilidad con SQLite. Se conservan: API separada del worker, jobs persistentes, concurrencia correcta, `SKIP LOCKED`, integridad transaccional e indexación adecuada para matching.
- Arquitectura objetivo: MeloraServer = API + Worker + PostgreSQL.

### D-56 · Prioridad entre solicitantes: fair scheduling (resuelta el 2026-09-12)
- **Rechazadas** las dos opciones extremas: la prioridad global **no** es el máximo pedido por cualquier usuario, porque permitiría monopolizar la cola; y la repriorización **no** puede ser solo visual y sin efecto real.
- Modelo elegido: **fair scheduling por usuario**. Cada usuario prioriza dentro de sus propias solicitudes, y un scheduler global mantiene la equidad entre usuarios.
- Un usuario **no puede monopolizar indefinidamente** la cola.
- Si varios usuarios piden el mismo track sigue existiendo **un único `DownloadJob`** (D-34).
- Los administradores sí pueden aplicar una **prioridad global explícita** cuando haga falta.
- **ADR-0005 debe documentar el algoritmo concreto de fairness antes de implementar.**

### D-57 · Límite de solicitudes activas y pausa propia (resuelta el 2026-09-12)
- Hay un **límite de solicitudes activas por usuario**, **configurable a nivel de servidor**. No se fija un valor rígido en código.
- Se diferencian: solicitudes activas, en cola, y completadas o históricas.
- Objetivo: que un solo usuario no pueda importar miles de canciones y monopolizar la cola.
- Existe una acción **"Pause my downloads"** que afecta **solo** a las solicitudes de ese usuario. Si un `DownloadJob` lo siguen requiriendo otros usuarios, **el job no se detiene**.
- La **pausa global** sigue siendo una operación administrativa (D-35).

### D-58 · Retención de la atribución de descargas (resuelta el 2026-09-12)
- **30 días por defecto**, configurable por el Owner. Sustituye a los 90 días que proponía la arquitectura.
- Pasado ese periodo, la asociación usuario → job se **elimina o se anonimiza**.
- Se distingue con claridad: **estado técnico del `DownloadJob` ≠ identidad de quien lo solicitó**. El sistema puede conservar la información técnica del job sin conservar indefinidamente quién lo pidió.
- Concreta el residuo de D-45.

### D-59 · TTL y presupuesto de artwork (resuelta el 2026-09-12)
- Valores iniciales: artwork de búsqueda con **TTL de 7 días** y **periodo de gracia de 30 días**. El artwork **persistente no tiene TTL** mientras tenga referencias persistentes.
- **El presupuesto máximo de caché temporal no es un valor universal fijo**: es configurable por el administrador. Sustituye a los 5 GB que proponía la arquitectura.
- La limpieza es **reference-aware más LRU o last-accessed**.
- **Nunca** se elimina una imagen que siga referenciada como artwork persistente de un Track, Album, Playlist o Mix.
- El sistema debe distinguir correctamente artwork temporal o de caché frente a artwork persistente o referenciado.
- Concreta el residuo de D-41.

### D-60 · Matching: Downtify como baseline inicial (resuelta el 2026-09-12)
- **No se crea todavía un corpus propio de Melora.** El matching inicial usa **Downtify como referencia principal de comportamiento**.
- Hay que analizar y documentar cómo resuelve hoy: construcción de la búsqueda, normalización de títulos y de artistas, selección de candidatos, comparación de duración, remix, live, remaster, explicit y clean, varios artistas, elección de la mejor coincidencia, varias opciones posibles y ausencia de coincidencia clara.
- Camino obligatorio: estudiar comportamiento → documentar algoritmo y heurísticas → **reimplementar comportamiento equivalente en Melora**. **Prohibido copiar código GPL** dentro de MeloraServer (D-01).
- Sobre esa base se aplica la protección ya decidida en D-33: confianza alta lleva a selección automática; confianza insuficiente lleva a "Needs your pick".
- Si Downtify no usa un score explícito, se documenta la heurística exacta y se diseña un equivalente propio.
- **No se cambia arbitrariamente el comportamiento** antes de tener datos que lo justifiquen.
- Hay que documentar también: casos que Downtify resuelve bien, casos ambiguos, limitaciones, y falsos positivos y negativos probables.
- El corpus propio de evaluación **queda aplazado** hasta tener implementación y casos reales. **Nunca se usarán datos privados de usuarios como dataset.**

### D-61 · Licencia del proyecto (resuelta el 2026-09-12)
- **La licencia definitiva no se fija todavía.** Se crea un ADR específico (**ADR-0013**) antes de publicar o distribuir Melora.
- Mientras tanto: no copiar código GPL de Downtify, mantener trazabilidad de dependencias, registrar sus licencias y mantener MeloraServer como implementación propia.
- El ADR debe comparar al menos **MIT, Apache-2.0, GPL-3.0 y AGPL-3.0** y explicar las consecuencias concretas de cada una para un proyecto self-hosted.
- **No se selecciona la licencia final sin presentar antes las alternativas al owner.** Cierra el residuo de D-01.

### D-62 · Numeración de ADR (resuelta el 2026-09-12)
- Se mantiene intacta la numeración de ADR-0001 a ADR-0007, y continúa así:
  - **ADR-0008** — Streaming and Audio
  - **ADR-0009** — Realtime and Client Synchronization
  - **ADR-0010** — Server Runtime and Web Framework
  - **ADR-0011** — API Contract and Versioning
  - **ADR-0012** — Last.fm Integration
  - **ADR-0013** — Project Licensing
- Si aparece otro tema que necesite ADR propio, **no se reutiliza ningún número anterior**: se propone el siguiente.

### D-63 · HTTPS de Last.fm: obligatorio y fallo cerrado (resuelta el 2026-09-12)
- La integración usa **exclusivamente `https://ws.audioscrobbler.com/`**.
- Melora **nunca** debe: degradar automáticamente a HTTP, desactivar la validación TLS, aceptar certificados inválidos ni enviar `session keys` por HTTP.
- Si HTTPS deja de funcionar, **la integración de Last.fm queda no disponible** y el resto de Melora sigue funcionando con normalidad. Se prefiere perder Last.fm temporalmente antes que enviar una `session key` sin cifrar.
- Se documenta que HTTPS **funciona de forma observada** (2026-09-12) y que **no existe compromiso explícito** en la documentación encontrada. Hay que intentar obtener confirmación oficial, y el riesgo se conserva dentro de ADR-0012.
- **ADR-0012 deja de estar bloqueado**: puede escribirse reflejando esta limitación, siempre que la arquitectura imponga HTTPS estricto con fallo cerrado y sin ningún camino de vuelta a HTTP.

### D-64 · Presupuesto de caché de datos de Last.fm (resuelta el 2026-09-12)
- Objetivo interno **conservador: 50 MB por instancia**, con margen frente al tope externo de 100 MB de sus términos.
- El presupuesto cubre **solo datos persistidos o cacheados procedentes de Last.fm**, no los datos propios de Melora.
- Se distinguen tres cosas, siempre que los términos permitan diferenciarlas: **datos recibidos de Last.fm ≠ estado interno de Melora ≠ resultados derivados por nuestro motor**.
- La arquitectura **minimiza la persistencia** de artistas similares, tags, top artists, loved tracks y scrobbles obtenidos remotamente, usando TTL y recuperación bajo demanda cuando sea posible. No se guarda indefinidamente todo lo que Last.fm devuelva.
- Si más adelante la interpretación oficial del tope resulta distinta, **se adapta el presupuesto sin cambiar el dominio** de Melora.

### D-65 · Atribución provisional de Last.fm (resuelta el 2026-09-12)
- El recurso oficial que citan sus términos ya no está disponible (404). Solución **provisional aprobada**: enlaces de retorno a Last.fm usando las URLs que entrega su propia API, más un **crédito textual visible**.
- **No se inventa ni se recrea** un logo oficial.
- Atribución textual clara en Ajustes → Cuentas vinculadas → Last.fm, y donde haga falta en las experiencias de personalización.
- Si Last.fm proporciona después un activo o texto oficial distinto, **se sustituye**. La situación se documenta expresamente en ADR-0012.

### D-66 · Desvinculación de Last.fm (resuelta el 2026-09-12)
- Melora **no debe afirmar que revoca algo que no puede revocar**. La interfaz distingue **"Desvincular Last.fm de Melora"** de **"Revocar acceso en Last.fm"**.
- Al desvincular: eliminar la `session key` almacenada, eliminar los datos de Last.fm que deban borrarse, desactivar el scrobbling, desactivar la sincronización de loved tracks, invalidar recomendaciones y mixes dependientes, y refrescar MeloraClient (D-15).
- Después puede mostrarse un enlace para **gestionar o revocar aplicaciones en Last.fm**, para que el usuario revoque también desde su cuenta.
- **Nunca** mostrar "Access revoked" si Melora solo ha borrado su copia local de la credencial.

### D-67 · Presupuesto de API de Last.fm (resuelta el 2026-09-12)
- Modelo **centralizado por instancia** (API Budget Manager): **20 % reservado a acciones interactivas** y **80 % para sincronización y trabajo de fondo**.
- El tráfico de fondo se reparte **de forma justa entre usuarios**; ningún usuario puede consumir indefinidamente todo el presupuesto.
- Ante señales de rate limiting o error 29: **detener o reducir el trabajo de fondo**, preservar las acciones interactivas cuando sea posible, y aplicar **backoff exponencial con jitter**.
- **No se inventan cifras de peticiones por minuto** que Last.fm no documente: la implementación se adapta dinámicamente a los límites observados.

### D-68 · FastAPI confirmado (resuelta el 2026-09-12)
- Stack aprobado: **Python 3.12+, FastAPI, Uvicorn y PostgreSQL 16+**. La justificación de ADR-0010 se acepta.
- FastAPI queda **confinado a `interfaces/http/`**, para no contaminar el dominio con dependencias del framework.

### D-69 · Asset canónico: esencia original (resuelta el 2026-09-12)
- Se distingue el **asset canónico almacenado** de lo que se entrega al cliente.
- El asset canónico **conserva el stream original obtenido, sin transcodificación con pérdida**. No se convierte automáticamente solo para normalizar formatos.
- **Remux sin recodificar audio: permitido** cuando haga falta para compatibilidad de reproducción.
- **Transcodificación: solo cuando sea realmente necesaria**, o para servir una calidad inferior solicitada.

### D-70 · Formato de origen preferido: **AAC/M4A** (fijada el 2026-10-12)

**El owner lo fija en `aac`** al abrir M17: *«vamos a mantener un formato
unificado para todo lo que se descargue el servidor»*, por la preocupación de
que los clientes pueden estar en muchos dispositivos distintos.

Es la salida 1 de ADR-0008 §3, que ese ADR ya marcaba como **preferida** sobre
transcodificar, y aplica el criterio de desempate que el propio D-70 fijó:
**si hay diferencia clara de compatibilidad, manda la compatibilidad.**

**Lo que esta decisión compra**, y es más de lo que parece: desaparece
*«el riesgo más alto de este ADR»* (§2.2) — que en Windows falte el paquete
*Web Media Extensions* y media pool no suene. AAC-LC en M4A es **nativo en
Windows y en Android** sin componentes opcionales, así que la compatibilidad
deja de depender de qué motor de reproducción se elija.

**Medido antes de fijarla** (yt-dlp contra YouTube Music real, 2026-10-12, tres
pistas: Thunderstruck, Bohemian Rhapsody, The Scarecrow):

```
140  m4a   mp4a.40.2  129-130k  44 kHz   AAC-LC      <- lo que se pedirá
251  webm  opus       129-134k  48 kHz               <- lo que se pedía
139  m4a   mp4a.40.5   49k      22 kHz   HE-AAC      <- NO: es el de baja
```

AAC-LC está disponible **en las tres**, y al mismo escalón de bitrate que el
Opus que tomábamos. El coste no es bajar de categoría: Opus suena algo mejor a
igual bitrate y eso es todo. **Ojo con el `139`**: también es M4A pero es
HE-AAC a 49k; el que se quiere es el `140`.

**Lo que esta decisión NO hace:**

- **No reescribe nada ya descargado** (ADR-0008 §4.4.1). Sólo afecta a
  descargas futuras. Hoy es irrelevante porque la pool está vacía, pero deja de
  serlo en cuanto se descargue algo.
- **No autoriza convertir el asset canónico.** D-69 y §7.9 siguen prohibiendo
  normalizar formatos por conversión: lo que cambia es **qué stream se pide**,
  no qué se hace con él después. Coste de CPU: cero.
- **No cierra la prueba en dispositivo** de ADR-0008 §10. La reduce a trámite
  —AAC-LC es la casilla «Sí, nativo» en toda la matriz— pero el ADR sigue
  marcado `Accepted` con un §2 que dice de sí mismo que no está medido.


**D-70bis · Si la fuente no ofrece AAC, se convierte (decidida el 2026-10-12).**
Confirmación del owner: *«a partir de ahora el formato de audio usado en el
proyecto es AAC/M4A»*, y ante la pregunta de qué hacer cuando una pista no lo
ofrezca: *«pedimos por defecto AAC, si no lo devuelve descargamos el mejor y lo
convertimos al formato AAC»*.

**Contradice ADR-0008 §7.9 y D-69**, y se decidió sabiéndolo; el ADR queda
revisado en ese punto con la razón. Lo que cuesta, dicho antes de decidir:
recomprimir Opus a AAC es audio de **segunda generación** —peor que el AAC
nativo y que el Opus original— y gasta CPU al ingerir, proporcional a la
duración.

**Lo que la hace aceptable es la frecuencia**: de tres pistas medidas, las tres
traían AAC-LC nativo. El camino caro es el excepcional. Las alternativas eran
peores en ambas direcciones: una pool mezclada que rompe el objetivo, o
canciones imposibles de tener.

**Residuo abierto:** medir cada cuánto ocurre de verdad. El supuesto que
sostiene la decisión es «es raro»; si resultara frecuente, hay que revisarla.

**Pendiente de implementar:** `acquisition.preferred_source_format` **existe
sólo en el ADR**, no en el código. Hoy se pide `bestaudio` y que todo saliera
en Opus era consecuencia de lo que ofrece la fuente, no una decisión. Entra en
M17 o antes.

**Cómo convertir, para que no se invente al implementarlo (2026-10-12).** El
owner preguntó si hay alguna técnica para no dañar mucho el audio. Investigado:
**no existe atajo** —decodificar a PCM y volver a codificar *es* la
transcodificación—, pero sí tres medidas que reducen el daño, y la primera es
la que cuenta:

1. **Codificar por encima del bitrate de origen.** El daño de segunda
   generación viene sobre todo de recomprimir al mismo o menor bitrate. De un
   Opus de ~130k se codifica AAC a **192 kbps**, no a 130. Subir el bitrate
   **no recupera** lo que el primer códec tiró, pero limita lo que tira el
   segundo. Hydrogenaudio documenta el caso contrario (256→128: «deterioro muy
   significativo» frente a 128 desde el original).
2. **Un solo paso**: decodificar una vez, codificar una vez. Nada de encadenar.
3. **Sin remuestrear**: Opus es siempre 48 kHz y el AAC se escribe también a
   48 kHz. (El AAC nativo de la fuente es 44,1 kHz; esa diferencia es inocua y
   esperable en los ficheros convertidos.)

**Codificador: el nativo de ffmpeg**, y no por preferencia sino por lo que hay:
la imagen del worker trae ffmpeg 7.1.5 con `aac` y **sin `libfdk_aac`**
(medido el 2026-10-12; las builds de Debian no lo incluyen por licencia). Da
igual para este caso: FDK es claramente mejor **por debajo de 128k**, y a
**192k el nativo es competitivo** — justo el punto donde esta receta trabaja.

**Opciones del codificador, medidas en nuestra propia imagen** (`ffmpeg -h
encoder=aac`, 2026-10-12). Se midió porque las fuentes web se contradicen: una
de 2019 afirmaba que el `aac_coder` por defecto había pasado a `fast`, y en
esta build **no es cierto**.

| opción | por defecto aquí | decisión | por qué |
|---|---|---|---|
| `-aac_coder` | `twoloop` | dejar | es el adecuado a bitrate alto, y ya es el que viene |
| `-aac_tns` | `true` | dejar | el conformado temporal de ruido también ayuda a 192k |
| `-aac_is` | `true` | **`0`** | el estéreo por intensidad descarta fase en bandas altas para ahorrar bits |
| `-aac_pns` | `true` | **`0`** | sustituye bandas ruidosas por ruido sintetizado en vez de codificarlas |
| `-ar` | — | no tocar | 48 kHz aparece en las frecuencias soportadas; no hace falta remuestrear |

Las dos que se desactivan son técnicas pensadas para **bitrates bajos**: a 192k
y desde una fuente ya comprimida no compran nada y sólo pueden restar. Queda
marcado como **razonado, no medido** —tiene fundamento, pero no hay escucha
comparada que lo respalde— y su efecto es de segundo orden frente al bitrate.

**El techo es el origen, no el codificador.** Un Opus de 130k ya descartó
contenido que ningún AAC va a recuperar; pasado cierto punto, subir calidad
sólo gasta disco.

**Consecuencia aceptada:** el fichero convertido pesa más que el AAC nativo que
se habría descargado (192k frente a ~130k). Se gasta bitrate para comprar
calidad en una pista que ya es de segunda generación, y sólo en el caso raro.

### D-71 · YouTube Music Premium: opcional (resuelta el 2026-09-12)
- Premium **nunca es obligatorio**. Melora debe funcionar con acceso anónimo o normal como **baseline obligatorio**.
- Unas credenciales Premium son una **capacidad opcional** configurable a nivel de instancia desde Administración. Deben guardarse cifradas, no aparecer en logs, no enviarse a clientes y poder eliminarse o reemplazarse (coherente con D-29).
- Melora **nunca promete 256 kbps** si la sesión configurada no permite obtenerlos (coherente con D-37).

### D-72 · Calidad de streaming en datos móviles (resuelta el 2026-09-12)
- Se mantiene la preferencia por usuario: en wifi, original o la mejor disponible; en datos móviles, **configurable por el usuario**.
- En Android el usuario puede elegir menor calidad para reducir consumo. En Windows la opción puede no mostrarse, porque el concepto no aplica.
- La calidad reducida usa transcodificación y caché cuando corresponda, **sin crear otra copia canónica permanente** de la canción (coherente con D-36 y D-69).

### D-73 · Handshake ampliable (resuelta el 2026-09-12)
- El handshake queda **preparado para evolucionar** sin implementar varias APIs mayores simultáneas si aún no existen.
- Campos conceptuales: `api_version`, `minimum_client_version`, `capabilities[]` y, si resulta útil, `supported_api_versions[]`.
- **No se complica v1 innecesariamente**, pero se evita un handshake imposible de ampliar después. Amplía D-23.

### D-74 · `personalizationReadiness` (resuelta el 2026-09-12)
- **Nada de números mágicos** tipo "20 scrobbles = listo". Se usa una **métrica compuesta de cobertura de señales**, que puede considerar: top artists disponibles, loved tracks, historial y scrobbles, variedad de artistas, artistas similares resolubles y tags o géneros disponibles.
- El motor produce un estado: **`insufficient` · `warming` · `ready`**.
- Los umbrales concretos se definen en **ADR-0014** y se ajustan después.
- **No se generan mixes personalizados mientras el estado sea `insufficient`** (coherente con D-49).

### D-75 · Notificaciones fuera de la app: fuera de v1 (resuelta el 2026-09-12)
- En v1 solo hay **notificaciones y eventos dentro de MeloraClient, servidos por SSE**.
- **No** se implementan push, email ni ningún sistema externo de notificaciones, salvo que aparezca después una necesidad concreta. Cierra UI-Q28 para v1.

### D-76 · Control remoto entre dispositivos: fuera de v1 (resuelta el 2026-09-12)
- Un dispositivo **no controla la reproducción de otro** en v1.
- Por tanto **SSE sigue siendo suficiente y WebSocket no es necesario** (confirma ADR-0009).
- La arquitectura queda abierta para añadirlo más adelante.

### D-77 · Capabilities y versionado (resuelta el 2026-09-12)
- Nombres de capability **estables y semánticos**, por ejemplo `downloads.request`, `downloads.manage`, `users.manage`, `invitations.manage`, `server.settings.manage`, `server.status.read`.
- **Evitar nombres ligados a elementos visuales** de la UI. **El servidor es la fuente de verdad.**
- Versionado de cliente y API: **SemVer** es suficiente. El contrato HTTP sigue bajo **`/api/v1`**.

### D-78 · Tamaño canónico de artwork: sin fijar (resuelta el 2026-09-12)
- **No se fija todavía** un tamaño canónico basándose solo en una suposición.
- El modelo define un **asset original o de referencia más derivados normalizados**, cacheables, para la UI.
- Antes de fijarlo hay que revisar las necesidades reales de móvil, escritorio, reproductor grande, página de álbum y mosaico de playlist.
- **Evitar almacenar imágenes absurdamente grandes** del proveedor si no aportan nada. La cifra exacta queda como parámetro de implementación tras estudiar los diseños.

### D-79 · Artwork y copias de seguridad (resuelta el 2026-09-12)
- **Artwork persistente: sí entra en los backups.**
- **Caché temporal o de búsqueda: no.** **Derivados redimensionables: no.**
- Los **mosaicos regenerables tampoco** necesitan backup si pueden reconstruirse a partir del contenido persistente.

### D-80 · Licencia: sigue pendiente (resuelta el 2026-09-12)
- ADR-0013 se mantiene en **`Proposed`**, sin licencia definitiva. La propuesta de AGPL para el servidor más permisiva para el cliente resulta interesante pero **no está aprobada**.
- La licencia se decide **antes de publicar o distribuir**, no ahora.
- Consecuencia: **la implementación puede continuar** con la licencia pendiente, pero **la publicación y la distribución quedan bloqueadas** hasta decidirla.

### D-81 · ADR-0014, Personalization and Mix Generation (resuelta el 2026-09-12)
- Se crea, porque es un hueco arquitectónico real. Debe formalizar como mínimo: Last.fm **como proveedor de señales, no de mixes**; `RecommendationProvider`; ingestión y normalización de señales; `personalization readiness` y warming up; generación de candidatos a partir de artistas similares, tags o géneros, top artists, loved tracks e historial o scrobbles; señales locales complementarias; ranking, diversidad y deduplicación; matching canónico contra YouTube Music con "Needs your pick" cuando corresponda; estrategias de mix; regeneración, caché e invalidación; y "Save as playlist".
- Recordatorio vinculante: **generar un mix no es descargar sus canciones**. Una canción recomendada puede existir con metadatos sí, artwork sí y audio no, y solo se descarga por el flujo normal cuando el usuario lo pida (D-13, D-38).

### D-82 · Modelo común de TrackList, estado por pista y descarga masiva (resuelta el 2026-09-12)

> Decisión transversal derivada de la UI real. Una lista puede **mezclar simultáneamente canciones en estados distintos**, y la cabecera solo muestra un **resumen agregado**. Aplica a playlists, mixes, álbumes, liked songs, listas de pistas de artista, resultados de búsqueda y **cualquier TrackList compatible**.

**Principio central, vinculante:**
`TrackList → BulkDownloadRequest → relaciones de request por pista → DownloadJobs compartidos`.
**Prohibido** crear motores separados por pantalla (`PlaylistDownloadEngine`, `AlbumDownloadEngine`, `MixDownloadEngine`…). Un **único mecanismo reutilizable** sirve para cualquier lista compatible.

**1. Estado individual por pista.** Cada canción conserva su propio estado de disponibilidad. Semánticas obligatorias (nombres ajustables): `NOT_AVAILABLE`/`REMOTE`, `MATCHING`, `NEEDS_PICK`, `QUEUED`, `DOWNLOADING`, `AVAILABLE`, `FAILED`.
- **`FAILED` ≠ `NEEDS_PICK`. No deben mezclarse.**
- `FAILED`: se intentó el proceso y falló (error de proveedor, de red, de yt-dlp, de validación…). Acción: **Try again**.
- `NEEDS_PICK`: Melora no puede determinar con confianza suficiente qué versión es la correcta. Acción: **Choose version**.

**2. `PlaybackState` separado de `DownloadState`.** Estados de reproducción: `IDLE`, `LOADING`, `PLAYING`, `PAUSED`, `ERROR`. Una canción puede ser `AVAILABLE` y `PLAYING` a la vez. **`PLAYING` no se modela como estado de descarga.**

**3. `AVAILABLE` no significa "en la biblioteca del usuario".** Significa **solo** que el audio existe en la pool global y puede reproducirse. **No** implica guardado en la biblioteca privada, liked, álbum guardado ni añadido a playlist. **Disponibilidad global ≠ pertenencia a la biblioteca privada** (D-03).

**4. Modelo común para cualquier TrackList.** Semántica compartida de fila, equivalente a `TrackListItem`: `track`, `artwork`, `availability`, `downloadProgress?`, `playbackState`, `duration`, `availableActions[]`. No obliga a que todas las pantallas tengan la misma UI, **sí** a compartir la misma semántica de estado. Evita lógica duplicada por pantalla.

**5. Resumen agregado.** El backend debe poder producir un `TrackListDownloadSummary` derivado de los estados individuales: `total`, `available`, `downloading`, `queued`, `needs_pick`, `failed`, `cancelled`. La UI puede mostrar solo una parte (por ejemplo "4 On your server · 1 Downloading · 1 Queued").

**6. `Download all` sobre listas.** Disponible en cualquier TrackList compatible. **No crea un job monolítico**: crea un `BulkDownloadRequest` que se traduce en N solicitudes individuales sobre **jobs compartidos**, manteniendo el estado individual de cada pista.

**7. Semántica exacta de `Download all`:**
- `available` → no hacer nada.
- `downloading` → reutilizar o adjuntarse a los jobs existentes.
- `queued` → mantener o reutilizar las solicitudes y jobs.
- `needs_pick` → mantener pendientes de selección.
- **`failed` → NO reintentar automáticamente por defecto.** Permanece visible y exige **Try again**, salvo que se defina explícitamente otra política.
- `not_available` → crear solicitudes nuevas.
- **Todo idempotente:** pulsar `Download all` varias veces **no** debe crear solicitudes, `NeedsYourPick` ni `DownloadJobs` duplicados.

**8. Orden visible y repriorización.** "Tracks download in the order you see them. Drag to reprioritise." El **orden visible define inicialmente el orden relativo de ese bulk** (A→1, B→2, C→3…), y reordenar cambia ese orden relativo. **Orden relativo del bulk ≠ cola global del servidor.** No se asume que una pista tenga una única prioridad absoluta si pertenece a varios bulks.

**9. Bulks solapados.** El mismo usuario puede tener la pista X en la playlist A y en la B con posiciones distintas. Debe existir **un solo `DownloadJob` compartido** y **varias relaciones de request o bulk**. La arquitectura **debe documentar cómo se consolidan esas prioridades relativas sin duplicar el job**. **Prohibida una regla simplista que sobrescriba una prioridad con la otra.** El scheduler puede usar una prioridad efectiva derivada de las solicitudes activas, pero **esa derivación debe estar documentada**.

**10. Lista grande ≠ concurrencia grande.** Hay que distinguir tamaño del bulk, solicitudes en cola, solicitudes activas y jobs concurrentes. Un bulk de 500 con 2 activas y 498 en cola es válido. **Prohibidos los límites artificiales del tipo "máximo 50 canciones por Download all"** justificados solo por concurrencia.

**11. Fairness global.** Un `Download all` de 500 canciones **no puede monopolizar la cola global**: sigue aplicando el fair scheduling de ADR-0005. No vale servir A1…A500 y luego B1.

**12. Progreso individual.** El backend produce, cuando estén disponibles: `progress_percent`, `downloaded_bytes`, `total_bytes`, `speed_bytes_per_second`, `eta_seconds`. **Flutter no los inventa.** SSE transporta los cambios (ADR-0009).

**13. Progreso agregado del bulk.** Además del individual: `total`, `completed`, `available`, `downloading`, `queued`, `needs_pick`, `failed`, `cancelled`. **Una pista en `NEEDS_PICK` o `FAILED` no bloquea el resto.** Estados terminales conceptuales del bulk (nombres decidibles en arquitectura): `completed`, `completed_with_errors`, `waiting_for_choices`, `partially_completed`, `cancelled`.

**14. `Cancel Download All`.** Cancela **las relaciones o requesters del usuario asociadas a ese bulk**. **No destruye automáticamente jobs compartidos**: si otro usuario espera la pista, el job continúa. Y si **ese mismo usuario** sigue necesitando la pista desde **otro bulk activo**, **no se cancela su interés global**: solo se elimina la relación del bulk cancelado.

**15. Acciones derivadas del estado.** `NOT_AVAILABLE` → Download · `DOWNLOADING` → progreso y cancelar la solicitud propia · `QUEUED` → en cola y repriorizar · `FAILED` → Try again · `NEEDS_PICK` → Choose version · `AVAILABLE` → Play, Add to queue, etc. **Se derivan de estado más permisos**, no se codifican por separado en cada pantalla.

**16. Artwork.** Los cuadrados con iniciales del prototipo siguen siendo **placeholder y fallback**. La app real muestra la carátula de la pista, y usa iniciales **solo** si no hay artwork, está cargando o falló la carga. Reafirma D-41.

**17. Revisión cruzada obligatoria** contra ADR-0003, ADR-0005, ADR-0007, ADR-0009 y ADR-0011, marcando cada punto como **Already covered** o **Corrected**.

### D-83 · Proyección por usuario del estado de descarga, defaults del scheduler y contrato del bulk (resuelta el 2026-09-12)

**1. Privacidad de `DOWNLOADING`: se enmascara.** Hay que distinguir **estado global de adquisición ≠ estado de descarga visible para el usuario**. Un usuario normal **no debe poder deducir qué canciones están descargando otros**.
- Si la pista X está `DOWNLOADING` globalmente pero sus únicos solicitantes son otros usuarios, el usuario A ve **`NOT_AVAILABLE`** con acción **Download**. **No** ve "Downloading 63 %", porque eso revelaría actividad ajena.
- Si A pulsa Download: **no se crea un job nuevo**; se **añade A como solicitante del job global existente** y, a partir de ese momento, A **sí** ve el progreso.
- Proyección resultante: estado global `DOWNLOADING` → proyección de A **antes** de pedirla `NOT_AVAILABLE`; **después** de pedirla, `DOWNLOADING`.
- Al terminar el job, **`AVAILABLE` es visible para todos**: que el audio exista en la pool global no revela quién lo descargó.
- **Excepción:** los administradores con permiso de gestión de descargas sí ven el estado global y la atribución (D-45).
- La separación debe quedar **explícita** en ADR-0005, en ADR-0011 y en la proyección de TrackList: **el mismo estado interno se proyecta distinto según el usuario autenticado**.

**2. Defaults del scheduler: aprobados como valores iniciales configurables, no como invariantes.** `per_user_slot_share = 50 %`, `claim_scan_limit = 16`, `lock_timeout = 5 s`.
- Se aprueban también los `classid` actuales de `docs/specifications/advisory-lock-keys.md`, **siempre que** exista una única fuente canónica, no haya colisiones y el orden de adquisición esté documentado.
- Pueden cambiar **antes de estabilizar la persistencia** si las pruebas reales descubren un problema.
- Deben validarse en el **Scheduler Concurrency Gate**, contra **PostgreSQL real**.

**3. Contrato HTTP y de eventos del bulk: dirección arquitectónica aprobada.** Antes de congelar `/api/v1` hay que hacer una **comprobación mecánica de consistencia** entre ADR-0005, ADR-0009 y ADR-0011 sobre: creación idempotente del `BulkDownloadRequest`, estado agregado, estado individual por pista, cancelación por bulk, bulks solapados, "Needs your pick", `failed`, reintento explícito, progreso individual, progreso agregado, SSE y proyección visible por usuario.
- **No se toma ninguna decisión de producto nueva** en esa comprobación, salvo que aparezca una contradicción real.
- Si los tres ADR cuentan la misma historia, el contrato queda **aprobado** y podrá congelarse dentro de `/api/v1`.

**4. Aclaración de límites (confirma D-82 punto 10).** `BulkDownloadRequest size ≠ active request quota ≠ concurrent downloads`. Es **válido**: `Download all` de 500, 2 activas, 498 diferidas o en cola. **El bulk completo se acepta.** La cuota de solicitudes activas controla **cuántas entran a la vez al pipeline activo**, no cuántas canciones puede contener la colección pedida. **No debe existir un límite accidental** del tipo "máximo 50 canciones en Download all" derivado de la cuota.

**5. Aclaración de `AVAILABLE` (confirma D-82 punto 3).** `AVAILABLE` significa **audio presente en la pool global**, y **no** pertenencia a la biblioteca privada. Una canción puede estar **globalmente disponible y no guardada** en la biblioteca del usuario. **Disponibilidad del audio y pertenencia a Library son ejes independientes.**

### D-84 · Directivas de la revisión final de consistencia (resuelta el 2026-09-15)

> Directivas del owner para cerrar el Architecture Gate. Son vinculantes y se aplican como correcciones de documentación; ninguna introduce una decisión de producto nueva salvo el nombre de campo del punto 1.

1. **`server_features` ≠ capabilities de usuario.** El handshake público anuncia **`server_features[]`**: lo que la instancia soporta. El término **`capabilities`** queda reservado a los **permisos del usuario autenticado** (D-77). **Sustituye el nombre de campo `capabilities[]` del handshake de D-73**; el resto de D-73 no cambia. Debe cerrarse **antes de congelar `/api/v1`**, porque después sería incompatible.
2. **Clasificación de datos de primer nivel:** `ExternalProviderData` (lo recibido de un proveedor externo) · `DerivedMeloraData` (lo calculado por Melora) · `UserPrivateState` (lo privado de cada usuario). Gobierna qué se cachea, qué caduca, qué entra en backups (D-79), qué consume presupuesto (D-64), qué se borra al eliminar un usuario (D-24) y al desvincular una cuenta (D-66). **Generaliza** lo que ADR-0012 hacía solo para Last.fm.
3. **`CandidateMatch` ≠ `ConfirmedCanonicalMapping`.** Un candidato con su score y su banda no es un mapeo confirmado. La transición es explícita: automática en banda Alta, manual vía "Needs your pick" y corregible por un administrador (D-33).
4. **Fan-out de personalización limitado antes de resolver contra YouTube Music**, con **tope global por instancia** además del tope por usuario y por ejecución.
5. **Remux y `content_sha256`:** el hash se calcula sobre el fichero publicado, **no es identidad de pista**, y la deduplicación funcional es `track_id + variant_key`. ADR-0001, ADR-0004 y ADR-0008 deben contar la misma historia.
6. **Outbox de scrobbles con política de retención propia**, independiente de la retención de atribución de descargas de D-58.
7. **Invalidación de mosaicos** cubierta en los cinco casos auditados (ADR-0007 §6.1).
8. **Pipeline único e idempotente `EnsureAvailability`**, que unifica resolución de identidad, `ensurePlayable`, solicitud de descarga y "Needs your pick" bajo un solo punto de entrada.
9. **Borrado de usuario:** los jobs compartidos continúan para los demás; se borran las solicitudes, los lotes, el estado de scheduler y los outboxes de ese usuario, **sin referencias colgantes ni jobs huérfanos**.
10. **Registro global obligatorio de advisory locks** en `docs/specifications/advisory-lock-keys.md`, única fuente canónica del espacio de claves.
11. **Scheduler Concurrency Gate con PostgreSQL real:** nombre formal del §15 de ADR-0005. Bloquea dar por buena la equidad del planificador, **no** el resto del servidor.
12. **Códecs:** no se asume compatibilidad hasta pruebas reales (confirma D-70).
13. **Last.fm:** 40 MB de aviso y 50 MB de objetivo interno (confirma D-64).

### D-85 · `InstanceState` y seudonimización de la auditoría (resuelta el 2026-09-15)

**1. Cuarta categoría de datos: `InstanceState`.** La clasificación de D-84 queda así:
- **`ExternalProviderData`:** datos recibidos de Last.fm y de otros proveedores externos.
- **`DerivedMeloraData`:** rankings, readiness, scores, mixes y demás resultados derivados.
- **`UserPrivateState`:** likes, historial, playlists, álbumes guardados, artistas seguidos y preferencias.
- **`InstanceState`:** configuración del servidor, invitaciones, credenciales y secretos de instancia, configuración de proveedores, administración y auditoría.
- Los **datos administrativos de toda la instancia no van en `UserPrivateState`**. Resuelve el hueco F9 detectado en ADR-0004.

**2. Auditoría al eliminar un usuario: se seudonimiza, no se borra.**
- Ejemplo conceptual. Antes: `actor_user_id = user_123`, `actor_display_name = Joel`. Después de borrar la cuenta: `actor_user_id = null`, `actor_pseudonym = deleted-user:<stable-random-id>`.
- **No** se conservan email, username, identidad de Last.fm ni otros datos personales innecesarios.
- **Sí** se conserva el hecho de que **una cuenta que existía realizó una acción administrativa determinada**.
- Especialmente importante para acciones sensibles: crear o borrar usuarios, cambiar permisos, modificar configuración, administrar descargas, cambiar secretos o proveedores, y cualquier acción de Owner o Admin.
- **Un administrador no puede borrar su cuenta para eliminar el rastro de sus acciones anteriores.**
- La auditoría tiene **su propia política de retención**, que **no depende** de `UserPrivateState`.

### D-86 · Tombstones de borrado y restauración de backups (resuelta el 2026-09-15)

**Problema a evitar:** día 1, el backup contiene al usuario A; día 5, A se elimina; día 10, se restaura el backup del día 1. **Resultado incorrecto: A vuelve a existir.**

**1. Mecanismo de `deletion tombstones`** que impide que una restauración resucite identidades eliminadas después del backup. Contenido conceptual de `DeletedIdentityTombstone`: identificador estable de la identidad, `deleted_at`, generación o versión de borrado, y el **mínimo metadato necesario**.

**2. Secuencia tras restaurar:** restaurar el backup → aplicar los tombstones posteriores → purgar o desactivar las identidades resucitadas → revocar sesiones y tokens → limpiar su estado privado → **solo entonces servir tráfico**.

**3. API y worker no empiezan a servir tráfico antes de completar la reconciliación.**

**4. Sin magia imposible.** Los tombstones solo protegen contra restauraciones antiguas **si sobreviven con independencia del backup que se está restaurando**. La arquitectura debe definir **dónde vive** el registro necesario para reaplicarlos. **No se puede asumir** que un tombstone guardado solo dentro del backup antiguo conoce borrados posteriores a su creación. Hay que evaluar y documentar una estrategia segura, por ejemplo backup más un diario de tombstones, o equivalente.

**5. Restauración histórica deliberada.** Restaurar una snapshot histórica completa **ignorando** los tombstones solo puede ser una **acción administrativa explícita, peligrosa y separada**, nunca el comportamiento normal. **El restore normal favorece no resucitar cuentas eliminadas.**

### D-87 · `server_features[]` ≠ `permissions[]` (resuelta el 2026-09-15)

- La lista `features[]` de `/me/bootstrap` **se fusiona** con `server_features[]`. Existe **una única fuente semántica**, `server_features[]`, que describe **qué funciones o protocolos soporta esta instancia o API**.
- **`permissions[]`** describe **qué puede hacer el usuario autenticado**. Sus entradas son los identificadores estables y semánticos de D-77 (`downloads.request`, `users.manage`…).
- **`server_features[]` ≠ `permissions[]`.**
- `/me/bootstrap` puede reutilizar o incluir `server_features[]` para evitar otra llamada, pero **no puede crear una segunda taxonomía `features[]` paralela**.
- **Precisa D-84.1:** el campo de la API para los permisos del usuario se llama `permissions[]`.
- Antes de congelar `/api/v1`, barrido final de nomenclatura en: handshake, `/me/bootstrap`, ADR-0006, ADR-0009, ADR-0011 y documentación de la API.

### D-88 · Security Reconciliation Journal (resuelta el 2026-09-15)

> Opción C aprobada: un journal **acotado a cambios críticos de seguridad** posteriores al backup, que se reaplica tras cualquier restauración normal. Amplía D-86, que solo cubría borrados de identidad.

- **Cubre como mínimo:** eliminación de usuario, desactivación y reactivación, cambios de rol, transferencia de Owner, cambios de contraseña o credencial, y desvinculación de cuentas externas.
- **Nunca contiene** contraseñas, hashes de contraseña, session keys ni secretos externos.
- **Cambio de contraseña:** el journal registra solo `credential_changed(user_id, security_sequence)`. Si se restaura un backup anterior a ese cambio, **la contraseña antigua restaurada no vuelve a ser utilizable**: la cuenta queda en un estado equivalente a **`CREDENTIAL_RESET_REQUIRED`** y el **login por contraseña permanece bloqueado** hasta completar un reset seguro. No basta con avisar, porque el backup contiene precisamente el hash de la contraseña antigua.
- **Recuperación de acceso:** Melora v1 puede no tener email ni recuperación externa. La arquitectura define un flujo **autorizado por Owner o Admin**, sin inventar recuperación insegura.
- **Prevalece el estado de seguridad más reciente.** Si en el backup el usuario A era Admin y después pasó a Listener, la restauración **no** puede devolverlo a Admin. Igual para cuentas desactivadas y transferencias de Owner.
- **Invariante: exactamente un Owner** durante toda la reconciliación. API y workers no abren tráfico normal mientras no se cumpla.
- **Cuentas externas desvinculadas después del backup:** una restauración antigua no puede volver a hacer válida la credencial o `session key` anterior; la reconciliación la elimina de nuevo. **Fail safe:** el usuario vuelve a enlazar Last.fm, en lugar de intentar reconstruir secretos que no existen en el backup restaurado.
- **Orden monotónico inequívoco** (`security_sequence` o equivalente). La reaplicación es **determinista, idempotente y reproducible**: ejecutarla dos veces da el mismo resultado que una. Especialmente para borrado, desactivación, cambio de rol, transferencia de Owner, desvinculación y seudonimización.

### D-89 · Revocación de todas las sesiones tras restaurar (resuelta el 2026-09-15)

- Secuencia: **restaurar → revocar TODAS las sesiones → reconciliación de seguridad → solo entonces tráfico normal**.
- Incluye sesiones de acceso, familias de refresh tokens y sesiones de "Remember this device".
- **Ninguna sesión emitida antes de la restauración sobrevive.**

### D-90 · Hash chain y checkpoint de confianza (resuelta el 2026-09-15)

- El journal se **encadena criptográficamente**: `sequence`, `previous_hash`, `entry_hash`.
- **Precisión obligatoria:** una hash chain **por sí sola no detecta el truncamiento del final**. Quien borre las últimas N entradas deja una cadena perfectamente válida.
- Para detectarlo hace falta un **checkpoint de confianza externo** con `last_sequence`, `last_hash` y un MAC o firma, que **sobreviva con independencia** del backup restaurado.
- Si el final del journal no coincide con el checkpoint, **la restauración falla cerrada**.
- La arquitectura **no puede afirmar** que una simple cadena de hashes detecta por sí sola la eliminación de las últimas entradas.

### D-91 · Keyring: formulación correcta (resuelta el 2026-09-15)

- **Aprobado:** los backups contienen secretos cifrados; el keyring **no se incluye** en los backups gestionados por Melora; la restauración **no reemplaza** el keyring; keyring ausente ⇒ **fallo cerrado**.
- **No se escribe** "keyring fuera de todos los volúmenes" como requisito literal. En una instalación Docker o self-hosted el keyring debe sobrevivir a reinicios, a la recreación del contenedor y a actualizaciones del servidor.
- **Formulación correcta:** almacenamiento **persistente + gestionado por el operador + excluido de los backups y restauraciones de Melora**. Ejemplos conceptuales: un montaje dedicado de secretos, el almacenamiento de secretos del host o una ruta persistente dedicada.
- El operador debe **conservar una copia segura separada**. Si se pierde: no se pueden descifrar los secretos de instancia, no se puede validar ni reaplicar el estado protegido de reconciliación, y cualquier restauración que lo necesite **falla cerrada**.

### D-92 · Retención de invitaciones (resuelta el 2026-09-15)

- **Invitaciones terminales** (usadas, caducadas, revocadas): retención de **30 días**.
- Al eliminar un usuario se **eliminan las invitaciones asociadas** a él.
- La información administrativa necesaria permanece en la **auditoría seudonimizada**. Las filas de invitación **no son** el registro de auditoría.

### D-93 · Restauración normal frente a restauración histórica peligrosa (resuelta el 2026-09-15)

- Son operaciones **separadas**. La restauración normal **siempre** aplica el Security Reconciliation Journal.
- La restauración histórica que ignora a propósito el estado posterior exige: **acción explícita del operador, modo mantenimiento, advertencia prominente e imposibilidad de invocarla por accidente**.
- **Tras una restauración histórica no se abre tráfico con cuentas antiguas o reactivadas.** Las identidades potencialmente afectadas quedan **deshabilitadas o pendientes de revisión** hasta que el operador confirme explícitamente su reactivación.
- **Nunca debe ocurrir** que una restauración histórica devuelva acceso automáticamente a un antiguo Admin u Owner.

### D-94 · Propiedad y fases de la reconciliación tras restaurar (resuelta el 2026-09-15)

- ADR-0003 debe asignar **explícitamente** el módulo responsable de **Restore Reconciliation**. **No depende del worker normal**: tiene que poder ejecutarse durante el arranque o el mantenimiento.
- Fases: base de datos restaurada → validación de migraciones y esquema → **validación del Security Reconciliation Journal** → reconciliación → **seudonimización y purgas** → **validación de invariantes** → arranque normal de API y worker.
- **Si cualquier fase falla: fallo cerrado.**
- La reconciliación **vuelve a aplicar de forma idempotente la seudonimización de la auditoría** antes de servir tráfico, porque una restauración puede traer de vuelta filas antiguas de auditoría con la identidad original.

### D-95 · Architecture Gate cerrado (resuelta el 2026-09-16)

**Barrido final sin bloqueos estructurales nuevos.** Resultados verificados en disco:

1. **Sin contradicciones conocidas.** Se unificó la última: el diario de seguridad se llamaba `deletion-journal` en ADR-0004 y ADR-0010 y `security-journal` en la sección nueva. Ahora es **`/data/instance/security-journal/`** en todas partes.
2. **Decisiones completas:** D-01 a D-94, sin huecos ni duplicados.
3. **Advisory locks sin colisiones:** 5 claves distintas, registro citado por 5 ADR. La reconciliación no necesita clave nueva: usa una fila con lease.
4. **`server_features[]` y `permissions[]` separados** en todos los ADR y en la documentación; las menciones a `capabilities[]` que quedan son historial de revisiones.
5. **Borrado de usuario y restauración coherentes** a través del Security Reconciliation Journal, con fases de arranque y fallo cerrado.
6. **Seudonimización de auditoría definida**, idempotente y reaplicable desde el tombstone.
7. **Los 14 puntos del Final Consistency Check siguen válidos.**

**Estados de los ADR:** ADR-0001 a ADR-0012 y ADR-0014 pasan a **`Accepted`**. **ADR-0013 permanece en `Proposed`**, porque la licencia sigue deliberadamente pendiente (D-61, D-80) y solo bloquea la publicación y la distribución, no el desarrollo.

**Pendiente de confirmación del owner, sin bloquear el gate:**
- El **procedimiento de emergencia (*break-glass*) del Owner** de ADR-0006.
- Si al **desactivar** un usuario se cancelan además sus solicitudes de descarga, o basta con excluirlas del planificador (ADR-0005).
- Los **valores de arranque propuestos**: retención de auditoría (730 días con mínimo de 180), outbox de scrobbles (14 días y 10 intentos), `per_user_slot_share` (50 %), `claim_scan_limit` (16), `lock_timeout` (5 s) y los `classid` del registro de locks.

**La implementación sigue bloqueada** hasta que el owner apruebe el Implementation Plan.

## 0.1 Revisión de coherencia (2026-09-12)

Repaso de D-01 a D-48 al cerrar el gate. **No se ha encontrado ninguna contradicción dura.** Sí hay cuatro tensiones de redacción o de alcance que la arquitectura debe resolver explícitamente, y varios residuos abiertos.

### Tensiones a resolver en arquitectura
1. **D-36 frente a D-39 — "formato y calidad almacenados".** D-36 los lista como configuración del servidor y D-39 dice que se guarda el original sin convertir. Se resuelven juntos si ese ajuste significa **qué stream de origen se pide** (selección de calidad al descargar), **no** una transcodificación posterior al guardar. Hay que redactarlo así en el ADR.
2. **D-33 frente a D-44 — alcance de "Needs your pick".** D-33 lo definió dentro de un trabajo de descarga; D-44 lo usa para resolver identidades de loved tracks **sin descargar audio**. El pipeline debe separar **resolver identidad** de **descargar**, y "Needs your pick" debe poder existir sin ningún job de descarga asociado.
3. **D-09 y D-13 frente a D-31 — descargas automáticas.** La norma general es no descargar por sorpresa, pero la importación descarga lo que falta con la casilla marcada por defecto. No es contradictorio, porque es un consentimiento visible en la pantalla de importación, pero el ADR debe dejar escrito que **esa casilla es la única vía de descarga masiva automática** en v1.
4. **D-41 frente a D-25 — artwork autenticado.** Todo endpoint que no sea el handshake exige sesión, así que las URLs de artwork también. Hay que decidir cómo lo consume el cliente (cabecera de autenticación o URL firmada de corta duración) sin dejar las imágenes accesibles sin sesión, porque revelarían el catálogo.

### Puntos que exigen cuidado de seguridad
- **Callback de Last.fm (D-42).** Es uno de los pocos endpoints públicos que permite D-25. Debe atarse al usuario que inició el flujo mediante un parámetro de estado firmado y de un solo uso; nunca debe aceptar una vinculación arbitraria.
- **Proveedor de importación de Spotify (D-40).** Superficie no documentada y con riesgo respecto a los términos de servicio; aislado en un módulo y con fallo visible, nunca silencioso.

### Residuos abiertos que han dejado las decisiones
- **D-14:** qué muestra Home a un usuario sin Last.fm, además del aviso de vinculación.
- **D-13:** de dónde salen los géneros de los tiles de Browse.
- **D-02 y D-16:** cómo se llaman y cómo se relacionan `AudioSource`, `DownloadProvider`, `MetadataProvider` y `PlaylistImportProvider`.
- **D-06:** cómo se entrega el token de invitación, la recuperación de contraseña (UI-Q37) y si existe un ajuste para abrir el registro público.
- **D-31:** qué ocurre al resincronizar una playlist importada que el usuario ha reordenado o editado (choca con el reordenado manual de D-10).
- **D-33:** valor del umbral de confianza; se fija en arquitectura y pruebas.
- **D-41:** TTL, límites de almacenamiento, limpieza y promoción de caché temporal a persistente.
- **D-45:** cuánto tiempo se conserva la atribución de descargas.
- **DT-Q7:** identidad canónica de pista. Sigue siendo no bloqueante como pregunta, pero **D-31, D-34, D-44 y D-45 dependen de ella**, así que es la primera decisión de arquitectura.

---

## 1. Product behavior

- **UI-Q1** [✅ resuelta · D-07] ¿Para qué plataformas es el cliente en v1: Android, iOS, macOS, Windows, Linux? La lista de sesiones muestra "This phone · Android", "MacBook Pro" y "Living room TV" (M:L1223-1225). ¿Hay un cliente de TV previsto o esa fila es solo decorativa?
- **UI-Q2** [✅ resuelta · D-03] "Your library" lleva la etiqueta "Only yours" (M:L400, D:L549), pero "Albums 186" coincide con el total del servidor (M:L1461 frente a L1465). ¿La biblioteca es lo que el usuario ha guardado o reproducido (privado) o el catálogo completo del servidor? Esto define el modelo de datos de biblioteca frente a catálogo.
- **UI-Q3** [✅ resuelta · D-08] En las páginas de álbum y artista, la meta dice "10 songs", pero la lista muestra 3 o 4 pistas, entre ellas una no disponible (M:L1166, D:L1071). ¿Deben mostrar la discografía completa de una fuente externa, con "Download" en las que falten, o solo lo que ya hay en el servidor? (CAP-054, CAP-055)
- **UI-Q4** [✅ resuelta · D-09] Tocar una pista que no está disponible: en el móvil sale un toast con el estado (M:L1115) y en el desktop empieza la descarga (D:L1011). ¿Cuál es el comportamiento correcto? ¿Se puede lanzar una adquisición sin pulsar "Download" explícitamente? (CAP-043)
- **UI-Q5** [✅ resuelta · D-10] ¿Qué gestión de playlists entra en v1? En el desktop, "+" crea una playlist sin pedir nombre (D:L1155). El móvil no tiene forma de crear, y su sheet "Add to playlist" no ofrece "Nueva playlist" (M:L1354-1362). No hay diseño para renombrar, borrar, quitar pistas, reordenar ni poner portada (CAP-069…071).
- **UI-Q6** [✅ resuelta · D-11] Ningún prototipo tiene acciones por pista más allá de like, descargar o reintentar y cancelar. No hay menú contextual, "Add to queue", "Play next", "Go to album" ni "Add to playlist" en el desktop (CAP-091, CAP-119). ¿Qué acciones hay en v1 y dónde van: pulsación larga o "⋯" en móvil, clic derecho en desktop?
- **UI-Q7** [✅ resuelta · D-12] ¿Existe "seguir artista" en v1? La única pista es la notificación "New release from artists you follow" (M:L944); no hay ningún control para seguir (CAP-118). Si existe, ¿dónde va y alimenta los mixes y las recomendaciones?
- **UI-Q8** [✅ resuelta · D-13] Los mixes ("Daily mix 1", "Melora radio", "Deep Cuts", "Just Landed") y los tiles de Browse (Rock, Metal…) abren la pantalla genérica de playlist (M:L1393-1394, L1450; D:L1158-1163). ¿Un mix es una playlist generada, de solo lectura, con regeneración periódica? ¿Cada cuánto? ¿Los tiles son géneros, que exigen metadatos de género, u otra cosa?
- **UI-Q9** [✅ resuelta · D-14, D-15] "Because you played AC/DC" aparece tras la primera reproducción o tras conectar Last.fm (M:L1116, L1505). Sin Last.fm, ¿se generan recomendaciones solo con el historial local? ¿Qué debe ver en Home un usuario sin historial?
- **UI-Q10** [✅ resuelta · D-16] En administración aparecen "Music folder /srv/music", escaneo automático y "Watch for file changes" (M:L1309-1311). ¿Entra en v1 importar música que ya esté en el disco del servidor, además de lo que se descargue? Esto afecta a la identidad canónica de las pistas y a la deduplicación.
- **UI-Q11** [no bloqueante] ¿Repeat debe tener tres estados (off/all/one)? Hoy es de dos (CAP-079). Y "Melora will keep playing from Rock Classics" (M:L921): cuando se acaba el contexto, ¿se para o sigue con autoplay o radio?
- **UI-Q12** [no bloqueante] ¿Entran en v1 el ecualizador, la reproducción sin pausas, un tema claro y la densidad de portadas (CAP-096, CAP-101)? Por defecto propongo: solo tema oscuro, y el ecualizador fuera de v1.

## 2. Mobile UX

- **UI-Q13** [✅ resuelta · D-17] La navegación de "atrás" siempre lleva a Home (M:L1455; D:L1126). ¿Implementamos una pila de navegación real (valor por defecto propuesto), con el "Adelante" del desktop funcionando?
- **UI-Q14** [✅ resuelta · D-18] En el móvil, las filas "Your playlists", "Albums" y "Artists" de la biblioteca abren directamente una playlist, un álbum o un artista (M:L1460-1462). ¿Hacen falta pantallas índice (lista de playlists, de álbumes, de artistas) con ordenación? ¿Cuál es su diseño?
- **UI-Q15** [no bloqueante] ¿Queremos gestos que el prototipo no define: deslizar hacia abajo para cerrar el reproductor, deslizar el mini-player para saltar de pista, pulsación larga para el menú?
- **UI-Q16** [✅ resuelta · D-05] La administración del servidor solo existe en el móvil, dentro del perfil y según el rol (M:L485-507, L1466). ¿Tiene que haber administración en los clientes? Opciones: solo móvil, móvil y desktop, o una web aparte del servidor (ver UI-Q65).
- **UI-Q17** [no bloqueante] Los iconos son glifos Unicode y formas CSS (no hay ningún set de iconos). ¿Hay un set preferido (Material Symbols, Phosphor, Lucide, propio) o se decide en la fase de design system?

## 3. Desktop UX

- **UI-Q18** [✅ resuelta · D-19] El desktop no tiene splash, conexión al servidor ni login (CAP-010), y "Change server" es solo un toast (D:L1188). ¿Usamos el mismo flujo del móvil adaptado a ventana? ¿Qué sustituye al QR en desktop?
- **UI-Q19** [✅ resuelta · D-20] El desktop no tiene Profile, Account & security (sesiones, contraseña, 2FA), Privacy, Notifications, Help ni pantalla de Last.fm. Last.fm es solo una fila en Settings (D:L1188). ¿Esas funciones van en un Settings ampliado del desktop, en pantallas equivalentes a las del móvil, o se quedan solo en el móvil?
- **UI-Q20** [✅ resuelta · D-21] La entrada "Playlist" del sidebar abre siempre la misma playlist (D:L1143), y la biblioteca no tiene pestaña Playlists. ¿Se sustituye por un índice de playlists, se quita (porque ya está la lista del sidebar) o se añade una pestaña Playlists?
- **UI-Q21** [✅ resuelta · D-22] ¿Con qué criterio se elige el shell: por plataforma o por ancho de ventana? ¿Qué shell usa una tablet? ¿Cuál es el ancho mínimo de la ventana desktop y qué se oculta por debajo, el panel derecho o el sidebar? El prototipo solo escala un stage de 1440 px (D:L931-937).
- **UI-Q22** [no bloqueante] ¿La barra de título es personalizada, con semáforos de macOS y ‹ › dentro de la app (D:L31-38), o se usa la ventana nativa de cada sistema? ¿Cómo se traducen los atajos "Space · ⌘K · ⌘⇧D" (D:L1187) a Windows y Linux, y cuál es la lista completa?
- **UI-Q23** [no bloqueante] ¿La ventana de mini-player "always-on-top" (D:L1187) entra en v1? En Flutter implica varias ventanas y no tiene diseño.
- **UI-Q24** [no bloqueante] Los chips EN/ES de la barra de título (D:L50-52), ¿son parte del producto o solo del prototipo? El móvil solo cambia de idioma desde Appearance y Settings.
- **UI-Q25** [no bloqueante] El panel derecho, ¿empieza abierto? ¿Cómo se vuelve a abrir en "Now playing"? Hoy el botón ≡ solo lo abre en Queue (D:L1194). ¿Se recuerda el estado entre sesiones?

## 4. Backend/API

- **UI-Q26** [✅ resuelta · D-23] Antes de iniciar sesión, la pantalla de conexión muestra "Server found · 12,480 tracks · version 1.6" y valida "version 1.4 or newer" (M:L917-919). ¿Qué puede exponer el servidor sin autenticación? Propuesta: solo nombre y versión, sin el tamaño de la biblioteca.
- **UI-Q27** [no bloqueante] El progreso de las descargas (%, MB/s, ETA) y los avisos de finalización aparecen en tiempo real (CAP-051, CAP-052). ¿Es un requisito verlos en vivo en todos los dispositivos, o basta con refrescar periódicamente? La tecnología se decidirá en un ADR.
- **UI-Q28** [no bloqueante] Las notificaciones ("Download finished", "New release…", "Server problems", M:L1239-1246; "Download notifications", D:L1187), ¿son push del sistema (en Android/iOS requieren FCM/APNs) o solo avisos locales y dentro de la app en v1?
- **UI-Q29** [no bloqueante] ¿Qué política de compatibilidad entre versiones de cliente y servidor queremos? ("expects … version 1.4 or newer", M:L917)
- **DT-Q11** [✅ cerrada en `docs/decisions/0003-meloraserver-architecture.md`] ¿El pipeline de adquisición será un worker separado (proceso o contenedor con yt-dlp, ffmpeg y deno) unido a MeloraServer por una cola persistente, o irá en el mismo proceso del API? Si el backend no es Python, el worker separado es casi obligatorio (yt-dlp y ytmusicapi son Python). Lo decidirá un ADR tras el gate.

## 5. Authentication

- **UI-Q30** [✅ resuelta · D-06] ¿Cómo se crean las cuentas? No hay registro ni recuperación de contraseña (CAP-121). Administración tiene "Invite a user" con roles y emails (M:L1269-1278). ¿El alta es solo por invitación? ¿Cómo llega la invitación: enlace, código o email (este último exige SMTP)? ¿Cómo se crea el primer Owner?
- **UI-Q31** [✅ resuelta · D-05 y D-24] ¿Qué puede hacer cada rol (Owner, Admin, Listener)? ¿Un Admin puede gestionar a otros Admins? ¿Se puede transferir el rol de Owner? `product.md` deja abiertos los roles distintos del usuario normal.
- **UI-Q32** [✅ resuelta · D-25] El estado "Authentication required — This server asks every device to sign in" (M:L918) da a entender que podría haber servidores sin autenticación. ¿Confirmamos que en Melora siempre hay autenticación, y que ese estado solo significa "servidor alcanzable, falta iniciar sesión"?
- **UI-Q33** [✅ resuelta · D-26] ¿Qué significa "Remember this device" (M:L117-120)? Desmarcado, ¿la sesión dura solo lo que dure la app abierta (sin guardar el refresh token)? Marcado, ¿cuánto dura la sesión?
- **UI-Q34** [✅ resuelta · D-27] ¿Qué contiene el QR ("Point the camera at the QR in your Melora dashboard", M:L1383)? ¿Solo la URL del servidor, o también un token de emparejamiento de un solo uso para entrar sin contraseña? ¿Dónde se genera ese QR?
- **UI-Q35** [✅ resuelta · D-28] Las sesiones activas muestran dispositivo, ciudad ("Madrid") y última actividad, además de "Sign out everywhere" (M:L1222-1228). ¿Hay que guardar la IP o la ubicación? ¿Se puede cerrar una sesión concreta?
- **DT-Q6** [✅ resuelta · D-29] (también privacy) Las cookies o PO tokens de YouTube y cualquier credencial de Spotify, ¿serán credenciales de la instancia (las configura el admin y se guardan cifradas en el servidor) o cada usuario puede aportar las suyas? La segunda opción añade secretos por usuario al modelo de amenazas. Downtify las lee de variables de entorno en texto plano (`downtify-map.md:138`).
- **UI-Q36** [no bloqueante] ¿Entra la verificación en dos pasos en v1 ("Two-factor authentication · Off", M:L1221)? ¿Con qué método (TOTP)? Por defecto propongo dejarla fuera de v1 y mostrar la fila deshabilitada.
- **UI-Q37** [no bloqueante] El cambio de contraseña está en la UI (M:L1221). ¿Cómo se recupera una contraseña olvidada: la reinicia un admin, o por email?

## 6. Spotify/Downtify

> **Qué establece la auditoría de Downtify** (evidencia en `downtify-map.md` y `downtify-reuse-matrix.md`):
> - Licencia GPL-3.0. Copiar código obliga a licenciar como GPL la parte de Melora que lo incluya.
> - Importa playlists de Spotify **sin credenciales**: scraping del embed, token anónimo y API GraphQL privada con un hash fijo en el código.
> - **No busca en Spotify.** Toda la búsqueda es contra YouTube Music (ytmusicapi, sin auth).
> - La única fuente de audio es YouTube Music vía yt-dlp. Por defecto transcodifica a mp3 320.
> - El matching es heurístico, sin umbral de duración ni % de confianza. Si no hay match, la pista falla.
> - Es monousuario: sin auth, cola en memoria y deduplicación por nombre de archivo (desactivada por defecto).

- **DT-Q1** [✅ resuelta · D-01] ¿Qué licencia tendrá MeloraServer? (a) Permisiva o propietaria: Downtify queda solo como referencia, con reimplementación limpia, sin copiar código y sin mutagen (GPL-2.0+). (b) GPL-3.0: se puede copiar y adaptar código de Downtify y usar mutagen, pero todo MeloraServer queda bajo GPL. yt-dlp (Unlicense) y ytmusicapi (MIT) valen en ambos casos.
- **DT-Q2** [✅ resuelta · D-40] Para importar playlists de Spotify por URL, ¿se acepta el mecanismo sin credenciales de Downtify (riesgo de ToS y roturas frecuentes)? ¿Se exige la Web API oficial con credenciales del admin (según la auditoría, restringe el acceso a algunas playlists editoriales y algorítmicas)? ¿O ambos, con el oficial como principal?

- **UI-Q38** [✅ resuelta · D-30] Importar una playlist de Spotify por URL es un requisito confirmado, pero **ningún prototipo tiene un punto de entrada** (CAP-117). ¿Dónde va: pegar la URL en la búsqueda, un botón "Import" en la biblioteca o las playlists, el "+" del sidebar, o una pantalla propia? ¿Qué pasos ve el usuario (vista previa, progreso, resumen de coincidencias)?
- **UI-Q39** [✅ resuelta · D-31] Una playlist importada, ¿es una copia única o se vuelve a sincronizar con Spotify? Las pistas que falten, ¿se encolan automáticamente (el detalle muestra "4 on server · 1 downloading · 1 queued", M:L1183) o esperan a "Download all"? **Cruce Downtify:** tiene un monitor que resincroniza playlists de forma incremental y periódica (`monitor.py:check_playlist`, `monitor_loop`), pero es monousuario. Se puede adaptar como concepto. Relacionada con DT-Q9.
- **UI-Q40** [✅ resuelta · D-32] ¿Con qué proveedor se busca en "Not on your server yet" (M:L924)? ¿De dónde salen los metadatos de artista y álbum ("1.4M monthly listeners", similares, años; CAP-055)? **Fusionada con DT-Q3.** **Cruce Downtify:** Downtify no busca en Spotify. La búsqueda de lo que no está en el servidor y los datos de artista (top songs, similares) salen de YouTube Music vía ytmusicapi (`providers.py:search_*`, `artist_*_from_channel_id`). Decisión: ¿basta con YouTube Music más el catálogo local, o hay que consultar el catálogo de Spotify (implementación nueva, con credenciales oficiales)?
- **UI-Q41** [✅ resuelta · D-33] Selector de versiones con % de confianza (98 % Official Audio, 74 % Live, 81 % Remastered; M:L1349-1351). ¿Cuándo debe aparecer: siempre, o solo cuando la confianza baja de un umbral? El estado "Needs your pick" (AWAITING, M:L913) sugiere una espera asíncrona en lugar de un diálogo que bloquea. **Fusionada con DT-Q8.** **Cruce Downtify:** no calcula ningún % de confianza. Elige el candidato con la puntuación más baja (Δduración y álbum), sin umbral, y si no hay match la pista falla (`providers.py:_pick_best`; `downloader.py:438-441`). El % habría que definirlo desde cero. Decisión: cuando no hay match fiable, ¿la pista falla, queda "pendiente" visible, o el usuario elige entre candidatos de YouTube Music (lo que dibuja la UI)?
- **UI-Q42** [✅ resuelta para v1 · D-02] "Download sources" enseña varios proveedores configurables ("Primary provider", "Secondary provider", "Archive mirror", "Add source"; M:L1329-1340). ¿Queremos varias fuentes intercambiables en v1, o una sola cadena de adquisición inspirada en Downtify? **Cruce Downtify:** tiene una sola cadena (YouTube Music + yt-dlp). Sus únicas fuentes adicionales son de metadatos: iTunes (género) y lrclib (letras). No existe "archive mirror" ni fuentes intercambiables.
- **DT-Q9** [no bloqueante] ¿Entran en alcance las capacidades extra de Downtify: monitor de playlists y artistas con sync periódico (ver UI-Q39), import CSV (Soundiiz/Exportify), export M3U, letras (lrclib) y género (iTunes)? ¿Cuáles, y en qué fase?

## 7. Last.fm

- **UI-Q43** [✅ resuelta · D-42] En la UI, conectar Last.fm es un toggle instantáneo (M:L1505; D:L1188), sin ningún paso de autorización. El flujo real hay que verificarlo contra el protocolo oficial de Last.fm (**no se asume OAuth 2.0**) y probablemente implica abrir el navegador y volver a la app. ¿Aceptáis una pantalla intermedia con "Abrir Last.fm → autorizar → volver"? ¿La vinculación la inicia el cliente, el servidor o ambos? En el desktop, ¿dónde vive?
- **UI-Q44** [✅ resuelta · D-43] ¿Quién hace el scrobbling, el servidor (a partir de los eventos de reproducción) o cada cliente? ¿Qué pasa con lo escuchado sin conexión? ¿Se envía "now playing"? ("Automatic scrobbling", "Melora sends every play to your profile", M:L1495-1497)
- **UI-Q45** [✅ resuelta · D-44] "Your loved tracks in sync" (M:L1499): ¿en un solo sentido (un like en Melora marca "love" en Last.fm) o en ambos (los "loved" de Last.fm entran en Liked songs, incluso pistas que no están en el servidor)?
- **UI-Q46** [no bloqueante] "Recently scrobbled" (M:L673-680), ¿sale de la API de Last.fm o del historial local?
- **UI-Q47** [no bloqueante · resuelta en parte por D-15] Al pulsar "Disconnect", ¿se borran también los datos derivados de Last.fm (recomendaciones, loved importados) o solo la sesión?

## 8. Downloads/media

- **DT-Q4** [✅ resuelta · D-02] (legal) ¿Aceptas que Melora descargue audio de YouTube con yt-dlp para varios usuarios en una instancia self-hosted, asumiendo el riesgo de ToS y copyright? ¿Limitamos la descarga a admins o la hacemos opt-in por instancia? (Relacionada con UI-Q50.)

- **UI-Q48** [✅ resuelta · D-04] Hay una contradicción sobre las copias sin conexión. Por un lado: "Saved to your server, not your phone" y "No re-downloading, no local copies to manage" (M:L925; D:L872). Por otro: "Keep offline copies — Keep liked songs on the phone" y "Offline copies 38" (M:L1258-1260). ¿Hay reproducción sin conexión en el cliente en v1?
- **UI-Q49** [✅ resuelta · D-34] ¿Qué descargas ve cada usuario en su pantalla Descargas y en el badge: solo las que ha pedido él, o todas las del servidor? Si el usuario B pide una pista que ya se está descargando para A, ¿qué ve B? **Cruce Downtify:** no sirve de referencia. Deduplica por nombre de archivo (desactivado por defecto) y difunde el progreso a todos los clientes sin auth (`api.py:ConnectionManager`), lo que filtraría actividad entre usuarios. Hay que diseñarlo desde cero; depende de DT-Q7.
- **UI-Q50** [✅ resuelta · D-35] ¿Sobre qué actúan los controles de cola de un usuario normal: "Pause all" (D:L353), "Drag to reprioritise the server queue" (D:L886) y cancelar (D:L407)? ¿Solo sobre sus peticiones o sobre la cola global? En administración existe "Pause the whole queue — Affects every account" (M:L1299). Si varios usuarios comparten un job, ¿cancelar solo retira la petición de quien cancela?
- **UI-Q51** [✅ resuelta · D-36] "Simultaneous downloads 2" y "Download quality FLAC / 320" están en los ajustes del usuario (M:L1488), mientras que administración tiene "Maximum parallel jobs 2" y "Minimum quality 320 kbps" (M:L1300, L1337). ¿Cuáles son del usuario y cuáles del servidor? Si dos usuarios piden calidades distintas de la misma pista, ¿se guardan varias versiones? **Cruce Downtify:** el formato y el bitrate son un ajuste global único (`api.py:DEFAULT_SETTINGS`). Inferido: con un solo asset global por pista (DT-Q5), la calidad sería del servidor, no del usuario.
- **UI-Q52** [✅ resuelta · D-37] La UI promete "FLAC and 320 kbps" en las fuentes y "FLAC 24/96" en la barra (M:L1333; D:L1120). ¿Aceptas cambiar esos textos a lo que las fuentes reales puedan dar? **Cruce Downtify:** la única fuente es YouTube Music (`bestaudio`, con pérdida), así que con esa cadena FLAC y 24/96 no se pueden conseguir. Guardarlo en FLAC solo cambiaría el contenedor, sin ganancia real. Decisión: ¿se cambian los textos, o hace falta una fuente sin pérdida (UI-Q42, UI-Q10)?
- **UI-Q53** [✅ resuelta · D-38] "Auto-download liked songs — Saved to your server" (M:L1488): ¿se puede dar like a una pista que aún no está en el servidor? Si se puede, ¿el like la encola automáticamente?
- **UI-Q54** [✅ resuelta · D-39] "Streaming quality FLAC/320" (M:L1261) y "Store a transcoded copy — MP3 320 next to the original" (M:L1312): ¿se transcodifica al vuelo al hacer streaming, se guardan copias transcodificadas, o las dos cosas? **Fusionada con DT-Q5:** ¿el asset global guarda el stream original (opus/m4a) o se normaliza a un formato fijo? Downtify transcodifica a mp3 320, de un formato con pérdida a otro, y pierde calidad. Afecta a la deduplicación, al almacenamiento y al reproductor Flutter.
- **UI-Q55** [no bloqueante] ¿Cuánto tiempo se guardan los jobs terminados o fallidos ("Clear finished", D:L354)? ¿Qué política de reintentos hay ("Retry failed jobs", M:L1301)?
- **UI-Q56** [no bloqueante] ¿Quién puede borrar pistas o assets del servidor (CAP-122)? Por defecto propongo: solo administradores, y fuera de v1.
- ~~**UI-Q57**~~ **Respondida por la auditoría y ampliada por D-41 (sistema de artwork).** Las portadas salen de los metadatos de Spotify y del enriquecimiento con YouTube Music (`providers.py:enrich_from_match`; `downloader.py:_download_cover`), y se guardan como `cover.jpg` por álbum. Aviso: `_download_cover` hace un GET a una URL enviada por el cliente, con riesgo de SSRF; Melora debe resolver las portadas en el servidor.
- **DT-Q7** [✅ cerrada en `docs/decisions/0001-canonical-music-identity.md`] ¿Qué identidad canónica decide que dos pistas son "la misma" en el pool global: Spotify track id, YouTube videoId, ISRC (Downtify no lo obtiene) o fingerprint de audio (p. ej. Chromaprint)? ¿Hace falta revisión manual cuando el match es dudoso? Afecta a UI-Q10, UI-Q49 y UI-Q51. Lo resolverá un ADR tras el gate.

## 9. Data ownership/privacy

- **UI-Q58** [✅ resuelta · D-45] La cola de administración muestra "Jobs by account", es decir, qué usuario pidió qué descarga (M:L1284-1296). ¿Es aceptable que los admins vean esa atribución? El invariante dice que el catálogo compartido no debe exponer la actividad privada.
- **UI-Q59** [✅ resuelta · D-46] "Visible to other accounts" (M:L1215) y "Share what I play — Other accounts see your activity" (M:L1250) introducen visibilidad entre cuentas, pero no hay ninguna pantalla para ver a otros usuarios. ¿Entra en v1? Si entra, ¿qué datos exactos se exponen y dónde se ven? Si no, ¿quitamos esos toggles?
- **UI-Q60** [✅ resuelta · D-18 y D-47] "Recently added" (M:L414), el mix "Just Landed — Downloaded this week" (D:L1162) y el dato "Added 3 days ago" (D:L1200), ¿se refieren a lo que ha añadido el usuario o a todo el servidor? A nivel de servidor revelarían indirectamente lo que descargan otros.
- **UI-Q61** [no bloqueante] ¿Cuánto tiempo se guarda el historial ("Last 30 days", M:L1459)? ¿"Clear my history" lo borra de verdad? No puede borrar scrobbles ya enviados a Last.fm; ¿hay que avisarlo?
- **UI-Q62** [no bloqueante] "Send diagnostics" (M:L1267), ¿adónde se envía? Por defecto propongo: solo al propio servidor y siempre opcional; nunca a terceros.
- **UI-Q63** [no bloqueante] Las stats del servidor (pistas, álbumes, disco) aparecen en el perfil y los ajustes de todos los usuarios (M:L1465; D:L1183). ¿Las pueden ver quienes no son admin?

## 10. Deployment/self-hosting

- **UI-Q64** [✅ resuelta · D-48] El ejemplo es `https://music.melora.io` y "Checking melora.io over your network" (M:L915). ¿Se asume un servidor accesible desde internet con TLS, se permite HTTP en red local, o ambas cosas? Afecta a cómo el cliente valida la URL y el certificado.
- **UI-Q65** [✅ resuelta · D-05] "The QR in your Melora dashboard" (M:L1383) da a entender que existe una web del servidor. ¿Existe (para emparejar dispositivos o administrar), o todo se hace desde los clientes?
- **UI-Q66** [✅ resuelta · D-382] Las copias de seguridad nocturnas a un disco externo y "Back up now" (M:L1324-1327), ¿son una función del servidor Melora o se dejan al sistema del anfitrión? **Las gestiona Melora.**
- **UI-Q67** [no bloqueante] La carpeta de música ("/srv/music", M:L1309), ¿se configura desde la UI de administración o solo en la configuración del despliegue? **Cruce Downtify:** su plantilla (`{artists} - {title}`) no vale para assets globales deduplicados; la ruta debe derivarse de un ID canónico (DT-Q7). Solo queda abierto dónde se configura la carpeta raíz.
- **DT-Q10** [no bloqueante] ¿Qué política de actualización tendrán yt-dlp y ytmusicapi, que se rompen con frecuencia: versión fijada con parches manuales, o actualización automática o en caliente dentro del contenedor? ¿Se acepta que yt-dlp descargue su solver EJS de GitHub en runtime?

---

## Resumen

- **Resueltas por el owner (§0):**
  - Estructurales (2026-09-11): DT-Q1 (D-01), DT-Q4 (D-02), UI-Q42 para v1 (D-02), UI-Q2 (D-03), UI-Q48 (D-04), UI-Q16 y UI-Q65 (D-05), UI-Q30 (D-06).
  - Producto (2026-09-12): UI-Q1 (D-07), UI-Q3 (D-08), UI-Q4 (D-09), UI-Q5 (D-10), UI-Q6 (D-11), UI-Q7 (D-12), UI-Q8 (D-13), UI-Q9 (D-14, D-15), UI-Q10 (D-16).
  - UX móvil y desktop (2026-09-12): UI-Q13 (D-17), UI-Q14 (D-18), UI-Q18 (D-19), UI-Q19 (D-20), UI-Q20 (D-21), UI-Q21 (D-22).
  - Backend y autenticación (2026-09-12): UI-Q26 (D-23), UI-Q31 (D-24), UI-Q32 (D-25), UI-Q33 (D-26), UI-Q34 (D-27), UI-Q35 (D-28), DT-Q6 (D-29).
  - Spotify, importación y descargas (2026-09-12): UI-Q38 (D-30), UI-Q39 (D-31), UI-Q40 y DT-Q3 (D-32), UI-Q41 y DT-Q8 (D-33), UI-Q49 (D-34), UI-Q50 (D-35), UI-Q51 (D-36), UI-Q52 (D-37), UI-Q53 (D-38), UI-Q54 y DT-Q5 (D-39), DT-Q2 (D-40).
  - Decisión transversal nueva: sistema de artwork y portadas (D-41).
  - Last.fm, privacidad y despliegue (2026-09-12): UI-Q43 (D-42), UI-Q44 (D-43), UI-Q45 (D-44), UI-Q58 (D-45), UI-Q59 (D-46), UI-Q60 (D-18 y D-47), UI-Q64 (D-48).
- **Decisiones de la fase de arquitectura (2026-09-12):** D-49 a D-62 en §0, tomadas por el owner tras el primer Architecture Phase Review. **D-63 a D-81** las tomó tras el Architecture Phase Final Review: desbloquean ADR-0012 con HTTPS estricto y fallo cerrado, fijan los presupuestos de caché y de API de Last.fm, confirman FastAPI, dejan sin fijar el formato de origen y el tamaño canónico de artwork a la espera de pruebas reales, y crean ADR-0014. **D-82 a D-95** cierran el modelo común de TrackList y descarga en lote, la proyección por usuario del estado de adquisición, el Security Reconciliation Journal con su checkpoint, la seudonimización de auditoría y el propio cierre del Architecture Gate. Cierran los residuos de D-01 (licencia, a ADR-0013), D-14 (Home sin personalizacion, a D-49), D-41 (TTL y presupuesto, a D-59) y D-45 (retencion, a D-58).
- **Bloqueantes abiertas: ninguna.** Las 48 preguntas bloqueantes originales están resueltas y no queda ninguna DT-Q bloqueante. Ver §0.1 para las tensiones y los residuos que pasan a arquitectura.
- **No bloqueantes:** UI-Q11, Q12, Q15, Q17, Q22–Q25, Q27–Q29, Q36, Q37, Q46, Q47 (parcial · D-15), Q55, Q56, Q61–Q63, Q66, Q67; DT-Q9 y DT-Q10. DT-Q7 quedó cerrada por ADR-0001 y DT-Q11 por ADR-0003 (fase de arquitectura, 2026-09-12). DT-Q8 está fusionada con UI-Q41 (bloqueante).
- **Respondidas por evidencia:** UI-Q57.
- **Cruce con Downtify:** completado (UI-Q39–Q42, Q49, Q51, Q52, Q54, Q57, Q67).

---

## Preguntas abiertas nuevas, levantadas al probar M4 (2026-09-27)

Las dos salen de las pruebas del owner sobre la app real, no de un análisis
previo. Ninguna bloquea M4, que quedó aprobado el 2026-09-28; las dos son
entrada para M5.

### D-96 · Una sola sesión por dispositivo (**resuelta el 2026-09-28**)

**Lo que observó el owner.** Su lista de dispositivos mostraba dos entradas del
mismo PC. La segunda era la sesión que había abierto **sin** marcar "Remember
this device": al cerrar la app, el cliente la olvida, pero el servidor la
mantiene viva sus 24 horas (`m4-sessions.md` §5). Queda un fantasma visible,
inservible e indistinguible de un dispositivo real. Su referencia explícita fue
Discord: una fila por aparato.

**Propuesta del owner:** registrar la dirección MAC para detectar duplicados.
**Descartada, con tres motivos:**

1. **No está disponible.** Android la bloquea desde la versión 6 y devuelve un
   valor constante falso; iOS igual. Justo en las plataformas donde más
   importaría, no existe.
2. **Empeoraría el problema que quiere resolver.** Hay una MAC por interfaz
   —Wi-Fi, cable, VPN— y tanto Windows como Android las aleatorizan por red: un
   mismo portátil aparecería como varios dispositivos según dónde se conecte.
3. **Es un identificador de hardware permanente y rastreable entre
   aplicaciones.** ADR-0006 §5 ya prohíbe IP y geolocalización, y sus
   derivadas, por exactamente esta razón.

**Alternativa propuesta, pendiente de aprobación:** un **identificador de
dispositivo generado por la propia app** —un valor aleatorio creado en el primer
arranque y guardado en el mismo almacén seguro que la credencial—, enviado en el
login. El servidor revoca la sesión anterior del mismo identificador al entrar.
Da el comportamiento de Discord sin tocar hardware, no sirve para rastrear fuera
de Melora y se puede tirar reinstalando.

**Lo que implica:** columna nueva en `session`, migración, cambio aditivo en el
contrato del login, y una nota en ADR-0006 y ADR-0017. Por eso no entró en M4.

**Decisión del owner (2026-09-28): aceptada la alternativa y entra en M5.** Se
adelanta a propósito: si el identificador de dispositivo va a existir, es mucho
más barato introducirlo antes de que haya varios usuarios con sesiones que
después.

### D-97 · Recordar la dirección del servidor (**resuelta el 2026-09-28**)

**Lo que observó el owner.** Tras entrar **sin** "Remember this device", cerrar
la app y volver a abrirla, la app no le pidió la contraseña: le pidió **la
dirección del servidor**. Hoy la dirección se guarda junto a la credencial, así
que sin credencial se pierde también.

No es una regresión —es el comportamiento desde M2— pero **la dirección del
servidor no es un secreto**, y olvidarla no protege nada mientras obliga a
reescribirla en cada arranque.

**Propuesta, pendiente de aprobación:** persistir la dirección del último
servidor **siempre**, al margen de la casilla, y arrancar la pantalla de conexión
con ella ya escrita. Afecta al punto 2 de ADR-0017 ("solo el refresh token se
persiste"), que habría que matizar: lo que ese punto protege es que no se
persistan **credenciales** de más, no que no se recuerde una URL.

**Decisión del owner (2026-09-28): aceptada y entra en M5.**

## Preguntas abiertas nuevas, levantadas al especificar M6 (2026-09-28)

Las tres salen del descubrimiento de M6 (`docs/specifications/m6-catalog.md`
§9), al cruzar el diseño aprobado en M0 con lo que el catálogo puede sostener
de verdad en este milestone. Ninguna es un hallazgo de prueba: son huecos que
aparecen la primera vez que una pantalla de música se llena con datos del
servidor.

### D-98 · Las carátulas reales no entran en M6 (**resuelta el 2026-09-28**)

**El conflicto.** `implementation-plan.md` §8 dice que la semilla carga el
catálogo "con artwork" y que el owner comprueba en pantalla que artista, álbum y
pista "se ven con sus datos y su artwork". Servir imágenes de verdad exige la
tabla `artwork`, ingesta de ficheros, derivados por perfil (ADR-0007 §4), el
endpoint `GET /api/v1/media/artwork/{id}/{profile}` y el **MediaTicket** de
ADR-0006 §9 — la misma credencial de acceso a bytes que después servirá el
audio.

**Decisión del owner (2026-09-28): M6 sin bytes de imagen.** Las portadas se
siguen dibujando con el degradado y las iniciales aprobados en M0 (D-41 deja las
iniciales como *fallback*, y en M6 el *fallback* es el único camino). El campo
`artwork` del contrato viaja a `null`, que es literalmente la verdad: no existe
ninguna fila de artwork.

**Lo que implica:**

- M6 **no** crea la tabla `artwork` ni las columnas `artwork_id` de
  `artist`/`album`/`track`. Una tabla vacía sin productor y tres claves ajenas
  que nadie rellena son peor que una migración posterior de tres líneas.
- El MediaTicket se estrena en el trozo de trabajo que traiga las imágenes o el
  audio, con su propia auditoría de seguridad. **No se construye de refilón**
  dentro de un milestone cuyo objetivo es el catálogo.
- CAP-123 y D-41 no cambian: el estado final sigue siendo artwork real servido
  por MeloraServer. Lo que se decide aquí es **cuándo**, no **si**.

### D-99 · Qué muestra la página de artista mientras no haya proveedor (**resuelta el 2026-09-28**)

**El conflicto.** Tres elementos del diseño aprobado (CAP-055) no tienen ninguna
fuente de datos verdadera en M6:

| Elemento | Por qué no hay dato |
|---|---|
| "1.4M monthly listeners" | Estadística social que YouTube Music no da de forma fiable. **D-32 ya decidió** que eso se elimina o se sustituye por datos reales, nunca se inventa. |
| "Top tracks" | No hay fuente de popularidad: ni reproducciones propias (M8), ni datos del proveedor (M7), ni Last.fm (M21). |
| "Similar artists" | No hay fuente de similitud hasta que exista el proveedor o Last.fm. |

**Decisión del owner (2026-09-28): la página de artista de M6 es hero circular +
nombre + la lista de pistas del artista + el grid de Albums, y nada que no tenga
dato real detrás.**

**Corrección sobre la pregunta tal como la planteé (2026-09-28).** Al ir a
implementarla comprobé el código y **dos de los tres elementos ya estaban
resueltos en M0**, así que la pregunta era más grande de lo que el trabajo
real es:

- **Los oyentes mensuales ya no existen.** `artist_screen.dart` los retiró en
  M0 citando D-52 y D-32, y la meta del hero dice "N albums · M songs". No hay
  nada que quitar.
- **"Popular" no se dibuja en ninguna parte.** `AppStrings.artistTopTracks`
  (`'Popular'`) está definida y **no la usa ninguna pantalla**: es la tercera
  cadena muerta que aparece en este proyecto, después de `profileMemberSince` y
  `ownerOnly`. Se retira. La lista de pistas del artista no lleva título de
  sección, así que no promete popularidad alguna.
- **"Similar artists" ya se oculta sola** cuando la lista viene vacía
  (`SizedBox.shrink()`), así que un artista real del servidor simplemente no
  muestra la sección. No hay código que tocar.

**Lo que sí queda por hacer, y no salió en la pregunta:** los dos botones de
dato privado del hero —**Follow artist** (D-12) y **Save album** (D-18)— sí
escriben hoy en la biblioteca simulada. Sobre una entidad **real** del servidor
escribirían un identificador real en un almacén de mentira. Se **deshabilitan**
sobre datos reales, con la misma regla que los controles de descarga
(`m6-catalog.md` §6.3), y se habilitan en el milestone que les dé un productor:
M10 para follow y álbumes guardados.

### D-100 · Los mocks del cliente mueren pantalla a pantalla, no de golpe (**resuelta el 2026-09-28**)

**El conflicto.** En M6 la entrada Catálogo da datos del servidor, pero las
tarjetas de Inicio y de Búsqueda siguen siendo de ejemplo hasta M7 y M23. La
**misma** pantalla de álbum puede recibir por tanto datos reales o datos de
ejemplo según por dónde se llegue.

**Decisión del owner (2026-09-28): las tarjetas de ejemplo siguen abriendo el
detalle de ejemplo.** Nada de lo aprobado en M0 deja de funcionar, y el camino
real es el que sale de Catálogo. Cada mock se retira en el milestone que le da
un productor real.

**Descartada explícitamente** la alternativa de montar Inicio sobre el catálogo
real ya en M6, con secciones ("Recently played", "Made for you") que no tienen
detrás ni historial ni personalización: sería inventar secciones sobre datos
verdaderos, que se detecta **peor** que un mock y es el mismo error que el owner
encontró probando M5.

**Consecuencia que se asume y se escribe en el Owner Test Package:** durante M6
conviven dos fuentes detrás de las pantallas de detalle. Es la razón por la que
los casos de prueba de M6 indican siempre **por dónde entrar**.

## Preguntas abiertas nuevas, levantadas al especificar M5b (2026-09-30)

Las tres salen del descubrimiento de M5b
(`docs/specifications/m5b-security-foundations.md` §9). La primera no es nueva:
ADR-0006 la dejó escrita y **pendiente de confirmación del owner** desde el
2026-09-16, y `implementation-plan.md` §19 la marca como bloqueante de cerrar
M5b.

### D-101 · El *break-glass* del Owner se confirma y se construye en M5b (**resuelta el 2026-09-30**)

**El problema.** Si el Owner pierde el acceso, no hay nadie por encima que
pueda autorizarle un reset. Los otros dos flujos de recuperación de D-88 se
apoyan en alguien con más autoridad —un usuario con `users.manage` para un
Listener, el Owner para un Admin—, y ahí se acaba la cadena.

**El diseño, tal y como ADR-0006 lo dejó escrito y el owner lo confirma:**

- lo ejecuta **el operador en el host**, con acceso al servidor y al keyring;
- **nunca se expone por la API**, y el contrato de ADR-0011 no lo insinúa;
- es de **un solo uso**;
- exige **confirmación explícita**;
- queda **auditado** con actor `system` y marca `break_glass`.

**No contradice D-06:** el `.env` sigue sin poder resetear al Owner. Esto es
una acción de operador separada, explícita y con rastro.

**Decisión del owner (2026-09-30): confirmado, y se construye en M5b.** No se
difiere a M25. El motivo es que la alternativa vigente ya existe y es peor: el
Owner Test Package de M3 documenta borrar a mano la fila del Owner y reiniciar
para que el `.env` lo recree. Funciona, pero **no deja rastro de nada** y
depende de que el `.env` conserve la contraseña. Construirlo ahora sustituye un
borrado silencioso por un procedimiento explícito y auditado, y de paso
desbloquea el cierre de M5b sin desviaciones.

**Caso límite que lo hace imprescindible más adelante** (ADR-0006): si tras una
restauración el **único Owner** queda en `CREDENTIAL_RESET_REQUIRED`, el
break-glass es la única vía de entrada. Por eso no puede depender de una sesión
previa ni de un endpoint autenticado.

### D-102 · M5b **escribe** el journal; M25 lo reaplica (**resuelta el 2026-09-30**)

**El conflicto.** `implementation-plan.md` §6 dice que `Delete User` no puede
existir antes de "auditoría, tombstone, Security Reconciliation Journal,
seudonimización **y reconciliación**". Esa frase junta dos cosas con urgencias
distintas:

- **Escribir** el journal no puede esperar: cada cambio de seguridad que ocurra
  entre hoy y M25 y no quede registrado **no se puede rellenar hacia atrás**.
- **Reaplicarlo** solo ocurre al restaurar un backup, y la restauración es
  **M25**.

**Decisión del owner (2026-09-30): M5b construye la escritura; M25 construye la
reaplicación.**

El motivo es el que M6 acaba de dejar caro: la reconciliación es de lo más
intrincado del proyecto —determinista, idempotente, con invariante de
exactamente un Owner durante toda su ejecución— y construirla ahora significa
escribirla **sin ninguna forma de ejercitarla de punta a punta**, porque no hay
restauración que la dispare. Código sin quien lo ejercite es exactamente lo que
este proyecto lleva pagando caro.

**Lectura más estrecha que la frase del plan, y se anota como tal.** Lo que la
frase protege de verdad —que `Delete User` no ocurra sin rastro ni sin
seudonimización— queda cubierto: tombstone, `pseudonymize_audit` y la escritura
del journal entran en M5b. Lo único que se mueve a M25 es reaplicar lo escrito.

### D-103 · Retención de la auditoría: 730 días, mínimo duro 180 (**resuelta el 2026-09-30**)

ADR-0006 §13.5 propuso estos valores y los dejó "pendientes de calibración"
("Qué queda abierto" 7).

**Decisión del owner (2026-09-30): se confirman tal cual.** Dos años de
historial en un servidor doméstico no supone espacio apreciable, y el mínimo
duro impide que un administrador futuro acorte la retención por debajo de medio
año.

**Lo que el mínimo no hace falta que haga, porque ya lo hace otra regla:**
acortar la retención **nunca acorta la vida de las entradas ya escritas**. Cada
entrada guarda `retention_days_at_insert` y caduca con
`max(retention_days_at_insert, audit.retention_days)`. Esa es la regla que
impide usar el ajuste como borrador de rastro reciente; el mínimo duro es la
segunda línea, no la primera.

### D-104 · El diario se construye en M24a, con su primer escritor (**resuelta el 2026-09-30**) — **revisa D-102**

**D-102, decidida esa misma mañana, decía que M5b escribe el diario y M25 lo
reaplica.** Mi argumento fue que lo escrito no se puede rellenar hacia atrás.
Al empezar a implementarlo apareció el hecho que lo invalida:

**Hoy no puede ocurrir ninguno de los eventos que el diario registra.** D-88
enumera siete —eliminar usuario, desactivar, reactivar, cambiar rol, transferir
Owner, cambiar contraseña o credencial, y desvincular una cuenta externa— y
**ninguno existe**: son M24a o posteriores. Un diario construido en M5b no
tendría ni un solo escritor, así que no hay nada que rellenar porque no hay
nada que registrar. El argumento de D-102 era correcto en general y **no se
aplicaba aquí**.

**Decisión del owner (2026-09-30): el diario nace en M24a, junto a la primera
operación que lo escribe.**

Lo que M5b sí construye es lo que el borrado necesita y **no se puede
improvisar después**:

- `user_tombstone` y `pseudonymize_audit`, porque el digest depende de
  `k_tombstone` y un `user_id` borrado no se puede recalcular (ADR-0006 §10);
- `audit_event` con sus disparadores y su retención, que **sí** tiene
  escritores hoy (reutilización de refresh, revocaciones de sesión, alta de
  cuentas).

**Consecuencia que se asume por el mismo criterio:** `app_user.credential_state`
(el estado `CREDENTIAL_RESET_REQUIRED`) **también sale de M5b**. Quien lo activa
es la reconciliación tras restaurar, que es M25; en M5b no hay nada que lo
escriba. Se construye donde esté su escritor.

**Lo que esto no cambia:** D-101 sigue en pie y el *break-glass* se construye en
M5b. No depende del diario ni del estado de credencial: es un procedimiento de
operador en el host que restablece la credencial del Owner, con un solo uso,
confirmación explícita y rastro en la auditoría — que para entonces ya existe.

### D-105 · Los tipos de registro del diario se deciden con sus eventos delante (**resuelta el 2026-09-30**)

**La contradicción.** D-88 dice que el diario cubre siete tipos de evento.
ADR-0004 §8.2 define tres (`journal_initialized`, `user_deleted`,
`tombstones_overridden`) y dice literalmente que los tipos adicionales **"no
están decididos"** ("Qué queda abierto" 12).

**Decisión del owner (2026-09-30): cada tipo se define en el milestone que crea
la operación que lo genera.** No se fija ahora el formato de siete registros de
los que seis no existen: un formato decidido a ciegas sobre operaciones que
todavía no se han diseñado se fija mal, y el diario es append-only — cambiar un
formato ya escrito es caro.

D-88 no se contradice: enumera el **alcance** que el diario debe acabar
teniendo, no el formato de cada registro ni el momento de escribirlo. ADR-0004
§8.2 conserva los tres tipos que sí están decididos, y su "Qué queda abierto"
12 deja de ser un residuo para pasar a ser un procedimiento: quien añade la
operación, añade su registro.

Coherente con D-104: si el diario nace en M24a con `user_deleted`, los demás
tipos llegan con `users.deactivate`, `users.roles.assign`, `owner.transfer` y la
desvinculación de Last.fm, cada uno en el suyo.

### D-106 · Qué significa "de un solo uso" en el break-glass (**resuelta el 2026-10-02**)

D-101 confirmó el break-glass y lo describió como **de un solo uso**, sin
definir qué consume ese uso. La primera implementación lo consumió **al
ejecutarlo**: una ventana de 24 horas desde el comando. Tenía un fallo que el
owner señaló: si el operador teclea mal la contraseña nueva **igual las dos
veces**, el Owner se queda fuera y sin poder repetir durante un día entero --
en la herramienta cuyo propósito es entrar.

**Consultada la práctica establecida** (varias guías de *break-glass accounts*,
coincidentes): el acceso de emergencia es **acotado en el tiempo**, y la
credencial se considera **comprometida en cuanto se usa**, con rotación
inmediata que vuelve a sellar la cuenta. El ciclo es emergencia → acceso
acotado → rastro → rotación.

**Decisión del owner (2026-10-02): el uso se consume al *entrar*, no al
ejecutar, con tope de un reset efectivo cada 24 horas.**

- Mientras el Owner **no** haya entrado con la contraseña que puso el
  break-glass, se puede volver a ejecutar **de inmediato**. Ése es el caso del
  error de tecleo, y ahí no debe haber espera.
- En cuanto el Owner entra, ese break-glass queda consumido y el siguiente
  espera 24 horas **desde ese momento**.
- Resultado: reintentos ilimitados mientras estás fuera, un solo reset efectivo
  al día.

**Cómo se observa**, sin estado nuevo que pueda desincronizarse: la primera
fila de `session` del Owner posterior al último `owner.break_glass` de la
auditoría. Una sesión solo nace tras una contraseña correcta, y el propio
break-glass revoca todas las anteriores, así que cualquier sesión posterior
viene de la contraseña nueva.

**La mitad que todavía no se cumple:** la rotación que vuelve a sellar. Hoy el
comando **avisa** de que esa contraseña debe cambiarse en cuanto el Owner
entre, pero no lo obliga. Obligarlo es `CREDENTIAL_RESET_REQUIRED`, que D-105
situó en M25. Queda dicho como consejo, no como garantía, y en el docstring
también.

### D-107 · Revocar una sesión no echa al otro dispositivo hasta que éste hace algo (**resuelta el 2026-10-03**)

Lo vio el owner probando M5b: *"si desde Android revoco la sesión de Windows, si
ésta está abierta en el momento de revocar, me gustaría que se cerrase
automáticamente... porque mientras esté la app abierta sigues dentro de ésta sin
una sesión activa"*.

**Ya está decidido, y a favor.** ADR-0009 §3 lo dice con esas palabras: revocar
la sesión, desactivar o eliminar al usuario **"cierra el stream en menos de un
segundo"**, y su §1 incluye como caso 5 *"nueva sesión en la cuenta y
revocaciones"*. El mecanismo es el canal SSE `GET /api/v1/events`, y lo entrega
**M19**, que depende de M16 y M18.

**Respuesta del owner: esperar a M19.** *"No pasa nada, si está planificado no
tiene por qué ser ahora."* Se descartaron dos atajos que se le ofrecieron:
revalidar al volver al primer plano, y además un sondeo ligero en primer plano.

#### Qué hace hoy, medido

| Situación | Hoy |
|---|---|
| Cerrar la app del todo y abrirla | Revalida y echa al usuario correctamente |
| El usuario hace algo que **pide datos** | La petición da `401` y echa al usuario |
| El usuario se mueve por pantallas **ya cargadas** | **Se queda dentro**: se pintan de memoria y no se pide nada |
| App abierta y quieta | **Se queda dentro**, con una interfaz que ya no vale |
| Segundo plano → primer plano | **Tampoco revalida** |

La tercera fila es una corrección: la primera versión de esta tabla decía "el
usuario hace algo → 401", que es demasiado optimista. Medido en la prueba del
owner del 2026-10-03:

```
11:04:39  Android revoca la sesión de Windows        -> 204
11:04:49  Windows: GET /server + POST /auth/refresh  -> 401   (la cerró y la abrió)
11:05:03  Windows entra de nuevo                     -> 200
11:07:02  otra revocación                            -> 204
11:07:15  GET /api/v1/artists?limit=50               -> 401   (sin reiniciar)
```

El mecanismo **sí** salta sin reiniciar, pero solo cuando la app va de verdad a
la red. El owner no vio reacción hasta cerrar y abrir porque moverse por
pantallas ya cargadas no pide nada.

#### Lo que M19 no debería tener que redescubrir

La última fila es el hallazgo, y es más ancho que lo que describió el owner:
**el cliente no escucha el ciclo de vida de la aplicación en absoluto**
(no hay `AppLifecycleState` ni `didChangeAppLifecycleState` en todo `lib/`), y
tampoco hay ningún sondeo periódico salvo el de descargas. Así que el hueco no
es solo "mientras la app está quieta": es también **cada vez que se vuelve a
ella sin haberla matado**, que es el gesto normal en un móvil.

M19 resuelve el caso con SSE mientras el canal está abierto. Queda por decidir
allí si además se revalida al volver al primer plano, porque el stream puede
haberse cerrado con la app en segundo plano y la reapertura del canal es
precisamente el momento en que el servidor vuelve a comprobar la sesión. Si M19
se implementa pensando solo en "el stream está abierto", esta fila se queda sin
cubrir.

### D-112 · Pedir la duración que el estante destacado no da (**implementada el 2026-10-07**)

El owner lo notó usando la app: algunos candidatos salen sin duración.

#### Lo medido

Tres búsquedas reales contra YouTube Music:

```
top     11 filas, 11 sin duración   <- nunca la da
songs   20 filas,  0 sin duración
videos  20 filas,  0 sin duración
```

El estante del *Top result* **nunca** devuelve duración; los otros dos
siempre. Así que un candidato sin duración es uno que apareció **solo ahí**:
cuando aparece en varios estantes, la fusión de S5 ya le pone la del que sí
la trae.

#### La consecuencia, que no estaba pensada

Un candidato sin duración **nunca puede llegar a banda Alta**, porque
«duración desconocida» es una degradación obligatoria de §13.2. Así que
siempre pregunta, aunque la grabación sea la correcta. Y el filtro duro de
duración tampoco puede rechazarlo, de modo que sobrevive a un filtro que
quizá debería tumbarlo.

Es lo que le pasa a `Clandestino`, la única de las 30 medidas que sigue
preguntando: su candidata viene solo del estante destacado.

Y es otra consecuencia de añadir ese estante en CR-3 que no se vio entonces,
después de S1 (la degradación miraba el estante y no el candidato) y de S5
(la deduplicación se quedaba con la fila más pobre). Tres.

#### La decisión

**Pedir la duración que falta.** Downtify lo hace en
`_song_from_video_details`: dado un `videoId`, `get_song` devuelve
`lengthSeconds`. Cuesta **una llamada por candidato sin duración**, y solo
por los que sobreviven a los filtros -- normalmente cero o uno.

Lo que hay que respetar al implementarlo:

- Es un método nuevo en el puerto del proveedor (ADR-0002 §2.1), no una
  llamada suelta desde el resolvedor: la invariante 6 dice que el resolvedor
  no conoce YouTube Music.
- **Después** de filtrar y acotar a `keep_candidates`, nunca antes: pedirla
  para los 30 candidatos crudos serían 30 llamadas para tirar 25.
- Si la llamada falla, el candidato se queda como está -- sin duración y
  degradado --, que es el lado seguro. Un fallo del proveedor no puede
  convertirse en una duración inventada.
- Medir antes y después con `scripts/measure_ask_rate.py`, y dejar la cifra
  en `m11-matching.md` §14. Si no baja la tasa de preguntas, el coste no se
  justifica y se revierte.

#### Lo que de verdad hizo, que no es lo que yo esperaba

Medido antes y después sobre las mismas 30 canciones, el mismo día:

```
antes:  28 solas · 1 pregunta · 1 no encontrada
ahora:  28 solas · 0 preguntas · 2 no encontradas
```

**No consiguió que `Clandestino` se identificara: consiguió que se
rechazara.** Completada su duración, la candidata del estante destacado
resultó durar 149 s contra los 185 pedidos -- 36 de diferencia, muy fuera
del límite de 15 --, así que el filtro duro la tumbó. Nunca fue esa
grabación.

Es más correcto que antes: en lugar de preguntar ofreciendo una candidata
equivocada, ahora dice que no la encuentra, que es verdad. Pero el titular
«0 % de preguntas» sería engañoso si se cuenta solo, y por eso se escribe
aquí entero: la tasa baja porque se **rechaza mejor**, no porque se
identifique más.

#### Y lo que se rompió por el camino, dos veces

La primera implementación pasaba al puerto un invocable con argumento,
cuando `_call` espera uno sin argumentos: `get_song` lanzaba `TypeError`,
el resolvedor se tragaba el `ProviderError` -- correctamente -- y la
medición no cambiaba **nada**. Sin volver a medir, D-112 se habría dado por
hecha sin hacer nada.

La segunda completaba la duración y **no volvía a filtrar**, así que
`Clandestino` pasaba de `duration_unknown` a `duration_not_exact` y seguía
siendo candidata en vez de quedar rechazada. Es exactamente el fallo de S5,
cuya corrección escribí dos días antes: *«completar sin re-filtrar sería
cambiar un fallo de precisión por un agujero»*. Lo repetí. Ahora el
completado vive dentro de `_gather`, entre los dos juicios, igual que la
fusión de filas.

#### Lo que esto destapó, y queda abierto

`Clandestino` no se encuentra hoy por un motivo distinto del que se creía:
**la grabación correcta de 185 s ya no sale en las 10 primeras filas del
estante de canciones**. Ayer estaba la cuarta; hoy el estante devuelve
directos y otras canciones del mismo disco.

Los límites de búsqueda -- 5 en la primera consulta, 10 en las siguientes --
son los de Downtify (`[OBS]`, §3.2). Subirlos **no cuesta una petición más**:
el límite es un parámetro de la misma llamada. Pero cambiarlos es calibrar, y
la regla del owner es no tocar el comportamiento base sin datos que lo
justifiquen. Ahora hay un dato -- una grabación correcta por debajo del
corte --, pero uno solo.

#### D-117 · El `201` frente al `200` deja ver qué descargan los demás (**resuelta el 2026-10-12**)

Hallazgo de la auditoría de seguridad de M13, reportado como **riesgo de diseño
y no como defecto**, porque ADR-0005 lo autoriza literalmente.

Al pedir una pista que **otro usuario** ya está descargando, la respuesta es
`200 joined` en vez de `201 created`, y el cuerpo trae el progreso **real** de
ese job: estado, fase, bytes hechos y totales. Repitiéndolo pista a pista, un
usuario puede enumerar qué están descargando los demás en ese momento.

El ADR lo dice con estas palabras (§3 paso 5): *«se inserta/reactiva el
`job_requester` y se devuelve **ese** job con su progreso … esto vale igual si
hasta ese momento el usuario no veía el job porque solo lo habían pedido
otros»*. Es la convergencia de D-09: pides una pista que otro ya está bajando y
ves su progreso **en vez de duplicar la descarga**, que es exactamente el valor
del diseño.

**Decisión del owner: se acepta y se documenta como residuo conocido.**

Lo que se consideró y por qué no:

- **Devolver siempre `201`** quita la señal más limpia pero **no la fuga**: el
  cuerpo sigue trayendo el progreso de un job que ya existía, así que un 0 %
  recién creado y un 47 % heredado siguen siendo distinguibles. Media medida.
- **Servir el progreso contado desde la adhesión** cierra la fuga de verdad,
  pero **miente sobre el progreso** —diría 0 % de algo que va al 80 %— y eso
  choca de frente con D-37, que es la regla que M13 ha defendido en cada pieza.

Atenuantes que sostienen la decisión: enumerar exige pedir pista por pista, lo
que **deja rastro de atribución** en `job_requester` y **consume cuota** de
solicitudes activas (D-57). Y el ADR razona sobre un usuario que pide porque
quiere la pista; quien pide para medir se delata en la misma tabla.

Se revisa si alguna vez hay una instancia con usuarios que no se conozcan entre
sí, que no es el caso de uso de un servidor doméstico autohospedado.

#### D-116 · Cuánto del cliente se conecta de verdad en M13 (**resuelta el 2026-10-12**)

El cliente arrastra un **mock de descargas de 863 líneas** de la fase de
prototipo (`state/downloads_controller.dart`): lotes, reordenar y progreso
simulado por temporizador, con nueve consumidores incluidas las dos pantallas de
descargas y los dos shells. Sustituirlo entero sería implementar M14, M15 y M16
de cliente de golpe.

**Decisión del owner: sólo el botón Download de una pista se conecta de verdad.**
Su estado sale del servidor y el toast deja de mentir. El resto del mock se
queda, y **lo que siga siendo simulación se marca como tal en el código**,
diciendo qué milestone lo hará real. Un mock sin marcar al lado de código real
es cómo se cuela una demo por una feature.

Contrapartida aceptada: al probar, la pantalla de descargas seguirá enseñando
entradas simuladas junto a la real. Se avisa en el paquete de pruebas del owner
para que no se lea como un fallo.

Lo que cierra esta decisión es el hallazgo del discovery de M13: el toast
«Requested · \<título\>» se mostraba sin que nadie pidiera nada, porque detrás
sólo estaba el mock. Lo encontró el owner.

**Y destapó un hueco en el modelo de dominio:** `variant_key` llega en la
respuesta del catálogo y el `Track` del dominio **lo descartaba**. Sin él no se
puede pedir una descarga, porque es parte de la clave de convergencia
`(track_id, variant_key)` (ADR-0001 §8). Entra en el dominio con esta pieza.
#### D-118 · La sincronización de estados de descarga no convence al owner (**abierta** desde el 2026-10-12, no bloqueante)

> **Aplazada por el owner el 2026-10-13:** *«se queda para el futuro, por el
> momento no se hace la mejora de la sincronización de las descargas»*. Sigue
> abierta, no se adelanta a M19, y la regla de no seguir afinando los números
> del sondeo sigue en pie. Recogida en `docs/improvements.md` §15.

Dicho por el owner al aprobar M13: *«quiero mejorar la sincronización
cliente/servidor de los estados de descarga de las pistas; el calibrar los
tiempos me sirve ahora pero no estoy del todo satisfecho del cómo se hace»*.

**No es una duda, es una dirección.** Y apunta a algo que el proyecto ya tenía
decidido: **ADR-0009 §1 eligió SSE como transporte principal y dejó el sondeo
como *modo degradado obligatorio***. Hoy el degradado es el único modo, porque
el canal es M19 y todavía no existe. O sea: la insatisfacción no es con una
implementación mal hecha, es con estar usando a tiempo completo lo que el ADR
diseñó como plan B.

**Lo que se vio en M13 y respalda la queja**, todo medido:

- La cadencia se eligió sin saber cuánto tarda una descarga. Resultó que **el
  sondeo era más lento que el hecho que observaba** (10 s frente a 4,7-8,2 s),
  así que el estado `downloading` no se veía nunca. Calibrado a 2→4→8→10, pero
  calibrar es ajustar un número, no cambiar el mecanismo.
- El cliente pide **el álbum entero** para enterarse de que una fila cambió, y
  cada petición cuesta cuatro consultas en el servidor.
- Hubo que inventar un reloj lógico de secuencia para que una respuesta en
  vuelo no pisara una escritura posterior — complejidad que un canal de eventos
  no necesita.
- Y dos defectos de M13 existieron **sólo** por el sondeo: dos cadenas
  programadas a la vez (B2) y el objetivo de sondeo muerto al volver atrás (M1).

**Dónde se resuelve.** M19 según el plan, que sustituye el sondeo por SSE. Lo
que esta entrada añade es que **el owner lo quiere antes de lo que el orden
actual sugiere**, y que la decisión de cuándo es suya.

**Lo que NO hay que hacer entre tanto:** seguir afinando números del sondeo
como si fueran la solución. El ADR ya dice que no lo son.


#### D-115 · Alcance de M13, y dónde cae el corte (**resuelta el 2026-10-10**)

ADR-0005 son 921 líneas y M13 es «descarga de una pista». Tres decisiones del
owner:

1. **Alcance: mínimo honesto más progreso por polling.** Entra un job por pista
   con su índice único de convergencia, el puerto `AudioSource` sobre yt-dlp, un
   worker real con lease y reaper, publicación atómica, `audio_asset` enlazado,
   reintentos con backoff, cancelar lo propio, y los **datos** de progreso
   (`bytes_done`, `bytes_total`, `percent`, `speed_bps`, `eta_s`). Queda fuera la
   equidad entre usuarios (M15), los lotes (M14), pintar el progreso (M16) y SSE
   (M19).

   Los reintentos entran aunque sean «de más»: sin ellos un fallo de red deja el
   job muerto y habría que volver a tocar la máquina de estados en M14.

   El progreso por polling es un adelanto deliberado de parte de M16. ADR-0009 ya
   exige el polling como modo degradado obligatorio, así que no es trabajo que
   M19 vaya a tirar.

2. **ffmpeg/ffprobe se instala en la imagen.** Los datos técnicos del asset se
   **miden**, no se copian de lo que declara yt-dlp: es lo que exige D-37 (no
   prometer calidades que la fuente no entrega) y lo que ADR-0002 §2.2 pide del
   puerto. Cuesta unos 80-100 MB de imagen, y ADR-0008 necesita ffmpeg de todas
   formas para el remux y la transcodificación de M17.

3. **Cómo se prueba.** La reproducción es M17, así que en M13 no se puede
   escuchar nada dentro de la app. El owner prueba el estado en la app y el
   fichero en el volumen, con un comando que se le entrega, y lo abre con su
   propio reproductor. **No se adelanta el endpoint de audio**: ADR-0008 §5.2 ya
   lo especifica con `Range` y seeking, y construir media versión ahora sería
   rehacerlo en M17.

Plan completo en `docs/specifications/m13-download.md`.

#### D-114 · El orden de las palabras en la consulta (**abierta** desde el 2026-10-07, no bloqueante)

**Recomendación: no tocarlo hoy.** Queda para la calibración, cuando haya
corpus.

§3.1 construye la consulta como *artistas + título*, copiando a Downtify
(`query = f'{artists_q} {title}'`). Medido el 2026-10-07, ese orden decide si la
grabación correcta aparece o no:

```
'Manu Chao Clandestino'  -> songs[0] = 'Me Gustas Tu'          (otra canción)
'Clandestino Manu Chao'  -> songs[0] = 'Clandestino' 150 s ATV (la buena)
```

Con el orden del baseline, la grabación perfecta -- audio oficial, duración
exacta -- **no está entre las veinte primeras filas**. Invirtiéndolo es la
primera. Es la causa de la única pregunta que sigue abriéndose en las 30 de
`measure_ask_rate.py`.

**Por qué no se cambia por iniciativa propia.** D-60 prohíbe tocar el
comportamiento base sin datos, y un caso no son datos: la consulta decide qué
devuelve el buscador para **las treinta**, y para las otras veintinueve lo que
hay ahora resuelve sola. Cambiarlo para arreglar una podría romper varias, y no
hay forma de saberlo con treinta canciones elegidas por mí.

Lo que haría falta para decidirlo: medir las dos formas sobre un corpus de
verdad y comparar. Es trabajo de la calibración de `matching-baseline.md` §15.

**Si el owner prefiere probarlo ya**, el cambio es una línea en `_query()` y se
puede medir con el script en los dos sentidos antes de quedárselo.

#### D-113 · Los límites de búsqueda suben, y no cambia nada medible (**resuelta el 2026-10-07**)

El owner decidió subirlos: primera consulta de 5 a 10, siguientes de 10 a 20.
Y se vuelven **configurables**, que es lo que la invariante 5 pide para
cualquier umbral elegido sin datos; no lo eran, el mismo hueco que la
revisión de M11 encontró con los pesos (CR-4).

**La medición no muestra ningún cambio**: 28 resueltas solas, 0 preguntas y
2 no encontradas, antes y después. Queda escrito así porque la hipótesis era
otra y resultó falsa: se creía que la grabación correcta de `Clandestino`
estaba justo por debajo del corte de diez. No está. Pidiendo **treinta** filas
no aparece: lo que el estante de canciones devuelve para esa consulta son
versiones, demos y remezclas de **otros artistas** que se llaman igual, y el
filtro de artista las rechaza una por una, correctamente.

Se mantienen subidos de todos modos -- decisión del owner, y no cuestan ni
una petición más porque el límite es un parámetro de la misma llamada --,
pero sin atribuirles una mejora que no se ha medido.

> **Corregido el 2026-10-07.** La decisión no cambia, pero el diagnóstico de
> arriba seguía siendo incompleto. `Clandestino` no fallaba por el corte de
> diez **ni** por el filtro de artista: la duración que yo había sembrado eran
> 185 s y la grabación de Manu Chao dura **150** -- los 185 son los de una
> versión de `Audio Imago` --, así que el objetivo describía otra grabación. Con
> la duración correcta se resuelve, y lo único que seguía estorbando era el
> orden de las palabras en la consulta, que es **D-114**. Detalle en
> `m11-matching.md` §15.5 y §15.6.
>
> Los límites se quedan subidos por la decisión del owner y porque no cuestan
> nada, no porque se haya medido una mejora. Eso sigue siendo cierto.

#### El caso de prueba de M12 cambia, y el motivo es el que importa

`Clandestino` dejó de abrir la ventana, así que ya no sirve para verificar
M12. Lo sustituye **`Thunderstruck` de AC/DC con la duración 10 segundos
desviada a propósito** -- 302 frente a los 292 reales --: pasa el filtro duro,
cuyo límite son 15 s, y degrada por exactitud, así que **siempre** pregunta.

La diferencia no es de comodidad. El caso anterior dependía del orden de
relevancia de YouTube Music y dejó de funcionar en un día; éste depende de un
número nuestro. **Un caso de prueba que depende de un tercero no se puede
repetir, y uno que no se puede repetir no verifica nada.**
### D-111 · El álbum ordena, no bloquea (**resuelta el 2026-10-06**)

Nace de una pregunta del owner sobre M12: *"si le doy a descargar una playlist
esta ventana se abrirá 30-40 veces"*. La respuesta honesta era «no lo sé»,
porque los umbrales son hipótesis sin calibrar (D-60) y nadie había contado.

Así que se contó. `scripts/measure_ask_rate.py` resuelve 30 canciones conocidas
contra YouTube Music real:

```
antes                        tras D-111    y tras dos fallos más
21 (70%)  resuelta sola      25 (83%)      28 (93%)
 7 (23%)  PREGUNTA            3 (10%)       1 ( 3%)
 2 ( 6%)  no encontrada       2 ( 6%)       1 ( 3%)
```

> La tercera columna la cierran dos hallazgos posteriores, documentados en
> `m11-matching.md` §14: mis propias duraciones de prueba estaban mal en cinco
> canciones, y el separador de artistas invitados se comía el título cuando
> contenía « with » o la palabra «feat» en prosa -- `With or Without You` daba
> núcleo vacío y perdía 30 puntos de 100.

#### Qué dijo la medición

De las 7 preguntas, **4 eran solo por el álbum**, y las cuatro puntuaban **95 de
100**: Hotel California, Like a Rolling Stone, Creep, Rolling in the Deep.
Título exacto, artista exacto, duración exacta, y el álbum discrepando porque
YouTube Music sirve el tema desde otra edición -- un remaster, un grandes
éxitos, una deluxe. **No es otra grabación: es la misma en otro disco.**

Otras 2 de las 7 eran error de la propia medición: las duraciones del script
están escritas a mano y el umbral de exactitud son 3 segundos, así que un fallo
de 4 cuenta como degradación que una importación de Spotify real no tendría.
Imagine y Lose Yourself puntuaban 100 y degradaban por eso.

Así que el 23% se repartía en ~13% por la regla del álbum, ~7% por la
mecanografía y ~3% genuino.

#### Qué hace Downtify, que es lo que el owner pidió mirar

`downtify/providers.py:_pick_best` puntúa por **distancia** (menor gana): la
base es la diferencia de duración en segundos, y el álbum entra así:

| Caso | Efecto |
|---|---|
| el álbum coincide | `score -= 25` |
| el álbum **no** coincide | `score += 15` |
| el candidato no trae álbum | nada, para no castigar al estante de vídeos |

Su propio comentario explica el motivo: el álbum separa el estudio de los
directos, recopilatorios y regrabaciones que comparten título, artista y
duración casi idéntica, *porque difieren en un segundo o dos y la duración sola
no basta*.

**Pero lo usa para ordenar, nunca para rechazar.** Si todos los candidatos
tienen el álbum mal, el mejor sigue ganando y se descarga. Downtify no pregunta
nunca.

#### La decisión

Melora había cogido esa señal de **preferencia** y la había convertido en una
**degradación obligatoria de banda**: álbum distinto → nunca banda Alta →
preguntar siempre. Eso no estaba en el baseline, no se había medido, y era el
4 de 7.

Se retira la degradación. El álbum **sigue puntuando** igual que antes
(`album_match` 10, `album_absent` 5, discrepa 0), así que el candidato del disco
correcto sigue ganando cuando existe; lo que ya no hace es impedir la banda Alta
por sí solo.

Y lo que a Downtify le preocupaba, en Melora lo paran **antes** dos cosas que
Downtify no tiene: el filtro duro de título (§5.3) y el parser de etiquetas de
versión (§2.6), que rechazan el directo, el remix y el karaoke antes de
puntuar. La red del álbum estaba puesta detrás de una mejor.

#### El hueco de pruebas que esto destapó

Retirar la degradación **no hizo fallar ni una prueba**. De las cinco
degradaciones obligatorias que §13.2 lista, solo dos tenían prueba -- «no se ha
verificado el artista» y «no es el audio oficial» --, y las dos existen porque
una auditoría obligó a escribirlas (CR-1 y S1). Las otras tres se podían borrar
del código y la batería seguía verde.

Cerrado con `tests/unit/test_matching_bands.py`: una prueba por degradación, cada
caso con **todo lo demás en coincidencia exacta** para que la degradación que
aparece solo pueda venir de la señal que se estropeó. Verificado borrando cada
una del código: las siete mutaciones se detectan.

#### Sobre la licencia

El owner autorizó pasar a GPL-3 para poder copiar código de Downtify. **No se
ha usado**: el hallazgo salió de leer su comportamiento, que es lo que D-01 ya
permitía, y copiar su fórmula habría empeorado las cosas -- su score es una
distancia en segundos y no da bandas de confianza ni desglose explicable, que es
lo que la invariante 4 exige y lo que M12 necesita para enseñar **por qué** duda.

La autorización queda apuntada como disponible en ADR-0013 por si un milestone
posterior la justifica de verdad. Hoy no hace falta.

### D-110 · «Needs your pick»: qué enseña, qué no, y qué significa elegir (**resuelta el 2026-10-06**)

Discovery de M12 contra los dos prototipos, que son la fuente de verdad visual.

#### Lo que los prototipos ya tienen

Existe en los dos shells, con **el mismo contenido y distinta forma**:

| | Móvil (`Melora App.dc.html`) | Escritorio (`Melora App Desktop.dc.html`) |
|---|---|---|
| Forma | hoja inferior, `sheet: 'matching'` (L1345-1353) | modal centrado de 520 px, `modal: 'matching'` (L1106-1112) |
| Se abre | pulsando descargar en la pista (L1090) | igual (L984) |
| Cerrar | tocando el fondo | fondo **o botón «Cancel»** (L824) |
| Título | «We found several versions» (L1346) | el mismo, `matchTitle` (L883) |
| Subtítulo | «Pick the one you want on your server. Melora downloads only that one.» | el mismo, `matchSub` |
| Al elegir | descarga ya, cierra, toast (L1434) | igual (L1223) |

Las tres filas, literales en los dos: `AC/DC — Official Audio · 320 kbps` →
**98%** verde, `AC/DC — Live at River Plate` → **74%** ámbar,
`AC/DC — Remastered 2020` → **81%** ámbar.

#### Lo que no existe en ninguno de los dos

Lista de pistas pendientes, contador o insignia agregada, candidatos
descartados, «ninguna de éstas», búsqueda manual, posponer, estado vacío, estado
de error. Y el estado `AWAITING` («Needs your pick», morado `#C08BFF`) está
definido en móvil (L913, L1123) pero **ninguna pista mock lo usa nunca** -- el
estado inicial pone `thunder: 'UNAVAILABLE'` (L1038) --, y en escritorio **no
existe**: su mapa de estados acaba en `UNAVAILABLE` (L1016-1023).

#### Las seis decisiones

1. **La confianza se enseña en banda, no en porcentaje.** El prototipo muestra
   98%/74%/81% y **D-33 lo prohíbe**; manda D-33. El porcentaje finge una
   precisión que no existe: los pesos son hipótesis sin calibrar (D-60). El
   propio prototipo ya se contradice pintando 74 y 81 del mismo color cuando 81
   es banda Alta y 74 Media, y sus filas no están ordenadas por puntuación.
   M0 había resuelto esto por su cuenta: `needsPickConfidenceLabel` ya dice
   banda, con el comentario «nunca como un porcentaje exacto».
2. **Se queda efímero: ni bandeja ni contador.** Solo se llega pulsando
   descargar en esa pista, como en el prototipo. El expediente queda guardado en
   el servidor, así que añadir la bandeja después no pierde nada. Riesgo
   aceptado: si se cierra la hoja, nada recuerda que la pista sigue sin
   resolver.
3. **Elegir confirma la identidad; la descarga es M13.** Coincide con §13.3
   punto 5, que ya lo decía: *«La elección resuelve la identidad; la descarga se
   encola después. Resolver identidad y descargar son dos pasos distintos»*. Es
   también lo que M11 dejó preparado, con `record_confirmed_match` separado a
   propósito de guardar el expediente.
4. **«Ninguna de éstas» y un desplegable cerrado con las descartadas y su
   motivo.** §13.3 punto 4 exige lo primero y punto 3 lo segundo, y el prototipo
   no tiene ninguna de las dos. Va cerrado por defecto, así que añade poco al
   diseño; y §5.2 lo necesita, porque una pista bloqueada por palabra negativa
   tiene que seguir siendo elegible a mano.
5. **El subtítulo es `artista — tipo · duración`.** El prototipo pone
   `AC/DC — Official Audio · 320 kbps` y **el bitrate no se sabe hasta
   descargar**: es una propiedad de la adquisición (M13), no del matching. Se
   mantiene la forma exacta y el bitrate se cambia por la duración, que sí se
   sabe y es justo lo que distingue un estudio de un directo o de una versión
   extendida. M0 había puesto el álbum en ese hueco; se corrige, porque el
   estante de vídeos no da álbum nunca y la línea quedaría a medias.
6. **Una tarea de resolución por usuario, de momento.** §13.3 punto 7 dice que
   dos usuarios que piden la misma pista comparten la tarea, y M11 creó una por
   solicitante. Se deja así: es correcto, es lo más seguro para la privacidad
   -- nada puede filtrar que otro usuario pidió lo mismo, que es lo que D-34 y
   D-83 prohíben -- y hoy hay un solo usuario. Compartirla es cambio de esquema
   y necesita su ADR, con esa fuga resuelta antes.

#### Lo que esto deja dicho para después

- La **bandeja** (decisión 2) y la **tarea compartida** (decisión 6) quedan
  aplazadas, no descartadas. Las dos tienen su motivo escrito arriba para que el
  milestone que las retome no vuelva a discutirlo desde cero.
- El estado `AWAITING` del prototipo móvil sigue sin usarse: con la decisión 2,
  nada marca la pista como pendiente. Si al usarlo resulta que hace falta, es la
  bandeja entrando por la puerta de atrás y conviene decidirlo de frente.

### D-109 · Una sesión extraña tiene que poder juzgarse sin adivinar (**resuelta el 2026-10-04**)

Nace de un hallazgo del owner probando M11: encontró en su lista de sesiones
*"unas cuantas sesiones extrañas que me aparecían como desconocidas"*, **supuso**
que eran mías de alguna auditoría y las cerró.

Acertó. Eran dos sesiones creadas con `curl` el 2026-10-03 a las 11:25:29 y
11:25:50, durante la auditoría del break-glass de M5b; `curl` no manda
`device_name` ni `platform`, así que el servidor guardó sus valores por defecto
(`identity/login.py`: `normalize_device_name`, `normalize_platform`). Las revocó
él mismo el 2026-10-04 a las 11:11:57 y 11:11:58, y las dos revocaciones están
en la auditoría con su nombre. Nada estaba roto: la lista solo devuelve sesiones
vivas y no caducadas, y esas dos iban a caducar solas 15 minutos después.

**El problema es que lo supuso.** Para juzgar una sesión solo tenía nombre de
dispositivo, plataforma y fechas (D-28), y la fila se leía `Unknown device` /
`unknown`, que suena a un detalle que falta, no a «quien entró no era la app».

Y la razón de fondo: la auditoría **no registra entradas**. Tiene revocaciones,
borrados, creaciones, break-glass y reutilización de refresh, pero ni un
`auth.login`. Es deliberado -- ADR-0006 §13.1 audita acciones administrativas --
y el owner decidió **no** cambiarlo.

#### Lo que decidió

1. **Etiquetar en la lista las sesiones que no se identificaron.** Solo cliente,
   sin datos nuevos, dentro de D-28. Ya hecho.
2. **Guardar la IP de origen**, usando la puerta que D-28 dejó abierta: *"la IP
   no se persiste como metadato visible de sesión, salvo que en el futuro lo
   justifique una necesidad concreta de seguridad o auditoría"*. Esto es esa
   necesidad concreta, y la enmienda a D-28 es intencionada, no un descuido.
3. **No** auditar los logins y **no** dejarlo como estaba.

#### El texto dice «no se identificó», no «no fue la app»

La app manda nombre y plataforma siempre en Android y Windows
(`SessionController._defaultDeviceName`), así que una fila sin ninguno de los
dos no es ninguno de los dispositivos del owner. Pero un cliente de Melora en
una plataforma sin nombre -- Flutter web, por ejemplo -- mandaría exactamente lo
mismo que `curl`, y con lo que se guarda hoy **no se pueden distinguir**.

Afirmar «no fue la app» sería mentir en un caso que todavía no existe, y marcar
de sospechosa una app legítima es el fallo contrario y peor: enseñaría al owner
a ignorar el aviso. La fila dice `Unidentified sign-in` / `Didn't say what it
was`, y hacen falta **las dos** ausencias para que aparezca.

#### La IP depende de M26, y hoy no serviría de nada

Comprobado, no supuesto: la API ve **`172.18.0.1` en todas las peticiones** --
la pasarela de Docker. El móvil del owner, su PC y mi `curl` llegan con la misma
dirección, porque la API corre en un contenedor y `proxy_headers=False` es una
decisión de seguridad de M2 (hallazgo A3: con `FORWARDED_ALLOW_IPS='*'` se
reescribía `scope["client"]` desde `X-Forwarded-For` sin tocar código). ADR-0010
deja la confianza en un proxy inverso para **M26**, con configuración explícita
del despliegue.

Guardar la IP antes de eso grabaría `172.18.0.1` en las tres sesiones: tendría
el aspecto de una evidencia y no distinguiría nada, que es peor que no tenerla.
Así que la decisión queda tomada y **se implementa en M26**, junto con la
confianza en el proxy, y requiere:

- Enmienda a **D-28** (hoy dice expresamente que la IP no se persiste) y a
  **ADR-0006 §13**.
- Decidir si la IP se le enseña al usuario o solo queda para el Owner: D-34 y
  D-83 empujan en la dirección contraria, y una IP es un dato personal.
- Decidir su retención y qué pasa al eliminar un usuario: la sesión se borra con
  él, pero si la IP llegara a la auditoría entraría en la seudonimización de
  §13.3.

#### Lo que esto enseña

El dato que delataba esas sesiones **ya estaba guardado y ya viajaba al
cliente**. Lo que faltaba era que la pantalla lo dijera de forma que un humano
pudiera decidir. No era un hueco de datos, era un hueco de redacción -- y se
resolvió con una suposición afortunada, que es exactamente el hábito que no
conviene entrenar en quien administra el servidor.

### D-108 · La ruta de rescate por álbum se verifica, en sus dos saltos (**resuelta el 2026-10-03**)

Cierra el punto 6 de `matching-baseline.md` §17. El owner eligió **verificar
artista y duración**, y pidió expresamente que se investigara antes cómo lo hace
Downtify y que el resultado quedara robusto: *"este paso debe de quedar bastante
robusto ya que es el corazón de la app"*.

#### Lo que se encontró leyendo Downtify (GPL-3, solo lectura; D-01)

La etapa E tiene **dos** saltos sin verificar, no uno. `matching-baseline.md`
§3.3 solo documentaba el segundo:

1. **El álbum se acepta comparando solo el título.** `_album_browse_id_from_search`
   construye la consulta con el artista principal, pero al recorrer los
   resultados compara únicamente `_norm_compact_title(r['title'])` contra los
   títulos buscados. **El artista del resultado no se mira nunca.** Un álbum
   homónimo de otro artista -- un tributo, una banda sonora, un disco de versiones
   -- entra entero, y todas sus pistas pasan a ser candidatas.
2. **La pista se elige solo por título.** `_find_match_via_album` recorre la
   lista y devuelve la primera que pasa `_titles_match`. Sin artista, sin
   duración, sin palabras negativas.

Y dos cosas más que no estaban documentadas:

3. **`isAvailable` no se comprueba en esta ruta.** Downtify sí lo mira, pero solo
   en la ruta de playlists (`providers.py`, fila de playlist). La etapa E puede
   devolver una pista que YouTube Music marca como no disponible.
4. **`isExplicit` se guarda pero nunca se compara**, coherente con §10.4.

#### Lo que hace viable la verificación: los datos ya están

El riesgo de pedir "verifica artista y duración" era que costara una llamada por
pista. **No cuesta ninguna.** Confirmado contra la documentación de `ytmusicapi`,
no solo contra el uso que hace Downtify:

- `get_album(...)['tracks'][i]` trae `artists[]` (con `name`), `duration` y
  `duration_seconds`, `videoId`, `trackNumber`, `isExplicit` e `isAvailable`.
- `search(..., filter='albums')[i]` trae `artist` (cadena), `title`, `browseId`,
  `year` e `isExplicit`.

Las dos son exactamente las respuestas que la etapa E ya pide hoy. La
verificación es **gratis en red**.

#### Decisión

La etapa E verifica en los dos saltos, con las **mismas reglas** que el camino
principal -- no con reglas nuevas, para que haya una sola definición de "mismo
artista" y de "duración compatible" en todo el resolvedor:

**Salto 1, aceptar el álbum.** Además de la igualdad estricta de título que ya
hace el baseline, el `artist` del resultado debe pasar el filtro duro de artista
(§5.4). Si el resultado no trae artista, no se acepta por título solo: se sigue
con el siguiente resultado.

**Salto 2, elegir la pista.** Sobre cada pista de la lista:

- filtro duro de artista (§5.4), tomando `artists[]` de la pista y, si viene
  vacía, los del álbum -- en muchos discos de un solo artista las pistas no
  repiten el crédito;
- umbral de duración (§13.1), con los mismos cortes;
- léxico negativo (§5.2), con su condicionalidad y su frontera de palabra;
- `isAvailable is False` descarta.

Y deja de devolverse "la primera que encaja": se puntúan todas las que
sobrevivan y se aplica la selección de §7.3, como en el camino principal.

**Qué pasa con la banda.** §13.2 degradaba obligatoriamente todo lo que viniera
"de la ruta de álbum **sin verificación de artista**". Con la verificación
puesta, esa degradación **deja de aplicarse por el hecho de venir de la etapa
E**: un candidato que ha pasado artista, duración y disponibilidad es tan fiable
como uno del camino principal. Las demás degradaciones siguen valiendo.

**Qué se guarda.** Lo que la verificación rechaza **no se tira**: va a
`discarded_candidates[]` con su motivo, igual que en el camino principal
(§13.3.3). Así M12 puede ofrecerlo como "descartado, por esto", y el usuario
conserva la última palabra. Esto es lo que hace que endurecer no cueste falsos
negativos: lo que se filtra sigue siendo elegible a mano.

#### Por qué esto no contradice a D-60

D-60 dice no cambiar el comportamiento base sin datos. Esto **solo puede
rechazar más**, nunca aceptar algo que el baseline rechazaba, así que no puede
introducir un falso positivo nuevo. Y como lo rechazado se conserva y se puede
elegir a mano, tampoco convierte un acierto del baseline en una pérdida: lo
convierte en una pregunta. Aun así, y como manda §13, **todo esto es
configuración**: existe un modo baseline que apaga las cuatro comprobaciones y
devuelve la etapa E a su forma original, para poder comparar cuando haya corpus
(§15).

### D-119 · El corte de M17: servidor + reproducir mínimo (decidida el 2026-10-12)

**Pregunta.** El plan pone el streaming en M17 y el player en M18
(`implementation-plan.md:129-130`), pero también pone la **prueba real de
códecs** como gate que *bloquea cerrar M17* (`:407`). Eso no se puede cumplir:
oír audio en un dispositivo real exige un decoder, y el decoder llegaba en M18.

**Medido antes de preguntar (2026-10-12):** de M17 no existe **nada**. No hay
ruta de stream ni manejo de `Range`, no hay `MediaTicket` (ADR-0006 §9 lo
especifica y no está implementado), y el cliente no tiene paquete de audio en
`pubspec.yaml`.

**Decisión del owner.** M17 = **servidor + reproducción mínima**:

- ruta de stream con `Range` y `MediaTicket`;
- un camino de reproducción que **suene de verdad**, con el decoder real, sin
  UI de player.

**M18 se redefine** como la *experiencia* del player —cola, seek, miniplayer,
controles de sistema— no como «la reproducción», que pasa a existir ya en M17.

**Por qué este corte y no el limpio por subtree.** Un M17 de servidor puro
dejaría un paquete de prueba consistente en leer cabeceras HTTP, y el owner
prueba **comportamiento visible**; «llegan los bytes» no es algo que pueda
aprobar escuchando. El gate de códecs del plan queda así cumplible dentro de
M17, que es donde el plan lo puso.

**Consecuencia de proceso:** M17 toca los dos subtrees. Con los worktrees
roten en esta máquina (`agent-boundaries.md`), los agentes de código van en
**secuencia**: primero `server-engineer`, después `flutter-client-engineer`.

### D-120 · La transcodificación T2 sale de M17 (decidida el 2026-10-12)

**Decisión del owner.** M17 sirve el fichero tal cual (**T0**) y remuxea cuando
haga falta (**T1**, lossless y en milisegundos). **T2 —re-codificar—, su caché
y su ffmpeg de streaming se van** al milestone donde se construya la
preferencia de calidad de D-72.

**Por qué.** La lista de disparadores de T2 es cerrada (ADR-0008 §4.2) y D-70
mató el disparador 2 —incompatibilidad de códec—, porque AAC-LC es nativo en
Android y en Windows. El **único disparador vivo** es la calidad inferior
pedida por el usuario (D-36, D-72), y eso se midió el 2026-10-12: **no existe
en ninguna parte del código**, ni en servidor ni en cliente — ni ajuste, ni
preferencia, ni UI.

Construir T2 ahora sería construir una ruta que **nada puede ejecutar**, y eso
es exactamente donde M13 enseñó que se esconden los defectos: código que ningún
camino real ejercita.

**Lo que esto NO cambia.** Nada de D-70bis: esa conversión es **ingesta**, no
streaming, y sigue en pie con su receta. Son dos usos de ffmpeg distintos y no
deben confundirse al implementar — uno produce el asset canónico una vez, el
otro produciría un derivado desechable por sesión.

### D-121 · Retirar `playback.use` corta la reproducción en curso (decidida el 2026-10-12)

**De dónde sale.** Al implementar M17 P3, el endpoint de bytes comprueba en
cada petición que la sesión del ticket siga viva, pero **no** vuelve a
comprobar el permiso: `playback.use` sólo se mira al emitir el ticket. Con un
TTL de 6 h, retirarle el permiso a alguien no cortaba nada.

**La asimetría que eso dejaba, y que nadie decidió.** Cerrar sesión o
desactivar la cuenta corta en menos de un segundo (ADR-0006 §9.2), porque se
comprueba por petición. Retirar el permiso no cortaba en seis horas. Salió sola
de que una cosa se comprobaba por petición y la otra no.

**Decisión del owner:** comprobar también el permiso en cada petición de bytes.

**El coste, medido antes de preguntar.** No es un viaje extra a la base: la
consulta de sesión viva **ya se ejecuta en cada petición de rango** —es lo que
sostiene la garantía de «menos de un segundo»— y **ya lee `app_user`**. Los
permisos son el rol (que está en esa misma fila) más las excepciones de su
tabla, así que esto es un `JOIN` más en una consulta que ya corre.

**Lo que se descartó, y por qué.** Bajar el TTL del ticket para estrechar la
ventana: el ADR eligió 6 h por un motivo concreto —que una pista larga con
pausas y reintentos de `Range` no se quede sin autorización a mitad— así que
cambiarlo estropearía algo que funciona para mitigar a medias otra cosa, y la
ventana seguiría existiendo.

### D-122 · Quién manda sobre la animación de «esto está sonando» (decidida el 2026-10-12)

**De dónde sale.** El owner probó M17 y reportó que, al tocar Play, *«la
pequeña animación que está sobre la carátula no se mueve, como si el audio
estuviera pausado o no iniciara»*.

**La causa, medida:** ese indicador tiene **dos mitades con dos fuentes
distintas**, y sólo una era correcta.

| mitad | de dónde sale | resultado |
|---|---|---|
| el velo oscuro sobre la carátula | `item.track.id == playback.currentTrackId`, **local** | aparecía bien |
| las barras del ecualizador | `item.playbackState == playing`, **del wire** | congeladas |

Para el catálogo simulado de M0 las dos funcionan, porque
`catalog_controller.dart:181` **calcula** `playbackState` en vivo a partir del
reproductor local. Para el catálogo del servidor,
`server_catalog_controller.dart:193` lo copia **tal cual del JSON**: es una
foto fija del momento en que se cargó o se sondeó el álbum.

**Y el servidor no puede saberlo.** En v1 el cliente **no informa** al servidor
de lo que está reproduciendo: no existe ese canal. Así que ese campo nunca
pasará a `playing` por haber pulsado Play en este dispositivo, y una animación
que lo espere se queda quieta para siempre.

**Decisión: para la animación de reproducción local, el autoritativo es el
cliente.** `isPlaying` se deriva del reproductor local, igual que ya se derivaba
`nowPlaying`, de modo que las dos mitades del mismo indicador tengan la misma
fuente. Que discreparan es el defecto.

**Lo que esto NO hace:** no quita `playback_state` del contrato ni lo declara
inútil. Es la vista del **servidor**, y tendrá sentido cuando haya un canal de
tiempo real (M19) o estado entre dispositivos. Lo que se corrige es usarlo para
pintar lo que está sonando **aquí y ahora**, que es lo único que el servidor no
puede saber.

**Residuo:** el día que exista ese canal, hay que decidir qué gana si las dos
fuentes discrepan. Hoy no pueden discrepar de forma observable, porque una de
las dos no se actualiza nunca.

### D-123 · Los tooltips de escritorio se sustituyen por etiqueta de accesibilidad (decidida el 2026-10-13)

**De dónde sale.** El fallo del puente de accesibilidad de Windows
(`flutter/flutter#182444`, abierta, sin corrección fusionada) lo disparan los
`Tooltip`: usan `OverlayPortal`, y al desengancharse su nodo el árbol de
Windows queda referenciando algo que ya no existe. Consecuencia documentada: el
árbol se **congela** —un lector de pantalla deja de informar— y hay reportes de
que en **release de Windows puede matar el proceso**.

**Biseca medida con el owner (2026-10-13).** Una build **sin** ningún `Tooltip`
en la shell aguantó cambiar de ventana varias veces, navegar rápido por todos
los menús y navegar **mientras sonaba** una canción: **cero** líneas de
`accessibility_bridge`. La build anterior, con los mismos tooltips **envueltos
en `Semantics(container: true)`**, sí fallaba con esas mismas acciones.

**Dos conclusiones, y la segunda corrige un intento previo:**

1. Los tooltips son el disparador.
2. **Envolverlos no basta.** El apaño que otro proyecto reporta como
   mitigación en producción no funcionó aquí, y eso se midió antes de
   descartarlo.

**Y no estaban en el diseño:** cero `title=` o `tooltip` en
`Melora App Desktop.dc.html`. Los añadimos nosotros, así que quitarlos
**restaura** fidelidad en vez de quitar algo pedido (`flutter-client.md`: la
verdad visual son los dos HTML).

**Decisión del owner:** sustituirlos por `Semantics(label:, button: true)`,
conservando el mismo texto.

**El matiz que hace que no sea un simple borrado.** El `Tooltip` era lo que
daba **nombre accesible** a esos botones de icono: en el volcado cada nodo
llevaba `tooltip: "Shuffle"`, `"Mute"`… Quitarlos a secas dejaría la interfaz
**muda** para un lector de pantalla, cambiando un árbol roto por otro problema
de accesibilidad. Por eso la etiqueta se conserva y por eso hay una prueba que
afirma que cada control mantiene su nombre: si alguien quita la etiqueta junto
con el tooltip, se pone roja.

**Lo que se pierde a propósito:** el cartelito visual al pasar el ratón.

**Residuo:** quedan tooltips **fuera** de la shell de escritorio. No se tocan
en este cambio; habrá que decidir si siguen el mismo camino cuando alguno
vuelva a disparar el defecto.

### D-124 · La posición la manda el controlador, alimentado por el motor (decidida el 2026-10-13)

**Medido antes de preguntar.** Hoy `state/playback_controller.dart` avanza la
posición con un `Timer` propio (`_scheduleTick`, con guarda de generación), y
**tres** sitios la pintan: la barra de escritorio, la pantalla de player y el
miniplayer móvil. El motor de audio, en cambio, **ya expone** `pause()`,
`seek()`, `position` y `playing` (`playback/audio_engine.dart`): lo que no
existe es que nadie se lo pida.

**Decisión del owner:** el controlador sigue siendo la **única** fuente que
lee la interfaz, y su `Timer` simulado se sustituye por lo que informa el
motor.

**Por qué, y no es preferencia estética:** la alternativa —que la interfaz lea
el motor directamente— dejaría **dos fuentes** para el mismo dato. Eso es
exactamente el defecto **D-122** que el owner encontró el 2026-10-12: el velo
de «esto suena» se calculaba localmente y las barras leían el wire, y las dos
mitades del mismo indicador discrepaban. Con audio real esa divergencia se
vuelve un reloj que miente, que es peor que un indicador quieto.

**El matiz que lo hace delicado, y que hay que respetar:** las pistas del
catálogo **simulado de M0** siguen dependiendo del ticker. Así que el
controlador tendrá dos modos —alimentado por el motor cuando la pista es real,
simulado cuando es un mock— y desmontar el ticker a lo bruto rompería las
pantallas que aún viven de los mocks.

### D-125 · El corte de M18: pausa, seek y posición real (decidida el 2026-10-13)

**Entra:** que **pausa**, **seek** y el **reloj** digan la verdad sobre el
audio que de verdad está sonando.

**Queda fuera, y está decidido, no olvidado:**

| Fuera | Por qué | Dónde |
|---|---|---|
| Cola real: siguiente, anterior, pista tras pista | Trae preguntas propias —qué ocurre al terminar una pista, si se precarga la siguiente, qué pasa si falla— y M17 enseñó que cada costura nueva trae sus defectos | M18b o después |
| Controles del sistema: teclas de medios, panel de Windows, notificación de Android | **ADR-0018 §7 declaró sin medir** `audio_service` con los dos motores, y en Android `media_kit` no implementa `setAndroidAudioAttributes()`. Es terreno sin medir y no entra en el mismo corte que lo conocido | Milestone propio |

**Por qué este corte.** Es lo que el owner echó en falta en cuanto probó M17
(*«no funciona la pausa y no puedo adelantar o ir para atrás moviendo su barra
de progreso»*), y es un trozo que **se puede probar escuchando** — el mismo
criterio que hizo útil el corte de M17 (D-119).

### D-126 · El final de pista se escucha, no se calcula; y la duración que se muestra es la medida (decidida el 2026-10-13)

**De dónde sale.** El owner probó M18 y reportó que al terminar una canción
sale el aviso de fallo, la animación sigue y el botón se queda en pausa, *«como
si esperara a otra canción»*.

**Causa, medida.** La app infería el final comparando `posición >= duración`, y
compara contra la duración del **catálogo**, que es más larga que el audio:

| pista | catálogo | audio real | diferencia |
|---|---|---|---|
| Highway to Hell | 209 000 ms | 208 409 ms | 0,6 s |
| Thunderstruck | 302 000 ms | 292 883 ms | **9,1 s** |

Así que la condición **nunca se cumple**: la pista no termina nunca para la
app, el estado sigue en «reproduciendo», y el vigía ve la posición congelada,
la toma por un corte, reintenta y acaba avisando. Los tres síntomas que vio el
owner, de una sola causa.

**Es la tercera vez que muerde el mismo patrón** —dos fuentes para el mismo
dato— después de D-122 (la animación) y del `audio` leído de la capa
equivocada. Esta vez el dato es la **duración**.

**Y la documentación de `just_audio` explica el síntoma del botón:** al llegar
al final, el reproductor **se queda en estado «reproduciendo»** con la barra al
final y sin sonido. O sea que eso no era un defecto del motor, sino su
comportamiento documentado, y la señal correcta existe: `ProcessingState.completed`.

**Decisión, en dos partes:**

1. **El final de pista se escucha.** El motor publica que ha terminado y el
   controlador reacciona a eso, en vez de calcularlo comparando números. La
   propia documentación avisa de que comparar posición con duración es frágil:
   la duración puede ser desconocida o cambiar, y la posición puede pararse
   justo antes.
2. **La duración que se muestra es la medida del fichero**, no la del
   catálogo, cuando hay fichero. Es lo que exige **D-37** —Melora muestra
   datos técnicos reales, nunca prometidos— y sin esto el arreglo del punto 1
   se vería como una canción que se corta nueve segundos antes de acabar.

**Lo que NO se decide aquí:** qué duración mostrar para una pista **sin
descargar**, que no tiene fichero del que medir. Ahí sigue valiendo la del
catálogo, y unificarlo del todo merece su propio corte.

**Cerrada el 2026-10-13**, en tres piezas (commits `c7422d6`, `ec5fbb8`,
`133849c`). Al implementarla apareció una **tercera puerta de entrada al mismo
defecto** que el owner no había visto: con `RepeatMode.one` y pista real, el
final de pista ponía la posición a cero y reiniciaba el reloj **sin pedirle al
motor que volviera a sonar**, así que la app decía «reproduciendo» en silencio.
Alcanzable en dos toques desde la interfaz (`player_screen.dart:469`,
`desktop_playback_bar.dart:205`). Arreglado con `seek(0)` + `resume()` para
pista real; con los mocks de M0 no hay motor al que pedírselo.


### D-127 · Nota, no defecto: la pantalla de búsqueda es atrezo todavía (2026-10-13)

**Lo que vi, y cómo lo interpreté mal.** Midiendo en un emulador Android
encontré que la misma pista, *Thunderstruck (Live)*, muestra **4:52** en la fila
del álbum —la duración del fichero— y **5:02** en la fila de búsqueda y en el
reproductor abierto desde ahí. Lo escribí como la sexta aparición del patrón
«dos fuentes para un dato».

**Corregido por el owner el 2026-10-13:** *«ni hemos tocado aún las búsquedas de
canciones, lo que te estará saliendo es de atrezo»*. La pantalla de búsqueda
**no está implementada contra el servidor**: sus filas se construyen en
`MeloraClient/lib/state/catalog_controller.dart:344` con `buildTrackListItems`
sobre el catálogo simulado de M0. O sea que **el número que muestra no es un
contrato que se pueda incumplir** — es el del fixture.

Que la fila sonara de verdad no lo contradice: el catálogo local mezcla pistas
ficticias con las reales que sí tienen fichero en la pool, y *Thunderstruck* es
una de las reales.

**Y el error de método es mío, no del dato:** mi propia búsqueda me llevó a
`catalog_controller.dart` —el controlador de los mocks de M0— y aun así redacté
el hallazgo como defecto del arreglo de D-126. Tener la evidencia correcta
delante no basta si se la encaja en el patrón que uno viene persiguiendo.

**Lo que queda dicho para cuando la búsqueda se implemente de verdad**, en su
milestone: sus filas deben pasar por el mapeo del servidor y tomar la duración
medida, igual que las del álbum (D-126). Es un requisito de esa pieza, no una
deuda de M18.

### D-128 · Un `play()` colgado con el foco de audio denegado no lo detecta nadie (abierta el 2026-10-13)

**De dónde sale.** La revisión del último commit de M18, leyendo
`just_audio-0.10.6/lib/just_audio.dart:1098-1121`: si
`AudioSession.setActive(true)` devuelve `false` —foco de audio denegado: una
llamada entrante, otra aplicación con foco exclusivo— `just_audio` revierte
`playing` a `false` y **nunca completa** el futuro de `play()`, que así no
resuelve ni rechaza jamás.

**Consecuencia:** ese camino perdió su red. Antes, el límite de 15 s vencía y
acababa en estado `error`. Ahora `_loadAndPlay` devuelve `true`, el vigía se
arma, y su primer tick se da de baja en silencio al ver `!engine.playing`. O
sea: **ningún aviso**, y el estado diciendo que suena. La clase de fallo que
M18 cerró, por una puerta estrecha y dependiente de plataforma.

**El mismo hueco ya existía en `resume()`**
(`MeloraClient/lib/playback/real_audio_playback.dart:244`), y allí es peor
porque ni llega a armar el vigía. O sea que **revertir el commit no elimina la
clase de fallo**, sólo la quita de una de las dos puertas.

**El otro modo de cuelgue sí está cubierto:** si `play()` se cuelga con
`playing == true`, esa bandera se pone antes del primer `await`, así que el
vigía ve la posición congelada, reintenta, y avisa al segundo estancamiento en
unos 10 s.

**Pendiente de decidir:** si la detección debe mirar `engine.playing` en vez de
—o además de— la terminación del futuro. Afecta a `play()` y a `resume()` por
igual, así que es una pieza con su propio análisis.

### D-129 · Una carga lenta deja el reproductor muerto (medido el 2026-10-13, abierta)

**Medido en el emulador Android, con la build final de M18, por el camino real
del álbum del servidor** (no por búsqueda, que es atrezo):

1. Primer toque en la pista en frío: el servidor registra `POST
   /api/v1/media/tickets` **200** y `GET /api/v1/media/audio/...` **200**, y el
   log de Android muestra a ExoPlayer creando su `AudioTrack` **unos 15
   segundos** después del toque. O sea: los bytes llegaron y el audio arrancó,
   pero tarde.
2. Ese retraso **vence el límite de 15 s** de `load+seek`, así que entra el
   camino de fallo. Y con el cambio de hoy un fallo ya no es sólo un aviso:
   pone el estado en **`error`** y llama a `stop()`. El audio que acababa de
   arrancar se para.
3. En `error`, **el botón de play es no-op** por su guardia, así que el
   reproductor queda **muerto**: la barra en 0:00 y pulsar play no hace nada.
   Comprobado dos veces.
4. **Volver a elegir la canción en la lista sí la recupera** y suena, con la
   barra avanzando. Ésa es la única salida.

**Es una regresión del trabajo de hoy**, y de las que no se ven en pruebas: el
límite de 15 s se diseñó cuando un fallo sólo producía un aviso y el audio
seguía sonando. Convertir el fallo en `error` + `stop()` —que era lo correcto
para «el estado no debe mentir»— le dio al límite un poder que no tenía.

**Por qué no lo vio nadie antes.** En Windows nativo la carga es rápida y no se
alcanza el límite; la primera medición de hoy en Android fue con la app ya
caliente. Hace falta una **carga lenta en frío** para reproducirlo, que es
justo lo que un usuario tiene el primer día o con una red mala.

**Tres opciones, y las dos primeras no se excluyen:**

- **(a)** Que el límite no declare fallo cuando la carga **sí está
  progresando**. El límite existe para un `await` colgado (ADR-0018 §3), no
  para una carga lenta que acaba bien.
- **(b)** Que **play reintente** desde `error`. Convierte un reproductor muerto
  en uno recuperable, y es lo que el usuario espera de ese botón. Era ya una
  decisión pendiente del owner por otra vía (el botón muerto); esto la hace
  más necesaria.
- **(c)** Subir el límite. Es el parche flojo: no arregla que un fallo real
  deje el reproductor muerto.

**Relacionada con D-128**, que es el caso simétrico: ahí el fallo **no** se
detecta y el estado miente; aquí se detecta **de más** y mata la reproducción.
Las dos salen del mismo sitio: qué cuenta como «esto no está sonando».

#### D-129, corregida el 2026-10-13: el disparador era el emulador, no el código

El owner avisó de que el emulador **estaba saturado** y creó uno nuevo con 12 GB.
Repetida la medición ahí, por el mismo camino del álbum del servidor:

| | emulador saturado | emulador sano |
|---|---|---|
| toque → audio sonando | **~15 s** | **~2 s** (12:23:24 → 12:23:26) |
| resultado | vence el límite, estado `error`, reproductor muerto | suena, y sigue sonando a los 35 s |

**Así que la cadena sigue siendo real pero el disparador no era representativo.**
Lo que queda en pie de D-129: *si* la carga vence el límite de 15 s, el estado
pasa a `error`, el motor se para y el botón de play queda muerto hasta volver a
elegir la canción. Eso es mecánica del código y se vio dos veces. Lo que ya no
se sostiene es que un usuario lo vaya a encontrar en condiciones normales: con
una máquina sana la carga tarda **2 segundos**, siete veces menos que el límite.

**Baja de prioridad**, por tanto, y se queda como refuerzo pendiente: la opción
(a) —que el límite no declare fallo si la carga está progresando— sigue siendo
lo correcto, y (b) —que play reintente— sigue siendo la red razonable. Ninguna
de las dos es urgente.

**La lección es de método, y es la segunda vez hoy:** medí en una máquina
enferma y atribuí al código lo que era del entorno. La primera fue al revés
—razoné desde la documentación y afirmé un fallo de Android que no existía—.
Las dos veces el error fue el mismo: **no comprobar que el instrumento estaba
sano antes de creerle la medida.**

### D-130 · El reproductor a pantalla completa no veía las pistas reales (cerrada el 2026-10-13)

**Encontrado conduciendo el emulador por el camino real del álbum**, que es lo
que lo destapó: con *Highway to Hell* sonando —comprobado a nivel de sistema,
`dumpsys media.audio_flinger` mostraba la pista activa avanzando de 154,8 a
162,9 s en 8 s reales— al abrir el reproductor a pantalla completa la app decía
**«Nothing is playing right now»**, sin controles. El miniplayer, al mismo
tiempo, mostraba la pista y la barra al 80%.

**Causa:** `lib/features/player/player_screen.dart:50` resolvía la pista **sólo**
contra el catálogo simulado de M0 (`catalog.trackById`), donde una pista del
servidor no está. Idéntico a **D-122**, en ficheros que aquel barrido no
alcanzó: el reproductor móvil, la cola móvil y —encontrado por el agente— el
**panel de cola de escritorio**. D-122 cubrió el miniplayer, `DesktopPlaybackBar`
y `DesktopNowPlayingPanel`, y ahí se quedó.

**Arreglado** con el patrón de D-122 (`playback.track` primero, catálogo
simulado como respaldo) en los tres ficheros, con pruebas de regresión que usan
una pista que el catálogo simulado nunca conoce. **Verificado en dispositivo:**
el reproductor grande muestra pista, controles y barra en 0:24 / **3:28** (la
duración medida), y arrastrar la barra salta a 1:49 con el audio siguiendo
activo.

**Por qué no salió en la prueba del owner:** la hizo en **Windows**, cuya barra
inferior sí estaba arreglada. El reproductor grande de Android estaba vacío para
toda pista real, y ahí viven la barra grande, repetición, aleatorio y
siguiente/anterior.

**Séptima aparición del patrón de las dos fuentes**, y la que mejor enseña algo:
un arreglo por enumeración de ficheros deja los que nadie enumeró. Las seis
anteriores se cazaron leyendo código; **ésta hizo falta conducir la aplicación
de verdad.**

### D-131 · El retardo al reproducir y al buscar no es del servidor (medido el 2026-10-13, aparcada por el owner)

**De dónde sale.** El owner, probando en Android: *«noto como un pequeño delay
de medio segundo a dos segundos… se nota más cuando le das a play… y lo mismo
cuando muevo su barra de duración… me sorprende que tenga tanto delay si el
servidor y el emulador están en la misma máquina… no noto ese delay en la
versión de Windows»*.

**Medido contra la API corriendo, desde la máquina y sin el emulador en medio:**

| operación | mediana |
|---|---|
| `POST /api/v1/media/tickets` | **25 ms** |
| `HEAD` del endpoint de bytes | 5 ms |
| `GET` con `Range` en medio del fichero (lo que hace un seek) | **15,6 ms** |
| `GET` con `Range` desde 0 (lo que hace un play) | 5 ms |
| `GET` del fichero entero, 3 372 205 bytes | 8,8 ms |

**Conclusión: el servidor aporta ~40 ms de los 500–2000 que él percibe.** Y el
troceado por rangos **funciona**: el log muestra `206 Partial Content` en cada
seek, así que mover la barra **no** reinicia la descarga —ésa era mi sospecha y
era falsa—.

**Lo que sí es nuestro, y queda apuntado sin arreglar por decisión del owner:**
`RealAudioPlayback.play()` pasa `seekTo: Duration.zero` y `_runLoadSequence`
hace siempre `load` → `seek(seekTo)` → `play`
(`MeloraClient/lib/playback/real_audio_playback.dart:198` y `:475-487`). Ese
`seek(0)` es **redundante en un arranque desde cero** —la pista recién cargada
ya está en 0 en los dos motores— y en ExoPlayer cuesta un ciclo de rebuffer.
Existe porque al **recargar** los dos motores difieren (ADR-0018 §6: `media_kit`
reinicia a 0, ExoPlayer conserva), lo cual sigue siendo cierto **para una
recarga**, no para un arranque.

**Decisión del owner (2026-10-13):** *«deja por ahora el seek(0), pero apúntalo,
cuando pruebe la app en un dispositivo real si sigue teniendo mucho delay
tendremos que volver a revisarlo»*.

**Lo que falta por medir cuando se retome:** cuánto del retardo es el `seek(0)`,
cuánto es el `prepare` de ExoPlayer y su buffer por omisión, y cuánto es el
emulador. En Windows no se percibe, y ahí el motor es `media_kit`/mpv, que
buferiza de otra forma — así que **la comparación Windows/Android no aísla
nuestro código**, sólo dice que los dos motores se comportan distinto.

### D-132 · El interceptor pone el Bearer sin comprobar a qué host (abierto el 2026-10-13)

**De dónde sale.** La auditoría de seguridad de los dos cambios de producto del
2026-10-13, como hallazgo lateral y **anterior** a ellos.

`MeloraClient/lib/data/api/session_interceptor.dart:141-144` añade
`Authorization: Bearer <token>` **sin comprobar el host de destino**. Por sí
solo no es explotable: el `Dio` de sesión se construye apuntando al servidor
elegido. Lo que lo hace alcanzable es un `baseUrl` rancio en el motor de audio:

`MeloraClient/lib/playback/real_audio_playback.dart:598-603` — el reintento del
vigía remina el ticket con `baseUrl: _baseUrl!`, **el del tramo viejo**. Y
`changeServer()` (`session_controller.dart:776-783`) comparte
`_clearUserScopedState`, que hasta hoy no paraba el motor, así que `_baseUrl`
podía quedar apuntando al **servidor anterior**. Si el usuario, ya en otro
servidor, reanudaba el asset rancio y el vigía detectaba estancamiento, el mint
salía contra el host viejo **con el token del usuario actual**.

**Etiquetado sospecha** por el auditor: precondiciones largas y todas previas.
**La parte alcanzable la cierra el arreglo del logout** (parar el motor en
`_clearUserScopedState` deja `_baseUrl` en nulo), que es lo que se hizo el mismo
día.

**Lo que queda abierto, y es lo que da nombre a esta ficha:** que el interceptor
ponga la credencial **sin lista blanca de host**. Hoy nadie lo puede explotar,
pero es una propiedad del interceptor, no del motor de audio, y cualquier
`baseUrl` rancio futuro la vuelve a abrir. Conviene decidir si el interceptor
debe negarse a firmar peticiones a un host que no sea el de la sesión.

### D-133 · Pausar mientras una carga está en vuelo no la cancela (abierto el 2026-10-13)

**Sospecha**, señalada por la revisión y por la auditoría de forma independiente,
y **anterior** al trabajo de hoy.

`RealAudioPlayback.play()` fija `_assetId` **síncronamente**, así que durante la
ventana de carga `_engineHasRealAudioLoaded` ya es `true`. Si el usuario pulsa
pausa ahí, el controlador manda `_engine.pause()` pero **no** invalida la
generación de `RealAudioPlayback`, así que el `_runLoadSequence` en vuelo llega
igualmente a su `play()` y arranca el audio **con la interfaz diciendo
«pausado»**.

Lo mismo con un `seek` durante la carga: se aplica, luego la secuencia lo
sobrescribe con su propio seek, y además deja `_lastKnownPosition` alto, lo que
provoca una falsa alarma del vigía en el primer tick y una recarga de
«recuperación».

**Es idéntico en la primera reproducción y en el reintento**, así que el
reintento no introdujo una mentira nueva: reusa la que ya había y sólo ensancha
la ventana en la que se alcanza. Vecino de **D-128** — las dos son la misma
pregunta sin contestar: **qué cuenta como «esto no está sonando»**, y quién
tiene autoridad para decirlo.

### D-134 · Si la pausa del motor falla, el audio se queda sin interruptor (abierto el 2026-10-13)

**Sospecha, severidad baja, anterior al trabajo de hoy.** La encontró la
auditoría al verificar el arreglo del logout.

`RealAudioPlayback.stop()` hace **síncrono** todo lo importante —borra
`_assetId`, `_baseUrl`, invalida la generación— y deja en vuelo sólo
`await _engine.pause()`. Eso es exactamente lo que hace el arreglo del logout
seguro, pero tiene una consecuencia: **si ese `pause()` rechaza** (una
`PlatformException` del motor nativo), el audio **sigue sonando y ya nada puede
pararlo**, porque `_assetId` es nulo y entonces `pause`, `resume` y `stop` son
no-op para siempre. Sólo cerrar la aplicación lo calla. Y el futuro, lanzado con
`unawaited`, va al manejador de la zona sin `catchError`.

**No es de este commit:** es propiedad de llamar a `stop()` sin esperarlo, y es
idéntica en `playback_controller.dart:296`, donde ya estaba.

**Dos remedios posibles**, los dos acotados: que `stop()` no borre `_assetId`
hasta que el `pause()` haya resuelto, o un `catchError` que reintente o avise.
El primero cambia la propiedad que hace seguro el logout, así que habría que
medir las dos cosas juntas.

**Pariente de D-128 y D-133.** Las tres son la misma pregunta sin contestar:
**quién tiene autoridad para decir que algo no está sonando**, y qué pasa cuando
la orden de callar se pierde.

### D-135 · Tocar una pista no establece la cola (medido el 2026-10-13, abierta)

**De dónde sale.** El owner, probando los puntos 4 y 6 del paquete de M18:
con *Highway to Hell* sonando, la pantalla de cola dice **«Your queue is
empty»** — en Android y en Windows.

**No es un defecto del arreglo de D-130, y mi punto de prueba estaba mal
planteado.** La cola está vacía **de verdad**: `QueueController.setQueue` se
llama desde **dos** sitios en todo `lib/` —`playAll`
(`MeloraClient/lib/features/detail/detail_scaffold.dart:624`, el botón grande
del álbum) y el historial de la home de escritorio
(`features/home/desktop_home_screen.dart:253`)— y **tocar una fila concreta no
pasa por ninguno**: va `handleTrackAction` → `requestPlay` → `playTrack`, que no
toca el controlador de cola.

Lo que D-130 arregló sigue siendo correcto y sigue hacienda falta: que **cuando**
la cola tenga la pista, la cabecera «sonando ahora» la reconozca aunque venga
del servidor y no del catálogo simulado. Lo que pasa es que hoy ese caso es casi
inalcanzable, y por una coincidencia desafortunada:

**Los dos huecos se combinan.** El único camino que **llena** la cola es el Play
grande del álbum, que **no arranca el motor** (hueco conocido). El único que
**suena** es tocar la fila, que **no llena** la cola. Así que no hay forma de
tener a la vez cola y audio.

**Qué falta decidir.** Si tocar una pista debe establecer la cola con su lista
como contexto —el álbum o la playlist desde la que se tocó, con esa pista como
actual—. Eso es lo que el propio código llama «playing from», y es lo que daría
sentido a siguiente/anterior.

**Y qué NO decide esto:** encadenar al terminar sigue siendo **D-125** y sigue
fuera. Establecer la cola y encadenar son dos cosas distintas: la primera es
contexto para los controles que el usuario pulsa; la segunda es reproducción
automática.

**Relación con la asimetría del arranque.** Que el Play grande no suene se
arregla con la pieza que ya existe desde hoy: `playRealAudioForAsset`, el sitio
único al que puede llamar cualquier disparador. Conviene decidir las dos juntas,
porque comparten la misma costura.

#### D-135, ampliada: «siguiente» sin nada siguiente borra el reproductor

El owner, aclarando qué botón pulsó —el de la derecha del play/pausa en el
reproductor grande—: al pulsarlo con una pista sonando y la cola vacía, sale la
pantalla de **«nada que reproducir»**.

**Es el camino diseñado hoy**, y el punto 3 del paquete sí pasó en lo que
verificaba: el audio viejo **se calló**, que era el defecto alto de M18. Lo que
falla es dónde queda la interfaz después: `next()` → `_advanceQueue` → sin
siguiente → `_finishWithNothingToChain(firedByTrackEnd: false)` → `stop()`, y
`stop()` borra `track` y `currentTrackId`.

**Y es un error de criterio mío al diseñar el arreglo del final de pista.**
Distinguí «se acabó sola» de «el usuario la paró» y mandé las acciones
explícitas a `stop()`. Pero **pulsar «siguiente» no es pedir que se pare**: es
pedir otra canción. Que no haya otra no convierte la petición en «para y
olvídalo».

**Tres opciones, y la tercera es la que recomiendo:**

- **(a)** Que «siguiente» sin nada siguiente **no haga nada** (o que el botón se
  vea deshabilitado). Honesto, y el menos trabajo.
- **(b)** Que deje la pista **en pantalla, pausada**, igual que el final natural.
  Reusa `_pauseAtNaturalEnd` y es coherente con lo que el owner ya aprobó para
  el final.
- **(c)** **Arreglar la causa:** que tocar una pista **establezca la cola** de su
  lista, con lo que «siguiente» pasa a tener a dónde ir y el caso raro casi
  desaparece. Las opciones (a) o (b) siguen hacienda falta como red para el
  último elemento de la cola.

`stop()` sigue siendo lo correcto para **parar** de verdad, que es lo que hace
el botón de parar y lo que hace cerrar sesión. El problema no es `stop()`: es
quién lo llama.

#### D-135, decidida el 2026-10-13 por el owner

**La cola vacía no es un defecto.** Palabras suyas: *«si no estoy reproduciendo
una playlist o un disco me parece normal que no haya músicas en cola»*. Así que
**se descarta** llenar la cola al tocar una pista, que era mi recomendación. El
estado actual queda **aceptado**, no como deuda.

**Lo que sí cambia:** *«si no hay ninguna música en la cola los botones de
siguiente y para atrás no deberían de hacer nada, se muestran pero no hacen
nada si no hay una música en la posición de adelante o atrás»*. Y lo extendió él
mismo a los bordes: *«esto también cuenta si es la primera música o la última de
una playlist o disco»*.

O sea: **los dos botones son inertes cuando no hay pista en esa dirección**, en
vez de llamar a `stop()` y borrar el reproductor. `RepeatMode.all` sigue dando
la vuelta, porque con repetir-todo la última pista **sí** tiene siguiente.

**Y una pregunta que él dejó abierta a propósito**, y que no se inventa:
*«ten en cuenta que esto no es así si está activo la reproducción aleatoria pero
eso no sé si es para más adelante»*. Con aleatorio activo espera otra cosa, pero
no definió qué. Queda **sin decidir**, y el comportamiento del aleatorio se deja
exactamente como está hasta que él lo fije. Pendiente de medir qué hace hoy
—si barajar cambia el orden de la cola y por tanto si al final de la cola
barajada hay o no siguiente— para poder preguntárselo con datos y no con
suposiciones.

**Lo que esto corrige de mi parte:** yo había metido la cola vacía, el botón que
borra el reproductor y el Play grande que no suena en un mismo paquete,
recomendando arreglarlos juntos. El owner separó bien: de los tres, sólo uno era
un defecto para él.

### D-136 · La cola del móvil descarta en silencio las pistas que el catálogo simulado no conoce (2026-10-13, abierta)

**Hallazgo colateral** de un agente, no pedido, y cambia el valor de media pieza.

`CatalogController.buildTrackListItems` —que la pantalla de cola del móvil usa
vía `_upNextItems`— **descarta en silencio** (`continue`) cualquier `trackId`
que no esté en el catálogo **simulado** de M0. Consecuencia: **una pista real
metida en la cola desde un álbum del servidor nunca aparece como fila en «Next
up» del móvil**. No es que no suene: es que **no se puede ni tocar**.

`desktop_queue_panel.dart` **no** tiene ese problema: no filtra, pinta la fila
con `track: null` y cae al respaldo.

**Por qué importa ahora.** El 2026-10-13 se arregló que tocar una fila de la
cola arranque el audio, en las dos plataformas. En escritorio eso es
alcanzable; **en el móvil, hoy, no**, porque la fila no existe. El arreglo es
correcto y necesario, pero su mitad móvil **está latente hasta que se resuelva
esto**.

**Y es el mismo patrón que D-130**, que costó encontrar: una pantalla que
resuelve pistas contra el catálogo simulado y se queda muda ante las del
servidor. La diferencia es que D-130 pintaba un estado vacío y esto **no pinta
nada**, que es más difícil de ver.

**Qué falta decidir:** si `buildTrackListItems` debe aceptar pistas que no estén
en el catálogo simulado —construyendo la fila con lo que la cola ya sabe, que
desde hoy incluye la `Track` entera— o si la cola del móvil debe dejar de pasar
por ese constructor. Lo segundo se parece a lo que ya se hizo en las pantallas
de D-130.

#### D-136, corregida el 2026-10-13: el panel de escritorio está igual de roto, por otro mecanismo

La ficha decía: *«`desktop_queue_panel.dart` **no** tiene ese problema: no
filtra, pinta la fila con `track: null` y cae al respaldo»*. **Es falso, y lo
escribí yo fiándome de lo que afirmó un agente sin comprobarlo.**

Medido por la revisión: `_QueueRow.build` hace
`if (value == null) return const SizedBox.shrink();`
(`lib/features/shell/desktop_queue_panel.dart:235`), y `track` sale de
`catalog.trackById(...)`, que es **sólo** el catálogo simulado. Una pista del
servidor da `null` ⇒ **fila de altura cero, sin área de toque**. **No hay
respaldo**: no pinta nada.

Así que **las dos mitades están latentes**, no sólo la móvil: en el móvil la
fila **no existe** (se descarta en `buildTrackListItems`), en escritorio
**existe pero es invisible**. El segundo caso es más engañoso, porque el
contador y el botón «Clear» sí aparecen — que es exactamente lo que el owner
vio: *«me aparece como Next up Back in Black»* (en realidad la tarjeta de
«Playing from») y ninguna fila de la pista siguiente.

**Y las pruebas nuevas de esa zona no lo habrían pillado**, porque usan un id
que **sí** está en el catálogo simulado con un `assetId` sintético: validan el
**cableado**, no la **alcanzabilidad**. Es una distinción que conviene retener:
una prueba puede confirmar que el cable está puesto y no decir nada de que
alguien pueda llegar a tirar de él.

### D-137 · Al terminar una pista con cola detrás, el estado dice «sonando» sin sonar (2026-10-13, bloqueante)

**Encontrado por la revisión**, confirmado leyendo la cadena completa, y es el
mismo síntoma que el owner ya había reportado por otra puerta.

Al terminar una pista real con otra en la cola, `_handleTrackEnded` →
`_advanceQueue(firedByTrackEnd: true)` → `playTrack(nextId, track: nextTrack)`.
D-125 se respeta —**no se arranca audio**— pero `playTrack` deja
`PlaybackState.playing`, `position: 0` y, desde el cambio de hoy, **la duración
real**. Y como ahora `state.track != null`, el tick deja de simular y lee la
posición del motor, que sin pista cargada devuelve cero.

**Qué ve el usuario:** la pista siguiente con **título y duración correctos**,
el botón en **pausa** (o sea «sonando») y el reloj **clavado en 0:00**. Y
pulsar play **no hace nada**: `togglePlayPause` va por la rama normal y pide
`resume()` a un motor que no tiene nada cargado; el estado no es `error`, así
que tampoco entra el reintento.

**Es el mismo defecto que el owner describió del Play grande** —*«parece que sí
pero no»*— y el trabajo de hoy lo hizo **más creíble**, porque antes la pista
siguiente entraba sin título ni duración y se notaba que algo faltaba.

**Tres salidas, y la tercera es decisión de producto:**

- **(a)** Al final natural con pista real, **no avanzar**: quedarse en la pista
  terminada, pausada, igual que cuando no hay nada detrás
  (`_pauseAtNaturalEnd`). Es lo más fiel a D-125 y lo más uniforme.
- **(b)** Avanzar pero dejar el estado en **`paused`**, y que pulsar play
  **cargue** la pista nueva (hoy sólo haría `resume()` sobre un motor vacío).
- **(c)** Lo que queda por decidir: **`RepeatMode.all`**. Hoy «repetir una»
  **sí** reanuda sola al acabar —el owner lo verificó y le pareció bien— pero
  «repetir todo» no encadenaría. Las dos son órdenes explícitas del usuario de
  «sigue sonando», así que tratarlas distinto es incoherente. **Pendiente de
  que el owner lo fije.**

El camino de los **mocks de M0 encadena por diseño y tiene prueba**, así que
cualquier arreglo tiene que acotarse a pista real.

### D-138 · Encadenar al terminar: decidido. Y la cola son dos listas, no una (2026-10-13)

**Decisión del owner, que revierte D-125:** al terminar una canción con otra en
la cola, **sigue sonando la siguiente**. D-125 («no encadenar») se fijó cuando
el audio real aún no estaba montado y su motivo era de alcance, no de producto;
el owner lo ha cambiado al verlo funcionando.

**Y una pregunta de modelo que salió al confirmar cómo lo hace Spotify**, a
petición suya. Spotify maneja **dos listas**, no una:

| lista | qué es | comportamiento |
|---|---|---|
| **«Next in queue»** | lo que el usuario añade a mano con *Add to queue* | se consume una vez y desaparece; **el aleatorio no la toca** |
| **«Next from \<álbum\>»** | el resto del álbum o playlist que está sonando | es el **contexto**; el aleatorio sí lo baraja |

Y el Play de un álbum lo reproduce **entero**, en orden si el aleatorio está
apagado, pasando el álbum a ser el contexto.

**Melora tiene una sola cola, y la interfaz insinúa las dos.** El hueco vacío de
la cola móvil dice literalmente *«Nothing queued — Use Add to queue on any song
to line it up here»*, o sea que está escrito para la **primera** lista; pero el
panel de escritorio lista en «Next up» la **segunda**, las pistas del álbum. Dos
pantallas con dos significados de la misma palabra, y **ninguna muestra hoy en
el móvil lo que queda del álbum**.

**Eso reencuadra D-136:** lo registré como «la cola del móvil descarta filas».
Es verdad a nivel de código, pero la pregunta de fondo es **qué lista debería
estar mostrando esa pantalla**. Arreglar el pintado sin decidir eso deja la
palabra «Next up» significando dos cosas según la pantalla.

**Queda por decidir** si Melora adopta el modelo de dos listas —y entonces
`QueueController` necesita separarlas, con el aleatorio aplicándose sólo al
contexto— o si se queda con una y se unifica el texto y el significado en las
dos pantallas. **No se decide hoy:** hoy entra encadenar, que es lo que el owner
pidió, y el pintado de las filas, que ya está en marcha.

Fuentes consultadas: `support.spotify.com/us/article/shuffle-play/`,
`support.spotify.com/mt/article/now-playing/`, androidcentral.com sobre el
sub-queue de *Add to queue*, y el hilo de la comunidad de Spotify donde un
desarrollador observa el cambio de etiqueta «Next in queue» → «Next From».

#### D-138, dato nuevo: el prototipo no cubre las dos listas, y el texto actual se inventó

Leídos los prototipos (`docs/discovery/queue-screen-prototype.md`), **no cubren
el modelo de dos listas**: tienen tres bloques verticales —`Now playing`,
`Next up` y la tarjeta `Playing from`— pero **una sola lista de pistas**, sin
marca de origen por fila. Y **no existe el gesto «Add to queue» en ningún
prototipo** (cero resultados en los dos ficheros), que es precisamente el gesto
que crea la distinción. Por eso nunca tuvieron que representarla.

**Así que partir «Next up» en dos es decisión nueva de producto, no una copia
1:1.** Eso cambia el encuadre: el proyecto exige fidelidad al prototipo, y aquí
el prototipo no manda porque no dice nada.

**Y una desviación medida, que explica la confusión del owner.** El hueco vacío:

| | texto |
|---|---|
| prototipo móvil | *«Melora will keep playing from Rock Classics when this track ends.»* |
| prototipo escritorio | *«Melora keeps playing from Rock Classics when this track ends.»* |
| **implementado** (`app_strings.dart:740`) | *«Use Add to queue on any song to line it up here.»* |

El texto implementado **no sale del diseño**: se escribió al implementar, y habla
de una cola manual que el prototipo nunca tuvo. Es lo que hizo que la captura
del owner pareciera decir «no hay nada en cola» cuando lo que faltaba era pintar
las filas del contexto.

**Y el texto del prototipo ya asumía encadenar:** *«Melora **seguirá** con Rock
Classics cuando acabe esta pista»*. O sea que la decisión del owner de hoy
—encadenar— **no cambia el rumbo del diseño: lo recupera**. Lo que se desvió fue
la implementación, en el texto y en el comportamiento (D-125, que se fijó por
alcance).

**Un conflicto concreto que el diseño nuevo tiene que resolver**, y que el
prototipo no tiene porque le falta el encabezado: si se pone una sección
«Next from Rock Classics», **la tarjeta `Playing from` de abajo repite el mismo
nombre**. Hay que decidir si la tarjeta se mantiene, se integra como encabezado,
o desaparece.

**Lo reutilizable sin inventar nada** (literales ya existentes en los dos
prototipos): `Queue/Cola`, `Clear/Vaciar`, `Now playing/Reproduciendo`,
`Next up/A continuación`, `Playing from/Suena desde`, `Nothing queued/La cola
está vacía`, `Open/Abrir`. Más la posición de `Clear`, que **difiere entre
shells a propósito**: en móvil va en la cabecera de la pantalla, en escritorio
en la fila del encabezado `Next up`.

### D-139 · El encadenado puede girar en bucle, y minar tickets no tiene límite de tasa (2026-10-13, abierta)

**De la auditoría de seguridad del encadenado.** Veredicto general PASS; esto es
lo único que cambia de naturaleza.

**El ritmo de la cadena lo fija el motor, no el usuario, y nada lo acota.**
`_handleTrackEnded` **no mira cuánto audio sonó de verdad** antes del final, y
`_handleRealTrackEnded` sólo exige `playbackState == playing`. Si un asset carga
bien pero el motor emite «terminada» casi al instante —fichero de duración ~0,
pista truncada— con **repetir-todo** el bucle es: ticket → cargar → terminada →
ticket… **a velocidad de red, indefinidamente y sin que nadie toque nada**.

**Antes de revertir D-125 este bucle no podía existir**, porque el final de
pista cortaba la cadena.

| pieza | estado |
|---|---|
| que no haya límite ninguno, ni cliente ni servidor | **confirmado** |
| que `POST /api/v1/media/tickets` **no tenga regla de tasa** — es el único endpoint de capacidad sin ella | **confirmado** (las reglas cubren handshake, `/healthz`, login, reauth, refresh y `/me/sessions`) |
| que el motor emita «terminada» inmediata para un asset de duración ~0 | **sospecha, no medida** |

**Severidad baja y auto-infligida:** el bucle lo sufre la propia cuenta, el
asset tiene que estar en su cola, la pista es del catálogo compartido y el
ticket no gana alcance. El coste por iteración son 25 ms de servidor, una línea
de log y una ida y vuelta de red.

**Dos remedios, cualquiera basta:**

- **(a) Cliente:** romper la cadena cuando el final llega **sin que la posición
  del motor haya avanzado** de forma apreciable. El dato ya existe
  (`RealAudioPlayback._lastKnownPosition`) y es el mismo criterio que usa el
  vigía. Protege además de un caso real y no sólo del degenerado: un fichero
  corrupto o truncado haría girar la cadena.
- **(b) Servidor:** una regla de tasa por cuenta sobre `POST /media/tickets`.

**Y un cambio de carácter del registro, que no es vulnerabilidad pero conviene
tener escrito:** la línea de acceso del servidor pasa a describir **hábitos de
escucha** —una marca de tiempo por canción, con IP— donde antes describía
interacciones. Son datos del propio usuario en su propio servidor autoalojado y
el `asset_id` viaja en el cuerpo, que no se registra. Para un oyente continuo
son ~20 líneas por hora; es rotación, no filtración.

**Lo que la auditoría confirmó que NO cambia:** misma sesión, mismas guardas y
literalmente la misma función que la pulsación; la URL firmada sigue sin
aparecer en ningún log —y no por suerte, sino porque el filtro de redacción
tapa `ticket=` para **cualquier** ruta antes de cualquier formateador—; y la
cadena **muere al cerrar sesión** por dos cierres independientes: `stop()` corre
antes de invalidar, y una petición ya en vuelo no puede llegar a sonar porque al
volver comprueba la generación.

### D-140 · Al fallar una pista, el reproductor se queda en ella y no salta (2026-10-14, decidida)

**Decisión del owner**, tomada con la investigación de
`docs/discovery/failed-track-playback-ux.md` delante. Eran dos preguntas
distintas y se contestaron por separado:

1. **Cuando una pista falla y hay otra después en la cola: se queda en ella.**
   No salta a la siguiente, en ningún modo de repetición. Reintenta la misma
   —acotado por el mismo tope de 3 fallos consecutivos— y al agotarlo queda
   parada en esa pista; pulsar play la reintenta. Es lo que ya hacía
   **repetir-una**; ahora lo hacen también repetir-todo y repetir apagado.
2. **Cómo se ve parada: como una pausa normal**, igual que hoy — solo el aviso
   pasajero. **No** se añade un estado de error visible en el reproductor.

**Lo que respalda la primera:** la única fuente oficial encontrada es la guía
de `MediaSession` de Android, que pide mantener el estado de error **mientras
el error bloquee la reproducción**, y reserva el aviso de una sola vez para
errores en los que la reproducción **sigue**. Con dos límites dichos: es la API
antigua, marcada como «ya no se actualiza», y es una regla para la interfaz
del sistema (pantalla de bloqueo, coche), no una guía de diseño del
reproductor de una app. Ninguna app de *streaming* documenta oficialmente su
comportamiento; lo demás es de foros.

**Lo que hace caer la decisión anterior:** saltar a la siguiente se justificó
en su día como *«como hacen las apps de streaming»* (`docs/improvements.md`,
bloque 2). **La investigación no encuentra ninguna fuente para eso**, y es
precisamente lo que más denuncian como avería los usuarios de Spotify en los
foros. Era una afirmación mía que no se sostenía.

**Lo que no cambia:** el tope de 3 sigue acotando igual —hoy un fallo con
repetir apagado gastaba hasta tres pistas distintas; ahora son tres intentos
sobre la misma, el mismo número de peticiones—, el encadenado **al terminar**
una pista no se toca, y la segunda pregunta deja el aspecto como estaba.

**Consecuencias conocidas, dichas para que no sorprendan:**

- **El reintento empieza desde 0:00.** `_retryCurrentTrack` pasa por
  `playTrack(position: zero)`, así que una pista que se estanca en el minuto 3
  y agota las **tres recargas del vigía** —que sí retoman en el punto de
  estancamiento— reintenta **desde el principio**. Repetir-una ya lo hacía y
  una revisión lo dio por defendible; D-140 lo extiende a todos los modos.
  **Retomar en el punto de estancamiento** en el reintento del controlador
  sería una mejora aparte, si el owner la quiere.
- **El residuo de la pista truncada por encima de los 30 s pasa ahora en todos
  los modos** (`docs/improvements.md`, bloque 17): antes solo con repetir-una,
  porque con repetir apagado el fallo saltaba a otra pista. Mismo ritmo, mismo
  audio audible en cada giro y mismo tope por generación; cambia el alcance.

### D-141 · M7: la entrada Catalogue se mantiene junto a la búsqueda (2026-10-14, decidida)

**Decisión del owner** (Q1 de `docs/specifications/m7-search.md`). El plan
(`implementation-plan.md` §8 punto 3) decía que en M7 la entrada **Catalogue**
de la Biblioteca se sustituía por la búsqueda. Pero hoy es **la única forma de
ver qué hay en el servidor** —artista → álbum → pistas—, y la búsqueda solo
encuentra lo que uno sabe escribir. **Se mantienen las dos** en M7, y Catalogue
se retira cuando **M8** traiga la biblioteca real. Es un ajuste al plan,
anotado en él.

### D-142 · M7: pulsar Download en un resultado externo confirma su identidad (2026-10-14, decidida; exige ADR)

**Decisión del owner** (Q6). M13 exige identidad confirmada (ADR-0005 §3) y un
resultado de YouTube Music no la tiene. Elegir un resultado concreto
**confirma** su `video_id` como grabación de una pista nueva del catálogo
compartido, por analogía con elegir en «Needs your pick» (D-33), **sin pasar
por el scoring de M11**. Si ese `video_id` ya está mapeado, se reutiliza la
pista existente.

**Consecuencia dicha al owner antes de decidir:** un clic de un usuario
confirma una identidad **en el catálogo compartido, para todos**. Un clic
equivocado deja la versión equivocada para todos.

**Exige un ADR** —enmienda a ADR-0001 §5 o ADR-0005 §3, o uno nuevo— escrito y
revisado **antes** de la pieza P6. Ningún agente de código toca P6 hasta que
exista.

### D-143 · M7: los resultados van sin carátula (2026-10-14, decidida)

**Decisión del owner** (Q8). M7 muestra el **placeholder** —degradado e
iniciales—, que es **exactamente lo que dibuja el prototipo** (CAP-123), así que
la fidelidad 1:1 se cumple. El sistema de artwork de D-41 va en su propio
milestone, porque lo necesita todo el catálogo y no solo la búsqueda.

### D-144 · M7 se entrega de una vez (2026-10-14, decidida)

**Decisión del owner.** Se le ofreció partir M7 en dos —primero la búsqueda con
Download desactivado, después Download con su ADR—, y prefirió **una sola
entrega**, con Download incluido.

**Y una decisión técnica, tomada por el orquestador y no por el owner** (Q9):
la búsqueda en el catálogo local usa **`pg_trgm` con índice GIN** sobre las
columnas normalizadas. `pg_trgm` y `unaccent` ya están instaladas (migración
`0001`) y decididas en ADR-0004, así que **no hace falta ADR nuevo**.
`tsvector` se descartó: no está en ADR-0004 y para títulos cortos aporta poco
frente a los trigramas.

### D-145 · M7: los chips Songs, Artists y Albums, como Spotify (2026-10-14, decidida)

**Decisión del owner** (Q2), con `docs/discovery/search-ux-research.md` delante.
Se sigue la estructura de Spotify: **«All»** con un resultado destacado y
secciones por tipo, y los chips **acotan** a un solo tipo. Entran los **tres
tipos** en M7.

**Coste aceptado, dicho antes de decidir:** el proveedor no tiene
`search_artists` y hay que añadirlo; y el prototipo **no diseña** las filas de
resultado de artista ni de álbum, así que hay que dibujarlas siguiendo los
estilos que ya existen en la app. La fuente de la estructura es de terceros y
de 2021; lo único oficial es que la imagen del artista va junto a su nombre.
Amplía M7, que se entrega de una vez (D-144).

### D-146 · M7: se busca al teclear, como Spotify (2026-10-14, decidida)

**Decisión del owner** (Q7). Resultados con **cada pulsación**, que es lo que
hace Spotify según su propia fuente (Spotify Research). Por debajo hay una
espera breve para no saturar YouTube Music —el proveedor admite 4 peticiones
a la vez—, invisible para el usuario y con los números como ajuste
configurable. La variante de Apple Music —sugerencias al escribir y resultados
al confirmar— se mencionó y no se eligió.

### D-147 · M7: las casillas de géneros se ocultan (2026-10-14, **sustituida por D-151**)

**Decisión del owner** (Q4). En Spotify y Apple Music, «Browse» son
**categorías editoriales** que abren **páginas curadas**. Melora no tiene
contenido curado, así que ese comportamiento no se puede reproducir. Las
casillas **no se muestran** hasta que exista una fuente de contenido real, en su
propio milestone. Descartado lanzar una búsqueda de texto al tocarlas: no lo
hace ninguna app.

### D-148 · M7: las búsquedas recientes entran, guardadas en el servidor (2026-10-14, decidida)

**Decisión del owner** (Q3). Entran en M7, **guardadas en el servidor** y
sincronizadas entre dispositivos. Se le dijo antes de decidir que, con los
géneros ocultos (D-147), si se quedaban fuera la búsqueda en reposo quedaba
vacía.

**Lo que sigue sin fuente firme, y hay que resolver antes de implementar la
pieza:** las fuentes sobre Spotify **se contradicen** —una lista de elementos
tocados por dispositivo, según moderadores de 2023-2024, frente a términos
escritos sincronizados que se borran uno a uno desde julio de 2025, según una
fuente vista solo por el resumen del buscador—. Lo único oficial es que Apple
Music guarda **elementos** (canción, artista, álbum). **Qué se guarda, cuántas
y cómo se borran** está abierto. Y son **datos privados por usuario**: tabla
nueva, migración y borrado con la cuenta (M5b), así que pasan por auditoría.

**Cerrado el 2026-10-14, decisión del owner** sobre lo que quedaba abierto:

1. **Qué se guarda: el texto escrito**, como el prototipo (`recentSearches`:
   «thunderstruck», «metallica», «appetite for destruction», con el icono de
   historial) y como Spotify desde 2025. Tocar uno repite la búsqueda.
2. **Cuántas: las 10 últimas**, por usuario. Una repetida **sube arriba** en
   vez de duplicarse (comparada con la normalización única de la búsqueda, para
   que «Metallica» y «metallica» sean la misma). Cifra propia, ajustable.
3. **Borrado: una a una y todas**: una × discreta en cada fila y un «Clear»
   junto al título, como Spotify en escritorio. Son dos controles que el
   prototipo no dibuja, hechos con los estilos de la app.

**Regla de ingeniería del orquestador, comunicada:** con la búsqueda al teclear
no hay «enviar», y guardar cada pulsación llenaría la lista de prefijos
(«t», «th», «thu»…). **Un término se guarda cuando el usuario actúa sobre un
resultado de esa búsqueda** (abre un artista o un álbum, reproduce o descarga
una pista) **o pulsa Intro**. No se guarda una consulta que no llegó a dar
resultado ni una URL de Spotify (D-30).

Privacidad, sin cambios sobre lo dicho: datos privados por usuario, nunca en los
registros, se borran con la cuenta (M5b), y la pieza pasa por auditoría.

### D-149 · M7: una canción en el servidor y en YouTube Music sale una vez (2026-10-14, decidida)

**Decisión del owner** (Q5), **solución propia**: ninguna app tiene este caso,
porque Apple Music y YouTube Music separan lo propio y el catálogo en pestañas.
Se deduplica **por identidad confirmada**: si ese `video_id` ya tiene
`track_recording`, sale **solo** en «On your server». Nunca se equivoca; a
cambio, dos versiones distintas de la misma canción sí salen una en cada
sección.

**Ajuste posterior, comunicado al owner y no preguntado (2026-10-14):** una
pista dada de alta desde la búsqueda **no tiene álbum** (ADR-0020 §1.1: RS no
escribe `album_track`), y cuando tenga audio sale en «On your server» como
cualquier otra. La fila de pista del catálogo acepta por tanto **`album:
null`**: el subtítulo muestra solo el artista, la columna de álbum de
escritorio queda vacía y «Ir al álbum» no aparece. Ocultarla habría dejado
fuera justo lo que el owner acaba de descargar. Hoy no existe ninguna pista así.

### D-150 · M7: lo que otro usuario dio de alta sin audio sale como externo (2026-10-14, decidida)

**Decisión del owner** (ADR-0020 §3.2, la subpregunta de privacidad de Q5).
Una pista que **otro** usuario dio de alta desde la búsqueda y que **aún no
tiene audio** sale en **«Not on your server yet»** hasta tenerlo, como cualquier
resultado externo. Es la extensión directa de D-83 y la que menos revela de
otros usuarios; al pulsar Download reutiliza la pista existente (R0).

### D-151 · M7: las casillas de géneros abren la página del género de YouTube Music (2026-10-14, decidida; sustituye a D-147)

**Decisión del owner**, que rectifica D-147. Pidió investigar si YouTube Music
permite navegar por géneros: si lo permite, se mantienen (menos «Your mix»);
si no, se ocultan. **Lo permite**, medido el 2026-10-14 con llamadas reales:

- `get_mood_categories()` de ytmusicapi **funciona**: 24 géneros (Rock, Metal,
  Clásica, Jazz, Pop…) y 12 estados de ánimo.
- `get_mood_playlists()` **falla con los cinco géneros probados** (Rock, Metal,
  Clásica, Jazz, Pop), con un `KeyError` del analizador: la página del género
  ya no trae solo listas, también **canciones sueltas del género**
  (*Nothing Else Matters* en Metal, *Sultans Of Swing* en Rock), y la librería
  no las entiende. Es la **última versión** (1.12.3, 2026-09-16) y no hay un
  fallo publicado.

**Decidido:**

1. **Al tocar un género se abre su página**, con las **canciones** que YouTube
   Music recomienda para ese género, como **resultados externos con Download**
   —igual que «Not on your server yet» (D-142, D-150)—. Las **listas** de esa
   página no entran: Melora no importa playlists de YouTube Music en M7.
   **Coste aceptado:** un lector propio de esa página, porque el de la librería
   está roto; puede romperse si YouTube la cambia, como el resto del proveedor.
2. **Solo se muestran las casillas del prototipo que existen en YouTube
   Music: Rock, Metal y Clásica** («Classics»). «Live» y «Acoustic» no tienen
   equivalente y desaparecen; «Your mix» queda fuera, como pidió el owner.

**No exige ADR**: es el mismo proveedor de D-32, sin dependencia nueva.

**Ajuste posterior, comunicado al owner y no preguntado (2026-10-14):** una
canción de la página de género que **ya está en el servidor** sale **una vez,
como propia y reproducible**, no se quita. La regla de D-149 evita pintar dos
veces la misma canción en una consulta con dos secciones; la página de género
no tiene sección «On your server», así que aplicarle el filtro quitaría
justo lo que el owner puede reproducir (`m7-search.md` §4.1).

### D-152 · M7: si el matching elige una versión que otra pista ya tiene, la descarta (2026-10-14, decidida)

**Decisión del owner**, para cerrar el bloqueo de revisión y auditoría sobre
ADR-0020. El caso: una pista de álbum sin audio, y alguien que pulsa Download en
**esa misma versión** desde la búsqueda, lo que crea una pista duplicada.
Cuando después M11 o M12 intentan asignar esa versión a la pista original,
**chocan** con el índice único nuevo. **Decidido:** el matching **descarta**
ese candidato y prueba otro, o deja la pista pendiente. **Nunca falla.** Las
dos pistas duplicadas se fusionan cuando llegue M24.

### D-153 · M7: desde la búsqueda solo se descargan vídeos oficiales (2026-10-14, decidida)

**Decisión del owner**, por el hallazgo H3 de la auditoría de ADR-0020: la
búsqueda de YouTube Music incluye vídeos subidos por usuarios, y quien sube un
vídeo controla su título y su canal, que acabarían en el catálogo compartido.
**Solo audio oficial y videoclips oficiales** (lista de `videoType`
permitidos) y con `playabilityStatus` correcto. Los vídeos de usuarios no se
pueden dar de alta desde la búsqueda.

### D-154 · M7: tope de 100 Downloads al día por usuario sobre resultados externos (2026-10-14, decidida)

**Decisión del owner**: el tope diario de ADR-0020 §6.2 es **100 al día por
usuario, ajustable** con un ajuste de entorno. El owner también está sujeto y
puede subirlo. Al llegar al tope, el Download de los resultados externos deja de
funcionar 24 horas para ese usuario; lo que ya está en «On your server» se
sigue descargando con normalidad.

**Ajuste posterior, comunicado al owner y no preguntado:** la auditoría (tercera
pasada) encontró que contar solo las altas nuevas mientras se bloquean todos
los clics deja un oráculo en el borde —con dos clics al llegar a 99 se averigua
si otro usuario dio de alta una canción—. **Se cuenta cada Download aceptado
sobre un resultado externo, sea alta nueva o reutilice una pista existente.**
En la práctica casi no cambia el uso: lo que ya tiene audio sale en «On your
server», no como externo (D-149, D-150), así que esos clics son casi siempre
canciones nuevas.

### D-155 · M7: el artista y el álbum externos abren sus páginas, rellenas desde YouTube Music (2026-10-14, decidida)

**Decisión del owner**, que cierra el hueco 1 de `m7-search.md` §4.1 (sale de
D-145: en Spotify tocar un artista abre su página, y tocar un álbum, el suyo):
*«existe una pantalla de artista de atrezo, se debería de rellenar obteniendo
la información del proveedor»*. Rechazó la opción que recomendé (lista sin
pantallas) y la de no hacer nada.

**Coste, dicho con el dato corregido:** las pantallas **ya están diseñadas e
implementadas** como atrezo (`features/detail/artist_screen.dart`,
`album_screen.dart`, y sus secciones en `artist_sections.dart`, que reciben
objetos y una ruta, no ids del catálogo). Lo que se añade es un método
`get_artist` en el proveedor, su traductor, dos endpoints de lectura y una
segunda fuente de datos para esas dos pantallas. **No** son pantallas nuevas.

Medido el 2026-10-14 con llamadas reales (ytmusicapi 1.12.3): `get_artist`
devuelve nombre, 5 canciones top (con `videoId`, `videoType`, `isAvailable`),
álbumes y singles (con `browseId` y año), artistas relacionados (con
`browseId`), `monthlyListeners` y miniaturas. `get_album` ya está en el
proveedor y devuelve las pistas con `videoId` y `videoType`.

**Lo que se decide por el mismo principio, comunicado y no preguntado:**

1. **El álbum también.** El owner nombró la pantalla de artista; la
   discografía de esa página trae `browseId` de cada álbum y una página de
   artista cuyos álbumes no se abren son filas muertas otra vez.
2. **Las canciones de esas páginas siguen D-149, D-150 y D-153**: si ya está
   en el servidor con identidad confirmada (`track_recording.video_id`), sale
   **una vez, como propia y reproducible**; si no, como fila externa con
   Download, y solo con los `videoType` permitidos. El filtro es el mismo que
   el de «Not on your server yet», no uno segundo.
3. **Seguir y reproducir todo se ocultan en las páginas externas en M7.**
   Spotify deja seguir a cualquier artista, pero seguir necesita una identidad
   a la que apuntar y el esquema **no guarda** identificadores del proveedor
   para artistas (medido, D-157). Añadirlo es un ADR, no una pieza de M7. Sin
   audio, «reproducir» y «aleatorio» no tienen qué sonar.
4. **Sin artwork** (Q8), aunque el proveedor da miniaturas.
5. **Oyentes mensuales: según D-52**, se muestran cuando el proveedor los da,
   como texto opcional; ninguna funcionalidad depende de ellos.
6. Las páginas son **solo lectura**: abrirlas no escribe nada en el catálogo.
   Un Download desde ellas es el mismo clic de ADR-0020 (R0/RS), sin
   materializar el álbum (§1.1 de ese ADR sigue valiendo).

### D-156 · M7: el resultado destacado de «All» es el más relevante (2026-10-14, decidida)

**Decisión del owner**, que cierra el hueco 2. Spotify no documenta su regla
(la investigación solo encontró quejas de usuarios). **Regla de ingeniería**,
escrita en `m7-search.md` §3.1 para que nadie la invente: la similitud de
trigramas entre el texto escrito y el nombre del candidato (título de pista,
nombre de artista, título de álbum), con **la misma normalización única** de
S11, aplicada a candidatos **locales y externos** por igual para que estén en
la misma escala. Desempate: local antes que externo; luego artista, álbum,
pista. Así, escribir el nombre de un artista da el artista, que es lo que se
observa en Spotify.

### D-157 · M7: artistas y álbumes no se deduplican entre las dos secciones (2026-10-14, decidida)

**Decisión del owner**, que cierra el hueco 3. Medido el 2026-10-14: ninguna
tabla del esquema (migraciones `0001`–`0016`) guarda un `browseId` ni un
`channelId` del proveedor para artistas o álbumes, así que no hay identidad
con la que comparar. Comparar por nombre da falsos positivos, lo mismo que se
rechazó en D-149. Un artista puede salir en las dos secciones. Se puede
revisar si algún día se guarda el identificador.

### D-158 · M7: los singles van dentro de «Discography» en la página de artista externa (2026-10-14, decidida)

**Decisión del owner.** YouTube Music separa álbumes y singles; la pantalla de
artista solo tiene «Discography». Como Spotify, que mete los singles en su
discografía: **álbumes primero y después singles**, en la misma sección, sin
filtros nuevos en M7.

**Ajustes técnicos del orquestador, comunicados:** el año del álbum externo en
§3.1.1 es **entero o `null`** (como `AlbumDetail.year`), no texto; y el
destacado de D-156 se calcula **con `similarity()` de Postgres también para
los candidatos externos** (se pasan sus textos a la consulta), para que haya
una sola implementación de la normalización y no una copia en Python.

### D-159 · M7: sin resultado destacado en «All», fiel al prototipo (2026-10-14, decidida; deja en suspenso D-156)

**Decisión del owner.** Con resultados y el chip «All», el prototipo de
escritorio pinta **solo las dos listas** («On your server» y «Not on your
server yet»), sin ningún «Top result» encima (`Melora App Desktop.dc.html`,
`resultsLocal` y `resultsExternal`). Spotify sí lo tiene. Se le ofreció
añadirlo como una fila bajo un título o como tarjeta grande, y eligió **ser
fiel al prototipo**.

En M7, `top_result` va **siempre a `null`** y nada lo pinta. El campo se
queda en el contrato (el cliente ya lo lee) y la regla de D-156 queda escrita
en `m7-search.md` §3.1 para cuando se diseñe, **sin implementarse**.

Nota del malentendido, para no repetirlo: el owner entendió «All» como el
**chip** (que ya existe); la pregunta era por el **resultado destacado**, otra
cosa. Al preguntar por algo que no está en el diseño, decir dónde iría y qué
pinta Spotify ahí antes de dar las opciones.

### D-160 · yt-dlp se actualiza solo; si falla, sigue la versión activa (2026-10-15, decidida)

**Decisión del owner**, tras un 403 de YouTube en una descarga desde la
búsqueda: *«asegúrate que el paquete que usas para las descargas de youtube
esté siempre en la última versión... no le definas una versión»*. Elegido
entre opciones: el worker instala la **última estable** de yt-dlp desde PyPI
**al arrancar y una vez al día**, con prueba de humo antes de usarla; la
versión fijada con hash en la imagen queda de **respaldo**. Si una
actualización falla (PyPI caído, prueba fallida), **sigue la versión activa**
—la última que pasó su prueba—, no la de la imagen. Acepta perder la
verificación por hash de las versiones descargadas. Diseño en ADR-0010 §4.2.

Lo medido al investigarlo: la versión fijada era ya la última estable; el
fallo real era que yt-dlp corría **sin runtime de JavaScript** (Node 20 no lo
admite y faltaba `yt-dlp-ejs`). Arreglado aparte en `cf85aae` (Deno y
`yt-dlp-ejs` con hash en la imagen). Que eso causara el 403 es lo más
probable, no está probado.

### D-161 · M7: la fila externa sigue el progreso de su descarga en vivo (2026-10-15, decidida)

**Decisión del owner**, al ver una fila quedarse en «Queued» cinco minutos
(el job esperaba un reintento por `rate_limited` y luego terminó bien): la
fila de un resultado externo pedido debe reflejar el estado real (en cola,
descargándose, disponible) mientras la página está abierta, sin repetir la
búsqueda. Entra en M7, antes del APROBADO. Cómo se enseña: según cómo lo hace
Spotify (`.claude/rules/look-at-spotify-first.md`), pendiente de investigar.

### D-162 · Melora sólo descarga la versión de audio, nunca un videoclip (2026-10-15, decidida)

**Decisión del owner**, al aparecer que una canción tiene en YouTube Music dos
vídeos (audio ATV y videoclip OMV) y que la página de un álbum puede listar el
videoclip de una canción que ya está en el servidor como audio. Elegido entre
opciones: si a un Download le llega un **videoclip**, se **rechaza** (Melora
sólo descarga la versión de audio, como Spotify, que no tiene videoclips como
canciones). Así no se pueden crear duplicados audio/videoclip en el catálogo
compartido. Medido antes de decidir: sin sesión, YouTube Music no da la
contraparte audio↔videoclip; los videoclips sólo llegan por las páginas de
álbum, que pasan a usar su lista de audio. Diseño en ADR-0021.

### D-163 · M8 es la base de la biblioteca más el historial de escucha (2026-10-16, decidida)

**Decisión del owner** (P1 de `docs/discovery/m8-library-discovery.md`). Con las
playlists en M9 y likes, álbumes guardados y follows en M10, **M8 entrega la base
de la biblioteca** (datos reales en vez del atrezo, contadores, `user_state`
real, modelos del cliente) **y el historial de escucha** (registro de lo que se
reproduce, History y «Recently played» de Home). M8 pasa a depender también de
M17/M18 (la reproducción es quien produce las escuchas). El historial vive en el
módulo Playback & History (ADR-0003), no en Library.

### D-164 · Pedir una descarga no mete la pista en la biblioteca (2026-10-16, confirmada)

**Confirmación del owner** de ADR-0005 §16.3: descargar trae el audio al servidor
para todos; «mi biblioteca» es lo que el usuario guarda. Lo pedido se ve en
Descargas.

### D-165 · «Catalogue» se mantiene hasta M10 (2026-10-16, decidida; ajusta D-141)

**Decisión del owner.** Sigue siendo la única forma de ver qué hay en el servidor
sin saber qué escribir; se retira cuando la biblioteca tenga guardados (M10).

### D-166 · En M8, Liked songs, Albums, Artists y Playlists salen vacías de verdad (2026-10-16, decidida)

**Decisión del owner.** Visibles, con contador 0 y el estado vacío del diseño. No
se mezclan datos de atrezo con datos reales.

### D-167 · Una escucha cuenta con el criterio de Last.fm (2026-10-16, decidida)

**Decisión del owner**, tras investigar (`docs/discovery/listening-history-research.md`):
Spotify no publica el umbral de su historial. Cuenta como escuchada una pista de
**más de 30 s** reproducida **la mitad o 4 minutos**, lo que ocurra antes (criterio
oficial de Last.fm). El mismo criterio sirve después para scrobbling (M22) y
recomendaciones (M23). Es decisión propia de Melora, no el estándar de Spotify.

### D-168 · El historial se guarda entero y se muestran los últimos 30 días (2026-10-16, decidida)

**Decisión del owner.** El servidor no purga escuchas; History muestra los últimos
**30 días**, agrupados por día, como el texto «Last 30 days» del prototipo.
(Spotify: 50 en escritorio según su ayuda oficial; ~90 días en móvil según prensa.)

### D-169 · El historial no se puede borrar (2026-10-16, decidida)

**Decisión del owner**, como Spotify (ni entradas sueltas ni entero). La privacidad
se cubre con la sesión privada (D-170).

### D-170 · Sesión privada, como Spotify (2026-10-16, decidida)

**Decisión del owner.** Un interruptor de sesión privada: lo que suena mientras
está activa **no entra en el historial** ni cuenta para recomendaciones, y se
apaga sola a las **6 horas**. No está en el prototipo: su sitio en la interfaz se
decide en la especificación y se enseña al owner como desviación.

### D-171 · Privacy: «Private session» sustituye a «Keep listening history» y desaparece «Clear my history» (2026-10-16, decidida)

**Decisión del owner** (Q3 de `docs/specifications/m8-library.md`), sabiendo que el
prototipo móvil tiene en Privacy «Keep listening history» y «Clear my history»
(CAP-098, que el descubrimiento de M8 dio por inexistentes por error). Coherente
con D-169 y D-170. Mientras la sesión está activa, un candado en el avatar.
Desviación del prototipo, a enseñar en el paquete de prueba.

### D-172 · La sesión privada se apaga al cerrar la app, como Spotify (2026-10-16, decidida)

**Decisión del owner** (Q1). Termina a las 6 horas, al desactivarla o al cerrar la
aplicación.

### D-173 · La sesión privada es de cada dispositivo, como Spotify (2026-10-16, decidida)

**Decisión del owner** (Q2). Vive en el cliente: lo que suena en privado no se
envía nunca al servidor, así que no cuenta para historial ni recomendaciones; lo
que suene en otro dispositivo sí cuenta. El servidor no guarda estado de sesión
privada (desaparecen `private_listening` y `/me/private-session` de la propuesta
inicial de ADR-0022).

### D-174 · Una escucha se registra en cuanto cuenta, como Spotify (2026-10-17, decidida)

**Decisión del owner**, al aparecer en la re-revisión de M8 que emitir la escucha
al terminar la canción (introducido por el orquestador para que activar la sesión
privada a mitad la retirara) hacía perder la escucha al cerrar la app, matarla o
cerrarla Android a mitad de canción. Elegido: la escucha se encola **en el
instante en que cumple D-167**, como cuenta Spotify y como decía la
especificación (`m8-library.md` §2.3.1). Consecuencia aceptada: si la sesión
privada se activa cuando la canción **ya contó**, esa escucha queda en el
historial; una reproducción que estuvo en privado **antes** de cualificar sigue sin
registrarse (D-170).

### D-175 · Una canción puede estar repetida en una playlist, con aviso (2026-10-17, decidida)

**Decisión del owner** (Q1 de `docs/discovery/m9-playlists-discovery.md`), como
Spotify y Apple Music (`docs/discovery/playlists-research.md`): se permite repetir;
al añadir una sola canción que ya está, la app avisa y el usuario elige añadirla
igualmente o no. Coincide con el contrato de M6 (`item_id` es una posición); exige
enmendar ADR-0001, que daba por hecha la unicidad.

### D-176 · Lo nuevo va al final; orden manual compartido y orden de vista local (2026-10-17, decidida)

**Decisión del owner** (Q3): se añade al final; el orden fijado arrastrando es el de
la playlist en todos los dispositivos; ordenar por título, álbum, fecha o duración
sólo cambia la vista (preferencia), sin tocar el orden guardado. Se guarda la fecha
en que se añadió cada canción (Q5).

### D-177 · Se puede añadir una canción del servidor sin audio (2026-10-17, decidida)

**Decisión del owner** (Q4), coherente con D-38: sale en la playlist con su estado.

### D-178 · Los resultados externos no se añaden a playlists en M9 (2026-10-17, decidida)

**Decisión del owner** (Q2): sólo canciones que ya están en el catálogo del servidor;
para un resultado de YouTube Music, primero Download.

### D-179 · Crear y editar como Spotify (2026-10-17, decidida)

**Decisión del owner** (Q6, Q7, Q8): se pide nombre al crear; una playlist puede
quedar vacía; «New playlist» desde «Add to playlist» mete la canción en la nueva;
nombre y descripción se editan con Save; quitar y reordenar se aplican al momento;
nombres repetidos permitidos; los límites de longitud los fija Melora (propios).

### D-180 · Borrar pide confirmación y la playlist se puede recuperar 90 días (2026-10-17, decidida)

**Decisión del owner**, como Spotify: borrado blando con 90 días. La pantalla para
recuperarla puede llegar después de M9; en M9 el dato no se pierde.

### D-181 · Las playlists cuentan en el historial y en «Recently played» (2026-10-17, decidida)

**Decisión del owner** (Q9), como Spotify: el contexto `playlist` se añade al
historial; la playlist sale en «Recently played» con su nombre actual (renombrar se
ve con el nombre nuevo) y, si se borra, sale de ahí (decisión propia en ese
detalle; Spotify no lo documenta).

### D-182 · Los cambios de una playlist llegan al otro dispositivo al abrirla (2026-10-17, decidida)

**Decisión del owner** (Q13): la playlist vive en el servidor y se vuelve a leer al
abrirla; una edición concurrente recibe aviso de que cambió y se recarga. El tiempo
real queda para M19 (SSE). Propuestas propias no contestadas (Q10-Q12, a enseñar en
el paquete): playlists ordenadas por recientes con «Recently added» y alfabético
como vistas, orden personalizado más adelante; la nota «Drag to reprioritise» se
oculta hasta M14; el mosaico de portada llega con las carátulas.

### D-183 · En escritorio se reordena arrastrando en la propia playlist (2026-10-17, decidida)

**Decisión del owner** (Q1 de `docs/specifications/m9-playlists.md` §6.1), como
Spotify. En móvil, desde el editor.

### D-184 · El orden de vista de una playlist se recuerda entre sesiones (2026-10-17, decidida)

**Decisión del owner** (Q2), como Spotify: la elección se guarda en el dispositivo.

## M10 — Likes, álbumes guardados y follows (2026-10-18)

Preparadas con `docs/discovery/m10-saves-discovery.md` y
`docs/discovery/library-saves-research.md` (Spotify, fuentes marcadas).

### D-185 · Corazón, como el prototipo; «Add to playlist» sigue aparte (2026-10-18, decidida)

**Decisión del owner** (bloque 1). Spotify fundió en 2023 el corazón y «Add to
playlist» en un botón «+» [oficial]; Melora se queda con el corazón del
prototipo: da o quita like, y «Add to playlist» sigue en el menú como en M9.
**Desviación consciente de Spotify**, a favor del diseño.

### D-186 · Se puede dar like a una canción del catálogo sin audio (2026-10-18, decidida)

**Decisión del owner** (Q1), como D-38 y D-177: `like` en todas las
disponibilidades de una pista del catálogo; Liked Songs la muestra con su estado y
tocarla ofrece la descarga. Enmienda ADR-0011 L462 (sólo `available`).

### D-187 · Liked Songs: lo último arriba, vistas locales, Play y Shuffle (2026-10-18, decidida)

**Decisión del owner** (Q3), como Spotify: orden por fecha de like descendente, sin
reordenar a mano [oficial por `timestamped_ids`; foros]; vistas locales (título,
artista, álbum, fecha) recordadas en el dispositivo como D-184; Play y Shuffle como
en las playlists (desviación del prototipo, que no los tiene).

### D-188 · Sin like en resultados externos: primero Download (2026-10-18, decidida)

**Decisión del owner** (Q4), igual que D-178 para playlists.

### D-189 · «Catalogue» se retira en M10 (2026-10-18, decidida; cierra D-165)

**Decisión del owner** (Q5), contra la recomendación de mantenerlo hasta M23: se
retira en las dos shells; se explora por búsqueda y por las páginas de artista y
álbum. Riesgo anotado: un usuario nuevo sin saber qué buscar no tiene catálogo
navegable hasta el Home real.

### D-190 · Home: accesos de escritorio con Liked y guardados; móvil sin cambios (2026-10-18, decidida)

**Decisión del owner** (Q10): el acceso «Liked songs» y los álbumes guardados de los
atajos de escritorio pasan a datos reales (desviación del prototipo que ya estaba;
Spotify los pone arriba en Home); el Home móvil no gana secciones en M10.

### D-191 · «Recently added» del hub móvil: álbumes, artistas y playlists (2026-10-18, decidida)

**Decisión del owner** (Q9), como «Recently added» de Spotify: lo último guardado,
seguido o creado, por fecha; sin canciones sueltas.

### D-192 · Like en móvil desde el reproductor, el mini y el menú ⋯ (2026-10-18, decidida)

**Decisión del owner** (Q12), fiel al prototipo: la fila móvil sólo muestra el punto
de «en Liked»; el corazón del reproductor y del mini-reproductor escribe en el
servidor y muestra el aviso; «Like» en el menú de la fila.

### D-193 · Se sigue a artistas del catálogo, con o sin audio (2026-10-18, decidida)

**Decisión del owner** (Q7): cualquier artista con página en el servidor; tarjeta con
nombre y «N albums», sin oyentes mensuales (D-99). Un artista sólo de YouTube Music
no se sigue (como D-178).

### D-194 · Seguir o guardar no hace nada más en M10 (2026-10-18, decidida)

**Decisión del owner** (Q14 y efectos), como Spotify [oficial]: guardar un álbum no
da like a sus canciones, ni un like guarda el álbum (D-18); seguir no cambia Home.
Las novedades de artistas seguidos llegan con las recomendaciones (M23).

### D-195 · Likes, guardados y seguidos se sincronizan al abrir (2026-10-18, decidida)

**Decisión del owner** (Q11), como D-182: el cambio es optimista y vuelve atrás con
aviso si falla; cada pantalla se relee al abrirse. Tiempo real en M19.

### D-196 · Liked Songs sale en «Recently played» (2026-10-18, decidida)

**Decisión del owner** (Q1 de `m10-saves.md` §6.1), como Spotify: escuchar desde
Liked Songs la registra con su propio contexto y la muestra en «Recently played».

### D-197 · La cifra del perfil es el número de likes reales (2026-10-18, decidida)

**Decisión del owner** (Q2): sale del resumen de biblioteca.

### D-198 · El vacío de Liked Songs de móvil también en escritorio (2026-10-18, decidida)

**Decisión del owner** (Q3): desviación del prototipo de escritorio, que no tiene
vacío.

### D-199 · Seguir a un artista de YouTube Music: acceso directo vivo (2026-10-17, decidida)

**Petición del owner al probar M10**, que corrige D-193 (solo artistas del catálogo).
Un artista que sale en Search desde YouTube Music ofrece **Follow** y aparece en
**Library → Artists** junto a los del catálogo. Lo guardado es un acceso directo a
su página de YouTube Music, que se **carga al día** cada vez que se abre, para ver
sus discos nuevos. No entra en el catálogo del servidor. Referencia: YouTube Music,
donde suscribirse desde la búsqueda deja al artista en la biblioteca con su página
siempre actual [fuente: comportamiento de la app; sin documento oficial citado].

### D-200 · Guardar un álbum de YouTube Music lo importa al catálogo (2026-10-17, decidida)

**Petición del owner al probar M10**. Un álbum que sale en Search desde YouTube
Music ofrece **Save** y aparece en **Library → Albums**. Al guardarlo, el álbum y
sus canciones (**sin audio**) entran en el catálogo compartido y se guarda como un
álbum más; es una foto fija, las canciones se descargan después como cualquier
otra sin audio. Asimetría elegida a propósito frente a D-199.

### D-201 · Lo anterior entra en M10 (2026-10-17, decidida)

**Decisión del owner**: se hace dentro de M10, antes de su APROBADO, con revisión,
auditoría y pruebas nuevas.

### D-202 · Catálogo de ejemplo retirado de la base de desarrollo (2026-10-17, hecho)

**Petición del owner**: con Catalogue retirado (D-189) no tiene sentido ver su
contenido. Se retiró solo el lote de ejemplo `m6-demo-catalog-v1` (4 artistas, 7
álbumes, 45 pistas) con `melora seed --reset-demo-catalog`; no tenía estado de
usuario encima. Las 13 reales (`m12-real-tracks`) y las descargadas se quedan.

### D-203 · Follow/Save de lo externo sólo en su página (2026-10-17, decidida)

**Decisión del owner** (P2 de `m10-external-library.md`), como Spotify: el botón
está en la cabecera de la página del artista o del álbum de YouTube Music; la fila
de Search no cambia.

### D-204 · Mismo artista en catálogo y en YouTube Music: identificarlo (2026-10-17, decidida)

**Respuesta del owner** a P1: no aceptar el duplicado ni unir sólo por nombre;
investigar una identidad fiable (nombre, género, año de formación…) que diga si
son el mismo artista. Investigación en `docs/discovery/artist-identity-research.md`.

**Resuelta tras investigar y medir** (`docs/discovery/artist-identity-research.md`
§1.3b): identidad por **id exacto de YouTube Music** (`artists[].id`, igual al
`browseId` que se sigue, 8/8 medido) **y MusicBrainz ya en M10** como segunda
capa (MBID). Nunca se une por parecido: si nada lo confirma, se ven los dos.

### D-205 · Un artista seguido de las dos formas: una tarjeta que abre la página viva (2026-10-17, decidida)

**Decisión del owner**: si el artista del catálogo y el de YouTube Music son el
mismo (D-204), Library → Artists muestra **una** tarjeta y abre la página viva de
YouTube Music, para ver sus discos nuevos.

### D-206 · Nunca unir artistas sólo por el nombre (2026-10-17, decidida)

**Decisión del owner**, que cambia `find_reusable_artist` (hoy une por nombre
normalizado): si la canción trae el id del artista, se usa el id. Sin id (p. ej.
importación de Spotify, que sólo da nombres) se usan el nombre **junto con** año
de formación, género y demás datos verificables (MusicBrainz); **nunca el nombre
solo**, porque hay grupos distintos con el mismo nombre. Si no se puede
confirmar, artista nuevo.

### D-207 · Guardar un álbum de YouTube Music sólo afecta a quien lo guarda (2026-10-17, decidida)

**Decisión del owner, que sustituye a D-200.** Guardar un álbum externo **no** lo
importa al catálogo compartido: es un acceso directo privado, como seguir a un
artista externo (D-199), que aparece en Library → Albums y abre la página viva.
Detalle en `m10-external-library.md` §7.13.

### D-208 · Contacto de MusicBrainz en el `.env` del servidor (2026-10-17, decidida)

**Decisión del owner**: pondrá él su correo en `MELORA_MUSICBRAINZ_CONTACT` del
`.env` (nunca en el repositorio). Sin esa variable la capa MBID queda apagada.

## M10 v2 — hallazgos del owner (2026-10-18)

Investigación: `docs/discovery/m10-v2-findings-research.md`; hallazgos:
`docs/specifications/m10-owner-findings-v2.md`.

### D-209 · Álbum de YouTube Music guardado: un «hijo» de la playlist (2026-10-18, decidida)

**Decisión del owner.** Tiene el comportamiento de una playlist y encima lo propio
de un álbum. **Play y Shuffle como en las playlists**: suena lo que ya está en el
servidor y se salta lo demás; tocar una canción sin descargar ofrece descargarla
(D-09, Play nunca descarga). Muestra el **recuadro de estado** de descargas
(`_StatusCard`) igual que una playlist. Propio de álbum: Save/Saved, orden fijo,
artista y año; **sin** renombrar, añadir, quitar ni reordenar. Spotify y YouTube
Music: la página de álbum lleva los controles de playlist más Guardar
[observado, `m10-v2-findings-research.md` §1].

### D-210 · «Download all» de una lista: cuando toque, sin olvidarlo (2026-10-18, decidida)

**Decisión del owner.** No se fuerza ahora; queda anotado en `docs/roadmap.md`
(«Pendiente decidido: Download all») para hacerlo con un solo mecanismo para todas
las listas.

### D-211 · Una sola página por artista: la de YouTube Music (2026-10-18, decidida)

**Decisión del owner**, que cambia D-193: un artista no «está» en el servidor (eso
es para las canciones). **Search muestra un solo resultado por artista** y toda
página de artista es la **página viva de YouTube Music**, con una sección «On your
server» con lo suyo que ya tienes. La página de artista del catálogo desaparece y
seguir a un artista es siempre seguir su identidad. Como YouTube Music («From your
library») [`m10-v2-findings-research.md` §2].

### D-212 · Artista sin canal conocido: página mínima de reserva (2026-10-18, decidida)

**Decisión del owner.** Mientras no se sepa su canal (Queen hoy, importaciones de
Spotify mañana), su nombre abre una página sencilla con el nombre y lo que ya
tienes suyo; en cuanto se identifica (descarga con audio oficial o MusicBrainz),
abre la de YouTube Music. Nunca se busca el canal por nombre (D-206).

### D-213 · Descripción del artista en el idioma de la app (2026-10-18, decidida)

**Decisión del owner.** La descripción se pide en el idioma elegido en **Settings →
Appearance**; hoy la app sólo está en inglés, así que sale en inglés, y seguirá al
ajuste cuando haya más idiomas. Recortada con «More»/«Less», como YouTube Music.

### D-214 · Controles de playlist en todo álbum de YouTube Music (2026-10-18, decidida)

**Decisión del owner**, que precisa D-209: Play, Shuffle y el recuadro de estado en
**toda** página de álbum de YouTube Music, guardado o no, como Spotify y YouTube
Music; Save sólo lo añade a la biblioteca.

### D-215 · «Playing from» un álbum de YouTube Music (2026-10-18, decidida)

**Decisión del owner**, como Spotify: reproducir desde un álbum de YouTube Music
muestra «Playing from» y el nombre del álbum y lo lleva a Recently played de Home.
Pide un contexto de escucha nuevo (migración), como se hizo con Liked Songs (D-196).

> **Nota (2026-10-18):** D-193 (seguir sólo artistas del catálogo) queda
> sustituida por D-211 y D-212: seguir del catálogo sólo sobrevive en la página de
> reserva de un artista sin canal conocido.

## M14 — Download all (2026-10-19)

Investigación: `docs/discovery/m14-download-all-research.md` (Spotify, YouTube
Music, Apple Music, Lidarr), `docs/discovery/m14-download-all-ui.md` (prototipos).
Lo ya decidido sigue vigente: D-82, D-83, D-210, ADR-0005 §16, ADR-0011 §10.8.

### D-216 · «Download all» es de una vez: lo que falta ahora (2026-10-19, decidida)

**Decisión del owner**, como D-82 y el «buscar lo que falta» de Lidarr: descarga lo
que falta en ese momento; lo añadido después se descarga volviendo a pulsar. El
interruptor permanente de Spotify/YouTube Music queda como mejora futura (apagarlo
nunca borraría audio, que es compartido).

### D-217 · Pulsar otra vez se une al lote en marcha (2026-10-19, decidida)

**Decisión del owner**, que resuelve la contradicción entre ADR-0011 §10.8
(«joined», mismo lote) y ADR-0005 §16.2 (lote nuevo): mientras el lote de esa lista
sigue activo, pulsar otra vez se une a él; cuando terminó, pulsar otra vez crea un
lote nuevo con lo que falte.

### D-218 · El lote se ve y se cancela en la propia lista (2026-10-19, decidida)

**Decisión del owner**, como el interruptor de Spotify: mientras descarga, el botón
de la cabecera pasa a «Cancel download» y el recuadro de estado muestra el progreso.
La pantalla Downloads sigue agrupada por estado, como el prototipo (sin tarjetas de
lote).

### D-219 · Tope diario en álbumes de YouTube Music: avisar y dejar el resto para luego (2026-10-19, decidida)

**Decisión del owner** (solución propia, ninguna app de referencia tiene este
tope): si las canciones externas superan lo que queda del tope diario de descargas
desde búsqueda, antes de empezar se avisa «N se descargan hoy, M quedan para cuando
se libere cupo»; las que no caben esperan y se piden solas cuando haya cupo.

### D-220 · Pendientes del lote en la lista y en Downloads (2026-10-19, decidida)

**Decisión del owner**: las canciones del lote que fallan o necesitan elección se
ven en su fila de la lista y en Downloads, que gana un grupo «Needs your pick» en
móvil y escritorio junto a «Failed» (el prototipo de escritorio no lo tiene).
`failed` no se reintenta solo (D-82 §7).

### D-221 · Dónde aparece «Download all» (2026-10-19, decidida)

**Decisión del owner**, confirma D-210: playlists, álbumes del catálogo, Liked y
álbumes de YouTube Music guardados o no (D-214). **No** en páginas de artista ni de
género.

> Decisiones técnicas del orquestador para M14 (no de producto): repriorizar
> arrastrando sigue en **M15** (plan), así que la nota «Drag to reprioritise» queda
> oculta; «Pause all» y «Clear finished» del escritorio siguen fuera (son de
> administración, M24c); hasta M15 el worker descarga de una en una, así que un lote
> grande ocupa el servidor un rato (límite conocido).

### D-222 · Sincronización de descargas: por partes (2026-10-20, decidida)

El owner, al probar M14: el progreso no se ve nunca y los estados saltan. Medido: las
filas de lista mandan `download_progress: null` fijo y el sondeo (2-4-8 s y luego 10 s)
es más lento que una descarga (5-8 s). Decisión: **dentro de M14** se arregla lo que es
fallo nuestro (progreso en las filas, estado del lote en las filas de YouTube Music,
sondeo que se acelera al pulsar Download all); **justo después de M14**, el canal en
tiempo real como milestone propio (M19 adelantado), con su ADR. Investigación en
`docs/discovery/m14-realtime-sync-research.md`.

### D-223 · Canal en tiempo real: SSE y aviso por PostgreSQL (2026-10-20, decidida)

Como MeTube (lo más cercano a nuestro worker): **SSE**; al conectar, foto de las
descargas propias y después el estado completo de cada una al cambiar; el worker avisa a
la API con **LISTEN/NOTIFY**; el sondeo queda de respaldo (cada 30 s con el canal
abierto, 2-4 s si se cae). Confirma la elección de ADR-0009.

### D-224 · Cadencia del progreso: cada 0,5 s y cada 1 % (2026-10-20, decidida)

El owner eligió combinar las dos opciones: se publica progreso cuando pasa **0,5 s o
avanza un 1 %, lo que ocurra antes** (misma semántica «o» que el umbral actual de 1 s o
5 %), y siempre en cada cambio de estado.

### D-225 · Fase sin progreso: barra animada (2026-10-20, decidida)

Cuando una descarga ya bajó pero se está validando, o no se conoce su tamaño, la fila
muestra una **barra indeterminada animada** sin porcentaje (como el «procesando» de
YouTube Music). M19, `docs/specifications/m19-realtime.md`.

### D-226 · Aviso de canal caído: sólo si dura más de 3 minutos (2026-10-20, decidida)

Si el canal en tiempo real se cae y la app pasa al sondeo de respaldo, **sólo se avisa si
lleva más de 3 minutos caído** (como Lidarr), con un indicador discreto; antes, nada.
M19.

### D-227 · Reordenar descargas: tocar una pista en cola rota su lote (2026-10-21, decidida)

M15, Q1 (`docs/discovery/m15-queue-discovery.md` §6). **Tocar una fila que está en cola** (sin
menú ni confirmación) la pone **la primera** del orden de descarga de **su lote**: las que
estaban debajo siguen detrás en su orden y las que estaban delante pasan **al final**, también
en su orden (una rotación). Sustituye al aviso que hoy da tocar una fila en cola y, en el
gesto, **enmienda D-82 §8 y ADR-0005 §16.5** (el arrastre): no hace falta asa, y la
playlist de escritorio sigue reordenándose arrastrando sin choque (D-183). **Alcance: sólo el
«Download all» de esa lista**; los demás lotes del usuario no cambian. Spotify y YouTube Music
no dejan reordenar descargas (investigación en el documento de descubrimiento); el gesto es
**propio**, a propuesta del owner.

### D-228 · Una descarga suelta va la siguiente de lo mío (2026-10-21, decidida)

M15, Q2. Si hay un «Download all» en marcha y el usuario pide una canción suelta, **pasa
delante** del lote: es la siguiente de sus descargas. Coherente con ADR-0005 §16.6 («se sirve
primero lo que el usuario acaba de pedir»). Propia: Spotify no tiene el caso.

### D-229 · «Pause my downloads» entra en M15, con botón (2026-10-21, decidida)

M15, Q3. M15 implementa la **pausa propia** de D-57 (ADR-0005 §6): «Pause all / Resume all»
de Downloads en escritorio pausa **sólo las descargas de quien lo pulsa**, y el móvil gana el
mismo control en Downloads. Pausar la cola de **todos** sigue siendo de M24c. Spotify no tiene
pausar descargas; los gestores de descarga sí (investigación en el descubrimiento de M15).

**Q4 (valores de concurrencia) queda abierta**: el owner pidió investigar antes de fijar cifras
—cómo lo hacen apps del estilo, si limitar por CPU del contenedor en vez de por número de
descargas, y los límites reales de yt-dlp y YouTube (bloqueos por parecer spam)—.

### D-230 · Límite de descargas: ritmo y freno automático, no CPU (2026-10-21, decidida)

M15, Q4, tras la investigación que pidió el owner (`docs/discovery/m15-concurrency-research.md`).
Lo que limita es **YouTube** (ritmo de peticiones por IP: ~300 vídeos/h como invitado según la
wiki de yt-dlp, cifra observada, no oficial), no la CPU: Melora descarga `bestaudio` sin
transcodificar. Limitar por CPU no daría nunca la señal de parar antes del bloqueo; las
referencias (Pinchflat 2, MeTube 3, Tube Archivist con pausas) usan un número fijo pequeño.
Decidido:
- **2 descargas a la vez en el servidor y 1 por usuario** (Pinchflat, prototipo, ADR-0005).
- **Ritmo global**: al menos **~20 s ±25 %** entre el arranque de dos descargas cualesquiera
  (~180/h), independiente del número de slots. **Propio.**
- **Freno automático de instancia**: ante 429/403, «not a bot» o «content isn't available»,
  pausa **todo** el servidor (no sólo el job) y baja a 1 a la vez hasta ~20 descargas limpias.
  **Propio.**
- **Techo de CPU en el contenedor `worker`** sólo como red de seguridad (la idea del owner,
  en el papel que le da la investigación).
- Se mide en el paquete de prueba: CPU (`docker stats`), ritmo real por hora, cero bloqueos
  con ~30 canciones.

Quedan como **propuesta a confirmar en el paquete de M15** los demás valores de arranque de
ADR-0005 §5 (reserva del admin ≤ 50 %, envejecimiento a las 6 h, reparto por número de
descargas) y la cuota de solicitudes activas por usuario (hoy sin límite).

### D-231 · Valores de arranque del reparto justo aprobados (2026-10-21, decidida)

M15, resto de Q4. El owner aprueba tal cual los valores de ADR-0005 §5: **reserva del admin
≤ 50 %** de la capacidad, **envejecimiento a las 6 h** de espera, reparto justo por **número de
descargas** (`job_count`), y **sin cuota** de solicitudes activas por usuario (como hoy; se
puede fijar después con su ajuste de entorno). Junto con D-230, ya no queda ningún valor de M15
en `Pending approval`.

### D-232 · Valores del freno automático aprobados (2026-10-21, decidida)

M15, ADR-0028 §3.1. El owner aprueba tal cual: pausa de instancia de **5 min** ante un freno de
YouTube y **30 min** si pide «not a bot»; si se repite, **se dobla hasta 1 h**; al reanudar,
**separación ×2** entre arranques hasta **20 descargas limpias**; **3 «video unavailable»
seguidos** también frenan. Se miden en el paquete de prueba y se ajustan si hace falta. Los
5 min salen del suelo que ya existía; el resto es propio.

### D-233 · Con la pausa propia, una pista compartida se ve «Paused by you» (2026-10-21, decidida)

M15, revisión del ADR-0028 (H5 de la auditoría). Mientras el usuario tiene sus descargas en
pausa, una pista suya que sigue descargándose **porque otro la pidió** se le muestra como
«Paused by you», sin progreso: así no se revela la actividad de otro usuario (D-34). Si llega a
`available`, se ve disponible como cualquier pista del catálogo.

### D-234 · Una petición nueva durante la pausa propia arranca (2026-10-21, decidida)

M15, revisión del ADR-0028 (M6). Si el usuario tiene sus descargas en pausa y pide una canción
nueva (Download, o play y confirmar), **esa arranca**; lo que estaba en pausa sigue en pausa.
Como los gestores de descarga (qBittorrent arranca lo nuevo salvo «add paused»).

### D-235 · El freno automático deja terminar lo que ya descarga (2026-10-21, decidida)

M15, revisión del ADR-0028 (L8). Cuando el freno pausa el servidor, lo que ya se está
descargando (como mucho 1-2 pistas) **termina**; el freno sólo impide que empiecen nuevas.
Precisa D-230.

### D-236 · El freno olvida su escalada tras 1 h sin problemas (2026-10-21, decidida)

M15, ADR-0028 §4 (`brake_decay_s`). Si pasa **1 hora** sin ninguna señal de freno de YouTube,
la escalada vuelve a empezar desde la pausa base (5 min). Propio.

### D-237 · Cancelar una suelta que también está en un lote la cancela del todo (2026-10-21, decidida)

M15, ADR-0028 §5.1 (R-M7). Cancelar es «no la quiero descargar»: la solicitud se cancela y la
pista sale también del lote, como cancelar cualquier fila hoy.

### D-238 · En pausa, una pista compartida que falla se ve «Failed» con «Try again» (2026-10-21, decidida)

M15, especificación P1 (completa D-233). Si el usuario tiene sus descargas en pausa y una pista suya
compartida se intenta para otro y **falla**, la ve **Failed con «Try again»**, como cualquier fallo;
«Try again» la reactiva aunque siga en pausa (igual que pedir una nueva, D-234). Revela que alguien
la intentó, igual que «disponible» revela que alguien la descargó (D-233).

### D-239 · Volver a pedir una pista «Paused by you»: la petición explícita la reanuda, el lote no (2026-10-24, decidida)

M15, revisión final (R3). Con «Pause all» puesto, si el usuario vuelve a pedir **esa pista en
concreto** (Download, o play y confirmar) se reanuda, como «Try again» en D-238: la ha pedido por su
nombre. Un «Download all» que la incluya la **deja en pausa**: pedir un lote no es pedir esa pista.
Spotify no tiene pausa por pista, así que no hay referencia; propuesta propia aprobada por el owner.
Precisa D-234 («lo que estaba en pausa sigue en pausa»), que hasta ahora se incumplía por cualquier
origen.

### D-240 · Rotar una canción da feedback en la propia fila y con un aviso (2026-10-25, decidida)

M15, prueba del owner. Al tocar una pista en cola para subirla, la fila **se mueve al instante** a su
nuevo puesto con una animación (optimista), **queda resaltada** un momento y se mantiene a la vista, y
sale un **aviso breve** abajo («Downloads next»). Si el servidor rechaza, vuelve a su sitio y se dice.
Como Spotify con «Add to queue» (foros); el texto es propio. Guía: `docs/architecture/ui-feedback-guide.md`
R2, R3, R5, R8.

### D-241 · «Resume all» cambia al instante y avisa (2026-10-25, decidida)

M15, prueba del owner. Al pulsar «Resume all», el botón pasa **al instante** a «Pause all», cada fila
«Paused by you» pasa a un estado de espera propio («Waiting to start», distinto de pausada y de fallida)
hasta que llega el estado real del servidor, y sale un aviso breve («Downloads resumed»). Lo mismo, a la
inversa, para «Pause all». Botón y estado de espera como Steam y la Play Store; el aviso es propio.
Guía R1, R2, R7, R9.

### D-242 · La barra indeterminada rebota (2026-10-25, decidida)

M15, prueba del owner. Mientras no se conoce el tamaño, el tramo de la barra **va y vuelve** con
suavizado (patrón de GTK, «a block bounces back and forth»), en vez de reaparecer de golpe al principio.
Elección propia: Material y Spotify no lo usan. Se para con `disableAnimations` y `reduceMotion`
(guía R11).

### D-243 · Una pista en «Matching…» también se sube; la fase de identificar se acelera sin paralelizar (2026-10-25, decidida)

M15, prueba 2 del owner. Tras «Download all» las pistas pasan minutos en «Matching…» (el servidor las
identifica de una en una) y no se podían subir. El owner propuso identificar todo en paralelo antes de
descargar y guardar las identificaciones 1 h; el análisis
(`docs/discovery/batch-identify-first-proposal.md`) mostró que la identificación **ya** va antes que la
descarga, que lo identificado ya se guarda para siempre (la caché sobra) y que paralelizar arriesga un
bloqueo de YouTube que el freno no cubre. Decisión del owner: **opción C**, dentro de M15:
- tocar una fila en «Matching…» la pone la primera de su lote, para identificarse y descargarse (enmienda
  de ADR-0028 §5.1 R-L3: `Q` incluye las filas en «Matching…»);
- tras rotar se despierta el drenador y relee el siguiente candidato;
- se quita la espera de 6 s que pagaba la materialización sin llamar a la red.
Las descargas sueltas no cambian.

### D-244 · El aviso de una rotación sigue siendo «Downloads next» (2026-10-25, decidida)

M15, paquete 3. La guía de feedback (`docs/architecture/ui-feedback-guide.md` §3 bis, R8) dejaba como
desviación pendiente del owner que el anuncio al subir una canción diga «Downloads next» y no la posición
numérica («#1 in queue»). Decisión del owner: **se queda «Downloads next»**. Deja de ser una desviación.

La otra pregunta del mismo paquete (R7: dar movimiento a las esperas como «Waiting to start») sigue
**sin responder**; mientras tanto, las esperas son sólo texto.

### D-245 · Mientras carga una carátula se muestra su BlurHash, sacado de una miniatura diminuta (2026-10-25, decidida)

Investigación: `docs/discovery/artwork-placeholder-research.md`. Lo que el owner recordaba de otras apps es
**BlurHash** (una cadena corta, unos 22 caracteres, que la app convierte en un difuminado de la portada;
lo usan Jellyfin, Mastodon y Signal). Spotify no tiene fuente oficial sobre qué pinta mientras carga;
Apple Music manda el color medio (`bgColor`) en su API. Decisión del owner:

- **BlurHash**, no sólo el color medio. Es decisión propia, no copiada de Spotify.
- Se calcula en el servidor a partir de una **miniatura diminuta** (del orden de 32×32 px, ~1 KB) que se
  pide al proveedor **antes** que la portada buena, reescribiendo el sufijo de tamaño de la URL de
  YouTube Music (ADR-0007 §2). Se guarda junto al `artwork` y nunca se recalcula (los bytes no cambian).
- **Sin escalón intermedio de color**: con la miniatura, color y BlurHash salen a la vez en microsegundos,
  y el BlurHash ya contiene el color medio.
- Antes del BlurHash, las iniciales de D-41; después, la portada real con un fundido de 200 ms
  (instantáneo si ya estaba en caché o con movimiento reducido).

**Sin decidir todavía** (se plantea al especificar el milestone de carátulas):
- cómo llega el código a la app la primera vez: (a) esperar las miniaturas con un tope corto antes de
  contestar, (b) mandarlo por el canal en tiempo real, o (c) las dos — la propuesta del orquestador es (c);
- medir con portadas reales que la miniatura sea de verdad más rápida que la portada grande;
- cómo se resuelve en otras apps esa primera vez (no se encontró nada de Spotify ni de Apple).

Riesgo anotado para la implementación del cliente: la caché de imágenes debe ir por portada y perfil, no
por URL, o al renovarse el ticket (`?t=`) se volverían a descargar todas las portadas.

### D-246 · Carga de carátulas: las cuatro recomendaciones de la propuesta (2026-10-25, decidida)

Propuesta: `docs/discovery/artwork-loading-proposal.md` (pule D-245). El owner acepta las recomendaciones:

1. **Primera vez:** opción **c** — el servidor espera las miniaturas con un tope corto antes de contestar, y
   lo que no llegue a tiempo se manda por el canal en tiempo real (M19) en cuanto exista.
2. **Carátulas del catálogo que nadie sigue:** **temporales** (7 días sin uso, D-59). Son permanentes sólo
   si algún usuario tiene relacionado algo suyo (like, álbum guardado, artista seguido, playlist, historial,
   canción descargada, mosaico de playlist). Enmienda ADR-0007 §7, que las hacía permanentes por estar en
   el catálogo. El BlurHash y la fila `artwork` **nunca se borran** (enmienda de §8.1); caduca el fichero.
3. **Si la portada tarda más de 5 s o falla:** el BlurHash se queda **quieto**; no se vuelve a las iniciales.
4. **Movimiento reducido:** que «cargando» y «falló» se vean igual (BlurHash quieto) es una **excepción
   escrita** para las carátulas en la guía de feedback (R7/R11).

Además, el owner acepta la recomendación de hacer **las carátulas como siguiente milestone, antes que M16**.
Queda por fijar en la especificación el tamaño de la portada buena (D-78) y medir la miniatura.

### D-247 · Tamaños de carátula y portada del reproductor en tableta (2026-10-25, decidida)

Cierra **D-78**. Inventario y propuesta en `docs/discovery/artwork-size-inventory.md` (33 sitios medidos;
§7 sobre tableta). El owner acepta las recomendaciones:

1. **Original guardado a 1280 px** de lado mayor (perfil de ingesta). Si el proveedor tiene menos, se guarda
   lo nativo y ningún derivado se amplía.
2. **Escalera de derivados WebP:** 192, 320, 480, 720 y 1200 px (P1–P5). Cada sitio de la interfaz usa el
   perfil que le corresponde según el inventario.
3. **Portada del reproductor móvil en tableta u horizontal: tope adaptable**, `max(400, 1200 / devicePixelRatio)`
   lógicos, para no pedir nunca más de 1200 px físicos. Ni Spotify ni YouTube Music dejan la portada a todo
   el ancho de una tableta (fuentes en el §7, sin cifra publicada: el número es propio). El reproductor a un
   lado al estilo Spotify queda como mejora futura.
4. **Fotos de artista** con el mismo perfil de ingesta (recortadas en cuadrado con `-p`, medido en
   `artwork-thumbnail-measurement.md`).
5. **Mosaico de playlists**, cuando llegue, servido en los mismos perfiles P1–P4.

Las carátulas serán **M27** (antes que M16, D-246).

### D-248 · Especificación de M27 aprobada; riesgo de DA-7 aceptado (2026-10-25, decidida)

El owner aprueba `docs/specifications/m27-artwork.md` (d8a8db6, 54 piezas), revisada
(`docs/quality/m27-design-review.md`) y auditada (`docs/quality/m27-design-audit.md`) como diseño.
Con la aprobación, el orquestador aplica sus dos recomendaciones pendientes (el owner puede corregirlas):

- **[DA-7] riesgo aceptado:** las imágenes se decodifican en el proceso de la API, en hilos acotados.
  Un fallo de memoria en libwebp/libjpeg/libpng alcanzaría la clave HMAC y las credenciales de la base
  de datos. Lo hacen improbable la fuente (CDN de Google), los formatos cerrados, los topes y la imagen
  reconstruida con cada parche. El aislamiento real (proceso `spawn` con entorno limpio) queda como mejora
  (`improvements.md` §29.25).
- **O1:** los mosaicos de playlists son **M28**, **después de M16**.
- Respondidas también O2 (brillo sin tiempo mínimo) y O3 (caducidades largas sólo en integración).

### D-249 · ADR-0029 y ADR-0030 aceptados; la caché de carátulas se borra al cerrar sesión (2026-10-26, decidida)

El owner da permiso para seguir con M27: acepta **ADR-0029** (servidor: Pillow 13.0.0 fijado, BlurHash
propio, httpx sin cambios) y **ADR-0030** (cliente: decodificador BlurHash y caché en disco propios, sin
paquetes nuevos salvo `path_provider` directo). Con la aceptación se aplica la recomendación del
orquestador: **la caché de carátulas del cliente se borra al cerrar sesión**, por privacidad en
dispositivos compartidos. El owner puede corregirla.

### D-250 · Una carátula que aún se prepara mantiene el brillo mientras reintenta (2026-10-26, decidida)

Hallazgo N3 de `docs/quality/m27-rereview-client.md`: sin canal en tiempo real, el servidor contesta
`404 pending` casi al instante y el cliente apagaba el brillo, así que una espera parecía un fallo
(contra la guía de feedback §3, regla 4). El owner elige la **opción A**: mientras queden intentos, ante
`pending` o `429` la portada **no** se marca como fallida y la ventana de brillo ya abierta sigue corriendo
con su tope de 5 s de siempre (no se reenciende). Sólo un fallo definitivo, o agotar los intentos, deja el
BlurHash quieto. Es lo que hacen Spotify y las demás apps: el indicador dura mientras se sigue cargando.

### D-251 · Las carátulas de lo que ya está en el servidor se rellenan al arrancar (2026-10-26, decidida)

En la prueba de M27 el owner vio que las canciones, artistas y álbumes que ya tenía en su servidor no
mostraban carátula. Causa medida: el relleno perezoso (S-bf2) sólo se encola al servir una página, a una
entidad cada ~2 s, y los álbumes del catálogo estaban excluidos. El owner elige: **al arrancar el
servidor, encolar en segundo plano todo lo que aún no tiene carátula**, con el mismo ritmo y freno; lo
que se sirve en una página pasa delante. Los álbumes toman la carátula de su pista (F10).

### D-252 · Una carátula que llega con la página abierta aparece sola (2026-10-26, decidida)

Si una fila se sirvió sin carátula y el relleno se la encuentra después, el cliente la muestra **sin salir
y volver**, con el fundido de siempre, avisado por el canal en tiempo real. Es lo que se espera de
Spotify. El diseño concreto (qué evento y a quién) lo fija el orquestador antes de implementarlo.

### D-253 · Las carátulas tienen su propio volumen de Docker; se elimina media-init (2026-10-27, decidida)

El owner considera excesivo un servicio (`media-init`, F9) que sólo crea una carpeta. Elige la opción
recomendada: las carátulas pasan a un volumen propio, `artwork`, montado con escritura en
`/data/media/artwork` de la api; `media` sigue en sólo lectura para la api, así que el audio sigue
protegido. Docker crea la carpeta del volumen, así que `media-init` desaparece. Coste aceptado: las copias de
seguridad tienen que incluir el volumen `artwork` además de `media` (enmienda de ADR-0004/ADR-0010). Las
carátulas ya guardadas se mueven al volumen nuevo o se vuelven a descargar solas.

### D-254 · M27 aprobado (2026-10-27)

El owner da su APROBADO de M27 (carátulas) tras el paquete de prueba 3: carátulas en todas las pantallas,
relleno al arrancar (D-251), carátula en vivo (D-252) y volumen propio sin media-init (D-253). Quedan
anotados para después: afinar con él cómo se guardan los álbumes en el servidor, la decisión de producto
sobre la miniatura de vídeo en álbumes (improvements §30.15) y borrar con él la copia antigua de
carátulas del volumen media.

### D-255 · El álbum prefiere la portada de una grabación de audio, no la de un videoclip (2026-10-27, decidida)

Al tomar la carátula de un álbum desde sus pistas (F10 y la pasada del arranque), se prefieren las pistas cuya
grabación es la versión de audio de YouTube Music, que lleva la portada oficial; sólo si ninguna lo es se usa
un videoclip. Es lo que hace Spotify: la portada del álbum es siempre la oficial.

### D-256 · Se borra la copia antigua de carátulas del volumen media (2026-10-27, hecha)

Con permiso del owner se borró `media/artwork`, que tenía 189 ficheros. Antes se comprobó que el volumen `artwork` tenía todos los
originales (0 que faltaran; 394 ficheros contando los derivados). El audio no se tocó: 140 ficheros.

### D-257 · Guardar un álbum de YouTube Music lo copia al servidor (2026-10-27, decidida; sustituye a D-207)

El owner precisa la idea tras M27 y la trata como corrección de M10. Opciones recomendadas en todos los puntos:

1. **Copia compartida y anónima.** El álbum se guarda una vez en el catálogo del servidor y lo aprovecha cualquiera que
   lo abra. Nadie ve quién lo guardó, y en la biblioteca sólo aparece a quien lo guarda.
2. **Se guarda todo menos el audio:** título, artista, año, lista completa de canciones con duración y portada. Al
   abrirlo no se pregunta a YouTube; las canciones quedan «no están en tu servidor» hasta descargarlas.
3. **Se actualiza de vez en cuando, en segundo plano.** Siempre se abre al instante desde el servidor. Si la copia tiene
   más de un mes, se comprueba en YouTube en segundo plano y se actualiza si cambió. Pendiente de confirmar con fuentes
   cómo lo hace Spotify, según la regla de mirar Spotify primero.
4. **Quien lo abra, desde donde lo abra** (buscador, página del artista), recibe la copia del servidor si existe.
5. **Quitarlo de guardados no borra la copia:** sólo la relación del usuario.
6. **Guardar no descarga.** Para tener el audio se usa «Descargar todo» (D-09, D-210).
7. **Los guardados actuales se convierten una vez** al actualizar.
8. **Se guarda el álbum completo**, incluidas las pistas que en YouTube sólo existen como videoclip. Al descargar se
   prefiere la versión de audio cuando exista.

D-199 (artista seguido = enlace vivo) no cambia. El diseño D-200 y `m10-external-library.md` §7.4, que nunca se
implementó, son el punto de partida; hay que actualizarlos con 2, 3 y 8.

### D-258 · Pistas desaparecidas en gris y copias sin dueño que se quedan (2026-10-27, decidida)

Completa D-257, con las preguntas de `saved-album-import.md` §9:
- Una pista de un álbum guardado que desaparece de YouTube y no está descargada se muestra **en gris con «Ya no
  disponible»**, en su sitio. No se puede descargar mientras siga así, y si vuelve se reactiva sola. Es lo que hace
  Spotify por defecto.
- Una copia de álbum que ya nadie tiene guardada **se queda siempre** en el servidor.

### D-259 · Especificación de álbumes guardados aprobada; se convierten los 4 actuales (2026-10-27, decidida)

El owner aprueba `docs/specifications/saved-album-import.md` (revisada y auditada como diseño) y responde A8: sí se
convierten los 4 álbumes guardados actuales, aceptando que cualquier usuario podrá ver que «alguien» del servidor los
guardó (no quién).

### D-260 · «Descargar todo» desde una copia no gasta el límite de resultados de búsqueda (2026-10-27, decidida)

La auditoría de la corrección de álbumes guardados señaló que el lote construido desde la copia trata sus canciones como
del catálogo y no gasta el límite diario de 100 descargas de resultados de búsqueda. El owner decide **dejarlo así**: el
freno es el tope de 20 álbumes nuevos al día (`MELORA_ALBUM_IMPORT_DAILY_CAP`) más la cuota de descargas activas, igual
que un álbum del catálogo, que tampoco gasta ese límite.

### D-261 · Una sola página por álbum: la de un álbum guardado se abre desde cualquier sitio (2026-10-27, decidida)

En el humo sobre su servidor, Búsqueda («On your server») y la página del artista abrían la página del catálogo de las
copias, mientras Library abría la externa. El owner: *«lo suyo es unificar las vistas y que el servidor sepa cómo
rellenarla, si el servidor lo tiene guardado él se lo da al cliente, si no lo tiene se lo da desde YouTube Music»*.
Así funciona ya la página externa (desde la copia sin llamar al proveedor, o en vivo). Decisión: **un álbum que es copia
se ve siempre en la página externa**, entre por donde entre. Mecanismo: el detalle del catálogo de un álbum lleva
`browse_id` si es copia (aditivo) y la pantalla del catálogo, al recibirlo, se sustituye por la externa; así cubre
todas las entradas, también las futuras, sin tocar cada tarjeta. Los álbumes del catálogo que no son copia no cambian.

### D-262 · Una única vista de álbum en el cliente, rellenada por el servidor (2026-10-27, decidida; diseño pendiente)

Al explicarle D-261 el owner precisa: *«mi idea es que el cliente solo tenga una única página de álbum, pero al
pedirlo el servidor sepa si lo tiene que buscar en YouTube o devolverle el álbum que tiene guardado»*, y confirma que
abarca también los álbumes que sólo existen en el servidor: *«la idea es que solo exista una única vista de álbum en el
cliente, y que se rellene de manera inteligente»*. **Cuándo:** dentro de esta corrección, antes del paquete de prueba;
la redirección de D-261 se sustituye por la vista única. **Cómo:** antes de especificar, investigar cómo lo resuelve la
industria (petición explícita del owner: *«igual yo me equivoco y no es la mejor manera»*); la especificación se le
enseña para aprobar.

### D-263 · Diseño de la vista única: un álbum, el servidor elige la fuente (2026-10-27, decidida)

Tras la investigación (`docs/research/unified-album-view.md`) el owner elige la **opción A**: el cliente tiene una
sola pantalla y pide el álbum por la referencia que tenga (de YouTube Music o del servidor); el servidor resuelve la
fuente —copia guardada sin llamar al proveedor, álbum sólo del servidor, o YouTube Music en vivo— y devuelve siempre
una referencia canónica para que rutas, historial, «Recently played» y Atrás vean un solo álbum. Abrir un álbum no
escribe en el catálogo compartido (descartada la B por el precedente de Plex + TIDAL). Referentes: las relaciones
catálogo/biblioteca de Apple Music y la regla de nombre canónico de Google AIP-122. Siguiente: especificación para
aprobar.

### D-264 · Especificación de la vista única aprobada (2026-10-27, decidida)

El owner aprueba `docs/specifications/unified-album-view.md` («Apruebo») y elige las dos recomendaciones de §8: un
álbum guardado que desaparece entero de YouTube Music **no cambia por ahora** (se sigue viendo y suena lo
descargado; la marca de D-258 llegará cuando haya detección fiable), y **no se muestran** las pistas que la copia no
tenga frente a YouTube Music (el refresco en segundo plano ya las incorpora).

### D-265 · La Biblioteca aún pide la lista de guardados antiguos: anotado como defecto (2026-10-28, decidida)

La Biblioteca sigue pidiendo `GET /me/library/external-albums` además de `GET /me/library/albums`. Es sólo base de
datos (no llama a YouTube Music) y tras la conversión llega vacía, pero el owner lo considera **no correcto**: la
Biblioteca debe usar una sola lista. **No se arregla ahora:** primero prueba la vista única de álbum y, tras su visto
bueno, se aborda (quitar la petición del cliente y retirar la ruta y la tabla `saved_external_album` en la 0041).

### D-266 · Prueba de la vista única: escenarios bien (2026-10-28)

El owner prueba el paquete `docs/quality/saved-albums-test-package.md`: *«esta última batería de pruebas está todo
bien o eso creo»*. Pide seguir con D-265 (una sola lista en la Biblioteca). El APROBADO de la corrección se pide tras
D-265, con su re-cierre (revisión y auditoría del diff nuevo).

### D-267 · Repaso del objetivo de la corrección: se queda como está (2026-10-28, decidida)

El owner repasa qué buscaba (que el servidor guarde los álbumes para no volver a pedirlos a YouTube Music, una sola
vista rellenada por el servidor, y comprobar cambios en los guardados) y confirma el diseño implementado:
- **Sólo se copia lo que alguien guarda** (D-257/D-263), no cualquier álbum que se abra.
- **La comprobación de cambios salta al abrir una copia de más de 30 días** (D-257.3, spec §3.3), en segundo plano y
  con su tope de lecturas por hora; no hay tarea periódica sobre todos los guardados.
Queda pendiente sólo D-265 (una sola lista en la Biblioteca), por aclarar con el owner antes de empezar.

### D-268 · Una sola lista en la Biblioteca: cómo se quita la antigua (2026-10-28, decidida)

Completa D-265 con las tres respuestas del owner (todas las recomendadas):
1. La migración 0041 que borra `saved_external_album` **se para si la tabla no está vacía** (mensaje claro, no borra
   nada); se arranca el servidor para que la conversión la vacíe y se repite.
2. **No se mantiene nada para apps viejas:** la ruta `GET /me/library/external-albums` se retira del todo.
3. **Se arregla a la vez** que un álbum quitado desde su página siga en la Biblioteca hasta recargar.
Guardar y quitar un álbum de YouTube Music (`PUT`/`DELETE /me/library/external-albums`) se quedan: crean y quitan el
guardado de la copia (D-257).

### D-269 · APROBADO de la corrección de álbumes guardados (2026-10-28)

El owner da el **APROBADO** a la corrección de M10 completa: copia de álbumes guardados (D-257..D-260), vista única de
álbum (D-261..D-264, D-267) y una sola lista en la Biblioteca (D-265, D-268), sobre el árbol `4c78d97`, revisado y
auditado. Paquetes: `docs/quality/saved-albums-test-package.md` y la prueba corta de
`docs/specifications/single-library-list.md`. Restos en `improvements.md` §31 y §32.

### D-270 · Siguiente milestone: M16, progreso de descargas (2026-10-28, decidida)

Tras el APROBADO de la corrección de álbumes guardados, el owner elige **M16** (progreso individual y de lote, según
`docs/implementation-plan.md`), requisito de M28. Primer paso: medir qué cubren ya M15 y M19 antes de especificar, y
aclarar con el owner qué falta antes de programar nada.

### D-271 · Alcance de M16 (2026-10-28, decidida)

Sobre `docs/discovery/m16-progress-inventory.md`, el owner elige las recomendaciones:
1. **Progreso de lote = como el diseño:** sólo los contadores del recuadro de estado, ya hechos (se verifican en vivo).
2. **«Server free space» sólo para Owner y Admin** (dato de administración).
3. **«Speed» en escritorio = suma de la velocidad de mis descargas en curso**; «—» si no hay o están en pausa. «Failed»
   se queda como quinta tarjeta.
4. **Aviso al terminar:** uno por descarga suelta y uno solo por lote, en móvil y escritorio (propuesta propia; el
   prototipo sólo lo tiene en móvil y por pista).
5. **Barra de progreso en Downloads de escritorio sólo en las filas que descargan** (desvío del prototipo, que la
   pinta también a 0 % en cola o fallidas).
Decisiones técnicas del orquestador: velocidad y ETA las calcula el servidor con los deltas de progreso (ADR-0005
§11), no las cifras de yt-dlp; los formatos de texto distintos de móvil y escritorio se mantienen 1:1 con el diseño.

### D-272 · Especificación de M16 aprobada (2026-10-28, decidida)

El owner aprueba `docs/specifications/m16-progress.md` («Apruebo») con las dos propuestas recomendadas: una descarga
sin avance en 5 s muestra velocidad y ETA «—», y el aviso de lote es «On your server · ‹lista›» (con «‹a› of ‹n› on
your server · ‹lista›» si alguna falló; sin aviso si se cancela).

### D-273 · Fila de Downloads en escritorio con velocidad y ETA (2026-10-28, decidida)

El prototipo de escritorio pone bajo la barra sólo «‹x› / ‹y› MB · ‹p›%» (D L1038); la app añade desde M1 velocidad y
ETA cuando los tiene, y con M16 se verán. El owner elige **mantenerlos** («Con velocidad y ETA»): desvío consciente del
prototipo, igual que en móvil.

### D-274 · Avisos al terminar sólo con tiempo real (2026-10-28, decidida)

La revisión de M16 señaló que en el modo de respaldo por *polling* (sin canal SSE) no salen avisos al terminar: la foto
REST no distingue una fila que desaparece por terminar de una cancelada. El owner elige **dejarlo así** («Solo con
tiempo real»): la spec §5 se ajusta a «con el canal en tiempo real». También se documenta el hueco conocido: una
descarga suelta que termina mientras hay un lote en curso no avisa.

### D-275 · APROBADO de M16 (2026-10-28)

El owner da el **APROBADO** a M16 (progreso de descargas), sobre el árbol `c97ccc7`, revisado y auditado. Paquete
`docs/quality/m16-test-package.md`; informe `docs/quality/m16-review-audit.md`; restos en `improvements.md` §33. M28
(mosaicos de playlists), que esperaba a M16 (D-248), queda desbloqueado.

### D-276 · Siguiente milestone: M28, mosaicos de playlists (2026-10-28, decidida)

Tras el APROBADO de M16, el owner elige **M28** (mosaicos de playlists, ADR-0007 §6, D-247.5/D-248). Primer paso:
medir qué piden los prototipos y qué existe ya tras M27, y aclarar con el owner antes de especificar o programar.

### D-277 · Alcance de M28 (2026-10-28, decidida)

Sobre `docs/discovery/m28-mosaics-inventory.md` y `docs/research/playlist-mosaics.md`, el owner elige las
recomendaciones:
1. **Carátulas:** las 4 primeras **distintas** (por contenido) en el orden de la playlist.
2. **Con 1-3 carátulas distintas:** una sola, la primera, ocupando el cuadrado (como Spotify y YouTube Music).
3. **Vacía o sin carátulas:** degradado con iniciales, como hoy y como los prototipos.
4. **Aspecto:** 2×2 sin separación, con el radio de cada sitio sobre el conjunto; en la tarjeta de Home el título sigue
   encima.
5. **Liked Songs:** portada fija, sin mosaico.
6. **Mixes:** fuera de M28 (llegan con M23).
Decisión técnica del orquestador, a recoger en enmienda de ADR-0007 §6: el **servidor elige** hasta 4 carátulas al leer
la playlist y el **cliente las coloca** en 2×2 (opción B del inventario), sin imagen compuesta ni migración.

### D-278 · Especificación de M28 aprobada (2026-10-28, decidida)

El owner aprueba `docs/specifications/m28-mosaics.md` (`82eb9aed`) tal cual, incluida la decisión [DM-2] del
arquitecto: una carátula `pending` con BlurHash cuenta como válida para el mosaico. Empieza la implementación por
piezas (§7): servidor S1→S2a→S2b→T1 y cliente C1a→C1b→C2→C3a→C3b→C3c→C4, solapables entre sí.

### D-279 · APROBADO de M28 (2026-10-28)

El owner prueba el paquete `docs/quality/m28-test-package.md` y da el **APROBADO** de M28 (mosaicos de playlist):
«esta perfecta, le doy el aprobado». Restos de bajo riesgo en `docs/improvements.md` §34. El siguiente milestone lo
decide el owner.

### D-280 · Siguiente milestone: M20, importación de Spotify (2026-10-28, decidida)

Tras el APROBADO de M28, el owner elige **M20** (importar playlists de Spotify), la recomendación. Primer paso: inventario
de lo que piden los prototipos y de lo que ya existe, y re-verificar el mecanismo de `docs/specifications/integrations/
spotify-import.md` (verificado el 2026-09-12, D-40) antes de aclarar con el owner. Downtify es GPL-3.0: no se copia
código (D-01).

### D-281 · M20, decisiones de fondo y primer bloque (2026-10-28, decidida)

Sobre `docs/discovery/m20-spotify-import-inventory.md` y `docs/research/spotify-import-2026-10.md`:
1. **D-40 se mantiene** para uso privado en el servidor del owner, conociendo el riesgo nuevo (retirada de SpotiFLAC
   el 2026-10-20). Si Melora se publicara algún día, se revisa entonces.
2. **Sin API oficial de Spotify**, como Downtify (la retiró a propósito: `downtify/CONTRIBUTING.md:198`).
3. **Mixes personalizados** (Daily Mix, Discover Weekly…): se importan **avisando** de que llega la versión genérica,
   no la del usuario (mejora sobre Downtify, incidencia #489).
4. **No resueltas en la playlist, en su sitio**: todas las posiciones en el orden de Spotify; las no resueltas como
   filas con estado («Needs your pick», «Not found») que no se reproducen (P1 a).
5. **Progreso: mezcla** pedida por el owner: pantalla de espera/progreso con un botón para pasar la importación a
   segundo plano y seguir usando la app (P2, propia del owner).
6. **Enlaces aceptados: como Downtify, los tres** (playlist, álbum y canción). Qué hace cada uno al importarlo, en el
   siguiente bloque.

### D-282 · M20, segundo bloque (2026-10-28, decidida)

Todas las recomendaciones:
1. **Enlace de álbum** ⇒ se busca en YouTube Music y se **guarda como álbum** en la Biblioteca (copia de D-257), con
   «Descargar todo»; misma página de álbum única (ADR-0031).
2. **Enlace de canción** ⇒ se busca y **se abre en Melora** (o «Needs your pick» si hay varias candidatas), con sus
   acciones de siempre; no descarga sola.
3. **Reimportar la misma playlist** ⇒ aviso «ya la importaste» con dos opciones: abrirla o importarla otra vez como
   copia aparte (P4 b).
4. **Sin permiso de descarga** ⇒ puede importar; la casilla «Descargar» sale desactivada (P9 a).

### D-283 · M20, tercer y cuarto bloque (2026-10-28, decidida)

Todas las recomendaciones:
1. **Límites:** la playlist entra entera (hasta 10 000); las descargas que no caben en el cupo quedan «en espera» y
   salen solas (P7 a).
2. **Volver a sincronizar:** fuera de M20; M20 **guarda el origen** de cada playlist importada (P5 b). Antes del botón
   habrá que decidir qué pasa con las ediciones del usuario (`open-questions.md:1029`).
3. **Origen visible:** marca discreta «Imported from Spotify» con enlace a la original (P6 a).
4. **Portada:** el mosaico de M28, sin bajar la portada de Spotify (P10 b).
5. **Lectura cortada a mitad:** falla entera con «prueba otra vez»; nunca una playlist a medias que parezca entera (P8 a).
6. **Locales y episodios:** se omiten y se cuentan en la vista previa y el resumen.
7. **Al terminar:** «Open playlist» y acceso a «Needs your pick» si hay pendientes; en segundo plano, un aviso con lo
   mismo (P12 a).
Pendiente sólo de criterio técnico (P11): nombre > 100 o descripción > 300 ⇒ se recortan.

### D-284 · Especificación de M20 aprobada (2026-10-29, decidida)

El owner aprueba `docs/specifications/m20-spotify-import.md` (`0d1e5a97`) tal cual, con sus decisiones [DM-1..DM-11].
ADR-0032 pasa a **aceptada**. Empieza la implementación por piezas (§6): servidor S1 (migración 0042) y cliente C1
(defectos del mock de M0), solapables; F0 (grabación de respuestas de Spotify) la ejecuta el owner.

### D-285 · La marca «Imported from Spotify» copia el enlace (2026-10-29, decidida)

Pulsar la marca de origen de una playlist importada **copia** el enlace de Spotify al portapapeles con el aviso
«Spotify link copied» (lo implementado en C4, `26dfd571`); no se abre Spotify, así que no entra `url_launcher`.

### D-286 · APROBADO de M20 (2026-10-29)

El owner prueba el paquete `docs/quality/m20-test-package.md` y da el **APROBADO** de M20 (importar de Spotify:
playlist, álbum y canción): «perfecto le doy el aprobado». Restos en `docs/improvements.md` §35. Queda fuera del
milestone y pendiente del owner la pieza F0 (grabar respuestas reales de Spotify para las pruebas sin red). El
siguiente milestone lo decide el owner.

### D-287 · Siguiente milestone: M21, vincular Last.fm (2026-10-29, decidida)

Tras cerrar M20, el owner elige **M21** (vincular la cuenta de Last.fm), la recomendación: abre M22 (scrobbling y
sincronizar «Me gusta») y M23 (mixes). Primer paso: inventario de lo que piden los prototipos y de lo ya decidido, y
re-verificar el protocolo de autenticación de Last.fm (no es OAuth 2.0; CLAUDE.md) antes de aclarar con el owner.

### D-288 · M21, alcance decidido (2026-10-29, decidida)

Sobre `docs/discovery/m21-lastfm-link-inventory.md` y `docs/research/lastfm-link-2026-10.md`, el owner elige todas las
recomendaciones:
1. **Espera de la vinculación en la misma tarjeta**: «Esperando a que autorices en Last.fm…» con «Ya he autorizado»,
   «Abrir otra vez» y «Cancelar»; pasa sola a «Vinculado como <usuario>» (P1).
2. **Ventajas como «Coming soon»**: scrobbling, loved y recomendaciones atenuadas hasta M22/M23; «Recently scrobbled»
   oculto hasta M22 (P2).
3. **Vuelta por tiempo real**: el *callback* llega al servidor, que termina la vinculación y avisa a la app por SSE; sin
   *deep link* en M21 (P4).
4. **Servidor sin clave de Last.fm**: botón desactivado con explicación; a Owner/Admin se le dice dónde configurarla (P5).
5. **`url_launcher`** se añade para abrir el navegador del sistema (con su ADR). La marca «Imported from Spotify» sigue
   copiando el enlace (D-285) salvo que el owner diga otra cosa.
6. **Una cuenta de Last.fm por usuario de Melora y servidor**: si ya está vinculada a otro usuario del mismo servidor,
   se avisa y no se vincula (P6).
7. **Desvincular con confirmación** y el texto de D-66, con enlace a la página de aplicaciones de Last.fm (P7).
8. **Atribución «Powered by Last.fm»** con enlace, hasta que M22/M23 muestren datos suyos (P3).
Decisiones técnicas pendientes del arquitecto (ADR): dónde viven `api_key`/`shared_secret` en M21 (variables de entorno
o configuración cifrada), cifrado AEAD de campos (primer uso), *callback* público (revisar ADR-0011 §6) y URL pública de
la instancia para el `cb`.

### D-289 · Especificación de M21 aprobada (2026-10-29, decidida)

El owner aprueba `docs/specifications/m21-lastfm-link.md` (`bca877b7`) tal cual, incluido el riesgo aceptado de
vinculación forzada por ingeniería social entre usuarios del mismo servidor, la retirada del panel de demo «Force
Last.fm state» (DM-6) y el resto de decisiones [DM-n]. ADR-0033 pasa a **aceptada** con la enmienda DM-3. Empieza la
implementación por piezas (§6): servidor S1/S2 y cliente C1, solapables.

### D-290 · M21: detectar la autorización al volver a la app (2026-10-29, decidida)

Medido en la prueba del owner con la *Callback URL* bien puesta en la cuenta de API: en el flujo de escritorio
(`auth.getToken` + `token` en el enlace) Last.fm **no redirige** al navegador; la URL se queda en `/api/auth`. Coincide
con su documentación (`/api/desktopauth` §3: el usuario cierra el navegador y vuelve a la aplicación). El `cb` sólo
está documentado para el flujo web. La vinculación entraba sólo por el sondeo de 30 s.

Decisión del owner (opción recomendada): mantener el flujo de escritorio y el diseño de ADR-0033, y
1. **cliente:** al volver a la app (primer plano en móvil, foco de la ventana en escritorio) con un pendiente vivo, la
   app confirma sola, sin pulsar «I've authorized» y sin aviso si Last.fm aún dice «no autorizado»;
2. **servidor:** mientras el pendiente es reciente, el sondeo pregunta cada 5 s en vez de 30 s.
La página de *callback* se queda como respaldo (inofensiva si Last.fm no redirige). Descartados: pasar al flujo web
(exige que el navegador alcance el servidor y cambia el ADR) y dejarlo como estaba.

### D-291 · APROBADO de M21 (2026-10-29)

El owner da el **APROBADO** de M21 (vincular Last.fm) tras probarlo con credenciales reales: vincular, cancelar,
desvincular y la confirmación sin pulsar nada (D-290) correctos; vinculó en ~5 s, sin errores en los registros. Revisión
y auditoría en siete rondas, todas en PASS (`docs/quality/m21-review-audit.md`); restos en `improvements.md` §36.
Migración 0044 aplicada en `melora` e inmutable. Scrobbling y recomendaciones siguen en M22 y M23.

### D-292 · Siguiente milestone: M22, scrobbling (2026-10-30, decidida)

Tras cerrar M21, el owner elige **M22** (enviar a Last.fm lo que escucha cada usuario, «Now Playing» y sincronizar «Me
gusta»), la recomendación. Primer paso: inventario de lo que piden los prototipos y de lo ya decidido, y verificar el
protocolo de scrobbling de Last.fm antes de aclarar con el owner.

### D-293 · M22, alcance decidido (2026-10-30, decidida)

Del owner, con el inventario (`docs/discovery/m22-scrobbling-inventory.md`) y la investigación
(`docs/research/lastfm-scrobbling-2026-10.md`) delante:

1. **Alcance (P0):** se divide. **M22** = scrobbling, Now Playing y Melora → Last.fm (like ⇒ love, unlike ⇒ unlove);
   **M22b** = Last.fm → Melora, importación y diff. D-44 no se abandona, se escalona. El texto «Your loved tracks in
   sync» sigue en «Coming soon» hasta M22b.
2. **Now Playing (P1):** aviso nuevo del cliente al primer `playing` real, una vez por reproducción, sin reintentos ni
   cola y nunca en sesión privada. Enmienda ADR-0022. Si se activa la sesión privada con el aviso ya enviado, no se puede
   retirar. Sin envíos al pausar.
3. **Lote sin respuesta (P2):** no se reenvía (`unconfirmed`): puede perderse un scrobble, nunca se duplica. Reintento a
   mano con aviso de que podría duplicar.
4. **Me gusta anteriores a vincular (P7):** no se envían; sólo los cambios posteriores.
5. **Estado visible (P3):** una línea en la tarjeta sólo cuando hay algo que atender («N sin confirmar · Reintentar»,
   «N descartados»). Desviación del prototipo que se enseña.
6. **Valores (P4):** ventana de 14 días contada desde `started_at`, lápidas 14 días, 10 intentos; configurables.
7. **Bordes (P5):** lo empezado antes de `linked_at` no se envía; al revincular con **otra** cuenta se descarta lo
   pendiente, con la misma se entrega; sin vínculo no se encola nada.
8. **«Recently scrobbled» (P6):** de Melora: últimas 3 escuchas entregadas, reproducibles; oculta si no hay.
9. **Repetir:** cada vuelta que cumple D-167 es un scrobble.
10. **`chosenByUser`:** no se envía en M22; se revisa en M23.
11. **Desvincular con pendientes (P9):** se descartan y la hoja dice cuántos. Enmienda ADR-0012.
12. **Like en sesión privada (P13):** se envía; es un acto explícito.
13. **Texto vinculado (P10):** el del prototipo.
14. **Interruptor (P11):** no; va a `improvements.md`.
15. **Nombres (P12):** como en Melora (título visible, artista principal, álbum de la fila o sin álbum); las correcciones
    de Last.fm se ignoran en M22.
16. **Scrobble ignorado por Last.fm:** **sólo en los registros**, contra la recomendación de contarlo en la tarjeta; el
    historial de Melora lo conserva. Los descartados de la línea de la tarjeta son los que Melora deja de intentar.

### D-294 · M22, decisiones tras la documentación oficial (2026-10-30, decidida)

Del owner, sobre `docs/research/lastfm-official/guia-implementacion-m22.md` §5.1, todas con la opción recomendada:

1. **O1:** un unlike de un Me gusta anterior a vincular **no** envía `unlove`: lo que no se llevó, no se retira.
2. **O2:** `albumArtist` no se envía en M22; se revisa con las escuchas reales.
3. **O3:** `cb` y la página de *callback* se mantienen en M22; retirarlos queda en `improvements.md`.
4. **O4:** el error 8 en `track.scrobble` es `unconfirmed`, sin reenvío (mismo criterio que D-293.3). En love sí se reintenta.
5. **O5:** un scrobble ignorado por el código 5 vuelve a `pending` y pausa hasta el día UTC siguiente, si la medición M5
   confirma la correspondencia por fila; sin ella, terminal y sólo en registros (D-293.16).
6. **O6:** la purga a 14 días conserva las 3 últimas `accepted` de cada usuario, para «Recently scrobbled».
7. **O7:** «N descartados» se muestra hasta que caducan las lápidas (14 días), sin botón de cerrar.
8. **O8:** nunca se usan imágenes de Last.fm (ToS 5.1.8); se corrigen los documentos que contemplaban pintarlas por URL.
   Sólo se ha leído la cláusula recortada: el owner queda avisado de leerla entera.

### D-295 · M22, preguntas del ADR-0034 (2026-10-30, decidida)

Del owner, con la opción recomendada, sobre `docs/decisions/0034-lastfm-scrobbling.md`:

1. **Q1:** el reparto 20/80 de D-67 se aplaza a M23, cuando haya tráfico de fondo que compita. M22 usa un freno común.
2. **Q2:** al revincular con **otra** cuenta se descartan también los `unconfirmed` y se vacía «Recently scrobbled»; el
   historial de Melora no se toca. Completa D-293.7.
3. **Q3:** «N descartados» y la hoja de desvincular hablan sólo de escuchas; un love abandonado queda en los registros.

### D-296 · Especificación de M22 aprobada (2026-10-30, decidida)

El owner aprueba `docs/specifications/m22-scrobbling.md` y `docs/decisions/0034-lastfm-scrobbling.md` (**aceptada**), con
las asunciones [DM-n], y corrige una: las escuchas descartadas al revincular con otra cuenta **no** cuentan en «N discarded»
de la tarjeta de la cuenta nueva; quedan en los registros. Empieza la implementación por piezas (spec §11; S1 ya hecha).

### D-297 · Cambiar de servidor olvida la sesión (2026-10-30, decidida)

Medido en la auditoría de M22: `changeServer` no borraba el acceso guardado, y al reabrir la app volvía a entrar quien
había marcado «Remember this device», aunque otro usuario hubiera sido el último en usar el aparato. El owner decide, con
la opción recomendada: **cambiar de servidor olvida la sesión**. Borra del aparato el acceso guardado y sus datos e intenta
cerrar la sesión en el servidor sin bloquear la salida; volver a ese servidor pide contraseña. Completa D-97. Solución
propia: Spotify no tiene equivalente.

### D-298 · M22, alcance del arreglo de sesión (2026-10-30, decidida)

Revisión y auditoría de sesión en FAIL por defectos anteriores a M22. El owner decide, con la opción recomendada: **una pieza
más (CF-8) con lo que rompe la garantía entre cuentas (F1, F2, M1, M2)**, su revisión y auditoría, y el paquete de M22. El
resto va a un milestone nuevo, «Sesión: endurecimiento», justo después de M22 (`improvements.md` §39,
`docs/quality/m22-review-audit.md`).

### D-299 · M22 APROBADO (2026-10-30, decidida)

El owner prueba el paquete `docs/quality/m22-test-package.md` y da su **APROBADO** a M22: «ya está probado y está todo
correcto». Migración 0045 aplicada e inmutable. M14 medido: revocar da error 9 (`mediciones-m22.md`). Lo que queda de sesión
va al milestone «Sesión: endurecimiento» (D-298, `improvements.md` §39).

### D-300 · M29, «Sesión: endurecimiento» (2026-10-30, decidida salvo Q1)

El owner elige M29 como siguiente milestone y aprueba `docs/specifications/m29-session-hardening.md`. Con la opción recomendada:
**Q2:** la sesión sin token de acceso se deja caducar. **Q3:** si el almacén no puede borrar la credencial, se sale y se avisa.
**Q1 abierta:** antes de decidir qué incluye «olvidar», pide investigar cómo resuelven este caso otras apps que usan Last.fm.

### D-301 · M29, qué incluye «olvidar» (2026-10-30, decidida)

Tras la investigación (`docs/research/m29-forget-local-data.md`), el owner decide **hacer lo que hacen las apps parecidas a Melora
con varios usuarios**. La referencia es Substreamer, comprobada en su código: su cierre de sesión borra los scrobbles pendientes y
las preferencias de disposición, porque «logging out is how you switch user or server». Por tanto, **cerrar sesión y cambiar de
servidor, por acción del usuario, borran del aparato la cola de escuchas sin enviar y las preferencias de vista de ese usuario**.
Una sesión terminada por el servidor no borra nada: no la pidió el usuario y se puede volver a entrar.

**Añadido propio, no visto en Substreamer:** antes de borrar, se avisa de cuántas escuchas se perderían, como Simple Last.fm
Scrobbler, porque es irreversible. Cambia lo que hacía cerrar sesión hasta ahora. Sólo alcanza al usuario actual: no se pueden
enumerar los demás sin abrir claves libres, que ADR-0017 prohíbe.

### D-302 · M29 APROBADO (2026-10-30, decidida)

El owner da su **APROBADO** a M29 tras probar E1 a E9 sobre la app real: el orquestador en el emulador y el owner en Windows
(`docs/quality/m29-test-package.md`). La prueba halló un fallo que la batería no veía, CF-18, arreglado y revisado. Sólo cambia
el cliente. Lo que queda, incluido el texto de «Sign out everywhere» con la sesión ya muerta, está en `improvements.md` §40.

### D-303 · M23, mixes: milestone elegido y preguntas de producto (2026-10-30, decidida)

Tras M29 el owner elige **M23**. Inventario y preguntas en `docs/discovery/m23-mixes-inventory.md`; investigación en
`m23-spotify-mixes.md` y `m23-lastfm-reads.md`. Decide, con la opción recomendada salvo donde se indica:

1. **Alcance (P3):** tres entregas. M23a, señales, readiness, 20/80 y loved sólo como señal, sin M22b. M23b, generación con
   Daily, Discovery y Deep Cuts, y Home y página de mix reales. M23c, Guardar como playlist, Artist, Genre y Radio. Las
   notificaciones de lanzamientos pasan a `future`.
2. **Mínimo de reproducibles (P10):** **sin mínimo**, se publica con 12 pistas aunque ninguna tenga audio, como ADR-0014. Elige
   esto en contra de la recomendación (un 30 % ajustable).
3. **Home (P1):** Quick picks con un servicio aparte, y «Because you played X» en ambas shells sólo con una semilla real.
4. **Just Landed (P2):** se retira; ya está «Recently added» (D-191).
5. **«Use my history for recommendations» (P11):** pasa al servidor. Apagado, se ignora el historial de Melora y sigue Last.fm.
6. **Nombres (P7):** **varios Daily numerados, como Spotify**, en contra de la recomendación (uno solo). **Hasta 6,** según los
   grupos de gustos claros, con tope configurable.
7. **Refresco manual (P8):** no, se renuevan solos.
8. **Tarjetas (P4):** todas las publicadas, sólo en Home.
9. **Portada (P6):** mosaico de D-41/D-277 con el título encima y el degradado como reserva.
10. **Espera (P9):** sólo el estado, mismo texto para `insufficient` y `warming`, y «Updated <fecha>» discreto en el mix.
11. **Canción que no gusta:** sin acción en M23; va a mejoras.
12. **«Save as playlist» (P5):** en la fila de acciones de la cabecera del mix.
13. **Medir Last.fm antes de diseñar:** sí, con un script que ejecuta el owner, como en M22. Hecho:
    `docs/research/lastfm-official/mediciones-m23.md`.

### D-468 · No registrar Melora en MetaBrainz por ahora (2026-12-21, decidida)

El owner creó la cuenta de MetaBrainz, pero decide **no darse de alta como supporter** (nivel Non-profit, $0). El
alta no desbloquea nada que Melora use: la API sigue sin clave, el top por artista depende del token de ListenBrainz
y el límite de 1 petición/s es igual para todos. Además pide una dirección de facturación. Con el tráfico actual no
le compensa. Si MetaBrainz pone problemas en el futuro, se registrará entonces.

Deroga **D-462.4** (registro antes de publicar), que deja de ser requisito para subir. Se quita del README la
sección de registro. **Se mantienen** la atribución en la app, que exige la licencia CC BY-NC-SA de las etiquetas,
y la nota de privacidad.

### D-467 · Milestone ListenBrainz APROBADO (2026-12-21, decidida)

El owner da su **APROBADO** al milestone ListenBrainz (A). Estado en ese momento:

- Batería de integración completa en `2fc25266`: 3649 passed, 1 skipped.
- Revisión y auditoría en PASS, incluido lo escrito después de las pruebas: LB-fix23 y LB-fix24.
- Pruebas en el emulador hechas por el orquestador con dos cuentas de prueba (sin token y con token), ya borradas.

Sigue sin subirse nada hasta que el owner lo diga (D-460). Siguen pendientes:

- ~~el registro en MetaBrainz antes de publicar (D-462)~~: derogado por D-468;
- la prueba de rc.4 en ZimaOS;
- que la app de Windows vuelva a apuntar a fenrirnode;
- las radios de joel, anotadas en improvements §124 O.5.

### D-466 · Milestone ListenBrainz: criterios tomados durante el desarrollo (2026-12-19, para que el owner los vea)

Tomados por el orquestador con el mandato del owner de terminar el milestone sin parar. Ninguno cambia una decisión
suya. Se pueden revisar al recibir el paquete de prueba.

1. **Desvincular Last.fm conserva los mixes** y la readiness: sólo se borran las señales y la sincronización. Los
   mixes se regeneran con el historial propio. Cambiar de cuenta de Last.fm sí borra lo derivado de la anterior.
2. **La purga de instancia de Last.fm sigue borrando los mixes de todos**, como hasta ahora (plan §1.9 y términos de
   Last.fm, 9.3). Después se regeneran con el historial propio y ListenBrainz.
3. **La purga de gracia** (`auth_error` vencido) sólo actúa si queda algo leído de Last.fm. Así no borra cada hora
   los mixes que se regeneran sin Last.fm.
4. **El lector de ListenBrainz reintenta en cada turno las capacidades con fallo sostenido**, que se excluyen de lo
   que se pide para los mixes. Si no, nunca se recuperarían.
5. **Las duraciones sólo se esperan de Last.fm.** ListenBrainz las aprende de paso y no deja un «Me gusta» esperando
   por una duración que nunca pedirá.
6. **Valores externos de ListenBrainz/MusicBrainz:** se quitan NUL, controles, sustitutos y controles bidi, y se
   descartan textos de más de 512 y duraciones de más de 24 h. Los demás caracteres de formato se conservan para que
   la clave coincida con la del catálogo.

Lo que queda abierto va a `docs/improvements.md` §124.

### D-465 · Daily Mix 1 sin grafo de similares legible: congelado (2026-12-12, decidida)

Mientras ningún proveedor aporte similares (hoy: Last.fm sin Pro y ListenBrainz aún sin lector ni filas), el
**Daily Mix 1 no se regenera**: conserva sus canciones hasta que vuelva a haber grafo. Descartada la alternativa de
regenerarlo sólo con lo conocido (escuchas y favoritos, sin descubrimientos). Coherente con S2-F2 (`6b766362`), que ya
deja intactos los Daily 2..N y «Because»; la re-revisión de S2 (M1) pide además no recalcular **Quick picks** sobre
ese plan sin grafo, porque `save_quick_picks` borra el conjunto antes de insertar.

### D-464 · Plan ListenBrainz: preguntas Q1-Q5 (2026-12-12, decidida)

Sobre `docs/plans/listenbrainz-graph-provider.md` (`8bdb21af`). El owner decide:

1. **Q1, token: variable de entorno**, como la clave de Last.fm (`MELORA_LISTENBRAINZ_TOKEN`). Corrige D-463.1, que
   partía de un dato erróneo del orquestador («como hoy la clave de Last.fm», que **no** se configura en Administración
   ni está cifrada). Caen S8c, S8ci y el formulario de C1.
2. **Q2 y Q3, lo guardado:** de **Last.fm sin Pro no se lee nada** (aristas, material, etiquetas ni duraciones); de
   **ListenBrainz caído se sigue leyendo lo guardado** hasta que caduque.
3. **Q4, atribución:** en Perfil → Recommendations → ListenBrainz **y** al pie de los mixes de género.
4. **Q5, usuario sin historial y sin Last.fm: mensaje explicado en Inicio** (p. ej. «Escucha música y aquí aparecerán
   tus mixes»), dentro de C3. El owner eligió primero «elegir artistas al empezar, como Spotify» y **lo rectificó** el
   mismo día: eso va a mejoras, fuera de este milestone.

### D-463 · ListenBrainz: títulos, almacenamiento, varios proveedores a la vez y apertura (2026-12-12, decidida)

Tras la enmienda de ADR-0002 (`c2ff535c`), el owner decide:

1. **Títulos y material por artista: cuenta de ListenBrainz del servidor.** El admin configura un token de ListenBrainz
   de instancia (como la clave de Last.fm, cifrado), que abre `top-recordings-for-artist` (top ordenado con título).
   **Sin verificar** que el token lo abra: el owner crea la cuenta y lo comprueba con un comando que se le da. Es una
   cuenta del administrador de la instancia, no de cada usuario, así que no contradice D-462.1.
2. **Almacenamiento unificado para todos los proveedores** (palabras del owner: *«unificar para que funcione con todos
   los proveedores; puede que dos o más proveedores funcionen a la vez dando recomendaciones»*). Elegido frente a las
   tablas paralelas que proponía el arquitecto.
3. **Varios proveedores a la vez: se usan todos los que funcionen.** Cada uno aporta sus similares y su material, el mix
   combina lo de todos, cada dato guarda su proveedor y las puntuaciones de proveedores distintos nunca se suman entre
   sí. **Sustituye a D-462.3** («Last.fm primero, ListenBrainz de reserva»).
4. **Aristas de Last.fm guardadas antes del 1-dic: no se leen mientras falte Pro.** No se borran; vuelven a usarse
   cuando haya Pro. Los artistas sin MBID no aportan similares de ListenBrainz.
5. **Radio y recomendaciones abiertas a todos**, igual que los mixes (amplía D-462.2): ninguna de las seis puertas
   `lastfm_link = linked` de la personalización exige ya Last.fm vinculado.

Consecuencia aplicada, no preguntada: una instancia **sin clave de Last.fm configurada** simplemente no tiene ese
proveedor funcionando, y los mixes salen de los que sí funcionen.

### D-462 · Milestone ListenBrainz: alcance y fuentes (2026-12-12, decidida)

El owner da paso al milestone de ListenBrainz y decide, con las opciones recomendadas:

1. **Alcance en dos milestones.** Primero **(A)**: ListenBrainz (+ MusicBrainz) como fuente **de instancia** de
   artistas similares, pistas por artista y etiquetas para los mixes, sin cuenta de ningún usuario. Después, en un
   milestone propio, **(B)**: vinculación por usuario (envío de escuchas, sincronización de likes, aviso de que las
   escuchas pasan a ser públicas, emparejado de pistas con MusicBrainz).
2. **Mixes para todos.** Cualquier usuario con historial en Melora recibe mixes, haya vinculado Last.fm o no.
   **Deroga D-14** (y lo que ADR-0002 §2.4 y los ADR de generación fijan sobre la puerta `lastfm_link = linked`).
3. **Grafo: Last.fm primero, ListenBrainz de reserva.** Con Pro, Last.fm como hasta ahora; sin Pro (`pro_required`),
   ListenBrainz. Nunca se mezclan puntuaciones de las dos fuentes en la misma arista.
4. **Registro en MetaBrainz (plan Non-profit):** lo hace el owner **antes de publicar**; se comprueba antes de la
   subida, no bloquea el plan ni el código.

Medido el mismo día, para el plan: en `melora` hay 116 artistas con canal de YouTube Music y 82 con MBID
(`artist_provider_ref`, `musicbrainz_url`), resueltos por el bucle de MusicBrainz que ya existe.

### D-461 · Aviso «Last.fm requiere Pro» APROBADO (2026-12-11, decidida)

El owner da el APROBADO a la pieza del aviso Pro (hasta `eeabc23d`), con el registro de prueba en
`docs/quality/lastfm-pro-required-test-package.md`. Sin ver por el orquestador: el escritorio de Windows, la foto de
perfil y la tarjeta de Inicio. Por D-460 **no se publica**: queda en local hasta que llegue ListenBrainz, que es el
siguiente milestone y se empieza cuando el owner lo confirme.

### D-460 · Aviso Pro: mixes viejos en Inicio y publicación (2026-12-11, decidida)

Tras recorrer el aviso en el emulador (`docs/quality/lastfm-pro-required-test-package.md`). El owner decide:

1. **Mixes generados antes de la pausa:** se dejan como están en Inicio, sin aviso. El aviso vive en Perfil →
   Recommendations → Last.fm y en Administración → Proveedores. La tarjeta «Recommendations paused» sólo sale sin mixes.
2. **Publicación:** nada aún. La pieza queda en local y se publica junto con ListenBrainz.

### D-459 · Last.fm exige Pro: aviso, likes retenidos y proveedores adicionales (2026-12-11, decidida)

Medido en la instancia del owner: `user.getTopArtists` devuelve `403 {"error":33,"message":"Pro Required ..."}`. Desde
~2026-12-01 Last.fm exige Pro al dueño de la clave para todo salvo scrobble, now playing y autenticación
(`docs/research/lastfm-pro-alternatives.md`). Sin señales, la personalización se queda en `insufficient` y no hay mixes;
Melora trataba el 33 como `unreadable` (reintento silencioso cada 24 h) y en love/unlove **borraba** el elemento de la cola.

Decisiones del owner:

1. **Last.fm no se elimina.** Sin Pro, Melora **lo avisa claramente**; con Pro, sigue como hoy.
2. **Proveedores adicionales, de forma aditiva** (sin romper los existentes): **ListenBrainz, YouTube Music related y
   Deezer**, los tres como candidatos.
3. **Antes de confirmar ninguno y de escribir su código: investigación profunda de sus términos.** Si hay algo raro o es
   de pago, **se descarta**.
4. **La UI del cliente cambia** para adaptarse a los nuevos proveedores de recomendaciones.
5. **Likes retenidos sin Pro:** al recuperar Pro se envía **sólo el estado final** de cada pista, no el historial.
6. **Orden:** primero una pieza corta con el **aviso** del error 33 (Administración y tarjeta de Last.fm), sin
   reintentos inútiles y con los likes retenidos; después el proveedor nuevo como milestone propio.

#### D-459 · ampliación (2026-12-11)

7. **Aviso en Administración: chip «Necesita Pro» en el proveedor y además un banner** arriba (como el de copias).
8. **Los likes viven en el servidor y se sincronizan con cada proveedor que el usuario haya vinculado** (palabras del
   owner, resumidas): el like se registra en la base local de Melora, que es la copia propia; si el usuario vinculó su
   cuenta en uno o varios proveedores, el like se envía a esos y sólo a esos; y a la inversa, lo que ya tenga like en
   esos proveedores se trae al local. Las dos copias deben quedar siempre sincronizadas. Un proveedor que el usuario no
   vinculó se ignora: los likes son personales. Consecuencia para Last.fm: los likes que no llegaron desde el 1-dic se
   reenvían por reconciliación (local contra lo enviado), sólo el estado final, cuando la clave tenga Pro.
9. **Términos** (`docs/research/recommendation-providers-terms.md`): ListenBrainz + MusicBrainz **apto con
   condiciones**; **Deezer descartado** (acceso sólo por aprobación, alta cerrada, prohíbe copia local y facilitar
   descargas); **YouTube Music `related`/radio descartado** (el owner confirma la regla literal: no se suma volumen que
   arriesgue un bloqueo de IP que tumbaría búsqueda y descargas).
10. **ListenBrainz/MusicBrainz:** el owner **registra el proyecto Melora en el plan Non-profit de MetaBrainz** (gratis),
    y la app muestra la atribución donde se usen sus datos (las etiquetas de MusicBrainz son CC BY-NC-SA). User-Agent
    con contacto genérico del proyecto, 1 petición/s por instancia y trabajos repartidos con jitter.
11. **Likes previos al vínculo: se envían también** (deroga D-294.1 / ADR-0034 §7 en ese punto). Al vincular y al
    reconciliar, todos los Liked del usuario van al proveedor, sólo el estado final de cada pista.
12. **Perfil → «Last.fm» pasa a ser un menú de recomendaciones** (nombre propuesto: «Recommendations» /
    «Recomendaciones», subtítulo «Services that learn from what you play» / «Servicios que aprenden de lo que
    escuchas»; solución propia, revisable). Al entrar, la lista de proveedores de recomendación **configurados y
    habilitados en el servidor**; los no configurados no aparecen. Al pulsar uno, su propia pantalla (la de Last.fm es
    la actual: conectado, conectar/desconectar…); cada proveedor tiene la suya, no tiene por qué ser igual.
13. **El banner de «Necesita Pro» va en Administración → Proveedores**, junto al estado del proveedor (bajo
    «Configurado»/«Probado»), no en el menú del perfil. Color: **advertencia ámbar**, no error rojo — la clave
    funciona y el scrobbling sigue; lo que falta es la suscripción (propuesta del orquestador, revisable).

### D-458 · Compose en la raíz importable en ZimaOS (2026-12-09/10, decidida)

El compose de `v1.0.0-rc.3` **no se importa en ZimaOS**. El importador no resuelve `${VAR:-x}` (el puerto aparece como
`-8000>`) y toma `<rol>`/`<ROL>` como huecos por rellenar. El owner pide también que los adjuntos de la release
sean solo los clientes y que haya un `docker-compose.yml` en la raíz del repositorio. Lo que se decidió, con las
mediciones de las pruebas A-G en su ZimaOS (`docs/research/zimaos-compose-import.md`):

1. **La release lleva solo clientes como adjuntos:** APK, instalador de Windows y AppImage, más el código fuente que
   pone GitHub. El `docker-compose.yml` va en la raíz y se enlaza desde el README. `PARAMETERS.md` y los avisos de
   terceros se quedan en el repositorio.
2. **Compose corto, sin scripts incrustados** (imagen `melora-postgres`), con una **etiqueta fija** y nunca `latest`.
3. **Instalación limpia:** en el ZimaOS no hay nada instalado, así que no hace falta migración.
4. **Medios y copias en carpetas de `/DATA`** por defecto, visibles desde Archivos.
5. **Sin `.env.example`** en la raíz.
6. `restore` va en su propio fichero. La subida de etiqueta del compose es su propio commit antes de cada tag. Las
   dos, con la recomendación del ADR-0053.
7. **Red: red propia del proyecto** (`networks:`). Medido: ZimaOS la respeta al importar y al editar y guardar, y la
   base de datos queda aislada de los demás contenedores del equipo. Elegida frente a la red puente con `links`.
8. **Permisos: Melora prepara sus carpetas.** Al arrancar, si la raíz montada está **vacía y es de root**, el
   entrypoint le pone el usuario de Melora como dueño. Solo esa raíz, nunca una carpeta con contenido. Enmienda la
   prohibición de `chown` del ADR-0051 en ese caso acotado. En ZimaOS no hace falta (crea las carpetas 0777); en un
   Docker corriente sí (medido: 0755 de root y `Permission denied`).

Además, del mismo conjunto de mediciones: la base tarda unos 50-60 s en crearse en ese equipo, así que hace falta
`start_period` amplio en los healthchecks.

### D-457 · M26 APROBADO y publicación de v1.0.0-rc.3 (2026-12-09, decidida)

El owner da su **APROBADO** a M26 (endurecimiento y release) y pide publicar la versión. Elige, con la opción
recomendada, **`v1.0.0-rc.3`**, una pre-release, y no la `v1.0.0` estable: ZimaOS y Linux aún no se han probado con
las imágenes publicadas, y una estable pondría `latest`.

Antes del APROBADO, todo verificado sobre `ff63d87a` (`docs/quality/m26-test-package.md`):

- **Revisión y auditoría:** PASS sobre todo el milestone.
- **Baterías:** unidad 10075, integración 3412, cliente 5678 y e2e 42.
- **Ensayo de la release** en GitHub: verde.
- **Descarga real** con las imágenes nuevas.
- **Ensayo de la actualización** del stack de desarrollo.
- **Stack real del owner:** lo actualizó él con `build` y `up -d`.
- **Clientes del ensayo, recorridos por el orquestador contra ese servidor:**
  - en el emulador Android: login, reproducción, descarga nueva, Administración y copia;
  - en el PC del owner con Windows: reproducción, licencias de libmpv y FFmpeg y la cola de Administración.

Lo bajo que no se arregló sigue en `docs/improvements.md` §120-§123. Siguiente paso: el owner prueba en ZimaOS, con
las imágenes de `1.0.0-rc.3`, los dos fallos que originaron M26. Si van bien, se publica la `v1.0.0` estable.

### D-456 · M26 P22: la limpieza de referencias abarca producción y pruebas (2026-12-06, decidida)

El piloto sobre `MeloraServer/src/melora/audit` midió el ritmo: el parche automático (D-434) quita alrededor de un
tercio de las referencias, y el pase a mano reescribe unas 9 por turno de agente. Quedan aproximadamente 15.000
referencias en comentarios y docstrings: servidor `src/` 5.800, pruebas del servidor 4.400, cliente `lib/` 3.250 y
pruebas del cliente 1.600. Eso son unos 35 encargos. El owner elige **limpiar todo, producción y pruebas**, dentro de
M26. Se descartaron sólo producción (opción recomendada, con las pruebas aplazadas) y sólo el parche automático.

### D-455 · M26 P21: el e2e del compose de la release corre en `release.yml` y bloquea la publicación (2026-12-06, decidida)

ADR-0046 dejó las pruebas fuera del workflow de release: la batería local era la puerta antes de cada tag. P21 propone
un job que ejecute `tests/e2e/test_release_compose.py` (P20), que sólo necesita Docker —levanta el compose de
despliegue con su propio PostgreSQL— y ningún secreto. El owner elige, con la opción recomendada, **que el job corra
también en el ensayo (`workflow_dispatch`) y que las imágenes y la release dependan de él**: si falla, no se publica.
La batería completa (unidad, integración) sigue siendo local, como dice ADR-0046. Se descartaron el job sólo
informativo y dejarlo todo en local.

### D-454 · M26: el aviso de carpeta de copias sin escritura se muestra en Administración (2026-12-06, decidida)

La revisión de P19 encontró que `api` guarda con `set_backup_volume_warning()` el aviso de que `/backups` no admite
escritura, pero nada lo lee: sólo queda en el log y las copias fallan sin que el Owner lo vea. El owner elige, con la
opción recomendada, **exponerlo en el estado de copias que ya consulta Administración y pintarlo en el cliente como
aviso persistente**, en M26. Se descartó sólo documentarlo.

### D-453 · M26: el compose de desarrollo fija PUID/PGID 999 (2026-12-06, decidida)

P18a puso `PUID=1000` en la imagen; el compose de desarrollo (el del stack del owner) no fijaba PUID, así que al
reconstruir pasaría de 999 a 1000 y una carpeta del anfitrión de 999 dejaría de admitir escritura. El owner elige, con
la opción recomendada, que **el compose de desarrollo pase `PUID: ${PUID:-999}` y `PGID: ${PGID:-999}`**: su stack no
cambia al reconstruir. El publicado sigue en 1000. Se descartó pasar desarrollo a 1000.

### D-452 · M26: el compose mínimo conserva un bloque de «ajustes habituales» (2026-12-06, decidida)

La revisión de P18b (`f87abf19`) bloqueó: las variables retiradas que un `.env` fije dejan de llegar sin aviso
(`MELORA_NIGHTLY_BACKUP_ENABLED=false` ya no apaga la copia, `MELORA_BACKUP_TIMEZONE` vuelve a UTC,
`MELORA_TRUSTED_PROXIES` deja de funcionar y rompe su e2e), y en ZimaOS sólo se editan desde la interfaz las variables
que lista el compose. El owner elige, con la opción recomendada, **un bloque opcional de ajustes habituales en el
compose publicado**: `MELORA_TRUSTED_PROXIES`, `MELORA_NIGHTLY_BACKUP_ENABLED` (`:-true`), `MELORA_BACKUP_TIMEZONE` y
`MELORA_WORKER_SLOTS` (`:-4`). El resto va a `PARAMETERS.md`, que explica cómo añadirlas. Matiza D-432.2. Se descartó
el mínimo estricto.

### D-451 · M26: `PUID`/`PGID` se quedan en el compose mínimo (2026-12-06, decidida)

P18a (`5c318957`) puso en la imagen `PUID=1000`/`PGID=1000` como defecto. Para P18b, el owner elige, con la opción
recomendada, que **`PUID: ${PUID:-1000}` y `PGID: ${PGID:-1000}` sigan visibles en el ancla de aplicación del compose**,
junto a las dos rutas del anfitrión a las que afectan: son lo que arregla una carpeta de pistas de otro usuario (su
fallo en ZimaOS). Se descartó sacarlos a `PARAMETERS.md`.

### D-450 · M26: el `postgres` de desarrollo lleva también CHOWN y FOWNER (2026-12-06, decidida)

La revisión de D-449 midió que, con sólo DAC_OVERRIDE/SETGID/SETUID, el arranque oficial de la imagen no puede
corregir un fichero de `pgdata` que no sea de `postgres` (no arranca: `chown … Operation not permitted`) y deja dos
líneas `chmod … Operation not permitted` en cada arranque. El owner elige, con la opción recomendada, **las mismas cinco
capacidades que el publicado** (CHOWN, DAC_OVERRIDE, FOWNER, SETGID, SETUID), para conservar esa autocorrección. Se
descartó dejar el mínimo estricto y documentar el síntoma.

### D-449 · M26: `postgres` se endurece con lo mínimo medido (2026-12-06, decidida)

La auditoría de D-447/D-448 (improvements §123 A) señaló que `postgres` seguía con las capacidades por defecto de
Docker y sin `no-new-privileges`, en los dos composes. El owner elige, con la opción recomendada,
**`no-new-privileges` + `cap_drop: [ALL]` + sólo las capacidades que se midan necesarias quitándolas una a una**,
comprobado con las e2e de arranque y de secretos de base. Se descartaron poner sólo `no-new-privileges` y dejarlo como
está.

### D-448 · M26: el servicio `restore` se endurece igual que `api` (2026-12-06, decidida)

Tras aplicar D-447 (`8d863266`), con las capacidades medidas `CHOWN, DAC_OVERRIDE, SETGID, SETPCAP, SETUID`, el
servicio `restore` seguía con todas las capacidades, aunque usa el mismo entrypoint. El owner elige, con la opción
recomendada, **las mismas cinco capacidades y `no-new-privileges` en el `restore` de los dos composes**, medido con la
e2e de restauración (con `--key-file`). Se descartó dejarlo como está y documentarlo.

### D-447 · M26: `no-new-privileges` y `cap_drop: [ALL]` en `api` y `worker`, con lo mínimo (2026-12-06, decidida)

Pendiente de la auditoría de F9 (H3, improvements §30.14). Cada contenedor arranca como root sólo para ajustar
PUID/PGID y hacer suyas las carpetas de datos, y luego baja de privilegios. El owner elige, con la opción
recomendada, **`security_opt: [no-new-privileges:true]` + `cap_drop: [ALL]` + `cap_add` sólo con lo que el arranque
necesita**, medido en Linux con la e2e (arranque, PUID distinto y restore). Riesgo aceptado: ZimaOS no se prueba
aquí. Se descartaron sólo `no-new-privileges` (protege menos) y dejarlo documentado.

### D-446 · M26 P14: `MELORA_METRICS_PORT` llega a `api` en los dos composes (2026-12-06, decidida)

Las métricas Prometheus (ADR-0050) leen `MELORA_METRICS_PORT`, y si está vacía no se abre ningún puerto. Hay una
prueba que exige que toda variable que lee el servidor llegue al contenedor. El owner elige, con la opción
recomendada, **la misma línea `MELORA_METRICS_PORT: ${MELORA_METRICS_PORT:-}` en el servicio `api` de los dos
composes**, igual que en D-443. El compose **no publica** el puerto: quien quiera las métricas lo publica en su red.
Se descartaron ponerla sólo en el compose de desarrollo (y dejar la del release para P18b) y no ponerla en ninguno;
las dos necesitaban una excepción en la prueba.

### D-445 · M26 P10: tope de tamaño en `MELORA_TRUSTED_PROXIES` (2026-12-06, decidida)

La auditoría de P10b mostró que, aun rechazando `0.0.0.0/0` y `::/0`, rangos como `0.0.0.0/1,128.0.0.0/1` confían en
casi todo internet. El owner elige, con la opción recomendada, **rechazar al arrancar las redes más amplias que /8 en
IPv4 y /16 en IPv6**, con mensaje claro; una IP pública concreta (/32) sigue valiendo. Se descartaron sólo redes
privadas (dejaría fuera un proxy con IP pública) y sólo avisarlo en la documentación.

### D-444 · M26 P10: el log de acceso recorta la IP del cliente (2026-12-06, decidida)

El log de acceso de Uvicorn escribe la IP de cada petición en la salida de `api`, que Docker guarda en disco; con
`MELORA_TRUSTED_PROXIES` sería la IP real de cada usuario. En base no se guarda ninguna. El owner elige, con la opción
recomendada, que **el log de acceso guarde sólo la red (/24 en IPv4, /48 en IPv6)**, nunca la IP completa; el límite
por IP sigue usando la IP real, sólo en memoria. Con prueba que lo fije. Se descartaron quitar la IP del log (no se
podría comprobar el proxy) y dejarla documentada.

### D-443 · M26 P10: `MELORA_TRUSTED_PROXIES` llega a `api` en los dos composes (2026-12-06, decidida)

P10 (ADR-0049) añade la variable opcional `MELORA_TRUSTED_PROXIES`. La prueba de arquitectura AT-9 exige que todo
ajuste que lee el proceso lo pase el compose. El owner autoriza, con la opción recomendada, añadir
`MELORA_TRUSTED_PROXIES: ${MELORA_TRUSTED_PROXIES:-}` al servicio `api` de `MeloraServer/docker-compose.yml` **y** de
`MeloraServer/deploy/docker-compose.yml`. Vacía (el defecto) se comporta como hasta ahora. Se descartaron sólo el de
desarrollo (en despliegue no se podría activar) y ninguno (roja abierta y variable inalcanzable en Docker).

### D-442 · M26: también el `restore` del compose publicado monta `keyring` con escritura (2026-12-05, decidida)

Al aplicar D-441 apareció un segundo servicio `restore`, en `MeloraServer/deploy/docker-compose.yml`, que es el
compose publicado y el que usa la instancia real del owner. Sin el mismo cambio, `restore --key-file` sólo serviría en
desarrollo. El owner autoriza, con la opción recomendada, cambiar **sólo** esa línea (`keyring:/keyring:ro` → con
escritura) en el servicio `restore` del compose publicado; `api` y `worker` no cambian. La prueba de arquitectura de
los escritores del llavero pasa a vigilar los dos composes. Se descartó dejarlo sólo en desarrollo.

### D-441 · M26: el servicio `restore` monta `keyring` con escritura (2026-12-05, decidida)

Para `restore --key-file` (pieza 3 de ADR-0052), el owner autoriza cambiar **sólo** el montaje de `keyring` del
servicio `restore` en `MeloraServer/docker-compose.yml`, de `keyring:/keyring:ro` a escritura. `api` y `worker` no
cambian; el servicio sólo arranca con el perfil `restore`. Una prueba de arquitectura fija qué servicios escriben en
`keyring`. Se descartaron dejar fuera `--key-file` y un compose de override aparte.

### D-440 · M26: aviso de frescura no probada tras restaurar (2026-12-05, decidida)

Pieza 4 de ADR-0052 (el aviso persistente en Administración cuando se importa el diario sin el punto de control de
la copia). Respuestas del owner, las dos con la opción recomendada:

1. **Quién lo ve y quién lo descarta:** lo ven Owner y Admin; **sólo el Owner** lo descarta, con un permiso nuevo
   exclusivo del Owner. El descarte se hace desde la app y queda auditado.
2. **Copia sin fecha legible:** el aviso se muestra igual, sin fecha («…posteriores a la copia restaurada…»). La
   fecha sale del nombre de la carpeta de la copia: es declarada, no autenticada.

Diseño adoptado (system-architect): el estado vive en un fichero del directorio de instancia, no en una tabla, porque
`restore` escribe con el esquema de la copia y una tabla viajaría en el volcado y reabriría el aviso; tampoco se
deriva de la auditoría, que tiene retención. Lectura dentro de `GET /api/v1/admin/status/backup`; descarte en
`POST /api/v1/admin/backups/restore-notice/dismiss`.

### D-439 · M26: forma de la restauración en una máquina nueva (2026-12-04, decidida)

Sobre ADR-0052 (tras medir un primer arranque completo y una lectura de seguridad), el owner decide:
1. **Automático**: `restore` reconoce solo una instancia nueva, sin bandera ni declaración (frente a la recomendada
   `--new-instance=<id>`). Se mantienen todas las comprobaciones mecánicas del destino y de la copia; si alguna falla,
   se niega y remite a la ceremonia tecleada. Acepta, sabiéndolo, que una cuenta borrada después de la copia puede
   volver si no se trae el llavero entero, y que nadie declara que el destino es nuevo.
2. **`restore --key-file`** verifica la clave contra la copia antes de tocar nada y la instala; `restore` pasa a poder
   escribir en el llavero.
3. **Aviso persistente en Administración** hasta que el Owner lo descarte cuando se restaura sin el punto de control de
   la instancia original, además de la auditoría.
Con pérdida medida (`records_lost > 0`) sigue mandando D-404: ceremonia en terminal.

### D-438 · M26: restaurar en una máquina nueva sin ceremonia interactiva (2026-12-04, decidida)

P9b-2 midió que restaurar una copia real en una instancia **nueva** funciona, pero `api` no arranca hasta ejecutar
`melora journal import-from-backup <copia> --accept-journal-loss`, que exige teclear declaraciones en un terminal
interactivo; además hay que llevar a mano la clave maestra al llavero (modo 600, UID 1000) y dar permisos a la copia
trasladada. El README no explica nada de eso. Entre documentar y probar con un terminal simulado, sólo documentar o
**simplificar la restauración**, el owner elige **simplificar**: restaurar en otra máquina no debe exigir la ceremonia
interactiva del diario. El diseño (qué garantía de M25 se conserva y cómo) va a un ADR antes de tocar código.

### D-437 · M26: fallos de la base que no se arreglan esperando (2026-12-04, decidida)

P5c separa «PostgreSQL no responde» (se sigue reintentando) de «contraseña rechazada» y «la base no existe», que salen
con código 5 y un mensaje que nombra el rol o la base y la variable a revisar. Con `restart: unless-stopped`, Docker
relanza el contenedor igualmente. El owner decide **dejar que Docker reinicie** (con su espera creciente): el log repite
el mismo mensaje claro y, al corregir la variable, el contenedor arranca solo. No se cambia la política del compose ni
el proceso se queda esperando.

### D-436 · M26: usuario del contenedor y carpeta de copias (2026-12-04, decidida)

Tras medir P1a (la imagen corre como UID 999 y no puede escribir en carpetas del anfitrión de otro usuario), el owner
decide sobre ADR-0051, que pasa a Accepted:
1. El compose publicado trae `PUID`/`PGID` **1000 por defecto**; las instalaciones existentes re-`chown`an una vez sus
   volúmenes internos al actualizar.
2. Si `/backups` no se puede escribir al arrancar, Melora **arranca sin copias y avisa** en Administración; la carpeta
   de pistas sí impide arrancar.

### D-435 · M26: plan aprobado (2026-12-04, decidida)

El owner aprueba `docs/specifications/m26-hardening.md` (P0-P28) y pasa a Accepted ADR-0048 (contraseñas internas
generadas), ADR-0049 (proxy de confianza e IP real) y ADR-0050 (métricas). Se empieza por P0 y P1.

### D-434 · M26: preguntas del plan (2026-12-04, decidida)

Sobre `docs/specifications/m26-hardening.md` §6:

1. **Q1:** si los fallos de ZimaOS no se reproducen fuera de ZimaOS, **no** se prueba en su ZimaOS: se endurece lo
   sospechoso (permisos de las carpetas, validación de `MELORA_PUBLIC_URL`) a ciegas, y se dice así.
2. **Q4:** si se confirma el problema de permisos (UID 999), **`PUID`/`PGID`** opcionales, al estilo LinuxServer.
   Necesita ADR propio.
3. **Q3:** métricas **apagadas por defecto**.
4. **Q2:** limpieza de comentarios **mixta**: un script genera un parche que sólo quita referencias sueltas que no
   cambian el sentido (`(D-123)`, `§110`…), se revisa y se comprueba que no toca código; los comentarios que cuentan
   historias los reescriben agentes con Edit. Es una **excepción explícita del owner** a la regla de no escribir
   ficheros del árbol desde el shell, limitada a ese parche y a `git apply`.
5. **Q5** (decidida por el orquestador por el texto de D-432: «ninguna referencia externa a nada»): la limpieza
   incluye también `M<n>`, `P<n>` y códigos de hallazgo como `A14-R1`.

### D-433 · M26: alcance y despliegue (2026-12-04, decidida)

Tras el descubrimiento (`docs/specifications/m26-discovery.md`), el owner decide:

1. **Sus fallos en ZimaOS** fueron al **cambiar dónde se monta `/data/media`** y al **cambiar `MELORA_PUBLIC_URL`**
   (no las contraseñas de la base). Los dos se reproducen y se arreglan en M26 con prioridad. Sospecha sin medir para
   el primero: la imagen corre con UID 999 y la carpeta nueva no es suya.
2. **Carpetas configurables por el usuario:** sólo **la de las pistas descargadas** y **la de las copias de
   seguridad**, como rutas del anfitrión. Todo lo demás, en volúmenes de Docker que no hay que tocar.
3. **Contraseñas internas de la base:** se **generan solas** en el primer arranque y se guardan en un volumen; el
   usuario no escribe ninguna. Se mantiene la separación de roles (ADR-0004 §7.1). Necesita ADR.
4. **Imagen:** `latest` en el compose.
5. **Proxy:** variable opcional para declarar el proxy de confianza; con ella, IP real y límites por IP. Sin ella,
   todo como hoy. La IP **no** se guarda en las sesiones.
6. **Entran además:** avisos de licencias de terceros (libmpv incluida), plazo para las conexiones SSE colgadas,
   pruebas de punta a punta con el compose de la release, y observabilidad (métricas).

### D-432 · M26: requisitos del owner antes de empezar (2026-12-04, decidida)

El owner abre M26 (endurecimiento y preparación de la release final) con estos requisitos:

1. **Despliegue robusto.** Tuvo errores al cambiar parámetros del servidor en su ZimaOS. No es el foco de M26 —puede
   ser cosa de ZimaOS—, pero la revisión general debe tenerlo en cuenta. Si tras M26 sigue pasando, se abre un
   milestone específico.
2. **Compose mínimo.** El `docker-compose.yml` de despliegue lleva **sólo** las variables imprescindibles para que el
   contenedor arranque, y **sólo** los volúmenes imprescindibles (p. ej. la carpeta de las pistas). Debe desplegar
   siempre. El resto de parámetros va a una **documentación aparte** que el usuario consulta para ajustar lo que
   quiera, parámetro a parámetro.
3. **Variables compartidas en un solo sitio.** Las variables repetidas entre `api` y `worker` se definen una vez, si
   es posible.
4. **Comentarios del código sin referencias internas.** Fuera los `§NNN`, `D-NNN`, `ADR-NNNN`, rutas a `docs/` e
   historias de cómo se descubrió algo. Un comentario dice qué hace la función, la clase o la línea; se conserva una
   frase corta del **porqué** sólo cuando sin ella alguien podría «arreglar» el código y romperlo. Alcance: servidor
   y cliente, **incluidas las pruebas**. Fuera de alcance: la copia de `audio_service_win` en `third_party/` (y su
   `MELORA_PATCH.md`, que es documentación). Medido al decidirlo: ~8.300 referencias en ~1.960 ficheros.

### D-431 · M31 APROBADO (2026-12-04, decidida)

El owner da su **APROBADO** a M31 (controles de reproducción del sistema en Android y Windows) y pide subirlo a
GitHub. Antes, a petición suya, el orquestador repitió la prueba de Android en el emulador con el APK de release del
`main` final: notificación con carátula, sus botones, teclas de auricular y segundo plano, sin regresiones. En Windows,
la copia parcheada de `audio_service_win` (ADR-0047 §10, parches 1-3) cierra W-D1, W-D2 y W-D3, con revisión y
auditoría PASS sobre la build entregada (`f4f7d764`). Los tres defectos se reportaron arriba con su cuenta
(audio_service_win #7, #8, #9). Quedan anotados, sin bloquear, los nits del plan P7 (tercera tanda). El siguiente
milestone lo decide el owner.

### D-430 · M31: el «Me gusta» sale de la notificación (2026-12-03, decidida)

La auditoría de seguridad de M31 encontró que `audio_service` 0.18.19 responde a cualquier app que se conecte como
navegador multimedia, porque `onGetRoot` no filtra quién llama. Así, cualquier app instalada podría lanzar la acción
`like` y marcar o desmarcar la pista que suena en la cuenta del usuario. Se ofrecieron tres opciones: aceptarlo
documentado (la recomendada), una lista de apps permitidas, o quitar el corazón.

El owner elige **quitar el corazón de la notificación y de la pantalla de bloqueo**. Sustituye a D-428.1: quedan
**anterior, play/pausa, siguiente y barra de progreso**. Desde fuera de la app ya no se puede escribir nada en el
servidor. Los controles de transporte siguen alcanzables por otras apps, como en cualquier reproductor.

### D-429 · M31: plan aprobado (2026-12-03, decidida)

El owner aprueba `docs/specifications/m31-system-media-controls.md` y ADR-0047, que pasa a Accepted, con el orden de
piezas P0-P10. Queda dentro de M31, si la medición lo confirma, el riesgo de que con la pantalla bloqueada se pierdan
escuchas para Last.fm (P2b).

### D-428 · M31: preguntas de producto (2026-12-03, decidida)

El owner responde a `docs/research/m31-system-media-controls.md` §7, todas con la opción recomendada:

1. **Botones en Android (notificación y bloqueo):** anterior, play/pausa, siguiente, barra de progreso arrastrable y
   «Me gusta». Si el corazón no se comporta en la build de release, se cae a los básicos y se le avisa.
2. **«Me gusta» del sistema:** siempre a «Canciones que te gustan», igual que el corazón de la app.
3. **Ciclo de vida en Android:** el patrón de la plataforma. Al quitar Melora de recientes, si suena sigue y si está en
   pausa se cierra todo. En pausa, la notificación se puede descartar y el sistema la retira tras un rato.
4. **Windows:** el panel de medios del sistema siempre activo, sin ajuste para ocultarlo.
5. **Pantalla de bloqueo:** título, artista y carátula.
6. **Al cerrar sesión con música:** se para y se retiran la notificación y el panel de Windows.

### D-427 · M31: controles de reproducción del sistema, Android y Windows juntos (2026-12-03, decidida)

El owner reporta que en el móvil no aparece el reproductor en la barra de notificaciones ni en la pantalla de bloqueo.
No es una regresión: los controles del sistema **nunca se implementaron**. D-125 los dejó fuera de M18 como «milestone
propio» y `docs/improvements.md` §8 los tenía apuntados. El cliente no depende de `audio_service` ni declara un servicio
en primer plano. El owner decide, **en contra de la recomendación** (Android primero), hacer **Android y Windows en el
mismo milestone (M31)**:

- **Android:** notificación con controles, pantalla de bloqueo, botones de auriculares y Bluetooth, y servicio en primer
  plano.
- **Windows:** teclas multimedia y panel de medios del sistema.

No sabe si la música sigue sonando con la pantalla bloqueada; se medirá en el emulador al empezar.

### D-426 · Compose para ZimaOS: se abandona sin subir (2026-12-03, decidida)

Se probó un compose propio para importarlo en ZimaOS. Arranca y funciona, pero el formulario de edición de ZimaOS
rechaza **cualquier** cambio con `invalid user override: generated override does not reproduce submitted Compose`,
también tras quitar el bloque `configs:`. En Docker sin ZimaOS el mismo compose se modifica bien, porque cambiar una
variable sólo recrea ese contenedor. El código de ZimaOS que da el error no es público. Sin acceso por SSH a su servidor
ni un ZimaOS local, el owner lo deja: **no se sube nada al repositorio**.

### D-425 · Qué se publica en cada release (2026-12-03, decidida)

El owner pide que GitHub Actions publique, en cada release, las imágenes Docker del servidor para su ZimaOS, un APK
de Android, un `.exe` de Windows y una imagen de Linux. También pide las notas de cambios y que todo use su icono
`melora-logo.png`. Decide, con las opciones recomendadas:

- **APK:** firmado con una clave propia guardada como secreto del repositorio, con una copia para el owner.
- **Windows:** instalador de Inno Setup.
- **Linux:** AppImage, sin probar todavía, «para probarlo a futuro».

Las imágenes son dos (`melora-api` y `melora-worker`), porque ADR-0010 las separa. Detalle en ADR-0046.

### D-424 · El repositorio se publica entero, con el historial reescrito (2026-12-03, decidida)

Repositorio público `twindragon97/Melora`, con todo: cliente, servidor, `docs/` y la configuración de los agentes. El
owner lo decide sabiendo que también se publican sus citas literales, las rutas de su equipo y las IP de su red
privada. Antes de subir:

1. **Autor:** el correo de los commits pasa a ser el de su cuenta de GitHub. Lo nombra él para que se publique.
2. **Un dato de prueba** se sustituye en todo el historial, a petición suya.

Antes se pasó gitleaks sobre las 3289 versiones: 76 coincidencias, todas datos de prueba o parámetros públicos de
YouTube Music. La clave maestra del servidor nunca estuvo en el historial.

### D-423 · Licencia: GPL-3.0-or-later (2026-12-03, decidida)

Cierra D-61 y pasa ADR-0013 a Accepted. El owner elige GPL-3.0, en la forma «o posterior», con las opciones
recomendadas, al publicar el repositorio.

### D-422 · M30 APROBADO (2026-12-03, decidida)

El owner da su **APROBADO** a M30 (tema claro y español) tras el recorrido de todas las pantallas del móvil en
español, que hizo el orquestador en el emulador a petición suya (`docs/quality/m30-spanish-test-package.md`). El
único texto propio que salió en inglés, el nombre de dispositivo por defecto, quedó traducido y re-cerrado antes
(D-421, `0e3c7497`). **El escritorio en español no lo ha visto nadie**; el owner aprueba sabiéndolo. Siguen
abiertos, sin bloquear: §118 A-E y §119 de `docs/improvements.md`. El siguiente milestone lo decide el owner.

### D-421 · El nombre de dispositivo por defecto se traduce al iniciar sesión (2026-12-03, decidida)

**Encontrado en el recorrido de todas las pantallas que el owner me pidió antes de su APROBADO.** En Perfil → Tu
cuenta → Sesiones activas, los dispositivos salen «Android device» y «Windows PC» con la app en español. No vienen
del servidor: los pone el cliente (`SessionController._defaultDeviceName`) como `device_name` al iniciar sesión o
registrarse, y el servidor los guarda tal cual. **Decisión del owner: traducirlo** («Dispositivo Android», «PC con
Windows», «iPhone o iPad», «Mac», «PC con Linux»), en el idioma activo al entrar. Las sesiones ya guardadas siguen
con el nombre inglés hasta que se vuelva a entrar; se aceptó así frente a traducirlo al pintarlo.

**Lo que corrige de D-420:** el barrido de literales miró `Text(`, `tooltip:`, `label:`, `title:`, `hintText:` y
`message:`, y estos cinco son el `return` de una función de `lib/state/` que acaba en el servidor y vuelve como dato.
Un barrido por la forma del widget no puede verlos; los encontró mirar la pantalla.

### D-420 · La casilla de género «Classics» se queda en inglés (2026-12-03, decidida)

**Encontrado después de D-419, y la corrige.** En Buscar → Explorar, con la app en español, las casillas de género
son «Rock», «Metal» y «Classics». Las dos primeras son iguales en español; «Classics» sale en inglés, igual que el
título de su pantalla. Viene de `ExternalGenre.title` (`lib/data/api/external_page_repository.dart`), un dato y no
una cadena del catálogo, así que la prueba de claves no lo ve. El diseño del owner hace lo mismo: incluso en su
versión española, `browseTiles` queda fuera del diccionario. Le propuse «Clásicos». **Decisión del owner: dejar
«Classics»**, como los títulos de los mixes (D-416).

**Lo que corrige de D-419:** allí le dije que lo único en inglés era lo del servidor, y no era cierto. Lo encontré
mirando la pantalla. Después hice un barrido de literales sueltos en `Text(`, `tooltip:`, `label:`, `title:`,
`hintText:` y `message:` de `lib/`, y no salió ningún otro texto visible fuera del catálogo. Los que salieron son
símbolos («…», « · »), datos de prueba de `lib/mock/` y mensajes internos de `session_interceptor.dart`, que no se
muestran.

### D-419 · El aviso del selector de idioma ya no dice «la traducción está en curso» (2026-12-03, decidida)

Bajo el selector de idioma de Apariencia ponía «Auto sigue el idioma de tu dispositivo. La traducción al español
está en curso, así que parte del texto se ve todavía en inglés». Ya no es cierto para el texto de la app: la prueba
de claves exige entrada española para todo `AppCatalog.of`. Lo único que sigue en inglés viene del servidor (sus
mensajes de error y los códigos crudos de auditoría, improvements §118 F). **Decisión del owner: quitar la segunda
frase.** Queda «Auto sigue el idioma de tu dispositivo.», y lo del servidor se anota en improvements, sin aviso en la
app.

### D-418 · Las palabras de los agentes en los tramos 20-21 y otras sueltas valen como están (2026-12-03, decidida)

Son las que no salen de los diccionarios del owner: «Copias de seguridad», «Hacer copia ahora», «Copia nocturna»,
«Ajustes del servidor», «Diario de seguridad», «Conservación del registro de auditoría», «Listas de éxitos»
(*Charts*), «Probar» (*Test*), «Ralentizado», «Importación de Spotify» y «Cerrar sesión en todo» (*Sign out
everywhere*). Le planteé la alternativa «en todos los dispositivos» para la última. **Decisión del owner: todas
valen**, con las capturas de la administración en español delante.

### D-417 · El separador de miles en español es el punto, desde 5 cifras (2026-12-03, decidida)

La app pone «12.480», y con 4 cifras «1234» sin separador (`number_format.dart`). **Corrección mía antes de
preguntar:** lo había atribuido a la RAE y no era cierto. La RAE ([DPD](https://www.rae.es/dpd/números)) pide no
separar las 4 cifras, pero para 5 o más **recomienda un espacio fino** («12 480») y desaconseja el punto por ambiguo
([DPD, punto](https://www.rae.es/dpd/punto)). **Decisión del owner: el punto**, por ser el uso común. Queda dicho como
elección nuestra, no como norma.

### D-416 · Los títulos de los mixes se quedan en inglés: son nombres propios (2026-12-02, decidida)

**El hallazgo, encontrado MIRANDO Inicio en español y no leyendo código.** Con el primer tramo traducido, la
pantalla se ve así: «Buenos días», «Cuando quieras, joel», «Hecho para ti», «Mixes de artistas» — y en medio,
**«Daily Mix 1»** y **«AC/DC Mix»** en inglés.

**La causa, medida:** ese título **lo construye el servidor**
(`MeloraServer/src/melora/personalization/mix_publisher_store.py:170`, `default_title`), y el cliente pinta lo que
le llega (`mix_card.dart:28`, `mix.title ?? AppStrings.mixCardTitle(...)`). O sea que **la traducción del cliente
no lo toca**, por mucho que se traduzca.

**Y el cliente SÍ podría hacerlo**, comprobado: recibe `kind`, `slot` y la semilla con su nombre
(`mixes_repository.dart`), y **ya tiene esos mismos textos escritos** — el propio comentario del servidor dice que
los duplica. Así que las tres salidas eran reales y se las planteé con su precio.

**Decisión del owner: dejarlos en inglés.** Son nombres propios, como «Playlist» o «Scrobbles». Acepta
explícitamente la mezcla que ya se ve en su pantalla.

**Lo que esto obliga a afinar, y es la parte que no es obvia:** hay que distinguir **dos** grupos que se parecen.

- Las **etiquetas del tipo** —«Daily mix», «Artist mix», en minúscula— son **descriptores del cliente** y **sí se
  traducen**: son las insignias «MIX DIARIO» y «MIX DE ARTISTA» de las tarjetas.
- Los **títulos** —«Daily Mix {slot}», «Discovery Mix», «Deep Cuts»…, en mayúscula— son `mixCardTitle`, la
  **reserva** de cuando el servidor no manda título, y **se quedan en inglés**. Traducir la reserva daría un
  título en español rodeado de títulos en inglés, que es **peor** que no traducir.

El primer tramo los había traducido los cinco; quitados, con el motivo escrito en `spanish.dart`.

### D-415 · Al abrir por primera vez, el idioma del sistema si está en la lista; si no, inglés (2026-12-02, decidida)

**Aclaración del owner, con sus palabras:** *«por defecto la primera vez que abres la app que coja el idioma del
sistema y si no esta en la lista que lo ponga en ingles […] si el idioma del sistema esta en la lista de idiomas de
la app que se ponga, solo en caso de que no este en la lista que se ponga en ingles»*.

**Es lo que el mecanismo ya hacía, pero no lo afirmé: lo mandé demostrar.** El motivo es que el mismo día me había
equivocado dos veces dando por bueno un «esto ya funciona» sin medirlo (la tira de capturas mal etiquetada y la
premisa de D-410). **Medido con la resolución real de Flutter** —`platformDispatcher.localesTestValue` sobre una
`MaterialApp` con `locale: null`, no un atajo—:

| idioma del sistema | resultado |
|---|---|
| `es` | **español** |
| `es-MX` | **español** |
| `fr` | inglés |
| `de-DE` | inglés |
| `en-US` | inglés |

Los cinco verdes a la primera, así que **no hizo falta tocar nada**.

**Y la prueba no es vacua, comprobado con dos mutaciones:** romper `appLocaleFor` pone en rojo los dos casos
españoles. La tercera mutación enseñó algo que conviene saber: **`es-MX` lo resuelve Flutter a `Locale('es')`
contra la lista antes de llegar a nuestro código**, así que ese caso lo cubre el framework y no nuestra función.

### D-414 · El tema claro, ACEPTADO; y el español va por pantallas, las del owner primero (2026-12-02, decidida)

**El tema claro, aceptado con sus palabras:** *«vale, el nuevo tema esta perfecto»*. Eso cierra la mitad de M30
—tema claro, selector, Reduced motion cableado y explicado— pero **no es el APROBADO de M30 entero**: él mismo lo
acota a continuación, *«solo te faltaria el tema del idioma»*.

**El español, medido antes de preguntar nada:**

- **1268** `static const String` + **233** textos con parámetros, de los cuales **sólo 3 están conectados** al
  catálogo (son la prueba de concepto de A2b).
- El export del owner trae **156** traducciones en móvil (líneas 982-1046, emparejables con el inglés de 917-981)
  y otras tantas en escritorio.
- **La voz la fija su diseño y por eso no se la pregunté:** de **tú**, cercana y directa — «tu servidor», «Toca el
  corazón en cualquier pista», «Busca una pista y Melora la traerá». Nada de «usted».

**Decisión del owner: por pantallas, empezando por las que usa a diario.** El motivo que le di y que aceptó:
así **puede corregir la voz sobre pantallas reales antes de que yo traduzca mil cadenas** con un tono que no le
guste. El precio aceptado es que durante un tiempo la app estará medio en español y se nota.

**Dos hechos del mecanismo que conviene tener a mano al repartir los tramos:**

1. **La conversión obliga a quitar `const` en los sitios de llamada, y mi primera cifra se quedó corta OTRA VEZ.**
   Dije **40** en toda la app, medido con un `grep` de una línea. En el primer tramo —**sólo Inicio**— hicieron
   falta **11 ediciones en 4 ficheros**: las 5 que yo preveía más otras 6 que mi `grep` no veía, porque estaban
   **partidas en varias líneas** o **dentro de listas `const`**. Es exactamente el mismo error que cometí con el
   tema (dije 38, eran 393) y por el mismo motivo: **`grep` no ve un `const` que envuelve varias líneas.** Así que
   **40 es un suelo, no un total**, y cada tramo debe contar los suyos.
2. **La clave es la cadena inglesa, así que dos textos iguales en inglés comparten traducción.** Medido: **89**
   valores duplicados. En español casi todos colapsan bien («Cancel» → «Cancelar»), pero los que son **nombre en un
   sitio y verbo en otro** —«Download», «Play», «Change»— podrían necesitar dos. **No se cambia el mecanismo por
   eso:** cuando aparezca uno, se decide caso a caso. (En el primer tramo no apareció ninguno: `Home` y
   `Your playlists` se comparten con la navegación y con el escritorio, y admiten la misma traducción.)

3. **Las cadenas con valores dentro necesitaban un patrón, y lo fija el primer tramo.** `'Ready when you are,
   $name'` no puede ser clave, porque la clave tiene que ser una cadena fija. La solución adoptada: **la clave
   lleva marcadores** —`'Ready when you are, {name}'`, `'{count} songs'`— y el valor se rellena después con
   `replaceAll`. **El inglés que se ve no cambia.** Es el patrón que siguen todos los tramos.

4. **El selector de idioma estaba DESHABILITADO** (`onTap: () {}` con un motivo de deshabilitado), y su texto decía
   *«Only English text is available for now»*. Las dos cosas eran ciertas hasta hoy. Se habilita con el primer
   tramo, porque si no **el owner no puede ver nada de lo traducido** — y él pidió probarlo pronto precisamente
   para corregir la voz.

5. **El saludo lo decidí yo, y digo por qué.** El diseño del owner trae **un solo** saludo
   (`Good evening` → «Buenas tardes»), así que no cubre los tres que tiene la app. Dejar «Buenas tardes» en
   *afternoon* y *evening* deja «Buenas noches» sin usar, que en español no se sostiene. Puestos los tres
   naturales: días / tardes / noches. **No es una desviación del diseño: es un hueco que el diseño no cubre.**

### D-413 · El icono de los estados vacíos invierte con el tema, desviándose del diseño (2026-12-01, decidida)

**El caso, encontrado MIRANDO el emulador y no midiendo el código.** En los estados vacío, de error y
restringido, el icono es **blanco al 55 %** sobre un círculo de 100 px pintado con un degradado **translúcido**
(alfas `0x3D` y `0x29`). Como el círculo deja ver el fondo: en oscuro queda oscuro y el icono blanco se lee; en
claro queda rosa pálido y **el icono desaparece**.

**Lo decisivo, y por eso esto es una decisión y no un arreglo:** antes de tocar nada comprobé el export del owner,
y **su propio diseño en claro lo pinta igual** (`rgba(255,255,255,.55)`, línea 450). O sea que **no es un fallo de
nuestra traducción: es del diseño**. Y la regla del proyecto es **1:1 con el diseño**, así que no me correspondía
decidirlo.

**Decisión del owner: que invierta.** Mismo alfa sobre la **tinta del tema** (`AppColors.veil(0x8C)`): blanco en
oscuro —idéntico a hoy— y tinta oscura en claro.

**Es una desviación consciente del diseño**, la primera de M30, y queda anotada como tal. Argumento que la
sostiene: el propio diseño **ya usa esa técnica** —tinta con alfa, `rgba(var(--ink), …)`— en otros sitios, como el
recuadro discontinuo de Descargas. O sea que es coherente con su sistema aunque no sea literal.

**Lo que enseña, y conecta con lo demás de M30:** los barridos de color buscaban **colores escritos a mano**.
Éste lo está, pero el problema no era el valor: era que **sólo la mitad de una pareja icono+fondo invierte**. Esa
clase no la ve ningún `grep` y no la vieron las tres revisiones —la primera incluso dio por bueno
`state_layout.dart:50` tras comprobarlo contra el diseño, lo cual era cierto *para el tema oscuro*—. **Sólo se ve
mirando la pantalla.**

### D-412 · Una cuenta sin valor guardado hereda lo que el aparato ya muestra (2026-12-01, decidida)

**El defecto, que es la consecuencia de D-301 que nadie había mirado.** Cerrar sesión **borra** la clave de
preferencias de la cuenta (`_forgetUserDeviceData`, D-301). Así que **al volver a entrar, la cuenta nunca tiene
valor guardado** — no es un caso raro, es lo que pasa **siempre** después de cerrar sesión. Con D-411 recién
implementada, eso significaba caer al valor de omisión y **escribirlo encima de la copia del aparato**: tema
elegido perdido y **«Reduced motion» apagado, cada vez**.

Lo cual contradice de frente la opción que el owner había elegido en D-410, cuyo texto decía que el ajuste *«sigue
puesto tras cerrar sesión»*.

**Decisión del owner: heredar.** La jerarquía completa queda así, y es la que hay que citar:

1. ¿La **cuenta** tiene valor guardado? Se usa.
2. Si no, ¿la **copia del aparato** tiene valor? **Se hereda y se persiste** como valor de la cuenta.
3. Si tampoco, manda el **valor de omisión**, que desde D-411 es «Automático» para tema e idioma.

**Se hereda exactamente lo que D-410 pone en la copia del aparato: tema, idioma y `reducedMotion`.** Los otros
tres interruptores (`gaplessPlayback` y los dos avisos) **no**, ni siquiera si una copia antigua del aparato trae
un valor para ellos.

**El precio que el owner acepta, dicho sin adornos — y es MÁS ANCHO que el que le conté al preguntar.** Al
preguntarle nombré sólo el caso evidente: una cuenta nueva en un aparato ajeno hereda su tema. Pero la regla
dice «cuenta **sin valor guardado**», y por D-301 **toda** cuenta queda sin valor cada vez que cierra sesión. Así
que también se hereda en este caso:

> El owner cierra sesión. Otra persona entra en el mismo aparato y cambia el tema, o **apaga el movimiento
> reducido**. Cuando el owner vuelve a entrar, **hereda eso**, porque su propia clave ya no existe.

Se deja así, sin volver a preguntar, porque **es lo que D-409 y D-410 ya decían**: estas tres son preferencias
**del aparato**, no de la cuenta, y el aparato es compartido por definición. Lo que no sería aceptable es que el
owner lo descubriera usándolo, así que está escrito aquí y en su paquete de prueba.

**Tres precisiones más que pidió la auditoría, del mismo alcance (tema, idioma y `reducedMotion`, ningún campo
nuevo):**

- **También hereda una cuenta que entra por primera vez** en ese aparato, no sólo el dueño al volver.
- **Lo heredado pasa a ser de la cuenta**: se persiste en su clave, y desde ese momento no se distingue de una
  elección propia hasta el siguiente cierre de sesión.
- **La exposición va en los dos sentidos**: quien entra después **ve** las elecciones del anterior, incluido si
  tenía el movimiento reducido activado, que es un dato de accesibilidad. El invariante de `CLAUDE.md` habla de
  no **exponer**, no sólo de no mezclar, así que conviene nombrarlo aunque el impacto sea menor.

**Y un defecto que esta decisión destapó, arreglado dentro de M30.** La copia del aparato **sólo se escribía al
heredar o al tocar un ajuste**, nunca al cargar una cuenta que ya tenía valor propio. Así que si los dos
divergían, el arranque pintaba uno y saltaba al otro **en cada arranque en frío**, indefinidamente. Se llegaba sin
hacer nada raro: A pierde la sesión **sin cerrarla** (eso no borra su clave), entra B, hereda y cambia el tema; al
volver A, salta siempre. Con `reducedMotion` era peor, porque A veía animaciones en cada arranque. Ahora **una
carga con usuario refresca siempre la copia del aparato**, de modo que ésta significa «lo que usa la última cuenta
cargada».

**Lo que enseña:** las tres decisiones de hoy —D-409, D-410 y D-411— eran correctas por separado y **juntas
producían un defecto**, porque ninguna miraba el camino de **cerrar sesión**. Las pruebas no lo vieron porque
simulaban un salto directo de la cuenta A a la B, que **en producción no existe**: siempre se pasa por «sin
usuario». Lo encontró la re-revisión preguntando por el camino real.

### D-411 · El tema por omisión pasa a ser «Automático» (2026-12-01, decidida)

**El defecto que lo provoca, encontrado DOS VECES por caminos independientes el mismo día.** Yo midiéndolo en el
emulador y la re-revisión leyendo el código, sin saber una de otra:

Si una cuenta **no tiene tema guardado**, la app pinta la pantalla de arranque con la copia **del aparato** —que
sí tiene uno— y **salta al de omisión** al entrar, porque la rama `raw == null` de `_load` cae al valor por
defecto. Medido: **230.9 (claro) → 19.7 (oscuro)**. Y **se repite en cada arranque** mientras la cuenta no tenga
valor, porque esa rama tampoco persiste nada, así que las dos copias nunca llegan a coincidir.

Le ofrecí al owner tres salidas —heredar lo que ya se ve, volver a oscuro una sola vez, o dejarlo— y **eligió una
cuarta, mejor que las tres**:

> *«por defecto en automático cogiendo el tema del sistema anfitrión Android, windows, etc…»*

**Decisión: `defaultThemeMode` pasa de `dark` a `system`.** Quien no ha elegido nada sigue al tema del sistema,
exactamente igual que ya hacía el idioma por D-408.4. Las dos preferencias de presentación quedan por fin con la
misma regla, que es lo que hace que esto no sea un parche.

**Y el valor resuelto se persiste** cuando se carga una cuenta sin valor guardado, para que las dos copias dejen
de divergir y el salto no se repita. Sin esta segunda mitad, cambiar el valor por omisión no arregla el defecto:
sólo cambia el color al que se salta.

**Sustituye a la decisión 4 de ADR-0045** («oscuro: es lo que ve hoy todo el mundo»), que era cierta cuando no
había tema claro.

**Lo que enseña, y por eso está escrito aquí:** las tres opciones que yo preparé atacaban **el síntoma** —qué
hacer en el salto—. La suya ataca **la causa**: que el valor por omisión fuera una elección arbitraria en vez de
«lo que el sistema dice». Es otro caso de la regla de mirar cómo lo hacen los demás antes de inventar: ningún
sistema operativo moderno impone un tema a quien no ha elegido.

### D-410 · «Reduced motion» vive en el aparato, no sólo en la cuenta (2026-12-01, decidida)

**De dónde sale la pregunta.** Cerrando M30, la auditoría señaló que la copia **del aparato** de las preferencias
—la que existe por D-409 para que la pantalla de inicio tenga tema e idioma— guardaba también **todos** los
interruptores del último usuario, `reducedMotion` entre ellos, y que eso sobrevive a cerrar sesión. Choca con el
invariante de `CLAUDE.md`: *«user-private state is never shared: … preferences are scoped to a user»*.

Al sacarlos todos, apareció la otra cara, **y ésa la introduje yo**: `ReducedMotionScope` envuelve la app entera
desde `melora_app.dart`, así que gobierna también lo que se ve **antes** de que haya usuario. Sin copia en el
aparato, quien tenga el ajuste encendido vuelve a ver animarse la pantalla de arranque. Es una regresión de
accesibilidad.

(**Medido, porque lo dije mal al principio:** de las siete pantallas de `features/onboarding/` **sólo la de
arranque anima**. La de inicio de sesión no tiene ninguna animación propia, así que ahí no había nada que parar.)

**Decisión del owner: del aparato.** Le planteé las tres opciones con su precio —del aparato, sólo del usuario, o
del aparato borrándose al salir— y eligió la primera.

**El criterio que queda, y que es lo reutilizable:** en la copia del aparato va **lo que tiene efecto cuando
todavía no hay usuario** —tema, idioma y movimiento reducido—; los demás interruptores (`gaplessPlayback` y los
dos avisos) sólo tienen sentido dentro de una cuenta y **no** se copian, así que no sobreviven a cerrar sesión.

**Lo que se acepta a cambio:** otra persona que use el mismo aparato puede deducir que alguien activó el
movimiento reducido. No es un secreto y es el precio de que la accesibilidad funcione antes de identificarse.

**Alcance preciso del invariante:** no se relaja para las preferencias en general. Se acota a las **tres** que
gobiernan la presentación antes de haber sesión, que es donde la alternativa es «no funciona».

**Dos defectos que salieron de aquí y están arreglados**, los dos del mismo tipo —un valor que se reinicia a su
omisión mientras llega el del usuario—: el reinicio de tema e idioma al reanudar la sesión, y el mismo parpadeo en
`reducedMotion`, que animaba justo en el hueco en que no debía. Los dos están demostrados por pruebas que
**escuchan todas las emisiones** del provider y afirman que el valor contrario **nunca** aparece.

**CORRECCIÓN sobre cómo medí esto, porque la primera versión de este párrafo etiquetaba mal la medición.**
Escribí que una tira de capturas mostraba «la pantalla de arranque clara (254.1) → oscura (19.3) → clara». Al
abrir las capturas en vez de fiarme de los números:

- **254.1 es la pantalla nativa de Android** (fondo blanco con el logotipo de Flutter), no la nuestra. Dura ~10 s
  en una compilación de depuración sobre el emulador.
- **La nuestra en claro mide 231**, no 254. Lo supe comparando con una captura cuya identidad sí había abierto.
- Así que el fotograma oscuro era **el primer fotograma de Flutter**, antes de leerse la preferencia — una ventana
  distinta de la que arregla `_load`, y que sigue existiendo (anotada en `improvements.md` §116).

**La lección, que vale más que el dato:** medir el brillo medio sirve para **detectar** un cambio, pero **no para
identificar qué pantalla es**. Etiquetar una tira sin abrir ni un fotograma convierte una medición buena en una
conclusión falsa, y esa conclusión se me propagó a un mensaje de commit, a un documento y a mi memoria antes de
que la comprobara.

**Y una premisa mía que resultó FALSA, dicha aquí porque la decisión se tomó con ella encima.** Al plantear la
pregunta di por hecho que, teniendo el valor disponible antes de entrar, la pantalla de arranque ya lo respetaría.
No: `ReducedMotionScope` funciona poniendo `MediaQuery.disableAnimations`, que sólo para a los widgets del
framework que lo miran o al código que llama a `isReducedMotion(context)`, y el `AnimationController` del `glow`
de la pantalla de arranque **no consultaba nada**. O sea que la copia en el aparato es **necesaria pero no
suficiente**: hace falta además que cada animación pregunte.

Se arregla la del arranque, por ser la primera que se ve y la que da sentido a esta decisión. **El alcance general
no cambia:** sigue vigente lo de A1b-1 —no se convierten los ~30 sitios de animación—, así que seguirá habiendo
animaciones que no consulten el ajuste. No es lo mismo «el interruptor existe y está disponible» que «toda la app
lo respeta», y conviene no volver a confundirlo.

### D-409 · Las preferencias se guardan en el aparato, y el servidor más adelante (2026-12-01, decidida)

**El caso, medido en el emulador y no supuesto.** Al cablear «Reduced motion» (M30 A1b-1) comprobé el ciclo
completo: el interruptor se enciende, se reinicia la app y **vuelve a salir apagado**. No es una regresión: lo dice
el propio `preferences_controller.dart` desde M0 — *«En M0 viven en memoria; con el servidor se persistirán por
usuario»*. **Las cuatro** preferencias (sin cortes, movimiento reducido y los dos avisos) se olvidan al cerrar.

**Por qué se decide ahora y no cuando toque:** M30 añade selector de tema y de idioma, y **los dos chocan con el
mismo muro**. Un tema que vuelve a oscuro en cada arranque no sirve. Así que persistir deja de ser una deuda
aplazable y pasa a ser **requisito previo** de M30.

**Decisión del owner: guardar en el aparato ahora; la sincronización por cuenta, más adelante.**

Y hay un argumento de producto además del de coste: tema e idioma son preferencias **de este aparato**. Sincronizarlas
por cuenta forzaría el mismo tema en el móvil y en el escritorio, que es justo lo que no se quiere.

Ficha: `docs/specifications/m30-appearance.md` §3.bis.2, pieza **A2-0**.

### D-408 · M30: tema claro e idioma español, las cuatro decisiones de apariencia (2026-12-01, decidida)

El owner pidió, tras el APROBADO de M25: tema oscuro **y claro**, español, revisarlo en el emulador para que no se
salgan los textos, y la opción «Reduced motion» **con una explicación de qué es**.

**Lo primero, porque cambia la pregunta: tres de las cuatro no son ajustes.** Medido antes de contestar:
**1530** usos de `AppColors.` en 117 ficheros y **cero** `Theme.of(context)`; **2243** usos de `AppStrings.`;
**1498** cadenas; y **ninguna** infraestructura de i18n. O sea que hoy **no existe el punto por donde cambiar el
tema**. Y **«Reduced motion» ya existe** (`settings_screen.dart:710`): lo que falta es la explicación.

**Decisión de alcance: los dos juntos, como un milestone (M30)**, porque las dos obligan a mirar cada pantalla y
mirarlas una vez en cuatro combinaciones sale más barato que dos veces en dos.

**Las cuatro decisiones:**

1. **Tema: Oscuro, Claro y Automático** (siguiendo al sistema), como Apple Music y YouTube Music.
2. **Español de España con tuteo**, que es el trato de Spotify y YouTube Music en España.
3. **La paleta clara la propongo yo y él la aprueba**, derivada de la oscura, con la identidad intacta y
   **contraste AA** comprobado, enseñada en el emulador sobre pantallas reales antes de extenderla.
4. **El idioma sigue al del sistema** y se puede forzar desde Apariencia.

**Lo que dijo la investigación, y es la razón de que la 3 se decida así:** `look-at-spotify-first.md` obliga a mirar
Spotify primero, y **Spotify no tiene tema claro**. La petición lleva años abierta en su foro y la respuesta ha sido
que no; todo lo demás son apaños de terceros. Así que aquí **no hay referencia que copiar** y la paleta es una
decisión propia, dicha como propia.

Ficha: `docs/specifications/m30-appearance.md`. **Necesita un ADR antes de código**, porque el patrón de colores y
textos cambia y la opción barata (getters en vez de `Theme.of`) tiene un riesgo que hay que **medir**: un getter que
lee estado global no provoca reconstrucción.

### D-407 · M25 (copias de seguridad) APROBADO (2026-12-01, decidida)

**Decisión del owner: APROBADO**, con el fleco de §114 anotado para después en vez de arreglado antes.

**Sobre qué árbol.** `47b41db5`. Comprobado antes de pedir el APROBADO, porque `milestone-gates.md` exige que lo
aprobado sea lo revisado: **desde `33860acd` —el árbol que pasaron las dos puertas— no ha cambiado ni una línea de
código**, sólo dos documentos (`git diff --stat 33860acd..HEAD -- MeloraServer/src MeloraClient/lib … ` vacío).

**Lo que respalda la decisión, todo medido con su línea de resumen leída:**

- Servidor **9196 passed / 30 skipped**; integración **corrida sola** **3396 passed / 1 skipped**; app **+5292**
  y análisis limpio.
- **Séptima y última ronda de puertas: PASS las dos**, sólo hallazgos no bloqueantes.
- **Su instancia real migrada y funcionando:** `0074` → `0087` en una tanda, cero errores, worker vivo, volcado de
  seguro previo.
- **Recorrido en el emulador sin defectos**, incluidas la negativa del botón por intervalo mínimo, el aviso de
  carpeta que no cuenta (provocado y retirado) y la **copia manual con éxito** con su apunte de auditoría
  (`backup.manual.requested`, actor `joel`, rol `owner`).

**Lo que queda abierto, dicho antes del APROBADO y no después:**

1. **§114 — `rebuild.py:464`**, un tipo que falta en una tupla que su gemela sí tiene. Es **un fleco de M25**, no de
   otro milestone, y se cierra con una palabra más su prueba. El owner eligió anotarlo.
2. **El escritorio no se recorrió contra el servidor real.** Lo medido es que las 38 pruebas del bloque corren en las
   dos shells, que **no es lo mismo**.
3. **§110 y §112 B-E**, pendientes de decisión y fuera del alcance de M25.

**Y una corrección que consta aquí porque llegó a estar en el paquete como dato firme:** afirmé que cada copia
duplica la biblioteca (~6,2 GB con siete). **Es falso**: las copias se enlazan entre sí (segunda copia 14 MB, mismo
inodo). La medición que me engañó era correcta y se tomó en el único estado —una sola copia— en que no podía
distinguir nada.

### D-406 · La cola del diario que nadie firma: medir antes de decidir (2026-11-30, decidida)

**El caso.** ADR-0044 decisión 8(b) dejó abierto que se pueden anexar al diario líneas forjadas **por encima** de la
generación que el punto de control autentica, y la reconciliación **las reaplica**. El ataque concreto no es
denegación de servicio sino **escalada de propiedad**: una línea de traspaso de Owner forjada que una restauración
posterior reaplica. La mitad hermana —reescribir una línea que **sí** tiene fila en el espejo— ya se cerró
comparando contra la fila.

**Decisión del owner: medirlo primero y decidir con el dato.** No se implementa aún.

**Por qué, y esto es lo que la decisión compra.** El intercambio es *bloquear una restauración legítima* frente a
*reaplicar líneas sin firmar*, y yo **no tenía medido** cada cuánto se daría el falso positivo. Decidir un
intercambio sin conocer uno de sus dos lados es decidir a ciegas, y esta pieza ya ha pagado dos veces por aceptar
una afirmación con una sola medición. Lo que hay que medir: **en qué casos legítimos el diario queda por delante
tanto del punto de control como del contador del espejo**. Si resulta que sólo ocurre en ventanas de caída, el
cierre es barato; si ocurre de forma rutinaria, la magnitud propuesta por el ADR no sirve y hay que buscar otra.

**Dónde iría si se cierra, ya decidido por el ADR y no se vuelve a discutir:** en **la reconciliación**, que tiene
`failed_step` y auditoría — **nunca** una negativa muda en el arranque.

#### La medición, hecha el 2026-11-30 — y cambia la respuesta

**Lo medido** (todo leído en el código, con sitio):

- **Toda línea que el vaciado del servicio anexa se construye desde una fila del espejo**
  (`writer.py:916`, `build_line_from_mirror_row`). La fila se lee como **pendiente antes** de escribir el fichero
  (`:893`) y se marca como anexada **después** (`:903`). O sea que en operación normal **el fichero nunca tiene una
  línea sin fila**.
- **La única ventana legítima en que el fichero va por delante del contador del espejo** es la que hay entre el
  `fsync` (`:918`) y el `commit` del marcado (`:903-904`) — y en esa ventana **la fila existe**, pendiente.
- **Hay exactamente UNA clase de línea que nace en el fichero y no tiene fila:** `tombstones_overridden`. El propio
  escritor lo trata como invariante y **se niega** a anexar una fila de esa clase que aparezca en el espejo, porque
  *«esta clase no puede nacer en el espejo, solo en el fichero desde la consola»* (`writer.py:908-915`). La escribe
  la consola (`cli.py:1623`) y **el paso 8 de la reconciliación la copia** al espejo.

**La consecuencia, que es lo que había que decidir:** la magnitud que el ADR propuso —
`última_del_fichero > max(G, contador_del_espejo)`, una comparación **por generaciones**— tiene un falso positivo
**rutinario**, porque el vaciado corre cada 60 s y cualquier caída a mitad de vaciado deja el fichero por delante
del contador. **Un discriminador POR FILAS no lo tiene**: tiene exactamente **una** excepción legítima, y es
identificable por su `kind`.

O sea que el intercambio que el ADR daba por abierto —*bloquear una restauración legítima* frente a *reaplicar
líneas sin firmar*— **estaba planteado sobre la magnitud equivocada**. Es la misma corrección que la decisión 8 ya
se aplicó a sí misma para la mitad de «línea reescrita»: **el discriminador no es por generaciones, es por filas**.
Que la mitad hermana ya se cerrara así y esta siguiera planteada por generaciones es, otra vez, el patrón de «dos
sitios decidiendo lo mismo» de esta pieza.

#### La acotación que faltaba, hecha el mismo día — y mueve el sitio

Eran las dos cosas que la medición anterior **no** cubría. Medidas ya:

**1 · Qué hace hoy la reconciliación ante una línea que nadie firma: la acepta y la reproduce.** El **paso 2**
(`append_missing_tombstones`) corre con la política `ReconciliationFlush`, que **admite a propósito el fichero por
delante del espejo** («base restaurada», `reconcile.py:392-404`). Y el **paso 8**
(`replay_journal_into_mirror`, `reconcile.py:604-614`) recorre **todas** las generaciones desde el contador del
espejo hasta la última del fichero y las **inserta en el espejo**, una por transacción, sin más comprobación que la
cadena —que una línea forjada **con la cadena bien recalculada supera**—. O sea que el ataque no sólo no se
rechaza: **el propio paso 8 es quien lo materializa en la base**.

**2 · La ventana de la clase excepcional es corta, pero es EXACTAMENTE la ventana equivocada.** La línea
`tombstones_overridden` nace en el fichero desde la consola, y su fila del espejo la escribe **el paso 8** de la
reconciliación siguiente. Así que una comprobación puesta **en la reconciliación** —que es donde el ADR manda
ponerla— correría **antes del paso 8**, o sea **justo cuando la línea legítima todavía no tiene fila**.

**La consecuencia, que es lo que esta acotación compra:** excluir esa clase **por su `kind`** no es un refinamiento
opcional, es **la condición para que la comprobación no rompa una orden legítima tuya**. Si se implementara «toda
línea sin fila es sospechosa», la primera víctima sería `restore historical --ignore-tombstones`, que es una orden
de recuperación. Y hay respaldo para excluirla sin inventar nada: el escritor **ya** trata esa clase como
«nace en el fichero, no en el espejo» y se niega a anexarla desde el espejo (`writer.py:908-915`).

**Qué queda decidido con esto, para que quien lo implemente no vuelva a deliberar:** la comprobación va **en la
reconciliación y antes del paso 8**, **por filas** y no por generaciones, y **excluye `tombstones_overridden` por
`kind`**. Con eso el falso positivo rutinario desaparece y la única excepción legítima queda cubierta por el mismo
invariante que el escritor ya sostiene.

**Y lo que sigue sin medir, dicho para no pasarme:** no he probado que una línea forjada con la cadena recalculada
atraviese de verdad los pasos 2 y 8 de punta a punta; lo afirmo **leyendo el código**, no ejecutándolo. Antes de
implementar conviene una prueba de integración que lo demuestre, porque si algún otro paso ya la rechazara, el
agujero sería menor de lo que parece y la prioridad bajaría.

### D-405 · Un punto de control ausente o inverificable sigue sin negar el arranque (2026-11-30, decidida)

**Qué se revisó.** ADR-0044 decisión 8 se dejó con un *revisit trigger* explícito: «al cerrar P9, esta decisión se
vuelve a mirar con la orden de recuperación ya disponible». El motivo escrito para tolerarlo era que **negar el
arranque no tendría salida, porque la orden que reconstruiría el diario es de P9**.

**Decisión del owner: seguir tolerando, y sustituir el motivo caducado por el medido.**

**Por qué el motivo viejo caducó y el nuevo es más fuerte.** La orden de P9 **ya existe**, así que el argumento
original dejó de valer — pero al medirla resulta que **no cubre este caso**: tanto `journal rebuild-from-db` como
`journal import-from-backup` **exigen que el diario esté perdido** (`require_journal_is_lost`), y aquí el diario
está **bueno** y lo que falta es el punto de control. O sea que la salida que el *revisit trigger* daba por
disponible **no lo está para este caso**.

**Y hay un segundo motivo, independiente y más contundente: negar el arranque sería un bloqueo circular.** El único
que repone el punto de control es **el vaciado**, y el vaciado sólo corre con `api` **arriba**. Negar el arranque
por un punto de control ausente impediría precisamente lo que lo repondría. No es un intercambio: es un interbloqueo.

**Lo que se acepta con ello, dicho porque es real:** quien tenga **escritura en el volumen del punto de control**
puede desactivar el detector borrándolo, y el arranque seguirá adelante dejando sólo un registro de nivel `error`.
Esa es la barrera declarada —el acceso de escritura a ese volumen— y no cambia con esta decisión.

**Esta decisión queda CERRADA, no pendiente.** El *revisit trigger* de ADR-0044 se considera cumplido: se revisó,
se midió, y el resultado es mantener la política con otro fundamento. Lo que sigue abierto es la otra mitad de esa
revisión, que es [[D-406]].

### D-404 · Las declaraciones tecleadas exigen un terminal de verdad (2026-11-26, decidida)

**Qué se encontró.** La auditoría de P9 midió que las declaraciones tecleadas de las órdenes peligrosas
(`LA BASE NO SE HA RESTAURADO`, `RESUCITAR TODAS`, el `instance_id`) **se satisfacen por tubería**:
`printf '...' | melora ...` cumple la ceremonia entera, porque `_typed_answer` es `input()` y **no hay ningún
`isatty` en `entrypoints/`** (medido con grep). Lo que sí está limpio: **no existe bandera ni variable de entorno**
que las esquive, y la entrada cerrada se trata como rechazo.

**Decisión del owner: exigir un terminal interactivo.** Las declaraciones sólo se aceptan desde un TTY.

**Por qué.** ADR-0044 decisión 9 apoya el invariante en que *«sólo tú puedes afirmarla»*, y hoy eso no lo sostiene el
mecanismo: lo sostiene que nadie haya escrito el guion. Con la decisión tomada, la premisa pasa a ser **mecánica**,
que es lo que el ADR dice.

**Lo que cuesta, dicho porque es real:** impide automatizar esas órdenes, **también al owner**. Se acepta: son
órdenes de rol propietario que se ejecutan con los servicios parados, no en un despliegue.

### D-403 · El caso sin ninguna exportación se construye, como bandera con la declaración inversa (2026-11-26, decidida)

**Qué se encontró.** ADR-0004 §8.7 tiene **tres** filas de pérdida, y la tercera —*«se pierde el volumen `instance` y
**no queda ninguna** exportación»*— **no tiene salida en el código**: no es importar (no hay nada que importar) y no
es `rebuild-from-db`, que exige declarar que la base **no** se restauró, cuando aquí **sí** se restauró. Ver
`m25-p9-plan.md` §0.12.

**Decisión del owner: construirlo ahora**, como **bandera de `rebuild-from-db` con la declaración INVERSA**: el
operador reconoce que la base **sí** es una restauración y que **los borrados posteriores al volcado son
incognoscibles**, con **apunte de auditoría**. Es lo que el ADR llama *«el reconocimiento explícito»*.

**Por qué ahora y no documentado como límite.** Sin ella, perder el volumen sin tener exportación deja la instancia
**sin arrancar y sin orden que lo resuelva**, obligando a intervenir a mano sobre la base — exactamente lo que P9
existe para evitar. Y hace que la guarda nueva de `rebuild-from-db` (que rechaza cuando detecta señales de
restauración) pueda **remitir a una salida que existe de verdad**, en vez de nombrar dos que están pendientes.

**Cuidado al implementarla, que es donde está la trampa:** esta bandera hace lo que la declaración actual **prohíbe**.
Las dos no pueden convivir en la misma invocación, y la guarda de señales de restauración debe **dejarla pasar** a
ella y sólo a ella.

### D-402 · La pantalla lee el resultado de la pasada que acaba saltada tras el 202 (2026-11-25, decidida)

**El hueco, medido.** `ManualBackupRunner.start` (`admin_backup.py:384-408`) crea la tarea y espera
`GATE_WINDOW_SECONDS = 3.0`; si sigue viva, responde **202**. Como una copia real dura **minutos**, el 202 es el
**camino normal**, no un caso raro. Si la pasada acaba luego **saltada** —la nocturna le quitó el cerrojo en esos
segundos, apareció un `restore-pending`—, el resultado queda **sólo** en `last_manual_result_in_memory`, que la
pantalla **no leía**: el owner pulsaba, esperaba, y nada le decía que no se hizo.

**Decisión del owner: se cierra ahora**, y el motivo que lo decidió es su propia regla de `ui-feedback.md` — pulsar
algo y no recibir respuesta es exactamente lo que pidió quitar en M15.

**No hace falta tocar el servidor:** el campo ya viaja en el cuerpo del estado (`admin_backup.py:725-726`). Lo que
faltaba era el cliente.

Lo que esto convierte en útil: el `started_at` del 202, que estaba expuesto **sin usar**. El servidor sustituye el
recuerdo **antes** de crear la tarea (`:388-391`), así que ese instante permite distinguir el resultado de **esta**
pulsación del de la pasada anterior — que es el defecto que su propio comentario dice que quiere evitar.

**Alcance, dicho para que no crezca:** sólo el resultado de la pasada **manual**. `last_nightly_result_in_memory` es
otro campo y no entra. Y el recuerdo es **en memoria**: se pierde al reiniciar `api`, así que su ausencia es normal y
no se pinta como un error.

### D-401 · Los dos avisos del estado de copias se pintan en Almacenamiento (2026-11-25, decidida)

El cuerpo de `GET /api/v1/admin/status/backup` lleva dos avisos que P7 metió para que el owner se enterase:
`lastfm_purge_pending` (un borrado pendiente obligado por los términos de Last.fm) y `not_counted` (directorios que
no cuentan como copia buena, con su motivo — lo que antes paraba la rotación **sin ningún aviso**).

**Los dos van en la pantalla de Almacenamiento**, junto al estado de copias. Es donde los produce el servidor y donde
el operador ya está mirando cuando le importan, y no obliga a tocar una segunda pantalla.

El matiz que acepto al decidirlo: el aviso de Last.fm queda en una pantalla que no es la de su proveedor, así que su
texto tiene que decir de qué va sin que haga falta el contexto de la pantalla de proveedores.

### D-400 · La fila de la copia nocturna es de solo lectura (2026-11-25, decidida)

El prototipo móvil (L1318-1327) dibuja «Nightly backup — A las 03:00, disco externo» como **interruptor**. Medido:
`MELORA_NIGHTLY_BACKUP_ENABLED` (`platform/config.py:66,576`) se lee **del entorno al arrancar**, así que no hay nada
que el cliente pueda accionar.

**Y «por omisión está apagada» es verdad y engañoso a la vez, así que van las dos mitades:** el código la deja en
`false` (`config.py:440`) porque las pruebas construyen la app sin pasar por compose, pero
**`docker-compose.yml:278` la pone a `:-true`**, que es el despliegue real del owner. O sea que **en su servidor está
encendida** salvo que su `.env` diga lo contrario. Decir sólo la primera mitad habría hecho creer que la fila va a
mostrar «apagada».

Dos sub-decisiones de D-358 apuntaban a lados distintos: la **.3** («nombre del servidor: solo lectura en la app, se
cambia en el entorno») y la **.7** («los ajustes de despliegue se quedan en entorno y no se exponen»). El owner elige
el patrón de la .3: **la fila se dibuja con su estado real y la hora, no se puede tocar, y el texto dice que se cambia
en el `.env`.**

**Y no es estético, que es lo que decidió el empate** — pero el argumento que le di al owner al preguntarle **estaba
caducado, y lo corrijo aquí.** Le dije que una referencia futura deja el botón bloqueado para siempre con la nocturna
apagada; eso describía el bucle de la ronda 15, que **ya cerré**: hoy una marca futura o basura se **descarta** y la
pulsación aceptada es la cura.

Lo que queda tras medirlo es **un** caso, uno solo, que una nocturna cura y una pulsación no: `good_failure` sin marca
utilizable, o sea el **volumen de copias ilegible con el de instancia sano**. La nocturna escribe la marca de intento
**antes** de volcar, así que deja `usable_mark` puesta y la siguiente pulsación ya se evalúa contra ella; la pulsación
sola nunca llega a escribirla, porque `interval_refusal` la rechaza antes de arrancar la pasada. Con eso el desempate
aguanta, pero por **otro mecanismo** del que le dije.

**Y el riesgo que esta decisión parecía tener no existe, medido:** `MELORA_NIGHTLY_BACKUP_ENABLED` se define en el
servicio **`api`** (`docker-compose.yml:278`) y el planificador vive en `app.py:1823`, o sea **el mismo proceso** que
sirve el estado. La fila no puede decir una cosa mientras otro proceso hace otra.

Coste: **tres claves nuevas** en el cuerpo del estado (el interruptor, la hora y la zona). Lo que esta decisión **no**
abre es un ajuste persistido en base ni un endpoint de escritura, que habrían dejado dos fuentes de verdad.

**Dos desviaciones del prototipo que salen de medirlo**, y van dichas porque son visibles:

- La hora **no** se escribe a mano en el cliente. Es `NIGHTLY_HOUR = 3` (`backup/nightly.py:50`), constante fija por
  D-393, en hora **local del servidor**, y la zona **sí** es configurable (`MELORA_BACKUP_TIMEZONE`, por omisión UTC).
  Así que la hora y la zona viajan en el cuerpo del estado: un «03:00» fijo en el cliente mentiría en cuanto el owner
  cambie la zona.
- **«disco externo» no se pinta.** El prototipo lo dice, pero el servidor no sabe qué hay detrás de su punto de
  montaje, así que sería texto inventado presentado como un hecho del sistema.

**No reabre D-358.2.** La barra segmentada con el trozo «Copias» del prototipo sigue fuera: el owner eligió entonces,
contra mi recomendación, **sólo libre y total del volumen**. P8 no la reintroduce.

### D-399 · La retirada del aviso de purgado deja también apunte de auditoría (2026-11-25, decidida)

**Por qué existió la pregunta, y el error que la provocó.** D-398 dejó el rastro de la retirada **sólo en un fichero**
del volumen de instancia, y yo escribí en el código la razón: *«un valor nuevo de `AuditAction` obliga a una
migración del CHECK, y este módulo no abre la base»*. **La primera mitad es falsa y la medí:** el único `CHECK` sobre
una columna `action` del esquema está en `lastfm_love_queue` (migración `0045`); **`audit_event.action` no tiene
ninguno**, así que un valor nuevo **no necesita migración**. Descarté una opción por un coste que no existe.

Lo que lo sacó a la luz fue endurecer el propio fichero: al rebajar su cabecera a lo que de verdad acredita, quedó
escrito que **quien pueda escribir en el directorio puede editar o borrar líneas a mano** — y ese alguien es
exactamente el único que puede ejecutar el comando. O sea que el rastro no acreditaba nada frente a su propio
sospechoso.

**Respuesta del owner:** fichero **más** apunte de auditoría.

**Consecuencias:**
1. La retirada escribe **una fila en la tabla de auditoría** con el actor, además de la línea en el fichero. La fila
   la ve la pantalla de administración junto al resto de acciones y **no** la puede editar quien tenga acceso de
   escritura al volumen.
2. **No hace falta migración** (medido arriba). El comentario del código que decía lo contrario se corrige.
3. **El fichero se queda**, porque funciona con la base caída. Si la base no está disponible, la retirada **sigue
   adelante** y deja sólo el fichero: **nunca se niega la retirada por no poder auditarla**. El aviso es una molestia
   que el owner ya evaluó, y negarle quitarlo porque la base está caída sería castigarle por un fallo ajeno.
4. **Lo que NO cubre:** borrar el fichero entero a mano sigue sin dejar rastro *en el fichero*; lo que lo detecta
   ahora es la fila de auditoría, que vive en otro sitio.

### D-398 · El aviso de purgado pendiente se puede retirar sin borrar datos (2026-11-25, decidida)

**Por qué existió la pregunta.** La auditoría midió que **el único** que retira el marcador de «purgado de Last.fm
pendiente» es `lastfm/instance_purge.py`, o sea **`melora lastfm purge-data --yes`**, que **borra datos**: vínculos,
`sk`, la cola de envíos, los *Liked* y las recomendaciones de **todos** los usuarios.

Y hay casos en que el aviso es **inofensivo** — un «no se pudo determinar» que luego resulta que no hacía falta, o
un confirmado ya atendido. Hoy, para quitarlo, el operador tiene que **ejecutar el purgado destructivo o borrar el
fichero a mano** (que el propio texto del aviso le dice que no haga). Mientras esté, `lastfm_purge_pending` sale
`true` para siempre en la ruta de estado.

**El argumento que la decidió, y no es de comodidad:** un aviso cuya retirada cuesta eso **se acaba ignorando**, y
entonces el siguiente —el que sí importa— también. Un aviso que no se puede retirar legítimamente deja de ser una
señal.

**Respuesta del owner:** sí, un comando que **sólo** retira el aviso y **deja rastro** de quién y cuándo.

**Consecuencias:**
1. Un comando propio (del estilo `melora lastfm dismiss-purge-notice`), separado del purgado, que **no toca ningún
   dato** del proveedor.
2. **Tiene que dejar rastro**, porque retirar un aviso exigido por los ToS 9.3 es una decisión del operador y debe
   ser auditable. Sin rastro, esto sería exactamente el silencio que el aviso evita.
3. **El texto del aviso tiene que cambiar**: hoy dice «no lo borres a mano», y pasará a nombrar el comando con el
   que se retira.
4. **No sustituye al purgado.** Retirar el aviso no cumple la obligación: sólo dice que el operador la ha evaluado.
   Eso tiene que quedar dicho en el propio comando, o invitaría a cerrarlo sin mirar.

### D-397 · El botón de copia manual lleva intervalo mínimo y apunte de auditoría (2026-11-25, decidida)

**Por qué existió la pregunta.** La auditoría del `POST /api/v1/admin/backups` encontró que una pasada buena aplica
la retención de **7**, así que **siete pulsaciones expulsan los siete puntos de recuperación anteriores** y los
sustituyen por siete copias del estado actual — que, con una sesión de administrador robada, es un estado **ya
comprometido**. Medido además: **no** hay límite de frecuencia para esa ruta, **no** exige reautenticación reciente
—que sí exigen borrar un usuario, los ajustes del servidor y el reinicio de credenciales— y **no** escribe apunte de
auditoría, siendo **la única** mutación de administración sin él con más de diez precedentes.

Hay un segundo efecto del mismo origen: una pasada **fallida** deja su `.partial` **con el volcado dentro**, y el
barrido sólo corre después de un volcado **bueno**. Así que con un fallo persistente —disco lleno— las pulsaciones
repetidas **acumulan un volcado completo abandonado cada una**, en `/backups`, que puede ser el disco externo.

**Respuesta del owner:** intervalo mínimo entre pasadas manuales **más** apunte de auditoría con el actor.
**Descartada** la reautenticación reciente: convertiría un clic en pedir la contraseña cada vez.

**Consecuencias:**
1. El botón **se niega** si la última copia buena es demasiado reciente, con su propio `code` para que la pantalla
   lo distinga de «ocupado» y **no** ofrezca reintentar.
2. **Cada pulsación deja un apunte de auditoría con quién la pidió.** Era la única acción de administración sin él.
3. El intervalo **cierra también** la acumulación de `.partial` por pulsación, porque limita el ritmo.
4. **Lo que NO cubre:** la nocturna no pasa por ahí, así que el intervalo no la afecta; y si el fallo es
   persistente, el `.partial` de la pasada fallida sigue limpiándose sólo en la pasada siguiente **que funcione**.

### D-396 · Se cierra la clase entera: un lector endurecido común para los ficheros de los volúmenes (2026-11-24, decidida)

**Por qué existió la pregunta.** Al endurecer dos lectores de ficheros del volumen de instancia, las dos puertas
encontraron que **la clase no estaba cerrada**: quedaban ~6 lectores del mismo patrón, uno de ellos **en el mismo
fichero, tres funciones por debajo** del que acababa de endurecerse. Y el reviewer lo planteó como decisión de
alcance, no como un parche más: *«mantener dos protegidos y seis no es media clase cerrada, es la falsa sensación
de que la clase está cubierta»*.

**El caso que decidió la respuesta**, y conviene no volver a razonarlo: `backup/manifest.py` lee `manifest.json` con
`read_text()`, sin tope y siguiendo enlaces, **en el volumen de copias** —que la cabecera de `retention.py` ya
reconoce compartido con copias ajenas y con discos externos—. Lo lee la retención **cada noche dentro de la clave
15**. Un fichero especial (FIFO) llamado `manifest.json` **no lanza: bloquea en el `open`**, así que la clave 15 se
queda tomada y **no vuelve a hacerse ninguna copia, nunca, sin ningún error**. Para una función cuyo trabajo es
garantizar copias, es el peor final posible.

**Respuesta del owner:** cerrar la clase entera con **un lector común**.

**Alcance, con lo medido:**

1. **Un único lector endurecido** —`lstat` → exigir fichero corriente → `os.open` con `O_NOFOLLOW|O_NONBLOCK` →
   `fstat` para cerrar la carrera → lectura con tope— que usen **todos**: el marcador de purgado y su marca de agua,
   la marca de intento de copia, el **manifiesto** de cada copia, el **diario de seguridad** (`writer.py`,
   `reconcile.py`, `export.py`) y su **punto de control** (`checkpoint.py`).
2. **El patrón ya está duplicado dos veces hoy.** Duplicarlo una tercera era garantizar la cuarta divergencia: el
   helper se **extrae**, no se copia.
3. **Cuidado con la prueba de arquitectura del escritor único:** ningún módulo fuera de `platform/security_journal/`
   puede **nombrar** el espejo ni el fichero del diario. Un helper **neutro** que el diario *use* no lo nombra, así
   que cabe; lo que no cabe es mover código del diario fuera de su paquete.
4. **Lo descartado y por qué:** cerrar sólo restauración y copias dejaría la media clase que el reviewer señala; y
   declarar los volúmenes de confianza era legítimo, pero entonces habría que **quitar** el endurecimiento ya
   puesto, porque dos protegidos y seis no lo es la peor de las tres salidas.
5. **Coste aceptado:** un par de encargos más y el cierre de P7 pasa al día siguiente.

### D-395 · La zona horaria de la copia nocturna es un ajuste propio, por omisión UTC (2026-11-24, decidida)

**Por qué existió la pregunta, y es una corrección de D-393.** El owner decidió «03:00, **hora local** del
servidor». Al implementarlo medí el contenedor y resultó que **su servidor corre en UTC**: `TZ` sin definir,
`time.tzname == ('UTC','UTC')`, desplazamiento **0**. O sea que «hora local» tal cual **habría significado UTC en
silencio**, contradiciendo el propósito que él mismo dio («que pase cuando no estoy usando la aplicación»).

Medido también lo que sí se puede hacer: la imagen **trae `tzdata`** (`/usr/share/zoneinfo` existe) y con
`TZ=Europe/Madrid` el intérprete resuelve la zona y aplica el cambio de hora correctamente — `03:00` de Madrid son
`02:00Z` en enero y `01:00Z` en julio. **El fallo de `ZoneInfo` que reportó un agente era en Windows, no en el
contenedor.**

**Respuesta del owner:** un **ajuste propio para la copia**, por omisión **UTC**.

**Consecuencias:**

1. Una variable nueva en su `.env` (del estilo `MELORA_BACKUP_TIMEZONE=Europe/Madrid`) que decide **sólo** la hora
   de la copia. Ya tiene que añadir las `MELORA_BACKUP_*`, así que es una línea más.
2. **Sin ponerla, la copia es a las 03:00 UTC**, que para él son las **04:00 o las 05:00** — de noche igual, así que
   el propósito se cumple por omisión y nada queda roto si no la configura.
3. **Descartado poner `TZ` al servicio entero**, que era el mecanismo más corto, por un efecto secundario que le
   dije antes de que eligiera: cambiaría la hora de **todos los registros del servidor**, y las fechas de los logs
   viejos y los nuevos dejarían de ser comparables.
4. **Melora sigue sirviendo para alguien en otra zona**, que es lo que un valor fijo en el código habría impedido.
5. El ajuste tiene que **validarse al arrancar**: una zona mal escrita no puede dejar la copia sin programar en
   silencio.

### D-394 · El entorno local se alinea a Python 3.12, el de producción (2026-11-24, decidida)

**Pregunta.** Las pruebas corren en **Python 3.14.0** y el servidor en **`python:3.12-slim`**. No es una mala
configuración (`pyproject.toml` pide `>=3.12`), pero significa que **el entorno donde se verifica no es el entorno
donde se ejecuta**.

**Lo que la hizo necesaria, medido por mí el 2026-11-24 en el contenedor real:** en 3.12 (uid 999)
`Path.is_file/is_symlink/exists` **lanzan `PermissionError`** sobre un fichero en un directorio sin permisos,
mientras en 3.14 devuelven **`False` en silencio**. Por ese hueco pasó uno de los tres caminos del BLOQUEO de
mejoras §93, **y lo encontró una puerta leyendo, no la batería ejecutando**: ninguna de las 8345 pruebas podía
verlo.

**Respuesta del owner:** alinear el entorno local a **3.12**, que era mi recomendación. Descartó «probar sólo en el
contenedor lo sensible» porque exige **saber de antemano qué es sensible**, y el fallo de hoy demuestra que no se
sabe; y descartó probar en las dos versiones por coste (la batería de integración son **2 h 15** por pasada).

**Consecuencias, medidas:**

1. En su máquina sólo hay **3.14** registrado (`py -0p`) y **no hay `uv`**, así que **hay que instalar Python
   3.12**. `winget` está disponible (**v1.29.380**). **Instalarlo es paso suyo**; recrear el entorno virtual y
   volver a medir las baterías es mío.
2. **Riesgo de dependencias: bajo.** Las de `pyproject.toml` son todas corrientes y **3.12 es más antigua que
   3.14**, así que la disponibilidad de ruedas es mejor, no peor.
3. **Hay que volver a medir los tiempos de las dos baterías** después: los costes anotados (≈100 s y ≈2 h 15) son
   de 3.14.
4. **Lo que esto NO cierra:** las **9 ficheros** con pruebas que se saltan por plataforma (`posix_only`). Alinear la
   versión arregla el hueco de **versión**; el de **plataforma** sigue necesitando la receta del contenedor
   (`m25-p7-plan.md` §4bis). Son dos huecos distintos del mismo tipo.

### D-393 · La copia nocturna corre a una hora fija: 03:00 (2026-11-23, decidida)

**Pregunta.** Ni ADR-0044 ni `m25-backup.md` fijaban **cuándo** corre la nocturna: sólo que la programa `api`
(decisión 1) y que la ventana depende del peso de los ficheros. Lo midió el agente del programador al
implementarlo, con `grep` sobre los dos documentos, y por eso la pregunta existió: las opciones costaban trabajo
distinto.

**Respuesta del owner:** *«elegí A una hora fija, 03:00»*.

**Consecuencias, que es lo que hay que implementar:**

1. **Hay que calcular la próxima ocurrencia con un reloj inyectado.** El bucle implementado hoy duerme un
   **intervalo** (24 h desde el arranque) y eso ya no vale: lo que queda es cambiar la espera por «dormir hasta la
   próxima 03:00».
2. **Lo que el owner descartó, descartado por un motivo concreto:** con un intervalo, **cada reinicio desplaza la
   copia**, así que con reinicios frecuentes acabaría ejecutándose a mediodía — y la copia lee el volumen de medios
   entero mientras él usa la aplicación.
3. **Si el servidor estaba apagado a las 03:00: se hace AL ARRANCAR, si ese día no se hizo.** **Confirmado por el
   owner el 2026-11-24**, preguntado aparte. Su motivo: él apaga el servidor, y con la otra opción podría quedarse
   **sin ninguna copia** y sin que nada avisara. Es derivable del estado que ya existe (la marca de intento más la
   copia buena más reciente de §4 quater), así que no añade mecanismo.
   Y una trampa que el implementador tiene que resolver: **la fecha de la copia está en UTC y «hoy» es local**, así
   que la comparación tiene que hacerse en el mismo marco.
4. **Las 03:00 son HORA LOCAL del servidor, no UTC.** **Confirmado por el owner el 2026-11-24**, preguntado
   aparte. El sistema de copias trabaja internamente en **UTC** (los nombres de los directorios acaban en `Z`), así
   que UTC habría sido más coherente con el código y no tendría el caso raro del cambio de hora; pero el propósito
   de la decisión es «que pase cuando no estoy usando la aplicación», y eso **sólo lo garantiza la hora local**
   —también en marzo y octubre—.
   **Consecuencia que el implementador tiene que resolver y decir:** el día del cambio de hora las 03:00 pueden
   **no existir** (salto adelante) o **existir dos veces** (salto atrás). Lo inaceptable es colgarse, saltarse la
   copia de ese día o hacerla dos veces.

**No decidido y no preguntado:** que la hora sea **configurable** por `.env`. Era la tercera opción y no la eligió,
así que la hora va fija en el código.

### D-392 · Se guardan 7 copias diarias (2026-11-23, decidida)

**Por qué era del owner.** ADR-0044 decisión 4 deja explícitamente esta cifra a **P7**: *«la retención de copias
(cuántas se guardan) la fija P7»*. Y no es una constante técnica: es **cuánto margen quiere** entre que algo se
rompe y que él se da cuenta.

**Decisión: 7 copias diarias**, y luego se borra la más antigua. Una semana de margen: si algo se rompió el martes
y no se nota hasta el lunes, la copia del martes anterior todavía está. Con la decisión **D-391** el coste en disco
es casi el de una sola copia, así que las siete no se pagan siete veces.

**Lo que esto habilita, y queda anotado porque ADR-0044 lo pide:** la copia retenida **más antigua** es el dato que
permitiría compactar el diario algún día (*un registro se puede compactar sólo si toda copia restaurable es
posterior a él*). En M25 **no caduca nada del diario**; con 7 diarias, esa frontera es «hace una semana».

### D-391 · El audio que no cambió se enlaza entre copias, en vez de duplicarse (2026-11-23, decidida)

**Cómo salió la pregunta.** No estaba en la especificación. Salió de **medir cómo copia P2c**: usa una copia byte
a byte de cada fichero, así que **cada copia nocturna duplicaba los ~972 MB** de audio y carátulas medidos, frente
a **1,5 MB** del volcado de la base. O sea que la retención no era una cifra abstracta: era espacio en el disco del
owner y tiempo de escritura cada noche. Preguntarle «cuántas copias» sin ese dato habría sido preguntarle a ciegas.

**Decisión del owner, con la opción recomendada: enlazar el audio que no cambió.** La primera copia pesa ~1 GB y
cada noche siguiente ocupa sólo lo que cambió más el volcado — unos pocos MB —, porque **un fichero de audio ya
descargado no cambia nunca**.

**El coste, dicho por delante y aceptado:** las copias **comparten bloques** en el disco, así que un bloque dañado
afecta a **todas** las copias que compartan ese fichero, y exige que todas estén en el **mismo** disco. Se eligió
sabiéndolo, porque la alternativa —siete copias completas— son ~7 GB y ~972 MB reescritos cada noche, con su
desgaste.

**Lo que esto obliga a P7:** el copiado de ficheros deja de ser «copia todo» y pasa a «enlaza lo idéntico, copia lo
que cambió», con la comparación hecha de forma que **no** dependa de leer el contenido entero de cada fichero cada
noche (si no, se ahorra disco y no tiempo). Y el borrado de la copia más antigua (D-392) tiene que ser seguro con
enlaces: borrar un directorio **no** debe llevarse el contenido que otra copia sigue usando.

### D-390 · El enlace a medias de Last.fm se excluye; el enlace establecido se conserva (2026-11-21, decidida)

**Cómo salió la pregunta.** No la buscó una revisión: salió de **repasar yo las 78 tablas** antes de escribir la
prueba de clasificación que §68.9 dejaba pendiente. El hallazgo estructural decía que `EXCLUDED_TABLE_DATA` es una
lista **negra**, así que una tabla con material de sesión entraría en el volcado **con datos y sin que nadie se
enterara**. El repaso encontró dos candidatas, y la decisión era del owner porque **no es simetría técnica: es qué
debe devolver una restauración**.

**Decisión del owner, las dos con la opción recomendada:**

1. **`lastfm_link_pending`: sus datos NO entran en el volcado.** Guarda `token_hash` y `token_ciphertext` de un
   enlace de Last.fm **a medias**, esperando la aprobación del usuario: es de **un solo uso** y vive minutos, o sea
   exactamente la clase de D-389. Una restauración no debe poder completar un enlace iniciado antes de la copia.
   **Coste: ninguno** — un enlace a medias se vuelve a empezar en segundos.
2. **`lastfm_link`: sus datos SÍ entran.** `session_key_ciphertext` es la credencial **duradera** de una cuenta ya
   enlazada, no un permiso de un solo uso. Tras restaurar, el enlace sigue vivo y el *scrobbling* sigue funcionando.
   Va cifrada con el llavero, que **nunca viaja con la copia** (D-383), así que la copia por sí sola no la revela.
   **Riesgo asumido y dicho:** si el usuario desenlazó después de la copia, restaurar revive el enlace — aunque si
   revocó el acceso en Last.fm, la clave ya no sirve de nada.

**Lo que esto cambia.** `EXCLUDED_TABLE_DATA` pasa de cuatro tablas a **cinco**. Y la lista deja de ser sólo negra:
se añade una **prueba de clasificación cerrada** que obliga a etiquetar cada tabla nueva, para que la próxima no
entre sola. Vive en `tests/integration` y no en `src/`, porque la lista nombra `security_journal_*` y la prueba de
escritor único prohíbe esos nombres fuera de su paquete.

**Descartadas en el mismo repaso, para no volver a plantearlas:** `user_permission_grant` (permisos duraderos),
`recent_search` (privado pero duradero), `audit_event.actor_session_id` (una referencia, no una credencial),
`ytm_background_budget.tokens` (presupuesto de limitación de ritmo, no credenciales) y `app_user.password_hash`, que
**debe** viajar: sin él una restauración dejaría a todos sin poder entrar.

### D-389 · El volcado no lleva los datos del material de sesión (2026-11-20, decidida)

**Pregunta.** El punto 10 de `improvements.md` §67, que salió de la auditoría de P2a (O1), dejó explícitamente
*«se decide al escribir P2b, no antes»* si `pg_dump` debe excluir los **datos** de `session`, `refresh_token`,
`credential_reset` e `invitation`. No es una decisión libre: **ADR-0004 §8.1**, aprobado por el owner, dice que
entra en la copia «todo `UserPrivateState`» y nombra «invitaciones como hash».

**Medido antes de preguntar.** Las cuatro tablas guardan **hashes**, no tokens usables
(`login.py:107-121`: `access_token_hash`, `token_hash`), así que un artefacto filtrado **no** entrega sesiones. Lo
que sí entrega son **metadatos de dispositivo** (`device_name`, `platform`, `device_id`), que son identificables.

**Decisión del owner: excluir los datos de las cuatro.** La estructura se mantiene, las filas no.

**Por qué.** Una restauración detectada ya revoca las sesiones (D-89) y las invitaciones (D-385), así que no se
pierde nada que el diseño prometa. Y cubre el caso que las dos fichas no cubren: §8.3 admite que la detección de
una restauración tiene un **límite honesto**, y si pasa inadvertida, las sesiones y las invitaciones de ese momento
**vuelven a estar vivas**. Se descartó la variante de mantener `invitation` por respetar §8.1 al pie de la letra:
dejaba ese mismo fallo sin cubrir para las invitaciones, que es la misma clase de defecto.

**Consecuencia.** Obliga a enmendar **ADR-0004 §8.1** (anotado en ADR-0044, «lo que este ADR reporta a ADR-0004»),
y fija la lista de `--exclude-table-data` de P2b.

### D-388 · La contraseña de desarrollo de `melora_backup` no se rota (2026-11-20, decidida)

**Pregunta.** Al crear el rol, el script imprimió `CREATE ROLE melora_backup LOGIN PASSWORD '<clave>'` **entera**
en el terminal del owner y, con ello, en el transcript de la sesión: `\gexec` muestra el conjunto de resultados
también cuando todo va bien, y ese resultado **es** la sentencia. Yo le había dicho lo contrario, así que el
error de pronóstico fue mío. Como nada usaba el rol todavía, rotarla costaba una sola orden; más adelante
costaría coordinarlo con los servicios que ya la usen.

**Decisión del owner: no se rota.** *«Esto es para el desarrollo da igual, el día que lo despliegue de verdad
tendrá otras claves.»* Queda anotado como **riesgo aceptado** —clúster local de desarrollo, rol que sólo lee— para
que nadie lo encuentre después y lo tome por un descuido.

**Lo que esta decisión NO cierra, y es la parte que importaba.** Que la clave de hoy sea desechable no arregla el
script: tal como estaba, **el día del despliegue real habría dejado las contraseñas de producción en el log del
arranque**. Eso se arregló aparte (`ef858665`, `\o /dev/null` alrededor del `\gexec`, comprobado por ejecución).
La respuesta del owner, de hecho, es el argumento para arreglarlo: su plan es precisamente tener otras claves ese
día, y son las que no deben imprimirse.

**Pendiente relacionado:** rotar la contraseña de un rol no está resuelto en ninguna parte — `create_role` crea
con `WHERE NOT EXISTS` y **no actualiza contraseñas** (ADR-0044, medición 13). Es trabajo de P9, y hace falta de
verdad: si una copia se filtra, lo que hay que cambiar son exactamente estas credenciales.

### D-387 · El rol `melora_backup` se crea ya en el clúster del owner (2026-11-19, decidida)

**Pregunta.** La pieza P2b (el volcado de la base) no se puede **verificar** sin que exista el rol de sólo lectura
`melora_backup`. Los roles de PostgreSQL son **globales al clúster**, y `melora_ci` comparte clúster con `melora`,
así que crearlo es un cambio en la instancia del owner; y su contraseña sólo puede vivir en su `.env`, que yo no
leo ni escribo. Tres caminos, con el coste dicho: crearlo ya, probarlo en un clúster de usar y tirar, o dejarlo sin
probar hasta el paquete final.

**Decisión del owner: crearlo ya en su clúster.** Él añade `MELORA_DB_BACKUP_PASSWORD` a su `.env` y yo ejecuto el
script de inicialización, que es idempotente.

**Por qué era una pregunta y no una decisión mía.** Toca **su** máquina y **su** `.env`. Y porque yo había escrito
«no necesito nada tuyo» basándome en D-384 (un solo paquete de prueba al final), y eso dejó de ser cierto en
cuanto P2b entró en el horizonte: preferir enterarse al entregar la pieza habría sido peor que preguntar antes.

**Consecuencias:**
- El rol sólo **lee**: `pg_read_all_data`, sin DML, sin `TRIGGER`, sin `ALTER`, `rolsuper=false`,
  `rolcreaterole=false`, `rolbypassrls=false`. Medido en una transacción deshecha antes de proponerlo.
- **Coste aceptado y dicho:** `api` —el proceso expuesto a la red— pasa a tener en su entorno una credencial que
  lee **todas** las columnas de todas las tablas. Quien comprometa `api` gana lectura total, no escritura. Ya
  estaba aceptado en ADR-0044 §1; esta decisión sólo fija **cuándo** pasa a existir.
- Lo que gana: las pruebas de P2b entran en la **batería estándar**, así que se ejecutan solas para siempre en vez
  de quedar comprobadas a mano una vez.
- **Pendiente de auditoría cuando se decidió:** si `pg_read_all_data`, al ser un rol **predefinido y global al
  clúster**, permite además leer **otras** bases del mismo clúster (`melora_ci`, `postgres`) pese a que el script
  sólo concede `CONNECT` sobre la de la instancia. Lanzada en paralelo; si la respuesta es que sí, es una
  ampliación de alcance que el ADR **no** declaró y hay que cerrarla.

### D-386 · ADR-0044 aprobado: empieza la implementación de M25 (2026-11-19, decidida)

El owner **aprueba ADR-0044**, que pasa a `Accepted`. Le planteé las tres cosas que le cambian el despliegue y las
aceptó: **volumen nuevo `/backups`** (fuera de `/data`, con los datos privados de sus usuarios **en claro**,
redirigible a un disco externo), **cliente de PostgreSQL añadido a la imagen de `api`**, y un **rol de base de
datos nuevo** de sólo lectura con contraseña propia.

**Lo que el ADR cambió del diseño que había escrito ADR-0004 en septiembre**, y que verifiqué yo antes de darlo por
bueno:

| hallazgo | cómo lo comprobé |
|---|---|
| **§8.4 nombra un rol que no puede ejecutar la reconciliación.** Dice `melora_app`; la migración 0009 le revocó el `INSERT` en `user_tombstone` y la guarda de 0064 exige `session_user = melora_owner` para un actor `system`. Pasa a `melora_owner` en la fase de preparación | leí `0009:146` y `0064:186-188` |
| **`melora_app` no puede hacer un volcado completo**: no lee `catalog_merge_moved_row` | `has_table_privilege('melora_app','catalog_merge_moved_row','SELECT')` → `false` |
| **La copia no va en el *scheduler* del worker**: el worker no monta `artwork`. Va en `api`, con clave de advisory lock propia | leí los `volumes:` de los dos servicios |
| **La ruta del diario escrita en §8.2 es falsa** (`/data/instance/security-journal/journal.jsonl`); la real es `/data/instance/journal.jsonl` | es la que apareció en el mensaje de error que provoqué al medir |
| **Los avatares quedan fuera de la copia** por la regla de D-253, y son estado privado | real y estructural, pero **hoy no hay ninguno**: `/data/artwork/avatars` está vacío frente a 409 `original.*`. Es prevención, no reparación |

**Y el ADR me corrigió a mí** en el encargo: dije que `api` monta el llavero en sólo lectura, y es **escribible** —
tiene que serlo, porque `api` escribe el checkpoint.

**Siguiente:** la pieza P1, la migración que endurece el espejo del diario, que es la que condiciona a las demás
porque la reconciliación tiene que poder reproducir generaciones **sin** excepciones a su disparador.

### D-385 · Una restauración detectada invalida también las invitaciones pendientes (2026-11-19, decidida)

ADR-0004 §8.4 cerraba con una **[PROPUESTA] pendiente de confirmación del owner**: que al cerrarse la compuerta
de restauración (señales S1 o S2) se revoquen **todas** las sesiones de la instancia y se invaliden **todas** las
invitaciones pendientes.

**Corrección de cómo lo planteé primero.** Dije que la propuesta entera estaba sin decidir, y la mitad no lo
estaba: **D-89 ya obliga** a revocar todas las sesiones tras restaurar —«restaurar → revocar TODAS las sesiones →
reconciliación de seguridad → solo entonces tráfico normal», y «ninguna sesión emitida antes de la restauración
sobrevive»—, y ADR-0004 lo repite como **fase 4** de la secuencia de D-94, en su sección «Fases de la
reconciliación tras restaurar». Lo único que de verdad quedaba
abierto era la mitad de **las invitaciones**. Es el mismo error que tuve con el llavero: confundir *marcado como
propuesta* con *no decidido*.

**Decisión del owner: sí, se invalidan también las invitaciones pendientes.** Motivo: un volcado antiguo resucita
invitaciones revocadas después de la copia, y quien tuviera ese enlace podría usarlo. Coste aceptado: las
invitaciones legítimas en vuelo hay que volver a emitirlas.

**Y al verificar esto encontré que las otras dos marcas `[PROPUESTA]` de ADR-0004 tampoco estaban abiertas:**

| marca en el ADR | ya decidido por | qué dice |
|---|---|---|
| §2.2, purga de invitaciones terminales a los 30 días | **D-92** (resuelta 2026-09-15) | retención de 30 días para usadas, caducadas y revocadas |
| §8.6, las cuentas resucitadas por la restauración histórica vuelven desactivadas | **D-93** (resuelta 2026-09-15) | «quedan deshabilitadas o pendientes de revisión hasta que el operador confirme» |

O sea que la lista de «confirmación del owner» del punto 10 de «Qué queda abierto» del ADR queda **cerrada
entera**: §6.1 por D-383, las sesiones por D-89, las invitaciones por esta ficha, y las otras dos por D-92 y D-93.
Las marcas se retiran del ADR en el commit de esta ficha.

### D-384 · M25 se entrega de una vez, con un solo paquete de prueba (2026-11-19, decidida)

Al medir el alcance real de M25 encontré que **no es una pieza**: arrastra nueve, y cinco de ellas son residuos
que otros milestones le dejaron por escrito.

| pieza | de dónde viene |
|---|---|
| 1. Migración que endurece el espejo del diario (R-1, R-2, R-3) | **requisito previo**, aceptado con el APROBADO de M24a-1a (D-335); detalle en mejoras §48.1 |
| 2. Artefacto de copia (volcado + medios + originales de carátula + exportación del diario) y manifiesto | ADR-0004 §8.1 |
| 3. CLI de restauración en el anfitrión y marcador `restore-pending` (S1) | ADR-0004 §8.3 |
| 4. Compuerta S1-S5 y reconciliación completa (D-86, D-89, D-94) | ADR-0004 §8.3-§8.5; hoy **no existe** |
| 5. Validación del checkpoint firmado al arrancar | `checkpoint.py`: «su validación completa al arrancar es de M25» |
| 6. `credential_state` / `CREDENTIAL_RESET_REQUIRED` y el tipo `external_account_unlinked` | D-104, D-105; migración 0056: «lo añade M25 con su lector» |
| 7. Copia nocturna, retención y API de administración | D-382, CAP-115 |
| 8. Pantalla de Almacenamiento y el segmento «Copias» de la barra de disco | prototipo móvil L1318-1327; B06 y B07 del inventario de M24b |
| 9. Los caminos de pérdida y la restauración histórica (`restore historical`, `journal rebuild-from-db`, `--accept-journal-loss`, importar una exportación del diario) | ADR-0004 §8.6 y §8.7, D-93 |

**Corrección mía al escribir el reparto:** el selector que le mostré terminaba en «y los caminos de pérdida», y al
pasarlo a la especificación se me cayeron, mientras entraban dos piezas que el selector no nombraba (la validación
del checkpoint y `credential_state`). Dejarlos fuera habría sido una decisión mía sobre el alcance que él aprobó.
Repuestos como pieza 9; sin ellos Melora se queda **fallando cerrada sin ninguna orden con la que desatascarse**
en los tres casos de §8.7.

Le ofrecí tres cortes y **eligió entregarlo de una vez, con un solo paquete de prueba al final**. Le dije antes de
preguntar que el volumen es bastante mayor que el de M24d-2 y que tardaría más en ver algo; lo asumió.

**Lo que esta decisión NO cambia.** Es una decisión sobre **el paquete de prueba**, no sobre cómo encargo el
trabajo: `.claude/rules/agent-boundaries.md` sigue imponiendo **una pieza por encargo**, así que internamente las
nueve piezas van en encargos separados y en el orden de la tabla. Lo que el owner verá es un único paquete cuando
estén todas.

**Lo que esta decisión sí cambia.** No habrá aprobaciones intermedias, así que la verificación entre piezas es
**entera mía**: medición, revisión y auditoría del diff acumulado antes del paquete, con la regla de re-cierre de
`.claude/rules/milestone-gates.md`.

### D-383 · ADR-0004 §6.1 confirmada: el llavero nunca viaja con los backups (2026-11-19, decidida)

§6.1 estaba marcada **«PENDIENTE DE CONFIRMACIÓN DEL OWNER»** desde la revisión del **2026-09-15**, con la opción
A elegida pero sin confirmar. El owner **confirma la opción A**: el volcado lleva los secretos **cifrados** y el
llavero (`keyring/secret.key`, 45 bytes) **no forma parte de ningún artefacto de backup**; lo custodia él aparte,
por canal y soporte distintos de las copias.

**Confirmada con su coste dicho delante**, no de pasada: si esos 45 bytes se pierden, los secretos guardados no se
descifran y **los tombstones quedan inservibles para siempre** (el digest no se puede recalcular porque el
`user_id` ya no existe); y el servidor **no arranca** tras una restauración sin la `digest_key_version` que usan
los tombstones vigentes — señal **S5** de §8.3, que falla cerrada a propósito.

**Consecuencia para M25:** aunque Melora pase a gestionar las copias (D-382), la opción C de §6.1 —meter el
llavero dentro del artefacto— **queda cerrada**, no reabierta. Hay que quitar de §6.1 la marca de pendiente y
dejar escrito que la confirmación existe y de qué día es.

### D-382 · Las copias de seguridad las gestiona Melora, no el anfitrión (2026-11-19, decidida, cierra UI-Q66)

**UI-Q66** llevaba abierta desde el descubrimiento: las copias nocturnas y «Back up now» del prototipo, ¿son una
función del servidor o se dejan al sistema anfitrión? El owner elige que **las gestione Melora**, que era mi
recomendación, con dos motivos:

1. **Una copia que depende de acordarse acaba no existiendo.** Es lo que hace la diferencia entre tener copias y
   creer que se tienen.
2. **Solo así Melora sabe cuál es la copia más antigua**, y de ese dato dependen cosas ya aparcadas.

Esto **da sitio en el cliente** a lo que el prototipo ya dibuja y hoy está oculto: «Nightly backup — 03:00,
external disk», «Last backup today 03:00» y «Back up now» (CAP-115, `m24b-inventory.md` B07).

**Tres decisiones que estaban aparcadas esperando precisamente esto, y que ahora se pueden abrir** (no se deciden
aquí; se decidirán en la especificación de M25, con medición delante):

1. **Caducidad y compactación del diario de seguridad.** ADR-0004 §8.2 dice que en v1 **no caduca**, y da el
   motivo exacto: *«con backups delegados al anfitrión Melora no sabe cuál es el más antiguo»*. Ese motivo deja
   de aplicar. A ~300 bytes por registro tampoco corre prisa.
2. **El marcador `restore-pending` (señal S1 de §8.3).** Con copias delegadas lo pone el operador **a mano como
   primer paso obligatorio**; gestionadas por Melora, puede ponerlo `melora restore`.
3. **Qué cuenta como «copia buena»** y qué pasa cuando una noche falla: con Melora gestionándolas, eso pasa a ser
   estado que la aplicación tiene que mostrar, no algo que el owner descubra tarde.

**Lo que NO cambia:** el contenido de la copia, fijado en §8.1, y el llavero fuera de ella (D-383).

### D-381 · Siguiente milestone: M25, copias de seguridad y restauración (2026-11-19, decidida)

Cerrado M24, del plan quedaban **M25** (copias y recuperación) y **M26** (endurecimiento y release). El owner
eligió **M25**, que era mi recomendación, con dos motivos:

1. **M26 depende de todo lo demás** (`implementation-plan.md:140`), así que va el último por construcción.
2. **No existe nada de copias de seguridad en el proyecto**: comprobado, ninguna mención fuera de librerías de
   terceros. Hoy su servidor guarda estado que no se puede recuperar si se pierde el disco.

**Corrección a mi propio argumento, medida después de darlo:** le dije «214 GB de audio» y eso es **su disco**, no
Melora. Lo propio de Melora ocupa **~1,26 GB** (`pgdata` 213 MB, `media` 832 MB, `artwork` 139 MB). El riesgo
sigue en pie —no hay copia de nada— pero el tamaño **no** es el argumento.

El inventario medido está en `docs/specifications/m25-backup-inventory.md`, y lo que más condiciona el alcance es
que **`keyring/secret.key` son 45 bytes irreemplazables**: sin ellos una copia de la base queda parcialmente
inservible, y para los tombstones **de forma permanente**. Las preguntas de alcance se le plantean al owner con la
investigación del sector delante (`.claude/rules/look-at-spotify-first.md`).

### D-380 · M24d-2 APROBADO, y con él M24 queda cerrado entero (2026-11-19, decidida)

El owner pidió que **recorriera yo el paquete de prueba** en el emulador en su lugar, arreglando lo que encontrara
y repitiendo hasta que no quedara nada: *«prueba tú por mí el m24d-2-test-package.md en el emulador android, si
todo está bien te doy el aprobado»*. Recorrido entero en `cecb3482`: los diez puntos del paquete **más la pestaña
de pistas** como prueba de regresión, cada uno visto en pantalla y medido en la base
(`docs/specifications/m24d-merge.md` §5.1.21 y §5.1.22). **Sin defectos.** Después dio el **APROBADO**.

**Qué queda dicho, para que el aprobado no tape nada:**

1. **Cuatro cosas no se vieron en pantalla**, todas con prueba automática: la shell de **escritorio** (no puedo
   capturar la pantalla del owner y no lo rodeé), el **403**, el **caso bloqueado** y la **redirección**. El
   bloqueado no se pudo escenificar porque exigía escribir en la base del owner y el entorno lo impidió.
2. **Tres apuntes abiertos en `improvements.md` §64**, ninguno de esta pieza: el recuento del hub no se refresca al
   volver a Perfil, el 404 del artista sin audio descargado (criterio de M9) y el aviso del merge que sobrevive a
   la navegación y tapa dos filas (**medido igual con pistas**). Los tres son decisiones del owner, no arreglos.
3. **Su base quedó como estaba**: 120 artistas y 622 pistas sin fusionar, 0 descartes, los dos pares intactos. Lo
   único que queda son **8 entradas en «Merge history», todas deshechas**, y los eventos de auditoría de mis dos
   pasadas.

**Con esto M24 está cerrado entero**: M24a, M24b, M24c, M24d-1 (pistas) y M24d-2 (artistas). Lo siguiente lo
decide el owner; del plan D-327 quedaban **M25** y **M26**.

### D-379 · `melora` sube a 0074 para que el owner pruebe artistas (2026-11-19, decidida)

Su servidor real está en **0072**, que es donde lo dejó el merge de **pistas**; el de **artistas** necesita
**0074**. Sin ese paso no hay nada que probar: las rutas de artista responderían error de base.

**Lo que hacen las dos migraciones, medido antes de preguntar:** **0073** añade a `artist` una columna
`merged_into_id` **nulable**, su índice, una restricción de que no se apunte a sí misma, dos permisos al rol del
worker, y **amplía** —no reduce— la lista de tablas que admite el diario del merge. **0074** sólo **crea las dos
funciones** (`catalog_merge_artists` y el undo). **Ninguna borra ni reescribe datos**, y las dos tienen marcha
atrás.

Le ofrecí tres salidas: migrar su base, probar contra el banco 8001 sin tocarla, o que yo recorriese el banco
primero y decidiera después. **El owner decide migrar.** Pesó que los duplicados reales ya medidos
—Guns N' Roses, Wind Rose— **están en su base y no en el banco**, así que probar en el banco sería probar con
datos inventados.

**Y un hecho que cambia cómo se cuenta este paso, medido después de decidirlo:** la migración **no es un comando
aparte**. `api_entrypoint.py` llama a `apply_migrations()` —`upgrade head`— **al arrancar el contenedor**, así que
**reconstruir y levantar `api` ya lleva la base a 0074**. No existe la opción de reconstruir sin migrar, y no hay
un paso manual que se pueda olvidar.

Consecuencias que asumo con la decisión:

1. La reconstrucción de `api`+`worker` **deja de ser sólo «que la imagen recoja los commits»**: es también el
   momento en que su base cambia de versión. Se mide la versión **antes y después** y se dice en el paquete.
2. Reconstruir es **obligatorio** en esta entrega por un segundo motivo independiente: el cliente exige el campo
   `track_count`, que sólo existe desde `453cfc71`. Contra una imagen vieja, la pestaña de artistas daría error de
   carga y el contador del hub se quedaría en «—».

### D-378 · El resumen de artista de la lista lleva su número de pistas (2026-11-19, decidida)

**Lo encontré al ir a encargar la lista de escritorio**, comparando la maqueta con lo que emite el servidor: la
maqueta **D02h** pinta bajo cada artista de la fila su catálogo —«3 tracks», «1 track»— y el resumen que manda
`GET /api/v1/admin/catalog/duplicates?kind=artist` es **sólo `{id, name, artwork}`**. Ese número **no existe** en
esa respuesta; sí existe en la vista previa, pero pedirla por fila serían ~25 peticiones para pintar una lista.

Nótese que **el móvil no lo pide**: 02i pone «2 artists» como subtítulo. La asimetría está en el diseño aprobado,
no en la implementación.

Le ofrecí tres salidas: añadirlo al servidor (fiel a D02h, se calcula una vez por página, pero ese diff **vuelve a
pasar revisión y auditoría** y hay que esperar a que la batería libere `melora_ci`); escritorio sin recuento
(cero coste, desviación visible, y se pierde de un vistazo cuál de los dos tiene más catálogo); o dejarlo para
después del milestone.

**El owner decide añadirlo al servidor.** Consecuencias que asumo con la decisión:

1. **Reordena el día.** La pieza de servidor necesita la base, así que van antes las pantallas de escritorio que
   **no** dependen del recuento —comparar e historial— y la lista de escritorio va después del recuento.
2. **El número esperado de la batería deja de ser 3129/1**, porque esa pieza añade pruebas. La expectativa se
   recalcula cuando esté escrita; lo que no vale es dar por bueno un recuento sin expectativa previa.
3. El recuento es **dato de catálogo**, no actividad de nadie, así que no roza D-363.4.

### D-377 · El historial de merges lleva pestañas Tracks/Artists (2026-11-19, decidida)

**Lo encontré al ir a encargar la pantalla**, comparando la maqueta con el contrato del servidor: la maqueta
**05b** dibuja el historial como **una sola lista que ya mezcla los dos tipos** —su cuarta fila es
«Guns N' Roses → Guns N' Roses», un artista, junto a tres pistas— y **no tiene segmentado**. Pero
`GET /api/v1/admin/catalog/merges` pide el `kind` como **parámetro obligatorio** y sirve **un tipo por
petición**. O sea que la maqueta aprobada y el contrato no encajan, y eso no se ve leyendo sólo una de las dos.

Le ofrecí tres salidas: pestañas (una petición por pestaña, paginación correcta, cero servidor); una lista mezclada
en el cliente (fiel a 05b, pero **dos cursores independientes**, así que al paginar el orden puede repetir o
saltarse filas, y habría que poner tope y renunciar al scroll infinito); o una lista mezclada **bien**, con el
servidor devolviendo los dos tipos con un cursor único — correcta, pero hoy toca servidor y **reabre la revisión y
la auditoría ya pasadas**.

**El owner decide pestañas.** Queda una **desviación consciente de 05b**, y es coherente con **02i**, que él mismo
aprobó con segmentado en la pantalla de duplicados. La lista mezclada con cursor único queda como mejora posible
si algún día molesta tener que cambiar de pestaña.

### D-376 · La pantalla de comparar ensaña el identificador de MusicBrainz **efectivo** (2026-11-18, decidida)

Lo encontró la revisión de servicios: el bloqueo por «identificadores distintos» usa la referencia **o** el que
resuelve el canal de YouTube Music, pero el campo que se ensaña junto a cada artista era **sólo la referencia**.
O sea que un artista cuyo identificador viene del canal aparecía **en blanco**, y el admin leía «no son el mismo
artista» con un hueco justo donde está el dato que lo causa.

El owner decide **ensañar el efectivo**: la referencia si la hay y, si no, el que resuelve su canal. Así el aviso
y los datos de la pantalla cuentan la misma historia, y deja de haber **dos nociones de «el identificador del
artista»** en el mismo fichero. Manda la referencia cuando están las dos, porque es la que mira la función del
merge.

### D-375 · El paso 9 del merge registra la carátula que copió (2026-11-18, decidida)

Hoy el diario del paso 9 guarda sólo el valor *anterior* de B (`NULL`) y **no cuál carátula copió**, así que la
guarda del undo tiene que releer `artist.artwork_id` del absorbido vivo. El owner decide **registrar también el
valor copiado ahora**, con lo que la guarda pasa a ser exacta y deja de leer nada vivo.

Lo que lo hace barato es la ventana: **0074 todavía no está aplicada en su base** (`melora` sigue en 0072), así
que cambiar el cuerpo de la función no necesita migración nueva. Si se decidiera más tarde, sí.

El riesgo que cierra es un **resto, no una corrupción**: si el absorbido cambia de carátula entre fusionar y
deshacer, la comparación vieja no casa y la copiada se queda en el superviviente. La otra vía que §58.2 daba por
abierta —que el conserje desalojara la carátula— **está medida y es falsa**: ver D-374.

### D-374 · S11c pasa de protección a prueba (2026-11-18, decidida)

La ficha de S11c pedía proteger en el conserje de carátulas la del artista absorbido mientras su fusión siguiera
deshacible, porque «el undo devolvería `artist.artwork_id` apuntando a una carátula borrada». **Medí el conserje
y eso es falso por tres vías independientes:**

1. **Desalojar no borra la fila ni toca `artist.artwork_id`** (D-246.2): devuelve la fila de `artwork` a
   `pending` con `content_hash` NULL y `evicted_at` puesto, y sólo desaparecen los ficheros. El conserje no
   escribe nunca en `artist`. El puntero sigue válido y el BlurHash se conserva.
2. **Si el merge copió la carátula de A a B, queda protegida a través de B** —que tiene ya las pistas, álbumes y
   seguidores de A—, y además la promoción la pasa a `persistent`. El caso común se protege solo.
3. **La promoción es de un solo sentido** (medido: las dos únicas escrituras de `persistence` ponen
   `'persistent'`), y desalojar exige `temporary_ttl`. Una carátula que tuvo alguna referencia mientras corría el
   conserje ya no se puede desalojar nunca.

Así que la ventana nueva que abre el merge es sólo «A ganó su primera referencia menos de una pasada (1 h) antes
de fusionarse», y su peor caso es que la carátula se vuelva a descargar sola la primera vez que alguien mire al
artista (medido en la condición de reclamable: `last_accessed_at > evicted_at`).

El owner decide **cambiar la protección por la prueba que fija lo medido**, y corregir los cuatro textos que
decían «carátula borrada». La prueba es lo que queda vigilando: si alguien cambia el conserje, cae ahí.

### D-373 · M24d-1 APROBADO (2026-11-15, decidida)

El owner aprueba la primera entrega de M24d —fusionar **pistas** duplicadas— tras el recorrido que hice yo en el
emulador **contra su instancia real**, a petición suya («el paquete de prueba lo haces tú»). Queda registrado en
`docs/quality/m24d-1-bench.md`.

Lo que se verificó sobre su base, no sobre un banco: la lista propone sus dos duplicados reales con el vídeo de
origen de cada copia; el audio pasa a la copia que no lo tenía y la superviviente reproduce su fichero; un «me
gusta» se mueve solo; el deshacer restaura de forma exacta; «Not a duplicate» se puede deshacer; y la auditoría
registra las acciones sin datos de oyentes. **Su biblioteca quedó como estaba** y los dos duplicados siguen sin
fusionar: lo hará él cuando quiera.

Con esta entrega, `melora` pasó de **0069 a 0072** (imágenes anteriores guardadas como `pre-m24d1`).
Residuales aceptados en `docs/improvements.md` §50 y §51. Pendiente de M24d: la segunda entrega, **artistas**.

### D-372 · El filtro de pistas fusionadas alcanza sólo a lo que el oyente ve (2026-11-14, decidida)

El owner elige «sólo lo que se ve»: las lecturas que pintan algo para el oyente resuelven la pista viva, y los
recuentos y agregados internos no se tocan. Inventario cerrado en `docs/specifications/m24d-merge.md` §4.7.1.

### D-371 · La cola de Last.fm queda como riesgo aceptado (2026-11-13, decidida)

La medición que D-369 exigía paró medio arreglo: `lastfm_love_queue` no tiene ninguna columna que sirva de
discriminador (`created_at` lo reescribe el upsert y sostiene la caducidad; `version` puede coincidir). El owner
decide dejarlo así y anotarlo. Detalle y arreglo apuntado en `m24d-merge.md` §D-371.

### D-370 · El diario deja de guardar la fila entera de las colas de Last.fm (2026-11-13, decidida)

### D-369 · La forma `updated` del diario necesita un discriminador (2026-11-13, decidida)

Aplicado a `lastfm_love_sent`, cuyo `sent_at` sí sirve; en la cola no hay columna válida (D-371).

### D-368 · Las colas de Last.fm borradas por choque no se reponen al deshacer (2026-11-13, decidida)

Elimina la clase entera de fallos en vez de un caso: ni resucita lo borrado ni lo pierde en silencio. Los «me
gusta» de Melora sí se reponen, así que lo que el usuario ve no cambia.

### D-367 · Una descarga en `validating` se deja terminar al fusionar (2026-11-13, decidida)

No se tira trabajo: si la superviviente no tenía audio, el merge ya le pasó el de la absorbida. Que un
`validating` publique sobre la absorbida es lo querido, no un descuido.

### D-366 · M24d-0: maquetas APROBADAS (2026-11-13, decidida)

El owner aprueba, con la opción recomendada, las maquetas de `a102c7c1`:
- `docs/design/m24d-mobile.html`, con 34 marcos;
- `docs/design/m24d-desktop.html`, con 30 marcos.

Valen tal como están, incluidos los textos propios que lista la cabecera de cada fichero.

Correcciones del orquestador antes de enseñarlas:
- los pares de ejemplo quedan dentro del umbral de candidatos (Δ ≤ 15 s y mismo `version_type`);
- el título del diálogo es «Merge these tracks?» y «Merge these artists?», porque los duplicados se llaman igual.

Nota: los candidatos de pista exigen además el mismo `version_type` (spec §5.3). Es más estrecho que D-363.2, y se
le dice al owner.

### D-365 · M24d: preguntas de la especificación (2026-11-13, decidida)

El owner elige las cinco opciones recomendadas de `docs/specifications/m24d-merge.md` §7:

1. **Q1 · Undo respeta lo último.** Solo vuelve lo que sigue como lo dejó el merge. Un like que el usuario quitó después
   no reaparece.
2. **Q2 · «Not a duplicate» reversible.** Hay «Undo» en el aviso de 5 s y una sección «Dismissed» con «Restore».
3. **Q3 · Sin contraseña antes de unir.** El merge se deshace exacto y hay pantalla de confirmación.
4. **Q4 · Preseleccionada, la más completa.**
   - Pistas: la que tiene audio. Si empatan, la más antigua.
   - Artistas: la que tiene enlaces (MBID, YouTube Music) y más pistas. Si empatan, la más antigua.
   - El caso de artistas lo añadió el orquestador al plantear la pregunta, porque la especificación solo cubría pistas.
     En los 4 duplicados de `melora` acierta.
5. **Q5 · Solo pares propuestos en M24d.** No hay buscador «Find duplicate».

### D-364 · Merge de duplicados, bloque 2: pantalla y audio; el milestone se llama M24d (2026-11-13, decidida)

El owner elige las dos opciones recomendadas:

1. **Pantalla en móvil y escritorio.**
   - Hay una entrada «Duplicates» en Server administration (móvil) y en el hub «Server» (escritorio).
   - El flujo es: lista de candidatos → comparar lado a lado → elegir cuál se queda → confirmar.
   - «Undo merge» está en el registro.
   - No hay prototipo, así que se hacen **maquetas HTML antes de código** y se aprueban, como M24b-0.
2. **Audio: el mejor disponible.**
   - La que se queda conserva su audio si lo tiene. Si solo lo tiene la absorbida, ese audio pasa a la que se queda en
     lugar de perderse.
   - La comparación dice cuál tiene audio.
   - Una descarga en curso de la absorbida se cancela y se avisa.

**Nombre (decisión del orquestador):** el milestone se llama **M24d**. El plan lo llamaba «M24» sin letra, y ADR-0011 y
ADR-0014 ya lo citaban como M24/M24a.

**Lo decide el orquestador en el ADR de M24d**, por ser interno:
- ids antiguos: redirección por `merged_into_id` o `TrackAlias`;
- rol y grants de base;
- cadenas de fusión comprimidas, con CHECK e índice;
- mixes y recomendaciones;
- love de Last.fm;
- metadatos de la superviviente (por defecto, los suyos).

Lo que hace Spotify con los seguidos tras unir artistas no se encontró, así que esa regla es propia de Melora.

### D-363 · Merge de duplicados, bloque 1: alcance, detección, deshacer y privacidad (2026-11-13, decidida)

El owner elige las cuatro opciones recomendadas. Base: `docs/discovery/merge-inventory.md` (con los duplicados medidos
en `melora`, §7) y `docs/research/merge-duplicates-research.md`.

1. **Alcance: pistas y artistas**, en dos entregas.
   - Primero pistas, con la regla ya fijada en ADR-0001 §9 y sus enmiendas de ADR-0023 §3 y ADR-0024 §5.
   - Después artistas: sus pistas y los seguidos pasan al que se queda.
   - Los álbumes quedan fuera hasta que aparezca un duplicado; hoy no hay ninguno.
2. **Detección: el sistema propone y el admin une.**
   - Hay una lista de posibles duplicados.
     - Pistas: mismo título normalizado, mismo artista y duración parecida.
     - Artistas: mismo nombre o mismo MBID.
   - El nombre sirve solo para **proponer**. Unir es siempre decisión del admin tras comparar. No contradice D-206, que
     prohíbe unir por el nombre, no señalarlo.
   - Nunca hay merge automático (ADR-0020 §2).
3. **Deshacer exacto.** Se guarda qué se movió, y «Undo merge» lo devuelve tal como estaba. Es el «reversible» de
   ADR-0001 §9 llevado al máximo.
4. **Privacidad: nada de otras cuentas.** La comparación muestra solo datos del catálogo. El merge mueve los datos
   privados sin enseñarlos, ni siquiera como recuentos.

Medido antes de preguntar: los 2 artistas y las 2 pistas duplicados de `melora` son la consecuencia aceptada de ADR-0020
§2 (dos `video_id` dan dos pistas) y de D-206 (sin confirmar, artista nuevo). Las filas vacías vienen de la resolución de
candidatos de los mixes. No es un fallo de entrada que haya que tapar antes.

### D-362 · Siguiente: el merge de duplicados; antes, §49.18 (2026-11-13, decidida)

El owner elige, con las opciones recomendadas:

1. **Siguiente milestone: el merge de duplicados** («M24» sin letra; ADR-0020 y ADR-0025). Empieza por el
   descubrimiento:
   - los duplicados que hay hoy en el catálogo;
   - lo que fijan los ADR;
   - cómo lo resuelve Spotify.

   Las preguntas se le plantean al owner antes de especificar. M25 y M26 quedan después.
2. **Excepción a «mejoras al final»:** §49.18 se arregla antes. Son las dos pruebas de M22b con `NOW` fijado al
   importar, que dan 2 rojas falsas en cada batería completa.

### D-361 · M24b APROBADO (2026-11-12, decidida)

El owner da el **APROBADO** a M24b: administrar la instancia y los proveedores desde la app. Árbol aprobado: `8600d65f`.
- Registro: `docs/quality/m24b-review-audit.md`.
- Servidor reconstruido: `melora` en `0069_instance_read_grants`, versión de producto `0.24.0`.
- Cliente: 4872 verdes.
- Banco §5.2 recorrido en el emulador, con los 11 criterios vistos. Encontró R6 (`fa09e54e`), revisado y auditado.

Lo aceptado sin ver en pantalla, dicho en la pregunta:
- el aviso «sin permiso» dentro de la tarjeta de Providers y del Test;
- el escritorio, que solo tiene pruebas de widget.

Restos en `docs/improvements.md` §49.1-20. El siguiente milestone lo decide el owner.

### D-360 · M24b-0: maquetas APROBADAS (2026-11-12, decidida)

El owner aprueba las maquetas `docs/design/m24b-mobile.html` (42 marcos) y `docs/design/m24b-desktop.html` (37
marcos), sobre `bf12cc4d`. Valen tal como están, incluidos los textos y las disposiciones marcados como propios en la
cabecera de cada fichero, con dos decisiones:

1. **Escritorio:** una entrada «Server» en el grupo Administration de la barra lateral, después de «Audit log»
   (patrón de «Download queue» de M24c). Abre un hub con Storage, Providers y Server settings, cada uno con su
   subtítulo de estado, y cada página lleva la miga «Server ›».
2. **«Test» cuando no se puede probar** (YouTube Music frenado; Last.fm sin configurar, suspendido o parado por
   límite de tasa): el botón va **desactivado y dice el motivo**, como en la maqueta móvil. Donde el escritorio lo pinta
   activo (D04g-j), manda esta decisión. El resultado «Not run» (05c/D05c) queda solo para la carrera: el estado cambió
   entre la última lectura y el toque.

La retención de auditoría de las maquetas se corrigió al mínimo real de 180 días (`0007_audit.py`,
`_MINIMUM_RETENTION_DAYS`). El texto del 422 es «Keep it for at least 180 days.».

### D-359 · M24b: preguntas abiertas de la especificación (2026-11-12, decidida)

Las preguntas Q1-Q8 de `docs/specifications/m24b-instance.md` §6. Todas van con la opción recomendada salvo Q5:

1. **Versión (Q5): se crea una versión de producto.**
   - Es la elección del owner frente a la recomendación de no mostrar versión.
   - Será un número semántico (p. ej. `0.24.0`) escrito en el proyecto del servidor, que se sube a mano al cerrar cada
     milestone.
   - El servidor lo lee y lo anuncia en el handshake.
   - La tarjeta del servidor lo muestra como «v0.24.0», a cualquier usuario, igual que el resto de la tarjeta (D-357.3).
   - No sustituye a `api_version`, que sigue siendo la versión del contrato.
2. **«Simultaneous downloads» de Settings de usuario (Q7):** se quita (C6).
3. **Resultado del Test (Q3):** no se guarda. Se ve en la pantalla de quien lo lanzó; sin tabla ni migración.
4. **Relectura de Providers (Q8):** cada 30 s mientras está visible.
5. **Test de Last.fm (Q1):** escribe en la puerta como cualquier llamada (ADR-0034): un 10, 13, 26 o 29 para el envío.
   Un éxito no levanta una parada vigente.
6. **Clases de fallo (Q6):** las del §3. `transient` y `unavailable` sueltos no cuentan.
7. **Permiso y auditoría del Test (Q2, Q4):** `server.maintenance.run`. Sin auditoría: log estructurado y límite de un
   Test por proveedor cada 60 s.

### D-358 · M24b, bloques 2-4: estado, disco, ajustes y lo que queda fuera (2026-11-12, decidida)

Resto de preguntas de `docs/discovery/m24b-inventory.md` §2. Todas con la opción recomendada salvo la del disco:

1. **Estado de un proveedor (P5):** sale de la configuración (configurado o no) y del último fallo real observado, más un
   botón «Test» bajo demanda. Sin sondeo periódico.
2. **Disco (P4):** **solo libre y total del volumen**, lo que ya da `GET /admin/status/storage`. Elección del owner
   frente a la recomendación: no hay desglose de audio y carátulas.
3. **Nombre del servidor (P3):** solo lectura en la app, con el host como respaldo. Se cambia en el entorno.
4. **«Server settings» (P10):** pantalla nueva de admin con la retención de la auditoría (editable, con la
   reautenticación que ya exige el servidor) y el estado del diario de seguridad (solo lectura).
5. **Calidad (P9):** se quitan «Minimum quality» y «Download quality». Como mucho, se informa del formato real de la
   fuente.
6. **Registro (P11):** solo invitaciones (D-06), sin interruptor.
7. **Ajustes de despliegue (P12):** se quedan en entorno y no se exponen.
8. **Cookies o token de YouTube Music (P8):** fuera de M24b (D-29).
9. **Caché (P14):** solo métricas (la caché de Last.fm frente a su tope, ADR-0012 §9). D-41 y D-45 se deciden aparte.
10. **P7** (cambiar o borrar la clave de Last.fm desde la app) no aplica: las credenciales siguen en entorno (D-357.2).

### D-357 · M24b, bloque 1: alcance (2026-11-12, decidida)

Preguntas P1, P6, P2 y P13 de `docs/discovery/m24b-inventory.md` §2. Respuestas del owner:

1. **«Download sources» (P1):** pasa a ser una pantalla «Providers» de estado. Lista las integraciones reales
   (YouTube Music, Spotify import, Last.fm) con su estado y salud. No lleva prioridad, ni encendido/apagado, ni «Add
   source» (D-02 sigue en pie).
2. **Credenciales de Last.fm de la instancia (P6):** **siguen en entorno**, como decidió M21 (D-288.4). La app solo
   muestra si están configuradas; para cambiarlas hay que tocar el servidor y reiniciarlo. Con esto, la parte de P7 sobre
   qué pasa al cambiar la clave desde la app queda fuera de M24b.
3. **Recuentos y disco de la instancia (P2):** los ve **cualquier usuario** en la tarjeta del servidor, no solo Admin y
   Owner. Es elección explícita del owner frente a la recomendación (coherencia con M16 Q4). Se acepta que revela el
   tamaño de la biblioteca compartida a los oyentes. Lo que sí es de admin (pantallas de proveedores y de ajustes) sigue
   protegido por sus permisos.
4. **Diseño (P13):** maquetas HTML de móvil y escritorio, aprobadas por el owner antes de implementar, como en M24a y
   M24c.

### D-356 · M24c-7 APROBADO (2026-11-12, decidida)

El owner da su **APROBADO** a M24c-7, la prioridad de un job desde la ficha de una cuenta («Download next» y
«Remove priority»). Solo se escribe `acquisition_job.admin_priority` (1 o NULL). La reclamación lo elige por la reserva
de admin, que vale 0 con concurrencia 1 o con el freno activo (D-345 Q2, D-355).

Se aprueba sobre `fcb656d5`:
- Migración `0068_job_admin_priority_grant`; `melora` en 0068.
- Servidor reconstruido (`:pre-m24c7`).
- Integración completa: 2732 verdes. De las dos rojas, una se arregló (`72675939`) y la otra es ajena (§48p).
- Cliente: 4653 verdes.
- §7.7 recorrido en el emulador contra el banco: los seis criterios vistos.
- En el banco salió un defecto (el evento de progreso perdía el flag), arreglado en R18 (`84871ffc`), revisado,
  auditado y vuelto a ver.
- Filas de unos 66 px frente a los 58 del HTML, contadas al owner.
- Registro: `docs/quality/m24c-7-review-audit.md`. Restos en `docs/improvements.md` §48o.1-17.

### D-355 · M24c-7: una fila priorizada cuando la reserva cae a 0 (2026-11-12, decidida)

Contexto: con concurrencia 1 o con el freno activo, la reserva de admin vale 0, y «Download next» va desactivado
(D-345 Q2).

**Decisión del owner.** Una fila que ya estaba priorizada:
- conserva la etiqueta «Next»;
- mantiene activo «Remove priority»;
- muestra bajo la etiqueta «Waits until more than one download at a time».

La marca no se borra: vuelve a actuar sola cuando hay hueco. Descartados:
- borrar las marcas automáticamente, porque se pierde la elección del admin y habría que auditar un cambio que no hizo
  nadie;
- dejar la etiqueta sin aviso, porque promete algo que no ocurre.

Especificación: `docs/specifications/m24c-downloads.md` §7.3, §7.4 y §7.7.6.

### D-354 · M24c-6 APROBADO (2026-11-12, decidida)

El owner da su **APROBADO** a M24c-6, el reintento masivo de los fallidos desde la cola del servidor. Sólo se
reintentan las clases transitorias (`transient`, `unavailable`, `rate_limited`). Ningún camino reencola un job
`failed`: sus solicitantes pasan a un job nuevo o al vivo de la misma variante, igual que «Try again» (ADR-0005,
«Precisión 2026-11-11 (M24c-6)»). Si el número cambió, la hoja se reabre con el nuevo (`409`).

Se aprueba sobre `39ea38cd`:
- Sin migración.
- Integración completa en verde (2718), con el deadlock de §48m.6 resuelto en la fixture.
- Servidor reconstruido (`:pre-m24c6`).
- §6.5 recorrido en el emulador contra el banco: los cinco criterios vistos.

Registro: `docs/quality/m24c-6-review-audit.md`. Restos: `docs/improvements.md` §48n.

### D-353 · M24c-5 APROBADO (2026-11-11, decidida)

El owner da su **APROBADO** a M24c-5. Con D-345 Q0, opción B, «Try again» ya no reencola un job `failed` compartido.
Cierra las solicitudes propias sobre él y crea un job nuevo, o converge con el vivo. También reapunta los ítems de lote
activos del propio usuario. No toca las filas, la versión ni la cuota de otras cuentas (ADR-0005, «Enmienda
2026-11-11»).

Se aprueba sobre `a7db34c0`:
- Sin migración y sin cambios en el cliente.
- Integración completa en verde, salvo el deadlock intermitente de M24c-4 (§48m.6).
- Servidor reconstruido (`:pre-m24c5`).
- §5.6 recorrido en el emulador contra el banco: el reintento de A no movió nada de B, y el de B se unió al job de A.

Registro: `docs/quality/m24c-5-review-audit.md`. Restos: `docs/improvements.md` §48m.

### D-352 · M24c-4 APROBADO (2026-11-11, decidida)

El owner da su **APROBADO** a M24c-4, la ficha de una cuenta en la cola de descargas. Incluye:
- **Servidor:** `GET /api/v1/admin/downloads/queue/accounts/{user_id}`, el interés de tiempo real por una cuenta y
  los eventos `admin.downloads_account.changed` y `admin.download.progress`.
- **Cliente:** la pantalla móvil 05 y el panel de escritorio D05, con D-351.

Se aprueba sobre `bbdda1dc`, con la integración completa en verde (2686) y el servidor reconstruido. Los escenarios
de §4.5 pasan en el emulador y en escritorio contra el banco de `melora_ci`. En la instancia real, la ficha de joel
responde bien por la API. El detalle está en `docs/quality/m24c-4-review-audit.md`, y los restos en mejoras §48l.

### D-351 · M24c-4: dos desviaciones aceptadas del panel D05 (2026-11-11, decidida)

El owner las vio en una imagen del panel renderizado y las acepta frente a la maqueta 1:1
(`docs/design/m24c-desktop.html`, D05):
- **Botón X para cerrar** en la cabecera del panel. La maqueta no lo tiene; el panel también se cierra volviendo a
  pulsar la fila de la cuenta, y se cierra solo cuando queda vacía.
- **«Queue settings» debajo de la tabla** cuando el panel está abierto. La maqueta solo muestra la tabla; así la pausa
  global y el máximo de descargas siguen a mano sin cerrar el panel.

### D-350 · M24c-3 APROBADO (2026-11-11, decidida)

El owner da su **APROBADO** a M24c-3, la concurrencia de descargas de 1 a 4. Incluye:
- **Servidor:** `PUT /api/v1/admin/downloads/settings/max-parallel-jobs` con `downloads.settings.manage`, validación
  estricta de 1 a 4, sin auditoría si el valor no cambia, y auditoría `downloads.settings.max_parallel_jobs.changed`.
- **Cliente:** fila, hoja 06 y diálogo D06, optimista con confirmación por secuencia, y recomprobación de la sesión al
  cerrar.
- **Worker:** 4 ranuras por defecto (D-349).

Se aprueba sobre `1ee46065`. Los 4 escenarios de §3.6 pasan: el 1 y el 4 en la instancia real, y el 2 y el 3 en el
banco de `melora_ci`. El detalle está en `docs/quality/m24c-3-review-audit.md`, y los restos en mejoras §48k.

### D-349 · El worker arranca con 4 ranuras (2026-11-10, decidida)

Al recorrer §3.6 de M24c-3 se vio que el worker de la instancia real tiene `MELORA_WORKER_SLOTS=2`, el defecto del
compose desde D-230, y nunca corre más descargas que ranuras. Con eso, elegir 3 o 4 en «Maximum parallel jobs» se
guardaba pero no cambiaba nada.

El owner elige **subir el defecto a 4**, el tope del selector, frente a avisarlo en la pantalla o dejarlo anotado. El
límite real sigue en la base: la reclamación de la 0037 calcula `cap` desde `max_parallel_jobs` (1 con freno) y para
cuando `in_flight >= cap`, contado para toda la instancia. Con 4 ranuras, el ajuste de la app es el único mando. Con
el valor en 2 no cambia nada.

Sustituye solo el número de ranuras de D-230. Su ritmo de ~20 s entre arranques, el freno y el techo de CPU del
contenedor siguen vigentes. El techo de CPU nunca llegó al compose (no hay `cpus` ni `deploy:` en el servicio
`worker`), y con 4 ranuras esa red de seguridad pesa más: queda anotado en mejoras §48k. Un `MELORA_WORKER_SLOTS`
explícito en el entorno sigue teniendo prioridad.

### D-348 · M24c-2 APROBADO (2026-11-10, decidida)

El owner da su **APROBADO** a M24c-2, la pausa global de la cola. Incluye:
- **Migración 0067:** `admin_paused_by` sin FK, CHECK de 1 a 4 en `max_parallel_jobs` y `GRANT UPDATE` por columna.
- **Rutas:** `PUT`/`DELETE /api/v1/admin/downloads/queue/pause`, con auditoría estricta, relectura del actor y 503
  por `lock_timeout`.
- **Borrado de cuenta:** si se borra quien pausó, `paused_by` pasa a la marca de cuenta borrada (uuid nulo) y se
  avisa en vivo.
- **Cliente:**
  - interruptor con la hoja 03 o el diálogo D03;
  - nota 04/D04 y «paused by … at …»;
  - optimista con revertido y marca de error;
  - el control se oculta sin `downloads.queue.manage`.

Se aprueba sobre `e49724d6`. Los 7 escenarios de §2.8 pasan en la instancia real. El detalle está en
`docs/quality/m24c-2-review-audit.md` y los restos en mejoras §48j.

**Decisiones del orquestador aceptadas con el APROBADO:**
- el uuid nulo como marca de cuenta borrada, en lugar de NULL;
- el texto propio «paused at {hora}» para una pausa sin autor;
- con pausa y freno a la vez, la nota de pausa va primero;
- el worker no tiene canal de despertar: al reanudar, arranca en su siguiente sondeo (≤ 5 s).

**Del owner, durante el recorrido:** quitar su pausa propia para la prueba y volver a ponerla después (hecho), y
retener 15 s la fila del planificador para el escenario 6.

### D-347 · M24c-1 APROBADO (2026-11-10, decidida)

El owner da su **APROBADO** a M24c-1: la vista de la cola de descargas del servidor (`GET /admin/downloads/queue`),
la pantalla de móvil y escritorio, la sección «Administration» de la barra lateral (D-346) y el tiempo real admin
(migración 0066, trigger `melora_scheduler`, hub y evento `admin.downloads_queue.changed`).

Aprobado sobre `4ad2f73c`. Los seis escenarios de §1.8 pasan. El 6 lo recorrió el orquestador con el owner fuera del
PC. El detalle está en `docs/quality/m24c-1-review-audit.md` y los restos en mejoras §48h y §48i.

Indicación de trabajo que dio con el APROBADO: las preguntas se lanzan en cuanto existen, con el selector, sin esperar
a que lea un informe largo.

### D-346 · Sección «Administration» en la barra lateral de escritorio (2026-11-09, decidida)

Al hacer el escritorio de la cola (M24c-1a C1b) se vio que la barra lateral de la app no tiene la sección
«Administration». La piden D-20 y las maquetas aprobadas en D-330 (M24a) y D-344 (M24c). La administración de M24a se
implementó como un grupo dentro de Settings, y nadie lo marcó como desviación.

**Decisión del owner:** se añade la sección como pieza aparte dentro de M24c-1.
- Solo es visible con permisos de admin, decidido por `permissions[]`.
- Lleva las entradas de M24a y la cola: Users and access, Download queue y Audit log, en el orden de las maquetas.
- Qué pasa con el grupo de Settings lo decide la pieza, ateniéndose a las maquetas.

### D-345 · M24c: decisiones de la especificación (2026-11-09, decidida)

Especificación: `docs/specifications/m24c-downloads.md` (`4dc0eb36`, `816dabf2` y siguientes). Las preguntas abiertas
están en su §10.

**Decididas por el owner:**
- **Q0 (mejoras §13): opción B.**
  - Quien pulsa «Try again» cierra su propia fila fallida y entra como petición nueva: o se crea un job, o se une al
    job vivo.
  - Las filas de los demás solicitantes no cambian, así que no hay fuga (D-34/D-83) ni cuota ajena.
  - Efecto aceptado: la pista pasa al final de la propia cola.
  - El reencolado del mismo job queda solo para el reintento de admin.
- **Q2: «Download next» se desactiva con motivo** cuando la reserva de admin vale 0, es decir, con concurrencia 1 o
  con el freno activo. Texto propio: «Needs more than one download at a time». Se mantiene la garantía de D-231.
- **Q3:** el reintento en bloque **no** respeta la cuota de cada usuario. Lo decide el admin, queda auditado y el
  número es exacto.
- **Q4:** al reintentar en bloque, quien tenía la pista fallida **se une al job vivo** si ya existe otro para ella. Se
  acepta que eso le permita deducir que otra cuenta la pidió.
- **Q5:** el detalle de una cuenta **no** muestra la pausa propia del usuario, que es estado privado.

**Decididas por el orquestador con la recomendación de la especificación** (texto, orden o clasificación):
- **Q1:** si la cuenta que pausó ya no existe, «paused by a deleted account at {hora}».
- **Q6:** «Nothing to retry» cuando Failed > 0 pero no hay fallos reintentables; «No failed downloads» solo con
  Failed = 0.
- **Q7:** con varios «Download next», sale antes el más antiguo. Hay un solo nivel y 0037 no se toca.
- **Q8:** `upstream_changed` cuenta como fallo permanente en M24c. Va anotado a mejoras.

**Planificación:**
- **Migraciones.** 0067 y 0068 se fusionan en una sola 0067, que va con M24c-2. La de prioridad pasa a 0068.
- **M24c-1 en dos tramos.** 1a: `GET` y pantalla con relectura. 1b: trigger, hub y eventos.
- **Perfil.** `?register=false` para la entrada del perfil.
- **Aislamiento del canal de admin.** Al recibir `account.permissions_changed` se borra el interés de las sesiones de
  ese usuario, así que no hay ventana de 30 s.
- **`admin_paused_by`.** Va sin FK y la limpia `delete_user_in_transaction`. La función de 0064 no se toca.

### D-344 · M24c-0: maquetas aprobadas (2026-11-09, decidida)

El owner aprueba `docs/design/m24c-mobile.html` (marcos 01-09) y `docs/design/m24c-desktop.html` (D01-D09), en
`f7cb4ec2`. Desde ahora son la fuente 1:1 de M24c.

Con la aprobación quedan aceptadas las propuestas propias que listan los recuadros iniciales de las dos maquetas:
- la cifra «Failed» con «N can be retried»;
- el freno como nota ámbar;
- reanudar sin confirmación;
- «paused by {admin} at {hora}»;
- la etiqueta «Next» y el movimiento como confirmación de «Download next»;
- los chips 1-4 con «Save»;
- el texto del reintento;
- «Retry failed jobs» desactivado con «No failed downloads»;
- la entrada «Download queue» en la barra lateral de escritorio.

El orquestador añadió una frase a la confirmación de pausa: «Downloads already running will finish». Es lo que
hace la pausa global según ADR-0028: solo impide reclamar trabajos nuevos.

### D-343 · M24c: preguntas de producto (2026-11-09, decidida)

Siguiente milestone elegido por el owner: **M24c, administración de descargas**. El descubrimiento está en
`docs/discovery/m24c-discovery.md`, con la investigación en su §5.1. El owner responde a las preguntas:

1. **P1. Qué ve el admin:** el resumen por cuenta, como el prototipo. Al tocar una cuenta se ven sus descargas vivas
   (pista, artista, estado, progreso), sin decir si otras cuentas piden la misma.
2. **P2. Reordenar:** «Download next» y «Remove priority» en cada descarga, sobre `admin_priority`. No se arrastra y no
   hay niveles. Hace falta migración, porque hoy `melora_app` no puede escribir esa columna (0035).
3. **P3. Pausa y freno, separados.** El interruptor es solo la pausa del admin (`admin_paused_at`). El freno automático
   se muestra en una línea de solo lectura con su motivo y hasta cuándo dura.
4. **P4. Quién:** Admin y Owner por paquete, sin nada retirable. La app decide por `permissions[]`, no por el rol.
5. **P5. Reintentar:** en bloque, con confirmación y el número exacto. Deja fuera los fallos permanentes, y va
   **después de arreglar mejoras §13**. La solución es propia: las *arr* no lo traen de serie.
6. **P6. Concurrencia:** editable de 1 a 4, con un aviso del riesgo de bloqueo. El tope también va en el `CHECK`. El
   4 es propio y no está medido.
7. **P7. Freno:** solo el estado actual, que ya está guardado. El historial va a mejoras.
8. **P8. Diseño:** primero maquetas HTML de móvil y escritorio, en el estilo de los prototipos (M24c-0). Una vez
   aprobadas, son la fuente 1:1.
9. **P9. Cancelar descargas ajenas:** fuera de M24c, a mejoras.
10. **P10. Auditoría:** las acciones de cola quedan auditadas en el registro de M24a, sin la identidad de los
    solicitantes. No piden reautenticación.
11. **P11. Refresco: tiempo real desde el principio.** Va contra mi recomendación, que era el sondeo. Supone un
    evento nuevo de admin en el canal de M19, con su auditoría de privacidad: el evento no puede llevar datos de otras
    cuentas a quien no sea admin.
12. **P12. Pausa global con confirmación.** Va contra mi recomendación, que era sin diálogo. Antes de pausar se
    pregunta del estilo «Pause downloads for every account?». Reanudar no pregunta: es un supuesto mío, para
    revisarlo en las maquetas.
13. **P13. Otros ajustes del planificador:** no entran (ritmo, cuotas, `per_user_slot_share`). Queda por defecto,
    según la recomendación del descubrimiento.
14. **P14.** La nota de escritorio «…reprioritise the server queue» la compruebo yo antes de las maquetas.

### D-342 · M24a-6 APROBADO; M24a completo (2026-11-09, decidida)

El owner da su **APROBADO** a M24a-6, el traspaso de Owner. Con él queda cerrado M24a entero (de M24a-1a a M24a-6).

Incluye:
- `POST /api/v1/admin/users/{id}/owner-transfer` con la contraseña, verificada fuera de la transacción con
  `ReauthService` y con el limitador compartido con `/auth/reauth`;
- la transacción de ADR-0039 §8: degradar antes de promover, revocar las sesiones del entrante, los resets de los dos
  y las invitaciones del saliente;
- la auditoría `owner.transfer` con el actor como `owner` y el diario `owner_transferred`;
- la hoja «Make owner» (08/D08), que se cierra con el 204 y recarga el propio rol.

No hay migraciones. El contrato concreto está en `m24a-users.md` §7.1, con la fila 429 añadida en la revisión.

Aprobado sobre `9a2c358f`. El detalle está en `docs/quality/m24a-review-audit.md` (M24a-6) y los restos en mejoras
§48g.

**Decisiones del orquestador aceptadas con el APROBADO:**
- el motivo de revocación `owner_transferred`;
- los textos propios: «That password isn't right», «Only an active admin can become the owner», «Too many attempts…»
  y «{name} is now the owner»;
- cerrar la hoja con el 204 sin esperar a la recarga del rol;
- que al recibir el Owner se cierren **todas** las sesiones de quien lo recibe (ADR-0006 §2), también las de otros
  dispositivos.

### D-341 · M24a-5 APROBADO (2026-11-09, decidida)

El owner da su **APROBADO** a M24a-5, borrar usuario. Incluye:
- la función `public.delete_user_account` (0064), que crea el tombstone, seudonimiza la auditoría, borra la cuenta y
  escribe el espejo `user_deleted` del diario;
- los permisos DELETE de `melora_app` sobre seis tablas (0065);
- `DELETE /api/v1/admin/users/{id}`, con `users.delete` y reautenticación reciente;
- el cierre de las sesiones vivas con el motivo `account_deleted`;
- la consola reescrita sobre la misma función;
- en el cliente, «Delete user…» en «…», la hoja de confirmación (D07) y el bloqueo con motivo cuando no se puede
  (uno mismo, el Owner, un Admin sobre otro Admin);
- los arreglos R1a-R1f y B1 (pruebas antiguas al estado de 0064/0065).

Aprobado sobre `2853a2ae`.

**Comprobado antes de pedirlo** (detalle en `docs/quality/m24a-review-audit.md`, S2-C1):
- revisión y auditoría PASS de todas las piezas y de los re-cierres;
- unitaria del servidor 7205, cliente 4285, integración completa 2614 con 1 skip y EXIT 0 sobre `b66bdbb8`;
- rebuild con 0064 y 0065 en `melora`, imágenes `:pre-m24a5`, md5 de 464 ficheros iguales al árbol;
- Windows y APK compilados;
- emulador con los 4 criterios de §6.5. Se borró `m24a-prueba`, con permiso del owner. Admin contra otro Admin no se
  vio en el emulador por no haber un segundo Admin.

Restos en mejoras §48f.

### D-340 · M24a-4 APROBADO (2026-11-08, decidida)

El owner da su **APROBADO** a M24a-4, el reset de contraseña por un admin. Incluye:
- S0: la reautenticación con contraseña errónea responde 403 y no cierra la sesión;
- emitir un enlace de reset de un solo uso con caducidad de 24 h, tras reautenticación (D-339), y mostrarlo una sola
  vez;
- la página pública `/reset` y el canje desde la app («Reset password» en el login, ruta `/reset-password`), que
  cierra todas las sesiones del usuario;
- la revocación de resets vivos al cambiar el acceso (S5a/S5b) y al emitir uno nuevo;
- las piezas S1a-S5, C1a-C2, I1, I2 y los arreglos R1 (caducidad con el reloj de la base) y R2 (`credential_reset`
  en `USER_SCOPED_TABLES`);
- la migración 0063.

Aprobado sobre `4e1bfce6`.

**Comprobado antes de pedirlo** (detalle en `docs/quality/m24a-review-audit.md`):
- revisión y auditoría PASS de todas las piezas, y re-revisión y re-auditoría PASS de R1 y R2;
- unitaria del servidor 7141, cliente 4254, integración completa 2579 con 1 skip y EXIT 0 sobre `4e1bfce6`;
- rebuild con 0063 en `melora`, imágenes `:pre-m24a4`, md5 de 460 ficheros iguales al árbol;
- Windows y APK compilados;
- emulador con los 5 escenarios de §5.5. No se probó Admin contra otro Admin por no haber un segundo Admin.

**Desviaciones de diseño aceptadas tal cual:** «they'll» en los textos; el aviso ámbar «shown only once»; la nota
de dirección local; los textos propios de la hoja de reautenticación y de la pantalla C2; el enlace «Reset password»
en el login, que los diseños no tienen; la ruta `/reset-password`.

**Decisiones del orquestador aceptadas con el APROBADO:**
- D-339 (la reautenticación solo ante `REAUTH_REQUIRED`);
- S0: contraseña errónea en `/auth/reauth` da 403 y no termina la sesión;
- 409 al pedir un reset para una cuenta desactivada;
- `link_uses_public_url` en la respuesta de emisión;
- los límites del canje con la misma forma que los del registro.

Restos en mejoras §48e.

### D-339 · M24a-4: la reautenticación se pide solo cuando hace falta (2026-11-08, decidida)

Emitir un reset exige haber metido la contraseña en los últimos 5 minutos (`REAUTH_MAX_AGE`,
`identity/reauth.py`; `POST /api/v1/auth/reauth`). Los marcos 05/06 no muestran cómo pedirla.

**Decisión del owner:**
- Al pulsar «Reset password», si el servidor responde `REAUTH_REQUIRED`, se abre una hoja con el estilo del
  marco 08 («Make owner»): título propio («Confirm it's you») y campo «Your password». Al confirmar se repite la
  emisión.
- Si la contraseña se metió hace poco, se va directo al enlace.
- La misma hoja servirá para borrar usuario (M24a-5) y para «Make owner» (M24a-6).

**Referencia, según `look-at-spotify-first.md`:** Spotify no tiene este caso. Es el «sudo mode» de GitHub y el
«Verify it's you» de Google: pedir la contraseña solo para la acción sensible y no volver a pedirla durante un rato.
Los textos son propios.

También el 2026-11-08 el orquestador adaptó el plan de M24a-4 (spec §5.3 y §5.4) a lo aprendido en M24a-3:
- el canje se limita como `register`;
- la redacción de `/reset/` va en los logs;
- S1 y C1 se parten en dos piezas cada una.

### D-338 · M24a-3 APROBADO (2026-11-08, decidida)

El owner da su **APROBADO** a M24a-3, las invitaciones. Incluye:
- crear invitaciones de un solo uso con caducidad de 24 h, 7 días o 30 días;
- la lista de pendientes y revocarlas;
- la página pública `/invite/{código}`;
- la vista previa y el registro sin sesión desde «Accept invite»;
- la revocación automática cuando el emisor pierde autoridad (A4);
- la purga diaria;
- la migración 0062.

Aprobado sobre `b551e4c1`.

**Comprobado antes de pedirlo** (detalle en `docs/quality/m24a-review-audit.md`):
- dos rondas de revisión y auditoría. La primera auditoría de la superficie pública dio FAIL por Argon2 sin límite;
  se arregló en R1a/R5 y la segunda dio PASS;
- unitaria del servidor 7041, integración completa 2572, cliente 4192;
- rebuild con 0062 en `melora`, imágenes comprobadas iguales al árbol;
- Windows y APK compilados;
- emulador con los 6 escenarios de §4.5. Encontró **E1** (la vista previa exigía `server_name`, `e2e8babc`) y
  **E2** (la lista no se refrescaba tras un cambio de acceso, `f59cf803`). Los dos se arreglaron, se revisaron y
  auditaron con PASS, y se volvieron a probar en el emulador.

**Decisiones del orquestador aceptadas con el APROBADO:**
- `MELORA_PUBLIC_URL` mantiene su validación permisiva. La estricta (B5) se aplica a `client_base_url`.
- El registro tiene 5/min por IP para toda petición, 5/h para códigos no canjeables y una reserva del intento antes
  de Argon2.
- No hay fila `users.create`: el canje se audita como `invitations.redeem`, con actor y destino el nuevo usuario.
- Si la sesión falla justo después de crear la cuenta, el login muestra «Your account was created. Sign in to
  continue.» (mejoras §48d.1).
- Al llegar al tope de fallos, la invitación se revoca aunque haya reservas en vuelo; esas reciben
  `invitation_invalid`.
- Si falta `server_name`, «Join …» usa el host del servidor (E1, solución propia, con la misma regla que el chip del
  login).

**Desviaciones de las maquetas, aceptadas como están:**
1. en 04, las etiquetas de los campos van en mayúsculas;
2. en 04, se muestra el nombre del servidor o su host en vez de «music.melora.io»;
3. en 04, cambia la pista bajo el usuario;
4. textos propios: la pista para Admin, las frases de revocar, los errores del registro y el aviso del login;
5. en móvil, «Copy» es el botón principal;
6. «Remember this device» viene activado;
7. «Creating account…» no lleva spinner;
8. la página `/invite` no tiene botones Copy (no usa JavaScript), usa un paso 3 genérico si el código no vale, y
   añade `noindex` y `<title>`.

**No visto en el emulador:**
- La nota «Link uses this server address» no apareció, porque el entorno del owner define `MELORA_PUBLIC_URL`. Esa
  rama la cubre una prueba de widget.
- El Chrome del emulador no se usó porque pide aceptar sus condiciones. La página se probó a ancho de móvil en el
  navegador integrado.

**Share (02b): el owner lo pide ahora.** Se hace como añadido a M24a-3 con su ADR (`share_plus`), con revisión,
auditoría y el escenario 1 repetido antes de darlo por cerrado. **Hecho:**
- ADR-0041;
- commits `a8ed7e27`, `23a812dd` y `1ce4aa04`;
- revisión y auditoría PASS, y la re-revisión y re-auditoría de los arreglos también;
- emulador correcto.
Con esto desaparece la desviación 5: en móvil Copy pasa a secundario y Share es el principal, como en 02b.
**El owner dio Share por bueno el 2026-11-08 (`14ab2502`), y con ello M24a-3 queda cerrado.**

**Lo que queda:**
- Share;
- los restos en mejoras §48d;
- las imágenes `:pre-m24a3`, que borra el owner.

### D-337 · M24a-2 APROBADO (2026-11-07, decidida)

El owner da su **APROBADO** a M24a-2: la administración de usuarios. Incluye:
- la lista y la ficha;
- desactivar y reactivar;
- ascender y degradar;
- quitar y devolver `downloads.request`;
- la expulsión inmediata de los otros dispositivos;
- el registro de auditoría por familias.

Cerrado en `87763259`.

**Comprobado antes de pedirlo** (detalle en `docs/quality/m24a-review-audit.md`):
- revisión y auditoría de cada tramo, incluido lo escrito después de cada revisión;
- batería completa;
- integración I1 e I2, con el cierre del stream medido en 47-200 ms;
- rebuild con 0060 y 0061 en `melora`;
- compilación de Windows;
- emulador con los 5 escenarios de §3.5. El emulador encontró E1, la lista desfasada, y se arregló y verificó sobre HEAD.

**Decisiones del orquestador aceptadas con el APROBADO:**
- `/events` sólo exige sesión; quien no tiene `downloads.request` recibe el resumen de descargas vacío y no recibe
  el progreso.
- La revalidación de 30 s cierra el stream si el permiso de descargas cambia, en cualquier sentido.
- Código propio `auth.account_disabled` para sesiones y refresh; el login sigue siendo genérico.

**Desviaciones de las maquetas, aceptadas como están** (mejoras §48c.6-8):
1. el chip de rol dice «Listener» y no «User»;
2. el botón «⋯» va en el hero;
3. hay una línea extra con «Last seen»;
4. la lista muestra el nombre de usuario y no el email;
5. los avatares del registro de auditoría se colorean por posición.

**Lo que queda:**
- sigue M24a-3, las invitaciones, con las migraciones renumeradas desde 0062;
- los restos están en mejoras §48c.

### D-336 · M24a-1b APROBADO (2026-11-07, decidida)

El owner da su **APROBADO** a M24a-1b: email opcional y su cambio, nombre visible, foto de perfil, «Your account» y
«Edit profile». Cerrado en `a642bce4`.

**Comprobado antes de pedirlo:**
- revisión y auditoría en varias vueltas;
- integración contra `melora_ci`;
- rebuild con 0058 y 0059 en `melora`;
- compilación de Windows;
- emulador con `m24a-prueba`: se cumplen los 5 criterios de §2.5.

**Decisiones del orquestador aceptadas con el APROBADO:**
- `image_picker` como selector (ADR-0040);
- la foto se aplica al pulsar Save, como en Spotify;
- topes de imagen: PNG 16 MP y JPEG 24 MP; JPEG progresivo o no entrelazado, 8 MP; proporción 4:1;
- el nombre visible admite emojis compuestos (ZWJ sólo dentro de una secuencia).

**Desviaciones de las maquetas, aceptadas como están:**
1. la pista «Leave empty to remove your email.»;
2. el aviso con el componente de avisos de la app en lugar del `.persist` con «⚠»;
3. la lista «Active sessions» se queda en «Your account»;
4. el subtítulo de Private session es «Hide what you play on this device for 6 hours».

**Lo que queda:** sigue M24a-2. Los restos están en mejoras §48b. La cuenta `m24a-prueba` la borra el owner.

### D-335 · M24a-1a APROBADO (2026-11-07, decidida)

El owner da su **APROBADO** a M24a-1a: el diario de seguridad y el cambio de la propia contraseña. Cerrado en `128aa1fe`.

**Comprobado antes de pedirlo:**
- revisión y auditoría de todo el diff, la batería, I1-I3 e I3b;
- su servidor reconstruido, con 0055-0057 aplicadas a `melora`;
- la prueba en el emulador con el oyente desechable `m24a-prueba`.

**Matices aceptados con el APROBADO:**
1. R-1..R-3 se aplazan a M25 como requisito previo.
2. Hasta M24a-2, la expulsión de los otros dispositivos tarda hasta 30 s.
3. La política pide mínimo 10 caracteres y el botón dice «Save password».
4. `/healthz` no cambia: la alarma del diario está en `/admin/status/security-journal`.
5. El break-glass se lanza con `docker compose exec api`.
6. El diario está en `/data/instance/journal.jsonl` y el checkpoint en `/keyring/journal.checkpoint`.

**Lo que queda:** sigue M24a-1b, con las migraciones 0058 y 0059. La cuenta `m24a-prueba` la borra el owner.

### D-334 · M24a: suposiciones de la spec (2026-11-06, decidida)

Las suposiciones son las de `docs/specifications/m24a-users.md` §9. Todas con la opción recomendada.

1. **M24a-1 se parte en dos:** 1a (diario y cambiar contraseña) y 1b (email, nombre, avatar y 2FA). Quedan siete entregas, cada una con su APROBADO.
2. **Hasta M24a-2**, al cambiar la contraseña los otros dispositivos salen en su siguiente petición o en 30 s como mucho. Se acepta como temporal.
3. **Caducidades de invitación:** 1, 7 o 30 días, con 7 por defecto.
4. **Lo que no tiene marco en las maquetas:**
   - Editar el perfil y quitar el avatar se hacen con los componentes ya aprobados: una hoja en móvil y un diálogo en escritorio, con «Remove photo» dentro.
   - En la ficha, los botones de las entregas siguientes se ven deshabilitados con «Coming soon».
5. **Resto de suposiciones técnicas (§9: 8-11):** se aceptan como están en la spec.

### D-333 · ADR-0039 aceptado (2026-11-06, decidida)

El owner acepta ADR-0039 (`1de20e00`), que pasa a Accepted. Se aprueban expresamente sus enmiendas:

- **ADR-0004:** el sujeto del diario es sólo el digest y hay un formato único.
- **ADR-0006 §2/§3/§5:** la regla real de Owner único, sin caché de sesiones y con aviso inmediato por `account.*`.
- **ADR-0011 §6:** el código va en la ruta sólo para las invitaciones.

También se aceptan las tres propuestas propias:

- `/reset` sin JS;
- el campo de canje acepta el enlace entero;
- un código se revoca solo tras 10 fallos.

Siguiente: la spec troceada en sub-entregas que se aprueban por separado. La primera es la cuenta propia.

### D-332 · M24a: W3 retirada y código del reset en el fragmento (2026-11-06, decidida)

Ambas con la opción recomendada.

1. **Se retira W3**, la página «This invite has expired or was revoked». `/invite/<código>` no consulta la base para que
   no sirva de oráculo. Que el código esté caducado, revocado o usado lo dice la app al pegarlo, con
   `/invitations/preview` y su `reason`.
2. **Código del reset en el fragmento**: `/reset#<código>`. Así no llega al servidor, al túnel de Cloudflare ni a los
   registros, a cambio de un script en línea fijado por hash en la CSP. La invitación sigue llevando el código en la ruta
   (`/invite/<código>`), porque sólo crea una cuenta nueva.

### D-331 · M24a: preguntas P-1..P-4 de ADR-0039 (2026-11-06, decidida)

Todas con la opción recomendada.

1. **P-1:** las sesiones se cierran al canjear el enlace de reset, no al crearlo. Se corrige el texto de la maqueta de
   escritorio.
2. **P-2:** los códigos de invitación y de reset tienen 26 caracteres (128 bits, ADR-0006 §7). Se muestran en grupos con
   guiones y con botón de copiar.
3. **P-3:** la página `/reset/<código>` es gemela de la de `/invite`. No lleva formulario y el canje se hace en la app.
4. **P-4:** `app_user.email` pasa a ser opcional y sigue siendo único cuando existe. El registro no lo pide.

### D-330 · M24a: maquetas de escritorio aprobadas (2026-11-06, decidida)

El owner aprueba `docs/design/m24a-desktop.html` (`b838ba8f`), con las 14 pantallas de escritorio y las 3 variantes de la
página `/invite/<código>`. Desde ahora son la fuente 1:1 de escritorio. Entran también los elementos que el agente tuvo
que inventar, porque el prototipo no los tiene:

- la sección Administration en el sidebar;
- tablas en lugar de listas;
- el panel de detalle a la derecha;
- los grupos Account, Security y Privacy en Settings.

### D-329 · M24a: maquetas móviles aprobadas, URL pública del servidor y página de invitación (2026-11-06, decidida)

1. **Maquetas móviles aprobadas:** `docs/design/m24a-mobile.html` (`5e4d99dd`). Desde ahora son la fuente 1:1 de las pantallas nuevas en móvil.
2. **URL pública del servidor** (lo pide el owner): Melora se va a publicar con un túnel de Cloudflare o abriendo puertos con DDNS.
   - Hace falta una variable, provisionalmente `MELORA_PUBLIC_URL`, con el dominio público.
   - El servidor construye con ella los enlaces de invitación y de reset de contraseña, para que alguien de fuera pueda registrarse.
   - La variable se documenta en la spec y en la guía de despliegue. No va al `.env` del owner, que lo edita él.
   - ~~Si no está configurada, la UI enseña sólo el código y avisa de que falta el dominio.~~ **Enmienda del owner (2026-11-06):**
     de momento se desarrolla y se prueba en local, y la variable queda preparada pero es opcional. Si no está configurada,
     el enlace se construye con la dirección con la que el cliente de quien invita llega al servidor (por ejemplo
     `http://10.0.2.2:8000` en el emulador, o la IP local), y la UI no muestra ningún aviso. Cómo se obtiene esa
     dirección sin fiarse de cabeceras manipulables lo decide la spec.
   - Encaja con la confianza en el proxy inverso de M26 (D-109), pero no la sustituye.
3. **Qué abre el enlace:** con la opción recomendada, el servidor sirve en `/invite/<código>` una página mínima, sin formulario. La página:
   - dice «te han invitado a Melora»;
   - muestra la dirección del servidor y el código para copiar;
   - explica los pasos: instalar la app, añadir el servidor y pegar el código.

   El registro se hace en la app. Es una ruta pública más, así que entra en la lista cerrada de ADR-0011 §6 y en la auditoría.

### D-328 · M24a: preguntas de producto (2026-11-06, decidida)

Las preguntas son las de `docs/discovery/m24a-inventory.md` §4. La investigación que las respalda está en
`docs/discovery/m24a-research.md`. Salvo donde se indica, se eligió la opción recomendada.

1. **Alta de usuarios (Q-4/7/8):** con un enlace o código de un solo uso, que caduca y se puede revocar. El invitado elige
   su usuario y su contraseña. Las invitaciones pendientes van en una sección aparte, no como fila «Invited». No hay alta
   directa por la app (`melora create-user` sigue por consola).
2. **Ficha de usuario (Q-3/22):** una página por usuario con rol, estado (activo o desactivado) y «Reset password». En un
   menú «…» va «Delete user», que avisa de lo que se conserva y pide confirmación. Lo que el rol no permite hacer se ve
   deshabilitado, con el motivo (propuesta propia).
3. **Permisos (Q-9):** un rol (Admin o User) y casillas para los permisos que se pueden retirar, como
   `downloads.request` (D-35).
4. **Traspaso del Owner (Q-19):** desde la ficha de un Admin, con «Make owner». Pide la contraseña, el Owner saliente pasa
   a Admin y queda registrado en el diario de seguridad. El Owner no se puede borrar ni desactivar (propuesta propia).
5. **Contraseña olvidada (Q-10/11):** el admin genera desde la ficha un enlace de un solo uso que caduca y se muestra una
   sola vez. Al canjearlo se cierran las sesiones del usuario. Si el Owner olvida la suya, entra por break-glass desde la
   consola.
6. **Cambiar la propia contraseña (Q-6):** pide la actual, que vale como reautenticación, y cierra el resto de sesiones
   del usuario, salvo la que está en uso.
7. **Borrar la propia cuenta (Q-14):** no. Sólo la borran el Owner o un Admin.
8. **Extras dentro de M24a (Q-12/13/20/21):** el owner los marca todos.
   - Pantalla de auditoría, de sólo lectura, sobre `GET /admin/audit`.
   - Nombre visible y avatar.
   - Cambiar el propio email.
   - La 2FA se muestra como «próximamente». **Esto va contra mi recomendación**, que era ocultar la fila.
9. **Diseño (Q-2):** primero maquetas HTML de las pantallas nuevas, en móvil y escritorio y con el estilo de los dos
   prototipos. Una vez aprobadas por el owner, son la fuente 1:1.
10. **Requisito derivado de la investigación (Q-17):** a quien se desactiva o se le cambia el rol estando conectado, se le
    expulsa o se le aplica el cambio al momento, como hace Jellyfin. Antes de especificar hay que comprobar si existe la
    caché con `NOTIFY` de ADR-0006 §5.

### D-327 · Siguiente: los milestones del plan antes que las mejoras; empieza M24a (2026-11-06, decidida)

El owner pide terminar primero los milestones del plan (`docs/implementation-plan.md` §6) y dejar para el final las mejoras de
`docs/improvements.md`. Pendientes del plan:

- M24a, M24b y M24c;
- el merge de duplicados, todavía sin letra;
- M25 y M26.

Con la opción recomendada:

1. Siguiente milestone: **M24a, administración de usuarios** (usuarios, invitaciones, roles, desactivar y eliminar, operaciones de Owner y diario de reconciliación, D-104).
2. Entran también en M24a las capacidades de cuenta que aparecen en los prototipos y no tenían milestone: cambiar la contraseña con reautenticación (CAP-095/121, UI-Q36/37), borrar el historial y su retención (CAP-098, UI-Q61) y la privacidad.

**Corrección del punto 2 (2026-11-06, el owner, con la opción recomendada).** «Borrar el historial» se metió en M24a sin
comprobar M8. Siguen en pie D-169 (el historial no se borra) y D-171 («Private session» en lugar de «Clear my history»),
que es también lo que hace Spotify. En M24a, la privacidad de la cuenta propia se limita a mostrar lo que ya existe
(Private session, «Use my history») y lo que justifique la investigación (`docs/discovery/m24a-research.md`). Lo que
entra en M24a de la cuenta propia es cambiar la contraseña con reautenticación.

Pendiente de dar sitio en el plan: el merge de duplicados («M24» sin letra; ADR-0020 y ADR-0025) y las capacidades sueltas de escritorio y preferencias (CAP-096/101/103, CAP-086).

### D-326 · M23c APROBADO (2026-11-06, decidida)

El owner aprueba M23c, con la opción recomendada, tras recorrer el emulador.

- Alcance: «Save as playlist», mixes Artist, Genre y Radio (sugerida y a demanda) y «Go to radio» desde pista, álbum y artista.
- Árbol aprobado: `f0de77b1`, con el servidor reconstruido y `melora` en 0054.
- Migraciones 0051-0054: inmutables desde ahora.
- Revisiones, auditorías, baterías y recorrido del emulador: `docs/quality/m23c-review-audit.md`.
- Restos: `docs/improvements.md` §47.
- Playlists de prueba: quedan tres para que las borre el owner.

### D-325 · M23c: tope diario de radios y Genre que pierde el solape (2026-11-06, decidida)

Sale de A-s1 y R-sG3(a) de la revisión y auditoría del servidor (`docs/quality/m23c-review-audit.md`). El owner elige la opción
recomendada en las dos:

1. **Tope diario de radios nuevas** (A-s1): por ejemplo 20 al día por usuario, ajustable. Volver a pedir una radio que ya
   existe no cuenta. Al pasar del tope, el servidor no la crea y el cliente avisa.
2. **Un Genre publicado que pierde el solape frente a otro parecido** (R-sG3a) se conserva hasta su renovación (7 días) y solo
   entonces se decide si sigue. No se borra en mitad de su vigencia.

### D-324 · M23c: «Go to radio» en el menú «…» de artista y álbum (2026-11-05, decidida)

R-c3 de la revisión: C7 lo había puesto como botón visible porque esas cabeceras no tenían menú. El owner elige, con la
recomendada, un menú «…» en la cabecera de artista y álbum, como Spotify, con «Go to radio» dentro. El menú no está en el
HTML; se acepta como ampliación y deja sitio a más acciones.

### D-323 · M23c: diseño aprobado y Q-1..Q-4 (2026-11-05, decidida)

El owner aprueba `docs/specifications/m23c-mixes.md` y ADR-0038, que pasa a Accepted. Todo con la opción recomendada:

1. **Valores iniciales (Q-1):** 3 Artist, 3 Genre y 1 radio sugerida, configurables hasta 6. Primer llenado de unas 3 h.
2. **Radio a demanda (Q-2):** se acepta que no sea instantánea. Arranca con lo que ya hay en catálogo, muestra «Building
   your radio…» y no tiene cupo propio.
3. **Título (Q-3):** siempre «<Artista> Radio», también si se entra desde una pista o un álbum. Empieza por la pista de
   entrada.
4. **Dónde (Q-4):** «Go to radio» sólo en pistas, artistas y álbumes de catálogo. Lo externo, a mejoras.

Acepta además, nombrados al aprobar, tres desvíos:

- **Home:** una fila «Made for you» con Daily, Discovery y Deep Cuts, y después «Artist mixes», «Genre mixes» y
  «Recommended radios».
- **Solape:** hasta 5 pistas compartidas entre familias distintas.
- **Radio de pista o álbum:** usa la radio de su artista.

### D-322 · M23c: milestone elegido y preguntas de producto (2026-11-05, decidida)

Tras M22b el owner elige **M23c**: «Save as playlist» y mixes de Artist, Genre y Radio. Inventario en
`docs/discovery/m23c-inventory.md` e investigación en `m23c-spotify-research.md`. Decide todo con la opción recomendada:

1. **Radio (Q1):** las dos formas, como Spotify. «Go to radio» bajo demanda desde los menús de canción, artista y álbum, y
   tarjetas de radio sugeridas por el sistema en Home. La entrada de menú no está en el HTML; se acepta como ampliación.
2. **Artist mix (Q2):** hasta 6, con tope configurable, de los artistas con más peso reciente. Título «<Artista> Mix»; un artista
   no se repite como semilla.
3. **Genre mix (Q3):** hasta 6, con tope configurable, y sólo etiquetas que sean géneros (fuera décadas, ánimos y etiquetas
   personales). Título «<Género> Mix». Antes de diseñar el filtro se miden las etiquetas reales.
4. **Home (Q4):** una fila por familia (Daily, Artist, Genre, Radio…), y las filas vacías no se muestran. Amplía el
   prototipo, que pinta una sola fila.
5. **Guardar dos veces (Q5):** cada pulsación crea otra copia, y los reintentos de red no duplican. Al guardar, el botón confirma
   en el sitio y un aviso ofrece «Open».
6. **Nombre (Q6):** título del mix y fecha corta («Discovery Mix · Nov 5»), renombrable después.
7. **Procedencia (Q7):** nota discreta «Saved from <mix>», sin atribución de Last.fm.

### D-321 · M22b APROBADO (2026-11-05, decidida)

El owner da el APROBADO de M22b (loved de Last.fm → Liked Songs). El árbol que aprueba es `8a538fc2`. Antes del
paquete pasaron revisión, auditoría y las re-revisiones; la batería de integración final dio 2391/0. Las 61 loved
reales se importaron y E1 se arregló y verificó en el emulador. Las 4 canciones pendientes de elegir versión
(una es Reach Out for the Light, con dos versiones oficiales) quedan para que el owner las elija desde la app.
Detalle en `docs/quality/m22b-review-audit.md`.

### D-320 · M22b S9: lista de loved rota ⇒ «paused» con motivo (2026-11-05, decidida)

Hallazgo R80 de la revisión de S7: si `loved_full` acaba una y otra vez en `malformed` (más de 200 páginas, total que
no cuadra, lectura contradictoria), pueden faltar loved antiguos para siempre, y sin caso especial la tarjeta diría «up to
date». El owner elige la recomendada: **`paused` con motivo propio** (Last.fm devuelve la lista incompleta; se reintenta
solo). Nunca «up to date» si puede faltar algo. Contra dicho: un `malformed` pasajero puede verse un rato como «paused»
hasta la siguiente lectura buena. Nuevo valor de `paused_reason` en el contrato de §4.1 (aditivo: C1 aún no existe).

### D-319 · M22b S7: elegir un pick de loved lo pone en Liked al instante (2026-11-04, decidida)

Diseño de S7 (`m22b-s7-runner.md` §7): con el runner, una canción elegida en «Needs your pick» entraba en Liked en la
siguiente vuelta (30 s, hasta ~2 min con una importación en curso). El owner elige la recomendada: **al instante**,
como en Spotify. La acción de elegir aplica el like en la misma petición, con el escritor del store (sin `track.love` a
Last.fm), y el runner queda como red de seguridad. Pieza S7-c. Decisión del orquestador, sin preguntar: un Alta resuelta
por el runner recibe el like en la misma vuelta.

### D-318 · M22b S5: Liked Songs en vivo durante la importación de loved (2026-11-04, decidida)

DM-5 decía «el aviso de tiempo real que ya emite la ruta de likes (a verificar en S5)». Verificado: **no existe**. Ni
la ruta (`routes/library.py:480-502`) ni un disparador avisan de cambios en `track_like`; el canal de M19 sólo lleva
importaciones y reproducción. El cliente relee Liked entera al abrir la pantalla (D-195, `liked_songs_view.dart:72`) y
al resincronizar el canal. El owner elige la recomendada: **aprovechar el evento `lastfm.loved_sync.changed` de DM-11**.
Si Liked está abierta y llega ese evento, el cliente la relee, agrupando avisos seguidos. Spotify actualiza Liked en
vivo; esto lo consigue para las importadas sin canal nuevo. El escritor del like (S5) no emite nada propio; un canal de
biblioteca para cualquier like (también entre dispositivos) queda como mejora aparte.

### D-317 · M22b S4f: duración que no llega (2026-11-04, decidida)

Diseño de S4f (`m22b-s4-resolution.md` §9.6, S4f-Q1): si la duración de Last.fm no llega nunca (respuesta rota
persistente, Last.fm caído), el loved esperaría para siempre sin salir en «Needs your pick». El owner elige la
recomendada: **límite de 24 h**. Pasado ese tiempo esperando duración, el ítem se trata como sin duración: se busca en
YouTube Music y acaba en «Needs your pick» (como D-316 Q1-bis). Se le dijo el contra: un día entero de Last.fm caído
puede traer varias elecciones que con duración habrían entrado solas. Las 24 h cuentan desde que el ítem empieza a
esperar duración, no desde que se sembró (columna nueva en 0049; decisión del orquestador).

### D-316 · M22b S4: duración, tope diario y picks descartados (2026-11-04, decidida)

Hallazgo del diseño de S4 (`docs/specifications/m22b-s4-resolution.md` §0): sin duración, el comparador nunca da Alta
(`scoring.py:202-203,268-272`), así que todo loved que llegue a YouTube Music acabaría en «Needs your pick». El owner
responde §8 con las cuatro opciones recomendadas:

1. **Q1, duración:** como los mixes (D-310). El `worker` pide la duración a Last.fm (`track.getInfo`, caché compartida
   `lastfm_track_duration`) y el ítem espera a tenerla antes de reservar. Se le dijo el coste: pieza nueva en el `worker`
   (hoy sólo pide duraciones con demanda de mixes, `signal_turn_store.py:43-46`), un permiso más y enmienda de ADR-0037 §3.
2. **Q1-bis:** si Last.fm no tiene la duración, el ítem va igual a YouTube Music y acaba en «Needs your pick»; no se
   descarta como en los mixes, porque es una canción que el usuario marcó.
3. **Q2, tope diario:** la materialización de loved no cuenta contra los 100 resultados de búsqueda diarios del usuario;
   va como actor de sistema, como los mixes. Cambio mínimo a M20: parámetro keyword-only en `resolve_queued` con el
   comportamiento actual por defecto, y acciones de auditoría propias.
4. **Q3:** un pick de loved descartado cuenta como «couldn't be added» (`no_match`). Lo hace S6.

### D-315 · M22b: diseño aprobado (2026-11-04, decidida)

El owner aprueba `docs/specifications/m22b-loved-sync.md` y ADR-0037, que pasa a Accepted. Se le dijo antes de aprobar: mientras haya loved
por identificar, los mixes buscan como mucho 90/h en vez de 120/h (sin loved pendientes, igual que M23b); los loved incrementales pasan
delante de los mixes (orden de ADR-0014:165). Acepta como decisiones del orquestador: «Sync now» una vez cada 5 min, «Syncing…» que caduca
a los 10 min y los textos de la tarjeta (revisables en el paquete). **Q1:** un re-love en Last.fm posterior a quitar el like en Melora sí
reimporta; si S0-5 mide que la fecha no cambia, nunca. S0-1 parcial medido hoy: de 61 loved, 13 ya resueltos en la memoria de M23b, 4 con
otro resultado, 0 con audio; `lastfm_love_sent` vacío y 6 filas en `track_like` en toda la instancia.

### D-314 · M22b: preguntas de producto (2026-11-04, decidida)

El owner elige M22b (loved de Last.fm → Liked Songs de Melora) como siguiente milestone y responde a `docs/specifications/m22b-discovery.md`
P1-P8, las ocho con la opción recomendada:

1. **Loved que el servidor no tiene:** se identifica y entra en Liked Songs sin audio; si la coincidencia es dudosa, «Needs your pick». Confirma D-44.
2. **Unlove en Last.fm:** sí quita el like en Melora, pero sólo los likes que vinieron de Last.fm y sólo tras dos pasadas completas seguidas
   sin la canción o confirmación con `track.getInfo`. Acepta hasta ~14 días de retraso. Va en una segunda entrega.
3. **Conflicto:** manda Melora. Un like quitado en Melora no se reimporta aunque siga loved, y se intenta el `unlove` en Last.fm.
4. **Importación inicial:** todos los loved actuales, en segundo plano con progreso.
5. **Fecha del like importado:** la del love en Last.fm.
6. **Frecuencia:** los ritmos actuales de M23a (página 1 cada 6 h, completa cada 7 días) y un «Sync now» con límite en la tarjeta.
7. **Qué se ve:** estado en la tarjeta de Last.fm; Liked Songs sin marca de origen.
8. **Cupo de YouTube Music:** el tope común de 120/h con un suelo del 25 % para loved.

### D-313 · §42 aceptado sin prueba propia (2026-11-04, decidida)

El owner acepta el arreglo de `docs/improvements.md` §42 (`07f042bc`, `0e916beb`) sobre la prueba del orquestador en el emulador, sin
probarlo él en Windows: «si tú ya lo probaste en el emulador me fío». Revisado y auditado antes.

### D-312 · M23 APROBADO (2026-11-04, decidida)

El owner da su **APROBADO** a M23 (M23b sobre M23a) tras escuchar los mixes (A6: «me gustan los mixes que me generaste»). El resto del
paquete `docs/quality/m23b-test-package.md` lo probó el orquestador en el emulador y en Windows contra su servidor, a petición suya, con
siete defectos encontrados y arreglados, revisados y auditados. Sigue el fallo de `docs/improvements.md` §42.

### D-311 · M23b: un Daily de grupo pequeño puede no tener mayoría conocida (2026-11-04, decidida)

Su Daily 2 sale de un grupo de 3 artistas semilla; con el tope de 3 por artista caben como mucho 9 de 25 conocidas, y salieron 5. El owner
lo oye, le gusta y decide **dejarlo así**: «Daily: mayoría conocidas» vale para los grupos que lo permiten, y un grupo pequeño se completa con
adyacentes. Sin cambio de código.

### D-310 · M23b: la duración de un candidato sale de `track.getInfo` (2026-11-02, decidida)

Con la segunda medición de M3 (`mediciones-m23b.md`), el owner elige la opción A: pedir la duración a Last.fm con `track.getInfo`,
guardarla para no repetir la llamada y pasarla al comparador **sin cambiarlo**. Medido: entra el 64 % de sus canciones conocidas y el 80 % de
las adyacentes no escuchadas (71 % y 87 % cuando Last.fm da duración). Se descartan aceptar sin duración (70-74 %, rebaja la comprobación
sobre el catálogo compartido) y combinar las dos (sin medir). Desbloquea S9 cuando la spec y ADR-0036 recojan de dónde sale la duración.

### D-309 · M23b: resultados de S0; duración sin decidir y dos Daily (2026-11-01, decidida)

Mediciones en `docs/research/lastfm-official/mediciones-m23b.md`. El `H` = 0 % de S0 no es medida: sin duración el comparador nunca da banda
Alta, y `artist.getTopTracks` no la trae, así que S9 tal como está escrito no publicaría ninguna pista nueva.

1. **Duración:** se decide con dato. El owner vuelve a ejecutar M3, con el guion corregido, para comparar `track.getInfo` frente a aceptar
   sin duración con título y artista exactos y audio oficial. S9 sigue bloqueado hasta entonces.
2. **`daily_group_min_seeds` pasa de 3 a 2:** en su cuenta da dos Daily, de 19 y 2 semillas, en vez de uno de 21. Acepta que el segundo se
   apoye en 2 artistas. Ningún ajuste de umbrales da más de 2 hoy, porque tres artistas concentran el 77 % del peso.
3. **`track.getSimilar` sigue fuera** (D-307.2): 66 %, por debajo del 70 % de §15.1. Sin un cumplimiento del criterio 1, repetirlo a 7 días no cambia la decisión, así que no se repite.

### D-308 · M23b: diseño aprobado (2026-11-02, decidida)

El owner aprueba `docs/specifications/m23b-generation.md` y ADR-0036, que pasa a Accepted. Acepta expresamente que, sin recencia, un artista
muy oído hace años pese más que uno de este mes, y que el relleno por etiquetas sea la única excepción a D-49, sólo hasta 12 pistas en
Daily y Discovery. Siguiente: el guion S0 de §15, que ejecuta él. S9 no empieza sin ese dato.

### D-307 · M23b: Last.fm decide, sin motor propio (2026-11-02, decidida)

El owner objeta al diseño de M23b: usa Last.fm porque no quiere un motor de recomendaciones propio, y lo que busca es conocer artistas y
canciones nuevos del estilo de lo que escucha. Investigación en `docs/research/m23-lastfm-recommendation-projects.md`. Decide:

1. **Se simplifica la puntuación** a similitud de Last.fm × peso de escucha, con un suelo de similitud. Sale la puntuación de 6 componentes.
   Daily, Discovery y Deep Cuts se mantienen.
2. **`track.getSimilar` se mide** sobre sus canciones reales en el guion de S0, y se añade sólo si devuelve datos, con caída a artista.
3. **`tag.getTopTracks`** entra como relleno en cuentas pequeñas.
4. **No se usan las estaciones de `www.last.fm/player/station`:** las condiciones de Last.fm las excluyen.

### D-306 · M23b: preguntas de producto (2026-11-02, decidida)

El owner responde a `docs/specifications/m23b-generation.md` §16, las cuatro con la opción recomendada:

1. **Quick picks:** primero las canciones que suenan y, si faltan, con Download hasta 4 en móvil o 5 en escritorio.
2. **«Because you played X»:** álbumes de X y de sus similares, sólo del catálogo y sin gastar búsquedas. Con menos de 3, no sale.
3. **Atribución:** «Powered by Last.fm» con enlace general en la cabecera de «Made for you» y en la página de mix. **Acepta
   expresamente que se queda corto de la letra de D-65,** que habla de las URL de la API.
4. **Discovery:** se renueva a los 7 días de la anterior, no un día fijo. Se aparta de Spotify, que lo hace cada lunes.

### D-305 · M23a APROBADO (2026-11-01, decidida)

El owner da su **APROBADO** a M23a tras la prueba de los 8 pasos sobre su servidor real, ejecutada por el orquestador en el emulador a
petición suya (`docs/quality/m23a-test-package.md`). La autorización de Last.fm la dio el owner. La app de Windows no se probó contra
este servidor. Sigue M23b, con S16 y las decisiones de `docs/improvements.md` §43.

### D-304 · M23a: diseño aprobado (2026-10-31, decidida)

El owner aprueba `docs/specifications/m23a-signals.md` y ADR-0035, que pasa a Accepted, con los añadidos del arquitecto: `state = ready` no se publica
hasta que existan mixes, un vacío sobre datos previos sólo reemplaza a la segunda vez, `max` en vez de suma, y al menos una señal de Last.fm como
prerrequisito. Acepta también que los scrobbles bajen de 1 a 0,8 req/s por el reparto 20/80. Decide, con la opción recomendada:

1. **Comprobación (P1):** orden de servidor e informe, sin pantallas nuevas. El orquestador ejecuta la orden y el owner compara con su perfil.
2. **`Use my history` (P2):** apagado sólo deja de contar `listen`. Likes y artistas seguidos siguen contando.
3. **Recorte:** S16 y S16i, contabilidad D-64 y `purge-data`, pasan a M23b, y deben estar antes de cerrar M23.

Sigue abierto: si la prueba de perfil privado del 2026-10-31 se hizo con la opción activa; su salida fue idéntica a la del perfil normal.
