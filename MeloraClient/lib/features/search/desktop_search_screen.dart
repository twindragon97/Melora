/// Búsqueda de escritorio, copiada del prototipo (D:L224-341).
///
/// La caja de texto vive en la barra de título del shell; esta pantalla lee
/// lo escrito de `searchQueryControllerProvider`. En reposo: chips, búsquedas
/// recientes y Browse, uno debajo del otro. Con texto: "Results for …" y, por
/// tipo (Songs, Artists, Albums), las secciones "On your server" y "Not on
/// your server yet" que reparte el servidor (`SearchController`, M7 C5).
/// `D-30`: una URL de playlist de Spotify no se busca, se ofrece importarla.
library;

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/catalog_responses.dart';
import '../../data/api/external_page_repository.dart' show ExternalGenre;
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
import '../../state/search_query_controller.dart';
import '../../state/server_catalog_controller.dart'
    show trackListItemFromResponse;
import '../../ui/accessible_label.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/filter_chips.dart';
import '../../ui/hoverable.dart';
import '../../ui/loading_state.dart';
import '../../ui/search_entity_rows.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_table_row.dart';
import '../common/desktop_page.dart';
import '../detail/desktop_track_menu.dart';
import '../detail/detail_scaffold.dart' show handleTrackAction;
import '../downloads/download_row_overlay.dart';
import 'external_track_item.dart';

const List<String> _filterLabels = <String>[
  AppStrings.searchFilterAll,
  AppStrings.searchFilterSongs,
  AppStrings.searchFilterArtists,
  AppStrings.searchFilterAlbums,
];

/// Degradados de Browse en el orden del prototipo (D:L1136).
const List<String> _browseGradients = <String>['thunder', 'puppets', 'zep'];

class DesktopSearchScreen extends ConsumerStatefulWidget {
  const DesktopSearchScreen({super.key});

  @override
  ConsumerState<DesktopSearchScreen> createState() =>
      _DesktopSearchScreenState();
}

class _DesktopSearchScreenState extends ConsumerState<DesktopSearchScreen> {
  @override
  void initState() {
    super.initState();
    // La caja vive en la barra de título del shell: cada cambio de su texto
    // se reenvía al controlador de búsqueda. Lo que ya hubiera escrito al
    // llegar a esta pantalla se reenvía tras el primer fotograma, porque
    // un proveedor no se modifica mientras se construye el árbol.
    ref.listenManual<String>(searchQueryControllerProvider, (_, String next) {
      _forwardQuery(next);
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) {
        _forwardQuery(ref.read(searchQueryControllerProvider));
      }
    });
  }

  /// D-30: una URL de playlist de Spotify no se busca, se ofrece importarla.
  bool _isSpotifyUrl(String text) =>
      text.isNotEmpty &&
      ref.read(catalogControllerProvider.notifier).isSpotifyPlaylistUrl(text);

  void _forwardQuery(String text) {
    final String query = text.trim();
    ref
        .read(searchControllerProvider.notifier)
        .setQuery(_isSpotifyUrl(query) ? '' : query);
  }

  @override
  Widget build(BuildContext context) {
    final String query = ref.watch(searchQueryControllerProvider).trim();
    final SearchType type = ref.watch(
      searchControllerProvider.select((SearchState state) => state.type),
    );
    final bool isSpotifyUrl = _isSpotifyUrl(query);

    final Widget body = isSpotifyUrl
        ? const _SpotifyUrlDetected()
        : query.isEmpty
        ? const _Idle()
        : const _Results();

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
              selectedIndex: type.index,
              shell: MeloraShell.desktop,
              onSelected: (int index) => ref
                  .read(searchControllerProvider.notifier)
                  .setType(SearchType.values[index]),
            ),
          ],
        ),
        body,
      ],
    );
  }
}

