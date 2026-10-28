// M19 C9f-1 (revisión R18-A1/A2): el Try again de una fila externa sin fila
// identificada pide un reintento explícito (`on_failed: retry`). Una descarga
// suelta deja en el almacén una fila `track|variant` con `external_video_id`
// null, así que no se asocia a la fila externa; sin el campo el servidor
// contesta `previous_failure_skipped` y la fila vuelve a Try again, en bucle.
// Sólo el Try again manda `retry`: Download no reintenta en silencio
// (ADR-0005 §3.4). El doble tiene estado y contesta como el servidor real.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_download_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_download_repository.dart';
import '../support/fake_album_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/ytm_album_fixture.dart';
import '../support/realtime_fakes.dart'
    show OpenRealtimeChannel, SnapshotReceivedStore;

const String _video = 'vid-9';

const ServerInfo _server = ServerInfo(
  serverName: 'Melora',
  url: 'http://melora.test',
  productId: 'melora',
  apiVersion: 'v1',
  minimumClientVersion: '1.0.0',
  authenticationRequired: true,
  serverVersion: '1.4.0',
  serverFeatures: <String>[],
);

class _Session extends SessionController {
  @override
  SessionState build() => const SessionState.initial().copyWith(
    permissions: const <Permission>{Permission.downloadsRequest},
    server: _server,
  );
}

/// La fila externa ya pintada `failed` (por la página o por el sondeo local).
class _PaintedFailed extends ExternalDownloadController {
  @override
  ExternalDownloadState build() => const ExternalDownloadState(
    availabilityByVideoId: <String, Availability>{_video: Availability.failed},
  );
}

/// Fila de una descarga suelta: con pista y variante, sin `external_video_id`.
DownloadListRow _looseFailedRow() => const DownloadListRow(
  jobId: 'job-1',
  trackId: 'T',
  variantKey: 'vk',
  state: 'failed',
  rowState: DownloadRowState.failed,
  phase: null,
  bytesDone: null,
  bytesTotal: null,
  percent: null,
  speedBps: null,
  etaS: null,
  failureReason: 'download_failed',
  failureClass: null,
  resolutionId: null,
  externalVideoId: null,
  displaySnapshot: null,
);

class _LooseFailedStore extends SnapshotReceivedStore {
  @override
  DownloadSyncState build() {
    final DownloadListRow row = _looseFailedRow();
    return super.build().copyWith(
      rows: <String, DownloadListRow>{row.key: row},
    );
  }
}

Future<FakeExternalDownloadRepository> _pumpAlbum(
  WidgetTester tester,
  MeloraShell shell, {
  required bool paintedFailed,
  required bool looseFailedInStore,
}) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final FakeExternalDownloadRepository external =
      FakeExternalDownloadRepository(
        acceptedExternalDownload,
        failedBefore: const <String>{_video},
      );
  final FakeAlbumRepository albums = fakeYtmAlbum(
    browseId: 'MPREb_abc',
    items: <Map<String, dynamic>>[
      <String, dynamic>{
        'video_id': _video,
        'title': 'Only On Provider',
        'artists': <dynamic>['AC/DC'],
        'album_title': 'Live Album',
        'duration_ms': 200000,
        'explicit': false,
      },
    ],
  );
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) =>
            const Scaffold(body: AlbumScreen(albumRef: 'ytm:MPREb_abc')),
      ),
    ],
  );
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(shell),
    toastSchedulerProvider.overrideWithValue((_, _) {}),
    downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
    sessionControllerProvider.overrideWith(_Session.new),
    externalDownloadRepositoryProvider.overrideWithValue(external),
    albumRepositoryProvider.overrideWithValue(albums),
    externalPageRepositoryProvider.overrideWithValue(
      FakeExternalPageRepository(),
    ),
    playbackSchedulerProvider.overrideWithValue((_, _) {}),
    librarySavesRepositoryProvider.overrideWithValue(
      FakeLibrarySavesRepository(),
    ),
    realtimeChannelControllerProvider.overrideWith(OpenRealtimeChannel.new),
    downloadSyncStoreProvider.overrideWith(
      looseFailedInStore ? _LooseFailedStore.new : SnapshotReceivedStore.new,
    ),
    if (paintedFailed)
      externalDownloadControllerProvider.overrideWith(_PaintedFailed.new),
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp.router(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        routerConfig: router,
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return external;
}

Future<void> _tap(WidgetTester tester, Finder finder) async {
  await tester.tap(finder);
  await tester.pump();
  await tester.pump();
}

ExternalDownloadState _controllerState(WidgetTester tester) =>
    ProviderScope.containerOf(
      tester.element(find.byType(AlbumScreen)),
    ).read(externalDownloadControllerProvider);

final Finder _download = find.text(AppStrings.actionDownload);
final Finder _tryAgain = find.text(AppStrings.actionRetryDownload);

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('(a) fila failed sin identificar: Try again manda retry y '
          'el servidor acepta', (tester) async {
        final FakeExternalDownloadRepository external = await _pumpAlbum(
          tester,
          shell,
          paintedFailed: true,
          looseFailedInStore: true,
        );

        expect(_tryAgain, findsOneWidget);
        await _tap(tester, _tryAgain);

        expect(external.videoIds, <String>[_video]);
        expect(external.retryFlags, <bool>[true]);
        expect(external.failedBefore, isEmpty);
        expect(
          _controllerState(tester).availabilityByVideoId[_video],
          Availability.queued,
        );
      });

      testWidgets('(b) el bucle se cura en dos toques: Download cae en '
          'previous_failure_skipped, Try again reintenta', (tester) async {
        final FakeExternalDownloadRepository external = await _pumpAlbum(
          tester,
          shell,
          paintedFailed: false,
          looseFailedInStore: false,
        );

        await _tap(tester, _download);
        expect(external.retryFlags, <bool>[false]);
        expect(_download, findsNothing);
        expect(_tryAgain, findsOneWidget);
        expect(external.failedBefore, contains(_video));

        await _tap(tester, _tryAgain);
        expect(external.retryFlags, <bool>[false, true]);
        expect(external.failedBefore, isEmpty);
        expect(
          _controllerState(tester).availabilityByVideoId[_video],
          Availability.queued,
        );
      });

      testWidgets('(c) Download en notAvailable no manda retry', (
        tester,
      ) async {
        final FakeExternalDownloadRepository external = await _pumpAlbum(
          tester,
          shell,
          paintedFailed: false,
          looseFailedInStore: false,
        );

        await _tap(tester, _download);

        expect(external.videoIds, <String>[_video]);
        expect(external.retryFlags, <bool>[false]);
      });
    });
  }
}
