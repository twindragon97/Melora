/// Repositorio de `GET /api/v1/me/recently-played` (M8 C10,
/// `m8-library.md` §2.4.2). Mismo patrón que `history_repository.dart`.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../domain/recent_context.dart';
import '../../domain/server_artwork.dart';
import 'auth_repository.dart' show sessionDioProvider;
import 'catalog_result.dart' show CatalogErrorCode;
import 'playlists_repository.dart' show parsePlaylistArtworkTiles;

/// Parsea `{"items": [...]}`. Lanza [FormatException] si el cuerpo o una
/// entrada de un `kind` conocido no encajan: un estante con huecos silenciosos
/// sería engañoso. Un `kind` que este cliente no conoce (un servidor más nuevo,
/// D-196) se salta sin tumbar el estante: no hay tarjeta que pintar para él.
List<RecentContext> parseRecentlyPlayed(Map<String, dynamic> body) {
  final Object? rawItems = body['items'];
  if (rawItems is! List<dynamic>) {
    throw const FormatException('RecentlyPlayed: falta items o no es lista');
  }
  return <RecentContext>[
    for (final Object? raw in rawItems)
      if (_parseItem(raw) case final RecentContext context) context,
  ];
}

RecentContext? _parseItem(Object? raw) {
  if (raw is! Map<String, dynamic>) {
    throw const FormatException('RecentlyPlayed: entrada que no es objeto');
  }
  final Object? kind = raw['kind'];
  final Object? lastPlayedAt = raw['last_played_at'];
  if (kind is! String || lastPlayedAt is! String) {
    throw const FormatException('RecentlyPlayed: entrada incompleta');
  }
  final DateTime playedAt = DateTime.parse(lastPlayedAt).toUtc();
  switch (kind) {
    case 'album':
      final Object? album = raw['album'];
      if (album is! Map<String, dynamic>) {
        throw const FormatException('RecentlyPlayed: falta album');
      }
      final Object? artist = album['artist'];
      final Object? artistName = artist is Map<String, dynamic>
          ? artist['name']
          : null;
      return RecentContext(
        kind: RecentContextKind.album,
        id: _requireString(album, 'id'),
        title: _requireString(album, 'title'),
        artistName: artistName is String ? artistName : null,
        lastPlayedAt: playedAt,
        artwork: ServerArtwork.tryParse(album['artwork']),
      );
    case 'artist':
      final Object? artist = raw['artist'];
      if (artist is! Map<String, dynamic>) {
        throw const FormatException('RecentlyPlayed: falta artist');
      }
      return RecentContext(
        kind: RecentContextKind.artist,
        id: _requireString(artist, 'id'),
        title: _requireString(artist, 'name'),
        lastPlayedAt: playedAt,
        artwork: ServerArtwork.tryParse(artist['artwork']),
      );
    case 'playlist':
      final Object? playlist = raw['playlist'];
      if (playlist is! Map<String, dynamic>) {
        throw const FormatException('RecentlyPlayed: falta playlist');
      }
      return RecentContext(
        kind: RecentContextKind.playlist,
        id: _requireString(playlist, 'id'),
        title: _requireString(playlist, 'name'),
        lastPlayedAt: playedAt,
        artworkTiles: parsePlaylistArtworkTiles(playlist['artwork_tiles']),
      );
    case 'liked_songs':
      // Un `id` en esta entrada no se lee: Liked no tiene id, se ignora.
      if (raw['liked_songs'] is! Map<String, dynamic>) {
        throw const FormatException('RecentlyPlayed: falta liked_songs');
      }
      return RecentContext.likedSongs(lastPlayedAt: playedAt);
    case 'external_album':
      final Object? externalAlbum = raw['external_album'];
      if (externalAlbum is! Map<String, dynamic>) {
        throw const FormatException('RecentlyPlayed: falta external_album');
      }
      return RecentContext.externalAlbum(
        id: _requireString(externalAlbum, 'browse_id'),
        title: _requireString(externalAlbum, 'title'),
        lastPlayedAt: playedAt,
        artwork: ServerArtwork.tryParse(externalAlbum['artwork']),
      );
    default:
      return null;
  }
}

String _requireString(Map<String, dynamic> json, String key) {
  final Object? value = json[key];
  if (value is! String) {
    throw FormatException('RecentlyPlayed: falta $key');
  }
  return value;
}

sealed class RecentlyPlayedResult {
  const RecentlyPlayedResult();
}

class RecentlyPlayedSuccess extends RecentlyPlayedResult {
  const RecentlyPlayedSuccess(this.items);

  final List<RecentContext> items;
}

class RecentlyPlayedFailure extends RecentlyPlayedResult {
  const RecentlyPlayedFailure(this.code);

  final CatalogErrorCode code;
}

abstract class RecentlyPlayedRepository {
  Future<RecentlyPlayedResult> fetch({required String baseUrl});
}

class DioRecentlyPlayedRepository implements RecentlyPlayedRepository {
  const DioRecentlyPlayedRepository(this._dio);

  final Dio _dio;

  @override
  Future<RecentlyPlayedResult> fetch({required String baseUrl}) async {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '$trimmed/api/v1/me/recently-played',
        queryParameters: const <String, dynamic>{'limit': 10},
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const RecentlyPlayedFailure(CatalogErrorCode.invalidResponse);
      }
      return RecentlyPlayedSuccess(parseRecentlyPlayed(body));
    } on DioException catch (exception) {
      return RecentlyPlayedFailure(_translate(exception));
    } on FormatException {
      return const RecentlyPlayedFailure(CatalogErrorCode.invalidResponse);
    }
  }

  CatalogErrorCode _translate(DioException exception) {
    final Object? body = exception.response?.data;
    if (body is Map<String, dynamic> && body['code'] == 'unavailable') {
      return CatalogErrorCode.unavailable;
    }
    return CatalogErrorCode.network;
  }
}

final Provider<RecentlyPlayedRepository> recentlyPlayedRepositoryProvider =
    Provider<RecentlyPlayedRepository>((Ref ref) {
      return DioRecentlyPlayedRepository(ref.watch(sessionDioProvider));
    });
