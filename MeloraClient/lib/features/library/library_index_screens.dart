/// Índices de biblioteca del móvil (`m0-client-architecture.md` §9.1 #10 a
/// #14, bloque B6d): playlists, álbumes, artistas, liked songs e historial.
///
/// `D-18`: cada uno es una pantalla propia con **orden configurable**
/// (recientes y alfabético como mínimo) y su estado vacío. El hub ya no lleva
/// a un único elemento de ejemplo como hacía el prototipo.
///
/// Todos muestran datos **privados del usuario** (`D-03`).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/album.dart';
import '../../domain/artist.dart';
import '../../domain/library.dart';
import '../../domain/playlist.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart';
import '../../state/catalog_controller.dart';
import '../../state/library_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/session_controller.dart';
import '../../ui/album_card.dart';
import '../../ui/artist_card.dart';
import '../../ui/filter_chips.dart';
import '../../ui/ghost_button.dart';
import '../../ui/playlist_card.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';
import '../detail/detail_scaffold.dart';
import 'library_hub_screen.dart';

/// Criterios de orden que comparten los índices.
enum LibrarySort { recent, alphabetical }

const List<String> _sortLabels = <String>[
  AppStrings.sortRecent,
  AppStrings.sortAlphabetical,
];

/// Andamiaje común: título, chips de orden y contenido.
class _IndexScaffold extends StatefulWidget {
  const _IndexScaffold({
    required this.title,
    required this.builder,
    this.headerAction,
  });

  final String title;
  final Widget Function(LibrarySort sort) builder;
  final Widget? headerAction;

  @override
  State<_IndexScaffold> createState() => _IndexScaffoldState();
}

class _IndexScaffoldState extends State<_IndexScaffold> {
  LibrarySort _sort = LibrarySort.recent;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(widget.title)),
      body: SafeArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Padding(
              padding: const EdgeInsets.fromLTRB(
                AppSpacing.lg,
                AppSpacing.sm,
                AppSpacing.lg,
                AppSpacing.md,
              ),
              child: Row(
                children: <Widget>[
                  Expanded(
                    child: FilterChips(
                      labels: _sortLabels,
                      selectedIndex: _sort.index,
                      shell: MeloraShell.mobile,
                      onSelected: (int index) => setState(
                        () => _sort = LibrarySort.values[index],
                      ),
                    ),
                  ),
                  if (widget.headerAction != null) widget.headerAction!,
                ],
              ),
            ),
            Expanded(child: widget.builder(_sort)),
          ],
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------
// Playlists.
// ---------------------------------------------------------------------

class LibraryPlaylistsScreen extends ConsumerWidget {
  const LibraryPlaylistsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final List<Playlist> playlists = ref
        .watch(libraryControllerProvider)
        .playlists;

    return _IndexScaffold(
      title: AppStrings.libraryPlaylists,
      headerAction: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          GhostButton(
            label: AppStrings.playlistCreate,
            shell: MeloraShell.mobile,
            onPressed: () => context.go(Routes.playlistNew),
          ),
          const SizedBox(width: AppSpacing.sm),
          GhostButton(
            label: AppStrings.importSpotifyAction,
            shell: MeloraShell.mobile,
            onPressed: () => context.go(Routes.importSpotify),
          ),
        ],
      ),
      builder: (LibrarySort sort) {
        if (playlists.isEmpty) {
          return const LibraryEmptyState(
            icon: Icons.queue_music_outlined,
            title: AppStrings.playlistsEmpty,
          );
        }
        final List<Playlist> sorted = List<Playlist>.of(playlists);
        if (sort == LibrarySort.alphabetical) {
          sorted.sort((Playlist a, Playlist b) => a.name.compareTo(b.name));
        } else {
          sorted.sort(
            (Playlist a, Playlist b) => b.updatedAt.compareTo(a.updatedAt),
          );
        }
        return ListView.builder(
          padding: const EdgeInsets.fromLTRB(
            AppSpacing.lg,
            0,
            AppSpacing.lg,
            AppSpacing.xxxl,
          ),
          itemCount: sorted.length,
          itemBuilder: (BuildContext context, int index) {
            final Playlist playlist = sorted[index];
            return PlaylistCard(
              title: playlist.name,
              subtitle: AppStrings.playlistTrackCountLabel(
                playlist.trackIds.length,
              ),
              variant: PlaylistCardVariant.listItem,
              onTap: () => context.go(Routes.playlist(playlist.id)),
            );
          },
        );
      },
    );
  }
}

