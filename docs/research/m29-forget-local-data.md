# M29 Q1: qué hacen otras apps con los datos locales al cerrar sesión o cambiar de servidor

> **Fecha de consulta de todas las fuentes: 2026-10-30.** Autor: `integration-researcher`.
> Sólo lectura de páginas públicas. Ninguna credencial, ninguna cuenta, nada instalado ni ejecutado.
> Responde a Q1 de `docs/specifications/m29-session-hardening.md` §8, que se escribió sin consultar la web.

**Cómo se leyó el código.** Los ficheros se leyeron en la rama principal de cada repositorio, sin fijar commit, a través de
una herramienta que resume la página. Los extractos entrecomillados vienen de ella: valen como evidencia, pero conviene abrir
el enlace antes de citarlos como literales.

**Marcas.** Tipo de fuente: **código**, **oficial** o **foro** (incluye los *issues*). **[leído]**: está en la fuente.
**[deducido]**: conclusión mía a partir de lo leído.

## 1. Tabla

| App | Escuchas sin enviar | Preferencias y datos locales | Fuente | Tipo |
|---|---|---|---|---|
| **Substreamer** (la más parecida a Melora: servidor propio, *scrobbles* en cola, preferencias de vista) | **Se borran.** [leído] El cierre de sesión llama a `clearPendingScrobbles`, y una prueba se titula «truncates the pending_scrobble_events table». La tabla no guarda servidor ni usuario | **Se borran.** [leído] `resetAllStores` reinicia `layoutPreferencesStore` (14 campos de disposición y orden) y todos los almacenes persistentes. Comentario: «logging out is how you switch user or server». Mensaje: «Logging out and clearing data…». No encontré aviso sobre lo pendiente | [logoutService](https://github.com/ghenry22/substreamer/blob/master/src/services/logoutService.ts), [resetAllStores](https://github.com/ghenry22/substreamer/blob/master/src/store/resetAllStores.ts), [prueba](https://github.com/ghenry22/substreamer/blob/master/src/store/__tests__/resetAllStores.test.ts), [cola](https://github.com/ghenry22/substreamer/blob/master/src/store/pendingScrobbleStore.ts), [vistas](https://github.com/ghenry22/substreamer/blob/master/src/store/layoutPreferencesStore.ts) | código |
| **Last.fm Android** (oficial, antigua) | **Se borran.** [leído] `logout()` llama a `clearDatabase()`, que ejecuta `ScrobblerQueueDao.getInstance().clearTable()` | **En parte.** [leído] Quita 18 claves (cuenta, radio, *scrobbler*, sincronización) y las emisoras recientes | [LastFMApplication](https://github.com/lastfm/lastfm-android/blob/master/app/src/fm/last/android/LastFMApplication.java), [LastFmDbHelper](https://github.com/lastfm/lastfm-android/blob/master/app/src/fm/last/android/db/LastFmDbHelper.java) | código |
| **Simple Last.fm Scrobbler** | **Se borran, con aviso.** [leído] Diálogo citado en el *issue*: «This will also remove any unsubmitted scrobbles». El informante añade que también borró lo ya enviado | No comprobado | [issue 594](https://www.github.com/simple-last-fm-scrobbler/sls/issues/594) | foro |
| **Pano Scrobbler** | **Se borran para esa cuenta.** [leído] El proceso de envío empieza por `deleteForLoggedOutServices()`: quita la cuenta cerrada de cada fila y borra las filas sin cuenta. El enlace es por **tipo** de cuenta. [deducido] El borrado ocurre en la siguiente pasada, no al cerrar sesión; volver antes podría salvarlas | **Se conservan casi todas.** [leído] `deleteAllByType` quita la cuenta, los datos del panel de ese tipo y, si es Last.fm, las *cookies*. `MainPrefs` es global, no por cuenta | [PendingScrobblesWorker](https://github.com/kawaiiDango/pano-scrobbler/blob/main/composeApp/src/commonMain/kotlin/com/arn/scrobble/work/PendingScrobblesWorker.kt), [DAO](https://github.com/kawaiiDango/pano-scrobbler/blob/main/composeApp/src/commonMain/kotlin/com/arn/scrobble/db/PendingScrobblesDao.kt), [Scrobblable](https://github.com/kawaiiDango/pano-scrobbler/blob/main/composeApp/src/commonMain/kotlin/com/arn/scrobble/api/Scrobblable.kt), [MainPrefs](https://github.com/kawaiiDango/pano-scrobbler/blob/main/composeApp/src/commonMain/kotlin/com/arn/scrobble/pref/MainPrefs.kt) | código |
| **Web Scrobbler** | **Se conservan.** [leído] `signOut()` sólo quita `sessionID`, `sessionName` y `arrayProperties`, y no nombra la caché. Las entradas son `{id, song, status}`, sin cuenta. [deducido] Es un registro único de la extensión, no una cola por cuenta | **Se conservan.** [leído] Quedan incluso `token` y `properties` del *scrobbler* | [base-scrobbler](https://github.com/web-scrobbler/web-scrobbler/blob/master/src/core/scrobbler/base-scrobbler.ts), [wrapper](https://github.com/web-scrobbler/web-scrobbler/blob/master/src/core/storage/wrapper.ts), [accounts.tsx](https://github.com/web-scrobbler/web-scrobbler/blob/master/src/ui/options/components/accounts.tsx) | código |
| **Finamp** | **Se conservan, pero no es comparable.** [leído] `OfflineListens` lleva `user_id` y el cierre de sesión no lo toca. [deducido] Es un registro exportable, no una cola: en los ficheros leídos nada lo envía ni lo borra, y existe un botón de compartir | **Se conservan.** [leído] El cierre de sesión borra sólo el usuario. Las descargas se borran únicamente al entrar en **otro** servidor, no al cerrar sesión | [finamp_user_helper](https://github.com/jmshrv/finamp/blob/main/lib/services/finamp_user_helper.dart), [offline_listen_helper](https://github.com/jmshrv/finamp/blob/main/lib/services/offline_listen_helper.dart), [jellyfin_api_helper](https://github.com/finamp-app/finamp/blob/redesign/lib/services/jellyfin_api_helper.dart), [notas 0.9.19](https://newreleases.io/project/github/jmshrv/finamp/release/0.9.19-beta) | código y notas de versión |
| **Tempo** | No comprobado | **Se reinician en parte.** [leído] `resetUserSession` anula servidor, *token* y usuario, y devuelve a su valor por defecto la velocidad, saltar silencios, ahorro de datos y otras | [MainActivity](https://github.com/CappielloAntonio/tempo/blob/main/app/src/main/java/com/cappielloantonio/tempo/ui/activity/MainActivity.java) | código |
| **Feishin** | No aplica o no comprobado: no busqué cola local | **Se conservan al cerrar sesión.** [leído] `logout` sólo vacía las credenciales y deja la entrada del servidor. `deleteServer` borra la entrada con los ajustes que lleva dentro. Ninguna toca otros almacenes en este fichero | [auth.store.ts](https://github.com/jeffvli/feishin/blob/development/src/renderer/store/auth.store.ts) | código |
| **Spotify** | **Sin fuente.** La ayuda oficial no dice qué pasa con lo escuchado sin conexión al cerrar sesión | **Sin fuente oficial.** [leído] «Listen offline» enumera por qué se pierden las descargas, y cerrar sesión no está entre las causas. En foros hay relatos contradictorios y antiguos, que no tomo como comportamiento | [Listen offline](https://support.spotify.com/ly-en/article/listen-offline/) | oficial, y por omisión |

## 2. Lo que se repite, sólo como hecho observado

1. **Cola: cerrar sesión la borra en 4 de los 6 casos con cola o registro leídos (uno de los 4, por foro).** Substreamer, Last.fm
   Android, Simple Last.fm Scrobbler y Pano la borran. Web Scrobbler y Finamp la conservan, pero ninguno de los dos tiene una cola por
   cuenta que se reintente después.
2. **Ninguna de las apps leídas guarda la cola por usuario para entregarla si ese usuario vuelve.** Eso es lo que hace Melora.
3. **Preferencias: no hay patrón.** Substreamer las borra todas, Last.fm Android y Tempo parte, y Pano, Finamp, Web Scrobbler y Feishin
   conservan la mayoría. Sólo Substreamer permite afirmar que se borran justo las de orden y disposición, y en ninguna app leída vi
   preferencias de vista guardadas por usuario, que es el caso de Melora.
4. **Ninguna app hace B** (borrar vistas y conservar escuchas). Pano hace lo contrario.
5. **Aviso antes de perder datos:** sólo lo encontré en Simple Last.fm Scrobbler.
6. **Cerrar sesión y cambiar de servidor rara vez se distinguen.** Substreamer los trata como lo mismo. La excepción es Finamp, que
   aplaza el borrado de descargas hasta que de verdad se entra en otro servidor.

**[deducido] Por qué borran.** En Substreamer, Web Scrobbler y DSub (lectura parcial) la cola no lleva cuenta, y en Pano sólo el tipo.
Si no se borrara al cambiar de cuenta, se enviaría a la siguiente. Esa razón no se aplica a Melora, con su cola por usuario y cifrada.
Ningún proyecto escribe este motivo; es mi lectura, y ninguno explica tampoco si preferiría conservarla de poder hacerlo.

## 3. Qué significa para las opciones de Melora

| Opción | Frente a lo observado | Observación |
|---|---|---|
| **A. Conservar ambas** | **Se aparta del patrón** en la cola. En vistas no hay patrón | Sin precedente de entrega al volver. El borrado queda como posibilidad futura, no se pierde nada |
| **B. Borrar vistas, conservar escuchas** | Sin precedente | Pierde lo que menos importa sin ganar privacidad apreciable, y su coste es nuevo: una pieza y un `delete` por almacén |
| **C. Borrar ambas** | **Es la que sigue el patrón**, con Substreamer como modelo más cercano | Irreversible. Lo observado para hacerlo aceptable es el aviso de Simple Last.fm Scrobbler: «se perderán N escuchas sin enviar» |

La tabla de Q1 decía que no había referencia aplicable. **Eso ya no vale: A y C no son decisiones equivalentes frente a lo que hacen
otros.** Lo que sigue tampoco se apoya en el patrón, sino en el riesgo propio de Melora:

- Melora puede atribuir cada escucha a su usuario, así que falta el motivo probable del borrado ajeno.
- Otra cuenta no puede leerlas desde la app, y caducan a los 30 días. Eso reduce el riesgo, pero **no** es algo que hagan otros.
- El borrado sólo alcanzaría al usuario actual (Q1, ADR-0017), así que C no limpia el aparato del todo.
- **Límite de A:** una escucha entregada tras más de 14 días llega al historial de Melora, pero según terceros Last.fm la ignora con
  código 3 (`docs/research/lastfm-scrobbling-2026-10.md`). Volver no salva siempre el *scrobble*.
- **Límite de A, de producto:** quien cierra sesión en un aparato compartido puede esperar que no quede nada. Ninguna fuente lo mide.

## 4. Recomendación

**A, conservar ambas, como solución propia que se aparta del patrón observado en la cola.** No hay precedente que la avale. Se
justifica porque el motivo probable del patrón no se aplica a Melora y porque es la única opción que no pierde nada por un cambio de
servidor equivocado, y se puede endurecer después.

**Si el owner prefiere seguir el patrón, la opción es C con aviso del número de escuchas**, no B. Una variante que no está entre las
tres, y que la evidencia también admite: A en `changeServer`, donde importa el error, y C con aviso en `signOut`, que es donde se
observa el patrón. La decisión es de producto y es suya.

## 5. Sin comprobar

- **Sin mirar:** Ultrasonic, Plexamp, Jellyfin (cliente), Tempus.
- **Symfonium:** código cerrado. Su autor dice en el foro «There is of course a queue», pero nada sobre quitar un proveedor
  ([hilo](https://support.symfonium.app/t/tracks-not-being-scrobbled-when-media-provider-is-not-available/8257)).
- **Navidrome:** su búfer de *scrobbles* está en el servidor y no es un caso de cierre de sesión del cliente
  ([buffered_scrobbler.go](https://github.com/navidrome/navidrome/blob/master/core/scrobbler/buffered_scrobbler.go)). No leí qué pasa al
  desvincular Last.fm.
- **DSub:** las escuchas sin conexión no guardan servidor
  ([OfflineMusicService](https://github.com/daneren2005/Subsonic/blob/edge/app/src/main/java/github/daneren2005/dsub/service/OfflineMusicService.java)),
  pero no leí qué pasa con ellas al cambiar de servidor. Por eso no está en la tabla.
- **Spotify:** el comportamiento real al cerrar sesión. Harían falta pruebas con una cuenta, fuera de este encargo.
- **Web Scrobbler:** sólo se leyó el camino de `signOut`; no se descarta otro código que limpie la caché, ni se comprobó si las
  entradas se reintentan tras volver a entrar.
- **Finamp:** los ficheros salen de dos repositorios (`jmshrv` y `finamp-app`), de ramas que pueden diferir. No se leyó dónde viven sus
  ajustes.
- **Simple Last.fm Scrobbler:** la fuente es un *issue* del proyecto, ya archivado, y no su código.
- **Antigüedad:** Last.fm Android está abandonada; vale como precedente, no como práctica actual.
