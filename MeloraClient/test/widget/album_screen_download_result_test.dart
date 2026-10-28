// La fila y el resumen de la vista única de álbum reflejan al momento lo que el
// servidor contestó a Download o Cancelar, sin esperar al canal en tiempo real
// ni a otra lectura (ui-feedback, regla 1). Portado de las pruebas M13 de
// `download_result_syncs_catalog_row_test` y `download_cancel_syncs_catalog_row_test`,
// que vivían sobre el catálogo del servidor.
//
// Se afirma la fila y el resumen, no el toast: la costura es la llamada de
// `requestRealDownload`/`_cancelRealDownload` al aviso que escucha AlbumScreen.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart'
    show TrackListItemResponse;
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/external_page_providers.dart'
    show albumPageProvider;
import 'package:melora_client/state/external_album_live_rows.dart';
import 'package:melora_client/state/external_download_controller.dart'
    show downloadTickSchedulerProvider;
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart'
    show trackListItemFromResponse;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/album_page_json.dart';
import '../support/album_screen_harness.dart'
    show AlbumSessionWithServer, sizeViewFor, themeFor;
import '../support/fake_album_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/realtime_fakes.dart' show storeHasAuthority;

const String _trackId = 't-1';
const String _videoId = 'vid-1';

class _ResolvedAutoMatching implements MatchingRepository {
  @override
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  }) async => const ResolutionRequestSuccess(
    ResolutionRequestResponse(
      id: null,
      state: 'resolved_auto',
      needsYourPick: false,
    ),
  );

  @override
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  }) async => const ResolutionReadFailure(MatchingErrorCode.invalidResponse);

  @override
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  }) async => const ChoiceFailure(MatchingErrorCode.invalidResponse);
}

DownloadInfoResponse _queuedInfo(String trackId) => DownloadInfoResponse(
  jobId: 'job-1',
  trackId: trackId,
  state: 'queued',
  bytesDone: null,
  bytesTotal: null,
  percent: null,
  speedBps: null,
  etaS: null,
);

class _FixedDownloads implements DownloadsRepository {
  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async => RequestDownloadSuccess(
    RequestDownloadResponse(
      result: DownloadResult.created,
      download: _info(trackId),
    ),
  );

  DownloadInfoResponse _info(String trackId) => _queuedInfo(trackId);

  @override
  Future<CancelDownloadResult> cancelDownload({
    required String baseUrl,
    required String jobId,
  }) async =>
      const CancelDownloadSuccess(CancelDownloadResponse(result: 'cancelled'));

  @override
  Future<DownloadListResult> listDownloads({required String baseUrl}) async =>
      DownloadListSuccess(
        DownloadListResponse(items: <DownloadInfoResponse>[_info(_trackId)]),
      );
}

Map<String, dynamic> _row(String availability, {bool withVideoId = false}) {
  final Map<String, dynamic> row = albumPageCatalogRow();
  (row['track'] as Map<String, dynamic>)['availability'] = 'metadata_only';
  row['availability'] = availability;
  row['available_actions'] = availability == 'queued'
      ? <dynamic>['cancel_own_request']
      : <dynamic>['download'];
  row.remove('audio');
  if (withVideoId) {
    row['video_id'] = _videoId;
  }
  return row;
}

Map<String, dynamic> _summary({required int queued}) => <String, dynamic>{
  'total': 1,
  'available': 0,
  'downloading': 0,
  'queued': queued,
  'needs_pick': 0,
  'failed': 0,
  'cancelled': 0,
};

/// Álbum de una pista: UUID (sólo del servidor) o `ytm:` (con browse id).
FakeAlbumRepository _album({
  required bool isYtm,
  required String rowState,
  bool withVideoId = false,
}) {
  final String ref = isYtm ? 'ytm:MPREb_abc' : 'al-1';
  final Map<String, dynamic> json = albumPageJson(
    source: isYtm ? 'youtube_music' : 'catalog',
    canonicalRef: ref,
    albumId: isYtm ? null : 'al-1',
    browseId: isYtm ? 'MPREb_abc' : null,
    items: <Map<String, dynamic>>[_row(rowState, withVideoId: withVideoId)],
    downloadSummary: _summary(queued: rowState == 'queued' ? 1 : 0),
  );
  return FakeAlbumRepository(<String, ExternalPageResult<AlbumPage>>{
    ref: ExternalPageSuccess<AlbumPage>(AlbumPage.fromJson(json)),
  });
}