// ---------------------------------------------------------------------
// Álbumes guardados.
// ---------------------------------------------------------------------

class LibraryAlbumsScreen extends ConsumerWidget {
  const LibraryAlbumsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Set<String> savedIds = ref
        .watch(libraryControllerProvider)
        .savedAlbumIds;
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );

    return _IndexScaffold(
      title: AppStrings.libraryAlbums,
      builder: (LibrarySort sort) {
        final List<Album> albums = <Album>[
          for (final String id in savedIds)
            if (catalog.albumById(id) != null) catalog.albumById(id)!,
        ];
        if (albums.isEmpty) {
          return const LibraryEmptyState(
            icon: Icons.album_outlined,
            title: AppStrings.albumsEmpty,
          );
        }
        if (sort == LibrarySort.alphabetical) {
          albums.sort((Album a, Album b) => a.title.compareTo(b.title));
        } else {
          albums.sort((Album a, Album b) => b.year.compareTo(a.year));
        }
        return GridView.count(
          crossAxisCount: 2,
          padding: const EdgeInsets.fromLTRB(
            AppSpacing.lg,
            0,
            AppSpacing.lg,
            AppSpacing.xxxl,
          ),
          crossAxisSpacing: AppSpacing.md,
          mainAxisSpacing: AppSpacing.md,
          childAspectRatio: 0.75,
          children: <Widget>[
            for (final Album album in albums)
              AlbumCard(
                title: album.title,
                artistName: album.artistName,
                artworkId: album.artworkId,
                onTap: () => context.go(Routes.album(album.id)),
              ),
          ],
        );
      },
    );
  }
}

// ---------------------------------------------------------------------
// Artistas seguidos.
// ---------------------------------------------------------------------

class LibraryArtistsScreen extends ConsumerWidget {
  const LibraryArtistsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Set<String> followedIds = ref
        .watch(libraryControllerProvider)
        .followedArtistIds;
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );

    return _IndexScaffold(
      title: AppStrings.libraryArtists,
      builder: (LibrarySort sort) {
        final List<Artist> artists = <Artist>[
          for (final String id in followedIds)
            if (catalog.artistById(id) != null) catalog.artistById(id)!,
        ];
        if (artists.isEmpty) {
          return const LibraryEmptyState(
            icon: Icons.person_outline,
            title: AppStrings.artistsEmpty,
          );
        }
        if (sort == LibrarySort.alphabetical) {
          artists.sort((Artist a, Artist b) => a.name.compareTo(b.name));
        }
        return GridView.count(
          crossAxisCount: 3,
          padding: const EdgeInsets.fromLTRB(
            AppSpacing.lg,
            0,
            AppSpacing.lg,
            AppSpacing.xxxl,
          ),
          crossAxisSpacing: AppSpacing.md,
          mainAxisSpacing: AppSpacing.md,
          childAspectRatio: 0.7,
          children: <Widget>[
            for (final Artist artist in artists)
              ArtistCard(
                name: artist.name,
                artworkId: artist.artworkId,
                onTap: () => context.go(Routes.artist(artist.id)),
              ),
          ],
        );
      },
    );
  }
}

// ---------------------------------------------------------------------
// Liked songs.
// ---------------------------------------------------------------------

