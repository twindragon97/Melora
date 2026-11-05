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
    this.unresolvedCount = 0,
    this.origin,
    this.savedFromMix,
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
      unresolvedCount: _optionalCount(json, 'unresolved_count'),
      origin: PlaylistOrigin.tryParse(json['origin']),
      savedFromMix: SavedFromMix.tryParse(json['saved_from_mix']),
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

  /// Filas sin pista (importación de Spotify, m20 §1.5 [DM-2]); `trackCount`
  /// no las cuenta. 0 si el servidor no emite la clave.
  final int unresolvedCount;

  /// De dónde se copió la playlist; `null` si es propia o el servidor no lo
  /// emite.
  final PlaylistOrigin? origin;

  /// Mix del que se guardó la playlist (M23c §5.3); `null` si no es una copia
  /// de mix. Clave aparte de [origin], que es de importaciones de Spotify.
  final SavedFromMix? savedFromMix;

  PlaylistSummary copyWith({
    int? trackCount,
    int? unresolvedCount,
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
      unresolvedCount: unresolvedCount ?? this.unresolvedCount,
      origin: origin,
      savedFromMix: savedFromMix,
    );
  }
}

/// `saved_from_mix` de una playlist: `kind` (texto, un tipo nuevo no rompe) y
/// la instantánea del título del mix.
class SavedFromMix {
  const SavedFromMix({required this.kind, required this.title});

  /// `null` si no es objeto o le falta algún campo: es decoración.
  static SavedFromMix? tryParse(Object? raw) {
    if (raw is! Map<String, dynamic>) {
      return null;
    }
    final Object? kind = raw['kind'];
    final Object? title = raw['title'];
    if (kind is! String || title is! String) {
      return null;
    }
    return SavedFromMix(kind: kind, title: title);
  }

  final String kind;
  final String title;
}

/// `origin` de una playlist importada (m20 §1.5). Sólo se conoce `provider`
/// como texto: un proveedor nuevo no rompe el parseo.
class PlaylistOrigin {
  const PlaylistOrigin({
    required this.provider,
    required this.url,
    required this.importedAt,
  });

  /// `null` si no es objeto o le falta algún campo (tolerante: el origen es
  /// decoración, no debe tirar el resumen).
  static PlaylistOrigin? tryParse(Object? raw) {
    if (raw is! Map<String, dynamic>) {
      return null;
    }
    final Object? provider = raw['provider'];
    final Object? url = raw['url'];
    final Object? importedAt = raw['imported_at'];
    final DateTime? parsedAt = importedAt is String
        ? DateTime.tryParse(importedAt)?.toUtc()
        : null;
    if (provider is! String || url is! String || parsedAt == null) {
      return null;
    }
    return PlaylistOrigin(provider: provider, url: url, importedAt: parsedAt);
  }

  final String provider;
  final String url;
  final DateTime importedAt;
}

/// Estado de una fila sin pista (m20 §1.5).
enum UnresolvedStatus {
  pending,
  needsPick,

  /// También lo que el cliente no reconoce: es el estado terminal inocuo.
  notFound;

  static UnresolvedStatus fromWire(Object? wire) => switch (wire) {
    'pending' => UnresolvedStatus.pending,
    'needs_pick' => UnresolvedStatus.needsPick,
    _ => UnresolvedStatus.notFound,
  };
}

/// Una fila de `unresolved_items`: posición de Spotify sin pista en el
/// servidor. Sin carátula (m20 §1.5).
class UnresolvedPlaylistItem {
  const UnresolvedPlaylistItem({
    required this.itemId,
    required this.addedAt,
    required this.position,
    required this.resolutionId,
    required this.status,
    required this.title,
    required this.artists,
    this.album,
    this.durationMs,
  });

  factory UnresolvedPlaylistItem.fromJson(Map<String, dynamic> json) {
    final Object? rawArtists = json['artists'];
    final Object? durationMs = json['duration_ms'];
    return UnresolvedPlaylistItem(
      itemId: _string(json, 'item_id'),
      addedAt: DateTime.parse(_string(json, 'added_at')).toUtc(),
      position: _int(json, 'position'),
      resolutionId: _string(json, 'resolution_id'),
      status: UnresolvedStatus.fromWire(json['status']),
      title: _string(json, 'title'),
      artists: rawArtists is List<dynamic>
          ? <String>[
              for (final Object? artist in rawArtists)
                if (artist is String) artist,
            ]
          : const <String>[],
      album: _optionalString(json, 'album'),
      durationMs: durationMs is int ? durationMs : null,
    );
  }

  UnresolvedPlaylistItem withPosition(int newPosition) {
    return UnresolvedPlaylistItem(
      itemId: itemId,
      addedAt: addedAt,
      position: newPosition,
      resolutionId: resolutionId,
      status: status,
      title: title,
      artists: artists,
      album: album,
      durationMs: durationMs,
    );
  }

