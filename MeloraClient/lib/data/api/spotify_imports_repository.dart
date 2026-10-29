/// Repositorio de `/api/v1/me/spotify-imports…` (M20 C2,
/// `m20-spotify-import.md` §1.2-§1.8).
///
/// Mismo patrón que `playlists_repository.dart`: resultado sellado, código de
/// error propio y cero excepciones hacia fuera. Las carátulas viajan como
/// [ServerArtwork] en los modelos; las funde el controlador
/// (`artworksOfSpotifyAlbumCandidates`, `response_artworks.dart`).
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../domain/server_artwork.dart';
import 'auth_repository.dart' show sessionDioProvider;
import 'catalog_responses.dart' show TrackListItemResponse;

/// Una pista de muestra de la vista previa (≤ 10).
class SpotifySampleTrack {
  const SpotifySampleTrack({
    required this.title,
    required this.artists,
    this.durationMs,
  });

  factory SpotifySampleTrack.fromJson(Map<String, dynamic> json) {
    final Object? durationMs = json['duration_ms'];
    return SpotifySampleTrack(
      title: _string(json, 'title'),
      artists: _strings(json['artists']),
      durationMs: durationMs is int ? durationMs : null,
    );
  }

  final String title;
  final List<String> artists;
  final int? durationMs;
}

/// Una playlist del mismo usuario ya importada desde el mismo origen (D-282.3).
class AlreadyImportedPlaylist {
  const AlreadyImportedPlaylist({
    required this.playlistId,
    required this.name,
    required this.importedAt,
  });

  factory AlreadyImportedPlaylist.fromJson(Map<String, dynamic> json) {
    return AlreadyImportedPlaylist(
      playlistId: _string(json, 'playlist_id'),
      name: _string(json, 'name'),
      importedAt: DateTime.parse(_string(json, 'imported_at')).toUtc(),
    );
  }

  final String playlistId;
  final String name;
  final DateTime importedAt;
}

/// Respuesta de `POST /preview` (§1.2). No lleva portada de Spotify [DM-5].
class SpotifyImportPreview {
  const SpotifyImportPreview({
    required this.spotifyId,
    required this.name,
    required this.nameTruncated,
    required this.descriptionTruncated,
    required this.total,
    required this.skippedLocal,
    required this.skippedEpisode,
    required this.isPersonalizedMix,
    required this.sample,
    required this.alreadyImported,
    required this.canDownload,
    this.description,
    this.ownerName,
  });

  factory SpotifyImportPreview.fromJson(Map<String, dynamic> json) {
    final Object? total = json['total'];
    return SpotifyImportPreview(
      spotifyId: _string(json, 'spotify_id'),
      name: _string(json, 'name'),
      nameTruncated: json['name_truncated'] == true,
      description: _optionalString(json, 'description'),
      descriptionTruncated: json['description_truncated'] == true,
      ownerName: _optionalString(json, 'owner_name'),
      total: total is int ? total : 0,
      skippedLocal: _count(json, 'skipped_local'),
      skippedEpisode: _count(json, 'skipped_episode'),
      isPersonalizedMix: json['is_personalized_mix'] == true,
      sample: <SpotifySampleTrack>[
        for (final Object? raw in _list(json['sample']))
          SpotifySampleTrack.fromJson(_map(raw, 'muestra')),
      ],
      alreadyImported: _alreadyImported(json['already_imported']),
      // Sólo un `true` explícito habilita «Download»: ante la duda, no pedir
      // lo que el servidor rechazaría con 403.
      canDownload: json['can_download'] == true,
    );
  }

  final String spotifyId;
  final String name;
  final bool nameTruncated;
  final String? description;
  final bool descriptionTruncated;
  final String? ownerName;

  /// `content.totalCount` de Spotify.
  final int total;

  /// Sólo lo visto en la primera página: el texto dice «at least».
  final int skippedLocal;
  final int skippedEpisode;
  final bool isPersonalizedMix;
  final List<SpotifySampleTrack> sample;
  final List<AlreadyImportedPlaylist> alreadyImported;
  final bool canDownload;
}

enum SpotifyImportState {
  reading,
  resolving,
  finished,
  failed,

  /// Un estado que este cliente no conoce (el servidor añadió uno): se trata
  /// como en curso, sin terminar ni fallar, y sigue el sondeo.
  unknown;

