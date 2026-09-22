/// Búsqueda de escritorio, copiada del prototipo (D:L224-341).
///
/// La caja de texto vive en la barra de título del shell; esta pantalla lee
/// lo escrito de `searchQueryControllerProvider`. En reposo: chips, búsquedas
/// recientes y Browse lado a lado. Con texto: "Results for …", artistas y
/// álbumes (que el prototipo no dibuja, pero sus chips "Artists" y "Albums"
/// prometen), y las pistas repartidas entre "On your server" y "Not on your
/// server yet".
///
/// El reparto y el estado de cada fila los calcula `CatalogController`, que
/// ya proyecta la disponibilidad por usuario (`D-83`). `D-30`: una URL de
/// playlist de Spotify no se busca, se ofrece importarla.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/album.dart';
import '../../domain/artist.dart';
import '../../domain/library.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../state/catalog_controller.dart';
import '../../state/library_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/search_query_controller.dart';
import '../../state/session_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/filter_chips.dart';
import '../../ui/hoverable.dart';
import '../../ui/loading_state.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_table_row.dart';
import '../common/desktop_page.dart';
import '../detail/desktop_track_menu.dart';
import '../detail/detail_scaffold.dart' show handleTrackAction;

const List<String> _filterLabels = <String>[
  AppStrings.searchFilterAll,
  AppStrings.searchFilterSongs,
  AppStrings.searchFilterArtists,
  AppStrings.searchFilterAlbums,
];

/// Degradados de Browse en el orden del prototipo (D:L1136).
const List<String> _browseGradients = <String>[
  'thunder',
  'puppets',
  'zep',
  'night',
  'gnr',
  'mix',
];

class DesktopSearchScreen extends ConsumerStatefulWidget {
  const DesktopSearchScreen({super.key});

  @override
  ConsumerState<DesktopSearchScreen> createState() =>
      _DesktopSearchScreenState();
}

class _DesktopSearchScreenState extends ConsumerState<DesktopSearchScreen> {
  int _filter = 0;

  @override
  Widget build(BuildContext context) {
    final String query = ref.watch(searchQueryControllerProvider).trim();
    final SectionLoadState loadState = ref
        .watch(uiFlagsControllerProvider)
        .searchState;
    final bool isSpotifyUrl =
        query.isNotEmpty &&
        ref
            .read(catalogControllerProvider.notifier)
            .isSpotifyPlaylistUrl(query);

    final Widget body = switch (loadState) {
      SectionLoadState.loading => const LoadingState(lineCount: 6),
      SectionLoadState.error => ErrorState(
        icon: Icons.search_off_rounded,
        title: AppStrings.searchError,
        shell: MeloraShell.desktop,
        onRetry: () => ref
            .read(uiFlagsControllerProvider.notifier)
            .setSearchState(SectionLoadState.normal),
      ),
      SectionLoadState.empty => const EmptyState(
        icon: Icons.search_rounded,
        title: AppStrings.searchNoResults,
        shell: MeloraShell.desktop,
      ),
      SectionLoadState.normal =>
        isSpotifyUrl
            ? const _SpotifyUrlDetected()
            : query.isEmpty
            ? const _Idle()
            : _Results(query: query, filter: _filter),
    };

    return DesktopPage(
      gap: 24,
      children: <Widget>[
        Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Text(
              query.isEmpty || isSpotifyUrl
                  ? AppStrings.searchTitle
                  : AppStrings.searchResultsFor(query),
              style: AppTypography.desktopPageTitle.copyWith(
                fontSize: 28,
                letterSpacing: -1,
              ),
            ),
            const SizedBox(height: 14),
            FilterChips(
              labels: _filterLabels,
              selectedIndex: _filter,
              shell: MeloraShell.desktop,
              onSelected: (int index) => setState(() => _filter = index),
            ),
          ],
        ),
        body,
      ],
    );
  }
}

/// Reposo (D:L235-256): búsquedas recientes y Browse, lado a lado.
class _Idle extends ConsumerWidget {
  const _Idle();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Expanded(
          flex: 100,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              const _SmallHeading(AppStrings.searchRecent),
              const SizedBox(height: 10),
              for (final String query in mock_catalog.recentSearchQueries)
                _RecentSearch(
                  query: query,
                  onTap: () => ref
                      .read(searchQueryControllerProvider.notifier)
                      .set(query),
                ),
            ],
          ),
        ),
        const SizedBox(width: 28),
        Expanded(
          flex: 150,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              const _SmallHeading(AppStrings.searchBrowse),
              const SizedBox(height: 12),
              DesktopGrid(
                minTileWidth: 150,
                gap: 12,
                children: <Widget>[
                  for (int i = 0; i < mock_catalog.browseTiles.length; i++)
                    _BrowseTile(
                      tile: mock_catalog.browseTiles[i],
                      gradientKey:
                          _browseGradients[i % _browseGradients.length],
                    ),
                ],
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _SmallHeading extends StatelessWidget {
  const _SmallHeading(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Text(
      text,
      style: AppTypography.sectionTitleSmall.copyWith(
        fontSize: 14,
        letterSpacing: 0.2,
      ),
    );
  }
}

class _RecentSearch extends StatelessWidget {
  const _RecentSearch({required this.query, required this.onTap});

  final String query;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => Container(
        constraints: const BoxConstraints(minHeight: 44),
        padding: const EdgeInsets.symmetric(horizontal: 10),
        decoration: BoxDecoration(
          color: hovered ? const Color(0x0DFFFFFF) : null,
          borderRadius: BorderRadius.circular(10),
        ),
        child: Row(
          children: <Widget>[
            Container(
              width: 28,
              height: 28,
              decoration: const BoxDecoration(
                color: Color(0x0FFFFFFF),
                shape: BoxShape.circle,
              ),
              child: const Icon(
                Icons.history_rounded,
                size: 14,
                color: AppColors.textMuted,
              ),
            ),
            const SizedBox(width: 11),
            Expanded(
              child: Text(
                query,
                style: AppTypography.listTitle.copyWith(
                  fontSize: 13.5,
                  color: AppColors.textSecondary,
                ),
              ),
            ),
            const Icon(
              Icons.chevron_right_rounded,
              size: 18,
              color: Color(0xFF4E5372),
            ),
          ],
        ),
      ),
    );
  }
}

