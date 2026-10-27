/// Repositorio de `/api/v1/me/library…` (M10 C1, `m10-saves.md` §2.2).
///
/// Resumen de biblioteca, los tres listados con cursor (pistas likeadas,
/// álbumes guardados, artistas seguidos), las escrituras idempotentes de cada
/// relación y la consulta `contains` de likes.
///
/// El id de la entidad viaja **siempre en la query** (`?id=`), nunca en la
/// ruta: la ruta sale en los logs junto a la petición y la query se tapa
/// entera (§2.2). Va por `queryParameters`, que la codifica; no se interpola.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../domain/server_artwork.dart';
import 'active_bulk.dart'
    show ActiveBulk, activeBulkFromListBody, supportsBulkDownloadFromListBody;
import 'auth_repository.dart' show sessionDioProvider;
import 'catalog_responses.dart'
    show DownloadSummaryResponse, TrackListItemResponse;

/// Máximo de ids en una consulta `contains` (§2.2.3).
const int maxContainsIds = 50;

class LibrarySummary {
  const LibrarySummary({
    required this.likedTracks,
    required this.playlists,
    required this.savedAlbums,
    required this.followedArtists,
    this.followedExternalArtists = 0,
    this.savedExternalAlbums = 0,
  });

  factory LibrarySummary.fromJson(Map<String, dynamic> json) {
    return LibrarySummary(
      likedTracks: _int(json, 'liked_tracks'),
      playlists: _int(json, 'playlists'),
      savedAlbums: _int(json, 'saved_albums'),
      followedArtists: _int(json, 'followed_artists'),
      // Un servidor anterior a M10 no lo manda: 0, no una respuesta inválida.
      followedExternalArtists:
          _optionalInt(json, 'followed_external_artists') ?? 0,
      savedExternalAlbums: _optionalInt(json, 'saved_external_albums') ?? 0,
    );
  }

  final int likedTracks;
  final int playlists;
  final int savedAlbums;
  final int followedArtists;

  /// Seguidos externos cuya identidad **no** es un artista ya seguido en el
  /// catálogo (`m10-external-library.md` §7.3b): se suma a [followedArtists]
  /// sin doble cuenta.
  final int followedExternalArtists;

  /// Álbumes externos guardados (§7.13); el cliente los suma a [savedAlbums].
  final int savedExternalAlbums;
}

/// Un artista externo seguido (§7.3). [catalogArtistId] es la identidad
/// resuelta en el catálogo, o `null` si aún no hay pareja.
class ExternalFollowedArtist {
  const ExternalFollowedArtist({
    required this.provider,
    required this.browseId,
    required this.name,
    required this.catalogArtistId,
    this.artwork,
  });

  final String provider;
  final String browseId;
  final String name;
  final String? catalogArtistId;
  final ServerArtwork? artwork;
}

class ExternalFollowedArtistEntry {
  const ExternalFollowedArtistEntry({
    required this.followedAt,
    required this.artist,
  });

  final DateTime followedAt;
  final ExternalFollowedArtist artist;
}

/// Un álbum externo guardado (§7.13): atajo privado, sin catálogo detrás.
/// [artistName] es `null` si el proveedor no lo dio.
class ExternalSavedAlbum {
  const ExternalSavedAlbum({
    required this.provider,
    required this.browseId,
    required this.title,
    required this.artistName,
    this.artwork,
  });

  final String provider;
  final String browseId;
  final String title;
  final String? artistName;
  final ServerArtwork? artwork;
}

class ExternalSavedAlbumEntry {
  const ExternalSavedAlbumEntry({required this.savedAt, required this.album});

  final DateTime savedAt;
  final ExternalSavedAlbum album;
}

/// Una pista de Liked: `added_at` es la fecha del like y `row` la fila común,
/// con `item_id` `liked-<track_id>`.
class LikedTrackEntry {
  const LikedTrackEntry({required this.addedAt, required this.row});

  final DateTime addedAt;
  final TrackListItemResponse row;
}

class LibraryArtistRef {
  const LibraryArtistRef({required this.id, required this.name});

  final String id;
  final String name;
}

class SavedAlbum {
  const SavedAlbum({
    required this.id,
    required this.title,
    required this.releaseDate,
    required this.releaseType,
    required this.totalTracks,
    required this.artwork,
    required this.primaryArtist,
    this.browseId,
  });

