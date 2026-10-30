// M29 P7a (`docs/specifications/m29-session-hardening.md` §3.2, SI-1, SI-2,
// SI-4, SI-5): `signIn` vacía el almacén tras el bootstrap y escribe primero la
// información de reanudación y luego el token.

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';

import '../support/fake_token_store.dart';
import '../support/session_harness.dart';

/// `ana` queda recordada en [store] con el arnés que se devuelve.
Future<SessionHarness> _rememberedAna(FakeTokenStore store) async {
  final SessionHarness harness = SessionHarness(tokenStore: store);
  addTearDown(harness.dispose);
  await harness.signIn('ana', rememberDevice: true);
  expect(await store.readRefreshToken(), 'refresh-ana');
  expect(store.resumeInfo?.username, 'ana');
  return harness;
}

void main() {
  // `changeServer` toca `PaintingBinding` al vaciar la caché de imágenes.
  TestWidgetsFlutterBinding.ensureInitialized();

  test('con "recordar", el orden es vaciar, información, token', () async {
    final FakeTokenStore store = FakeTokenStore();
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);

    await harness.signIn('ana', rememberDevice: true);

    expect(store.operations, <String>[
      'clear',
      'writeResumeInfo',
      'writeRefreshToken',
    ]);
    expect(harness.state.phase, ConnectionPhase.authenticated);
  });

  test('SI-1: B entra sin recordar y el almacén queda vacío', () async {
    final FakeTokenStore store = FakeTokenStore();
    final SessionHarness first = await _rememberedAna(store);

    await first.controller.signIn(
      username: 'beto',
      password: 'irrelevant-password',
      rememberDevice: false,
    );

    expect(first.state.user?.username, 'beto');
    expect(store.hasRefreshToken, isFalse);
    expect(store.resumeInfo, isNull);

    final SessionHarness reopened = SessionHarness(tokenStore: store);
    addTearDown(reopened.dispose);
    await reopened.controller.resume();
    expect(reopened.state.phase, isNot(ConnectionPhase.authenticated));
  });

  test('SI-2: si el bootstrap de B falla, la credencial de A sigue', () async {
    final FakeTokenStore store = FakeTokenStore();
    final SessionHarness harness = await _rememberedAna(store);
    harness.onRequest = (RequestOptions options) {
      if (options.uri.path.endsWith('/api/v1/me/bootstrap')) {
        return jsonBody(<String, dynamic>{'error': 'boom'}, status: 500);
      }
      return null;
    };
    final int clearsBefore = store.clearCalls;

    await harness.controller.signIn(
      username: 'beto',
      password: 'irrelevant-password',
      rememberDevice: false,
    );

    expect(harness.state.phase, ConnectionPhase.authRequired);
    expect(store.clearCalls, clearsBefore);
    expect(await store.readRefreshToken(), 'refresh-ana');
    expect(store.resumeInfo?.username, 'ana');
  });

  test('SI-4: si falla la información, no se escribe el token', () async {
    final FakeTokenStore store = FakeTokenStore()..failResumeInfoWrites = true;
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);

    await harness.signIn('ana', rememberDevice: true);

    expect(store.operations, isNot(contains('writeRefreshToken')));
    expect(store.hasRefreshToken, isFalse);
    expect(store.resumeInfo, isNull);
    expect(harness.state.phase, ConnectionPhase.authenticated);
  });

  test('SI-4: si falla el token, se retira la información', () async {
    final FakeTokenStore store = FakeTokenStore()
      ..failRefreshTokenWrites = true;
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);

    await harness.signIn('ana', rememberDevice: true);

    expect(store.hasRefreshToken, isFalse);
    expect(store.resumeInfo, isNull);
    expect(store.operations.last, 'clear');
    expect(harness.state.phase, ConnectionPhase.authenticated);
  });

  test(
    'sin vaciar de verdad no se escribe nada y se sigue en memoria',
    () async {
      final FakeTokenStore store = FakeTokenStore()
        ..forcedClearResult = TokenStoreClearResult.retained;
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);

      await harness.signIn('ana', rememberDevice: true);

      expect(store.operations, <String>['clear']);
      expect(harness.state.phase, ConnectionPhase.authenticated);
    },
  );

  for (final String waiting in <String>[
    'clear',
    'writeResumeInfo',
    'writeRefreshToken',
  ]) {
    test('SI-5: changeServer durante $waiting, el almacén no recibe nada '
        'de A después', () async {
      final FakeTokenStore store = FakeTokenStore();
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);
      bool fired = false;
      store.duringOperation = (String operation) async {
        if (operation == waiting && !fired) {
          fired = true;
          await harness.controller.changeServer();
        }
      };

      await harness.signIn('ana', rememberDevice: true);

      expect(fired, isTrue);
      expect(store.hasRefreshToken, isFalse);
      expect(store.resumeInfo, isNull);
      expect(harness.state.phase, isNot(ConnectionPhase.authenticated));
      // Tras el cierre de `changeServer` ya no hubo más escrituras de A.
      final int closing = store.operations.indexOf(waiting);
      final List<String> after = store.operations.sublist(closing + 1);
      expect(after.where((String op) => op.startsWith('write')), isEmpty);
    });
  }
}
