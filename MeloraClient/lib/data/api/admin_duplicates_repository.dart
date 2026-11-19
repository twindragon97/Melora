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
    this.hasAudio = false,
    this.isDownloading = false,
  });

  /// Lanza si falta un campo obligatorio; el repositorio lo traduce a fallo.
  factory DuplicateTrackSummary.fromJson(Map<String, dynamic> json) =>
      DuplicateTrackSummary(
        id: json['id'] as String,
        title: json['title'] as String,
        artistName: json['artist_name'] as String,
        durationMs: json['duration_ms'] as int? ?? 0,
        artwork: ServerArtwork.tryParse(json['artwork']),
        hasAudio: json['has_audio'] as bool? ?? false,
        isDownloading: json['is_downloading'] as bool? ?? false,
      );

  final String id;
  final String title;
  final String artistName;
  final int durationMs;
  final ServerArtwork? artwork;
  final bool hasAudio;
  final bool isDownloading;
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

/// Un lado del par de artistas. No reutiliza el resumen de pista: este no trae
/// `title` ni `artist_name`.
class DuplicateArtistSummary {
  const DuplicateArtistSummary({
    required this.id,
    required this.name,
    required this.trackCount,
    this.artwork,
  });

  /// Un lado de la lista de candidatos. Lanza si falta un campo obligatorio,
  /// `track_count` incluido (D-378); el repositorio lo traduce a fallo.
  factory DuplicateArtistSummary.fromJson(Map<String, dynamic> json) =>
      DuplicateArtistSummary(
        id: json['id'] as String,
        name: json['name'] as String,
        trackCount: json['track_count'] as int,
        artwork: ServerArtwork.tryParse(json['artwork']),
      );

  /// Un lado de una fila del historial: el servidor no manda `track_count`
  /// ahí, así que queda sin valor en vez de inventar un 0.
  factory DuplicateArtistSummary.fromHistoryJson(Map<String, dynamic> json) =>
      DuplicateArtistSummary(
        id: json['id'] as String,
        name: json['name'] as String,
        trackCount: null,
        artwork: ServerArtwork.tryParse(json['artwork']),
      );

  final String id;
  final String name;
  final ServerArtwork? artwork;

  /// Pistas vivas del artista (D-378). Lo calcula el servidor con la misma
  /// definición que la vista previa: el cliente no lo deriva de nada. `null`
  /// solo en el historial.
  final int? trackCount;
}

/// Par de artistas candidato. Es un tipo propio y no un `DuplicatePair`
/// genérico para que un par de pistas y uno de artistas no se confundan en
/// compilación.
class DuplicateArtistPair {
  const DuplicateArtistPair({
    required this.pairKey,
    required this.a,
    required this.b,
    required this.signals,
  });

  factory DuplicateArtistPair.fromJson(Map<String, dynamic> json) =>
      DuplicateArtistPair(
        pairKey: json['pair_key'] as String,
        a: DuplicateArtistSummary.fromJson(json['a'] as Map<String, dynamic>),
        b: DuplicateArtistSummary.fromJson(json['b'] as Map<String, dynamic>),
        signals: <DuplicateSignal>[
          for (final Object? signal in json['signals'] as List<Object?>)
            DuplicateSignal.fromJson(signal! as Map<String, dynamic>),
        ],
      );

  final String pairKey;
  final DuplicateArtistSummary a;
  final DuplicateArtistSummary b;
  final List<DuplicateSignal> signals;
}

sealed class DuplicatesPageResult {
  const DuplicatesPageResult();
}

/// Página de pares de **pistas**.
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

/// Página de pares de **artistas**. Es un tipo paralelo y no un
/// `DuplicatesPageLoaded<T>` para que `is DuplicatesPageLoaded` (el código de
/// pistas ya escrito) nunca acepte una página de artistas por error, y para no
/// cambiar la firma que usan los fakes de pistas.
class DuplicatesArtistPageLoaded extends DuplicatesPageResult {
  const DuplicatesArtistPageLoaded({
    required this.pairs,
    required this.nextCursor,
    required this.total,
  });
  final List<DuplicateArtistPair> pairs;
  final String? nextCursor;
  final int total;
}

/// El tipo de entidad que se compara, tal como lo escribe el servidor.
enum DuplicateKind {
  track('track'),
  artist('artist');