  factory SavedAlbum.fromJson(Map<String, dynamic> json) {
    return SavedAlbum(
      id: _string(json, 'id'),
      title: _string(json, 'title'),
      releaseDate: _optionalDate(json, 'release_date'),
      releaseType: _string(json, 'release_type'),
      totalTracks: _optionalInt(json, 'total_tracks'),
      artwork: ServerArtwork.tryParse(json['artwork']),
      primaryArtist: _artistRef(_map(json['primary_artist'], 'primary_artist')),
      browseId: switch (json['browse_id']) {
        final String value when value.isNotEmpty => value,
        _ => null,
      },
    );
  }

  final String id;
  final String title;

  /// Id de YouTube Music si el álbum es una copia de uno de allí (aditivo: sin
  /// él, el álbum abre la página del catálogo).
  final String? browseId;
  final DateTime? releaseDate;
  final String releaseType;
  final int? totalTracks;
  final ServerArtwork? artwork;
  final LibraryArtistRef primaryArtist;
}

class SavedAlbumEntry {
  const SavedAlbumEntry({required this.savedAt, required this.album});

  final DateTime savedAt;
  final SavedAlbum album;
}

class FollowedArtist {
  const FollowedArtist({
    required this.id,
    required this.name,
    required this.artwork,
  });

  final String id;
  final String name;
  final ServerArtwork? artwork;
}

class FollowedArtistEntry {
  const FollowedArtistEntry({
    required this.followedAt,
    required this.artist,
    required this.albumCount,
  });

  final DateTime followedAt;
  final FollowedArtist artist;
  final int albumCount;
}

/// Una página de un listado. El cursor es opaco: se devuelve tal cual y se
/// reenvía tal cual, nunca se interpreta.
class LibraryPage<T> {
  const LibraryPage({
    required this.items,
    required this.nextCursor,
    this.activeBulk,
    this.supportsBulkDownload = false,
    this.downloadSummary,
  });

  final List<T> items;

  /// Solo en Liked (M14 §4): `active_bulk` y `download_summary` de la lista
  /// entera, que el servidor repite en cada página. `null` en los demás
  /// listados o si el servidor no los emite.
  final ActiveBulk? activeBulk;
  final bool supportsBulkDownload;
  final DownloadSummaryResponse? downloadSummary;

  /// `null` cuando no quedan más páginas.
  final String? nextCursor;
}

/// Tope de páginas que `reload` de Liked, guardados y seguidos aceptan de una
/// sola lectura: con 50 por página son 10 000 filas, más de lo que una
/// biblioteca personal razonable tiene.
const int maxLibraryPages = 200;

/// Corta el recorrido de páginas de un servidor que no avanza: un
/// `next_cursor` ya visto, o más de [maxLibraryPages] páginas, deja de pedir
/// (el contrato dice que el cursor avanza, así que repetirlo es una
/// respuesta inválida, no una página más).
class PageCursorGuard {
  final Set<String> _seen = <String>{};

  /// `true` si pedir la página que sigue a [nextCursor] es razonable.
  bool admits(String nextCursor) =>
      _seen.length < maxLibraryPages && _seen.add(nextCursor);
}

enum LibrarySavesErrorCode {
  /// 403: la sesión no tiene `library.manage.own`.
  forbidden,

  /// 404: la entidad no existe, no es visible o fue fusionada (uniforme, sin
  /// oráculo). Distinto de [network]: el servidor contestó y la respuesta es
  /// definitiva, así que reintentar no ayuda.
  notFound,

  /// 429: límite de ritmo de escritura.
  rateLimited,

  /// 422: id, cursor o límite mal formados (o `contains` con más de
  /// [maxContainsIds] ids, que ni se envía).
  validation,

  /// **Sólo** cuando no hubo respuesta: sin conexión, timeout o corte. Un
  /// estado HTTP inesperado no es la red, y decirlo así mandaría al usuario a
  /// revisar su conexión sin motivo.
  network,

  /// El servidor respondió con algo que el cliente no distingue (413, 5xx…).
  unexpected,

  /// Respondió 2xx con un cuerpo que no encaja con el contrato.
  invalidResponse,

  /// 429 `external.rate_limited`: el cupo del **proveedor**, no el limitador
  /// de escritura de Melora ([rateLimited]).
  providerRateLimited,

