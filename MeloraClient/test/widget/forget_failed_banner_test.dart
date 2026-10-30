// UI-1 (M29 P11): el aviso de `forgetFailed` en login y en conexión, en las
// dos shells. Con `retained` aparece; con `partial` y `cleared`, no.

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/onboarding/connect_screen.dart';
import 'package:melora_client/features/onboarding/login_screen.dart';
import 'package:melora_client/features/onboarding/onboarding_widgets.dart';
import 'package:melora_client/mock/mock_users.dart' as mock_users;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

ProviderContainer _container(MeloraShell shell, FakeTokenStore store) {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(
          (_) async => HandshakeResult.success(buildHandshakeResponse()),
        ),
      ),
      authRepositoryProvider.overrideWithValue(
        FakeAuthRepository(alwaysReturning(LoginSuccess(buildLoginResponse()))),
      ),
      tokenStoreProvider.overrideWithValue(store),
    ],
  );
  addTearDown(container.dispose);
  return container;
}

Widget _wrap(ProviderContainer container, MeloraShell shell, Widget child) {
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp(
      theme: shell == MeloraShell.mobile
          ? MeloraTheme.mobile()
          : MeloraTheme.desktop(),
      home: child,
    ),
  );
}

Future<ProviderContainer> _signedOut(
  MeloraShell shell,
  TokenStoreClearResult clearResult,
) async {
  final FakeTokenStore store = FakeTokenStore();
  final ProviderContainer container = _container(shell, store);
  final SessionController controller = container.read(
    sessionControllerProvider.notifier,
  );
  await controller.connect(mock_users.currentServerInfo.url);
  await controller.signIn(
    username: 'joel',
    password: 'correct-password',
    rememberDevice: false,
  );
  store.forcedClearResult = clearResult;
  await controller.signOut();
  return container;
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('aviso de olvido fallido: $shell', () {
      testWidgets('login: con retained sale, con icono, texto y anuncio', (
        WidgetTester tester,
      ) async {
        final SemanticsHandle semantics = tester.ensureSemantics();
        final ProviderContainer container = (await tester.runAsync(
          () => _signedOut(shell, TokenStoreClearResult.retained),
        ))!;
        await tester.pumpWidget(_wrap(container, shell, const LoginScreen()));

        expect(
          find.text(AppStrings.accountSavedSignInNotRemoved),
          findsOneWidget,
        );
        expect(find.byIcon(Icons.info_outline_rounded), findsOneWidget);
        // [a verificar] de la especificación: el banner marcado como región
        // viva se expone al lector con su texto como etiqueta.
        final SemanticsNode node = tester.getSemantics(
          find.byType(StatusBanner),
        );
        expect(
          node,
          matchesSemantics(
            isLiveRegion: true,
            label: AppStrings.accountSavedSignInNotRemoved,
          ),
        );
        semantics.dispose();
      });

      testWidgets('login: con partial y con cleared no sale', (
        WidgetTester tester,
      ) async {
        for (final TokenStoreClearResult result in <TokenStoreClearResult>[
          TokenStoreClearResult.partial,
          TokenStoreClearResult.cleared,
        ]) {
          final ProviderContainer container = (await tester.runAsync(
            () => _signedOut(shell, result),
          ))!;
          await tester.pumpWidget(_wrap(container, shell, const LoginScreen()));
          expect(find.byType(StatusBanner), findsNothing, reason: '$result');
        }
      });

      testWidgets('conexión: sale tras changeServer con retained y '
          'desaparece al conectar', (WidgetTester tester) async {
        final FakeTokenStore store = FakeTokenStore();
        final ProviderContainer container = _container(shell, store);
        store.forcedClearResult = TokenStoreClearResult.retained;
        await tester.runAsync(
          () =>
              container.read(sessionControllerProvider.notifier).changeServer(),
        );
        await tester.pumpWidget(_wrap(container, shell, const ConnectScreen()));

        expect(
          find.text(AppStrings.accountSavedSignInNotRemoved),
          findsOneWidget,
        );
        expect(find.byIcon(Icons.info_outline_rounded), findsOneWidget);

        await tester.runAsync(
          () => container
              .read(sessionControllerProvider.notifier)
              .connect(mock_users.currentServerInfo.url),
        );
        await tester.pump();

        expect(
          find.text(AppStrings.accountSavedSignInNotRemoved),
          findsNothing,
        );
      });

      testWidgets('conexión: con partial no sale', (WidgetTester tester) async {
        final FakeTokenStore store = FakeTokenStore();
        final ProviderContainer container = _container(shell, store);
        store.forcedClearResult = TokenStoreClearResult.partial;
        await tester.runAsync(
          () =>
              container.read(sessionControllerProvider.notifier).changeServer(),
        );
        await tester.pumpWidget(_wrap(container, shell, const ConnectScreen()));

        expect(
          find.text(AppStrings.accountSavedSignInNotRemoved),
          findsNothing,
        );
      });
    });
  }
}
