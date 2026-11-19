// Pruebas de `ServerCatalogController`: el detalle de artista, la limpieza del
// estado al cerrar sesión y la respuesta tardía de una sesión anterior. El
// álbum ya no vive aquí sino en `albumPageProvider` (vista única de álbum).
// Usa `FakeCatalogRepository` (`test/support/`): ninguna de estas pruebas
// depende de que haya un servidor levantado.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/album_detail_fixture.dart';
import '../support/fake_auth_repository.dart';
import '../support/fake_catalog_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

const String _serverUrl = 'https://music.melora.io';

/// Repositorio de álbum cuya primera respuesta queda retenida hasta que la
/// prueba la suelte; las siguientes salen al momento.
class _GatedFirstAlbumRepository implements AlbumRepository {
  _GatedFirstAlbumRepository(this.firstResponse, this.later);

  final Completer<ExternalPageResult<AlbumPage>> firstResponse;
  final ExternalPageResult<AlbumPage> later;
  int calls = 0;

  @override
  Future<ExternalPageResult<AlbumPage>> page({
    required String baseUrl,
    required String ref,
  }) {
    calls++;
    return calls == 1 ? firstResponse.future : Future.value(later);
  }
}

ProviderContainer _containerWith({
  GetArtistHandler? getArtistHandler,
  AlbumRepository? albumRepository,
}) {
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
      catalogRepositoryProvider.overrideWithValue(
        FakeCatalogRepository(getArtistHandler: getArtistHandler),
      ),
      if (albumRepository != null)
        albumRepositoryProvider.overrideWithValue(albumRepository),
    ],
  );
}

