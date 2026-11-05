import 'dart:async';

// Doble en memoria de `LibrarySavesRepository` para las pruebas de los
// controladores y pantallas de M10 (C2 y siguientes).

import 'package:melora_client/data/api/active_bulk.dart' show ActiveBulk;
import 'package:melora_client/data/api/library_saves_repository.dart';

class FakeLibrarySavesRepository implements LibrarySavesRepository {
  FakeLibrarySavesRepository({
    Set<String> likedTrackIds = const <String>{},
    Set<String> savedAlbumIds = const <String>{},
    Set<String> followedArtistIds = const <String>{},
    this.playlistCount = 0,
    this.likedEntries = const <LikedTrackEntry>[],
    this.albumEntries = const <SavedAlbumEntry>[],
    this.artistEntries = const <FollowedArtistEntry>[],
  }) : likedTrackIds = Set<String>.of(likedTrackIds),
       savedAlbumIds = Set<String>.of(savedAlbumIds),
       followedArtistIds = Set<String>.of(followedArtistIds);

  final Set<String> likedTrackIds;
  final Set<String> savedAlbumIds;
  final Set<String> followedArtistIds;

  /// `browse_id` de los externos seguidos / guardados (M10 C18).
  final Set<String> followedExternalBrowseIds = <String>{};
  final Set<String> savedExternalBrowseIds = <String>{};
  int playlistCount;

  /// Lo que devuelven los listados, tal cual y en este orden. Las escrituras
  /// no los tocan: una prueba que quiera un listado distinto lo reasigna.
  List<LikedTrackEntry> likedEntries;

  /// El `active_bulk` que `likedTracks` repite en cada página (M14 C4b).
  ActiveBulk? likedActiveBulk;

  /// `track_list.supports_bulk_download` de Liked; por defecto el servidor lo
  /// declara, como el real.
  bool likedSupportsBulkDownload = true;
  List<SavedAlbumEntry> albumEntries;
  List<FollowedArtistEntry> artistEntries;
  List<ExternalFollowedArtistEntry> externalArtistEntries =
      <ExternalFollowedArtistEntry>[];

  /// Si no es `null`, toda lectura y escritura falla con este código sin
  /// tocar el estado.
  LibrarySavesErrorCode? failWith;

  /// Fallan solo las lecturas de listas del catálogo / solo las externas.
  bool failCatalogLists = false;
  bool failExternalLists = false;

  /// Si no es `null`, las escrituras esperan a que se complete antes de
  /// aplicarse: sirve para probar "escritura en vuelo".
  Future<void>? writeGate;

  /// Si no es `null`, la siguiente lectura (resumen o `contains`) toma su foto
  /// al enviarse y responde cuando se completa: una respuesta vieja que llega
  /// tarde. Se consume al usarse.
  Completer<void>? holdNextRead;

  /// Como [holdNextRead], para la siguiente lectura de `likedTracks`.
  Completer<void>? holdNextLikedRead;

  /// Retiene la siguiente petición de `likedTracks` con el cursor
  /// [holdLikedReadAtCursor] hasta que se complete [holdLikedReadAtCursorGate]:
  /// un `reload` parado en su segunda página. Se consume al usarse.
  String? holdLikedReadAtCursor;
  Completer<void>? holdLikedReadAtCursorGate;

  /// Si no es `null`, la petición de `likedTracks` con este cursor falla (la
  /// red) y las demás van bien: una relectura que se corta a mitad.
  String? failLikedTracksAtCursor;

  /// El cursor de cada petición de `likedTracks`, en orden (`null` = primera).
  final List<String?> likedTracksCursors = <String?>[];

  /// El `limit` de cada petición de `likedTracks`, en orden (`null` = el de
  /// por defecto).
  final List<int?> likedTracksLimits = <int?>[];

  /// Resultado de las siguientes escrituras, una por escritura y en orden
  /// (`null` = bien). Mientras queden, mandan sobre [failWith].
  final List<LibrarySavesErrorCode?> scriptedWriteOutcomes =
      <LibrarySavesErrorCode?>[];

