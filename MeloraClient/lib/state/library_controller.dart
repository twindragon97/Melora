/// Controlador de biblioteca privada del usuario: likes, playlists, álbumes
/// guardados, artistas seguidos e historial (`m0-client-architecture.md`
/// §6, bloque B3a). Todo lo que guarda es **privado del usuario actual**
/// (`D-03`, `D-18`); nunca cifras de la instancia.
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../domain/library.dart';
import '../domain/mix.dart';
import '../domain/playlist.dart';
import '../mock/mock_clock.dart';
import '../mock/mock_library.dart' as mock_library;
import '../mock/mock_users.dart' as mock_users;

/// Estado inmutable de la biblioteca privada.
class LibraryState {
  const LibraryState({
    required this.likedTrackIds,
    required this.playlists,
    required this.savedAlbumIds,
    required this.followedArtistIds,
    required this.history,
    required this.recentlyAdded,
  });

  final Set<String> likedTrackIds;
  final List<Playlist> playlists;
  final Set<String> savedAlbumIds;
  final Set<String> followedArtistIds;
  final List<HistoryEntry> history;
  final List<RecentlyAddedEntry> recentlyAdded;

  LibraryState copyWith({
    Set<String>? likedTrackIds,
    List<Playlist>? playlists,
    Set<String>? savedAlbumIds,
    Set<String>? followedArtistIds,
    List<HistoryEntry>? history,
    List<RecentlyAddedEntry>? recentlyAdded,
  }) {
    return LibraryState(
      likedTrackIds: likedTrackIds ?? this.likedTrackIds,
      playlists: playlists ?? this.playlists,
      savedAlbumIds: savedAlbumIds ?? this.savedAlbumIds,
      followedArtistIds: followedArtistIds ?? this.followedArtistIds,
      history: history ?? this.history,
      recentlyAdded: recentlyAdded ?? this.recentlyAdded,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is LibraryState &&
        _setEquals(other.likedTrackIds, likedTrackIds) &&
        _listEquals(other.playlists, playlists) &&
        _setEquals(other.savedAlbumIds, savedAlbumIds) &&
        _setEquals(other.followedArtistIds, followedArtistIds) &&
        _listEquals(other.history, history) &&
        _listEquals(other.recentlyAdded, recentlyAdded);
  }

  @override
  int get hashCode => Object.hash(
        Object.hashAllUnordered(likedTrackIds),
        Object.hashAll(playlists),
        Object.hashAllUnordered(savedAlbumIds),
        Object.hashAllUnordered(followedArtistIds),
        Object.hashAll(history),
        Object.hashAll(recentlyAdded),
      );

  @override
  String toString() =>
      'LibraryState(playlists: ${playlists.length}, likes: ${likedTrackIds.length})';
}

/// Un grupo de entradas de historial que ocurrieron el mismo día (UTC, para
/// ser coherente con `MockClock`, que también trabaja en UTC).
class HistoryDayGroup {
  const HistoryDayGroup({required this.day, required this.entries});

  final DateTime day;
  final List<HistoryEntry> entries;
}

class LibraryController extends Notifier<LibraryState> {
  /// Contador para generar ids únicos de playlists nuevas dentro de la
  /// sesión. No es un dato del mock ni del dominio: es solo un generador
  /// de identificadores locales al controlador, coherente en cada
  /// secuencia de llamadas (no depende del reloj real).
  int _customPlaylistSequence = 0;

  @override
  LibraryState build() {
    return LibraryState(
      likedTrackIds: Set<String>.of(mock_library.likedTrackIds),
      playlists: List<Playlist>.of(mock_library.userPlaylists),
      savedAlbumIds: Set<String>.of(mock_library.savedAlbumIds),
      followedArtistIds: Set<String>.of(mock_library.followedArtistIds),
      history: List<HistoryEntry>.of(mock_library.playHistory),
      recentlyAdded: List<RecentlyAddedEntry>.of(mock_library.recentlyAdded),
    );
  }

  /// Alterna el like de [trackId]. `D-38`: un like nunca dispara una
  /// descarga, así que esto solo toca `likedTrackIds`, nada de
  /// disponibilidad ni de solicitudes (eso vive en `catalogController` /
  /// `downloadsController`, fuera de alcance de este método).
  void toggleLike(String trackId) {
    final Set<String> updated = Set<String>.of(state.likedTrackIds);
    if (!updated.remove(trackId)) {
      updated.add(trackId);
    }
    state = state.copyWith(likedTrackIds: updated);
  }

  Playlist createPlaylist({required String name, required String description}) {
    _customPlaylistSequence += 1;
    final Playlist playlist = Playlist(
      id: 'playlist-custom-$_customPlaylistSequence',
      name: name,
      description: description,
      // M0 es de un único usuario mock (`joel`): no hay `sessionController`
      // del que leer un usuario distinto, así que se usa la misma
      // constante que ya usa todo `mock/mock_library.dart` como dueño de
      // las playlists.
      ownerId: mock_users.joel.id,
      trackIds: const <String>[],
      createdAt: MockClock.now,
      updatedAt: MockClock.now,
      origin: PlaylistOrigin.user,
    );
    state = state.copyWith(playlists: <Playlist>[...state.playlists, playlist]);
    return playlist;
  }

  void renamePlaylist(String playlistId, String newName) {
    _updatePlaylist(
      playlistId,
      (Playlist playlist) => playlist.copyWith(
        name: newName,
        updatedAt: MockClock.now,
      ),
    );
  }

