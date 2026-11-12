/// Cola de descargas del servidor para administradores:
/// `GET /api/v1/admin/downloads/queue` (permiso `downloads.queue.read`),
/// M24c-1a. Contrato en `docs/specifications/m24c-downloads.md` §1.3.
///
/// Vive en `data/api/` porque es el único sitio que puede usar `dio`
/// (ADR-0016). Traduce HTTP a resultados cerrados y nunca lanza.
library;

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart' show debugPrint;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../domain/server_artwork.dart';
import 'auth_repository.dart' show sessionDioProvider;

/// Las cuatro cifras de la cabecera. Cada job cuenta una sola vez aunque lo
/// pidan varias cuentas.
class AdminQueueStats {
  const AdminQueueStats({
    required this.downloading,
    required this.queued,
    required this.failed,
    required this.retryableFailed,
  });

  factory AdminQueueStats.fromJson(Map<String, dynamic> json) =>
      AdminQueueStats(
        downloading: json['downloading'] as int,
        queued: json['queued'] as int,
        failed: json['failed'] as int,
        retryableFailed: json['retryable_failed'] as int,
      );

  final int downloading;
  final int queued;
  final int failed;

  /// Los de [failed] que un reintento puede arreglar.
  final int retryableFailed;

  /// Trabajos vivos: lo que muestra la entrada del perfil.
  int get liveJobs => downloading + queued;
}

/// Una fila de «Jobs by account».
class AdminQueueAccount {
  const AdminQueueAccount({
    required this.userId,
    required this.displayName,
    required this.username,
    required this.avatarVersion,
    required this.jobs,
    required this.isActive,
  });

  factory AdminQueueAccount.fromJson(Map<String, dynamic> json) =>
      AdminQueueAccount(
        userId: json['user_id'] as String,
        displayName: json['display_name'] as String,
        username: json['username'] as String,
        avatarVersion: json['avatar_version'] as String?,
        jobs: json['jobs'] as int,
        isActive: json['tag'] == 'active',
      );

  final String userId;
  final String displayName;
  final String username;
  final String? avatarVersion;
  final int jobs;

  /// `tag == "active"`; cualquier otro valor se pinta como «queued».
  final bool isActive;
}

/// Quien puso la pausa global. «Sin autor» es `null` en
/// [AdminQueuePause.pausedBy], no un tercer subtipo.
sealed class AdminQueuePauseAuthor {
  const AdminQueuePauseAuthor();

  /// `{"user_id", "display_name"}` o `{"deleted": true}`.
  factory AdminQueuePauseAuthor.fromJson(Map<String, dynamic> json) =>
      json['deleted'] == true
      ? const AdminQueuePauseAuthorDeleted()
      : AdminQueuePauseAuthorAccount(
          userId: json['user_id'] as String,
          displayName: json['display_name'] as String,
        );
}

/// La cuenta que pausó sigue existiendo.
class AdminQueuePauseAuthorAccount extends AdminQueuePauseAuthor {
  const AdminQueuePauseAuthorAccount({
    required this.userId,
    required this.displayName,
  });

  final String userId;
  final String displayName;
}

/// La cuenta que pausó se borró después.
class AdminQueuePauseAuthorDeleted extends AdminQueuePauseAuthor {
  const AdminQueuePauseAuthorDeleted();
}

/// Pausa global puesta por un administrador (M24c-2).
class AdminQueuePause {
  const AdminQueuePause({
    required this.isPaused,
    required this.pausedAt,
    required this.pausedBy,
  });

  factory AdminQueuePause.fromJson(Map<String, dynamic> json) {
    final String? pausedAt = json['paused_at'] as String?;
    final Map<String, dynamic>? pausedBy =
        json['paused_by'] as Map<String, dynamic>?;
    return AdminQueuePause(
      isPaused: json['paused'] as bool,
      pausedAt: pausedAt == null ? null : DateTime.parse(pausedAt),
      pausedBy: pausedBy == null
          ? null
          : AdminQueuePauseAuthor.fromJson(pausedBy),
    );
  }

  final bool isPaused;
  final DateTime? pausedAt;