  const DuplicateKind(this.wire);
  final String wire;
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
    this.blocked = false,
  });

  factory MergePreview.fromJson(Map<String, dynamic> json) => MergePreview(
    blocked: json['blocked'] != null,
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

  /// Conflicto que impide fusionar. **El servidor manda la razón o nada**
  /// (`"mbid_conflict"` o `null`, nunca un booleano), así que se parsea por
  /// presencia: castearlo a `bool?` lanzaba y el fallo se traducía a «error de
  /// carga», justo en el único caso para el que existe esta pantalla. En pistas
  /// siempre viene `null`.
  final bool blocked;
}

/// `Detail` de un artista en la vista previa. Solo catálogo (D-363.4).
class MergeArtistDetail {
  const MergeArtistDetail({
    required this.id,
    required this.name,
    required this.trackCount,
    required this.albumCount,
    required this.createdAt,
    this.artwork,
    this.youtubeChannelId,
    this.mbid,
  });

  factory MergeArtistDetail.fromJson(Map<String, dynamic> json) =>
      MergeArtistDetail(
        id: json['id'] as String,
        name: json['name'] as String,
        artwork: ServerArtwork.tryParse(json['artwork']),
        youtubeChannelId: json['youtube_channel_id'] as String?,
        mbid: json['mbid'] as String?,
        trackCount: json['track_count'] as int,
        albumCount: json['album_count'] as int,
        createdAt: DateTime.parse(json['created_at'] as String),
      );

  final String id;
  final String name;
  final ServerArtwork? artwork;
  final String? youtubeChannelId;

  /// Identificador efectivo (D-376): el servidor decide de dónde sale.
  final String? mbid;
  final int trackCount;
  final int albumCount;
  final DateTime createdAt;
}

class ArtistMergePreview {
  const ArtistMergePreview({
    required this.absorbed,
    required this.survivor,
    required this.audioOutcome,
    required this.cancelsDownload,
    required this.warnings,
    required this.blocked,
    required this.suggestedSurvivorId,
  });

  factory ArtistMergePreview.fromJson(Map<String, dynamic> json) =>
      ArtistMergePreview(
        absorbed: MergeArtistDetail.fromJson(
          json['absorbed'] as Map<String, dynamic>,
        ),
        survivor: MergeArtistDetail.fromJson(
          json['survivor'] as Map<String, dynamic>,
        ),
        audioOutcome: MergeAudioOutcome.parse(json['audio_outcome']),
        cancelsDownload: json['cancels_download'] as bool,
        warnings: <String>[
          for (final Object? warning in json['warnings'] as List<Object?>)
            warning! as String,
        ],
        blocked: json['blocked'] != null,
        suggestedSurvivorId: json['suggested_survivor_id'] as String,
      );

  final MergeArtistDetail absorbed;
  final MergeArtistDetail survivor;
  final MergeAudioOutcome audioOutcome;
  final bool cancelsDownload;

  /// Vendrá vacío hoy; se guardan en crudo porque no hay avisos de artista
  /// definidos.
  final List<String> warnings;

  /// `true`: conflicto de MusicBrainz, son artistas distintos y no se fusionan.
  final bool blocked;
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

/// Resultado de la vista previa de artistas. Es una jerarquía paralela a
/// [MergePreviewResult] para que una vista previa de pistas y una de artistas
/// no se confundan en compilación.
sealed class ArtistMergePreviewResult {
  const ArtistMergePreviewResult();
}

class ArtistMergePreviewLoaded extends ArtistMergePreviewResult {
  const ArtistMergePreviewLoaded(this.preview);
  final ArtistMergePreview preview;
}

/// `404`: alguno de los dos ya no existe o ya está fusionado.
class ArtistMergePreviewGone extends ArtistMergePreviewResult {
  const ArtistMergePreviewGone();
}

class ArtistMergePreviewFailure extends ArtistMergePreviewResult {
  const ArtistMergePreviewFailure();
}

/// Por qué falló un merge (spec §2.3 y 06).
enum MergeFailure {
  /// `409 merge.stale`: el par cambió.
  stale,

  /// `404`: una de las pistas no existe (o el tipo no está disponible).
  notFound,

  /// `409 merge.busy`: el merge sigue disponible.
  busy,

  /// `409 merge.conflict`: no se cambió nada.
  conflict,

  /// `409 merge.mbid_conflict` (solo artistas): MusicBrainz distintos, no son
  /// el mismo artista y no se pueden fusionar.
  mbidConflict,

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

/// Por qué el servidor dice que un merge no se puede deshacer (spec §2.4 y
/// §2.7). `unknown` cubre un valor que este cliente no conoce.
enum MergeUndoBlock {
  laterMerge,
  audioChanged,
  alreadyUndone,
  unknown;

