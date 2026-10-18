/// Repositorio de las páginas externas (M7 §3.1.1, D-155):
/// `GET /api/v1/external/artists/{browse_id}` y
/// `GET /api/v1/external/albums/{browse_id}`.
///
/// Mismo patrón que `search_repository.dart` (`Dio` de sesión). `browse_id` es
/// una entrada no confiable que el servidor pasa al proveedor: aquí se valida
/// con el mismo criterio que el servidor (defensa en profundidad) y un valor
/// fuera de formato falla **sin tocar la red**, además de no poder alterar la
/// ruta con `/`, `..` o `?`.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;
import 'catalog_responses.dart' show TrackListItemResponse;
import 'search_responses.dart';

/// `UC` + 22 caracteres del alfabeto de YouTube.
final RegExp _artistBrowseId = RegExp(r'^UC[A-Za-z0-9_-]{22}$');

/// `MPREb_` + de 1 a 32 caracteres, igual que el servidor
/// (`providers/youtube_music.py`).
final RegExp _albumBrowseId = RegExp(r'^MPREb_[A-Za-z0-9_-]{1,32}$');

/// Formato de `video_id` que acepta `POST /catalog/track-rows/lookup`.
final RegExp _videoId = RegExp(r'^[A-Za-z0-9_-]{11}$');

/// Tope de ids por consulta del servidor.
const int maxLookupVideoIds = 200;

bool isValidExternalArtistBrowseId(String browseId) =>
    _artistBrowseId.hasMatch(browseId);

bool isValidExternalAlbumBrowseId(String browseId) =>
    _albumBrowseId.hasMatch(browseId);

/// Los tres géneros del servidor (§3.1.3, D-151). [title] es el texto de la
/// casilla de Browse; [tileId] es el id de esa casilla.
enum ExternalGenre {
  rock(wireValue: 'rock', title: 'Rock', tileId: 'genre-rock'),
  metal(wireValue: 'metal', title: 'Metal', tileId: 'genre-metal'),
  classical(
    wireValue: 'classical',
    title: 'Classics',
    tileId: 'genre-classics',
  );

  const ExternalGenre({
    required this.wireValue,
    required this.title,
    required this.tileId,
  });

  final String wireValue;
  final String title;
  final String tileId;

  static ExternalGenre? fromWireValue(String value) {
    for (final ExternalGenre genre in values) {
      if (genre.wireValue == value) {
        return genre;
      }
    }
    return null;
  }

  static ExternalGenre? fromTileId(String tileId) {
    for (final ExternalGenre genre in values) {
      if (genre.tileId == tileId) {
        return genre;
      }
    }
    return null;
  }
}

enum ExternalPageError {
  /// Identificador fuera de formato (`browse_id` o género, local y sin red) o
  /// `422` del servidor.
  invalidBrowseId,

  /// `404`: el proveedor no conoce ese artista o álbum.
  notFound,

  /// `503` del servidor propio.
  unavailable,

  /// Sin respuesta o error sin interpretar.
  network,

  /// `200` con un cuerpo que no encaja con el contrato.
  invalidResponse,
}

/// `unavailable` y `rate_limited` del proveedor **no** son fallos aquí: llegan
/// como `200` y viven en `externalStatus` de la página.
sealed class ExternalPageResult<Page> {
  const ExternalPageResult();
}

class ExternalPageSuccess<Page> extends ExternalPageResult<Page> {
  const ExternalPageSuccess(this.page);

  final Page page;
}

class ExternalPageFailure<Page> extends ExternalPageResult<Page> {
  const ExternalPageFailure(this.error);

  final ExternalPageError error;
}

abstract class ExternalPageRepository {
  Future<ExternalPageResult<ExternalArtistPage>> artist({
    required String baseUrl,
    required String browseId,
    String? language,
  });

  Future<ExternalPageResult<ExternalAlbumPage>> album({
    required String baseUrl,
    required String browseId,
  });

  /// [genre] llega como texto (viene de la ruta) y se valida aquí.
  Future<ExternalPageResult<ExternalGenrePage>> genre({
    required String baseUrl,
    required String genre,
  });

  /// `POST /api/v1/catalog/track-rows/lookup` (M10 v2 S1): la fila del catálogo
  /// de cada `video_id`, o `null` si el servidor aún no la tiene. Sólo base de
  /// datos: no toca al proveedor ni gasta cupo de búsqueda, a diferencia de
  /// [album]. Ids fuera de formato se descartan antes de salir; sin ninguno
  /// válido no hay red.
  Future<ExternalPageResult<Map<String, TrackListItemResponse?>>>
  lookupTrackRows({required String baseUrl, required List<String> videoIds});
}