  /// `null`: sin pausa o sin autor registrado.
  final AdminQueuePauseAuthor? pausedBy;
}

enum AdminQueueBrakeState { none, active, recovering }

/// Freno automático del planificador. Solo lectura: no es un control.
class AdminQueueBrake {
  const AdminQueueBrake({
    required this.state,
    required this.reason,
    required this.until,
  });

  factory AdminQueueBrake.fromJson(Map<String, dynamic> json) {
    final String? until = json['until'] as String?;
    return AdminQueueBrake(
      state: switch (json['state']) {
        'active' => AdminQueueBrakeState.active,
        'recovering' => AdminQueueBrakeState.recovering,
        _ => AdminQueueBrakeState.none,
      },
      reason: json['reason'] as String?,
      until: until == null ? null : DateTime.parse(until),
    );
  }

  final AdminQueueBrakeState state;

  /// `rate_limited`, `bot_check` o `unavailable_streak`.
  final String? reason;
  final DateTime? until;
}

/// El cuerpo de un `200`.
class AdminDownloadsQueue {
  const AdminDownloadsQueue({
    required this.stats,
    required this.accounts,
    required this.pause,
    required this.brake,
    required this.maxParallelJobs,
    required this.maxParallelJobsLimit,
    required this.generatedAt,
  });

  /// Lanza si falta un campo obligatorio; el repositorio lo traduce a fallo.
  factory AdminDownloadsQueue.fromJson(Map<String, dynamic> json) =>
      AdminDownloadsQueue(
        stats: AdminQueueStats.fromJson(json['stats'] as Map<String, dynamic>),
        accounts: <AdminQueueAccount>[
          for (final Object? item in json['accounts'] as List)
            AdminQueueAccount.fromJson(item! as Map<String, dynamic>),
        ],
        pause: AdminQueuePause.fromJson(json['pause'] as Map<String, dynamic>),
        brake: AdminQueueBrake.fromJson(json['brake'] as Map<String, dynamic>),
        maxParallelJobs: json['max_parallel_jobs'] as int,
        maxParallelJobsLimit: json['max_parallel_jobs_limit'] as int,
        generatedAt: DateTime.parse(json['generated_at'] as String),
      );

  final AdminQueueStats stats;
  final List<AdminQueueAccount> accounts;
  final AdminQueuePause pause;
  final AdminQueueBrake brake;
  final int maxParallelJobs;

  /// Tope que admite el servidor (el selector va de 1 a este valor).
  final int maxParallelJobsLimit;
  final DateTime generatedAt;
}

sealed class AdminDownloadsQueueResult {
  const AdminDownloadsQueueResult();
}

/// `200`.
class AdminDownloadsQueueLoaded extends AdminDownloadsQueueResult {
  const AdminDownloadsQueueLoaded(this.queue);
  final AdminDownloadsQueue queue;
}

/// `403`: la sesión ya no tiene `downloads.queue.read`.
class AdminDownloadsQueueForbidden extends AdminDownloadsQueueResult {
  const AdminDownloadsQueueForbidden();
}

/// `503 unavailable`.
class AdminDownloadsQueueUnavailable extends AdminDownloadsQueueResult {
  const AdminDownloadsQueueUnavailable();
}

/// Sin respuesta, cuerpo ilegible o un código que este cliente no conoce.
class AdminDownloadsQueueFailure extends AdminDownloadsQueueResult {
  const AdminDownloadsQueueFailure();
}

sealed class AdminQueuePauseResult {
  const AdminQueuePauseResult();
}

/// `200`: el estado que dejó el servidor (las dos operaciones son
/// idempotentes y devuelven el estado actual).
class AdminQueuePauseApplied extends AdminQueuePauseResult {
  const AdminQueuePauseApplied(this.pause);
  final AdminQueuePause pause;
}

/// `403`.
class AdminQueuePauseForbidden extends AdminQueuePauseResult {
  const AdminQueuePauseForbidden();
}

/// `503 unavailable`.
class AdminQueuePauseUnavailable extends AdminQueuePauseResult {
  const AdminQueuePauseUnavailable();
}

