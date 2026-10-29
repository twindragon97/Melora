# Vincular Last.fm (M21) — reverificación y comparativa

> **Fecha de consulta de todas las fuentes: 2026-10-29.** Autor: `integration-researcher`.
> Sólo lectura de páginas públicas. **Ninguna credencial**, ninguna llamada autenticada, no se inició sesión
> en Last.fm (por eso el formulario de registro de apps no se vio directamente, ver §1.4).
> Base: `docs/specifications/integrations/lastfm.md` (verificada 2026-09-12) y `docs/decisions/0012-lastfm-integration.md`.
> Este documento **no** la sustituye: la actualiza en tres puntos (§1.2) y añade la comparativa de apps (§4).

Marcas: **oficial** = `last.fm/api/*` · **tercero** = docs de otro proyecto, foros, blogs · **no verificado** = no encontrado o no comprobable sin credenciales.

---

## 1. ¿Sigue siendo válido hoy?

### 1.1 Lo que no ha cambiado (comparación de contenido)

| Afirmación | Marca | Fuente |
|---|---|---|
| No es OAuth 2.0: API key + shared secret, token de un solo uso, session key (`sk`), firma `api_sig` = MD5 de parámetros ordenados (sin `format` ni `callback`) + secreto, UTF-8 | oficial | https://www.last.fm/api/authspec (§8; «Version 1.0», autor Anil Bawa-Cavia) |
| Tres caminos: web, desktop, dispositivos independientes (móvil) | oficial | https://www.last.fm/api/authentication |
| Token: 60 min, específico de la cuenta de API, de un solo uso, se consume en `auth.getSession` | oficial | https://www.last.fm/api/webauth, https://www.last.fm/api/desktopauth, https://www.last.fm/api/authspec §6 |
| *"Session keys have an infinite lifetime by default. You are recommended to store the key securely."* | oficial | https://www.last.fm/api/webauth |
| *"Users are able to revoke privileges for your application on their Last.fm settings screen, rendering session keys invalid."* | oficial | https://www.last.fm/api/webauth, /api/mobileauth |
| No hay método de API para revocar una `sk` desde la app, ni `state`, ni refresh | oficial (por ausencia) | /api/authspec, /api/webauth |
| Desktop: tras autorizar, el usuario cierra el navegador y vuelve a la app; si no tiene sesión, primero inicia sesión y luego ve nombre, descripción y logo de la app | oficial | https://www.last.fm/api/desktopauth |
| Raíz documentada `http://ws.audioscrobbler.com/2.0/`; *"Be reasonable"*; suspensión por *"continuously making several calls per second"*; User-Agent identificable; uso comercial → `partners@last.fm` | oficial | https://www.last.fm/api/intro |
| ToS: 3.1 sólo no comercial; 4.3.4 cap de 100 MB; 4.2.2/2.7 atribución; 4.3.3 no sublicenciar los datos; 9.3 borrar datos al terminar | oficial | https://www.last.fm/api/tos |

**Conclusión:** no se detecta ningún cambio de fondo desde 2026-09-12. **Salvedad:** Last.fm no publica changelog de la API y el ToS no tiene fecha de última modificación (sólo «© 2026» en el pie), así que **la ausencia de cambios se afirma por comparación de contenido, no se puede demostrar**.
Sin novedades encontradas sobre registro de apps, límites numéricos o caducidad de sesiones (**no verificado** por ausencia).

### 1.2 Lo que hoy es más preciso que la spec de septiembre (corregir spec §2.2.1, §11.1.A y ADR-0012 l.132)

1. **`cb` distinto del registrado: ahora oficial.** *"You can optionally specify a callback URL that is different to your API Account callback url."* — https://www.last.fm/api/webauth. La spec y ADR-0012 lo marcaban **[NO VERIFICADO]**.
2. **Query string en el callback: ahora oficial.** *"If the callback url already contains a query string then token variable will be appended"* con forma `<callback_url>&token=xxxxxxx` — https://www.last.fm/api/webauth. (El diseño de ADR-0012 no depende de ello, pero deja de ser una incógnita.)
   **Sigue no verificado, y es más estrecho:** si Last.fm valida el `cb` contra el dominio/esquema registrado, y si rechaza `http://` hacia IP de LAN o esquemas propios (`melora://`).
3. **HTTPS sí aparece en documentación oficial.** `auth.getMobileSession`: *"This call must be a POST made over HTTPS."* — https://www.last.fm/api/mobileauth y https://www.last.fm/api/authspec §5. La spec §11.1.A afirma que «ninguna página oficial menciona HTTPS»: **es incorrecto**. Es evidencia oficial de que `ws.audioscrobbler.com` sirve TLS; no promete HTTPS para el resto de métodos, así que el veredicto de R1 («observado, no contractual» para los demás) se mantiene, pero más fuerte.

