// M19 C8c: en el álbum externo un cambio estructural de sus filas (entra, sale
// o cambia de `row_state`) relee las filas por `track-rows/lookup` un segundo
// después, no sólo la cabecera del lote. Sin ello, una pista que termina de
// descargarse no pasaría a fila de catálogo reproducible hasta la siguiente
// foto del canal.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/features/downloads/list_header_refresh.dart'
    show kListHeaderRefreshDelay;
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/external_album_live_rows.dart'
    show externalAlbumLiveRowsProvider;
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_album_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/ytm_album_fixture.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/realtime_fakes.dart' show storeHasAuthority;
import '../support/search_screen_fixtures.dart';

const String _browseId = 'MPREb_abc';
const String _videoNine = 'vid-9aaaaaa';

TrackListItemResponse _catalogNine() {
  final Map<String, dynamic> row = localTrackRowFixture();
  final Map<String, dynamic> track = Map<String, dynamic>.of(
    row['track'] as Map<String, dynamic>,
  );
  track['id'] = 't-9';
  track['title'] = 'Nine';
  row['track'] = track;
  row['availability'] = 'available';
  row['available_actions'] = <dynamic>['play'];
  return TrackListItemResponse.fromJson(row);
}

const DownloadListRow _downloadingNine = DownloadListRow(
  jobId: 'job-9',
  trackId: null,
  variantKey: null,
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
  externalVideoId: _videoNine,
  displaySnapshot: null,
);

String _chip(int count, Availability availability) =>
    '$count ${AppStrings.availabilityLabel(availability, MeloraShell.mobile)}';

