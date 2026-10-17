/// Hub de biblioteca del móvil, copiado del prototipo (M:L396-427): título con
/// "Only yours", cinco filas con icono en degradado y la rejilla "Recently
/// added".
///
/// Diferencias deliberadas, por decisión aprobada:
/// - `D-03`: los contadores son **del usuario**. El prototipo ponía "186
///   albums", que es una estadística de la instancia y vive en Administración.
/// - `D-18`: cada fila abre un **índice propio**, no un único elemento de
///   ejemplo como en el prototipo.
/// - `D-47`: "Recently added" es lo que **este usuario** añadió a **su**
///   biblioteca, nunca lo último descargado en la instancia.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/library_saves_repository.dart'
    show FollowedArtistEntry, LibrarySummary, SavedAlbumEntry;
import '../../domain/artwork.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../state/followed_artists_controller.dart';
import '../../state/library_recently_added.dart';
import '../../state/library_saves_controller.dart';
import '../../state/saved_albums_controller.dart';
import '../../state/playlists_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/album_card.dart';
import '../../ui/artist_card.dart';
import '../../ui/playlist_card.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/loading_state.dart';
import '../../ui/strings/app_strings.dart';
import '../common/page_layout.dart';

class LibraryHubScreen extends ConsumerWidget {
  const LibraryHubScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SectionLoadState loadState = ref
        .watch(uiFlagsControllerProvider)
        .libraryState;

    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        bottom: false,
        child: switch (loadState) {
          SectionLoadState.loading => const Padding(
            padding: EdgeInsets.all(pageSideGap),
            child: LoadingState(lineCount: 7),
          ),
          SectionLoadState.error => Center(
            child: ErrorState(
              icon: Icons.cloud_off,
              title: AppStrings.homeLoadError,
              shell: MeloraShell.mobile,
              onRetry: () => ref
                  .read(uiFlagsControllerProvider.notifier)
                  .setLibraryState(SectionLoadState.normal),
            ),
          ),
          SectionLoadState.empty || SectionLoadState.normal => _HubContent(
            empty: loadState == SectionLoadState.empty,
          ),
        },
      ),
    );
  }
}

class _HubContent extends ConsumerStatefulWidget {
  const _HubContent({required this.empty});

  /// Estado vacío forzado desde "M0 demo states": todos los contadores a cero
  /// y sin "Recently added".
  final bool empty;

  @override
  ConsumerState<_HubContent> createState() => _HubContentState();
}

class _HubContentState extends ConsumerState<_HubContent> {
  @override
  void initState() {
    super.initState();
    // Relee al abrir el hub (D-195): «Recently added» sale de estas tres
    // listas; el resumen se mantiene solo.
    Future<void>.microtask(_reload);
  }

  void _reload() {
    if (!mounted) {
      return;
    }
    unawaited(ref.read(savedAlbumsControllerProvider.notifier).reload());
    unawaited(ref.read(followedArtistsControllerProvider.notifier).reload());
    unawaited(ref.read(playlistsControllerProvider.notifier).reload());
  }

  /// Subtítulo de una fila con contador. Hasta que llega el resumen no hay
  /// cifra que dar y se pinta un guion, no un 0 que sería falso.
  String _countLabel(int? count, String Function(int) label) {
    if (widget.empty) {
      return label(0);
    }
    return count == null ? AppStrings.libraryCountPending : label(count);
  }

  @override
  Widget build(BuildContext context) {
    final LibrarySavesState saves = ref.watch(librarySavesControllerProvider);
    final LibrarySummary? summary = saves.summary;
    final SavedAlbumsState albums = ref.watch(savedAlbumsControllerProvider);
    final FollowedArtistsState artists = ref.watch(
      followedArtistsControllerProvider,
    );
    final PlaylistsState playlists = ref.watch(playlistsControllerProvider);

    // Quitar desde la página de la entidad la saca al momento, como en los
    // índices; guardar o seguir de nuevo se ve al reabrir.
    final List<RecentlyAdded> recentlyAdded = widget.empty
        ? const <RecentlyAdded>[]
        : mixRecentlyAdded(
            albums: <SavedAlbumEntry>[
              for (final SavedAlbumEntry entry in albums.entries)
                if (saves.savedAlbumOverrides[entry.album.id] ?? true) entry,
            ],
            artists: <FollowedArtistEntry>[
              for (final FollowedArtistEntry entry in artists.entries)
                if (saves.followedArtistOverrides[entry.artist.id] ?? true)
                  entry,
            ],
            playlists: playlists.playlists,
          );
    final bool isStillLoading =
        (!albums.hasLoaded && albums.error == null) ||
        (!artists.hasLoaded && artists.error == null) ||
        playlists.isLoading;

    return ListView(
      padding: const EdgeInsets.fromLTRB(
        pageSideGap,
        pageTopGap,
        pageSideGap,
        pageBottomGap,
      ),
      children: <Widget>[
        Row(
          children: <Widget>[
            Expanded(
              child: Text(
                AppStrings.libraryTitle,
                style: AppTypography.screenTitle(MeloraShell.mobile),
              ),
            ),
            Text(
              AppStrings.sectionOnlyYours,
              style: AppTypography.chip.copyWith(
                fontSize: 11.5,
                color: AppColors.textFaint,
              ),
            ),
          ],
        ),
        const SizedBox(height: 22),
        _LibraryRow(
          icon: Icons.favorite_rounded,
          gradientKey: 'gnr',
          label: AppStrings.libraryLikedSongs,
          sub: _countLabel(
            summary?.likedTracks,
            AppStrings.playlistTrackCountLabel,
          ),
          route: Routes.libraryLiked,
        ),
        const _LibraryRow(
          icon: Icons.history_rounded,
          gradientKey: 'mix',
          label: AppStrings.libraryHistory,
          sub: AppStrings.libraryHistorySub,
          route: Routes.libraryHistory,
        ),
        _LibraryRow(
          icon: Icons.queue_music_rounded,
          gradientKey: 'puppets',
          label: AppStrings.libraryPlaylists,
          sub: _countLabel(
            summary?.playlists,
            AppStrings.libraryPlaylistCount,
          ),
          route: Routes.libraryPlaylists,
        ),
        _LibraryRow(
          icon: Icons.album_rounded,
          gradientKey: 'zep',
          label: AppStrings.libraryAlbums,
          sub: _countLabel(summary?.savedAlbums, AppStrings.artistAlbumCount),
          route: Routes.libraryAlbums,
        ),
        _LibraryRow(
          icon: Icons.person_rounded,
          gradientKey: 'night',
          label: AppStrings.libraryArtists,
          sub: _countLabel(
            summary?.followedArtists,
            AppStrings.libraryArtistCount,
          ),
          route: Routes.libraryArtists,
        ),
        // M6 §6.1: desviación autorizada del diseño de M0
        // (`implementation-plan.md` §8.3, D-100). Biblioteca es privada
        // (D-03); el catálogo del servidor no lo es. D-165: la fila se queda
        // y se retira en M10.
        const _LibraryRow(
          icon: Icons.travel_explore_rounded,
          gradientKey: 'queen',
          label: AppStrings.libraryCatalog,
          sub: AppStrings.libraryCatalogSub,
          route: Routes.catalog,
        ),
        const SizedBox(height: 22),
        if (recentlyAdded.isNotEmpty)
          _RecentlyAddedGrid(entries: recentlyAdded)
        else if (!isStillLoading)
          const EmptyState(
            icon: Icons.library_add_outlined,
            title: AppStrings.libraryEmptyTitle,
            message: AppStrings.libraryEmptySub,
            shell: MeloraShell.mobile,
          ),
      ],
    );
  }
}

