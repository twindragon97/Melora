// HA-1 (M29 P0): el arnés es de verdad lo que dice ser -- controlador,
// interceptor y repositorio reales -- y un mismo usuario no pierde nada:
// login, petición con Bearer, `401 auth.token_expired` que refresca y
// reintenta, y cierre de sesión.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/session.dart';

import 'fake_token_store.dart';
import 'session_harness.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('HA-1: login, Bearer, refresco por 401 con reintento y cierre', () async {
    final FakeTokenStore store = FakeTokenStore();
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);

    await harness.signIn('joel', rememberDevice: true);
    expect(harness.state.phase, ConnectionPhase.authenticated);
    expect(harness.state.user?.username, 'joel');
    expect(store.hasRefreshToken, isTrue);
    // El login es público: no lleva Bearer.
    expect(harness.requestsTo('/auth/login').single.hasBearer, isFalse);

    // Petición autenticada: el interceptor real pone el Bearer del login.
    expect(await harness.probe(), 200);
    expect(harness.requestsTo('/me/probe').last.bearerToken, 'access-joel');

    // El access token caduca: 401 -> un refresh sin Bearer -> reintento.
    harness.expiredAccessTokens.add('access-joel');
    final int before = harness.requests.length;
    expect(await harness.probe(), 200);
    final List<String> trace = harness.requests
        .skip(before)
        .map((RecordedRequest r) => '${r.method} ${r.path} ${r.bearerToken}')
        .toList();
    expect(trace, <String>[
      'GET /api/v1/me/probe access-joel',
      'POST /api/v1/auth/refresh null',
      'GET /api/v1/me/probe access-joel-r1',
    ]);

    // R0: el mismo usuario sigue dentro, con el par nuevo y persistido.
    expect(harness.state.phase, ConnectionPhase.authenticated);
    expect(harness.state.user?.username, 'joel');
    expect(harness.state.tokens?.accessToken, 'access-joel-r1');
    expect(await store.readRefreshToken(), 'refresh-joel-r1');

    // Cierre de sesión: logout con Bearer vigente y credencial borrada.
    await harness.controller.signOut();
    expect(
      harness.requestsTo('/auth/logout').single.bearerToken,
      'access-joel-r1',
    );
    expect(harness.state.phase, ConnectionPhase.authRequired);
    expect(store.hasRefreshToken, isFalse);
  });

  test('retener y soltar una respuesta deja cambiar de sesión a mitad', () async {
    final SessionHarness harness = SessionHarness();
    addTearDown(harness.dispose);
    await harness.signIn('joel');

    final HeldRequest held = harness.holdPath('/me/probe');
    final Future<int?> pending = harness.probe();
    await held.entered;
    expect(harness.requestsTo('/me/probe'), hasLength(1));

    held.release();
    expect(await pending, 200);
  });
}
