// M19 C7b: el álbum externo y la página de artista externo superponen el
// estado del almacén de descargas encima de lo que pintan; no tienen
// superposición propia (C8): manda el almacén.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/bulk_downloads_repository.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/features/search/external_artist_screen.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/realtime_channel_controller.dart'
    show realtimeChannelControllerProvider;
import '../support/realtime_fakes.dart' show OpenRealtimeChannel;
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart'
    show serverDownloadsPollSchedulerProvider;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/quiet_downloads_sync.dart';

const String _albumId = 'MPREb_abc';
const String _artistId = 'UC_abc';
const String _videoNine = 'vid-9aaaaaa';

final String _matchingLabel = AppStrings.availabilityLabel(
  Availability.matching,
  MeloraShell.mobile,
);
final String _queuedLabel = AppStrings.availabilityLabel(
  Availability.queued,
  MeloraShell.mobile,
);

/// Almacén que ya tiene la foto con [seed]: con el canal abierto y foto, el
/// lector de `view=rows` no lee al montarse (R14-M3), así que las filas
/// iniciales entran por aquí y no por el repositorio.
class _SeededStore extends DownloadSyncStore {
  _SeededStore(this.seed);

  final List<DownloadListRow> seed;

  @override
  DownloadSyncState build() => super.build().copyWith(
    hasRowsSnapshot: true,
    rows: <String, DownloadListRow>{
      for (final DownloadListRow row in seed) row.key: row,
    },
  );
}

DownloadListRow _row(
  DownloadRowState rowState, {
  String? trackId,
  String? variantKey,
  String? externalVideoId = _videoNine,
}) => DownloadListRow(
  jobId: 'job-1',
  trackId: trackId,
  variantKey: variantKey,
  state: rowState.name,
  rowState: rowState,
  phase: null,
  bytesDone: null,
  bytesTotal: null,
  percent: null,
  speedBps: null,
  etaS: null,
  failureReason: null,
  failureClass: null,
  resolutionId: null,
  externalVideoId: externalVideoId,
  displaySnapshot: null,
);

class _PageRows implements DownloadRowsRepository {
  _PageRows(this.rows);

  final List<DownloadListRow> rows;

  @override
  Future<DownloadListResult> listDownloadRows({
    required String baseUrl,
  }) async => DownloadListSuccess(
    DownloadListResponse(items: const <DownloadInfoResponse>[], rows: rows),
  );

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) => throw UnimplementedError();
}

class _ActiveBulk implements BulkDownloadsRepository {
  @override
  Future<BulkDownloadsResult<BulkSummary>> get({
    required String baseUrl,
    required String bulkId,
  }) async => BulkDownloadsSuccess<BulkSummary>(
    BulkSummary(
      id: bulkId,
      source: const BulkSource(kind: BulkSourceKind.unknown, id: ''),
      state: BulkState.inProgress,
      createdAt: null,
      itemCount: 1,
      downloadSummary: null,
      revision: null,
    ),
  );

  @override
  dynamic noSuchMethod(Invocation invocation) => throw UnimplementedError();
}

Map<String, dynamic> _providerRow() => <String, dynamic>{
  'video_id': _videoNine,
  'title': 'Nine',
  'artists': <dynamic>['AC/DC'],
  'album_title': 'Live Album',
  'duration_ms': 200000,
  'explicit': false,
};

Future<ProviderContainer> _pump(
  WidgetTester tester,
  MeloraShell shell,
  Widget screen, {
  required FakeExternalPageRepository pages,
  List<DownloadListRow> pageRows = const <DownloadListRow>[],
}) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  FakeSignedInSession.userId = 'user-a';
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        realtimeChannelControllerProvider.overrideWith(OpenRealtimeChannel.new),
        downloadSyncStoreProvider.overrideWith(
          () => _SeededStore(pageRows),
        ),
        ...quietDownloadsSync,
        platformOverrideProvider.overrideWithValue(shell),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        externalPageRepositoryProvider.overrideWithValue(pages),
        downloadRowsRepositoryProvider.overrideWithValue(_PageRows(pageRows)),
        bulkDownloadsRepositoryProvider.overrideWithValue(_ActiveBulk()),
      ],
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        home: Scaffold(body: screen),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
  return ProviderScope.containerOf(tester.element(find.byType(Scaffold).first));
}

