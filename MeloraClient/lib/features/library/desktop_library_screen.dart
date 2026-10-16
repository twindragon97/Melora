/// Biblioteca de escritorio, copiada del prototipo (D:L545-611): título "Your
/// library" con "Only yours", pestañas en chips, rejilla de 168 px para
/// álbumes y artistas y la tabla para canciones.
///
/// Todo lo de aquí es **privado del usuario** (`D-03`, `D-18`): sus playlists,
/// sus álbumes guardados, sus artistas seguidos, sus likes y su historial.
///
/// Diferencias con el prototipo:
/// - Una pestaña "Playlists" al principio: el prototipo las deja solo en el
///   sidebar, pero en Melora es donde se crean, se importan y se ordenan.
/// - Orden "Recent" / "A–Z" en los índices (`D-18`), que el prototipo no
///   dibuja.
/// - Cada pestaña es su propia ruta, para que atrás y adelante funcionen.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/album.dart';
import '../../domain/artist.dart';
import '../../domain/history_entry.dart'
    show HistoryGroup, groupHistoryByLocalDay;
import '../../domain/playback_context.dart';
import '../../data/api/playlists_repository.dart' show PlaylistSummary;
import '../../state/playlists_controller.dart';
import '../../domain/track_list.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../state/catalog_controller.dart';
import '../../state/history_controller.dart';
import '../../state/library_controller.dart';
import '../../state/playback_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/button_size.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/filter_chips.dart';
import '../../ui/ghost_button.dart';
import '../../ui/hoverable.dart';
import '../../ui/loading_state.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_table_row.dart';
import '../common/desktop_page.dart';
import '../common/desktop_tiles.dart';
import '../common/track_items.dart';
import '../detail/desktop_track_menu.dart';
import '../detail/detail_scaffold.dart' show handleTrackAction;
import 'library_index_screens.dart'
    show LibrarySort, historyGroupLabel, sortedPlaylists;

enum DesktopLibraryTab { playlists, albums, artists, liked, history }

const Map<DesktopLibraryTab, (String, String)>
_tabs = <DesktopLibraryTab, (String, String)>{
  DesktopLibraryTab.playlists: (
    AppStrings.libraryPlaylists,
    Routes.libraryPlaylists,
  ),
  DesktopLibraryTab.albums: (AppStrings.libraryAlbums, Routes.libraryAlbums),
  DesktopLibraryTab.artists: (AppStrings.libraryArtists, Routes.libraryArtists),
  DesktopLibraryTab.liked: (AppStrings.libraryLikedSongs, Routes.libraryLiked),
  DesktopLibraryTab.history: (AppStrings.libraryHistory, Routes.libraryHistory),
};

class DesktopLibraryScreen extends StatefulWidget {
  const DesktopLibraryScreen({required this.tab, super.key});

  final DesktopLibraryTab tab;

  @override
  State<DesktopLibraryScreen> createState() => _DesktopLibraryScreenState();
}

class _DesktopLibraryScreenState extends State<DesktopLibraryScreen> {
  LibrarySort _sort = LibrarySort.recent;

  bool get _sortable =>
      widget.tab == DesktopLibraryTab.playlists ||
      widget.tab == DesktopLibraryTab.albums ||
      widget.tab == DesktopLibraryTab.artists;

