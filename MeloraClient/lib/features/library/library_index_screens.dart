/// Pantallas que se abren desde el hub de biblioteca.
///
/// Liked songs e History copian la plantilla de lista del prototipo (`isList`,
/// M:L429-458): botón atrás, título, insignia de privacidad, estado vacío y
/// grupos con rótulo en mayúsculas. Los índices de playlists, álbumes y
/// artistas no existían en el prototipo —`D-18` los añadió— y usan la misma
/// cabecera y los mismos componentes para no parecer de otra app.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/library_saves_repository.dart'
    show
        ExternalSavedAlbumEntry,
        FollowedArtistEntry,
        SavedAlbum,
        SavedAlbumEntry;
import '../../domain/history_entry.dart'
    show HistoryGroup, HistoryGroupKind, groupHistoryByLocalDay;
import '../../domain/playback_context.dart';
import '../../data/api/playlists_repository.dart' show PlaylistSummary;
import '../../state/playlists_controller.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../state/history_controller.dart';
import '../../state/external_library_controller.dart';
import '../../state/followed_artists_controller.dart';
import '../../state/followed_artists_view.dart';
import '../../state/saved_albums_controller.dart';
import '../../state/saved_albums_view.dart';
import '../../state/playback_controller.dart';
import '../../ui/album_card.dart';
import '../../ui/artist_card.dart';
import '../../ui/button_size.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/filter_chips.dart';
import '../../ui/ghost_button.dart';
import '../../ui/loading_state.dart';
import '../../ui/playlist_card.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';
import '../detail/detail_scaffold.dart';
import '../downloads/download_row_overlay.dart';
import 'liked_songs_view.dart';

/// Criterios de orden de los índices (`D-18`: recientes y alfabético como
/// mínimo).
///
/// `recentlyAdded` sólo lo ofrecen las playlists (M9 C7); va al final para no
/// mover los índices de los selectores de dos chips.
enum LibrarySort { recent, alphabetical, recentlyAdded }

const Map<LibrarySort, String> _sortLabels = <LibrarySort, String>{
  LibrarySort.recent: AppStrings.sortRecent,
  LibrarySort.alphabetical: AppStrings.sortAlphabetical,
  LibrarySort.recentlyAdded: AppStrings.sortRecentlyAdded,
};

const List<LibrarySort> _defaultSorts = <LibrarySort>[
  LibrarySort.recent,
  LibrarySort.alphabetical,
];

/// Orden local de las playlists (D-176). «Recent» es el orden del servidor
/// (`updated_at DESC`) y no se toca; nada de esto llama al servidor.
List<PlaylistSummary> sortedPlaylists(
  List<PlaylistSummary> playlists,
  LibrarySort sort,
) {
  final List<PlaylistSummary> sorted = List<PlaylistSummary>.of(playlists);
  switch (sort) {
    case LibrarySort.recent:
      break;
    case LibrarySort.recentlyAdded:
      sorted.sort(
        (PlaylistSummary a, PlaylistSummary b) =>
            b.createdAt.compareTo(a.createdAt),
      );
    case LibrarySort.alphabetical:
      sorted.sort(
        (PlaylistSummary a, PlaylistSummary b) =>
            a.name.toLowerCase().compareTo(b.name.toLowerCase()),
      );
  }
  return sorted;
}

/// Página de lista: fondo, márgenes y cabecera del prototipo.
class _ListPage extends StatelessWidget {
  const _ListPage({required this.title, required this.children});

  final String title;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        bottom: false,
        child: ListView(
          padding: const EdgeInsets.fromLTRB(
            pageSideGap,
            pageTopGap,
            pageSideGap,
            pageBottomGap,
          ),
          children: <Widget>[
            PageHeader(title: title),
            const SizedBox(height: 20),
            ...children,
          ],
        ),
      ),
    );
  }
}

/// Estado vacío de un índice, con acceso a Search.
class _IndexEmpty extends StatelessWidget {
  const _IndexEmpty({required this.icon, required this.title});

