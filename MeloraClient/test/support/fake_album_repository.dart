import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/external_page_repository.dart';

/// Doble de `AlbumRepository`: una respuesta por referencia pedida.
class FakeAlbumRepository implements AlbumRepository {
  FakeAlbumRepository(this.pages);

  final Map<String, ExternalPageResult<AlbumPage>> pages;

  /// Referencias pedidas, en orden.
  final List<String> calls = <String>[];

  @override
  Future<ExternalPageResult<AlbumPage>> page({
    required String baseUrl,
    required String ref,
  }) async {
    calls.add(ref);
    return pages[ref] ??
        const ExternalPageFailure<AlbumPage>(ExternalPageError.notFound);
  }
}
