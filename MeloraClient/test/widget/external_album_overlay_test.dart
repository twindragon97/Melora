// Álbum externo con Download all (M14 Q2): las filas del proveedor muestran el
// estado que el servidor da a su descarga en `GET /me/downloads?view=rows`,
// casadas por `external_video_id`, sin volver a pedir la página al proveedor.

import 'dart:async';

import 'package:flutter/foundation.dart' show FlutterExceptionHandler;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/bulk_downloads_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/state/external_album_bulk.dart'
    show externalAlbumBulkProvider;
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart'
    show albumPollSchedulerProvider, kAlbumPollInterval, kLivePollInterval;
import 'package:melora_client/state/server_downloads_controller.dart'
    show serverDownloadsPollSchedulerProvider, serverDownloadsProvider;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/download_bar.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;
import '../support/search_screen_fixtures.dart';

const String _browseId = 'MPREb_abc';
const String _videoNine = 'vid-9aaaaaa';
const String _videoTen = 'vid-10bbbbb';

DownloadListRow _row(
  String? externalVideoId,
  DownloadRowState rowState, {
  String? trackId,
  double? percent,
  String? jobId,
}) => DownloadListRow(
  jobId: jobId,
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

class _FakeDownloadRows implements DownloadRowsRepository {
  List<DownloadListRow> rows = <DownloadListRow>[];
  int reads = 0;
  bool fails = false;

  /// Las próximas lecturas fallan (se descuenta una por lectura).
  int failuresLeft = 0;

  /// La próxima lectura se queda esperando aquí con las filas que había al
  /// empezar, como una petición en vuelo cuando el servidor cambia.
  Completer<void>? gateNextRead;

  @override
  Future<DownloadListResult> listDownloadRows({required String baseUrl}) async {
    if (baseUrl != 'http://melora.test') {
      throw StateError('unexpected base url $baseUrl');
    }
    reads++;
    final List<DownloadListRow> snapshot = List<DownloadListRow>.of(rows);
    final Completer<void>? gate = gateNextRead;
    gateNextRead = null;
    if (gate != null) {
      await gate.future;
    }
    if (failuresLeft > 0) {
      failuresLeft--;
      return const DownloadListFailure(DownloadsErrorCode.network);
    }
    if (fails) {
      return const DownloadListFailure(DownloadsErrorCode.network);
    }
    return DownloadListSuccess(
      DownloadListResponse(
        items: const <DownloadInfoResponse>[],
        rows: snapshot,
      ),
    );
  }

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) => throw UnimplementedError('la página no pide el resumen');
}

class _FakeBulk implements BulkDownloadsRepository {
  BulkState state = BulkState.inProgress;

  @override
  Future<BulkDownloadsResult<BulkSummary>> get({
    required String baseUrl,
    required String bulkId,
  }) async {
    return BulkDownloadsSuccess<BulkSummary>(
      BulkSummary(
        id: bulkId,
        source: const BulkSource(kind: BulkSourceKind.unknown, id: ''),
        state: state,
        createdAt: null,
        itemCount: 2,
        downloadSummary: null,
        revision: null,
      ),
    );
  }

  @override
  Future<BulkDownloadsResult<StartBulkOutcome>> start({
    required String baseUrl,
    required BulkSource source,
    bool acknowledgeDeferral = false,
  }) => throw UnimplementedError();

  @override
  Future<BulkDownloadsResult<BulkPreview>> preview({
    required String baseUrl,
    required BulkSource source,
    bool acknowledgeDeferral = false,
  }) => throw UnimplementedError();

  @override
  Future<BulkDownloadsResult<List<BulkSummary>>> list({
    required String baseUrl,
  }) => throw UnimplementedError();

  @override
  Future<BulkDownloadsResult<BulkSummary>> cancel({
    required String baseUrl,
    required String bulkId,
  }) => throw UnimplementedError();
}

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
  _Harness(this.pages, this.downloads, this.bulk, this.polls);

  final FakeExternalPageRepository pages;
  final _FakeDownloadRows downloads;
  final _FakeBulk bulk;
  final ManualPollScheduler polls;

  /// Dispara los temporizadores pendientes (todos los programados hasta ahora)
  /// y deja correr las lecturas que provocan.
  Future<void> fire(WidgetTester tester) async {
    final List<({Duration delay, void Function() fire})> due =
        List<({Duration delay, void Function() fire})>.of(polls.scheduled);
    polls.scheduled.clear();
    for (final ({Duration delay, void Function() fire}) tick in due) {
      tick.fire();
    }
    for (int i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }
  }

  bool get hasPendingLiveTick => polls.scheduled.any(
    (({Duration delay, void Function() fire}) tick) =>
        tick.delay == kLivePollInterval,
  );
}