/// Reposo (D:L235-256): búsquedas recientes y, debajo, Browse.
class _Idle extends ConsumerWidget {
  const _Idle();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    // Una sección debajo de la otra y ocupando el ancho de la página, igual
    // que Inicio, Biblioteca y las pantallas de detalle. El prototipo las pone
    // lado a lado (D:L235), pero en una ventana real la pantalla parecía
    // partida en dos (petición del owner, 2026-09-23).
    final List<RecentSearch> recent = ref.watch(
      recentSearchesControllerProvider.select(
        (RecentSearchesState state) => state.items,
      ),
    );
    final RecentSearchesController recentController = ref.read(
      recentSearchesControllerProvider.notifier,
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        if (recent.isNotEmpty) ...<Widget>[
          Row(
            children: <Widget>[
              const Expanded(child: _SmallHeading(AppStrings.searchRecent)),
              Hoverable(
                onTap: recentController.clear,
                builder: (bool hovered) => Text(
                  AppStrings.searchRecentClear,
                  style: AppTypography.listValue.copyWith(
                    color: hovered
                        ? AppColors.textPrimary
                        : AppColors.textSecondary,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          for (final RecentSearch search in recent)
            _RecentSearch(
              query: search.query,
              onTap: () => ref
                  .read(searchQueryControllerProvider.notifier)
                  .set(search.query),
              onRemove: () => recentController.remove(search.id),
            ),
          const SizedBox(height: 26),
        ],
        const _SmallHeading(AppStrings.searchBrowse),
        const SizedBox(height: 12),
        DesktopGrid(
          // Los mosaicos en una sola fila, repartiéndose el ancho: ni se
          // amontonan a la izquierda dejando hueco, ni cae uno solo a una
          // segunda fila. El mínimo de 120 px es el que permite que quepan
          // los tres ya en la ventana de 1440 del prototipo.
          minTileWidth: 120,
          gap: 12,
          maxColumns: mock_catalog.browseTiles.length,
          children: <Widget>[
            for (int i = 0; i < mock_catalog.browseTiles.length; i++)
              _BrowseTile(
                tile: mock_catalog.browseTiles[i],
                gradientKey: _browseGradients[i % _browseGradients.length],
              ),
          ],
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
  const _RecentSearch({
    required this.query,
    required this.onTap,
    required this.onRemove,
  });

  final String query;
  final VoidCallback onTap;
  final VoidCallback onRemove;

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
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.listTitle.copyWith(
                  fontSize: 13.5,
                  color: AppColors.textSecondary,
                ),
              ),
            ),
            AccessibleLabel(
              label: AppStrings.searchRecentRemove(query),
              child: Hoverable(
                onTap: onRemove,
                builder: (bool removeHovered) => SizedBox(
                  width: 32,
                  height: 32,
                  child: Icon(
                    Icons.close_rounded,
                    size: 16,
                    color: removeHovered
                        ? AppColors.textPrimary
                        : AppColors.textFaint,
                  ),
                ),
              ),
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
    final ExternalGenre? genre = ExternalGenre.fromTileId(tile.id);
    return Hoverable(
      onTap: genre == null
          ? null
          : () => context.go(Routes.genre(genre.wireValue)),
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

/// Resultados (D:L258-338), pintados desde `SearchController` (M7 C5).
///
/// Mismas reglas que el móvil: sin resultado destacado (D-159), un artista o
/// álbum puede salir en las dos secciones (D-157), y con `external.status`
/// distinto de `ok` lo local se pinta y la parte externa avisa.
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
        shell: MeloraShell.desktop,
      );
    }
    if (search.status == SearchStatus.error) {
      return ErrorState(
        icon: Icons.search_off_rounded,
        title: AppStrings.searchError,
        shell: MeloraShell.desktop,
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
      return const LoadingState(lineCount: 6);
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

    final List<Widget> blocks = <Widget>[
      if (showSongs && !response.tracks.isEmpty)
        _Block(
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
        _Block(
          title: AppStrings.searchArtists,
          showServerLabels: false,
          local: <Widget>[
            for (final ArtistSummaryResponse artist
                in response.artists.onYourServer)
              SearchArtistRow(
                name: artist.name,
                subtitle: artist.disambiguation,
                shell: MeloraShell.desktop,
                onTap: () {
                  recordSearch();
                  context.go(Routes.catalogArtist(artist.id));
                },
              ),
          ],
          external: <Widget>[
            for (final ExternalArtistRow artist
                in response.artists.notOnYourServerYet)
              SearchArtistRow(
                name: artist.name,
                artworkId: artist.artwork?.artworkId,
                shell: MeloraShell.desktop,
                onTap: () {
                  recordSearch();
                  context.go(Routes.externalArtist(artist.browseId));
                },
              ),
          ],
        ),
      if (showAlbums && !response.albums.isEmpty)
        _Block(
          title: AppStrings.searchAlbums,
          local: <Widget>[
            for (final AlbumSummaryResponse album
                in response.albums.onYourServer)
              SearchAlbumRow(
                title: album.title,
                subtitle: album.releaseDate?.year.toString(),
                artworkId: album.artwork?.artworkId,
                shell: MeloraShell.desktop,
                onTap: () {
                  recordSearch();
                  context.go(Routes.albumPage(album.id));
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
                shell: MeloraShell.desktop,
                onTap: () {
                  recordSearch();
                  context.go(Routes.albumPageFromBrowseId(album.browseId));
                },
              ),
          ],
        ),
      if (!hasShownRows)
        const EmptyState(
          icon: Icons.search_off_rounded,
          title: AppStrings.searchNoResults,
          shell: MeloraShell.desktop,
        ),
      if (externalStatus != ExternalStatus.ok)
        _ExternalNotice(
          isRateLimited: externalStatus == ExternalStatus.rateLimited,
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

/// Un tipo de resultado: su título y sus dos secciones. Una sección sin filas
/// no se pinta.
class _Block extends StatelessWidget {
  const _Block({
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
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        DesktopSectionTitle(title: title),
        const SizedBox(height: 14),
        if (!showServerLabels) ...local,
        if (!showServerLabels) ...external,
        if (showServerLabels && local.isNotEmpty) ...<Widget>[
          const _ResultHeader(
            label: AppStrings.searchOnYourServer,
            color: AppColors.success,
          ),
          const SizedBox(height: 10),
          ...local,
        ],
        if (showServerLabels && local.isNotEmpty && external.isNotEmpty)
          const SizedBox(height: 22),
        if (showServerLabels && external.isNotEmpty) ...<Widget>[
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
          ...external,
        ],
      ],
    );
  }
}

/// Pista del catálogo: la `TrackTableRow` de M6, con su reproducción.
class _LocalTrackRow extends ConsumerWidget {
  const _LocalTrackRow({required TrackListItem item}) : _item = item;

  final TrackListItem _item;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final TrackListItem item = watchRowDownloadOverlay(ref, _item);
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    return Padding(
      padding: const EdgeInsets.only(bottom: 2),
      child: TrackTableRow(
        index: 0,
        showIndex: false,
        item: item,
        isNowPlaying: item.track.id == playback.currentTrackId,
        isPlaying: playback.isPlayingTrackId(item.track.id),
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
        onContextMenu: (Offset position) => showDesktopTrackMenu(
          context,
          ref,
          item,
          position,
          playbackContext: const PlaybackContext.search(),
        ),
      ),
    );
  }
}

/// Pista del proveedor: texto plano, sin acciones ni toque (ver
/// [externalTrackListItem]); su Download va por su propio contrato
/// ([requestExternalDownload]) y graba la búsqueda (§3.1.2).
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
    return Padding(
      padding: const EdgeInsets.only(bottom: 2),
      child: TrackTableRow(
        index: 0,
        showIndex: false,
        item: item,
        isNowPlaying: false,
        showLikeHeart: false,
        onAction: (TrackAction action) {
          ref
              .read(recentSearchesControllerProvider.notifier)
              .recordCurrentSearch();
          handleExternalAction(context, ref, item, action);
        },
      ),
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
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        const _ResultHeader(
          label: AppStrings.searchNotOnYourServerYet,
          color: AppColors.textMuted,
          dotColor: AppColors.textFaint,
        ),
        const SizedBox(height: 10),
        Text(
          isRateLimited
              ? AppStrings.searchExternalRateLimited
              : AppStrings.searchExternalUnavailable,
          style: AppTypography.caption.copyWith(
            color: AppColors.textFaint,
            height: 1.55,
          ),
        ),
      ],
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
