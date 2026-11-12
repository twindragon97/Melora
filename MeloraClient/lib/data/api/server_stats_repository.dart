/// Repositorio de `GET /api/v1/server/stats` (M24b S1/C1, spec `m24b-instance.md`
/// §2.1): versión de producto, pistas, álbumes y disco de la instancia.
///
/// Lo puede pedir cualquier sesión (D-357.3). El resultado es sellado para que
/// la tarjeta distinga lo que llegó de lo que no: nunca se inventa una cifra.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

/// Estado del disco. El servidor lo manda `null` entero si no pudo medirlo.
class ServerDisk {
  const ServerDisk({
    required this.freeBytes,
    required this.totalBytes,
    required this.measuredAt,
  });

  final int freeBytes;
  final int totalBytes;
  final DateTime measuredAt;

  /// «Usado» es el disco entero (total − libre), no solo los ficheros de
  /// Melora (maqueta 01b).
  int get usedBytes => totalBytes > freeBytes ? totalBytes - freeBytes : 0;

  /// `null` si algún campo falta o no es válido: el disco se trata entonces
  /// como no medido, en vez de enseñar una cifra a medias.
  static ServerDisk? fromJson(Object? json) {
    if (json is! Map<String, dynamic>) {
      return null;
    }
    final Object? free = json['free_bytes'];
    final Object? total = json['total_bytes'];
    final Object? measured = json['measured_at'];
    if (free is! int || total is! int || free < 0 || total <= 0) {
      return null;
    }
    final DateTime? measuredAt = measured is String
        ? DateTime.tryParse(measured)
        : null;
    if (measuredAt == null) {
      return null;
    }
    return ServerDisk(
      freeBytes: free,
      totalBytes: total,
      measuredAt: measuredAt,
    );
  }
}

class ServerStats {
  const ServerStats({
    required this.serverVersion,
    required this.trackCount,
    required this.albumCount,
    required this.disk,
  });

  final String serverVersion;
  final int trackCount;
  final int albumCount;
  final ServerDisk? disk;

  /// `null` si el cuerpo no tiene la forma del contrato.
  static ServerStats? fromJson(Object? json) {
    if (json is! Map<String, dynamic>) {
      return null;
    }
    final Object? version = json['server_version'];
    final Object? tracks = json['track_count'];
    final Object? albums = json['album_count'];
    if (version is! String ||
        tracks is! int ||
        albums is! int ||
        tracks < 0 ||
        albums < 0) {
      return null;
    }
    return ServerStats(
      serverVersion: version,
      trackCount: tracks,
      albumCount: albums,
      disk: ServerDisk.fromJson(json['disk']),
    );
  }
}

sealed class ServerStatsResult {
  const ServerStatsResult();
}

/// El servidor contestó con cifras.
class ServerStatsApplied extends ServerStatsResult {
  const ServerStatsApplied(this.stats);

  final ServerStats stats;
}

/// El servidor contestó, pero sin cifras utilizables: 404 (versión anterior),
/// 503 (base caída) o un cuerpo que no es el contrato.
class ServerStatsUnavailable extends ServerStatsResult {
  const ServerStatsUnavailable();
}

/// No se pudo hablar con el servidor, o respondió con otro error.
class ServerStatsFailure extends ServerStatsResult {
  const ServerStatsFailure();
}

abstract class ServerStatsRepository {
  Future<ServerStatsResult> fetchStats({required String baseUrl});
}

class DioServerStatsRepository implements ServerStatsRepository {
  const DioServerStatsRepository(this._dio);

  final Dio _dio;

  @override
  Future<ServerStatsResult> fetchStats({required String baseUrl}) async {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '$trimmed/api/v1/server/stats',
      );
      final ServerStats? stats = ServerStats.fromJson(response.data);
      return stats == null
          ? const ServerStatsUnavailable()
          : ServerStatsApplied(stats);
    } on DioException catch (error) {
      final int? status = error.response?.statusCode;
      return status == 404 || status == 503
          ? const ServerStatsUnavailable()
          : const ServerStatsFailure();
    }
  }
}

final Provider<ServerStatsRepository> serverStatsRepositoryProvider =
    Provider<ServerStatsRepository>((Ref ref) {
      return DioServerStatsRepository(ref.watch(sessionDioProvider));
    });
