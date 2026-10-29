// Tarjeta de importación activa en Descargas (M20 C5b, D-281.5), en los dos
// shells: sale con el nombre y el progreso de la cabecera, tocarla abre la
// playlist, sin activas no hay nada y con reduceMotion la tira no anima.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/spotify_imports_repository.dart' as api;
import 'package:melora_client/features/downloads/desktop_downloads_screen.dart';
import 'package:melora_client/features/downloads/downloads_screen.dart';
import 'package:melora_client/state/import_sync.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/progress_strip.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;
import '../support/realtime_fakes.dart';

class _EmptyDownloads implements DownloadRowsRepository {
  @override
  Future<DownloadListResult> listDownloadRows({
    required String baseUrl,
  }) async => const DownloadListSuccess(
    DownloadListResponse(
      items: <DownloadInfoResponse>[],
      rows: <DownloadListRow>[],
    ),
  );

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());
}

/// Estado fijo: la prueba mira la pantalla, no la sincronización.
class _FixedImportSync extends ImportSync {
  _FixedImportSync(this.fixed);

  final ImportSyncState fixed;

  @override
  ImportSyncState build() => fixed;
}

api.SpotifyImport _job({
  api.SpotifyImportState state = api.SpotifyImportState.resolving,
  int? total = 10,
  int pending = 4,
}) => api.SpotifyImport(
  id: 'imp-1',
  state: state,
  spotifyId: 'sp',
  spotifyUrl: 'https://open.spotify.com/playlist/sp',
  playlistId: 'pl-1',
  name: 'All Out 80s',
  downloadRequested: true,
  isPersonalizedMix: false,
  counts: api.SpotifyImportCounts(total: total, pending: pending),
  createdAt: DateTime.utc(2026, 10, 29),
);

void main() {
  setUp(() => FakeSignedInSession.userId = 'user-a');

  Future<void> pumpScreen(
    WidgetTester tester,
    MeloraShell shell, {
    required List<api.SpotifyImport> imports,
    bool reduceMotion = false,
  }) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = shell == MeloraShell.desktop
        ? const Size(1500, 3000)
        : const Size(800, 3000);
    addTearDown(tester.view.reset);

    final GoRouter router = GoRouter(
      routes: <RouteBase>[
        GoRoute(
          path: '/',
          builder: (BuildContext _, GoRouterState _) =>
              shell == MeloraShell.desktop
              ? const DesktopDownloadsScreen()
              : const DownloadsScreen(),
        ),
        GoRoute(
          path: '/playlist/:id',
          builder: (BuildContext _, GoRouterState state) =>
              Text('playlist ${state.pathParameters['id']}'),
        ),
      ],
    );
    addTearDown(router.dispose);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          downloadRowsRepositoryProvider.overrideWithValue(_EmptyDownloads()),
          serverDownloadsPollSchedulerProvider.overrideWithValue(
            ManualPollScheduler().call,
          ),
          realtimeChannelControllerProvider.overrideWith(
            StoppedRealtimeChannel.new,
          ),
          importSyncProvider.overrideWith(
            () => _FixedImportSync(
              ImportSyncState(
                active: <String, api.SpotifyImport>{
                  for (final api.SpotifyImport job in imports) job.id: job,
                },
              ),
            ),
          ),
          platformOverrideProvider.overrideWithValue(shell),
        ],
        child: MediaQuery(
          data: MediaQueryData(disableAnimations: reduceMotion),
          child: MaterialApp.router(
            theme: shell == MeloraShell.desktop
                ? MeloraTheme.desktop()
                : MeloraTheme.mobile(),
            routerConfig: router,
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump();
  }

  for (final MeloraShell shell in MeloraShell.values) {
    group('Tarjeta de importación en ${shell.name}', () {
      testWidgets('con una activa sale con su nombre y el progreso de la '
          'cabecera', (WidgetTester tester) async {
        await pumpScreen(tester, shell, imports: <api.SpotifyImport>[_job()]);

        expect(find.text('All Out 80s'), findsOneWidget);
        expect(
          find.text(AppStrings.importHeaderFinding(6, 10)),
          findsOneWidget,
        );
      });

      testWidgets('tocarla abre la playlist', (WidgetTester tester) async {
        await pumpScreen(tester, shell, imports: <api.SpotifyImport>[_job()]);

        await tester.tap(find.text('All Out 80s'));
        await tester.pumpAndSettle();

        expect(find.text('playlist pl-1'), findsOneWidget);
      });

      testWidgets('sin activas no sale nada', (WidgetTester tester) async {
        await pumpScreen(tester, shell, imports: <api.SpotifyImport>[]);

        expect(find.text('All Out 80s'), findsNothing);
        expect(find.byType(ProgressStrip), findsNothing);
        expect(find.byType(IndeterminateProgressStrip), findsNothing);
      });

      testWidgets('leyendo de Spotify la tira es indeterminada y con '
          'reduceMotion no anima', (WidgetTester tester) async {
        await pumpScreen(
          tester,
          shell,
          imports: <api.SpotifyImport>[
            _job(state: api.SpotifyImportState.reading, total: null),
          ],
          reduceMotion: true,
        );

        expect(find.text(AppStrings.importHeaderReading), findsOneWidget);
        expect(find.byType(IndeterminateProgressStrip), findsOneWidget);
        expect(tester.hasRunningAnimations, isFalse);
      });
    });
  }
}