  /// Cada petición como `"<operación>:<id>"`, en orden, para comprobar qué se
  /// pidió y cuántas veces.
  final List<String> calls = <String>[];

  static const int _defaultPageSize = 50;

  @override
  Future<LibrarySavesResult<LibrarySummary>> summary({
    required String baseUrl,
  }) async {
    calls.add('summary');
    final snapshot = _failureOr<LibrarySummary>(
      () => LibrarySummary(
        likedTracks: likedTrackIds.length,
        playlists: playlistCount,
        savedAlbums: savedAlbumIds.length + savedExternalBrowseIds.length,
        followedArtists: followedArtistIds.length,
        followedExternalArtists: followedExternalBrowseIds.length,
      ),
    );
    await _takeReadHold();
    return snapshot;
  }

  @override
  Future<LibrarySavesResult<LibraryPage<LikedTrackEntry>>> likedTracks({
    required String baseUrl,
    String? cursor,
    int? limit,
  }) async {
    calls.add('likedTracks');
    likedTracksCursors.add(cursor);
    likedTracksLimits.add(limit);
    final snapshot = cursor != null && cursor == failLikedTracksAtCursor
        ? const LibrarySavesFailure<LibraryPage<LikedTrackEntry>>(
            LibrarySavesErrorCode.network,
          )
        : _failureOr(() {
            final LibraryPage<LikedTrackEntry> page = _slice(
              likedEntries,
              cursor,
              limit,
            );
            return LibraryPage<LikedTrackEntry>(
              items: page.items,
              nextCursor: page.nextCursor,
              activeBulk: likedActiveBulk,
              supportsBulkDownload: likedSupportsBulkDownload,
            );
          });
    final Completer<void>? hold =
        cursor != null && cursor == holdLikedReadAtCursor
        ? holdLikedReadAtCursorGate
        : holdNextLikedRead;
    if (cursor != null && cursor == holdLikedReadAtCursor) {
      holdLikedReadAtCursor = null;
      holdLikedReadAtCursorGate = null;
    } else {
      holdNextLikedRead = null;
    }
    await hold?.future;
    return snapshot;
  }

  @override
  Future<LibrarySavesResult<LibraryPage<SavedAlbumEntry>>> savedAlbums({
    required String baseUrl,
    String? cursor,
    int? limit,
  }) async {
    calls.add('savedAlbums');
    return _listFailureOr(
      failCatalogLists,
      () => _slice(albumEntries, cursor, limit),
    );
  }

  @override
  Future<LibrarySavesResult<LibraryPage<FollowedArtistEntry>>> followedArtists({
    required String baseUrl,
    String? cursor,
    int? limit,
  }) async {
    calls.add('followedArtists');
    return _listFailureOr(
      failCatalogLists,
      () => _slice(artistEntries, cursor, limit),
    );
  }

  @override
  Future<LibrarySavesResult<DateTime>> likeTrack({
    required String baseUrl,
    required String trackId,
  }) => _add('likeTrack', likedTrackIds, trackId);

  @override
  Future<LibrarySavesResult<void>> unlikeTrack({
    required String baseUrl,
    required String trackId,
  }) => _remove('unlikeTrack', likedTrackIds, trackId);

  @override
  Future<LibrarySavesResult<DateTime>> saveAlbum({
    required String baseUrl,
    required String albumId,
  }) => _add('saveAlbum', savedAlbumIds, albumId);

  @override
  Future<LibrarySavesResult<void>> unsaveAlbum({
    required String baseUrl,
    required String albumId,
  }) => _remove('unsaveAlbum', savedAlbumIds, albumId);

  @override
  Future<LibrarySavesResult<DateTime>> followArtist({
    required String baseUrl,
    required String artistId,
  }) => _add('followArtist', followedArtistIds, artistId);

