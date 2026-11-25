/// Repositorio de `POST /api/v1/admin/backups` (M25 P8, plan §2.3).
///
/// Sin cuerpo de petición. 202 es «arrancó» y el cliente sondea el estado; las
/// negativas llevan un `code` y de él depende si la pantalla puede ofrecer
/// «reintentar», así que ese dato vive aquí ([BackupRefusal.canRetry]) y no en
/// un `switch` de la pantalla. Aquí no hay textos de interfaz.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

/// Los nueve `code` de negativa que el servidor emite en este endpoint.
///
/// [canRetry] es verdadero cuando esperar o repetir puede arreglarlo, y falso
/// cuando hace falta que alguien actúe fuera de la app (`.env`, un volumen) o
/// mirar por qué falló antes de volver a pulsar.
enum BackupRefusal {
  busy('backup.busy', 409, canRetry: true),
  restorePending('backup.restore_pending', 409, canRetry: true),
  notConfigured('backup.not_configured', 409, canRetry: false),
  tooRecent('backup.too_recent', 409, canRetry: true),
  restoreUnverifiable('backup.restore_unverifiable', 503, canRetry: false),
  intervalUnverifiable('backup.interval_unverifiable', 503, canRetry: false),
  attemptMarkUnwritable('backup.attempt_mark_unwritable', 503, canRetry: false),
  unavailable('unavailable', 503, canRetry: true),
  failed('backup.failed', 500, canRetry: false);

  const BackupRefusal(this.code, this.statusCode, {required this.canRetry});

  final String code;

  /// El estado HTTP con el que el servidor emite este código hoy. Es solo
  /// documentación: el reconocimiento es por [code], porque un servidor que
  /// cambie el estado de un código (p. ej. `backup.failed` con 503) no debe
  /// colarse como un 503 desconocido y reintentable.
  final int statusCode;
  final bool canRetry;

  static BackupRefusal? fromCode(String? code) {
    for (final BackupRefusal refusal in BackupRefusal.values) {
      if (refusal.code == code) {
        return refusal;
      }
    }
    return null;
  }
}

sealed class BackupStartResult {
  const BackupStartResult();
}

/// 202: la pasada arrancó. [startedAt] es el instante que devuelve la respuesta,
/// o `null` si no vino o no se pudo leer.
///
/// **Y la pantalla lo usa para identificar la pasada** (D-402): el servidor
/// repite ese mismo instante en `last_manual_result_in_memory`, que es el único
/// sitio donde se ve que una pasada acabó **saltada** después de los 3 s en que
/// el `POST` ya respondió 202. La comparación es por **igualdad de instante**,
/// no de orden: sirve para saber que el recuerdo es de esta pulsación y no de la
/// anterior, que es el engaño del que avisa el propio servidor.
class BackupStartAccepted extends BackupStartResult {
  const BackupStartAccepted({this.startedAt});

  final DateTime? startedAt;
}

/// Una negativa que el cliente reconoce.
class BackupStartRefused extends BackupStartResult {
  const BackupStartRefused({
    required this.refusal,
    this.retryAfterSeconds,
    this.nextAllowedAt,
    this.retryAfterHeaderSeconds,
  });

  final BackupRefusal refusal;

  /// `retry_after_s` del cuerpo (`too_recent` y `unavailable`), redondeado
  /// hacia arriba.
  final int? retryAfterSeconds;

  /// `next_allowed_at` del cuerpo (solo `too_recent`).
  final DateTime? nextAllowedAt;

  /// Cabecera `Retry-After` (solo `too_recent`), en segundos.
  final int? retryAfterHeaderSeconds;

  bool get canRetry => refusal.canRetry;
}

/// Sin respuesta utilizable: fallo de red, un estado HTTP que este endpoint no
/// emite, o un `code` que el cliente no conoce (un servidor más nuevo). Nunca
/// se hace pasar por éxito.
///
/// [statusCode] es `null` si no hubo respuesta. [rawCode] es el `code` tal como
/// llegó, si lo hubo.
class BackupStartFailure extends BackupStartResult {
  const BackupStartFailure({this.statusCode, this.rawCode});

  final int? statusCode;
  final String? rawCode;

  /// Reintentar tiene sentido sin respuesta (red) o con un 503 desconocido:
  /// ambos son transitorios por su naturaleza. Cualquier otra cosa no se sabe
  /// arreglar pulsando de nuevo.
  bool get canRetry => statusCode == null || statusCode == 503;
}

abstract class BackupStartRepository {
  Future<BackupStartResult> start({required String baseUrl});
}

class DioBackupStartRepository implements BackupStartRepository {
  const DioBackupStartRepository(this._dio);

  final Dio _dio;

  @override
  Future<BackupStartResult> start({required String baseUrl}) async {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '$trimmed/api/v1/admin/backups',
      );
      return _fromResponse(response);
    } on DioException catch (error) {
      final Response<dynamic>? response = error.response;
      return response == null
          ? const BackupStartFailure()
          : _fromResponse(response);
    }
  }

  static BackupStartResult _fromResponse(Response<dynamic> response) {
    final int? statusCode = response.statusCode;
    final Object? body = response.data;
    final Map<String, dynamic>? fields = body is Map<String, dynamic>
        ? body
        : null;
    if (statusCode == 202) {
      return BackupStartAccepted(startedAt: _instant(fields?['started_at']));
    }
    final Object? rawCode = fields?['code'];
    final String? code = rawCode is String ? rawCode : null;
    final BackupRefusal? refusal = BackupRefusal.fromCode(code);
    if (refusal == null) {
      return BackupStartFailure(statusCode: statusCode, rawCode: code);
    }
    return BackupStartRefused(
      refusal: refusal,
      retryAfterSeconds: _seconds(fields?['retry_after_s']),
      nextAllowedAt: _instant(fields?['next_allowed_at']),
      retryAfterHeaderSeconds: int.tryParse(
        response.headers.value('retry-after') ?? '',
      ),
    );
  }

  static DateTime? _instant(Object? value) =>
      value is String ? DateTime.tryParse(value) : null;

  static int? _seconds(Object? value) => value is num ? value.ceil() : null;
}

final Provider<BackupStartRepository> backupStartRepositoryProvider =
    Provider<BackupStartRepository>((Ref ref) {
      return DioBackupStartRepository(ref.watch(sessionDioProvider));
    });
