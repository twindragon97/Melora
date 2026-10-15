// Pruebas de `SearchController` (M7 §3.1, D-146): espera al teclear, una
// respuesta vieja que nunca pisa a la nueva, chip y `external.status`.
// El tiempo es de `fakeAsync`: ninguna prueba espera de verdad.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/catalog_result.dart'
    show CatalogErrorCode;
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/search_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/external_download_controller.dart'
    show
        ExternalDownloadCompletions,
        externalDownloadCompletionsProvider,
        externalRefreshDelaySchedulerProvider;
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_search_repository.dart';
import '../support/fake_token_store.dart';
import '../support/manual_refresh_scheduler.dart';

ManualRefreshScheduler _refresh = ManualRefreshScheduler();

const String _serverUrl = 'https://music.melora.io';

Future<ProviderContainer> _signedInContainer(
  FakeSearchRepository repository,
) async {
  _refresh = ManualRefreshScheduler();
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
      externalRefreshDelaySchedulerProvider.overrideWithValue(_refresh.call),
      searchRepositoryProvider.overrideWithValue(repository),
    ],
  );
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
  return container;
}

/// Un repositorio cuyas respuestas se resuelven a mano, en el orden que la
/// prueba quiera. Devuelve el repositorio y los completers por consulta.
(FakeSearchRepository, Map<String, Completer<SearchResult>>) _manualRepo() {
  final Map<String, Completer<SearchResult>> pending =
      <String, Completer<SearchResult>>{};
  final FakeSearchRepository repository = FakeSearchRepository(({
    required String query,
    required SearchType type,
  }) {
    return pending
        .putIfAbsent('$query|${type.name}', Completer<SearchResult>.new)
        .future;
  });
  return (repository, pending);
}