  @override
  Widget build(BuildContext context) {
    const List<DesktopLibraryTab> tabs = DesktopLibraryTab.values;

    return DesktopPage(
      gap: 24,
      children: <Widget>[
        DesktopPageTitle(
          title: AppStrings.libraryTitle,
          trailing: Row(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              // M6 §6.1: desviación temporal y autorizada del diseño de M0
              // (D-100). Biblioteca es privada (D-03); el catálogo del
              // servidor no lo es. M7 sustituye esta entrada por la
              // búsqueda real y desaparece.
              _OutlineButton(
                icon: Icons.travel_explore_rounded,
                label: AppStrings.libraryCatalog,
                onTap: () => context.go(Routes.catalog),
              ),
              const SizedBox(width: 14),
              Text(
                AppStrings.sectionOnlyYours,
                style: AppTypography.chip.copyWith(
                  fontSize: 12,
                  color: AppColors.textFaint,
                ),
              ),
            ],
          ),
        ),
        Row(
          children: <Widget>[
            Expanded(
              child: FilterChips(
                labels: <String>[
                  for (final DesktopLibraryTab t in tabs) _tabs[t]!.$1,
                ],
                selectedIndex: tabs.indexOf(widget.tab),
                shell: MeloraShell.desktop,
                onSelected: (int index) => context.go(_tabs[tabs[index]]!.$2),
              ),
            ),
            if (_sortable)
              SizedBox(
                width: 142,
                child: FilterChips(
                  labels: const <String>[
                    AppStrings.sortRecent,
                    AppStrings.sortAlphabetical,
                  ],
                  selectedIndex: _sort.index,
                  shell: MeloraShell.desktop,
                  onSelected: (int index) =>
                      setState(() => _sort = LibrarySort.values[index]),
                ),
              ),
          ],
        ),
        switch (widget.tab) {
          DesktopLibraryTab.playlists => _Playlists(sort: _sort),
          DesktopLibraryTab.albums => _Albums(sort: _sort),
          DesktopLibraryTab.artists => _Artists(sort: _sort),
          DesktopLibraryTab.liked => const _Liked(),
          DesktopLibraryTab.history => const _History(),
        },
      ],
    );
  }
}

class _Empty extends StatelessWidget {
  const _Empty({required this.icon, required this.title, this.message});

  final IconData icon;
  final String title;
  final String? message;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: 30),
      child: EmptyState(
        icon: icon,
        title: title,
        message: message,
        shell: MeloraShell.desktop,
        actionLabel: AppStrings.libraryDiscover,
        onActionTap: () => context.go(Routes.search),
      ),
    );
  }
}

/// Portada de rejilla (D:L558-567): cuadrada, con sombra, título y subtítulo.
class _GridTile extends StatelessWidget {
  const _GridTile({
    required this.cover,
    required this.title,
    required this.onTap,
    this.subtitle,
    this.centered = false,
  });

  final Widget Function(double size) cover;
  final String title;
  final VoidCallback onTap;

  /// Segunda línea bajo el título. Los artistas no la llevan: su portada
  /// redonda ya dice lo que son (D:L533-535).
  final String? subtitle;

  /// Nombre centrado bajo una portada redonda, como los artistas del
  /// prototipo. Álbumes y playlists van alineados a la izquierda (D:L517).
  final bool centered;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) =>
                Opacity(
                  opacity: hovered ? 0.88 : 1,
                  child: cover(constraints.maxWidth),
                ),
          ),
          const SizedBox(height: 10),
          Text(
            title,
            maxLines: 1,
            textAlign: centered ? TextAlign.center : TextAlign.start,
            overflow: TextOverflow.ellipsis,
            style: AppTypography.cardTitle,
          ),
          if (subtitle != null) ...<Widget>[
            const SizedBox(height: 3),
            Text(
              subtitle!,
              maxLines: 1,
              textAlign: centered ? TextAlign.center : TextAlign.start,
              overflow: TextOverflow.ellipsis,
              style: AppTypography.caption.copyWith(fontSize: 11.5),
            ),
          ],
        ],
      ),
    );
  }
}

class _Playlists extends ConsumerStatefulWidget {
  const _Playlists({required this.sort});

  final LibrarySort sort;

  @override
  ConsumerState<_Playlists> createState() => _PlaylistsState();
}

