// Pruebas de `RecentSearchesController` (M7 §3.1.2, D-148): carga al abrir
// sesion, `record` con su regla local, optimismo de `remove`/`clear` y vaciado
// al cerrar sesion.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/recent_searches_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/recent_searches_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_recent_searches_repository.dart';
import '../support/fake_token_store.dart';

const String _serverUrl = 'https://music.melora.io';

const List<RecentSearch> _seed = <RecentSearch>[
  RecentSearch(id: 'a', query: 'thunderstruck'),
  RecentSearch(id: 'b', query: 'back in black'),
];

ProviderContainer _container(FakeRecentSearchesRepository repository) {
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
      recentSearchesRepositoryProvider.overrideWithValue(repository),
    ],
  );
}

Future<void> _signIn(ProviderContainer container) async {
  final SessionController session = container.read(
    sessionControllerProvider.notifier,
  );
  await session.connect(_serverUrl);
  await session.signIn(
    username: 'joel',
    password: 'irrelevant',
    rememberDevice: true,
  );
  expect(
    container.read(sessionControllerProvider).phase,
    ConnectionPhase.authenticated,
  );
}

/// Sesion iniciada, controlador vivo y lista inicial ya cargada.
Future<ProviderContainer> _loaded(
  FakeRecentSearchesRepository repository,
) async {
  final ProviderContainer container = _container(repository);
  addTearDown(container.dispose);
  container.listen(recentSearchesControllerProvider, (_, _) {});
  await _signIn(container);
  await pumpEventQueue();
  return container;
}

RecentSearchesState _state(ProviderContainer container) =>
    container.read(recentSearchesControllerProvider);

