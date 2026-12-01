/// Único punto de la app que conoce `flutter_secure_storage`
/// (`docs/decisions/0017-meloraclient-credential-storage.md` punto 3).
/// Nadie fuera de `lib/data/auth/` toca el almacenamiento seguro del
/// sistema; lo comprueba
/// `test/architecture/secure_storage_confinement_test.dart`, con el mismo
/// patrón que `dio_confinement_test.dart` confina `dio` a `lib/data/api/`.
///
/// Solo persiste el **refresh token** (ADR-0017 punto 2): el access token
/// vive únicamente en memoria, en `SessionState.tokens`, y nunca pasa por
/// aquí.
library;

import 'dart:async';
import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Resultado de intentar escribir en el almacén seguro. La ausencia de
/// almacén se detecta **al usarlo**, no con una comprobación previa
/// (ADR-0017 punto 5): una comprobación por separado podría desincronizarse
/// de la escritura real, y la escritura es la única prueba fiable de que se
/// puede escribir.
enum TokenStoreWriteResult {
  /// Se guardó de verdad en el almacén seguro del sistema.
  saved,

  /// El almacén seguro no está disponible en esta plataforma o entorno (por
  /// ejemplo, un Linux sin `libsecret`). No se ha escrito nada: **nunca** se
  /// cae a un fichero en claro, ni a uno cifrado con una clave que viva en
  /// la misma máquina (ADR-0017 punto 4, decisión del owner en
  /// `docs/specifications/m4-sessions.md` §11, pregunta P4).
  unavailable,
}

/// Lo que quedó tras [TokenStore.clear].
enum TokenStoreClearResult {
  /// No queda ninguno de los dos.
  cleared,

  /// Queda uno: `resume` necesita los dos, así que no puede entrar con él.
  partial,

  /// Quedan los dos: `resume` puede entrar con ellos.
  retained,
}

/// Lo que había guardado al arrancar, **distinguiendo «no hay» de «no
/// contestó»**. Con un `null` para las dos cosas, un almacén lento (medido el
/// 2026-12-01: la primera llamada en Android tardó 10-12 s) cerraba la sesión
/// en silencio porque el arranque lo tomaba por «nunca hubo sesión».
sealed class StoredSessionRead {
  const StoredSessionRead();
}

/// Hay credencial y la información para reanudar con ella.
class StoredSessionFound extends StoredSessionRead {
  const StoredSessionFound({
    required this.refreshToken,
    required this.resumeInfo,
  });

  final String refreshToken;
  final SessionResumeInfo resumeInfo;
}

/// El almacén contestó y no hay sesión que reanudar (o lo guardado no es
/// utilizable). Es el caso normal de quien nunca entró o salió.
class StoredSessionAbsent extends StoredSessionRead {
  const StoredSessionAbsent();
}

/// El almacén **no contestó** en todos los plazos: se ignora si hay sesión.
/// Quien llama no debe tratarlo como ausencia ni borrar nada.
class StoredSessionUnreadable extends StoredSessionRead {
  const StoredSessionUnreadable();
}

const String _refreshTokenKey = 'melora.refresh_token';
const String _resumeInfoKey = 'melora.session_resume_info';
const String _deviceIdKey = 'melora.device_id';
const String _lastServerUrlKey = 'melora.last_server_url';

/// Lo que hace falta, además del refresh token, para reanudar la sesión al
/// arrancar la app sin pasar por `/me/bootstrap` (M5): la URL del servidor
/// contra la que se obtuvo, y la identidad mínima para pintar la app
/// (`docs/specifications/m4-sessions.md` §8.4). Ninguno de estos campos es
/// un secreto -- se guardan en el mismo almacén que el refresh token por
/// simplicidad, no por sensibilidad.
class SessionResumeInfo {
  const SessionResumeInfo({
    required this.serverUrl,
    required this.userId,
    required this.username,
    required this.displayName,
  });

  factory SessionResumeInfo.fromJson(Map<String, dynamic> json) {
    return SessionResumeInfo(
      serverUrl: _stringOr(json['server_url']),
      userId: _stringOr(json['user_id']),
      username: _stringOr(json['username']),
      displayName: _stringOr(json['display_name']),
    );
  }

  final String serverUrl;
  final String userId;
  final String username;
  final String displayName;

