// M15 C3 (D-229): «Pause all / Resume all» en Downloads, en escritorio y en
// movil. La etiqueta sale de `paused_by_you` del servidor, sin optimismo: solo
// cambia con la respuesta. Contra el repositorio falso: el servidor todavia no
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
import 'package:melora_client/features/downloads/desktop_downloads_screen.dart';
import 'package:melora_client/features/downloads/downloads_screen.dart';
import 'package:melora_client/features/downloads/pause_all.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/optimism_scheduler.dart';
import 'package:melora_client/state/pause_all_optimism.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/import_sync.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';
import '../support/inert_import_sync.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;
import '../support/realtime_fakes.dart' show StoppedRealtimeChannel;

const int _responseVersion = 41;

class _FakeQueue implements DownloadQueueRepository {
  final List<String> calls = <String>[];
  Completer<void>? gate;
  PauseResult result = const PauseSuccess(
    PauseStateResponse(pausedByYou: true, version: _responseVersion),
  );

  /// Una excepción que no es de Dio, como un fallo de decodificación.
  Object? error;

  @override
  Future<PauseResult> pauseDownloads({required String baseUrl}) async {
    calls.add('pause');
    await gate?.future;
    if (error != null) {
      throw error!;
    }
    return result;
  }

  @override
  Future<PauseResult> resumeDownloads({required String baseUrl}) async {
    calls.add('resume');
    await gate?.future;
    return result;
  }

  @override
  Future<RotateResult> rotateBulkItem({
    required String baseUrl,
    required String bulkId,
    String? trackId,
    String? externalVideoId,
  }) => throw StateError('C3 no rota');

  @override
  Future<RotateResult> rotateJob({
    required String baseUrl,
    required String jobId,
  }) => throw StateError('C3 no rota');
}

class _FakeRows implements DownloadRowsRepository {
  _FakeRows(this.pausedByYou);

  final bool? pausedByYou;
  int reads = 0;
  bool failing = false;

  /// Version de la lectura: la respuesta de pausar sube el suelo a 41, asi que
  /// una lectura mas vieja (o sin version) la descarta el almacen.
  int? version;

  @override
  Future<DownloadListResult> listDownloadRows({required String baseUrl}) async {
    reads++;
    if (failing) {
      return const DownloadListFailure(DownloadsErrorCode.forbidden);
    }
    return DownloadListSuccess(
      DownloadListResponse(
        items: const <DownloadInfoResponse>[],
        version: version,
        pausedByYou: pausedByYou,
      ),
    );
  }

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());
}

DownloadListRow _row(String wait, {String id = '1'}) =>
    DownloadListRow.fromJson(<String, dynamic>{
      'job_id': 'job-$id',
      'track_id': 'track-$id',
      'variant_key': 'v',
      'state': 'queued',
      'row_state': 'queued',
      'queue_wait': wait,
      'queue_position': 3,
      'display_snapshot': <String, dynamic>{
        'title': 'Una pista',
        'artists': <String>['Alguien'],
      },
    });

void _seed(
  ProviderContainer container, {
  required bool pausedByYou,
  required String wait,
  int version = 10,
}) {
  container
      .read(downloadSyncStoreProvider.notifier)
      .applySnapshot(
        version: version,
        rows: <DownloadListRow>[_row(wait)],
        summary: const DownloadRowsSummary(),
        pausedByYou: pausedByYou,
      );
}

