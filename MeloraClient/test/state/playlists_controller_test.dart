// M9 C3: `PlaylistsController` contra un servidor falso en memoria. Fija las
// reglas de `m9-playlists.md` §2.2.3: vuelta atrás de lo optimista, adopción
// de la revisión de cada respuesta, 409 de revisión => aviso y recarga, y
// estado vacío al cerrar sesión.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/album_detail_fixture.dart';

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
final List<ServerArtwork> _tiles = <ServerArtwork>[
  for (final String id in <String>['t1', 't2', 't3', 't4'])
    ServerArtwork(artworkId: id, state: ServerArtworkState.available),
];

class _FakeServer implements PlaylistsRepository {
  final Map<String, int> revisions = <String, int>{_id: 7};
  final Map<String, List<String>> items = <String, List<String>>{
    _id: <String>['a', 'b', 'c'],
  };
  PlaylistsErrorCode? failNextWrite;
  Completer<void>? holdList;

  /// Si se pone, el siguiente GET de detalle toma su foto al enviarse y
  /// responde cuando se completa: una respuesta vieja que llega tarde.
  Completer<void>? holdGet;

  /// Si se pone, la siguiente escritura de [holdWriteOn] espera a esto antes
  /// de responder.
  Completer<void>? holdWrite;
  String holdWriteOn = _id;
  final List<int?> ifMatchSeen = <int?>[];
  int detailReads = 0;
  int listReads = 0;

  /// Si se pone, el siguiente GET de detalle falla con este código.
  PlaylistsErrorCode? failNextGet;

  List<ServerArtwork> listTiles = _tiles;

  int get revision => revisions[_id]!;
  set revision(int value) => revisions[_id] = value;
  List<String> get itemIds => items[_id]!;
  set itemIds(List<String> value) => items[_id] = value;

  PlaylistSummary _summary([String id = _id]) => PlaylistSummary(
    id: id,
    name: 'Gym',
    description: null,
    trackCount: items[id]!.length,
    createdAt: DateTime.utc(2026, 10, 1),
    updatedAt: DateTime.utc(2026, 10, 2),
    revision: revisions[id]!,
    artworkTiles: listTiles,
  );

  Future<PlaylistsResult<T>> _write<T>(String id, T value, int? ifMatch) async {
    ifMatchSeen.add(ifMatch);
    final Completer<void>? held = id == holdWriteOn ? holdWrite : null;
    if (held != null) {
      holdWrite = null;
      await held.future;
    }
    final PlaylistsErrorCode? failure = id == _id ? failNextWrite : null;
    if (failure != null) {
      failNextWrite = null;
      return PlaylistsFailure<T>(failure);
    }
    if (ifMatch != null && ifMatch != revisions[id]) {
      return PlaylistsFailure<T>(PlaylistsErrorCode.revisionConflict);
    }
    revisions[id] = revisions[id]! + 1;
    return PlaylistsSuccess<T>(value, revision: revisions[id]);
  }