### 1.3 Ejemplos de la doc siguen en `http://`
Las URL de autorización (`http://www.last.fm/api/auth/?api_key=…`) siguen en `http://` en /api/webauth y /api/desktopauth (**oficial**). La regla de ADR-0012 (construirlas con `https://`) no cambia.

### 1.4 Registro de la app (`/api/account/create`)
- La página **exige iniciar sesión** (redirige a un login con usuario/contraseña) — observado 2026-10-29, https://www.last.fm/api/account/create. No se inició sesión, así que **el formulario no se vio**.
- Pasos generales: solicitar API key, configurar la cuenta (nombre, descripción, logo opcional), que da API key + secret — **oficial**, https://www.last.fm/api/authentication. /api/webauth pide además configurar una callback URL — **oficial**.
- *"Only the Application Name field is mandatory"* — **tercero**, Navidrome: https://navidrome.org/docs/usage/integration/external-services/. ownCloud Music dice que el formulario pide «contact email» y «application name» — **tercero**, https://github.com/owncloud/music/wiki/Setting-up-Last.fm-connection. *"The callback URL in the API account form is not used"* (multi-scrobbler usa `cb`) — **tercero**, https://foxxmd.github.io/multi-scrobbler/configuration/clients/lastfm.

---

## 2. Qué flujo encaja con Melora

| Flujo | Encaje | Ventajas | Riesgos |
|---|---|---|---|
| **Web auth** (`/api/auth/?api_key=X&cb=…` → callback con `token`) | Sólo si el navegador del usuario puede llegar a la URL de callback | Vuelta automática; sin pasos manuales | **Sin `state`** (oficial, por ausencia): un callback web puro no sabe qué usuario de Melora inició el flujo. Depende de que el navegador alcance el servidor |
| **Desktop auth** (`auth.getToken` en el servidor → navegador con `api_key`+`token` [+`cb`] → `auth.getSession`) | **El que eligió ADR-0012** (híbrido desktop + `cb` + fallback sin callback) | El servidor genera el token y guarda `token → user_id`: resuelve la falta de `state`. Funciona aunque el callback no llegue nunca | Sin callback, hace falta sondeo o botón «ya he autorizado» (ver §4: los usuarios de foo_scrobble se atascan ahí) |
| **Mobile auth** (`auth.getMobileSession` con usuario y contraseña) | **No** | Ninguna real para Melora | La contraseña de Last.fm pasaría por MeloraServer. Last.fm lo limita: *"This how-to is for standalone mobile devices only"* (**oficial**, /api/mobileauth). Y avala lo contrario: una app móvil puede usar el camino desktop si hay navegador (**oficial**, paráfrasis de /api/authentication: *"you may want to choose a different authentication path from the obvious"*). Jellyfin, que pide usuario/contraseña, acumula «Authentication Failed» (§4) |

**Servidor en casa sin dominio público.** El redirect al `cb` lo hace **el navegador del usuario**, no Last.fm desde internet: basta con que el dispositivo que abre el navegador alcance la URL (misma LAN o VPN). Evidencia: multi-scrobbler usa por defecto `http://localhost:9078/lastfm/callback` y recomienda la IP de LAN, p. ej. `http://192.168.0.100:9078` → `/lastfm/callback` — **tercero**, https://foxxmd.github.io/multi-scrobbler/configuration/clients/lastfm. Que Last.fm lo acepte siempre (validación de `cb`) — **no verificado** (§1.2). Fuera de casa (móvil con datos) el callback no llega, y ahí entra el fallback sin callback de ADR-0012. **Implicación:** el `cb` por petición (oficial) hace innecesario que el admin registre la URL exacta de su instancia en la cuenta de API; ADR-0012 l.132 («debe ser registrable por el admin») puede relajarse.

---

## 3. Una API key por instancia o por usuario

- **ToS: no dice nada** sobre confidencialidad del secreto, distribuir la clave en clientes open-source, ni número de claves — hallazgo por ausencia, **oficial**, https://www.last.fm/api/tos. Sí: 2.6 *"Last.fm will provide You with an API key…"* y 4.3.3 no sublicenciar los **datos**.
- **Patrón unánime en self-hosted/open-source: la clave la pone quien opera o compila, una por instancia, y cada usuario vincula su cuenta con su propia `sk`:**
  - Navidrome: `LastFM.ApiKey` / `LastFM.Secret` (o `ND_LASTFM_APIKEY` / `ND_LASTFM_SECRET`); *"Requires API keys"* — **tercero**, https://navidrome.org/docs/usage/integration/external-services/. Que Navidrome retirara una clave compartida por defecto aparece en un resumen de búsqueda, pero **no verificado** (no se encontró el cuándo ni el porqué).
  - ownCloud Music: el operador pone la clave en `config/config.php`; cada usuario conecta su cuenta desde Ajustes — **tercero**, https://github.com/owncloud/music/wiki/Setting-up-Last.fm-connection.
  - multi-scrobbler: `LASTFM_API_KEY` / `LASTFM_SECRET` del operador — **tercero**, enlace arriba.
  - Pano Scrobbler (GPL-3.0): para compilar hay que rellenar `lastfm.key=` / `lastfm.secret=` en `local.properties`; no se publican — **tercero**, https://github.com/kawaiiDango/pano-scrobbler/blob/main/instructions.md.
