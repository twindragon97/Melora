// M29 P5 (`docs/specifications/m29-session-hardening.md` §3.1 paso 3, §5 EP-*):
// `onRequest` rechaza una petición cuya estampa de época ya no es la actual.
// Sólo la alcanza el reintento de `onError`.

import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/refresh_response.dart';
import 'package:melora_client/data/api/session_interceptor.dart';

import '../../support/session_harness.dart';

const String _server = 'https://music.melora.io';
const String _protected = '$_server/api/v1/protected/resource';

class _Authenticator implements SessionAuthenticator {
  String? _access = 'expired-access';
  String? _refresh = 'valid-refresh';
  int endedCalls = 0;

  @override
  String? get accessToken => _access;

  @override
  Future<String?> currentRefreshToken() async => _refresh;

  @override
  Future<void> onTokensRefreshed(RefreshResponse tokens) async {
    _access = tokens.accessToken;
    _refresh = tokens.refreshToken;
  }

  @override
  Future<void> onSessionEnded() async {
    endedCalls++;
    _access = null;
    _refresh = null;
  }

  @override
  Future<void> onAccountDisabled() => onSessionEnded();
}

class _Adapter implements HttpClientAdapter {
  final List<String?> sentAuthorization = <String?>[];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<dynamic>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    sentAuthorization.add(options.headers['Authorization'] as String?);
    if (options.path.contains('/auth/refresh')) {
      return jsonBody(<String, dynamic>{
        'access_token': 'rotated-access',
        'token_type': 'Bearer',
        'expires_in': 900,
        'refresh_token': 'rotated-refresh',
        'refresh_expires_in': 7776000,
        'session_id': 's',
      });
    }
    if (options.headers['Authorization'] == 'Bearer expired-access') {
      return tokenExpired401();
    }
    return jsonBody(<String, dynamic>{'ok': true});
  }

  @override
  void close({bool force = false}) {}
}

/// Se coloca **antes** del interceptor de sesión: cuando el reintento ya lleva
/// el token rotado cambia la época, que es el hueco entre la comprobación de
/// `onError` y el paso por `onRequest`.
class _EpochFlipsOnRetry extends Interceptor {
  _EpochFlipsOnRetry(this._flip);

  final void Function() _flip;

  @override
  void onRequest(RequestOptions options, RequestInterceptorHandler handler) {
    if (options.headers['Authorization'] == 'Bearer rotated-access') {
      _flip();
    }
    handler.next(options);
  }
}

void main() {
  group('EP-1: la época cambia entre onError y onRequest del reintento', () {
    test('el reintento no sale y falla como cancelación sin URL', () async {
      int epoch = 0;
      final _Adapter adapter = _Adapter();
      final _Authenticator auth = _Authenticator();
      final Dio dio = createMeloraDio(platformName: 'windows')
        ..httpClientAdapter = adapter;
      dio.interceptors
        ..add(_EpochFlipsOnRetry(() => epoch++))
        ..add(
          SessionInterceptor(
            dio: dio,
            authenticator: auth,
            authRepository: DioAuthRepository(dio),
            currentServerUrl: () => _server,
            sessionEpoch: () => epoch,
          ),
        );

      await expectLater(
        dio.get<dynamic>(_protected),
        throwsA(
          isA<DioException>()
              .having(
                (DioException e) => e.type,
                'type',
                DioExceptionType.cancel,
              )
              .having(
                (DioException e) => e.message,
                'message',
                isNot(contains(_server)),
              ),
        ),
      );

      expect(
        adapter.sentAuthorization,
        isNot(contains('Bearer rotated-access')),
        reason: 'el reintento con la época vieja no debe llegar al transporte',
      );
      expect(auth.endedCalls, 0);
    });
  });

  group('EP-2 (R0): el mismo usuario con el token rotado reintenta', () {
    test(
      '401 token_expired, rotación y reintento con el token nuevo',
      () async {
        final SessionHarness harness = SessionHarness();
        addTearDown(harness.dispose);
        await harness.signIn('joel');
        harness.expiredAccessTokens.add('access-joel');

        final int? status = await harness.probe();

        expect(status, 200);
        final List<String?> probes = harness
            .requestsTo('/me/probe')
            .map((RecordedRequest r) => r.bearerToken)
            .toList();
        expect(probes, <String?>['access-joel', 'access-joel-r1']);
        expect(harness.requestsTo('/auth/refresh'), hasLength(1));
      },
    );
  });
}