/// `D-38`: se puede dar like a una canción **sin audio descargado**. Es un
/// estado válido y frecuente, así que esas canciones se marcan claramente como
/// pendientes de descargar en vez de esconderse o de parecer reproducibles.
class LikedSongsScreen extends ConsumerWidget {
  const LikedSongsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final LibraryState library = ref.watch(libraryControllerProvider);
    final TrackList list = buildDetailTrackList(
      ref,
      id: 'liked-songs',
      kind: TrackListKind.liked,
      title: AppStrings.libraryLikedSongs,
      trackIds: library.likedTrackIds.toList(),
    );
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);

    return Scaffold(
      appBar: AppBar(title: const Text(AppStrings.libraryLikedSongs)),
      body: SafeArea(
        child: list.items.isEmpty
            ? const LibraryEmptyState(
                icon: Icons.favorite_border,
                title: AppStrings.likedSongsEmpty,
              )
            : ListView(
                padding: const EdgeInsets.fromLTRB(
                  AppSpacing.lg,
                  0,
                  AppSpacing.lg,
                  AppSpacing.xxxl,
                ),
                children: <Widget>[
                  const _PrivateBadge(),
                  const SizedBox(height: AppSpacing.md),
                  for (final TrackListItem item in list.items)
                    TrackRow(
                      item: item,
                      isNowPlaying: item.track.id == playback.currentTrackId,
                      onTap: () => handleTrackAction(
                        context,
                        ref,
                        item,
                        TrackAction.play,
                      ),
                      onAction: (TrackAction action) =>
                          handleTrackAction(context, ref, item, action),
                    ),
                ],
              ),
      ),
    );
  }
}

class _PrivateBadge extends StatelessWidget {
  const _PrivateBadge();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: AppSpacing.md,
        vertical: AppSpacing.sm,
      ),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
      ),
      child: const Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Icon(
            Icons.lock_outline,
            size: AppSpacing.lg,
            color: AppColors.textMuted,
          ),
          SizedBox(width: AppSpacing.sm),
          Text(
            AppStrings.likedSongsPrivateBadge,
            style: AppTypography.caption,
          ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------
// Historial.
// ---------------------------------------------------------------------

class HistoryScreen extends ConsumerWidget {
  const HistoryScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    ref.watch(libraryControllerProvider);
    final List<HistoryDayGroup> groups = ref
        .read(libraryControllerProvider.notifier)
        .historyGroupedByDay();
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final SessionState session = ref.watch(sessionControllerProvider);
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);

    return Scaffold(
      appBar: AppBar(title: const Text(AppStrings.libraryHistory)),
      body: SafeArea(
        child: groups.isEmpty
            ? const LibraryEmptyState(
                icon: Icons.history,
                title: AppStrings.historyEmpty,
              )
            : ListView(
                padding: const EdgeInsets.fromLTRB(
                  AppSpacing.lg,
                  0,
                  AppSpacing.lg,
                  AppSpacing.xxxl,
                ),
                children: <Widget>[
                  const _PrivateBadge(),
                  const SizedBox(height: AppSpacing.md),
                  for (final HistoryDayGroup group in groups) ...<Widget>[
                    SectionHeader(title: _dayLabel(group.day)),
                    const SizedBox(height: AppSpacing.sm),
                    for (final TrackListItem item
                        in catalog.buildTrackListItems(
                          trackIds: <String>[
                            for (final HistoryEntry entry in group.entries)
                              entry.trackId,
                          ],
                          viewerUserId: session.user?.id ?? '',
                          viewerPermissions: session.permissions.isEmpty
                              ? rolePermissions[Role.listener]!
                              : session.permissions,
                          likedTrackIds: ref
                              .watch(libraryControllerProvider)
                              .likedTrackIds,
                          nowPlayingTrackId: playback.currentTrackId,
                          nowPlayingState: playback.playbackState,
                        ))
                      TrackRow(
                        item: item,
                        isNowPlaying: item.track.id == playback.currentTrackId,
                        onTap: () => handleTrackAction(
                          context,
                          ref,
                          item,
                          TrackAction.play,
                        ),
                        onAction: (TrackAction action) =>
                            handleTrackAction(context, ref, item, action),
                      ),
                    const SizedBox(height: AppSpacing.lg),
                  ],
                ],
              ),
      ),
    );
  }

  /// Etiqueta del grupo de un día. Se calcula contra el reloj del mock, no
  /// contra `DateTime.now()`, para que la pantalla sea determinista.
  String _dayLabel(DateTime day) =>
      '${day.year}-${_two(day.month)}-${_two(day.day)}';

  String _two(int value) => value.toString().padLeft(2, '0');
}