/// Deja la sesión en `authenticated`, para que `_baseUrl()` del controlador
/// de catálogo tenga de dónde leer.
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

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('cierre de sesión', () {
    test('signOut vacía el catálogo del servidor cargado', () async {
      final ProviderContainer container = _containerWith(
        getArtistHandler: ({required baseUrl, required artistId}) async =>
            const ArtistDetailSuccess(
              ArtistDetailResponse(
                id: 'artist-1',
                name: 'Test Artist',
                albums: <AlbumSummaryResponse>[],
                canFollowArtist: true,
              ),
            ),
      );
      addTearDown(container.dispose);
      await _signIn(container);

      await container
          .read(serverCatalogControllerProvider.notifier)
          .loadArtist('artist-1');
      expect(
        container.read(serverCatalogControllerProvider).artistDetailStatus,
        CatalogDetailStatus.loaded,
      );

      await container.read(sessionControllerProvider.notifier).signOut();

      expect(
        container.read(serverCatalogControllerProvider),
        const ServerCatalogState.initial(),
      );
    });
  });

  // Auditoría de M10: el detalle de álbum y de artista lleva estado privado
  // (guardado, seguido). La respuesta que A pidió y que llega con B dentro
  // no puede aplicarse.
  group('respuesta tardía tras cerrar sesión (auditoría de M10)', () {
    Future<void> signOutAndInAgain(ProviderContainer container) async {
      await container.read(sessionControllerProvider.notifier).signOut();
      await _signIn(container);
    }

    ServerCatalogState catalog(ProviderContainer container) =>
        container.read(serverCatalogControllerProvider);

    ServerCatalogController controllerOf(ProviderContainer container) =>
        container.read(serverCatalogControllerProvider.notifier);

    test('álbum: la página de A que llega con B autenticado no sustituye a '
        'la de B', () async {
      final Completer<ExternalPageResult<AlbumPage>> sessionAResponse =
          Completer<ExternalPageResult<AlbumPage>>();
      final AlbumPage pageOfA = buildAlbumDetailPage(title: 'Álbum de A');
      final AlbumPage pageOfB = buildAlbumDetailPage(title: 'Álbum de B');
      final ProviderContainer container = _containerWith(
        albumRepository: _GatedFirstAlbumRepository(
          sessionAResponse,
          ExternalPageSuccess<AlbumPage>(pageOfB),
        ),
      );
      addTearDown(container.dispose);
      await _signIn(container);
      container.listen(albumPageProvider('album-1'), (_, _) {});

      final Future<ExternalPageResult<AlbumPage>> loadOfA = container.read(
        albumPageProvider('album-1').future,
      );
      await signOutAndInAgain(container);
      final ExternalPageResult<AlbumPage> forB = await container.read(
        albumPageProvider('album-1').future,
      );
      sessionAResponse.complete(ExternalPageSuccess<AlbumPage>(pageOfA));
      await loadOfA;

      expect(
        (forB as ExternalPageSuccess<AlbumPage>).page.album!.title,
        'Álbum de B',
      );
      expect(
        (container.read(albumPageProvider('album-1')).value!
                as ExternalPageSuccess<AlbumPage>)
            .page
            .album!
            .title,
        'Álbum de B',
      );
    });

    test('álbum: el fallo tardío de A no deja un error en la pantalla de '
        'B', () async {
      final Completer<ExternalPageResult<AlbumPage>> sessionAResponse =
          Completer<ExternalPageResult<AlbumPage>>();
      final ProviderContainer container = _containerWith(
        albumRepository: _GatedFirstAlbumRepository(
          sessionAResponse,
          ExternalPageSuccess<AlbumPage>(
            buildAlbumDetailPage(title: 'Álbum de B'),
          ),
        ),
      );
      addTearDown(container.dispose);
      await _signIn(container);
      container.listen(albumPageProvider('album-1'), (_, _) {});

      final Future<ExternalPageResult<AlbumPage>> loadOfA = container.read(
        albumPageProvider('album-1').future,
      );
      await signOutAndInAgain(container);
      await container.read(albumPageProvider('album-1').future);
      sessionAResponse.complete(
        const ExternalPageFailure<AlbumPage>(ExternalPageError.network),
      );
      await loadOfA;

      final ExternalPageResult<AlbumPage>? shown = container
          .read(albumPageProvider('album-1'))
          .value;
      expect(shown, isA<ExternalPageSuccess<AlbumPage>>());
      expect(
        (shown! as ExternalPageSuccess<AlbumPage>).page.album!.title,
        'Álbum de B',
      );
    });

    test('artista: la respuesta de A que llega con B autenticado no se '
        'aplica', () async {
      final Completer<ArtistDetailResult> sessionAResponse =
          Completer<ArtistDetailResult>();
      final ProviderContainer container = _containerWith(
        getArtistHandler: ({required baseUrl, required artistId}) =>
            sessionAResponse.future,
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final Future<void> loadOfA = controllerOf(
        container,
      ).loadArtist('artist-1');
      await signOutAndInAgain(container);

      sessionAResponse.complete(
        const ArtistDetailSuccess(
          ArtistDetailResponse(
            id: 'artist-1',
            name: 'Test Artist',
            albums: <AlbumSummaryResponse>[],
            canFollowArtist: true,
            isFollowed: true,
          ),
        ),
      );
      await loadOfA;

      expect(catalog(container), const ServerCatalogState.initial());
    });

    test(
      'artista: la respuesta de A tampoco pisa la ya cargada de B',
      () async {
        final Completer<ArtistDetailResult> sessionAResponse =
            Completer<ArtistDetailResult>();
        int calls = 0;
        final ProviderContainer container = _containerWith(
          getArtistHandler: ({required baseUrl, required artistId}) {
            calls++;
            return calls == 1
                ? sessionAResponse.future
                : Future<ArtistDetailResult>.value(
                    const ArtistDetailSuccess(
                      ArtistDetailResponse(
                        id: 'artist-1',
                        name: 'Test Artist',
                        albums: <AlbumSummaryResponse>[],
                        canFollowArtist: true,
                      ),
                    ),
                  );
          },
        );
        addTearDown(container.dispose);
        await _signIn(container);

        final Future<void> loadOfA = controllerOf(
          container,
        ).loadArtist('artist-1');
        await signOutAndInAgain(container);
        await controllerOf(container).loadArtist('artist-1');
        expect(catalog(container).artistDetailIsFollowed, isFalse);

        sessionAResponse.complete(
          const ArtistDetailSuccess(
            ArtistDetailResponse(
              id: 'artist-1',
              name: 'Test Artist',
              albums: <AlbumSummaryResponse>[],
              canFollowArtist: true,
              isFollowed: true,
            ),
          ),
        );
        await loadOfA;

        expect(catalog(container).artistDetailIsFollowed, isFalse);
      },
    );
  });

  // C10 (M24d-2): `/artist/A` con A fusionado en B. El servidor devuelve B y
  // añade `redirected_from: "A"` sólo cuando hay redirección (la clave falta
  // si no), así que las respuestas se construyen con `fromJson` y esa forma.
  group('artista fusionado: redirected_from', () {
    Map<String, dynamic> body(String id, {String? redirectedFrom}) =>
        <String, dynamic>{
          'id': id,
          'name': 'Artist $id',
          'albums': <Object?>[],
          'youtube_music_browse_id': 'UC-$id',
          'redirected_from': ?redirectedFrom,
        };

    Future<ProviderContainer> loaded(
      Map<String, dynamic> Function(String requested) answer,
    ) async {
      final ProviderContainer container = _containerWith(
        getArtistHandler: ({required baseUrl, required artistId}) async =>
            ArtistDetailSuccess(ArtistDetailResponse.fromJson(answer(artistId))),
      );
      addTearDown(container.dispose);
      await _signIn(container);
      return container;
    }

    ServerCatalogState stateOf(ProviderContainer c) =>
        c.read(serverCatalogControllerProvider);

    test('redirected_from igual al id pedido: el canal vale', () async {
      final ProviderContainer container = await loaded(
        (_) => body('B', redirectedFrom: 'A'),
      );
      await container
          .read(serverCatalogControllerProvider.notifier)
          .loadArtist('A');

      expect(stateOf(container).artistDetailRedirectedFrom, 'A');
      expect(stateOf(container).browseIdForRoute('A'), 'UC-B');
    });

    test('ids distintos y sin redirected_from: no vale (estado de otra ruta)',
        () async {
      final ProviderContainer container = await loaded((_) => body('B'));
      await container
          .read(serverCatalogControllerProvider.notifier)
          .loadArtist('B');

      expect(stateOf(container).artistDetailRedirectedFrom, isNull);
      expect(stateOf(container).browseIdForRoute('A'), isNull);
    });

    test('redirected_from de otro id pedido: no vale', () async {
      final ProviderContainer container = await loaded(
        (_) => body('B', redirectedFrom: 'A'),
      );
      await container
          .read(serverCatalogControllerProvider.notifier)
          .loadArtist('A');

      expect(stateOf(container).browseIdForRoute('C'), isNull);
    });

    test('ids iguales: vale como antes', () async {
      final ProviderContainer container = await loaded((_) => body('B'));
      await container
          .read(serverCatalogControllerProvider.notifier)
          .loadArtist('B');

      expect(stateOf(container).browseIdForRoute('B'), 'UC-B');
    });

    test('el redirected_from de una carga anterior no se queda pegado',
        () async {
      final ProviderContainer container = await loaded(
        (String requested) =>
            requested == 'A' ? body('B', redirectedFrom: 'A') : body('C'),
      );
      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );
      await controller.loadArtist('A');
      expect(stateOf(container).artistDetailRedirectedFrom, 'A');

      await controller.loadArtist('C');

      expect(stateOf(container).artistDetailRedirectedFrom, isNull);
      expect(stateOf(container).browseIdForRoute('A'), isNull);
    });
  });
}
