/// Candidatos a duplicado del catálogo (M24d C1): `GET
/// /api/v1/admin/catalog/duplicates` y `POST .../duplicates/dismiss|undismiss`
/// (spec `m24d-merge.md` §2.1 y §2.5). Requiere `catalog.correct`.
///
/// Vive en `data/api/` porque es el único sitio que puede usar `dio`
/// (ADR-0016). Traduce HTTP a resultados cerrados y nunca lanza.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../domain/server_artwork.dart';
import 'auth_repository.dart' show sessionDioProvider;

/// Un lado del par (`Summary` de pista). Solo catálogo: nada privado (D-363.4).
class DuplicateTrackSummary {
  const DuplicateTrackSummary({
    required this.id,
    required this.title,
    required this.artistName,
    required this.durationMs,
    this.artwork,
  });

  /// Lanza si falta un campo obligatorio; el repositorio lo traduce a fallo.
  factory DuplicateTrackSummary.fromJson(Map<String, dynamic> json) =>
      DuplicateTrackSummary(
        id: json['id'] as String,
        title: json['title'] as String,
        artistName: json['artist_name'] as String,
        durationMs: json['duration_ms'] as int? ?? 0,
        artwork: ServerArtwork.tryParse(json['artwork']),
      );

  final String id;
  final String title;
  final String artistName;
  final int durationMs;
  final ServerArtwork? artwork;
}

/// Lo que propuso el par. Hoy solo existe `same_title_artist` para pistas.
class DuplicateSignal {
  const DuplicateSignal({required this.kind, this.durationDeltaMs});

  factory DuplicateSignal.fromJson(Map<String, dynamic> json) =>
      DuplicateSignal(
        kind: json['kind'] as String,
        durationDeltaMs: json['duration_delta_ms'] as int?,
      );

  final String kind;
  final int? durationDeltaMs;
}

class DuplicatePair {
  const DuplicatePair({
    required this.pairKey,
    required this.a,
    required this.b,
    required this.signals,
  });

  factory DuplicatePair.fromJson(Map<String, dynamic> json) => DuplicatePair(
    pairKey: json['pair_key'] as String,
    a: DuplicateTrackSummary.fromJson(json['a'] as Map<String, dynamic>),
    b: DuplicateTrackSummary.fromJson(json['b'] as Map<String, dynamic>),
    signals: <DuplicateSignal>[
      for (final Object? signal in json['signals'] as List<Object?>)
        DuplicateSignal.fromJson(signal! as Map<String, dynamic>),
    ],
  );

  /// `"<low>:<high>"`, y es también el cursor de la página siguiente.
  final String pairKey;
  final DuplicateTrackSummary a;
  final DuplicateTrackSummary b;
  final List<DuplicateSignal> signals;
}

sealed class DuplicatesPageResult {
  const DuplicatesPageResult();
}

class DuplicatesPageLoaded extends DuplicatesPageResult {
  const DuplicatesPageLoaded({
    required this.pairs,
    required this.nextCursor,
    required this.total,
  });
  final List<DuplicatePair> pairs;
  final String? nextCursor;
  final int total;
}

/// `403`: la sesión ya no tiene `catalog.correct`.
class DuplicatesPageForbidden extends DuplicatesPageResult {
  const DuplicatesPageForbidden();
}

/// Sin respuesta, `503`, cuerpo ilegible o un código que no se conoce.
class DuplicatesPageFailure extends DuplicatesPageResult {
  const DuplicatesPageFailure();
}

enum DuplicateChangeResult {
  /// `204`.
  done,

  /// `404`: alguna de las dos pistas ya no existe (otro admin la unió).
  pairGone,

  /// Cualquier otra cosa, incluida la falta de red.
  failed,
}

class AdminDuplicatesRepository {
  const AdminDuplicatesRepository(this._dio);

  final Dio _dio;

  String _root(String baseUrl) => baseUrl.endsWith('/')
      ? baseUrl.substring(0, baseUrl.length - 1)
      : baseUrl;

  /// Solo `kind=track`: `kind=artist` responde `404` hasta M24d-2 y no se pide.
  Future<DuplicatesPageResult> fetchTrackPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_root(baseUrl)}/api/v1/admin/catalog/duplicates',
        queryParameters: <String, Object>{
          'kind': 'track',
          'limit': limit,
          'cursor': ?cursor,
        },
      );
      final Object? body = response.data;
      final Object? items = body is Map ? body['items'] : null;
      final Object? total = body is Map ? body['total'] : null;
      if (items is! List || total is! int) {
        return const DuplicatesPageFailure();
      }
      final Object? next = (body as Map)['next_cursor'];
      return DuplicatesPageLoaded(
        pairs: <DuplicatePair>[
          for (final Object? item in items)
            DuplicatePair.fromJson(item! as Map<String, dynamic>),
        ],
        nextCursor: next is String ? next : null,
        total: total,
      );
    } on DioException catch (exception) {
      return exception.response?.statusCode == 403
          ? const DuplicatesPageForbidden()
          : const DuplicatesPageFailure();
    } catch (_) {
      return const DuplicatesPageFailure();
    }
  }

  Future<DuplicateChangeResult> dismiss({
    required String baseUrl,
    required String aId,
    required String bId,
  }) => _change(baseUrl, 'dismiss', aId, bId);

  Future<DuplicateChangeResult> undismiss({
    required String baseUrl,
    required String aId,
    required String bId,
  }) => _change(baseUrl, 'undismiss', aId, bId);

  Future<DuplicateChangeResult> _change(
    String baseUrl,
    String action,
    String aId,
    String bId,
  ) async {
    try {
      await _dio.post<dynamic>(
        '${_root(baseUrl)}/api/v1/admin/catalog/duplicates/$action',
        data: <String, String>{'kind': 'track', 'a_id': aId, 'b_id': bId},
      );
      return DuplicateChangeResult.done;
    } on DioException catch (exception) {
      return exception.response?.statusCode == 404
          ? DuplicateChangeResult.pairGone
          : DuplicateChangeResult.failed;
    } catch (_) {
      return DuplicateChangeResult.failed;
    }
  }
}

final Provider<AdminDuplicatesRepository> adminDuplicatesRepositoryProvider =
    Provider<AdminDuplicatesRepository>(
      (Ref ref) => AdminDuplicatesRepository(ref.watch(sessionDioProvider)),
    );