/// Sin respuesta, cuerpo ilegible o un código desconocido.
class AdminQueuePauseFailure extends AdminQueuePauseResult {
  const AdminQueuePauseFailure();
}

/// El cuerpo de un `200` de «Maximum parallel jobs» (M24c-3).
class AdminQueueParallelSetting {
  const AdminQueueParallelSetting({
    required this.maxParallelJobs,
    required this.limit,
  });

  factory AdminQueueParallelSetting.fromJson(Map<String, dynamic> json) =>
      AdminQueueParallelSetting(
        maxParallelJobs: json['max_parallel_jobs'] as int,
        limit: json['max_parallel_jobs_limit'] as int,
      );

  final int maxParallelJobs;
  final int limit;
}

sealed class AdminQueueParallelResult {
  const AdminQueueParallelResult();
}

/// `200`: el valor que dejó el servidor (también si ya era ese).
class AdminQueueParallelApplied extends AdminQueueParallelResult {
  const AdminQueueParallelApplied(this.setting);
  final AdminQueueParallelSetting setting;
}

/// `422 downloads.max_parallel_jobs_out_of_range`.
class AdminQueueParallelOutOfRange extends AdminQueueParallelResult {
  const AdminQueueParallelOutOfRange();
}

/// `403`.
class AdminQueueParallelForbidden extends AdminQueueParallelResult {
  const AdminQueueParallelForbidden();
}

/// `503 unavailable`.
class AdminQueueParallelUnavailable extends AdminQueueParallelResult {
  const AdminQueueParallelUnavailable();
}

/// Sin respuesta, cuerpo ilegible, `401` o un código desconocido.
class AdminQueueParallelFailure extends AdminQueueParallelResult {
  const AdminQueueParallelFailure();
}

sealed class AdminRetryFailedResult {
  const AdminRetryFailedResult();
}

/// `200`: cuántos jobs se reencolaron y a cuántas cuentas afecta.
class AdminRetryFailedApplied extends AdminRetryFailedResult {
  const AdminRetryFailedApplied({
    required this.retriedJobs,
    required this.requesters,
  });

  final int retriedJobs;
  final int requesters;
}

/// `409 downloads.retry_count_changed`: el número de reintentables cambió
/// desde que se abrió la confirmación; [retryableFailed] es el actual.
class AdminRetryFailedCountChanged extends AdminRetryFailedResult {
  const AdminRetryFailedCountChanged(this.retryableFailed);
  final int retryableFailed;
}

/// `422 downloads.retry_too_many`.
class AdminRetryFailedTooMany extends AdminRetryFailedResult {
  const AdminRetryFailedTooMany();
}

/// `403`.
class AdminRetryFailedForbidden extends AdminRetryFailedResult {
  const AdminRetryFailedForbidden();
}

/// `503 unavailable`.
class AdminRetryFailedUnavailable extends AdminRetryFailedResult {
  const AdminRetryFailedUnavailable();
}

/// Sin respuesta, cuerpo ilegible, `401` o un código desconocido.
class AdminRetryFailedFailure extends AdminRetryFailedResult {
  const AdminRetryFailedFailure();
}

sealed class AdminJobPriorityResult {
  const AdminJobPriorityResult();
}

/// `200`: [prioritised] es el estado en que quedó el job.
class AdminJobPriorityApplied extends AdminJobPriorityResult {
  const AdminJobPriorityApplied({
    required this.jobId,
    required this.prioritised,
  });

  final String jobId;
  final bool prioritised;
}

/// `404 downloads.job_not_found`.
class AdminJobPriorityNotFound extends AdminJobPriorityResult {
  const AdminJobPriorityNotFound();
}

/// `409 downloads.job_not_queued`: el job ya no está en cola (solo en `PUT`).
class AdminJobPriorityNotQueued extends AdminJobPriorityResult {
  const AdminJobPriorityNotQueued();
}

/// `403`.
class AdminJobPriorityForbidden extends AdminJobPriorityResult {
  const AdminJobPriorityForbidden();
}

/// `503 unavailable`.
class AdminJobPriorityUnavailable extends AdminJobPriorityResult {
  const AdminJobPriorityUnavailable();
}

