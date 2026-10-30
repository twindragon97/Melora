# M29 · Sesión: endurecimiento

Estado: **especificación, pendiente de las preguntas de §8.** Origen: D-298, `docs/improvements.md` §39,
`docs/quality/m22-review-audit.md`. Sólo cliente: no toca `MeloraServer`, ni migraciones, ni contrato HTTP.

Etiquetas: **[medido]** viene del encargo o de una ronda de M22; **[leído]** sale de leer el código al escribir esto, sin
ejecutar; **[a verificar]** lo comprueba la pieza que lo cita antes de apoyarse en ello.

## 0. La restricción que manda

**R0. Un mismo usuario no pierde refresco, reintento ni cierre de sesión.** Se cumplió en todas las rondas de M22 [medido] y
es lo que este milestone puede romper. Toda pieza se valida contra ella, y T-a la prueba de punta a punta. Si una regla de
abajo choca con R0, gana R0 y se avisa al orquestador en vez de resolverlo en el código.

Base de partida [medido]: `_sessionEpoch` sube al limpiar y al abrir sesión, y **no** al rotar tokens; `onRequest` la estampa
antes de esperar; `_performRefresh` descarta su resultado si cambió; `onError` la comprueba antes y después de `_errorCode` y
`_refreshOnce`; `signIn` y `resume` comprueban tras cada `await`, salvo lo de §3.4.

## 1. Alcance

| Id | Qué | Veredicto | Motivo | Diseño | Pieza |
|---|---|---|---|---|---|
| F7 | Bearer sin atar al origen; época vieja en `onRequest` | **Dentro** | Es el último camino por el que un token sale hacia otro servidor | §3.1 | P4, P5 |
| F3a | B sin recordar deja la credencial de A | **Dentro** | Al reabrir entra A: rompe D-297 | §3.2 | P7a |
| F3b | Entrar por `connect` no aplica D-297 | **Dentro, por F3a** | Se aplica al completar el login; `connect` no borra (decisión en §3.2) | §3.2 | P7a |
| M3 | Escritura a medias de token e información de reanudación | **Dentro** | Un par mezclado envía el refresh token de uno al servidor del otro | §3.2 | P7a |
| F4 | `clear()` se traga errores; un fallo aborta el segundo borrado | **Dentro** | «Olvidar» puede no ocurrir sin saberse | §3.3 | P1, P2, P11 |
| `resume` | Captura la época tras `connect`; rama 401 sin comprobar | **Dentro** | Hoy inalcanzable desde la interfaz; el coste es pequeño y el daño, la credencial de otro | §3.4 | P8a, P8b |
| Orden | Escritura y borrado confían en FIFO nativo | **Dentro, sin medir Windows** | Una cola en Dart elimina la dependencia, y cuesta menos que medirlo en cada plataforma | §3.5 | P3 |
| Huérfana | `LoginSuccess` descartado deja la sesión viva | **Dentro** | La respuesta descartada trae el token con el que cerrarla | §3.6 | P9 |
| F8, B4 | `copyWith(tokens: null)` no borra | **Dentro** | El interceptor sigue poniendo Bearer tras un bootstrap fallido | §3.7 | P10 |
| B3 | Época tras estampar | **Dentro, por F7** | Mi lectura: el reintento conserva la estampa y es lo único que llega viejo. Si el informe original decía otra cosa, ver §9 | §3.1 | P5 |
| B5 | Aviso si `changeServer` lanza | **Dentro, por F4** | Lo que lanzaba era el almacén. Sin eso no hay aviso que dar | §3.3 | P2 |
| B6 | `rememberDevice` durante el bootstrap de `resume` | **Dentro** | Una rotación ahí deja el token nuevo en memoria y luego se lee el gastado del almacén (rompe R0) | §3.2 | P6 |
| H1 | **Nuevo [leído].** Recordar con el almacén caído pierde el refresh token | **Dentro** | `_persistRefreshToken` pone `_inMemoryRefreshToken = null` y, con `rememberDevice`, `currentRefreshToken` lee el almacén: `null`, o **el token de A**. Contradice el comentario de `session_controller.dart:724-727` | §3.2 | P6 |
| H2 | **Nuevo [leído].** `connect` escribe `writeLastServerUrl` sin comprobar nada tras el handshake | **Dentro** | `changeServer` durante el handshake resucita la dirección olvidada | §3.4 | P8a |
| B2 | `RefreshSessionEnded` casi muerta en cola | **Fuera, no merece** | La rama sí se usa (`realtime_channel.dart:337`) cuando la sesión muere sin subir la época. Si la época sube, el rechazo anterior ya cancela y el cambio de usuario cierra el canal. Quitarla toca R-C5 sin ganar nada | — | — |
| Tope `scrobble_outbox` | `pending` por usuario | **Fuera** | Servidor, no sesión; aceptado en la auditoría de M22 (la entrega va a 1 petición por segundo). Se queda en `improvements.md` | — | — |
| `clearLastServerUrl` | Se traga errores | **Fuera, no merece** | No es un secreto (D-97): lo peor es ver la dirección ya escrita | — | — |
| F5, B1 | `changeServer` con el estado de A durante `clearLastServerUrl` | **Ya cerrados** | CF-9 (`2b037a2b`) pone `initial` antes del `await` | — | — |
| Datos locales al cerrar sesión o cambiar de servidor | `listen_outbox`, claves de vista | **Dentro: se borran (D-301)** | Sólo por acción del usuario, y con aviso del número de escuchas | §8 | P12a, P12b |
| Sesión viva sin Bearer ni token | Credencial presente, ningún access token | **Por decidir** | Q2 | §8 | P13 |

