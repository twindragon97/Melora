// Pruebas de `DioAuthRepository`: traduce HTTP a `LoginResult`
// (`docs/specifications/m3-login.md` §3 y §6.1, ADR-0016). Usa un doble del
// transporte (`HttpClientAdapter` de `dio`, no un servidor real): cada caso
// simula directamente lo que el servidor respondería, así que ninguna de
// estas pruebas depende de que haya un servidor levantado.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/session_management_result.dart';

/// Doble del transporte de `dio`: nunca abre un socket de verdad. Cada
/// prueba decide qué responde (o qué excepción lanza) para una petición, y
/// guarda el cuerpo enviado para las pruebas que verifican qué viajó.
class _FakeAdapter implements HttpClientAdapter {
  _FakeAdapter(this._handler);

  final FutureOr<ResponseBody> Function(RequestOptions options) _handler;

  RequestOptions? lastRequest;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    lastRequest = options;
    return _handler(options);
  }

  @override
  void close({bool force = false}) {}
}

ResponseBody _jsonResponse(
  int statusCode,
  Map<String, dynamic> body, {
  Map<String, List<String>>? headers,
}) {
  return ResponseBody.fromString(
    jsonEncode(body),
    statusCode,
    headers: <String, List<String>>{
      Headers.contentTypeHeader: <String>['application/problem+json'],
      ...?headers,
    },
  );
}

Map<String, dynamic> _validLoginBody({
  String accessToken = 'AbCdEf0123456789-access-token',
  String tokenType = 'Bearer',
  int expiresIn = 900,
  String sessionId = '0f1c2d3e-session',
  String userId = '9a8b7c6d-user',
  String username = 'test_user',
  String displayName = 'test_user',
  // M4: el contrato del login creció con el par de renovación, y
  // `isWellFormed` los exige. Sin ellos, este cuerpo deja de ser un login
  // válido -- que es exactamente lo que esta comprobación debe detectar.
  String refreshToken = '0f1c2d3e.AbCdEf0123456789-refresh-secret',
  int refreshExpiresIn = 7776000,
}) {
  return <String, dynamic>{
    'access_token': accessToken,
    'token_type': tokenType,
    'expires_in': expiresIn,
    'refresh_token': refreshToken,
    'refresh_expires_in': refreshExpiresIn,
    'session_id': sessionId,
    'user': <String, dynamic>{
      'id': userId,
      'username': username,
      'display_name': displayName,
    },
  };
}

DioAuthRepository _repositoryWith(_FakeAdapter adapter) {
  final Dio dio = createMeloraDio(platformName: 'windows');
  dio.httpClientAdapter = adapter;
  return DioAuthRepository(dio);
}

Future<LoginResult> _login(
  DioAuthRepository repository, {
  String username = 'test_user',
  String password = 'correct horse battery staple',
}) {
  return repository.login(
    baseUrl: 'https://music.melora.io',
    username: username,
    password: password,
    rememberDevice: true,
  );
}

