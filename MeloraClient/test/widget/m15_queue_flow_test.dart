// M15 C-IT: flujo encadenado de la cola de Downloads contra un servidor falso
// CON ESTADO. El falso recuerda el orden del lote y la pausa; cada respuesta
// cambia ese estado y sube su version, y la pantalla relee despues (el tick de
// sondeo) con el almacen real. Rotar, pausar y reanudar en una misma sesion,
// en movil y en escritorio.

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
import 'package:melora_client/state/optimism_scheduler.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;
import '../support/realtime_fakes.dart' show StoppedRealtimeChannel;

/// Servidor falso de un solo lote de 5 filas en cola.
class _StatefulServer
    implements DownloadQueueRepository, DownloadRowsRepository {
  List<int> order = <int>[1, 2, 3, 4, 5];
  bool isPausedByYou = false;
  int version = 10;
  Completer<void>? rotateGate;

  /// Si es false, rotar responde 200 pero no toca el orden (mutacion).
  bool reordersOnRotate = true;

  @override
  Future<RotateResult> rotateJob({
    required String baseUrl,
    required String jobId,
  }) async {
    await rotateGate?.future;
    if (reordersOnRotate) {
      final int index = order.indexOf(
        int.parse(jobId.substring('job-'.length)),
      );
      order = <int>[...order.sublist(index), ...order.sublist(0, index)];
    }
    version++;
    return RotateSuccess(RotateResponse(revision: version, version: version));
  }

  @override
  Future<PauseResult> pauseDownloads({required String baseUrl}) async {
    isPausedByYou = true;
    version++;
    return PauseSuccess(
      PauseStateResponse(pausedByYou: true, version: version),
    );
  }

  @override
  Future<PauseResult> resumeDownloads({required String baseUrl}) async {
    isPausedByYou = false;
    version++;
    return PauseSuccess(
      PauseStateResponse(pausedByYou: false, version: version),
    );
  }

  @override
  Future<RotateResult> rotateBulkItem({
    required String baseUrl,
    required String bulkId,
    String? trackId,
    String? externalVideoId,
  }) => throw StateError('C-IT rota por job');

  @override
  Future<DownloadListResult> listDownloadRows({required String baseUrl}) async {
    final List<DownloadListRow> rows = <DownloadListRow>[
      for (int i = 0; i < order.length; i++) _row(order[i], i + 1),
    ];
    return DownloadListSuccess(
      DownloadListResponse(
        items: const <DownloadInfoResponse>[],
        rows: rows,
        version: version,
        pausedByYou: isPausedByYou,
      ),
    );
  }

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());

  DownloadListRow _row(int number, int position) => DownloadListRow(
    jobId: 'job-$number',
    trackId: 't-$number',
    variantKey: 'v',
    state: DownloadRowState.queued.name,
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
    displaySnapshot: DownloadDisplaySnapshot(
      title: 'Song $number',
      artists: const <String>['Some Artist'],
      durationMs: 215000,
      thumbnail: null,
    ),
    queuePosition: isPausedByYou ? null : position,
    queueWait: isPausedByYou ? DownloadQueueWait.pausedByYou : null,
    reprioritizable: !isPausedByYou,
    bulkId: 'lote',
  );
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('Flujo de la cola en ${shell.name}', () {
      late _StatefulServer server;
      late ManualPollScheduler scheduler;

      setUp(() {
        server = _StatefulServer();
        scheduler = ManualPollScheduler();
        FakeSignedInSession.userId = 'user-a';
      });

      Future<void> pumpDownloads(WidgetTester tester) async {
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = shell == MeloraShell.desktop
            ? const Size(1500, 3000)
            : const Size(800, 3000);
        addTearDown(tester.view.reset);
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              sessionControllerProvider.overrideWith(FakeSignedInSession.new),
              downloadQueueRepositoryProvider.overrideWithValue(server),
              downloadRowsRepositoryProvider.overrideWithValue(server),
              serverDownloadsPollSchedulerProvider.overrideWithValue(
                scheduler.call,
              ),
              platformOverrideProvider.overrideWithValue(shell),
              toastSchedulerProvider.overrideWithValue((_, _) {}),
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

      /// La pantalla relee tras la respuesta: el tick de sondeo.
      Future<void> reread(WidgetTester tester) async {
        scheduler.fireLast();
        await tester.pump();
        await tester.pump();
      }

      /// Numeros de cancion en el orden vertical en que se dibujan.
      List<int> shownOrder(WidgetTester tester) {
        final List<MapEntry<int, double>> shown = <MapEntry<int, double>>[
          for (int n = 1; n <= 5; n++)
            if (find.text('Song $n').evaluate().isNotEmpty)
              MapEntry<int, double>(
                n,
                tester.getTopLeft(find.text('Song $n')).dy,
              ),
        ];
        shown.sort((a, b) => a.value.compareTo(b.value));
        return <int>[for (final MapEntry<int, double> e in shown) e.key];
      }

      void expectPositionLabels(WidgetTester tester) {
        for (int n = 1; n <= 5; n++) {
          expect(find.text('#$n'), findsOneWidget, reason: '#$n');
        }
      }

      testWidgets('rotar, pausar y reanudar encadenados', (tester) async {
        await pumpDownloads(tester);
        expect(shownOrder(tester), <int>[1, 2, 3, 4, 5]);
        expectPositionLabels(tester);
        expect(find.text(AppStrings.pauseAll), findsOneWidget);

        // 1. Rotar la 3.a (U3b, D-240): el orden cambia al instante, antes de
        // la respuesta, igual que lo hara el servidor.
        server.rotateGate = Completer<void>();
        await tester.tap(find.text('Song 3'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        expect(shownOrder(tester), <int>[3, 4, 5, 1, 2]);
        expectPositionLabels(tester);

        server.rotateGate!.complete();
        await tester.pump();
        await tester.pump();
        expect(shownOrder(tester), <int>[3, 4, 5, 1, 2]);
        await reread(tester);
        expect(shownOrder(tester), <int>[3, 4, 5, 1, 2]);
        expectPositionLabels(tester);
        expect(
          tester.getTopLeft(find.text('#1')).dy,
          closeTo(tester.getTopLeft(find.text('Song 3')).dy, 25),
          reason: '#1 esta en la fila de Song 3',
        );

        // 2. Pause all: «Paused by you» sin #n y el boton pasa a Resume all.
        await tester.tap(find.text(AppStrings.pauseAll));
        await tester.pump();
        await tester.pump();
        expect(find.text(AppStrings.resumeAll), findsOneWidget);
        await reread(tester);
        expect(find.text('Paused by you'), findsNWidgets(5));
        expect(find.textContaining('#'), findsNothing);
        expect(find.text(AppStrings.resumeAll), findsOneWidget);
        expect(find.text(AppStrings.pauseAll), findsNothing);
        expect(shownOrder(tester), <int>[3, 4, 5, 1, 2]);

        // 3. Resume all: vuelven los #n y el boton.
        await tester.tap(find.text(AppStrings.resumeAll));
        await tester.pump();
        await tester.pump();
        await reread(tester);
        expect(find.text('Paused by you'), findsNothing);
        expectPositionLabels(tester);
        expect(find.text(AppStrings.pauseAll), findsOneWidget);
        expect(find.text(AppStrings.resumeAll), findsNothing);
        expect(shownOrder(tester), <int>[3, 4, 5, 1, 2]);
      });
    });
  }
}