  /// Un `200` cuyo cuerpo no tuviera estos campos con contenido no sería una
  /// reanudación válida, aunque el JSON se haya podido decodificar.
  bool get isWellFormed => serverUrl.isNotEmpty && userId.isNotEmpty;

  Map<String, dynamic> toJson() {
    return <String, dynamic>{
      'server_url': serverUrl,
      'user_id': userId,
      'username': username,
      'display_name': displayName,
    };
  }
}

String _stringOr(Object? value, [String fallback = '']) {
  return value is String ? value : fallback;
}

/// La única puerta al almacenamiento seguro. `SessionController` (M4 paso 8)
/// la usa para persistir el refresh token cuando "Remember this device" está
/// marcado, y para borrarlo en logout, en revocación y cuando
/// `SessionInterceptor` detecta que la sesión ha muerto (ADR-0017 punto 6).
abstract class TokenStore {
  /// Persiste [refreshToken]. Nunca lanza: si el almacén seguro no existe o
  /// rechaza la escritura, devuelve [TokenStoreWriteResult.unavailable] en
  /// vez de propagar la excepción del backend nativo.
  Future<TokenStoreWriteResult> writeRefreshToken(String refreshToken);

  /// El refresh token guardado, o `null` si no hay ninguno, o si el almacén
  /// no está disponible. Nunca lanza.
  Future<String?> readRefreshToken();

  /// Borra el refresh token y la información de reanudación, cada uno por
  /// separado: el fallo de uno no impide el otro. Nunca lanza; dice cuánto
  /// quedó (ver [TokenStoreClearResult]).
  Future<TokenStoreClearResult> clear();

  /// Persiste [info] junto al refresh token (§8.4). Mismo criterio de
  /// nunca lanzar que [writeRefreshToken].
  Future<TokenStoreWriteResult> writeResumeInfo(SessionResumeInfo info);

  /// La información de reanudación guardada, o `null` si no hay ninguna, si
  /// el almacén no está disponible, o si lo guardado no se puede
  /// interpretar. Nunca lanza.
  Future<SessionResumeInfo?> readResumeInfo();

  /// Lo que necesita el arranque para reanudar: refresh token e información de
  /// reanudación, leídos juntos. A diferencia de [readRefreshToken], un almacén
  /// que no contesta devuelve [StoredSessionUnreadable] y no una ausencia.
  /// Nunca lanza.
  Future<StoredSessionRead> readStoredSession();

  // -------------------------------------------------------------------
  // Lo que sigue **no son secretos**, y viven aquí por una razón que
  // conviene dejar escrita (M5 §6.3 y §7).
  //
  // La especificación decía al principio que fueran a un almacenamiento
  // normal, separado, porque no son credenciales. Llevarlo a cabo exigía
  // **una dependencia nueva** (`shared_preferences` o `path_provider`) y
  // **abrir la prueba de confinamiento** a un segundo fichero con permiso
  // para escribir a disco. El beneficio de ese precio solo aparece en Linux
  // sin `libsecret`, que no es plataforma de v1 (D-07: Android y Windows).
  //
  // Pagar una dependencia y un agujero en una comprobación de seguridad por
  // una plataforma que no soportamos es mal negocio, así que comparten
  // almacén. Queda anotado como limitación: el día que Linux sea plataforma
  // de verdad, esto se revisa junto con el punto 4 de ADR-0017.
  // -------------------------------------------------------------------

  /// Identificador del aparato (D-96). Lo genera el cliente, no se deriva de
  /// nada del dispositivo y no identifica a nadie fuera de Melora.
  Future<String?> readDeviceId();

  Future<TokenStoreWriteResult> writeDeviceId(String deviceId);

  /// La dirección del último servidor al que se conectó (D-97).
  ///
  /// Se guarda **siempre**, al margen de "Remember this device": no es un
  /// secreto y olvidarla no protege nada, mientras que obliga a escribirla
  /// en cada arranque. La borra `changeServer()`, que es decir
  /// explícitamente "ya no es ese".
  Future<String?> readLastServerUrl();

  Future<TokenStoreWriteResult> writeLastServerUrl(String serverUrl);

  Future<void> clearLastServerUrl();
}

