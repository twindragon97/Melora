// M15 V3: el plazo de la capa de Pause all no hace nada si cambio el usuario,
// aunque nadie estuviera vigilando la capa (Riverpod reconstruye en perezoso).

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/optimism_scheduler.dart';
import 'package:melora_client/state/pause_all_optimism.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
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

void main() {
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

    (container.read(sessionControllerProvider.notifier)
            as FakeSignedInSession)
        .signInAs('user-b');
    deadlines.single();
    await Future<void>.delayed(Duration.zero);

    expect(rows.reads, 0);
    expect(container.read(toastControllerProvider).message, isNull);
    expect(container.read(pauseAllOptimismProvider), isNull);
    expect(deadlines, hasLength(1), reason: 'no se vuelve a programar');
  });
}
