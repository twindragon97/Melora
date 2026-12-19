/// Repositorio de `GET /api/v1/admin/providers`: el estado de los tres proveedores de la instancia,
/// en orden fijo. Pide `server.status.read`.
///
/// `brake` ya llega `null` si ha vencido, así que el cliente no compara fechas
/// contra el reloj para él. `rate_limited_until` no: puede traer una
/// hora pasada y seguir significando «Rate limited». El resultado es sellado:
/// nunca se inventa un proveedor ni una cifra.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

/// `listenbrainz` no viene en la lista `providers`: va en su propia clave y por
/// eso no cuenta entre los tres proveedores que la lista debe traer.
enum ProviderKind { youtubeMusic, spotifyImport, lastfm, listenbrainz }

/// Cuántos proveedores trae siempre la lista `providers`.
const int listedProviderCount = 3;

enum ListenbrainzCapabilityState { ok, failing, unknown }

class ListenbrainzCapability {
  const ListenbrainzCapability({required this.id, required this.state});

  final String id;
  final ListenbrainzCapabilityState state;
}

/// Bloque `listenbrainz` de `GET /admin/providers`. El token se pone en el
/// servidor; aquí solo se sabe si está.
class ListenbrainzReport {
  const ListenbrainzReport({
    required this.isTokenConfigured,
    required this.capabilities,
  });

  final bool isTokenConfigured;
  final List<ListenbrainzCapability> capabilities;

  // Hay que ampliar este conjunto a la vez que el servidor añade capacidades;
  // las que no estén aquí se descartan en silencio.
  static const Set<String> _knownCapabilityIds = <String>{
    'similar_artists',
    'artist_tags',
    'artist_top_tracks',
    'tag_tracks',
    'track_duration',
  };

  /// `null` si el bloque no tiene la forma del contrato: sin fila, sin error.
  /// Una capacidad rota o desconocida se ignora sin tirar las demás.
  static ListenbrainzReport? fromJson(Object? json) {
    if (json is! Map<String, dynamic>) {
      return null;
    }
    final Object? token = json['token_configured'];
    final Object? list = json['capabilities'];
    if (token is! bool || list is! List<dynamic>) {
      return null;
    }
    final List<ListenbrainzCapability> capabilities =
        <ListenbrainzCapability>[];
    for (final Object? item in list) {
      if (item is! Map<String, dynamic> ||
          !_knownCapabilityIds.contains(item['id'])) {
        continue;
      }
      capabilities.add(
        ListenbrainzCapability(
          id: item['id'] as String,
          state: switch (item['state']) {
            'ok' => ListenbrainzCapabilityState.ok,
            'failing' => ListenbrainzCapabilityState.failing,
            _ => ListenbrainzCapabilityState.unknown,
          },
        ),
      );
    }
    return ListenbrainzReport(
      isTokenConfigured: token,
      capabilities: capabilities,
    );
  }
}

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
    this.proRequiredSince,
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

  /// Desde cuándo Last.fm contesta «Pro Required» a la clave del servidor;
  /// `null` si no, o si el servidor es anterior y no manda la clave.
  final DateTime? proRequiredSince;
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
      proRequiredSince: _date(gateMap['pro_required_since']),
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
  const AdminProvidersApplied(this.providers, {this.listenbrainz});

  final List<ProviderReport> providers;

  /// `null` si el servidor es anterior y no manda la clave.
  final ListenbrainzReport? listenbrainz;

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
    if (reports.length != listedProviderCount ||
        kinds.length != listedProviderCount) {
      return null;
    }
    return AdminProvidersApplied(
      reports,
      listenbrainz: ListenbrainzReport.fromJson(
        (json as Map<String, dynamic>)['listenbrainz'],
      ),
    );
  }
}

/// No hay lista utilizable: red caída, 403, 503 o un cuerpo que no es el
/// contrato.
class AdminProvidersFailure extends AdminProvidersResult {
  const AdminProvidersFailure();
}

/// 403: la cuenta ya no tiene `server.status.read`. Distinto de un fallo de red
/// porque reintentar no lo arregla y la lista anterior ya no debe seguir ahí.
class AdminProvidersForbidden extends AdminProvidersResult {
  const AdminProvidersForbidden();
}

/// Veredicto de `POST /admin/providers/{id}/test`. `notRun` es un
/// 200: el servidor no llamó al proveedor porque su estado ya lo impedía.
enum ProviderTestVerdict { ok, failed, notRun }

/// Resultado de un Test. Sellado: cualquier cosa que no sea el contrato (red,
/// 404, 503, cuerpo raro) es `ProviderTestUnreachable`; el 403 es
/// `ProviderTestForbidden`.
sealed class ProviderTestOutcome {
  const ProviderTestOutcome();
}

