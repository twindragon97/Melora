// El toast no sobrevive a la sesión que lo emitió: uno con datos de A («Added
// to <playlist>») no puede verse en el login ni en la sesión de B.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late ProviderContainer container;

  setUp(() async {
    container = ProviderContainer(
      overrides: [
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        handshakeRepositoryProvider.overrideWithValue(
          FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
        ),
        authRepositoryProvider.overrideWithValue(
          alwaysSucceedingAuthRepository(),
        ),
        tokenStoreProvider.overrideWithValue(FakeTokenStore()),
      ],
    );
    addTearDown(container.dispose);
    // El toast se lee primero, como hace la app: su escucha de la sesión tiene
    // que estar viva antes de que la sesión cambie.
    container.read(toastControllerProvider);
    final SessionController session = container.read(
      sessionControllerProvider.notifier,
    );
    await session.connect('https://melora.test');
    await session.signIn(
      username: 'joel',
      password: 'irrelevant-password',
      rememberDevice: true,
    );
  });

  test(
    'un toast de la sesión que sale desaparece al salir de authenticated',
    () async {
      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.authenticated,
      );
      container.read(toastControllerProvider.notifier).show('Added to Gym mix');
      expect(container.read(toastControllerProvider).message, isNotNull);

      // `connect` sale de `authenticated` sin pasar por `_clearUserScopedState`.
      await container
          .read(sessionControllerProvider.notifier)
          .connect('https://melora.test');

      expect(container.read(toastControllerProvider).message, isNull);
    },
  );

  test('un aviso con acción desaparece al cerrar sesión y su acción no queda '
      'a la vista (A-c2)', () async {
    int pressed = 0;
    container.read(toastControllerProvider.notifier).showWithActions(
      'Saved',
      <ToastAction>[ToastAction(label: 'Open', onPressed: () => pressed++)],
    );
    expect(container.read(toastControllerProvider).actions, hasLength(1));

    await container.read(sessionControllerProvider.notifier).signOut();

    final ToastState after = container.read(toastControllerProvider);
    expect(after.message, isNull);
    expect(after.actions, isEmpty);
    expect(pressed, 0);
  });

  test('un toast con la sesión autenticada se mantiene', () {
    container.read(toastControllerProvider.notifier).show('Saved');

    expect(container.read(toastControllerProvider).message, 'Saved');
  });
}