class _Mounted {
  _Mounted(this.context, this.ref, this.container);

  final BuildContext context;
  final WidgetRef ref;
  final ProviderContainer container;
}

Future<_Mounted> _mount(
  WidgetTester tester, {
  required MeloraShell shell,
  required bool isYtm,
  required String rowState,
  bool withVideoId = false,
  FakeExternalPageRepository? externalPages,
  AlbumRepository? albumRepository,
}) async {
  sizeViewFor(tester, shell);
  late BuildContext context;
  late WidgetRef ref;
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        ...storeHasAuthority,
        ...quietDownloadRowsReader,
        platformOverrideProvider.overrideWithValue(shell),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        sessionControllerProvider.overrideWith(AlbumSessionWithServer.new),
        albumRepositoryProvider.overrideWithValue(
          albumRepository ??
              _album(
                isYtm: isYtm,
                rowState: rowState,
                withVideoId: withVideoId,
              ),
        ),
        externalPageRepositoryProvider.overrideWithValue(
          externalPages ?? FakeExternalPageRepository(),
        ),
        downloadsRepositoryProvider.overrideWithValue(_FixedDownloads()),
        matchingRepositoryProvider.overrideWithValue(_ResolvedAutoMatching()),
      ],
      child: MaterialApp(
        theme: themeFor(shell),
        home: Scaffold(
          body: Column(
            children: <Widget>[
              Consumer(
                builder: (BuildContext c, WidgetRef r, Widget? _) {
                  context = c;
                  ref = r;
                  return const SizedBox.shrink();
                },
              ),
              Expanded(
                child: AlbumScreen(albumRef: isYtm ? 'ytm:MPREb_abc' : 'al-1'),
              ),
            ],
          ),
        ),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return _Mounted(
    context,
    ref,
    ProviderScope.containerOf(tester.element(find.byType(AlbumScreen))),
  );
}

TrackListItem _item(String rowState) =>
    trackListItemFromResponse(TrackListItemResponse.fromJson(_row(rowState)));

