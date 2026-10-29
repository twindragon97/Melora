// M20 CF3: mover y quitar en una playlist con filas sin pista. Lo optimista
// tiene que dar exactamente lo que devuelve el servidor (m20 §1.5: `to_index`
// y `position` cuentan todas las filas), y quitar una «Not found» responde al
// instante.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/album_detail_fixture.dart';

const String _id = 'pl-1';

class _FakeSession extends SessionController {
  @override
  SessionState build() => const SessionState(
    phase: ConnectionPhase.authenticated,
    server: ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    permissions: <Permission>{},
    rememberDevice: false,
    activeSessions: <Session>[],
  );
}

/// Servidor en memoria: una sola lista de ids en orden de posición; los que
/// empiezan por `U` son filas sin pista.
class _FakeServer implements PlaylistsRepository {
  List<String> rows = <String>['T1', 'U1', 'T2', 'U2', 'T3'];
  PlaylistsErrorCode? failNextWrite;
  int revision = 7;

  PlaylistSummary _summary() => PlaylistSummary(
    id: _id,
    name: 'Mix',
    description: null,
    trackCount: rows.where((String id) => id.startsWith('T')).length,
    createdAt: DateTime.utc(2026, 10, 1),
    updatedAt: DateTime.utc(2026, 10, 2),
    revision: revision,
    artworkTiles: const [],
    unresolvedCount: rows.where((String id) => id.startsWith('U')).length,
  );

  @override
  Future<PlaylistsResult<List<PlaylistSummary>>> list({
    required String baseUrl,
  }) async =>
      PlaylistsSuccess<List<PlaylistSummary>>(<PlaylistSummary>[_summary()]);

  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) async {
    final row = albumDetailFirstRow();
    return PlaylistsSuccess<PlaylistDetail>(
      PlaylistDetail(
        summary: _summary(),
        totalDurationMs: 0,
        items: <PlaylistEntry>[
          for (int i = 0; i < rows.length; i++)
            if (rows[i].startsWith('T'))
              PlaylistEntry(
                itemId: rows[i],
                addedAt: DateTime.utc(2026, 10, 1),
                row: row.withPosition(i + 1),
              ),
        ],
        unresolvedItems: <UnresolvedPlaylistItem>[
          for (int i = 0; i < rows.length; i++)
            if (rows[i].startsWith('U'))
              UnresolvedPlaylistItem(
                itemId: rows[i],
                addedAt: DateTime.utc(2026, 10, 1),
                position: i + 1,
                resolutionId: 'r-${rows[i]}',
                status: UnresolvedStatus.notFound,
                title: rows[i],
                artists: const <String>[],
              ),
        ],
      ),
      revision: revision,
    );
  }

  PlaylistsResult<void> _write() {
    final PlaylistsErrorCode? failure = failNextWrite;
    if (failure != null) {
      failNextWrite = null;
      return PlaylistsFailure<void>(failure);
    }
    revision++;
    return PlaylistsSuccess<void>(null, revision: revision);
  }

  @override
  Future<PlaylistsResult<void>> removeItem({
    required String baseUrl,
    required String playlistId,
    required String itemId,
    int? ifMatchRevision,
  }) async {
    final PlaylistsResult<void> result = _write();
    if (result is PlaylistsSuccess<void>) {
      rows = <String>[
        for (final String id in rows)
          if (id != itemId) id,
      ];
    }
    return result;
  }

  @override
  Future<PlaylistsResult<void>> moveItem({
    required String baseUrl,
    required String playlistId,
    required String itemId,
    required int toIndex,
    required int ifMatchRevision,
  }) async {
    final PlaylistsResult<void> result = _write();
    if (result is PlaylistsSuccess<void>) {
      rows = <String>[...rows]
        ..remove(itemId)
        ..insert(toIndex, itemId);
    }
    return result;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  late _FakeServer server;
  late ProviderContainer container;

  PlaylistsController controller() =>
      container.read(playlistsControllerProvider.notifier);
  PlaylistDetail detail() =>
      container.read(playlistsControllerProvider).details[_id]!.detail!;

  /// `id@posición` de todas las filas, en el orden de posición.
  List<String> shownRows() {
    final PlaylistDetail d = detail();
    final List<(int, String)> all = <(int, String)>[
      for (final PlaylistEntry e in d.items) (e.row.position, e.itemId),
      for (final UnresolvedPlaylistItem u in d.unresolvedItems)
        (u.position, u.itemId),
    ]..sort((a, b) => a.$1.compareTo(b.$1));
    return <String>[for (final (int, String) r in all) '${r.$2}@${r.$1}'];
  }

  setUp(() async {
    server = _FakeServer();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(_FakeSession.new),
        playlistsRepositoryProvider.overrideWithValue(server),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
      ],
    );
    addTearDown(container.dispose);
    container.listen(playlistsControllerProvider, (_, _) {});
    await controller().reload();
    await controller().openDetail(_id);
  });

  test(
    'mover la última pista al principio: el optimista es lo del servidor',
    () async {
      final Future<PlaylistsErrorCode?> moving = controller().moveItem(
        _id,
        'T3',
        0,
      );

      // Síncrono: antes de que el servidor conteste.
      expect(shownRows(), <String>['T3@1', 'T1@2', 'U1@3', 'T2@4', 'U2@5']);

      expect(await moving, isNull);
      await Future<void>.delayed(Duration.zero);
      expect(server.rows, <String>['T3', 'T1', 'U1', 'T2', 'U2']);
      // Tras releer, nada se mueve.
      expect(shownRows(), <String>['T3@1', 'T1@2', 'U1@3', 'T2@4', 'U2@5']);
    },
  );

  test(
    'quitar una fila sin pista: desaparece al instante y cierra el hueco',
    () async {
      final Future<PlaylistsErrorCode?> removing = controller().removeItem(
        _id,
        'U1',
      );

      expect(shownRows(), <String>['T1@1', 'T2@2', 'U2@3', 'T3@4']);
      expect(detail().unresolvedItems.map((u) => u.itemId), <String>['U2']);
      expect(detail().summary.unresolvedCount, 1, reason: 'N pending baja ya');
      expect(
        detail().summary.trackCount,
        3,
        reason: 'sólo cuentan las de pista',
      );

      expect(await removing, isNull);
      await Future<void>.delayed(Duration.zero);
      expect(shownRows(), <String>['T1@1', 'T2@2', 'U2@3', 'T3@4']);
    },
  );

  test(
    'quitar una fila sin pista que falla: vuelve y devuelve el error',
    () async {
      server.failNextWrite = PlaylistsErrorCode.network;

      final Future<PlaylistsErrorCode?> removing = controller().removeItem(
        _id,
        'U1',
      );
      expect(shownRows(), <String>['T1@1', 'T2@2', 'U2@3', 'T3@4']);

      expect(detail().summary.unresolvedCount, 1);
      // El código de error es lo que la pantalla convierte en aviso.
      expect(await removing, PlaylistsErrorCode.network);
      await Future<void>.delayed(Duration.zero);
      expect(shownRows(), <String>['T1@1', 'U1@2', 'T2@3', 'U2@4', 'T3@5']);
      expect(detail().summary.unresolvedCount, 2, reason: 'se restaura');
      expect(
        container
            .read(playlistsControllerProvider)
            .playlists
            .firstWhere((PlaylistSummary s) => s.id == _id)
            .unresolvedCount,
        2,
        reason: 'también en la lista',
      );
    },
  );
}
