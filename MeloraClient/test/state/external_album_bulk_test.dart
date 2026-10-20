// `ExternalAlbumBulk` por usuario (R1d-L3 / R2b-L4): al cambiar de sesion el
// lote conocido del usuario anterior no sobrevive ni sigue sondeandose.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/bulk_downloads_repository.dart';
import 'package:melora_client/state/external_album_bulk.dart';
import 'package:melora_client/state/server_catalog_controller.dart'
    show albumPollSchedulerProvider;
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;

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
  test('cambiar de usuario olvida el lote y deja sin efecto el sondeo '
      'programado', () async {
    FakeSignedInSession.userId = 'user-a';
    final ManualPollScheduler scheduler = ManualPollScheduler();
    final _CountingBulkRepository repository = _CountingBulkRepository();
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        albumPollSchedulerProvider.overrideWithValue(scheduler.call),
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
    expect(scheduler.scheduled, hasLength(1));

    (container.read(sessionControllerProvider.notifier) as FakeSignedInSession)
        .signInAs('user-b');
    await pumpEventQueue();
    expect(subscription.read(), isNull);

    scheduler.fireAll();
    await pumpEventQueue();
    expect(repository.gets, isEmpty, reason: 'el tick del usuario A murio');

    // `track` ya no queda bloqueado por el lote conocido de A.
    const ActiveBulk bulkOfB = ActiveBulk(
      id: 'bulk-b',
      state: BulkState.inProgress,
    );
    container.read(externalAlbumBulkProvider(browseId).notifier).track(bulkOfB);
    scheduler.scheduled.last.fire();
    await pumpEventQueue();
    expect(repository.gets, <String>['bulk-b']);
  });
}
