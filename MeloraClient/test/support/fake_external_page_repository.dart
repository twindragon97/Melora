// Doble de `ExternalPageRepository` (M7 §3.1.1) sin red: registra las
// llamadas y devuelve lo que la prueba le dé. Sirve a los proveedores y,
// después, a las pantallas de C10 mientras no exista el servidor (S21/S22).

import 'dart:async';

import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/search_responses.dart';

class FakeExternalPageRepository implements ExternalPageRepository {
  FakeExternalPageRepository({
    this.artistResult,
    this.albumResult,
    this.genreResult,
  });

  ExternalPageResult<ExternalArtistPage>? artistResult;
  ExternalPageResult<ExternalAlbumPage>? albumResult;
  ExternalPageResult<ExternalGenrePage>? genreResult;
  final List<String> genreCalls = <String>[];

  @override
  Future<ExternalPageResult<ExternalGenrePage>> genre({
    required String baseUrl,
    required String genre,
  }) async {
    genreCalls.add(genre);
    return genreResult!;
  }

  /// `browse_id` de cada llamada, en orden.
  final List<String> artistCalls = <String>[];

  /// `language` de cada llamada a `artist`, en orden.
  final List<String?> artistLanguages = <String?>[];
  final List<String> albumCalls = <String>[];

  /// Respuestas de `lookupTrackRows`, en orden; la última se repite. Sin
  /// ninguna, el servidor no conoce ninguna pista.
  List<ExternalPageResult<Map<String, TrackListItemResponse?>>> lookupResults =
      <ExternalPageResult<Map<String, TrackListItemResponse?>>>[];

  /// Si no es null, `lookupTrackRows` espera a que se complete antes de
  /// responder: simula una consulta de filas que aún no ha vuelto.
  Completer<void>? lookupGate;

  /// Índices (desde 0) de las consultas que lanzan en vez de responder.
  Set<int> lookupThrowsOnCalls = <int>{};

  /// `video_ids` de cada consulta, en orden.
  final List<List<String>> lookupCalls = <List<String>>[];

  @override
  Future<ExternalPageResult<Map<String, TrackListItemResponse?>>>
  lookupTrackRows({
    required String baseUrl,
    required List<String> videoIds,
  }) async {
    final int index = lookupCalls.length;
    lookupCalls.add(videoIds);
    await lookupGate?.future;
    if (lookupThrowsOnCalls.contains(index)) {
      throw StateError('lookup caído');
    }
    if (lookupResults.isEmpty) {
      return const ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
        <String, TrackListItemResponse?>{},
      );
    }
    return lookupResults[index < lookupResults.length
        ? index
        : lookupResults.length - 1];
  }

  @override
  Future<ExternalPageResult<ExternalArtistPage>> artist({
    required String baseUrl,
    required String browseId,
    String? language,
  }) async {
    artistCalls.add(browseId);
    artistLanguages.add(language);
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