  void updateDescription(String playlistId, String description) {
    _updatePlaylist(
      playlistId,
      (Playlist playlist) => playlist.copyWith(
        description: description,
        updatedAt: MockClock.now,
      ),
    );
  }

  void deletePlaylist(String playlistId) {
    state = state.copyWith(
      playlists: state.playlists
          .where((Playlist playlist) => playlist.id != playlistId)
          .toList(),
    );
  }

  void addTrackToPlaylist(String playlistId, String trackId) {
    _updatePlaylist(playlistId, (Playlist playlist) {
      if (playlist.trackIds.contains(trackId)) {
        // Ya está: añadir no duplica.
        return playlist;
      }
      return playlist.copyWith(
        trackIds: <String>[...playlist.trackIds, trackId],
        updatedAt: MockClock.now,
      );
    });
  }

  void removeTrackFromPlaylist(String playlistId, String trackId) {
    _updatePlaylist(
      playlistId,
      (Playlist playlist) => playlist.copyWith(
        trackIds: playlist.trackIds
            .where((String id) => id != trackId)
            .toList(),
        updatedAt: MockClock.now,
      ),
    );
  }

  void reorderPlaylistTracks(String playlistId, int oldIndex, int newIndex) {
    _updatePlaylist(playlistId, (Playlist playlist) {
      if (oldIndex < 0 || oldIndex >= playlist.trackIds.length) {
        return playlist;
      }
      final List<String> trackIds = List<String>.of(playlist.trackIds);
      final String trackId = trackIds.removeAt(oldIndex);
      final int clampedNewIndex = newIndex.clamp(0, trackIds.length);
      trackIds.insert(clampedNewIndex, trackId);
      return playlist.copyWith(trackIds: trackIds, updatedAt: MockClock.now);
    });
  }

  void _updatePlaylist(
    String playlistId,
    Playlist Function(Playlist playlist) update,
  ) {
    state = state.copyWith(
      playlists: <Playlist>[
        for (final Playlist playlist in state.playlists)
          if (playlist.id == playlistId) update(playlist) else playlist,
      ],
    );
  }

  void toggleSavedAlbum(String albumId) {
    final Set<String> updated = Set<String>.of(state.savedAlbumIds);
    if (!updated.remove(albumId)) {
      updated.add(albumId);
    }
    state = state.copyWith(savedAlbumIds: updated);
  }

  void toggleFollowedArtist(String artistId) {
    final Set<String> updated = Set<String>.of(state.followedArtistIds);
    if (!updated.remove(artistId)) {
      updated.add(artistId);
    }
    state = state.copyWith(followedArtistIds: updated);
  }

  void clearHistory() {
    state = state.copyWith(history: const <HistoryEntry>[]);
  }

  /// Guarda [mix] como una playlist propia y editable (`D-13`): un mix
  /// generado por el sistema es siempre de solo lectura, así que esto crea
  /// una copia normal en `PlaylistOrigin.user`, no una referencia al mix.
  Playlist saveMixAsPlaylist(Mix mix) {
    _customPlaylistSequence += 1;
    final Playlist playlist = Playlist(
      id: 'playlist-from-mix-$_customPlaylistSequence',
      name: mix.name,
      description: mix.description,
      ownerId: mock_users.joel.id,
      trackIds: List<String>.of(mix.trackIds),
      createdAt: MockClock.now,
      updatedAt: MockClock.now,
      origin: PlaylistOrigin.user,
    );
    state = state.copyWith(playlists: <Playlist>[...state.playlists, playlist]);
    return playlist;
  }

  Playlist? playlistById(String id) {
    for (final Playlist playlist in state.playlists) {
      if (playlist.id == id) {
        return playlist;
      }
    }
    return null;
  }

  /// Agrupa `history` por día (UTC) en orden cronológico inverso: el día
  /// más reciente primero, y dentro de cada día se conserva el orden de
  /// `history` (ya de por sí del más reciente al más antiguo en el mock).
  List<HistoryDayGroup> historyGroupedByDay() {
    final Map<DateTime, List<HistoryEntry>> grouped =
        <DateTime, List<HistoryEntry>>{};
    for (final HistoryEntry entry in state.history) {
      final DateTime utc = entry.playedAt.toUtc();
      final DateTime day = DateTime.utc(utc.year, utc.month, utc.day);
      grouped.putIfAbsent(day, () => <HistoryEntry>[]).add(entry);
    }

    final List<DateTime> orderedDays = grouped.keys.toList()
      ..sort((DateTime a, DateTime b) => b.compareTo(a));

    return <HistoryDayGroup>[
      for (final DateTime day in orderedDays)
        HistoryDayGroup(day: day, entries: List.unmodifiable(grouped[day]!)),
    ];
  }

  // Contadores DEL USUARIO para "Your library" (`D-03`): nunca los de la
  // instancia, que solo aparecen en Administración.
  int get likedTrackCount => state.likedTrackIds.length;
  int get playlistCount => state.playlists.length;
  int get savedAlbumCount => state.savedAlbumIds.length;
  int get followedArtistCount => state.followedArtistIds.length;
}

final NotifierProvider<LibraryController, LibraryState>
    libraryControllerProvider =
    NotifierProvider<LibraryController, LibraryState>(LibraryController.new);

bool _setEquals<T>(Set<T> a, Set<T> b) {
  if (a.length != b.length) {
    return false;
  }
  return a.containsAll(b);
}

bool _listEquals<T>(List<T> a, List<T> b) {
  if (a.length != b.length) {
    return false;
  }
  for (int i = 0; i < a.length; i++) {
    if (a[i] != b[i]) {
      return false;
    }
  }
  return true;
}