  bool get isActive =>
      this == SpotifyImportState.reading ||
      this == SpotifyImportState.resolving ||
      this == SpotifyImportState.unknown;

  static SpotifyImportState parse(Object? wire) => switch (wire) {
    'reading' => SpotifyImportState.reading,
    'resolving' => SpotifyImportState.resolving,
    'finished' => SpotifyImportState.finished,
    'failed' => SpotifyImportState.failed,
    _ => SpotifyImportState.unknown,
  };
}

/// `failure_class` (§1.4). Una clase que este cliente no conoce cae a
/// [unavailable], que es un texto genérico y honesto.
enum SpotifyImportFailure {
  notFound,
  unavailable,
  providerChanged,
  incomplete,
  rateLimited,
  upstreamTimeout,
  tooLarge,
  interrupted;

  static SpotifyImportFailure? tryParse(Object? wire) => switch (wire) {
    null => null,
    'not_found' => SpotifyImportFailure.notFound,
    'unavailable' => SpotifyImportFailure.unavailable,
    'provider_changed' => SpotifyImportFailure.providerChanged,
    'incomplete' => SpotifyImportFailure.incomplete,
    'rate_limited' => SpotifyImportFailure.rateLimited,
    'upstream_timeout' => SpotifyImportFailure.upstreamTimeout,
    'too_large' => SpotifyImportFailure.tooLarge,
    'interrupted' => SpotifyImportFailure.interrupted,
    _ => SpotifyImportFailure.unavailable,
  };
}

/// `counts` (§1.4). En `reading` todo vale 0 y `total` es `null`.
class SpotifyImportCounts {
  const SpotifyImportCounts({
    this.total,
    this.skippedLocal = 0,
    this.skippedEpisode = 0,
    this.matched = 0,
    this.alreadyOnServer = 0,
    this.downloaded = 0,
    this.pending = 0,
    this.needsPick = 0,
    this.notFound = 0,
    this.downloadFailed = 0,
  });

  factory SpotifyImportCounts.fromJson(Map<String, dynamic> json) {
    final Object? total = json['total'];
    return SpotifyImportCounts(
      total: total is int ? total : null,
      skippedLocal: _count(json, 'skipped_local'),
      skippedEpisode: _count(json, 'skipped_episode'),
      matched: _count(json, 'matched'),
      alreadyOnServer: _count(json, 'already_on_server'),
      downloaded: _count(json, 'downloaded'),
      pending: _count(json, 'pending'),
      needsPick: _count(json, 'needs_pick'),
      notFound: _count(json, 'not_found'),
      downloadFailed: _count(json, 'download_failed'),
    );
  }

  final int? total;
  final int skippedLocal;
  final int skippedEpisode;
  final int matched;
  final int alreadyOnServer;
  final int downloaded;
  final int pending;
  final int needsPick;
  final int notFound;
  final int downloadFailed;
}

/// Un trabajo de importación (§1.4).
class SpotifyImport {
  const SpotifyImport({
    required this.id,
    required this.state,
    required this.spotifyId,
    required this.spotifyUrl,
    required this.downloadRequested,
    required this.isPersonalizedMix,
    required this.counts,
    required this.createdAt,
    this.failureClass,
    this.playlistId,
    this.name,
    this.bulkId,
    this.pausedUntil,
    this.finishedAt,
  });

  factory SpotifyImport.fromJson(Map<String, dynamic> json) {
    final Object? counts = json['counts'];
    return SpotifyImport(
      id: _string(json, 'id'),
      state: SpotifyImportState.parse(json['state']),
      failureClass: SpotifyImportFailure.tryParse(json['failure_class']),
      spotifyId: _string(json, 'spotify_id'),
      spotifyUrl: _string(json, 'spotify_url'),
      playlistId: _optionalString(json, 'playlist_id'),
      name: _optionalString(json, 'name'),
      downloadRequested: json['download_requested'] == true,
      bulkId: _optionalString(json, 'bulk_id'),
      isPersonalizedMix: json['is_personalized_mix'] == true,
      counts: counts is Map<String, dynamic>
          ? SpotifyImportCounts.fromJson(counts)
          : const SpotifyImportCounts(),
      pausedUntil: _optionalDate(json, 'paused_until'),
      createdAt: DateTime.parse(_string(json, 'created_at')).toUtc(),
      finishedAt: _optionalDate(json, 'finished_at'),
    );
  }