  @override
  Future<LibrarySavesResult<void>> unfollowArtist({
    required String baseUrl,
    required String artistId,
  }) => _remove('unfollowArtist', followedArtistIds, artistId);

  @override
  Future<LibrarySavesResult<DateTime>> followExternalArtist({
    required String baseUrl,
    required String browseId,
  }) => _add('followExternalArtist', followedExternalBrowseIds, browseId);

  @override
  Future<LibrarySavesResult<void>> unfollowExternalArtist({
    required String baseUrl,
    required String browseId,
  }) => _remove('unfollowExternalArtist', followedExternalBrowseIds, browseId);

  @override
  Future<LibrarySavesResult<LibraryPage<ExternalFollowedArtistEntry>>>
  followedExternalArtists({
    required String baseUrl,
    String? cursor,
    int? limit,
  }) async {
    calls.add('followedExternalArtists');
    return _listFailureOr(
      failExternalLists,
      () => _slice(externalArtistEntries, cursor, limit),
    );
  }

  @override
  Future<LibrarySavesResult<DateTime>> saveExternalAlbum({
    required String baseUrl,
    required String browseId,
  }) => _add('saveExternalAlbum', savedExternalBrowseIds, browseId);

  @override
  Future<LibrarySavesResult<void>> unsaveExternalAlbum({
    required String baseUrl,
    required String browseId,
  }) => _remove('unsaveExternalAlbum', savedExternalBrowseIds, browseId);

  @override
  Future<LibrarySavesResult<Map<String, bool>>> likedContains({
    required String baseUrl,
    required List<String> trackIds,
  }) async {
    calls.add('likedContains:${trackIds.join(',')}');
    final snapshot = _failureOr(
      () => <String, bool>{
        for (final String id in trackIds) id: likedTrackIds.contains(id),
      },
    );
    await _takeReadHold();
    return snapshot;
  }

  Future<LibrarySavesResult<DateTime>> _add(
    String operation,
    Set<String> target,
    String id,
  ) async {
    calls.add('$operation:$id');
    await writeGate;
    return _writeOr(() {
      target.add(id);
      return DateTime.utc(2026, 10, 1);
    });
  }

  Future<LibrarySavesResult<void>> _remove(
    String operation,
    Set<String> target,
    String id,
  ) async {
    calls.add('$operation:$id');
    await writeGate;
    return _writeOr<void>(() => target.remove(id));
  }

  Future<void> _takeReadHold() async {
    final Completer<void>? hold = holdNextRead;
    holdNextRead = null;
    await hold?.future;
  }

  LibrarySavesResult<T> _writeOr<T>(T Function() success) {
    if (scriptedWriteOutcomes.isNotEmpty) {
      final LibrarySavesErrorCode? scripted = scriptedWriteOutcomes.removeAt(0);
      return scripted == null
          ? LibrarySavesSuccess<T>(success())
          : LibrarySavesFailure<T>(scripted);
    }
    return _failureOr(success);
  }

  LibrarySavesResult<T> _listFailureOr<T>(
    bool shouldFail,
    T Function() success,
  ) => shouldFail
      ? LibrarySavesFailure<T>(LibrarySavesErrorCode.network)
      : _failureOr(success);

  LibrarySavesResult<T> _failureOr<T>(T Function() success) {
    final LibrarySavesErrorCode? code = failWith;
    if (code != null) {
      return LibrarySavesFailure<T>(code);
    }
    return LibrarySavesSuccess<T>(success());
  }

  /// Cursor del doble: el índice de la primera fila de la página, en texto.
  LibraryPage<T> _slice<T>(List<T> all, String? cursor, int? limit) {
    final int start = cursor == null ? 0 : int.parse(cursor);
    final int end = (start + (limit ?? _defaultPageSize)).clamp(0, all.length);
    return LibraryPage<T>(
      items: all.sublist(start, end),
      nextCursor: end < all.length ? '$end' : null,
    );
  }
}
