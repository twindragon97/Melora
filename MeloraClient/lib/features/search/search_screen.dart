/// Búsqueda del móvil, copiada del prototipo (M:L220-284).
///
/// En reposo: título, caja de búsqueda con su anillo, chips, "Recent searches"
/// con el icono circular y la rejilla "Browse" de tiles de degradado. Con
/// texto: "On your server" en verde y "Not on your server yet" en gris con su
/// explicación.
///
/// El reparto y el estado de cada fila los calcula `CatalogController`, que ya
/// proyecta la disponibilidad por usuario (`D-83`): una descarga ajena aparece
/// como no disponible y sin progreso. **Esta pantalla no deriva estado.**
///
/// `D-30`: si lo que se pega es una URL de playlist de Spotify, en vez de
/// buscar se ofrece importarla.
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
import '../../state/session_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/album_card.dart';
import '../../ui/artist_card.dart';
import '../../ui/button_size.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/filter_chips.dart';
import '../../ui/loading_state.dart';
import '../../ui/primary_button.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';
import '../common/page_layout.dart';
import '../detail/detail_scaffold.dart';

const List<String> _filterLabels = <String>[
  AppStrings.searchFilterAll,
  AppStrings.searchFilterSongs,
  AppStrings.searchFilterArtists,
  AppStrings.searchFilterAlbums,
];

/// Degradado de cada tile de Browse, por orden, como en el prototipo
/// (M:L1450: Rock, Metal, Classics, Live, Acoustic, Your mix).
const List<String> _browseGradients = <String>[
  'thunder',
  'puppets',
  'zep',
  'night',
  'gnr',
  'mix',
];

class SearchScreen extends ConsumerStatefulWidget {
  const SearchScreen({super.key});

  @override
  ConsumerState<SearchScreen> createState() => _SearchScreenState();
}

class _SearchScreenState extends ConsumerState<SearchScreen> {
  final TextEditingController _query = TextEditingController();
  int _filter = 0;

  @override
  void dispose() {
    _query.dispose();
    super.dispose();
  }

  void _search(String value) {
    _query.text = value;
    _query.selection = TextSelection.collapsed(offset: value.length);
    setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    final SectionLoadState loadState = ref
        .watch(uiFlagsControllerProvider)
        .searchState;
    final String query = _query.text.trim();
    final bool isSpotifyUrl =
        query.isNotEmpty &&
        ref
            .read(catalogControllerProvider.notifier)
            .isSpotifyPlaylistUrl(query);

    final Widget body = switch (loadState) {
      SectionLoadState.loading => const Padding(
        padding: EdgeInsets.all(pageSideGap),
        child: LoadingState(lineCount: 6),
      ),
      SectionLoadState.error => ErrorState(
        icon: Icons.search_off_rounded,
        title: AppStrings.searchError,
        shell: MeloraShell.mobile,
        onRetry: () => ref
            .read(uiFlagsControllerProvider.notifier)
            .setSearchState(SectionLoadState.normal),
      ),
      SectionLoadState.empty => const EmptyState(
        icon: Icons.search_rounded,
        title: AppStrings.searchNoResults,
        shell: MeloraShell.mobile,
      ),
      SectionLoadState.normal =>
        isSpotifyUrl
            ? const _SpotifyUrlDetected()
            : query.isEmpty
            ? _Idle(onSearch: _search)
            : _Results(query: query, filter: _filter),
    };

    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        bottom: false,
        child: ListView(
          padding: const EdgeInsets.only(
            top: pageTopGap,
            bottom: pageBottomGap,
          ),
          children: <Widget>[
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    AppStrings.searchTitle,
                    style: AppTypography.screenTitle(MeloraShell.mobile),
                  ),
                  const SizedBox(height: 14),
                  _SearchBox(
                    controller: _query,
                    onChanged: (_) => setState(() {}),
                    onClear: () => _search(''),
                  ),
                  const SizedBox(height: 14),
                  FilterChips(
                    labels: _filterLabels,
                    selectedIndex: _filter,
                    shell: MeloraShell.mobile,
                    onSelected: (int index) => setState(() => _filter = index),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 22),
            body,
          ],
        ),
      ),
    );
  }
}

