// Proveedores de las páginas externas (M7 §3.1.1): piden al repositorio con
// el `browse_id` de la familia y la URL del servidor de la sesión.

import 'dart:async';

import 'package:flutter/foundation.dart' show FlutterError, FlutterErrorDetails;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/external_download_controller.dart'
    show
        externalDownloadCompletionsProvider,
        externalRefreshDelaySchedulerProvider,
        externalRefreshWindow;
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_album_repository.dart';
import '../support/fake_auth_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/search_screen_fixtures.dart';
import '../support/fake_token_store.dart';
import '../support/manual_refresh_scheduler.dart';

ManualRefreshScheduler _refresh = ManualRefreshScheduler();

const String _artistId = 'UCaaaaaaaaaaaaaaaaaaaaaa';

ProviderContainer _container(
  FakeExternalPageRepository repository, [
  FakeAlbumRepository? albumRepository,
]) {
  _refresh = ManualRefreshScheduler();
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
      externalRefreshDelaySchedulerProvider.overrideWithValue(_refresh.call),
      externalPageRepositoryProvider.overrideWithValue(repository),
      albumRepositoryProvider.overrideWithValue(
        albumRepository ?? FakeAlbumRepository(const {}),
      ),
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
    final FakeAlbumRepository albumRepository = FakeAlbumRepository(const {});
    final FakeExternalPageRepository repository = FakeExternalPageRepository(
      artistResult: const ExternalPageFailure<ExternalArtistPage>(
        ExternalPageError.notFound,
      ),
    );
    final ProviderContainer container = _container(repository, albumRepository);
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
    final ExternalPageResult<AlbumPage> album = await container.read(
      albumPageProvider('MPREb_x').future,
    );

    expect(
      (artist as ExternalPageFailure<ExternalArtistPage>).error,
      ExternalPageError.notFound,
    );
    expect(album, isA<ExternalPageFailure<AlbumPage>>());
    expect(repository.artistCalls, <String>[_artistId]);
    expect(albumRepository.calls, <String>['MPREb_x']);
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
      _refresh.elapse();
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
      _refresh.elapse();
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
    Future<
      ProviderSubscription<AsyncValue<ExternalPageResult<ExternalGenrePage>>>
    >
    open(ProviderContainer container) async {
      final subscription = container.listen(
        externalGenrePageProvider('rock'),
        (_, _) {},
      );
      addTearDown(subscription.close);
      await container.read(externalGenrePageProvider('rock').future);
      return subscription;
    }

    Future<void> settle() async {
      await Future<void>.delayed(Duration.zero);
      await Future<void>.delayed(Duration.zero);
    }

    ExternalPageResult<ExternalGenrePage> pageNamed(
      String genre, {
      ExternalStatus status = ExternalStatus.ok,
    }) => ExternalPageSuccess<ExternalGenrePage>(
      ExternalGenrePage(
        genre: genre,
        tracks: const <ExternalPageTrack>[],
        externalStatus: status,
      ),
    );

    test('una recarga con rate_limited deja la página anterior', () async {
      final repository = FakeExternalPageRepository(genreResult: page);
      final container = await signedIn(repository);
      final subscription = await open(container);
      repository.genreResult = pageNamed(
        'vacia',
        status: ExternalStatus.rateLimited,
      );

      container.read(externalDownloadCompletionsProvider.notifier).increment();
      _refresh.elapse();
      await settle();

      expect(repository.genreCalls.length, 2);
      expect(subscription.read().value, same(page));
    });

    test(
      'tres descargas dentro de la ventana hacen una sola recarga',
      () async {
        final repository = FakeExternalPageRepository(genreResult: page);
        final container = await signedIn(repository);
        await open(container);
        final notifier = container.read(
          externalDownloadCompletionsProvider.notifier,
        );

        notifier.increment();
        notifier.increment();
        notifier.increment();
        expect(_refresh.delays, everyElement(externalRefreshWindow));
        _refresh.elapse();
        await settle();

        expect(repository.genreCalls.length, 2);
      },
    );

    test('una respuesta de una recarga anterior no pisa a la última', () async {
      final repository = _QueuedGenreRepository(page);
      final container = await signedIn(repository);
      final subscription = await open(container);
      final notifier = container.read(
        externalDownloadCompletionsProvider.notifier,
      );

      notifier.increment();
      _refresh.elapse();
      notifier.increment();
      _refresh.elapse();
      await settle();
      expect(repository.pending.length, 2);
      final older = pageNamed('older');
      final newest = pageNamed('newest');
      repository.pending[0].complete(older);
      await settle();
      repository.pending[1].complete(newest);
      await settle();

      expect(subscription.read().value, same(newest));
    });

    test(
      'un error que no es de red en la recarga deja la página y no escapa',
      () async {
        final repository = _QueuedGenreRepository(page);
        final container = await signedIn(repository);
        final subscription = await open(container);
        final reported = <FlutterErrorDetails>[];
        final previous = FlutterError.onError;
        FlutterError.onError = reported.add;
        addTearDown(() => FlutterError.onError = previous);

        container
            .read(externalDownloadCompletionsProvider.notifier)
            .increment();
        _refresh.elapse();
        await settle();
        repository.pending[0].completeError(StateError('defecto'));
        await settle();

        expect(reported.single.exception, isA<StateError>());
        expect(subscription.read().value, same(page));
      },
    );
  });

  test('CF17: la página de A que llega tras cerrar sesion, antes de la '
      'reconstruccion, no fusiona carátulas', () async {
    FakeSignedInSession.userId = 'user-a';
    final Map<String, dynamic> json = localTrackRowFixture();
    (json['track'] as Map<String, dynamic>)['artwork'] = <String, dynamic>{
      'artwork_id': 'art-of-a',
      'state': 'pending',
    };
    final _GatedGenreRepository repository = _GatedGenreRepository(
      ExternalPageSuccess<ExternalGenrePage>(
        ExternalGenrePage(
          genre: 'rock',
          tracks: <ExternalPageTrack>[
            ExternalPageTrackOnServer(TrackListItemResponse.fromJson(json)),
          ],
          externalStatus: ExternalStatus.ok,
        ),
      ),
    );
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        externalPageRepositoryProvider.overrideWithValue(repository),
      ],
    );
    addTearDown(container.dispose);
    final ProviderSubscription<
      AsyncValue<ExternalPageResult<ExternalGenrePage>>
    >
    subscription = container.listen(
      externalGenrePageProvider('rock'),
      (_, _) {},
    );
    addTearDown(subscription.close);
    await Future<void>.delayed(Duration.zero);
    expect(repository.gate.isCompleted, false);

    // Sin leer el proveedor entre medias: la reconstrucción sigue pendiente y
    // `ref.mounted` sigue siendo true.
    (container.read(sessionControllerProvider.notifier) as FakeSignedInSession)
        .signInAs(null);
    repository.gate.complete();
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);

    expect(container.read(artworkStoreProvider).containsKey('art-of-a'), false);
  });
}

