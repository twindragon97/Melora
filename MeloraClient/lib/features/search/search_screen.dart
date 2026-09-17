/// Pantalla de búsqueda del móvil (`m0-client-architecture.md` §9.1 #5,
/// bloque B6b).
///
/// Dos modos: en reposo enseña búsquedas recientes y la rejilla Browse; con
/// texto, reparte los resultados entre "On your server" y "Not on your server
/// yet".
///
/// El reparto y el estado de cada fila los calcula `CatalogController`, que ya
/// proyecta la disponibilidad por usuario (`D-83`): una descarga ajena aparece
/// como no disponible y sin progreso. **Esta pantalla no deriva estado.**
///
/// `D-30`: si lo que se pega es una URL de playlist de Spotify, en vez de
/// buscar se ofrece abrir el flujo de importación.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/library.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../state/catalog_controller.dart';
import '../../state/library_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/session_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/filter_chips.dart';
import '../../ui/loading_state.dart';
import '../../ui/melora_text_field.dart';
import '../../ui/primary_button.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';

/// Filtros de la fila de chips. El orden es el del diseño.
const List<String> _filterLabels = <String>[
  AppStrings.searchFilterAll,
  AppStrings.searchFilterSongs,
  AppStrings.searchFilterArtists,
  AppStrings.searchFilterAlbums,
];

class SearchScreen extends ConsumerStatefulWidget {
  const SearchScreen({super.key});

  @override
  ConsumerState<SearchScreen> createState() => _SearchScreenState();
}

class _SearchScreenState extends ConsumerState<SearchScreen> {
  final TextEditingController _queryController = TextEditingController();
  int _selectedFilter = 0;
  String _query = '';

  @override
  void dispose() {
    _queryController.dispose();
    super.dispose();
  }

  void _setQuery(String value) {
    setState(() => _query = value);
  }

  void _runRecentSearch(String value) {
    _queryController.text = value;
    _setQuery(value);
  }

  @override
  Widget build(BuildContext context) {
    final SectionLoadState loadState = ref
        .watch(uiFlagsControllerProvider)
        .searchState;
    final CatalogController catalog = ref.watch(
      catalogControllerProvider.notifier,
    );
    // Se observa el estado del catálogo, no solo el controlador: si cambia la
    // disponibilidad de una pista mientras hay resultados en pantalla, la
    // lista tiene que repintarse.
    ref.watch(catalogControllerProvider);

    final bool isSpotifyUrl =
        _query.isNotEmpty && catalog.isSpotifyPlaylistUrl(_query);

    return Scaffold(
      body: SafeArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Padding(
              padding: const EdgeInsets.fromLTRB(
                AppSpacing.lg,
                AppSpacing.lg,
                AppSpacing.lg,
                AppSpacing.md,
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    AppStrings.searchTitle,
                    style: AppTypography.screenTitle(MeloraShell.mobile),
                  ),
                  const SizedBox(height: AppSpacing.lg),
                  MeloraTextField(
                    label: AppStrings.searchHint,
                    controller: _queryController,
                    onChanged: _setQuery,
                  ),
                  const SizedBox(height: AppSpacing.md),
                  FilterChips(
                    labels: _filterLabels,
                    selectedIndex: _selectedFilter,
                    shell: MeloraShell.mobile,
                    onSelected: (int index) =>
                        setState(() => _selectedFilter = index),
                  ),
                ],
              ),
            ),
            Expanded(
              child: switch (loadState) {
                SectionLoadState.loading => const Padding(
                  padding: EdgeInsets.all(AppSpacing.lg),
                  child: LoadingState(lineCount: 6),
                ),
                SectionLoadState.error => Center(
                  child: ErrorState(
                    icon: Icons.search_off,
                    title: AppStrings.searchError,
                    shell: MeloraShell.mobile,
                    onRetry: () => _setQuery(_query),
                  ),
                ),
                SectionLoadState.empty => const Center(
                  child: EmptyState(
                    icon: Icons.search,
                    title: AppStrings.searchNoResults,
                    shell: MeloraShell.mobile,
                  ),
                ),
                SectionLoadState.normal => _buildBody(isSpotifyUrl: isSpotifyUrl),
              },
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildBody({required bool isSpotifyUrl}) {
    if (isSpotifyUrl) {
      return const _SpotifyUrlDetected();
    }
    if (_query.trim().isEmpty) {
      return _IdleContent(onRecentTap: _runRecentSearch);
    }
    return _SearchResults(query: _query);
  }
}

/// `D-30`: pegar una URL de playlist de Spotify **no lanza una búsqueda**.
/// Abre el flujo de importación, que es lo que el usuario quiere de verdad.
class _SpotifyUrlDetected extends StatelessWidget {
  const _SpotifyUrlDetected();

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.lg),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            const Text(
              AppStrings.searchSpotifyUrlDetected,
              style: AppTypography.body,
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: AppSpacing.lg),
            PrimaryButton(
              label: AppStrings.importSpotifyAction,
              shell: MeloraShell.mobile,
              onPressed: () => context.go(Routes.importSpotify),
            ),
          ],
        ),
      ),
    );
  }
}

