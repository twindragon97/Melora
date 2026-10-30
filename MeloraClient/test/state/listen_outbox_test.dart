// M8 C4: la cola de envío de escuchas guarda por usuario, envía en lotes y
// solo suelta lo que el servidor contestó (m8-library.md §2.3.3).

import 'dart:async';
import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_secure_storage_platform_interface/flutter_secure_storage_platform_interface.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/history_repository.dart';
import 'package:melora_client/data/api/listens_repository.dart';
import 'package:melora_client/data/api/recently_played_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/playback_context.dart';
import 'package:melora_client/domain/recent_context.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/listen_accumulator.dart';
import 'package:melora_client/state/history_controller.dart';
import 'package:melora_client/state/listen_outbox.dart';
import 'package:melora_client/state/recently_played_controller.dart';
import 'package:melora_client/state/session_controller.dart';

class _FakeListensRepository implements ListensRepository {
  /// Cómo contesta cada llamada; si se acaba, `recorded` para todo.
  final List<ListensSendResult Function(List<String> ids)> script =
      <ListensSendResult Function(List<String> ids)>[];
  final List<List<String>> calls = <List<String>>[];

  @override
  Future<ListensSendResult> sendListens({
    required String baseUrl,
    required List<Map<String, Object?>> items,
  }) async {
    final List<String> ids = <String>[
      for (final Map<String, Object?> item in items)
        item['client_listen_id']! as String,
    ];
    calls.add(ids);
    if (script.isNotEmpty) {
      return script.removeAt(0)(ids);
    }
    return _all('recorded')(ids);
  }
}

ListensSendResult Function(List<String>) _all(String status) =>
    (List<String> ids) => ListensDelivered(<String, String>{
      for (final String id in ids) id: status,
    });

ListensSendResult _retry(List<String> ids) => const ListensRetryLater();

class _CountingHistoryRepository implements HistoryRepository {
  int fetches = 0;

  @override
  Future<HistoryResult> fetchPage({
    required String baseUrl,
    String? cursor,
  }) async {
    fetches++;
    return const HistorySuccess(
      HistoryPageResponse(items: <HistoryItemResponse>[], nextCursor: null),
    );
  }
}

class _CountingRecentlyPlayedRepository implements RecentlyPlayedRepository {
  int fetches = 0;

  @override
  Future<RecentlyPlayedResult> fetch({required String baseUrl}) async {
    fetches++;
    return const RecentlyPlayedSuccess(<RecentContext>[]);
  }
}

class _FakeSession extends SessionController {
  static String? userId = 'user-a';

  /// Fase forzada (p. ej. `checking` con el mismo usuario); `null` la deduce.
  static ConnectionPhase? forcedPhase;

  @override
  SessionState build() => SessionState(
    phase:
        forcedPhase ??
        (userId == null
            ? ConnectionPhase.authRequired
            : ConnectionPhase.authenticated),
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
    user: userId == null ? null : _user(userId!),
    permissions: const <Permission>{},
    rememberDevice: false,
    activeSessions: const <Session>[],
  );

  void signInAs(String? id) {
    userId = id;
    state = build();
  }

  void setPhase(ConnectionPhase? phase) {
    forcedPhase = phase;
    state = build();
  }
}

User _user(String id) => User(
  id: id,
  username: id,
  displayName: id,
  email: '$id@melora.test',
  role: Role.listener,
  permissions: const <Permission>{},
  avatarArtworkId: null,
  memberSince: DateTime.utc(2026),
  trackCount: 0,
);

/// Almacén seguro que no contesta nunca (libsecret con un diálogo sin atender).
class _HangingSecureStoragePlatform extends FlutterSecureStoragePlatform {
  Future<T> _never<T>() => Completer<T>().future;

  @override
  Future<void> write({
    required String key,
    required String value,
    required Map<String, String> options,
  }) => _never<void>();

  @override
  Future<String?> read({
    required String key,
    required Map<String, String> options,
  }) => _never<String?>();

  @override
  Future<bool> containsKey({
    required String key,
    required Map<String, String> options,
  }) => _never<bool>();

  @override
  Future<void> delete({
    required String key,
    required Map<String, String> options,
  }) => _never<void>();

