// M15 U3b (D-240): tocar una fila en cola de Downloads la sube al instante,
// animada y resaltada, avisa «Downloads next» y, si el servidor rechaza, la
// devuelve a su sitio con un aviso. Movil y escritorio.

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
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/rotation_highlight.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;
import '../support/realtime_fakes.dart' show StoppedRealtimeChannel;

class _FakeQueue implements DownloadQueueRepository {
  Completer<void> gate = Completer<void>();
  RotateResult result = const RotateSuccess(
    RotateResponse(revision: 20, version: 20),
  );

  @override
  Future<RotateResult> rotateJob({
    required String baseUrl,
    required String jobId,
  }) async {
    await gate.future;
    return result;
  }

  @override
  Future<RotateResult> rotateBulkItem({
    required String baseUrl,
    required String bulkId,
    required String trackId,
  }) => throw StateError('U3b rota por job');

  @override
  Future<PauseResult> pauseDownloads({required String baseUrl}) =>
      throw StateError('no se usa');

  @override
  Future<PauseResult> resumeDownloads({required String baseUrl}) =>
      throw StateError('no se usa');
}

class _FakeRows implements DownloadRowsRepository {
  @override
  Future<DownloadListResult> listDownloadRows({
    required String baseUrl,
  }) async => const DownloadListSuccess(
    DownloadListResponse(items: <DownloadInfoResponse>[]),
  );

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());
}

/// Tres filas de un lote y una suelta, en el orden del servidor.
List<DownloadListRow> _rows() => <DownloadListRow>[
  _row('job-1', 'Uno', 1, bulkId: 'lote'),
  _row('job-2', 'Dos', 2, bulkId: 'lote'),
  _row('job-3', 'Tres', 3, bulkId: 'lote'),
  _row('job-9', 'Suelta', 4),
];

DownloadListRow _row(
  String jobId,
  String title,
  int position, {
  String? bulkId,
}) => DownloadListRow.fromJson(<String, dynamic>{
  'job_id': jobId,
  'track_id': 't-$jobId',
  'variant_key': 'v',
  'state': 'queued',
  'row_state': 'queued',
  'queue_wait': 'waiting_to_start',
  'queue_position': position,
  'reprioritizable': true,
  'bulk_id': ?bulkId,
  'display_snapshot': <String, dynamic>{
    'title': title,
    'artists': <String>['Alguien'],
  },
});

void main() {
  late _FakeQueue queue;

  setUp(() {
    queue = _FakeQueue();
    FakeSignedInSession.userId = 'user-a';
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Rotar en Downloads, ${shell.name}', () {
      Future<ProviderContainer> pumpDownloads(WidgetTester tester) async {
        queue.gate = Completer<void>();
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = shell == MeloraShell.desktop
            ? const Size(1500, 3000)
            : const Size(800, 3000);
        addTearDown(tester.view.reset);
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              sessionControllerProvider.overrideWith(FakeSignedInSession.new),
              downloadQueueRepositoryProvider.overrideWithValue(queue),
              downloadRowsRepositoryProvider.overrideWithValue(_FakeRows()),
              serverDownloadsPollSchedulerProvider.overrideWithValue(
                ManualPollScheduler().call,
              ),
              platformOverrideProvider.overrideWithValue(shell),
              toastSchedulerProvider.overrideWithValue((_, _) {}),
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
        final ProviderContainer container = ProviderScope.containerOf(
          tester.element(find.byType(Scaffold).first),
        );
        container
            .read(downloadSyncStoreProvider.notifier)
            .applySnapshot(
              version: 10,
              rows: _rows(),
              summary: const DownloadRowsSummary(),
              pausedByYou: false,
            );
        await tester.pump();
        await tester.pump();
        return container;
      }

      double top(WidgetTester tester, String title) =>
          tester.getTopLeft(find.text(title)).dy;

      testWidgets('la fila sube antes de que el servidor conteste, se '
          'renumera y queda resaltada', (tester) async {
        final ProviderContainer container = await pumpDownloads(tester);
        expect(top(tester, 'Uno'), lessThan(top(tester, 'Tres')));

        await tester.tap(find.text('Tres'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        await tester.pump(const Duration(milliseconds: 300));

        // El `Completer` sigue sin completar: es la capa, no el servidor.
        expect(queue.gate.isCompleted, isFalse);
        expect(top(tester, 'Tres'), lessThan(top(tester, 'Uno')));
        expect(top(tester, 'Uno'), lessThan(top(tester, 'Dos')));
        expect(top(tester, 'Dos'), lessThan(top(tester, 'Suelta')));
        // Cada hueco conserva su #n: lo lleva la fila que ahora lo ocupa.
        expect(
          tester.getTopLeft(find.text('#1')).dy,
          closeTo(top(tester, 'Tres'), 40),
        );
        expect(
          tester.getTopLeft(find.text('#3')).dy,
          closeTo(top(tester, 'Dos'), 40),
        );
        expect(
          container.read(rotationHighlightProvider),
          contains(_rows()[2].key),
        );

        queue.gate.complete();
        await tester.pump();
        await tester.pump();
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.downloadsNext,
        );
        expect(top(tester, 'Tres'), lessThan(top(tester, 'Uno')));
        await tester.pump(const Duration(seconds: 2));
      });

      testWidgets('una fila del medio pasa al frente y las que iban delante '
          'al final del lote', (tester) async {
        await pumpDownloads(tester);

        await tester.tap(find.text('Dos'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        await tester.pump(const Duration(milliseconds: 300));

        expect(top(tester, 'Dos'), lessThan(top(tester, 'Tres')));
        expect(top(tester, 'Tres'), lessThan(top(tester, 'Uno')));
        expect(top(tester, 'Uno'), lessThan(top(tester, 'Suelta')));
        queue.gate.complete();
        await tester.pump();
        await tester.pump(const Duration(seconds: 2));
      });

      testWidgets('si el servidor rechaza, la fila vuelve y se avisa', (
        tester,
      ) async {
        final ProviderContainer container = await pumpDownloads(tester);
        queue.result = const RotateFailure(DownloadQueueErrorCode.network);

        await tester.tap(find.text('Tres'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        await tester.pump(const Duration(milliseconds: 300));
        expect(top(tester, 'Tres'), lessThan(top(tester, 'Uno')));

        queue.gate.complete();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        await tester.pump(const Duration(milliseconds: 300));

        expect(top(tester, 'Uno'), lessThan(top(tester, 'Dos')));
        expect(top(tester, 'Dos'), lessThan(top(tester, 'Tres')));
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.downloadRequestFailed,
        );
        expect(container.read(rotationHighlightProvider), isEmpty);
        await tester.pump(const Duration(seconds: 2));
      });

      testWidgets('una lectura vieja no pisa el orden mientras vuela', (
        tester,
      ) async {
        final ProviderContainer container = await pumpDownloads(tester);

        await tester.tap(find.text('Tres'));
        await tester.pump();
        container
            .read(downloadSyncStoreProvider.notifier)
            .applySnapshot(
              version: 11,
              rows: _rows(),
              summary: const DownloadRowsSummary(),
              pausedByYou: false,
            );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        await tester.pump(const Duration(milliseconds: 300));

        expect(top(tester, 'Tres'), lessThan(top(tester, 'Uno')));
        queue.gate.complete();
        await tester.pump();
        await tester.pump(const Duration(seconds: 2));
      });
    });
  }
}