  static MergeUndoBlock parse(Object? wire) => switch (wire) {
    'later_merge' => laterMerge,
    'audio_changed' => audioChanged,
    'already_undone' => alreadyUndone,
    _ => unknown,
  };
}

/// Una fila del registro (`GET .../merges`). Solo catálogo y el nombre público
/// del admin que fusionó (D-363.4).
class MergeHistoryEntry {
  const MergeHistoryEntry({
    required this.mergeId,
    required this.absorbed,
    required this.survivor,
    required this.actorDisplayName,
    required this.mergedAt,
    required this.undoneAt,
    required this.canUndo,
    required this.blockedBy,
  });

  factory MergeHistoryEntry.fromJson(Map<String, dynamic> json) {
    final Object? blocked = json['undo_blocked_by'];
    final Object? undoneAt = json['undone_at'];
    return MergeHistoryEntry(
      mergeId: json['merge_id'] as String,
      absorbed: DuplicateTrackSummary.fromJson(
        json['absorbed'] as Map<String, dynamic>,
      ),
      survivor: DuplicateTrackSummary.fromJson(
        json['survivor'] as Map<String, dynamic>,
      ),
      actorDisplayName: json['actor_display_name'] as String,
      mergedAt: DateTime.parse(json['merged_at'] as String),
      undoneAt: undoneAt is String ? DateTime.parse(undoneAt) : null,
      canUndo: json['can_undo'] as bool,
      blockedBy: blocked == null ? null : MergeUndoBlock.parse(blocked),
    );
  }

  final String mergeId;
  final DuplicateTrackSummary absorbed;
  final DuplicateTrackSummary survivor;

  /// Tal como lo manda el servidor, también «deleted user».
  final String actorDisplayName;
  final DateTime mergedAt;
  final DateTime? undoneAt;
  final bool canUndo;
  final MergeUndoBlock? blockedBy;

  MergeHistoryEntry copyWith({
    DateTime? undoneAt,
    bool? canUndo,
    MergeUndoBlock? blockedBy,
  }) => MergeHistoryEntry(
    mergeId: mergeId,
    absorbed: absorbed,
    survivor: survivor,
    actorDisplayName: actorDisplayName,
    mergedAt: mergedAt,
    undoneAt: undoneAt ?? this.undoneAt,
    canUndo: canUndo ?? this.canUndo,
    blockedBy: blockedBy ?? this.blockedBy,
  );
}

sealed class MergeHistoryPageResult {
  const MergeHistoryPageResult();
}

class MergeHistoryLoaded extends MergeHistoryPageResult {
  const MergeHistoryLoaded({required this.entries, required this.nextCursor});
  final List<MergeHistoryEntry> entries;
  final String? nextCursor;
}

/// Sin respuesta, `403`, `422` (cursor inválido), cuerpo ilegible...
class MergeHistoryFailure extends MergeHistoryPageResult {
  const MergeHistoryFailure();
}

/// Fila del registro de merges de artistas. Es hermana de [MergeHistoryEntry]
/// y no la misma con un genérico, para que una fila de pistas y una de artistas
/// no se confundan en compilación. Con artistas `blockedBy` solo puede ser
/// `laterMerge` o `alreadyUndone`: no hay audio que cambie.
class ArtistMergeHistoryEntry {
  const ArtistMergeHistoryEntry({
    required this.mergeId,
    required this.absorbed,
    required this.survivor,
    required this.actorDisplayName,
    required this.mergedAt,
    required this.undoneAt,
    required this.canUndo,
    required this.blockedBy,
    this.reason,
  });

  /// Lanza si falta un campo obligatorio; el repositorio lo traduce a fallo.
  factory ArtistMergeHistoryEntry.fromJson(Map<String, dynamic> json) {
    final Object? blocked = json['undo_blocked_by'];
    final Object? undoneAt = json['undone_at'];
    final Object? reason = json['reason'];
    return ArtistMergeHistoryEntry(
      mergeId: json['merge_id'] as String,
      absorbed: DuplicateArtistSummary.fromHistoryJson(
        json['absorbed'] as Map<String, dynamic>,
      ),
      survivor: DuplicateArtistSummary.fromHistoryJson(
        json['survivor'] as Map<String, dynamic>,
      ),
      actorDisplayName: json['actor_display_name'] as String,
      mergedAt: DateTime.parse(json['merged_at'] as String),
      reason: reason is String ? reason : null,
      undoneAt: undoneAt is String ? DateTime.parse(undoneAt) : null,
      canUndo: json['can_undo'] as bool,
      blockedBy: blocked == null ? null : MergeUndoBlock.parse(blocked),
    );
  }