  @override
  Future<Map<String, String>> readAll({required Map<String, String> options}) =>
      _never<Map<String, String>>();

  @override
  Future<void> deleteAll({required Map<String, String> options}) =>
      _never<void>();
}

/// Almacén en memoria cuya lectura puede fallar, para probar que una lectura
/// fallida no se toma por una cola vacía.
class _FlakyStore extends ListenOutboxStore {
  final Map<String, String> records = <String, String>{};
  bool failReads = false;
  int writes = 0;

  @override
  Future<String?> readListenOutbox(String userId) async {
    if (failReads) {
      throw TimeoutException('store did not answer');
    }
    return records[userId];
  }

  @override
  Future<void> writeListenOutbox(String userId, String json) async {
    writes++;
    records[userId] = json;
  }

  @override
  Future<void> deleteListenOutbox(String userId) async {
    records.remove(userId);
  }
}

/// Su escritura no termina hasta abrir [gate]: una escritura ya lanzada.
class _GatedWriteStore extends ListenOutboxStore {
  final Map<String, String> records = <String, String>{};
  final Completer<void> gate = Completer<void>();
  bool writeStarted = false;

  @override
  Future<String?> readListenOutbox(String userId) async => records[userId];

  @override
  Future<void> writeListenOutbox(String userId, String json) async {
    writeStarted = true;
    await gate.future;
    records[userId] = json;
  }

  @override
  Future<void> deleteListenOutbox(String userId) async {
    records.remove(userId);
  }
}

