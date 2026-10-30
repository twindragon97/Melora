// M29 P8a (`docs/specifications/m29-session-hardening.md` §3.4, RS-2, RS-5):
// `_runConnect` con contador de intentos. Un `connect` superado por otro o por
// `changeServer` no escribe ni la dirección ni el estado (H2).

import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/domain/session.dart';

import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';
import '../support/session_harness.dart';

/// Handshake que espera a que el test libere la dirección concreta. Las
/// direcciones sin puerta responden al momento.
class _Gates {
  final Map<String, Completer<void>> _gates = <String, Completer<void>>{};

  void hold(String url) => _gates[url] = Completer<void>();

  void release(String url) => _gates[url]!.complete();

  Future<HandshakeResult> handle(String baseUrl) async {
    final Completer<void>? gate = _gates[baseUrl];
    if (gate != null) {
      await gate.future;
    }
    return HandshakeResult.success(buildHandshakeResponse());
  }
}

void main() {
  // `changeServer` toca `PaintingBinding` al vaciar la caché de imágenes.
  TestWidgetsFlutterBinding.ensureInitialized();

  test('RS-2: changeServer durante el handshake no resucita la dirección ni '
      'el servidor', () async {
    final FakeTokenStore store = FakeTokenStore();
    final _Gates gates = _Gates()..hold(kHarnessServerUrl);
    final SessionHarness harness = SessionHarness(
      tokenStore: store,
      handshakeHandler: gates.handle,
    );
    addTearDown(harness.dispose);

    final Future<void> connecting = harness.connect();
    await harness.controller.changeServer();
    gates.release(kHarnessServerUrl);
    await connecting;

    expect(store.lastServerUrl, isNull);
    expect(harness.state.server, isNull);
    expect(harness.state.phase, ConnectionPhase.disconnected);
  });

  test('RS-2: dos connect seguidos, gana el último aunque el primero '
      'termine después', () async {
    const String first = 'https://first.example';
    const String second = 'https://second.example';
    final FakeTokenStore store = FakeTokenStore();
    final _Gates gates = _Gates()..hold(first);
    final SessionHarness harness = SessionHarness(
      tokenStore: store,
      handshakeHandler: gates.handle,
    );
    addTearDown(harness.dispose);

    final Future<void> firstConnect = harness.controller.connect(first);
    await harness.controller.connect(second);
    gates.release(first);
    await firstConnect;

    expect(harness.state.server?.url, second);
    expect(store.lastServerUrl, second);
    expect(harness.state.phase, ConnectionPhase.authRequired);
  });

  test('RS-5 R0: un connect normal llega a authRequired y guarda la '
      'dirección', () async {
    final FakeTokenStore store = FakeTokenStore();
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);

    await harness.connect();

    expect(harness.state.phase, ConnectionPhase.authRequired);
    expect(harness.state.server?.url, kHarnessServerUrl);
    expect(store.lastServerUrl, kHarnessServerUrl);
  });

  test('RS-5 R0: un resume normal entra con sesión', () async {
    final FakeTokenStore store = FakeTokenStore();
    final SessionHarness first = SessionHarness(tokenStore: store);
    addTearDown(first.dispose);
    await first.signIn('ana', rememberDevice: true);

    final SessionHarness reopened = SessionHarness(tokenStore: store);
    addTearDown(reopened.dispose);
    await reopened.controller.resume();

    expect(reopened.state.phase, ConnectionPhase.authenticated);
    expect(reopened.state.tokens, isNotNull);
  });
}