  final String mergeId;
  final DuplicateArtistSummary absorbed;
  final DuplicateArtistSummary survivor;

  /// Tal como lo manda el servidor, también «deleted user».
  final String actorDisplayName;
  final DateTime mergedAt;
  final String? reason;
  final DateTime? undoneAt;
  final bool canUndo;
  final MergeUndoBlock? blockedBy;

  ArtistMergeHistoryEntry copyWith({
    DateTime? undoneAt,
    bool? canUndo,
    MergeUndoBlock? blockedBy,
  }) => ArtistMergeHistoryEntry(
    mergeId: mergeId,
    absorbed: absorbed,
    survivor: survivor,
    actorDisplayName: actorDisplayName,
    mergedAt: mergedAt,
    reason: reason,
    undoneAt: undoneAt ?? this.undoneAt,
    canUndo: canUndo ?? this.canUndo,
    blockedBy: blockedBy ?? this.blockedBy,
  );
}

sealed class ArtistMergeHistoryPageResult {
  const ArtistMergeHistoryPageResult();
}

class ArtistMergeHistoryLoaded extends ArtistMergeHistoryPageResult {
  const ArtistMergeHistoryLoaded({
    required this.entries,
    required this.nextCursor,
  });
  final List<ArtistMergeHistoryEntry> entries;
  final String? nextCursor;
}

/// Sin respuesta, `403`, `422` (cursor inválido), cuerpo ilegible...
class ArtistMergeHistoryFailure extends ArtistMergeHistoryPageResult {
  const ArtistMergeHistoryFailure();
}

sealed class MergeUndoResult {
  const MergeUndoResult();
}

class MergeUndone extends MergeUndoResult {
  const MergeUndone(this.undoneAt);
  final DateTime undoneAt;
}

/// `409 merge.undo_blocked`: [reason] es el que dice el servidor **ahora**,
/// que puede no ser el que decía el listado.
class MergeUndoBlocked extends MergeUndoResult {
  const MergeUndoBlocked(this.reason);
  final MergeUndoBlock reason;
}

/// `404`: el merge ya no existe.
class MergeUndoGone extends MergeUndoResult {
  const MergeUndoGone();
}

/// `409 merge.busy`: se puede reintentar.
class MergeUndoBusy extends MergeUndoResult {
  const MergeUndoBusy();
}

/// `409 merge.conflict`, `5xx`, red, cuerpo ilegible: no se cambió nada.
class MergeUndoFailed extends MergeUndoResult {
  const MergeUndoFailed();
}

/// Página cruda: el tipo de los pares lo decide quien la pidió.
class _RawPage {
  const _RawPage({
    required this.items,
    required this.nextCursor,
    required this.total,
  }) : failure = null;

  const _RawPage.failed(DuplicatesPageResult this.failure)
    : items = const <Object?>[],
      nextCursor = null,
      total = 0;

  final List<Object?> items;
  final String? nextCursor;
  final int total;
  final DuplicatesPageResult? failure;
}

class AdminDuplicatesRepository {
  const AdminDuplicatesRepository(this._dio);

  final Dio _dio;

  String _root(String baseUrl) => baseUrl.endsWith('/')
      ? baseUrl.substring(0, baseUrl.length - 1)
      : baseUrl;

  /// Pares candidatos de pistas (`kind=track`).
  Future<DuplicatesPageResult> fetchTrackPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    final _RawPage page = await _fetchRawPage(
      baseUrl,
      DuplicateKind.track,
      cursor,
      limit,
    );
    if (page.failure != null) {
      return page.failure!;
    }
    try {
      return DuplicatesPageLoaded(
        pairs: <DuplicatePair>[
          for (final Object? item in page.items)
            DuplicatePair.fromJson(item! as Map<String, dynamic>),
        ],
        nextCursor: page.nextCursor,
        total: page.total,
      );
    } catch (_) {
      return const DuplicatesPageFailure();
    }
  }

