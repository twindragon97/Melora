// M30: con el almacén seguro colgado, la pantalla de conexión no puede dejar
// al usuario atrapado. El formulario sigue conectando, y "Try again" es una
// acción secundaria que dice que está esperando.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/features/onboarding/connect_screen.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/ghost_button.dart';
import 'package:melora_client/ui/primary_button.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

/// Un almacén no contesta; si [gate] está puesto, además tarda en rendirse.
class _SlowUnreadableStore extends FakeTokenStore {
  Completer<void>? gate;

  @override
  Future<StoredSessionRead> readStoredSession() async {
    await gate?.future;
    return const StoredSessionUnreadable();
  }
}

ProviderContainer _container(FakeTokenStore store) {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(
          (_) async => HandshakeResult.success(buildHandshakeResponse()),
        ),
      ),
      tokenStoreProvider.overrideWithValue(store),
    ],
  );
  addTearDown(container.dispose);
  return container;
}

Widget _wrap(ProviderContainer container) {
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp(
      theme: MeloraTheme.mobile(),
      home: const ConnectScreen(),
    ),
  );
}

void main() {
  testWidgets('almacén colgado: el formulario sigue conectando', (
    WidgetTester tester,
  ) async {
    final ProviderContainer container = _container(_SlowUnreadableStore());
    await tester.runAsync(
      () => container.read(sessionControllerProvider.notifier).resume(),
    );
    expect(
      container.read(sessionControllerProvider).storedSessionUnreadable,
      isTrue,
    );

    await tester.pumpWidget(_wrap(container));
    expect(
      find.text(AppStrings.connectStoredSessionUnreadable),
      findsOneWidget,
    );
    // "Try again" sigue existiendo, pero ya no sustituye al botón principal.
    expect(find.text(AppStrings.connectTryAgainButton), findsOneWidget);

    await tester.enterText(find.byType(TextField), 'https://melora.example');
    await tester.pump();
    await tester.ensureVisible(find.text(AppStrings.connectConnectButton));
    await tester.tap(find.text(AppStrings.connectConnectButton));
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    await tester.pump();

    final SessionState state = container.read(sessionControllerProvider);
    expect(state.storedSessionUnreadable, isFalse);
    expect(state.phase, isNot(ConnectionPhase.disconnected));
  });

  testWidgets('mientras dura el reintento, el control lo dice', (
    WidgetTester tester,
  ) async {
    final _SlowUnreadableStore store = _SlowUnreadableStore();
    final ProviderContainer container = _container(store);
    await tester.runAsync(
      () => container.read(sessionControllerProvider.notifier).resume(),
    );
    await tester.pumpWidget(_wrap(container));
    await tester.enterText(find.byType(TextField), 'https://melora.example');
    await tester.pump();

    store.gate = Completer<void>();
    await tester.ensureVisible(find.text(AppStrings.connectTryAgainButton));
    await tester.tap(find.text(AppStrings.connectTryAgainButton));
    await tester.pump();

    expect(tester.widget<GhostButton>(_ghostRetry).isLoading, isTrue);
    expect(
      tester.widget<PrimaryButton>(find.byType(PrimaryButton)).onPressed,
      isNull,
    );

    store.gate!.complete();
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    await tester.pump();

    expect(tester.widget<GhostButton>(_ghostRetry).isLoading, isFalse);
    expect(
      tester.widget<PrimaryButton>(find.byType(PrimaryButton)).onPressed,
      isNotNull,
    );
  });
}

/// Mientras carga, el botón cambia el texto por un indicador: se localiza por
/// tipo. Es el primer `GhostButton`; el segundo es "Scan QR code".
final Finder _ghostRetry = find.byType(GhostButton).first;