class _PlaylistsState extends ConsumerState<_Playlists> {
  @override
  void initState() {
    super.initState();
    // Recarga al abrir la pestaña (D-182); si falla, lo cargado se queda.
    Future<void>.microtask(() {
      if (mounted) {
        unawaited(ref.read(playlistsControllerProvider.notifier).reload());
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final PlaylistsState state = ref.watch(playlistsControllerProvider);
    final List<PlaylistSummary> playlists = sortedPlaylists(
      state.playlists,
      widget.sort,
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Wrap(
          spacing: 10,
          runSpacing: 10,
          children: <Widget>[
            _OutlineButton(
              icon: Icons.add_rounded,
              label: AppStrings.playlistCreate,
              onTap: () => context.go(Routes.playlistNew),
            ),
            _OutlineButton(
              icon: Icons.link_rounded,
              label: AppStrings.importSpotifyAction,
              onTap: () => context.go(Routes.importSpotify),
            ),
          ],
        ),
        const SizedBox(height: 22),
        if (!state.hasLoaded)
          state.error != null
              ? Padding(
                  padding: const EdgeInsets.only(top: 30),
                  child: ErrorState(
                    icon: Icons.queue_music_outlined,
                    title: AppStrings.playlistsLoadFailed,
                    shell: MeloraShell.desktop,
                    onRetry: () => unawaited(
                      ref.read(playlistsControllerProvider.notifier).reload(),
                    ),
                  ),
                )
              : const LoadingState(lineCount: 7)
        else if (playlists.isEmpty)
          const _Empty(
            icon: Icons.queue_music_outlined,
            title: AppStrings.playlistsEmpty,
          )
        else
          DesktopGrid(
            minTileWidth: 168,
            gap: 18,
            children: <Widget>[
              for (final PlaylistSummary playlist in playlists)
                _GridTile(
                  cover: (double size) => ArtworkImage(
                    fallbackText: playlist.name,
                    gradientKey: mock_catalog.coverGradientForList(playlist.id),
                    size: size,
                    radius: BorderRadius.circular(13),
                    initialsFontSize: 30,
                  ),
                  title: playlist.name,
                  subtitle: AppStrings.playlistTrackCountLabel(
                    playlist.trackCount,
                  ),
                  onTap: () => context.go(Routes.playlist(playlist.id)),
                ),
            ],
          ),
      ],
    );
  }
}

class _Albums extends ConsumerWidget {
  const _Albums({required this.sort});

  final LibrarySort sort;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final List<Album> albums =
        <Album>[
          for (final String id
              in ref.watch(libraryControllerProvider).savedAlbumIds)
            if (catalog.albumById(id) case final Album album) album,
        ]..sort(
          (Album a, Album b) => sort == LibrarySort.alphabetical
              ? a.title.compareTo(b.title)
              : compareAlbumsByYearDesc(a, b),
        );
    if (albums.isEmpty) {
      return const _Empty(
        icon: Icons.album_outlined,
        title: AppStrings.albumsEmpty,
      );
    }
    return DesktopGrid(
      minTileWidth: 168,
      gap: 18,
      children: <Widget>[
        for (final Album album in albums)
          DesktopAlbumTile(
            album: album,
            onTap: () => context.go(Routes.album(album.id)),
          ),
      ],
    );
  }
}

class _Artists extends ConsumerWidget {
  const _Artists({required this.sort});

  final LibrarySort sort;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final List<Artist> artists = <Artist>[
      for (final String id
          in ref.watch(libraryControllerProvider).followedArtistIds)
        if (catalog.artistById(id) case final Artist artist) artist,
    ];
    if (sort == LibrarySort.alphabetical) {
      artists.sort((Artist a, Artist b) => a.name.compareTo(b.name));
    }
    if (artists.isEmpty) {
      return const _Empty(
        icon: Icons.person_outline,
        title: AppStrings.artistsEmpty,
      );
    }
    return DesktopGrid(
      minTileWidth: 168,
      gap: 18,
      children: <Widget>[
        for (final Artist artist in artists)
          _GridTile(
            cover: (double size) => ArtworkImage(
              artwork: catalog.artworkOf(artist.artworkId),
              fallbackText: artist.name,
              size: size,
              circle: true,
              initialsFontSize: 30,
            ),
            title: artist.name,
            centered: true,
            onTap: () => context.go(Routes.artist(artist.id)),
          ),
      ],
    );
  }
}

/// Filas de canción (D:L580-600): la tabla de escritorio sin columna `#`.
class _TrackRows extends ConsumerWidget {
  const _TrackRows({
    required this.items,
    this.playbackContext = PlaybackContext.other,
  });

  final List<TrackListItem> items;
  final PlaybackContext playbackContext;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        for (final TrackListItem item in items)
          Padding(
            padding: const EdgeInsets.only(bottom: 2),
            child: TrackTableRow(
              index: 0,
              showIndex: false,
              item: item,
              isNowPlaying: item.track.id == playback.currentTrackId,
              isPlaying: playback.isPlayingTrackId(item.track.id),
              onTap: () => handleTrackAction(
                context,
                ref,
                item,
                TrackAction.play,
                playbackContext: playbackContext,
              ),
              onAction: (TrackAction action) => handleTrackAction(
                context,
                ref,
                item,
                action,
                playbackContext: playbackContext,
              ),
              onContextMenu: (Offset position) =>
                  showDesktopTrackMenu(context, ref, item, position),
            ),
          ),
      ],
    );
  }
}