void main() {
  testWidgets('una fila del proveedor que sale del almacén como available '
      'pasa a fila de catálogo tras 1 s, por lookup', (tester) async {
    tester.view.physicalSize = const Size(412, 4000);
    tester.view.devicePixelRatio = 1;
    FakeSignedInSession.userId = 'user-a';
    addTearDown(tester.view.reset);

    final FakeExternalPageRepository pages = FakeExternalPageRepository();
    final FakeAlbumRepository albums = fakeYtmAlbum(
      browseId: _browseId,
      items: <Map<String, dynamic>>[
        <String, dynamic>{
          'video_id': _videoNine,
          'title': 'Nine',
          'artists': <dynamic>['AC/DC'],
          'album_title': 'Live Album',
          'duration_ms': 200000,
          'explicit': false,
        },
      ],
    );
    // La primera consulta (al entrar la fila en el almacén) aún no la halla en
    // el catálogo; la segunda (al salir como available) sí.
    pages.lookupResults =
        <ExternalPageResult<Map<String, TrackListItemResponse?>>>[
          const ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
            <String, TrackListItemResponse?>{_videoNine: null},
          ),
          ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
            <String, TrackListItemResponse?>{_videoNine: _catalogNine()},
          ),
        ];
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          ...storeHasAuthority,
          ...quietDownloadRowsReader,
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          toastSchedulerProvider.overrideWithValue((_, _) {}),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
          librarySavesRepositoryProvider.overrideWithValue(
            FakeLibrarySavesRepository(),
          ),
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          externalPageRepositoryProvider.overrideWithValue(pages),
          albumRepositoryProvider.overrideWithValue(albums),
        ],
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: const Scaffold(body: AlbumScreen(albumRef: 'ytm:$_browseId')),
        ),
      ),
    );
    await tester.pump();
    await tester.pump();
    final DownloadSyncStore store = ProviderScope.containerOf(
      tester.element(find.byType(Scaffold).first),
    ).read(downloadSyncStoreProvider.notifier);

    store.applyChanged(
      version: 10,
      upserts: const <DownloadListRow>[_downloadingNine],
      removed: const <RemovedDownloadRow>[],
      bulks: const <Map<String, Object?>>[],
      summary: null,
    );
    await tester.pump(kListHeaderRefreshDelay);
    await tester.pump(const Duration(milliseconds: 50));
    expect(find.text(_chip(1, Availability.downloading)), findsOneWidget);
    final int callsBefore = pages.lookupCalls.length;

    store.applyChanged(
      version: 11,
      upserts: const <DownloadListRow>[],
      removed: const <RemovedDownloadRow>[
        RemovedDownloadRow(
          trackId: null,
          variantKey: null,
          externalVideoId: _videoNine,
          rowState: 'available',
        ),
      ],
      bulks: const <Map<String, Object?>>[],
      summary: null,
    );
    await tester.pump(const Duration(milliseconds: 900));
    expect(pages.lookupCalls.length, callsBefore, reason: 'antes del 1 s');
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pump(const Duration(milliseconds: 50));

    expect(pages.lookupCalls.length, callsBefore + 1);
    expect(pages.lookupCalls.last, <String>[_videoNine]);
    expect(find.text(_chip(1, Availability.downloading)), findsNothing);
    expect(find.text(_chip(1, Availability.notAvailable)), findsNothing);
    // Todo disponible: no queda recuadro de estado; la fila es la del catálogo.
    expect(
      ProviderScope.containerOf(
        tester.element(find.byType(Scaffold).first),
      ).read(externalAlbumLiveRowsProvider(_browseId)),
      contains(_videoNine),
    );
  });

  testWidgets(
    'una fila del proveedor ya sustituida por la del catálogo: el cambio '
    'de su fila `track|id|variante` (sin external_video_id) relee las filas',
    (tester) async {
      tester.view.physicalSize = const Size(412, 4000);
      tester.view.devicePixelRatio = 1;
      FakeSignedInSession.userId = 'user-a';
      addTearDown(tester.view.reset);

      final FakeExternalPageRepository pages = FakeExternalPageRepository();
      final FakeAlbumRepository albums = fakeYtmAlbum(
        browseId: _browseId,
        items: <Map<String, dynamic>>[
          <String, dynamic>{
            'video_id': _videoNine,
            'title': 'Nine',
            'artists': <dynamic>['AC/DC'],
            'album_title': 'Live Album',
            'duration_ms': 200000,
            'explicit': false,
          },
        ],
      );
      // La primera consulta aún no la halla; la segunda (al salir la fila
      // externa como available) sí: a partir de ahí la fila es la del catálogo.
      pages.lookupResults =
          <ExternalPageResult<Map<String, TrackListItemResponse?>>>[
            const ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
              <String, TrackListItemResponse?>{_videoNine: null},
            ),
            ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
              <String, TrackListItemResponse?>{_videoNine: _catalogNine()},
            ),
          ];
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            ...storeHasAuthority,
            ...quietDownloadRowsReader,
            platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
            toastSchedulerProvider.overrideWithValue((_, _) {}),
            playbackSchedulerProvider.overrideWithValue((_, _) {}),
            downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
            librarySavesRepositoryProvider.overrideWithValue(
              FakeLibrarySavesRepository(),
            ),
            sessionControllerProvider.overrideWith(FakeSignedInSession.new),
            externalPageRepositoryProvider.overrideWithValue(pages),
            albumRepositoryProvider.overrideWithValue(albums),
          ],
          child: MaterialApp(
            theme: MeloraTheme.mobile(),
            home: const Scaffold(body: AlbumScreen(albumRef: 'ytm:$_browseId')),
          ),
        ),
      );
      await tester.pump();
      await tester.pump();
      final DownloadSyncStore store = ProviderScope.containerOf(
        tester.element(find.byType(Scaffold).first),
      ).read(downloadSyncStoreProvider.notifier);

      store.applyChanged(
        version: 10,
        upserts: const <DownloadListRow>[_downloadingNine],
        removed: const <RemovedDownloadRow>[],
        bulks: const <Map<String, Object?>>[],
        summary: null,
      );
      await tester.pump(kListHeaderRefreshDelay);
      await tester.pump(const Duration(milliseconds: 50));
      store.applyChanged(
        version: 11,
        upserts: const <DownloadListRow>[],
        removed: const <RemovedDownloadRow>[
          RemovedDownloadRow(
            trackId: null,
            variantKey: null,
            externalVideoId: _videoNine,
            rowState: 'available',
          ),
        ],
        bulks: const <Map<String, Object?>>[],
        summary: null,
      );
      await tester.pump(kListHeaderRefreshDelay);
      await tester.pump(const Duration(milliseconds: 50));
      expect(
        ProviderScope.containerOf(
          tester.element(find.byType(Scaffold).first),
        ).read(externalAlbumLiveRowsProvider(_browseId)),
        contains(_videoNine),
        reason: 'precondición: la fila ya es la del catálogo',
      );
      final int callsBefore = pages.lookupCalls.length;

      // Forma del servidor para un job materializado: clave de catálogo y
      // `external_video_id` nulo.
      store.applyChanged(
        version: 20,
        upserts: <DownloadListRow>[
          DownloadListRow.fromJson(<String, dynamic>{
            'job_id': 'job-9',
            'track_id': 't-9',
            'variant_key': 'vk-1',
            'state': 'downloading',
            'row_state': 'downloading',
            'external_video_id': null,
          }),
        ],
        removed: const <RemovedDownloadRow>[],
        bulks: const <Map<String, Object?>>[],
        summary: null,
      );
      await tester.pump(kListHeaderRefreshDelay);
      await tester.pump(const Duration(milliseconds: 50));
      store.applyChanged(
        version: 21,
        upserts: const <DownloadListRow>[],
        removed: <RemovedDownloadRow>[
          RemovedDownloadRow.fromJson(<String, dynamic>{
            'track_id': 't-9',
            'variant_key': 'vk-1',
            'external_video_id': null,
            'row_state': 'available',
          }),
        ],
        bulks: const <Map<String, Object?>>[],
        summary: null,
      );
      await tester.pump(kListHeaderRefreshDelay);
      await tester.pump(const Duration(milliseconds: 50));

      expect(
        pages.lookupCalls.length,
        greaterThan(callsBefore),
        reason: 'la cabecera debe releer las filas',
      );
    },
  );
}
