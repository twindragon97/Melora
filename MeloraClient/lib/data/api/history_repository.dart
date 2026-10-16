/// Repositorio de `GET /api/v1/me/history` (M8 C5, `m8-library.md` §2.4.1).
///
/// Mismo patrón que `recent_searches_repository.dart`: reutiliza el `Dio` de
/// sesión y traduce los fallos al vocabulario de errores del catálogo. El
/// cursor es opaco: se devuelve tal cual, nunca se interpreta.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;
import 'catalog_responses.dart' show TrackListItemResponse;
import 'catalog_result.dart' show CatalogErrorCode;

/// Entrada de la respuesta, sin traducir aún al dominio.
class HistoryItemResponse {
  const HistoryItemResponse({
    required this.listenId,
    required this.playedAt,
    required this.row,
    this.contextKind,
    this.contextId,
  });

  final String listenId;
  final DateTime playedAt;
  final TrackListItemResponse row;
  final String? contextKind;
  final String? contextId;
}

class HistoryPageResponse {
  const HistoryPageResponse({required this.items, required this.nextCursor});

  final List<HistoryItemResponse> items;

  /// `null` cuando no quedan más páginas.
  final String? nextCursor;
}

/// Parsea `{"items": [...], "next_cursor": ...}`. Lanza [FormatException] si
/// el cuerpo o una entrada no encajan con el contrato: una fila rota no se
/// descarta en silencio porque dejaría un hueco en un historial.
HistoryPageResponse parseHistoryPage(Map<String, dynamic> body) {
  final Object? rawItems = body['items'];
  if (rawItems is! List<dynamic>) {
    throw const FormatException('History: falta items o no es lista');
  }
  final Object? rawCursor = body['next_cursor'];
  if (rawCursor != null && rawCursor is! String) {
    throw const FormatException('History: next_cursor no es texto');
  }
  final List<HistoryItemResponse> items = <HistoryItemResponse>[];
  for (final Object? raw in rawItems) {
    if (raw is! Map<String, dynamic>) {
      throw const FormatException('History: entrada que no es objeto');
    }
    final Object? listenId = raw['listen_id'];
    final Object? playedAt = raw['played_at'];
    final Object? row = raw['row'];
    if (listenId is! String ||
        playedAt is! String ||
        row is! Map<String, dynamic>) {
      throw const FormatException('History: entrada incompleta');
    }
    final Object? context = raw['context'];
    final Object? kind = context is Map<String, dynamic>
        ? context['kind']
        : null;
    final Object? id = context is Map<String, dynamic> ? context['id'] : null;
    items.add(
      HistoryItemResponse(
        listenId: listenId,
        playedAt: DateTime.parse(playedAt).toUtc(),
        row: TrackListItemResponse.fromJson(row),
        contextKind: kind is String ? kind : null,
        contextId: id is String ? id : null,
      ),
    );
  }
  final String? nextCursor = rawCursor is String && rawCursor.isNotEmpty
      ? rawCursor
      : null;
  return HistoryPageResponse(items: items, nextCursor: nextCursor);
}

sealed class HistoryResult {
  const HistoryResult();
}

class HistorySuccess extends HistoryResult {
  const HistorySuccess(this.page);

  final HistoryPageResponse page;
}

class HistoryFailure extends HistoryResult {
  const HistoryFailure(this.code);

  final CatalogErrorCode code;
}

abstract class HistoryRepository {
  Future<HistoryResult> fetchPage({required String baseUrl, String? cursor});
}

class DioHistoryRepository implements HistoryRepository {
  const DioHistoryRepository(this._dio);

  final Dio _dio;

  @override
  Future<HistoryResult> fetchPage({
    required String baseUrl,
    String? cursor,
  }) async {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '$trimmed/api/v1/me/history',
        queryParameters: <String, dynamic>{'cursor': ?cursor},
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const HistoryFailure(CatalogErrorCode.invalidResponse);
      }
      return HistorySuccess(parseHistoryPage(body));
    } on DioException catch (exception) {
      return HistoryFailure(_translate(exception));
    } on FormatException {
      return const HistoryFailure(CatalogErrorCode.invalidResponse);
    }
  }

  CatalogErrorCode _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return CatalogErrorCode.network;
    }
    if (response.statusCode == 422) {
      return CatalogErrorCode.invalidCursor;
    }
    final Object? body = response.data;
    if (body is Map<String, dynamic> && body['code'] == 'unavailable') {
      return CatalogErrorCode.unavailable;
    }
    return CatalogErrorCode.network;
  }
}

final Provider<HistoryRepository> historyRepositoryProvider =
    Provider<HistoryRepository>((Ref ref) {
      return DioHistoryRepository(ref.watch(sessionDioProvider));
    });
