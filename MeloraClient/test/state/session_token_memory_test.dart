// M29 CF-11: el refresh token vive en memoria durante toda la ejecución, no
// sale hacia otro servidor tras `connect`, y el logout de un login descartado
// lleva el access token vigente.

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/session_interceptor.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/domain/session.dart';

import '../support/fake_token_store.dart';
import '../support/session_harness.dart';

const String _otherServer = 'https://other.example';

/// Almacén cuya lectura falla, como un fallo transitorio del llavero.
class _UnreadableTokenStore extends FakeTokenStore {
  bool failReads = false;

  @override
  Future<String?> readRefreshToken() async =>
      failReads ? null : super.readRefreshToken();
}

List<String> _recordRefreshBodies(SessionHarness harness) {
  final List<String> sent = <String>[];
  harness.onRequest = (RequestOptions options) {
    if (options.uri.path.endsWith('/api/v1/auth/refresh')) {
      final Object? data = options.data;
      sent.add(data is Map ? '${data['refresh_token']}' : 'sin-cuerpo');
    }
    return null;
  };
  return sent;
}

Future<void> _settle() async {
  for (int i = 0; i < 5; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('1: una lectura fallida del almacén no cierra la sesión', () async {
    final _UnreadableTokenStore store = _UnreadableTokenStore();
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);
    final List<String> sent = _recordRefreshBodies(harness);

    await harness.signIn('joel', rememberDevice: true);
    expect(harness.state.rememberDevice, isTrue);
    store.failReads = true;

    harness.expiredAccessTokens.add('access-joel');
    expect(await harness.probe(), 200);

    expect(sent, <String>['refresh-joel']);
    expect(harness.state.phase, ConnectionPhase.authenticated);
    expect(store.operations.where((String o) => o == 'clear'), hasLength(1));
  });

  test('2: una rotación durante writeResumeInfo llega a memoria y almacén',
      () async {
    final FakeTokenStore store = FakeTokenStore();
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);
    final List<String> sent = _recordRefreshBodies(harness);

    bool fired = false;
    store.duringOperation = (String operation) async {
      if (operation != 'writeResumeInfo' || fired) {
        return;
      }
      fired = true;
      harness.expiredAccessTokens.add('access-joel');
      expect(await harness.probe(), 200);
    };

    await harness.signIn('joel', rememberDevice: true);
    await _settle();

    expect(fired, isTrue);
    expect(sent, <String>['refresh-joel']);
    expect(await store.readRefreshToken(), 'refresh-joel-r1');
    harness.expiredAccessTokens.add(harness.state.tokens!.accessToken);
    expect(await harness.probe(), 200);
    expect(sent, <String>['refresh-joel', 'refresh-joel-r1']);
  });

  test('3: tras connect a otro servidor ningun POST de refresco sale hacia el',
      () async {
    final SessionHarness harness = SessionHarness();
    addTearDown(harness.dispose);
    await harness.signIn('joel', rememberDevice: true);
    expect(harness.state.rememberDevice, isTrue);

    await harness.controller.connect(_otherServer);
    expect(harness.state.tokens, isNull);
    expect(harness.state.rememberDevice, isFalse);

    harness.onRequest = (RequestOptions options) =>
        options.uri.host == 'other.example' ? tokenExpired401() : null;
    final SessionInterceptor interceptor = harness.container
        .read(sessionDioProvider)
        .interceptors
        .whereType<SessionInterceptor>()
        .first;
    await interceptor.refreshNow();
    // El 401 de un servidor sin sesión es el resultado esperado.
    await harness.container
        .read(sessionDioProvider)
        .get<dynamic>('$_otherServer/api/v1/me/probe')
        .then<void>((_) {}, onError: (Object _) {});
    await _settle();

    final List<RecordedRequest> posts = harness.requests
        .where(
          (RecordedRequest r) =>
              r.method == 'POST' && r.path.endsWith('/auth/refresh'),
        )
        .toList();
    expect(
      posts.where((RecordedRequest r) => r.uri.host == 'other.example'),
      isEmpty,
    );
    expect(posts, isEmpty);
  });

  test('4: bootstrap que rota y falla: el logout lleva el token vigente',
      () async {
    final SessionHarness harness = SessionHarness();
    addTearDown(harness.dispose);
    int bootstraps = 0;
    harness.expiredAccessTokens.add('access-ana');
    harness.onRequest = (RequestOptions options) {
      if (options.uri.path.endsWith('/me/bootstrap')) {
        bootstraps++;
        // Primero 401 expirado (lo resuelve el default), luego 500.
        if (bootstraps > 1) {
          return jsonBody(<String, dynamic>{}, status: 500);
        }
      }
      return null;
    };

    await harness.signIn('ana');
    await _settle();

    expect(harness.state.phase, ConnectionPhase.authRequired);
    final List<RecordedRequest> logouts = harness
        .requestsTo('/auth/logout')
        .where((RecordedRequest r) => r.hasBearer)
        .toList();
    expect(logouts, hasLength(1));
    expect(logouts.single.bearerToken, 'access-ana-r1');
  });

  test('R0: recordado reabre en un contenedor nuevo y refresca dos veces',
      () async {
    final SessionHarness first = SessionHarness();
    await first.signIn('joel', rememberDevice: true);
    first.dispose();

    final SessionHarness reopened = SessionHarness(tokenStore: first.tokenStore);
    addTearDown(reopened.dispose);
    final List<String> sent = _recordRefreshBodies(reopened);

    await reopened.controller.resume();
    expect(reopened.state.phase, ConnectionPhase.authenticated);
    expect(sent, <String>['refresh-joel']);

    reopened.expiredAccessTokens.add(reopened.state.tokens!.accessToken);
    expect(await reopened.probe(), 200);
    reopened.expiredAccessTokens.add(reopened.state.tokens!.accessToken);
    expect(await reopened.probe(), 200);

    expect(sent, <String>[
      'refresh-joel',
      'refresh-nobody-r1',
      'refresh-nobody-r2',
    ]);
  });
}
