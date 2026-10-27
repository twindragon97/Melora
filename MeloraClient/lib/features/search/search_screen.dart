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

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../data/api/external_page_repository.dart' show ExternalGenre;
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/catalog_responses.dart';
import '../../data/api/recent_searches_repository.dart' show RecentSearch;
import '../../data/api/search_responses.dart';
import '../../domain/library.dart';
import '../../domain/playback_context.dart';
import '../../domain/track_list.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../state/catalog_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/recent_searches_controller.dart';
import '../../state/search_controller.dart';
import '../../state/server_catalog_controller.dart'
    show trackListItemFromResponse;
import '../../ui/accessible_label.dart';
import '../../ui/button_size.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/filter_chips.dart';
import '../../ui/loading_state.dart';
import '../../ui/primary_button.dart';
import '../../ui/search_entity_rows.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';
import '../common/page_layout.dart';
import '../detail/detail_scaffold.dart';
import '../downloads/download_row_overlay.dart';
import 'external_track_item.dart';

const List<String> _filterLabels = <String>[
  AppStrings.searchFilterAll,
  AppStrings.searchFilterSongs,
  AppStrings.searchFilterArtists,
  AppStrings.searchFilterAlbums,
];

/// Degradado de cada tile de Browse, por orden, como en el prototipo
/// (M:L1450; D-151.2 deja solo Rock, Metal y Classics).
const List<String> _browseGradients = <String>['thunder', 'puppets', 'zep'];

class SearchScreen extends ConsumerStatefulWidget {
  const SearchScreen({super.key});

  @override
  ConsumerState<SearchScreen> createState() => _SearchScreenState();
}

class _SearchScreenState extends ConsumerState<SearchScreen> {
  final TextEditingController _query = TextEditingController();

  @override
  void dispose() {
    _query.dispose();
    super.dispose();
  }

  /// D-30: una URL de playlist de Spotify no se busca, se ofrece importarla.
  bool get _isSpotifyUrl {
    final String text = _query.text.trim();
    return text.isNotEmpty &&
        ref.read(catalogControllerProvider.notifier).isSpotifyPlaylistUrl(text);
  }

  void _onQueryChanged() {
    ref
        .read(searchControllerProvider.notifier)
        .setQuery(_isSpotifyUrl ? '' : _query.text);
    setState(() {});
  }

  void _search(String value) {
    _query.text = value;
    _query.selection = TextSelection.collapsed(offset: value.length);
    _onQueryChanged();
  }

  @override
  Widget build(BuildContext context) {
    final SearchType type = ref.watch(
      searchControllerProvider.select((SearchState state) => state.type),
    );
    final String query = _query.text.trim();

    final Widget body = _isSpotifyUrl
        ? const _SpotifyUrlDetected()
        : query.isEmpty
        ? _Idle(onSearch: _search)
        : const _Results();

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
                    onChanged: (_) => _onQueryChanged(),
                    onSubmitted: (_) => ref
                        .read(recentSearchesControllerProvider.notifier)
                        .submitCurrentSearch(),
                    onClear: () => _search(''),
                  ),
                  const SizedBox(height: 14),
                  FilterChips(
                    labels: _filterLabels,
                    selectedIndex: type.index,
                    shell: MeloraShell.mobile,
                    onSelected: (int index) => ref
                        .read(searchControllerProvider.notifier)
                        .setType(SearchType.values[index]),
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
    required this.onSubmitted,
    required this.onClear,
  });

  final TextEditingController controller;
  final ValueChanged<String> onChanged;
  final ValueChanged<String> onSubmitted;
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
              onSubmitted: onSubmitted,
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
class _Idle extends ConsumerWidget {
  const _Idle({required this.onSearch});

