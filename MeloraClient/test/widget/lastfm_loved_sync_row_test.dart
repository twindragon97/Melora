// M22b C2 (`m22b-loved-sync.md` §5): la fila «Your loved tracks in sync» de la
// tarjeta de Last.fm, en móvil y en escritorio. Las filas salen de
// `parseLastFmStatus` con la forma literal de §4.1.

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/data/api/lastfm_status_response.dart';
import 'package:melora_client/data/system_browser.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/features/lastfm/lastfm_screen.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_lastfm_repository.dart';
import '../support/fake_signed_in_session.dart';

Map<String, dynamic> _loved({
  String state = 'up_to_date',
  String? pausedReason,
  int total = 61,
  int added = 61,
  int pending = 0,
  int needsPick = 0,
  int notFound = 0,
  int failed = 0,
}) => <String, dynamic>{
  'state': state,
  'paused_reason': pausedReason,
  'total': total,
  'added': added,
  'pending': pending,
  'needs_pick': needsPick,
  'not_found': notFound,
  'failed': failed,
  'last_synced_at': null,
  'sync_now_available_at': null,
};

Map<String, dynamic> _body(Map<String, dynamic>? loved) => <String, dynamic>{
  'state': 'linked',
  'username': 'joel_rocks',
  'linked_at': '2026-10-30T10:00:00Z',
  'pending': null,
  'last_failure': null,
  'instance': <String, dynamic>{
    'state': 'configured',
    'missing_settings': null,
  },
  'manage_apps_url': 'https://www.last.fm/settings/applications',
  'scrobbling': <String, dynamic>{
    'unconfirmed': 0,
    'discarded': 0,
    'undelivered': 0,
  },
  'loved_sync': loved,
};

LastFmResult<LastFmStatus> _ok(Map<String, dynamic> body) =>
    LastFmSuccess<LastFmStatus>(parseLastFmStatus(body));

class _Harness {
  _Harness(this.tester, this.shell);

  final WidgetTester tester;
  final MeloraShell shell;
  final FakeLastFmRepository repository = FakeLastFmRepository();
  final List<String> announcements = <String>[];

