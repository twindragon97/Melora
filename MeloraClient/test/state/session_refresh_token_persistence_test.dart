// M29 P6 (`docs/specifications/m29-session-hardening.md` §3.2, PE-*): la
// credencial en memoria manda sobre el almacén, y `resume` instala
// `rememberDevice` junto a los tokens.

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';

import '../support/fake_token_store.dart';
import '../support/session_harness.dart';

/// Registra el refresh token que lleva cada `POST /auth/refresh`.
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

/// Caduca el access token vigente y fuerza un refresco con una petición.
Future<void> _forceRefresh(SessionHarness harness) async {
  harness.expiredAccessTokens.add(harness.state.tokens!.accessToken);
  expect(await harness.probe(), 200);
}

void main() {
  test('con "recordar", dos refrescos seguidos usan el token rotado', () async {
    final SessionHarness harness = SessionHarness();
    addTearDown(harness.dispose);
    final List<String> sent = _recordRefreshBodies(harness);
    await harness.signIn('joel', rememberDevice: true);

    await _forceRefresh(harness);
    await _forceRefresh(harness);

    expect(sent, <String>['refresh-joel', 'refresh-joel-r1']);
  });

  test('sin "recordar", dos refrescos seguidos usan el token rotado', () async {
    final SessionHarness harness = SessionHarness();
    addTearDown(harness.dispose);
    final List<String> sent = _recordRefreshBodies(harness);
    await harness.signIn('joel');

    await _forceRefresh(harness);
    await _forceRefresh(harness);

    expect(sent, <String>['refresh-joel', 'refresh-joel-r1']);
  });

  test(
    'PE-1: almacén caído con "recordar", el refresco usa el de memoria',
    () async {
      final FakeTokenStore store = FakeTokenStore();
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);
      final List<String> sent = _recordRefreshBodies(harness);
      await harness.signIn('joel', rememberDevice: true);
      expect(harness.state.rememberDevice, isTrue);

      store.storageUnavailable = true;
      await _forceRefresh(harness);
      await _forceRefresh(harness);

      expect(sent, <String>['refresh-joel', 'refresh-joel-r1']);
      expect(harness.state.tokens, isNotNull);
    },
  );

  test('B6: un 401 refrescable durante el bootstrap de resume no borra la '
      'credencial', () async {
    final FakeTokenStore store = FakeTokenStore(
      initialRefreshToken: 'refresh-stored',
    );
    await store.writeResumeInfo(
      const SessionResumeInfo(
        serverUrl: kHarnessServerUrl,
        userId: 'user-nobody',
        username: 'nobody',
        displayName: 'nobody',
      ),
    );
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);
    final List<String> sent = <String>[];
    bool bootstrapRejected = false;
    harness.onRequest = (RequestOptions options) {
      final String path = options.uri.path;
      if (path.endsWith('/api/v1/auth/refresh')) {
        final Object? data = options.data;
        sent.add(data is Map ? '${data['refresh_token']}' : 'sin-cuerpo');
      }
      if (path.endsWith('/api/v1/me/bootstrap') && !bootstrapRejected) {
        bootstrapRejected = true;
        return tokenExpired401();
      }
      return null;
    };

    await harness.controller.resume();

    expect(sent, <String>['refresh-stored', 'refresh-nobody-r1']);
    expect(harness.state.phase, ConnectionPhase.authenticated);
    expect(store.hasRefreshToken, isTrue);
    expect(await store.readRefreshToken(), 'refresh-nobody-r2');
  });
}
