/// Repositorio de `GET /api/v1/admin/providers` (M24b S3/C3, spec
/// `m24b-instance.md` §2.3): el estado de los tres proveedores de la instancia,
/// en orden fijo. Pide `server.status.read`.
///
/// `brake` y `rate_limited_until` ya llegan `null` si han vencido, así que el
/// cliente no compara fechas contra el reloj para ellos. El resultado es
/// sellado: nunca se inventa un proveedor ni una cifra.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

enum ProviderKind { youtubeMusic, spotifyImport, lastfm }

/// Último fallo de YouTube Music o de Spotify import.
class ProviderLastFailure {
  const ProviderLastFailure({required this.failureClass, required this.at});

  /// Clase tal cual la manda el servidor (`rate_limited`, `upstream_changed`…).
  final String failureClass;
  final DateTime at;
}

/// Estado de un proveedor. Los campos que no aplican a su clase de proveedor
/// quedan en `null` (el freno es solo de YouTube Music, la puerta solo de
/// Last.fm).
class ProviderReport {
  const ProviderReport({
    required this.kind,
    required this.isConfigured,
    this.lastFailure,
    this.lastSuccessAt,
    this.brakeUntil,
    this.stopReason,
    this.stoppedAt,
    this.rateLimitedUntil,
    this.linksNeedingReconnect = 0,
  });

  final ProviderKind kind;

  /// `false` solo si el servidor dijo `not_configured` (Last.fm).
  final bool isConfigured;
  final ProviderLastFailure? lastFailure;
  final DateTime? lastSuccessAt;
  final DateTime? brakeUntil;

  /// `invalid_key`, `bad_signature` o `suspended`; `null` si no hay parada.
  final String? stopReason;
  final DateTime? stoppedAt;
  final DateTime? rateLimitedUntil;
  final int linksNeedingReconnect;

  static const Map<String, ProviderKind> _kinds = <String, ProviderKind>{
    'youtube_music': ProviderKind.youtubeMusic,
    'spotify_import': ProviderKind.spotifyImport,
    'lastfm': ProviderKind.lastfm,
  };

  /// `null` si el cuerpo no tiene la forma del contrato.
  static ProviderReport? fromJson(Object? json) {
    if (json is! Map<String, dynamic>) {
      return null;
    }
    final ProviderKind? kind = _kinds[json['id']];
    final Object? configuration = json['configuration'];
    if (kind == null || configuration is! String) {
      return null;
    }
    final Object? failureJson = json['last_failure'];
    ProviderLastFailure? lastFailure;
    if (failureJson != null) {
      lastFailure = _failure(failureJson);
      if (lastFailure == null) {
        return null;
      }
    }
    final Object? gate = json['gate'];
    final Map<String, dynamic> gateMap = gate is Map<String, dynamic>
        ? gate
        : const <String, dynamic>{};
    final Object? brake = json['brake'];
    final Object? links = json['links_needing_reconnect'];
    final Object? stopReason = gateMap['stop_reason'];
    return ProviderReport(
      kind: kind,
      isConfigured: configuration != 'not_configured',
      lastFailure: lastFailure,
      lastSuccessAt: _date(json['last_success_at']),
      brakeUntil: brake is Map<String, dynamic> ? _date(brake['until']) : null,
      stopReason: stopReason is String ? stopReason : null,
      stoppedAt: _date(gateMap['stopped_at']),
      rateLimitedUntil: _date(gateMap['rate_limited_until']),
      linksNeedingReconnect: links is int && links > 0 ? links : 0,
    );
  }

  static ProviderLastFailure? _failure(Object json) {
    if (json is! Map<String, dynamic>) {
      return null;
    }
    final Object? failureClass = json['class'];
    final DateTime? at = _date(json['at']);
    if (failureClass is! String || at == null) {
      return null;
    }
    return ProviderLastFailure(failureClass: failureClass, at: at);
  }

  static DateTime? _date(Object? value) =>
      value is String ? DateTime.tryParse(value) : null;
}

sealed class AdminProvidersResult {
  const AdminProvidersResult();
}

/// Los tres proveedores, en el orden del servidor.
class AdminProvidersApplied extends AdminProvidersResult {
  const AdminProvidersApplied(this.providers);

  final List<ProviderReport> providers;

  /// `null` si el cuerpo no trae los tres proveedores del contrato.
  static AdminProvidersApplied? fromJson(Object? json) {
    final Object? list = json is Map<String, dynamic>
        ? json['providers']
        : null;
    if (list is! List<dynamic>) {
      return null;
    }
    final List<ProviderReport> reports = <ProviderReport>[];
    for (final Object? item in list) {
      final ProviderReport? report = ProviderReport.fromJson(item);
      if (report == null) {
        return null;
      }
      reports.add(report);
    }
    final Set<ProviderKind> kinds = <ProviderKind>{
      for (final ProviderReport report in reports) report.kind,
    };
    if (reports.length != ProviderKind.values.length ||
        kinds.length != ProviderKind.values.length) {
      return null;
    }
    return AdminProvidersApplied(reports);
  }
}

/// No hay lista utilizable: red caída, 403, 503 o un cuerpo que no es el
/// contrato.
class AdminProvidersFailure extends AdminProvidersResult {
  const AdminProvidersFailure();
}

abstract class AdminProvidersRepository {
  Future<AdminProvidersResult> fetchProviders({required String baseUrl});
}

class DioAdminProvidersRepository implements AdminProvidersRepository {
  const DioAdminProvidersRepository(this._dio);

  final Dio _dio;

  @override
  Future<AdminProvidersResult> fetchProviders({required String baseUrl}) async {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '$trimmed/api/v1/admin/providers',
      );
      return AdminProvidersApplied.fromJson(response.data) ??
          const AdminProvidersFailure();
    } on DioException {
      return const AdminProvidersFailure();
    }
  }
}

final Provider<AdminProvidersRepository> adminProvidersRepositoryProvider =
    Provider<AdminProvidersRepository>((Ref ref) {
      return DioAdminProvidersRepository(ref.watch(sessionDioProvider));
    });
