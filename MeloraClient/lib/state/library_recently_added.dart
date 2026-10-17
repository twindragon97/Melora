/// «Recently added» del hub móvil (M10 C12, D-191): lo último que **este
/// usuario** guardó, siguió o creó, mezclado en una sola lista por fecha.
///
/// Sólo álbumes guardados, artistas seguidos y playlists creadas: las canciones
/// sueltas con like no entran (viven en Liked Songs). Es una función pura sobre
/// los listados que ya cargan sus controladores; no pide nada al servidor.
library;

import '../data/api/playlists_repository.dart';
import 'external_library_controller.dart';

/// Tarjetas que cabe mostrar en el hub: dos filas de la rejilla de dos
/// columnas (m10-saves.md §2.5).
const int recentlyAddedLimit = 4;

sealed class RecentlyAdded {
  const RecentlyAdded(this.addedAt);

  /// `saved_at`, `followed_at` o `created_at`, según el tipo.
  final DateTime addedAt;
}

class RecentlyAddedAlbum extends RecentlyAdded {
  RecentlyAddedAlbum(this.item) : super(item.savedAt);

  /// Del catálogo o externo (§7.13).
  final LibraryAlbumItem item;
}

class RecentlyAddedArtist extends RecentlyAdded {
  RecentlyAddedArtist(this.item) : super(item.followedAt);

  /// Del catálogo, externo o pareja fundida (D-205).
  final LibraryArtistItem item;
}

class RecentlyAddedPlaylist extends RecentlyAdded {
  RecentlyAddedPlaylist(this.playlist) : super(playlist.createdAt);

  final PlaylistSummary playlist;
}

/// Las [limit] más recientes entre los tres tipos, la más nueva primero. A
/// igual fecha manda el orden en que llegan (álbumes, artistas, playlists) para
/// que dos tarjetas empatadas no bailen entre pintados.
List<RecentlyAdded> mixRecentlyAdded({
  required List<LibraryAlbumItem> albums,
  required List<LibraryArtistItem> artists,
  required List<PlaylistSummary> playlists,
  int limit = recentlyAddedLimit,
}) {
  final List<RecentlyAdded> all = <RecentlyAdded>[
    for (final LibraryAlbumItem item in albums) RecentlyAddedAlbum(item),
    for (final LibraryArtistItem item in artists) RecentlyAddedArtist(item),
    for (final PlaylistSummary playlist in playlists)
      RecentlyAddedPlaylist(playlist),
  ];
  final List<(int, RecentlyAdded)> indexed = <(int, RecentlyAdded)>[
    for (final (int, RecentlyAdded) pair in all.indexed) pair,
  ];
  indexed.sort(((int, RecentlyAdded) a, (int, RecentlyAdded) b) {
    final int byDate = b.$2.addedAt.compareTo(a.$2.addedAt);
    return byDate != 0 ? byDate : a.$1.compareTo(b.$1);
  });
  return <RecentlyAdded>[
    for (final (int, RecentlyAdded) pair in indexed.take(limit)) pair.$2,
  ];
}