- **Para Melora:** una cuenta de API por instancia, registrada por el owner del servidor y configurada en el servidor (ya es lo de ADR-0012 / D-29: cifrada, nunca al cliente). **No** se reparte una clave en el repositorio ni en el cliente Flutter: el cliente nunca firma, sólo abre la URL que le da el servidor. El rate limit es por IP (error 29, **oficial** /api/errorcodes), así que una clave por usuario tampoco daría más cupo.

---

## 4. Cómo lo hacen otras apps

### 4.1 Estructura (consistente entre fuentes)
Ajustes → botón o interruptor de Last.fm → **navegador del sistema** en last.fm → (login si hace falta) → pantalla de permiso con nombre/descripción/logo de la app → «permitir» → volver a la app. Dos variantes de vuelta:
- **Automática por callback**: Navidrome (abre pestaña nueva y completa solo) — **tercero**, https://navidrome.org/docs/usage/features/scrobbling/.
- **Manual en la app**: foo_scrobble (foobar2000) — botón de autorizar en *Tools > Last.fm Scrobbling* y después un segundo paso en la app (*"Complete authorization"* / *"confirm authentication"* según versión). Usuarios que se saltan el segundo paso ven «autorizado» en el navegador y no scrobblean — **tercero**, https://github.com/gix/foo_scrobble, https://hydrogenaud.io/index.php/topic,114979.50.html. **Aviso de UX para el fallback de Melora:** completar sin pedir nada al usuario (sondeo) o dejar muy claro el segundo paso.

Contraejemplos:
- **Jellyfin** (plugin no oficial): pide usuario y contraseña de Last.fm; su README documenta «Authentication Failed» al iniciar sesión — **tercero**, https://github.com/jesseward/jellyfin-plugin-lastfm.
- **Plex**: vinculación a nivel de **cuenta de plex.tv** ("Other services"), no de servidor; desconectar y reconectar es el remedio habitual — **tercero**, https://forums.plex.tv/t/last-fm-scrobbling/156361, https://github.com/jesseward/plex-lastfm-scrobbler. Estado actual en 2026 **no verificado**.
- **Spotify**: la opción de Last.fm dentro de Spotify **desapareció**; la conexión se hace desde Last.fm → *Settings → Applications → Connect* junto a «Spotify Scrobbling», y la desconexión desde la misma página — **tercero** (foros), https://community.spotify.com/t5/Your-Library/last-fm-scrobbling-no-longer-possible/td-p/4996229, https://community.spotify.com/t5/Desktop-Windows/LAST-FM-disappeared-from-Settings/td-p/4502002. La FAQ de Spotify (https://community.spotify.com/t5/FAQs/How-can-I-connect-Spotify-to-Last-fm/ta-p/4795301) no se pudo leer: **no verificado** por fuente de Spotify. No es un modelo aplicable a Melora (es Last.fm quien se conecta a Spotify, no al revés).
- **Last.fm**: su página *Settings → Applications* lista las apps conectadas y permite revocarlas — existencia oficial (/api/webauth, cita de §1.1); ruta y etiquetas **tercero** (foros de Spotify, arriba).

### 4.2 Etiquetas (pueden variar entre versiones; propuesta revisable, no decisión)
*"Scrobble to Last.fm"* (interruptor, Navidrome), *"Yes, allow access"* (botón de la página de Last.fm, citado por Navidrome), *"Connect"* / *"Disconnect"* (Last.fm Applications), *"Complete authorization"* (foo_scrobble). Todas **tercero**.

### 4.3 Huecos — no encontrado, propuesta propia
- **Qué se muestra vinculado** (nombre de usuario, avatar, enlace al perfil): **no encontrado** en ninguna fuente. Propuesta propia: nombre de usuario (`name` de `auth.getSession`) + «Desvincular»; el avatar exigiría `user.getInfo` y guardar/cachear imagen (ojo D-64: no persistir imágenes).
- **Desvincular**: en todas las apps vistas es local; la revocación real sólo la hace el usuario en Last.fm (oficial, sin método de API). Propuesta: al desvincular, borrar `sk` y datos derivados (ToS 9.3, ADR-0012) y enlazar a los ajustes de aplicaciones de Last.fm sin afirmar «acceso revocado» (R13).
- **Sesión revocada**: **no encontrado** cómo lo muestran otras apps (Plex/Jellyfin: síntoma «deja de scrobblear», remedio «reconectar»). Mecanismo verificado: error 9 *"Invalid session key - Please re-authenticate"* (**oficial**, /api/errorcodes, ya en spec §8). Propuesta propia: estado «Vinculación caducada — Volver a vincular» persistente en Ajustes (regla `ui-feedback.md`: el error deja marca).
