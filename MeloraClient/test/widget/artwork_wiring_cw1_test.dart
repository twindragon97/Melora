// M27 CW1 (m27-artwork §3.1, R-H3): el cableado de carátulas reales en el
// catalogo, la busqueda y las paginas externas, mas lo que cuelga de la raiz.
//
// Los repositorios son dobles que devuelven objetos `artwork`: el servidor aun
// no los manda en estas rutas (S8a/S8b/S9a).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/melora_app.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_response.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/search_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/features/catalog/catalog_album_screen.dart';
import 'package:melora_client/features/search/external_track_item.dart';
import 'package:melora_client/state/artwork_providers.dart';
import 'package:melora_client/state/artwork_realtime_sync.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/artwork_image.dart';
import 'package:melora_client/ui/artwork_shimmer.dart';
import 'package:melora_client/ui/search_entity_rows.dart';
import 'package:melora_client/ui/track_row.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_catalog_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_search_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/fake_token_store.dart';

const String _id = '11111111-2222-3333-4444-555555555555';
const String _otherId = '66666666-7777-8888-9999-000000000000';

ServerArtwork _artwork(String id) => ServerArtwork(
  artworkId: id,
  state: ServerArtworkState.pending,
  blurhash: 'LEHV6nWB2yk8pyo0adR*.7kCMdnj',
  urlTemplate: '/api/v1/media/artwork/$id/{profile}?ticket=t',
);

Finder _serverCover(String id) => find.byWidgetPredicate(
  (Widget widget) =>
      widget is ArtworkImage &&
      widget.artwork == null &&
      widget.artworkId == id,
);

class _SessionOnServer extends FakeSignedInSession {}

ProviderContainer _signedIn(List<Override> overrides) {
  FakeSignedInSession.userId = 'user-a';
  final ProviderContainer container = ProviderContainer(
    overrides: [
      sessionControllerProvider.overrideWith(_SessionOnServer.new),
      ...overrides,
    ],
  );
  addTearDown(container.dispose);
  return container;
}

Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

Future<ProviderContainer> _pumpAlbum(
  WidgetTester tester, {
  ServerArtwork? artwork,
}) async {
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        sessionControllerProvider.overrideWith(_SessionOnServer.new),
        catalogRepositoryProvider.overrideWithValue(
          FakeCatalogRepository(
            getAlbumHandler:
                ({required String baseUrl, required String albumId}) async =>
                    AlbumDetailSuccess(
                      buildAlbumDetailResponse(
                        id: 'album-1',
                        title: 'Test Album',
                        artwork: artwork,
                      ),
                    ),
          ),
        ),
      ],
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: const CatalogAlbumScreen(albumId: 'album-1'),
      ),
    ),
  );
  await _settle(tester);
  return ProviderScope.containerOf(
    tester.element(find.byType(CatalogAlbumScreen)),
  );
}

