// Antes de borrar las escuchas sin enviar, Sign out, Sign out
// everywhere y Change server avisan. Con 0 pendientes actúan como siempre.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/personalization_settings_repository.dart';
import 'package:melora_client/data/api/server_stats_repository.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/profile/profile_screen.dart';
import 'package:melora_client/features/settings/desktop_settings_screen.dart';
import 'package:melora_client/features/settings/settings_screen.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/listen_outbox.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_personalization_settings_repository.dart';
import '../support/fake_server_stats_repository.dart';

class _FakeOutbox extends ListenOutbox {
  _FakeOutbox(this.count);

  final int count;

  @override
  void build() {}

  @override
  int get pendingCount => count;
}

class _FakeSession extends SessionController {
  int signOuts = 0;
  int revokes = 0;
  int serverChanges = 0;

  /// Lo que hace la raiz cuando el `logout` de `changeServer` recibe
  /// 401: llevar al login y desmontar la pantalla que lo pidio.
  bool endsSessionDuringChangeServer = false;
  late GoRouter router;

  @override
  SessionState build() => SessionState(
    phase: ConnectionPhase.authenticated,
    server: const ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    user: User(
      id: 'user-a',
      username: 'a',
      displayName: 'A',
      email: 'a@melora.test',
      role: Role.listener,
      permissions: const <Permission>{},
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026),
      trackCount: 0,
    ),
    permissions: const <Permission>{},
    rememberDevice: false,
    activeSessions: const <Session>[],
  );

  @override
  Future<void> signOut() async => signOuts++;

  @override
  Future<bool> revokeAllSessions() async {
    revokes++;
    return true;
  }

  @override
  Future<void> changeServer() async {
    serverChanges++;
    if (endsSessionDuringChangeServer) {
      router.go(Routes.login);
      // La transicion de pagina tarda: Perfil ya esta desmontado al volver.
      await Future<void>.delayed(const Duration(seconds: 2));
    }
    // Como el real: retira el aviso «Signing out and changing server».
    ref.read(toastControllerProvider.notifier).dismiss();
  }
}

/// Sin red: el real pediría el resumen y el estado de Last.fm con Dio.
class _QuietSaves extends LibrarySavesController {
  @override
  LibrarySavesState build() => const LibrarySavesState();

  @override
  Future<void> reloadSummary() async {}
}

class _QuietLastFm extends LastFmController {
  @override
  LastFmStatus build() => const LastFmStatus(
    linkState: LastFmLinkState.notLinked,
    readiness: PersonalizationReadiness.insufficient,
  );
}

const String _loginMarker = 'LOGIN-MARKER';
const String _connectMarker = 'CONNECT-MARKER';

Future<_FakeSession> _pump(
  WidgetTester tester,
  Widget screen, {
  required MeloraShell shell,
  required int pending,
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 4000)
      : const Size(1400, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _FakeSession session = _FakeSession();
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (BuildContext context, GoRouterState state) =>
            Scaffold(body: screen),
      ),
      GoRoute(
        path: Routes.login,
        builder: (BuildContext context, GoRouterState state) =>
            const Text(_loginMarker),
      ),
      GoRoute(
        path: Routes.connect,
        builder: (BuildContext context, GoRouterState state) =>
            const Text(_connectMarker),
      ),
    ],
  );
  addTearDown(router.dispose);
  session.router = router;
  // Avisos y animaciones dejan temporizadores cortos: se vacían antes de que
  // el marco de pruebas compruebe que no queda ninguno.
  addTearDown(() async {
    await tester.pump(const Duration(seconds: 30));
    await tester.pumpWidget(const SizedBox());
  });
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        serverStatsRepositoryProvider.overrideWithValue(
          FakeServerStatsRepository(),
        ),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        sessionControllerProvider.overrideWith(() => session),
        librarySavesControllerProvider.overrideWith(_QuietSaves.new),
        lastFmControllerProvider.overrideWith(_QuietLastFm.new),
        listenOutboxProvider.overrideWith(() => _FakeOutbox(pending)),
        // «Your account» lee el ajuste de historial al abrirse.
        personalizationSettingsRepositoryProvider.overrideWithValue(
          FakePersonalizationSettingsRepository(),
        ),
      ],
      child: MaterialApp.router(
        routerConfig: router,
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
      ),
    ),
  );
  await tester.pump();
  return session;
}

/// Una escena: cómo abrir la acción hasta el punto en que debería avisar.
class _Scene {
  const _Scene({
    required this.name,
    required this.shell,
    required this.screen,
    required this.trigger,
    required this.title,
    required this.anyway,
    required this.performed,
    required this.landing,
  });

  final String name;
  final MeloraShell shell;
  final Widget screen;
  final Future<void> Function(WidgetTester tester) trigger;
  final String title;
  final String anyway;
  final int Function(_FakeSession session) performed;
  final String landing;
}

Future<void> _tapText(WidgetTester tester, String text) async {
  await tester.ensureVisible(find.text(text).first);
  await tester.tap(find.text(text).first);
}

