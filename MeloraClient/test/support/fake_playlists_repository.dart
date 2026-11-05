// Doble en memoria de `PlaylistsRepository` para las pruebas de pantalla: sólo
// lista, detalle y creación (lo que las rutas necesitan al montar). Las
// escrituras sobre ítems no se simulan: devuelven error de red.

import 'package:melora_client/data/api/playlists_repository.dart';

class FakePlaylistsRepository implements PlaylistsRepository {
  FakePlaylistsRepository({List<PlaylistSummary> seed = const []})
    : _playlists = List<PlaylistSummary>.of(seed);

  final List<PlaylistSummary> _playlists;

  static PlaylistSummary summary(String id, {String name = 'Test'}) =>
      PlaylistSummary(
        id: id,
        name: name,
        description: null,
        trackCount: 0,
        createdAt: DateTime.utc(2026, 10, 1),
        updatedAt: DateTime.utc(2026, 10, 1),
        revision: 1,
      );

  @override
  Future<PlaylistsResult<List<PlaylistSummary>>> list({
    required String baseUrl,
  }) async => PlaylistsSuccess<List<PlaylistSummary>>(
    List<PlaylistSummary>.of(_playlists),
  );

  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) async {
    for (final PlaylistSummary playlist in _playlists) {
      if (playlist.id == playlistId) {
        return PlaylistsSuccess<PlaylistDetail>(
          PlaylistDetail(
            summary: playlist,
            totalDurationMs: 0,
            items: const <PlaylistEntry>[],
          ),
          revision: playlist.revision,
        );
      }
    }
    return const PlaylistsFailure<PlaylistDetail>(PlaylistsErrorCode.notFound);
  }

  @override
  Future<PlaylistsResult<PlaylistSummary>> create({
    required String baseUrl,
    required String name,
    String? description,
    String? initialTrackId,
  }) async {
    final PlaylistSummary created = summary(
      'playlist-created-${_playlists.length + 1}',
      name: name,
    );
    _playlists.insert(0, created);
    return PlaylistsSuccess<PlaylistSummary>(created, revision: 1);
  }

  @override
  Future<PlaylistsResult<PlaylistSummary>> saveMixAsPlaylist({
    required String baseUrl,
    required String mixId,
    required int generation,
    required String localDate,
    required String idempotencyKey,
  }) async {
    final PlaylistSummary saved = summary(
      'playlist-saved-${_playlists.length + 1}',
      name: 'Saved mix',
    );
    _playlists.insert(0, saved);
    return PlaylistsSuccess<PlaylistSummary>(saved, revision: 1);
  }

  @override
  Future<PlaylistsResult<PlaylistSummary>> update({
    required String baseUrl,
    required String playlistId,
    required int ifMatchRevision,
    String? name,
    ({String? value})? description,
  }) async =>
      const PlaylistsFailure<PlaylistSummary>(PlaylistsErrorCode.network);

  @override
  Future<PlaylistsResult<void>> delete({
    required String baseUrl,
    required String playlistId,
  }) async => const PlaylistsFailure<void>(PlaylistsErrorCode.network);

  @override
  Future<PlaylistsResult<PlaylistItemAdded>> addItem({
    required String baseUrl,
    required String playlistId,
    required String trackId,
    bool allowDuplicate = false,
    int? ifMatchRevision,
  }) async =>
      const PlaylistsFailure<PlaylistItemAdded>(PlaylistsErrorCode.network);

  @override
  Future<PlaylistsResult<void>> removeItem({
    required String baseUrl,
    required String playlistId,
    required String itemId,
    int? ifMatchRevision,
  }) async => const PlaylistsFailure<void>(PlaylistsErrorCode.network);

  @override
  Future<PlaylistsResult<void>> moveItem({
    required String baseUrl,
    required String playlistId,
    required String itemId,
    required int toIndex,
    required int ifMatchRevision,
  }) async => const PlaylistsFailure<void>(PlaylistsErrorCode.network);
}
