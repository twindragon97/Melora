// M19 C5b: la cabecera de una lista se relee 1 s después del último cambio del
// almacén que toque su `source` o sus filas; nunca por el progreso.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/bulk_downloads_repository.dart'
    show ActiveBulk, BulkSource, BulkSourceKind, BulkState;
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/features/downloads/list_header_refresh.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/album_detail_fixture.dart';
import '../support/fake_album_repository.dart';
import '../support/fake_record_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/search_screen_fixtures.dart';

const BulkSource _source = BulkSource(
  kind: BulkSourceKind.playlist,
  id: 'pl-1',
);

Map<String, Object?> _bulk(
  String id,
  String kind,
  String sourceId,
  String state,
) => <String, Object?>{
  'id': id,
  'source': <String, Object?>{'kind': kind, 'id': sourceId},
  'state': state,
};

DownloadListRow _row(
  String trackId,
  DownloadRowState rowState, {
  int? attempt,
  int? progressSeq,
  double? percent,
}) => DownloadListRow(
  jobId: 'job-$trackId',
  trackId: trackId,
  variantKey: _item.track.variantKey,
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
  externalVideoId: null,
  displaySnapshot: null,
  attempt: attempt,
  progressSeq: progressSeq,
);

final TrackListItem _item = trackListItemFromResponse(
  TrackListItemResponse.fromJson(localTrackRowFixture()),
);

/// Cuántas veces la cabecera pidió las filas de la lista.
int itemsCalls = 0;

class _Host extends ConsumerStatefulWidget {
  const _Host({required this.onRefresh, this.onResync});

  final void Function() onRefresh;
  final void Function()? onResync;

  @override
  ConsumerState<_Host> createState() => _HostState();
}

class _HostState extends ConsumerState<_Host> {
  late final ListHeaderRefresh _refresh;

  @override
  void initState() {
    super.initState();
    _refresh = ListHeaderRefresh(
      ref: ref,
      source: _source,
      items: () {
        itemsCalls++;
        return <TrackListItem>[_item];
      },
      onRefresh: widget.onRefresh,
      onResync: widget.onResync,
    );
  }

  @override
  void dispose() {
    _refresh.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => const SizedBox.shrink();
}

Future<ProviderContainer> _pumpHost(
  WidgetTester tester,
  void Function() onRefresh, {
  void Function()? onResync,
}) async {
  await tester.pumpWidget(
    ProviderScope(
      child: MaterialApp(
        home: _Host(onRefresh: onRefresh, onResync: onResync),
      ),
    ),
  );
  return ProviderScope.containerOf(tester.element(find.byType(_Host)));
}

void _applyBulks(
  ProviderContainer container,
  int version,
  List<Map<String, Object?>> bulks,
) => container
    .read(downloadSyncStoreProvider.notifier)
    .applyChanged(
      version: version,
      upserts: const <DownloadListRow>[],
      removed: const <RemovedDownloadRow>[],
      bulks: bulks,
      summary: null,
    );

void _applyRows(
  ProviderContainer container,
  int version,
  List<DownloadListRow> upserts,
) => container
    .read(downloadSyncStoreProvider.notifier)
    .applyChanged(
      version: version,
      upserts: upserts,
      removed: const <RemovedDownloadRow>[],
      bulks: const <Map<String, Object?>>[],
      summary: null,
    );

/// Álbum `album-A` cuyo `active_bulk` es el que [served] diga al pedirlo.
class _ServedAlbums extends FakeAlbumRepository {
  _ServedAlbums(this.served)
    : super(const <String, ExternalPageResult<AlbumPage>>{});

  final ActiveBulk? Function() served;

