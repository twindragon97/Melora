// M29 P7b (`docs/specifications/m29-session-hardening.md` §3.2, SI-3, SI-6):
// `signIn` deja `rememberDevice` en lo que de verdad se guardó, persiste el
// token vigente y avisa cuando no pudo.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_token_store.dart';
import '../support/session_harness.dart';

String? _toast(SessionHarness harness) =>
    harness.container.read(toastControllerProvider).message;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test(
    'con "recordar" guardado, rememberDevice es verdadero y no hay aviso',
    () async {
      final FakeTokenStore store = FakeTokenStore();
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);

      await harness.signIn('ana', rememberDevice: true);

      expect(harness.state.rememberDevice, isTrue);
      expect(_toast(harness), isNull);
    },
  );

  test('SI-3: sin vaciar de verdad, rememberDevice es falso, token en memoria '
      'y aviso de la credencial retenida', () async {
    final FakeTokenStore store = FakeTokenStore()
      ..forcedClearResult = TokenStoreClearResult.retained;
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);

    await harness.signIn('ana', rememberDevice: true);

    expect(store.operations, <String>['clear']);
    expect(harness.state.phase, ConnectionPhase.authenticated);
    expect(harness.state.rememberDevice, isFalse);
    expect(await harness.controller.currentRefreshToken(), 'refresh-ana');
    expect(_toast(harness), AppStrings.accountSavedSignInNotRemoved);
  });

  test(
    'si falla la información, rememberDevice es falso y hay aviso',
    () async {
      final FakeTokenStore store = FakeTokenStore()
        ..failResumeInfoWrites = true;
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);

      await harness.signIn('ana', rememberDevice: true);

      expect(harness.state.rememberDevice, isFalse);
      expect(await harness.controller.currentRefreshToken(), 'refresh-ana');
      expect(_toast(harness), AppStrings.accountRememberDeviceUnavailable);
    },
  );

  test('si falla el token, rememberDevice es falso y hay aviso', () async {
    final FakeTokenStore store = FakeTokenStore()
      ..failRefreshTokenWrites = true;
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);

    await harness.signIn('ana', rememberDevice: true);

    expect(harness.state.rememberDevice, isFalse);
    expect(_toast(harness), AppStrings.accountRememberDeviceUnavailable);
  });

  test('sin "recordar" y credencial ajena retenida, avisa (F4)', () async {
    final FakeTokenStore store = FakeTokenStore()
      ..forcedClearResult = TokenStoreClearResult.retained;
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);

    await harness.signIn('beto');

    expect(harness.state.rememberDevice, isFalse);
    expect(_toast(harness), AppStrings.accountSavedSignInNotRemoved);
  });

  test('sin "recordar" y borrado parcial, no avisa', () async {
    final FakeTokenStore store = FakeTokenStore()
      ..forcedClearResult = TokenStoreClearResult.partial;
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);

    await harness.signIn('beto');

    expect(_toast(harness), isNull);
  });

  test('SI-6: si el bootstrap rotó el token, se guarda el rotado', () async {
    final FakeTokenStore store = FakeTokenStore();
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);
    harness.expiredAccessTokens.add('access-ana');

    await harness.signIn('ana', rememberDevice: true);

    expect(harness.state.phase, ConnectionPhase.authenticated);
    expect(await store.readRefreshToken(), 'refresh-ana-r1');
    expect(store.resumeInfo?.username, 'ana');
    expect(harness.state.rememberDevice, isTrue);
    expect(harness.state.tokens?.accessToken, 'access-ana-r1');
  });
}