void main() {
  group('tabla de m3-login.md §6.1: los seis resultados', () {
    test('200 con el contrato completo: LoginSuccess', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, _validLoginBody()),
      );
      final LoginResult result = await _login(_repositoryWith(adapter));

      expect(result, isA<LoginSuccess>());
      final LoginSuccess success = result as LoginSuccess;
      expect(success.response.accessToken, 'AbCdEf0123456789-access-token');
      expect(success.response.tokenType, 'Bearer');
      expect(success.response.expiresInSeconds, 900);
      expect(success.response.sessionId, '0f1c2d3e-session');
      expect(success.response.user.id, '9a8b7c6d-user');
      expect(success.response.user.username, 'test_user');
      expect(success.response.user.displayName, 'test_user');
    });

    test(
      '401 auth.invalid_credentials: LoginInvalidCredentials, sin '
      'distinguir usuario inexistente de contraseña incorrecta (§3.4 R1)',
      () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(401, <String, dynamic>{
            'type': 'about:blank',
            'title': 'Credenciales incorrectas',
            'status': 401,
            'detail': 'El nombre de usuario o la contraseña no son correctos.',
            'code': 'auth.invalid_credentials',
            'request_id': 'req-1',
          }),
        );
        final LoginResult result = await _login(_repositoryWith(adapter));

        expect(result, isA<LoginInvalidCredentials>());
      },
    );

    test('429 rate_limited: LoginRateLimited con el Retry-After', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(
          429,
          <String, dynamic>{
            'type': 'about:blank',
            'title': 'Demasiadas peticiones',
            'status': 429,
            'detail': 'Inténtalo en un momento.',
            'code': 'rate_limited',
            'request_id': 'req-2',
          },
          headers: <String, List<String>>{
            'retry-after': <String>['12'],
          },
        ),
      );
      final LoginResult result = await _login(_repositoryWith(adapter));

      expect(result, isA<LoginRateLimited>());
      expect(
        (result as LoginRateLimited).retryAfter,
        const Duration(seconds: 12),
      );
    });

    test('429 rate_limited sin Retry-After interpretable: cae al valor por '
        'defecto en vez de lanzar', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(429, <String, dynamic>{
          'type': 'about:blank',
          'title': 'Demasiadas peticiones',
          'status': 429,
          'detail': 'Inténtalo en un momento.',
          'code': 'rate_limited',
          'request_id': 'req-2b',
        }),
      );
      final LoginResult result = await _login(_repositoryWith(adapter));

      expect(result, isA<LoginRateLimited>());
      expect((result as LoginRateLimited).retryAfter, kDefaultLoginRetryAfter);
    });

    test(
      '426 client.too_old: LoginClientTooOld con la versión mínima',
      () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(426, <String, dynamic>{
            'type': 'about:blank',
            'title': 'Cliente desactualizado',
            'status': 426,
            'detail': 'Actualiza el cliente.',
            'code': 'client.too_old',
            'request_id': 'req-3',
            'minimum_client_version': '5.0.0',
          }),
        );
        final LoginResult result = await _login(_repositoryWith(adapter));

        expect(result, isA<LoginClientTooOld>());
        expect((result as LoginClientTooOld).minimumClientVersion, '5.0.0');
      },
    );

    test('503 unavailable: LoginServerError, nunca un 401 que mentiría '
        'sobre la credencial (§3.3)', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(503, <String, dynamic>{
          'type': 'about:blank',
          'title': 'Servicio no disponible',
          'status': 503,
          'detail': 'La base de datos no responde.',
          'code': 'unavailable',
          'request_id': 'req-4',
        }),
      );
      final LoginResult result = await _login(_repositoryWith(adapter));

      expect(result, isA<LoginServerError>());
    });

    test(
      '422 validation_error: LoginServerError, no un cubo inventado',
      () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(422, <String, dynamic>{
            'type': 'about:blank',
            'title': 'Cuerpo inválido',
            'status': 422,
            'detail': 'password: longitud fuera de rango.',
            'code': 'validation_error',
            'request_id': 'req-5',
          }),
        );
        final LoginResult result = await _login(_repositoryWith(adapter));

        expect(result, isA<LoginServerError>());
      },
    );

    test('5xx sin problem+json interpretable: LoginServerError, nunca un '
        'éxito silencioso (ADR-0016 punto 4)', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => ResponseBody.fromString(
          'internal server error',
          500,
          headers: <String, List<String>>{
            Headers.contentTypeHeader: <String>['text/plain'],
          },
        ),
      );
      final LoginResult result = await _login(_repositoryWith(adapter));

      expect(result, isA<LoginServerError>());
    });

    test('200 cuyo cuerpo no encaja con el contrato (sin access_token): '
        'LoginServerError, no un LoginSuccess a medias', () async {
      final Map<String, dynamic> incomplete = _validLoginBody()
        ..remove('access_token');
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, incomplete),
      );
      final LoginResult result = await _login(_repositoryWith(adapter));

      expect(result, isA<LoginServerError>());
    });

    test('200 sin expires_in: LoginServerError, no un LoginSuccess con TTL '
        'cero (B6, revisión M3)', () async {
      final Map<String, dynamic> incomplete = _validLoginBody()
        ..remove('expires_in');
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, incomplete),
      );
      final LoginResult result = await _login(_repositoryWith(adapter));

      // Antes de B6, `isWellFormed` no comprobaba `expires_in`: un `200` sin
      // ese campo pasaba como bien formado y producía
      // `AuthTokens(expiresIn: Duration.zero)`, una sesión caducada desde el
      // instante en que nace.
      expect(result, isA<LoginServerError>());
    });

    test(
      '200 que no es un objeto JSON en absoluto: LoginServerError',
      () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => ResponseBody.fromString(
            '"just a string, not an object"',
            200,
            headers: <String, List<String>>{
              Headers.contentTypeHeader: <String>['application/json'],
            },
          ),
        );
        final LoginResult result = await _login(_repositoryWith(adapter));

        expect(result, isA<LoginServerError>());
      },
    );

    test('sin conexión: LoginUnreachable', () async {
      final _FakeAdapter adapter = _FakeAdapter((RequestOptions options) {
        throw DioException.connectionError(
          requestOptions: options,
          reason: 'Failed host lookup',
        );
      });
      final LoginResult result = await _login(_repositoryWith(adapter));

      expect(result, isA<LoginUnreachable>());
    });

    test('tiempo de espera agotado: LoginUnreachable', () async {
      final _FakeAdapter adapter = _FakeAdapter((RequestOptions options) {
        throw DioException(
          requestOptions: options,
          type: DioExceptionType.connectionTimeout,
        );
      });
      final LoginResult result = await _login(_repositoryWith(adapter));

      expect(result, isA<LoginUnreachable>());
    });
  });

  group('B1 (patrón de M2): un campo conocido con el tipo equivocado no '
      'lanza, cae al valor por defecto', () {
    test(
      'expires_in como texto no rompe el parseo, y ya no pasa como bien '
      'formado (B6, revisión M3): LoginServerError, no una excepción',
      () async {
        final Map<String, dynamic> body = _validLoginBody()
          ..['expires_in'] = 'nine hundred';
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(200, body),
        );
        final LoginResult result = await _login(_repositoryWith(adapter));

        // `expires_in` cae a 0 (no lanza), y `isWellFormed` exige > 0 (B6):
        // una sesión sin TTL interpretable no es un login válido, aunque el
        // resto de campos sí lo sean.
        expect(result, isA<LoginServerError>());
      },
    );

    test(
      'user que no es un objeto: LoginServerError, no una excepción',
      () async {
        final Map<String, dynamic> body = _validLoginBody()..['user'] = 'joel';
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(200, body),
        );
        final LoginResult result = await _login(_repositoryWith(adapter));

        expect(result, isA<LoginServerError>());
      },
    );
  });

  group('la contraseña nunca viaja fuera del cuerpo de la petición', () {
    test('no aparece en ninguna cabecera ni en la URL', () async {
      const String secretPassword = 'a-very-secret-password-123';
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, _validLoginBody()),
      );
      final DioAuthRepository repository = _repositoryWith(adapter);

      await _login(repository, password: secretPassword);

      final RequestOptions? request = adapter.lastRequest;
      expect(request, isNotNull);
      expect(request!.uri.toString(), isNot(contains(secretPassword)));
      expect(request.headers.values.join(' '), isNot(contains(secretPassword)));
      // Sí viaja en el cuerpo (`docs/specifications/m3-login.md` §3.1): eso
      // es la petición HTTP en sí, no una fuga.
      expect(request.data, isA<Map<String, dynamic>>());
      expect(
        (request.data as Map<String, dynamic>)['password'],
        secretPassword,
      );
    });
  });

  // M13 §9: el cliente llamaba a `/me/downloads` sin `/api/v1`, el servidor
  // respondía su 404 de enrutado, y ninguna prueba lo detectaba porque nunca
  // se afirmaba la ruta completa -- solo el resultado de dominio que el doble
  // ya había decidido devolver. Las rutas de abajo son las del servidor,
  // repartidas en cuatro routers (`routes/auth.py`, `routes/refresh.py`,
  // `routes/sessions.py`, `routes/me.py`), no una lectura de este repositorio.
  group('M13 §9: cada petición de auth lleva su ruta completa con /api/v1', () {
    test('login: POST /api/v1/auth/login con el cuerpo esperado', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, _validLoginBody()),
      );
      await _login(_repositoryWith(adapter));

      final RequestOptions? request = adapter.lastRequest;
      expect(request, isNotNull);
      expect(request!.method, 'POST');
      expect(
        request.uri.toString(),
        'https://music.melora.io/api/v1/auth/login',
      );
      // Solo se afirman las claves del cuerpo, nunca el valor de la
      // contraseña (es un valor de prueba fijo del propio fichero, no una
      // contraseña real, y de todos modos no se repite en ningún informe).
      final Map<String, dynamic> body = request.data as Map<String, dynamic>;
      expect(
        body.keys.toSet(),
        <String>{'username', 'password', 'remember_device'},
      );
      expect(body['username'], 'test_user');
      expect(body['remember_device'], isTrue);
    });

    test(
      'refresh: POST /api/v1/auth/refresh con refresh_token en el cuerpo',
      () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(200, <String, dynamic>{}),
        );
        final DioAuthRepository repository = _repositoryWith(adapter);

        await repository.refresh(
          baseUrl: 'https://music.melora.io',
          refreshToken: 'a-refresh-token-value',
        );

        final RequestOptions? request = adapter.lastRequest;
        expect(request, isNotNull);
        expect(request!.method, 'POST');
        expect(
          request.uri.toString(),
          'https://music.melora.io/api/v1/auth/refresh',
        );
        expect(request.data, <String, dynamic>{
          'refresh_token': 'a-refresh-token-value',
        });
      },
    );

    test('logout: POST /api/v1/auth/logout', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, <String, dynamic>{}),
      );
      final DioAuthRepository repository = _repositoryWith(adapter);

      await repository.logout(baseUrl: 'https://music.melora.io');

      final RequestOptions? request = adapter.lastRequest;
      expect(request, isNotNull);
      expect(request!.method, 'POST');
      expect(
        request.uri.toString(),
        'https://music.melora.io/api/v1/auth/logout',
      );
    });

    test('bootstrap: GET /api/v1/me/bootstrap', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, <String, dynamic>{}),
      );
      final DioAuthRepository repository = _repositoryWith(adapter);

      await repository.bootstrap(baseUrl: 'https://music.melora.io');

      final RequestOptions? request = adapter.lastRequest;
      expect(request, isNotNull);
      expect(request!.method, 'GET');
      expect(
        request.uri.toString(),
        'https://music.melora.io/api/v1/me/bootstrap',
      );
    });

    test('listSessions: GET /api/v1/me/sessions', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, <String, dynamic>{}),
      );
      final DioAuthRepository repository = _repositoryWith(adapter);

      await repository.listSessions(baseUrl: 'https://music.melora.io');

      final RequestOptions? request = adapter.lastRequest;
      expect(request, isNotNull);
      expect(request!.method, 'GET');
      expect(
        request.uri.toString(),
        'https://music.melora.io/api/v1/me/sessions',
      );
    });

    test(
      'revokeSession: DELETE /api/v1/me/sessions/{session_id}',
      () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(200, <String, dynamic>{}),
        );
        final DioAuthRepository repository = _repositoryWith(adapter);

        await repository.revokeSession(
          baseUrl: 'https://music.melora.io',
          sessionId: '0f1c2d3e-session',
        );

        final RequestOptions? request = adapter.lastRequest;
        expect(request, isNotNull);
        expect(request!.method, 'DELETE');
        expect(
          request.uri.toString(),
          'https://music.melora.io/api/v1/me/sessions/0f1c2d3e-session',
        );
      },
    );

    test(
      'revokeSessions: POST /api/v1/me/sessions/revoke con el scope en el '
      'cuerpo',
      () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(200, <String, dynamic>{'revoked_count': 2}),
        );
        final DioAuthRepository repository = _repositoryWith(adapter);

        await repository.revokeSessions(
          baseUrl: 'https://music.melora.io',
          scope: SessionRevokeScope.others,
        );

        final RequestOptions? request = adapter.lastRequest;
        expect(request, isNotNull);
        expect(request!.method, 'POST');
        expect(
          request.uri.toString(),
          'https://music.melora.io/api/v1/me/sessions/revoke',
        );
        expect(request.data, <String, dynamic>{'scope': 'others'});
      },
    );
  });
}
