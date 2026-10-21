// Álbum externo (M14 Q2, M19 C8): las filas del proveedor muestran el estado
// que el almacén de descargas da a su descarga, casado por `external_video_id`,
// sin volver a pedir la página al proveedor y sin superposición ni sondeo
// propios de la página.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/bulk_downloads_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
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
import 'package:melora_client/ui/download_bar.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/realtime_fakes.dart' show storeHasAuthority;
import '../support/search_screen_fixtures.dart';

const String _browseId = 'MPREb_abc';
const String _videoNine = 'vid-9aaaaaa';
const String _videoTen = 'vid-10bbbbb';

DownloadListRow _row(
  String? externalVideoId,
  DownloadRowState rowState, {
  String? trackId,
  double? percent,
}) => DownloadListRow(
  jobId: 'job-${externalVideoId ?? trackId}',
  trackId: trackId,
  variantKey: null,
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
  externalVideoId: externalVideoId,
  displaySnapshot: null,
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

TrackListItemResponse _catalogRow(String id, String title, String state) {
  final Map<String, dynamic> row = localTrackRowFixture();
  final Map<String, dynamic> track = Map<String, dynamic>.of(
    row['track'] as Map<String, dynamic>,
  );
  track['id'] = id;
  track['title'] = title;
  row['track'] = track;
  row['availability'] = state;
  row['available_actions'] = <dynamic>[];
  return TrackListItemResponse.fromJson(row);
}

class _Harness {
  _Harness(this.pages, this.container);

  final FakeExternalPageRepository pages;
  final ProviderContainer container;

  int _version = 10;

  /// Un `downloads.changed` del canal con [upserts] y [removed].
  void changed(
    WidgetTester tester, {
    List<DownloadListRow> upserts = const <DownloadListRow>[],
    List<RemovedDownloadRow> removed = const <RemovedDownloadRow>[],
  }) {
    container
        .read(downloadSyncStoreProvider.notifier)
        .applyChanged(
          version: _version++,
          upserts: upserts,
          removed: removed,
          bulks: const <Map<String, Object?>>[],
          summary: null,
        );
  }

  void reread() => container
      .read(externalAlbumLiveRowsProvider(_browseId).notifier)
      .reread();
}

Future<_Harness> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  required bool hasActiveBulk,
}) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);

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
          _providerRow(_videoNine, 'Nine'),
          _providerRow(_videoTen, 'Ten'),
        ],
        'external': <String, dynamic>{'status': 'ok'},
        'track_list': <String, dynamic>{
          'kind': 'album',
          'supports_bulk_download': true,
        },
        if (hasActiveBulk)
          'active_bulk': <String, dynamic>{
            'id': 'bulk-1',
            'state': BulkState.inProgress.wire,
          },
      }),
    ),
  );
  FakeSignedInSession.userId = 'user-a';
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
        home: const Scaffold(body: ExternalAlbumScreen(browseId: _browseId)),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
  return _Harness(
    pages,
    ProviderScope.containerOf(tester.element(find.byType(Scaffold).first)),
  );
}

String _chip(int count, Availability availability) =>
    '$count ${AppStrings.availabilityLabel(availability, MeloraShell.mobile)}';

final String _matchingLabel = AppStrings.availabilityLabel(
  Availability.matching,
  MeloraShell.mobile,
);

/// El progreso de la fila que se descarga: la barra en móvil; el escritorio no
/// dibuja barra y lo da como porcentaje al final de la fila.
void _expectProgress(WidgetTester tester, MeloraShell shell, int percent) {
  if (shell == MeloraShell.mobile) {
    final double? fraction = tester
        .widget<DownloadBar>(find.byType(DownloadBar))
        .progress
        ?.percent;
    expect(fraction, closeTo(percent / 100, 1e-9));
  } else {
    expect(find.byType(DownloadBar), findsNothing);
    expect(find.text('$percent%'), findsOneWidget);
  }
}

void _expectNoProgress() {
  expect(find.byType(DownloadBar), findsNothing);
  expect(find.textContaining('%'), findsNothing);
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('el almacén pinta Matching, luego Downloading con barra y '
          'al final la fila del catálogo que trae la relectura', (
        tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
        );
        harness.changed(
          tester,
          upserts: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.matching),
          ],
        );
        await tester.pump();
        expect(find.text(_matchingLabel), findsWidgets);
        _expectNoProgress();

        harness.changed(
          tester,
          upserts: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.downloading, percent: 40),
            _row(_videoTen, DownloadRowState.queued),
          ],
        );
        await tester.pump();
        expect(find.text(_chip(1, Availability.downloading)), findsOneWidget);
        expect(find.text(_chip(1, Availability.queued)), findsOneWidget);
        _expectProgress(tester, shell, 40);

        // El lote materializó Nine: el servidor manda la fila con su pista y
        // su `external_video_id`, y el almacén sigue casándola con la del
        // proveedor.
        harness.changed(
          tester,
          upserts: <DownloadListRow>[
            _row(
              _videoNine,
              DownloadRowState.downloading,
              trackId: 't-9',
              percent: 80,
            ),
          ],
        );
        await tester.pump();
        expect(find.text(_chip(1, Availability.downloading)), findsOneWidget);
        _expectProgress(tester, shell, 80);

        // Termina: sale de la lista y la relectura trae la fila del catálogo.
        harness.pages.lookupResults = [
          ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
            <String, TrackListItemResponse?>{
              _videoNine: _catalogRow('t-9', 'Nine', 'available'),
            },
          ),
        ];
        harness.changed(
          tester,
          removed: const <RemovedDownloadRow>[
            RemovedDownloadRow(
              trackId: 't-9',
              variantKey: null,
              externalVideoId: _videoNine,
              rowState: 'available',
            ),
          ],
        );
        harness.reread();
        await tester.pumpAndSettle();
        expect(find.text(_chip(1, Availability.available)), findsOneWidget);
        _expectNoProgress();
        expect(find.text(_chip(1, Availability.queued)), findsOneWidget);
        expect(harness.pages.albumCalls, <String>[_browseId]);
      });

      testWidgets('una fila fallida o a elegir se pinta con su estado', (
        tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
        );
        harness.changed(
          tester,
          upserts: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.failed),
            _row(_videoTen, DownloadRowState.needsPick),
          ],
        );
        await tester.pump();
        expect(find.text(_chip(1, Availability.failed)), findsOneWidget);
        expect(find.text(_chip(1, Availability.needsPick)), findsOneWidget);
      });

      testWidgets('sin lote activo en la página el almacén pinta igual', (
        tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: false,
        );
        harness.changed(
          tester,
          upserts: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.matching),
          ],
        );
        await tester.pump();

        expect(find.text(_matchingLabel), findsWidgets);
      });
    });
  }
}
