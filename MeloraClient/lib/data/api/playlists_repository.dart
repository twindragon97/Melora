/// Repositorio de `/api/v1/me/playlists…` (M9 C2, `m9-playlists.md` §2.2).
///
/// Los modelos de respuesta viven aquí, junto al repositorio, como en
/// `history_repository.dart`; el modelo local antiguo (`domain/playlist.dart`)
/// sigue en pie hasta que C3 retire sus mutadores. La revisión de cada
/// respuesta de escritura (`ETag` o `revision` del cuerpo) se expone en
/// [PlaylistsSuccess.revision]: el llamador debe adoptarla (§2.2.3).
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../domain/server_artwork.dart';
import 'active_bulk.dart' show ActiveBulk, activeBulkFromListBody;
import 'auth_repository.dart' show sessionDioProvider;
import 'catalog_responses.dart'
    show DownloadSummaryResponse, TrackListItemResponse;

class PlaylistSummary {
  const PlaylistSummary({
    required this.id,
    required this.name,
    required this.description,
    required this.trackCount,
    required this.createdAt,
    required this.updatedAt,
    required this.revision,
    this.artworkTiles = const <ServerArtwork>[],
  });

  factory PlaylistSummary.fromJson(Map<String, dynamic> json) {
    return PlaylistSummary(
      id: _string(json, 'id'),
      name: _string(json, 'name'),
      description: _optionalString(json, 'description'),
      trackCount: _int(json, 'track_count'),
      createdAt: DateTime.parse(_string(json, 'created_at')).toUtc(),
      updatedAt: DateTime.parse(_string(json, 'updated_at')).toUtc(),
      revision: _int(json, 'revision'),
      artworkTiles: parsePlaylistArtworkTiles(json['artwork_tiles']),
    );
  }

  final String id;
  final String name;
  final String? description;
  final int trackCount;
  final DateTime createdAt;
  final DateTime updatedAt;
  final int revision;

  /// Carátulas de las teselas del mosaico: 0, 1 o 4 (m28 §1). Quien recibe el
  /// resumen las funde en el `ArtworkStore` (`artworksOfPlaylistSummaries`).
  final List<ServerArtwork> artworkTiles;

  PlaylistSummary copyWith({
    int? trackCount,
    int? revision,
    String? name,
    ({String? value})? description,
  }) {
    return PlaylistSummary(
      id: id,
      name: name ?? this.name,
      description: description == null ? this.description : description.value,
      trackCount: trackCount ?? this.trackCount,
      createdAt: createdAt,
      updatedAt: updatedAt,
      revision: revision ?? this.revision,
      artworkTiles: artworkTiles,
    );
  }
}

/// Un ítem del detalle: la envoltura `{item_id, added_at, row}`.
class PlaylistEntry {
  const PlaylistEntry({
    required this.itemId,
    required this.addedAt,
    required this.row,
  });

  final String itemId;
  final DateTime addedAt;
  final TrackListItemResponse row;
}

class PlaylistDetail {
  const PlaylistDetail({
    required this.summary,
    required this.totalDurationMs,
    required this.items,
    this.activeBulk,
    this.downloadSummary,
    this.supportsBulkDownload = false,
  });

  final PlaylistSummary summary;
  final int totalDurationMs;
  final List<PlaylistEntry> items;

  /// `active_bulk` y `download_summary` de M14 §4; `null` si el servidor no
  /// los emite.
  final ActiveBulk? activeBulk;
  final DownloadSummaryResponse? downloadSummary;

  /// `track_list.supports_bulk_download`; `false` si el servidor no lo emite.
  final bool supportsBulkDownload;

  /// Las ediciones optimistas cambian resumen o filas, nunca el lote ni el
  /// descriptor: se conservan.
  PlaylistDetail copyWith({
    PlaylistSummary? summary,
    List<PlaylistEntry>? items,
  }) {
    return PlaylistDetail(
      summary: summary ?? this.summary,
      totalDurationMs: totalDurationMs,
      items: items ?? this.items,
      activeBulk: activeBulk,
      downloadSummary: downloadSummary,
      supportsBulkDownload: supportsBulkDownload,
    );
  }
}

/// Respuesta de añadir un ítem.
class PlaylistItemAdded {
  const PlaylistItemAdded({required this.itemId, required this.position});

  final String itemId;
  final int position;
}

/// Códigos de error del contrato §2.2; los 409 y 422 se distinguen por el
/// `code` del cuerpo, no por el estado.
enum PlaylistsErrorCode {
  /// 404 `playlist.not_found` (inexistente, ajena o borrada: uniforme).
  notFound,

