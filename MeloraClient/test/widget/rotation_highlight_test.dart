// M15 U3a (D-240): rotar una pista desde una lista. El orden visible no
// cambia, asi que el feedback es el resaltado inmediato de la fila, el aviso
// «Downloads next» y, si el servidor rechaza, el aviso de error sin resaltado.
// Movil y escritorio.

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
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/rotation_highlight.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/rotation_highlight.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/realtime_fakes.dart' show StoppedRealtimeChannel;

class _GatedQueue implements DownloadQueueRepository {
  late final Completer<void> gate;
  RotateResult result = const RotateSuccess(
    RotateResponse(revision: 3, version: 77),
  );
  int calls = 0;

  @override
  Future<RotateResult> rotateBulkItem({
    required String baseUrl,
    required String bulkId,
    String? trackId,
    String? externalVideoId,
  }) async {
    calls++;
    await gate.future;
    return result;
  }

  @override
  Future<RotateResult> rotateJob({
    required String baseUrl,
    required String jobId,
  }) => throw StateError('U3a no rota por job');

  @override
  Future<PauseResult> pauseDownloads({required String baseUrl}) =>
      throw StateError('U3a no pausa');

  @override
  Future<PauseResult> resumeDownloads({required String baseUrl}) =>
      throw StateError('U3a no reanuda');
}

class _EmptyRows implements DownloadRowsRepository {
  @override
  Future<DownloadListResult> listDownloadRows({
    required String baseUrl,
  }) async => const DownloadListSuccess(
    DownloadListResponse(items: <DownloadInfoResponse>[]),
  );

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());
}

TrackListItem _queuedItem() {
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
    availableActions: const <TrackAction>[TrackAction.reprioritise],
    acquisitionJob: true,
  );
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('Resaltado al rotar en ${shell.name}', () {
      late _GatedQueue queue;

      setUp(() {
        queue = _GatedQueue();
        FakeSignedInSession.userId = 'user-a';
      });

      Future<void> pumpList(
        WidgetTester tester, {
        bool disableAnimations = false,
      }) async {
        queue.gate = Completer<void>();
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = shell == MeloraShell.desktop
            ? const Size(1500, 3000)
            : const Size(800, 3000);
        addTearDown(tester.view.reset);
        final List<TrackListItem> items = <TrackListItem>[_queuedItem()];
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              sessionControllerProvider.overrideWith(FakeSignedInSession.new),
              downloadQueueRepositoryProvider.overrideWithValue(queue),
              downloadRowsRepositoryProvider.overrideWithValue(_EmptyRows()),
              librarySavesRepositoryProvider.overrideWithValue(
                FakeLibrarySavesRepository(),
              ),
              serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
              platformOverrideProvider.overrideWithValue(shell),
              toastSchedulerProvider.overrideWithValue((_, _) {}),
              realtimeChannelControllerProvider.overrideWith(
                StoppedRealtimeChannel.new,
              ),
            ],
            child: MaterialApp(
              theme: shell == MeloraShell.desktop
                  ? MeloraTheme.desktop()
                  : MeloraTheme.mobile(),
              builder: (BuildContext context, Widget? child) => MediaQuery(
                data: MediaQuery.of(
                  context,
                ).copyWith(disableAnimations: disableAnimations),
                child: child!,
              ),
              home: Scaffold(
                body: DetailScaffold(
                  list: TrackList(
                    id: 'album-x',
                    kind: TrackListKind.album,
                    title: 'Album X',
                    items: items,
                    summary: TrackListDownloadSummary.from(items),
                    activeBulk: const ActiveBulk(
                      id: 'bulk-1',
                      state: BulkState.inProgress,
                    ),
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

      String? toastMessage(WidgetTester tester) => ProviderScope.containerOf(
        tester.element(find.byType(Scaffold).first),
      ).read(toastControllerProvider).message;

      /// Opacidad del fondo de acento de la fila.
      double highlightAlpha(WidgetTester tester) {
        final DecoratedBox box = tester.widget<DecoratedBox>(
          find
              .descendant(
                of: find.byType(RotationHighlight),
                matching: find.byType(DecoratedBox),
              )
              .first,
        );
        return ((box.decoration as BoxDecoration).color ?? Colors.transparent)
            .a;
      }

      testWidgets('se resalta antes de que responda el repositorio y el exito '
          'avisa «Downloads next»', (tester) async {
        await pumpList(tester);
        expect(highlightAlpha(tester), 0);

        await tester.tap(find.text('Queued Song'));
        await tester.pump();

        expect(queue.calls, 1);
        expect(highlightAlpha(tester), greaterThan(0));
        expect(toastMessage(tester), isNull);

        queue.gate.complete();
        await tester.pump();
        await tester.pump();

        expect(toastMessage(tester), AppStrings.downloadsNext);
        expect(highlightAlpha(tester), greaterThan(0));

        await tester.pump(
          rotationHighlightDuration + const Duration(seconds: 1),
        );
        expect(highlightAlpha(tester), 0);
      });

      testWidgets('el resaltado se desvanece poco a poco', (tester) async {
        await pumpList(tester);
        await tester.tap(find.text('Queued Song'));
        await tester.pump();
        final double start = highlightAlpha(tester);

        await tester.pump(const Duration(milliseconds: 600));

        final double middle = highlightAlpha(tester);
        expect(middle, lessThan(start));
        expect(middle, greaterThan(0));

        queue.gate.complete();
        await tester.pump(rotationHighlightDuration);
        await tester.pump();
      });

      testWidgets('si el servidor rechaza: aviso de error y sin resaltado', (
        tester,
      ) async {
        queue.result = const RotateFailure(DownloadQueueErrorCode.rateLimited);
        await pumpList(tester);

        await tester.tap(find.text('Queued Song'));
        await tester.pump();
        expect(highlightAlpha(tester), greaterThan(0));

        queue.gate.complete();
        await tester.pump();
        await tester.pump();

        expect(toastMessage(tester), AppStrings.downloadRequestFailed);
        expect(highlightAlpha(tester), 0);

        // El plazo planificado ya no se cancela: se deja vencer (no hace nada).
        await tester.pump(rotationHighlightDuration);
      });

      testWidgets('con disableAnimations el resaltado no anima', (
        tester,
      ) async {
        await pumpList(tester, disableAnimations: true);
        await tester.tap(find.text('Queued Song'));
        await tester.pump();
        final double start = highlightAlpha(tester);
        expect(start, greaterThan(0));

        await tester.pump(const Duration(milliseconds: 600));
        expect(highlightAlpha(tester), start);

        queue.gate.complete();
        await tester.pump(rotationHighlightDuration);
        await tester.pump();
        expect(highlightAlpha(tester), 0);
      });
    });
  }
}
