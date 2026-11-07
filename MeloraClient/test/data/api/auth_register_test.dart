// M24a-3 C4: `DioAuthRepository.register` traduce `POST /auth/register`
// (`docs/specifications/m24a-users.md` §4.3) con el doble del transporte de
// `dio`. El `200` tiene la forma del login.

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/register_result.dart';

class _Adapter implements HttpClientAdapter {
  _Adapter(this.status, this.body, {this.headers = const {}});

  final int status;
  final Map<String, dynamic> body;
  final Map<String, List<String>> headers;
  RequestOptions? last;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    last = options;
    return ResponseBody.fromString(
      jsonEncode(body),
      status,
      headers: {
        Headers.contentTypeHeader: <String>['application/json'],
        ...headers,
      },
    );
  }
}

const Map<String, dynamic> _loginShape = <String, dynamic>{
  'access_token': 'AbCdEf0123456789-access-token',
  'token_type': 'Bearer',
  'expires_in': 900,
  'refresh_token': '0f1c2d3e.AbCdEf0123456789-refresh-secret',
  'refresh_expires_in': 7776000,
  'session_id': '0f1c2d3e-session',
  'user': <String, dynamic>{
    'id': '9a8b7c6d-user',
    'username': 'ana',
    'display_name': 'ana',
  },
};

Future<RegisterResult> _register(_Adapter adapter) {
  final Dio dio = Dio()..httpClientAdapter = adapter;
  return DioAuthRepository(dio).register(
    baseUrl: 'https://music.melora.io/',
    code: 'CODE',
    username: 'ana',
    password: 'secret-pass-1',
    rememberDevice: true,
    deviceName: 'Pixel',
    platform: 'android',
    deviceId: 'dev-1',
  );
}

void main() {
  test(
    '200 con la forma del login: RegisterSuccess y cuerpo enviado',
    () async {
      final _Adapter adapter = _Adapter(200, _loginShape);

      final RegisterResult result = await _register(adapter);

      expect(result, isA<RegisterSuccess>());
      expect((result as RegisterSuccess).response.user.username, 'ana');
      expect(
        adapter.last!.path,
        'https://music.melora.io/api/v1/auth/register',
      );
      expect(adapter.last!.data, <String, dynamic>{
        'code': 'CODE',
        'username': 'ana',
        'password': 'secret-pass-1',
        'remember_device': true,
        'device_id': 'dev-1',
        'device_name': 'Pixel',
        'platform': 'android',
      });
    },
  );

  test('200 con forma rota: fallo reintentable, nunca éxito', () async {
    final RegisterResult result = await _register(
      _Adapter(200, <String, dynamic>{'access_token': 'x'}),
    );

    expect(result, isA<RegisterFailure>());
  });

  for (final (int status, String code, Matcher matcher)
      in <(int, String, Matcher)>[
        (400, 'auth.invitation_invalid', isA<RegisterInvitationInvalid>()),
        (400, 'auth.username_invalid', isA<RegisterUsernameInvalid>()),
        (409, 'auth.username_taken', isA<RegisterUsernameTaken>()),
        (503, 'journal.unavailable', isA<RegisterUnavailable>()),
        (500, 'internal_error', isA<RegisterFailure>()),
      ]) {
    test('$status $code', () async {
      final RegisterResult result = await _register(
        _Adapter(status, <String, dynamic>{'code': code}),
      );

      expect(result, matcher);
    });
  }

  test('400 auth.password_policy conserva el detail del servidor', () async {
    final RegisterResult result = await _register(
      _Adapter(400, <String, dynamic>{
        'code': 'auth.password_policy',
        'detail': 'Use 10-256 characters.',
      }),
    );

    expect(result, isA<RegisterPasswordPolicy>());
    expect(
      (result as RegisterPasswordPolicy).message,
      'Use 10-256 characters.',
    );
  });

  test('429 conserva el Retry-After', () async {
    final RegisterResult result = await _register(
      _Adapter(
        429,
        <String, dynamic>{'code': 'rate_limited'},
        headers: <String, List<String>>{
          'retry-after': <String>['17'],
        },
      ),
    );

    expect(
      (result as RegisterRateLimited).retryAfter,
      const Duration(seconds: 17),
    );
  });
}
