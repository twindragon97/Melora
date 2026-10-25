// M15 W1: tocar una pista en cola de una lista la sube aunque la lista se
// abriera antes de «Download all» (sin `reprioritise`) o no tenga el lote
// activo. Manda la fila del almacén de descargas: `reprioritizable` y
// `bulk_id`/`job_id`. Álbum de catálogo y álbum externo, móvil y escritorio.

import 'package:flutter/gestures.dart' show kSecondaryMouseButton;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/download_queue_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/catalog/catalog_album_screen.dart';
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/state/external_album_live_rows.dart';
import 'package:melora_client/state/optimism_scheduler.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/rotation_highlight.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/download_store_rows.dart';
import '../support/fake_catalog_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/realtime_fakes.dart' show OpenRealtimeChannel;
import '../support/search_screen_fixtures.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';

const String _browseId = 'MPREb_abc';
const String _videoNine = 'vid-9aaaaaa';

class _SessionWithManage extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: const <Permission>{Permission.downloadsManageOwn},
  );
}

class _FakeQueue implements DownloadQueueRepository {
  final List<String> calls = <String>[];

  @override
  Future<RotateResult> rotateBulkItem({
    required String baseUrl,
    required String bulkId,
    String? trackId,
    String? externalVideoId,
  }) async {
    calls.add('bulk:$bulkId:${trackId ?? 'ext:$externalVideoId'}');
    return const RotateSuccess(RotateResponse(revision: 3, version: 90));
  }

  @override
  Future<RotateResult> rotateJob({
    required String baseUrl,
    required String jobId,
  }) async {
    calls.add('job:$jobId');
    return const RotateSuccess(RotateResponse(revision: 3, version: 90));
  }

  @override
  Future<PauseResult> pauseDownloads({required String baseUrl}) =>
      throw StateError('W1 no pausa');

  @override
  Future<PauseResult> resumeDownloads({required String baseUrl}) =>
      throw StateError('W1 no reanuda');
}

DownloadListRow _queuedRow(
  String trackId, {
  bool? reprioritizable,
  String? jobId,
  String? bulkId,
  DownloadQueueWait? queueWait,
  String? variantKey,
}) => DownloadListRow(
  jobId: jobId,
  trackId: trackId,
  variantKey: variantKey,
  state: 'queued',
  rowState: DownloadRowState.queued,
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
  displaySnapshot: null,
  queuePosition: 2,
  queueWait: queueWait,
  reprioritizable: reprioritizable,
  bulkId: bulkId,
);

/// Fila diferida en «Matching…» (X5, D-243): sin `job_id`, con lote, y con
/// `track_id` si ya esta en el catalogo o solo con `external_video_id` si no.
DownloadListRow _matchingRow({
  String? trackId,
  String? externalVideoId,
  String? variantKey,
  bool? reprioritizable,
}) => DownloadListRow(
  jobId: null,
  trackId: trackId,
  variantKey: variantKey,
  state: 'resolving',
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
  externalVideoId: externalVideoId,
  displaySnapshot: null,
  queuePosition: null,
  queueWait: null,
  reprioritizable: reprioritizable,
  bulkId: 'bulk-9',
);

List<Override> _commonOverrides(MeloraShell shell, _FakeQueue queue) => [
  ...quietDownloadRowsReader,
  realtimeChannelControllerProvider.overrideWith(OpenRealtimeChannel.new),
  platformOverrideProvider.overrideWithValue(shell),
  sessionControllerProvider.overrideWith(_SessionWithManage.new),
  downloadQueueRepositoryProvider.overrideWithValue(queue),
  toastSchedulerProvider.overrideWithValue((_, _) {}),
  optimismSchedulerProvider.overrideWithValue((_, _) {}),
  playbackSchedulerProvider.overrideWithValue((_, _) {}),
  librarySavesRepositoryProvider.overrideWithValue(
    FakeLibrarySavesRepository(),
  ),
];

