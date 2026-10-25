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
import 'package:melora_client/state/optimism_scheduler.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/rotation_highlight.dart';
import 'package:melora_client/state/rotation_optimism.dart';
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

  /// Puerta y resultado propios de un job (dos rotaciones a la vez); sin ellos
  /// valen [gate] y [result].
  final Map<String, Completer<void>> gates = <String, Completer<void>>{};
  final Map<String, RotateResult> results = <String, RotateResult>{};

  @override
  Future<RotateResult> rotateJob({
    required String baseUrl,
    required String jobId,
  }) async {
    await (gates[jobId] ?? gate).future;
    return results[jobId] ?? result;
  }

  @override
  Future<RotateResult> rotateBulkItem({
    required String baseUrl,
    required String bulkId,
    String? trackId,
    String? externalVideoId,
  }) async {
    bulkCalls.add('$bulkId:${trackId ?? 'ext:$externalVideoId'}');
    await gate.future;
    return result;
  }

  /// Rotaciones por lote (filas diferidas), como `lote:pista` o `lote:ext:video`.
  final List<String> bulkCalls = <String>[];

  @override
  Future<PauseResult> pauseDownloads({required String baseUrl}) =>
      throw StateError('no se usa');

  @override
  Future<PauseResult> resumeDownloads({required String baseUrl}) =>
      throw StateError('no se usa');
}

class _FakeRows implements DownloadRowsRepository {
  int reads = 0;
  bool failing = false;