/// Implementación real, respaldada por `flutter_secure_storage`: Keystore en
/// Android, DPAPI en Windows, Keychain en iOS/macOS, Secret Service/
/// `libsecret` en Linux (ADR-0017).
///
/// El [FlutterSecureStorage] inyectable existe solo para que
/// `FlutterSecureStorage.setMockInitialValues` (el doble de pruebas oficial
/// del propio paquete) pueda sustituir la plataforma nativa en pruebas: lo
/// que la batería de pruebas verifica es el contrato de esta clase, no el
/// almacén nativo de cada sistema operativo (ADR-0017, consecuencias).
class SecureTokenStore implements TokenStore {
  SecureTokenStore([FlutterSecureStorage? storage, Duration? operationTimeout])
    : _storage = storage ?? const FlutterSecureStorage(),
      _operationTimeout = operationTimeout ?? _defaultOperationTimeout;

  /// Plazo máximo de cada operación del almacén nativo.
  ///
  /// Un almacén que **no contesta** no es un caso de laboratorio: en Linux,
  /// `libsecret` puede abrir un diálogo y bloquear hasta que alguien lo
  /// conteste, y en pruebas ya se vio el mismo síntoma con el canal de
  /// plataforma sin simular. Sin plazo, esa espera se propagaba a tres sitios
  /// que la esperan: el botón de login giraba para siempre, la pantalla de
  /// arranque no terminaba nunca, y dentro del interceptor el refresco de un
  /// solo vuelo no completaba, así que **toda** petición posterior se quedaba
  /// esperándolo. La app entera se congelaba por una credencial.
  ///
  /// Cinco segundos es holgado para una escritura local. Agotarlo se trata
  /// como "el almacén no está disponible", que es exactamente lo que decidió
  /// el owner en P4 y recoge ADR-0017 punto 4: no se persiste y se avisa,
  /// nunca se escribe la credencial en un sitio peor.
  ///
  /// **Esto vale para escribir y borrar, no para la lectura de arranque**
  /// (enmienda de ADR-0017 punto 5, 2026-12-01). Ahí «colgarse» dejó de ser
  /// una forma de ausencia: la primera llamada al almacén de Android tardó
  /// 10-12 s medidos, y tratarla como ausencia sacaba la sesión en silencio
  /// con la credencial intacta en disco. Ver [_readWindows].
  static const Duration _defaultOperationTimeout = Duration(seconds: 5);

  final FlutterSecureStorage _storage;
  final Duration _operationTimeout;

  /// Ventanas de espera de una lectura, cada una de [_operationTimeout].
  ///
  /// Medido el 2026-12-01 en el emulador: la **primera** llamada al almacén
  /// seguro de Android tardó 10-12 s (inicialización del cifrado). Una sola
  /// ventana de 5 s la tomaba por ausente y la app arrancaba en «Connect to
  /// your server» con la sesión intacta en disco. Tres ventanas cortas cubren
  /// ese caso (15 s) sin un plazo único largo, y la espera sigue siendo
  /// finita (ADR-0017). Se espera la **misma** llamada en cada ventana en vez
  /// de lanzar otra: una segunda llamada nativa se pondría en cola detrás de
  /// la lenta y expiraría igual.
  static const int _readWindows = 3;

  /// Cola de operaciones (M29 §3.5): cada una espera a que termine la
  /// anterior, así que «escritura ya lanzada y luego borrado» llega al plugin
  /// en ese orden en cualquier plataforma, sin depender de cómo trate la
  /// concurrencia el almacén nativo. Cada operación conserva su plazo, así que
  /// un fallo o un plazo agotado libera la cola y la siguiente corre igual.
  /// Límite: una escritura que agota el plazo puede seguir viva en el plugin.
  Future<void> _queueTail = Future<void>.value();

  Future<T> _enqueue<T>(Future<T> Function() operation) {
    final Future<T> result = _queueTail.then((_) => operation());
    _queueTail = result.then((_) {}, onError: (Object _, StackTrace _) {});
    return result;
  }

  @override
  Future<TokenStoreWriteResult> writeRefreshToken(String refreshToken) =>
      _writeKey(_refreshTokenKey, refreshToken);

  @override
  Future<String?> readRefreshToken() => _readKey(_refreshTokenKey);