/// Tile de Browse (D:L250): 98 px, radio 13, nombre abajo a la izquierda.
class _BrowseTile extends StatelessWidget {
  const _BrowseTile({required this.tile, required this.gradientKey});

  final BrowseTile tile;
  final String gradientKey;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: () => context.go(Routes.playlist(tile.id)),
      builder: (bool hovered) => Container(
        height: 98,
        padding: const EdgeInsets.all(13),
        alignment: Alignment.bottomLeft,
        decoration: BoxDecoration(
          gradient: AppGradients.cover(gradientKey),
          borderRadius: BorderRadius.circular(13),
        ),
        foregroundDecoration: hovered
            ? BoxDecoration(
                color: const Color(0x1AFFFFFF),
                borderRadius: BorderRadius.circular(13),
              )
            : null,
        child: Text(
          tile.title,
          style: AppTypography.mixTitle.copyWith(
            fontSize: 15,
            letterSpacing: -0.3,
          ),
        ),
      ),
    );
  }
}

/// Resultados (D:L258-338), filtrados por el chip elegido.
class _Results extends ConsumerWidget {
  const _Results({required this.query, required this.filter});

  final String query;

  /// Índice del chip: 0 All, 1 Songs, 2 Artists, 3 Albums.
  final int filter;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    ref.watch(catalogControllerProvider);
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );

    final bool showSongs = filter == 0 || filter == 1;
    final bool showArtists = filter == 0 || filter == 2;
    final bool showAlbums = filter == 0 || filter == 3;

    final CatalogSearchResults results = showSongs
        ? catalog.searchTracks(
            query,
            viewerUserId: session.user?.id ?? '',
            viewerPermissions: session.permissions.isEmpty
                ? rolePermissions[Role.listener]!
                : session.permissions,
            likedTrackIds: ref.watch(libraryControllerProvider).likedTrackIds,
            nowPlayingTrackId: playback.currentTrackId,
            nowPlayingState: playback.playbackState,
          )
        : CatalogSearchResults(
            query: query,
            onYourServer: const <TrackListItem>[],
            notOnYourServerYet: const <TrackListItem>[],
          );
    final List<Artist> artists = showArtists
        ? catalog.searchArtists(query)
        : const <Artist>[];
    final List<Album> albums = showAlbums
        ? catalog.searchAlbums(query)
        : const <Album>[];

    if (results.onYourServer.isEmpty &&
        results.notOnYourServerYet.isEmpty &&
        artists.isEmpty &&
        albums.isEmpty) {
      return const EmptyState(
        icon: Icons.search_off_rounded,
        title: AppStrings.searchNoResults,
        shell: MeloraShell.desktop,
      );
    }

    Widget row(TrackListItem item) => Padding(
      padding: const EdgeInsets.only(bottom: 2),
      child: TrackTableRow(
        index: 0,
        showIndex: false,
        item: item,
        isNowPlaying: item.track.id == playback.currentTrackId,
        onTap: () => handleTrackAction(context, ref, item, TrackAction.play),
        onAction: (TrackAction action) =>
            handleTrackAction(context, ref, item, action),
        onContextMenu: (Offset position) =>
            showDesktopTrackMenu(context, ref, item, position),
      ),
    );

    final List<Widget> blocks = <Widget>[
      if (artists.isNotEmpty)
        _Block(
          title: AppStrings.searchArtists,
          child: Wrap(
            spacing: 18,
            runSpacing: 18,
            children: <Widget>[
              for (final Artist artist in artists)
                _ArtistTile(
                  name: artist.name,
                  artworkId: artist.artworkId,
                  onTap: () => context.go(Routes.artist(artist.id)),
                ),
            ],
          ),
        ),
      if (albums.isNotEmpty)
        _Block(
          title: AppStrings.searchAlbums,
          child: DesktopGrid(
            minTileWidth: 160,
            gap: 16,
            children: <Widget>[
              for (final Album album in albums)
                _AlbumTile(
                  album: album,
                  onTap: () => context.go(Routes.album(album.id)),
                ),
            ],
          ),
        ),
      if (results.onYourServer.isNotEmpty)
        Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            const _ResultHeader(
              label: AppStrings.searchOnYourServer,
              color: AppColors.success,
            ),
            const SizedBox(height: 10),
            for (final TrackListItem item in results.onYourServer) row(item),
          ],
        ),
      if (results.notOnYourServerYet.isNotEmpty)
        Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            const _ResultHeader(
              label: AppStrings.searchNotOnYourServerYet,
              color: AppColors.textMuted,
              dotColor: AppColors.textFaint,
            ),
            const SizedBox(height: 10),
            ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 640),
              child: Text(
                AppStrings.searchNotOnServerSub,
                style: AppTypography.caption.copyWith(
                  color: AppColors.textFaint,
                  height: 1.55,
                ),
              ),
            ),
            const SizedBox(height: 10),
            for (final TrackListItem item in results.notOnYourServerYet)
              row(item),
          ],
        ),
    ];

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        for (int i = 0; i < blocks.length; i++) ...<Widget>[
          if (i != 0) const SizedBox(height: 26),
          blocks[i],
        ],
      ],
    );
  }
}

