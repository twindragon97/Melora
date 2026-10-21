// M19 R10-M4: el almacén sólo manda sobre lo que trae la página con el canal
// abierto y una foto recibida; si no, manda la página.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/downloads/download_row_overlay.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';

import '../support/playlist_rows.dart';
import '../support/realtime_fakes.dart';

class _Probe extends ConsumerWidget {
  const _Probe({required this.item});

  final TrackListItem item;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final TrackListItem list = watchDownloadOverlay(ref, <TrackListItem>[
      item,
    ]).single;
    final TrackListItem row = watchRowDownloadOverlay(ref, item);
    return Text('${list.availability.name}/${row.availability.name}');
  }
}

void main() {
  late TrackListItem item;
  late String pageText;

  setUp(() {
    item = trackListItemFromResponse(buildPlaylistEntry('item-t1', 't1').row);
    pageText = '${item.availability.name}/${item.availability.name}';
  });

  DownloadListRow downloadingRow() => DownloadListRow(
    jobId: 'job-t1',
    trackId: item.track.id,
    variantKey: item.track.variantKey,
    state: 'downloading',
    rowState: DownloadRowState.downloading,
    phase: null,
    bytesDone: null,
    bytesTotal: null,
    percent: 40,
    speedBps: null,
    etaS: null,
    failureReason: null,
    failureClass: null,
    resolutionId: null,
    externalVideoId: null,
    displaySnapshot: null,
  );

  Future<ProviderContainer> pump(
    WidgetTester tester, {
    required bool isChannelOpen,
    required bool hasSnapshot,
  }) async {
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          realtimeChannelControllerProvider.overrideWith(
            isChannelOpen
                ? OpenRealtimeChannel.new
                : StoppedRealtimeChannel.new,
          ),
          if (hasSnapshot)
            downloadSyncStoreProvider.overrideWith(SnapshotReceivedStore.new),
        ],
        child: MaterialApp(home: _Probe(item: item)),
      ),
    );
    final ProviderContainer container = ProviderScope.containerOf(
      tester.element(find.byType(_Probe)),
    );
    container
        .read(downloadSyncStoreProvider.notifier)
        .applyChanged(
          version: 1,
          upserts: <DownloadListRow>[downloadingRow()],
          removed: const <RemovedDownloadRow>[],
          bulks: const <Map<String, Object?>>[],
          summary: null,
        );
    await tester.pump();
    return container;
  }

  testWidgets('canal cerrado: manda la página', (WidgetTester tester) async {
    await pump(tester, isChannelOpen: false, hasSnapshot: true);
    expect(find.text(pageText), findsOneWidget);
  });

  testWidgets('canal abierto sin foto: manda la página', (
    WidgetTester tester,
  ) async {
    await pump(tester, isChannelOpen: true, hasSnapshot: false);
    expect(find.text(pageText), findsOneWidget);
  });

  testWidgets('canal abierto con foto: manda el almacén', (
    WidgetTester tester,
  ) async {
    await pump(tester, isChannelOpen: true, hasSnapshot: true);
    expect(find.text('downloading/downloading'), findsOneWidget);
  });

  testWidgets('el canal que se cierra devuelve el mando a la página', (
    WidgetTester tester,
  ) async {
    final ProviderContainer container = await pump(
      tester,
      isChannelOpen: true,
      hasSnapshot: true,
    );
    expect(find.text('downloading/downloading'), findsOneWidget);

    (container.read(realtimeChannelControllerProvider.notifier)
            as StoppedRealtimeChannel)
        .set(const RealtimeStopped());
    await tester.pump();

    expect(find.text(pageText), findsOneWidget);
  });
}