  @override
  Future<TokenStoreClearResult> clear() => _enqueue(() async {
    // Solo credenciales. El identificador del aparato y la última
    // dirección **sobreviven** a cerrar sesión: no son de la sesión, son
    // del dispositivo. Borrar el identificador al salir haría que el mismo
    // aparato se contara como uno nuevo cada vez, que es justo el problema
    // que D-96 resuelve.
    //
    // Dos borrados independientes: que falle el primero no debe impedir el
    // segundo, o «olvidar» dejaría una credencial viva sin que nadie lo sepa.
    final bool refreshTokenDeleted = await _deleteKey(_refreshTokenKey);
    final bool resumeInfoDeleted = await _deleteKey(_resumeInfoKey);
    if (refreshTokenDeleted && resumeInfoDeleted) {
      return TokenStoreClearResult.cleared;
    }
    if (!refreshTokenDeleted && !resumeInfoDeleted) {
      return TokenStoreClearResult.retained;
    }
    return TokenStoreClearResult.partial;
  });

  /// `true` si el borrado terminó; `false` si falló o agotó el plazo, es
  /// decir, si la clave puede seguir ahí. Se llama desde dentro de la cola.
  Future<bool> _deleteKey(String key) async {
    try {
      await _storage.delete(key: key).timeout(_operationTimeout);
      return true;
    } catch (_) {
      return false;
    }
  }

  @override
  Future<TokenStoreWriteResult> writeResumeInfo(SessionResumeInfo info) =>
      _writeKey(_resumeInfoKey, jsonEncode(info.toJson()));

  @override
  Future<String?> readDeviceId() => _readKey(_deviceIdKey);

  @override
  Future<TokenStoreWriteResult> writeDeviceId(String deviceId) =>
      _writeKey(_deviceIdKey, deviceId);

  @override
  Future<String?> readLastServerUrl() => _readKey(_lastServerUrlKey);

  @override
  Future<TokenStoreWriteResult> writeLastServerUrl(String serverUrl) =>
      _writeKey(_lastServerUrlKey, serverUrl);

  @override
  Future<void> clearLastServerUrl() => _enqueue(() async {
    try {
      await _storage.delete(key: _lastServerUrlKey).timeout(_operationTimeout);
    } catch (_) {
      // Nada que borrar si el almacén no está disponible.
    }
  });

  // Sin detalle del motivo a propósito: describir el fallo del backend nativo
  // es el primer paso hacia registrar, sin querer, algo que se acerque al
  // secreto o a quién lo tiene (ADR-0017 punto 7).
  Future<String?> _readKey(String key) async =>
      (await _readKeyOutcome(key)).value;

  /// Lee [key] esperando hasta [_readWindows] ventanas. `timedOut` solo es
  /// `true` si **ninguna** contestó; un fallo del almacén (excepción) sí cuenta
  /// como respuesta vacía, porque es «no disponible», no «no ha contestado».
  Future<_KeyRead> _readKeyOutcome(String key) => _enqueue(() async {
    final Future<String?> pending;
    try {
      pending = _storage.read(key: key);
    } catch (_) {
      return const _KeyRead(null);
    }
    for (int window = 0; window < _readWindows; window++) {
      try {
        return _KeyRead(await pending.timeout(_operationTimeout));
      } on TimeoutException {
        continue;
      } catch (_) {
        return const _KeyRead(null);
      }
    }
    return const _KeyRead.timedOut();
  });

  Future<TokenStoreWriteResult> _writeKey(String key, String value) => _enqueue(
    () async {
      try {
        await _storage.write(key: key, value: value).timeout(_operationTimeout);
        return TokenStoreWriteResult.saved;
      } catch (_) {
        return TokenStoreWriteResult.unavailable;
      }
    },
  );

  @override
  Future<SessionResumeInfo?> readResumeInfo() async {
    return _parseResumeInfo(await _readKey(_resumeInfoKey));
  }

  @override
  Future<StoredSessionRead> readStoredSession() async {
    final _KeyRead refreshToken = await _readKeyOutcome(_refreshTokenKey);
    if (refreshToken.timedOut) {
      return const StoredSessionUnreadable();
    }
    final _KeyRead resumeInfoRaw = await _readKeyOutcome(_resumeInfoKey);
    if (resumeInfoRaw.timedOut) {
      return const StoredSessionUnreadable();
    }
    final String? token = refreshToken.value;
    final SessionResumeInfo? info = _parseResumeInfo(resumeInfoRaw.value);
    if (token == null || info == null) {
      return const StoredSessionAbsent();
    }
    return StoredSessionFound(refreshToken: token, resumeInfo: info);
  }

