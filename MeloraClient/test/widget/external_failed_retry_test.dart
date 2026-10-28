// M19 C9e-4: una fila externa `failed` que el servidor ya identificó ofrece
// Try again, no Download. Download va por `search-result` con `on_failed=skip`
// y el servidor contesta `previous_failure_skipped` sin crear job (D-82,
// ADR-0005 §16.1): un bucle sin salida. Try again va por el mismo camino que
// el de Descargas (`ServerDownloadsController.retry`).

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_download_repository.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/data/api/album_repository.dart';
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
  _Session(this.permissions);

  final Set<Permission> permissions;

  @override
  SessionState build() => const SessionState.initial().copyWith(
    permissions: permissions,
    server: _server,
  );
}

class _RetryRecorder implements DownloadRetryRepository {
  final List<(String, String)> calls = <(String, String)>[];

  /// Si se pone, el reintento espera a que se complete: permite un segundo
  /// toque con el primero en vuelo.
  Completer<void>? gate;

  @override
  Future<RequestDownloadResult> retryFailedDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async {
    calls.add((trackId, variantKey));
    await gate?.future;
    return const RequestDownloadFailure(DownloadsErrorCode.invalidResponse);
  }
}

DownloadListRow _failedRow({required String? trackId}) => DownloadListRow(
  jobId: 'job-1',
  trackId: trackId,
  variantKey: trackId == null ? null : 'v1',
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
  externalVideoId: 'vid-9',
  displaySnapshot: null,
);

class _FailedStore extends SnapshotReceivedStore {
  _FailedStore(this.row);

  final DownloadListRow? row;

  @override
  DownloadSyncState build() {
    final DownloadListRow? stored = row;
    if (stored == null) {
      return super.build();
    }
    return super.build().copyWith(
      rows: <String, DownloadListRow>{stored.key: stored},
      externalKeys: stored.trackId == null
          ? const <String, String>{}
          : <String, String>{'vid-9': stored.key},
    );
  }
}

