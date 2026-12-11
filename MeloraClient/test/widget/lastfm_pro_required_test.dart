// Last.fm sin Pro en la clave del servidor: la tarjeta de Last.fm y Home
// dicen «en pausa», en móvil y en escritorio. Las filas salen de
// `parseLastFmStatus` con la forma literal del servidor.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/data/api/lastfm_status_response.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/data/system_browser.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/features/lastfm/lastfm_screen.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_lastfm_repository.dart';
import '../support/fake_signed_in_session.dart';

Map<String, dynamic> _body({required bool proRequired}) => <String, dynamic>{
  'state': 'linked',
  'username': 'joel_rocks',
  'linked_at': '2026-10-30T10:00:00Z',
  'pending': null,
  'last_failure': null,
  'instance': <String, dynamic>{
    'state': 'configured',
    'missing_settings': null,
    'pro_required': proRequired,
  },
  'manage_apps_url': 'https://www.last.fm/settings/applications',
  'scrobbling': <String, dynamic>{
    'unconfirmed': 0,
    'discarded': 0,
    'undelivered': 0,
  },
  'loved_sync': <String, dynamic>{
    'state': 'paused',
    'paused_reason': proRequired ? 'lastfm_pro_required' : 'lastfm_unreachable',
    'total': 5,
    'added': 3,
    'pending': 2,
    'needs_pick': 0,
    'not_found': 0,
    'failed': 0,
    'last_synced_at': null,
    'sync_now_available_at': null,
  },
};

LastFmStatus _status({required bool proRequired}) =>
    parseLastFmStatus(_body(proRequired: proRequired));

class _FixedLastFm extends LastFmController {
  _FixedLastFm(this._fixed);

  final LastFmStatus _fixed;

  @override
  LastFmStatus build() => _fixed;
}

Future<void> _pumpCard(
  WidgetTester tester,
  MeloraShell shell, {
  required bool proRequired,
}) async {
  FakeSignedInSession.userId = 'user-a';
  final FakeLastFmRepository repository = FakeLastFmRepository();
  repository.onStatus = () async =>
      LastFmSuccess<LastFmStatus>(_status(proRequired: proRequired));
  final bool isDesktop = shell == MeloraShell.desktop;
  tester.view.physicalSize = isDesktop
      ? const Size(1400, 900)
      : const Size(412, 915);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => const Scaffold(body: LastFmScreen()),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        lastFmRepositoryProvider.overrideWithValue(repository),
        systemBrowserLauncherProvider.overrideWithValue((Uri url) async {
          return true;
        }),
      ],
      child: MaterialApp.router(
        routerConfig: router,
        theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
      ),
    ),
  );
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 400));
}

Future<void> _pumpHome(
  WidgetTester tester,
  MeloraShell shell, {
  required bool proRequired,
}) async {
  final bool isDesktop = shell == MeloraShell.desktop;
  tester.view.physicalSize = isDesktop
      ? const Size(1400, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      retry: (_, _) => null,
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        lastFmControllerProvider.overrideWith(
          () => _FixedLastFm(_status(proRequired: proRequired)),
        ),
        mixesProvider.overrideWith((Ref ref) async => const <MixSummary>[]),
      ],
      child: MaterialApp(
        theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
        home: isDesktop ? const DesktopHomeScreen() : const HomeScreen(),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

Finder _perk(String label, {required bool on}) => find.bySemanticsLabel(
  '$label, ${on ? AppStrings.lastFmPerkOn : AppStrings.lastFmPerkOff}',
);

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('Last.fm sin Pro en ${shell.name}', () {
      testWidgets('la tarjeta muestra el aviso y el motivo de pausa', (
        WidgetTester tester,
      ) async {
        await _pumpCard(tester, shell, proRequired: true);

        expect(find.text(AppStrings.lastFmProRequiredNotice), findsOneWidget);
        expect(
          find.text(AppStrings.lastFmLovedPausedProRequired),
          findsOneWidget,
        );
      });

      testWidgets('sin pro_required la tarjeta no muestra el aviso', (
        WidgetTester tester,
      ) async {
        await _pumpCard(tester, shell, proRequired: false);

        expect(find.text(AppStrings.lastFmProRequiredNotice), findsNothing);
        expect(
          find.text(AppStrings.lastFmLovedPausedProRequired),
          findsNothing,
        );
        expect(
          find.text(AppStrings.lastFmLovedPausedUnreachable),
          findsOneWidget,
        );
      });

      testWidgets('sin Pro: recomendaciones y loved inactivas, sin Sync now, '
          'scrobbling activo', (WidgetTester tester) async {
        final SemanticsHandle semantics = tester.ensureSemantics();
        await _pumpCard(tester, shell, proRequired: true);

        expect(_perk(AppStrings.lastFmPerkScrobbling, on: true), findsOne);
        expect(
          _perk(AppStrings.lastFmPerkRecommendations, on: false),
          findsOne,
        );
        expect(_perk(AppStrings.lastFmPerkLovedTracks, on: false), findsOne);
        expect(find.text(AppStrings.lastFmLovedSyncNow), findsNothing);
        expect(
          find.text(AppStrings.lastFmLovedPausedProRequired),
          findsOneWidget,
        );
        semantics.dispose();
      });

      testWidgets('con Pro todo sigue como antes: ventajas activas y Sync now', (
        WidgetTester tester,
      ) async {
        final SemanticsHandle semantics = tester.ensureSemantics();
        await _pumpCard(tester, shell, proRequired: false);

        expect(_perk(AppStrings.lastFmPerkScrobbling, on: true), findsOne);
        expect(
          _perk(AppStrings.lastFmPerkRecommendations, on: true),
          findsOne,
        );
        expect(_perk(AppStrings.lastFmPerkLovedTracks, on: true), findsOne);
        expect(find.text(AppStrings.lastFmLovedSyncNow), findsOneWidget);
        semantics.dispose();
      });

      testWidgets('Home dice «en pausa» y no «calentando»', (
        WidgetTester tester,
      ) async {
        await _pumpHome(tester, shell, proRequired: true);

        expect(find.text(AppStrings.homeProRequiredTitle), findsOneWidget);
        expect(find.text(AppStrings.homeProRequiredMessage), findsOneWidget);
        expect(find.text(AppStrings.homeWarmingTitle), findsNothing);
        expect(find.text(AppStrings.homeLastFmWarmingUp), findsNothing);
      });

      testWidgets('Home sin pro_required sigue diciendo «calentando»', (
        WidgetTester tester,
      ) async {
        await _pumpHome(tester, shell, proRequired: false);

        expect(find.text(AppStrings.homeWarmingTitle), findsOneWidget);
        expect(find.text(AppStrings.homeProRequiredTitle), findsNothing);
      });
    });
  }
}