  /// 404 `playlist.item_not_found` (al mover un ítem ajeno a la playlist).
  itemNotFound,

  /// 409 `playlist.track_already_present`: preguntar «Add anyway».
  trackAlreadyPresent,

  /// 409 `conflict.playlist_revision`: recargar, no reintentar.
  revisionConflict,

  /// 428 `precondition.if_match_required`.
  ifMatchRequired,

  /// 422 `playlist.unknown_track`.
  unknownTrack,

  /// Cualquier otro 422 (nombre, descripción, `to_index` fuera de rango).
  validation,

  /// 409 `playlist.limit_reached`: tope de playlists o de pistas por playlist.
  limitReached,

  /// 429 o 503.
  unavailable,

  /// Sin respuesta del servidor: sin conexión, timeout o corte.
  network,

  /// El servidor respondió con algo que el cliente no distingue (403 sin
  /// permiso, 413, 5xx…): reintentar no ayuda, y culpar a la red engaña.
  unexpected,
  invalidResponse,

  /// La sesión cambió mientras la petición estaba en cola o en vuelo: no es un
  /// fallo del usuario actual y no debe anunciarse.
  sessionChanged,
}

sealed class PlaylistsResult<T> {
  const PlaylistsResult();
}

class PlaylistsSuccess<T> extends PlaylistsResult<T> {
  const PlaylistsSuccess(this.value, {this.revision});

  final T value;

  /// Revisión que anuncia la respuesta, si la hay.
  final int? revision;
}

class PlaylistsFailure<T> extends PlaylistsResult<T> {
  const PlaylistsFailure(this.code);

  final PlaylistsErrorCode code;
}

abstract class PlaylistsRepository {
  Future<PlaylistsResult<List<PlaylistSummary>>> list({
    required String baseUrl,
  });

  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  });

  Future<PlaylistsResult<PlaylistSummary>> create({
    required String baseUrl,
    required String name,
    String? description,
    String? initialTrackId,
  });

  /// [description] `null` no la envía; `(value: null)` la borra.
  Future<PlaylistsResult<PlaylistSummary>> update({
    required String baseUrl,
    required String playlistId,
    required int ifMatchRevision,
    String? name,
    ({String? value})? description,
  });

  Future<PlaylistsResult<void>> delete({
    required String baseUrl,
    required String playlistId,
  });

  Future<PlaylistsResult<PlaylistItemAdded>> addItem({
    required String baseUrl,
    required String playlistId,
    required String trackId,
    bool allowDuplicate = false,
    int? ifMatchRevision,
  });

  Future<PlaylistsResult<void>> removeItem({
    required String baseUrl,
    required String playlistId,
    required String itemId,
    int? ifMatchRevision,
  });

  Future<PlaylistsResult<void>> moveItem({
    required String baseUrl,
    required String playlistId,
    required String itemId,
    required int toIndex,
    required int ifMatchRevision,
  });
}

class DioPlaylistsRepository implements PlaylistsRepository {
  const DioPlaylistsRepository(this._dio);

  final Dio _dio;