class ProviderTestDone extends ProviderTestOutcome {
  const ProviderTestDone({required this.verdict, this.reason, this.latencyMs});

  final ProviderTestVerdict verdict;

  /// Código tal cual lo manda el servidor (`invalid_key`, `timeout`…).
  final String? reason;
  final int? latencyMs;

  static const Map<String, ProviderTestVerdict> _verdicts =
      <String, ProviderTestVerdict>{
        'ok': ProviderTestVerdict.ok,
        'failed': ProviderTestVerdict.failed,
        'not_run': ProviderTestVerdict.notRun,
      };

  /// `null` si el cuerpo no tiene la forma del contrato.
  static ProviderTestDone? fromJson(Object? json) {
    if (json is! Map<String, dynamic>) {
      return null;
    }
    final ProviderTestVerdict? verdict = _verdicts[json['result']];
    if (verdict == null) {
      return null;
    }
    final Object? reason = json['reason'];
    final Object? latency = json['latency_ms'];
    return ProviderTestDone(
      verdict: verdict,
      reason: reason is String ? reason : null,
      latencyMs: latency is int ? latency : null,
    );
  }
}

/// 429: hay un Test reciente para todo el servidor.
class ProviderTestCoolingDown extends ProviderTestOutcome {
  const ProviderTestCoolingDown(this.retryAfterSeconds);

  final int retryAfterSeconds;
}

class ProviderTestUnreachable extends ProviderTestOutcome {
  const ProviderTestUnreachable();
}

/// 403: la cuenta no tiene `server.maintenance.run`.
class ProviderTestForbidden extends ProviderTestOutcome {
  const ProviderTestForbidden();
}

/// Espera si el 429 no trae `retry_after_s` ni `Retry-After` utilizables: el
/// servidor prueba como mucho una vez por minuto.
const int defaultProviderTestCooldownSeconds = 60;

/// El Test de ListenBrainz hace dos peticiones de 9 a 15 s cada una y el
/// servidor le da hasta 190 s; el plazo general de 8 s lo cortaría siempre.
const Duration kListenbrainzTestReceiveTimeout = Duration(seconds: 200);

String _providerPathId(ProviderKind kind) => switch (kind) {
  ProviderKind.youtubeMusic => 'youtube_music',
  ProviderKind.spotifyImport => 'spotify_import',
  ProviderKind.lastfm => 'lastfm',
  ProviderKind.listenbrainz => 'listenbrainz',
};

abstract class AdminProvidersRepository {
  Future<AdminProvidersResult> fetchProviders({required String baseUrl});

  Future<ProviderTestOutcome> testProvider({
    required String baseUrl,
    required ProviderKind kind,
  });
}

class DioAdminProvidersRepository implements AdminProvidersRepository {
  const DioAdminProvidersRepository(this._dio);

  final Dio _dio;

  static String _trim(String baseUrl) => baseUrl.endsWith('/')
      ? baseUrl.substring(0, baseUrl.length - 1)
      : baseUrl;

  @override
  Future<AdminProvidersResult> fetchProviders({required String baseUrl}) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/providers',
      );
      return AdminProvidersApplied.fromJson(response.data) ??
          const AdminProvidersFailure();
    } on DioException catch (error) {
      if (error.response?.statusCode == 403) {
        return const AdminProvidersForbidden();
      }
      return const AdminProvidersFailure();
    }
  }

  @override
  Future<ProviderTestOutcome> testProvider({
    required String baseUrl,
    required ProviderKind kind,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/providers/${_providerPathId(kind)}/test',
        options: kind == ProviderKind.listenbrainz
            ? Options(receiveTimeout: kListenbrainzTestReceiveTimeout)
            : null,
      );
      return ProviderTestDone.fromJson(response.data) ??
          const ProviderTestUnreachable();
    } on DioException catch (error) {
      final Response<dynamic>? response = error.response;
      if (response?.statusCode == 429) {
        return ProviderTestCoolingDown(_retryAfterSeconds(response!));
      }
      if (response?.statusCode == 403) {
        return const ProviderTestForbidden();
      }
      return const ProviderTestUnreachable();
    }
  }

  static int _retryAfterSeconds(Response<dynamic> response) {
    final Object? body = response.data;
    final Object? fromBody = body is Map<String, dynamic>
        ? body['retry_after_s']
        : null;
    if (fromBody is int && fromBody > 0) {
      return fromBody;
    }
    final int? fromHeader = int.tryParse(
      response.headers.value('retry-after') ?? '',
    );
    return fromHeader != null && fromHeader > 0
        ? fromHeader
        : defaultProviderTestCooldownSeconds;
  }
}

final Provider<AdminProvidersRepository> adminProvidersRepositoryProvider =
    Provider<AdminProvidersRepository>((Ref ref) {
      return DioAdminProvidersRepository(ref.watch(sessionDioProvider));
    });
