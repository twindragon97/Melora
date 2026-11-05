/// Repositorio de `/api/v1/me/integrations/lastfm…` (M21 C2,
/// `m21-lastfm-link.md` §1.1-§1.5).
///
/// Mismo patrón que `spotify_imports_repository.dart`: resultado sellado,
/// código de error propio y cero excepciones hacia fuera. El cuerpo de estado
/// lo interpreta `parseLastFmStatus`.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../domain/lastfm.dart';
import 'auth_repository.dart' show sessionDioProvider;
import 'catalog_responses.dart' show TrackListItemResponse;
import 'lastfm_status_response.dart';

/// Códigos de error de §1.2-§1.3 más los de red.
enum LastFmErrorCode {
  /// 409 `lastfm_not_configured`.
  notConfigured,

  /// 409 `lastfm_already_linked`.
  alreadyLinked,

  /// 404 `lastfm_no_pending`.
  noPending,

  /// 502 `lastfm_unavailable`: el pendiente se conserva, es reintentable.
  unavailable,

  /// 502 `lastfm_instance_rejected`: la clave de la instancia no vale.
  instanceRejected,

  /// 429 `rate_limited`.
  rateLimited,

  /// 409 `lastfm_auth_error` (M22 §2.3): el vínculo está en `auth_error`.
  authError,

  /// 409 `lastfm_not_linked` (M22 §2.3): ya no hay vínculo.
  notLinked,

  /// Sin respuesta del servidor.
  network,

  /// Respuesta que el cliente no distingue (403, 5xx…).
  unexpected,

  /// Cuerpo que no es un objeto.
  invalidResponse,
}

sealed class LastFmResult<T> {
  const LastFmResult();
}

class LastFmSuccess<T> extends LastFmResult<T> {
  const LastFmSuccess(this.value);

  final T value;
}

class LastFmFailure<T> extends LastFmResult<T> {
  const LastFmFailure(this.code, {this.retryAfter});

  final LastFmErrorCode code;

  /// Sólo con `429`: la cabecera `Retry-After` (en segundos), si vino y es válida.
  final Duration? retryAfter;
}

/// Una entrada de `GET …/scrobbles/recent` (M22 §2.2), sin traducir al dominio.
class RecentScrobbleResponse {
  const RecentScrobbleResponse({
    required this.listenId,
    required this.playedAt,
    required this.row,
  });

  final String listenId;
  final DateTime playedAt;
  final TrackListItemResponse row;
}

/// Parsea `{"items": [...]}`. Lanza [FormatException] si no encaja: una fila
/// rota no se descarta en silencio.
List<RecentScrobbleResponse> parseRecentScrobbles(Map<String, dynamic> body) {
  final Object? rawItems = body['items'];
  if (rawItems is! List<dynamic>) {
    throw const FormatException('Recent scrobbles: falta items o no es lista');
  }
  final List<RecentScrobbleResponse> items = <RecentScrobbleResponse>[];
  for (final Object? raw in rawItems) {
    if (raw is! Map<String, dynamic>) {
      throw const FormatException('Recent scrobbles: entrada que no es objeto');
    }
    final Object? listenId = raw['listen_id'];
    final Object? playedAt = raw['played_at'];
    final Object? row = raw['row'];
    if (listenId is! String ||
        playedAt is! String ||
        row is! Map<String, dynamic>) {
      throw const FormatException('Recent scrobbles: entrada incompleta');
    }
    items.add(
      RecentScrobbleResponse(
        listenId: listenId,
        playedAt: DateTime.parse(playedAt).toUtc(),
        row: TrackListItemResponse.fromJson(row),
      ),
    );
  }
  return items;
}

abstract class LastFmRepository {
  /// `GET` (§1.1).
  Future<LastFmResult<LastFmStatus>> status({required String baseUrl});

  /// `POST /link` (§1.2): estado `pending` con la URL de autorización.
  Future<LastFmResult<LastFmStatus>> startLink({required String baseUrl});

  /// `POST /link/confirm` (§1.3): el estado puede seguir en `pending`.
  Future<LastFmResult<LastFmStatus>> confirmLink({required String baseUrl});

  /// `DELETE /link/pending` (§1.4), idempotente.
  Future<LastFmResult<void>> cancelPending({required String baseUrl});

  /// `DELETE /link` (§1.5), idempotente.
  Future<LastFmResult<void>> unlink({required String baseUrl});

  /// `POST /scrobbles/retry` (M22 §2.3): responde con el estado de §2.1.
  Future<LastFmResult<LastFmStatus>> retryScrobbles({required String baseUrl});

  /// `POST /loved-sync` (M22b §4.2, «Sync now»): `202` con el estado de §2.1.
  Future<LastFmResult<LastFmStatus>> syncLovedNow({required String baseUrl});

  /// `GET /scrobbles/recent` (M22 §2.2). Un `404` (servidor anterior a M22) es
  /// una lista vacía, no un fallo (§2.7).
  Future<LastFmResult<List<RecentScrobbleResponse>>> recentScrobbles({
    required String baseUrl,
  });
}

/// Tope de un `Retry-After` creíble (1 h): más se trata como ausente.
const int _maxRetryAfterSeconds = 3600;

class DioLastFmRepository implements LastFmRepository {
  const DioLastFmRepository(this._dio);

  final Dio _dio;