  final String id;
  final SpotifyImportState state;
  final SpotifyImportFailure? failureClass;
  final String spotifyId;
  final String spotifyUrl;
  final String? playlistId;
  final String? name;
  final bool downloadRequested;
  final String? bulkId;
  final bool isPersonalizedMix;
  final SpotifyImportCounts counts;

  /// Tope diario de materialización agotado: las filas en cola esperan.
  final DateTime? pausedUntil;
  final DateTime createdAt;
  final DateTime? finishedAt;
}

/// Una candidata de álbum cuando la coincidencia no es de confianza (§1.6).
class SpotifyAlbumCandidate {
  const SpotifyAlbumCandidate({
    required this.browseId,
    required this.title,
    required this.artists,
    this.year,
    this.trackCount,
    this.artwork,
  });

  factory SpotifyAlbumCandidate.fromJson(Map<String, dynamic> json) {
    final Object? year = json['year'];
    final Object? trackCount = json['track_count'];
    return SpotifyAlbumCandidate(
      browseId: _string(json, 'browse_id'),
      title: _string(json, 'title'),
      artists: _strings(json['artists']),
      year: year is int ? year : null,
      trackCount: trackCount is int ? trackCount : null,
      artwork: ServerArtwork.tryParse(json['artwork']),
    );
  }

  final String browseId;
  final String title;
  final List<String> artists;
  final int? year;
  final int? trackCount;
  final ServerArtwork? artwork;
}

/// Resultado de un enlace de álbum. Se distingue por `outcome`, nunca por la
/// presencia de claves.
sealed class SpotifyAlbumLinkOutcome {
  const SpotifyAlbumLinkOutcome();
}

/// Guardado ya; abrir `/albums/{albumRef}`.
class SpotifyAlbumSaved extends SpotifyAlbumLinkOutcome {
  const SpotifyAlbumSaved(this.albumRef);

  final String albumRef;
}

/// Elegir una candidata y llamar a la ruta `PUT` existente de D-257.
class SpotifyAlbumChoose extends SpotifyAlbumLinkOutcome {
  const SpotifyAlbumChoose(this.candidates);

  final List<SpotifyAlbumCandidate> candidates;
}

/// Resultado de un enlace de canción (§1.7).
sealed class SpotifyTrackLinkOutcome {
  const SpotifyTrackLinkOutcome();
}

/// La pista ya está en el servidor: abrirla.
class SpotifyTrackOpen extends SpotifyTrackLinkOutcome {
  const SpotifyTrackOpen(this.row);

  final TrackListItemResponse row;
}

/// Confianza dudosa: abrir la hoja de versiones por `resolutionId`.
class SpotifyTrackPick extends SpotifyTrackLinkOutcome {
  const SpotifyTrackPick(this.resolutionId);

  final String resolutionId;
}

/// Códigos de error de §1.8 más los de red.
enum SpotifyImportErrorCode {
  /// 422 `spotify_import.url_unsupported`.
  urlUnsupported,

  /// 422 `spotify_import.wrong_kind`: el tipo real va en
  /// [SpotifyImportFailureResult.wrongKind].
  wrongKind,

  /// 404 `spotify_import.not_found` (también trabajo ajeno o inexistente).
  notFound,

  /// 404 `spotify_import.album_not_found`.
  albumNotFound,

  /// 404 `spotify_import.track_not_found`.
  trackNotFound,

  /// 503 `spotify_import.unavailable`.
  unavailable,

  /// 503 `spotify_import.rate_limited`.
  rateLimited,

  /// 504 `spotify_import.upstream_timeout`.
  upstreamTimeout,

  /// 429 `spotify_import.too_many_requests` (vista previa) o cualquier otro
  /// 429 sin código propio.
  tooManyRequests,

  /// 429 `spotify_import.too_many_active`.
  tooManyActive,

  /// 429 `spotify_import.daily_limit`: tope diario de la canción agotado.
  dailyLimit,

  /// 403 `spotify_import.download_forbidden`.
  downloadForbidden,

  /// 409 `spotify_import.already_imported`.
  alreadyImported,

  /// 409 `playlist.limit_reached`.
  playlistLimitReached,

  /// 429 `external.rate_limited`: el cupo de YouTube Music, al guardar el
  /// álbum de un enlace (§1.6).
  providerRateLimited,

  /// 503 `provider_unavailable`: YouTube Music no contesta (§1.6).
  providerUnavailable,

  /// 422 `library.album_not_importable`.
  albumNotImportable,