Interfaz nueva: sólo el aviso de F4 (§3.3).

## 2. Invariantes que quedan al terminar

- **I1.** El Dio de sesión nunca envía `Authorization` hacia un origen distinto del de `state.server.url`. (`logoutWithToken`, §3.6, va por otro Dio y sólo al servidor que emitió ese token.)
- **I2.** Ninguna petición con la época vieja vuelve a salir.
- **I3.** Al abrir sesión, sólo se escribe en el almacén si el vaciado previo devolvió `cleared`. (La rotación de la misma sesión escribe sin vaciar: es el mismo servidor y el mismo usuario.)
- **I4.** Al abrir sesión, no se escribe un token sin que su `SessionResumeInfo` se escribiera antes y con éxito.
- **I5.** Ante un fallo del almacén, el refresh token vigente sigue en memoria y gana a lo guardado.
- **I6.** Salir nunca se bloquea por el almacén, y si la credencial puede seguir ahí, el usuario lo sabe.
- **I7.** El resultado de un `connect` o `resume` superado por otra operación no toca estado ni almacén.

## 3. Diseño

### 3.1 F7 y B3: Bearer atado al origen, y época vieja rechazada

**Dónde.** `lib/data/api/session_interceptor.dart`, `onRequest`. Función nueva en `lib/data/api/server_origin.dart`:

```dart
/// Mismo servidor: esquema, host y puerto. `Uri` ya normaliza mayúsculas y da el puerto por defecto.
bool isSameServerOrigin(Uri a, Uri b) =>
    a.scheme == b.scheme && a.host == b.host && a.port == b.port;
```

`resolveArtworkUrl` (`artwork_providers.dart:83-97`) pasa a usarla: es la misma comparación y no debe divergir.

**Orden en `onRequest`:**

1. Llamada de refresco: pasa, como hoy (R-C4).
2. Estampar la época, como hoy.
3. **Nuevo:** si la estampa no es la actual, rechazar. Sólo lo dispara un `_dio.fetch(options)` de reintento, porque una petición
   nueva siempre estampa la actual. No es código muerto: entre la comprobación de `onError` y el paso por la cola de
   interceptores la sesión puede cambiar. El rechazo llega a `onError` como `retryError` y sale por `handler.next`.
4. Esperar el refresco en vuelo y sus comprobaciones, como hoy.
5. Leer el token. **Sin token:** quitar `Authorization` de `options.headers` y dejar pasar. Quitarla importa: un reintento lleva
   ya la cabecera puesta. Pasar anónimo es lo correcto: el `401 auth.token_missing` lo absorbe la guarda de `onSessionEnded`.
6. **Nuevo: con token,** comparar `options.uri` con `Uri.tryParse(_refreshBaseUrl())`. Si difieren, si alguna no se puede
   analizar, o si no hay servidor: **rechazar sin adjuntar**. `options.uri` puede lanzar con una URL malformada, y una excepción
   en este método asíncrono dejaría la petición colgada: va en `try` y cuenta como distinto.

Rechazo: `DioExceptionType.cancel`, mismo patrón que el rechazo actual. **Mensaje sin URL:** la de una carátula lleva un ticket
(`artwork_bytes_client.dart:74`). No se envía anónima en vez de rechazar: otro servidor contestaría `401` y arrancaría el ciclo
de sesión por una petición que no era suya.

El parámetro `refreshBaseUrl` se renombra a `currentServerUrl`: ahora decide dos cosas. Dos usos en pruebas [medido].

**Peticiones que llevan otra URL o van por otro camino:**

| Petición | Cómo sale | Qué le pasa |
|---|---|---|
| Repositorios de `lib/data/api/` | Dio de sesión, `${_trim(baseUrl)}/api/v1/…`; ningún literal `https://` en el directorio [medido] | Mismo origen: como hoy. Con un `baseUrl` capturado antes de cambiar de servidor: **rechazada, que es el arreglo** |
| Bytes de carátula | Dio de sesión; URL con ticket filtrada por `resolveArtworkUrl`, que devuelve `null` si es de otro servidor | Sin cambio. Su filtro pasa a ser defensa adicional, y el rechazo llega como `ArtworkFailed('red: cancel')` |
| Tickets de carátula y audio | Dio de sesión contra el `baseUrl` | Sin cambio |
| **Audio** | El motor recibe la URL firmada; no pasa por Dio. Sólo el interceptor pone `Authorization` en `lib/` [medido] | No lleva Bearer: F7 no le afecta |
| Canal de eventos | Dio de sesión, `_baseUrl()` leído al conectar | Sin cambio. Si se rechazara: reintento por `_onConnectFailed`, hasta que el cambio de usuario lo cierra |
| Login | `loginDio`, sin interceptor | Sin cambio |
| Handshake | Dio propio (`handshake_repository.dart:143`) | Sin cambio: conectar a otro servidor no pasa por aquí |
| Refresco | Dio de sesión, exento en el paso 1, sin Bearer | Sin cambio |
| Redirección | `followRedirects: false` (`api_client.dart:39`) | No hay segundo camino |
| Last.fm, Spotify | Navegador y servidor, respectivamente | No pasan por aquí |