void main() {
  late _FakeQueue queue;
  late _FakeRows rowsRepository;

  setUp(() {
    queue = _FakeQueue();
    FakeSignedInSession.userId = 'user-a';
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Pause all en ${shell.name}', () {
      Future<void> pumpDownloads(
        WidgetTester tester,
        bool? pausedByYou, {
        bool realDeadline = false,
      }) async {
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = shell == MeloraShell.desktop
            ? const Size(1500, 3000)
            : const Size(800, 3000);
        addTearDown(tester.view.reset);
        rowsRepository = _FakeRows(pausedByYou);
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              sessionControllerProvider.overrideWith(FakeSignedInSession.new),
              importSyncProvider.overrideWith(InertImportSync.new),
              downloadQueueRepositoryProvider.overrideWithValue(queue),
              downloadRowsRepositoryProvider.overrideWithValue(rowsRepository),
              serverDownloadsPollSchedulerProvider.overrideWithValue(
                ManualPollScheduler().call,
              ),
              platformOverrideProvider.overrideWithValue(shell),
              toastSchedulerProvider.overrideWithValue((_, _) {}),
              if (!realDeadline)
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

      ProviderContainer containerOf(WidgetTester tester) =>
          ProviderScope.containerOf(
            tester.element(find.byType(Scaffold).first),
          );

      testWidgets('(a) pausedByYou false: Pause all llama a pauseDownloads y '
          'la etiqueta cambia solo con la respuesta', (tester) async {
        queue.gate = Completer<void>();
        await pumpDownloads(tester, false);
        expect(find.text(AppStrings.pauseAll), findsOneWidget);

        await tester.tap(find.text(AppStrings.pauseAll));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, <String>['pause']);
        // D-241: el boton ya cambio, antes de que el servidor conteste.
        expect(find.text(AppStrings.resumeAll), findsOneWidget);
        expect(find.text(AppStrings.pauseAll), findsNothing);
        expect(
          containerOf(tester).read(downloadSyncStoreProvider).rowsFloor,
          isNull,
        );

        queue.gate!.complete();
        await tester.pump();
        await tester.pump();

        expect(find.text(AppStrings.resumeAll), findsOneWidget);
        expect(find.text(AppStrings.pauseAll), findsNothing);
        expect(
          containerOf(tester).read(downloadSyncStoreProvider).rowsFloor,
          _responseVersion,
        );
        expect(
          containerOf(tester).read(toastControllerProvider).message,
          AppStrings.downloadsPaused,
        );
      });

      testWidgets('(f) Resume all: filas a «Waiting to start» al instante, '
          'y siguen asi hasta que llega el estado real', (tester) async {
        queue.gate = Completer<void>();
        queue.result = const PauseSuccess(
          PauseStateResponse(pausedByYou: false, version: _responseVersion),
        );
        await pumpDownloads(tester, true);
        _seed(containerOf(tester), pausedByYou: true, wait: 'paused_by_you');
        await tester.pump();
        expect(find.text('Paused by you'), findsOneWidget);

        await tester.tap(find.text(AppStrings.resumeAll));
        await tester.pump();

        expect(find.text(AppStrings.pauseAll), findsOneWidget);
        expect(find.text('Waiting to start'), findsOneWidget);
        expect(find.text('Paused by you'), findsNothing);

        queue.gate!.complete();
        await tester.pump();
        await tester.pump();

        // La respuesta llego pero las filas aun no: sigue la espera.
        expect(find.text('Waiting to start'), findsOneWidget);
        expect(
          containerOf(tester).read(toastControllerProvider).message,
          AppStrings.downloadsResumed,
        );

        // Llega el estado real (otro delta del canal).
        containerOf(tester)
            .read(downloadSyncStoreProvider.notifier)
            .applyChanged(
              version: _responseVersion + 1,
              upserts: <DownloadListRow>[_row('waiting_turn')],
              removed: const <RemovedDownloadRow>[],
              bulks: const <Map<String, Object?>>[],
              summary: null,
            );
        await tester.pump();

        expect(find.text('Waiting to start'), findsNothing);
        expect(
          find.text(
            AppStrings.downloadQueueWaitLabel(DownloadQueueWait.waitingTurn),
          ),
          findsOneWidget,
        );
      });

      testWidgets('(g) Pause all: las filas en cola pasan a «Paused by you» '
          'al instante', (tester) async {
        queue.gate = Completer<void>();
        await pumpDownloads(tester, false);
        _seed(containerOf(tester), pausedByYou: false, wait: 'waiting_turn');
        await tester.pump();

        await tester.tap(find.text(AppStrings.pauseAll));
        await tester.pump();

        expect(find.text('Paused by you'), findsOneWidget);
        queue.gate!.complete();
        await tester.pump();
        await tester.pump();
      });

      testWidgets('(h) un rechazo revierte boton y filas y lo dice', (
        tester,
      ) async {
        queue.gate = Completer<void>();
        queue.result = const PauseFailure(DownloadQueueErrorCode.rateLimited);
        await pumpDownloads(tester, true);
        _seed(containerOf(tester), pausedByYou: true, wait: 'paused_by_you');
        await tester.pump();

        await tester.tap(find.text(AppStrings.resumeAll));
        await tester.pump();
        expect(find.text('Waiting to start'), findsOneWidget);

        queue.gate!.complete();
        await tester.pump();
        await tester.pump();

        expect(find.text(AppStrings.resumeAll), findsOneWidget);
        expect(find.text('Paused by you'), findsOneWidget);
        expect(find.text('Waiting to start'), findsNothing);
        expect(
          containerOf(tester).read(toastControllerProvider).message,
          AppStrings.downloadRequestFailed,
        );
      });

      testWidgets('(i) una lectura vieja mientras vuela no pisa lo optimista', (
        tester,
      ) async {
        queue.gate = Completer<void>();
        queue.result = const PauseSuccess(
          PauseStateResponse(pausedByYou: false, version: _responseVersion),
        );
        await pumpDownloads(tester, true);
        _seed(containerOf(tester), pausedByYou: true, wait: 'paused_by_you');
        await tester.pump();

        await tester.tap(find.text(AppStrings.resumeAll));
        await tester.pump();

        // Una lectura anterior a la accion, que el suelo todavia admite.
        _seed(
          containerOf(tester),
          pausedByYou: true,
          wait: 'paused_by_you',
          version: 11,
        );
        await tester.pump();

        expect(find.text(AppStrings.pauseAll), findsOneWidget);
        expect(find.text('Waiting to start'), findsOneWidget);
        expect(find.text('Paused by you'), findsNothing);

        queue.gate!.complete();
        await tester.pump();
        await tester.pump();

        // Y una vieja que llega despues de la respuesta la rechaza el suelo.
        _seed(
          containerOf(tester),
          pausedByYou: true,
          wait: 'paused_by_you',
          version: 12,
        );
        await tester.pump();
        expect(find.text(AppStrings.pauseAll), findsOneWidget);
        expect(
          containerOf(tester).read(downloadSyncStoreProvider).pausedByYou,
          isFalse,
        );
      });

      testWidgets('(j) el aviso nuevo sustituye al actual al instante', (
        tester,
      ) async {
        await pumpDownloads(tester, false);
        containerOf(
          tester,
        ).read(toastControllerProvider.notifier).show('Aviso anterior');

        await tester.tap(find.text(AppStrings.pauseAll));
        await tester.pump();
        await tester.pump();

        expect(
          containerOf(tester).read(toastControllerProvider).message,
          AppStrings.downloadsPaused,
        );
      });

      testWidgets('(b) pausedByYou true: Resume all llama a resumeDownloads', (
        tester,
      ) async {
        queue.result = const PauseSuccess(
          PauseStateResponse(pausedByYou: false, version: _responseVersion),
        );
        await pumpDownloads(tester, true);
        expect(find.text(AppStrings.resumeAll), findsOneWidget);

        await tester.tap(find.text(AppStrings.resumeAll));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, <String>['resume']);
        expect(find.text(AppStrings.pauseAll), findsOneWidget);
      });

      testWidgets('(c) pausedByYou null: no se muestra el boton', (
        tester,
      ) async {
        await pumpDownloads(tester, null);

        expect(find.text(AppStrings.pauseAll), findsNothing);
        expect(find.text(AppStrings.resumeAll), findsNothing);
      });

      testWidgets('(d) un 429 muestra el aviso y devuelve la etiqueta', (
        tester,
      ) async {
        queue.result = const PauseFailure(DownloadQueueErrorCode.rateLimited);
        await pumpDownloads(tester, false);

        await tester.tap(find.text(AppStrings.pauseAll));
        await tester.pump();
        await tester.pump();

        expect(queue.calls, hasLength(1));
        expect(
          containerOf(tester).read(toastControllerProvider).message,
          AppStrings.downloadRequestFailed,
        );
        expect(find.text(AppStrings.pauseAll), findsOneWidget);
      });

      testWidgets('(e) un doble toque produce una sola peticion', (
        tester,
      ) async {
        queue.gate = Completer<void>();
        await pumpDownloads(tester, false);

        await tester.tap(find.text(AppStrings.pauseAll));
        await tester.pump();
        // El boton ya dice «Resume all»: el segundo toque cae sobre el.
        await tester.tap(find.text(AppStrings.resumeAll));
        await tester.pump();

        expect(queue.calls, <String>['pause']);
        queue.gate!.complete();
        await tester.pump();
        await tester.pump();
      });

      // Dos filas «Paused by you», Resume all y respuesta ya asentada.
      Future<void> resumeAllSettled(
        WidgetTester tester, {
        bool realDeadline = false,
      }) async {
        queue.result = const PauseSuccess(
          PauseStateResponse(pausedByYou: false, version: _responseVersion),
        );
        await pumpDownloads(tester, true, realDeadline: realDeadline);
        containerOf(tester)
            .read(downloadSyncStoreProvider.notifier)
            .applySnapshot(
              version: 10,
              rows: <DownloadListRow>[
                _row('paused_by_you', id: '1'),
                _row('paused_by_you', id: '2'),
              ],
              summary: const DownloadRowsSummary(),
              pausedByYou: true,
            );
        await tester.pump();
        await tester.tap(find.text(AppStrings.resumeAll));
        await tester.pump();
        await tester.pump();
        expect(find.text('Waiting to start'), findsNWidgets(2));
      }

      void upsert(WidgetTester tester, DownloadListRow row) {
        containerOf(tester)
            .read(downloadSyncStoreProvider.notifier)
            .applyChanged(
              version: _responseVersion + 1,
              upserts: <DownloadListRow>[row],
              removed: const <RemovedDownloadRow>[],
              bulks: const <Map<String, Object?>>[],
              summary: null,
            );
      }

      testWidgets('(k) un delta de otra fila no suelta las afectadas', (
        tester,
      ) async {
        await resumeAllSettled(tester);

        upsert(tester, _row('waiting_turn', id: '3'));
        await tester.pump();

        expect(find.text('Waiting to start'), findsNWidgets(2));
        expect(find.text('Paused by you'), findsNothing);
        expect(find.text(AppStrings.pauseAll), findsOneWidget);
      });

      testWidgets('(l) el upsert de la propia fila la saca de la capa', (
        tester,
      ) async {
        await resumeAllSettled(tester);

        upsert(tester, _row('waiting_turn', id: '1'));
        await tester.pump();

        expect(find.text('Waiting to start'), findsOneWidget);
        expect(
          find.text(
            AppStrings.downloadQueueWaitLabel(DownloadQueueWait.waitingTurn),
          ),
          findsOneWidget,
        );
      });

      testWidgets('(m) vencido el plazo relee y suelta la capa al llegar', (
        tester,
      ) async {
        await resumeAllSettled(tester, realDeadline: true);
        rowsRepository.version = 100;
        final int readsBefore = rowsRepository.reads;

        await tester.pump(pauseOptimismTimeout - const Duration(seconds: 1));
        expect(rowsRepository.reads, readsBefore);
        expect(containerOf(tester).read(pauseAllOptimismProvider), isNotNull);

        await tester.pump(const Duration(seconds: 1));
        await tester.pump();

        expect(rowsRepository.reads, readsBefore + 1);
        expect(containerOf(tester).read(pauseAllOptimismProvider), isNull);
      });

      testWidgets('(m2) una lectura que el almacen descarta no suelta la capa: '
          'da otro plazo y despues suelta avisando', (tester) async {
        await resumeAllSettled(tester, realDeadline: true);
        rowsRepository.version = null;
        containerOf(tester).read(toastControllerProvider.notifier).dismiss();

        await tester.pump(pauseOptimismTimeout);
        await tester.pump();

        expect(containerOf(tester).read(pauseAllOptimismProvider), isNotNull);
        expect(find.text('Waiting to start'), findsNWidgets(2));
        expect(
          containerOf(tester).read(toastControllerProvider).message,
          isNull,
        );

        await tester.pump(pauseOptimismTimeout);
        await tester.pump();

        expect(containerOf(tester).read(pauseAllOptimismProvider), isNull);
        expect(
          containerOf(tester).read(toastControllerProvider).message,
          AppStrings.downloadRequestFailed,
        );
      });

      testWidgets('(n) vencido el plazo con la relectura fallida, suelta y '
          'avisa', (tester) async {
        await resumeAllSettled(tester, realDeadline: true);
        rowsRepository.failing = true;
        containerOf(tester).read(toastControllerProvider.notifier).dismiss();

        await tester.pump(pauseOptimismTimeout);
        await tester.pump();

        expect(containerOf(tester).read(pauseAllOptimismProvider), isNull);
        expect(
          containerOf(tester).read(toastControllerProvider).message,
          AppStrings.downloadRequestFailed,
        );
      });

      testWidgets('(p) la respuesta de A llegando en la sesion de B no borra '
          'la capa optimista de B', (tester) async {
        queue.gate = Completer<void>();
        await pumpDownloads(tester, false);
        final ProviderContainer container = containerOf(tester);

        await tester.tap(find.text(AppStrings.pauseAll));
        await tester.pump();
        expect(queue.calls, <String>['pause']);

        (container.read(sessionControllerProvider.notifier)
                as FakeSignedInSession)
            .signInAs('user-b');
        await tester.pump();
        container
            .read(pauseAllOptimismProvider.notifier)
            .begin(pausedByYou: true);
        expect(container.read(pauseAllOptimismProvider), isNotNull);

        queue.gate!.complete();
        await tester.pump();
        await tester.pump();

        expect(container.read(pauseAllOptimismProvider), isNotNull);
      });

      testWidgets('(o) una excepcion que no es de Dio limpia la capa', (
        tester,
      ) async {
        await pumpDownloads(tester, false);
        queue.error = StateError('cuerpo ilegible');

        await expectLater(
          togglePauseAll(
            tester.element(find.byType(Scaffold).first),
            isPausedByYou: false,
          ),
          throwsStateError,
        );
        await tester.pump();

        expect(containerOf(tester).read(pauseAllOptimismProvider), isNull);
        expect(find.text(AppStrings.pauseAll), findsOneWidget);
      });
    });
  }
}
