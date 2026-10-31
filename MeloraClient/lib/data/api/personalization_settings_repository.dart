/// Repositorio de `/api/v1/me/personalization/settings` (M23a C2,
/// `m23a-signals.md` §8).
///
/// `GET` responde `{"use_listening_history": bool}` (`true` si el usuario no
/// tiene fila); `PUT` con el mismo cuerpo responde con el valor guardado.
/// Resultado sellado y cero excepciones hacia fuera, como el de Last.fm.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

enum PersonalizationSettingsErrorCode {
  /// Sin respuesta útil: red, plazo o un 5xx. No dice si el servidor guardó.
  network,

  /// Respuesta 4xx (422, 429...): el servidor descartó la petición.
  rejected,

  /// Cuerpo que no es `{"use_listening_history": bool}`.
  invalidResponse,
}

sealed class PersonalizationSettingsResult {
  const PersonalizationSettingsResult();
}

class PersonalizationSettingsSuccess extends PersonalizationSettingsResult {
  const PersonalizationSettingsSuccess({required this.useListeningHistory});

  final bool useListeningHistory;
}

class PersonalizationSettingsFailure extends PersonalizationSettingsResult {
  const PersonalizationSettingsFailure(this.code);

  final PersonalizationSettingsErrorCode code;
}

abstract class PersonalizationSettingsRepository {
  Future<PersonalizationSettingsResult> read({required String baseUrl});

  Future<PersonalizationSettingsResult> write({
    required String baseUrl,
    required bool useListeningHistory,
  });
}

class DioPersonalizationSettingsRepository
    implements PersonalizationSettingsRepository {
  const DioPersonalizationSettingsRepository(this._dio);

  final Dio _dio;

  @override
  Future<PersonalizationSettingsResult> read({required String baseUrl}) {
    return _send(() => _dio.get<dynamic>(_url(baseUrl)));
  }

  @override
  Future<PersonalizationSettingsResult> write({
    required String baseUrl,
    required bool useListeningHistory,
  }) {
    return _send(
      () => _dio.put<dynamic>(
        _url(baseUrl),
        data: <String, dynamic>{'use_listening_history': useListeningHistory},
      ),
    );
  }

  String _url(String baseUrl) {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return '$trimmed/api/v1/me/personalization/settings';
  }

  Future<PersonalizationSettingsResult> _send(
    Future<Response<dynamic>> Function() request,
  ) async {
    try {
      final Response<dynamic> response = await request();
      final Object? body = response.data;
      final Object? value = body is Map<String, dynamic>
          ? body['use_listening_history']
          : null;
      if (value is! bool) {
        return const PersonalizationSettingsFailure(
          PersonalizationSettingsErrorCode.invalidResponse,
        );
      }
      return PersonalizationSettingsSuccess(useListeningHistory: value);
    } on DioException catch (exception) {
      // Sólo un 4xx dice que el servidor miró la petición y la descartó. Un
      // 502/504 de un proxy puede venir con el PUT ya aplicado.
      final int? status = exception.response?.statusCode;
      final bool isClientError =
          status != null && status >= 400 && status < 500;
      return PersonalizationSettingsFailure(
        isClientError
            ? PersonalizationSettingsErrorCode.rejected
            : PersonalizationSettingsErrorCode.network,
      );
    }
  }
}

final Provider<PersonalizationSettingsRepository>
personalizationSettingsRepositoryProvider =
    Provider<PersonalizationSettingsRepository>((Ref ref) {
      return DioPersonalizationSettingsRepository(
        ref.watch(sessionDioProvider),
      );
    });
