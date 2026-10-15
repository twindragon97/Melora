// Proveedores de las páginas externas (M7 §3.1.1): piden al repositorio con
// el `browse_id` de la familia y la URL del servidor de la sesión.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/external_download_controller.dart'
    show externalDownloadCompletionsProvider;
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

const String _artistId = 'UCaaaaaaaaaaaaaaaaaaaaaa';

ProviderContainer _container(FakeExternalPageRepository repository) {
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
      externalPageRepositoryProvider.overrideWithValue(repository),
    ],
  );
}

void main() {
  test('sin sesión no pregunta al repositorio y falla como network', () async {
    final FakeExternalPageRepository repository = FakeExternalPageRepository();
    final ProviderContainer container = _container(repository);
    addTearDown(container.dispose);

    final ExternalPageResult<ExternalArtistPage> result = await container.read(
      externalArtistPageProvider(_artistId).future,
    );

    expect(
      (result as ExternalPageFailure<ExternalArtistPage>).error,
      ExternalPageError.network,
    );
    expect(repository.artistCalls, isEmpty);
  });

  test('con sesión pide el browse_id de la familia', () async {
    final FakeExternalPageRepository repository = FakeExternalPageRepository(
      artistResult: const ExternalPageFailure<ExternalArtistPage>(
        ExternalPageError.notFound,
      ),
      albumResult: const ExternalPageFailure<ExternalAlbumPage>(
        ExternalPageError.notFound,
      ),
    );
    final ProviderContainer container = _container(repository);
    addTearDown(container.dispose);
    final SessionController session = container.read(
      sessionControllerProvider.notifier,
    );
    await session.connect('https://music.melora.io');
    await session.signIn(
      username: 'joel',
      password: 'irrelevant',
      rememberDevice: true,
    );

    final ExternalPageResult<ExternalArtistPage> artist = await container.read(
      externalArtistPageProvider(_artistId).future,
    );
    final ExternalPageResult<ExternalAlbumPage> album = await container.read(
      externalAlbumPageProvider('MPREb_x').future,
    );

    expect(
      (artist as ExternalPageFailure<ExternalArtistPage>).error,
      ExternalPageError.notFound,
    );
    expect(album, isA<ExternalPageFailure<ExternalAlbumPage>>());
    expect(repository.artistCalls, <String>[_artistId]);
    expect(repository.albumCalls, <String>['MPREb_x']);
  });

  group('descarga externa completada', () {
    const ExternalPageResult<ExternalGenrePage> page =
        ExternalPageSuccess<ExternalGenrePage>(
          ExternalGenrePage(
            genre: 'rock',
            tracks: <ExternalPageTrack>[],
            externalStatus: ExternalStatus.ok,
          ),
        );

    Future<ProviderContainer> signedIn(
      FakeExternalPageRepository repository,
    ) async {
      final ProviderContainer container = _container(repository);
      addTearDown(container.dispose);
      await container
          .read(sessionControllerProvider.notifier)
          .connect('https://music.melora.io');
      await container
          .read(sessionControllerProvider.notifier)
          .signIn(
            username: 'joel',
            password: 'irrelevant',
            rememberDevice: true,
          );
      return container;
    }

    test('la página abierta se vuelve a pedir una vez y llega sin pasar por '
        'carga', () async {
      final FakeExternalPageRepository repository = FakeExternalPageRepository(
        genreResult: page,
      );
      final ProviderContainer container = await signedIn(repository);
      final ProviderSubscription<
        AsyncValue<ExternalPageResult<ExternalGenrePage>>
      >
      subscription = container.listen(
        externalGenrePageProvider('rock'),
        (_, _) {},
      );
      addTearDown(subscription.close);
      await container.read(externalGenrePageProvider('rock').future);
      expect(repository.genreCalls, <String>['rock']);

      const ExternalPageResult<ExternalGenrePage> newer =
          ExternalPageSuccess<ExternalGenrePage>(
            ExternalGenrePage(
              genre: 'rock-b',
              tracks: <ExternalPageTrack>[],
              externalStatus: ExternalStatus.ok,
            ),
          );
      repository.genreResult = newer;
      container.read(externalDownloadCompletionsProvider.notifier).increment();
      await Future<void>.delayed(Duration.zero);
      await Future<void>.delayed(Duration.zero);

      expect(repository.genreCalls, <String>['rock', 'rock']);
      expect(subscription.read().value, same(newer));
      expect(subscription.read().isLoading, isFalse);
    });

    test('si la recarga falla, se queda la página que había', () async {
      final FakeExternalPageRepository repository = FakeExternalPageRepository(
        genreResult: page,
      );
      final ProviderContainer container = await signedIn(repository);
      final ProviderSubscription<
        AsyncValue<ExternalPageResult<ExternalGenrePage>>
      >
      subscription = container.listen(
        externalGenrePageProvider('rock'),
        (_, _) {},
      );
      addTearDown(subscription.close);
      await container.read(externalGenrePageProvider('rock').future);
      repository.genreResult = const ExternalPageFailure<ExternalGenrePage>(
        ExternalPageError.network,
      );

      container.read(externalDownloadCompletionsProvider.notifier).increment();
      await Future<void>.delayed(Duration.zero);
      await Future<void>.delayed(Duration.zero);

      expect(repository.genreCalls.length, 2);
      expect(subscription.read().value, same(page));
    });

    test('sin descarga completada no hay recarga', () async {
      final FakeExternalPageRepository repository = FakeExternalPageRepository(
        genreResult: page,
      );
      final ProviderContainer container = await signedIn(repository);
      final ProviderSubscription<
        AsyncValue<ExternalPageResult<ExternalGenrePage>>
      >
      subscription = container.listen(
        externalGenrePageProvider('rock'),
        (_, _) {},
      );
      addTearDown(subscription.close);
      await container.read(externalGenrePageProvider('rock').future);
      await Future<void>.delayed(Duration.zero);

      expect(repository.genreCalls, <String>['rock']);
    });
  });
}
