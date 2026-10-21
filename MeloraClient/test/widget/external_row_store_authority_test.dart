// M19 C9b (revisión final R14): en el álbum externo, (M1) una fila a la que se
// llega por `video_id` que sale de la foto REST sin canal fuerza la relectura
// por `lookup` aunque el índice `externalKeys` desaparezca en esa misma
// transición, y (M2) cuando el almacén conoce la fila manda sobre el estado
// optimista de `externalDownloadController`.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_download_repository.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/downloads/list_header_refresh.dart'
    show kListHeaderRefreshDelay;
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_download_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/realtime_fakes.dart' show storeHasAuthority;

const String _browseId = 'MPREb_abc';
const String _video = 'vid-9aaaaaa';

DownloadListRow _row(
  DownloadRowState rowState, {
  String? trackId,
  String? variantKey,
}) => DownloadListRow(
  jobId: 'job-9',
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
  externalVideoId: _video,
  displaySnapshot: null,
);

class _RequestedQueued extends ExternalDownloadController {
  @override
  ExternalDownloadState build() => const ExternalDownloadState(
    availabilityByVideoId: <String, Availability>{_video: Availability.queued},
  );
}

class _CanRequestSession extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: const <Permission>{Permission.downloadsRequest},
  );
}

String _label(Availability availability) =>
    AppStrings.availabilityLabel(availability, MeloraShell.mobile);

Future<(DownloadSyncStore, FakeExternalPageRepository)> _pumpAlbum(
  WidgetTester tester, {
  bool optimisticQueued = false,
  bool canRequestDownloads = false,
  String? pageDownloadState,
  ExternalDownloadRepository? downloads,
  List<void Function()>? ticks,
}) async {
  tester.view.physicalSize = const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  FakeSignedInSession.userId = 'user-a';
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
            'video_id': _video,
            'title': 'Nine',
            'artists': <dynamic>['AC/DC'],
            'album_title': 'Live Album',
            'duration_ms': 200000,
            'explicit': false,
            'download_state': ?pageDownloadState,
          },
        ],
        'external': <String, dynamic>{'status': 'ok'},
      }),
    ),
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        ...storeHasAuthority,
        ...quietDownloadRowsReader,
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((
          Duration _,
          void Function() onTick,
        ) {
          ticks?.add(onTick);
          return () {};
        }),
        if (downloads != null)
          externalDownloadRepositoryProvider.overrideWithValue(downloads),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        sessionControllerProvider.overrideWith(
          canRequestDownloads
              ? _CanRequestSession.new
              : FakeSignedInSession.new,
        ),
        externalPageRepositoryProvider.overrideWithValue(pages),
        if (optimisticQueued)
          externalDownloadControllerProvider.overrideWith(_RequestedQueued.new),
      ],
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: const Scaffold(body: ExternalAlbumScreen(browseId: _browseId)),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  final DownloadSyncStore store = ProviderScope.containerOf(
    tester.element(find.byType(Scaffold).first),
  ).read(downloadSyncStoreProvider.notifier);
  return (store, pages);
}

