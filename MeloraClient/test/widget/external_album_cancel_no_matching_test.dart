// Criterio heredado de M14 (M19 C8b): en un álbum externo con un «Download all»
// en curso, cancelar emite `downloads.changed` con los `removed`, y ninguna fila
// vuelve a quedarse en «Matching» -- ni tras una foto REST posterior, ni tras
// una foto del canal y su relectura por `track-rows/lookup`. La página no tiene
// superposición propia que retenga el último estado: manda el almacén.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/bulk_downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/external_album_live_rows.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/realtime_fakes.dart' show storeHasAuthority;

const String _albumId = 'MPREb_abc';
const String _videoNine = 'vid-9aaaaaa';
const String _videoTen = 'vid-10bbbbb';

final String _matchingLabel = AppStrings.availabilityLabel(
  Availability.matching,
  MeloraShell.mobile,
);
final String _notAvailableLabel = AppStrings.availabilityLabel(
  Availability.notAvailable,
  MeloraShell.mobile,
);

DownloadListRow _matching(String videoId) => DownloadListRow(
  jobId: 'job-$videoId',
  trackId: null,
  variantKey: null,
  state: 'matching',
  rowState: DownloadRowState.matching,
  phase: null,
  bytesDone: null,
  bytesTotal: null,
  percent: null,
  speedBps: null,
  etaS: null,
  failureReason: null,
  failureClass: null,
  resolutionId: null,
  externalVideoId: videoId,
  displaySnapshot: null,
);

RemovedDownloadRow _cancelled(String videoId) => RemovedDownloadRow(
  trackId: null,
  variantKey: null,
  externalVideoId: videoId,
  rowState: 'not_available',
);

Map<String, dynamic> _providerRow(String videoId, String title) =>
    <String, dynamic>{
      'video_id': videoId,
      'title': title,
      'artists': <dynamic>['AC/DC'],
      'album_title': 'Live Album',
      'duration_ms': 200000,
      'explicit': false,
    };

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    testWidgets(
      '${shell.name}: cancelar no deja ninguna fila en Matching, ni tras una '
      'foto REST ni tras una foto del canal y su relectura',
      (tester) async {
        tester.view.physicalSize = shell == MeloraShell.desktop
            ? const Size(1440, 4000)
            : const Size(412, 4000);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.reset);
        FakeSignedInSession.userId = 'user-a';
        final FakeExternalPageRepository pages = FakeExternalPageRepository(
          albumResult: ExternalPageSuccess<ExternalAlbumPage>(
            ExternalAlbumPage.fromJson(<String, dynamic>{
              'album': <String, dynamic>{
                'browse_id': _albumId,
                'title': 'Live Album',
                'artists': <dynamic>['AC/DC'],
                'year': 1992,
              },
              'tracks': <dynamic>[
                _providerRow(_videoNine, 'Nine'),
                _providerRow(_videoTen, 'Ten'),
              ],
              'external': <String, dynamic>{'status': 'ok'},
              'track_list': <String, dynamic>{
                'kind': 'album',
                'supports_bulk_download': true,
              },
              'active_bulk': <String, dynamic>{
                'id': 'bulk-1',
                'state': BulkState.inProgress.wire,
              },
            }),
          ),
        );
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              ...storeHasAuthority,
              ...quietDownloadRowsReader,
              platformOverrideProvider.overrideWithValue(shell),
              toastSchedulerProvider.overrideWithValue((_, _) {}),
              playbackSchedulerProvider.overrideWithValue((_, _) {}),
              librarySavesRepositoryProvider.overrideWithValue(
                FakeLibrarySavesRepository(),
              ),
              sessionControllerProvider.overrideWith(FakeSignedInSession.new),
              externalPageRepositoryProvider.overrideWithValue(pages),
            ],
            child: MaterialApp(
              theme: shell == MeloraShell.desktop
                  ? MeloraTheme.desktop()
                  : MeloraTheme.mobile(),
              home: const Scaffold(
                body: ExternalAlbumScreen(browseId: _albumId),
              ),
            ),
          ),
        );
        for (int i = 0; i < 10; i++) {
          await tester.pump(const Duration(milliseconds: 50));
        }
        final ProviderContainer container = ProviderScope.containerOf(
          tester.element(find.byType(Scaffold).first),
        );
        final DownloadSyncStore store = container.read(
          downloadSyncStoreProvider.notifier,
        );

        // El lote está en marcha: el almacén dice que las dos están emparejando.
        store.applyChanged(
          version: 10,
          upserts: <DownloadListRow>[
            _matching(_videoNine),
            _matching(_videoTen),
          ],
          removed: const <RemovedDownloadRow>[],
          bulks: const <Map<String, Object?>>[],
          summary: null,
        );
        await tester.pump();
        expect(find.text(_matchingLabel), findsWidgets);

        // Se cancela: `downloads.changed` con los `removed`.
        store.applyChanged(
          version: 11,
          upserts: const <DownloadListRow>[],
          removed: <RemovedDownloadRow>[
            _cancelled(_videoNine),
            _cancelled(_videoTen),
          ],
          bulks: const <Map<String, Object?>>[],
          summary: null,
        );
        await tester.pump();
        expect(find.text(_matchingLabel), findsNothing);

        // Foto REST posterior: sin filas; lo que salió sigue saliendo.
        store.applySnapshot(
          version: 12,
          rows: const <DownloadListRow>[],
          summary: const DownloadRowsSummary(),
          isFromChannel: false,
        );
        await tester.pump();
        expect(find.text(_matchingLabel), findsNothing);

        // Foto del canal y su relectura por `lookup` (C7d).
        store.applySnapshot(
          version: 13,
          rows: const <DownloadListRow>[],
          summary: const DownloadRowsSummary(),
          isFromChannel: true,
        );
        container
            .read(externalAlbumLiveRowsProvider(_albumId).notifier)
            .reread();
        await tester.pumpAndSettle();
        expect(pages.lookupCalls, isNotEmpty);
        expect(find.text(_matchingLabel), findsNothing);
        expect(find.text('2 $_notAvailableLabel'), findsOneWidget);
      },
    );
  }
}
