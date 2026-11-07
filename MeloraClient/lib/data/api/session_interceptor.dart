/// Interceptor de sesión (`docs/decisions/0016-...md` punto 8,
/// `docs/specifications/m4-sessions.md` §8.2): adjunta
/// `Authorization: Bearer` a toda petición autenticada y refresca el par de
/// tokens **una sola vez** cuando varias peticiones reciben `401` a la vez
/// (R-C1). Es el argumento con el que se eligió `dio`: refrescar en paralelo
/// produce rotaciones concurrentes que el servidor interpreta --
/// correctamente -- como robo, y revoca la sesión de un usuario que no hizo
/// nada.
///
/// Vive en `lib/data/api/`, el único directorio que puede tocar `dio`
/// (`test/architecture/dio_confinement_test.dart`). No decide qué pantalla
/// ve el usuario ni navega a ningún sitio: eso es de quien implemente
/// [SessionAuthenticator] (`SessionController`, M4 paso 8). Esta clase solo
/// decide **cuándo** la sesión ha muerto y **cuándo** hay que reintentar.
library;

import 'dart:convert';

import 'package:dio/dio.dart';

import 'auth_repository.dart';
import 'refresh_response.dart';
import 'refresh_result.dart';
import 'server_origin.dart';

/// Lo que el interceptor necesita de quien posee la sesión, sin conocer su
/// implementación real. `SessionController` es quien la implementa; este
/// fichero no importa `lib/state/` (la dependencia va en el sentido
/// contrario: es `SessionController` quien ya importa `lib/data/api/`).
abstract class SessionAuthenticator {
  /// El access token vigente en memoria, o `null` si no hay sesión.
  String? get accessToken;

  /// El refresh token vigente -- en memoria o en el almacén seguro, según
  /// "Remember this device" (`docs/specifications/m4-sessions.md` §8.3) --,
  /// o `null` si no hay ninguno.
  Future<String?> currentRefreshToken();

  /// Un refresco correcto entregó un par nuevo: hay que sustituir el access
  /// token en memoria y, si corresponde, el refresh token persistido.
  Future<void> onTokensRefreshed(RefreshResponse tokens);

  /// La sesión ha muerto de verdad: un `401 auth.session_revoked` en
  /// cualquier petición, o cualquier `401` al intentar refrescar (R-C5).
  /// Debe borrar la credencial guardada y volver al estado de "hace falta
  /// iniciar sesión"; no le corresponde navegar (eso es la pantalla, M4
  /// paso 8).
  Future<void> onSessionEnded();

  /// Igual que [onSessionEnded], pero el servidor dijo `auth.account_disabled`:
  /// el cierre vuelve al login con el texto de cuenta desactivada.
  Future<void> onAccountDisabled();
}
/// Fragmento de ruta que identifica la llamada de refresco
/// (`docs/specifications/m4-sessions.md` §7.2): frente a ella el
/// interceptor se aparta por completo (R-C4), sin adjuntar cabecera ni
/// entrar en el ciclo de refresco. Las demás rutas públicas de M4
/// (`/auth/login`, `/api/v1/server`) no llevan Bearer tampoco, pero nunca
/// devuelven `auth.token_expired`, así que no necesitan esta excepción.
const String _refreshPathMarker = '/api/v1/auth/refresh';

/// Marca en `RequestOptions.extra` que impide un segundo intento de
/// refresco para la misma petición (R-C3): sin ella, un servidor que
/// siguiera devolviendo `401` tras el reintento dispararía un refresco por
/// cada reintento, sin fin.
const String _retriedFlagKey = 'melora.session_interceptor.retried';

/// Marca en `RequestOptions.extra` con la época de sesión en que salió la
/// petición.
const String _sessionEpochKey = 'melora.session_interceptor.session_epoch';

/// Marca en `RequestOptions.extra` de una petición que puede recibir un `401`
/// sin cuerpo legible (cuerpo que no es JSON, o cancelación mientras se lee) y
/// donde eso es un fallo transitorio, no una sesión muerta: el canal de
/// eventos. El resto de peticiones sigue con R-C3.
const String unreadable401IsTransientKey =
    'melora.session_interceptor.unreadable_401_is_transient';

/// El interceptor deja esta marca en `err.requestOptions.extra` cuando ha dejado
/// pasar un `401` sin código por [unreadable401IsTransientKey]. Así quien
/// llama distingue ese caso de un `401` con código ya resuelto por el
/// interceptor, y puede contar los ilegibles seguidos: sin cuenta, un servidor
/// que siempre contesta así dejaría el canal reintentando para siempre.
const String unreadable401ObservedKey =
    'melora.session_interceptor.unreadable_401_observed';

/// Tope del cuerpo de un `401` leído en flujo: más allá no es un error de la
/// API y no se acumula en memoria.
const int kMaxErrorBodyBytes = 16 * 1024;

