// M15 C2 (D-227): tocar una fila en cola rota su lote. En las listas el
// repositorio recibe `rotateBulkItem(bulk, pista)`; en Downloads, `rotateJob`.
// Sin optimismo: la respuesta sube el suelo del almacen, y un doble toque es
// una sola peticion. Todo contra el repositorio falso: el servidor todavia no
// tiene estos endpoints.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/download_queue_repository.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/bulk.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/features/downloads/desktop_downloads_screen.dart';
import 'package:melora_client/features/downloads/downloads_screen.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/optimism_scheduler.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/import_sync.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/inert_import_sync.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;
import '../support/realtime_fakes.dart' show StoppedRealtimeChannel;

const int _responseVersion = 77;

class _FakeQueue implements DownloadQueueRepository {
  final List<String> calls = <String>[];
  Completer<void>? gate;
  RotateResult result = const RotateSuccess(
    RotateResponse(revision: 3, version: _responseVersion),
  );

  @override
  Future<RotateResult> rotateBulkItem({
    required String baseUrl,
    required String bulkId,
    String? trackId,
    String? externalVideoId,
  }) async {
    calls.add('bulk:$bulkId:${trackId ?? 'ext:$externalVideoId'}');
    await gate?.future;
    return result;
  }

  @override
  Future<RotateResult> rotateJob({
    required String baseUrl,
    required String jobId,
  }) async {
    calls.add('job:$jobId');
    await gate?.future;
    return result;
  }

  @override
  Future<PauseResult> pauseDownloads({required String baseUrl}) =>
      throw StateError('C2 no pausa');

  @override
  Future<PauseResult> resumeDownloads({required String baseUrl}) =>
      throw StateError('C2 no reanuda');
}

class _FakeRows implements DownloadRowsRepository {
  _FakeRows(this.rows);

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
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());
}

DownloadListRow _downloadRow(
  DownloadRowState rowState, {
  required String? jobId,
  required String title,
  DownloadQueueWait? queueWait,
  bool? reprioritizable,
  String? bulkId,
  String? trackId,
}) => DownloadListRow(
  jobId: jobId,
  trackId: trackId ?? 't-$jobId',
  variantKey: 'v',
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
  externalVideoId: null,
  displaySnapshot: DownloadDisplaySnapshot(
    title: title,
    artists: const <String>['Some Artist'],
    durationMs: 215000,
    thumbnail: null,
  ),
  queuePosition: 2,
  queueWait: queueWait,
  reprioritizable: reprioritizable,
  bulkId: bulkId,
);

TrackListItem _queuedItem({required List<TrackAction> actions}) {
  const Track track = Track(
    id: 't1',
    title: 'Queued Song',
    artistId: 'artist-x',
    artistName: 'Artist X',
    albumId: 'album-x',
    albumName: 'Album X',
    duration: Duration(minutes: 3),
    artworkId: 't1',
    trackNumber: 1,
    isExplicit: false,
    variantKey: 'vk-t1',
  );
  return TrackListItem(
    track: track,
    artwork: Artwork(id: track.artworkId!),
    availability: Availability.queued,
    playbackState: PlaybackState.idle,
    duration: track.duration,
    availableActions: actions,
    acquisitionJob: true,
  );
}

