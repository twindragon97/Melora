// M29 CF-12: la respuesta visible de «Sign out» y «Sign out everywhere».
//  * Sign out: el aviso aparece en el primer fotograma, en móvil y escritorio.
//  * Sign out everywhere: ocupado mientras espera, y si el servidor no
//    confirma, no navega y deja una marca persistente.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/settings/desktop_settings_screen.dart';
import 'package:melora_client/features/settings/settings_screen.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/listen_outbox.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

class _QuietOutbox extends ListenOutbox {
  @override
  void build() {}

  @override
  int get pendingCount => 0;
}

class _HangingSession extends SessionController {
  final Completer<void> signOutGate = Completer<void>();
  final Completer<bool> revokeGate = Completer<bool>();
  int signOuts = 0;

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
  Future<void> refreshActiveSessions() async {}

  @override
  Future<void> signOut() {
    signOuts++;
    return signOutGate.future;
  }

  @override
  Future<bool> revokeAllSessions() => revokeGate.future;
}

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

Future<(_HangingSession, ProviderContainer)> _pump(
  WidgetTester tester,
  Widget screen,
  MeloraShell shell,
) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 4000)
      : const Size(1400, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _HangingSession session = _HangingSession();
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
    ],
  );
  addTearDown(router.dispose);
  addTearDown(() async {
    await tester.pump(const Duration(seconds: 30));
    await tester.pumpWidget(const SizedBox());
  });
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      sessionControllerProvider.overrideWith(() => session),
      librarySavesControllerProvider.overrideWith(_QuietSaves.new),
      lastFmControllerProvider.overrideWith(_QuietLastFm.new),
      listenOutboxProvider.overrideWith(_QuietOutbox.new),
    ],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        routerConfig: router,
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
      ),
    ),
  );
  await tester.pump();
  return (session, container);
}

Future<void> _tapText(WidgetTester tester, String text) async {
  await tester.ensureVisible(find.text(text).first);
  await tester.tap(find.text(text).first);
}

void main() {
  for (final (String name, MeloraShell shell, Widget screen)
      in <(String, MeloraShell, Widget)>[
        ('móvil', MeloraShell.mobile, const SettingsScreen()),
        ('escritorio', MeloraShell.desktop, const DesktopSettingsScreen()),
      ]) {
    testWidgets('Sign out, $name: el aviso sale en el primer fotograma', (
      WidgetTester tester,
    ) async {
      final (_HangingSession session, ProviderContainer container) =
          await _pump(tester, screen, shell);

      await _tapText(tester, AppStrings.settingsSignOut);
      await tester.pump();

      expect(session.signOuts, 1);
      expect(
        container.read(toastControllerProvider).message,
        AppStrings.settingsSigningOut,
      );
      expect(find.text(_loginMarker), findsNothing);

      session.signOutGate.complete();
      await tester.pumpAndSettle();
      expect(find.text(_loginMarker), findsOneWidget);
    });
  }

  group('Sign out everywhere (móvil)', () {
    testWidgets('espera ocupado y no admite segunda pulsación', (
      WidgetTester tester,
    ) async {
      final (_HangingSession session, _) = await _pump(
        tester,
        const SettingsSectionScreen(section: 'account'),
        MeloraShell.mobile,
      );

      await _tapText(tester, AppStrings.accountSignOutAll);
      await tester.pump();

      expect(find.text(AppStrings.accountSigningOutAll), findsOneWidget);
      expect(find.text(AppStrings.accountSignOutAll), findsNothing);
      session.revokeGate.complete(true);
      await tester.pumpAndSettle();
      expect(find.text(_loginMarker), findsOneWidget);
    });

    testWidgets('si el servidor no confirma: sigue dentro y deja marca', (
      WidgetTester tester,
    ) async {
      final (_HangingSession session, _) = await _pump(
        tester,
        const SettingsSectionScreen(section: 'account'),
        MeloraShell.mobile,
      );

      await _tapText(tester, AppStrings.accountSignOutAll);
      await tester.pump();
      session.revokeGate.complete(false);
      await tester.pumpAndSettle();

      expect(find.text(_loginMarker), findsNothing);
      expect(find.text(AppStrings.accountSignOutAllFailed), findsOneWidget);
      expect(find.text(AppStrings.accountSignOutAll), findsOneWidget);
    });

    testWidgets('CF-14: si algo lanza, el control no se queda ocupado', (
      WidgetTester tester,
    ) async {
      final (_HangingSession session, _) = await _pump(
        tester,
        const SettingsSectionScreen(section: 'account'),
        MeloraShell.mobile,
      );

      await _tapText(tester, AppStrings.accountSignOutAll);
      await tester.pump();
      expect(find.text(AppStrings.accountSigningOutAll), findsOneWidget);
      session.revokeGate.completeError(StateError('boom'));
      await tester.pumpAndSettle();

      expect(find.text(_loginMarker), findsNothing);
      expect(find.text(AppStrings.accountSigningOutAll), findsNothing);
      expect(find.text(AppStrings.accountSignOutAllFailed), findsOneWidget);
      expect(find.text(AppStrings.accountSignOutAll), findsOneWidget);
    });
  });
}
