/// Canje de un reset de credencial sin sesión
/// (`POST /api/v1/auth/credential-reset/redeem`, M24a-4). Pública: va por el
/// `Dio` de login, sin `SessionInterceptor`. Nunca registra el código ni la
/// contraseña.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart';

sealed class PasswordResetResult {
  const PasswordResetResult();
}

/// `204` sin cuerpo. No crea sesión.
class PasswordResetSuccess extends PasswordResetResult {
  const PasswordResetSuccess();
}

/// `400 auth.reset_invalid`. Genérico a propósito: código inexistente, usado,
/// revocado, caducado y también política de contraseña.
class PasswordResetInvalid extends PasswordResetResult {
  const PasswordResetInvalid();
}

/// `429`, con `Retry-After`.
class PasswordResetRateLimited extends PasswordResetResult {
  const PasswordResetRateLimited(this.retryAfter);

  final Duration retryAfter;
}

/// `503`: el servidor no puede canjear ahora.
class PasswordResetUnavailable extends PasswordResetResult {
  const PasswordResetUnavailable();
}

/// Sin red, `5xx` genérico o un cuerpo que no encaja con el contrato.
class PasswordResetFailure extends PasswordResetResult {
  const PasswordResetFailure();
}

abstract class PasswordResetRepository {
  /// [code] ya viene normalizado; [newPassword] va tal cual, sin recortar.
  /// Nunca lanza.
  Future<PasswordResetResult> redeem({
    required String baseUrl,
    required String code,
    required String newPassword,
  });
}

class DioPasswordResetRepository implements PasswordResetRepository {
  const DioPasswordResetRepository(this._dio);

  final Dio _dio;

  @override
  Future<PasswordResetResult> redeem({
    required String baseUrl,
    required String code,
    required String newPassword,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/auth/credential-reset/redeem',
        data: <String, dynamic>{'code': code, 'new_password': newPassword},
      );
      return response.statusCode == 204
          ? const PasswordResetSuccess()
          : const PasswordResetFailure();
    } on DioException catch (exception) {
      return _translate(exception);
    } catch (_) {
      return const PasswordResetFailure();
    }
  }

  PasswordResetResult _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return const PasswordResetFailure();
    }
    final Object? body = response.data;
    final Object? code = body is Map<String, dynamic> ? body['code'] : null;
    return switch (response.statusCode) {
      400 when code == 'auth.reset_invalid' => const PasswordResetInvalid(),
      429 => PasswordResetRateLimited(_retryAfter(response)),
      503 => const PasswordResetUnavailable(),
      _ => const PasswordResetFailure(),
    };
  }

  Duration _retryAfter(Response<dynamic> response) {
    final String? header = response.headers.value('retry-after');
    final int? seconds = header == null ? null : int.tryParse(header.trim());
    if (seconds == null || seconds < 0) {
      return kDefaultLoginRetryAfter;
    }
    return Duration(seconds: seconds);
  }

  String _trim(String baseUrl) => baseUrl.endsWith('/')
      ? baseUrl.substring(0, baseUrl.length - 1)
      : baseUrl;
}

final Provider<PasswordResetRepository> passwordResetRepositoryProvider =
    Provider<PasswordResetRepository>((Ref ref) {
      return DioPasswordResetRepository(ref.watch(loginDioProvider));
    });
