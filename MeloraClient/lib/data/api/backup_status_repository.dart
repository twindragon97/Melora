/// Repositorio de `GET /api/v1/admin/status/backup` (M25 P8, plan §2.1).
///
/// Solo lo pide quien tiene `server.status.read`. El modelo expone los campos
/// tal cual; quien decide si la copia terminó es [BackupHealthState], nunca una
/// comparación de `lastBackupAt` con `attemptStartedAt` (plan §4.1: la marca
/// lleva microsegundos y el nombre de la copia está truncado a segundos).
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

/// Los siete literales de `BackupHealthState` del servidor, más [unknown] para
/// un servidor más nuevo que el cliente: la pantalla tiene rama por defecto.
enum BackupHealthState {
  notConfigured('not_configured'),
  neverRun('never_run'),
  inProgress('in_progress'),
  failed('failed'),
  ok('ok'),
  markUnreadable('mark_unreadable'),
  markInFuture('mark_in_future'),
  unknown('');

  const BackupHealthState(this.literal);

  final String literal;

  static BackupHealthState fromLiteral(String literal) {
    for (final BackupHealthState state in BackupHealthState.values) {
      if (state != unknown && state.literal == literal) {
        return state;
      }
    }
    return unknown;
  }
}

/// Etiquetas de motivo de `not_counted` (`backup/retention.py`), más
/// [unknown] para las que el cliente no conoce.
enum BackupNotCountedReason {
  unreadable('unreadable'),
  futureName('future_name'),
  manifestUnreadable('manifest_unreadable'),
  manifestInstantFormat('manifest_instant_format'),
  instanceIdMismatch('instance_id_mismatch'),
  startedAtNotName('started_at_not_name'),
  dumpMissingOrWrongSize('dump_missing_or_wrong_size'),
  finishedAtIncoherent('finished_at_incoherent'),
  unknown('');

  const BackupNotCountedReason(this.label);

  final String label;

  static BackupNotCountedReason fromLabel(String label) {
    for (final BackupNotCountedReason reason in BackupNotCountedReason.values) {
      if (reason != unknown && reason.label == label) {
        return reason;
      }
    }
    return unknown;
  }
}

/// `lastfm_purge_pending` es de tres valores: `null` del servidor es «no se
/// pudo comprobar» y no se colapsa a «no pendiente».
enum LastfmPurgeState { pending, notPending, unverifiable }

/// Los seis `status` de una pasada (`backup_pass.py`) más `running` del
/// recuerdo mientras corre, y [unknown] para un servidor más nuevo.
enum ManualPassStatus {
  running('running'),
  done('done'),
  skippedLockBusy('skipped_lock_busy'),
  skippedRestorePending('skipped_restore_pending'),
  skippedRestoreUnverifiable('skipped_restore_unverifiable'),
  skippedAttemptMarkUnwritable('skipped_attempt_mark_unwritable'),
  failed('failed'),
  unknown('');

  const ManualPassStatus(this.literal);

  final String literal;

  static ManualPassStatus fromLiteral(String literal) {
    for (final ManualPassStatus status in ManualPassStatus.values) {
      if (status != unknown && status.literal == literal) {
        return status;
      }
    }
    return unknown;
  }
}

/// `last_manual_result_in_memory`: lo que el servidor recuerda de la última
/// pasada manual. El recuerdo es en memoria, así que su ausencia es normal.
///
/// [startedAt] es el del `202` de la pulsación que lo creó: el servidor lo
/// conserva al terminar, y por eso sirve para saber si el recuerdo es de ESTA
/// pulsación o de la anterior.
class ManualPassMemory {
  const ManualPassMemory({
    required this.status,
    required this.rawStatus,
    required this.startedAt,
    required this.technicalErrors,
  });

  final ManualPassStatus status;

  /// El literal tal como llegó, por si [status] es `unknown`.
  final String rawStatus;
  final DateTime? startedAt;

  /// Nombres de clase de excepción (`error`, `attempt_mark_error`,
  /// `retention_error`, `partial_sweep_error`), no mensajes; solo los que
  /// vinieron con valor. Son detalle técnico secundario.
  final Map<String, String> technicalErrors;

  /// `true` si este recuerdo es el de la pasada cuyo `202` devolvió
  /// [acceptedStartedAt]. Es identidad de la pasada, no un orden de instantes.
  bool belongsTo(DateTime? acceptedStartedAt) =>
      startedAt != null &&
      acceptedStartedAt != null &&
      startedAt!.isAtSameMomentAs(acceptedStartedAt);

  static const List<String> _errorKeys = <String>[
    'error',
    'attempt_mark_error',
    'retention_error',
    'partial_sweep_error',
  ];