  SessionResumeInfo? _parseResumeInfo(String? raw) {
    if (raw == null) {
      return null;
    }
    try {
      final Object? decoded = jsonDecode(raw);
      if (decoded is! Map<String, dynamic>) {
        return null;
      }
      final SessionResumeInfo info = SessionResumeInfo.fromJson(decoded);
      return info.isWellFormed ? info : null;
    } catch (_) {
      return null;
    }
  }
}

/// Resultado de una lectura: el valor, o que el almacén no contestó a tiempo.
class _KeyRead {
  const _KeyRead(this.value) : timedOut = false;
  const _KeyRead.timedOut() : value = null, timedOut = true;

  final String? value;
  final bool timedOut;
}

/// Una única instancia para toda la app, igual que `authRepositoryProvider`.
final Provider<TokenStore> tokenStoreProvider = Provider<TokenStore>((Ref ref) {
  return SecureTokenStore();
});

/// Clave de la cola de escuchas de un usuario. Pública solo para que las
/// pruebas puedan sembrar y leer el almacén nativo directamente.
///
/// Rechaza lo que no sea un identificador sencillo: la clave se construye con
/// el `userId`, y un valor con puntos o separadores podría apuntar a otra
/// clave del almacén (p. ej. una credencial de [SecureTokenStore]).
String listenOutboxKey(String userId) {
  if (!_safeUserIdPattern.hasMatch(userId)) {
    throw ArgumentError.value(userId, 'userId', 'identificador no válido');
  }
  return 'melora.listen_outbox.$userId';
}

final RegExp _safeUserIdPattern = RegExp(r'^[A-Za-z0-9_-]{1,128}$');

/// Almacén cifrado de la cola de escuchas pendientes (M8 C4), por usuario.
///
/// Vive aquí y no en quien lo usa porque `secure_storage_confinement_test`
/// permite importar `flutter_secure_storage` **solo** a este fichero. A
/// propósito no acepta claves libres: un almacén genérico de claves permitiría
/// a cualquier fichero de `lib/` leer o sobrescribir las credenciales de
/// [SecureTokenStore] y saltarse ADR-0017. Solo `listen_outbox.dart` puede
/// usar su proveedor (`listen_outbox_store_confinement_test`).
///
/// Quien llama decide qué hacer con el error. Cada operación tiene el mismo
/// plazo que [SecureTokenStore]: la cola encadena sus operaciones en serie, así
/// que un almacén que no contesta la bloquearía para siempre. Agotarlo lanza un
/// `TimeoutException`, que la cola trata como fallo de almacenamiento.
class ListenOutboxStore {
  ListenOutboxStore([FlutterSecureStorage? storage, Duration? operationTimeout])
    : _storage = storage ?? const FlutterSecureStorage(),
      _operationTimeout =
          operationTimeout ?? SecureTokenStore._defaultOperationTimeout;

  final FlutterSecureStorage _storage;
  final Duration _operationTimeout;

  Future<String?> readListenOutbox(String userId) =>
      _storage.read(key: listenOutboxKey(userId)).timeout(_operationTimeout);

  Future<void> writeListenOutbox(String userId, String json) => _storage
      .write(key: listenOutboxKey(userId), value: json)
      .timeout(_operationTimeout);

  Future<void> deleteListenOutbox(String userId) =>
      _storage.delete(key: listenOutboxKey(userId)).timeout(_operationTimeout);
}

final Provider<ListenOutboxStore> listenOutboxStoreProvider =
    Provider<ListenOutboxStore>((Ref ref) => ListenOutboxStore());

/// Clave del orden de vista de las playlists de un usuario (M9 C12). Misma
/// validación que [listenOutboxKey]: el `userId` no puede apuntar a otra clave.
String playlistViewSortStoreKey(String userId) {
  if (!_safeUserIdPattern.hasMatch(userId)) {
    throw ArgumentError.value(userId, 'userId', 'identificador no válido');
  }
  return 'melora.playlist_view_sort.$userId';
}