void main() {
  late _FakeQueue queue;

  setUp(() {
    queue = _FakeQueue();
    FakeSignedInSession.userId = 'user-a';
  });

  ProviderContainer containerOf(WidgetTester tester) =>
      ProviderScope.containerOf(tester.element(find.byType(Scaffold).first));

  int? rowsFloor(WidgetTester tester) =>
      containerOf(tester).read(downloadSyncStoreProvider).rowsFloor;

  String? toastMessage(WidgetTester tester) =>
      containerOf(tester).read(toastControllerProvider).message;

  Future<void> pumpList(
    WidgetTester tester,
    List<TrackAction> actions, {
    bool withActiveBulk = true,
  }) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(800, 3000);
    addTearDown(tester.view.reset);
    final List<TrackListItem> items = <TrackListItem>[
      _queuedItem(actions: actions),
    ];
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          importSyncProvider.overrideWith(InertImportSync.new),
          downloadQueueRepositoryProvider.overrideWithValue(queue),
          downloadRowsRepositoryProvider.overrideWithValue(_FakeRows([])),
          librarySavesRepositoryProvider.overrideWithValue(
            FakeLibrarySavesRepository(),
          ),
          serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
          optimismSchedulerProvider.overrideWithValue((_, _) {}),
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          toastSchedulerProvider.overrideWithValue((_, _) {}),
          realtimeChannelControllerProvider.overrideWith(
            StoppedRealtimeChannel.new,
          ),
        ],
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: Scaffold(
            body: DetailScaffold(
              list: TrackList(
                id: 'album-x',
                kind: TrackListKind.album,
                title: 'Album X',
                items: items,
                summary: TrackListDownloadSummary.from(items),
                activeBulk: withActiveBulk
                    ? const ActiveBulk(
                        id: 'bulk-1',
                        state: BulkState.inProgress,
                      )
                    : null,
              ),
              kicker: 'Album',
              meta: 'meta',
            ),
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump();
  }

  group('Lista con lote activo', () {
    testWidgets('(a) tocar una fila en cola con reprioritise rota su lote y '
        'sube el suelo', (tester) async {
      await pumpList(tester, const <TrackAction>[TrackAction.reprioritise]);
      expect(rowsFloor(tester), isNull);

      await tester.tap(find.text('Queued Song'));
      await tester.pump();
      await tester.pump();

      expect(queue.calls, <String>['bulk:bulk-1:t1']);
      expect(rowsFloor(tester), _responseVersion);
      expect(toastMessage(tester), AppStrings.downloadsNext);
      await tester.pump(const Duration(seconds: 2));
    });

    testWidgets('(c) sin reprioritise no se llama a rotar', (tester) async {
      await pumpList(tester, const <TrackAction>[]);

      await tester.tap(find.text('Queued Song'));
      await tester.pump();
      await tester.pump();

      expect(queue.calls, isEmpty);
      expect(rowsFloor(tester), isNull);
      expect(toastMessage(tester), isNull);
    });

    testWidgets('(R4-M2) sin lote activo la hoja no ofrece Reprioritise', (
      tester,
    ) async {
      await pumpList(tester, const <TrackAction>[
        TrackAction.reprioritise,
        TrackAction.playNext,
      ], withActiveBulk: false);

      await tester.longPress(find.text('Queued Song'));
      await tester.pumpAndSettle();

      expect(find.text(AppStrings.actionReprioritise), findsNothing);
      expect(find.text(AppStrings.actionPlayNext), findsOneWidget);
    });

    testWidgets('con lote activo la hoja si ofrece Reprioritise', (
      tester,
    ) async {
      await pumpList(tester, const <TrackAction>[
        TrackAction.reprioritise,
        TrackAction.playNext,
      ]);

      await tester.longPress(find.text('Queued Song'));
      await tester.pumpAndSettle();

      expect(find.text(AppStrings.actionReprioritise), findsOneWidget);
    });

    testWidgets('(d) un 429 muestra el aviso generico', (tester) async {
      queue.result = const RotateFailure(DownloadQueueErrorCode.rateLimited);
      await pumpList(tester, const <TrackAction>[TrackAction.reprioritise]);

      await tester.tap(find.text('Queued Song'));
      await tester.pump();
      await tester.pump();

      expect(queue.calls, hasLength(1));
      expect(toastMessage(tester), AppStrings.downloadRequestFailed);
      expect(rowsFloor(tester), isNull);
    });

    for (final DownloadQueueErrorCode code in <DownloadQueueErrorCode>[
      DownloadQueueErrorCode.notQueued,
      DownloadQueueErrorCode.notInBulk,
    ]) {
      testWidgets('un 409 ${code.name} avisa que la cola cambio', (
        tester,
      ) async {
        queue.result = RotateFailure(code);
        await pumpList(tester, const <TrackAction>[TrackAction.reprioritise]);

        await tester.tap(find.text('Queued Song'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, hasLength(1));
        expect(toastMessage(tester), AppStrings.downloadQueueChanged);
      });
    }

    testWidgets('(e) un doble toque manda una sola peticion', (tester) async {
      queue.gate = Completer<void>();
      await pumpList(tester, const <TrackAction>[TrackAction.reprioritise]);

      await tester.tap(find.text('Queued Song'));
      await tester.pump();
      await tester.tap(find.text('Queued Song'));
      await tester.pump();
      queue.gate!.complete();
      await tester.pump();
      await tester.pump();

      expect(queue.calls, hasLength(1));
      expect(rowsFloor(tester), _responseVersion);
    });
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Downloads en ${shell.name}', () {
      Future<void> pumpDownloads(
        WidgetTester tester,
        List<DownloadListRow> rows,
      ) async {
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = shell == MeloraShell.desktop
            ? const Size(1500, 3000)
            : const Size(800, 3000);
        addTearDown(tester.view.reset);
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              sessionControllerProvider.overrideWith(FakeSignedInSession.new),
              importSyncProvider.overrideWith(InertImportSync.new),
              downloadQueueRepositoryProvider.overrideWithValue(queue),
              downloadRowsRepositoryProvider.overrideWithValue(_FakeRows(rows)),
              serverDownloadsPollSchedulerProvider.overrideWithValue(
                ManualPollScheduler().call,
              ),
              platformOverrideProvider.overrideWithValue(shell),
              toastSchedulerProvider.overrideWithValue((_, _) {}),
              optimismSchedulerProvider.overrideWithValue((_, _) {}),
              realtimeChannelControllerProvider.overrideWith(
                StoppedRealtimeChannel.new,
              ),
            ],
            child: MaterialApp(
              theme: shell == MeloraShell.desktop
                  ? MeloraTheme.desktop()
                  : MeloraTheme.mobile(),
              home: Scaffold(
                body: shell == MeloraShell.desktop
                    ? const DesktopDownloadsScreen()
                    : const DownloadsScreen(),
              ),
            ),
          ),
        );
        await tester.pump();
        await tester.pump();
      }

      testWidgets('(b) tocar una fila en cola llama a rotateJob y sube el '
          'suelo', (tester) async {
        await pumpDownloads(tester, <DownloadListRow>[
          _downloadRow(
            DownloadRowState.queued,
            jobId: 'job-1',
            title: 'Song Q1',
            reprioritizable: true,
          ),
        ]);
        expect(rowsFloor(tester), isNull);

        await tester.tap(find.text('Song Q1'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, <String>['job:job-1']);
        expect(rowsFloor(tester), _responseVersion);
      });

      testWidgets('reprioritizable: false no rota aunque este en cola', (
        tester,
      ) async {
        await pumpDownloads(tester, <DownloadListRow>[
          _downloadRow(
            DownloadRowState.queued,
            jobId: 'job-1',
            title: 'Song Q1',
            reprioritizable: false,
          ),
        ]);

        await tester.tap(find.text('Song Q1'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, isEmpty);
      });

      testWidgets('reprioritizable: true rota', (tester) async {
        await pumpDownloads(tester, <DownloadListRow>[
          _downloadRow(
            DownloadRowState.queued,
            jobId: 'job-1',
            title: 'Song Q1',
            reprioritizable: true,
          ),
        ]);

        await tester.tap(find.text('Song Q1'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, <String>['job:job-1']);
      });

      testWidgets('(R4-H1) fila diferida con bulk_id y track_id rota su lote', (
        tester,
      ) async {
        await pumpDownloads(tester, <DownloadListRow>[
          _downloadRow(
            DownloadRowState.queued,
            jobId: null,
            trackId: 't-def',
            bulkId: 'bulk-9',
            title: 'Song Deferred',
            reprioritizable: true,
          ),
        ]);

        await tester.tap(find.text('Song Deferred'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, <String>['bulk:bulk-9:t-def']);
        expect(rowsFloor(tester), _responseVersion);
      });

      testWidgets('fila diferida sin bulk_id no es tocable', (tester) async {
        await pumpDownloads(tester, <DownloadListRow>[
          _downloadRow(
            DownloadRowState.queued,
            jobId: null,
            trackId: 't-def',
            title: 'Song Deferred',
            reprioritizable: true,
          ),
        ]);

        await tester.tap(find.text('Song Deferred'));
        await tester.pump();

        expect(queue.calls, isEmpty);
      });

      testWidgets('(R4-M1) sin reprioritizable (servidor anterior) no rota', (
        tester,
      ) async {
        await pumpDownloads(tester, <DownloadListRow>[
          _downloadRow(
            DownloadRowState.queued,
            jobId: 'job-1',
            title: 'Song Q1',
          ),
        ]);

        await tester.tap(find.text('Song Q1'));
        await tester.pump();

        expect(queue.calls, isEmpty);
      });

      testWidgets('Paused by you no rota', (tester) async {
        await pumpDownloads(tester, <DownloadListRow>[
          _downloadRow(
            DownloadRowState.queued,
            jobId: 'job-1',
            title: 'Song Q1',
            queueWait: DownloadQueueWait.pausedByYou,
          ),
        ]);

        await tester.tap(find.text('Song Q1'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, isEmpty);
      });

      testWidgets('(d) un 429 avisa y (e) un doble toque es una sola '
          'peticion', (tester) async {
        queue.result = const RotateFailure(DownloadQueueErrorCode.rateLimited);
        queue.gate = Completer<void>();
        await pumpDownloads(tester, <DownloadListRow>[
          _downloadRow(
            DownloadRowState.queued,
            jobId: 'job-1',
            title: 'Song Q1',
            reprioritizable: true,
          ),
        ]);

        await tester.tap(find.text('Song Q1'));
        await tester.pump();
        await tester.tap(find.text('Song Q1'));
        await tester.pump();
        queue.gate!.complete();
        await tester.pump();
        await tester.pump();

        expect(queue.calls, hasLength(1));
        expect(toastMessage(tester), AppStrings.downloadRequestFailed);
      });
    });
  }
}
