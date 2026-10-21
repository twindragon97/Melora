// M19 C8a-2: el almacén es la fuente de las listas con canal o sin él. Manda
// en cuanto tiene una foto de filas (la del canal o la de `view=rows`) y no
// espera la foto del canal tras un `hello`; la superposición mantiene vivo el
// lector de `view=rows`, que alimenta el almacén cuando no hay canal.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/downloads/download_row_overlay.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/sync_fallback_policy.dart';

import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;
import '../support/playlist_rows.dart';
import '../support/quiet_downloads_sync.dart';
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

class _MutableRows implements DownloadRowsRepository {
  List<DownloadListRow> rows = const <DownloadListRow>[];
  int reads = 0;

  /// La lectura no termina: el almacén no recibe ninguna foto REST.
  bool never = false;

  @override
  Future<DownloadListResult> listDownloadRows({required String baseUrl}) async {
    reads++;
    if (never) {
      return Completer<DownloadListResult>().future;
    }
    return DownloadListSuccess(
      DownloadListResponse(items: const <DownloadInfoResponse>[], rows: rows),
    );
  }

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) => throw UnimplementedError();
}

class _BadgeShown extends DownloadsBadgeShown {
  @override
  bool build() => true;
}

/// Canal parado cuyos eventos gobierna la prueba (el `hello`).
class _EventfulChannel extends StoppedRealtimeChannel {
  final StreamController<RealtimeEvent> controller =
      StreamController<RealtimeEvent>.broadcast();

  @override
  Stream<RealtimeEvent> get events => controller.stream;
}

void main() {
  late TrackListItem item;
  late String pageText;
  late _MutableRows repository;
  late ManualPollScheduler scheduler;

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    item = trackListItemFromResponse(buildPlaylistEntry('item-t1', 't1').row);
    pageText = '${item.availability.name}/${item.availability.name}';
    repository = _MutableRows();
    scheduler = ManualPollScheduler();
  });

  DownloadListRow rowIn(DownloadRowState rowState) => DownloadListRow(
    jobId: 'job-t1',
    trackId: item.track.id,
    variantKey: item.track.variantKey,
    state: rowState.name,
    rowState: rowState,
    phase: null,
    bytesDone: null,
    bytesTotal: null,
    percent: rowState == DownloadRowState.downloading ? 40 : null,
    speedBps: null,
    etaS: null,
    failureReason: null,
    failureClass: null,
    resolutionId: null,
    externalVideoId: null,
    displaySnapshot: null,
  );

  Future<ProviderContainer> pump(WidgetTester tester) async {
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          ...quietDownloadsSync,
          realtimeChannelControllerProvider.overrideWith(_EventfulChannel.new),
          downloadsBadgeShownProvider.overrideWith(_BadgeShown.new),
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          downloadRowsRepositoryProvider.overrideWithValue(repository),
          serverDownloadsPollSchedulerProvider.overrideWithValue(
            scheduler.call,
          ),
        ],
        child: MaterialApp(home: _Probe(item: item)),
      ),
    );
    await tester.pump();
    await tester.pump();
    return ProviderScope.containerOf(tester.element(find.byType(_Probe)));
  }

  testWidgets('sin canal y sin foto: manda la página', (
    WidgetTester tester,
  ) async {
    await pump(tester);
    expect(repository.reads, 1);
    expect(find.text(pageText), findsOneWidget);
  });

  testWidgets('sin canal y con la foto REST: manda el almacén', (
    WidgetTester tester,
  ) async {
    repository.rows = <DownloadListRow>[rowIn(DownloadRowState.downloading)];
    await pump(tester);
    expect(find.text('downloading/downloading'), findsOneWidget);
  });

  testWidgets(
    'sin canal el respaldo lee view=rows (2 s en vuelo, 4 s si no) y la fila cambia',
    (WidgetTester tester) async {
      repository.rows = <DownloadListRow>[rowIn(DownloadRowState.downloading)];
      await pump(tester);
      expect(scheduler.scheduled.last.delay, const Duration(seconds: 2));

      repository.rows = <DownloadListRow>[rowIn(DownloadRowState.failed)];
      scheduler.fireLast();
      await tester.pump();
      await tester.pump();

      expect(repository.reads, 2);
      expect(find.text('failed/failed'), findsOneWidget);
      expect(scheduler.scheduled.last.delay, const Duration(seconds: 4));
    },
  );

  testWidgets('sin foto de filas en el almacén manda la página (M19 C9a)', (
    WidgetTester tester,
  ) async {
    repository.never = true;
    final ProviderContainer container = await pump(tester);
    expect(container.read(downloadSyncStoreProvider).hasRowsSnapshot, isFalse);

    container
        .read(downloadSyncStoreProvider.notifier)
        .applyChanged(
          version: 1,
          upserts: <DownloadListRow>[rowIn(DownloadRowState.downloading)],
          removed: const <RemovedDownloadRow>[],
          bulks: const <Map<String, Object?>>[],
          summary: null,
        );
    await tester.pump();

    expect(find.text(pageText), findsOneWidget);
  });

  testWidgets(
    'tras un hello cuya foto nunca llega (413) el almacén sigue mandando con la foto REST (M19 C9a, A2)',
    (WidgetTester tester) async {
      repository.rows = <DownloadListRow>[rowIn(DownloadRowState.downloading)];
      final ProviderContainer container = await pump(tester);
      expect(find.text('downloading/downloading'), findsOneWidget);

      final _EventfulChannel channel =
          container.read(realtimeChannelControllerProvider.notifier)
              as _EventfulChannel;
      channel.controller.add(
        const RealtimeHello(
          sessionId: 's',
          heartbeatSeconds: 15,
          streamTtlSeconds: 840,
        ),
      );
      channel.set(const RealtimeUnavailable(413));
      await tester.pump();
      await tester.pump();
      expect(find.text('downloading/downloading'), findsOneWidget);

      container
          .read(downloadSyncStoreProvider.notifier)
          .applySnapshot(
            version: null,
            rows: <DownloadListRow>[rowIn(DownloadRowState.queued)],
            summary: const DownloadRowsSummary(queued: 1),
            isFromChannel: false,
          );
      await tester.pump();
      expect(find.text('queued/queued'), findsOneWidget);
    },
  );
}