  @override
  Future<PlaylistsResult<List<PlaylistSummary>>> list({
    required String baseUrl,
  }) {
    return _send<List<PlaylistSummary>>(
      () => _dio.get<dynamic>(_root(baseUrl)),
      (Map<String, dynamic> body) {
        final Object? raw = body['items'];
        if (raw is! List<dynamic>) {
          throw const FormatException('Playlists: falta items');
        }
        return <PlaylistSummary>[
          for (final Object? entry in raw)
            PlaylistSummary.fromJson(_map(entry, 'resumen')),
        ];
      },
    );
  }

  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) {
    return _send<PlaylistDetail>(
      () => _dio.get<dynamic>(_playlistPath(baseUrl, playlistId)),
      (Map<String, dynamic> body) {
        final Object? rawItems = body['items'];
        if (rawItems is! List<dynamic>) {
          throw const FormatException('Playlists: falta items');
        }
        final Map<String, dynamic> playlist = _map(
          body['playlist'],
          'playlist',
        );
        return PlaylistDetail(
          summary: PlaylistSummary.fromJson(playlist),
          totalDurationMs: _int(playlist, 'total_duration_ms'),
          items: <PlaylistEntry>[
            for (final Object? raw in rawItems) _entry(_map(raw, 'ítem')),
          ],
          activeBulk: activeBulkFromListBody(body),
          downloadSummary: DownloadSummaryResponse.tryParse(
            body['download_summary'],
          ),
          supportsBulkDownload: _supportsBulkDownload(body),
        );
      },
    );
  }

  @override
  Future<PlaylistsResult<PlaylistSummary>> create({
    required String baseUrl,
    required String name,
    String? description,
    String? initialTrackId,
  }) {
    return _send<PlaylistSummary>(
      () => _dio.post<dynamic>(
        _root(baseUrl),
        data: <String, Object?>{
          'name': name,
          'description': description,
          'initial_track_id': initialTrackId,
        },
      ),
      PlaylistSummary.fromJson,
    );
  }

  @override
  Future<PlaylistsResult<PlaylistSummary>> update({
    required String baseUrl,
    required String playlistId,
    required int ifMatchRevision,
    String? name,
    ({String? value})? description,
  }) {
    return _send<PlaylistSummary>(
      () => _dio.patch<dynamic>(
        _playlistPath(baseUrl, playlistId),
        data: <String, Object?>{
          'name': ?name,
          if (description != null) 'description': description.value,
        },
        options: _ifMatch(ifMatchRevision),
      ),
      PlaylistSummary.fromJson,
    );
  }

  @override
  Future<PlaylistsResult<void>> delete({
    required String baseUrl,
    required String playlistId,
  }) {
    return _sendWithoutBody(
      () => _dio.delete<dynamic>(_playlistPath(baseUrl, playlistId)),
    );
  }

  @override
  Future<PlaylistsResult<PlaylistItemAdded>> addItem({
    required String baseUrl,
    required String playlistId,
    required String trackId,
    bool allowDuplicate = false,
    int? ifMatchRevision,
  }) {
    return _send<PlaylistItemAdded>(
      () => _dio.post<dynamic>(
        '${_playlistPath(baseUrl, playlistId)}/items',
        data: <String, Object?>{
          'track_id': trackId,
          'allow_duplicate': allowDuplicate,
        },
        options: ifMatchRevision == null ? null : _ifMatch(ifMatchRevision),
      ),
      (Map<String, dynamic> body) => PlaylistItemAdded(
        itemId: _string(body, 'item_id'),
        position: _int(body, 'position'),
      ),
    );
  }

  @override
  Future<PlaylistsResult<void>> removeItem({
    required String baseUrl,
    required String playlistId,
    required String itemId,
    int? ifMatchRevision,
  }) {
    return _sendWithoutBody(
      () => _dio.delete<dynamic>(
        _itemPath(baseUrl, playlistId, itemId),
        options: ifMatchRevision == null ? null : _ifMatch(ifMatchRevision),
      ),
    );
  }

  @override
  Future<PlaylistsResult<void>> moveItem({
    required String baseUrl,
    required String playlistId,
    required String itemId,
    required int toIndex,
    required int ifMatchRevision,
  }) {
    return _sendWithoutBody(
      () => _dio.post<dynamic>(
        '${_itemPath(baseUrl, playlistId, itemId)}/move',
        data: <String, Object?>{'to_index': toIndex},
        options: _ifMatch(ifMatchRevision),
      ),
    );
  }

  /// Los ids vienen de datos ajenos al cliente; sin codificar, un `../`, `?` o
  /// `#` reescribiría la ruta. Se codifica cada segmento.
  String _playlistPath(String baseUrl, String playlistId) {
    return '${_root(baseUrl)}/${Uri.encodeComponent(playlistId)}';
  }

  String _itemPath(String baseUrl, String playlistId, String itemId) {
    return '${_playlistPath(baseUrl, playlistId)}/items/'
        '${Uri.encodeComponent(itemId)}';
  }

  String _root(String baseUrl) {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return '$trimmed/api/v1/me/playlists';
  }

  /// El `ETag` es la revisión entre comillas (§2.2.3); `*` no se acepta.
  Options _ifMatch(int revision) {
    return Options(headers: <String, Object>{'If-Match': '"$revision"'});
  }

  Future<PlaylistsResult<T>> _send<T>(
    Future<Response<dynamic>> Function() request,
    T Function(Map<String, dynamic> body) parse,
  ) async {
    try {
      final Response<dynamic> response = await request();
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return PlaylistsFailure<T>(PlaylistsErrorCode.invalidResponse);
      }
      return PlaylistsSuccess<T>(
        parse(body),
        revision: _revision(response, body),
      );
    } on DioException catch (exception) {
      return PlaylistsFailure<T>(_translate(exception));
    } on FormatException {
      return PlaylistsFailure<T>(PlaylistsErrorCode.invalidResponse);
    }
  }

  /// Para 204 y para `move`, cuyo cuerpo (`{"revision"}`) sólo importa por la
  /// revisión.
  Future<PlaylistsResult<void>> _sendWithoutBody(
    Future<Response<dynamic>> Function() request,
  ) async {
    try {
      final Response<dynamic> response = await request();
      final Object? body = response.data;
      return PlaylistsSuccess<void>(
        null,
        revision: _revision(
          response,
          body is Map<String, dynamic> ? body : null,
        ),
      );
    } on DioException catch (exception) {
      return PlaylistsFailure<void>(_translate(exception));
    }
  }

  int? _revision(Response<dynamic> response, Map<String, dynamic>? body) {
    final String? etag = response.headers.value('etag');
    final int? fromHeader = etag == null
        ? null
        : int.tryParse(etag.replaceAll('"', ''));
    if (fromHeader != null) {
      return fromHeader;
    }
    final Object? fromBody = body?['revision'];
    return fromBody is int ? fromBody : null;
  }

  PlaylistsErrorCode _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return PlaylistsErrorCode.network;
    }
    switch (_problemCode(response.data)) {
      case 'playlist.not_found':
        return PlaylistsErrorCode.notFound;
      case 'playlist.item_not_found':
        return PlaylistsErrorCode.itemNotFound;
      case 'playlist.track_already_present':
        return PlaylistsErrorCode.trackAlreadyPresent;
      case 'conflict.playlist_revision':
        return PlaylistsErrorCode.revisionConflict;
      case 'precondition.if_match_required':
        return PlaylistsErrorCode.ifMatchRequired;
      case 'playlist.unknown_track':
        return PlaylistsErrorCode.unknownTrack;
      case 'playlist.limit_reached':
        return PlaylistsErrorCode.limitReached;
    }
    switch (response.statusCode) {
      case 404:
        return PlaylistsErrorCode.notFound;
      case 422:
        return PlaylistsErrorCode.validation;
      case 428:
        return PlaylistsErrorCode.ifMatchRequired;
      case 429:
      case 503:
        return PlaylistsErrorCode.unavailable;
    }
    return PlaylistsErrorCode.unexpected;
  }

  /// El contrato escribe `{"error": {"code": …}}`; el resto de la API usa
  /// `problem+json` con `code` en la raíz. Se aceptan las dos.
  String? _problemCode(Object? body) {
    if (body is! Map<String, dynamic>) {
      return null;
    }
    final Object? nested = body['error'];
    final Object? code = nested is Map<String, dynamic>
        ? nested['code']
        : body['code'];
    return code is String ? code : null;
  }

  PlaylistEntry _entry(Map<String, dynamic> raw) {
    return PlaylistEntry(
      itemId: _string(raw, 'item_id'),
      addedAt: DateTime.parse(_string(raw, 'added_at')).toUtc(),
      row: TrackListItemResponse.fromJson(_map(raw['row'], 'row')),
    );
  }
}

