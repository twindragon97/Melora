/// `POST /api/v1/me/now-playing` (M22 C1, `m22-scrobbling.md` §2.4 y §9.6).
///
/// El servidor contesta `204` casi siempre y nunca `429`: nada lo reintentaría.
/// Aquí no se reintenta ni se informa de fallos; un `401` lo gestiona el
/// interceptor de sesión (refresco y repetición internos, no de producto).
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

abstract class NowPlayingRepository {
  /// Avisa de que [trackId] empieza a sonar. Nunca lanza.
  Future<void> send({required String baseUrl, required String trackId});
}

class DioNowPlayingRepository implements NowPlayingRepository {
  const DioNowPlayingRepository(this._dio);

  final Dio _dio;

  @override
  Future<void> send({required String baseUrl, required String trackId}) async {
    final String root = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    try {
      await _dio.post<dynamic>(
        '$root/api/v1/me/now-playing',
        data: <String, Object?>{'track_id': trackId},
      );
    } on DioException {
      // Descartado a propósito: un aviso de «ahora suena» perdido no se ve ni
      // se reintenta (§9.6).
    }
  }
}

final Provider<NowPlayingRepository> nowPlayingRepositoryProvider =
    Provider<NowPlayingRepository>((Ref ref) {
      return DioNowPlayingRepository(ref.watch(sessionDioProvider));
    });