/// Caja de búsqueda (M:L224-230): 52 px, radio 16, borde azul, un anillo a la
/// izquierda y un botón redondo para borrar cuando hay texto.
class _SearchBox extends StatelessWidget {
  const _SearchBox({
    required this.controller,
    required this.onChanged,
    required this.onClear,
  });

  final TextEditingController controller;
  final ValueChanged<String> onChanged;
  final VoidCallback onClear;

  @override
  Widget build(BuildContext context) {
    return Container(
      constraints: const BoxConstraints(minHeight: 52),
      padding: const EdgeInsets.only(left: 16, right: 9),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: AppColors.tint(AppColors.blue, 0.4)),
      ),
      child: Row(
        children: <Widget>[
          Container(
            width: 14,
            height: 14,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              border: Border.all(color: AppColors.blueLight, width: 2),
            ),
          ),
          const SizedBox(width: 11),
          Expanded(
            child: TextField(
              controller: controller,
              onChanged: onChanged,
              cursorColor: AppColors.blue,
              style: AppTypography.listTitle,
              decoration: InputDecoration(
                isCollapsed: true,
                border: InputBorder.none,
                hintText: AppStrings.searchHint,
                hintStyle: AppTypography.listTitle.copyWith(
                  color: AppColors.textFaint,
                ),
              ),
            ),
          ),
          if (controller.text.isNotEmpty)
            GestureDetector(
              onTap: onClear,
              child: Container(
                width: 34,
                height: 34,
                alignment: Alignment.center,
                decoration: const BoxDecoration(
                  color: AppColors.ghostFillStrong,
                  shape: BoxShape.circle,
                ),
                child: const Icon(
                  Icons.close_rounded,
                  size: 16,
                  color: AppColors.textSecondary,
                ),
              ),
            ),
        ],
      ),
    );
  }
}

/// Reposo (M:L238-258): búsquedas recientes y Browse.
class _Idle extends StatelessWidget {
  const _Idle({required this.onSearch});

