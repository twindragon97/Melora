// Intro graba la busqueda aunque la respuesta aun no haya llegado (M7 §3.1.2,
// hallazgo M1 de la revision). El tiempo es de `testWidgets`: nada espera de
// verdad. La barra de titulo de escritorio llama al mismo
// `submitCurrentSearch`, asi que esta logica cubre ambos shells.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/recent_searches_repository.dart';
import 'package:melora_client/data/api/search_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/recent_searches_controller.dart';
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_recent_searches_repository.dart';
import '../support/fake_search_repository.dart';
import '../support/fake_token_store.dart';
import '../support/search_screen_fixtures.dart';

const String _serverUrl = 'https://music.melora.io';

class _Harness {
  _Harness(this.container, this.recent, this.search, this.pending);

  final ProviderContainer container;
  final FakeRecentSearchesRepository recent;
  final FakeSearchRepository search;
  final Map<String, Completer<SearchResult>> pending;

  SearchController get searchController =>
      container.read(searchControllerProvider.notifier);
  RecentSearchesController get recentController =>
      container.read(recentSearchesControllerProvider.notifier);
}

Future<_Harness> _harness(WidgetTester tester) async {
  final Map<String, Completer<SearchResult>> pending =
      <String, Completer<SearchResult>>{};
  final FakeSearchRepository search = FakeSearchRepository(
    ({required String query, required SearchType type}) => pending
        .putIfAbsent('$query|${type.name}', Completer<SearchResult>.new)
        .future,
  );
  final FakeRecentSearchesRepository recent = FakeRecentSearchesRepository();
  final ProviderContainer container = ProviderContainer(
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
      searchRepositoryProvider.overrideWithValue(search),
      // Buscar construye el controlador de guardados (adopta los likes de las
      // filas): sin doble pediría el resumen por la red real.
      librarySavesRepositoryProvider.overrideWithValue(
        FakeLibrarySavesRepository(),
      ),
      recentSearchesRepositoryProvider.overrideWithValue(recent),
    ],
  );
  addTearDown(container.dispose);
  container.listen(recentSearchesControllerProvider, (_, _) {});
  container.listen(searchControllerProvider, (_, _) {});
  final SessionController session = container.read(
    sessionControllerProvider.notifier,
  );
  await session.connect(_serverUrl);
  await session.signIn(
    username: 'joel',
    password: 'irrelevant',
    rememberDevice: true,
  );
  await tester.pump();
  recent.calls.clear();
  return _Harness(container, recent, search, pending);
}

SearchResult _withRows() => SearchSuccess(searchResponseFixture());

void main() {
  testWidgets('Intro antes de que venza la espera: adelanta y graba una vez', (
    WidgetTester tester,
  ) async {
    final _Harness h = await _harness(tester);
    h.searchController.setQuery('thunderstruck');
    await tester.pump(const Duration(milliseconds: 100));
    expect(h.search.calls, isEmpty);

    await h.recentController.submitCurrentSearch();
    await tester.pump();
    expect(h.search.calls.length, 1, reason: 'Intro adelanta la consulta');
    expect(h.recent.calls, isEmpty, reason: 'aun no hay respuesta');

    h.pending['thunderstruck|all']!.complete(_withRows());
    await tester.pump();
    await tester.pump();
    await tester.pump(kSearchDebounce * 2);

    expect(h.recent.calls, <String>['record:thunderstruck']);
    expect(
      h.search.calls.length,
      1,
      reason: 'el debounce no consulta de nuevo',
    );
  });

  testWidgets('Intro con la consulta en vuelo: graba al llegar', (
    WidgetTester tester,
  ) async {
    final _Harness h = await _harness(tester);
    h.searchController.setQuery('thunderstruck');
    await tester.pump(kSearchDebounce);
    expect(h.search.calls.length, 1);

    await h.recentController.submitCurrentSearch();
    expect(h.recent.calls, isEmpty);
    expect(h.search.calls.length, 1, reason: 'no lanza otra consulta');

    h.pending['thunderstruck|all']!.complete(_withRows());
    await tester.pump();
    await tester.pump();

    expect(h.recent.calls, <String>['record:thunderstruck']);
  });

  testWidgets('Intro y luego teclear otra cosa: no graba la primera', (
    WidgetTester tester,
  ) async {
    final _Harness h = await _harness(tester);
    h.searchController.setQuery('thunderstruck');
    await tester.pump(kSearchDebounce);
    await h.recentController.submitCurrentSearch();

    h.searchController.setQuery('thunderstruck live');
    h.pending['thunderstruck|all']!.complete(_withRows());
    await tester.pump();
    await tester.pump();
    await tester.pump(kSearchDebounce);
    h.pending['thunderstruck live|all']!.complete(_withRows());
    await tester.pump();
    await tester.pump();

    expect(h.recent.calls, isEmpty);
  });

  testWidgets('Intro y luego cambiar de chip: no graba', (
    WidgetTester tester,
  ) async {
    final _Harness h = await _harness(tester);
    h.searchController.setQuery('thunderstruck');
    await tester.pump(kSearchDebounce);
    await h.recentController.submitCurrentSearch();

    h.searchController.setType(SearchType.songs);
    h.pending['thunderstruck|all']!.complete(_withRows());
    await tester.pump();
    h.pending['thunderstruck|songs']!.complete(_withRows());
    await tester.pump();
    await tester.pump();

    expect(h.recent.calls, isEmpty);
  });

  testWidgets('Intro y la respuesta llega vacia: no graba', (
    WidgetTester tester,
  ) async {
    final _Harness h = await _harness(tester);
    h.searchController.setQuery('zzz');
    await h.recentController.submitCurrentSearch();
    await tester.pump();

    h.pending['zzz|all']!.complete(emptySearchResult('zzz'));
    await tester.pump();
    await tester.pump();

    expect(h.recent.calls, isEmpty);
  });

  testWidgets('Intro con la busqueda ya cargada: graba enseguida', (
    WidgetTester tester,
  ) async {
    final _Harness h = await _harness(tester);
    h.searchController.setQuery('thunderstruck');
    await tester.pump(kSearchDebounce);
    h.pending['thunderstruck|all']!.complete(_withRows());
    await tester.pump();
    await tester.pump();
    expect(
      h.container.read(searchControllerProvider).status,
      SearchStatus.loaded,
    );

    await h.recentController.submitCurrentSearch();
    await tester.pump();

    expect(h.recent.calls, <String>['record:thunderstruck']);
  });
}