class SessionInterceptor extends Interceptor {
  SessionInterceptor({
    required Dio dio,
    required SessionAuthenticator authenticator,
    required AuthRepository authRepository,
    required String Function() currentServerUrl,
    int Function()? sessionEpoch,
  }) : _dio = dio,
       _authenticator = authenticator,
       _authRepository = authRepository,
       _currentServerUrl = currentServerUrl,
       _sessionEpoch = sessionEpoch;

  final Dio _dio;
  final SessionAuthenticator _authenticator;
  final AuthRepository _authRepository;

  /// El servidor de la sesión actual: a dónde refrescar y el único origen al
  /// que puede salir el Bearer.
  final String Function() _currentServerUrl;

  /// Época de sesión: sube al terminar una sesión y al abrir otra (así una
  /// petición lanzada entre las dos tampoco es de la que entra). No sube al
  /// rotar los tokens del mismo usuario. Se estampa
  /// en cada petición al salir; si al volver el `401` ya no es la actual, la
  /// petición era de otro usuario y su respuesta no puede refrescar, reintentar
  /// con el Bearer del usuario nuevo ni cerrar su sesión. Es una época y no una
  /// comparación de tokens porque un token rotado por el mismo usuario sí debe
  /// seguir reintentándose. `null` desactiva la comprobación.
  final int Function()? _sessionEpoch;

  /// El refresco compartido (R-C1, R-C2). Mientras no sea `null`, cualquier
  /// petición nueva y cualquier `401` por `auth.token_expired` se unen al
  /// mismo `Future` en vez de disparar otro `POST /auth/refresh`: "un
  /// `Future` reutilizado, no un gestor de concurrencia"
  /// (`docs/specifications/m4-sessions.md` §8.2).
  Future<RefreshResult>? _refreshInFlight;

  /// Época en que arrancó [_refreshInFlight]: sólo se unen a él las peticiones
  /// de esa misma época.
  int _refreshInFlightEpoch = 0;

  int _currentEpoch() => _sessionEpoch?.call() ?? 0;

  /// `false` si la petición salió en otra época que la actual. Una petición sin
  /// estampa (época desactivada) cuenta como actual.
  bool _isCurrentEpoch(RequestOptions options) {
    final Object? sentInEpoch = options.extra[_sessionEpochKey];
    return sentInEpoch is! int || sentInEpoch == _currentEpoch();
  }

  /// Los dos códigos que significan "este access token no sirve, pide otro".
  ///
  /// `auth.token_expired` es el obvio. `auth.token_invalid` costó una tarde
  /// del owner: **cada rotación sustituye el access token de la sesión**, así
  /// que una petición que ya iba de camino cuando otra refrescó llega con una
  /// credencial que no ha caducado pero **ya no existe**, y el servidor la
  /// llama inválida. Tratarlo como sesión muerta hacía que un toque en
  /// "cerrar esta sesión" borrara la credencial guardada y vaciara la lista
  /// **sin revocar nada**: el `DELETE` se rechazaba y no se reintentaba jamás.
  ///
  /// Desde aquí los dos casos piden lo mismo, y refrescar no tapa nada: si el
  /// refresh token tampoco vale, ese refresco devuelve `401` y la sesión se da
  /// por terminada por el camino correcto, que tiene su propia prueba.
  static const Set<String> _refreshableCodes = <String>{
    'auth.token_expired',
    'auth.token_invalid',
  };

  bool _isRefreshCall(RequestOptions options) =>
      options.path.contains(_refreshPathMarker);