/// Sin respuesta, cuerpo ilegible, `401` o un código desconocido.
class AdminJobPriorityFailure extends AdminJobPriorityResult {
  const AdminJobPriorityFailure();
}

/// La cuenta mirada en la ficha (`account` del cuerpo de §4.2).
class AdminAccountQueueOwner {
  const AdminAccountQueueOwner({
    required this.userId,
    required this.displayName,
    required this.username,
  });

  factory AdminAccountQueueOwner.fromJson(Map<String, dynamic> json) =>
      AdminAccountQueueOwner(
        userId: json['user_id'] as String,
        displayName: json['display_name'] as String,
        username: json['username'] as String,
      );

  final String userId;
  final String displayName;
  final String username;
}

enum AdminAccountJobState { downloading, queued }

/// Una fila de la ficha de una cuenta.
class AdminAccountJob {
  const AdminAccountJob({
    required this.jobId,
    required this.trackId,
    required this.title,
    required this.artist,
    required this.artwork,
    required this.state,
    required this.bytesDone,
    required this.bytesTotal,
    required this.isPrioritised,
  });

  factory AdminAccountJob.fromJson(Map<String, dynamic> json) {
    final Map<String, dynamic> progress =
        json['progress'] as Map<String, dynamic>;
    return AdminAccountJob(
      jobId: json['job_id'] as String,
      trackId: json['track_id'] as String,
      title: json['title'] as String,
      artist: json['artist'] as String,
      artwork: ServerArtwork.tryParse(json['artwork']),
      // Un estado que este cliente no conoce se pinta como en cola.
      state: json['state'] == 'downloading'
          ? AdminAccountJobState.downloading
          : AdminAccountJobState.queued,
      bytesDone: progress['bytes_done'] as int,
      bytesTotal: progress['bytes_total'] as int?,
      isPrioritised: json['prioritised'] == true,
    );
  }

  final String jobId;
  final String trackId;
  final String title;
  final String artist;
  final ServerArtwork? artwork;
  final AdminAccountJobState state;
  final int bytesDone;

  /// `null` mientras el servidor no sabe el tamaño.
  final int? bytesTotal;
  final bool isPrioritised;

  /// El mismo job con otro avance; un total desconocido no borra uno conocido.
  AdminAccountJob withProgress(int bytesDone, int? bytesTotal) =>
      AdminAccountJob(
        jobId: jobId,
        trackId: trackId,
        title: title,
        artist: artist,
        artwork: artwork,
        state: state,
        bytesDone: bytesDone,
        bytesTotal: bytesTotal ?? this.bytesTotal,
        isPrioritised: isPrioritised,
      );

  AdminAccountJob withArtwork(ServerArtwork? artwork) => AdminAccountJob(
    jobId: jobId,
    trackId: trackId,
    title: title,
    artist: artist,
    artwork: artwork,
    state: state,
    bytesDone: bytesDone,
    bytesTotal: bytesTotal,
    isPrioritised: isPrioritised,
  );
}

/// El cuerpo de un `200` de la ficha de una cuenta (§4.2); también el del
/// evento `admin.downloads_account.changed` (§4.3).
class AdminAccountQueue {
  const AdminAccountQueue({
    required this.account,
    required this.jobs,
    required this.generatedAt,
    required this.downloadNextAvailable,
  });

  /// Lanza si falta un campo obligatorio; el repositorio lo traduce a fallo.
  factory AdminAccountQueue.fromJson(Map<String, dynamic> json) =>
      AdminAccountQueue(
        account: AdminAccountQueueOwner.fromJson(
          json['account'] as Map<String, dynamic>,
        ),
        jobs: <AdminAccountJob>[
          for (final Object? item in json['jobs'] as List)
            AdminAccountJob.fromJson(item! as Map<String, dynamic>),
        ],
        generatedAt: DateTime.parse(json['generated_at'] as String),
        // Ausente significa falso; nunca se decide nada por la presencia.
        downloadNextAvailable: json['download_next_available'] == true,
      );

  final AdminAccountQueueOwner account;
  final List<AdminAccountJob> jobs;
  final DateTime generatedAt;

