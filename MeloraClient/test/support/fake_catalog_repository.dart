// Doble de transporte para pruebas de `ServerCatalogController` (M6):
// implementa `CatalogRepository` sin tocar la red, así que estas pruebas
// nunca dependen de que haya un servidor levantado. Mismo patrón que
// `FakeAuthRepository`.

import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';

typedef ListArtistsHandler =
    Future<ArtistListResult> Function({
      required String baseUrl,
      int? limit,
      String? cursor,
    });

typedef GetArtistHandler =
    Future<ArtistDetailResult> Function({
      required String baseUrl,
      required String artistId,
    });

Future<ArtistListResult> _emptyArtistList({
  required String baseUrl,
  int? limit,
  String? cursor,
}) async {
  return const ArtistListSuccess(
    ArtistListResponse(items: <ArtistSummaryResponse>[], nextCursor: null),
  );
}

Future<ArtistDetailResult> _unexpectedGetArtist({
  required String baseUrl,
  required String artistId,
}) {
  throw UnimplementedError(
    'FakeCatalogRepository.getArtist() no tiene handler: pásale uno si la '
    'prueba lo necesita.',
  );
}

class FakeCatalogRepository implements CatalogRepository {
  FakeCatalogRepository({
    ListArtistsHandler? listArtistsHandler,
    GetArtistHandler? getArtistHandler,
  }) : _listArtistsHandler = listArtistsHandler ?? _emptyArtistList,
       _getArtistHandler = getArtistHandler ?? _unexpectedGetArtist;

  final ListArtistsHandler _listArtistsHandler;
  final GetArtistHandler _getArtistHandler;

  @override
  Future<ArtistListResult> listArtists({
    required String baseUrl,
    int? limit,
    String? cursor,
  }) => _listArtistsHandler(baseUrl: baseUrl, limit: limit, cursor: cursor);

  @override
  Future<ArtistDetailResult> getArtist({
    required String baseUrl,
    required String artistId,
  }) => _getArtistHandler(baseUrl: baseUrl, artistId: artistId);
}

/// Un `ArtistSummaryResponse` de prueba, con valores por defecto legibles.
ArtistSummaryResponse buildArtistSummary({
  String id = 'artist-1',
  String name = 'Test Artist',
  String? disambiguation,
}) {
  return ArtistSummaryResponse(
    id: id,
    name: name,
    disambiguation: disambiguation,
  );
}