class _Block extends StatelessWidget {
  const _Block({required this.title, required this.child});

  final String title;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        DesktopSectionTitle(title: title),
        const SizedBox(height: 14),
        child,
      ],
    );
  }
}

/// Artista en círculo de 108 px (D:L529-533).
class _ArtistTile extends ConsumerWidget {
  const _ArtistTile({
    required this.name,
    required this.artworkId,
    required this.onTap,
  });

  final String name;
  final String artworkId;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => SizedBox(
        width: 108,
        child: Column(
          children: <Widget>[
            Opacity(
              opacity: hovered ? 0.88 : 1,
              child: ArtworkImage(
                artwork: ref
                    .read(catalogControllerProvider.notifier)
                    .artworkOf(artworkId),
                fallbackText: name,
                size: 108,
                circle: true,
                initialsFontSize: 26,
              ),
            ),
            const SizedBox(height: 10),
            Text(
              name,
              textAlign: TextAlign.center,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: AppTypography.listTitle.copyWith(
                fontSize: 12.5,
                color: AppColors.textSecondary,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Álbum en rejilla de 160 px (D:L514-519).
class _AlbumTile extends ConsumerWidget {
  const _AlbumTile({required this.album, required this.onTap});

  final Album album;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) =>
                Opacity(
                  opacity: hovered ? 0.88 : 1,
                  child: ArtworkImage(
                    artwork: ref
                        .read(catalogControllerProvider.notifier)
                        .artworkOf(album.artworkId),
                    fallbackText: album.title,
                    size: constraints.maxWidth,
                    radius: BorderRadius.circular(13),
                    initialsFontSize: 30,
                  ),
                ),
          ),
          const SizedBox(height: 9),
          Text(
            album.title,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: AppTypography.cardTitle.copyWith(fontSize: 13),
          ),
          const SizedBox(height: 2),
          Text(
            album.artistName,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: AppTypography.caption.copyWith(fontSize: 11.5),
          ),
        ],
      ),
    );
  }
}

/// Rótulo de una sección de resultados (D:L260-263).
class _ResultHeader extends StatelessWidget {
  const _ResultHeader({
    required this.label,
    required this.color,
    this.dotColor,
  });

  final String label;
  final Color color;
  final Color? dotColor;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: <Widget>[
        Container(
          width: 6,
          height: 6,
          decoration: BoxDecoration(
            color: dotColor ?? color,
            shape: BoxShape.circle,
          ),
        ),
        const SizedBox(width: 9),
        Text(
          label.toUpperCase(),
          style: AppTypography.overline.copyWith(color: color),
        ),
      ],
    );
  }
}

/// `D-30`: pegar una URL de playlist de Spotify no lanza una búsqueda.
class _SpotifyUrlDetected extends StatelessWidget {
  const _SpotifyUrlDetected();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(22),
      decoration: BoxDecoration(
        gradient: AppGradients.lastFmCard,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: const Color(0x14FFFFFF)),
      ),
      child: Row(
        children: <Widget>[
          const Expanded(
            child: Text(
              AppStrings.searchSpotifyUrlDetected,
              style: AppTypography.body,
            ),
          ),
          const SizedBox(width: 24),
          Hoverable(
            onTap: () => context.go(Routes.importSpotify),
            builder: (bool hovered) => Container(
              height: 44,
              padding: const EdgeInsets.symmetric(horizontal: 20),
              alignment: Alignment.center,
              decoration: BoxDecoration(
                gradient: AppGradients.ctaCyan,
                borderRadius: BorderRadius.circular(12),
              ),
              foregroundDecoration: hovered
                  ? BoxDecoration(
                      color: const Color(0x1AFFFFFF),
                      borderRadius: BorderRadius.circular(12),
                    )
                  : null,
              child: Text(
                AppStrings.importSpotifyAction,
                style: AppTypography.button.copyWith(
                  fontSize: 13.5,
                  color: Colors.white,
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