**Por qué R0 aguanta:**

- Rotar no sube la época ni cambia `state.server`, así que el reintento pasa los pasos 3 y 6.
- `signOut` y `changeServer` hacen su `logout` **antes** de vaciar el estado: origen y token siguen siendo los de la sesión que
  cierra. Esto queda fijado con la prueba OR-3.
- `signIn` pone servidor y tokens en la misma asignación; `resume` tiene el servidor desde `connect`, antes que los tokens.
- `connect` deja `server` y `tokens` viejos durante `checking`: son coherentes entre sí.
- Comparar el origen ignora la ruta y la barra final, así que `_trim` no le afecta. El servidor guardado siempre pasa por
  `normalizeServerUrl`, y un puerto explícito por defecto se normaliza en `Uri` (lo fija OR-1).

**Candidata de la auditoría.** `listen_outbox.dart:250-253` no comprueba `_isStale` tras `_persist` y continúa con un `baseUrl`
capturado. Mi lectura es que no se alcanza: el cambio de generación vacía `_items`, y encolar va en serie, así que el bucle
termina. Se deja como está, sin comprobación añadida; F7 lo cubre con independencia de eso. **Sin ningún camino concreto medido:
F7 es una barrera general**, que es para lo que sirve. Cualquier código que capture `state.server.url` antes de un `await` es
otro candidato igual.

### 3.2 F3, M3, H1 y B6: guardar la credencial

**`_persistRefreshToken`** (H1):

```dart
_inMemoryRefreshToken = refreshToken;              // síncrono, antes de esperar
if (!remember) return TokenStoreWriteResult.saved;
final int epoch = _sessionEpoch;
final result = await tokenStore.writeRefreshToken(refreshToken);
if (result == TokenStoreWriteResult.saved && _sessionEpoch == epoch) _inMemoryRefreshToken = null;
return result;
```

**`currentRefreshToken`:** primero la memoria; si no hay y `rememberDevice`, el almacén. Así un refresco concurrente nunca lee
un token gastado (I5). Sin la comprobación de la época, un guardado tardío podría borrar de memoria el token del usuario
siguiente.

**`signIn`, rama `LoginSuccess`:**

| Paso | Qué | Tras esperar |
|---|---|---|
| Instalar | Época + 1. `_inMemoryRefreshToken = response.refreshToken`, y `rememberDevice: false` en el estado | — |
| Bootstrap | `_loadBootstrap`. Si falla: cerrar, `_inMemoryRefreshToken = null` y `authRequired`. **La credencial anterior sigue**: el login no se completó | Época |
| Vaciar | `tokenStore.clear()`, directo. **No** `_clearStoredCredentials`, que sube la época e invalida las carátulas | Época |
| Con «Remember» y `cleared` | `writeResumeInfo`, y sólo si salió bien, `_persistRefreshToken(_inMemoryRefreshToken!, remember: true)`. Si este falla, `clear()` otra vez | Época, tras cada una |
| Con «Remember» y sin `cleared` | No se escribe nada (I3), y queda en memoria | — |
| Sin «Remember» | `_persistRefreshToken(…, remember: false)` | — |
| Entrar | `rememberDevice` = **lo que de verdad quedó guardado** | — |

Se usa `_inMemoryRefreshToken`, no `response.refreshToken`: si hubo rotación durante el bootstrap, el de la respuesta está
gastado. Es la misma familia que B6.

**Por qué este orden (M3):** información antes que token. El único estado a medias alcanzable es «información sin token», que
`resume` trata como nada (`refreshToken == null || resumeInfo == null`). Una mezcla token de B e información de A enviaría el
token de B al servidor de A; I3 e I4 la impiden. Si la app muere entre vaciar y escribir, se pide contraseña: falla hacia lo
seguro. `writeResumeInfo` fallida: no se escribe el token, se sigue en memoria y sale el aviso actual
`accountRememberDeviceUnavailable` (mismo caso que hoy con el token, ADR-0017 punto 4).

**Avisos al entrar:** con «Remember» sin guardar, el de hoy. Sin «Remember» y `retained`: el aviso de F4, por el toast, porque
A puede volver a entrar al reabrir. Sale al final, como el de la línea 728.

**`connect` no borra (F3b). Decisión:** D-297 se motivó en que entrara quien no fue el último, y eso lo resuelve vaciar al
completar el login. Borrar en `connect` haría que una dirección mal escrita, pero con un Melora detrás, perdiera la sesión
recordada. Si nadie llega a entrar, A sigue siendo el último en usar el aparato. `connect` sigue tirando sus tokens en memoria y
**conserva** su comportamiento desde `authenticated`.

**B6, `resume`:** `rememberDevice: true` en el mismo `copyWith` que instala los tokens (`session_controller.dart:1291`), porque
el token nuevo ya está guardado. Si después falla el bootstrap, vuelve a `false` en §3.7.

**Aceptado:** si en `resume` falla guardar el token rotado, sigue en memoria toda la ejecución. Al reabrir, el token guardado está
gastado, el servidor revoca por reutilización y se pide contraseña. Es seguro, y evitarlo exigiría otro almacén.