  final ValueChanged<String> onSearch;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final List<RecentSearch> recent = ref.watch(
      recentSearchesControllerProvider.select(
        (RecentSearchesState state) => state.items,
      ),
    );
    final RecentSearchesController recentController = ref.read(
      recentSearchesControllerProvider.notifier,
    );
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          if (recent.isNotEmpty) ...<Widget>[
            SectionHeader(
              title: AppStrings.searchRecent,
              small: true,
              actionLabel: AppStrings.searchRecentClear,
              onActionTap: recentController.clear,
            ),
            const SizedBox(height: 4),
            for (final RecentSearch search in recent)
              GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: () => onSearch(search.query),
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
                          search.query,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: AppTypography.listTitle.copyWith(
                            color: AppColors.textSecondary,
                          ),
                        ),
                      ),
                      AccessibleLabel(
                        label: AppStrings.searchRecentRemove(search.query),
                        child: GestureDetector(
                          behavior: HitTestBehavior.opaque,
                          onTap: () => recentController.remove(search.id),
                          child: const SizedBox(
                            width: 44,
                            height: 44,
                            child: Icon(
                              Icons.close_rounded,
                              size: 16,
                              color: AppColors.textFaint,
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            const SizedBox(height: 22),
          ],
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
    final ExternalGenre? genre = ExternalGenre.fromTileId(tile.id);
    return GestureDetector(
      onTap: genre == null
          ? null
          : () => context.push(Routes.genre(genre.wireValue)),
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

/// Resultados (M:L260-282), pintados desde `SearchController` (M7 C4).
///
/// Sin resultado destacado (D-159: el prototipo no lo tiene, aunque el
/// contrato traiga `top_result`). Cada tipo tiene sus dos secciones, «On your
/// server» y «Not on your server yet», y un artista o álbum puede salir en
/// las dos (D-157): no se deduplica. Con `external.status` distinto de `ok` lo
/// local se pinta igual y la parte externa dice que no está disponible.
class _Results extends ConsumerWidget {
  const _Results();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SearchState search = ref.watch(searchControllerProvider);
    final SearchResponse? response = search.response;

    if (search.isQueryTooLong) {
      return const EmptyState(
        icon: Icons.search_off_rounded,
        title: AppStrings.searchQueryTooLong,
        shell: MeloraShell.mobile,
      );
    }
    if (search.status == SearchStatus.error) {
      return ErrorState(
        icon: Icons.search_off_rounded,
        title: AppStrings.searchError,
        shell: MeloraShell.mobile,
        // `setQuery` ignora el mismo texto: se vacía para que vuelva a lanzar.
        onRetry: () {
          final SearchController controller = ref.read(
            searchControllerProvider.notifier,
          );
          final String query = search.query;
          controller.setQuery('');
          controller.setQuery(query);
        },
      );
    }
    if (response == null || search.isLoadingOtherType) {
      return const Padding(
        padding: EdgeInsets.all(pageSideGap),
        child: LoadingState(lineCount: 6),
      );
    }

    final bool showSongs =
        search.type == SearchType.all || search.type == SearchType.songs;
    final bool showArtists =
        search.type == SearchType.all || search.type == SearchType.artists;
    final bool showAlbums =
        search.type == SearchType.all || search.type == SearchType.albums;
    final bool hasShownRows =
        (showSongs && !response.tracks.isEmpty) ||
        (showArtists && !response.artists.isEmpty) ||
        (showAlbums && !response.albums.isEmpty);
    final ExternalStatus externalStatus = response.externalStatus;
    // §3.1.2: la consulta se graba al actuar sobre uno de sus resultados.
    void recordSearch() => ref
        .read(recentSearchesControllerProvider.notifier)
        .recordCurrentSearch();

    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          if (!hasShownRows)
            const EmptyState(
              icon: Icons.search_off_rounded,
              title: AppStrings.searchNoResults,
              shell: MeloraShell.mobile,
            ),
          if (showSongs && !response.tracks.isEmpty)
            _TypeSection(
              title: AppStrings.searchSongs,
              local: <Widget>[
                for (final TrackListItemResponse item
                    in response.tracks.onYourServer)
                  _LocalTrackRow(item: trackListItemFromResponse(item)),
              ],
              external: <Widget>[
                for (final ExternalTrackRow row
                    in response.tracks.notOnYourServerYet)
                  _ExternalTrackRow(row: row),
              ],
            ),
          if (showArtists && !response.artists.isEmpty)
            _TypeSection(
              title: AppStrings.searchArtists,
              showServerLabels: false,
              local: <Widget>[
                for (final ArtistSummaryResponse artist
                    in response.artists.onYourServer)
                  SearchArtistRow(
                    name: artist.name,
                    subtitle: artist.disambiguation,
                    shell: MeloraShell.mobile,
                    onTap: () {
                      recordSearch();
                      context.push(Routes.catalogArtist(artist.id));
                    },
                  ),
              ],
              external: <Widget>[
                for (final ExternalArtistRow artist
                    in response.artists.notOnYourServerYet)
                  SearchArtistRow(
                    name: artist.name,
                    artworkId: artist.artwork?.artworkId,
                    shell: MeloraShell.mobile,
                    onTap: () {
                      recordSearch();
                      context.push(Routes.externalArtist(artist.browseId));
                    },
                  ),
              ],
            ),
          if (showAlbums && !response.albums.isEmpty)
            _TypeSection(
              title: AppStrings.searchAlbums,
              local: <Widget>[
                for (final AlbumSummaryResponse album
                    in response.albums.onYourServer)
                  SearchAlbumRow(
                    title: album.title,
                    subtitle: album.releaseDate?.year.toString(),
                    artworkId: album.artwork?.artworkId,
                    shell: MeloraShell.mobile,
                    onTap: () {
                      recordSearch();
                      context.push(Routes.albumPage(album.id));
                    },
                  ),
              ],
              external: <Widget>[
                for (final ExternalAlbumRow album
                    in response.albums.notOnYourServerYet)
                  SearchAlbumRow(
                    title: album.title,
                    subtitle: <String>[
                      ...album.artists,
                      if (album.year != null) album.year.toString(),
                    ].join(' · '),
                    artworkId: album.artwork?.artworkId,
                    shell: MeloraShell.mobile,
                    onTap: () {
                      recordSearch();
                      context.push(
                        Routes.albumPageFromBrowseId(album.browseId),
                      );
                    },
                  ),
              ],
            ),
          if (externalStatus != ExternalStatus.ok)
            _ExternalNotice(
              isRateLimited: externalStatus == ExternalStatus.rateLimited,
            ),
        ],
      ),
    );
  }
}