  /// 503 `provider_unavailable`: el proveedor no contesta o no tiene la
  /// entidad. Nada se escribió.
  providerUnavailable,

  /// 429 `catalog.album_import_daily_cap`: tope diario de álbumes copiados al
  /// catálogo. Distinto de [providerRateLimited] y de [rateLimited].
  importCapReached,

  /// 422 `library.album_not_importable`: el álbum externo no se puede copiar
  /// al catálogo. Distinto de [validation] (id mal formado).
  notImportable,
}

/// Códigos estables del cuerpo de error (`{"code": …}`), §7.3 y §7.13.
const Map<String, LibrarySavesErrorCode> _errorCodeByWire =
    <String, LibrarySavesErrorCode>{
      'external.rate_limited': LibrarySavesErrorCode.providerRateLimited,
      'provider_unavailable': LibrarySavesErrorCode.providerUnavailable,
      'catalog.album_import_daily_cap': LibrarySavesErrorCode.importCapReached,
      'library.album_not_importable': LibrarySavesErrorCode.notImportable,
    };

sealed class LibrarySavesResult<T> {
  const LibrarySavesResult();
}

class LibrarySavesSuccess<T> extends LibrarySavesResult<T> {
  const LibrarySavesSuccess(this.value);

  final T value;
}

class LibrarySavesFailure<T> extends LibrarySavesResult<T> {
  const LibrarySavesFailure(this.code);

  final LibrarySavesErrorCode code;
}

abstract class LibrarySavesRepository {
  Future<LibrarySavesResult<LibrarySummary>> summary({required String baseUrl});

  Future<LibrarySavesResult<LibraryPage<LikedTrackEntry>>> likedTracks({
    required String baseUrl,
    String? cursor,
    int? limit,
  });

  Future<LibrarySavesResult<LibraryPage<SavedAlbumEntry>>> savedAlbums({
    required String baseUrl,
    String? cursor,
    int? limit,
  });

  Future<LibrarySavesResult<LibraryPage<FollowedArtistEntry>>> followedArtists({
    required String baseUrl,
    String? cursor,
    int? limit,
  });

  /// Devuelve la fecha del like; repetirlo devuelve la original (idempotente).
  Future<LibrarySavesResult<DateTime>> likeTrack({
    required String baseUrl,
    required String trackId,
  });

  /// Idempotente: quitar un like que no existe también tiene éxito.
  Future<LibrarySavesResult<void>> unlikeTrack({
    required String baseUrl,
    required String trackId,
  });

  Future<LibrarySavesResult<DateTime>> saveAlbum({
    required String baseUrl,
    required String albumId,
  });

  Future<LibrarySavesResult<void>> unsaveAlbum({
    required String baseUrl,
    required String albumId,
  });

  Future<LibrarySavesResult<DateTime>> followArtist({
    required String baseUrl,
    required String artistId,
  });

  Future<LibrarySavesResult<void>> unfollowArtist({
    required String baseUrl,
    required String artistId,
  });

  /// Idempotente: repetirlo devuelve la fecha original. Un seguimiento nuevo
  /// puede fallar con `providerRateLimited` o `providerUnavailable`.
  Future<LibrarySavesResult<DateTime>> followExternalArtist({
    required String baseUrl,
    required String browseId,
  });

  Future<LibrarySavesResult<void>> unfollowExternalArtist({
    required String baseUrl,
    required String browseId,
  });

  Future<LibrarySavesResult<LibraryPage<ExternalFollowedArtistEntry>>>
  followedExternalArtists({
    required String baseUrl,
    String? cursor,
    int? limit,
  });

  /// Idempotente. Guardar un álbum externo no toca el catálogo (§7.13); un
  /// guardado nuevo puede fallar con `providerRateLimited`,
  /// `providerUnavailable` o `notFound`.
  Future<LibrarySavesResult<DateTime>> saveExternalAlbum({
    required String baseUrl,
    required String browseId,
  });

  Future<LibrarySavesResult<void>> unsaveExternalAlbum({
    required String baseUrl,
    required String browseId,
  });

  Future<LibrarySavesResult<LibraryPage<ExternalSavedAlbumEntry>>>
  savedExternalAlbums({required String baseUrl, String? cursor, int? limit});

  /// Para cada id de [trackIds] (1 a [maxContainsIds]), si el solicitante le
  /// dio like. Un id desconocido responde `false`.
  Future<LibrarySavesResult<Map<String, bool>>> likedContains({
    required String baseUrl,
    required List<String> trackIds,
  });
}