Future<(FakeExternalDownloadRepository, _RetryRecorder)> _pumpAlbum(
  WidgetTester tester,
  MeloraShell shell, {
  required DownloadListRow? row,
  Set<Permission> permissions = const <Permission>{Permission.downloadsRequest},
}) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final FakeExternalDownloadRepository external =
      FakeExternalDownloadRepository(acceptedExternalDownload);
  final _RetryRecorder retry = _RetryRecorder();
  final FakeAlbumRepository albums = fakeYtmAlbum(
    browseId: 'MPREb_abc',
    items: <Map<String, dynamic>>[
      <String, dynamic>{
        'video_id': 'vid-9',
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
    sessionControllerProvider.overrideWith(() => _Session(permissions)),
    externalDownloadRepositoryProvider.overrideWithValue(external),
    downloadRetryRepositoryProvider.overrideWithValue(retry),
    albumRepositoryProvider.overrideWithValue(albums),
    externalPageRepositoryProvider.overrideWithValue(
      FakeExternalPageRepository(),
    ),
    playbackSchedulerProvider.overrideWithValue((_, _) {}),
    librarySavesRepositoryProvider.overrideWithValue(
      FakeLibrarySavesRepository(),
    ),
    realtimeChannelControllerProvider.overrideWith(OpenRealtimeChannel.new),
    downloadSyncStoreProvider.overrideWith(() => _FailedStore(row)),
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
  return (external, retry);
}

final Finder _download = find.text(AppStrings.actionDownload);
final Finder _tryAgain = find.text(AppStrings.actionRetryDownload);

String? _toastMessage(WidgetTester tester) => ProviderScope.containerOf(
  tester.element(find.byType(Scaffold).first),
).read(toastControllerProvider).message;

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets(
        'fila failed identificada: Try again reintenta, no search-result',
        (tester) async {
          final (
            FakeExternalDownloadRepository external,
            _RetryRecorder retry,
          ) = await _pumpAlbum(
            tester,
            shell,
            row: _failedRow(trackId: 't9'),
          );

          expect(_download, findsNothing);
          expect(_tryAgain, findsOneWidget);
          await tester.tap(_tryAgain);
          await tester.pump();
          await tester.pump();

          expect(retry.calls, <(String, String)>[('t9', 'v1')]);
          expect(external.videoIds, isEmpty);
        },
      );

      testWidgets('fila failed sin identificar: Try again pide por '
          'search-result (C9e-4b; C9e-4 fijaba que no había botón y la fila '
          'quedaba sin salida)', (tester) async {
        final (FakeExternalDownloadRepository external, _RetryRecorder retry) =
            await _pumpAlbum(tester, shell, row: _failedRow(trackId: null));

        // La píldora de una fila failed es siempre Try again
        // (primaryTrackActionFor): con Download no se pintaba nada.
        expect(_download, findsNothing);
        expect(_tryAgain, findsOneWidget);
        await tester.tap(_tryAgain);
        await tester.pump();
        await tester.pump();

        expect(external.videoIds, <String>['vid-9']);
        expect(retry.calls, isEmpty);
      });

      testWidgets('C9g: Try again que el servidor rechaza avisa (antes '
          'fallaba en silencio)', (tester) async {
        final (_, _RetryRecorder retry) = await _pumpAlbum(
          tester,
          shell,
          row: _failedRow(trackId: 't9'),
        );

        await tester.tap(_tryAgain);
        await tester.pump();
        await tester.pump();

        expect(retry.calls, hasLength(1));
        expect(_toastMessage(tester), AppStrings.downloadRequestFailed);
      });

      testWidgets('C9g: doble toque en Try again manda una sola petición', (
        tester,
      ) async {
        final (_, _RetryRecorder retry) = await _pumpAlbum(
          tester,
          shell,
          row: _failedRow(trackId: 't9'),
        );
        final Completer<void> gate = Completer<void>();
        retry.gate = gate;

        await tester.tap(_tryAgain);
        await tester.pump();
        await tester.tap(_tryAgain);
        await tester.pump();
        gate.complete();
        await tester.pump();
        await tester.pump();

        expect(retry.calls, hasLength(1));
      });

      testWidgets('R18-M3: tocar la fila failed abre la hoja de reintento, no '
          'la de Download', (tester) async {
        final (FakeExternalDownloadRepository external, _RetryRecorder retry) =
            await _pumpAlbum(tester, shell, row: _failedRow(trackId: 't9'));

        await tester.tap(find.text('Only On Provider'));
        await tester.pump();
        await tester.pump(const Duration(seconds: 1));

        expect(find.text(AppStrings.retryConfirmTitle), findsOneWidget);
        expect(find.text(AppStrings.downloadConfirmTitle), findsNothing);
        await tester.tap(find.text(AppStrings.retryConfirmAction).last);
        await tester.pump();
        await tester.pump();
        expect(retry.calls, <(String, String)>[('t9', 'v1')]);
        expect(external.videoIds, isEmpty);
      });

      testWidgets('R18-M3: tocar una fila no disponible sigue abriendo la '
          'hoja de Download', (tester) async {
        await _pumpAlbum(tester, shell, row: null);

        await tester.tap(find.text('Only On Provider'));
        await tester.pump();
        await tester.pump(const Duration(seconds: 1));

        expect(find.text(AppStrings.downloadConfirmTitle), findsOneWidget);
        expect(find.text(AppStrings.retryConfirmTitle), findsNothing);
      });

      testWidgets('sin downloads.request la fila sin identificar tampoco '
          'ofrece nada', (tester) async {
        await _pumpAlbum(
          tester,
          shell,
          row: _failedRow(trackId: null),
          permissions: const <Permission>{},
        );

        expect(_tryAgain, findsNothing);
        expect(_download, findsNothing);
      });

      testWidgets('sin downloads.request no hay Try again ni Download', (
        tester,
      ) async {
        await _pumpAlbum(
          tester,
          shell,
          row: _failedRow(trackId: 't9'),
          permissions: const <Permission>{},
        );

        expect(_tryAgain, findsNothing);
        expect(_download, findsNothing);
      });
    });
  }
}
