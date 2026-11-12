/// Repositorio de los ajustes de servidor de administración (M24b C5, spec
/// `m24b-instance.md` §1 marcos 06/07):
///
/// - `GET`/`PUT /api/v1/admin/settings/audit-retention`;
/// - `GET /api/v1/admin/status/security-journal`.
///
/// Un fallo de lectura nunca se rellena con una cifra inventada: devuelve
/// `null` y la pantalla lo pinta como «Couldn't load».
library;

import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

/// Estado del diario de seguridad. Solo hechos: el texto lo decide la pantalla.
class SecurityJournalStatus {
  const SecurityJournalStatus({
    required this.hasAlarm,
    required this.pendingLines,
    required this.oldestPendingAgeSeconds,
    required this.isWritable,
  });

  final bool hasAlarm;
  final int pendingLines;
  final int? oldestPendingAgeSeconds;
  final bool isWritable;

  /// Hace falta mirarlo: no se puede escribir o el servidor levantó la alarma.
  bool get needsAttention => !isWritable || hasAlarm;

  /// `null` si el cuerpo no tiene la forma del contrato.
  static SecurityJournalStatus? fromJson(Object? json) {
    if (json is! Map<String, dynamic>) {
      return null;
    }
    final Object? alarm = json['alarm'];
    final Object? pending = json['pending_lines'];
    final Object? age = json['oldest_pending_age_seconds'];
    final Object? writable = json['is_writable'];
    if (alarm is! bool ||
        pending is! int ||
        pending < 0 ||
        writable is! bool ||
        (age != null && (age is! int || age < 0))) {
      return null;
    }
    return SecurityJournalStatus(
      hasAlarm: alarm,
      pendingLines: pending,
      oldestPendingAgeSeconds: age as int?,
      isWritable: writable,
    );
  }
}

sealed class RetentionChangeResult {
  const RetentionChangeResult();
}

class RetentionChanged extends RetentionChangeResult {
  const RetentionChanged({required this.days});

  final int days;
}

/// `403 auth.reauth_required`: hay que confirmar la contraseña y reintentar.
class RetentionReauthRequired extends RetentionChangeResult {
  const RetentionReauthRequired();
}

/// `422` con `below_minimum` sobre `retention_days`.
class RetentionBelowMinimum extends RetentionChangeResult {
  const RetentionBelowMinimum();
}

/// Más días de los que el servidor admite (`less_than_equal`), o el cliente los
/// rechazó antes de enviar.
class RetentionAboveMaximum extends RetentionChangeResult {
  const RetentionAboveMaximum();
}

/// Cualquier otro `422` sobre `retention_days`: el valor no es un número válido.
class RetentionInvalidDays extends RetentionChangeResult {
  const RetentionInvalidDays();
}

/// `403` distinto de la reautenticación: la cuenta ya no puede cambiarlo.
class RetentionPermissionDenied extends RetentionChangeResult {
  const RetentionPermissionDenied();
}

/// No hubo respuesta (red), 5xx o un cuerpo que no es el contrato.
/// [reachedServer] separa «no llegó» de «llegó y falló».
class RetentionChangeFailure extends RetentionChangeResult {
  const RetentionChangeFailure({required this.reachedServer});

  final bool reachedServer;
}

/// Un 2xx cuyo cuerpo no se pudo interpretar: el servidor casi seguro aplicó el
/// cambio, así que no se puede decir que no cambió nada.
class RetentionChangeUnconfirmed extends RetentionChangeResult {
  const RetentionChangeUnconfirmed();
}

/// Tope de días que acepta el servidor (`_RETENTION_DAYS_SANITY_MAXIMUM`).
const int retentionMaximumDays = 36500;

class ServerSettingsRepository {
  const ServerSettingsRepository(this._dio);

  final Dio _dio;

  /// Los días de retención, o `null` si no se pudieron leer.
  Future<int?> fetchAuditRetention({required String baseUrl}) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/settings/audit-retention',
      );
      return _daysOf(response.data, 'retention_days');
    } on DioException {
      return null;
    }
  }

  Future<RetentionChangeResult> changeAuditRetention({
    required String baseUrl,
    required int days,
  }) async {
    try {
      final Response<dynamic> response = await _dio.put<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/settings/audit-retention',
        data: <String, int>{'retention_days': days},
      );
      final int? saved = _daysOf(response.data, 'retention_days');
      if (saved == null) {
        return const RetentionChangeUnconfirmed();
      }
      return RetentionChanged(days: saved);
    } on DioException catch (exception) {
      final int? status = exception.response?.statusCode;
      // Dio no pudo decodificar el cuerpo de una respuesta que llegó bien.
      if (exception.error is FormatException) {
        return const RetentionChangeUnconfirmed();
      }
      final Object? body = _decode(exception.response?.data);
      if (status == 403) {
        return _codeOf(body) == 'auth.reauth_required'
            ? const RetentionReauthRequired()
            : const RetentionPermissionDenied();
      }
      if (status == 422) {
        final String? fieldCode = _retentionFieldErrorCode(body);
        if (fieldCode == 'below_minimum') {
          return const RetentionBelowMinimum();
        }
        if (fieldCode == 'less_than_equal') {
          return const RetentionAboveMaximum();
        }
        if (fieldCode != null) {
          return const RetentionInvalidDays();
        }
      }
      return RetentionChangeFailure(reachedServer: status != null);
    }
  }

  Future<SecurityJournalStatus?> fetchSecurityJournal({
    required String baseUrl,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/status/security-journal',
      );
      return SecurityJournalStatus.fromJson(response.data);
    } on DioException {
      return null;
    }
  }

  static int? _daysOf(Object? body, String key) {
    if (body is! Map<String, dynamic>) {
      return null;
    }
    final Object? value = body[key];
    return value is int && value > 0 ? value : null;
  }

  static Object? _decode(Object? data) {
    if (data is String && data.isNotEmpty) {
      try {
        return jsonDecode(data);
      } on FormatException {
        return null;
      }
    }
    return data;
  }

  static String? _codeOf(Object? body) {
    final Object? code = body is Map ? body['code'] : null;
    return code is String ? code : null;
  }

  /// El `code` del primer error sobre `retention_days`, o `null` si el cuerpo
  /// no trae ninguno (un `422` sin ese campo no es un error del campo).
  static String? _retentionFieldErrorCode(Object? body) {
    final Object? errors = body is Map ? body['errors'] : null;
    if (errors is! List<dynamic>) {
      return null;
    }
    for (final Object? error in errors) {
      if (error is Map && error['field'] == 'retention_days') {
        final Object? code = error['code'];
        return code is String ? code : '';
      }
    }
    return null;
  }

  static String _trim(String baseUrl) => baseUrl.endsWith('/')
      ? baseUrl.substring(0, baseUrl.length - 1)
      : baseUrl;
}

final Provider<ServerSettingsRepository> serverSettingsRepositoryProvider =
    Provider<ServerSettingsRepository>((Ref ref) {
      return ServerSettingsRepository(ref.watch(sessionDioProvider));
    });
