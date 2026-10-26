// Pruebas del historial real (M8 C5, `m8-library.md` §2.4.1): agrupación por
// día local con reloj y zona inyectados, y paginación por cursor del
// controlador.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/history_repository.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/history_entry.dart';
import 'package:melora_client/state/history_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';
import '../support/search_screen_fixtures.dart';

const String _serverUrl = 'https://music.melora.io';

TrackListItemResponse _row(String listenId) {
  final Map<String, dynamic> json = localTrackRowFixture();
  json['item_id'] = listenId;
  return TrackListItemResponse.fromJson(json);
}

HistoryItemResponse _response(String listenId, DateTime playedAt) {
  return HistoryItemResponse(
    listenId: listenId,
    playedAt: playedAt.toUtc(),
    row: _row(listenId),
  );
}

HistoryEntry _entry(String listenId, DateTime playedAt) {
  return HistoryEntry(
    listenId: listenId,
    playedAt: playedAt.toUtc(),
    item: trackListItemFromResponse(_row(listenId)),
  );
}

HistoryPageResponse _page(List<String> ids, {String? next}) {
  final DateTime base = DateTime.utc(2026, 10, 16, 12);
  return HistoryPageResponse(
    items: <HistoryItemResponse>[
      for (int i = 0; i < ids.length; i++)
        _response(ids[i], base.subtract(Duration(minutes: i))),
    ],
    nextCursor: next,
  );
}

class _FakeHistoryRepository implements HistoryRepository {
  /// Página por cursor de entrada (`null` = la primera).
  final Map<String?, HistoryPageResponse> pages =
      <String?, HistoryPageResponse>{};
  final List<String?> cursors = <String?>[];
  CatalogErrorCode? failWith;
  Completer<void>? gate;

  @override
  Future<HistoryResult> fetchPage({
    required String baseUrl,
    String? cursor,
  }) async {
    cursors.add(cursor);
    final Completer<void>? pending = gate;
    if (pending != null) {
      await pending.future;
    }
    final CatalogErrorCode? code = failWith;
    if (code != null) {
      return HistoryFailure(code);
    }
    return HistorySuccess(
      pages[cursor] ??
          const HistoryPageResponse(
            items: <HistoryItemResponse>[],
            nextCursor: null,
          ),
    );
  }
}

ProviderContainer _container(_FakeHistoryRepository repository) {
  return ProviderContainer(
    overrides: [
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(
          (_) async => HandshakeResult.success(buildHandshakeResponse()),
        ),
      ),
      authRepositoryProvider.overrideWithValue(
        FakeAuthRepository(
          ({
            required String baseUrl,
            required String username,
            required String password,
            required bool rememberDevice,
            String? deviceName,
            String? platform,
            String? deviceId,
          }) async => LoginSuccess(buildLoginResponse()),
          bootstrapHandler: ({required String baseUrl}) async =>
              BootstrapSuccess(buildBootstrapResponse()),
        ),
      ),
      tokenStoreProvider.overrideWithValue(FakeTokenStore()),
      historyRepositoryProvider.overrideWithValue(repository),
    ],
  );
}

Future<ProviderContainer> _loaded(_FakeHistoryRepository repository) async {
  final ProviderContainer container = _container(repository);
  addTearDown(container.dispose);
  container.listen(historyControllerProvider, (_, _) {});
  final SessionController session = container.read(
    sessionControllerProvider.notifier,
  );
  await session.connect(_serverUrl);
  await session.signIn(
    username: 'joel',
    password: 'irrelevant',
    rememberDevice: true,
  );
  await pumpEventQueue();
  return container;
}

HistoryState _state(ProviderContainer container) =>
    container.read(historyControllerProvider);

HistoryController _controller(ProviderContainer container) =>
    container.read(historyControllerProvider.notifier);

