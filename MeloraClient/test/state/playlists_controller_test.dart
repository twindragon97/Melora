// M9 C3: `PlaylistsController` contra un servidor falso en memoria. Fija las
// reglas de `m9-playlists.md` §2.2.3: vuelta atrás de lo optimista, adopción
// de la revisión de cada respuesta, 409 de revisión => aviso y recarga, y
// estado vacío al cerrar sesión.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_catalog_repository.dart';

const String _id = 'pl-1';

class _FakeSession extends SessionController {
  static ConnectionPhase phase = ConnectionPhase.authenticated;

  @override
  SessionState build() => SessionState(
    phase: phase,
    server: const ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    permissions: const <Permission>{},
    rememberDevice: false,
    activeSessions: const <Session>[],
  );

  void signOutLocally() {
    phase = ConnectionPhase.authRequired;
    state = build();
  }
}

/// Servidor en memoria con una playlist de tres ítems y una revisión que
/// sube en cada escritura, como el contrato.
class _FakeServer implements PlaylistsRepository {
  int revision = 7;
  List<String> itemIds = <String>['a', 'b', 'c'];
  PlaylistsErrorCode? failNextWrite;
  Completer<void>? holdList;
  final List<int?> ifMatchSeen = <int?>[];
  int detailReads = 0;

  PlaylistSummary _summary() => PlaylistSummary(
    id: _id,
    name: 'Gym',
    description: null,
    trackCount: itemIds.length,
    createdAt: DateTime.utc(2026, 10, 1),
    updatedAt: DateTime.utc(2026, 10, 2),
    revision: revision,
  );

  PlaylistsResult<T> _write<T>(T value, int? ifMatch) {
    ifMatchSeen.add(ifMatch);
    final PlaylistsErrorCode? failure = failNextWrite;
    if (failure != null) {
      failNextWrite = null;
      return PlaylistsFailure<T>(failure);
    }
    if (ifMatch != null && ifMatch != revision) {
      return PlaylistsFailure<T>(PlaylistsErrorCode.revisionConflict);
    }
    revision++;
    return PlaylistsSuccess<T>(value, revision: revision);
  }