/// Género cuya primera respuesta no sale hasta que la prueba abre [gate]; la
/// reconstrucción posterior (otra sesión) recibe un fallo, para que no deje
/// carátulas en el almacén por su cuenta.
class _GatedGenreRepository extends FakeExternalPageRepository {
  _GatedGenreRepository(ExternalPageResult<ExternalGenrePage> result)
    : super(genreResult: result);

  final Completer<void> gate = Completer<void>();
  bool _gated = false;

  @override
  Future<ExternalPageResult<ExternalGenrePage>> genre({
    required String baseUrl,
    required String genre,
  }) async {
    if (_gated) {
      return const ExternalPageFailure<ExternalGenrePage>(
        ExternalPageError.network,
      );
    }
    _gated = true;
    await gate.future;
    return genreResult!;
  }
}

/// Género cuya primera lectura es inmediata y las siguientes se resuelven a
/// mano, en el orden que la prueba quiera.
class _QueuedGenreRepository extends FakeExternalPageRepository {
  _QueuedGenreRepository(ExternalPageResult<ExternalGenrePage> first)
    : _first = first;

  final ExternalPageResult<ExternalGenrePage> _first;
  final List<Completer<ExternalPageResult<ExternalGenrePage>>> pending =
      <Completer<ExternalPageResult<ExternalGenrePage>>>[];
  bool _served = false;

  @override
  Future<ExternalPageResult<ExternalGenrePage>> genre({
    required String baseUrl,
    required String genre,
  }) {
    if (!_served) {
      _served = true;
      return Future<ExternalPageResult<ExternalGenrePage>>.value(_first);
    }
    final completer = Completer<ExternalPageResult<ExternalGenrePage>>();
    pending.add(completer);
    return completer.future;
  }
}