class DioExternalPageRepository implements ExternalPageRepository {
  const DioExternalPageRepository(this._dio);

  final Dio _dio;

  @override
  Future<ExternalPageResult<ExternalArtistPage>> artist({
    required String baseUrl,
    required String browseId,
    String? language,
  }) {
    if (!isValidExternalArtistBrowseId(browseId)) {
      return Future.value(
        const ExternalPageFailure<ExternalArtistPage>(
          ExternalPageError.invalidBrowseId,
        ),
      );
    }
    return _get(
      '${_trim(baseUrl)}/api/v1/external/artists/$browseId',
      ExternalArtistPage.fromJson,
      queryParameters: <String, dynamic>{'language': ?language},
    );
  }

  @override
  Future<ExternalPageResult<ExternalAlbumPage>> album({
    required String baseUrl,
    required String browseId,
  }) {
    if (!isValidExternalAlbumBrowseId(browseId)) {
      return Future.value(
        const ExternalPageFailure<ExternalAlbumPage>(
          ExternalPageError.invalidBrowseId,
        ),
      );
    }
    return _get(
      '${_trim(baseUrl)}/api/v1/external/albums/$browseId',
      ExternalAlbumPage.fromJson,
    );
  }

  @override
  Future<ExternalPageResult<ExternalGenrePage>> genre({
    required String baseUrl,
    required String genre,
  }) {
    final ExternalGenre? known = ExternalGenre.fromWireValue(genre);
    if (known == null) {
      return Future.value(
        const ExternalPageFailure<ExternalGenrePage>(
          ExternalPageError.invalidBrowseId,
        ),
      );
    }
    return _get(
      '${_trim(baseUrl)}/api/v1/genres/${known.wireValue}',
      ExternalGenrePage.fromJson,
    );
  }

  @override
  Future<ExternalPageResult<Map<String, TrackListItemResponse?>>>
  lookupTrackRows({
    required String baseUrl,
    required List<String> videoIds,
  }) async {
    final List<String> valid = <String>{
      for (final String id in videoIds)
        if (_videoId.hasMatch(id)) id,
    }.take(maxLookupVideoIds).toList(growable: false);
    if (valid.isEmpty) {
      return const ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
        <String, TrackListItemResponse?>{},
      );
    }
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/catalog/track-rows/lookup',
        data: <String, dynamic>{'video_ids': valid},
      );
      final Object? body = response.data;
      final Object? rows = body is Map<String, dynamic> ? body['rows'] : null;
      if (rows is! Map<String, dynamic>) {
        return const ExternalPageFailure<Map<String, TrackListItemResponse?>>(
          ExternalPageError.invalidResponse,
        );
      }
      // Tolerante: una fila que no se entiende cuenta como «aún no está» y
      // se vuelve a preguntar en el siguiente pulso, no tumba las demás.
      return ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
        <String, TrackListItemResponse?>{
          for (final String id in valid)
            if (rows.containsKey(id)) id: _tryParseRow(rows[id]),
        },
      );
    } on DioException catch (exception) {
      return ExternalPageFailure<Map<String, TrackListItemResponse?>>(
        _translate(exception),
      );
    }
  }

  TrackListItemResponse? _tryParseRow(Object? raw) {
    if (raw is! Map<String, dynamic>) {
      return null;
    }
    try {
      return TrackListItemResponse.fromJson(raw);
    } on FormatException {
      return null;
    }
  }

  Future<ExternalPageResult<Page>> _get<Page>(
    String url,
    Page Function(Map<String, dynamic>) parse, {
    Map<String, dynamic>? queryParameters,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        url,
        queryParameters: queryParameters,
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return ExternalPageFailure<Page>(ExternalPageError.invalidResponse);
      }
      return ExternalPageSuccess<Page>(parse(body));
    } on DioException catch (exception) {
      return ExternalPageFailure<Page>(_translate(exception));
    } on FormatException {
      return ExternalPageFailure<Page>(ExternalPageError.invalidResponse);
    }
  }

  String _trim(String baseUrl) => baseUrl.endsWith('/')
      ? baseUrl.substring(0, baseUrl.length - 1)
      : baseUrl;

  ExternalPageError _translate(DioException exception) {
    return switch (exception.response?.statusCode) {
      404 => ExternalPageError.notFound,
      422 => ExternalPageError.invalidBrowseId,
      503 => ExternalPageError.unavailable,
      _ => ExternalPageError.network,
    };
  }
}

final Provider<ExternalPageRepository> externalPageRepositoryProvider =
    Provider<ExternalPageRepository>((Ref ref) {
      return DioExternalPageRepository(ref.watch(sessionDioProvider));
    });