  @override
  Future<PlaylistsResult<List<PlaylistSummary>>> list({
    required String baseUrl,
  }) async {
    await holdList?.future;
    return PlaylistsSuccess<List<PlaylistSummary>>(<PlaylistSummary>[
      _summary(),
    ]);
  }

  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) async {
    detailReads++;
    final entryRow = buildAlbumDetailResponse().items.first;
    return PlaylistsSuccess<PlaylistDetail>(
      PlaylistDetail(
        summary: _summary(),
        totalDurationMs: 0,
        items: <PlaylistEntry>[
          for (final String id in itemIds)
            PlaylistEntry(
              itemId: id,
              addedAt: DateTime.utc(2026, 10, 1),
              row: entryRow,
            ),
        ],
      ),
      revision: revision,
    );
  }

  @override
  Future<PlaylistsResult<PlaylistSummary>> create({
    required String baseUrl,
    required String name,
    String? description,
    String? initialTrackId,
  }) async => PlaylistsSuccess<PlaylistSummary>(_summary());

  @override
  Future<PlaylistsResult<PlaylistSummary>> update({
    required String baseUrl,
    required String playlistId,
    required int ifMatchRevision,
    String? name,
    ({String? value})? description,
  }) async => _write<PlaylistSummary>(_summary(), ifMatchRevision);

  @override
  Future<PlaylistsResult<void>> delete({
    required String baseUrl,
    required String playlistId,
  }) async => _write<void>(null, null);

  @override
  Future<PlaylistsResult<PlaylistItemAdded>> addItem({
    required String baseUrl,
    required String playlistId,
    required String trackId,
    bool allowDuplicate = false,
    int? ifMatchRevision,
  }) async {
    itemIds = <String>[...itemIds, 'new'];
    return _write<PlaylistItemAdded>(
      PlaylistItemAdded(itemId: 'new', position: itemIds.length - 1),
      ifMatchRevision,
    );
  }

  @override
  Future<PlaylistsResult<void>> removeItem({
    required String baseUrl,
    required String playlistId,
    required String itemId,
    int? ifMatchRevision,
  }) async {
    final PlaylistsResult<void> result = _write<void>(null, ifMatchRevision);
    if (result is PlaylistsSuccess<void>) {
      itemIds = <String>[
        for (final String id in itemIds)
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
    final PlaylistsResult<void> result = _write<void>(null, ifMatchRevision);
    if (result is PlaylistsSuccess<void>) {
      final List<String> moved = List<String>.of(itemIds)..remove(itemId);
      moved.insert(toIndex, itemId);
      itemIds = moved;
    }
    return result;
  }
}

void main() {
  late _FakeServer server;
  late ProviderContainer container;

  PlaylistsController controller() =>
      container.read(playlistsControllerProvider.notifier);
  PlaylistsState state() => container.read(playlistsControllerProvider);
  List<String> shownIds() => <String>[
    for (final PlaylistEntry entry in state().details[_id]!.detail!.items)
      entry.itemId,
  ];

  setUp(() async {
    _FakeSession.phase = ConnectionPhase.authenticated;
    server = _FakeServer();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(_FakeSession.new),
        playlistsRepositoryProvider.overrideWithValue(server),
      ],
    );
    addTearDown(container.dispose);
    container.listen(playlistsControllerProvider, (_, _) {});
    await controller().reload();
    await controller().openDetail(_id);
  });

  test('carga la lista y el detalle al abrir', () {
    expect(state().playlists.single.trackCount, 3);
    expect(shownIds(), <String>['a', 'b', 'c']);
    expect(state().details[_id]!.revision, 7);
  });

  test('quitar optimista que falla vuelve atrás', () async {
    server.failNextWrite = PlaylistsErrorCode.network;

    final PlaylistsErrorCode? failure = await controller().removeItem(_id, 'b');

    expect(failure, PlaylistsErrorCode.network);
    expect(shownIds(), <String>['a', 'b', 'c']);
    expect(state().playlists.single.trackCount, 3);
  });

  test('quitar que sale bien actualiza el detalle y el contador', () async {
    final PlaylistsErrorCode? failure = await controller().removeItem(_id, 'b');

    expect(failure, isNull);
    expect(shownIds(), <String>['a', 'c']);
    expect(state().playlists.single.trackCount, 2);
  });

  test('adopta la revisión de cada respuesta: mover y luego editar', () async {
    await controller().moveItem(_id, 'c', 0);
    expect(state().details[_id]!.revision, 8);

    final PlaylistsErrorCode? failure = await controller().update(
      _id,
      name: 'Gym 2',
    );

    expect(failure, isNull, reason: 'sin conflicto falso');
    expect(server.ifMatchSeen, <int?>[7, 8]);
    expect(state().details[_id]!.revision, 9);
    expect(shownIds(), <String>['c', 'a', 'b']);
  });

  test('409 de revisión levanta el aviso y recarga', () async {
    // Otro dispositivo cambió la playlist: la revisión del servidor avanzó.
    server
      ..revision = 12
      ..itemIds = <String>['x', 'y'];
    final int readsBefore = server.detailReads;

    final PlaylistsErrorCode? failure = await controller().moveItem(
      _id,
      'a',
      1,
    );

    expect(failure, PlaylistsErrorCode.revisionConflict);
    expect(state().changedElsewhere, isTrue);
    expect(server.detailReads, readsBefore + 1);
    expect(shownIds(), <String>['x', 'y']);
    expect(state().details[_id]!.revision, 12);

    controller().acknowledgeChange();
    expect(state().changedElsewhere, isFalse);
  });

  test(
    'dos mover seguidos sin esperar: los dos salen, sin aviso falso',
    () async {
      final Future<PlaylistsErrorCode?> first = controller().moveItem(
        _id,
        'c',
        0,
      );
      final Future<PlaylistsErrorCode?> second = controller().moveItem(
        _id,
        'b',
        0,
      );

      expect(await first, isNull);
      expect(await second, isNull);
      expect(state().changedElsewhere, isFalse);
      expect(server.ifMatchSeen, <int?>[7, 8]);
      expect(server.itemIds, <String>['b', 'c', 'a']);
      expect(state().details[_id]!.revision, 9);
    },
  );

  test('dos quitar seguidos sin esperar: los dos salen', () async {
    final Future<PlaylistsErrorCode?> first = controller().removeItem(_id, 'a');
    final Future<PlaylistsErrorCode?> second = controller().removeItem(
      _id,
      'b',
    );

    expect(await first, isNull);
    expect(await second, isNull);
    expect(state().changedElsewhere, isFalse);
    expect(server.itemIds, <String>['c']);
  });

  test('quitar y añadir no mandan If-Match', () async {
    await controller().removeItem(_id, 'a');
    await controller().addItem(_id, 'track-1');

    expect(server.ifMatchSeen, <int?>[null, null]);
  });

  test('añadir con un detalle viejo en memoria no da 409 falso', () async {
    // Otro dispositivo avanzó la revisión; el detalle local sigue en 7.
    server.revision = 12;

    final PlaylistsResult<PlaylistItemAdded> result = await controller()
        .addItem(_id, 'track-1');

    expect(result, isA<PlaylistsSuccess<PlaylistItemAdded>>());
    expect(server.ifMatchSeen.last, isNull);
    expect(state().changedElsewhere, isFalse);
  });

  test('editar sin nombre ni descripción no llama al servidor', () async {
    final PlaylistsErrorCode? failure = await controller().update(_id);

    expect(failure, isNull);
    expect(server.ifMatchSeen, isEmpty);
  });

  test('cerrar sesión vacía el estado', () async {
    (container.read(sessionControllerProvider.notifier) as _FakeSession)
        .signOutLocally();

    expect(state().playlists, isEmpty);
    expect(state().details, isEmpty);
    expect(state().hasLoaded, isFalse);
  });

  test('una lista en vuelo al cerrar sesión no entra después', () async {
    server.holdList = Completer<void>();
    final Future<void> pending = controller().reload();
    (container.read(sessionControllerProvider.notifier) as _FakeSession)
        .signOutLocally();

    server.holdList!.complete();
    await pending;

    expect(state().playlists, isEmpty);
  });
}