  @override
  void onRequest(
    RequestOptions options,
    RequestInterceptorHandler handler,
  ) async {
    if (_isRefreshCall(options)) {
      // R-C4: la propia llamada de refresco es pública -- no lleva Bearer
      // -- y no puede esperarse a sí misma.
      handler.next(options);
      return;
    }

    // R-C2: una petición que empieza mientras hay un refresco en vuelo
    // espera a que termine, para no salir con un token que ya se sabe
    // caducado.
    //
    // La época se estampa **antes** de esperar: la petición es de quien la
    // lanzó, no de quien sea el usuario cuando el refresco termine. Se estampa
    // sólo si no la lleva ya: el reintento reutiliza las mismas opciones y debe
    // conservar la época de la petición original.
    final int Function()? epoch = _sessionEpoch;
    if (epoch != null) {
      options.extra.putIfAbsent(_sessionEpochKey, epoch);
    }
    // Sólo puede fallar en el reintento de `onError`: entre su comprobación y
    // este paso la sesión pudo cambiar, y una petición nueva siempre estampa la
    // época actual. Sin la URL en el mensaje: la de una carátula lleva ticket.
    if (!_isCurrentEpoch(options)) {
      handler.reject(
        DioException(
          requestOptions: options,
          type: DioExceptionType.cancel,
          message: 'La sesión cambió antes de reintentar esta petición.',
        ),
      );
      return;
    }
    final Object? stamped = options.extra[_sessionEpochKey];
    final int requestEpoch = stamped is int ? stamped : _currentEpoch();
    final Future<RefreshResult>? inFlight = _refreshInFlight;
    if (inFlight != null && _refreshInFlightEpoch == requestEpoch) {
      final RefreshResult outcome = await inFlight;
      if (!_isCurrentEpoch(options)) {
        handler.reject(
          DioException(
            requestOptions: options,
            type: DioExceptionType.cancel,
            message: 'La sesión cambió mientras esta petición esperaba.',
          ),
        );
        return;
      }
      if (outcome is RefreshSessionEnded) {
        // R-C5, segunda mitad: "las peticiones en cola fallan con un error de
        // dominio y **no** se reintentan". Antes seguían adelante: sin token
        // ya, salían anónimas, el servidor devolvía `401 auth.token_missing`
        // y cada una volvía a llamar a `onSessionEnded`, repitiendo el
        // borrado del almacén y la limpieza del estado una vez por petición.
        handler.reject(
          DioException(
            requestOptions: options,
            type: DioExceptionType.cancel,
            error: const RefreshSessionEnded(),
            message: 'La sesión terminó mientras esta petición esperaba.',
          ),
        );
        return;
      }
    }

    final String? token = _authenticator.accessToken;
    if (token == null) {
      // Un reintento trae ya la cabecera puesta: sin sesión no debe salir.
      options.headers.remove('Authorization');
      handler.next(options);
      return;
    }
    if (!_targetsCurrentServer(options)) {
      // Sin la URL en el mensaje: la de una carátula lleva un ticket. No se
      // envía anónima: otro servidor contestaría `401` y arrancaría el ciclo
      // de sesión por una petición que no era de esta sesión.
      handler.reject(
        DioException(
          requestOptions: options,
          type: DioExceptionType.cancel,
          message: 'Petición con sesión hacia un servidor distinto del actual.',
        ),
      );
      return;
    }
    options.headers['Authorization'] = 'Bearer $token';
    handler.next(options);
  }

  /// `options.uri` puede lanzar con una URL malformada y una excepción en un
  /// método asíncrono dejaría la petición colgada: cuenta como distinto.
  bool _targetsCurrentServer(RequestOptions options) {
    try {
      final Uri? server = Uri.tryParse(_currentServerUrl());
      if (server == null || server.host.isEmpty) return false;
      return isSameServerOrigin(options.uri, server);
    } on Object {
      return false;
    }
  }

  @override
  void onError(DioException err, ErrorInterceptorHandler handler) async {
    final RequestOptions options = err.requestOptions;

    if (_isRefreshCall(options)) {
      // R-C4: un `401` en la propia llamada de refresco no dispara otro
      // refresco. `AuthRepository.refresh` es quien lo traduce.
      handler.next(err);
      return;
    }

    final Response<dynamic>? errorResponse = err.response;
    if (errorResponse == null || errorResponse.statusCode != 401) {
      // Fallo de transporte -- sin respuesta -- o un error que no es de
      // sesión: no le corresponde a este interceptor decidir nada (R-C6).
      handler.next(err);
      return;
    }

    if (!_isCurrentEpoch(options)) {
      // La petición salió con la sesión de otro usuario: su 401 no habla de la
      // sesión actual (ni refresca, ni reintenta, ni la cierra).
      handler.next(err);
      return;
    }

    final bool alreadyRetried = options.extra[_retriedFlagKey] == true;
    final String? code = await _errorCode(errorResponse);
    if (!_isCurrentEpoch(options)) {
      // Leer el cuerpo puede ir a la red: la sesión pudo cambiar entretanto.
      handler.next(err);
      return;
    }
    if (code == null && options.extra[unreadable401IsTransientKey] == true) {
      options.extra[unreadable401ObservedKey] = true;
      handler.next(err);
      return;
    }
    if (code == accountDisabledCode) {
      // Definitivo como `session_revoked` (sin refresco), pero con su texto:
      // gana a un mensaje pendiente de `verifyThenEnd` porque es lo más
      // específico que el servidor puede decir.
      await _authenticator.onAccountDisabled();
      handler.next(err);
      return;
    }
    if (alreadyRetried || !_refreshableCodes.contains(code)) {
      // R-C3: como mucho un reintento por petición. Y un `401` que no habla
      // del access token -- `auth.session_revoked`, `auth.token_missing` --
      // es información definitiva: refrescar sería pedirle al servidor que
      // repita algo que ya ha contestado.
      await _authenticator.onSessionEnded();
      handler.next(err);
      return;
    }

    final RefreshResult outcome = await _refreshOnce();
    if (!_isCurrentEpoch(options)) {
      handler.next(err);
      return;
    }
    switch (outcome) {
      case RefreshSuccess(:final response):
        options.extra[_retriedFlagKey] = true;
        options.headers['Authorization'] = 'Bearer ${response.accessToken}';
        try {
          final Response<dynamic> retried = await _dio.fetch<dynamic>(options);
          handler.resolve(retried);
        } on DioException catch (retryError) {
          handler.next(retryError);
        }
      case RefreshSessionEnded():
        // `onSessionEnded` ya se llamó dentro de `_performRefresh`: aquí
        // solo queda dejar que la petición original falle.
        handler.next(err);
      case RefreshUnavailable():
        // R-C6: sin `401` de por medio, la sesión sigue viva y el refresh
        // token se conserva. La petición original se marca inalcanzable --
        // sin `response` --, igual que cualquier otro fallo de transporte
        // de la app, para que el repositorio que la hizo la traduzca con su
        // criterio habitual de "sin respuesta = inalcanzable".
        handler.next(
          DioException.connectionError(
            requestOptions: options,
            reason: 'auth.refresh_unavailable',
          ),
        );
    }
  }

