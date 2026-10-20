// M8 C12 (D-171): candado sobre el avatar mientras la sesión privada está
// activa, en el avatar de Home (móvil) y en el de la barra de título
// (escritorio). Desaparece al desactivar.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/features/shell/desktop_title_bar.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/private_session_controller.dart';
import 'package:melora_client/state/recently_played_controller.dart';
import 'package:melora_client/ui/private_session_lock.dart';

class _FakeRecentlyPlayedController extends RecentlyPlayedController {
  @override
  RecentlyPlayedState build() => const RecentlyPlayedState();

  @override
  Future<void> refresh() async {}
}

Future<ProviderContainer> _pump(WidgetTester tester, MeloraShell shell) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 915)
      : const Size(1400, 900);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
      recentlyPlayedControllerProvider.overrideWith(
        _FakeRecentlyPlayedController.new,
      ),
    ],
  );
  addTearDown(container.dispose);
  final Widget screen = shell == MeloraShell.mobile
      ? const HomeScreen()
      : Scaffold(
          body: DesktopTitleBar(
            canGoBack: false,
            canGoForward: false,
            onBack: () {},
            onForward: () {},
            isOnSearch: false,
            searchFocusNode: FocusNode(),
            searchController: TextEditingController(),
            onSearchTap: () {},
          ),
        );
  final GoRouter router = GoRouter(
    routes: <RouteBase>[GoRoute(path: '/', builder: (_, _) => screen)],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        routerConfig: router,
      ),
    ),
  );
  await tester.pump();
  return container;
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    testWidgets('${shell.name}: candado solo con la sesión privada activa', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = await _pump(tester, shell);
      final PrivateSessionController session = container.read(
        privateSessionControllerProvider.notifier,
      );
      expect(find.byKey(privateSessionLockKey), findsNothing);

      session.activate();
      await tester.pump();
      expect(find.byKey(privateSessionLockKey), findsOneWidget);

      session.deactivate();
      await tester.pump();
      expect(find.byKey(privateSessionLockKey), findsNothing);
    });
  }
}