  @override
  Future<PlaylistsResult<List<PlaylistSummary>>> list({
    required String baseUrl,
  }) async {
    listReads++;
    await holdList?.future;
    return PlaylistsSuccess<List<PlaylistSummary>>(<PlaylistSummary>[
      for (final String id in items.keys) _summary(id),
    ]);
  }

  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) async {
    detailReads++;
    final entryRow = albumDetailFirstRow();
    final PlaylistsSuccess<PlaylistDetail> snapshot =
        PlaylistsSuccess<PlaylistDetail>(
          PlaylistDetail(
            summary: _summary(playlistId),
            totalDurationMs: 0,
            items: <PlaylistEntry>[
              for (final String id in items[playlistId]!)
                PlaylistEntry(
                  itemId: id,
                  addedAt: DateTime.utc(2026, 10, 1),
                  row: entryRow,
                ),
            ],
          ),
          revision: revisions[playlistId],
        );
    final Completer<void>? held = holdGet;
    if (held != null) {
      holdGet = null;
      await held.future;
    }
    final PlaylistsErrorCode? getFailure = failNextGet;
    if (getFailure != null) {
      failNextGet = null;
      return PlaylistsFailure<PlaylistDetail>(getFailure);
    }
    return snapshot;
  }

  @override
  Future<PlaylistsResult<PlaylistSummary>> create({
    required String baseUrl,
    required String name,
    String? description,
    String? initialTrackId,
  }) async => PlaylistsSuccess<PlaylistSummary>(_summary());

  @override
  Future<PlaylistsResult<PlaylistSummary>> saveMixAsPlaylist({
    required String baseUrl,
    required String mixId,
    required int generation,
    required String localDate,
    required String idempotencyKey,
  }) async =>
      const PlaylistsFailure<PlaylistSummary>(PlaylistsErrorCode.network);

  @override
  Future<PlaylistsResult<PlaylistSummary>> update({
    required String baseUrl,
    required String playlistId,
    required int ifMatchRevision,
    String? name,
    ({String? value})? description,
  }) async => _write<PlaylistSummary>(
    playlistId,
    _summary(playlistId),
    ifMatchRevision,
  );

  @override
  Future<PlaylistsResult<void>> delete({
    required String baseUrl,
    required String playlistId,
  }) async => _write<void>(playlistId, null, null);

  @override
  Future<PlaylistsResult<PlaylistItemAdded>> addItem({
    required String baseUrl,
    required String playlistId,
    required String trackId,
    bool allowDuplicate = false,
    int? ifMatchRevision,
  }) async {
    items[playlistId] = <String>[...items[playlistId]!, 'new'];
    return _write<PlaylistItemAdded>(
      playlistId,
      PlaylistItemAdded(itemId: 'new', position: items[playlistId]!.length - 1),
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
    final PlaylistsResult<void> result = await _write<void>(
      playlistId,
      null,
      ifMatchRevision,
    );
    if (result is PlaylistsSuccess<void>) {
      items[playlistId] = <String>[
        for (final String id in items[playlistId]!)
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
    final PlaylistsResult<void> result = await _write<void>(
      playlistId,
      null,
      ifMatchRevision,
    );
    if (result is PlaylistsSuccess<void>) {
      final List<String> moved = List<String>.of(items[playlistId]!)
        ..remove(itemId);
      moved.insert(toIndex, itemId);
      items[playlistId] = moved;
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
  ToastState toast() => container.read(toastControllerProvider);
  // Quien escribe recibe su resultado antes de que acabe la recuperación de la
  // fila: una vuelta del bucle de eventos deja que corra entera (el doble no
  // usa temporizadores).
  Future<void> settle() => Future<void>.delayed(Duration.zero);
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
        toastSchedulerProvider.overrideWithValue((_, _) {}),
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
    await settle();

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

  test('U-C1: la lista funde las teselas en el ArtworkStore', () async {
    server.listTiles = <ServerArtwork>[
      const ServerArtwork(
        artworkId: 'only-in-list',
        state: ServerArtworkState.available,
      ),
    ];

    await controller().reload();

    expect(container.read(artworkStoreProvider), contains('only-in-list'));
  });

  test(
    'U-C1: quitar, mover y editar conservan las teselas de la lista',
    () async {
      final List<ServerArtwork> tiles = _tiles;
      expect(state().playlists.single.artworkTiles, tiles);

      await controller().removeItem(_id, 'b');
      expect(state().playlists.single.trackCount, 2);
      expect(
        state().playlists.single.artworkTiles,
        tiles,
        reason: 'trackCount',
      );

      await controller().moveItem(_id, 'c', 0);
      expect(state().playlists.single.artworkTiles, tiles, reason: 'revision');

      await controller().update(_id, name: 'Gym 2');
      expect(state().playlists.single.artworkTiles, tiles, reason: 'update');
    },
  );

  test(
    'U-C1: el optimista de editar conserva las teselas del detalle',
    () async {
      final Completer<void> gate = Completer<void>();
      server.holdWrite = gate;

      final Future<PlaylistsErrorCode?> pending = controller().update(
        _id,
        name: 'Gym 2',
      );
      await settle();

      final PlaylistSummary optimistic = state().details[_id]!.detail!.summary;
      expect(optimistic.name, 'Gym 2');
      expect(optimistic.artworkTiles, _tiles);
      gate.complete();
      await pending;
    },
  );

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
    await settle();

    expect(failure, PlaylistsErrorCode.revisionConflict);
    expect(toast().message, AppStrings.playlistChangedElsewhere);
    expect(state().conflictCount, 1);
    expect(server.detailReads, readsBefore + 1);
    expect(shownIds(), <String>['x', 'y']);
    expect(state().details[_id]!.revision, 12);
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
      expect(toast().message, isNull);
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
    expect(toast().message, isNull);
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
    expect(toast().message, isNull);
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

  test('un GET viejo que llega tras un move confirmado se descarta', () async {
    final Completer<void> staleGet = server.holdGet = Completer<void>();
    final Future<void> staleOpen = controller().openDetail(_id);
    expect(await controller().moveItem(_id, 'c', 0), isNull);

    staleGet.complete();
    await staleOpen;

    expect(shownIds(), <String>['c', 'a', 'b']);
    expect(state().details[_id]!.revision, 8);
    expect(state().details[_id]!.isLoading, isFalse);

    expect(await controller().moveItem(_id, 'b', 0), isNull);
    expect(server.ifMatchSeen, <int?>[7, 8]);
    expect(toast().message, isNull);
    expect(shownIds(), <String>['b', 'c', 'a']);
  });

  test('quitar A falla por red tras quitar B: B no reaparece', () async {
    server.failNextWrite = PlaylistsErrorCode.network;
    final Future<PlaylistsErrorCode?> removeA = controller().removeItem(
      _id,
      'a',
    );
    final Future<PlaylistsErrorCode?> removeB = controller().removeItem(
      _id,
      'b',
    );

    expect(await removeA, PlaylistsErrorCode.network);
    expect(await removeB, isNull);
    await settle();

    expect(shownIds(), <String>['a', 'c']);
    expect(server.itemIds, <String>['a', 'c']);
    expect(state().details[_id]!.revision, 8);
    expect(state().playlists.first.revision, 8);
  });

  test('el fallo de una playlist no toca el estado de otra', () async {
    server.revisions['pl-2'] = 3;
    server.items['pl-2'] = <String>['x', 'y'];
    await controller().reload();
    await controller().openDetail('pl-2');
    final Completer<void> release = server.holdWrite = Completer<void>();
    server.failNextWrite = PlaylistsErrorCode.network;
    final Future<PlaylistsErrorCode?> failing = controller().removeItem(
      _id,
      'a',
    );
    await Future<void>.delayed(Duration.zero);

    expect(await controller().moveItem('pl-2', 'y', 0), isNull);
    release.complete();
    expect(await failing, PlaylistsErrorCode.network);
    await settle();

    final PlaylistDetailState other = state().details['pl-2']!;
    expect(
      <String>[
        for (final PlaylistEntry entry in other.detail!.items) entry.itemId,
      ],
      <String>['y', 'x'],
    );
    expect(other.revision, 4);
    expect(shownIds(), <String>['a', 'b', 'c']);
    expect(state().details[_id]!.revision, 7);
  });

  test('un conflicto sin pantalla no apaga los avisos siguientes', () async {
    server.revision = 12;
    expect(await controller().moveItem(_id, 'a', 1), isNotNull);
    await settle();
    expect(toast().message, AppStrings.playlistChangedElsewhere);

    // Nadie reconoce el aviso: el siguiente conflicto avisa igual.
    container.read(toastControllerProvider.notifier).dismiss();
    server.revision = 20;
    expect(await controller().moveItem(_id, 'a', 1), isNotNull);
    await settle();

    expect(toast().message, AppStrings.playlistChangedElsewhere);
  });

  test('una escritura encolada durante la recuperación no se pierde', () async {
    server.failNextWrite = PlaylistsErrorCode.network;
    final Completer<void> recoveryGet = server.holdGet = Completer<void>();
    final int readsBefore = server.detailReads;
    final Future<PlaylistsErrorCode?> removeA = controller().removeItem(
      _id,
      'a',
    );
    while (server.detailReads == readsBefore) {
      await Future<void>.delayed(Duration.zero);
    }

    // El GET de la recuperación está en vuelo: el usuario quita B.
    final Future<PlaylistsErrorCode?> removeB = controller().removeItem(
      _id,
      'b',
    );
    recoveryGet.complete();

    expect(await removeA, PlaylistsErrorCode.network);
    expect(await removeB, isNull);
    await settle();
    expect(server.itemIds, <String>['a', 'c']);
    expect(shownIds(), server.itemIds);
  });

  test('un move encolado tras un 409 no llega al servidor', () async {
    server
      ..revision = 12
      ..itemIds = <String>['x', 'y', 'z'];
    final int readsBefore = server.detailReads;

    final Future<PlaylistsErrorCode?> first = controller().moveItem(
      _id,
      'a',
      1,
    );
    final Future<PlaylistsErrorCode?> second = controller().moveItem(
      _id,
      'b',
      0,
    );

    expect(await first, PlaylistsErrorCode.revisionConflict);
    expect(await second, PlaylistsErrorCode.revisionConflict);
    await settle();
    expect(server.ifMatchSeen, <int?>[7]);
    expect(state().conflictCount, 1);
    expect(server.detailReads, readsBefore + 1);
    expect(shownIds(), <String>['x', 'y', 'z']);
    expect(state().details[_id]!.revision, 12);
  });

  test('un GET descartado sin detalle previo se vuelve a pedir', () async {
    server.revisions['pl-2'] = 3;
    server.items['pl-2'] = <String>['x', 'y'];
    await controller().reload();
    final Completer<void> staleGet = server.holdGet = Completer<void>();
    final Future<void> opening = controller().openDetail('pl-2');
    expect(await controller().moveItem('pl-2', 'y', 0), isNull);

    staleGet.complete();
    await opening;

    final PlaylistDetailState detail = state().details['pl-2']!;
    expect(detail.detail, isNotNull);
    expect(detail.isLoading, isFalse);
    expect(
      <String>[
        for (final PlaylistEntry entry in detail.detail!.items) entry.itemId,
      ],
      <String>['y', 'x'],
    );
  });

  test('quitar A falla, B sale bien y el GET falla: B no reaparece', () async {
    server.failNextWrite = PlaylistsErrorCode.network;
    server.failNextGet = PlaylistsErrorCode.network;
    final Future<PlaylistsErrorCode?> removeA = controller().removeItem(
      _id,
      'a',
    );
    final Future<PlaylistsErrorCode?> removeB = controller().removeItem(
      _id,
      'b',
    );

    expect(await removeA, PlaylistsErrorCode.network);
    expect(await removeB, isNull);

    expect(shownIds(), isNot(contains('b')));
  });

  Future<void> openSecondPlaylist() async {
    server.revisions['pl-2'] = 3;
    server.items['pl-2'] = <String>['x', 'y'];
    await controller().reload();
    await controller().openDetail('pl-2');
  }

  group('U-C4: relectura al vaciar la fila', () {
    // 'pl-2' existe en la lista pero su detalle no se abre.
    Future<void> seedClosedPlaylist() async {
      server.revisions['pl-2'] = 3;
      server.items['pl-2'] = <String>['x', 'y', 'z'];
      await controller().reload();
    }

    test('quitar con detalle cerrado relee la lista una vez', () async {
      await seedClosedPlaylist();
      final int listBefore = server.listReads;

      await controller().removeItem('pl-2', 'x');
      await settle();

      expect(server.listReads, listBefore + 1);
      expect(state().playlists.last.trackCount, 2);
    });

    test('mover con detalle cerrado relee la lista una vez', () async {
      await seedClosedPlaylist();
      final int listBefore = server.listReads;

      await controller().moveItem('pl-2', 'z', 0);
      await settle();

      expect(server.listReads, listBefore + 1);
    });

    test('añadir con detalle cerrado relee la lista una vez', () async {
      await seedClosedPlaylist();
      final int listBefore = server.listReads;

      await controller().addItem('pl-2', 'track-1');
      await settle();

      expect(server.listReads, listBefore + 1);
    });

    test('dos quitar seguidos en cola releen la lista una sola vez', () async {
      await seedClosedPlaylist();
      final int listBefore = server.listReads;

      final Future<PlaylistsErrorCode?> first = controller().removeItem(
        'pl-2',
        'x',
      );
      final Future<PlaylistsErrorCode?> second = controller().removeItem(
        'pl-2',
        'y',
      );
      await first;
      await second;
      await settle();

      expect(server.listReads, listBefore + 1);
    });

    test('quitar con detalle abierto relee el detalle y no la lista', () async {
      final int listBefore = server.listReads;
      final int detailBefore = server.detailReads;

      await controller().removeItem(_id, 'b');
      await settle();

      expect(server.detailReads, detailBefore + 1);
      expect(server.listReads, listBefore);
    });

    test('mover con detalle abierto relee el detalle y no la lista', () async {
      final int listBefore = server.listReads;
      final int detailBefore = server.detailReads;

      await controller().moveItem(_id, 'c', 0);
      await settle();

      expect(server.detailReads, detailBefore + 1);
      expect(server.listReads, listBefore);
    });

    test('un quitar fallido sin éxitos no añade relectura', () async {
      final int listBefore = server.listReads;
      server.failNextWrite = PlaylistsErrorCode.network;

      await controller().removeItem(_id, 'b');
      await settle();

      // Un fallo de red no recarga la lista; sólo repone el detalle.
      expect(server.listReads, listBefore);
    });
  });

  test('un borrado que falla restaura sólo esa playlist', () async {
    await openSecondPlaylist();
    final Completer<void> release = server.holdWrite = Completer<void>();
    server.failNextWrite = PlaylistsErrorCode.network;
    final Future<PlaylistsErrorCode?> deleting = controller().delete(_id);
    await Future<void>.delayed(Duration.zero);

    // Mientras tanto, otra playlist cambia y sale bien.
    expect(await controller().moveItem('pl-2', 'y', 0), isNull);
    release.complete();
    expect(await deleting, PlaylistsErrorCode.network);

    expect(
      <String>[
        for (final PlaylistSummary summary in state().playlists) summary.id,
      ],
      <String>[_id, 'pl-2'],
    );
    expect(state().deletedIds, isEmpty);
    expect(state().details.containsKey(_id), isTrue);
    final PlaylistDetailState other = state().details['pl-2']!;
    expect(
      <String>[
        for (final PlaylistEntry entry in other.detail!.items) entry.itemId,
      ],
      <String>['y', 'x'],
    );
    expect(other.revision, 4);
  });

  test('recargar la lista no resucita una playlist recién borrada', () async {
    final Completer<void> release = server.holdWrite = Completer<void>();
    final Future<PlaylistsErrorCode?> deleting = controller().delete(_id);
    await Future<void>.delayed(Duration.zero);

    await controller().reload();

    expect(state().playlists, isEmpty);
    release.complete();
    expect(await deleting, isNull);
  });

  test('añadir en cola cuando la sesión cambia no se envía', () async {
    final Completer<void> release = server.holdWrite = Completer<void>();
    final Future<PlaylistsErrorCode?> removing = controller().removeItem(
      _id,
      'a',
    );
    final Future<PlaylistsResult<PlaylistItemAdded>> adding = controller()
        .addItem(_id, 'track-1');
    await Future<void>.delayed(Duration.zero);
    (container.read(sessionControllerProvider.notifier) as _FakeSession)
        .signOutLocally();
    release.complete();
    await removing;

    final PlaylistsResult<PlaylistItemAdded> result = await adding;
    expect(result, isA<PlaylistsFailure<PlaylistItemAdded>>());
    expect(
      (result as PlaylistsFailure<PlaylistItemAdded>).code,
      PlaylistsErrorCode.sessionChanged,
    );
    expect(server.ifMatchSeen, hasLength(1), reason: 'sólo el quitar salió');
    expect(server.itemIds, isNot(contains('new')));
  });

  test(
    'un añadir cuya respuesta llega tras cambiar de sesión es neutro',
    () async {
      final Completer<void> release = server.holdWrite = Completer<void>();
      final Future<PlaylistsResult<PlaylistItemAdded>> adding = controller()
          .addItem(_id, 'track-1');
      await Future<void>.delayed(Duration.zero);
      (container.read(sessionControllerProvider.notifier) as _FakeSession)
          .signOutLocally();
      release.complete();

      final PlaylistsResult<PlaylistItemAdded> result = await adding;
      expect(result, isA<PlaylistsFailure<PlaylistItemAdded>>());
      expect(
        (result as PlaylistsFailure<PlaylistItemAdded>).code,
        PlaylistsErrorCode.sessionChanged,
      );
    },
  );

  test('el refresco tras añadir no pisa un quitar encolado', () async {
    final Completer<void> release = server.holdWrite = Completer<void>();
    final Future<PlaylistsErrorCode?> removeA = controller().removeItem(
      _id,
      'a',
    );
    final Future<PlaylistsResult<PlaylistItemAdded>> adding = controller()
        .addItem(_id, 'track-1');
    final Future<PlaylistsErrorCode?> removeB = controller().removeItem(
      _id,
      'b',
    );
    release.complete();
    await removeA;
    await adding;
    await removeB;
    await settle();

    expect(server.itemIds, <String>['c', 'new']);
    expect(shownIds(), server.itemIds);
  });

  test('el refresco tras añadir descartado por un quitar se repite', () async {
    final Completer<void> refreshGet = server.holdGet = Completer<void>();
    final int readsBefore = server.detailReads;
    final Future<PlaylistsResult<PlaylistItemAdded>> adding = controller()
        .addItem(_id, 'track-1');
    while (server.detailReads == readsBefore) {
      await Future<void>.delayed(Duration.zero);
    }

    // El GET de refresco está en vuelo: el usuario quita B.
    final Future<PlaylistsErrorCode?> removing = controller().removeItem(
      _id,
      'b',
    );
    refreshGet.complete();
    expect(await removing, isNull);
    expect(await adding, isA<PlaylistsSuccess<PlaylistItemAdded>>());
    await Future<void>.delayed(Duration.zero);

    expect(server.itemIds, <String>['a', 'c', 'new']);
    expect(shownIds(), server.itemIds);
  });

  test('el llamador no espera a la recuperación de la fila', () async {
    server.failNextWrite = PlaylistsErrorCode.network;
    final Completer<void> recoveryGet = server.holdGet = Completer<void>();
    final Future<PlaylistsErrorCode?> removeA = controller().removeItem(
      _id,
      'a',
    );
    final Future<PlaylistsErrorCode?> removeB = controller().removeItem(
      _id,
      'b',
    );

    // Con el GET de la recuperación retenido, B ya tiene que haber vuelto.
    expect(
      await removeA.timeout(const Duration(seconds: 1)),
      PlaylistsErrorCode.network,
    );
    expect(await removeB.timeout(const Duration(seconds: 1)), isNull);

    recoveryGet.complete();
    await Future<void>.delayed(Duration.zero);
    expect(shownIds(), server.itemIds);
  });

  test('borrar quita también el detalle cargado', () async {
    expect(await controller().delete(_id), isNull);

    expect(state().details.containsKey(_id), isFalse);
    expect(state().playlists, isEmpty);
  });
}