/// Fila del hub (M:L404-411): icono de 48 px en un cuadrado con degradado,
/// etiqueta, subtítulo y `›`.
class _LibraryRow extends StatelessWidget {
  const _LibraryRow({
    required this.icon,
    required this.gradientKey,
    required this.label,
    required this.sub,
    required this.route,
  });

  final IconData icon;
  final String gradientKey;
  final String label;
  final String sub;
  final String route;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 2),
      child: Material(
        type: MaterialType.transparency,
        child: InkWell(
          onTap: () => context.push(route),
          borderRadius: BorderRadius.circular(14),
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 64),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 8),
              child: Row(
                children: <Widget>[
                  Container(
                    width: 48,
                    height: 48,
                    decoration: BoxDecoration(
                      gradient: AppGradients.cover(gradientKey),
                      borderRadius: BorderRadius.circular(14),
                    ),
                    child: Icon(icon, size: 20, color: AppColors.textPrimary),
                  ),
                  const SizedBox(width: 14),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          label,
                          style: AppTypography.listTitle.copyWith(
                            fontSize: 15,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                        const SizedBox(height: 3),
                        Text(sub, style: AppTypography.rowSubtitle),
                      ],
                    ),
                  ),
                  const Icon(
                    Icons.chevron_right_rounded,
                    color: AppColors.textDisabled,
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// "Recently added" (M:L414-425): rejilla de dos columnas con álbumes
/// guardados, artistas seguidos y playlists creadas, la más nueva primero
/// (D-191). Cada tarjeta abre la página real de lo que es.
class _RecentlyAddedGrid extends StatelessWidget {
  const _RecentlyAddedGrid({required this.entries});

  final List<RecentlyAdded> entries;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(
          AppStrings.libraryRecentlyAdded,
          style: AppTypography.sectionTitle.copyWith(fontSize: 16),
        ),
        const SizedBox(height: 12),
        GridView.count(
          crossAxisCount: 2,
          shrinkWrap: true,
          physics: const NeverScrollableScrollPhysics(),
          mainAxisSpacing: 12,
          crossAxisSpacing: 12,
          childAspectRatio: 0.78,
          children: <Widget>[
            for (final RecentlyAdded entry in entries) _card(context, entry),
          ],
        ),
      ],
    );
  }

  Widget _card(BuildContext context, RecentlyAdded added) {
    switch (added) {
      case RecentlyAddedAlbum(:final entry):
        return AlbumCard(
          title: entry.album.title,
          subtitle: entry.album.primaryArtist.name,
          artwork: Artwork(id: entry.album.id),
          size: null,
          initialsFontSize: 28,
          compactText: true,
          onTap: () => context.push(Routes.catalogAlbum(entry.album.id)),
        );
      case RecentlyAddedArtist(:final entry):
        return ArtistCard(
          name: entry.artist.name,
          artwork: Artwork(id: entry.artist.id),
          diameter: null,
          onTap: () => context.push(Routes.catalogArtist(entry.artist.id)),
        );
      case RecentlyAddedPlaylist(:final playlist):
        return LayoutBuilder(
          builder: (BuildContext context, BoxConstraints constraints) =>
              PlaylistCard(
                title: playlist.name,
                subtitle: AppStrings.playlistTrackCountLabel(
                  playlist.trackCount,
                ),
                gradientKey: mock_catalog.coverGradientForList(playlist.id),
                size: constraints.maxWidth,
                onTap: () => context.push(Routes.playlist(playlist.id)),
              ),
        );
    }
  }
}
