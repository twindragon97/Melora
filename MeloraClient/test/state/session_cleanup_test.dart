// M29 CF-13: restos menores de la revisión y la auditoría. Sesión de punta a
// punta con el arnés real (ver `session_harness.dart`); usa `test`, no
// `testWidgets`.

import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';
import '../support/session_harness.dart';

Future<void> _settle() async {
  for (int i = 0; i < 5; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

List<String?> _logoutBearers(SessionHarness harness) => harness
    .requestsTo('/auth/logout')
    .map((RecordedRequest request) => request.authorization)
    .toList();

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('1: signIn cierra su sesión huérfana en cada retorno por época', () {
    test(
      'cambio de servidor y otro usuario durante el guardado: se cierra la de '
      'ana y nunca la de berta',
      () async {
        final FakeTokenStore store = FakeTokenStore();
        final SessionHarness harness = SessionHarness(tokenStore: store);
        addTearDown(harness.dispose);

        bool fired = false;
        store.duringOperation = (String operation) async {
          if (operation != 'writeRefreshToken' || fired) {
            return;
          }
          fired = true;
          await harness.controller.changeServer();
          await harness.signIn('berta');
        };

        await harness.signIn('ana', rememberDevice: true);
        await _settle();

        expect(fired, isTrue);
        expect(harness.state.tokens!.accessToken, 'access-berta');
        final List<String?> bearers = _logoutBearers(harness);
        // Uno de `changeServer` y otro de la sesión huérfana de signIn.
        expect(
          bearers.where((String? b) => b == 'Bearer access-ana'),
          hasLength(2),
          reason: '$bearers',
        );
        expect(bearers, isNot(contains('Bearer access-berta')));
      },
    );
  });

  group('2: «recordar» con la credencial de otro retenida', () {
    test('avisa de que la credencial anterior sigue en el aparato', () async {
      final FakeTokenStore store = FakeTokenStore()
        ..forcedClearResult = TokenStoreClearResult.retained;
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);

      await harness.signIn('berta', rememberDevice: true);
      await _settle();

      expect(harness.state.phase, ConnectionPhase.authenticated);
      expect(
        harness.container.read(toastControllerProvider).message,
        AppStrings.accountSavedSignInNotRemoved,
      );
    });
  });

  group('3: resume y un connect pedido durante su refresco', () {
    test(
      'el connect pendiente gana y la sesión del refresco se cierra',
      () async {
        final FakeTokenStore store = FakeTokenStore(
          initialRefreshToken: 'refresh-old',
        );
        await store.writeResumeInfo(
          const SessionResumeInfo(
            serverUrl: kHarnessServerUrl,
            userId: 'user-old',
            username: 'old',
            displayName: 'old',
          ),
        );
        // El handshake del primer intento (el de `resume`) responde; el del
        // `connect` pedido después se queda esperando hasta abrir [secondGate].
        final Completer<void> secondGate = Completer<void>();
        int handshakes = 0;
        final SessionHarness harness = SessionHarness(
          tokenStore: store,
          handshakeHandler: (String baseUrl) async {
            handshakes++;
            if (handshakes > 1) {
              await secondGate.future;
            }
            return alwaysSucceedingHandshakeHandler(baseUrl);
          },
        );
        addTearDown(harness.dispose);

        final HeldRequest refresh = harness.holdPath('/auth/refresh');
        final Future<void> resuming = harness.controller.resume();
        await refresh.entered;

        // Pedido durante el refresco y todavía sin instalar su época.
        final Future<void> connecting = harness.controller.connect(
          kHarnessServerUrl,
        );
        await _settle();
        refresh.release();
        await resuming;
        await _settle();
        expect(harness.state.phase, isNot(ConnectionPhase.authenticated));
        expect(harness.state.tokens, isNull);

        secondGate.complete();
        await connecting;
        await _settle();

        expect(harness.state.phase, ConnectionPhase.authRequired);
        expect(_logoutBearers(harness), contains('Bearer access-nobody-r1'));
      },
    );
  });
}
