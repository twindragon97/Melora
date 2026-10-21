// M19 R9-L2: una fila de búsqueda observa sólo las entradas de su clave en el
// almacén; el progreso de otra fila no la reconstruye.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/downloads/download_row_overlay.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/server_catalog_controller.dart';

import '../support/playlist_rows.dart';
import '../support/realtime_fakes.dart' show storeHasAuthority;

DownloadListRow _row(String trackId, double percent) => DownloadListRow(
  jobId: 'job-$trackId',
  trackId: trackId,
  variantKey: 'vk-$trackId',
  state: 'downloading',
  rowState: DownloadRowState.downloading,
  phase: null,
  bytesDone: null,
  bytesTotal: null,
  percent: percent,
  speedBps: null,
  etaS: null,
  failureReason: null,
  failureClass: null,
  resolutionId: null,
  externalVideoId: null,
  displaySnapshot: null,
);

class _CountingRow extends ConsumerWidget {
  const _CountingRow({required this.item, required this.onBuild});

  final TrackListItem item;
  final VoidCallback onBuild;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    onBuild();
    return Text(watchRowDownloadOverlay(ref, item).availability.name);
  }
}

void _put(ProviderContainer container, int version, DownloadListRow row) =>
    container
        .read(downloadSyncStoreProvider.notifier)
        .applyChanged(
          version: version,
          upserts: <DownloadListRow>[row],
          removed: const <RemovedDownloadRow>[],
          bulks: const <Map<String, Object?>>[],
          summary: null,
        );

void main() {
  testWidgets('el progreso de otra fila no reconstruye la fila', (
    WidgetTester tester,
  ) async {
    final TrackListItem item = trackListItemFromResponse(
      buildPlaylistEntry('item-t1', 't1').row,
    );
    int builds = 0;
    await tester.pumpWidget(
      ProviderScope(
        overrides: storeHasAuthority,
        child: MaterialApp(
          home: _CountingRow(item: item, onBuild: () => builds++),
        ),
      ),
    );
    final ProviderContainer container = ProviderScope.containerOf(
      tester.element(find.byType(_CountingRow)),
    );

    _put(container, 1, _row('otra', 10));
    await tester.pump();
    _put(container, 2, _row('otra', 50));
    await tester.pump();
    expect(builds, 1);

    _put(container, 3, _row('t1', 40));
    await tester.pump();
    expect(builds, 2);
    expect(find.text('downloading'), findsOneWidget);
  });
}