  final IconData icon;
  final String title;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: 36),
      child: EmptyState(
        icon: icon,
        title: title,
        shell: MeloraShell.mobile,
        actionLabel: AppStrings.libraryDiscover,
        onActionTap: () => context.go(Routes.search),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Índices (`D-18`).
// ---------------------------------------------------------------------------

/// Índice con chips de orden.
class _SortedIndex extends StatefulWidget {
  const _SortedIndex({
    required this.title,
    required this.builder,
    this.actions = const <Widget>[],
    this.sorts = _defaultSorts,
  });

  final String title;
  final List<Widget> Function(LibrarySort sort) builder;
  final List<Widget> actions;

  /// Criterios que ofrece el selector, en el orden de los chips.
  final List<LibrarySort> sorts;

  @override
  State<_SortedIndex> createState() => _SortedIndexState();
}

class _SortedIndexState extends State<_SortedIndex> {
  LibrarySort _sort = LibrarySort.recent;

  @override
  Widget build(BuildContext context) {
    return _ListPage(
      title: widget.title,
      children: <Widget>[
        FilterChips(
          labels: <String>[
            for (final LibrarySort s in widget.sorts) _sortLabels[s]!,
          ],
          selectedIndex: widget.sorts.indexOf(_sort),
          shell: MeloraShell.mobile,
          onSelected: (int index) =>
              setState(() => _sort = widget.sorts[index]),
        ),
        if (widget.actions.isNotEmpty) ...<Widget>[
          const SizedBox(height: 14),
          Row(
            children: <Widget>[
              for (int i = 0; i < widget.actions.length; i++) ...<Widget>[
                if (i > 0) const SizedBox(width: 10),
                Expanded(child: widget.actions[i]),
              ],
            ],
          ),
        ],
        const SizedBox(height: 18),
        ...widget.builder(_sort),
      ],
    );
  }
}

class LibraryPlaylistsScreen extends ConsumerStatefulWidget {
  const LibraryPlaylistsScreen({super.key});

  @override
  ConsumerState<LibraryPlaylistsScreen> createState() =>
      _LibraryPlaylistsScreenState();
}

class _LibraryPlaylistsScreenState
    extends ConsumerState<LibraryPlaylistsScreen> {
  @override
  void initState() {
    super.initState();
    // Recarga al abrir el índice (D-182); si falla, lo cargado se queda.
    Future<void>.microtask(() {
      if (mounted) {
        unawaited(ref.read(playlistsControllerProvider.notifier).reload());
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final PlaylistsState state = ref.watch(playlistsControllerProvider);
    final List<PlaylistSummary> playlists = state.playlists;

    return _SortedIndex(
      title: AppStrings.libraryPlaylists,
      sorts: const <LibrarySort>[
        LibrarySort.recent,
        LibrarySort.recentlyAdded,
        LibrarySort.alphabetical,
      ],
      actions: <Widget>[
        GhostButton(
          label: AppStrings.playlistCreate,
          size: ButtonSize.medium,
          shell: MeloraShell.mobile,
          onPressed: () => context.push(Routes.playlistNew),
        ),
        GhostButton(
          label: AppStrings.importSpotifyAction,
          size: ButtonSize.medium,
          shell: MeloraShell.mobile,
          onPressed: () => context.push(Routes.importSpotify),
        ),
      ],
      builder: (LibrarySort sort) {
        if (!state.hasLoaded) {
          return <Widget>[
            if (state.error != null)
              Padding(
                padding: const EdgeInsets.only(top: 36),
                child: ErrorState(
                  icon: Icons.queue_music_outlined,
                  title: AppStrings.playlistsLoadFailed,
                  shell: MeloraShell.mobile,
                  onRetry: () => unawaited(
                    ref.read(playlistsControllerProvider.notifier).reload(),
                  ),
                ),
              )
            else
              const LoadingState(),
          ];
        }
        if (playlists.isEmpty) {
          return const <Widget>[
            _IndexEmpty(
              icon: Icons.queue_music_outlined,
              title: AppStrings.playlistsEmpty,
            ),
          ];
        }
        return <Widget>[
          for (final PlaylistSummary playlist in sortedPlaylists(
            playlists,
            sort,
          ))
            PlaylistCard(
              title: playlist.name,
              subtitle: AppStrings.playlistTrackCountLabel(playlist.trackCount),
              gradientKey: mock_catalog.coverGradientForList(playlist.id),
              variant: PlaylistCardVariant.listItem,
              onTap: () => context.push(Routes.playlist(playlist.id)),
            ),
        ];
      },
    );
  }
}

/// Tarjeta de Library → Albums (§7.13): el del catálogo abre su página; el
/// externo, la página viva por `browse_id`, con el artista que dio el proveedor.
Widget _albumCard(BuildContext context, LibraryAlbumItem item) {
  return AlbumCard(
    title: item.title,
    subtitle: item.artistName ?? '',
    artworkId: item.artworkId,
    size: null,
    initialsFontSize: 28,
    compactText: true,
    onTap: () => context.push(libraryAlbumRoute(item)),
  );
}

/// Con `browse_id` (copia del servidor de un álbum de YouTube Music, o atajo
/// externo antiguo) abre la página externa; sin él, la del catálogo.
String libraryAlbumRoute(LibraryAlbumItem item) => switch (item) {
  CatalogLibraryAlbum(:final SavedAlbumEntry entry) => savedAlbumRoute(
    entry.album,
  ),
  ExternalLibraryAlbum(:final ExternalSavedAlbumEntry entry) =>
    Routes.albumPageFromBrowseId(entry.album.browseId),
};

/// La regla vive aquí para que Library y los atajos de Home no se separen.
String savedAlbumRoute(SavedAlbum album) {
  final String? browseId = album.browseId;
  return browseId != null
      ? Routes.albumPageFromBrowseId(browseId)
      : Routes.albumPage(album.id);
}

/// Tarjeta de Library → Artists (D-205): con `browse_id` abre la página viva de
/// YouTube Music; la externa sin pareja dice «Artist» en vez de contar álbumes.
Widget _artistCard(BuildContext context, LibraryArtistItem item) {
  final FollowedArtistEntry? catalog = item.catalogEntry;
  return ArtistCard(
    name: item.name,
    subtitle: catalog == null
        ? AppStrings.detailKindArtist
        : AppStrings.artistAlbumCount(catalog.albumCount),
    artworkId: item.artworkId,
    diameter: null,
    onTap: () => context.push(
      item.opensLivePage
          ? Routes.externalArtist(item.browseId!)
          : Routes.catalogArtist(item.catalogArtistId!),
    ),
  );
}

/// Etiquetas de la vista local de Albums, en el orden de [SavedAlbumsView].
const List<String> savedAlbumsViewLabels = <String>[
  AppStrings.sortRecent,
  AppStrings.sortAlphabetical,
  AppStrings.sortByArtist,
];

/// Álbumes guardados del usuario (M10 C10): todas las páginas de
/// `GET /me/library/albums`, releídas al abrir (D-195). Con la vista local
/// recordada en el dispositivo.
class LibraryAlbumsScreen extends ConsumerStatefulWidget {
  const LibraryAlbumsScreen({super.key});

  @override
  ConsumerState<LibraryAlbumsScreen> createState() =>
      _LibraryAlbumsScreenState();
}

class _LibraryAlbumsScreenState extends ConsumerState<LibraryAlbumsScreen> {
  @override
  void initState() {
    super.initState();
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

    return _ListPage(
      title: AppStrings.libraryAlbums,
      children: <Widget>[
        FilterChips(
          labels: savedAlbumsViewLabels,
          selectedIndex: view.index,
          shell: MeloraShell.mobile,
          onSelected: (int index) => ref
              .read(savedAlbumsViewProvider.notifier)
              .select(SavedAlbumsView.values[index]),
        ),
        const SizedBox(height: 18),
        if (!state.hasLoaded)
          if (state.error != null)
            Padding(
              padding: const EdgeInsets.only(top: 36),
              child: ErrorState(
                icon: Icons.album_outlined,
                title: AppStrings.albumsLoadFailed,
                shell: MeloraShell.mobile,
                onRetry: _reload,
              ),
            )
          else
            const LoadingState()
        else if (visible.isEmpty)
          const _IndexEmpty(
            icon: Icons.album_outlined,
            title: AppStrings.albumsEmpty,
          )
        else
          GridView.count(
            crossAxisCount: 2,
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            mainAxisSpacing: 12,
            crossAxisSpacing: 12,
            childAspectRatio: 0.78,
            children: <Widget>[
              for (final LibraryAlbumItem item in visible)
                _albumCard(context, item),
            ],
          ),
        if (state.hasLoaded && state.error != null)
          Align(
            alignment: Alignment.centerLeft,
            child: GhostButton(
              label: AppStrings.retry,
              size: ButtonSize.medium,
              shell: MeloraShell.mobile,
              onPressed: _reload,
            ),
          ),
      ],
    );
  }
}

/// Etiquetas de la vista local de Artists, en el orden de [FollowedArtistsView].
const List<String> followedArtistsViewLabels = <String>[
  AppStrings.sortRecent,
  AppStrings.sortAlphabetical,
];

/// Artistas seguidos del usuario (M10 C11): todas las páginas de
/// `GET /me/library/artists`, releídas al abrir (D-195). Cada tarjeta lleva el
/// nombre y «N albums» (D-193, sin oyentes mensuales). Con la vista local
/// recordada en el dispositivo.
class LibraryArtistsScreen extends ConsumerStatefulWidget {
  const LibraryArtistsScreen({super.key});

  @override
  ConsumerState<LibraryArtistsScreen> createState() =>
      _LibraryArtistsScreenState();
}

class _LibraryArtistsScreenState extends ConsumerState<LibraryArtistsScreen> {
  @override
  void initState() {
    super.initState();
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

    return _ListPage(
      title: AppStrings.libraryArtists,
      children: <Widget>[
        FilterChips(
          labels: followedArtistsViewLabels,
          selectedIndex: view.index,
          shell: MeloraShell.mobile,
          onSelected: (int index) => ref
              .read(followedArtistsViewProvider.notifier)
              .select(FollowedArtistsView.values[index]),
        ),
        const SizedBox(height: 18),
        if (!state.hasLoaded)
          if (state.error != null)
            Padding(
              padding: const EdgeInsets.only(top: 36),
              child: ErrorState(
                icon: Icons.person_outline,
                title: AppStrings.artistsLoadFailed,
                shell: MeloraShell.mobile,
                onRetry: _reload,
              ),
            )
          else
            const LoadingState()
        else if (visible.isEmpty)
          const _IndexEmpty(
            icon: Icons.person_outline,
            title: AppStrings.artistsEmpty,
          )
        else
          GridView.count(
            crossAxisCount: 3,
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            mainAxisSpacing: 16,
            crossAxisSpacing: 14,
            childAspectRatio: 0.66,
            children: <Widget>[
              for (final LibraryArtistItem item in visible)
                _artistCard(context, item),
            ],
          ),
        if (state.hasLoaded && state.error != null)
          Align(
            alignment: Alignment.centerLeft,
            child: GhostButton(
              label: AppStrings.retry,
              size: ButtonSize.medium,
              shell: MeloraShell.mobile,
              onPressed: _reload,
            ),
          ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Liked songs e History (plantilla `isList` del prototipo).
// ---------------------------------------------------------------------------

/// Fila de una lista: segunda línea "artista · álbum", como en el prototipo
/// (`showAlbum: true`, M:L1130).
Widget _row(
  BuildContext context,
  WidgetRef ref,
  TrackListItem item, {
  PlaybackContext playbackContext = PlaybackContext.other,
}) {
  final Track track = item.track;
  final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
  return TrackRow(
    item: item,
    isNowPlaying: playback.currentTrackId == track.id,
    isPlaying: playback.isPlayingTrackId(track.id),
    subtitle: track.albumName == null || track.albumName == track.title
        ? track.artistName
        : track.artistAndAlbumLabel,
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
    onLongPress: () => showTrackActionSheet(
      context,
      ref,
      item,
      playbackContext: playbackContext,
    ),
  );
}

/// Liked songs (M:L1189-1193).
///
/// `D-38`: se puede dar like a una canción **sin audio descargado**. Esas
/// filas no se esconden: salen con su estado y su botón de descarga, que es la
/// forma de marcarlas como pendientes.
class LikedSongsScreen extends ConsumerWidget {
  const LikedSongsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return _ListPage(
      title: AppStrings.libraryLikedSongs,
      children: <Widget>[
        const Align(
          alignment: Alignment.centerLeft,
          child: DotBadge(
            label: AppStrings.likedSongsPrivateBadge,
            color: AppColors.pinkLight,
          ),
        ),
        const SizedBox(height: 20),
        LikedSongsView(
          shell: MeloraShell.mobile,
          empty: EmptyState(
            icon: Icons.favorite_border_rounded,
            title: AppStrings.likedSongsEmpty,
            message: AppStrings.likedSongsEmptySub,
            shell: MeloraShell.mobile,
            actionLabel: AppStrings.libraryDiscover,
            onActionTap: () => context.go(Routes.home),
          ),
          rowsBuilder: (List<TrackListItem> items) => Column(
            children: <Widget>[
              for (final TrackListItem item in items)
                _row(
                  context,
                  ref,
                  item,
                  playbackContext: likedSongsPlaybackContext,
                ),
            ],
          ),
        ),
      ],
    );
  }
}

/// History (M:L1194-1201): agrupado en Today, Yesterday y Earlier this week.
class HistoryScreen extends ConsumerStatefulWidget {
  const HistoryScreen({super.key});

  @override
  ConsumerState<HistoryScreen> createState() => _HistoryScreenState();
}

class _HistoryScreenState extends ConsumerState<HistoryScreen> {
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
    final List<HistoryGroup> groups = groupHistoryByLocalDay(
      watchHistoryDownloadOverlay(ref, history.entries),
      now: DateTime.now(),
    );
    final bool isFirstLoad = history.entries.isEmpty && !history.hasLoaded;

    return _ListPage(
      title: AppStrings.libraryHistory,
      children: <Widget>[
        const Align(
          alignment: Alignment.centerLeft,
          child: DotBadge(
            label: AppStrings.likedSongsPrivateBadge,
            color: AppColors.violetLight,
          ),
        ),
        const SizedBox(height: 20),
        if (history.entries.isEmpty && history.error != null)
          Padding(
            padding: const EdgeInsets.only(top: 36),
            child: ErrorState(
              icon: Icons.cloud_off,
              title: AppStrings.historyLoadError,
              shell: MeloraShell.mobile,
              onRetry: () =>
                  ref.read(historyControllerProvider.notifier).reload(),
            ),
          )
        else if (isFirstLoad)
          const LoadingState(lineCount: 7)
        else if (groups.isEmpty)
          const Padding(
            padding: EdgeInsets.only(top: 36),
            child: EmptyState(
              icon: Icons.history_rounded,
              title: AppStrings.historyEmpty,
              shell: MeloraShell.mobile,
            ),
          )
        else ...<Widget>[
          for (final HistoryGroup group in groups)
            Padding(
              padding: const EdgeInsets.only(bottom: 16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    historyGroupLabel(group).toUpperCase(),
                    style: AppTypography.stateOverline,
                  ),
                  const SizedBox(height: 6),
                  for (final entry in group.entries)
                    _row(
                      context,
                      ref,
                      entry.item,
                      playbackContext: PlaybackContext.other,
                    ),
                ],
              ),
            ),
          if (history.hasMore)
            GhostButton(
              // Si la última página falló, el mismo botón es el reintento.
              label: history.error == null
                  ? AppStrings.historyLoadMore
                  : AppStrings.retry,
              size: ButtonSize.medium,
              shell: MeloraShell.mobile,
              onPressed: history.isLoading
                  ? null
                  : () =>
                        ref.read(historyControllerProvider.notifier).loadMore(),
            ),
        ],
      ],
    );
  }
}

/// Cabecera de un grupo del historial; la comparten móvil y escritorio.
String historyGroupLabel(HistoryGroup group) => switch (group.kind) {
  HistoryGroupKind.today => AppStrings.historyToday,
  HistoryGroupKind.yesterday => AppStrings.historyYesterday,
  HistoryGroupKind.earlierThisWeek => AppStrings.historyEarlier,
  HistoryGroupKind.date => AppStrings.historyDateLabel(group.day),
};