### 3.3 F4: dos borrados y un resultado

**`token_store.dart`:**

```dart
enum TokenStoreClearResult {
  cleared,   // no queda ninguno
  partial,   // queda uno: `resume` necesita los dos, así que no puede entrar
  retained,  // quedan los dos: `resume` puede entrar con ellos
}
Future<TokenStoreClearResult> clear();
```

Cada `delete` en su `try`, y el segundo corre siempre. Sigue sin lanzar. **Coste aceptado:** con el almacén colgado, de 5 s a
10 s como máximo.

**`_clearStoredCredentials`:** devuelve el resultado y deja de relanzar. Un `clear()` que lance, como el doble de prueba, cuenta
como `retained`. Se quita la bajada de bandera del `catch`, porque ya siempre sigue un reinicio. `changeServer` deja de poder
lanzar por el almacén, y con eso **B5 desaparece**: `profile_screen.dart:212` y `login_screen.dart:233` siempre navegan.

**Debe cambiar:** la prueba CF15 (R6-2) `session_controller_test.dart:1933` exige hoy que `signOut` propague el error y deje la
sesión puesta. Su nuevo contrato: no lanza, va a `authRequired` y la bandera queda baja. Sujeto a Q3.

**Qué ve el usuario**, sólo con `retained`:

| Camino | Dónde | ¿Aviso? |
|---|---|---|
| `signOut`, `revokeAllSessions` | Hueco de mensaje del login | Sí |
| `changeServer` | `StatusBanner` en conexión | Sí |
| `onSessionEnded`, `revokeSession` propia, 401 en `resume` | — | **No:** el servidor ya dijo que ese token no vale, así que lo que queda no entra |
| Login de B sin recordar | Toast (§3.2) | Sí |

- Campo `SessionState.forgetFailed` (bool, `false` por defecto, en `==` y `hashCode`), no una comparación de textos. Un estado
  reconstruido sin pedirlo lo pierde, así que desaparece al siguiente `connect` o login.
- **Cómo se pone, porque quien debe levantarlo también reconstruye el estado:** `_resetToAuthRequired({String? errorMessage,
  bool forgetFailed = false})`, y en `changeServer` la línea 1057 deja de ser `const SessionState.initial()` para llevarlo. `signOut`
  y `revokeAllSessions` le pasan `result == TokenStoreClearResult.retained`.
- En login: `_validationError ?? state.errorMessage ?? (forgetFailed ? texto : null)`. Marca persistente, no un toast: en
  escritorio el toast vive en la *shell* (`desktop_shell.dart`) y no se ve en estas pantallas [leído].
- Texto propuesto, **propio y revisable**: *«Couldn't remove your saved sign-in from this device. Melora may sign you back in the
  next time it opens.»* Sin referencia: no sé de ninguna aplicación que lo diga.
- **Antes de P11**, `docs/architecture/ui-feedback-guide.md` §3. Anunciarlo con lector de pantalla; no depender sólo del color.

**Decisiones sobre el aviso, dichas para que la auditoría las encuentre:**

- **`partial` no avisa,** aunque el superviviente pueda ser el refresh token: un token sobre el disco tras «Sign out» sin decirlo.
  Se acepta porque esta app no puede entrar con él y el siguiente vaciado lo quita, y porque decir «puede volver a entrar» sería
  falso.
- **Falso positivo aceptado.** Sin almacén seguro en la plataforma, los dos `delete` fallan y el aviso sale en cada salida, aunque
  nunca se guardó nada. Sólo Linux sin `libsecret`, fuera de v1 (D-07). Condicionarlo a `rememberDevice` lo silenciaría en el caso
  real de una credencial guardada sin sesión abierta (`changeServer` tras reabrir sin red), que es peor.

**Qué hace `resume` si queda credencial:**

- **Uno de los dos (`partial`):** no entra, como hoy. **No borra el resto a ciegas:** `readRefreshToken` devuelve `null` también
  ante un fallo transitorio de lectura, y borrar el otro quitaría una credencial viva a un usuario que no ha hecho nada (R0). Lo
  vacía el siguiente login (§3.2), que hace falta de todos modos para usar la app.
- **Los dos (`retained`):** los usa, porque no puede saber que debían irse. Si el `logout` llegó al servidor, recibe `401`, borra
  otra vez y pide contraseña sin mensaje. Si tampoco llegó, entra como quien salió, **y es lo que el aviso anunció**.
- **Descartado: una marca persistente de «olvidar pendiente».** Vive en el mismo almacén que acaba de fallar del todo, así que
  falla justo cuando haría falta. Añade una clave y una rama para el caso en que un fallo afecta al borrado y no a la escritura.

### 3.4 `resume` y `connect`: contador de intentos

**Problema [medido].** `connect` sube la época por su cuenta, y `resume` captura la suya después. No distingue «subió mi
`connect`» de «subió `changeServer` y luego mi `connect`». `connect` tampoco se comprueba a sí mismo.

**Diseño, en `session_controller.dart`:**

```dart
int _connectAttempt = 0;
Future<void>? _resumeInFlight;

Future<void> connect(String rawUrl) async { await _runConnect(rawUrl); }

/// La época que instaló este intento, o `null` si otro lo superó o no instaló nada.
Future<int?> _runConnect(String rawUrl) async {
  final int attempt = ++_connectAttempt;
  final int entryEpoch = _sessionEpoch;
  bool superseded() => attempt != _connectAttempt || _sessionEpoch != entryEpoch;
  // …
}
```