void main() {
  final DateTime now = DateTime.utc(2026, 10, 16, 12);
  late _FakeListensRepository repo;
  late _CountingHistoryRepository historyRepo;
  late _CountingRecentlyPlayedRepository recentRepo;
  late ProviderContainer container;
  late FlutterSecureStorage storage;

  CompletedListen listen(int n, {DateTime? startedAt}) => CompletedListen(
    clientListenId: 'listen-$n',
    trackId: 'track-$n',
    startedAt: startedAt ?? now.subtract(const Duration(minutes: 5)),
    playedMs: 95000,
    durationMs: 190000,
    context: PlaybackContext.album('album-$n'),
  );

  Future<void> settle() async {
    // Deja que corra la cadena de operaciones (encolar -> enviar -> guardar).
    for (int i = 0; i < 20; i++) {
      await Future<void>.delayed(Duration.zero);
    }
  }

  ListenOutbox outbox() => container.read(listenOutboxProvider.notifier);

  Future<List<String>> stored(String userId) async {
    final String? raw = await storage.read(key: listenOutboxKey(userId));
    if (raw == null) {
      return <String>[];
    }
    return <String>[
      for (final Object? e in jsonDecode(raw) as List<dynamic>)
        (e! as Map<String, dynamic>)['client_listen_id'] as String,
    ];
  }

  setUp(() {
    FlutterSecureStorage.setMockInitialValues(<String, String>{});
    storage = const FlutterSecureStorage();
    _FakeSession.userId = 'user-a';
    _FakeSession.forcedPhase = null;
    repo = _FakeListensRepository();
    historyRepo = _CountingHistoryRepository();
    recentRepo = _CountingRecentlyPlayedRepository();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(_FakeSession.new),
        listensRepositoryProvider.overrideWithValue(repo),
        historyRepositoryProvider.overrideWithValue(historyRepo),
        recentlyPlayedRepositoryProvider.overrideWithValue(recentRepo),
        listenClockProvider.overrideWithValue(() => now),
        // Un reintento que no llega a dispararse dentro de la prueba.
        listenRetryDelayProvider.overrideWithValue(
          (_) => const Duration(days: 1),
        ),
      ],
    );
    addTearDown(container.dispose);
    container.read(listenOutboxProvider);
    container.listen(historyControllerProvider, (_, _) {});
    container.listen(recentlyPlayedControllerProvider, (_, _) {});
  });

  test(
    'recorded, duplicate, not_counted y rejected salen de la cola',
    () async {
      repo.script.add(
        (List<String> ids) => ListensDelivered(<String, String>{
          ids[0]: 'recorded',
          ids[1]: 'duplicate',
          ids[2]: 'not_counted',
          ids[3]: 'rejected',
        }),
      );
      for (int n = 0; n < 4; n++) {
        outbox().enqueue(listen(n));
      }
      await settle();

      expect(repo.calls.length, 1, reason: 'nada vuelve a enviarse');
      expect(repo.calls, isNotEmpty);
      expect(outbox().pendingCount, 0);
      expect(await stored('user-a'), isEmpty);
    },
  );

  test(
    'un 5xx o sin red deja la escucha en la cola, también en disco',
    () async {
      repo.script.add(_retry);
      outbox().enqueue(listen(1));
      await settle();

      expect(repo.calls.length, 1);
      expect(outbox().pendingCount, 1);
      expect(await stored('user-a'), <String>['listen-1']);
    },
  );

  test(
    'un lote refusado entero se descarta para no reintentar en bucle',
    () async {
      repo.script.add((_) => const ListensBatchRefused());
      outbox().enqueue(listen(1));
      await settle();

      expect(outbox().pendingCount, 0);
    },
  );

  test('si el servidor omite una escucha del lote, esa se queda', () async {
    await storage.write(
      key: listenOutboxKey('user-a'),
      value: jsonEncode(<Object?>[
        PendingListen.fromCompleted(listen(1)).toJson(),
        PendingListen.fromCompleted(listen(2)).toJson(),
      ]),
    );
    repo.script.add(
      (_) => const ListensDelivered(<String, String>{'listen-1': 'recorded'}),
    );
    container.invalidate(listenOutboxProvider);
    container.read(listenOutboxProvider);
    await settle();

    expect(repo.calls.length, 1);
    expect(await stored('user-a'), <String>['listen-2']);
  });

  test(
    'una lectura fallida no marca la cola como cargada ni la pisa',
    () async {
      final _FlakyStore store = _FlakyStore()
        ..records['user-a'] = jsonEncode(<Object?>[
          PendingListen.fromCompleted(listen(1)).toJson(),
          PendingListen.fromCompleted(listen(2)).toJson(),
        ])
        ..failReads = true;
      final ProviderContainer flaky = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(_FakeSession.new),
          listensRepositoryProvider.overrideWithValue(repo),
          historyRepositoryProvider.overrideWithValue(historyRepo),
          recentlyPlayedRepositoryProvider.overrideWithValue(recentRepo),
          listenOutboxStoreProvider.overrideWithValue(store),
          listenClockProvider.overrideWithValue(() => now),
          listenRetryDelayProvider.overrideWithValue(
            (_) => const Duration(days: 1),
          ),
        ],
      );
      addTearDown(flaky.dispose);
      final ListenOutbox flakyOutbox = flaky.read(
        listenOutboxProvider.notifier,
      );
      await settle();

      repo.script.add(_retry);
      flakyOutbox.enqueue(listen(3));
      await settle();

      expect(store.writes, 0, reason: 'sin leer lo guardado no se escribe');
      expect(
        (jsonDecode(store.records['user-a']!) as List<dynamic>).length,
        2,
        reason: 'lo guardado sigue intacto',
      );

      store.failReads = false;
      repo.script.add(_retry);
      await flakyOutbox.flush();
      await settle();

      final List<String> onDisk = <String>[
        for (final Object? e in jsonDecode(store.records['user-a']!) as List)
          (e! as Map<String, dynamic>)['client_listen_id'] as String,
      ];
      expect(onDisk, <String>['listen-1', 'listen-2', 'listen-3']);
    },
  );

  test('una fase transitoria con el mismo usuario no borra su cola', () async {
    repo.script.add(_retry);
    outbox().enqueue(listen(1));
    await settle();
    final _FakeSession session =
        container.read(sessionControllerProvider.notifier) as _FakeSession;

    session.setPhase(ConnectionPhase.checking);
    await settle();
    expect(await stored('user-a'), <String>['listen-1']);

    session.setPhase(null);
    await settle();
    expect(
      repo.calls.expand((List<String> ids) => ids),
      contains('listen-1'),
      reason: 'al volver a authenticated se reintenta',
    );
  });

  test('cambiar de usuario (A a B) borra la cola de A', () async {
    repo.script.add(_retry);
    outbox().enqueue(listen(1));
    await settle();
    expect(await stored('user-a'), isNotEmpty);

    (container.read(sessionControllerProvider.notifier) as _FakeSession)
        .signInAs('user-b');
    await settle();

    expect(await stored('user-a'), isEmpty);
  });

  test(
    'quedarse sin sesión vacía la memoria pero conserva el disco (D-301)',
    () async {
      repo.script.add(_retry);
      outbox().enqueue(listen(1));
      await settle();
      expect(await stored('user-a'), isNotEmpty);

      (container.read(sessionControllerProvider.notifier) as _FakeSession)
          .signInAs(null);
      await settle();

      expect(outbox().pendingCount, 0);
      expect(await stored('user-a'), <String>['listen-1']);
    },
  );

  test('forgetStored borra la cola de ese usuario en disco', () async {
    repo.script.add(_retry);
    outbox().enqueue(listen(1));
    await settle();
    expect(await stored('user-a'), isNotEmpty);

    await outbox().forgetStored('user-a');

    expect(await stored('user-a'), isEmpty);
  });

  test(
    'forgetStored espera a una escritura ya lanzada y la cola no reaparece',
    () async {
      final _GatedWriteStore store = _GatedWriteStore();
      final ProviderContainer gated = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(_FakeSession.new),
          listensRepositoryProvider.overrideWithValue(repo),
          historyRepositoryProvider.overrideWithValue(historyRepo),
          recentlyPlayedRepositoryProvider.overrideWithValue(recentRepo),
          listenOutboxStoreProvider.overrideWithValue(store),
          listenClockProvider.overrideWithValue(() => now),
          listenRetryDelayProvider.overrideWithValue(
            (_) => const Duration(days: 1),
          ),
        ],
      );
      addTearDown(gated.dispose);
      final ListenOutbox queue = gated.read(listenOutboxProvider.notifier);
      repo.script.add(_retry);
      queue.enqueue(listen(1));
      await settle();
      expect(store.writeStarted, isTrue);

      // La escritura salió pero no ha terminado cuando llega el borrado.
      final Future<void> forgotten = queue.forgetStored('user-a');
      await settle();
      store.gate.complete();
      await forgotten;

      expect(store.records, isEmpty);
    },
  );

  test('tope de 500: descarta las más antiguas', () async {
    final String key = listenOutboxKey('user-a');
    final List<Map<String, Object?>> seeded = <Map<String, Object?>>[
      for (int n = 0; n < maxPendingListens; n++)
        PendingListen.fromCompleted(listen(n)).toJson(),
    ];
    await storage.write(key: key, value: jsonEncode(seeded));
    // Dos fallos: el envío al cargar la cola sembrada y el que sigue al
    // encolar. Así nada sale y se ve el tope.
    repo.script
      ..add(_retry)
      ..add(_retry);
    container.invalidate(listenOutboxProvider);
    container.read(listenOutboxProvider);
    await settle();

    outbox().enqueue(listen(900));
    await settle();

    final List<String> pending = await stored('user-a');
    expect(pending.length, maxPendingListens);
    expect(pending.last, 'listen-900');
    expect(pending, isNot(contains('listen-0')));
  });

  test('el lote es de 50 y se sigue con el resto', () async {
    final List<Map<String, Object?>> seeded = <Map<String, Object?>>[
      for (int n = 0; n < 120; n++)
        PendingListen.fromCompleted(listen(n)).toJson(),
    ];
    await storage.write(
      key: listenOutboxKey('user-a'),
      value: jsonEncode(seeded),
    );
    container.invalidate(listenOutboxProvider);
    container.read(listenOutboxProvider);
    await settle();

    expect(repo.calls.map((List<String> c) => c.length), <int>[50, 50, 20]);
    expect(outbox().pendingCount, 0);
  });

  test('las de más de 30 días se descartan sin enviarse', () async {
    await storage.write(
      key: listenOutboxKey('user-a'),
      value: jsonEncode(<Object?>[
        PendingListen.fromCompleted(
          listen(1, startedAt: now.subtract(const Duration(days: 31))),
        ).toJson(),
        PendingListen.fromCompleted(listen(2)).toJson(),
      ]),
    );
    container.invalidate(listenOutboxProvider);
    container.read(listenOutboxProvider);
    await settle();

    expect(repo.calls, <List<String>>[
      <String>['listen-2'],
    ]);
  });

  test('la cola de A no se envía con la sesión de B', () async {
    repo.script.add(_retry);
    outbox().enqueue(listen(1));
    await settle();
    repo.calls.clear();

    (container.read(sessionControllerProvider.notifier) as _FakeSession)
        .signInAs('user-b');
    await settle();

    expect(repo.calls, isEmpty);
    expect(outbox().pendingCount, 0);
    expect(await stored('user-a'), isEmpty);
  });

  test('una escucha emitida sin sesión no se guarda', () async {
    (container.read(sessionControllerProvider.notifier) as _FakeSession)
        .signInAs(null);
    await settle();

    outbox().enqueue(listen(1));
    await settle();

    expect(repo.calls, isEmpty);
    expect(outbox().pendingCount, 0);
  });

  test('500 escuchas serializadas caben en una sola entrada', () {
    final String json = jsonEncode(<Object?>[
      for (int n = 0; n < maxPendingListens; n++)
        PendingListen(
          clientListenId: '123e4567-e89b-42d3-a456-426614174000',
          trackId: '123e4567-e89b-42d3-a456-426614174001',
          startedAt: now,
          playedMs: 240000,
          durationMs: 600000,
          contextKind: 'album',
          contextId: '123e4567-e89b-42d3-a456-426614174002',
        ).toJson(),
    ]);
    // ignore: avoid_print
    print('500 listens JSON bytes: ${utf8.encode(json).length}');
    expect(utf8.encode(json).length, lessThan(200 * 1024));
  });

  test(
    'una entrega con recorded recarga historial y recientes una vez',
    () async {
      await settle();
      final int historyBefore = historyRepo.fetches;
      final int recentBefore = recentRepo.fetches;

      outbox().enqueue(listen(1));
      outbox().enqueue(listen(2));
      await settle();

      expect(historyRepo.fetches - historyBefore, 1);
      expect(recentRepo.fetches - recentBefore, 1);
    },
  );

  test('una entrega solo con duplicate no recarga nada', () async {
    await settle();
    final int historyBefore = historyRepo.fetches;
    final int recentBefore = recentRepo.fetches;

    repo.script.add(_all('duplicate'));
    outbox().enqueue(listen(1));
    await settle();

    expect(repo.calls.length, 1);
    expect(historyRepo.fetches, historyBefore);
    expect(recentRepo.fetches, recentBefore);
  });

  test(
    'un almacén que no contesta no bloquea los siguientes enqueue',
    () async {
      FlutterSecureStoragePlatform.instance = _HangingSecureStoragePlatform();
      addTearDown(
        () => FlutterSecureStorage.setMockInitialValues(<String, String>{}),
      );
      final ProviderContainer hanging = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(_FakeSession.new),
          listensRepositoryProvider.overrideWithValue(repo),
          historyRepositoryProvider.overrideWithValue(historyRepo),
          recentlyPlayedRepositoryProvider.overrideWithValue(recentRepo),
          listenClockProvider.overrideWithValue(() => now),
          listenRetryDelayProvider.overrideWithValue(
            (_) => const Duration(days: 1),
          ),
          listenOutboxStoreProvider.overrideWithValue(
            ListenOutboxStore(
              const FlutterSecureStorage(),
              const Duration(milliseconds: 20),
            ),
          ),
        ],
      );
      addTearDown(hanging.dispose);
      hanging.listen(historyControllerProvider, (_, _) {});
      hanging.listen(recentlyPlayedControllerProvider, (_, _) {});
      final ListenOutbox queue = hanging.read(listenOutboxProvider.notifier);

      queue.enqueue(listen(1));
      queue.enqueue(listen(2));
      queue.enqueue(listen(3));
      // Tiempo real: cada operación agota su plazo de 20 ms.
      await Future<void>.delayed(const Duration(milliseconds: 600));

      expect(
        repo.calls.expand((List<String> ids) => ids).toSet(),
        containsAll(<String>['listen-1', 'listen-2', 'listen-3']),
        reason: 'las tres escuchas llegan al servidor aunque el almacén calle',
      );
    },
  );
}