  final ValueChanged<String> onSearch;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const SectionHeader(title: AppStrings.searchRecent, small: true),
          const SizedBox(height: 4),
          for (final String query in mock_catalog.recentSearchQueries)
            GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: () => onSearch(query),
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 46),
                child: Row(
                  children: <Widget>[
                    Container(
                      width: 30,
                      height: 30,
                      decoration: const BoxDecoration(
                        color: AppColors.ghostFill,
                        shape: BoxShape.circle,
                      ),
                      child: const Icon(
                        Icons.history_rounded,
                        size: 15,
                        color: AppColors.textMuted,
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Text(
                        query,
                        style: AppTypography.listTitle.copyWith(
                          color: AppColors.textSecondary,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          const SizedBox(height: 22),
          const SectionHeader(title: AppStrings.searchBrowse, small: true),
          const SizedBox(height: 12),
          GridView.count(
            crossAxisCount: 2,
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            mainAxisSpacing: 11,
            crossAxisSpacing: 11,
            childAspectRatio: 2.0,
            children: <Widget>[
              for (int i = 0; i < mock_catalog.browseTiles.length; i++)
                _BrowseTile(
                  tile: mock_catalog.browseTiles[i],
                  gradientKey: _browseGradients[i % _browseGradients.length],
                ),
            ],
          ),
        ],
      ),
    );
  }
}

/// Tile de Browse (M:L253): 86 px de alto, degradado, nombre abajo a la
/// izquierda.
class _BrowseTile extends StatelessWidget {
  const _BrowseTile({required this.tile, required this.gradientKey});

  final BrowseTile tile;
  final String gradientKey;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: () => context.push(Routes.playlist(tile.id)),
      child: Container(
        padding: const EdgeInsets.all(13),
        alignment: Alignment.bottomLeft,
        decoration: BoxDecoration(
          gradient: AppGradients.cover(gradientKey),
          borderRadius: BorderRadius.circular(16),
        ),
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

/// Resultados (M:L260-282).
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
        shell: MeloraShell.mobile,
      );
    }

    Widget row(TrackListItem item) => TrackRow(
      item: item,
      isNowPlaying: item.track.id == playback.currentTrackId,
      subtitle: '${item.track.artistName} · ${item.track.albumName}',
      onTap: () => handleTrackAction(context, ref, item, TrackAction.play),
      onAction: (TrackAction action) =>
          handleTrackAction(context, ref, item, action),
      onLongPress: () => showTrackActionSheet(context, ref, item),
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        if (artists.isNotEmpty) ...<Widget>[
          const Padding(
            padding: EdgeInsets.symmetric(horizontal: pageSideGap),
            child: SectionHeader(title: AppStrings.searchArtists, small: true),
          ),
          const SizedBox(height: 12),
          Rail(
            children: <Widget>[
              for (final Artist artist in artists)
                ArtistCard(
                  name: artist.name,
                  artwork: catalog.artworkOf(artist.artworkId),
                  onTap: () => context.push(Routes.artist(artist.id)),
                ),
            ],
          ),
          const SizedBox(height: 22),
        ],
        if (albums.isNotEmpty) ...<Widget>[
          const Padding(
            padding: EdgeInsets.symmetric(horizontal: pageSideGap),
            child: SectionHeader(title: AppStrings.searchAlbums, small: true),
          ),
          const SizedBox(height: 12),
          Rail(
            children: <Widget>[
              for (final Album album in albums)
                AlbumCard(
                  title: album.title,
                  subtitle: album.artistName,
                  artwork: catalog.artworkOf(album.artworkId),
                  size: 126,
                  initialsFontSize: 28,
                  onTap: () => context.push(Routes.album(album.id)),
                ),
            ],
          ),
          const SizedBox(height: 22),
        ],
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              if (results.onYourServer.isNotEmpty) ...<Widget>[
                const _ResultHeader(
                  label: AppStrings.searchOnYourServer,
                  color: AppColors.success,
                ),
                const SizedBox(height: 4),
                for (final TrackListItem item in results.onYourServer)
                  row(item),
                const SizedBox(height: 24),
              ],
              if (results.notOnYourServerYet.isNotEmpty) ...<Widget>[
                const _ResultHeader(
                  label: AppStrings.searchNotOnYourServerYet,
                  color: AppColors.textMuted,
                  dotColor: AppColors.textFaint,
                ),
                const SizedBox(height: 2),
                const Text(
                  AppStrings.searchNotOnServerSub,
                  style: AppTypography.caption,
                ),
                const SizedBox(height: 6),
                for (final TrackListItem item in results.notOnYourServerYet)
                  row(item),
              ],
            ],
          ),
        ),
      ],
    );
  }
}

/// Rótulo de una sección de resultados: punto y texto en mayúsculas del color
/// de la sección (M:L263-266).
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
        const SizedBox(width: 8),
        Text(
          label.toUpperCase(),
          style: AppTypography.stateOverline.copyWith(color: color),
        ),
      ],
    );
  }
}

/// `D-30`: pegar una URL de playlist de Spotify **no lanza una búsqueda**:
/// ofrece importarla, que es lo que el usuario quiere de verdad.
class _SpotifyUrlDetected extends StatelessWidget {
  const _SpotifyUrlDetected();

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
      child: Container(
        padding: const EdgeInsets.all(20),
        decoration: BoxDecoration(
          gradient: AppGradients.lastFmCard,
          borderRadius: BorderRadius.circular(22),
          border: Border.all(color: const Color(0x14FFFFFF)),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            const Text(
              AppStrings.searchSpotifyUrlDetected,
              style: AppTypography.body,
            ),
            const SizedBox(height: 16),
            PrimaryButton(
              label: AppStrings.importSpotifyAction,
              size: ButtonSize.medium,
              cyan: true,
              shell: MeloraShell.mobile,
              onPressed: () => context.push(Routes.importSpotify),
            ),
          ],
        ),
      ),
    );
  }
}
