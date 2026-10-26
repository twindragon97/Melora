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
import '../../data/api/library_saves_repository.dart' show FollowedArtistEntry;
import '../../domain/artwork.dart';
import '../../domain/history_entry.dart'
    show HistoryGroup, groupHistoryByLocalDay;
import '../../domain/playback_context.dart';
import '../../data/api/playlists_repository.dart' show PlaylistSummary;
import '../../state/playlists_controller.dart';
import '../../domain/track_list.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../state/history_controller.dart';
import '../../state/external_library_controller.dart';
import '../../state/followed_artists_controller.dart';
import '../../state/saved_albums_controller.dart';
import '../../state/followed_artists_view.dart';
import '../../state/saved_albums_view.dart';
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
import '../detail/desktop_track_menu.dart';
import '../detail/detail_scaffold.dart' show handleTrackAction;
import '../downloads/download_row_overlay.dart';
import 'liked_songs_view.dart';
import 'library_index_screens.dart'
    show
        LibrarySort,
        followedArtistsViewLabels,
        historyGroupLabel,
        savedAlbumsViewLabels,
        sortedPlaylists;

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

  bool get _sortable => widget.tab == DesktopLibraryTab.playlists;

  @override
  Widget build(BuildContext context) {
    const List<DesktopLibraryTab> tabs = DesktopLibraryTab.values;

    return DesktopPage(
      gap: 24,
      children: <Widget>[
        DesktopPageTitle(
          title: AppStrings.libraryTitle,
          trailing: Text(
            AppStrings.sectionOnlyYours,
            style: AppTypography.chip.copyWith(
              fontSize: 12,
              color: AppColors.textFaint,
            ),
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
            if (widget.tab == DesktopLibraryTab.albums)
              const _AlbumsViewChips()
            else if (widget.tab == DesktopLibraryTab.artists)
              const _ArtistsViewChips()
            else if (_sortable)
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
          DesktopLibraryTab.albums => const _Albums(),
          DesktopLibraryTab.artists => const _Artists(),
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

  /// Segunda línea bajo el título. Los artistas del prototipo no la llevan (su portada
  /// redonda ya dice lo que son, D:L533-535); los seguidos llevan «N albums» (D-193).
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

/// Tarjeta de Library → Albums (§7.13): el externo abre la página viva por
/// `browse_id`, sin portada propia (iniciales), con el artista del proveedor.
Widget _albumTile(BuildContext context, LibraryAlbumItem item) {
  final (String, Artwork?, String) target = switch (item) {
    CatalogLibraryAlbum(:final entry) => (
      Routes.catalogAlbum(entry.album.id),
      Artwork(id: entry.album.id),
      entry.album.primaryArtist.name,
    ),
    ExternalLibraryAlbum(:final entry) => (
      Routes.externalAlbum(entry.album.browseId),
      null,
      entry.album.artistName ?? '',
    ),
  };
  final String? serverArtworkId = item.artworkId;
  return _GridTile(
    cover: (double size) => serverArtworkId == null
        ? ArtworkImage(
            artwork: target.$2,
            fallbackText: item.title,
            size: size,
            radius: BorderRadius.circular(13),
            initialsFontSize: 30,
          )
        : ArtworkImage.server(
            artworkId: serverArtworkId,
            fallbackText: item.title,
            size: size,
            radius: BorderRadius.circular(13),
            initialsFontSize: 30,
          ),
    title: item.title,
    subtitle: target.$3,
    onTap: () => context.go(target.$1),
  );
}

/// Tarjeta de Library → Artists (D-205): con `browse_id` abre la página viva de
/// YouTube Music; la externa sin pareja dice «Artist» en vez de contar álbumes.
Widget _artistTile(BuildContext context, LibraryArtistItem item) {
  final FollowedArtistEntry? catalog = item.catalogEntry;
  final String? serverArtworkId = item.artworkId;
  return _GridTile(
    cover: (double size) => serverArtworkId == null
        ? ArtworkImage(
            artwork: catalog == null ? null : Artwork(id: catalog.artist.id),
            fallbackText: item.name,
            size: size,
            circle: true,
            initialsFontSize: 30,
          )
        : ArtworkImage.server(
            artworkId: serverArtworkId,
            fallbackText: item.name,
            size: size,
            circle: true,
            initialsFontSize: 30,
          ),
    title: item.name,
    subtitle: catalog == null
        ? AppStrings.detailKindArtist
        : AppStrings.artistAlbumCount(catalog.albumCount),
    centered: true,
    onTap: () => context.go(
      item.opensLivePage
          ? Routes.externalArtist(item.browseId!)
          : Routes.catalogArtist(item.catalogArtistId!),
    ),
  );
}

/// Vista local de Albums (M10 C10): tres chips que escriben en el controlador
/// de la vista recordada, no en el estado local de la pantalla.
class _AlbumsViewChips extends ConsumerWidget {
  const _AlbumsViewChips();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return SizedBox(
      width: 300,
      child: FilterChips(
        labels: savedAlbumsViewLabels,
        selectedIndex: ref.watch(savedAlbumsViewProvider).index,
        shell: MeloraShell.desktop,
        onSelected: (int index) => ref
            .read(savedAlbumsViewProvider.notifier)
            .select(SavedAlbumsView.values[index]),
      ),
    );
  }
}

class _Albums extends ConsumerStatefulWidget {
  const _Albums();

  @override
  ConsumerState<_Albums> createState() => _AlbumsState();
}

class _AlbumsState extends ConsumerState<_Albums> {
  @override
  void initState() {
    super.initState();
    // Relee al abrir la pestaña (D-195); si falla, lo cargado se queda.
    Future<void>.microtask(_reload);
  }

  void _reload() {
    if (mounted) {
      unawaited(ref.read(savedAlbumsControllerProvider.notifier).reload());
      unawaited(
        ref.read(savedExternalAlbumsControllerProvider.notifier).reload(),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final LibraryListStatus state = ref.watch(libraryAlbumsStatusProvider);
    final SavedAlbumsView view = ref.watch(savedAlbumsViewProvider);

    // Quitar «Saved» desde la página del álbum lo saca al volver (y lo
    // devuelve si la escritura falla): `libraryAlbumsProvider` lee el override
    // vivo.
    final List<LibraryAlbumItem> visible = sortedLibraryAlbums(
      ref.watch(libraryAlbumsProvider),
      view,
    );

    if (!state.hasLoaded) {
      return state.error != null
          ? Padding(
              padding: const EdgeInsets.only(top: 30),
              child: ErrorState(
                icon: Icons.album_outlined,
                title: AppStrings.albumsLoadFailed,
                shell: MeloraShell.desktop,
                onRetry: _reload,
              ),
            )
          : const LoadingState(lineCount: 7);
    }
    if (visible.isEmpty) {
      return const _Empty(
        icon: Icons.album_outlined,
        title: AppStrings.albumsEmpty,
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        DesktopGrid(
          minTileWidth: 168,
          gap: 18,
          children: <Widget>[
            for (final LibraryAlbumItem item in visible)
              _albumTile(context, item),
          ],
        ),
        if (state.error != null)
          Align(
            alignment: Alignment.centerLeft,
            child: GhostButton(
              label: AppStrings.retry,
              size: ButtonSize.medium,
              shell: MeloraShell.desktop,
              onPressed: _reload,
            ),
          ),
      ],
    );
  }
}

/// Vista local de Artists (M10 C11): chips Recent / A–Z que escriben en el
/// controlador de la vista recordada, no en el estado local de la pantalla.
class _ArtistsViewChips extends ConsumerWidget {
  const _ArtistsViewChips();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return SizedBox(
      width: 142,
      child: FilterChips(
        labels: followedArtistsViewLabels,
        selectedIndex: ref.watch(followedArtistsViewProvider).index,
        shell: MeloraShell.desktop,
        onSelected: (int index) => ref
            .read(followedArtistsViewProvider.notifier)
            .select(FollowedArtistsView.values[index]),
      ),
    );
  }
}

class _Artists extends ConsumerStatefulWidget {
  const _Artists();

  @override
  ConsumerState<_Artists> createState() => _ArtistsState();
}

class _ArtistsState extends ConsumerState<_Artists> {
  @override
  void initState() {
    super.initState();
    // Relee al abrir la pestaña (D-195); si falla, lo cargado se queda.
    Future<void>.microtask(_reload);
  }

  void _reload() {
    if (mounted) {
      unawaited(ref.read(followedArtistsControllerProvider.notifier).reload());
      unawaited(
        ref.read(followedExternalArtistsControllerProvider.notifier).reload(),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final LibraryListStatus state = ref.watch(libraryArtistsStatusProvider);
    final FollowedArtistsView view = ref.watch(followedArtistsViewProvider);

    // Dejar de seguir desde la página del artista lo saca al volver (y lo
    // devuelve si la escritura falla): `libraryArtistsProvider` lee el
    // override vivo.
    final List<LibraryArtistItem> visible = sortedLibraryArtists(
      ref.watch(libraryArtistsProvider),
      view,
    );

    if (!state.hasLoaded) {
      return state.error != null
          ? Padding(
              padding: const EdgeInsets.only(top: 30),
              child: ErrorState(
                icon: Icons.person_outline,
                title: AppStrings.artistsLoadFailed,
                shell: MeloraShell.desktop,
                onRetry: _reload,
              ),
            )
          : const LoadingState(lineCount: 7);
    }
    if (visible.isEmpty) {
      return const _Empty(
        icon: Icons.person_outline,
        title: AppStrings.artistsEmpty,
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        DesktopGrid(
          minTileWidth: 168,
          gap: 18,
          children: <Widget>[
            for (final LibraryArtistItem item in visible)
              _artistTile(context, item),
          ],
        ),
        if (state.error != null)
          Align(
            alignment: Alignment.centerLeft,
            child: GhostButton(
              label: AppStrings.retry,
              size: ButtonSize.medium,
              shell: MeloraShell.desktop,
              onPressed: _reload,
            ),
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
    return LikedSongsView(
      shell: MeloraShell.desktop,
      empty: const _Empty(
        icon: Icons.favorite_border_rounded,
        title: AppStrings.likedSongsEmpty,
        message: AppStrings.likedSongsEmptySub,
      ),
      rowsBuilder: (List<TrackListItem> items) =>
          _TrackRows(items: items, playbackContext: likedSongsPlaybackContext),
    );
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
      watchHistoryDownloadOverlay(ref, history.entries),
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