  /// 429 `catalog.album_import_daily_cap`.
  albumImportCapReached,

  /// Sin respuesta del servidor.
  network,

  /// Respuesta que el cliente no distingue (403 sin permiso, 5xx…).
  unexpected,
  invalidResponse,
}

sealed class SpotifyImportResult<T> {
  const SpotifyImportResult();
}

class SpotifyImportSuccess<T> extends SpotifyImportResult<T> {
  const SpotifyImportSuccess(this.value);

  final T value;
}

class SpotifyImportFailureResult<T> extends SpotifyImportResult<T> {
  const SpotifyImportFailureResult(
    this.code, {
    this.alreadyImported = const <AlreadyImportedPlaylist>[],
    this.wrongKind,
  });

  final SpotifyImportErrorCode code;

  /// Con [SpotifyImportErrorCode.alreadyImported]: las copias existentes.
  final List<AlreadyImportedPlaylist> alreadyImported;

  /// Con [SpotifyImportErrorCode.wrongKind]: `album` o `track`.
  final String? wrongKind;
}

abstract class SpotifyImportsRepository {
  Future<SpotifyImportResult<SpotifyImportPreview>> preview({
    required String baseUrl,
    required String url,
  });

  Future<SpotifyImportResult<SpotifyImport>> create({
    required String baseUrl,
    required String url,
    required bool download,
    bool allowDuplicate = false,
  });

  Future<SpotifyImportResult<SpotifyImport>> get({
    required String baseUrl,
    required String importId,
  });

  /// `?active=true`: importaciones en `reading` o `resolving`.
  Future<SpotifyImportResult<List<SpotifyImport>>> listActive({
    required String baseUrl,
  });

  Future<SpotifyImportResult<SpotifyAlbumLinkOutcome>> linkAlbum({
    required String baseUrl,
    required String url,
  });

  Future<SpotifyImportResult<SpotifyTrackLinkOutcome>> linkTrack({
    required String baseUrl,
    required String url,
  });
}

/// Plazos de lectura propios: el de 8 s de `kHandshakeTimeout` corta antes que
/// el servidor y el usuario vería un error de red aunque la operación acabe
/// bien. Cada uno cubre el caso normal del servidor, no su peor caso: con
/// Spotify limitando, sus reintentos (hasta 3 con `Retry-After` de 30 s) pueden
/// pasar de aquí; reintentar es seguro porque el servidor reutiliza lo hecho.
///
/// Canción: `resolve_queued` (60 s) + espera acotada de ~5 s tras perder una
/// carrera.
const Duration kSpotifyTrackLinkReceiveTimeout = Duration(seconds: 75);

/// Álbum: lectura de Spotify + búsqueda en YouTube Music + importación de la
/// copia al guardar.
const Duration kSpotifyAlbumLinkReceiveTimeout = Duration(seconds: 90);

/// Vista previa: la lectura del embed de Spotify tiene 10 s por petición en el
/// servidor (`REQUEST_TIMEOUT`), por encima de los 8 s del cliente.
const Duration kSpotifyPreviewReceiveTimeout = Duration(seconds: 30);

class DioSpotifyImportsRepository implements SpotifyImportsRepository {
  const DioSpotifyImportsRepository(this._dio);

  final Dio _dio;

  @override
  Future<SpotifyImportResult<SpotifyImportPreview>> preview({
    required String baseUrl,
    required String url,
  }) {
    return _send<SpotifyImportPreview>(
      () => _dio.post<dynamic>(
        '${_root(baseUrl)}/preview',
        data: <String, Object?>{'url': url},
        options: Options(receiveTimeout: kSpotifyPreviewReceiveTimeout),
      ),
      SpotifyImportPreview.fromJson,
    );
  }

  @override
  Future<SpotifyImportResult<SpotifyImport>> create({
    required String baseUrl,
    required String url,
    required bool download,
    bool allowDuplicate = false,
  }) {
    return _send<SpotifyImport>(
      () => _dio.post<dynamic>(
        _root(baseUrl),
        data: <String, Object?>{
          'url': url,
          'download': download,
          'allow_duplicate': allowDuplicate,
        },
      ),
      SpotifyImport.fromJson,
    );
  }

  @override
  Future<SpotifyImportResult<SpotifyImport>> get({
    required String baseUrl,
    required String importId,
  }) {
    return _send<SpotifyImport>(
      () => _dio.get<dynamic>(
        '${_root(baseUrl)}/${Uri.encodeComponent(importId)}',
      ),
      SpotifyImport.fromJson,
    );
  }