  /// Version de la lectura: la respuesta de rotar sube el suelo a 20, asi que una
  /// lectura mas vieja (o sin version) la descarta el almacen.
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
      ),
    );
  }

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
  late _FakeRows rows;

  setUp(() {
    queue = _FakeQueue();
    rows = _FakeRows();
    FakeSignedInSession.userId = 'user-a';
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Rotar en Downloads, ${shell.name}', () {
      Future<ProviderContainer> pumpDownloads(
        WidgetTester tester, {
        bool realDeadline = false,
      }) async {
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
              downloadRowsRepositoryProvider.overrideWithValue(rows),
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

      Future<void> frames(WidgetTester tester) async {
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        await tester.pump(const Duration(milliseconds: 300));
      }

      void seed(ProviderContainer container, List<DownloadListRow> list) {
        container
            .read(downloadSyncStoreProvider.notifier)
            .applySnapshot(
              version: 21,
              rows: list,
              summary: const DownloadRowsSummary(),
              pausedByYou: false,
            );
      }

      testWidgets('un delta viejo tras la respuesta no devuelve la fila a su '
          'sitio', (tester) async {
        final ProviderContainer container = await pumpDownloads(tester);
        await tester.tap(find.text('Tres'));
        await frames(tester);
        queue.gate.complete();
        await frames(tester);
        expect(container.read(rotationOptimismProvider).single.isSettled, true);

        container
            .read(downloadSyncStoreProvider.notifier)
            .applyChanged(
              version: 21,
              upserts: <DownloadListRow>[_row('job-8', 'Otra', 5)],
              removed: const <RemovedDownloadRow>[],
              bulks: const <Map<String, Object?>>[],
              summary: null,
            );
        await frames(tester);

        expect(container.read(rotationOptimismProvider), hasLength(1));
        expect(top(tester, 'Tres'), lessThan(top(tester, 'Uno')));
        expect(top(tester, 'Uno'), lessThan(top(tester, 'Dos')));
        await tester.pump(const Duration(seconds: 2));
      });

      testWidgets('el upsert de una fila del lote suelta la capa', (
        tester,
      ) async {
        final ProviderContainer container = await pumpDownloads(tester);
        await tester.tap(find.text('Tres'));
        await frames(tester);
        queue.gate.complete();
        await frames(tester);

        container
            .read(downloadSyncStoreProvider.notifier)
            .applyChanged(
              version: 21,
              upserts: <DownloadListRow>[
                _row('job-2', 'Dos', 2, bulkId: 'lote'),
              ],
              removed: const <RemovedDownloadRow>[],
              bulks: const <Map<String, Object?>>[],
              summary: null,
            );
        await frames(tester);

        expect(container.read(rotationOptimismProvider), isEmpty);
        await tester.pump(const Duration(seconds: 2));
      });

      testWidgets('vencido el plazo relee y suelta la capa', (tester) async {
        final ProviderContainer container = await pumpDownloads(
          tester,
          realDeadline: true,
        );
        await tester.tap(find.text('Tres'));
        await frames(tester);
        queue.gate.complete();
        await frames(tester);
        rows.version = 100;
        final int readsBefore = rows.reads;

        await tester.pump(rotationOptimismTimeout - const Duration(seconds: 1));
        expect(rows.reads, readsBefore);
        expect(container.read(rotationOptimismProvider), hasLength(1));

        await tester.pump(const Duration(seconds: 1));
        await tester.pump();

        expect(rows.reads, readsBefore + 1);
        expect(container.read(rotationOptimismProvider), isEmpty);
        await tester.pump(const Duration(seconds: 2));
      });

      testWidgets('una lectura que el almacen descarta no suelta la capa: da '
          'otro plazo y despues suelta avisando', (tester) async {
        final ProviderContainer container = await pumpDownloads(
          tester,
          realDeadline: true,
        );
        await tester.tap(find.text('Tres'));
        await frames(tester);
        queue.gate.complete();
        await frames(tester);
        rows.version = null;
        container.read(toastControllerProvider.notifier).dismiss();

        await tester.pump(rotationOptimismTimeout);
        await tester.pump();

        expect(container.read(rotationOptimismProvider), hasLength(1));
        expect(container.read(toastControllerProvider).message, isNull);

        await tester.pump(rotationOptimismTimeout);
        await tester.pump();

        expect(container.read(rotationOptimismProvider), isEmpty);
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.downloadRequestFailed,
        );
        await tester.pump(const Duration(seconds: 2));
      });

      testWidgets('vencido el plazo con la relectura fallida, suelta y avisa', (
        tester,
      ) async {
        final ProviderContainer container = await pumpDownloads(
          tester,
          realDeadline: true,
        );
        await tester.tap(find.text('Tres'));
        await frames(tester);
        queue.gate.complete();
        await frames(tester);
        rows.failing = true;
        container.read(toastControllerProvider.notifier).dismiss();

        await tester.pump(rotationOptimismTimeout);
        await tester.pump();

        expect(container.read(rotationOptimismProvider), isEmpty);
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.downloadRequestFailed,
        );
        await tester.pump(const Duration(seconds: 2));
      });

      for (final DownloadQueueErrorCode code in <DownloadQueueErrorCode>[
        DownloadQueueErrorCode.notQueued,
        DownloadQueueErrorCode.notInBulk,
      ]) {
        testWidgets('un 409 ${code.name} devuelve la fila y avisa', (
          tester,
        ) async {
          final ProviderContainer container = await pumpDownloads(tester);
          queue.result = RotateFailure(code);

          await tester.tap(find.text('Tres'));
          await frames(tester);
          expect(top(tester, 'Tres'), lessThan(top(tester, 'Uno')));
          queue.gate.complete();
          await frames(tester);

          expect(top(tester, 'Uno'), lessThan(top(tester, 'Dos')));
          expect(top(tester, 'Dos'), lessThan(top(tester, 'Tres')));
          expect(
            container.read(toastControllerProvider).message,
            AppStrings.downloadQueueChanged,
          );
          expect(container.read(rotationOptimismProvider), isEmpty);
          expect(container.read(rotationHighlightProvider), isEmpty);
          await tester.pump(const Duration(seconds: 2));
        });
      }

      testWidgets('dos rotaciones a la vez no se pisan: ni al empezar la '
          'segunda ni al acabar la primera', (tester) async {
        final ProviderContainer container = await pumpDownloads(tester);
        queue.gates['job-3'] = Completer<void>();
        queue.gates['job-2'] = Completer<void>();
        queue.results['job-2'] = const RotateSuccess(
          RotateResponse(revision: 20, version: 20),
        );

        await tester.tap(find.text('Tres'));
        await frames(tester);
        await tester.tap(find.text('Dos'));
        await frames(tester);
        expect(container.read(rotationOptimismProvider), hasLength(2));
        expect(top(tester, 'Dos'), lessThan(top(tester, 'Tres')));
        expect(top(tester, 'Tres'), lessThan(top(tester, 'Uno')));

        // La segunda termina antes: la primera sigue en pie.
        queue.gates['job-2']!.complete();
        await frames(tester);
        expect(container.read(rotationOptimismProvider), hasLength(2));
        expect(top(tester, 'Dos'), lessThan(top(tester, 'Tres')));

        // Y si la primera falla, solo se quita ella: queda la de Dos (Dos, Tres, Uno).
        queue.results['job-3'] = const RotateFailure(
          DownloadQueueErrorCode.network,
        );
        queue.gates['job-3']!.complete();
        await frames(tester);
        expect(container.read(rotationOptimismProvider), hasLength(1));
        expect(top(tester, 'Dos'), lessThan(top(tester, 'Tres')));
        expect(top(tester, 'Tres'), lessThan(top(tester, 'Uno')));
        await tester.pump(const Duration(seconds: 2));
      });

      testWidgets('con dos lotes entrelazados solo rota el de la fila tocada', (
        tester,
      ) async {
        final ProviderContainer container = await pumpDownloads(tester);
        seed(container, <DownloadListRow>[
          _row('job-a1', 'Ana', 1, bulkId: 'a'),
          _row('job-b1', 'Beto', 2, bulkId: 'b'),
          _row('job-a2', 'Carla', 3, bulkId: 'a'),
          _row('job-b2', 'Dani', 4, bulkId: 'b'),
        ]);
        await tester.pump();

        await tester.tap(find.text('Carla'));
        await frames(tester);

        expect(top(tester, 'Carla'), lessThan(top(tester, 'Beto')));
        expect(top(tester, 'Beto'), lessThan(top(tester, 'Ana')));
        expect(top(tester, 'Ana'), lessThan(top(tester, 'Dani')));
        queue.gate.complete();
        await frames(tester);
        await tester.pump(const Duration(seconds: 2));
      });

      testWidgets('una fila sin lote solo se resalta y avisa, sin reordenar', (
        tester,
      ) async {
        final ProviderContainer container = await pumpDownloads(tester);
        seed(container, <DownloadListRow>[
          _row('job-1', 'Uno', 1),
          _row('job-2', 'Dos', 2),
          _row('job-3', 'Tres', 3),
        ]);
        await tester.pump();

        await tester.tap(find.text('Tres'));
        await frames(tester);

        expect(top(tester, 'Uno'), lessThan(top(tester, 'Dos')));
        expect(top(tester, 'Dos'), lessThan(top(tester, 'Tres')));
        expect(container.read(rotationHighlightProvider), isNotEmpty);
        queue.gate.complete();
        await frames(tester);
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.downloadsNext,
        );
        await tester.pump(const Duration(seconds: 2));
      });

      DownloadListRow matchingRow({String? trackId, bool? reprioritizable}) =>
          DownloadListRow.fromJson(<String, dynamic>{
            'track_id': ?trackId,
            'external_video_id': 'vid-m',
            'state': 'resolving',
            'row_state': 'matching',
            'reprioritizable': ?reprioritizable,
            'bulk_id': 'lote',
            'display_snapshot': <String, dynamic>{
              'title': 'Emparejando',
              'artists': <String>['Alguien'],
            },
          });

      testWidgets('X5: una fila en «Matching…» rota por su lote con el video '
          'externo y sube al frente de la Q', (tester) async {
        final ProviderContainer container = await pumpDownloads(tester);
        seed(container, <DownloadListRow>[
          _row('job-1', 'Uno', 1, bulkId: 'lote'),
          _row('job-2', 'Dos', 2, bulkId: 'lote'),
          matchingRow(reprioritizable: true),
        ]);
        await tester.pump();
        expect(top(tester, 'Dos'), lessThan(top(tester, 'Emparejando')));

        await tester.tap(find.text('Emparejando'));
        await frames(tester);

        expect(queue.bulkCalls, <String>['lote:ext:vid-m']);
        // Como el servidor: la Matching no lleva #n y las encoladas se
        // renumeran 1..n saltandola.
        void expectOrderAndNumbers() {
          expect(top(tester, 'Emparejando'), lessThan(top(tester, 'Uno')));
          expect(top(tester, 'Uno'), lessThan(top(tester, 'Dos')));
          expect(find.text('#1'), findsOneWidget);
          expect(find.text('#2'), findsOneWidget);
          expect(find.text('#3'), findsNothing);
          expect(
            tester.getTopLeft(find.text('#1')).dy,
            closeTo(top(tester, 'Uno'), 40),
          );
          expect(
            tester.getTopLeft(find.text('#2')).dy,
            closeTo(top(tester, 'Dos'), 40),
          );
        }

        expectOrderAndNumbers();
        final double matchingTop = top(tester, 'Emparejando');
        final double unoTop = top(tester, 'Uno');
        final double dosTop = top(tester, 'Dos');
        expect(container.read(rotationHighlightProvider), isNotEmpty);
        queue.gate.complete();
        await frames(tester);
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.downloadsNext,
        );

        // Llega la foto del servidor con ese mismo orden: nada salta.
        container
            .read(downloadSyncStoreProvider.notifier)
            .applySnapshot(
              version: 22,
              rows: <DownloadListRow>[
                matchingRow(reprioritizable: true),
                _row('job-1', 'Uno', 1, bulkId: 'lote'),
                _row('job-2', 'Dos', 2, bulkId: 'lote'),
              ],
              summary: const DownloadRowsSummary(),
              pausedByYou: false,
            );
        await frames(tester);
        expectOrderAndNumbers();
        expect(top(tester, 'Emparejando'), matchingTop);
        expect(top(tester, 'Uno'), unoTop);
        expect(top(tester, 'Dos'), dosTop);
        await tester.pump(const Duration(seconds: 2));
      });

      testWidgets('X8: con dos lotes intercalados el #n se renumera sobre toda '
          'la lista, como el servidor', (tester) async {
        final ProviderContainer container = await pumpDownloads(tester);
        DownloadListRow matchingA() =>
            DownloadListRow.fromJson(<String, dynamic>{
              'external_video_id': 'vid-a',
              'state': 'resolving',
              'row_state': 'matching',
              'reprioritizable': true,
              'bulk_id': 'A',
              'display_snapshot': <String, dynamic>{
                'title': 'MatchA',
                'artists': <String>['Alguien'],
              },
            });
        seed(container, <DownloadListRow>[
          _row('a-1', 'A-cola', 1, bulkId: 'A'),
          _row('b-1', 'B-uno', 2, bulkId: 'B'),
          matchingA(),
          _row('b-2', 'B-dos', 3, bulkId: 'B'),
        ]);
        await tester.pump();

        double numberTop(String n) => tester.getTopLeft(find.text(n)).dy;
        // Antes: A-cola #1, B-uno #2, B-dos #3.
        expect(numberTop('#1'), closeTo(top(tester, 'A-cola'), 40));
        expect(numberTop('#2'), closeTo(top(tester, 'B-uno'), 40));
        expect(numberTop('#3'), closeTo(top(tester, 'B-dos'), 40));

        await tester.tap(find.text('MatchA'));
        await frames(tester);

        // Despues, como el servidor: MatchA sin #n, B-uno #1, A-cola #2,
        // B-dos #3.
        expect(top(tester, 'MatchA'), lessThan(top(tester, 'B-uno')));
        expect(top(tester, 'B-uno'), lessThan(top(tester, 'A-cola')));
        expect(top(tester, 'A-cola'), lessThan(top(tester, 'B-dos')));
        expect(find.text('#1'), findsOneWidget);
        expect(find.text('#2'), findsOneWidget);
        expect(find.text('#3'), findsOneWidget);
        expect(numberTop('#1'), closeTo(top(tester, 'B-uno'), 40));
        expect(numberTop('#2'), closeTo(top(tester, 'A-cola'), 40));
        expect(numberTop('#3'), closeTo(top(tester, 'B-dos'), 40));
        queue.gate.complete();
        await frames(tester);
        await tester.pump(const Duration(seconds: 2));
      });

      testWidgets('X5: una «Matching…» con pista de catalogo rota por '
          'track_id', (tester) async {
        final ProviderContainer container = await pumpDownloads(tester);
        seed(container, <DownloadListRow>[
          _row('job-1', 'Uno', 1, bulkId: 'lote'),
          matchingRow(trackId: 't-m', reprioritizable: true),
        ]);
        await tester.pump();

        await tester.tap(find.text('Emparejando'));
        await frames(tester);

        expect(queue.bulkCalls, <String>['lote:t-m']);
        queue.gate.complete();
        await frames(tester);
        await tester.pump(const Duration(seconds: 2));
      });

      testWidgets('X5: una «Matching…» no reprioritizable no rota', (
        tester,
      ) async {
        final ProviderContainer container = await pumpDownloads(tester);
        seed(container, <DownloadListRow>[
          _row('job-1', 'Uno', 1, bulkId: 'lote'),
          matchingRow(reprioritizable: false),
        ]);
        await tester.pump();

        await tester.tap(find.text('Emparejando'));
        await frames(tester);

        expect(queue.bulkCalls, isEmpty);
        expect(container.read(rotationHighlightProvider), isEmpty);
        await tester.pump(const Duration(seconds: 2));
      });

      testWidgets('el orden real llegado antes que la respuesta no se '
          'desordena', (tester) async {
        final ProviderContainer container = await pumpDownloads(tester);
        await tester.tap(find.text('Tres'));
        await frames(tester);

        // El servidor ya movio la fila: llega su orden antes que el HTTP.
        seed(container, <DownloadListRow>[
          _row('job-3', 'Tres', 1, bulkId: 'lote'),
          _row('job-1', 'Uno', 2, bulkId: 'lote'),
          _row('job-2', 'Dos', 3, bulkId: 'lote'),
          _row('job-9', 'Suelta', 4),
        ]);
        await frames(tester);
        queue.gate.complete();
        await frames(tester);

        expect(top(tester, 'Tres'), lessThan(top(tester, 'Uno')));
        expect(top(tester, 'Uno'), lessThan(top(tester, 'Dos')));
        expect(top(tester, 'Dos'), lessThan(top(tester, 'Suelta')));
        expect(
          tester.getTopLeft(find.text('#1')).dy,
          closeTo(top(tester, 'Tres'), 40),
        );
        await tester.pump(const Duration(seconds: 2));
      });
    });
  }
}