  final String itemId;
  final DateTime addedAt;

  /// 1-based, mismo espacio que `TrackListItemResponse.position`.
  final int position;
  final String resolutionId;
  final UnresolvedStatus status;
  final String title;
  final List<String> artists;
  final String? album;
  final int? durationMs;
}

/// `active_import` del detalle: la importación que aún llena la playlist.
class ActivePlaylistImport {
  const ActivePlaylistImport({
    required this.id,
    required this.state,
    required this.pending,
    this.total,
  });

  static ActivePlaylistImport? tryParse(Object? raw) {
    if (raw is! Map<String, dynamic>) {
      return null;
    }
    final Object? id = raw['id'];
    final Object? state = raw['state'];
    if (id is! String || state is! String) {
      return null;
    }
    final Object? pending = raw['pending'];
    final Object? total = raw['total'];
    return ActivePlaylistImport(
      id: id,
      state: state,
      pending: pending is int ? pending : 0,
      total: total is int ? total : null,
    );
  }

  final String id;

  /// `reading` o `resolving`, tal cual el cable.
  final String state;
  final int pending;
  final int? total;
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
    this.unresolvedItems = const <UnresolvedPlaylistItem>[],
    this.activeImport,
  });

  final PlaylistSummary summary;
  final int totalDurationMs;
  final List<PlaylistEntry> items;

  /// Filas sin pista, clave aparte de [items] (m20 [DM-1]); vacía si el
  /// servidor no la emite.
  final List<UnresolvedPlaylistItem> unresolvedItems;

  /// Importación en curso que sigue llenando la playlist, si la hay.
  final ActivePlaylistImport? activeImport;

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
    List<UnresolvedPlaylistItem>? unresolvedItems,
  }) {
    return PlaylistDetail(
      summary: summary ?? this.summary,
      totalDurationMs: totalDurationMs,
      items: items ?? this.items,
      activeBulk: activeBulk,
      downloadSummary: downloadSummary,
      supportsBulkDownload: supportsBulkDownload,
      unresolvedItems: unresolvedItems ?? this.unresolvedItems,
      activeImport: activeImport,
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

  /// 409 `conflict.mix_generation_gone`: la generación que el usuario veía ya
  /// no existe; hay que recargar el mix (m23c §6).
  mixGenerationGone,

  /// 409 `conflict.idempotency_key_reused`: la clave ya se usó con otra
  /// petición; repetirla devolvería lo mismo.
  idempotencyKeyReused,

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

  /// Copia a una playlist la [generation] de un mix que el usuario está viendo
  /// (m23c §6). [idempotencyKey] identifica **una pulsación**: sus reintentos
  /// la reutilizan y devuelven la misma playlist; otra pulsación usa otra clave
  /// y crea otra copia. [localDate] es la fecha del dispositivo (`YYYY-MM-DD`),
  /// con la que el servidor nombra la playlist.
  Future<PlaylistsResult<PlaylistSummary>> saveMixAsPlaylist({
    required String baseUrl,
    required String mixId,
    required int generation,
    required String localDate,
    required String idempotencyKey,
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
          unresolvedItems: _unresolvedItems(body['unresolved_items']),
          activeImport: ActivePlaylistImport.tryParse(body['active_import']),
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
  Future<PlaylistsResult<PlaylistSummary>> saveMixAsPlaylist({
    required String baseUrl,
    required String mixId,
    required int generation,
    required String localDate,
    required String idempotencyKey,
  }) {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return _send<PlaylistSummary>(
      () => _dio.post<dynamic>(
        '$trimmed/api/v1/me/mixes/${Uri.encodeComponent(mixId)}/save',
        data: <String, Object?>{
          'generation': generation,
          'local_date': localDate,
        },
        options: Options(
          headers: <String, Object>{'Idempotency-Key': idempotencyKey},
        ),
      ),
      // 201 (clave nueva) y 200 (reintento) traen la misma forma.
      (Map<String, dynamic> body) =>
          PlaylistSummary.fromJson(_map(body['playlist'], 'playlist')),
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
      case 'conflict.mix_generation_gone':
        return PlaylistsErrorCode.mixGenerationGone;
      case 'conflict.idempotency_key_reused':
        return PlaylistsErrorCode.idempotencyKeyReused;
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

int _optionalCount(Map<String, dynamic> json, String key) {
  final Object? value = json[key];
  return value is int ? value : 0;
}

/// Ausente o no lista ⇒ vacía. Una fila malformada tira el detalle como las
/// demás (misma política que `items`): mejor un fallo visible que huecos mudos.
List<UnresolvedPlaylistItem> _unresolvedItems(Object? raw) {
  if (raw is! List<dynamic>) {
    return const <UnresolvedPlaylistItem>[];
  }
  return <UnresolvedPlaylistItem>[
    for (final Object? entry in raw)
      UnresolvedPlaylistItem.fromJson(_map(entry, 'fila sin resolver')),
  ];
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
