/// Perfil propio: `PATCH /api/v1/me/profile` y el avatar
/// (`PUT`/`DELETE`/`GET /api/v1/me/avatar`), M24a-1b C3.
///
/// Vive en `data/api/` porque es el único sitio que puede usar `dio`
/// (ADR-0016). Traduce HTTP a resultados cerrados; la pantalla decide qué
/// mostrar y dónde. Nunca lanza.
library;

import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

sealed class ProfileUpdateResult {
  const ProfileUpdateResult();
}

/// `204`.
class ProfileUpdated extends ProfileUpdateResult {
  const ProfileUpdated();
}

/// `400 users.display_name_invalid`.
class ProfileNameInvalid extends ProfileUpdateResult {
  const ProfileNameInvalid();
}

/// `429 rate_limited`.
class ProfileRateLimited extends ProfileUpdateResult {
  const ProfileRateLimited();
}

/// `503 unavailable`.
class ProfileUnavailable extends ProfileUpdateResult {
  const ProfileUnavailable();
}

/// Sin respuesta o cualquier código que este cliente no conozca.
class ProfileFailure extends ProfileUpdateResult {
  const ProfileFailure();
}

sealed class AvatarResult {
  const AvatarResult();
}

/// `200 {"avatar_version": ...}`.
class AvatarUploaded extends AvatarResult {
  const AvatarUploaded(this.version);
  final String version;
}

/// `204` de `DELETE` (idempotente).
class AvatarRemoved extends AvatarResult {
  const AvatarRemoved();
}

/// `413 users.avatar_too_large`.
class AvatarTooLarge extends AvatarResult {
  const AvatarTooLarge();
}

/// `415 users.avatar_unsupported`.
class AvatarUnsupported extends AvatarResult {
  const AvatarUnsupported();
}

/// `422 users.avatar_too_many_pixels`.
class AvatarTooManyPixels extends AvatarResult {
  const AvatarTooManyPixels();
}

/// `429 rate_limited`.
class AvatarRateLimited extends AvatarResult {
  const AvatarRateLimited();
}

/// `503 unavailable`.
class AvatarUnavailable extends AvatarResult {
  const AvatarUnavailable();
}

/// Sin respuesta, `200` sin versión o un código desconocido.
class AvatarFailure extends AvatarResult {
  const AvatarFailure();
}

class ProfileRepository {
  const ProfileRepository(this._dio);

  final Dio _dio;

  /// [displayName] `null` restablece el nombre al nombre de usuario.
  Future<ProfileUpdateResult> updateDisplayName({
    required String baseUrl,
    required String? displayName,
  }) async {
    try {
      await _dio.patch<dynamic>(
        '${_trim(baseUrl)}/api/v1/me/profile',
        data: <String, dynamic>{'display_name': displayName},
      );
      return const ProfileUpdated();
    } on DioException catch (exception) {
      return switch (_code(exception)) {
        'users.display_name_invalid' => const ProfileNameInvalid(),
        'rate_limited' => const ProfileRateLimited(),
        'unavailable' => const ProfileUnavailable(),
        _ => const ProfileFailure(),
      };
    } catch (_) {
      return const ProfileFailure();
    }
  }

  /// El cuerpo es la imagen cruda; el servidor decide el tipo por contenido.
  Future<AvatarResult> uploadAvatar({
    required String baseUrl,
    required Uint8List bytes,
  }) async {
    try {
      final Response<dynamic> response = await _dio.put<dynamic>(
        '${_trim(baseUrl)}/api/v1/me/avatar',
        data: Stream<List<int>>.value(bytes),
        options: Options(
          contentType: 'application/octet-stream',
          headers: <String, Object>{Headers.contentLengthHeader: bytes.length},
        ),
      );
      final Object? body = response.data;
      final Object? version = body is Map ? body['avatar_version'] : null;
      return version is String && version.isNotEmpty
          ? AvatarUploaded(version)
          : const AvatarFailure();
    } on DioException catch (exception) {
      return switch (_code(exception)) {
        'users.avatar_too_large' => const AvatarTooLarge(),
        'users.avatar_unsupported' => const AvatarUnsupported(),
        'users.avatar_too_many_pixels' => const AvatarTooManyPixels(),
        'rate_limited' => const AvatarRateLimited(),
        'unavailable' => const AvatarUnavailable(),
        _ => const AvatarFailure(),
      };
    } catch (_) {
      return const AvatarFailure();
    }
  }

  Future<AvatarResult> removeAvatar({required String baseUrl}) async {
    try {
      await _dio.delete<dynamic>('${_trim(baseUrl)}/api/v1/me/avatar');
      return const AvatarRemoved();
    } on DioException catch (exception) {
      return switch (_code(exception)) {
        'rate_limited' => const AvatarRateLimited(),
        'unavailable' => const AvatarUnavailable(),
        _ => const AvatarFailure(),
      };
    } catch (_) {
      return const AvatarFailure();
    }
  }

  /// Los bytes de la foto propia, o `null` si no hay (`404`). Cualquier otro
  /// fallo se propaga: devolver `null` aquí lo cachearía como «sin foto» y un
  /// 503 pasajero dejaría la inicial hasta reiniciar.
  Future<Uint8List?> fetchAvatar({required String baseUrl}) async {
    try {
      final Response<List<int>> response = await _dio.get<List<int>>(
        '${_trim(baseUrl)}/api/v1/me/avatar',
        options: Options(responseType: ResponseType.bytes),
      );
      final List<int>? data = response.data;
      return data == null || data.isEmpty ? null : Uint8List.fromList(data);
    } on DioException catch (exception) {
      if (exception.response?.statusCode == 404) {
        return null;
      }
      rethrow;
    }
  }

  static Object? _code(DioException exception) {
    final Object? body = exception.response?.data;
    return body is Map ? body['code'] : null;
  }

  static String _trim(String baseUrl) => baseUrl.endsWith('/')
      ? baseUrl.substring(0, baseUrl.length - 1)
      : baseUrl;
}

const int _maxAvatarFetchRetries = 10;
const Duration _firstAvatarRetryDelay = Duration(milliseconds: 200);
const Duration _maxAvatarRetryDelay = Duration(seconds: 6);

/// Reintento de la descarga de la foto propia: retroceso exponencial para
/// fallos de red o 5xx, y ninguno para un 4xx, que no cambia por insistir.
Duration? ownAvatarRetry(int retryCount, Object error) {
  if (retryCount >= _maxAvatarFetchRetries) {
    return null;
  }
  if (error is DioException) {
    final int? status = error.response?.statusCode;
    if (status != null && status >= 400 && status < 500) {
      return null;
    }
  }
  final Duration delay = _firstAvatarRetryDelay * (1 << retryCount);
  return delay > _maxAvatarRetryDelay ? _maxAvatarRetryDelay : delay;
}

final Provider<ProfileRepository> profileRepositoryProvider =
    Provider<ProfileRepository>((Ref ref) {
      return ProfileRepository(ref.watch(sessionDioProvider));
    });