  @override
  Future<ExternalPageResult<AlbumPage>> page({
    required String baseUrl,
    required String ref,
  }) async {
    calls.add(ref);
    final ActiveBulk? bulk = served();
    return ExternalPageSuccess<AlbumPage>(
      buildAlbumDetailPage(
        id: 'album-A',
        supportsBulkDownload: true,
        activeBulk: bulk == null
            ? null
            : <String, dynamic>{'id': bulk.id, 'state': bulk.state.wire},
      ),
    );
  }
}

void main() {
  testWidgets('cambios cada 500 ms durante 7 s: la relectura llega a los 5 s '
      'sin esperar al silencio', (WidgetTester tester) async {
    int refreshes = 0;
    final ProviderContainer container = await _pumpHost(
      tester,
      () => refreshes++,
    );

    for (int i = 1; i <= 14; i++) {
      _applyBulks(container, i, [_bulk('b1', 'playlist', 'pl-1', 's$i')]);
      await tester.pump(const Duration(milliseconds: 500));
      if (i == 9) {
        expect(refreshes, 0, reason: 'a 4,5 s aún no vence la espera máxima');
      }
      if (i == 10) {
        expect(refreshes, 1, reason: 'a los 5 s dispara aunque sigan llegando');
      }
    }
    expect(refreshes, 1, reason: 'la ventana nueva empieza en el cambio 11');

    await tester.pump(const Duration(seconds: 1));
    expect(refreshes, 2, reason: 'el cierre de la ráfaga relee por silencio');
  });

  testWidgets('la espera máxima respeta la foto pendiente: usa onResync', (
    WidgetTester tester,
  ) async {
    int refreshes = 0;
    int resyncs = 0;
    final ProviderContainer container = await _pumpHost(
      tester,
      () => refreshes++,
      onResync: () => resyncs++,
    );
    container
        .read(downloadSyncStoreProvider.notifier)
        .applySnapshot(
          version: 1,
          rows: const <DownloadListRow>[],
          summary: const DownloadRowsSummary(),
          isFromChannel: true,
        );
    for (int i = 2; i <= 12; i++) {
      _applyBulks(container, i, [_bulk('b1', 'playlist', 'pl-1', 's$i')]);
      await tester.pump(const Duration(milliseconds: 500));
    }
    expect(resyncs, 1);
    expect(refreshes, 0);
    await tester.pump(const Duration(seconds: 2));
  });

  testWidgets('dos lotes del mismo source en 500 ms: una relectura, a 1 s '
      'del último', (WidgetTester tester) async {
    int refreshes = 0;
    final ProviderContainer container = await _pumpHost(
      tester,
      () => refreshes++,
    );

    _applyBulks(container, 1, [_bulk('b1', 'playlist', 'pl-1', 'in_progress')]);
    await tester.pump(const Duration(milliseconds: 500));
    _applyBulks(container, 2, [_bulk('b1', 'playlist', 'pl-1', 'completed')]);

    await tester.pump(const Duration(milliseconds: 999));
    expect(refreshes, 0, reason: 'la espera se reinicia con el segundo lote');
    await tester.pump(const Duration(milliseconds: 1));
    expect(refreshes, 1);

    await tester.pump(const Duration(seconds: 5));
    expect(refreshes, 1, reason: 'sale solo la última');
  });

  testWidgets('un lote de otro source no relee', (WidgetTester tester) async {
    int refreshes = 0;
    final ProviderContainer container = await _pumpHost(
      tester,
      () => refreshes++,
    );

    _applyBulks(container, 1, [_bulk('b9', 'playlist', 'otra', 'in_progress')]);
    _applyBulks(container, 2, [_bulk('b8', 'album', 'pl-1', 'in_progress')]);
    await tester.pump(const Duration(seconds: 3));

    expect(refreshes, 0);
  });

  testWidgets('un tick de progreso no relee; un cambio de estado sí', (
    WidgetTester tester,
  ) async {
    int refreshes = 0;
    final ProviderContainer container = await _pumpHost(
      tester,
      () => refreshes++,
    );
    _applyRows(container, 1, [
      _row(
        _item.track.id,
        DownloadRowState.downloading,
        attempt: 1,
        progressSeq: 1,
      ),
    ]);
    await tester.pump(const Duration(seconds: 2));
    expect(refreshes, 1, reason: 'la fila entra');

    container
        .read(downloadSyncStoreProvider.notifier)
        .applyProgress(
          jobId: 'job-${_item.track.id}',
          attempt: 1,
          progressSeq: 2,
          phase: null,
          bytesDone: 10,
          bytesTotal: 100,
          percent: 10,
        );
    await tester.pump(const Duration(seconds: 3));
    expect(refreshes, 1, reason: 'el progreso no cambia la cabecera');

    _applyRows(container, 2, [_row(_item.track.id, DownloadRowState.failed)]);
    await tester.pump(const Duration(seconds: 1));
    expect(refreshes, 2, reason: 'downloading -> failed cambia el resumen');
  });

  testWidgets(
    'un tick de progreso no evalúa las filas de la lista; un cambio de '
    'estado sí',
    (WidgetTester tester) async {
      itemsCalls = 0;
      final ProviderContainer container = await _pumpHost(tester, () {});
      _applyRows(container, 1, [
        _row(
          _item.track.id,
          DownloadRowState.downloading,
          attempt: 1,
          progressSeq: 1,
        ),
      ]);
      await tester.pump(const Duration(seconds: 2));
      final int afterEntry = itemsCalls;
      expect(afterEntry, 1, reason: 'la fila entra: se evalúa una vez');

      for (int seq = 2; seq < 6; seq++) {
        container
            .read(downloadSyncStoreProvider.notifier)
            .applyProgress(
              jobId: 'job-${_item.track.id}',
              attempt: 1,
              progressSeq: seq,
              phase: null,
              bytesDone: seq,
              bytesTotal: 100,
              percent: seq.toDouble(),
            );
      }
      await tester.pump(const Duration(seconds: 3));
      expect(itemsCalls, afterEntry, reason: 'el progreso no toca las filas');

      _applyRows(container, 2, [_row(_item.track.id, DownloadRowState.failed)]);
      await tester.pump(const Duration(seconds: 1));
      expect(itemsCalls, afterEntry + 1);
    },
  );

  void applyChannelSnapshot(ProviderContainer container, int version) =>
      container
          .read(downloadSyncStoreProvider.notifier)
          .applySnapshot(
            version: version,
            rows: const <DownloadListRow>[],
            summary: const DownloadRowsSummary(),
            isFromChannel: true,
          );

  testWidgets(
    'una foto del canal relee una vez, a 1 s, con onResync (M19 C7d, c)',
    (WidgetTester tester) async {
      int refreshes = 0;
      int resyncs = 0;
      final ProviderContainer container = await _pumpHost(
        tester,
        () => refreshes++,
        onResync: () => resyncs++,
      );

      applyChannelSnapshot(container, 1);
      await tester.pump(const Duration(milliseconds: 999));
      expect(resyncs, 0);
      await tester.pump(const Duration(milliseconds: 1));
      expect(resyncs, 1);
      expect(refreshes, 0, reason: 'la foto sola no es un cambio de cabecera');

      await tester.pump(const Duration(seconds: 5));
      expect(resyncs, 1);
    },
  );

  testWidgets(
    'sin onResync, la foto del canal usa onRefresh; la REST no relee',
    (WidgetTester tester) async {
      int refreshes = 0;
      final ProviderContainer container = await _pumpHost(
        tester,
        () => refreshes++,
      );

      container
          .read(downloadSyncStoreProvider.notifier)
          .applySnapshot(
            version: 1,
            rows: const <DownloadListRow>[],
            summary: const DownloadRowsSummary(),
          );
      await tester.pump(const Duration(seconds: 3));
      expect(refreshes, 0, reason: 'la foto REST no relee');

      applyChannelSnapshot(container, 2);
      await tester.pump(const Duration(seconds: 1));
      expect(refreshes, 1);
    },
  );

  testWidgets('una fila de otra pista no relee', (WidgetTester tester) async {
    int refreshes = 0;
    final ProviderContainer container = await _pumpHost(
      tester,
      () => refreshes++,
    );

    _applyRows(container, 1, [_row('zzz', DownloadRowState.failed)]);
    await tester.pump(const Duration(seconds: 3));

    expect(refreshes, 0);
  });

  testWidgets('salir de la pantalla cancela la relectura pendiente', (
    WidgetTester tester,
  ) async {
    int refreshes = 0;
    final ProviderContainer container = await _pumpHost(
      tester,
      () => refreshes++,
    );
    _applyBulks(container, 1, [_bulk('b1', 'playlist', 'pl-1', 'in_progress')]);
    await tester.pump(const Duration(milliseconds: 400));

    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(seconds: 3));

    expect(refreshes, 0);
    expect(tester.hasRunningAnimations, isFalse);
  });

