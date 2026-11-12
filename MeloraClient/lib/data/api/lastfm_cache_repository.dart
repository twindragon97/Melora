/// Repositorio de `GET /api/v1/admin/status/lastfm-cache` (M24b S2b/C2, spec
/// `m24b-instance.md` §2.2). Solo con `server.status.read`.
///
/// El servidor suma `loved` y `profile` en `private_bytes`: el cliente no
/// conoce ni enseña esas categorías por separado (D-358).
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

class LastfmCacheCategory {
  const LastfmCacheCategory({
    required this.category,
    required this.bytes,
    required this.quotaBytes,
    required this.isFrozen,
  });

  final String category;
  final int bytes;
  final int quotaBytes;
  final bool isFrozen;

  static LastfmCacheCategory? fromJson(Object? json) {
    if (json is! Map<String, dynamic>) {
      return null;
    }
    final Object? category = json['category'];
    final Object? bytes = json['bytes'];
    final Object? quota = json['quota_bytes'];
    final Object? frozen = json['frozen'];
    if (category is! String ||
        bytes is! int ||
        quota is! int ||
        frozen is! bool ||
        bytes < 0 ||
        quota <= 0) {
      return null;
    }
    return LastfmCacheCategory(
      category: category,
      bytes: bytes,
      quotaBytes: quota,
      isFrozen: frozen,
    );
  }
}

class LastfmCacheUsage {
  const LastfmCacheUsage({
    required this.measuredAt,
    required this.totalBytes,
    required this.evictionThresholdBytes,
    required this.quotaBytes,
    required this.shared,
    required this.privateBytes,
  });

  /// `null`: el servidor aún no ha medido la caché (estado 03c / D03e).
  final DateTime? measuredAt;
  final int totalBytes;
  final int evictionThresholdBytes;
  final int quotaBytes;
  final List<LastfmCacheCategory> shared;

  /// Datos personales de todas las cuentas, sin desglose.
  final int privateBytes;
}

sealed class LastfmCacheResult {
  const LastfmCacheResult();

  /// `null` si el cuerpo no tiene la forma del contrato.
  static LastfmCacheResult? fromJson(Object? json) {
    if (json is! Map<String, dynamic>) {
      return null;
    }
    final Object? configured = json['lastfm_configured'];
    if (configured is! bool) {
      return null;
    }
    if (!configured) {
      return const LastfmCacheNotConfigured();
    }
    final Object? measured = json['measured_at'];
    final Object? total = json['total_bytes'];
    final Object? threshold = json['eviction_threshold_bytes'];
    final Object? quota = json['quota_bytes'];
    final Object? shared = json['shared'];
    final Object? privateBytes = json['private_bytes'];
    if (total is! int ||
        threshold is! int ||
        quota is! int ||
        quota <= 0 ||
        shared is! List<dynamic> ||
        privateBytes is! int) {
      return null;
    }
    final DateTime? measuredAt = measured is String
        ? DateTime.tryParse(measured)
        : null;
    if (measured != null && measuredAt == null) {
      return null;
    }
    final List<LastfmCacheCategory> categories = <LastfmCacheCategory>[];
    for (final Object? entry in shared) {
      final LastfmCacheCategory? category = LastfmCacheCategory.fromJson(entry);
      if (category == null) {
        return null;
      }
      categories.add(category);
    }
    return LastfmCacheApplied(
      LastfmCacheUsage(
        measuredAt: measuredAt,
        totalBytes: total,
        evictionThresholdBytes: threshold,
        quotaBytes: quota,
        shared: categories,
        privateBytes: privateBytes,
      ),
    );
  }
}

class LastfmCacheApplied extends LastfmCacheResult {
  const LastfmCacheApplied(this.usage);

  final LastfmCacheUsage usage;
}

/// El servidor no tiene credenciales de Last.fm: no hay nada que cachear.
class LastfmCacheNotConfigured extends LastfmCacheResult {
  const LastfmCacheNotConfigured();
}

/// Sin respuesta utilizable: red, 403/404/503 o un cuerpo que no es el
/// contrato. Nunca se rellena con una cifra inventada.
class LastfmCacheFailure extends LastfmCacheResult {
  const LastfmCacheFailure();
}

abstract class LastfmCacheRepository {
  Future<LastfmCacheResult> fetchUsage({required String baseUrl});
}

class DioLastfmCacheRepository implements LastfmCacheRepository {
  const DioLastfmCacheRepository(this._dio);

  final Dio _dio;

  @override
  Future<LastfmCacheResult> fetchUsage({required String baseUrl}) async {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '$trimmed/api/v1/admin/status/lastfm-cache',
      );
      return LastfmCacheResult.fromJson(response.data) ??
          const LastfmCacheFailure();
    } on DioException {
      return const LastfmCacheFailure();
    }
  }
}

final Provider<LastfmCacheRepository> lastfmCacheRepositoryProvider =
    Provider<LastfmCacheRepository>((Ref ref) {
      return DioLastfmCacheRepository(ref.watch(sessionDioProvider));
    });