void main() {
  group('catalogo', () {
    testWidgets('un album con artwork llega al almacen y la portada es '
        'ArtworkImage.server', (WidgetTester tester) async {
      final ProviderContainer container = await _pumpAlbum(
        tester,
        artwork: _artwork(_id),
      );

      expect(container.read(artworkStoreProvider).containsKey(_id), isTrue);
      expect(_serverCover(_id), findsWidgets);
    });

    testWidgets('sin artwork quedan las iniciales y el almacen vacio', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = await _pumpAlbum(tester);

      expect(container.read(artworkStoreProvider), isEmpty);
      // CWf: sin artwork no hay id que buscar, ni el de la entidad.
      expect(_serverCover('album-1'), findsNothing);
      expect(_serverCover('track-1'), findsNothing);
      expect(find.text('TA'), findsWidgets);
    });
  });

  group('busqueda', () {
    testWidgets('las filas locales y externas con artwork llegan al almacen', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = _signedIn([
        searchRepositoryProvider.overrideWithValue(
          FakeSearchRepository(
            ({required String query, required SearchType type}) async =>
                SearchSuccess(
                  SearchResponse(
                    query: query,
                    type: type,
                    topResult: null,
                    tracks: SearchBucket(
                      onYourServer: const [],
                      notOnYourServerYet: <ExternalTrackRow>[
                        ExternalTrackRow(
                          videoId: 'v1',
                          title: 'Song',
                          artists: const <String>['Band'],
                          albumTitle: null,
                          durationMs: 1000,
                          explicit: false,
                          artwork: _artwork(_id),
                        ),
                      ],
                    ),
                    artists: const SearchBucket(
                      onYourServer: [],
                      notOnYourServerYet: [],
                    ),
                    albums: SearchBucket(
                      onYourServer: const [],
                      notOnYourServerYet: <ExternalAlbumRow>[
                        ExternalAlbumRow(
                          browseId: 'b1',
                          title: 'Record',
                          artists: const <String>['Band'],
                          year: 2020,
                          artwork: _artwork(_otherId),
                        ),
                      ],
                    ),
                    externalStatus: ExternalStatus.ok,
                  ),
                ),
          ),
        ),
      ]);
      container.read(searchControllerProvider.notifier).setQuery('band');
      await tester.pump(kSearchDebounce);
      await tester.pump();

      final Map<String, ServerArtwork> store = container.read(
        artworkStoreProvider,
      );
      expect(store.keys, containsAll(<String>[_id, _otherId]));
    });

    testWidgets('una fila externa pinta ArtworkImage.server con su id y, sin '
        'artwork, con las iniciales', (WidgetTester tester) async {
      Future<void> pump(ExternalTrackRow row) => tester.pumpWidget(
        ProviderScope(
          child: MaterialApp(
            theme: MeloraTheme.mobile(),
            home: Scaffold(
              body: TrackRow(
                item: externalTrackListItem(row),
                isNowPlaying: false,
              ),
            ),
          ),
        ),
      );
      ExternalTrackRow row({ServerArtwork? artwork}) => ExternalTrackRow(
        videoId: 'v1',
        title: 'Song',
        artists: const <String>['Band'],
        albumTitle: null,
        durationMs: 1000,
        explicit: false,
        artwork: artwork,
      );

      await pump(row(artwork: _artwork(_id)));
      expect(_serverCover(_id), findsOneWidget);

      await pump(row());
      expect(_serverCover('v1'), findsNothing);
      expect(find.text('SO'), findsOneWidget);
    });

    testWidgets('las filas de artista y album de la busqueda usan el id', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        ProviderScope(
          child: MaterialApp(
            theme: MeloraTheme.mobile(),
            home: const Scaffold(
              body: Column(
                children: <Widget>[
                  SearchArtistRow(
                    name: 'Band',
                    shell: MeloraShell.mobile,
                    artworkId: _id,
                  ),
                  SearchAlbumRow(
                    title: 'Record',
                    shell: MeloraShell.mobile,
                    artworkId: _otherId,
                  ),
                ],
              ),
            ),
          ),
        ),
      );

      expect(_serverCover(_id), findsOneWidget);
      expect(_serverCover(_otherId), findsOneWidget);
    });
  });

  group('paginas externas', () {
    test('el album externo funde la cabecera y las pistas', () async {
      final ProviderContainer container = _signedIn([
        externalPageRepositoryProvider.overrideWithValue(
          FakeExternalPageRepository(
            albumResult: ExternalPageSuccess<ExternalAlbumPage>(
              ExternalAlbumPage(
                album: ExternalAlbumHeader(
                  browseId: 'b1',
                  title: 'Record',
                  artists: const <String>['Band'],
                  year: 2020,
                  artwork: _artwork(_id),
                ),
                tracks: <ExternalPageTrack>[
                  ExternalPageTrackFromProvider(
                    ExternalTrackRow(
                      videoId: 'v1',
                      title: 'Song',
                      artists: const <String>['Band'],
                      albumTitle: 'Record',
                      durationMs: 1000,
                      explicit: false,
                      artwork: _artwork(_otherId),
                    ),
                  ),
                ],
                externalStatus: ExternalStatus.ok,
              ),
            ),
          ),
        ),
      ]);

      await container.read(externalAlbumPageProvider('b1').future);

      expect(
        container.read(artworkStoreProvider).keys,
        containsAll(<String>[_id, _otherId]),
      );
    });

    test('el artista externo funde la cabecera y sus albumes', () async {
      final ProviderContainer container = _signedIn([
        externalPageRepositoryProvider.overrideWithValue(
          FakeExternalPageRepository(
            artistResult: ExternalPageSuccess<ExternalArtistPage>(
              ExternalArtistPage(
                artist: ExternalArtistHeader(
                  browseId: 'a1',
                  name: 'Band',
                  monthlyListeners: null,
                  artwork: _artwork(_id),
                ),
                topTracks: const <ExternalPageTrack>[],
                albums: <ExternalAlbumRow>[
                  ExternalAlbumRow(
                    browseId: 'b1',
                    title: 'Record',
                    artists: const <String>['Band'],
                    year: 2020,
                    artwork: _artwork(_otherId),
                  ),
                ],
                singles: const <ExternalAlbumRow>[],
                related: const <ExternalArtistRow>[],
                externalStatus: ExternalStatus.ok,
              ),
            ),
          ),
        ),
      ]);

      await container.read(externalArtistPageProvider('a1').future);

      expect(
        container.read(artworkStoreProvider).keys,
        containsAll(<String>[_id, _otherId]),
      );
    });
  });

  group('raiz', () {
    test(
      'los perfiles salen del handshake del servidor de la sesion',
      () async {
        final ProviderContainer container = ProviderContainer(
          overrides: [
            handshakeRepositoryProvider.overrideWithValue(
              FakeHandshakeRepository(
                (_) async => const HandshakeResult.success(
                  HandshakeResponse(
                    productId: kMeloraProductId,
                    apiVersion: 'v1',
                    minimumClientVersion: '0.1.0',
                    serverName: 'Test server',
                    authenticationRequired: true,
                    serverFeatures: <String>[],
                    artworkProfiles: <ArtworkProfile>[
                      ArtworkProfile(name: 'p1', maxPx: 192),
                      ArtworkProfile(name: 'p2', maxPx: 320),
                    ],
                  ),
                ),
              ),
            ),
            authRepositoryProvider.overrideWithValue(
              alwaysSucceedingAuthRepository(),
            ),
            tokenStoreProvider.overrideWithValue(FakeTokenStore()),
          ],
        );
        addTearDown(container.dispose);
        expect(container.read(artworkProfilesProvider), isEmpty);

        await container
            .read(sessionControllerProvider.notifier)
            .connect('https://melora.test');

        expect(
          container.read(artworkProfilesProvider).map((p) => p.name),
          <String>['p1', 'p2'],
        );
      },
    );

    testWidgets('la app observa la sincronizacion y envuelve todo en '
        'ShimmerScope', (WidgetTester tester) async {
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
            handshakeRepositoryProvider.overrideWithValue(
              FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
            ),
            tokenStoreProvider.overrideWithValue(FakeTokenStore()),
          ],
          child: const MeloraApp(),
        ),
      );
      await tester.pump();

      final ProviderContainer container = ProviderScope.containerOf(
        tester.element(find.byType(MeloraApp)),
      );
      expect(container.exists(artworkRealtimeSyncProvider), isTrue);
      expect(find.byType(ShimmerScope), findsOneWidget);
    });
  });
}
