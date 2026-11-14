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

/// Qué pasa con el audio al fusionar, **tal como lo calcula el servidor**
/// (spec §4.3). El cliente lo enseña y no lo deriva.
enum MergeAudioOutcome {
  keepSurvivor,
  takeAbsorbed,
  none;

  static MergeAudioOutcome parse(Object? wire) => switch (wire) {
    'keep_survivor' => keepSurvivor,
    'take_absorbed' => takeAbsorbed,
    'none' => none,
    _ => throw FormatException('audio_outcome desconocido: $wire'),
  };
}

enum MergeAudioState {
  available,
  downloading,
  none;

  static MergeAudioState parse(Object? wire) => switch (wire) {
    'available' => available,
    'downloading' => downloading,
    'none' => none,
    _ => throw FormatException('audio_state desconocido: $wire'),
  };
}

/// Avisos de la vista previa (`warnings`). Los que no se conocen se ignoran.
enum MergeWarning { variantDiffers, durationOver3s }

/// `Detail` de una pista en la vista previa. Solo catálogo (D-363.4).
class MergeTrackDetail {
  const MergeTrackDetail({
    required this.id,
    required this.title,
    required this.artistName,
    required this.featured,
    required this.durationMs,
    required this.versionType,
    required this.versionLabel,
    required this.explicitness,
    required this.albums,
    required this.videoId,
    required this.audioState,
    required this.createdAt,
    this.artwork,
  });

  factory MergeTrackDetail.fromJson(Map<String, dynamic> json) =>
      MergeTrackDetail(
        id: json['id'] as String,
        title: json['title'] as String,
        artistName: json['artist_name'] as String,
        featured: <String>[
          for (final Object? name in json['featured'] as List<Object?>)
            name! as String,
        ],
        artwork: ServerArtwork.tryParse(json['artwork']),
        durationMs: json['duration_ms'] as int? ?? 0,
        versionType: json['version_type'] as String? ?? '',
        versionLabel: json['version_label'] as String? ?? '',
        explicitness: json['explicitness'] as String? ?? 'unknown',
        albums: <String>[
          for (final Object? album in json['albums'] as List<Object?>)
            (album! as Map<String, dynamic>)['title'] as String,
        ],
        videoId: json['video_id'] as String?,
        audioState: MergeAudioState.parse(json['audio_state']),
        createdAt: DateTime.parse(json['created_at'] as String),
      );

  final String id;
  final String title;
  final String artistName;
  final List<String> featured;
  final ServerArtwork? artwork;
  final int durationMs;
  final String versionType;
  final String versionLabel;

  /// `explicit`, `clean` o `unknown`: texto, no booleano.
  final String explicitness;
  final List<String> albums;
  final String? videoId;
  final MergeAudioState audioState;
  final DateTime createdAt;
}

class MergePreview {
  const MergePreview({
    required this.absorbed,
    required this.survivor,
    required this.audioOutcome,
    required this.cancelsDownload,
    required this.warnings,
    required this.suggestedSurvivorId,
  });

  factory MergePreview.fromJson(Map<String, dynamic> json) => MergePreview(
    absorbed: MergeTrackDetail.fromJson(
      json['absorbed'] as Map<String, dynamic>,
    ),
    survivor: MergeTrackDetail.fromJson(
      json['survivor'] as Map<String, dynamic>,
    ),
    audioOutcome: MergeAudioOutcome.parse(json['audio_outcome']),
    cancelsDownload: json['cancels_download'] as bool,
    warnings: <MergeWarning>{
      for (final Object? warning in json['warnings'] as List<Object?>)
        if (warning == 'variant_differs')
          MergeWarning.variantDiffers
        else if (warning == 'duration_over_3s')
          MergeWarning.durationOver3s,
    },
    suggestedSurvivorId: json['suggested_survivor_id'] as String,
  );

  final MergeTrackDetail absorbed;
  final MergeTrackDetail survivor;
  final MergeAudioOutcome audioOutcome;
  final bool cancelsDownload;
  final Set<MergeWarning> warnings;
  final String suggestedSurvivorId;
}

sealed class MergePreviewResult {
  const MergePreviewResult();
}

class MergePreviewLoaded extends MergePreviewResult {
  const MergePreviewLoaded(this.preview);
  final MergePreview preview;
}

/// `404`: alguna de las dos ya no existe o ya está fusionada.
class MergePreviewGone extends MergePreviewResult {
  const MergePreviewGone();
}

class MergePreviewFailure extends MergePreviewResult {
  const MergePreviewFailure();
}

/// Por qué falló un merge (spec §2.3 y 06).
enum MergeFailure {
  /// `409 merge.stale` (y `404`: ya no existe): el par cambió.
  stale,

  /// `409 merge.busy`: el merge sigue disponible.
  busy,

  /// `409 merge.conflict`: no se cambió nada.
  conflict,

  /// Cualquier otra cosa: red, `5xx`, `400`, `422`.
  other,
}

sealed class MergeResult {
  const MergeResult();
}

class MergeDone extends MergeResult {
  const MergeDone({
    required this.mergeId,
    required this.survivorId,
    required this.audioOutcome,
    required this.downloadCancelled,
  });
  final String mergeId;
  final String survivorId;
  final MergeAudioOutcome audioOutcome;
  final bool downloadCancelled;
}

class MergeFailed extends MergeResult {
  const MergeFailed(this.failure);
  final MergeFailure failure;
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

  /// Vista previa de fusionar [absorbedId] en [survivorId] (spec §2.2).
  Future<MergePreviewResult> fetchTrackMergePreview({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_root(baseUrl)}/api/v1/admin/catalog/track/$absorbedId/merge-preview',
        queryParameters: <String, String>{'into': survivorId},
      );
      return MergePreviewLoaded(
        MergePreview.fromJson(response.data as Map<String, dynamic>),
      );
    } on DioException catch (exception) {
      return exception.response?.statusCode == 404
          ? const MergePreviewGone()
          : const MergePreviewFailure();
    } catch (_) {
      return const MergePreviewFailure();
    }
  }

  /// Fusiona [absorbedId] en [survivorId] (spec §2.3).
  Future<MergeResult> mergeTracks({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
    String? reason,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_root(baseUrl)}/api/v1/admin/catalog/track/$absorbedId/merge',
        data: <String, Object?>{'into_id': survivorId, 'reason': reason},
      );
      final Map<String, dynamic> body = response.data as Map<String, dynamic>;
      return MergeDone(
        mergeId: body['merge_id'] as String,
        survivorId: body['survivor_id'] as String,
        audioOutcome: MergeAudioOutcome.parse(body['audio_outcome']),
        downloadCancelled: body['download_cancelled'] as bool,
      );
    } on DioException catch (exception) {
      final Response<dynamic>? response = exception.response;
      final Object? body = response?.data;
      final Object? code = body is Map ? body['code'] : null;
      if (response?.statusCode == 404) {
        return const MergeFailed(MergeFailure.stale);
      }
      return MergeFailed(switch (code) {
        'merge.stale' => MergeFailure.stale,
        'merge.busy' => MergeFailure.busy,
        'merge.conflict' => MergeFailure.conflict,
        _ => MergeFailure.other,
      });
    } catch (_) {
      return const MergeFailed(MergeFailure.other);
    }
  }
}

final Provider<AdminDuplicatesRepository> adminDuplicatesRepositoryProvider =
    Provider<AdminDuplicatesRepository>(
      (Ref ref) => AdminDuplicatesRepository(ref.watch(sessionDioProvider)),
    );