class DioLibrarySavesRepository implements LibrarySavesRepository {
  const DioLibrarySavesRepository(this._dio);

  final Dio _dio;

  @override
  Future<LibrarySavesResult<LibrarySummary>> summary({
    required String baseUrl,
  }) {
    return _read<LibrarySummary>(
      () => _dio.get<dynamic>('${_root(baseUrl)}/summary'),
      LibrarySummary.fromJson,
    );
  }

  @override
  Future<LibrarySavesResult<LibraryPage<LikedTrackEntry>>> likedTracks({
    required String baseUrl,
    String? cursor,
    int? limit,
  }) {
    return _page<LikedTrackEntry>(
      '${_root(baseUrl)}/tracks',
      cursor,
      limit,
      (Map<String, dynamic> raw) => LikedTrackEntry(
        addedAt: _date(raw, 'added_at'),
        row: TrackListItemResponse.fromJson(_map(raw['row'], 'row')),
      ),
      readBulkFields: true,
    );
  }

  @override
  Future<LibrarySavesResult<LibraryPage<SavedAlbumEntry>>> savedAlbums({
    required String baseUrl,
    String? cursor,
    int? limit,
  }) {
    return _page<SavedAlbumEntry>(
      '${_root(baseUrl)}/albums',
      cursor,
      limit,
      (Map<String, dynamic> raw) => SavedAlbumEntry(
        savedAt: _date(raw, 'saved_at'),
        album: SavedAlbum.fromJson(_map(raw['album'], 'album')),
      ),
    );
  }

  @override
  Future<LibrarySavesResult<LibraryPage<FollowedArtistEntry>>> followedArtists({
    required String baseUrl,
    String? cursor,
    int? limit,
  }) {
    return _page<FollowedArtistEntry>(
      '${_root(baseUrl)}/artists',
      cursor,
      limit,
      (Map<String, dynamic> raw) {
        final Map<String, dynamic> artist = _map(raw['artist'], 'artist');
        return FollowedArtistEntry(
          followedAt: _date(raw, 'followed_at'),
          artist: FollowedArtist(
            id: _string(artist, 'id'),
            name: _string(artist, 'name'),
            artwork: ServerArtwork.tryParse(artist['artwork']),
          ),
          albumCount: _int(raw, 'album_count'),
        );
      },
    );
  }

  @override
  Future<LibrarySavesResult<DateTime>> likeTrack({
    required String baseUrl,
    required String trackId,
  }) {
    return _put('${_root(baseUrl)}/tracks', trackId, 'liked_at');
  }

  @override
  Future<LibrarySavesResult<void>> unlikeTrack({
    required String baseUrl,
    required String trackId,
  }) {
    return _delete('${_root(baseUrl)}/tracks', trackId);
  }

  @override
  Future<LibrarySavesResult<DateTime>> saveAlbum({
    required String baseUrl,
    required String albumId,
  }) {
    return _put('${_root(baseUrl)}/albums', albumId, 'saved_at');
  }

  @override
  Future<LibrarySavesResult<void>> unsaveAlbum({
    required String baseUrl,
    required String albumId,
  }) {
    return _delete('${_root(baseUrl)}/albums', albumId);
  }

  @override
  Future<LibrarySavesResult<DateTime>> followArtist({
    required String baseUrl,
    required String artistId,
  }) {
    return _put('${_root(baseUrl)}/artists', artistId, 'followed_at');
  }

  @override
  Future<LibrarySavesResult<void>> unfollowArtist({
    required String baseUrl,
    required String artistId,
  }) {
    return _delete('${_root(baseUrl)}/artists', artistId);
  }

  @override
  Future<LibrarySavesResult<DateTime>> followExternalArtist({
    required String baseUrl,
    required String browseId,
  }) {
    return _put(
      '${_root(baseUrl)}/external-artists',
      browseId,
      'followed_at',
      idParameter: 'browse_id',
    );
  }

  @override
  Future<LibrarySavesResult<void>> unfollowExternalArtist({
    required String baseUrl,
    required String browseId,
  }) {
    return _delete(
      '${_root(baseUrl)}/external-artists',
      browseId,
      idParameter: 'browse_id',
    );
  }

