// M29 CF-16 (m4-sessions R-C5): cuando la sesion termina con la app abierta,
// la raiz lleva al login desde donde este el usuario, en movil y escritorio.
//
// El controlador de sesion es un doble: aqui se prueba la navegacion, no el
// interceptor. Se parte de `authRequired` (splash -> login) y se llega a la
// pantalla de conexion como "otra pantalla" para no montar el shell.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/melora_app.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/onboarding/connect_screen.dart';
import 'package:melora_client/features/onboarding/login_screen.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';
import '../support/fake_token_store.dart';

class _DrivableSession extends FakeSignedInSession {
  @override
  SessionState build() {
    FakeSignedInSession.userId = null;
    return super.build();
  }

  @override
  Future<void> resume() async {}

  void logIn() {
    FakeSignedInSession.userId = 'user-a';
    state = super.build();
  }

  void endByServer() => state = SessionState(
    phase: ConnectionPhase.authRequired,
    server: state.server,
    user: null,
    permissions: const <Permission>{},
    rememberDevice: false,
    errorMessage: AppStrings.loginSessionEnded,
    activeSessions: const <Session>[],
  );

  void serverChanged() => state = const SessionState(
    phase: ConnectionPhase.disconnected,
    server: null,
    user: null,
    permissions: <Permission>{},
    rememberDevice: false,
    activeSessions: <Session>[],
  );
}

class _Harness {
  _Harness(this.container, this.router, this.locations);
  final ProviderContainer container;
  final GoRouter router;
  final List<String> locations;
  _DrivableSession get session =>
      container.read(sessionControllerProvider.notifier) as _DrivableSession;
}

Future<_Harness> _pump(WidgetTester tester, MeloraShell shell) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 915)
      : const Size(1600, 1000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      sessionControllerProvider.overrideWith(_DrivableSession.new),
      tokenStoreProvider.overrideWithValue(FakeTokenStore()),
    ],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(container: container, child: const MeloraApp()),
  );
  await tester.pump(const Duration(seconds: 3));
  await _advance(tester);
  final GoRouter router = GoRouter.of(
    tester.element(find.byType(Navigator).first),
  );
  expect(find.byType(LoginScreen), findsOneWidget);
  // De "arranque sin sesion" a "usuario dentro, en otra pantalla".
  router.go(Routes.connect);
  await tester.pump(const Duration(milliseconds: 500));
  await _advance(tester);
  expect(find.byType(ConnectScreen), findsOneWidget);
  final List<String> locations = <String>[];
  router.routerDelegate.addListener(
    () => locations.add(router.routerDelegate.currentConfiguration.uri.path),
  );
  final _Harness harness = _Harness(container, router, locations);
  harness.session.logIn();
  await _advance(tester);
  return harness;
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('sesion terminada ($shell)', () {
      testWidgets('el servidor la termina: login con el mensaje', (
        WidgetTester tester,
      ) async {
        final _Harness h = await _pump(tester, shell);
        expect(h.locations, isEmpty, reason: 'entrar no navega');

        h.session.endByServer();
        await _advance(tester);

        expect(find.byType(LoginScreen), findsOneWidget);
        expect(find.byType(ConnectScreen), findsNothing);
        expect(find.text(AppStrings.loginSessionEnded), findsOneWidget);
        expect(
          h.locations.where((String l) => l == Routes.login),
          hasLength(1),
        );
      });

      testWidgets('cerrar una hoja abierta no la deja sobre el login', (
        WidgetTester tester,
      ) async {
        final _Harness h = await _pump(tester, shell);
        final BuildContext context = tester.element(find.byType(ConnectScreen));
        showModalBottomSheet<void>(
          context: context,
          builder: (_) => const SizedBox(height: 200, child: Text('hoja')),
        );
        await _advance(tester);
        expect(find.text('hoja'), findsOneWidget);

        h.session.endByServer();
        await _advance(tester);

        expect(find.text('hoja'), findsNothing);
        expect(find.byType(LoginScreen), findsOneWidget);
      });

      testWidgets('signOut: login una sola vez, aunque la pantalla navegue', (
        WidgetTester tester,
      ) async {
        final _Harness h = await _pump(tester, shell);

        h.session.state = h.session.state.copyWith(
          phase: ConnectionPhase.authRequired,
        );
        await _advance(tester);
        // Lo que hacen Ajustes tras `signOut`: ir de nuevo al login.
        h.router.go(Routes.login);
        await _advance(tester);

        expect(find.byType(LoginScreen), findsOneWidget);
        expect(
          h.router.canPop(),
          isFalse,
          reason: 'sin login duplicado debajo',
        );
      });

      testWidgets('changeServer: conexion, sin pasar por login', (
        WidgetTester tester,
      ) async {
        final _Harness h = await _pump(tester, shell);

        h.session.serverChanged();
        await _advance(tester);

        expect(find.byType(LoginScreen), findsNothing);
        expect(h.locations, isNot(contains(Routes.login)));
      });

      testWidgets('arranque sin sesion: solo splash -> login', (
        WidgetTester tester,
      ) async {
        final ProviderContainer container = ProviderContainer(
          overrides: [
            platformOverrideProvider.overrideWithValue(shell),
            sessionControllerProvider.overrideWith(_DrivableSession.new),
            tokenStoreProvider.overrideWithValue(FakeTokenStore()),
          ],
        );
        addTearDown(container.dispose);
        await tester.pumpWidget(
          UncontrolledProviderScope(
            container: container,
            child: const MeloraApp(),
          ),
        );
        final GoRouter router = GoRouter.of(
          tester.element(find.byType(Navigator).first),
        );
        final List<String> locations = <String>[];
        router.routerDelegate.addListener(
          () => locations.add(
            router.routerDelegate.currentConfiguration.uri.path,
          ),
        );
        await tester.pump(const Duration(seconds: 3));
        await _advance(tester);

        expect(find.byType(LoginScreen), findsOneWidget);
        expect(locations, <String>[Routes.login]);
      });
    });
  }
}

/// La transicion de pagina tarda mas de un segundo de reloj simulado.
Future<void> _advance(WidgetTester tester) async {
  for (int i = 0; i < 6; i++) {
    await tester.pump(const Duration(milliseconds: 500));
  }
}
