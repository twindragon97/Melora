// M19 C5: Liked superpone el estado del almacén de descargas sobre sus filas.
// Una fila puesta en el almacén por `applyChanged` cambia en la lista sin
// pasar por `LikedSongsController`, en las dos shells.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/library/desktop_library_screen.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/download_sync_store.dart';
import '../support/realtime_fakes.dart' show storeHasAuthority;
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/download_progress_bar.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_rows.dart';

DownloadListRow _storeRow({
  required DownloadRowState rowState,
  double? percent,
}) => DownloadListRow(
  jobId: 'job-1',
  trackId: 'a',
  variantKey: 'vk-a',
  state: rowState.name,
  rowState: rowState,
  phase: null,
  bytesDone: null,
  bytesTotal: null,
  percent: percent,
  speedBps: null,
  etaS: null,
  failureReason: null,
  failureClass: null,
  resolutionId: null,
  externalVideoId: null,
  displaySnapshot: null,
);

Future<ProviderContainer> _pump(WidgetTester tester, MeloraShell shell) async {
  FakeSignedInSession.userId = 'user-a';
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 6000)
      : const Size(412, 6000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
    likedEntries: <LikedTrackEntry>[
      LikedTrackEntry(
        addedAt: DateTime.utc(2026, 10, 18),
        row: buildPlaylistEntry(
          'liked-a',
          'a',
          availability: Availability.notAvailable,
        ).row,
      ),
    ],
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        ...storeHasAuthority,
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        librarySavesRepositoryProvider.overrideWithValue(server),
        likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
      ],
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        home: shell == MeloraShell.desktop
            ? const DesktopLibraryScreen(tab: DesktopLibraryTab.liked)
            : const LikedSongsScreen(),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return ProviderScope.containerOf(tester.element(find.byType(MaterialApp)));
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    testWidgets('${shell.name}: una fila del almacén cambia la de Liked', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = await _pump(tester, shell);
      final String downloadingLabel = AppStrings.availabilityLabel(
        Availability.downloading,
        shell,
      );
      expect(find.text(downloadingLabel), findsNothing);
      expect(find.byType(DownloadProgressBar), findsNothing);

      container
          .read(downloadSyncStoreProvider.notifier)
          .applyChanged(
            version: 1,
            upserts: <DownloadListRow>[
              _storeRow(rowState: DownloadRowState.downloading, percent: 40),
            ],
            removed: const <RemovedDownloadRow>[],
            bulks: const <Map<String, Object?>>[],
            summary: null,
          );
      await tester.pump();

      if (shell == MeloraShell.mobile) {
        expect(find.text(downloadingLabel), findsWidgets);
      }
      final DownloadProgressBar bar = tester.widget(
        find.byType(DownloadProgressBar),
      );
      expect(bar.fraction, closeTo(0.4, 1e-9));

      container
          .read(downloadSyncStoreProvider.notifier)
          .applyChanged(
            version: 2,
            upserts: const <DownloadListRow>[],
            removed: <RemovedDownloadRow>[
              const RemovedDownloadRow(
                trackId: 'a',
                variantKey: 'vk-a',
                externalVideoId: null,
                rowState: 'available',
              ),
            ],
            bulks: const <Map<String, Object?>>[],
            summary: null,
          );
      await tester.pump();

      expect(find.byType(DownloadProgressBar), findsNothing);
      expect(find.text(downloadingLabel), findsNothing);
    });
  }
}