List<String> _ids(ProviderContainer container) => _state(
  container,
).entries.map((HistoryEntry entry) => entry.listenId).toList();

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  group('groupHistoryByLocalDay', () {
    // Zona simulada UTC+2 sin depender de la máquina que corre las pruebas.
    DateTime plusTwo(DateTime instant) =>
        instant.toUtc().add(const Duration(hours: 2));

    // Miércoles 2026-10-14, 01:00 local (= martes 13, 23:00Z). En UTC sería
    // todavía martes: el caso que el mock agrupaba mal.
    final DateTime wednesday = DateTime.utc(2026, 10, 13, 23);

    List<HistoryGroup> group(List<DateTime> playedAt, {DateTime? now}) {
      return groupHistoryByLocalDay(
        <HistoryEntry>[
          for (int i = 0; i < playedAt.length; i++) _entry('l$i', playedAt[i]),
        ],
        now: now ?? wednesday,
        toLocal: plusTwo,
      );
    }

    test('23:30 local de ayer cae en Yesterday, no en Today', () {
      // Martes 13, 23:30 local = 21:30Z. Por UTC el día sería el 13, el mismo
      // que el "hoy" UTC de now, y caería en Today.
      expect(
        group(<DateTime>[DateTime.utc(2026, 10, 13, 21, 30)]).single.kind,
        HistoryGroupKind.yesterday,
      );
      // 00:30 local de hoy = 22:30Z del 13: ya es Today.
      expect(
        group(<DateTime>[DateTime.utc(2026, 10, 13, 22, 30)]).single.kind,
        HistoryGroupKind.today,
      );
    });

    test(
      'límite de semana: lunes es Earlier this week, domingo ya es fecha',
      () {
        final List<HistoryGroup> groups = group(<DateTime>[
          DateTime.utc(2026, 10, 13, 21, 30), // martes 13 local: Yesterday
          DateTime.utc(2026, 10, 12, 10), // lunes 12: Earlier this week
          DateTime.utc(2026, 10, 11, 10), // domingo 11: semana anterior
        ]);
        expect(groups.map((HistoryGroup g) => g.kind), <HistoryGroupKind>[
          HistoryGroupKind.yesterday,
          HistoryGroupKind.earlierThisWeek,
          HistoryGroupKind.date,
        ]);
        expect(groups.last.day, DateTime.utc(2026, 10, 11));
      },
    );

    test(
      'un lunes, ayer (domingo) es Yesterday y no hay Earlier this week',
      () {
        final DateTime monday = DateTime.utc(2026, 10, 12, 10);
        final List<HistoryGroup> groups = group(<DateTime>[
          DateTime.utc(2026, 10, 12, 9), // hoy
          DateTime.utc(2026, 10, 11, 9), // domingo
          DateTime.utc(2026, 10, 10, 9), // sábado
        ], now: monday);
        expect(groups.map((HistoryGroup g) => g.kind), <HistoryGroupKind>[
          HistoryGroupKind.today,
          HistoryGroupKind.yesterday,
          HistoryGroupKind.date,
        ]);
      },
    );

    test('lo anterior a la semana: un grupo por día', () {
      final List<HistoryGroup> groups = group(<DateTime>[
        DateTime.utc(2026, 10, 8, 20),
        DateTime.utc(2026, 10, 8, 9),
        DateTime.utc(2026, 10, 7, 9),
      ]);
      expect(groups.map((HistoryGroup g) => g.entries.length), <int>[2, 1]);
      expect(groups.first.day, DateTime.utc(2026, 10, 8));
    });

    test('varios días de Earlier this week caen en un solo grupo', () {
      // Jueves 15 local; lunes 12 y martes 13 son de la misma semana.
      final List<HistoryGroup> groups = group(<DateTime>[
        DateTime.utc(2026, 10, 14, 9), // miércoles: Yesterday
        DateTime.utc(2026, 10, 13, 9), // martes
        DateTime.utc(2026, 10, 12, 9), // lunes
      ], now: DateTime.utc(2026, 10, 15, 10));
      expect(groups.map((HistoryGroup g) => g.kind), <HistoryGroupKind>[
        HistoryGroupKind.yesterday,
        HistoryGroupKind.earlierThisWeek,
      ]);
      expect(groups[1].entries, hasLength(2));
    });
  });

  group('HistoryController', () {
    test('carga la primera página al abrir sesión', () async {
      final _FakeHistoryRepository repository = _FakeHistoryRepository()
        ..pages[null] = _page(<String>['a', 'b'], next: 'c1');
      final ProviderContainer container = await _loaded(repository);
      expect(_ids(container), <String>['a', 'b']);
      expect(_state(container).hasMore, isTrue);
      expect(_state(container).hasLoaded, isTrue);
      expect(repository.cursors, <String?>[null]);
    });

    test('loadMore concatena sin duplicar y cursor nulo es el fin', () async {
      final _FakeHistoryRepository repository = _FakeHistoryRepository()
        ..pages[null] = _page(<String>['a', 'b'], next: 'c1')
        ..pages['c1'] = _page(<String>['b', 'c']);
      final ProviderContainer container = await _loaded(repository);
      await _controller(container).loadMore();
      expect(_ids(container), <String>['a', 'b', 'c']);
      expect(repository.cursors, <String?>[null, 'c1']);
      expect(_state(container).hasMore, isFalse);

      await _controller(container).loadMore();
      expect(repository.cursors, hasLength(2));
    });

    test('un error deja lo cargado y se puede reintentar', () async {
      final _FakeHistoryRepository repository = _FakeHistoryRepository()
        ..pages[null] = _page(<String>['a'], next: 'c1')
        ..pages['c1'] = _page(<String>['b']);
      final ProviderContainer container = await _loaded(repository);

      repository.failWith = CatalogErrorCode.network;
      await _controller(container).loadMore();
      expect(_ids(container), <String>['a']);
      expect(_state(container).error, CatalogErrorCode.network);
      expect(_state(container).isLoading, isFalse);
      expect(_state(container).nextCursor, 'c1');

      await _controller(container).reload();
      expect(_ids(container), <String>['a']);
      expect(_state(container).error, CatalogErrorCode.network);

      repository.failWith = null;
      await _controller(container).loadMore();
      expect(_ids(container), <String>['a', 'b']);
      expect(_state(container).error, isNull);
    });

    test('reload sustituye lo cargado por la primera página', () async {
      final _FakeHistoryRepository repository = _FakeHistoryRepository()
        ..pages[null] = _page(<String>['a'], next: 'c1')
        ..pages['c1'] = _page(<String>['b']);
      final ProviderContainer container = await _loaded(repository);
      await _controller(container).loadMore();
      repository.pages[null] = _page(<String>['n', 'a']);
      await _controller(container).reload();
      expect(_ids(container), <String>['n', 'a']);
      expect(_state(container).hasMore, isFalse);
    });

    test('cerrar sesión lo vacía y una carga en vuelo no lo repone', () async {
      final _FakeHistoryRepository repository = _FakeHistoryRepository()
        ..pages[null] = _page(<String>['a'], next: 'c1')
        ..pages['c1'] = _page(<String>['b']);
      final ProviderContainer container = await _loaded(repository);
      expect(_ids(container), <String>['a']);

      repository.gate = Completer<void>();
      final Future<void> inFlight = _controller(container).loadMore();
      await container.read(sessionControllerProvider.notifier).signOut();
      expect(_state(container).entries, isEmpty);
      expect(_state(container).hasLoaded, isFalse);
      repository.gate!.complete();
      await inFlight;
      expect(_state(container).entries, isEmpty);
      expect(_state(container).hasMore, isFalse);
    });
  });
}
