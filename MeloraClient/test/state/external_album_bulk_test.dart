// `ExternalAlbumBulk` por usuario (R1d-L3 / R2b-L4): al cambiar de sesion el
// lote conocido del usuario anterior no sobrevive ni su lectura en vuelo lo pisa.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/bulk_downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/external_album_bulk.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_signed_in_session.dart';

/// Sin canal real: el almacén solo recibe lo que la prueba le aplica.
class _SilentChannelController extends RealtimeChannelController {
  @override
  Stream<RealtimeEvent> get events => const Stream<RealtimeEvent>.empty();

  @override
  RealtimeConnectionState build() => const RealtimeStopped();
}

class _CountingBulkRepository implements BulkDownloadsRepository {
  final List<String> gets = <String>[];

  @override
  Future<BulkDownloadsResult<BulkSummary>> get({
    required String baseUrl,
    required String bulkId,
  }) async {
    gets.add(bulkId);
    return BulkDownloadsSuccess<BulkSummary>(
      BulkSummary(
        id: bulkId,
        source: const BulkSource(kind: BulkSourceKind.externalAlbum, id: 'x'),
        state: BulkState.inProgress,
        createdAt: null,
        itemCount: 0,
        downloadSummary: null,
        revision: null,
      ),
    );
  }

  @override
  dynamic noSuchMethod(Invocation invocation) =>
      throw UnimplementedError('${invocation.memberName}');
}

void main() {
  test('cambiar de usuario olvida el lote y deja sin efecto la lectura '
      'en vuelo', () async {
    FakeSignedInSession.userId = 'user-a';
    final _CountingBulkRepository repository = _CountingBulkRepository();
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        bulkDownloadsRepositoryProvider.overrideWithValue(repository),
      ],
    );
    addTearDown(container.dispose);
    const String browseId = 'MPREb_x';
    final ProviderSubscription<ActiveBulk?> subscription = container
        .listen<ActiveBulk?>(externalAlbumBulkProvider(browseId), (_, _) {});

    const ActiveBulk bulkOfA = ActiveBulk(
      id: 'bulk-a',
      state: BulkState.inProgress,
    );
    container.read(externalAlbumBulkProvider(browseId).notifier).track(bulkOfA);
    container.read(externalAlbumBulkProvider(browseId).notifier).refresh();
    expect(repository.gets, <String>['bulk-a']);

    (container.read(sessionControllerProvider.notifier) as FakeSignedInSession)
        .signInAs('user-b');
    await pumpEventQueue();

    expect(
      subscription.read(),
      isNull,
      reason: 'la respuesta del usuario A no pisa al B',
    );

    // `track` ya no queda bloqueado por el lote conocido de A.
    const ActiveBulk bulkOfB = ActiveBulk(
      id: 'bulk-b',
      state: BulkState.inProgress,
    );
    container.read(externalAlbumBulkProvider(browseId).notifier).track(bulkOfB);
    container.read(externalAlbumBulkProvider(browseId).notifier).refresh();
    await pumpEventQueue();
    expect(repository.gets, <String>['bulk-a', 'bulk-b']);
  });

  test('refresh sin lote conocido adopta el lote activo del almacén y lo '
      'lee; uno de otro álbum no', () async {
    FakeSignedInSession.userId = 'user-a';
    final _CountingBulkRepository repository = _CountingBulkRepository();
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        realtimeChannelControllerProvider.overrideWith(
          _SilentChannelController.new,
        ),
        bulkDownloadsRepositoryProvider.overrideWithValue(repository),
      ],
    );
    addTearDown(container.dispose);
    const String browseId = 'MPREb_x';
    final ProviderSubscription<ActiveBulk?> subscription = container
        .listen<ActiveBulk?>(externalAlbumBulkProvider(browseId), (_, _) {});
    final ExternalAlbumBulk notifier = container.read(
      externalAlbumBulkProvider(browseId).notifier,
    );
    Map<String, Object?> bulk(String id, String sourceId) => <String, Object?>{
      'id': id,
      'source': <String, Object?>{'kind': 'external_album', 'id': sourceId},
      'state': 'in_progress',
    };

    container
        .read(downloadSyncStoreProvider.notifier)
        .applyChanged(
          version: 1,
          upserts: const <DownloadListRow>[],
          removed: const <RemovedDownloadRow>[],
          bulks: <Map<String, Object?>>[bulk('other', 'MPREb_y')],
          summary: null,
        );
    notifier.refresh();
    expect(subscription.read(), isNull, reason: 'el lote es de otro álbum');

    container
        .read(downloadSyncStoreProvider.notifier)
        .applyChanged(
          version: 2,
          upserts: const <DownloadListRow>[],
          removed: const <RemovedDownloadRow>[],
          bulks: <Map<String, Object?>>[bulk('mine', browseId)],
          summary: null,
        );
    notifier.refresh();

    expect(repository.gets, isEmpty, reason: 'adoptar no lee: la lectura es la siguiente');
    notifier.refresh();
    await pumpEventQueue();
    expect(repository.gets, <String>['mine']);
  });

  test(
    'refresh con el lote conocido ya terminado adopta uno activo de otro id del almacen (M19 C7d, M-c)',
    () async {
      FakeSignedInSession.userId = 'user-a';
      final _CountingBulkRepository repository = _CountingBulkRepository();
      final ProviderContainer container = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          realtimeChannelControllerProvider.overrideWith(
            _SilentChannelController.new,
          ),
          bulkDownloadsRepositoryProvider.overrideWithValue(repository),
        ],
      );
      addTearDown(container.dispose);
      const String browseId = 'MPREb_x';
      final ProviderSubscription<ActiveBulk?> subscription = container
          .listen<ActiveBulk?>(externalAlbumBulkProvider(browseId), (_, _) {});
      final ExternalAlbumBulk notifier = container.read(
        externalAlbumBulkProvider(browseId).notifier,
      );
      notifier.adopt(
        const BulkSummary(
          id: 'old',
          source: BulkSource(kind: BulkSourceKind.externalAlbum, id: 'MPREb_x'),
          state: BulkState.completed,
          createdAt: null,
          itemCount: 0,
          downloadSummary: null,
          revision: null,
        ),
      );
      container
          .read(downloadSyncStoreProvider.notifier)
          .applyChanged(
            version: 1,
            upserts: const <DownloadListRow>[],
            removed: const <RemovedDownloadRow>[],
            bulks: <Map<String, Object?>>[
              <String, Object?>{
                'id': 'new',
                'source': <String, Object?>{
                  'kind': 'external_album',
                  'id': browseId,
                },
                'state': 'in_progress',
              },
            ],
            summary: null,
          );

      notifier.refresh();

      expect(subscription.read()?.id, 'new');
      await pumpEventQueue();
      expect(repository.gets, isEmpty, reason: 'adoptar no lee');
      notifier.refresh();
      expect(repository.gets, <String>['new'], reason: 'no relee el viejo');
    },
  );
}