  @override
  Future<LastFmResult<LastFmStatus>> status({required String baseUrl}) {
    return _sendStatus(() => _dio.get<dynamic>(_root(baseUrl)));
  }

  @override
  Future<LastFmResult<LastFmStatus>> startLink({required String baseUrl}) {
    return _sendStatus(() => _dio.post<dynamic>('${_root(baseUrl)}/link'));
  }

  @override
  Future<LastFmResult<LastFmStatus>> confirmLink({required String baseUrl}) {
    return _sendStatus(
      () => _dio.post<dynamic>('${_root(baseUrl)}/link/confirm'),
    );
  }

  @override
  Future<LastFmResult<void>> cancelPending({required String baseUrl}) {
    return _sendEmpty(
      () => _dio.delete<dynamic>('${_root(baseUrl)}/link/pending'),
    );
  }

  @override
  Future<LastFmResult<void>> unlink({required String baseUrl}) {
    return _sendEmpty(() => _dio.delete<dynamic>('${_root(baseUrl)}/link'));
  }

  @override
  Future<LastFmResult<LastFmStatus>> retryScrobbles({required String baseUrl}) {
    return _sendStatus(
      () => _dio.post<dynamic>('${_root(baseUrl)}/scrobbles/retry'),
    );
  }

  @override
  Future<LastFmResult<LastFmStatus>> syncLovedNow({required String baseUrl}) {
    return _sendStatus(
      () => _dio.post<dynamic>('${_root(baseUrl)}/loved-sync'),
    );
  }

  @override
  Future<LastFmResult<List<RecentScrobbleResponse>>> recentScrobbles({
    required String baseUrl,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_root(baseUrl)}/scrobbles/recent',
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const LastFmFailure<List<RecentScrobbleResponse>>(
          LastFmErrorCode.invalidResponse,
        );
      }
      return LastFmSuccess<List<RecentScrobbleResponse>>(
        parseRecentScrobbles(body),
      );
    } on DioException catch (exception) {
      if (exception.response?.statusCode == 404) {
        return const LastFmSuccess<List<RecentScrobbleResponse>>(
          <RecentScrobbleResponse>[],
        );
      }
      return LastFmFailure<List<RecentScrobbleResponse>>(_translate(exception));
    } on FormatException {
      return const LastFmFailure<List<RecentScrobbleResponse>>(
        LastFmErrorCode.invalidResponse,
      );
    }
  }

  String _root(String baseUrl) {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return '$trimmed/api/v1/me/integrations/lastfm';
  }

  Future<LastFmResult<LastFmStatus>> _sendStatus(
    Future<Response<dynamic>> Function() request,
  ) async {
    try {
      final Response<dynamic> response = await request();
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const LastFmFailure<LastFmStatus>(
          LastFmErrorCode.invalidResponse,
        );
      }
      return LastFmSuccess<LastFmStatus>(parseLastFmStatus(body));
    } on DioException catch (exception) {
      return LastFmFailure<LastFmStatus>(
        _translate(exception),
        retryAfter: _retryAfter(exception.response),
      );
    }
  }

  /// `Retry-After` en segundos enteros entre 0 y 1 h; cualquier otra forma
  /// (fecha HTTP, texto, cabecera repetida ilegible, valor enorme) se ignora y
  /// quien llama usa su plazo por defecto. Se lee la primera si viene repetida.
  Duration? _retryAfter(Response<dynamic>? response) {
    final int? seconds = int.tryParse(
      response?.headers['retry-after']?.firstOrNull ?? '',
    );
    if (seconds == null || seconds < 0 || seconds > _maxRetryAfterSeconds) {
      return null;
    }
    return Duration(seconds: seconds);
  }

  Future<LastFmResult<void>> _sendEmpty(
    Future<Response<dynamic>> Function() request,
  ) async {
    try {
      await request();
      return const LastFmSuccess<void>(null);
    } on DioException catch (exception) {
      return LastFmFailure<void>(_translate(exception));
    }
  }

  LastFmErrorCode _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return LastFmErrorCode.network;
    }
    switch (_errorCode(response.data)) {
      case 'lastfm_not_configured':
        return LastFmErrorCode.notConfigured;
      case 'lastfm_already_linked':
        return LastFmErrorCode.alreadyLinked;
      case 'lastfm_no_pending':
        return LastFmErrorCode.noPending;
      case 'lastfm_unavailable':
        return LastFmErrorCode.unavailable;
      case 'lastfm_instance_rejected':
        return LastFmErrorCode.instanceRejected;
      case 'lastfm_auth_error':
        return LastFmErrorCode.authError;
      case 'lastfm_not_linked':
        return LastFmErrorCode.notLinked;
      case 'rate_limited':
        return LastFmErrorCode.rateLimited;
    }
    return response.statusCode == 429
        ? LastFmErrorCode.rateLimited
        : LastFmErrorCode.unexpected;
  }

  /// El `code` de la raíz del cuerpo de error (la forma que emite el servidor).
  String? _errorCode(Object? body) {
    final Object? value = body is Map<String, dynamic> ? body['code'] : null;
    return value is String ? value : null;
  }
}

final Provider<LastFmRepository> lastFmRepositoryProvider =
    Provider<LastFmRepository>((Ref ref) {
      return DioLastFmRepository(ref.watch(sessionDioProvider));
    });