List<_Scene> _scenes() => <_Scene>[
  _Scene(
    name: 'Sign out, móvil',
    shell: MeloraShell.mobile,
    screen: const SettingsScreen(),
    trigger: (WidgetTester tester) =>
        _tapText(tester, AppStrings.settingsSignOut),
    title: AppStrings.unsentListensSignOutTitle,
    anyway: AppStrings.unsentListensSignOutAnyway,
    performed: (_FakeSession s) => s.signOuts,
    landing: _loginMarker,
  ),
  _Scene(
    name: 'Sign out everywhere, móvil',
    shell: MeloraShell.mobile,
    screen: const SettingsSectionScreen(section: 'account'),
    trigger: (WidgetTester tester) =>
        _tapText(tester, AppStrings.accountSignOutAll),
    title: AppStrings.unsentListensSignOutEverywhereTitle,
    anyway: AppStrings.unsentListensSignOutAnyway,
    performed: (_FakeSession s) => s.revokes,
    landing: _loginMarker,
  ),
  _Scene(
    name: 'Sign out, escritorio',
    shell: MeloraShell.desktop,
    screen: const DesktopSettingsScreen(),
    trigger: (WidgetTester tester) =>
        _tapText(tester, AppStrings.settingsSignOut),
    title: AppStrings.unsentListensSignOutTitle,
    anyway: AppStrings.unsentListensSignOutAnyway,
    performed: (_FakeSession s) => s.signOuts,
    landing: _loginMarker,
  ),
  _Scene(
    name: 'Change server, móvil',
    shell: MeloraShell.mobile,
    screen: const ProfileScreen(),
    trigger: (WidgetTester tester) async {
      await _tapText(tester, AppStrings.profileServer);
      await tester.pumpAndSettle();
      await tester.tap(find.text(AppStrings.profileChangeServer));
    },
    title: AppStrings.unsentListensChangeServerTitle,
    anyway: AppStrings.unsentListensChangeServerAnyway,
    performed: (_FakeSession s) => s.serverChanges,
    landing: _connectMarker,
  ),
];

void main() {
  testWidgets(
    'CF-17: Change server con la sesion ya muerta acaba en conexion',
    (WidgetTester tester) async {
      final _FakeSession session = await _pump(
        tester,
        const ProfileScreen(),
        shell: MeloraShell.mobile,
        pending: 0,
      );
      session.endsSessionDuringChangeServer = true;
      await _tapText(tester, AppStrings.profileServer);
      await tester.pumpAndSettle();
      await tester.tap(find.text(AppStrings.profileChangeServer));
      await tester.pump();
      // Fotogramas sueltos: la transicion al login termina (y Perfil se
      // desmonta) antes de que `changeServer` vuelva.
      for (int i = 0; i < 40; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      await tester.pumpAndSettle();

      expect(session.serverChanges, 1);
      expect(find.text(_connectMarker), findsOneWidget);
      expect(find.text(_loginMarker), findsNothing);
    },
  );

  for (final _Scene scene in _scenes()) {
    group(scene.name, () {
      testWidgets('0 pendientes: ni hoja ni paso extra, actúa', (
        WidgetTester tester,
      ) async {
        final _FakeSession session = await _pump(
          tester,
          scene.screen,
          shell: scene.shell,
          pending: 0,
        );
        await scene.trigger(tester);
        await tester.pumpAndSettle();

        expect(find.text(scene.title), findsNothing);
        expect(scene.performed(session), 1);
        expect(find.text(scene.landing), findsOneWidget);
      });

      for (final (int count, String body) in <(int, String)>[
        (1, '1 listen not sent yet will be deleted.'),
        (3, '3 listens not sent yet will be deleted.'),
      ]) {
        testWidgets('$count pendientes: avisa al instante con su texto', (
          WidgetTester tester,
        ) async {
          final _FakeSession session = await _pump(
            tester,
            scene.screen,
            shell: scene.shell,
            pending: count,
          );
          await scene.trigger(tester);
          // Un solo fotograma, sin avanzar el reloj:
          // la respuesta debe llegar en <= 100 ms.
          await tester.pump();

          expect(find.text(scene.title), findsOneWidget);
          expect(find.text(body), findsOneWidget);
          expect(find.text(scene.anyway), findsOneWidget);
          expect(find.text('Cancel'), findsOneWidget);
          expect(scene.performed(session), 0);
        });
      }

      testWidgets('Cancel no sale ni borra', (WidgetTester tester) async {
        final _FakeSession session = await _pump(
          tester,
          scene.screen,
          shell: scene.shell,
          pending: 3,
        );
        await scene.trigger(tester);
        await tester.pumpAndSettle();
        await tester.tap(find.text('Cancel'));
        await tester.pumpAndSettle();

        expect(find.text(scene.title), findsNothing);
        expect(scene.performed(session), 0);
        expect(find.text(scene.landing), findsNothing);
      });

      testWidgets('anyway sale y borra', (WidgetTester tester) async {
        final _FakeSession session = await _pump(
          tester,
          scene.screen,
          shell: scene.shell,
          pending: 3,
        );
        await scene.trigger(tester);
        await tester.pumpAndSettle();
        await tester.tap(find.text(scene.anyway));
        await tester.pumpAndSettle();

        expect(scene.performed(session), 1);
        expect(find.text(scene.landing), findsOneWidget);
      });
    });
  }
}
