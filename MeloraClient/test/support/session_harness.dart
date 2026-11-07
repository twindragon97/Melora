// Arnés de pruebas de sesión (M29 P0, `docs/specifications/m29-session-hardening.md`
// §5): `SessionController`, `SessionInterceptor` y `DioAuthRepository`
// **reales**, sobre `Dio` reales cuyo transporte es un adaptador en memoria.
// Nada sale a la red. Los fallos de M22 estaban en la costura entre
// controlador e interceptor, que los dobles de `FakeAuthRepository` no ven.
//
// Sin `Dio` real contra red y sin `Dio` real dentro de `testWidgets` (cuelga
// `flutter test`): usar con `test(...)`.
//
// Qué hace el servidor de mentira por defecto (cambiable con [onRequest]):
//  * `POST /auth/login`: entra como el `username` recibido, con
//    `access-<user>` y `refresh-<user>`.
//  * `POST /auth/refresh`: entrega `access-<user>-r<n>` y `refresh-<user>-r<n>`.
//  * `GET /me/bootstrap`: el usuario que hizo login.
//  * `GET /me/sessions`: lista vacía. `POST /auth/logout`: 200.
//  * cualquier otra ruta: 200 `{"ok": true}`.
//  * una petición con un access token de [expiredAccessTokens]:
//    `401 auth.token_expired`.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/state/artwork_providers.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import 'fake_handshake_repository.dart';
import 'fake_lastfm_repository.dart';
import 'fake_token_store.dart';
import 'realtime_fakes.dart' show StoppedRealtimeChannel;

const String kHarnessServerUrl = 'https://harness.example';

/// Lo que el adaptador vio salir, ya con las cabeceras que dejó el interceptor.
class RecordedRequest {
  RecordedRequest({
    required this.uri,
    required this.method,
    required this.authorization,
  });

  final Uri uri;
  final String method;
  final String? authorization;

  bool get hasBearer => authorization?.startsWith('Bearer ') ?? false;

  /// El token sin el prefijo `Bearer `, o `null` si no llevaba.
  String? get bearerToken =>
      hasBearer ? authorization!.substring('Bearer '.length) : null;

  String get path => uri.path;

  @override
  String toString() => '$method ${uri.path} auth=$authorization';
}

/// Una petición retenida en el transporte hasta que alguien la suelta.
class HeldRequest {
  HeldRequest._(this._matches);

  final bool Function(RequestOptions options) _matches;
  final Completer<void> _entered = Completer<void>();
  final Completer<ResponseBody?> _release = Completer<ResponseBody?>();
  bool _claimed = false;

  /// Se completa cuando la petición ya llegó al transporte y está retenida.
  Future<void> get entered => _entered.future;

  /// Suelta la petición con [body], o con la respuesta por defecto del
  /// servidor de mentira calculada **en este momento** si es `null`.
  void release([ResponseBody? body]) => _release.complete(body);
}

class SessionHarness {
  SessionHarness({
    TokenStore? tokenStore,
    this.serverUrl = kHarnessServerUrl,
    Future<HandshakeResult> Function(String baseUrl)? handshakeHandler,
    RealtimeChannelController Function()? channelFactory,
  }) : tokenStore = tokenStore ?? FakeTokenStore() {
    final Dio sessionDio = createMeloraDio(platformName: 'windows')
      ..httpClientAdapter = _RecordingAdapter(this);
    final Dio loginDio = createMeloraDio(platformName: 'windows')
      ..httpClientAdapter = _RecordingAdapter(this);
    container = ProviderContainer(
      overrides: <Override>[
        realtimeChannelControllerProvider.overrideWith(
          channelFactory ?? StoppedRealtimeChannel.new,
        ),
        lastFmRepositoryProvider.overrideWithValue(
          FakeLastFmRepository()
            ..onStatus = () async =>
                const LastFmSuccess<LastFmStatus>(lastFmLinkedStatus),
        ),
        handshakeRepositoryProvider.overrideWithValue(
          FakeHandshakeRepository(
            handshakeHandler ?? alwaysSucceedingHandshakeHandler,
          ),
        ),
        artworkCacheClearerProvider.overrideWithValue(() async {}),
        sessionDioProvider.overrideWithValue(sessionDio),
        loginDioProvider.overrideWithValue(loginDio),
        tokenStoreProvider.overrideWithValue(this.tokenStore),
        // `authRepositoryProvider` **no** se sustituye: es `DioAuthRepository`.
      ],
    );
  }

  final String serverUrl;
  final TokenStore tokenStore;
  late final ProviderContainer container;

  /// Cada petición que llegó al transporte, en orden de llegada.
  final List<RecordedRequest> requests = <RecordedRequest>[];

  /// Access tokens que el servidor de mentira rechaza con `auth.token_expired`.
  final Set<String> expiredAccessTokens = <String>{};

  /// Sustituye la respuesta por defecto. Devolver `null` cae al servidor de
  /// mentira.
  FutureOr<ResponseBody?> Function(RequestOptions options)? onRequest;

  final List<HeldRequest> _holds = <HeldRequest>[];
  String _loggedInUser = 'nobody';
  int _refreshCount = 0;

