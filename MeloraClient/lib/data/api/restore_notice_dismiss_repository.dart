/// Repositorio de `POST /api/v1/admin/backups/restore-notice/dismiss`.
///
/// Sin cuerpo. 204 es «retirado o no había»: ambos dejan el aviso fuera. Las
/// negativas llevan el `code` del problema (`unavailable`,
/// `backup.restore_notice_unremovable` y `backup.restore_notice_unverifiable`,
/// las dos con 503).
/// Aquí no hay textos de interfaz.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

sealed class RestoreNoticeDismissResult {
  const RestoreNoticeDismissResult();
}

class RestoreNoticeDismissed extends RestoreNoticeDismissResult {
  const RestoreNoticeDismissed();
}

/// Sin descarte. [statusCode] es `null` si no hubo respuesta (red); [code] es el
/// `code` del problema tal como llegó, si lo hubo.
class RestoreNoticeDismissFailure extends RestoreNoticeDismissResult {
  const RestoreNoticeDismissFailure({this.statusCode, this.code});

  final int? statusCode;
  final String? code;

  bool get isForbidden => statusCode == 403;

  /// Con el aviso imposible de retirar, repetir no lo arregla.
  bool get isUnremovable => code == 'backup.restore_notice_unremovable';

  /// El aviso del servidor es ilegible: lo arregla el operador en el volumen,
  /// repetir no cambia nada.
  bool get isUnverifiable => code == 'backup.restore_notice_unverifiable';

  /// El servidor contestó, así que no es un problema de red.
  bool get hasResponse => statusCode != null;

  /// Sin respuesta o 503 que no es «no retirable» ni «ilegible»: transitorio.
  bool get canRetry =>
      !isUnremovable &&
      !isUnverifiable &&
      (statusCode == null || statusCode == 503);
}

abstract class RestoreNoticeDismissRepository {
  Future<RestoreNoticeDismissResult> dismiss({required String baseUrl});
}

class DioRestoreNoticeDismissRepository
    implements RestoreNoticeDismissRepository {
  const DioRestoreNoticeDismissRepository(this._dio);

  final Dio _dio;

  @override
  Future<RestoreNoticeDismissResult> dismiss({required String baseUrl}) async {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '$trimmed/api/v1/admin/backups/restore-notice/dismiss',
      );
      return _fromResponse(response);
    } on DioException catch (error) {
      final Response<dynamic>? response = error.response;
      return response == null
          ? const RestoreNoticeDismissFailure()
          : _fromResponse(response);
    }
  }

  static RestoreNoticeDismissResult _fromResponse(Response<dynamic> response) {
    final int? statusCode = response.statusCode;
    if (statusCode == 204) {
      return const RestoreNoticeDismissed();
    }
    final Object? body = response.data;
    final Object? rawCode = body is Map<String, dynamic> ? body['code'] : null;
    return RestoreNoticeDismissFailure(
      statusCode: statusCode,
      code: rawCode is String ? rawCode : null,
    );
  }
}

final Provider<RestoreNoticeDismissRepository>
restoreNoticeDismissRepositoryProvider =
    Provider<RestoreNoticeDismissRepository>((Ref ref) {
      return DioRestoreNoticeDismissRepository(ref.watch(sessionDioProvider));
    });
