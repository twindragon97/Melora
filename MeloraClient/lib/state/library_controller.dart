/// Controlador de biblioteca privada del usuario: likes, playlists, álbumes
/// guardados, artistas seguidos e historial (`m0-client-architecture.md`
/// §6, bloque B3a). Todo lo que guarda es **privado del usuario actual**
/// (`D-03`, `D-18`); nunca cifras de la instancia.
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../domain/library.dart';

/// Estado inmutable de la biblioteca privada.
class LibraryState {
  const LibraryState({
    required this.likedTrackIds,
    required this.savedAlbumIds,
    required this.followedArtistIds,
    required this.recentlyAdded,
  });

  final Set<String> likedTrackIds;
  final Set<String> savedAlbumIds;
  final Set<String> followedArtistIds;
  final List<RecentlyAddedEntry> recentlyAdded;

  LibraryState copyWith({
    Set<String>? likedTrackIds,
    Set<String>? savedAlbumIds,
    Set<String>? followedArtistIds,
    List<RecentlyAddedEntry>? recentlyAdded,
  }) {
    return LibraryState(
      likedTrackIds: likedTrackIds ?? this.likedTrackIds,
      savedAlbumIds: savedAlbumIds ?? this.savedAlbumIds,
      followedArtistIds: followedArtistIds ?? this.followedArtistIds,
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
        _setEquals(other.savedAlbumIds, savedAlbumIds) &&
        _setEquals(other.followedArtistIds, followedArtistIds) &&
        _listEquals(other.recentlyAdded, recentlyAdded);
  }

  @override
  int get hashCode => Object.hash(
    Object.hashAllUnordered(likedTrackIds),
    Object.hashAllUnordered(savedAlbumIds),
    Object.hashAllUnordered(followedArtistIds),
    Object.hashAll(recentlyAdded),
  );

  @override
  String toString() =>
      'LibraryState(likes: ${likedTrackIds.length})';
}

class LibraryController extends Notifier<LibraryState> {
  @override
  LibraryState build() {
    // Sin semilla (D-166): en M8 ningún usuario tiene likes, playlists,
    // guardados ni seguidos porque esas funciones no existen todavía.
    return const LibraryState(
      likedTrackIds: <String>{},
      savedAlbumIds: <String>{},
      followedArtistIds: <String>{},
      recentlyAdded: <RecentlyAddedEntry>[],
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

  // Contadores DEL USUARIO para "Your library" (`D-03`): nunca los de la
  // instancia, que solo aparecen en Administración.
  int get likedTrackCount => state.likedTrackIds.length;
  int get savedAlbumCount => state.savedAlbumIds.length;
  int get followedArtistCount => state.followedArtistIds.length;
}

final NotifierProvider<LibraryController, LibraryState>
libraryControllerProvider = NotifierProvider<LibraryController, LibraryState>(
  LibraryController.new,
);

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