  SessionController get controller =>
      container.read(sessionControllerProvider.notifier);
  SessionState get state => container.read(sessionControllerProvider);

  /// Peticiones a [path] (coincidencia por sufijo de ruta).
  List<RecordedRequest> requestsTo(String path) => requests
      .where((RecordedRequest request) => request.path.endsWith(path))
      .toList();

  Future<void> connect() => controller.connect(serverUrl);

  /// `connect` y login como [username]. Devuelve el resultado del login.
  Future<LoginResult> signIn(
    String username, {
    bool rememberDevice = false,
  }) async {
    await connect();
    return controller.signIn(
      username: username,
      password: 'irrelevant-password',
      rememberDevice: rememberDevice,
    );
  }

  /// Petición protegida (`GET /api/v1/me/probe`) por el `Dio` de sesión.
  /// Devuelve el código de estado o lanza [DioException].
  Future<int?> probe([String path = '/api/v1/me/probe']) async {
    final Response<dynamic> response = await container
        .read(sessionDioProvider)
        .get<dynamic>('$serverUrl$path');
    return response.statusCode;
  }

  /// Retiene la próxima petición que cumpla [matches] hasta `release`.
  HeldRequest hold(bool Function(RequestOptions options) matches) {
    final HeldRequest held = HeldRequest._(matches);
    _holds.add(held);
    return held;
  }

  /// Retiene la próxima petición cuya ruta termine en [pathSuffix].
  HeldRequest holdPath(String pathSuffix) =>
      hold((RequestOptions options) => options.uri.path.endsWith(pathSuffix));

  void dispose() => container.dispose();

  // ---- servidor de mentira ------------------------------------------------

  Future<ResponseBody> _handle(RequestOptions options) async {
    requests.add(
      RecordedRequest(
        uri: options.uri,
        method: options.method,
        authorization: options.headers['Authorization']?.toString(),
      ),
    );
    for (final HeldRequest held in _holds) {
      if (!held._claimed && held._matches(options)) {
        held._claimed = true;
        held._entered.complete();
        final ResponseBody? released = await held._release.future;
        return released ?? await _respond(options);
      }
    }
    return _respond(options);
  }

  Future<ResponseBody> _respond(RequestOptions options) async {
    final ResponseBody? custom = await onRequest?.call(options);
    return custom ?? _defaultServer(options);
  }

  ResponseBody _defaultServer(RequestOptions options) {
    final String path = options.uri.path;
    if (path.endsWith('/api/v1/auth/login')) {
      final Object? data = options.data;
      final String user = data is Map ? '${data['username']}' : 'joel';
      _loggedInUser = user;
      return jsonBody(<String, dynamic>{
        'access_token': 'access-$user',
        'token_type': 'Bearer',
        'expires_in': 900,
        'session_id': 'session-$user',
        'user': <String, dynamic>{
          'id': 'user-$user',
          'username': user,
          'display_name': user,
        },
        'refresh_token': 'refresh-$user',
        'refresh_expires_in': 7776000,
      });
    }
    if (path.endsWith('/api/v1/auth/refresh')) {
      _refreshCount++;
      return jsonBody(<String, dynamic>{
        'access_token': 'access-$_loggedInUser-r$_refreshCount',
        'token_type': 'Bearer',
        'expires_in': 900,
        'refresh_token': 'refresh-$_loggedInUser-r$_refreshCount',
        'refresh_expires_in': 7776000,
        'session_id': 'session-$_loggedInUser',
      });
    }
    final String? authorization = options.headers['Authorization']?.toString();
    if (authorization != null &&
        expiredAccessTokens.contains(
          authorization.replaceFirst('Bearer ', ''),
        )) {
      return tokenExpired401();
    }
    if (path.endsWith('/api/v1/me/bootstrap')) {
      return jsonBody(<String, dynamic>{
        'user': <String, dynamic>{
          'id': 'user-$_loggedInUser',
          'username': _loggedInUser,
          'display_name': _loggedInUser,
          'email': '$_loggedInUser@example.test',
          'role': 'listener',
          'created_at': '2026-01-01T00:00:00Z',
        },
        'permissions': <String>[],
        'permissions_version': 1,
        'server_features': <String>[],
      });
    }
    if (path.endsWith('/api/v1/me/sessions')) {
      return jsonBody(<String, dynamic>{'items': <dynamic>[]});
    }
    return jsonBody(<String, dynamic>{'ok': true});
  }
}

ResponseBody jsonBody(Map<String, dynamic> body, {int status = 200}) =>
    ResponseBody.fromString(
      jsonEncode(body),
      status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );

ResponseBody tokenExpired401() => ResponseBody.fromString(
  jsonEncode(<String, dynamic>{
    'type': 'about:blank',
    'title': 'unauthorized',
    'status': 401,
    'detail': 'irrelevant',
    'code': 'auth.token_expired',
    'request_id': 'req-harness',
  }),
  401,
  headers: <String, List<String>>{
    Headers.contentTypeHeader: <String>['application/problem+json'],
  },
);

class _RecordingAdapter implements HttpClientAdapter {
  _RecordingAdapter(this._harness);

  final SessionHarness _harness;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) => _harness._handle(options);

  @override
  void close({bool force = false}) {}
}
