// Arreglo D de M24a-3: el aviso «cuenta creada» del login es informativo, no
// un error. Sin campos en rojo, con icono y anunciado; el fallo de bootstrap de
// un login normal sigue siendo un error.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/register_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/onboarding/login_screen.dart';
import 'package:melora_client/features/onboarding/onboarding_widgets.dart';
import 'package:melora_client/mock/mock_users.dart' as mock_users;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/field_box.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

Future<ProviderContainer> _connected(MeloraShell shell) async {
  final FakeAuthRepository auth = FakeAuthRepository(
    alwaysReturning(LoginSuccess(buildLoginResponse())),
    bootstrapHandler: ({required String baseUrl}) async =>
        const BootstrapFailure(),
  )..registerHandler = () async => RegisterSuccess(buildLoginResponse());
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(
          (_) async => HandshakeResult.success(buildHandshakeResponse()),
        ),
      ),
      authRepositoryProvider.overrideWithValue(auth),
      tokenStoreProvider.overrideWithValue(FakeTokenStore()),
    ],
  );
  addTearDown(container.dispose);
  await container
      .read(sessionControllerProvider.notifier)
      .connect(mock_users.currentServerInfo.url);
  return container;
}

Widget _wrap(ProviderContainer container, MeloraShell shell) {
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp(
      theme: shell == MeloraShell.mobile
          ? MeloraTheme.mobile()
          : MeloraTheme.desktop(),
      home: const LoginScreen(),
    ),
  );
}

List<bool> _fieldErrors(WidgetTester tester) => tester
    .widgetList<FieldBox>(find.byType(FieldBox))
    .map((FieldBox box) => box.hasError)
    .toList();

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('aviso informativo del login: $shell', () {
      testWidgets('cuenta creada: texto visible, campos sin error, anunciado', (
        WidgetTester tester,
      ) async {
        final SemanticsHandle semantics = tester.ensureSemantics();
        final ProviderContainer container = (await tester.runAsync(() async {
          final ProviderContainer c = await _connected(shell);
          await c
              .read(sessionControllerProvider.notifier)
              .register(code: 'code', username: 'ana', password: 'pw');
          return c;
        }))!;
        await tester.pumpWidget(_wrap(container, shell));

        expect(find.text(AppStrings.registerAccountCreatedSignIn), findsOne);
        expect(_fieldErrors(tester), <bool>[false, false]);
        expect(
          tester.getSemantics(find.byType(StatusBanner)),
          matchesSemantics(
            isLiveRegion: true,
            label: AppStrings.registerAccountCreatedSignIn,
          ),
        );
        semantics.dispose();
      });

      testWidgets('login con perfil no disponible: sigue siendo un error', (
        WidgetTester tester,
      ) async {
        final ProviderContainer container = (await tester.runAsync(() async {
          final ProviderContainer c = await _connected(shell);
          await c
              .read(sessionControllerProvider.notifier)
              .signIn(username: 'joel', password: 'pw', rememberDevice: false);
          return c;
        }))!;
        await tester.pumpWidget(_wrap(container, shell));

        expect(find.text(AppStrings.loginProfileUnavailable), findsOne);
        expect(_fieldErrors(tester), <bool>[true, true]);
        expect(find.byType(StatusBanner), findsNothing);
      });

      testWidgets('el aviso desaparece al iniciar un login', (
        WidgetTester tester,
      ) async {
        final ProviderContainer container = (await tester.runAsync(() async {
          final ProviderContainer c = await _connected(shell);
          await c
              .read(sessionControllerProvider.notifier)
              .register(code: 'code', username: 'ana', password: 'pw');
          return c;
        }))!;
        await tester.pumpWidget(_wrap(container, shell));
        expect(find.text(AppStrings.registerAccountCreatedSignIn), findsOne);

        await tester.runAsync(
          () => container
              .read(sessionControllerProvider.notifier)
              .signIn(username: 'joel', password: 'pw', rememberDevice: false),
        );
        await tester.pump();

        expect(container.read(sessionControllerProvider).noticeMessage, isNull);
        expect(
          find.text(AppStrings.registerAccountCreatedSignIn),
          findsNothing,
        );
      });
    });
  }
}
