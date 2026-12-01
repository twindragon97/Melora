// M30 A2a-fix2: un almacén seguro que no contesta al arrancar no es una
// credencial ausente. `resume` no borra nada, lo señala en el estado, y un
// reintento con el almacén ya vivo recupera la sesión.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/session.dart';

import '../support/fake_token_store.dart';
import '../support/session_harness.dart';

Future<FakeTokenStore> _storeWithRememberedSession() async {
  final FakeTokenStore store = FakeTokenStore();
  final SessionHarness first = SessionHarness(tokenStore: store);
  await first.signIn('ana', rememberDevice: true);
  first.dispose();
  return store;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('un almacén que no contesta se señala y no borra la sesión', () async {
    final FakeTokenStore store = await _storeWithRememberedSession();
    store.unresponsive = true;
    final int clearCallsBefore = store.clearCalls;
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);

    await harness.controller.resume();

    expect(harness.state.storedSessionUnreadable, isTrue);
    expect(harness.state.phase, ConnectionPhase.disconnected);
    expect(store.clearCalls, clearCallsBefore);
    expect(store.hasRefreshToken, isTrue);
  });

  test('reintentar con el almacén ya vivo recupera la sesión', () async {
    final FakeTokenStore store = await _storeWithRememberedSession();
    store.unresponsive = true;
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);
    await harness.controller.resume();

    store.unresponsive = false;
    await harness.controller.resume();

    expect(harness.state.phase, ConnectionPhase.authenticated);
    expect(harness.state.storedSessionUnreadable, isFalse);
  });

  test('sin credencial guardada no se señala nada: va al login', () async {
    final SessionHarness harness = SessionHarness(tokenStore: FakeTokenStore());
    addTearDown(harness.dispose);

    await harness.controller.resume();

    expect(harness.state.storedSessionUnreadable, isFalse);
    expect(harness.state.phase, ConnectionPhase.disconnected);
  });

  test('un reintento que ya ve que no hay sesión retira el aviso', () async {
    final FakeTokenStore store = FakeTokenStore();
    store.unresponsive = true;
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);
    await harness.controller.resume();
    expect(harness.state.storedSessionUnreadable, isTrue);

    store.unresponsive = false;
    await harness.controller.resume();

    expect(harness.state.storedSessionUnreadable, isFalse);
  });
}