FakeExternalPageRepository _albumPages() => FakeExternalPageRepository(
  albumResult: ExternalPageSuccess<ExternalAlbumPage>(
    ExternalAlbumPage.fromJson(<String, dynamic>{
      'album': <String, dynamic>{
        'browse_id': _albumId,
        'title': 'Live Album',
        'artists': <dynamic>['AC/DC'],
        'year': 1992,
      },
      'tracks': <dynamic>[_providerRow()],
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

FakeExternalPageRepository _artistPages() => FakeExternalPageRepository(
  artistResult: ExternalPageSuccess<ExternalArtistPage>(
    ExternalArtistPage.fromJson(<String, dynamic>{
      'artist': <String, dynamic>{
        'browse_id': _artistId,
        'name': 'AC/DC',
        'monthly_listeners': null,
        'description': null,
      },
      'top_tracks': <dynamic>[_providerRow()],
      'albums': <dynamic>[],
      'singles': <dynamic>[],
      'related': <dynamic>[],
      'external': <String, dynamic>{'status': 'ok'},
    }),
  ),
);

void _storeUpsert(ProviderContainer container, DownloadListRow row) => container
    .read(downloadSyncStoreProvider.notifier)
    .applyChanged(
      version: 10,
      upserts: <DownloadListRow>[row],
      removed: const <RemovedDownloadRow>[],
      bulks: const <Map<String, Object?>>[],
      summary: null,
    );

void _storeCancelled(ProviderContainer container) => container
    .read(downloadSyncStoreProvider.notifier)
    .applyChanged(
      version: 11,
      upserts: const <DownloadListRow>[],
      removed: const <RemovedDownloadRow>[
        RemovedDownloadRow(
          trackId: null,
          variantKey: null,
          externalVideoId: _videoNine,
          rowState: 'not_available',
        ),
      ],
      bulks: const <Map<String, Object?>>[],
      summary: null,
    );

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}: álbum externo', () {
      testWidgets(
        'un removed not_available del almacén quita el Matching de la '
        'superposición propia',
        (tester) async {
          final ProviderContainer container = await _pump(
            tester,
            shell,
            const ExternalAlbumScreen(browseId: _albumId),
            pages: _albumPages(),
            pageRows: <DownloadListRow>[_row(DownloadRowState.matching)],
          );
          expect(find.text(_matchingLabel), findsOneWidget);

          _storeCancelled(container);
          await tester.pump();

          expect(find.text(_matchingLabel), findsNothing);
        },
      );

      testWidgets(
        'una fila que el almacén identifica como pista local sigue casando '
        'por el índice',
        (tester) async {
          final ProviderContainer container = await _pump(
            tester,
            shell,
            const ExternalAlbumScreen(browseId: _albumId),
            pages: _albumPages(),
            pageRows: <DownloadListRow>[_row(DownloadRowState.matching)],
          );
          expect(find.text(_matchingLabel), findsOneWidget);

          _storeUpsert(
            container,
            _row(DownloadRowState.queued, trackId: 't-9', variantKey: 'vk-9'),
          );
          await tester.pump();

          expect(find.text(_matchingLabel), findsNothing);
          expect(find.text(_queuedLabel), findsWidgets);
        },
      );
    });
  }

  group('mobile: artista externo', () {
    testWidgets(
      'el almacén pinta la fila y un removed not_available la devuelve a su '
      'estado',
      (tester) async {
        final ProviderContainer container = await _pump(
          tester,
          MeloraShell.mobile,
          const ExternalArtistScreen(browseId: _artistId),
          pages: _artistPages(),
        );
        expect(find.text(_matchingLabel), findsNothing);

        _storeUpsert(container, _row(DownloadRowState.matching));
        await tester.pump();
        expect(find.text(_matchingLabel), findsOneWidget);

        _storeCancelled(container);
        await tester.pump();
        expect(find.text(_matchingLabel), findsNothing);
      },
    );

    testWidgets('una fila externa que pasa a track|… sigue casando', (
      tester,
    ) async {
      final ProviderContainer container = await _pump(
        tester,
        MeloraShell.mobile,
        const ExternalArtistScreen(browseId: _artistId),
        pages: _artistPages(),
      );
      _storeUpsert(
        container,
        _row(DownloadRowState.matching, trackId: 't-9', variantKey: 'vk-9'),
      );
      await tester.pump();
      expect(find.text(_matchingLabel), findsOneWidget);
    });
  });
}