/// Un tipo de resultado: su título y sus dos secciones. Una sección sin filas
/// no se pinta.
class _TypeSection extends StatelessWidget {
  const _TypeSection({
    required this.title,
    required this.local,
    required this.external,
    this.showServerLabels = true,
  });

  final String title;
  final List<Widget> local;
  final List<Widget> external;

  /// `false` para los artistas: un artista no "vive" en el servidor (D-211), así
  /// que sus resultados van en una sola lista sin las etiquetas de servidor.
  final bool showServerLabels;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        SectionHeader(title: title, small: true),
        const SizedBox(height: 8),
        if (!showServerLabels) ...local,
        if (!showServerLabels) ...external,
        if (showServerLabels && local.isNotEmpty) ...<Widget>[
          const _ResultHeader(
            label: AppStrings.searchOnYourServer,
            color: AppColors.success,
          ),
          const SizedBox(height: 4),
          ...local,
          const SizedBox(height: 18),
        ],
        if (showServerLabels && external.isNotEmpty) ...<Widget>[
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
          ...external,
          const SizedBox(height: 18),
        ],
        const SizedBox(height: 4),
      ],
    );
  }
}

/// Pista del catálogo: la `TrackRow` de M6, con su reproducción.
class _LocalTrackRow extends ConsumerWidget {
  const _LocalTrackRow({required TrackListItem item}) : _item = item;

  final TrackListItem _item;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final TrackListItem item = watchRowDownloadOverlay(ref, _item);
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    return TrackRow(
      item: item,
      isNowPlaying: item.track.id == playback.currentTrackId,
      isPlaying: playback.isPlayingTrackId(item.track.id),
      subtitle: item.track.artistAndAlbumLabel,
      onTap: () {
        ref
            .read(recentSearchesControllerProvider.notifier)
            .recordCurrentSearch();
        handleTrackAction(
          context,
          ref,
          item,
          TrackAction.play,
          playbackContext: const PlaybackContext.search(),
        );
      },
      onAction: (TrackAction action) => handleTrackAction(
        context,
        ref,
        item,
        action,
        playbackContext: const PlaybackContext.search(),
      ),
      onLongPress: () => showTrackActionSheet(
        context,
        ref,
        item,
        playbackContext: const PlaybackContext.search(),
      ),
    );
  }
}

/// Pista del proveedor: sin `track_id`; su Download va por su propio contrato
/// ([requestExternalDownload]) y graba la búsqueda como cualquier acción sobre
/// un resultado (§3.1.2).
class _ExternalTrackRow extends ConsumerWidget {
  const _ExternalTrackRow({required this.row});

  final ExternalTrackRow row;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    // `watchExternalItem` ya aplica el almacén en su rama: volver a aplicarlo
    // encima pisaría el optimista de la petición en vuelo (R17-M1).
    final TrackListItem item = watchExternalItem(
      ref,
      externalTrackListItem(row),
    );
    final String artists = row.artists.join(', ');
    final String? albumTitle = row.albumTitle;
    return TrackRow(
      isNowPlaying: false,
      subtitle: albumTitle == null ? artists : '$artists · $albumTitle',
      item: item,
      onAction: (TrackAction action) {
        ref
            .read(recentSearchesControllerProvider.notifier)
            .recordCurrentSearch();
        handleExternalAction(context, ref, item, action);
      },
    );
  }
}

/// Aviso de que la parte externa no está: lo local se sigue pintando.
class _ExternalNotice extends StatelessWidget {
  const _ExternalNotice({required this.isRateLimited});

  final bool isRateLimited;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        const _ResultHeader(
          label: AppStrings.searchNotOnYourServerYet,
          color: AppColors.textMuted,
          dotColor: AppColors.textFaint,
        ),
        const SizedBox(height: 4),
        Text(
          isRateLimited
              ? AppStrings.searchExternalRateLimited
              : AppStrings.searchExternalUnavailable,
          style: AppTypography.caption,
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