void main() {
  testWidgets('espera al teclear: una sola consulta con el texto final', (
    WidgetTester tester,
  ) async {
    final FakeSearchRepository repository = FakeSearchRepository(
      ({required String query, required SearchType type}) async =>
          emptySearchResult(query, type: type),
    );
    final ProviderContainer container = await _signedInContainer(repository);
    addTearDown(container.dispose);
    final SearchController controller = container.read(
      searchControllerProvider.notifier,
    );

    controller.setQuery('t');
    await tester.pump(kSearchDebounce - const Duration(milliseconds: 1));
    controller.setQuery('thu');
    await tester.pump(kSearchDebounce - const Duration(milliseconds: 1));
    expect(repository.calls, isEmpty);
    expect(
      container.read(searchControllerProvider).status,
      SearchStatus.loading,
    );

    await tester.pump(const Duration(milliseconds: 1));
    await tester.pump();

    expect(repository.calls, <(String, SearchType)>[('thu', SearchType.all)]);
    expect(
      container.read(searchControllerProvider).status,
      SearchStatus.loaded,
    );
  });

  testWidgets('una respuesta vieja nunca pisa a la nueva', (
    WidgetTester tester,
  ) async {
    final (FakeSearchRepository repository, pending) = _manualRepo();
    final ProviderContainer container = await _signedInContainer(repository);
    addTearDown(container.dispose);
    final SearchController controller = container.read(
      searchControllerProvider.notifier,
    );

    controller.setQuery('a');
    await tester.pump(kSearchDebounce);
    controller.setQuery('ab');
    await tester.pump(kSearchDebounce);
    expect(repository.calls.length, 2);

    // La nueva llega primero y la vieja después.
    pending['ab|all']!.complete(emptySearchResult('ab'));
    await tester.pump();
    pending['a|all']!.complete(emptySearchResult('a'));
    await tester.pump();

    final SearchState state = container.read(searchControllerProvider);
    expect(state.status, SearchStatus.loaded);
    expect(state.response!.query, 'ab');
  });

  testWidgets('una respuesta en vuelo se descarta al vaciar el campo', (
    WidgetTester tester,
  ) async {
    final (FakeSearchRepository repository, pending) = _manualRepo();
    final ProviderContainer container = await _signedInContainer(repository);
    addTearDown(container.dispose);
    final SearchController controller = container.read(
      searchControllerProvider.notifier,
    );

    controller.setQuery('abc');
    await tester.pump(kSearchDebounce);
    controller.setQuery('   ');
    pending['abc|all']!.complete(emptySearchResult('abc'));
    await tester.pump();

    final SearchState state = container.read(searchControllerProvider);
    expect(state.status, SearchStatus.idle);
    expect(state.response, isNull);
  });

  testWidgets('vacío o de más de 200 caracteres no consulta; recorta q', (
    WidgetTester tester,
  ) async {
    final FakeSearchRepository repository = FakeSearchRepository(
      ({required String query, required SearchType type}) async =>
          emptySearchResult(query, type: type),
    );
    final ProviderContainer container = await _signedInContainer(repository);
    addTearDown(container.dispose);
    final SearchController controller = container.read(
      searchControllerProvider.notifier,
    );

    controller.setQuery('    ');
    await tester.pump(kSearchDebounce * 2);
    expect(repository.calls, isEmpty);

    controller.setQuery('x' * (kSearchMaxQueryLength + 1));
    await tester.pump(kSearchDebounce * 2);
    expect(repository.calls, isEmpty);
    expect(container.read(searchControllerProvider).isQueryTooLong, isTrue);

    // Exactamente 200 sí consulta; los espacios de los lados no cuentan.
    final String limit = 'y' * kSearchMaxQueryLength;
    controller.setQuery('  $limit  ');
    await tester.pump(kSearchDebounce);
    await tester.pump();
    expect(repository.calls, <(String, SearchType)>[(limit, SearchType.all)]);
  });

  testWidgets('el chip consulta enseguida con el tipo y lo guarda', (
    WidgetTester tester,
  ) async {
    final FakeSearchRepository repository = FakeSearchRepository(
      ({required String query, required SearchType type}) async =>
          emptySearchResult(query, type: type),
    );
    final ProviderContainer container = await _signedInContainer(repository);
    addTearDown(container.dispose);
    final SearchController controller = container.read(
      searchControllerProvider.notifier,
    );

    controller.setQuery('queen');
    await tester.pump(kSearchDebounce);
    await tester.pump();

    controller.setType(SearchType.artists);
    await tester.pump();

    expect(repository.calls.last, ('queen', SearchType.artists));
    final SearchState state = container.read(searchControllerProvider);
    expect(state.type, SearchType.artists);
    expect(state.response!.type, SearchType.artists);
  });

  testWidgets('expone external.status para que la pantalla diga que falta', (
    WidgetTester tester,
  ) async {
    final FakeSearchRepository repository = FakeSearchRepository(
      ({required String query, required SearchType type}) async =>
          emptySearchResult(query, externalStatus: ExternalStatus.rateLimited),
    );
    final ProviderContainer container = await _signedInContainer(repository);
    addTearDown(container.dispose);
    final SearchController controller = container.read(
      searchControllerProvider.notifier,
    );

    expect(container.read(searchControllerProvider).externalStatus, isNull);
    controller.setQuery('acdc');
    await tester.pump(kSearchDebounce);
    await tester.pump();
    expect(
      container.read(searchControllerProvider).externalStatus,
      ExternalStatus.rateLimited,
    );
  });

  testWidgets('un fallo deja status error sin respuesta', (
    WidgetTester tester,
  ) async {
    final FakeSearchRepository repository = FakeSearchRepository(
      ({required String query, required SearchType type}) async =>
          failingSearchResult(),
    );
    final ProviderContainer container = await _signedInContainer(repository);
    addTearDown(container.dispose);

    container.read(searchControllerProvider.notifier).setQuery('x');
    await tester.pump(kSearchDebounce);
    await tester.pump();
    final SearchState state = container.read(searchControllerProvider);
    expect(state.status, SearchStatus.error);
    expect(state.error, isNotNull);
    expect(state.response, isNull);
  });

  testWidgets('sin URL de servidor no se queda cargando: status error', (
    WidgetTester tester,
  ) async {
    final FakeSearchRepository repository = FakeSearchRepository(
      ({required String query, required SearchType type}) async =>
          emptySearchResult(query, type: type),
    );
    final ProviderContainer container = ProviderContainer(
      overrides: [searchRepositoryProvider.overrideWithValue(repository)],
    );
    addTearDown(container.dispose);
    expect(container.read(sessionControllerProvider).server, isNull);

    container.read(searchControllerProvider.notifier).setQuery('x');
    await tester.pump(kSearchDebounce);
    await tester.pump();

    final SearchState state = container.read(searchControllerProvider);
    expect(state.status, SearchStatus.error);
    expect(state.error, CatalogErrorCode.network);
    expect(repository.calls, isEmpty);
  });

  testWidgets('un error inesperado cierra el estado y no se traga', (
    WidgetTester tester,
  ) async {
    final FakeSearchRepository repository = FakeSearchRepository(
      ({required String query, required SearchType type}) async =>
          throw StateError('contrato roto'),
    );
    final ProviderContainer container = await _signedInContainer(repository);
    addTearDown(container.dispose);

    container.read(searchControllerProvider.notifier).setQuery('x');
    await tester.pump(kSearchDebounce);
    await tester.pump();

    final SearchState state = container.read(searchControllerProvider);
    expect(state.status, SearchStatus.error);
    expect(state.error, CatalogErrorCode.network);
    // Llega al manejador de errores de Flutter: no se oculta.
    expect(tester.takeException(), isA<StateError>());
  });

  testWidgets('un error inesperado de una consulta vieja no pisa a la nueva', (
    WidgetTester tester,
  ) async {
    final Completer<SearchResult> first = Completer<SearchResult>();
    final FakeSearchRepository repository = FakeSearchRepository(({
      required String query,
      required SearchType type,
    }) {
      return query == 'a'
          ? first.future
          : Future<SearchResult>.value(emptySearchResult(query, type: type));
    });
    final ProviderContainer container = await _signedInContainer(repository);
    addTearDown(container.dispose);
    final SearchController controller = container.read(
      searchControllerProvider.notifier,
    );

    controller.setQuery('a');
    await tester.pump(kSearchDebounce);
    controller.setQuery('ab');
    await tester.pump(kSearchDebounce);
    await tester.pump();
    first.completeError(StateError('tarde'));
    await tester.pump();

    expect(
      container.read(searchControllerProvider).status,
      SearchStatus.loaded,
    );
    expect(tester.takeException(), isA<StateError>());
  });

  group('descarga externa completada', () {
    testWidgets('vuelve a pedir la misma consulta y chip una sola vez, sin '
        'pasar por loading', (WidgetTester tester) async {
      final FakeSearchRepository repository = FakeSearchRepository(
        ({required String query, required SearchType type}) async =>
            emptySearchResult(query, type: type),
      );
      final ProviderContainer container = await _signedInContainer(repository);
      addTearDown(container.dispose);
      final SearchController controller = container.read(
        searchControllerProvider.notifier,
      );
      controller.setType(SearchType.songs);
      controller.setQuery('thu');
      await tester.pump(kSearchDebounce);
      await tester.pump();
      expect(repository.calls, <(String, SearchType)>[
        ('thu', SearchType.songs),
      ]);

      final List<SearchStatus> statuses = <SearchStatus>[];
      container.listen<SearchState>(
        searchControllerProvider,
        (SearchState? previous, SearchState next) => statuses.add(next.status),
      );
      container.read(externalDownloadCompletionsProvider.notifier).increment();
      _refresh.elapse();
      await tester.pump();

      expect(repository.calls, <(String, SearchType)>[
        ('thu', SearchType.songs),
        ('thu', SearchType.songs),
      ]);
      expect(statuses, isNot(contains(SearchStatus.loading)));
      expect(container.read(searchControllerProvider).query, 'thu');
      expect(container.read(searchControllerProvider).type, SearchType.songs);
    });

    testWidgets('si la recarga falla, la lista se queda como estaba', (
      WidgetTester tester,
    ) async {
      int calls = 0;
      final FakeSearchRepository repository = FakeSearchRepository(({
        required String query,
        required SearchType type,
      }) async {
        calls++;
        return calls == 1
            ? emptySearchResult(query, type: type)
            : const SearchFailure(CatalogErrorCode.network);
      });
      final ProviderContainer container = await _signedInContainer(repository);
      addTearDown(container.dispose);
      container.read(searchControllerProvider.notifier).setQuery('thu');
      await tester.pump(kSearchDebounce);
      await tester.pump();
      final SearchResponse? before = container
          .read(searchControllerProvider)
          .response;

      container.read(externalDownloadCompletionsProvider.notifier).increment();
      _refresh.elapse();
      await tester.pump();

      expect(calls, 2);
      final SearchState state = container.read(searchControllerProvider);
      expect(state.status, SearchStatus.loaded);
      expect(state.response, same(before));
    });

    testWidgets('sin descarga completada no hay recarga', (
      WidgetTester tester,
    ) async {
      final FakeSearchRepository repository = FakeSearchRepository(
        ({required String query, required SearchType type}) async =>
            emptySearchResult(query, type: type),
      );
      final ProviderContainer container = await _signedInContainer(repository);
      addTearDown(container.dispose);
      container.read(searchControllerProvider.notifier).setQuery('thu');
      await tester.pump(kSearchDebounce);
      await tester.pump(const Duration(seconds: 30));

      expect(repository.calls.length, 1);
    });
    testWidgets('una recarga con rate_limited deja la lista anterior', (
      WidgetTester tester,
    ) async {
      int calls = 0;
      final FakeSearchRepository repository = FakeSearchRepository(({
        required String query,
        required SearchType type,
      }) async {
        calls++;
        return emptySearchResult(
          query,
          type: type,
          externalStatus: calls == 1
              ? ExternalStatus.ok
              : ExternalStatus.rateLimited,
        );
      });
      final ProviderContainer container = await _signedInContainer(repository);
      addTearDown(container.dispose);
      container.read(searchControllerProvider.notifier).setQuery('thu');
      await tester.pump(kSearchDebounce);
      await tester.pump();
      final SearchResponse? before = container
          .read(searchControllerProvider)
          .response;

      container.read(externalDownloadCompletionsProvider.notifier).increment();
      _refresh.elapse();
      await tester.pump();

      expect(calls, 2);
      expect(container.read(searchControllerProvider).response, same(before));
    });

    testWidgets('una respuesta de una recarga anterior no pisa a la última', (
      WidgetTester tester,
    ) async {
      final List<Completer<SearchResult>> pending = <Completer<SearchResult>>[];
      int calls = 0;
      final FakeSearchRepository repository = FakeSearchRepository(({
        required String query,
        required SearchType type,
      }) {
        calls++;
        if (calls == 1) {
          return Future<SearchResult>.value(emptySearchResult(query));
        }
        final Completer<SearchResult> completer = Completer<SearchResult>();
        pending.add(completer);
        return completer.future;
      });
      final ProviderContainer container = await _signedInContainer(repository);
      addTearDown(container.dispose);
      container.read(searchControllerProvider.notifier).setQuery('thu');
      await tester.pump(kSearchDebounce);
      await tester.pump();
      final ExternalDownloadCompletions completions = container.read(
        externalDownloadCompletionsProvider.notifier,
      );
      completions.increment();
      _refresh.elapse();
      completions.increment();
      _refresh.elapse();
      await tester.pump();
      expect(pending.length, 2);

      pending[1].complete(emptySearchResult('newest'));
      await tester.pump();
      pending[0].complete(emptySearchResult('older'));
      await tester.pump();

      expect(container.read(searchControllerProvider).response!.query, 'newest');
    });
  });
}