Future<ProviderContainer> _mount(
  WidgetTester tester,
  MeloraShell shell,
  Widget screen,
  List<Override> overrides,
) async {
  FakeSignedInSession.userId = 'user-a';
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  addTearDown(tester.view.reset);
  final ProviderContainer container = ProviderContainer(overrides: overrides);
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        home: Scaffold(body: screen),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  channelSnapshot(container, const <DownloadListRow>[]);
  await tester.pump();
  return container;
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}: álbum de catálogo', () {
      late _FakeQueue queue;
      late ProviderContainer container;

      setUp(() => queue = _FakeQueue());

      // El álbum se abre con la pista en cola pero SIN `reprioritise` ni lote
      // activo (abierto antes de «Download all», o encolada por otro lote).
      Future<void> open(WidgetTester tester) async {
        final AlbumDetailResponse album = buildAlbumDetailResponse(
          availability: Availability.queued,
        );
        container = await _mount(
          tester,
          shell,
          const CatalogAlbumScreen(albumId: 'album-1'),
          [
            ..._commonOverrides(shell, queue),
            catalogRepositoryProvider.overrideWithValue(
              FakeCatalogRepository(
                getAlbumHandler:
                    ({
                      required String baseUrl,
                      required String albumId,
                    }) async => AlbumDetailSuccess(album),
              ),
            ),
          ],
        );
      }

      testWidgets('fila rotable del almacén: ofrece Reprioritise y el toque '
          'rota, resalta y avisa', (tester) async {
        await open(tester);
        channelChanged(
          container,
          version: 2,
          upserts: <DownloadListRow>[
            _queuedRow(
              'track-1',
              reprioritizable: true,
              jobId: 'job-1',
              bulkId: 'bulk-other',
              variantKey: 'variant-key-1',
            ),
          ],
        );
        await tester.pump();

        await tester.tap(find.text('Test Track'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, <String>['job:job-1']);
        expect(container.read(rotationHighlightProvider), <String>{'track-1'});
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.downloadsNext,
        );
      });

      testWidgets('fila diferida del almacén rota por su lote', (tester) async {
        await open(tester);
        channelChanged(
          container,
          version: 2,
          upserts: <DownloadListRow>[
            _queuedRow(
              'track-1',
              reprioritizable: true,
              bulkId: 'bulk-9',
              variantKey: 'variant-key-1',
            ),
          ],
        );
        await tester.pump();

        await tester.tap(find.text('Test Track'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, <String>['bulk:bulk-9:track-1']);
      });

      testWidgets('X5: fila en «Matching…» rotable: rota por track_id', (
        tester,
      ) async {
        await open(tester);
        channelChanged(
          container,
          version: 2,
          upserts: <DownloadListRow>[
            _matchingRow(
              trackId: 'track-1',
              variantKey: 'variant-key-1',
              reprioritizable: true,
            ),
          ],
        );
        await tester.pump();

        await tester.tap(find.text('Test Track'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, <String>['bulk:bulk-9:track-1']);
        expect(container.read(rotationHighlightProvider), <String>{'track-1'});
      });

      testWidgets('X5: fila en «Matching…» no rotable: el toque no rota', (
        tester,
      ) async {
        await open(tester);
        channelChanged(
          container,
          version: 2,
          upserts: <DownloadListRow>[
            _matchingRow(
              trackId: 'track-1',
              variantKey: 'variant-key-1',
              reprioritizable: false,
            ),
          ],
        );
        await tester.pump();

        await tester.tap(find.text('Test Track'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, isEmpty);
        expect(container.read(rotationHighlightProvider), isEmpty);
      });

      testWidgets('«Paused by you» (no rotable): el toque no rota', (
        tester,
      ) async {
        await open(tester);
        channelChanged(
          container,
          version: 2,
          upserts: <DownloadListRow>[
            _queuedRow(
              'track-1',
              reprioritizable: false,
              jobId: 'job-1',
              queueWait: DownloadQueueWait.pausedByYou,
              variantKey: 'variant-key-1',
            ),
          ],
        );
        await tester.pump();

        await tester.tap(find.text('Test Track'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, isEmpty);
        expect(container.read(rotationHighlightProvider), isEmpty);
      });

      testWidgets('fila rotable: la hoja ofrece Move up in queue'
          '', (tester) async {
        await open(tester);
        channelChanged(
          container,
          version: 2,
          upserts: <DownloadListRow>[
            _queuedRow(
              'track-1',
              reprioritizable: true,
              jobId: 'job-1',
              variantKey: 'variant-key-1',
            ),
          ],
        );
        await tester.pump();
        if (shell == MeloraShell.desktop) {
          await tester.tap(
            find.text('Test Track'),
            buttons: kSecondaryMouseButton,
          );
        } else {
          await tester.longPress(find.text('Test Track'));
        }
        await tester.pumpAndSettle();
        expect(find.text(AppStrings.actionReprioritise), findsOneWidget);
      });
    });

    group('${shell.name}: álbum externo', () {
      late _FakeQueue queue;
      late ProviderContainer container;

      setUp(() => queue = _FakeQueue());

      Future<void> open(WidgetTester tester, {bool identified = true}) async {
        final FakeExternalPageRepository pages = FakeExternalPageRepository(
          albumResult: ExternalPageSuccess<ExternalAlbumPage>(
            ExternalAlbumPage.fromJson(<String, dynamic>{
              'album': <String, dynamic>{
                'browse_id': _browseId,
                'title': 'Live Album',
                'artists': <dynamic>['AC/DC'],
                'year': 1992,
              },
              'tracks': <dynamic>[
                <String, dynamic>{
                  'video_id': _videoNine,
                  'title': 'Nine',
                  'artists': <dynamic>['AC/DC'],
                  'album_title': 'Live Album',
                  'duration_ms': 200000,
                  'explicit': false,
                },
              ],
              'external': <String, dynamic>{'status': 'ok'},
              'track_list': <String, dynamic>{
                'kind': 'album',
                'supports_bulk_download': true,
              },
            }),
          ),
        );
        final Map<String, dynamic> row = localTrackRowFixture();
        final Map<String, dynamic> track =
            Map<String, dynamic>.of(row['track'] as Map<String, dynamic>)
              ..['id'] = 't-9'
              ..['title'] = 'Nine';
        row['track'] = track;
        row['availability'] = 'queued';
        row['available_actions'] = <dynamic>[];
        if (identified) {
          pages.lookupResults = [
            ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
              <String, TrackListItemResponse?>{
                _videoNine: TrackListItemResponse.fromJson(row),
              },
            ),
          ];
        }
        container = await _mount(
          tester,
          shell,
          const ExternalAlbumScreen(browseId: _browseId),
          [
            ..._commonOverrides(shell, queue),
            externalPageRepositoryProvider.overrideWithValue(pages),
          ],
        );
        container
            .read(externalAlbumLiveRowsProvider(_browseId).notifier)
            .reread();
        await tester.pumpAndSettle();
      }

      testWidgets('fila rotable del almacén: el toque rota, resalta y '
          'avisa', (tester) async {
        await open(tester);
        channelChanged(
          container,
          version: 2,
          upserts: <DownloadListRow>[
            _queuedRow(
              't-9',
              reprioritizable: true,
              jobId: 'job-9',
              variantKey: 'vk-1',
            ),
          ],
        );
        await tester.pump();

        await tester.tap(find.text('Nine'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, <String>['job:job-9']);
        expect(container.read(rotationHighlightProvider), <String>{'t-9'});
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.downloadsNext,
        );
      });

      testWidgets('X5: externa en «Matching…» (inerte): el toque rota con '
          'external_video_id, resalta y avisa', (tester) async {
        await open(tester, identified: false);
        channelChanged(
          container,
          version: 2,
          upserts: <DownloadListRow>[
            _matchingRow(externalVideoId: _videoNine, reprioritizable: true),
          ],
        );
        await tester.pump();

        await tester.tap(find.text('Nine'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, <String>['bulk:bulk-9:ext:$_videoNine']);
        expect(container.read(rotationHighlightProvider), <String>{_videoNine});
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.downloadsNext,
        );
      });

      testWidgets('X5: externa en «Matching…» no rotable: el toque no rota', (
        tester,
      ) async {
        await open(tester, identified: false);
        channelChanged(
          container,
          version: 2,
          upserts: <DownloadListRow>[
            _matchingRow(externalVideoId: _videoNine, reprioritizable: false),
          ],
        );
        await tester.pump();

        await tester.tap(find.text('Nine'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, isEmpty);
        expect(container.read(rotationHighlightProvider), isEmpty);
      });

      testWidgets('fila suelta (no rotable): el toque no rota', (tester) async {
        await open(tester);
        channelChanged(
          container,
          version: 2,
          upserts: <DownloadListRow>[
            _queuedRow(
              't-9',
              reprioritizable: false,
              jobId: 'job-9',
              variantKey: 'vk-1',
            ),
          ],
        );
        await tester.pump();

        await tester.tap(find.text('Nine'));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, isEmpty);
      });
    });
  }
}
