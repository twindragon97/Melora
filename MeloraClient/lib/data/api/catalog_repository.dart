/// Repositorio de catálogo (M6 §4, §7 paso 7): `GET /api/v1/artists`,
/// `GET /api/v1/artists/{artist_id}`, `GET /api/v1/albums/{album_id}`.
///
/// Los tres son **session-only** (m6-catalog.md §4: ningún permiso
/// `catalog.*` existe en el catálogo congelado de ADR-0006 §1), así que
/// reutilizan el mismo `Dio` de sesión que `auth_repository.dart`
/// (`sessionDioProvider`): `SessionInterceptor` ya les adjunta el `Bearer`
/// y ya refresca el token si hace falta, sin nada adicional aquí.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;
import 'catalog_responses.dart';
import 'catalog_result.dart';

abstract class CatalogRepository {
  /// `GET /api/v1/artists?limit=&cursor=`. [cursor] es opaco (ADR-0011 §3):
  /// se copia y se reenvía tal cual, nunca se construye ni se interpreta.
  Future<ArtistListResult> listArtists({
    required String baseUrl,
    int? limit,
    String? cursor,
  });

  /// `GET /api/v1/artists/{artist_id}`.
  Future<ArtistDetailResult> getArtist({
    required String baseUrl,
    required String artistId,
  });

  /// `GET /api/v1/albums/{album_id}`.
  Future<AlbumDetailResult> getAlbum({
    required String baseUrl,
    required String albumId,
  });
}

class DioCatalogRepository implements CatalogRepository {
  const DioCatalogRepository(this._dio);

  final Dio _dio;

  @override
  Future<ArtistListResult> listArtists({
    required String baseUrl,
    int? limit,
    String? cursor,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/artists',
        queryParameters: <String, dynamic>{'limit': ?limit, 'cursor': ?cursor},
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const ArtistListFailure(CatalogErrorCode.invalidResponse);
      }
      return ArtistListSuccess(ArtistListResponse.fromJson(body));
    } on DioException catch (exception) {
      return ArtistListFailure(_translate(exception));
    } catch (_) {
      // Catch de último recurso (B1, patrón de `auth_repository.dart`): un
      // `200` cuya forma no encaja lanza dentro de `fromJson`, y no puede
      // dejar a quien llama sin resultado.
      return const ArtistListFailure(CatalogErrorCode.invalidResponse);
    }
  }

  @override
  Future<ArtistDetailResult> getArtist({
    required String baseUrl,
    required String artistId,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/artists/$artistId',
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const ArtistDetailFailure(CatalogErrorCode.invalidResponse);
      }
      return ArtistDetailSuccess(ArtistDetailResponse.fromJson(body));
    } on DioException catch (exception) {
      return ArtistDetailFailure(_translate(exception));
    } catch (_) {
      return const ArtistDetailFailure(CatalogErrorCode.invalidResponse);
    }
  }

  @override
  Future<AlbumDetailResult> getAlbum({
    required String baseUrl,
    required String albumId,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/albums/$albumId',
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const AlbumDetailFailure(CatalogErrorCode.invalidResponse);
      }
      return AlbumDetailSuccess(AlbumDetailResponse.fromJson(body));
    } on DioException catch (exception) {
      return AlbumDetailFailure(_translate(exception));
    } catch (_) {
      return const AlbumDetailFailure(CatalogErrorCode.invalidResponse);
    }
  }

  String _trim(String baseUrl) => baseUrl.endsWith('/')
      ? baseUrl.substring(0, baseUrl.length - 1)
      : baseUrl;

  Map<String, dynamic>? _asJsonMap(dynamic data) =>
      data is Map<String, dynamic> ? data : null;

  /// Traduce el `code` de `problem+json` de `catalog.py` a
  /// [CatalogErrorCode]. Un `401` nunca llega aquí sin más:
  /// `SessionInterceptor` ya lo convierte en un reintento con el token
  /// nuevo o en el final de la sesión.
  CatalogErrorCode _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return CatalogErrorCode.network;
    }
    final Map<String, dynamic>? body = _asJsonMap(response.data);
    final Object? code = body?['code'];
    if (code is! String) {
      return CatalogErrorCode.network;
    }
    switch (code) {
      case 'not_found':
        return CatalogErrorCode.notFound;
      case 'validation.invalid_cursor':
        return CatalogErrorCode.invalidCursor;
      case 'unavailable':
        return CatalogErrorCode.unavailable;
      default:
        // Cualquier código que este cliente no reconozca todavía: fallo
        // genérico, nunca un cubo inventado (ADR-0011 §5).
        return CatalogErrorCode.network;
    }
  }
}

/// Igual que `authRepositoryProvider`: se construye una vez sobre el mismo
/// `Dio` de sesión, para que el `Bearer` y el refresco automático
/// (`SessionInterceptor`) funcionen sin nada adicional.
final Provider<CatalogRepository> catalogRepositoryProvider =
    Provider<CatalogRepository>((Ref ref) {
      return DioCatalogRepository(ref.watch(sessionDioProvider));
    });