- **Por qué dos comprobaciones.** La época detecta `changeServer`, un cierre o un login. El intento detecta otro `connect` que aún
  no ha subido la época: sin él, en dos `connect` seguidos ganaría el que termine primero, no el último pedido.
- **Tras `fetchHandshake`:** si `superseded()`, devolver `null` **sin escribir la dirección** (H2).
- **Tras `writeLastServerUrl`:** igual. La escritura ya lanzada la ordena §3.5 frente al borrado de `changeServer`.
- **Rama `catch`:** igual antes de escribir el estado. Devuelve la época, y `resume` para por la fase, como hoy.
- **HTTP remoto rechazado:** es síncrono y no necesita comprobación. Devuelve `null`.
- **Si queda superado no se toca el estado.** Quien lo superó ya escribió el suyo: nadie se queda en `checking`.

**`resume`:**

1. Si ya está `authenticated`, salir, como hoy.
2. **`_resumeInFlight`:** una segunda llamada se une a la que está en curso. Dos paralelas harían dos refrescos con el mismo token,
   que el servidor toma por robo (R0), y con §3.6 la perdedora cerraría la sesión de la ganadora.
3. `_resume` captura época e intento **al entrar** y los comprueba tras leer el almacén.
4. `final int? handshakeEpoch = await _runConnect(info.serverUrl); if (handshakeEpoch == null) return;`. Se quita la captura
   posterior a `connect`.
5. Las comprobaciones siguientes contra `handshakeEpoch` quedan como están.

**Rama `RefreshSessionEnded`,** con el patrón de `onSessionEnded`:

```dart
final Future<TokenStoreClearResult> clearing = _clearStoredCredentials();
final int epochAfterClear = _sessionEpoch;
await clearing;
if (_sessionEpoch != epochAfterClear) return;
// Sólo entonces: bajar la bandera y `rememberDevice: false`.
```

**Bandera:** si se retorna antes, la baja quien subió la época, que siempre reinicia. Lo fija la prueba RS-3.

### 3.5 Orden de escritura y borrado

Una cola en Dart dentro de `SecureTokenStore`: cada operación espera a la anterior, y cada una mantiene su plazo de 5 s, así que
no puede bloquearse sin fin. Así, «escritura ya lanzada y luego borrado» llega al plugin en ese orden en cualquier plataforma, sin
depender de cómo trate la concurrencia cada almacén nativo. **Límite honesto:** una escritura que agota el plazo puede seguir viva
en el plugin; ese caso queda como está. Sólo esta clase: los almacenes de vista y de la cola tienen sus propias claves.

### 3.6 Sesión huérfana con token

`AuthRepository.logoutWithToken({required String baseUrl, required String accessToken})`: `loginDio`, **sin interceptor**,
cabecera explícita, nunca lanza. Tope `_changeServerLogoutTimeout`, y `.timeout` deja de esperar pero no aborta la petición
[medido]. `unawaited` donde quien llama ya no espera nada.

Se envía sólo al servidor que emitió ese token. El token no pasa por el estado.

| Dónde | Cuándo | Con qué |
|---|---|---|
| `signIn`, línea 622 y cada retorno por época hasta la entrada | `LoginSuccess` descartado | `server.url`, `response.accessToken` |
| `signIn`, bootstrap fallido | Sustituye a `_bestEffortLogout` | Lo mismo; se retira el método si queda sin usos |
| `resume`, líneas 1276 y 1283 | `RefreshSuccess` descartado | `resumeInfo.serverUrl`, `response.accessToken` |

**No se aplica al interceptor.** Un `RefreshSuccess` descartado en `_performRefresh` significa que un cierre ocurrió mientras
tanto, y ese cierre ya envió su `logout`. Añadirlo, además, corre el riesgo de cerrar una sesión viva del mismo usuario (R0).

### 3.7 F8 y B4

La línea 1309 construye un `SessionState` completo, como pide el comentario de `copyWith`: `tokens: null`,
`rememberDevice: false`, resto igual, con `loginProfileUnavailable`. **La credencial guardada sigue**, como hoy. Es el único sitio
con `copyWith(…: null)` [medido]. La referencia de la auditoría a `session_controller.dart:330` ya no apunta a ese patrón.

**Efecto colateral que hay que ver:** hoy, tras ese bootstrap fallido, `changeServer` envía `logout` con el token olvidado en el
estado. Con el arreglo no hay Bearer, y es el caso de Q2.

## 4. ADR

**Atar el Bearer al origen sí es una decisión de arquitectura, pero no pide un ADR nuevo.** Es un invariante de la capa de red
existente: sin dependencia, servicio ni modelo nuevos. Pero condiciona a futuro: el día que algo quiera servir API desde otro
host, tropezará aquí, y debe encontrarlo escrito. Por eso, **enmiendas antes de P4**, a cargo del orquestador:

- **ADR-0016:** añadir «El `Dio` de sesión nunca envía `Authorization` a un origen distinto del servidor actual. Una petición así
  se rechaza, no se envía anónima. Cambiarlo requiere un ADR nuevo». Reflejarlo en `m4-sessions.md` §8.2.