  testWidgets('la cabecera del álbum muestra el active_bulk releído', (
    WidgetTester tester,
  ) async {
    FakeSignedInSession.userId = 'user-a';
    tester.view.physicalSize = const Size(412, 6000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    ActiveBulk? served;
    final _ServedAlbums albums = _ServedAlbums(() => served);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          ...quietDownloadsSync,
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
          albumRepositoryProvider.overrideWithValue(albums),
        ],
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: const AlbumScreen(albumRef: 'album-A'),
        ),
      ),
    );
    for (int i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
    final ProviderContainer container = ProviderScope.containerOf(
      tester.element(find.byType(AlbumScreen)),
    );
    expect(
      tester
          .widget<DetailScaffold>(find.byType(DetailScaffold))
          .list
          .activeBulk,
      isNull,
    );
    final int readsBefore = albums.calls.length;

    served = const ActiveBulk(id: 'b1', state: BulkState.inProgress);
    _applyBulks(container, 1, [_bulk('b1', 'album', 'album-A', 'in_progress')]);
    await tester.pump(const Duration(milliseconds: 999));
    expect(albums.calls, hasLength(readsBefore));
    await tester.pump(const Duration(milliseconds: 1));
    await tester.pump();
    await tester.pump();

    expect(albums.calls, hasLength(readsBefore + 1));
    expect(
      tester
          .widget<DetailScaffold>(find.byType(DetailScaffold))
          .list
          .activeBulk
          ?.id,
      'b1',
    );
  });
}
