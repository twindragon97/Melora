// M15 V3: el plazo de la capa de Pause all no hace nada si cambio el usuario,
// aunque nadie estuviera vigilando la capa (Riverpod reconstruye en perezoso).

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/optimism_scheduler.dart';
import 'package:melora_client/state/pause_all_optimism.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_signed_in_session.dart';
import '../support/realtime_fakes.dart' show StoppedRealtimeChannel;

class _CountingRows implements DownloadRowsRepository {
  int reads = 0;

  @override
  Future<DownloadListResult> listDownloadRows({required String baseUrl}) async {
    reads++;
    return const DownloadListFailure(DownloadsErrorCode.forbidden);
  }

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());
}

/// Cada lectura queda retenida hasta que la prueba la completa.
class _HeldRows implements DownloadRowsRepository {
  final List<Completer<DownloadListResult>> pending =
      <Completer<DownloadListResult>>[];

  @override
  Future<DownloadListResult> listDownloadRows({required String baseUrl}) {
    final Completer<DownloadListResult> read = Completer<DownloadListResult>();
    pending.add(read);
    return read.future;
  }

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());

  void completeAll() {
    for (final Completer<DownloadListResult> read in pending) {
      if (!read.isCompleted) {
        read.complete(const DownloadListFailure(DownloadsErrorCode.forbidden));
      }
    }
  }
}

/// Capa de A con su primer plazo programado y nadie escuchándola.
ProviderContainer _containerWithSettledLayer(
  DownloadRowsRepository rows,
  List<void Function()> deadlines,
) {
  FakeSignedInSession.userId = 'user-a';
  final ProviderContainer container = ProviderContainer(
    overrides: [
      sessionControllerProvider.overrideWith(FakeSignedInSession.new),
      downloadRowsRepositoryProvider.overrideWithValue(rows),
      optimismSchedulerProvider.overrideWithValue(
        (_, void Function() action) => deadlines.add(action),
      ),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      realtimeChannelControllerProvider.overrideWith(
        StoppedRealtimeChannel.new,
      ),
    ],
  );
  container
      .read(downloadSyncStoreProvider.notifier)
      .applySnapshot(
        version: 10,
        rows: <DownloadListRow>[
          DownloadListRow.fromJson(<String, dynamic>{
            'job_id': 'job-1',
            'track_id': 'track-1',
            'variant_key': 'v',
            'state': 'queued',
            'row_state': 'queued',
            'queue_wait': 'paused_by_you',
            'queue_position': 1,
            'display_snapshot': <String, dynamic>{
              'title': 'Una pista',
              'artists': <String>['Alguien'],
            },
          }),
        ],
        summary: const DownloadRowsSummary(),
        pausedByYou: true,
      );
  final PauseAllOptimismController layer = container.read(
    pauseAllOptimismProvider.notifier,
  );
  layer.begin(pausedByYou: false);
  layer.settle();
  return container;
}

void _signInAsUserB(ProviderContainer container) {
  (container.read(sessionControllerProvider.notifier) as FakeSignedInSession)
      .signInAs('user-b');
}

void main() {
  // El controlador de descargas registra un observador del ciclo de vida.
  TestWidgetsFlutterBinding.ensureInitialized();

  test(
    'un cambio de usuario durante la relectura no da otro plazo a B',
    () async {
      final _HeldRows rows = _HeldRows();
      final List<void Function()> deadlines = <void Function()>[];
      final ProviderContainer container = _containerWithSettledLayer(
        rows,
        deadlines,
      );
      addTearDown(container.dispose);
      expect(deadlines, hasLength(1));

      deadlines.single();
      await Future<void>.delayed(Duration.zero);
      expect(rows.pending, isNotEmpty, reason: 'la relectura está en vuelo');

      _signInAsUserB(container);
      rows.completeAll();
      await Future<void>.delayed(Duration.zero);
      await Future<void>.delayed(Duration.zero);

      expect(deadlines, hasLength(1), reason: 'B no hereda un plazo de A');
      expect(container.read(toastControllerProvider).message, isNull);
    },
  );

  test('un cambio de usuario durante el reintento no avisa a B', () async {
    final _HeldRows rows = _HeldRows();
    final List<void Function()> deadlines = <void Function()>[];
    final ProviderContainer container = _containerWithSettledLayer(
      rows,
      deadlines,
    );
    addTearDown(container.dispose);

    // Primer plazo: la lectura se descarta (el proveedor se invalida con ella
    // en vuelo), no llega, y se programa el reintento.
    deadlines.single();
    await Future<void>.delayed(Duration.zero);
    container.invalidate(serverDownloadsProvider);
    rows.completeAll();
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);
    expect(deadlines, hasLength(2), reason: 'hay reintento');
    expect(container.read(toastControllerProvider).message, isNull);

    rows.pending.clear();
    deadlines.last();
    await Future<void>.delayed(Duration.zero);
    expect(rows.pending, isNotEmpty, reason: 'el reintento relee');

    _signInAsUserB(container);
    rows.completeAll();
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);

    expect(container.read(toastControllerProvider).message, isNull);
  });

  test('tras un cambio de usuario, un plazo viejo no relee ni avisa', () async {
    FakeSignedInSession.userId = 'user-a';
    final _CountingRows rows = _CountingRows();
    final List<void Function()> deadlines = <void Function()>[];
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        downloadRowsRepositoryProvider.overrideWithValue(rows),
        optimismSchedulerProvider.overrideWithValue(
          (_, void Function() action) => deadlines.add(action),
        ),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        realtimeChannelControllerProvider.overrideWith(
          StoppedRealtimeChannel.new,
        ),
      ],
    );
    addTearDown(container.dispose);

    container
        .read(downloadSyncStoreProvider.notifier)
        .applySnapshot(
          version: 10,
          rows: <DownloadListRow>[
            DownloadListRow.fromJson(<String, dynamic>{
              'job_id': 'job-1',
              'track_id': 'track-1',
              'variant_key': 'v',
              'state': 'queued',
              'row_state': 'queued',
              'queue_wait': 'paused_by_you',
              'queue_position': 1,
              'display_snapshot': <String, dynamic>{
                'title': 'Una pista',
                'artists': <String>['Alguien'],
              },
            }),
          ],
          summary: const DownloadRowsSummary(),
          pausedByYou: true,
        );
    final PauseAllOptimismController layer = container.read(
      pauseAllOptimismProvider.notifier,
    );
    layer.begin(pausedByYou: false);
    layer.settle();
    expect(deadlines, hasLength(1));

    (container.read(sessionControllerProvider.notifier) as FakeSignedInSession)
        .signInAs('user-b');
    deadlines.single();
    await Future<void>.delayed(Duration.zero);

    expect(rows.reads, 0);
    expect(container.read(toastControllerProvider).message, isNull);
    expect(container.read(pauseAllOptimismProvider), isNull);
    expect(deadlines, hasLength(1), reason: 'no se vuelve a programar');
  });
}