- **ADR-0017 punto 4:** añadir «Un fallo al borrar no impide salir, y se avisa», si Q3 sale como se recomienda.

## 5. Pruebas

Sin red ni servidor. Transporte simulado con `HttpClientAdapter` (patrón `_FakeAdapter`, `session_interceptor_test.dart:23`).
`SessionController` e interceptor **reales** en OR-*, EP-*, SI-*, RS-*, ST-*: los fallos de M22 estaban en la costura, y M4 ya
vivió uno que los dobles no podían ver. El arnés `signedIn` de hoy es local a `session_controller_test.dart` (líneas 1451 y 1550) y
no sirve desde un fichero nuevo: por eso existe P0.

**Cada prueba exige verla en rojo con su mutación, pegar la salida y revertir antes de informar**, y comprobar `git diff` limpio
de `lib`. Sin `git stash`. Pruebas nuevas en ficheros nuevos: `test/state/session_hardening_test.dart`,
`test/data/api/session_interceptor_origin_test.dart`, `test/data/api/server_origin_test.dart`. **`dart format` sólo a esos: no a
`session_controller_test.dart` ni a `session_interceptor_test.dart`,** donde sólo cambia lo imprescindible.

| Id | Pieza | Qué | Mutación |
|---|---|---|---|
| HA-1 | P0 | El arnés entra y hace una petición: el adaptador registra URL y `Authorization`, y el interceptor es el real | Quitar el interceptor del arnés |
| CL-1 | P1 | Falla el primer `delete`: el segundo corre, `partial`. Cada combinación da su resultado. Nunca lanza, con plazo agotado incluido | `return` tras el primer fallo |
| CL-2 | P2 | `signOut` y `changeServer` con `clear()` en `retained` y lanzando: `authRequired` o `disconnected`, bandera baja, `forgetFailed` cierto **en el estado final**. CF15 (R6-2) actualizada | No pasar `forgetFailed` a la reconstrucción |
| CL-3 | P2 | `onSessionEnded` con `retained`: sin `forgetFailed` | Marcarlo también ahí |
| QU-1 | P3 | `FlutterSecureStorage` de prueba con escritura retenida y `clear` lanzado después: el borrado llega al plugin después; termina sin clave | Quitar la cola |
| QU-2 | P3 | Operación colgada: la siguiente arranca tras el plazo | Sin plazo en la cola |
| OR-1 | P4 | Tabla de `isSameServerOrigin`: mayúsculas, puerto por defecto explícito, barra final, ruta, esquema o puerto distintos, `user@host` | Comparar sólo `host` |
| OR-2 | P4 | Con sesión en A, URL de B: no sale del adaptador, ni con reintento | Quitar la comparación |
| OR-3 | P4 | **R0:** `signOut` y `changeServer`: el `logout` sale a A con su Bearer | Vaciar el estado antes del `logout` |
| OR-4 | P4 | URL malformada: rechazada, no colgada. Sin token: sale sin `Authorization`, también si traía una | No quitar la cabecera |
| OR-5 | P4 | `resolveArtworkUrl`: sus pruebas siguen verdes con la función compartida | Invertir la comparación |
| EP-1 | P5 | Reintento con la época cambiada entre `onError` y `onRequest`: no sale | Quitar el paso 3 |
| EP-2 | P5 | **R0:** `401` por `token_expired`, rotación, reintento con el token nuevo: se resuelve | Subir la época en `onTokensRefreshed` |
| PE-1 | P6 | Almacén caído con «Remember»: el refresco siguiente lleva el token de memoria, y no el de A | Volver a `null` antes de escribir |
| PE-2 | P6 | Guardado tardío tras cambiar de época: no borra de memoria el token del siguiente | Sin comprobar la época |
| PE-3 | P6 | `resume`: rotación durante el bootstrap, y luego otro refresco: usa el rotado (B6) | Sin `rememberDevice: true` |
| SI-1 | P7a | A recordado; B sin recordar: el almacén queda vacío, y `resume` en un contenedor nuevo no entra | Quitar el vaciado |
| SI-2 | P7a | A recordado; bootstrap de B falla: la credencial de A sigue | Vaciar antes del bootstrap |
| SI-4 | P7a | `writeResumeInfo` falla: sin token escrito. Falla el token: información retirada. En ningún caso par mezclado | Token antes que información |
| SI-5 | P7a | `changeServer` en cada espera nueva del login: el almacén no recibe nada de A | Sin comprobar tras vaciar |
| SI-3 | P7b | `clear` no `cleared` con «Remember»: sin escrituras, token en memoria, `rememberDevice` falso, aviso | Escribir igual |
| SI-6 | P7b | Rotación durante el bootstrap de `signIn`: se guarda el rotado | Guardar `response.refreshToken` |
| RS-2 | P8a | Dos `connect` seguidos, el primero termina el último: gana el segundo. `changeServer` durante `connect`: sin dirección escrita | Quitar el intento |
| RS-5 | P8a | **R0:** `resume` normal entra con sesión y `connect` normal llega a `authRequired`; la dirección se guarda | `superseded()` siempre cierto |
| RS-1 | P8b | `changeServer` en cada espera de `resume` (lectura, handshake, escritura, refresco): `disconnected`, sin credencial ni dirección | Capturar la época tras `connect` |
| RS-3 | P8b | Rama 401 con `changeServer` durante el borrado: no pisa `disconnected`, bandera baja | Sin comprobar tras borrar |
| RS-4 | P8b | Dos `resume` a la vez: un solo refresco | Quitar `_resumeInFlight` |
| OL-1 | P9 | `LoginSuccess` descartado: un `logout` a su servidor con **su** token, por `loginDio`, y ninguno con el Bearer del estado. Nunca lanza | Usar `_bestEffortLogout` |
| OL-2 | P9 | `RefreshSuccess` descartado en `resume`: lo mismo | No cerrar |
| F8-1 | P10 | Bootstrap de `resume` falla: `tokens` nulo, y la petición siguiente sale sin Bearer; credencial conservada | Volver a `copyWith` |
| UI-1 | P11 | Aviso en login y en conexión, móvil y escritorio; desaparece al conectar o entrar; anunciado; `==` lo distingue. Regla `ui-feedback` | Mostrarlo con `partial` |
| ST-1 | T-a | **R0, de punta a punta:** expira, tres peticiones a la vez, un refresco, las tres reintentadas; revocación cierra; recordado reabre; cierre pasa por el servidor | La propia de EP-2 y RS-5 |
| ST-2 | T-a | Entre cuentas: A recordado en servidor A; `changeServer` con petición en vuelo; B en servidor B. Ningún token de uno llega al otro, en cabecera ni cuerpo. Registro completo del adaptador | Quitar P4 |