  /// `null` si no hay recuerdo o no tiene la forma esperada: nunca tira.
  static ManualPassMemory? fromJson(Object? json) {
    if (json is! Map<String, dynamic>) {
      return null;
    }
    final Object? status = json['status'];
    if (status is! String) {
      return null;
    }
    final Object? startedAt = json['started_at'];
    final Map<String, String> errors = <String, String>{};
    for (final String key in _errorKeys) {
      final Object? value = json[key];
      if (value is String && value.isNotEmpty) {
        errors[key] = value;
      }
    }
    return ManualPassMemory(
      status: ManualPassStatus.fromLiteral(status),
      rawStatus: status,
      startedAt: startedAt is String ? DateTime.tryParse(startedAt) : null,
      technicalErrors: errors,
    );
  }
}

/// Aviso de tras restaurar en una instancia nueva sin poder probar que la copia
/// era la más reciente: cuentas borradas después de la copia pueden haber
/// vuelto. El Owner lo ve hasta descartarlo.
sealed class RestoreNotice {
  const RestoreNotice();

  /// Ausente (servidor anterior) y `none` son «sin aviso». Un `state` que el
  /// cliente no conoce es [RestoreNoticeUnverifiable]: nunca se oculta ni se
  /// tira por un aviso que el servidor dice que existe.
  static RestoreNotice fromJson(Object? json) {
    if (json is! Map<String, dynamic>) {
      return json == null
          ? const RestoreNoticeNone()
          : const RestoreNoticeUnverifiable();
    }
    final Object? state = json['state'];
    if (state == 'none') {
      return const RestoreNoticeNone();
    }
    if (state == 'raised') {
      final Object? raisedAt = json['raised_at'];
      final Object? backupMark = json['backup_mark'];
      return RestoreNoticeRaised(
        raisedAt: raisedAt is String ? DateTime.tryParse(raisedAt) : null,
        backupMark: backupMark is String ? DateTime.tryParse(backupMark) : null,
      );
    }
    return const RestoreNoticeUnverifiable();
  }
}

class RestoreNoticeNone extends RestoreNotice {
  const RestoreNoticeNone();
}

/// El servidor no pudo leer si hay aviso; se muestra como aviso, sin fechas.
class RestoreNoticeUnverifiable extends RestoreNotice {
  const RestoreNoticeUnverifiable();
}

class RestoreNoticeRaised extends RestoreNotice {
  const RestoreNoticeRaised({this.raisedAt, this.backupMark});

  /// `null` si no vino o no se pudo leer.
  final DateTime? raisedAt;

  /// Fecha de la copia restaurada; `null` si el servidor no la conoce.
  final DateTime? backupMark;
}

class BackupNotCounted {
  const BackupNotCounted({
    required this.name,
    required this.reason,
    required this.rawReason,
  });

  /// Nombre de directorio, nunca una ruta del host.
  final String name;
  final BackupNotCountedReason reason;

  /// La etiqueta tal como llegó, por si [reason] es `unknown`.
  final String rawReason;
}

class BackupStatus {
  const BackupStatus({
    required this.state,
    required this.rawState,
    required this.lastBackupAt,
    required this.attemptStartedAt,
    required this.retainedCount,
    required this.retentionLimit,
    required this.notCounted,
    required this.notCountedTotal,
    required this.lastfmPurge,
    required this.nightlyEnabled,
    required this.nightlyRunHour,
    required this.nightlyTimezone,
    this.manualPass,
    this.restoreNotice = const RestoreNoticeNone(),
    this.volumeWarning,
  });

  final BackupHealthState state;

  /// El literal tal como llegó, por si [state] es `unknown`.
  final String rawState;
  final DateTime? lastBackupAt;
  final DateTime? attemptStartedAt;
  final int retainedCount;

  /// Tope de copias que el servidor conserva; `null` si es anterior a este
  /// campo. Sin él, [retainedCount] a solas no dice si falta o sobra algo.
  final int? retentionLimit;

  /// Recortada por el servidor: [notCountedTotal] puede ser mayor que su largo.
  final List<BackupNotCounted> notCounted;
  final int notCountedTotal;
  final LastfmPurgeState lastfmPurge;

  /// `null` si el servidor es anterior a estos campos.
  final bool? nightlyEnabled;
  final int? nightlyRunHour;
  final String? nightlyTimezone;

  /// `null` si no hubo pasada manual desde que arrancó `api` (lo normal tras
  /// un reinicio) o si el campo no tiene la forma esperada.
  final ManualPassMemory? manualPass;