  @override
  Future<SpotifyImportResult<List<SpotifyImport>>> listActive({
    required String baseUrl,
  }) {
    return _send<List<SpotifyImport>>(
      () => _dio.get<dynamic>(
        _root(baseUrl),
        queryParameters: <String, Object>{'active': true},
      ),
      (Map<String, dynamic> body) {
        final Object? raw = body['items'];
        if (raw is! List<dynamic>) {
          throw const FormatException('SpotifyImport: falta items');
        }
        return <SpotifyImport>[
          for (final Object? entry in raw)
            SpotifyImport.fromJson(_map(entry, 'importación')),
        ];
      },
    );
  }

  @override
  Future<SpotifyImportResult<SpotifyAlbumLinkOutcome>> linkAlbum({
    required String baseUrl,
    required String url,
  }) {
    return _send<SpotifyAlbumLinkOutcome>(
      () => _dio.post<dynamic>(
        '${_root(baseUrl)}/album',
        data: <String, Object?>{'url': url},
        options: Options(receiveTimeout: kSpotifyAlbumLinkReceiveTimeout),
      ),
      (Map<String, dynamic> body) {
        switch (body['outcome']) {
          case 'saved':
            return SpotifyAlbumSaved(_string(body, 'album_ref'));
          case 'choose':
            return SpotifyAlbumChoose(<SpotifyAlbumCandidate>[
              for (final Object? raw in _list(body['candidates']))
                SpotifyAlbumCandidate.fromJson(_map(raw, 'candidata')),
            ]);
        }
        throw const FormatException('SpotifyImport: outcome de álbum');
      },
    );
  }

  @override
  Future<SpotifyImportResult<SpotifyTrackLinkOutcome>> linkTrack({
    required String baseUrl,
    required String url,
  }) {
    return _send<SpotifyTrackLinkOutcome>(
      () => _dio.post<dynamic>(
        '${_root(baseUrl)}/track',
        data: <String, Object?>{'url': url},
        options: Options(receiveTimeout: kSpotifyTrackLinkReceiveTimeout),
      ),
      (Map<String, dynamic> body) {
        switch (body['outcome']) {
          case 'open':
            return SpotifyTrackOpen(
              TrackListItemResponse.fromJson(_map(body['row'], 'row')),
            );
          case 'pick':
            return SpotifyTrackPick(_string(body, 'resolution_id'));
        }
        throw const FormatException('SpotifyImport: outcome de canción');
      },
    );
  }

  String _root(String baseUrl) {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return '$trimmed/api/v1/me/spotify-imports';
  }