Map<String, dynamic> _map(Object? value, String what) {
  if (value is! Map<String, dynamic>) {
    throw FormatException('Playlists: $what no es objeto');
  }
  return value;
}

String _string(Map<String, dynamic> json, String key) {
  final Object? value = json[key];
  if (value is! String) {
    throw FormatException('Playlists: falta $key');
  }
  return value;
}

String? _optionalString(Map<String, dynamic> json, String key) {
  final Object? value = json[key];
  return value is String ? value : null;
}

int _int(Map<String, dynamic> json, String key) {
  final Object? value = json[key];
  if (value is! int) {
    throw FormatException('Playlists: falta $key');
  }
  return value;
}

final Provider<PlaylistsRepository> playlistsRepositoryProvider =
    Provider<PlaylistsRepository>((Ref ref) {
      return DioPlaylistsRepository(ref.watch(sessionDioProvider));
    });

bool _supportsBulkDownload(Map<String, dynamic> body) {
  final Object? descriptor = body['track_list'];
  return descriptor is Map<String, dynamic> &&
      descriptor['supports_bulk_download'] == true;
}

/// Lee `artwork_tiles` de una playlist (también dentro de «Recently played»).
/// Ausente, no lista o con elementos que no son carátulas ⇒ solo las válidas.
/// 4 ⇒ 2×2; 1-3 o más de 4 ⇒ solo la primera; así un layout futuro de 2 o 3
/// celdas no rompe a este cliente (m28 §1).
List<ServerArtwork> parsePlaylistArtworkTiles(Object? raw) {
  if (raw is! List<dynamic>) {
    return const <ServerArtwork>[];
  }
  final List<ServerArtwork> valid = <ServerArtwork>[
    for (final Object? element in raw) ?ServerArtwork.tryParse(element),
  ];
  if (valid.length == 4 || valid.isEmpty) {
    return valid;
  }
  return valid.sublist(0, 1);
}