/// Almacén del orden de vista de las playlists (D-176, D-184), por usuario y
/// con **una sola clave** que guarda el mapa serializado. No es dato sensible,
/// pero vive aquí porque `flutter_secure_storage` está confinado a este fichero
/// (ADR-0017) y un almacén de claves libres abriría las credenciales. Mismo
/// plazo por operación que [ListenOutboxStore].
class PlaylistViewSortStore {
  PlaylistViewSortStore([
    FlutterSecureStorage? storage,
    Duration? operationTimeout,
  ]) : _storage = storage ?? const FlutterSecureStorage(),
       _operationTimeout =
           operationTimeout ?? SecureTokenStore._defaultOperationTimeout;

  final FlutterSecureStorage _storage;
  final Duration _operationTimeout;

  Future<String?> read(String userId) => _storage
      .read(key: playlistViewSortStoreKey(userId))
      .timeout(_operationTimeout);

  Future<void> write(String userId, String json) => _storage
      .write(key: playlistViewSortStoreKey(userId), value: json)
      .timeout(_operationTimeout);

  Future<void> delete(String userId) => _storage
      .delete(key: playlistViewSortStoreKey(userId))
      .timeout(_operationTimeout);
}

final Provider<PlaylistViewSortStore> playlistViewSortStoreProvider =
    Provider<PlaylistViewSortStore>((Ref ref) => PlaylistViewSortStore());

/// Clave de las preferencias de un usuario (D-409). Con `userId == null` es la
/// clave **del aparato**, sin usuario: la que usa la pantalla de inicio antes de
/// entrar. Misma validación que [listenOutboxKey]. Las claves de usuario llevan
/// el prefijo `user.`, que el patrón del `userId` no puede producir (no admite el
/// punto): así ningún `userId`, ni siquiera `device`, coincide con la del aparato.
String preferencesStoreKey(String? userId) {
  if (userId == null) {
    return 'melora.preferences.device';
  }
  if (!_safeUserIdPattern.hasMatch(userId)) {
    throw ArgumentError.value(userId, 'userId', 'identificador no válido');
  }
  return 'melora.preferences.user.$userId';
}

/// Almacén de las preferencias (D-409), en el aparato y **por usuario**, con una
/// sola clave por usuario que guarda el mapa serializado. No es dato sensible,
/// pero vive aquí porque `flutter_secure_storage` está confinado a este fichero
/// (ADR-0017). Mismo plazo por operación que [ListenOutboxStore]; quien llama
/// decide qué hacer con el error.
class PreferencesStore {
  PreferencesStore([FlutterSecureStorage? storage, Duration? operationTimeout])
    : _storage = storage ?? const FlutterSecureStorage(),
      _operationTimeout =
          operationTimeout ?? SecureTokenStore._defaultOperationTimeout;

  final FlutterSecureStorage _storage;
  final Duration _operationTimeout;

  /// Sin plazo, a diferencia de [write] y [delete]: nada espera en serie a esta
  /// lectura (el controlador pinta con los valores por omisión y aplica lo
  /// leído si llega), así que un almacén que no contesta deja los valores por
  /// omisión igual que lo haría un plazo agotado. Y el plazo costaría un
  /// `Timer` de 5 s en cada arranque, que las pruebas de pantalla no pueden
  /// dejar pendiente.
  Future<String?> read(String? userId) =>
      _storage.read(key: preferencesStoreKey(userId));

  Future<void> write(String? userId, String json) => _storage
      .write(key: preferencesStoreKey(userId), value: json)
      .timeout(_operationTimeout);

  Future<void> delete(String userId) => _storage
      .delete(key: preferencesStoreKey(userId))
      .timeout(_operationTimeout);
}

final Provider<PreferencesStore> preferencesStoreProvider =
    Provider<PreferencesStore>((Ref ref) => PreferencesStore());

/// Clave de la vista de Liked Songs de un usuario (M10 C6). Misma validación
/// que [playlistViewSortStoreKey].
String likedViewSortStoreKey(String userId) {
  if (!_safeUserIdPattern.hasMatch(userId)) {
    throw ArgumentError.value(userId, 'userId', 'identificador no válido');
  }
  return 'melora.liked_view_sort.$userId';
}