## 6. Piezas

Una por encargo. **Prioridad interna: primero el informe, luego producción, luego pruebas.** Sin `git stash`; revertir las mutaciones
antes de informar y decirlo en la primera línea si no da tiempo. Cada pieza corre `session_controller_test.dart` y
`session_interceptor_test.dart` antes de entregar. Requisito previo: Q1 a Q3, y las enmiendas de §4 antes de P4.

| Pieza | Agente | Qué | Depende |
|---|---|---|---|
| P0 | `test-verifier` | Arnés `test/support/session_harness.dart`: `SessionController`, interceptor y `DioAuthRepository` reales, con adaptador que registra y `FakeTokenStore`; HA-1 | — |
| P1 | `flutter-client-engineer` | `TokenStoreClearResult`, dos borrados, dobles (`FakeTokenStore`, y las dos subclases de `session_controller_test.dart:292-315`), CL-1 | — |
| P2 | `flutter-client-engineer` | `_clearStoredCredentials` con resultado y sin relanzar, `forgetFailed` y su paso por las dos reconstrucciones, CF15, CL-2, CL-3 | P0, P1 |
| P3 | `flutter-client-engineer` | Cola de `SecureTokenStore`, QU-* | P1 |
| P4 | `flutter-client-engineer` | `server_origin.dart`, comparación en `onRequest`, renombrado, OR-* | P0, §4 |
| P5 | `flutter-client-engineer` | Rechazo de época vieja, EP-* | P4 |
| P6 | `flutter-client-engineer` | `_persistRefreshToken`, `currentRefreshToken`, B6, PE-* | P2 |
| P7a | `flutter-client-engineer` | `signIn`: vaciar y orden información-token, SI-1, SI-2, SI-4, SI-5 | P6 |
| P7b | `flutter-client-engineer` | `signIn`: `rememberDevice` real, token vigente, avisos, SI-3, SI-6 | P7a |
| P8a | `flutter-client-engineer` | `_runConnect` y H2, RS-2, RS-5 | P2, P3 |
| P8b | `flutter-client-engineer` | `_resumeInFlight`, captura al entrar, rama 401, RS-1, RS-3, RS-4 | P8a |
| P9 | `flutter-client-engineer` | `logoutWithToken`, doble `fake_auth_repository.dart`, OL-* | P7b, P8b |
| P10 | `flutter-client-engineer` | Línea 1309, F8-1 | P8b |
| P11 | `flutter-client-engineer` | Aviso: textos, login, `StatusBanner`, UI-1 | P2 |
| P12a | `flutter-client-engineer` | `signOut`, `revokeAllSessions` y `changeServer` borran la cola y las vistas del usuario actual, con `delete` en cada almacén (D-301) | P2 |
| P12b | `flutter-client-engineer` | Aviso con el número de escuchas sin enviar antes de borrar (D-301) | P12a |
| P13 | `flutter-client-engineer` | **Sólo si Q2 lo pide** | P9, P10 |
| T-a | `test-verifier` | ST-1, ST-2 y la batería completa del cliente | Todo lo anterior |
| R / A | `code-reviewer` / `security-auditor` | Diff entero, en paralelo, antes del paquete. Foco: R0, I1 a I7, tokens en mensajes o registros. Re-cierre de lo posterior | T-a |

En serie, porque todas tocan `session_controller.dart` o su prueba. Sin servidor: ni `melora_ci`, ni reconstruir `api` y `worker`.

## 7. Aceptación del owner

Es invisible casi por completo: se trata de que **nada cambie**. Red real, en móvil y escritorio.

1. **La sesión sigue igual (R0).** Entra con «Remember this device» y usa la app más de lo que dura un token de acceso: nada te
   saca, y la música sigue. Cierra y abre: entras sin contraseña. Ciérrala desde otro aparato: al seguir usándola, vuelve al login.