  @override
  Future<LibrarySavesResult<LibraryPage<ExternalFollowedArtistEntry>>>
  followedExternalArtists({
    required String baseUrl,
    String? cursor,
    int? limit,
  }) {
    return _page<ExternalFollowedArtistEntry>(
      '${_root(baseUrl)}/external-artists',
      cursor,
      limit,
      (Map<String, dynamic> raw) {
        final Map<String, dynamic> artist = _map(raw['artist'], 'artist');
        return ExternalFollowedArtistEntry(
          followedAt: _date(raw, 'followed_at'),
          artist: ExternalFollowedArtist(
            provider: _string(artist, 'provider'),
            browseId: _string(artist, 'browse_id'),
            name: _string(artist, 'name'),
            catalogArtistId: _optionalString(artist, 'catalog_artist_id'),
            artwork: ServerArtwork.tryParse(artist['artwork']),
          ),
        );
      },
    );
  }

  @override
  Future<LibrarySavesResult<DateTime>> saveExternalAlbum({
    required String baseUrl,
    required String browseId,
  }) {
    return _put(
      '${_root(baseUrl)}/external-albums',
      browseId,
      'saved_at',
      idParameter: 'browse_id',
    );
  }

  @override
  Future<LibrarySavesResult<void>> unsaveExternalAlbum({
    required String baseUrl,
    required String browseId,
  }) {
    return _delete(
      '${_root(baseUrl)}/external-albums',
      browseId,
      idParameter: 'browse_id',
    );
  }

  @override
  Future<LibrarySavesResult<LibraryPage<ExternalSavedAlbumEntry>>>
  savedExternalAlbums({required String baseUrl, String? cursor, int? limit}) {
    return _page<ExternalSavedAlbumEntry>(
      '${_root(baseUrl)}/external-albums',
      cursor,
      limit,
      (Map<String, dynamic> raw) {
        final Map<String, dynamic> album = _map(raw['album'], 'album');
        return ExternalSavedAlbumEntry(
          savedAt: _date(raw, 'saved_at'),
          album: ExternalSavedAlbum(
            provider: _string(album, 'provider'),
            browseId: _string(album, 'browse_id'),
            title: _string(album, 'title'),
            artistName: _optionalString(album, 'artist_name'),
            artwork: ServerArtwork.tryParse(album['artwork']),
          ),
        );
      },
    );
  }

  @override
  Future<LibrarySavesResult<Map<String, bool>>> likedContains({
    required String baseUrl,
    required List<String> trackIds,
  }) async {
    if (trackIds.isEmpty || trackIds.length > maxContainsIds) {
      return const LibrarySavesFailure<Map<String, bool>>(
        LibrarySavesErrorCode.validation,
      );
    }
    return _read<Map<String, bool>>(
      () => _dio.get<dynamic>(
        '${_root(baseUrl)}/tracks/contains',
        queryParameters: <String, dynamic>{'ids': trackIds.join(',')},
      ),
      (Map<String, dynamic> body) {
        final Map<String, dynamic> liked = _map(body['liked'], 'liked');
        return <String, bool>{
          for (final MapEntry<String, dynamic> entry in liked.entries)
            entry.key: entry.value is bool
                ? entry.value as bool
                : throw FormatException(
                    'LibrarySaves: liked.${entry.key} no es bool',
                  ),
        };
      },
    );
  }

  Future<LibrarySavesResult<LibraryPage<T>>> _page<T>(
    String url,
    String? cursor,
    int? limit,
    T Function(Map<String, dynamic> raw) parseItem, {
    bool readBulkFields = false,
  }) {
    return _read<LibraryPage<T>>(
      () => _dio.get<dynamic>(
        url,
        queryParameters: <String, dynamic>{'cursor': ?cursor, 'limit': ?limit},
      ),
      (Map<String, dynamic> body) {
        final Object? rawItems = body['items'];
        if (rawItems is! List<dynamic>) {
          throw const FormatException('LibrarySaves: falta items');
        }
        final Object? rawCursor = body['next_cursor'];
        if (rawCursor != null && rawCursor is! String) {
          throw const FormatException('LibrarySaves: next_cursor no es texto');
        }
        return LibraryPage<T>(
          // Una fila rota no se descarta en silencio: dejaría un hueco.
          items: <T>[
            for (final Object? raw in rawItems) parseItem(_map(raw, 'ítem')),
          ],
          nextCursor: rawCursor is String && rawCursor.isNotEmpty
              ? rawCursor
              : null,
          activeBulk: readBulkFields ? activeBulkFromListBody(body) : null,
          supportsBulkDownload:
              readBulkFields && supportsBulkDownloadFromListBody(body),
          downloadSummary: readBulkFields
              ? DownloadSummaryResponse.tryParse(body['download_summary'])
              : null,
        );
      },
    );
  }