  /// Pares candidatos de artistas (`kind=artist`).
  Future<DuplicatesPageResult> fetchArtistPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    final _RawPage page = await _fetchRawPage(
      baseUrl,
      DuplicateKind.artist,
      cursor,
      limit,
    );
    if (page.failure != null) {
      return page.failure!;
    }
    try {
      return DuplicatesArtistPageLoaded(
        pairs: <DuplicateArtistPair>[
          for (final Object? item in page.items)
            DuplicateArtistPair.fromJson(item! as Map<String, dynamic>),
        ],
        nextCursor: page.nextCursor,
        total: page.total,
      );
    } catch (_) {
      return const DuplicatesPageFailure();
    }
  }

  /// Pide la página y la devuelve sin interpretar los pares; los fallos de
  /// transporte vienen ya traducidos en [_RawPage.failure].
  Future<_RawPage> _fetchRawPage(
    String baseUrl,
    DuplicateKind kind,
    String? cursor,
    int limit,
  ) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_root(baseUrl)}/api/v1/admin/catalog/duplicates',
        queryParameters: <String, Object>{
          'kind': kind.wire,
          'limit': limit,
          'cursor': ?cursor,
        },
      );
      final Object? body = response.data;
      final Object? items = body is Map ? body['items'] : null;
      final Object? total = body is Map ? body['total'] : null;
      if (items is! List || total is! int) {
        return const _RawPage.failed(DuplicatesPageFailure());
      }
      final Object? next = (body as Map)['next_cursor'];
      return _RawPage(
        items: items,
        nextCursor: next is String ? next : null,
        total: total,
      );
    } on DioException catch (exception) {
      return _RawPage.failed(
        exception.response?.statusCode == 403
            ? const DuplicatesPageForbidden()
            : const DuplicatesPageFailure(),
      );
    } catch (_) {
      return const _RawPage.failed(DuplicatesPageFailure());
    }
  }

  /// Descarta un par de pistas.
  Future<DuplicateChangeResult> dismiss({
    required String baseUrl,
    required String aId,
    required String bId,
  }) => _change(baseUrl, 'dismiss', DuplicateKind.track, aId, bId);

  Future<DuplicateChangeResult> undismiss({
    required String baseUrl,
    required String aId,
    required String bId,
  }) => _change(baseUrl, 'undismiss', DuplicateKind.track, aId, bId);

  Future<DuplicateChangeResult> dismissArtists({
    required String baseUrl,
    required String aId,
    required String bId,
  }) => _change(baseUrl, 'dismiss', DuplicateKind.artist, aId, bId);

  Future<DuplicateChangeResult> undismissArtists({
    required String baseUrl,
    required String aId,
    required String bId,
  }) => _change(baseUrl, 'undismiss', DuplicateKind.artist, aId, bId);

  Future<DuplicateChangeResult> _change(
    String baseUrl,
    String action,
    DuplicateKind kind,
    String aId,
    String bId,
  ) async {
    try {
      await _dio.post<dynamic>(
        '${_root(baseUrl)}/api/v1/admin/catalog/duplicates/$action',
        data: <String, String>{'kind': kind.wire, 'a_id': aId, 'b_id': bId},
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
  }) => _fetchMergePreview<MergePreviewResult>(
    baseUrl,
    DuplicateKind.track,
    absorbedId,
    survivorId,
    parse: (Map<String, dynamic> json) =>
        MergePreviewLoaded(MergePreview.fromJson(json)),
    gone: const MergePreviewGone(),
    failure: const MergePreviewFailure(),
  );

  /// Vista previa de fusionar el artista [absorbedId] en [survivorId].
  Future<ArtistMergePreviewResult> fetchArtistMergePreview({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
  }) => _fetchMergePreview<ArtistMergePreviewResult>(
    baseUrl,
    DuplicateKind.artist,
    absorbedId,
    survivorId,
    parse: (Map<String, dynamic> json) =>
        ArtistMergePreviewLoaded(ArtistMergePreview.fromJson(json)),
    gone: const ArtistMergePreviewGone(),
    failure: const ArtistMergePreviewFailure(),
  );

  Future<T> _fetchMergePreview<T>(
    String baseUrl,
    DuplicateKind kind,
    String absorbedId,
    String survivorId, {
    required T Function(Map<String, dynamic> json) parse,
    required T gone,
    required T failure,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_root(baseUrl)}/api/v1/admin/catalog/${kind.wire}/$absorbedId/merge-preview',
        queryParameters: <String, String>{'into': survivorId},
      );
      return parse(response.data as Map<String, dynamic>);
    } on DioException catch (exception) {
      return exception.response?.statusCode == 404 ? gone : failure;
    } catch (_) {
      return failure;
    }
  }

  /// Fusiona [absorbedId] en [survivorId] (spec §2.3).
  Future<MergeResult> mergeTracks({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
    String? reason,
  }) => _merge(baseUrl, DuplicateKind.track, absorbedId, survivorId, reason);

  /// Fusiona el artista [absorbedId] en [survivorId].
  Future<MergeResult> mergeArtists({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
    String? reason,
  }) => _merge(baseUrl, DuplicateKind.artist, absorbedId, survivorId, reason);

  Future<MergeResult> _merge(
    String baseUrl,
    DuplicateKind kind,
    String absorbedId,
    String survivorId,
    String? reason,
  ) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_root(baseUrl)}/api/v1/admin/catalog/${kind.wire}/$absorbedId/merge',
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
        return const MergeFailed(MergeFailure.notFound);
      }
      return MergeFailed(switch (code) {
        'merge.stale' => MergeFailure.stale,
        'merge.busy' => MergeFailure.busy,
        'merge.conflict' => MergeFailure.conflict,
        'merge.mbid_conflict' => MergeFailure.mbidConflict,
        _ => MergeFailure.other,
      });
    } catch (_) {
      return const MergeFailed(MergeFailure.other);
    }
  }

  /// Registro de merges de pistas, el más reciente primero (spec §2.4).
  Future<MergeHistoryPageResult> fetchTrackMerges({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_root(baseUrl)}/api/v1/admin/catalog/merges',
        queryParameters: <String, Object>{
          'kind': DuplicateKind.track.wire,
          'limit': limit,
          'cursor': ?cursor,
        },
      );
      final Object? body = response.data;
      final Object? items = body is Map ? body['items'] : null;
      if (items is! List) {
        return const MergeHistoryFailure();
      }
      final Object? next = (body as Map)['next_cursor'];
      return MergeHistoryLoaded(
        entries: <MergeHistoryEntry>[
          for (final Object? item in items)
            MergeHistoryEntry.fromJson(item! as Map<String, dynamic>),
        ],
        nextCursor: next is String ? next : null,
      );
    } catch (_) {
      return const MergeHistoryFailure();
    }
  }

  /// Registro de merges de artistas, el más reciente primero.
  Future<ArtistMergeHistoryPageResult> fetchArtistMerges({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_root(baseUrl)}/api/v1/admin/catalog/merges',
        queryParameters: <String, Object>{
          'kind': DuplicateKind.artist.wire,
          'limit': limit,
          'cursor': ?cursor,
        },
      );
      final Object? body = response.data;
      final Object? items = body is Map ? body['items'] : null;
      if (items is! List) {
        return const ArtistMergeHistoryFailure();
      }
      final Object? next = (body as Map)['next_cursor'];
      return ArtistMergeHistoryLoaded(
        entries: <ArtistMergeHistoryEntry>[
          for (final Object? item in items)
            ArtistMergeHistoryEntry.fromJson(item! as Map<String, dynamic>),
        ],
        nextCursor: next is String ? next : null,
      );
    } catch (_) {
      return const ArtistMergeHistoryFailure();
    }
  }

  /// Deshace [mergeId] (spec §2.7). Nunca lanza.
  Future<MergeUndoResult> undoMerge({
    required String baseUrl,
    required String mergeId,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_root(baseUrl)}/api/v1/admin/catalog/merges/$mergeId/undo',
      );
      final Map<String, dynamic> body = response.data as Map<String, dynamic>;
      return MergeUndone(DateTime.parse(body['undone_at'] as String));
    } on DioException catch (exception) {
      final Response<dynamic>? response = exception.response;
      if (response?.statusCode == 404) {
        return const MergeUndoGone();
      }
      final Object? body = response?.data;
      final Object? code = body is Map ? body['code'] : null;
      if (response?.statusCode == 409 && code == 'merge.undo_blocked') {
        // `problem_response` pone `reason` al nivel de `code`, sin `details`.
        return MergeUndoBlocked(
          MergeUndoBlock.parse((body! as Map<dynamic, dynamic>)['reason']),
        );
      }
      return code == 'merge.busy' && response?.statusCode == 409
          ? const MergeUndoBusy()
          : const MergeUndoFailed();
    } catch (_) {
      return const MergeUndoFailed();
    }
  }
}

final Provider<AdminDuplicatesRepository> adminDuplicatesRepositoryProvider =
    Provider<AdminDuplicatesRepository>(
      (Ref ref) => AdminDuplicatesRepository(ref.watch(sessionDioProvider)),
    );