  final RestoreNotice restoreNotice;

  /// Mensaje del servidor cuando la carpeta de copias no admite escritura;
  /// `null` si no hay aviso, si el servidor es anterior al campo o si no es
  /// texto. El servidor lo fija al arrancar: sigue hasta reiniciarlo.
  final String? volumeWarning;

  /// `null` si el cuerpo no tiene la forma del contrato.
  static BackupStatus? fromJson(Object? json) {
    if (json is! Map<String, dynamic>) {
      return null;
    }
    final Object? state = json['state'];
    final Object? retained = json['retained_count'];
    final Object? total = json['not_counted_total'];
    final Object? listed = json['not_counted'];
    if (state is! String ||
        retained is! int ||
        total is! int ||
        listed is! List<dynamic>) {
      return null;
    }
    final DateTime? lastBackupAt = _instant(json['last_backup_at']);
    final DateTime? attemptStartedAt = _instant(json['attempt_started_at']);
    if ((json['last_backup_at'] != null && lastBackupAt == null) ||
        (json['attempt_started_at'] != null && attemptStartedAt == null)) {
      return null;
    }
    final List<BackupNotCounted> notCounted = <BackupNotCounted>[];
    for (final Object? entry in listed) {
      if (entry is! Map<String, dynamic>) {
        return null;
      }
      final Object? name = entry['name'];
      final Object? reason = entry['reason'];
      if (name is! String || reason is! String) {
        return null;
      }
      notCounted.add(
        BackupNotCounted(
          name: name,
          reason: BackupNotCountedReason.fromLabel(reason),
          rawReason: reason,
        ),
      );
    }
    final Object? limit = json['retention_limit'];
    final Object? purge = json['lastfm_purge_pending'];
    final Object? enabled = json['nightly_enabled'];
    final Object? hour = json['nightly_run_hour'];
    final Object? zone = json['nightly_timezone'];
    final Object? volumeWarning = json['volume_warning'];
    return BackupStatus(
      state: BackupHealthState.fromLiteral(state),
      rawState: state,
      lastBackupAt: lastBackupAt,
      attemptStartedAt: attemptStartedAt,
      retainedCount: retained,
      retentionLimit: limit is int ? limit : null,
      notCounted: notCounted,
      notCountedTotal: total,
      lastfmPurge: purge is bool
          ? (purge ? LastfmPurgeState.pending : LastfmPurgeState.notPending)
          : LastfmPurgeState.unverifiable,
      nightlyEnabled: enabled is bool ? enabled : null,
      nightlyRunHour: hour is int ? hour : null,
      nightlyTimezone: zone is String ? zone : null,
      manualPass: ManualPassMemory.fromJson(
        json['last_manual_result_in_memory'],
      ),
      restoreNotice: RestoreNotice.fromJson(json['restore_notice']),
      volumeWarning: volumeWarning is String && volumeWarning.isNotEmpty
          ? volumeWarning
          : null,
    );
  }

  static DateTime? _instant(Object? value) =>
      value is String ? DateTime.tryParse(value) : null;
}

sealed class BackupStatusResult {
  const BackupStatusResult();
}

class BackupStatusApplied extends BackupStatusResult {
  const BackupStatusApplied(this.status);

  final BackupStatus status;
}

/// Sin lectura utilizable. [statusCode] es el HTTP si hubo respuesta (503
/// `backup_status_unavailable`, 403...) y `null` si no hubo respuesta (red).
/// Un 200 con cuerpo que no es el contrato también lleva su código (200).
class BackupStatusFailure extends BackupStatusResult {
  const BackupStatusFailure({this.statusCode});

  final int? statusCode;

  bool get isUnavailable => statusCode == 503;
}

abstract class BackupStatusRepository {
  Future<BackupStatusResult> fetchStatus({required String baseUrl});
}

class DioBackupStatusRepository implements BackupStatusRepository {
  const DioBackupStatusRepository(this._dio);

  final Dio _dio;

  @override
  Future<BackupStatusResult> fetchStatus({required String baseUrl}) async {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '$trimmed/api/v1/admin/status/backup',
      );
      final BackupStatus? status = BackupStatus.fromJson(response.data);
      return status == null
          ? BackupStatusFailure(statusCode: response.statusCode)
          : BackupStatusApplied(status);
    } on DioException catch (error) {
      return BackupStatusFailure(statusCode: error.response?.statusCode);
    }
  }
}

final Provider<BackupStatusRepository> backupStatusRepositoryProvider =
    Provider<BackupStatusRepository>((Ref ref) {
      return DioBackupStatusRepository(ref.watch(sessionDioProvider));
    });