/// Almacén de la vista local de Liked Songs (D-187, D-184): una clave por
/// usuario con el criterio serializado. Vive aquí por el mismo motivo que
/// [PlaylistViewSortStore] (ADR-0017): sin claves libres.
class LikedViewSortStore {
  LikedViewSortStore([
    FlutterSecureStorage? storage,
    Duration? operationTimeout,
  ]) : _storage = storage ?? const FlutterSecureStorage(),
       _operationTimeout =
           operationTimeout ?? SecureTokenStore._defaultOperationTimeout;

  final FlutterSecureStorage _storage;
  final Duration _operationTimeout;

  Future<String?> read(String userId) => _storage
      .read(key: likedViewSortStoreKey(userId))
      .timeout(_operationTimeout);

  Future<void> write(String userId, String json) => _storage
      .write(key: likedViewSortStoreKey(userId), value: json)
      .timeout(_operationTimeout);

  Future<void> delete(String userId) => _storage
      .delete(key: likedViewSortStoreKey(userId))
      .timeout(_operationTimeout);
}

final Provider<LikedViewSortStore> likedViewSortStoreProvider =
    Provider<LikedViewSortStore>((Ref ref) => LikedViewSortStore());

/// Clave de la vista local de los álbumes guardados de un usuario (M10 C10).
/// Misma validación que [likedViewSortStoreKey].
String savedAlbumsViewStoreKey(String userId) {
  if (!_safeUserIdPattern.hasMatch(userId)) {
    throw ArgumentError.value(userId, 'userId', 'identificador no válido');
  }
  return 'melora.saved_albums_view.$userId';
}

/// Almacén de la vista local del índice Albums: una clave por usuario con el
/// criterio serializado, como [LikedViewSortStore] (ADR-0017: sin claves libres).
class SavedAlbumsViewStore {
  SavedAlbumsViewStore([
    FlutterSecureStorage? storage,
    Duration? operationTimeout,
  ]) : _storage = storage ?? const FlutterSecureStorage(),
       _operationTimeout =
           operationTimeout ?? SecureTokenStore._defaultOperationTimeout;

  final FlutterSecureStorage _storage;
  final Duration _operationTimeout;

  Future<String?> read(String userId) => _storage
      .read(key: savedAlbumsViewStoreKey(userId))
      .timeout(_operationTimeout);

  Future<void> write(String userId, String json) => _storage
      .write(key: savedAlbumsViewStoreKey(userId), value: json)
      .timeout(_operationTimeout);

  Future<void> delete(String userId) => _storage
      .delete(key: savedAlbumsViewStoreKey(userId))
      .timeout(_operationTimeout);
}

final Provider<SavedAlbumsViewStore> savedAlbumsViewStoreProvider =
    Provider<SavedAlbumsViewStore>((Ref ref) => SavedAlbumsViewStore());

/// Clave de la vista local de los artistas seguidos de un usuario (M10 C11).
/// Misma validación que [likedViewSortStoreKey].
String followedArtistsViewStoreKey(String userId) {
  if (!_safeUserIdPattern.hasMatch(userId)) {
    throw ArgumentError.value(userId, 'userId', 'identificador no válido');
  }
  return 'melora.followed_artists_view.$userId';
}

/// Almacén de la vista local del índice Artists: una clave por usuario con el
/// criterio serializado, como [SavedAlbumsViewStore] (ADR-0017: sin claves
/// libres).
class FollowedArtistsViewStore {
  FollowedArtistsViewStore([
    FlutterSecureStorage? storage,
    Duration? operationTimeout,
  ]) : _storage = storage ?? const FlutterSecureStorage(),
       _operationTimeout =
           operationTimeout ?? SecureTokenStore._defaultOperationTimeout;

  final FlutterSecureStorage _storage;
  final Duration _operationTimeout;

  Future<String?> read(String userId) => _storage
      .read(key: followedArtistsViewStoreKey(userId))
      .timeout(_operationTimeout);

  Future<void> write(String userId, String json) => _storage
      .write(key: followedArtistsViewStoreKey(userId), value: json)
      .timeout(_operationTimeout);

  Future<void> delete(String userId) => _storage
      .delete(key: followedArtistsViewStoreKey(userId))
      .timeout(_operationTimeout);
}

final Provider<FollowedArtistsViewStore> followedArtistsViewStoreProvider =
    Provider<FollowedArtistsViewStore>((Ref ref) => FollowedArtistsViewStore());