  Future<LibrarySavesResult<DateTime>> _put(
    String url,
    String id,
    String dateField, {
    String idParameter = 'id',
  }) {
    return _read<DateTime>(
      () => _dio.put<dynamic>(
        url,
        queryParameters: <String, dynamic>{idParameter: id},
      ),
      (Map<String, dynamic> body) => _date(body, dateField),
    );
  }

  Future<LibrarySavesResult<void>> _delete(
    String url,
    String id, {
    String idParameter = 'id',
  }) async {
    try {
      await _dio.delete<dynamic>(
        url,
        queryParameters: <String, dynamic>{idParameter: id},
      );
      return const LibrarySavesSuccess<void>(null);
    } on DioException catch (exception) {
      return LibrarySavesFailure<void>(_translate(exception));
    }
  }

  Future<LibrarySavesResult<T>> _read<T>(
    Future<Response<dynamic>> Function() request,
    T Function(Map<String, dynamic> body) parse,
  ) async {
    try {
      final Object? body = (await request()).data;
      if (body is! Map<String, dynamic>) {
        return LibrarySavesFailure<T>(LibrarySavesErrorCode.invalidResponse);
      }
      return LibrarySavesSuccess<T>(parse(body));
    } on DioException catch (exception) {
      return LibrarySavesFailure<T>(_translate(exception));
    } on FormatException {
      return LibrarySavesFailure<T>(LibrarySavesErrorCode.invalidResponse);
    }
  }

  LibrarySavesErrorCode _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return LibrarySavesErrorCode.network;
    }
    final Object? body = response.data;
    final Object? wireCode = body is Map<String, dynamic> ? body['code'] : null;
    final LibrarySavesErrorCode? byCode = wireCode is String
        ? _errorCodeByWire[wireCode]
        : null;
    if (byCode != null) {
      return byCode;
    }
    switch (response.statusCode) {
      case 403:
        return LibrarySavesErrorCode.forbidden;
      case 404:
        return LibrarySavesErrorCode.notFound;
      case 422:
        return LibrarySavesErrorCode.validation;
      case 429:
        return LibrarySavesErrorCode.rateLimited;
    }
    return LibrarySavesErrorCode.unexpected;
  }

  String _root(String baseUrl) {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return '$trimmed/api/v1/me/library';
  }
}

LibraryArtistRef _artistRef(Map<String, dynamic> json) {
  return LibraryArtistRef(id: _string(json, 'id'), name: _string(json, 'name'));
}

Map<String, dynamic> _map(Object? value, String what) {
  if (value is! Map<String, dynamic>) {
    throw FormatException('LibrarySaves: $what no es objeto');
  }
  return value;
}

String _string(Map<String, dynamic> json, String key) {
  final Object? value = json[key];
  if (value is! String) {
    throw FormatException('LibrarySaves: falta $key');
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
    throw FormatException('LibrarySaves: falta $key');
  }
  return value;
}

int? _optionalInt(Map<String, dynamic> json, String key) {
  final Object? value = json[key];
  return value is int ? value : null;
}

DateTime _date(Map<String, dynamic> json, String key) {
  return DateTime.parse(_string(json, key)).toUtc();
}

/// `release_date` es una fecha de calendario (`"1990-09-24"`): sin hora, Dart
/// la leería como hora local y `toUtc()` la correría un día según el huso. Se
/// ancla a medianoche UTC, como hace `catalog_responses.dart`.
DateTime? _optionalDate(Map<String, dynamic> json, String key) {
  final String? value = _optionalString(json, key);
  if (value == null) {
    return null;
  }
  return DateTime.parse(value.contains('T') ? value : '${value}T00:00:00Z');
}

final Provider<LibrarySavesRepository> librarySavesRepositoryProvider =
    Provider<LibrarySavesRepository>((Ref ref) {
      return DioLibrarySavesRepository(ref.watch(sessionDioProvider));
    });