2. **El último que entra manda.** Entra A con «Remember». Cierra la app. Para el servidor y ábrela: te quedas fuera por la red.
   Arranca el servidor, entra como B **sin** «Remember», cierra y abre: **pide contraseña; no entra A.**
3. **Cambiar de servidor.** Con «Remember», `Change server` y cierra la app. Al abrir pide la dirección, y volver a ese servidor
   pide contraseña (D-297).
4. **Salir y cambiar de servidor no se bloquean,** con el servidor apagado incluido.
5. **Aviso de F4.** No debe aparecer. Con un aparato sano no se puede provocar; se comprueba en las pruebas (UI-1).

## 8. Preguntas para el owner

Referencia de `look-at-spotify-first.md`: **estas tres son internas o propias de que Melora tiene varios servidores, y no he
encontrado referencia aplicable** (D-297 ya registró que Spotify no tiene equivalente al cambio de servidor). **Sin consulta en la
web en este encargo**: si Q1 se quiere contrastar con el cierre de sesión de Spotify, es una tarea de investigación aparte. Lo que
se decida es solución propia y se dirá así.

### Q1. Tras `changeServer`, ¿«olvidar» incluye la cola de escuchas y las vistas guardadas?

**Decidida en D-301: se borran, también al cerrar sesión, con aviso.** Lo de abajo es lo que se planteó. La referencia de arriba quedó
superada por la investigación.

Hoy se quedan, cifradas y por usuario: las escuchas sin enviar (máximo 30 días, `listen_outbox.dart:31`) y cuatro claves de orden y
vista. Con otra cuenta no son legibles desde la app. Si vuelves a ese servidor con esa cuenta, las escuchas se entregan. `signOut` hace
lo mismo hoy.

| Opción | Efecto | Coste |
|---|---|---|
| **A. Conservar ambas (recomendada)** | Volver no pierde nada. Las escuchas caducan solas | D-297 dice «el acceso guardado y sus datos»; esto lo lee como «los de reanudación», que es lo que ya hace `changeServer` |
| B. Borrar vistas, conservar escuchas | Se olvidan preferencias que no son sensibles; nada irreversible importante | Una pieza y un `delete` por almacén (hoy no lo tienen) |
| C. Borrar ambas | Lectura estricta de D-297 | **Pérdida irreversible** de lo escuchado sin enviar, incluidos *scrobbles*, al cambiar de servidor por error |

Motivo: borrar sólo alcanzaría al usuario actual (no hay forma de enumerar los demás sin abrir claves libres, que ADR-0017 prohíbe),
y lo que se protegería no es accesible para nadie más desde la app.

### Q2. Credencial guardada, sin access token: ¿qué pasa con la sesión del servidor al olvidarla?

Se da al cambiar de servidor tras reabrir con el servidor caído, o tras un bootstrap fallido (§3.7). `/auth/logout` exige un Bearer. La
sesión queda viva hasta **90 días** sin nadie que tenga su token, y se ve en la lista de dispositivos desde otro aparato. Un login desde
este mismo aparato la sustituye (D-96). **El caso con token en la mano (§3.6) ya se resuelve: esto es sólo lo que queda.**

| Opción | Efecto | Coste |
|---|---|---|
| **A. Dejarla caducar (recomendada)** | Nada que hacer. Nadie tiene el token | Una fila de más, a veces, en la lista |
| B. Refrescar y cerrar con tope de 2 s | Cierra cuando el servidor responde | Más lógica de red en el camino de salida, con un token que iba a borrarse |
| C. Endpoint de cierre por refresh token | Lo más limpio | Toca el servidor y el contrato; es el único motivo para hacerlo en M29 |

Motivo de A: el daño es casi nulo y el caso, estrecho. Si los «fantasmas» que encontraste en M4 te importan aquí también, B es la
siguiente.

### Q3. Si el almacén no puede borrar la credencial, ¿se sale igualmente?

| Opción | Efecto | Coste |
|---|---|---|
| **A. Salir y avisar (recomendada)** | Quedas fuera en esta ejecución, y el aviso dice que puede volver a entrar al reabrir | Cambia lo que hoy exige una prueba (CF15), aunque esa rama sólo se alcanza con dobles |
| B. No salir: seguir dentro con un error | Quien sale ve que no ha salido | El botón «Sign out» no saca a nadie, justo cuando alguien puede querer irse de un aparato prestado |

Motivo: coherente con ADR-0017 punto 4 (se avisa y se sigue).

## 9. Asunciones y notas para el orquestador

- **F5 y B1 no están descritos** en `m22-review-audit.md` ni en §39. Si los informes de la ronda 5 existen, conviene añadirlos a §1.
- **B3:** lo interpreté como la época tras estampar en el reintento. El mismo caso.
- **§39 frente a la auditoría:** el tope de `scrobble_outbox` figura en §39 y también como aceptado. Lo trato como aceptado.
- **[a verificar] en P11:** cómo se comporta `StatusBanner` con lector de pantalla.
- **[a verificar] en P4:** la prueba de `realtime_channel_test.dart` que usa `refreshBaseUrl` debe usar una URL coherente.
- Al cerrar: `improvements.md` §39 con lo hecho y lo que queda fuera, y `m22-review-audit.md` no se toca.