void main() {
  testWidgets('M1: la fila identificada que sale de la foto REST relee por '
      'lookup aunque el índice desaparezca en esa misma foto', (tester) async {
    final (DownloadSyncStore store, FakeExternalPageRepository pages) =
        await _pumpAlbum(tester);

    store.applySnapshot(
      version: 10,
      rows: <DownloadListRow>[
        _row(DownloadRowState.downloading, trackId: 't-9', variantKey: ''),
      ],
      summary: const DownloadRowsSummary(),
    );
    await tester.pump(kListHeaderRefreshDelay);
    await tester.pump(const Duration(milliseconds: 50));
    final int callsBefore = pages.lookupCalls.length;

    store.applySnapshot(
      version: 11,
      rows: const <DownloadListRow>[],
      summary: const DownloadRowsSummary(),
    );
    await tester.pump(kListHeaderRefreshDelay);
    await tester.pump(const Duration(milliseconds: 50));

    expect(pages.lookupCalls.length, callsBefore + 1);
    expect(pages.lookupCalls.last, <String>[_video]);
  });

  testWidgets('M2: el almacén manda sobre el sondeo por job, y cancelar saca '
      'la fila de Matching al instante', (tester) async {
    final (DownloadSyncStore store, _) = await _pumpAlbum(
      tester,
      optimisticQueued: true,
    );
    // Petición en vuelo: aún no la conoce el almacén, manda el optimista.
    expect(find.text(_label(Availability.queued)), findsOneWidget);

    store.applyChanged(
      version: 10,
      upserts: <DownloadListRow>[_row(DownloadRowState.downloading)],
      removed: const <RemovedDownloadRow>[],
      bulks: const <Map<String, Object?>>[],
      summary: null,
    );
    await tester.pump();
    expect(find.text(_label(Availability.downloading)), findsOneWidget);
    expect(find.text(_label(Availability.queued)), findsNothing);

    store.applyChanged(
      version: 11,
      upserts: const <DownloadListRow>[],
      removed: const <RemovedDownloadRow>[
        RemovedDownloadRow(
          trackId: null,
          variantKey: null,
          externalVideoId: _video,
          rowState: 'not_available',
        ),
      ],
      bulks: const <Map<String, Object?>>[],
      summary: null,
    );
    await tester.pump();
    expect(find.text(_label(Availability.matching)), findsNothing);
    expect(find.text(_label(Availability.queued)), findsNothing);
    expect(find.text(_label(Availability.notAvailable)), findsOneWidget);
  });

  Future<void> failedInStoreAndOnPage(
    WidgetTester tester, {
    required bool canRequestDownloads,
  }) async {
    final (DownloadSyncStore store, _) = await _pumpAlbum(
      tester,
      canRequestDownloads: canRequestDownloads,
      pageDownloadState: 'failed',
    );
    store.applySnapshot(
      version: 10,
      rows: <DownloadListRow>[_row(DownloadRowState.failed)],
      summary: const DownloadRowsSummary(),
    );
    await tester.pump(kListHeaderRefreshDelay);
    await tester.pump(const Duration(milliseconds: 50));
    expect(find.text(_label(Availability.failed)), findsOneWidget);
    await tester.tap(find.text('Nine'));
    await tester.pumpAndSettle();
  }

  testWidgets('C9d-2: sin downloads.request la fila failed del almacén no '
      'ofrece Try again aunque la página la traiga failed', (tester) async {
    await failedInStoreAndOnPage(tester, canRequestDownloads: false);

    expect(find.text(AppStrings.retryConfirmAction), findsNothing);
  });

  testWidgets('C9d-2 (control): con downloads.request la misma fila failed '
      'sí ofrece Try again', (tester) async {
    await failedInStoreAndOnPage(tester, canRequestDownloads: true);

    expect(find.text(AppStrings.retryConfirmAction), findsWidgets);
  });

  Future<void> requestNine(
    WidgetTester tester, {
    String confirm = AppStrings.downloadConfirmAction,
  }) async {
    await tester.tap(find.text('Nine'));
    await tester.pumpAndSettle();
    await tester.tap(find.text(confirm).last);
    await tester.pump();
  }

  testWidgets('C9d-3 A: tras un job failed, Download vuelve a pedir la '
      'descarga', (tester) async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload)
          ..pollResults = <ExternalDownloadPollResult>[jobInState('failed')];
    final List<void Function()> ticks = <void Function()>[];
    final (DownloadSyncStore store, _) = await _pumpAlbum(
      tester,
      canRequestDownloads: true,
      downloads: repository,
      ticks: ticks,
    );
    await requestNine(tester);
    await tester.pumpAndSettle();
    expect(repository.videoIds, <String>[_video]);

    ticks.last();
    await tester.pump();
    await tester.pump();
    store.applySnapshot(
      version: 10,
      rows: <DownloadListRow>[_row(DownloadRowState.failed)],
      summary: const DownloadRowsSummary(),
    );
    await tester.pump(kListHeaderRefreshDelay);
    await tester.pump(const Duration(milliseconds: 50));
    expect(find.text(_label(Availability.failed)), findsOneWidget);

    await requestNine(tester, confirm: AppStrings.retryConfirmAction);
    await tester.pumpAndSettle();
    expect(repository.videoIds, <String>[_video, _video]);
  });

  testWidgets('C9e-5 B2: un failed local del sondeo por job, sin fila en el '
      'almacén, ofrece Try again y pide otra vez', (tester) async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload)
          ..pollResults = <ExternalDownloadPollResult>[jobInState('failed')];
    final List<void Function()> ticks = <void Function()>[];
    await _pumpAlbum(
      tester,
      canRequestDownloads: true,
      downloads: repository,
      ticks: ticks,
    );
    await requestNine(tester);
    await tester.pumpAndSettle();
    expect(repository.videoIds, <String>[_video]);

    ticks.last();
    await tester.pump();
    await tester.pump();
    expect(find.text(_label(Availability.failed)), findsOneWidget);

    await requestNine(tester, confirm: AppStrings.retryConfirmAction);
    await tester.pumpAndSettle();
    expect(repository.videoIds, <String>[_video, _video]);
  });

  Future<void> storeCancelled(DownloadSyncStore store, WidgetTester t) async {
    store.applyChanged(
      version: 11,
      upserts: const <DownloadListRow>[],
      removed: const <RemovedDownloadRow>[
        RemovedDownloadRow(
          trackId: null,
          variantKey: null,
          externalVideoId: _video,
          rowState: 'not_available',
        ),
      ],
      bulks: const <Map<String, Object?>>[],
      summary: null,
    );
    await t.pump();
  }

  testWidgets('C9d-3 B: cancelada desde Descargas con el sondeo aún sin '
      'PollGone, Download pide otra vez', (tester) async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload);
    final (DownloadSyncStore store, _) = await _pumpAlbum(
      tester,
      optimisticQueued: true,
      canRequestDownloads: true,
      downloads: repository,
    );
    store.applyChanged(
      version: 10,
      upserts: <DownloadListRow>[_row(DownloadRowState.downloading)],
      removed: const <RemovedDownloadRow>[],
      bulks: const <Map<String, Object?>>[],
      summary: null,
    );
    await tester.pump();
    await storeCancelled(store, tester);
    expect(find.text(_label(Availability.notAvailable)), findsOneWidget);

    await requestNine(tester);
    await tester.pumpAndSettle();
    expect(repository.videoIds, <String>[_video]);
  });

  testWidgets('C9d-3 C: con la petición en vuelo sobre una fila que el '
      'almacén conoce se ve en cola, sin Download', (tester) async {
    final Completer<void> gate = Completer<void>();
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload, gate: gate);
    final (DownloadSyncStore store, _) = await _pumpAlbum(
      tester,
      canRequestDownloads: true,
      downloads: repository,
    );
    await storeCancelled(store, tester);
    expect(find.text(_label(Availability.notAvailable)), findsOneWidget);

    await requestNine(tester);
    await tester.pump();
    expect(repository.videoIds, <String>[_video]);
    expect(find.text(_label(Availability.queued)), findsOneWidget);
    expect(find.text(_label(Availability.notAvailable)), findsNothing);

    gate.complete();
    await tester.pumpAndSettle();
  });
}