/// Liked songs. `D-38`: las que no tienen audio en el servidor no se
/// esconden; salen con su estado y su botón de descarga.
class _Liked extends ConsumerWidget {
  const _Liked();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final List<TrackListItem> items = watchTrackItems(
      ref,
      ref.watch(libraryControllerProvider).likedTrackIds.toList(),
    );
    if (items.isEmpty) {
      return const _Empty(
        icon: Icons.favorite_border_rounded,
        title: AppStrings.likedSongsEmpty,
        message: AppStrings.likedSongsEmptySub,
      );
    }
    return _TrackRows(items: items);
  }
}

/// History, agrupado en Today, Yesterday y Earlier (D:L576-579), sobre el
/// historial real del servidor (M8 C7).
class _History extends ConsumerStatefulWidget {
  const _History();

  @override
  ConsumerState<_History> createState() => _HistoryState();
}

class _HistoryState extends ConsumerState<_History> {
  /// El historial es del servidor y se comparte entre dispositivos: se pide de
  /// nuevo cada vez que se abre. Lo ya cargado se queda a la vista.
  @override
  void initState() {
    super.initState();
    Future<void>.microtask(
      () => ref.read(historyControllerProvider.notifier).reload(),
    );
  }

  @override
  Widget build(BuildContext context) {
    final HistoryState history = ref.watch(historyControllerProvider);
    if (history.entries.isEmpty && history.error != null) {
      return Padding(
        padding: const EdgeInsets.only(top: 30),
        child: ErrorState(
          icon: Icons.cloud_off,
          title: AppStrings.historyLoadError,
          shell: MeloraShell.desktop,
          onRetry: () => ref.read(historyControllerProvider.notifier).reload(),
        ),
      );
    }
    if (history.entries.isEmpty && !history.hasLoaded) {
      return const LoadingState(lineCount: 7);
    }
    final List<HistoryGroup> groups = groupHistoryByLocalDay(
      history.entries,
      now: DateTime.now(),
    );
    if (groups.isEmpty) {
      return const _Empty(
        icon: Icons.history_rounded,
        title: AppStrings.historyEmpty,
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        for (final HistoryGroup group in groups)
          Padding(
            padding: const EdgeInsets.only(bottom: 20),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                Text(
                  historyGroupLabel(group).toUpperCase(),
                  style: AppTypography.fieldLabel.copyWith(
                    letterSpacing: 1.2,
                    color: AppColors.textFaint,
                  ),
                ),
                const SizedBox(height: 8),
                _TrackRows(
                  items: <TrackListItem>[
                    for (final entry in group.entries) entry.item,
                  ],
                  playbackContext: PlaybackContext.other,
                ),
              ],
            ),
          ),
        if (history.hasMore)
          Align(
            alignment: Alignment.centerLeft,
            child: GhostButton(
              // Si la última página falló, el mismo botón es el reintento.
              label: history.error == null
                  ? AppStrings.historyLoadMore
                  : AppStrings.retry,
              size: ButtonSize.medium,
              shell: MeloraShell.desktop,
              onPressed: history.isLoading
                  ? null
                  : () =>
                        ref.read(historyControllerProvider.notifier).loadMore(),
            ),
          ),
      ],
    );
  }
}

class _OutlineButton extends StatelessWidget {
  const _OutlineButton({
    required this.icon,
    required this.label,
    required this.onTap,
  });

  final IconData icon;
  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => Container(
        height: 38,
        padding: const EdgeInsets.symmetric(horizontal: 15),
        decoration: BoxDecoration(
          color: hovered ? const Color(0x14FFFFFF) : const Color(0x0FFFFFFF),
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: const Color(0x1AFFFFFF)),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Icon(icon, size: 15, color: const Color(0xFFE6E8F2)),
            const SizedBox(width: 7),
            Text(
              label,
              style: AppTypography.buttonSmall.copyWith(
                fontSize: 12.5,
                color: const Color(0xFFE6E8F2),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
