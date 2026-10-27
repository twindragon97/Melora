/// `GET /api/v1/albums/{ref}` (vista única de álbum, §2.1).
///
/// Los fallos usan los tipos de [ExternalPageRepository]: `404` (ref inválida
/// o álbum inexistente) es `notFound` y ambos códigos acaban en el mismo
/// `EmptyState`, así que no hace falta leer el cuerpo del error.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'album_page.dart';
import 'auth_repository.dart' show sessionDioProvider;
import 'external_page_repository.dart'
    show
        ExternalPageError,
        ExternalPageFailure,
        ExternalPageResult,
        ExternalPageSuccess;

abstract class AlbumRepository {
  Future<ExternalPageResult<AlbumPage>> page({
    required String baseUrl,
    required String ref,
  });
}

class DioAlbumRepository implements AlbumRepository {
  const DioAlbumRepository(this._dio);

  final Dio _dio;

  @override
  Future<ExternalPageResult<AlbumPage>> page({
    required String baseUrl,
    required String ref,
  }) async {
    final String root = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '$root/api/v1/albums/${Uri.encodeComponent(ref)}',
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const ExternalPageFailure<AlbumPage>(
          ExternalPageError.invalidResponse,
        );
      }
      return ExternalPageSuccess<AlbumPage>(AlbumPage.fromJson(body));
    } on DioException catch (exception) {
      return ExternalPageFailure<AlbumPage>(
        switch (exception.response?.statusCode) {
          404 => ExternalPageError.notFound,
          422 => ExternalPageError.invalidBrowseId,
          503 => ExternalPageError.unavailable,
          _ => ExternalPageError.network,
        },
      );
    } on FormatException {
      return const ExternalPageFailure<AlbumPage>(
        ExternalPageError.invalidResponse,
      );
    }
  }
}

final Provider<AlbumRepository> albumRepositoryProvider =
    Provider<AlbumRepository>((Ref ref) {
      return DioAlbumRepository(ref.watch(sessionDioProvider));
    });
