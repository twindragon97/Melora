// Doble de `ExternalPageRepository` (M7 §3.1.1) sin red: registra las
// llamadas y devuelve lo que la prueba le dé. Sirve a los proveedores y,
// después, a las pantallas de C10 mientras no exista el servidor (S21/S22).

import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';

class FakeExternalPageRepository implements ExternalPageRepository {
  FakeExternalPageRepository({this.artistResult, this.albumResult});

  ExternalPageResult<ExternalArtistPage>? artistResult;
  ExternalPageResult<ExternalAlbumPage>? albumResult;

  /// `browse_id` de cada llamada, en orden.
  final List<String> artistCalls = <String>[];
  final List<String> albumCalls = <String>[];

  @override
  Future<ExternalPageResult<ExternalArtistPage>> artist({
    required String baseUrl,
    required String browseId,
  }) async {
    artistCalls.add(browseId);
    return artistResult!;
  }

  @override
  Future<ExternalPageResult<ExternalAlbumPage>> album({
    required String baseUrl,
    required String browseId,
  }) async {
    albumCalls.add(browseId);
    return albumResult!;
  }
}