  /// Si la reserva de admin es mayor que 0 (§7.3). Con concurrencia 1 o con el freno en vigor es falso, y
  /// «Download next» no tendría efecto (D-345 Q2, D-355).
  final bool downloadNextAvailable;
}

/// Pone [next] sobre [previous] conservando las URL de carátula ya firmadas.
/// El evento en tiempo real lleva `artwork` sin `url` (§4.3): si el
/// `artwork_id` es el mismo que el del job anterior, se conserva su
/// `urlTemplate` y su caducidad en vez de dejar la fila sin imagen.
AdminAccountQueue mergeAccountQueueArtwork(
  AdminAccountQueue previous,
  AdminAccountQueue next,
) {
  final Map<String, AdminAccountJob> previousByJob = <String, AdminAccountJob>{
    for (final AdminAccountJob job in previous.jobs) job.jobId: job,
  };
  return AdminAccountQueue(
    account: next.account,
    generatedAt: next.generatedAt,
    downloadNextAvailable: next.downloadNextAvailable,
    jobs: <AdminAccountJob>[
      for (final AdminAccountJob job in next.jobs)
        _keepProgress(
          previousByJob[job.jobId],
          job.withArtwork(
            _keepSignedUrl(previousByJob[job.jobId]?.artwork, job.artwork),
          ),
        ),
    ],
  );
}

/// Un `changed` se leyó un instante antes que el último `progress`: si el job
/// sigue descargando, la barra no retrocede ni pierde un total ya conocido.
AdminAccountJob _keepProgress(AdminAccountJob? old, AdminAccountJob fresh) {
  if (old == null ||
      old.state != AdminAccountJobState.downloading ||
      fresh.state != AdminAccountJobState.downloading) {
    return fresh;
  }
  final int bytesDone = old.bytesDone > fresh.bytesDone
      ? old.bytesDone
      : fresh.bytesDone;
  return fresh.withProgress(bytesDone, fresh.bytesTotal ?? old.bytesTotal);
}

ServerArtwork? _keepSignedUrl(ServerArtwork? old, ServerArtwork? fresh) {
  if (old == null ||
      fresh == null ||
      fresh.urlTemplate != null ||
      old.urlTemplate == null ||
      old.artworkId != fresh.artworkId) {
    return fresh;
  }
  return ServerArtwork(
    artworkId: fresh.artworkId,
    state: fresh.state,
    blurhash: fresh.blurhash,
    urlTemplate: old.urlTemplate,
    expiresAt: old.expiresAt,
  );
}

sealed class AdminAccountQueueResult {
  const AdminAccountQueueResult();
}

/// `200`.
class AdminAccountQueueLoaded extends AdminAccountQueueResult {
  const AdminAccountQueueLoaded(this.queue);
  final AdminAccountQueue queue;
}

/// `404 users.not_found`: la cuenta ya no existe.
class AdminAccountQueueNotFound extends AdminAccountQueueResult {
  const AdminAccountQueueNotFound();
}

/// `403`.
class AdminAccountQueueForbidden extends AdminAccountQueueResult {
  const AdminAccountQueueForbidden();
}

/// `503 unavailable`.
class AdminAccountQueueUnavailable extends AdminAccountQueueResult {
  const AdminAccountQueueUnavailable();
}

/// Sin respuesta, cuerpo ilegible, `401` o un código desconocido.
class AdminAccountQueueFailure extends AdminAccountQueueResult {
  const AdminAccountQueueFailure();
}

class AdminDownloadsQueueRepository {
  const AdminDownloadsQueueRepository(this._dio);

  final Dio _dio;