RecentSearchesController _controller(ProviderContainer container) =>
    container.read(recentSearchesControllerProvider.notifier);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test('carga la lista al abrir sesion', () async {
    final FakeRecentSearchesRepository repository =
        FakeRecentSearchesRepository(initial: _seed);
    final ProviderContainer container = await _loaded(repository);
    expect(_state(container).items, _seed);
    expect(repository.calls, <String>['list']);
  });

  test('record reemplaza la lista con la que devuelve el servidor', () async {
    final FakeRecentSearchesRepository repository =
        FakeRecentSearchesRepository(initial: _seed);
    final ProviderContainer container = await _loaded(repository);
    await _controller(container).record('  Thunderstruck ');
    expect(repository.calls.last, 'record:Thunderstruck');
    expect(
      _state(container).items.map((RecentSearch item) => item.query),
      <String>['Thunderstruck', 'back in black'],
    );
  });

  group('record rechaza sin red', () {
    for (final (String label, String query) in <(String, String)>[
      ('vacia', ''),
      ('solo espacios', '   '),
      ('201 caracteres', 'a' * 201),
      (
        'URL de playlist de Spotify',
        'https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M',
      ),
    ]) {
      test(label, () async {
        final FakeRecentSearchesRepository repository =
            FakeRecentSearchesRepository(initial: _seed);
        final ProviderContainer container = await _loaded(repository);
        await _controller(container).record(query);
        expect(repository.calls, <String>['list']);
        expect(_state(container).items, _seed);
      });
    }

    test('200 caracteres si se graba', () async {
      final FakeRecentSearchesRepository repository =
          FakeRecentSearchesRepository();
      final ProviderContainer container = await _loaded(repository);
      await _controller(container).record('a' * 200);
      expect(repository.calls.last, 'record:${'a' * 200}');
    });
  });

  test('record que falla conserva la lista y expone el error', () async {
    final FakeRecentSearchesRepository repository =
        FakeRecentSearchesRepository(initial: _seed);
    final ProviderContainer container = await _loaded(repository);
    repository.failNext = true;
    await _controller(container).record('algo');
    expect(_state(container).items, _seed);
    expect(_state(container).error, CatalogErrorCode.network);
  });

  test('remove es optimista: la lista cambia antes de la respuesta', () async {
    final FakeRecentSearchesRepository repository =
        FakeRecentSearchesRepository(initial: _seed);
    final ProviderContainer container = await _loaded(repository);
    repository.gate = Completer<void>();
    final Future<void> pending = _controller(container).remove('a');
    expect(_state(container).items, <RecentSearch>[_seed[1]]);
    repository.gate!.complete();
    await pending;
    expect(_state(container).items, <RecentSearch>[_seed[1]]);
    expect(_state(container).error, isNull);
    expect(repository.calls.last, 'remove:a');
  });

  test(
    'remove que falla vuelve a la lista anterior y expone el error',
    () async {
      final FakeRecentSearchesRepository repository =
          FakeRecentSearchesRepository(initial: _seed);
      final ProviderContainer container = await _loaded(repository);
      repository.failNext = true;
      await _controller(container).remove('a');
      expect(_state(container).items, _seed);
      expect(_state(container).error, CatalogErrorCode.network);
    },
  );

  test('dos borrados solapados: si falla uno y sale bien el otro, manda el '
      'servidor y no la copia de ninguno', () async {
    final FakeRecentSearchesRepository repository =
        FakeRecentSearchesRepository(initial: _seed);
    final ProviderContainer container = await _loaded(repository);
    repository.failRemoveIds.add('a');
    repository.removeGates['a'] = Completer<void>();
    repository.removeGates['b'] = Completer<void>();

    final Future<void> removeA = _controller(container).remove('a');
    final Future<void> removeB = _controller(container).remove('b');
    expect(_state(container).items, isEmpty);
    repository.removeGates['b']!.complete();
    await removeB;
    repository.removeGates['a']!.complete();
    await removeA;

    expect(_state(container).items, <RecentSearch>[_seed[0]]);
    expect(_state(container).error, CatalogErrorCode.network);
  });

  test('falla el borrado y falla la lista: vuelve la copia anterior y se '
      'expone el error', () async {
    final FakeRecentSearchesRepository repository =
        FakeRecentSearchesRepository(initial: _seed);
    final ProviderContainer container = await _loaded(repository);
    repository.failList = true;

    repository.failNext = true;
    await _controller(container).remove('a');
    expect(_state(container).items, _seed);
    expect(_state(container).error, CatalogErrorCode.network);

    repository.failNext = true;
    await _controller(container).clear();
    expect(_state(container).items, _seed);
    expect(_state(container).error, CatalogErrorCode.network);
  });

  test('dos borrados solapados sin red: cada uno devuelve solo lo suyo', () async {
    final FakeRecentSearchesRepository repository =
        FakeRecentSearchesRepository(initial: _seed);
    final ProviderContainer container = await _loaded(repository);
    repository.failList = true;
    repository.failRemoveIds.addAll(<String>['a', 'b']);
    repository.removeGates['a'] = Completer<void>();
    repository.removeGates['b'] = Completer<void>();

    final Future<void> removeA = _controller(container).remove('a');
    final Future<void> removeB = _controller(container).remove('b');
    repository.removeGates['a']!.complete();
    await removeA;
    repository.removeGates['b']!.complete();
    await removeB;

    expect(
      _state(container).items.map((RecentSearch item) => item.id),
      unorderedEquals(<String>['a', 'b']),
    );
    expect(_state(container).error, CatalogErrorCode.network);
  });

  test('clear es optimista y se revierte si falla', () async {
    final FakeRecentSearchesRepository repository =
        FakeRecentSearchesRepository(initial: _seed);
    final ProviderContainer container = await _loaded(repository);

    repository.gate = Completer<void>();
    final Future<void> pending = _controller(container).clear();
    expect(_state(container).items, isEmpty);
    repository.gate!.complete();
    await pending;
    expect(_state(container).items, isEmpty);
    expect(repository.calls.last, 'clear');

    repository.items = List<RecentSearch>.of(_seed);
    repository.gate = null;
    await _controller(container).load();
    expect(_state(container).items, _seed);
    repository.failNext = true;
    await _controller(container).clear();
    expect(_state(container).items, _seed);
    expect(_state(container).error, CatalogErrorCode.network);
  });

  test('al cerrar sesion se vacia y una carga en vuelo no lo repone', () async {
    final FakeRecentSearchesRepository repository =
        FakeRecentSearchesRepository(initial: _seed);
    final ProviderContainer container = await _loaded(repository);
    expect(_state(container).items, _seed);

    repository.gate = Completer<void>();
    final Future<void> inFlight = _controller(container).load();
    await container.read(sessionControllerProvider.notifier).signOut();
    expect(_state(container).items, isEmpty);
    repository.gate!.complete();
    await inFlight;
    expect(_state(container).items, isEmpty);
  });
}