  /// Refresco proactivo para quien no espera a un `401` (el canal de eventos,
  /// antes de que caduque su token). Es la misma entrada compartida que usan
  /// los `401`: si ya hay un refresco en vuelo se une a el (R-C1).
  Future<RefreshResult> refreshNow() => _refreshOnce();

  Future<RefreshResult> _refreshOnce() {
    final int epoch = _currentEpoch();
    final Future<RefreshResult>? existing = _refreshInFlight;
    if (existing != null && _refreshInFlightEpoch == epoch) {
      return existing;
    }
    // Un refresco de otra época sigue su curso pero ya no es de nadie: no se
    // une a él y, al terminar, no borra el que lo sustituyó.
    late final Future<RefreshResult> started;
    started = _performRefresh(epoch).whenComplete(() {
      if (identical(_refreshInFlight, started)) {
        _refreshInFlight = null;
      }
    });
    _refreshInFlight = started;
    _refreshInFlightEpoch = epoch;
    return started;
  }

  /// Si la época cambia mientras se espera, el refresco era de otro usuario:
  /// no escribe sus tokens ni cierra la sesión actual. Devuelve
  /// [RefreshUnavailable] -- ni éxito ni cierre -- para no ampliar el conjunto
  /// cerrado que consume `SessionController`.
  Future<RefreshResult> _performRefresh(int epoch) async {
    final String baseUrl = _currentServerUrl();
    if (baseUrl.isEmpty) {
      // Sin servidor conectado no hay a dónde refrescar. Antes se lanzaba la
      // petición contra una ruta relativa sin `baseUrl`, que falla igual pero
      // de forma confusa y después de salir a la red. Esto no es una sesión
      // muerta: no se toca la credencial guardada.
      return const RefreshUnavailable();
    }

    final String? refreshToken = await _authenticator.currentRefreshToken();
    if (epoch != _currentEpoch()) {
      return const RefreshUnavailable();
    }
    if (refreshToken == null) {
      // Sin refresh token no hay nada que intentar: la sesión ya está
      // muerta en la práctica.
      await _authenticator.onSessionEnded();
      return const RefreshSessionEnded();
    }

    final RefreshResult result = await _authRepository.refresh(
      baseUrl: baseUrl,
      refreshToken: refreshToken,
    );
    if (epoch != _currentEpoch()) {
      return const RefreshUnavailable();
    }
    switch (result) {
      case RefreshSuccess(:final response):
        await _authenticator.onTokensRefreshed(response);
      case RefreshSessionEnded(:final isAccountDisabled):
        if (isAccountDisabled) {
          await _authenticator.onAccountDisabled();
        } else {
          await _authenticator.onSessionEnded();
        }
      case RefreshUnavailable():
        break;
    }
    return result;
  }

  Future<String?> _errorCode(Response<dynamic> response) async {
    Object? data = response.data;
    if (data is ResponseBody) {
      // Una peticion con `ResponseType.stream` (el canal de eventos) no pasa por
      // el transformador: el cuerpo del `401` llega sin decodificar. Sin esto
      // el codigo seria `null` y un token caducado se tomaria por sesion muerta.
      data = await _decodeErrorBody(data);
    }
    if (data is Map<String, dynamic>) {
      final Object? code = data['code'];
      if (code is String) {
        return code;
      }
    }
    return null;
  }

  Future<Object?> _decodeErrorBody(ResponseBody body) async {
    try {
      final List<int> bytes = <int>[];
      await for (final List<int> chunk in body.stream) {
        bytes.addAll(chunk);
        if (bytes.length > kMaxErrorBodyBytes) {
          return null;
        }
      }
      return jsonDecode(utf8.decode(bytes));
    } on Object {
      return null;
    }
  }
}