  /// [register] anota el interés de la sesión en el tiempo real durante 90 s:
  /// lo pide la pantalla de la cola; la entrada del perfil lee sin suscribir.
  Future<AdminDownloadsQueueResult> fetchQueue({
    required String baseUrl,
    required bool register,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/downloads/queue',
        queryParameters: <String, Object>{'register': register},
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const AdminDownloadsQueueFailure();
      }
      return AdminDownloadsQueueLoaded(AdminDownloadsQueue.fromJson(body));
    } on DioException catch (exception) {
      return switch (exception.response?.statusCode) {
        403 => const AdminDownloadsQueueForbidden(),
        503 => const AdminDownloadsQueueUnavailable(),
        _ => const AdminDownloadsQueueFailure(),
      };
    } catch (error, stackTrace) {
      // Un cuerpo con la forma equivocada: el servidor y el cliente no
      // hablan el mismo contrato, y reintentar es lo único que se ofrece. Se
      // registra para que no pase por un simple fallo de red.
      debugPrint(
        'admin queue: respuesta fuera de contrato: $error\n$stackTrace',
      );
      return const AdminDownloadsQueueFailure();
    }
  }

  /// Ficha de una cuenta (§4.2). [register] anota el interés de la sesión en
  /// esa cuenta 90 s, reemplazando el anterior.
  Future<AdminAccountQueueResult> fetchAccountQueue({
    required String baseUrl,
    required String userId,
    required bool register,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/downloads/queue/accounts/'
        '${Uri.encodeComponent(userId)}',
        queryParameters: <String, Object>{'register': register},
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const AdminAccountQueueFailure();
      }
      return AdminAccountQueueLoaded(AdminAccountQueue.fromJson(body));
    } on DioException catch (exception) {
      final Object? body = exception.response?.data;
      final Object? code = body is Map<String, dynamic> ? body['code'] : null;
      return switch (exception.response?.statusCode) {
        404 when code == 'users.not_found' => const AdminAccountQueueNotFound(),
        403 => const AdminAccountQueueForbidden(),
        503 => const AdminAccountQueueUnavailable(),
        _ => const AdminAccountQueueFailure(),
      };
    } catch (error, stackTrace) {
      // Solo el tipo: el cuerpo puede llevar nombres de pistas y de cuentas.
      debugPrint(
        'admin account queue: respuesta fuera de contrato: '
        '${error.runtimeType}\n$stackTrace',
      );
      return const AdminAccountQueueFailure();
    }
  }

  /// `PUT` pausa y `DELETE` reanuda, en la misma ruta y sin cuerpo.
  Future<AdminQueuePauseResult> setPaused({
    required String baseUrl,
    required bool paused,
  }) async {
    final String url = '${_trim(baseUrl)}/api/v1/admin/downloads/queue/pause';
    try {
      final Response<dynamic> response = paused
          ? await _dio.put<dynamic>(url)
          : await _dio.delete<dynamic>(url);
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const AdminQueuePauseFailure();
      }
      return AdminQueuePauseApplied(AdminQueuePause.fromJson(body));
    } on DioException catch (exception) {
      return switch (exception.response?.statusCode) {
        403 => const AdminQueuePauseForbidden(),
        503 => const AdminQueuePauseUnavailable(),
        _ => const AdminQueuePauseFailure(),
      };
    } catch (error, stackTrace) {
      debugPrint(
        'admin queue pause: respuesta fuera de contrato: $error\n$stackTrace',
      );
      return const AdminQueuePauseFailure();
    }
  }

  /// `PUT .../settings/max-parallel-jobs` con `{"value": n}`.
  Future<AdminQueueParallelResult> setMaxParallelJobs({
    required String baseUrl,
    required int value,
  }) async {
    final String url =
        '${_trim(baseUrl)}/api/v1/admin/downloads/settings/max-parallel-jobs';
    try {
      final Response<dynamic> response = await _dio.put<dynamic>(
        url,
        data: <String, Object>{'value': value},
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const AdminQueueParallelFailure();
      }
      return AdminQueueParallelApplied(
        AdminQueueParallelSetting.fromJson(body),
      );
    } on DioException catch (exception) {
      final Object? body = exception.response?.data;
      final Object? code = body is Map<String, dynamic> ? body['code'] : null;
      return switch (exception.response?.statusCode) {
        422 when code == 'downloads.max_parallel_jobs_out_of_range' =>
          const AdminQueueParallelOutOfRange(),
        403 => const AdminQueueParallelForbidden(),
        503 => const AdminQueueParallelUnavailable(),
        _ => const AdminQueueParallelFailure(),
      };
    } catch (error, stackTrace) {
      debugPrint(
        'admin queue parallel: respuesta fuera de contrato: $error\n$stackTrace',
      );
      return const AdminQueueParallelFailure();
    }
  }

  /// `POST .../failed-jobs/retry` con `{"expected": n}` (§6.2): [expected] es
  /// el número de reintentables que el administrador vio al confirmar.
  Future<AdminRetryFailedResult> retryFailedJobs({
    required String baseUrl,
    required int expected,
  }) async {
    final String url =
        '${_trim(baseUrl)}/api/v1/admin/downloads/failed-jobs/retry';
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        url,
        data: <String, Object>{'expected': expected},
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const AdminRetryFailedFailure();
      }
      return AdminRetryFailedApplied(
        retriedJobs: body['retried_jobs'] as int,
        requesters: body['requesters'] as int,
      );
    } on DioException catch (exception) {
      final Object? body = exception.response?.data;
      final Map<String, dynamic>? problem = body is Map<String, dynamic>
          ? body
          : null;
      final Object? code = problem?['code'];
      final Object? current = problem?['retryable_failed'];
      return switch (exception.response?.statusCode) {
        409 when code == 'downloads.retry_count_changed' && current is int =>
          AdminRetryFailedCountChanged(current),
        422 when code == 'downloads.retry_too_many' =>
          const AdminRetryFailedTooMany(),
        403 => const AdminRetryFailedForbidden(),
        503 => const AdminRetryFailedUnavailable(),
        _ => const AdminRetryFailedFailure(),
      };
    } catch (error, stackTrace) {
      debugPrint(
        'admin queue retry: respuesta fuera de contrato: '
        '${error.runtimeType}\n$stackTrace',
      );
      return const AdminRetryFailedFailure();
    }
  }

  /// `PUT .../jobs/{id}/priority`: «Download next» (§7.3), sin cuerpo.
  Future<AdminJobPriorityResult> setJobPriority({
    required String baseUrl,
    required String jobId,
  }) => _changeJobPriority(baseUrl, jobId, prioritise: true);

  /// `DELETE .../jobs/{id}/priority`: «Remove priority» (§7.3), sin cuerpo.
  Future<AdminJobPriorityResult> clearJobPriority({
    required String baseUrl,
    required String jobId,
  }) => _changeJobPriority(baseUrl, jobId, prioritise: false);

  Future<AdminJobPriorityResult> _changeJobPriority(
    String baseUrl,
    String jobId, {
    required bool prioritise,
  }) async {
    final String url =
        '${_trim(baseUrl)}/api/v1/admin/downloads/jobs/'
        '${Uri.encodeComponent(jobId)}/priority';
    try {
      final Response<dynamic> response = prioritise
          ? await _dio.put<dynamic>(url)
          : await _dio.delete<dynamic>(url);
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const AdminJobPriorityFailure();
      }
      return AdminJobPriorityApplied(
        jobId: body['job_id'] as String,
        prioritised: body['prioritised'] as bool,
      );
    } on DioException catch (exception) {
      final Object? body = exception.response?.data;
      final Object? code = body is Map<String, dynamic> ? body['code'] : null;
      return switch (exception.response?.statusCode) {
        404 when code == 'downloads.job_not_found' =>
          const AdminJobPriorityNotFound(),
        409 when prioritise && code == 'downloads.job_not_queued' =>
          const AdminJobPriorityNotQueued(),
        403 => const AdminJobPriorityForbidden(),
        503 => const AdminJobPriorityUnavailable(),
        _ => const AdminJobPriorityFailure(),
      };
    } catch (error, stackTrace) {
      debugPrint(
        'admin queue priority: respuesta fuera de contrato: '
        '${error.runtimeType}\n$stackTrace',
      );
      return const AdminJobPriorityFailure();
    }
  }

  static String _trim(String baseUrl) => baseUrl.endsWith('/')
      ? baseUrl.substring(0, baseUrl.length - 1)
      : baseUrl;
}

final Provider<AdminDownloadsQueueRepository>
adminDownloadsQueueRepositoryProvider = Provider<AdminDownloadsQueueRepository>(
  (Ref ref) => AdminDownloadsQueueRepository(ref.watch(sessionDioProvider)),
);