  Future<void> pump(
    Map<String, dynamic>? loved, {
    bool disableAnimations = false,
  }) async {
    FakeSignedInSession.userId = 'user-a';
    repository.onStatus = () async => _ok(_body(loved));
    final bool isDesktop = shell == MeloraShell.desktop;
    tester.view.physicalSize = isDesktop
        ? const Size(1400, 900)
        : const Size(412, 915);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    tester.binding.defaultBinaryMessenger.setMockDecodedMessageHandler<dynamic>(
      SystemChannels.accessibility,
      (dynamic message) async {
        if (message is Map && message['type'] == 'announce') {
          announcements.add(
            (message['data'] as Map<dynamic, dynamic>)['message'] as String,
          );
        }
      },
    );
    addTearDown(
      () => tester.binding.defaultBinaryMessenger
          .setMockDecodedMessageHandler<dynamic>(
            SystemChannels.accessibility,
            null,
          ),
    );
    final GoRouter router = GoRouter(
      routes: <RouteBase>[
        GoRoute(
          path: '/',
          builder: (_, _) => const Scaffold(body: LastFmScreen()),
        ),
        GoRoute(
          path: Routes.downloads,
          builder: (_, _) => const Scaffold(body: Text('downloads-page')),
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
          builder: (BuildContext context, Widget? child) => MediaQuery(
            data: MediaQuery.of(
              context,
            ).copyWith(disableAnimations: disableAnimations),
            child: child!,
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
  }

  Future<void> refreshWith(Map<String, dynamic> loved) async {
    repository.onStatus = () async => _ok(_body(loved));
    final ProviderContainer container = ProviderScope.containerOf(
      tester.element(find.byType(LastFmScreen)),
    );
    await container.read(lastFmControllerProvider.notifier).refresh();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
  }
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('fila de loved en ${shell.name}', () {
      testWidgets('importing: texto con «N of M» y progreso determinado', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(
          _loved(state: 'importing', total: 61, added: 40, pending: 9),
        );

        expect(
          find.text('Importing your loved tracks · 52 of 61'),
          findsOneWidget,
        );
        final LinearProgressIndicator bar = tester
            .widget<LinearProgressIndicator>(
              find.byType(LinearProgressIndicator),
            );
        expect(bar.value, closeTo(52 / 61, 1e-9));
        expect(find.byIcon(Icons.download_rounded), findsOneWidget);
        expect(find.text(AppStrings.lastFmComingSoon), findsNothing);
      });

      testWidgets('syncing: «Syncing…» con indicador que gira', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_loved(state: 'syncing'));

        expect(
          find.text('Syncing…'),
          findsNWidgets(2),
        ); // línea de estado y botón (C3)
        expect(find.byType(CircularProgressIndicator), findsOneWidget);
        expect(find.byIcon(Icons.pause_circle_outline_rounded), findsNothing);
        expect(find.byIcon(Icons.error_outline_rounded), findsNothing);
      });

      testWidgets('syncing con disableAnimations: icono quieto con su texto', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_loved(state: 'syncing'), disableAnimations: true);

        expect(
          find.text('Syncing…'),
          findsNWidgets(2),
        ); // línea de estado y botón (C3)
        expect(find.byType(CircularProgressIndicator), findsNothing);
        expect(find.byIcon(Icons.sync_rounded), findsOneWidget);
      });

      testWidgets('syncing con reduceMotion de la plataforma: sin giro', (
        WidgetTester tester,
      ) async {
        tester.platformDispatcher.accessibilityFeaturesTestValue =
            const FakeAccessibilityFeatures(reduceMotion: true);
        addTearDown(
          tester.platformDispatcher.clearAccessibilityFeaturesTestValue,
        );
        final _Harness h = _Harness(tester, shell);
        await h.pump(_loved(state: 'syncing'));

        expect(
          find.text('Syncing…'),
          findsNWidgets(2),
        ); // línea de estado y botón (C3)
        expect(find.byType(CircularProgressIndicator), findsNothing);
        expect(find.byIcon(Icons.sync_rounded), findsOneWidget);
      });

      testWidgets('up_to_date: usa total', (WidgetTester tester) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_loved(total: 61, added: 50, notFound: 11));

        expect(find.text('Up to date · 61 loved tracks'), findsOneWidget);
        expect(find.byIcon(Icons.check_circle_outline_rounded), findsOneWidget);
      });

      testWidgets('paused: Last.fm no responde, con icono', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(
          _loved(state: 'paused', pausedReason: 'lastfm_unreachable'),
        );

        expect(find.text("Paused · Last.fm isn't responding"), findsOneWidget);
        expect(find.byIcon(Icons.pause_circle_outline_rounded), findsOneWidget);
        expect(find.byType(CircularProgressIndicator), findsNothing);
      });

      testWidgets('paused: lista incompleta', (WidgetTester tester) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(
          _loved(state: 'paused', pausedReason: 'lastfm_incomplete'),
        );

        expect(
          find.text('Paused · Last.fm sent an incomplete list, retrying'),
          findsOneWidget,
        );
        expect(find.byIcon(Icons.pause_circle_outline_rounded), findsOneWidget);
      });

      testWidgets('paused con motivo desconocido: «Paused»', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_loved(state: 'paused', pausedReason: 'algo_nuevo'));

        expect(find.text('Paused'), findsOneWidget);
        expect(find.byIcon(Icons.pause_circle_outline_rounded), findsOneWidget);
      });

      testWidgets('«N need your pick» navega a Descargas', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_loved(needsPick: 3));

        await tester.ensureVisible(find.text('3 need your pick'));
        await tester.tap(find.text('3 need your pick'));
        await tester.pumpAndSettle();

        expect(find.text('downloads-page'), findsOneWidget);
      });

      testWidgets('sin needs_pick no hay línea de picks', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_loved());

        expect(find.textContaining('your pick'), findsNothing);
      });

      testWidgets(
        '«N couldn\'t be added» suma not_found y failed, sin acción',
        (WidgetTester tester) async {
          final _Harness h = _Harness(tester, shell);
          await h.pump(_loved(notFound: 3, failed: 1));

          expect(find.text("4 couldn't be added"), findsOneWidget);
          await tester.ensureVisible(find.text("4 couldn't be added"));
          await tester.tap(find.text("4 couldn't be added"));
          await tester.pumpAndSettle();
          expect(find.text('downloads-page'), findsNothing);
          expect(find.byType(LastFmScreen), findsOneWidget);
          expect(find.byIcon(Icons.error_outline_rounded), findsNothing);
        },
      );

      testWidgets(
        'sin loved_sync: la fila queda inactiva y sin «Coming soon»',
        (WidgetTester tester) async {
          final _Harness h = _Harness(tester, shell);
          await h.pump(null);

          expect(find.text(AppStrings.lastFmPerkLovedTracks), findsOneWidget);
          expect(find.text(AppStrings.lastFmComingSoon), findsNothing);
          expect(find.textContaining('Up to date'), findsNothing);
        },
      );

      testWidgets('un cambio de estado se anuncia; la primera lectura no', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_loved(state: 'syncing'));
        expect(h.announcements, isNot(contains('Syncing…')));

        await h.refreshWith(_loved(total: 61));

        expect(h.announcements, contains('Up to date · 61 loved tracks'));
      });

      testWidgets('la línea de estado no es región viva (se anuncia una vez)', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_loved(total: 61));

        expect(
          find.ancestor(
            of: find.text('Up to date · 61 loved tracks'),
            matching: find.byWidgetPredicate(
              (Widget w) => w is Semantics && w.properties.liveRegion == true,
            ),
          ),
          findsNothing,
        );
        await h.refreshWith(_loved(total: 62, added: 62));
        expect(h.announcements, isEmpty);
      });

      testWidgets(
        'un recuento que cambia sin cambiar de estado no se anuncia',
        (WidgetTester tester) async {
          final _Harness h = _Harness(tester, shell);
          await h.pump(_loved(total: 61));

          await h.refreshWith(_loved(total: 62, added: 62));

          expect(h.announcements, isEmpty);
          expect(find.text('Up to date · 62 loved tracks'), findsOneWidget);
        },
      );
    });
  }
}