  Future<SpotifyImportResult<T>> _send<T>(
    Future<Response<dynamic>> Function() request,
    T Function(Map<String, dynamic> body) parse,
  ) async {
    try {
      final Response<dynamic> response = await request();
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return SpotifyImportFailureResult<T>(
          SpotifyImportErrorCode.invalidResponse,
        );
      }
      return SpotifyImportSuccess<T>(parse(body));
    } on DioException catch (exception) {
      return _failure<T>(exception);
    } on FormatException {
      return SpotifyImportFailureResult<T>(
        SpotifyImportErrorCode.invalidResponse,
      );
    }
  }

  SpotifyImportFailureResult<T> _failure<T>(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return SpotifyImportFailureResult<T>(SpotifyImportErrorCode.network);
    }
    final Object? body = response.data;
    final SpotifyImportErrorCode code = _translate(
      _extra(body, 'code'),
      response.statusCode,
    );
    return SpotifyImportFailureResult<T>(
      code,
      alreadyImported: code == SpotifyImportErrorCode.alreadyImported
          ? _tryAlreadyImported(body)
          : const <AlreadyImportedPlaylist>[],
      wrongKind: code == SpotifyImportErrorCode.wrongKind
          ? _extra(body, 'kind')
          : null,
    );
  }

  SpotifyImportErrorCode _translate(String? code, int? status) {
    switch (code) {
      case 'spotify_import.url_unsupported':
        return SpotifyImportErrorCode.urlUnsupported;
      case 'spotify_import.wrong_kind':
        return SpotifyImportErrorCode.wrongKind;
      case 'spotify_import.not_found':
        return SpotifyImportErrorCode.notFound;
      case 'spotify_import.album_not_found':
        return SpotifyImportErrorCode.albumNotFound;
      case 'spotify_import.track_not_found':
        return SpotifyImportErrorCode.trackNotFound;
      case 'spotify_import.unavailable':
        return SpotifyImportErrorCode.unavailable;
      case 'spotify_import.rate_limited':
        return SpotifyImportErrorCode.rateLimited;
      case 'spotify_import.upstream_timeout':
        return SpotifyImportErrorCode.upstreamTimeout;
      case 'spotify_import.too_many_requests':
        return SpotifyImportErrorCode.tooManyRequests;
      case 'spotify_import.daily_limit':
        return SpotifyImportErrorCode.dailyLimit;
      case 'spotify_import.too_many_active':
        return SpotifyImportErrorCode.tooManyActive;
      case 'spotify_import.download_forbidden':
        return SpotifyImportErrorCode.downloadForbidden;
      case 'spotify_import.already_imported':
        return SpotifyImportErrorCode.alreadyImported;
      case 'playlist.limit_reached':
        return SpotifyImportErrorCode.playlistLimitReached;
      // Códigos del guardado de álbumes externos que `linkAlbum` repite (§1.6).
      case 'external.rate_limited':
        return SpotifyImportErrorCode.providerRateLimited;
      case 'provider_unavailable':
        return SpotifyImportErrorCode.providerUnavailable;
      case 'library.album_not_importable':
        return SpotifyImportErrorCode.albumNotImportable;
      case 'catalog.album_import_daily_cap':
        return SpotifyImportErrorCode.albumImportCapReached;
      case 'not_found':
        return SpotifyImportErrorCode.albumNotFound;
    }
    switch (status) {
      case 422:
        return SpotifyImportErrorCode.urlUnsupported;
      case 429:
        return SpotifyImportErrorCode.tooManyRequests;
      case 503:
        return SpotifyImportErrorCode.unavailable;
      case 504:
        return SpotifyImportErrorCode.upstreamTimeout;
    }
    return SpotifyImportErrorCode.unexpected;
  }

  /// Un campo del cuerpo de error, en la raíz o dentro de `error`.
  String? _extra(Object? body, String key) {
    if (body is! Map<String, dynamic>) {
      return null;
    }
    final Object? nested = body['error'];
    final Object? value =
        body[key] ?? (nested is Map<String, dynamic> ? nested[key] : null);
    return value is String ? value : null;
  }

  List<AlreadyImportedPlaylist> _tryAlreadyImported(Object? body) {
    if (body is! Map<String, dynamic>) {
      return const <AlreadyImportedPlaylist>[];
    }
    final Object? nested = body['error'];
    try {
      return _alreadyImported(
        body['already_imported'] ??
            (nested is Map<String, dynamic>
                ? nested['already_imported']
                : null),
      );
    } on FormatException {
      return const <AlreadyImportedPlaylist>[];
    }
  }
}

List<AlreadyImportedPlaylist> _alreadyImported(Object? raw) {
  return <AlreadyImportedPlaylist>[
    for (final Object? entry in _list(raw))
      AlreadyImportedPlaylist.fromJson(_map(entry, 'ya importada')),
  ];
}

List<dynamic> _list(Object? value) =>
    value is List<dynamic> ? value : const <dynamic>[];

List<String> _strings(Object? raw) => <String>[
  for (final Object? value in _list(raw))
    if (value is String) value,
];

Map<String, dynamic> _map(Object? value, String what) {
  if (value is! Map<String, dynamic>) {
    throw FormatException('SpotifyImport: $what no es objeto');
  }
  return value;
}

String _string(Map<String, dynamic> json, String key) {
  final Object? value = json[key];
  if (value is! String) {
    throw FormatException('SpotifyImport: falta $key');
  }
  return value;
}

String? _optionalString(Map<String, dynamic> json, String key) {
  final Object? value = json[key];
  return value is String ? value : null;
}

DateTime? _optionalDate(Map<String, dynamic> json, String key) {
  final Object? value = json[key];
  return value is String ? DateTime.parse(value).toUtc() : null;
}

int _count(Map<String, dynamic> json, String key) {
  final Object? value = json[key];
  return value is int ? value : 0;
}

final Provider<SpotifyImportsRepository> spotifyImportsRepositoryProvider =
    Provider<SpotifyImportsRepository>((Ref ref) {
      return DioSpotifyImportsRepository(ref.watch(sessionDioProvider));
    });
