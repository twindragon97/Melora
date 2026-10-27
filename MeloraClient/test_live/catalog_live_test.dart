/// El catálogo real, de punta a punta: cliente de verdad, servidor de verdad,
/// base de datos de verdad (M6 §4, §6, paso 8 del §7).
///
/// **Por qué esto existe y no basta con las pruebas de unidad.** Las pruebas
/// del controlador usan `FakeCatalogRepository`, que devuelve exactamente lo
/// que se le pida: sustituyen justo la capa donde han vivido todos los fallos
/// reales de este proyecto. El identificador de dispositivo de M4 "funcionaba"
/// con dobles y no funcionaba en la app; la revocación de sesión de M5 también.
/// Así que el camino Catálogo → artista → álbum → pistas se comprueba contra
/// HTTP real o no se comprueba.
///
///   flutter test test_live/catalog_live_test.dart \
///     --dart-define=MELORA_LIVE_SERVER_URL=http://localhost:8100 \
///     --dart-define=MELORA_LIVE_LISTENER_USERNAME=`oyente` \
///     --dart-define=MELORA_LIVE_LISTENER_PASSWORD=`contraseña`
///
/// Se usa la **cuenta de oyente**, no la del Owner: leer el catálogo no exige
/// ningún permiso del catálogo congelado de ADR-0006 §1, y esta prueba es
/// también la que lo demuestra.
///
/// Un fichero por ejecución: el servidor corta en el sexto login por minuto.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/album.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../test/support/fake_token_store.dart';

const String _serverUrl = String.fromEnvironment(
  'MELORA_LIVE_SERVER_URL',
  defaultValue: 'http://localhost:8000',
);
const String _username = String.fromEnvironment(
  'MELORA_LIVE_LISTENER_USERNAME',
);
const String _password = String.fromEnvironment(
  'MELORA_LIVE_LISTENER_PASSWORD',
);