Future<_Harness> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  required bool hasActiveBulk,
  List<DownloadListRow> rows = const <DownloadListRow>[],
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
  final _FakeDownloadRows downloads = _FakeDownloadRows()..rows = rows;
  final _FakeBulk bulk = _FakeBulk();
  final ManualPollScheduler polls = ManualPollScheduler();
  FakeSignedInSession.userId = 'user-a';
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        albumPollSchedulerProvider.overrideWithValue(polls.call),
        // El sondeo propio de la pantalla de Descargas no interviene: la página
        // manda su cadencia.
        serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        externalPageRepositoryProvider.overrideWithValue(pages),
        downloadRowsRepositoryProvider.overrideWithValue(downloads),
        bulkDownloadsRepositoryProvider.overrideWithValue(bulk),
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
  return _Harness(pages, downloads, bulk, polls);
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
      testWidgets('un lote activo pinta Matching, luego Downloading con barra '
          'y al final la fila del catálogo', (tester) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[_row(_videoNine, DownloadRowState.matching)],
        );
        expect(harness.downloads.reads, 1);
        expect(find.text(_matchingLabel), findsOneWidget);
        _expectNoProgress();

        harness.downloads.rows = <DownloadListRow>[
          _row(_videoNine, DownloadRowState.downloading, percent: 40),
          _row(_videoTen, DownloadRowState.queued),
        ];
        await harness.fire(tester);
        expect(find.text(_chip(1, Availability.downloading)), findsOneWidget);
        expect(find.text(_chip(1, Availability.queued)), findsOneWidget);
        _expectProgress(tester, shell, 40);

        // El lote ya materializó Nine: sale de la lista por `external_video_id`
        // y, hasta que el sondeo la sustituya, conserva su último estado.
        harness.downloads.rows = <DownloadListRow>[
          _row(null, DownloadRowState.downloading, trackId: 't-9', percent: 80),
          _row(_videoTen, DownloadRowState.queued),
        ];
        await harness.fire(tester);
        expect(find.text(_chip(1, Availability.downloading)), findsOneWidget);
        _expectProgress(tester, shell, 40);

        harness.pages.lookupResults = [
          ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
            <String, TrackListItemResponse?>{
              _videoNine: _catalogRow('t-9', 'Nine', 'available'),
            },
          ),
        ];
        await harness.fire(tester);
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
          rows: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.failed),
            _row(_videoTen, DownloadRowState.needsPick),
          ],
        );
        expect(harness.downloads.reads, 1);
        expect(find.text(_chip(1, Availability.failed)), findsOneWidget);
        expect(find.text(_chip(1, Availability.needsPick)), findsOneWidget);
      });

      testWidgets('sin lote activo la página no superpone, pero el almacén sí lee y pinta', (
        tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: false,
          rows: <DownloadListRow>[_row(_videoNine, DownloadRowState.matching)],
        );
        await harness.fire(tester);

        // La superposición del almacén mantiene vivo el lector de view=rows en
        // cualquier lista (M19 C8a-2): la lectura es esperada y el almacén pinta
        // la fila del proveedor por external_video_id. Lo que sigue sin haber es
        // la superposición propia de la página: sus chips de resumen no cuentan
        // la fila como Matching.
        expect(harness.downloads.reads, greaterThan(0));
        expect(find.text(_chip(2, Availability.notAvailable)), findsOneWidget);
        expect(find.text(_matchingLabel), findsOneWidget);
      });

      testWidgets('la cadencia es de 2 s mientras hay trabajo y para después', (
        tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[_row(_videoNine, DownloadRowState.downloading)],
        );
        expect(harness.hasPendingLiveTick, isTrue);
        final int firstReads = harness.downloads.reads;

        await harness.fire(tester);
        expect(harness.downloads.reads, firstReads + 1);
        expect(harness.hasPendingLiveTick, isTrue);

        // El lote termina y el servidor ya no tiene nada vivo.
        harness.bulk.state = BulkState.completed;
        harness.downloads.rows = <DownloadListRow>[];
        await harness.fire(tester);
        await harness.fire(tester);
        final int readsAtStop = harness.downloads.reads;
        final int lookupsAtStop = harness.pages.lookupCalls.length;
        await harness.fire(tester);

        expect(harness.polls.scheduled, isEmpty);
        expect(harness.downloads.reads, readsAtStop);
        expect(harness.pages.lookupCalls.length, lookupsAtStop);
      });

      testWidgets('con todo en cola el sondeo es lento, y con job (un worker a '
          'punto de cogerlo) vuelve a 2 s', (tester) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[_row(_videoNine, DownloadRowState.queued)],
        );
        // El primer tick del sondeo del lote sigue su rampa 2/4/8/10 s: no es de
        // la página.
        await harness.fire(tester);
        for (int i = 0; i < 4; i++) {
          expect(harness.hasPendingLiveTick, isFalse);
          expect(
            harness.polls.scheduled.any(
              (tick) => tick.delay == kAlbumPollInterval,
            ),
            isTrue,
          );
          await harness.fire(tester);
        }

        harness.downloads.rows = <DownloadListRow>[
          _row(_videoNine, DownloadRowState.queued, jobId: 'job-9'),
        ];
        await harness.fire(tester);
        expect(harness.hasPendingLiveTick, isTrue);
      });

      testWidgets('dos fallos seguidos no los reprograma la página: manda el '
          'retroceso del propio sondeo de Descargas', (tester) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.downloading, percent: 10),
          ],
        );
        harness.downloads.fails = true;
        await harness.fire(tester);
        final int readsAfterFirstError = harness.downloads.reads;

        await harness.fire(tester);
        await harness.fire(tester);

        expect(harness.downloads.reads, readsAfterFirstError);
      });

      testWidgets('un lote cancelado deja de pintar las filas que tenía en '
          'marcha', (tester) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.downloading, percent: 95),
            _row(_videoTen, DownloadRowState.queued),
          ],
        );
        expect(find.text(_chip(1, Availability.downloading)), findsOneWidget);

        harness.bulk.state = BulkState.cancelled;
        harness.downloads.rows = <DownloadListRow>[];
        for (int i = 0; i < 4; i++) {
          await harness.fire(tester);
        }

        expect(find.text(_chip(2, Availability.notAvailable)), findsOneWidget);
        expect(find.text(_chip(1, Availability.downloading)), findsNothing);
        _expectNoProgress();
      });

      testWidgets('al acabar el lote la fila no parpadea como no disponible '
          'mientras la última consulta de filas no vuelve', (tester) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.downloading, percent: 60),
          ],
        );
        expect(find.text(_chip(1, Availability.downloading)), findsOneWidget);

        // El lote acaba, el servidor ya no menciona la fila y la consulta de
        // filas que la materializa todavía no ha respondido.
        final Completer<void> gate = Completer<void>();
        harness.pages.lookupGate = gate;
        harness.pages.lookupResults = [
          ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
            <String, TrackListItemResponse?>{
              _videoNine: _catalogRow('t-9', 'Nine', 'available'),
            },
          ),
        ];
        harness.bulk.state = BulkState.completed;
        harness.downloads.rows = <DownloadListRow>[];
        await harness.fire(tester);
        await harness.fire(tester);

        expect(find.text(_chip(1, Availability.notAvailable)), findsOneWidget);
        expect(find.text(_chip(1, Availability.downloading)), findsOneWidget);

        gate.complete();
        await tester.pump(const Duration(milliseconds: 50));
        await tester.pump(const Duration(milliseconds: 50));

        expect(find.text(_chip(1, Availability.available)), findsOneWidget);
        expect(find.text(_chip(1, Availability.downloading)), findsNothing);
        expect(find.text(_chip(1, Availability.notAvailable)), findsOneWidget);
      });

      testWidgets('un lote cancelado mientras otra fila propia sigue viva deja '
          'de pintar su fila en cola', (tester) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.queued),
            _row(_videoTen, DownloadRowState.downloading, percent: 30),
          ],
        );
        expect(find.text(_chip(1, Availability.queued)), findsOneWidget);

        harness.bulk.state = BulkState.cancelled;
        harness.downloads.rows = <DownloadListRow>[
          _row(_videoTen, DownloadRowState.downloading, percent: 50),
        ];
        for (int i = 0; i < 4; i++) {
          await harness.fire(tester);
        }

        expect(find.text(_chip(1, Availability.queued)), findsNothing);
        expect(find.text(_chip(1, Availability.notAvailable)), findsOneWidget);
        expect(find.text(_chip(1, Availability.downloading)), findsOneWidget);
      });

      testWidgets('cancelar con una lectura de filas en vuelo: aunque vuelva con '
          'las filas viejas, acaban como no disponibles', (tester) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.matching),
            _row(_videoTen, DownloadRowState.matching),
          ],
        );
        expect(find.text(_matchingLabel), findsNWidgets(2));

        final Completer<void> gate = Completer<void>();
        harness.downloads.gateNextRead = gate;
        await harness.fire(tester);

        harness.bulk.state = BulkState.cancelled;
        harness.downloads.rows = <DownloadListRow>[];
        await harness.fire(tester);
        gate.complete();
        for (int i = 0; i < 6; i++) {
          await harness.fire(tester);
        }

        expect(find.text(_chip(2, Availability.notAvailable)), findsOneWidget);
        expect(find.text(_matchingLabel), findsNothing);
      });

      testWidgets('completar con una lectura en vuelo y una fila materializada: '
          'sin parpadeo y la otra vuelve a su estado', (tester) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.matching),
            _row(_videoTen, DownloadRowState.matching),
          ],
        );
        final Completer<void> gate = Completer<void>();
        harness.downloads.gateNextRead = gate;
        await harness.fire(tester);

        harness.pages.lookupResults = [
          ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
            <String, TrackListItemResponse?>{
              _videoNine: _catalogRow('t-9', 'Nine', 'available'),
            },
          ),
        ];
        harness.bulk.state = BulkState.completed;
        harness.downloads.rows = <DownloadListRow>[];
        await harness.fire(tester);
        gate.complete();
        for (int i = 0; i < 6; i++) {
          await harness.fire(tester);
        }

        expect(find.text(_chip(1, Availability.available)), findsOneWidget);
        expect(find.text(_chip(1, Availability.notAvailable)), findsOneWidget);
        expect(find.text(_matchingLabel), findsNothing);
      });

      testWidgets('cancelar con una lectura en vuelo mientras otra fila propia '
          'sigue viva: ésa conserva su estado', (tester) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.matching),
            _row(_videoTen, DownloadRowState.downloading, percent: 30),
          ],
        );
        final Completer<void> gate = Completer<void>();
        harness.downloads.gateNextRead = gate;
        await harness.fire(tester);

        harness.bulk.state = BulkState.cancelled;
        harness.downloads.rows = <DownloadListRow>[
          _row(_videoTen, DownloadRowState.downloading, percent: 50),
        ];
        await harness.fire(tester);
        gate.complete();
        for (int i = 0; i < 6; i++) {
          await harness.fire(tester);
        }

        expect(find.text(_matchingLabel), findsNothing);
        expect(find.text(_chip(1, Availability.notAvailable)), findsOneWidget);
        expect(find.text(_chip(1, Availability.downloading)), findsOneWidget);
        _expectProgress(tester, shell, 50);
      });

      testWidgets('cancelar con la red caída: si la reconciliación se rinde, la '
          'siguiente lectura buena deja las filas como no disponibles', (
        tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.matching),
            _row(_videoTen, DownloadRowState.matching),
          ],
        );
        harness.bulk.state = BulkState.cancelled;
        harness.downloads.rows = <DownloadListRow>[];
        harness.downloads.failuresLeft = 1000;
        for (int i = 0; i < 12; i++) {
          await harness.fire(tester);
        }
        expect(find.text(_matchingLabel), findsNWidgets(2));

        // Tras un fallo la página no reprograma: lo recupera el propio sondeo de
        // Descargas (su temporizador está anulado en esta prueba).
        harness.downloads.failuresLeft = 0;
        await ProviderScope.containerOf(
          tester.element(find.byType(ExternalAlbumScreen)),
        ).read(serverDownloadsProvider.notifier).refresh();
        for (int i = 0; i < 8; i++) {
          await harness.fire(tester);
        }

        expect(find.text(_chip(2, Availability.notAvailable)), findsOneWidget);
        expect(find.text(_matchingLabel), findsNothing);
      });

      testWidgets('una lectura vieja que aterriza mientras la lectura de la '
          'reconciliación vuela no devuelve las filas a Matching', (
        tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.matching),
            _row(_videoTen, DownloadRowState.matching),
          ],
        );
        final Completer<void> staleGate = Completer<void>();
        harness.downloads.gateNextRead = staleGate;
        await harness.fire(tester);

        final Completer<void> reconcileGate = Completer<void>();
        harness.bulk.state = BulkState.cancelled;
        harness.downloads.rows = <DownloadListRow>[];
        harness.downloads.gateNextRead = reconcileGate;
        await harness.fire(tester);
        await harness.fire(tester);

        staleGate.complete();
        await tester.pump(const Duration(milliseconds: 50));
        await tester.pump(const Duration(milliseconds: 50));
        reconcileGate.complete();
        for (int i = 0; i < 6; i++) {
          await harness.fire(tester);
        }

        expect(find.text(_chip(2, Availability.notAvailable)), findsOneWidget);
        expect(find.text(_matchingLabel), findsNothing);
      });

      testWidgets('las consultas que lanzan tras acabar el lote también '
          'cuentan para el tope de reintentos', (tester) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.downloading, percent: 60),
          ],
        );
        final FlutterExceptionHandler? previousOnError = FlutterError.onError;
        FlutterError.onError = (FlutterErrorDetails _) {};
        addTearDown(() => FlutterError.onError = previousOnError);
        harness.pages.lookupThrowsOnCalls = <int>{
          for (int i = harness.pages.lookupCalls.length; i < 200; i++) i,
        };
        harness.bulk.state = BulkState.completed;
        harness.downloads.rows = <DownloadListRow>[];
        for (int i = 0; i < 20; i++) {
          await harness.fire(tester);
        }
        final int callsAtCap = harness.pages.lookupCalls.length;
        for (int i = 0; i < 5; i++) {
          await harness.fire(tester);
        }

        expect(harness.polls.scheduled, isEmpty);
        expect(harness.pages.lookupCalls.length, callsAtCap);
        expect(callsAtCap, lessThan(20));
      });

      testWidgets('un segundo lote en la misma página hace su primera lectura '
          'sin esperar al pulso', (tester) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[
            _row(_videoNine, DownloadRowState.downloading, percent: 60),
          ],
        );
        harness.bulk.state = BulkState.completed;
        harness.downloads.rows = <DownloadListRow>[];
        for (int i = 0; i < 4; i++) {
          await harness.fire(tester);
        }
        expect(harness.polls.scheduled, isEmpty);
        final int readsBeforeSecondBatch = harness.downloads.reads;

        harness.bulk.state = BulkState.inProgress;
        harness.downloads.rows = <DownloadListRow>[
          _row(_videoTen, DownloadRowState.matching),
        ];
        ProviderScope.containerOf(
          tester.element(find.byType(ExternalAlbumScreen)),
        ).read(externalAlbumBulkProvider(_browseId).notifier).adopt(
          const BulkSummary(
            id: 'bulk-2',
            source: BulkSource(kind: BulkSourceKind.unknown, id: ''),
            state: BulkState.inProgress,
            createdAt: null,
            itemCount: 1,
            downloadSummary: null,
            revision: null,
          ),
        );
        await tester.pump(const Duration(milliseconds: 50));
        await tester.pump(const Duration(milliseconds: 50));

        expect(harness.downloads.reads, greaterThan(readsBeforeSecondBatch));
        expect(find.text(_matchingLabel), findsOneWidget);
      });

      testWidgets('en segundo plano no se lee y al volver se reengancha', (
        tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          hasActiveBulk: true,
          rows: <DownloadListRow>[_row(_videoNine, DownloadRowState.downloading)],
        );
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
        await tester.pump();
        final int pausedReads = harness.downloads.reads;
        final int pausedLookups = harness.pages.lookupCalls.length;

        await harness.fire(tester);
        expect(harness.downloads.reads, pausedReads);
        expect(harness.pages.lookupCalls.length, pausedLookups);

        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.resumed,
        );
        await tester.pump(const Duration(milliseconds: 50));
        await tester.pump(const Duration(milliseconds: 50));
        expect(harness.downloads.reads, greaterThan(pausedReads));
        expect(harness.hasPendingLiveTick, isTrue);
      });
    });
  }
}