String _label(Availability availability, MeloraShell shell) =>
    AppStrings.availabilityLabel(availability, shell);

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    for (final bool isYtm in <bool>[false, true]) {
      final String kind = '${shell.name} ${isYtm ? 'ytm:' : 'UUID'}';

      testWidgets('$kind: Download pinta la fila y el resumen en Queued al '
          'responder el servidor, sin canal ni relectura', (tester) async {
        final _Mounted app = await _mount(
          tester,
          shell: shell,
          isYtm: isYtm,
          rowState: 'not_available',
        );
        final String queued = _label(Availability.queued, MeloraShell.mobile);
        final String notAvailable = _label(
          Availability.notAvailable,
          MeloraShell.mobile,
        );
        expect(find.text('1 $notAvailable'), findsOneWidget);
        expect(find.text('1 $queued'), findsNothing);

        handleTrackAction(
          app.context,
          app.ref,
          _item('not_available'),
          TrackAction.download,
        );
        await tester.pumpAndSettle();

        expect(find.text('1 $queued'), findsOneWidget);
        expect(find.text('1 $notAvailable'), findsNothing);
      });

      testWidgets('$kind: Cancelar devuelve la fila y el resumen a «no '
          'disponible» al confirmar el servidor', (tester) async {
        final _Mounted app = await _mount(
          tester,
          shell: shell,
          isYtm: isYtm,
          rowState: 'queued',
        );
        final String queued = _label(Availability.queued, MeloraShell.mobile);
        final String notAvailable = _label(
          Availability.notAvailable,
          MeloraShell.mobile,
        );
        expect(find.text('1 $queued'), findsOneWidget);

        handleTrackAction(
          app.context,
          app.ref,
          _item('queued'),
          TrackAction.cancelDownload,
        );
        await tester.pumpAndSettle();

        expect(find.text('1 $queued'), findsNothing);
        expect(find.text('1 $notAvailable'), findsOneWidget);
      });
    }
  }
  testWidgets('un resultado de una pista que no está en el álbum no cambia '
      'nada', (tester) async {
    final _Mounted app = await _mount(
      tester,
      shell: MeloraShell.mobile,
      isYtm: false,
      rowState: 'not_available',
    );
    app.container
        .read(catalogDownloadRequestedProvider.notifier)
        .report(
          'track-que-no-esta-en-este-album',
          response: RequestDownloadResponse(
            result: DownloadResult.created,
            download: _queuedInfo('track-que-no-esta-en-este-album'),
          ),
        );
    await tester.pump();

    final String notAvailable = _label(
      Availability.notAvailable,
      MeloraShell.mobile,
    );
    expect(find.text('1 $notAvailable'), findsOneWidget);
  });

  testWidgets('si el almacén de descargas tiene un estado más reciente, manda '
      'sobre el resultado aplicado', (tester) async {
    final _Mounted app = await _mount(
      tester,
      shell: MeloraShell.mobile,
      isYtm: false,
      rowState: 'not_available',
    );
    handleTrackAction(
      app.context,
      app.ref,
      _item('not_available'),
      TrackAction.download,
    );
    await tester.pumpAndSettle();
    final String queued = _label(Availability.queued, MeloraShell.mobile);
    expect(find.text('1 $queued'), findsOneWidget);
    expect(find.text(queued), findsOneWidget, reason: 'la fila dice Queued');

    app.container
        .read(downloadSyncStoreProvider.notifier)
        .applyChanged(
          version: 10,
          upserts: <DownloadListRow>[
            const DownloadListRow(
              jobId: 'job-1',
              trackId: _trackId,
              variantKey: 'vk-1',
              state: 'downloading',
              rowState: DownloadRowState.downloading,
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
            ),
          ],
          removed: const <RemovedDownloadRow>[],
          bulks: const <Map<String, Object?>>[],
          summary: null,
        );
    await tester.pump();

    expect(
      find.text(_label(Availability.downloading, MeloraShell.mobile)),
      findsWidgets,
    );
    expect(find.text(queued), findsNothing);
  });

  for (final MeloraShell shell in MeloraShell.values) {
    testWidgets('${shell.name} ytm:: una consulta pedida antes de la acción y '
        'aterrizada después no deshace el resultado', (tester) async {
      final Completer<void> gate = Completer<void>();
      final FakeExternalPageRepository pages = FakeExternalPageRepository()
        ..lookupGate = gate
        ..lookupResults =
            <ExternalPageResult<Map<String, TrackListItemResponse?>>>[
              ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
                <String, TrackListItemResponse?>{
                  _videoId: TrackListItemResponse.fromJson(
                    _row('not_available', withVideoId: true),
                  ),
                },
              ),
            ];
      final _Mounted app = await _mount(
        tester,
        shell: shell,
        isYtm: true,
        rowState: 'not_available',
        withVideoId: true,
        externalPages: pages,
      );
      final ExternalAlbumLiveRows liveRows = app.container.read(
        externalAlbumLiveRowsProvider('MPREb_abc').notifier,
      );
      // La consulta sale con la fila de antes y se queda esperando; en pausa,
      // la que provoca la propia acción ya no sale detrás.
      liveRows.reread();
      liveRows.pause();
      final String queued = _label(Availability.queued, MeloraShell.mobile);

      handleTrackAction(
        app.context,
        app.ref,
        _item('not_available'),
        TrackAction.download,
      );
      await tester.pumpAndSettle();
      expect(find.text('1 $queued'), findsOneWidget);

      gate.complete();
      await tester.pumpAndSettle();

      expect(pages.lookupCalls, hasLength(1));
      expect(find.text('1 $queued'), findsOneWidget);
    });

    testWidgets('${shell.name} ytm:: el contador de la cabecera sigue a las '
        'filas vivas, no a la foto de la página', (tester) async {
      final FakeExternalPageRepository pages = FakeExternalPageRepository()
        ..lookupResults =
            <ExternalPageResult<Map<String, TrackListItemResponse?>>>[
              ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
                <String, TrackListItemResponse?>{
                  _videoId: TrackListItemResponse.fromJson(
                    _row('available', withVideoId: true),
                  ),
                },
              ),
            ];
      final _Mounted app = await _mount(
        tester,
        shell: shell,
        isYtm: true,
        rowState: 'not_available',
        withVideoId: true,
        externalPages: pages,
      );
      handleTrackAction(
        app.context,
        app.ref,
        _item('not_available'),
        TrackAction.download,
      );
      await tester.pumpAndSettle();

      expect(pages.lookupCalls, hasLength(1));
      final String notAvailable = _label(
        Availability.notAvailable,
        MeloraShell.mobile,
      );
      expect(find.text('1 $notAvailable'), findsNothing);
    });
  }

  testWidgets(
    'ytm:: una acción sobre una pista que el almacén de filas vivas no '
    'vigila no se deshace con la consulta que ya volaba',
    (tester) async {
      final Completer<void> gate = Completer<void>();
      final FakeExternalPageRepository pages = FakeExternalPageRepository()
        ..lookupGate = gate;
      // Una fila del proveedor (vigilada, hace volar consultas) y otra del
      // servidor sin `video_id` (no vigilada).
      final Map<String, dynamic> json = albumPageJson(
        source: 'youtube_music',
        canonicalRef: 'ytm:MPREb_abc',
        albumId: null,
        browseId: 'MPREb_abc',
        items: <Map<String, dynamic>>[
          albumPageProviderRow(),
          _row('not_available'),
        ],
        downloadSummary: <String, dynamic>{..._summary(queued: 0), 'total': 2},
      );
      final _Mounted app = await _mount(
        tester,
        shell: MeloraShell.mobile,
        isYtm: true,
        rowState: 'not_available',
        externalPages: pages,
        albumRepository:
            FakeAlbumRepository(<String, ExternalPageResult<AlbumPage>>{
              'ytm:MPREb_abc': ExternalPageSuccess<AlbumPage>(
                AlbumPage.fromJson(json),
              ),
            }),
      );
      final ExternalAlbumLiveRows liveRows = app.container.read(
        externalAlbumLiveRowsProvider('MPREb_abc').notifier,
      );
      expect(liveRows.watchesTrack(_trackId), isFalse);
      // La consulta 1 sale con la fila de antes y se queda esperando.
      liveRows.reread();
      liveRows.pause();
      final String queued = _label(Availability.queued, MeloraShell.mobile);

      handleTrackAction(
        app.context,
        app.ref,
        _item('not_available'),
        TrackAction.download,
      );
      await tester.pumpAndSettle();
      expect(find.text(queued), findsOneWidget, reason: 'la fila dice Queued');

      gate.complete();
      await tester.pumpAndSettle();

      expect(liveRows.lastLandedLookup, 1);
      expect(find.text(queued), findsOneWidget, reason: 'sigue en Queued');
    },
  );

  testWidgets('UUID: una página pedida antes de la acción y llegada después no '
      'deshace el resultado', (tester) async {
    final Completer<void> gate = Completer<void>();
    final _GatedAlbumRepository albums = _GatedAlbumRepository(gate);
    final _Mounted app = await _mount(
      tester,
      shell: MeloraShell.mobile,
      isYtm: false,
      rowState: 'not_available',
      albumRepository: albums,
    );
    // La relectura sale con la fila de antes y se queda esperando.
    app.container.invalidate(albumPageProvider('al-1'));
    await tester.pump();
    expect(albums.calls, 2);

    handleTrackAction(
      app.context,
      app.ref,
      _item('not_available'),
      TrackAction.download,
    );
    await tester.pumpAndSettle();
    final String queued = _label(Availability.queued, MeloraShell.mobile);
    expect(find.text('1 $queued'), findsOneWidget);

    gate.complete();
    await tester.pumpAndSettle();

    expect(find.text('1 $queued'), findsOneWidget);
    expect(find.text(queued), findsOneWidget, reason: 'la fila dice Queued');
  });
}

/// La segunda lectura (y las siguientes) espera a [gate]; cada una devuelve una
/// página nueva, como la red.
class _GatedAlbumRepository implements AlbumRepository {
  _GatedAlbumRepository(this.gate);

  final Completer<void> gate;
  int calls = 0;

  @override
  Future<ExternalPageResult<AlbumPage>> page({
    required String baseUrl,
    required String ref,
  }) async {
    calls++;
    if (calls > 1) {
      await gate.future;
    }
    return ExternalPageSuccess<AlbumPage>(
      AlbumPage.fromJson(
        albumPageJson(
          items: <Map<String, dynamic>>[_row('not_available')],
          downloadSummary: _summary(queued: 0),
        ),
      ),
    );
  }
}