class _IdleContent extends StatelessWidget {
  const _IdleContent({required this.onRecentTap});

  final ValueChanged<String> onRecentTap;

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(
        AppSpacing.lg,
        0,
        AppSpacing.lg,
        AppSpacing.xxxl,
      ),
      children: <Widget>[
        const SectionHeader(title: AppStrings.searchRecent),
        const SizedBox(height: AppSpacing.sm),
        for (final String query in mock_catalog.recentSearchQueries)
          ListTile(
            contentPadding: EdgeInsets.zero,
            leading: const Icon(Icons.history, color: AppColors.textMuted),
            title: Text(query, style: AppTypography.rowTitle),
            onTap: () => onRecentTap(query),
          ),
        const SizedBox(height: AppSpacing.xl),
        const SectionHeader(title: AppStrings.searchBrowse),
        const SizedBox(height: AppSpacing.md),
        GridView.count(
          crossAxisCount: 2,
          shrinkWrap: true,
          physics: const NeverScrollableScrollPhysics(),
          crossAxisSpacing: AppSpacing.md,
          mainAxisSpacing: AppSpacing.md,
          childAspectRatio: 1.6,
          children: <Widget>[
            for (final BrowseTile tile in mock_catalog.browseTiles)
              _BrowseTileCard(tile: tile),
          ],
        ),
      ],
    );
  }
}

class _BrowseTileCard extends StatelessWidget {
  const _BrowseTileCard({required this.tile});

  final BrowseTile tile;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: () => context.go(Routes.playlist(tile.id)),
      child: Container(
        padding: const EdgeInsets.all(AppSpacing.md),
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(AppSpacing.radiusCardMobileSmall),
        ),
        child: Row(
          children: <Widget>[
            ArtworkImage(
              artworkId: tile.artworkId,
              fallbackSeed: tile.id,
              fallbackText: tile.title,
              size: AppSpacing.xxxl,
            ),
            const SizedBox(width: AppSpacing.md),
            Expanded(
              child: Text(
                tile.title,
                style: AppTypography.rowTitle,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _SearchResults extends ConsumerWidget {
  const _SearchResults({required this.query});

  final String query;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final LibraryState library = ref.watch(libraryControllerProvider);
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    ref.watch(catalogControllerProvider);

    final CatalogSearchResults results = ref
        .read(catalogControllerProvider.notifier)
        .searchTracks(
          query,
          viewerUserId: session.user?.id ?? '',
          viewerPermissions: session.permissions.isEmpty
              ? rolePermissions[Role.listener]!
              : session.permissions,
          likedTrackIds: library.likedTrackIds,
          nowPlayingTrackId: playback.currentTrackId,
          nowPlayingState: playback.playbackState,
        );

    if (results.onYourServer.isEmpty && results.notOnYourServerYet.isEmpty) {
      return const Center(
        child: EmptyState(
          icon: Icons.search_off,
          title: AppStrings.searchNoResults,
          shell: MeloraShell.mobile,
        ),
      );
    }

    return ListView(
      padding: const EdgeInsets.fromLTRB(
        AppSpacing.lg,
        0,
        AppSpacing.lg,
        AppSpacing.xxxl,
      ),
      children: <Widget>[
        if (results.onYourServer.isNotEmpty) ...<Widget>[
          const SectionHeader(title: AppStrings.searchOnYourServer),
          const SizedBox(height: AppSpacing.sm),
          for (final TrackListItem item in results.onYourServer)
            _ResultRow(item: item, nowPlayingId: playback.currentTrackId),
          const SizedBox(height: AppSpacing.xl),
        ],
        if (results.notOnYourServerYet.isNotEmpty) ...<Widget>[
          const SectionHeader(title: AppStrings.searchNotOnYourServerYet),
          const SizedBox(height: AppSpacing.sm),
          for (final TrackListItem item in results.notOnYourServerYet)
            _ResultRow(item: item, nowPlayingId: playback.currentTrackId),
        ],
      ],
    );
  }
}

class _ResultRow extends StatelessWidget {
  const _ResultRow({required this.item, required this.nowPlayingId});

  final TrackListItem item;
  final String? nowPlayingId;

  @override
  Widget build(BuildContext context) {
    return TrackRow(
      item: item,
      isNowPlaying: item.track.id == nowPlayingId,
      onTap: () => context.go(Routes.album(item.track.albumId)),
    );
  }
}
