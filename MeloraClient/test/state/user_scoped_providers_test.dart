// Estado que depende del usuario (M14 CF3): al cambiar de usuario no puede
// quedar nada del anterior, ni claves en vuelo ni páginas con su `active_bulk`.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/downloads/download_row_support.dart';
import 'package:melora_client/state/external_download_controller.dart'
    show
        externalDownloadCompletionsProvider,
        externalRefreshDelaySchedulerProvider;
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/manual_refresh_scheduler.dart';

User _user(String id) => User(
  id: id,
  username: id,
  displayName: id,
  email: '$id@melora.test',
  role: Role.listener,
  permissions: const <Permission>{},
  avatarArtworkId: null,
  memberSince: DateTime.utc(2026, 1, 1),
  trackCount: 0,
);

class _Session extends SessionController {
  User? _current = _user('a');

  void changeUser(User? user) {
    _current = user;
    state = build();
  }

  @override
  SessionState build() => SessionState(
    phase: ConnectionPhase.authenticated,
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
    user: _current,
    permissions: const <Permission>{},
    rememberDevice: false,
    activeSessions: const <Session>[],
  );
}

/// Cambia de usuario justo cuando el servidor contesta una recarga.
class _SwitchingUserRepository extends FakeExternalPageRepository {
  void Function()? onGenre;

  @override
  Future<ExternalPageResult<ExternalGenrePage>> genre({
    required String baseUrl,
    required String genre,
  }) async {
    final ExternalPageResult<ExternalGenrePage> result = await super.genre(
      baseUrl: baseUrl,
      genre: genre,
    );
    final void Function()? hook = onGenre;
    onGenre = null;
    hook?.call();
    return result;
  }
}

ExternalPageSuccess<ExternalGenrePage> _okPage(String name) =>
    ExternalPageSuccess<ExternalGenrePage>(
      ExternalGenrePage(
        genre: name,
        tracks: const <ExternalPageTrack>[],
        externalStatus: ExternalStatus.ok,
      ),
    );

void main() {
  test('un cambio de usuario vacía las claves de acciones en vuelo', () {
    final ProviderContainer container = ProviderContainer(
      overrides: [sessionControllerProvider.overrideWith(_Session.new)],
    );
    addTearDown(container.dispose);
    container.listen(downloadRowActionsInFlightProvider, (_, _) {});

    container.read(downloadRowActionsInFlightProvider.notifier).begin('job-1');
    expect(container.read(downloadRowActionsInFlightProvider), <String>{
      'job-1',
    });

    (container.read(sessionControllerProvider.notifier) as _Session).changeUser(
      _user('b'),
    );

    expect(container.read(downloadRowActionsInFlightProvider), isEmpty);
  });

  test('la recarga que termina al cambiar de usuario no se entrega al nuevo, '
      'que pide la suya', () async {
    final _SwitchingUserRepository repository = _SwitchingUserRepository()
      ..genreResult = _okPage('de A');
    final ManualRefreshScheduler refresh = ManualRefreshScheduler();
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(_Session.new),
        externalPageRepositoryProvider.overrideWithValue(repository),
        externalRefreshDelaySchedulerProvider.overrideWithValue(refresh.call),
      ],
    );
    addTearDown(container.dispose);
    final _Session session =
        container.read(sessionControllerProvider.notifier) as _Session;
    final ProviderSubscription<
      AsyncValue<ExternalPageResult<ExternalGenrePage>>
    >
    subscription = container.listen(
      externalGenrePageProvider('rock'),
      (_, _) {},
    );
    addTearDown(subscription.close);
    await container.read(externalGenrePageProvider('rock').future);

    repository.genreResult = _okPage('recarga de A');
    repository.onGenre = () {
      repository.genreResult = _okPage('de B');
      session.changeUser(_user('b'));
    };
    container.read(externalDownloadCompletionsProvider.notifier).increment();
    refresh.elapse();
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);
    final ExternalPageResult<ExternalGenrePage> forB = await container.read(
      externalGenrePageProvider('rock').future,
    );

    expect(
      (forB as ExternalPageSuccess<ExternalGenrePage>).page.genre,
      'de B',
    );
  });

  test('un cambio de usuario vacía el álbum del catálogo', () async {
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(_Session.new),
        catalogRepositoryProvider.overrideWithValue(
          FakeCatalogRepository(
            getAlbumHandler:
                ({required String baseUrl, required String albumId}) async =>
                    AlbumDetailSuccess(buildAlbumDetailResponse(id: albumId)),
          ),
        ),
      ],
    );
    addTearDown(container.dispose);
    container.listen(serverCatalogControllerProvider, (_, _) {});
    final ServerCatalogController catalog = container.read(
      serverCatalogControllerProvider.notifier,
    );
    await catalog.loadAlbum('album-1');
    expect(
      container.read(serverCatalogControllerProvider).albumDetailAlbum,
      isNotNull,
    );

    (container.read(sessionControllerProvider.notifier) as _Session).changeUser(
      _user('b'),
    );

    final ServerCatalogState after = container.read(
      serverCatalogControllerProvider,
    );
    expect(after.albumDetailAlbum, isNull);
    expect(after.albumDetailTrackList, isNull);
    expect(catalog.requestedAlbumId, isNull);
  });

  test('el end de otro usuario no libera la clave idéntica del nuevo', () {
    final ProviderContainer container = ProviderContainer(
      overrides: [sessionControllerProvider.overrideWith(_Session.new)],
    );
    addTearDown(container.dispose);
    container.listen(downloadRowActionsInFlightProvider, (_, _) {});
    final DownloadRowActionsInFlight inFlight = container.read(
      downloadRowActionsInFlightProvider.notifier,
    );

    final int? tokenOfA = inFlight.begin('job-1');
    (container.read(sessionControllerProvider.notifier) as _Session).changeUser(
      _user('b'),
    );
    final int? tokenOfB = inFlight.begin('job-1');
    inFlight.end('job-1', tokenOfA!);

    expect(container.read(downloadRowActionsInFlightProvider), <String>{
      'job-1',
    });
    inFlight.end('job-1', tokenOfB!);
    expect(container.read(downloadRowActionsInFlightProvider), isEmpty);
  });

  test(
    'la página del álbum externo se pide de nuevo para el usuario nuevo',
    () async {
      final FakeExternalPageRepository repository = FakeExternalPageRepository(
        albumResult: const ExternalPageFailure<ExternalAlbumPage>(
          ExternalPageError.network,
        ),
      );
      final ProviderContainer container = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(_Session.new),
          externalPageRepositoryProvider.overrideWithValue(repository),
        ],
      );
      addTearDown(container.dispose);
      container.listen(externalAlbumPageProvider('MPREb_x'), (_, _) {});

      final ExternalPageResult<ExternalAlbumPage> first = await container.read(
        externalAlbumPageProvider('MPREb_x').future,
      );
      expect(first, isA<ExternalPageFailure<ExternalAlbumPage>>());

      repository.albumResult = const ExternalPageFailure<ExternalAlbumPage>(
        ExternalPageError.notFound,
      );
      (container.read(sessionControllerProvider.notifier) as _Session)
          .changeUser(_user('b'));
      final ExternalPageResult<ExternalAlbumPage> second = await container.read(
        externalAlbumPageProvider('MPREb_x').future,
      );

      expect(repository.albumCalls, <String>['MPREb_x', 'MPREb_x']);
      expect(
        (second as ExternalPageFailure<ExternalAlbumPage>).error,
        ExternalPageError.notFound,
      );
    },
  );
}
