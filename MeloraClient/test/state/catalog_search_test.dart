// Pruebas de `CatalogController.searchTracks` y `isSpotifyPlaylistUrl`
// (bloque B3a): reparto entre `onYourServer`/`notOnYourServerYet` sobre la
// disponibilidad **proyectada** (D-83) y detección de URL de playlist de
// Spotify (D-30).

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/mock/mock_permissions.dart';
import 'package:melora_client/state/catalog_controller.dart';

void main() {
  late ProviderContainer container;

  setUp(() {
    container = ProviderContainer();
    addTearDown(container.dispose);
  });

  CatalogController controller() =>
      container.read(catalogControllerProvider.notifier);

  /// Búsqueda hecha por `joel`, un Listener normal: puede pedir descargas pero
  /// no ve la cola global.
  CatalogSearchResults searchAsJoel(String query) => controller().searchTracks(
    query,
    viewerUserId: 'user-joel',
    viewerPermissions: mockRolePermissions[Role.listener]!,
    likedTrackIds: const <String>{},
  );

  group('searchTracks', () {
    test('una pista available cae en onYourServer', () {
      final CatalogSearchResults results = searchAsJoel('back in black');

      expect(
        results.onYourServer.any((i) => i.track.id == 'track-back-in-black'),
        isTrue,
      );
      expect(
        results.notOnYourServerYet.any(
          (i) => i.track.id == 'track-back-in-black',
        ),
        isFalse,
      );
    });

    test('una pista notAvailable cae en notOnYourServerYet', () {
      final CatalogSearchResults results = searchAsJoel('thunderstruck');

      expect(
        results.notOnYourServerYet.any((i) => i.track.id == 'track-thunder'),
        isTrue,
      );
      expect(
        results.onYourServer.any((i) => i.track.id == 'track-thunder'),
        isFalse,
      );
    });

    test(
      'las filas de resultados traen su estado y sus acciones ya derivadas',
      () {
        final CatalogSearchResults results = searchAsJoel('thunderstruck');
        final TrackListItem item = results.notOnYourServerYet.firstWhere(
          (i) => i.track.id == 'track-thunder',
        );

        expect(item.availability, Availability.notAvailable);
        expect(item.availableActions, contains(TrackAction.download));
      },
    );

    test(
      'una descarga ajena aparece como no disponible y sin progreso (D-83)',
      () {
        // `track-fade-to-black` está `downloading` globalmente, pero su único
        // solicitante es `marta`.
        final CatalogSearchResults results = searchAsJoel('fade to black');
        final TrackListItem item = results.notOnYourServerYet.firstWhere(
          (i) => i.track.id == 'track-fade-to-black',
        );

        expect(item.availability, Availability.notAvailable);
        expect(item.downloadProgress, isNull);
        expect(
          results.onYourServer.any((i) => i.track.id == 'track-fade-to-black'),
          isFalse,
        );
      },
    );

    test(
      'la misma pista, vista por quien gestiona descargas, conserva su estado '
      'real y su progreso',
      () {
        final CatalogSearchResults results = controller().searchTracks(
          'fade to black',
          viewerUserId: 'user-joel',
          viewerPermissions: mockRolePermissions[Role.admin]!,
          likedTrackIds: const <String>{},
        );
        final TrackListItem item = results.notOnYourServerYet.firstWhere(
          (i) => i.track.id == 'track-fade-to-black',
        );

        expect(item.availability, Availability.downloading);
        expect(item.downloadProgress, isNotNull);
      },
    );

    test('coincide también por nombre de artista', () {
      final CatalogSearchResults results = searchAsJoel('queen');

      expect(
        results.onYourServer.every((i) => i.track.artistName == 'Queen') &&
            results.notOnYourServerYet.every(
              (i) => i.track.artistName == 'Queen',
            ),
        isTrue,
      );
      expect(
        results.onYourServer.length + results.notOnYourServerYet.length,
        greaterThan(0),
      );
    });

    test('consulta vacía no da resultados', () {
      final CatalogSearchResults results = searchAsJoel('   ');

      expect(results.onYourServer, isEmpty);
      expect(results.notOnYourServerYet, isEmpty);
    });

    test('sin coincidencias da listas vacías', () {
      final CatalogSearchResults results = searchAsJoel(
        'nonexistent-track-xyz',
      );

      expect(results.onYourServer, isEmpty);
      expect(results.notOnYourServerYet, isEmpty);
    });
  });

  group('isSpotifyPlaylistUrl (D-30)', () {
    test('detecta una URL web de playlist de Spotify', () {
      expect(
        controller().isSpotifyPlaylistUrl(
          'https://open.spotify.com/playlist/37i9dQZF1DX82Gpe9CVsdC',
        ),
        isTrue,
      );
    });

    test('detecta una URI de playlist de Spotify', () {
      expect(
        controller().isSpotifyPlaylistUrl(
          'spotify:playlist:37i9dQZF1DX82Gpe9CVsdC',
        ),
        isTrue,
      );
    });

    test('no detecta una URL de Spotify que no es de playlist', () {
      expect(
        controller().isSpotifyPlaylistUrl(
          'https://open.spotify.com/track/37i9dQZF1DX82Gpe9CVsdC',
        ),
        isFalse,
      );
    });

    test('no detecta texto normal de búsqueda', () {
      expect(controller().isSpotifyPlaylistUrl('bohemian rhapsody'), isFalse);
    });
  });

  // Los chips "Artists" y "Albums" de Búsqueda no filtraban nada porque el
  // catálogo solo sabía buscar pistas.
  group('búsqueda de álbumes y artistas', () {
    test('encuentra álbumes por título y por artista', () {
      expect(
        controller().searchAlbums('back in').map((a) => a.title),
        contains('Back in Black'),
      );
      expect(
        controller()
            .searchAlbums('ac/dc')
            .every((a) => a.artistName == 'AC/DC'),
        isTrue,
      );
    });

    test('encuentra artistas por nombre sin distinguir mayúsculas', () {
      expect(
        controller().searchArtists('METALLICA').map((a) => a.name),
        <String>['Metallica'],
      );
    });

    test('una consulta vacía no devuelve nada', () {
      expect(controller().searchAlbums('  '), isEmpty);
      expect(controller().searchArtists(''), isEmpty);
    });
  });
}