void main() {
  late ProviderContainer container;

  setUpAll(() {
    expect(
      _username.isNotEmpty && _password.isNotEmpty,
      isTrue,
      reason:
          'Faltan las credenciales de la cuenta de oyente. Créala con '
          '`melora create-user --role listener`.',
    );
  });

  setUp(() async {
    container = ProviderContainer(
      overrides: [tokenStoreProvider.overrideWithValue(FakeTokenStore())],
    );
    final SessionController session = container.read(
      sessionControllerProvider.notifier,
    );
    await session.connect(_serverUrl);
    await session.signIn(
      username: _username,
      password: _password,
      rememberDevice: false,
    );
    expect(
      container.read(sessionControllerProvider).tokens,
      isNotNull,
      reason: 'sin sesión no hay nada que probar aquí',
    );
  });

  tearDown(() async {
    if (container.read(sessionControllerProvider).tokens != null) {
      await container.read(sessionControllerProvider.notifier).signOut();
    }
    container.dispose();
  });

  /// Los artistas del servidor, pedidos al repositorio: el controlador ya no
  /// tiene lista de artistas (M10 C16, sin pantalla que la use), pero estas
  /// pruebas necesitan un punto de entrada al catálogo.
  Future<List<ArtistSummaryResponse>> artistsOnServer() async {
    final ArtistListResult result = await container
        .read(catalogRepositoryProvider)
        .listArtists(baseUrl: _serverUrl, limit: 50);
    expect(result, isA<ArtistListSuccess>());
    final List<ArtistSummaryResponse> items =
        (result as ArtistListSuccess).response.items;
    expect(
      items,
      isNotEmpty,
      reason:
          'si esto sale vacío, la instancia no está sembrada: '
          '`melora seed --demo-catalog`',
    );
    return items;
  }

  /// La página única de un álbum del servidor (`GET /api/v1/albums/{ref}`).
  Future<AlbumPage> albumPage(String ref) async {
    final ExternalPageResult<AlbumPage> result = await container
        .read(albumRepositoryProvider)
        .page(baseUrl: _serverUrl, ref: ref);
    expect(result, isA<ExternalPageSuccess<AlbumPage>>());
    return (result as ExternalPageSuccess<AlbumPage>).page;
  }

  List<TrackListItemResponse> rowsOf(AlbumPage page) => <TrackListItemResponse>[
    for (final ExternalPageTrack track in page.items)
      if (track is ExternalPageTrackOnServer) track.row,
  ];

  test('el camino completo: artistas → artista → álbum → pistas', () async {
    final ServerCatalogController catalog = container.read(
      serverCatalogControllerProvider.notifier,
    );

    // 1. La lista de artistas.
    final List<ArtistSummaryResponse> artists = await artistsOnServer();

    // 2. Un artista con su discografía.
    await catalog.loadArtist(artists.first.id);
    final ServerCatalogState state = container.read(
      serverCatalogControllerProvider,
    );
    expect(state.artistDetailStatus, CatalogDetailStatus.loaded);
    expect(
      state.artistDetailAlbums,
      isNotEmpty,
      reason: 'los cuatro artistas sembrados tienen álbumes',
    );

    // 3. Un álbum con sus pistas.
    final Album album = state.artistDetailAlbums!.first;
    final AlbumPage page = await albumPage(album.id);
    final List<TrackListItemResponse> rows = rowsOf(page);
    expect(rows, isNotEmpty);

    // 4. Lo que el owner va a ver en pantalla, afirmado aquí antes que él.
    for (final TrackListItemResponse item in rows) {
      expect(
        item.availability,
        Availability.notAvailable,
        reason: 'M6 no tiene audio: toda fila es no disponible (§8.1)',
      );
      expect(
        item.availableActions,
        isEmpty,
        reason:
            'ninguna acción es servible todavía: el POST de descarga es M13, '
            'y anunciarla sería mentir en el contrato',
      );
    }
    expect(
      page.supportsBulkDownload,
      isFalse,
      reason: 'Download all se dibuja deshabilitado desde este campo (M14)',
    );
  });

  test('el nombre del artista principal del álbum no llega vacío', () async {
    // Regresión del hueco que encontré integrando: el cuerpo del álbum no
    // traía el nombre, el cliente lo deducía rebuscando en las pistas, y eso
    // deja la cabecera en blanco en un álbum sin pistas. Ahora viaja en el
    // cuerpo, y esto lo comprueba contra el servidor real.
    final ServerCatalogController catalog = container.read(
      serverCatalogControllerProvider.notifier,
    );
    final ArtistSummaryResponse primero = (await artistsOnServer()).first;
    await catalog.loadArtist(primero.id);
    final Album album = container
        .read(serverCatalogControllerProvider)
        .artistDetailAlbums!
        .first;

    final AlbumPage page = await albumPage(album.id);

    expect(page.album, isNotNull);
    expect(page.album!.artistNames, isNotEmpty);
    expect(page.album!.artistNames, primero.name);
  });

  test('la misma grabación aparece en dos álbumes (relación N:M)', () async {
    // La relación `album_track` es N:M a propósito (ADR-0001 §2): la misma
    // grabación está en su álbum original y en un recopilatorio. La semilla lo
    // incluye justamente para que esto no sea solo una declaración del
    // esquema, y aquí se comprueba de punta a punta -- por la base, por el
    // JSON y ya dentro del modelo de la app.
    //
    // `variant_key` no se afirma aquí a propósito: el modelo de dominio de M0
    // no tiene dónde guardarlo (se parsea en `catalog_responses.dart` y se
    // descarta al mapear), así que no es observable desde el controlador. La
    // regla dura de explicit/clean se comprueba en el servidor, que es donde
    // vive la clave.
    final ServerCatalogController catalog = container.read(
      serverCatalogControllerProvider.notifier,
    );
    final List<ArtistSummaryResponse> artists = await artistsOnServer();

    final Map<String, Set<String>> albumesPorPista = <String, Set<String>>{};

    for (final ArtistSummaryResponse artist in artists) {
      await catalog.loadArtist(artist.id);
      final List<Album> albumes =
          container.read(serverCatalogControllerProvider).artistDetailAlbums ??
          <Album>[];
      for (final Album album in albumes) {
        for (final TrackListItemResponse item in rowsOf(
          await albumPage(album.id),
        )) {
          albumesPorPista
              .putIfAbsent(item.track.id, () => <String>{})
              .add(album.id);
        }
      }
    }

    expect(albumesPorPista, isNotEmpty);
    final Iterable<String> compartidas = albumesPorPista.entries
        .where((MapEntry<String, Set<String>> e) => e.value.length > 1)
        .map((MapEntry<String, Set<String>> e) => e.key);

    expect(
      compartidas,
      hasLength(1),
      reason:
          'la semilla pone exactamente una pista en dos álbumes (§5.3); si '
          'sale cero, la relación N:M no está llegando al cliente',
    );
  });
}
