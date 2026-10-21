// M19 C6b: la búsqueda (móvil y escritorio) superpone el estado del almacén de
// descargas sobre sus filas locales y externas. `applyChanged` cambia las dos
// sin pasar por el controlador de búsqueda.

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/features/search/desktop_search_screen.dart';
import 'package:melora_client/features/search/search_screen.dart';
import 'package:melora_client/state/download_sync_store.dart';
import '../support/realtime_fakes.dart' show storeHasAuthority;
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/state/search_query_controller.dart';
import 'package:melora_client/ui/download_progress_bar.dart';

import '../support/quiet_downloads_sync.dart';
import '../support/search_screen_fixtures.dart';

DownloadListRow _downloading({
  String? trackId,
  String? variantKey,
  String? externalVideoId,
  double percent = 40,
}) => DownloadListRow(
  jobId: 'job-${trackId ?? externalVideoId}',
  trackId: trackId,
  variantKey: variantKey,
  state: 'downloading',
  rowState: DownloadRowState.downloading,
  phase: null,
  bytesDone: null,
  bytesTotal: null,
  percent: percent,
  speedBps: null,
  etaS: null,
  failureReason: null,
  failureClass: null,
  resolutionId: null,
  externalVideoId: externalVideoId,
  displaySnapshot: null,
);

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    testWidgets('${shell.name}: la búsqueda superpone el almacén en filas '
        'locales y externas', (WidgetTester tester) async {
      final bool isDesktop = shell == MeloraShell.desktop;
      tester.view.physicalSize = isDesktop
          ? const Size(1440, 4000)
          : const Size(412, 4000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            ...storeHasAuthority,
            ...quietDownloadsSync,
            platformOverrideProvider.overrideWithValue(shell),
            searchControllerProvider.overrideWith(
              () => StubSearchController(
                loadedSearchState(searchResponseFixture()),
              ),
            ),
          ],
          child: MaterialApp(
            theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
            home: isDesktop
                ? const Scaffold(body: DesktopSearchScreen())
                : const SearchScreen(),
          ),
        ),
      );
      final ProviderContainer container = ProviderScope.containerOf(
        tester.element(
          find.byType(isDesktop ? DesktopSearchScreen : SearchScreen),
        ),
      );
      if (isDesktop) {
        container.read(searchQueryControllerProvider.notifier).set('acdc');
      } else {
        await tester.enterText(find.byType(TextField), 'acdc');
      }
      await tester.pump();
      expect(find.byType(DownloadProgressBar), findsNothing);

      container
          .read(downloadSyncStoreProvider.notifier)
          .applyChanged(
            version: 1,
            upserts: <DownloadListRow>[
              _downloading(trackId: 't-1', variantKey: 'vk-1'),
              _downloading(externalVideoId: 'vid-1'),
            ],
            removed: const <RemovedDownloadRow>[],
            bulks: const <Map<String, Object?>>[],
            summary: null,
          );
      await tester.pump();
      final List<DownloadProgressBar> bars = tester
          .widgetList<DownloadProgressBar>(find.byType(DownloadProgressBar))
          .toList();
      expect(bars, hasLength(2));
      for (final DownloadProgressBar bar in bars) {
        expect(bar.fraction, closeTo(0.4, 1e-9));
      }

      container
          .read(downloadSyncStoreProvider.notifier)
          .applyChanged(
            version: 2,
            upserts: const <DownloadListRow>[],
            removed: const <RemovedDownloadRow>[
              RemovedDownloadRow(
                trackId: 't-1',
                variantKey: 'vk-1',
                externalVideoId: null,
                rowState: 'available',
              ),
              RemovedDownloadRow(
                trackId: null,
                variantKey: null,
                externalVideoId: 'vid-1',
                rowState: 'available',
              ),
            ],
            bulks: const <Map<String, Object?>>[],
            summary: null,
          );
      await tester.pump();
      expect(find.byType(DownloadProgressBar), findsNothing);
    });

    testWidgets('${shell.name}: la externa que el servidor identifica '
        '(external|vid -> track|…) se sigue pintando por su video_id', (
      WidgetTester tester,
    ) async {
      final bool isDesktop = shell == MeloraShell.desktop;
      tester.view.physicalSize = isDesktop
          ? const Size(1440, 4000)
          : const Size(412, 4000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            ...storeHasAuthority,
            ...quietDownloadsSync,
            platformOverrideProvider.overrideWithValue(shell),
            searchControllerProvider.overrideWith(
              () => StubSearchController(
                loadedSearchState(searchResponseFixture()),
              ),
            ),
          ],
          child: MaterialApp(
            theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
            home: isDesktop
                ? const Scaffold(body: DesktopSearchScreen())
                : const SearchScreen(),
          ),
        ),
      );
      final ProviderContainer container = ProviderScope.containerOf(
        tester.element(
          find.byType(isDesktop ? DesktopSearchScreen : SearchScreen),
        ),
      );
      if (isDesktop) {
        container.read(searchQueryControllerProvider.notifier).set('acdc');
      } else {
        await tester.enterText(find.byType(TextField), 'acdc');
      }
      final DownloadSyncStore store = container.read(
        downloadSyncStoreProvider.notifier,
      );
      store.applyChanged(
        version: 1,
        upserts: <DownloadListRow>[_downloading(externalVideoId: 'vid-1')],
        removed: const <RemovedDownloadRow>[],
        bulks: const <Map<String, Object?>>[],
        summary: null,
      );
      await tester.pump();
      expect(
        tester
            .widget<DownloadProgressBar>(find.byType(DownloadProgressBar))
            .fraction,
        closeTo(0.4, 1e-9),
      );

      store.applyChanged(
        version: 2,
        upserts: <DownloadListRow>[
          _downloading(
            trackId: 't-9',
            variantKey: 'vk-9',
            externalVideoId: 'vid-1',
            percent: 60,
          ),
        ],
        removed: const <RemovedDownloadRow>[
          RemovedDownloadRow(
            trackId: null,
            variantKey: null,
            externalVideoId: 'vid-1',
            rowState: 'downloading',
          ),
        ],
        bulks: const <Map<String, Object?>>[],
        summary: null,
      );
      await tester.pump();
      expect(
        tester
            .widget<DownloadProgressBar>(find.byType(DownloadProgressBar))
            .fraction,
        closeTo(0.6, 1e-9),
      );

      store.applyChanged(
        version: 3,
        upserts: const <DownloadListRow>[],
        removed: const <RemovedDownloadRow>[
          RemovedDownloadRow(
            trackId: 't-9',
            variantKey: 'vk-9',
            externalVideoId: 'vid-1',
            rowState: 'available',
          ),
        ],
        bulks: const <Map<String, Object?>>[],
        summary: null,
      );
      await tester.pump();
      expect(find.byType(DownloadProgressBar), findsNothing);
    });
  }
}
