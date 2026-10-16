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
import '../../state/catalog_controller.dart';
import '../../state/library_controller.dart';
import '../../state/playlists_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/album_card.dart';
import '../../ui/artist_card.dart';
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

class _HubContent extends ConsumerWidget {
  const _HubContent({required this.empty});

  /// Estado vacío forzado desde "M0 demo states": todos los contadores a cero
  /// y sin "Recently added".
  final bool empty;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final LibraryController library = ref.watch(
      libraryControllerProvider.notifier,
    );
    final LibraryState state = ref.watch(libraryControllerProvider);
    int count(int value) => empty ? 0 : value;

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
          sub: AppStrings.playlistTrackCountLabel(
            count(library.likedTrackCount),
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
          sub: AppStrings.libraryPlaylistCount(count(ref.watch(playlistsControllerProvider).playlists.length)),
          route: Routes.libraryPlaylists,
        ),
        _LibraryRow(
          icon: Icons.album_rounded,
          gradientKey: 'zep',
          label: AppStrings.libraryAlbums,
          sub: AppStrings.artistAlbumCount(count(library.savedAlbumCount)),
          route: Routes.libraryAlbums,
        ),
        _LibraryRow(
          icon: Icons.person_rounded,
          gradientKey: 'night',
          label: AppStrings.libraryArtists,
          sub: AppStrings.libraryArtistCount(
            count(library.followedArtistCount),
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
        if (empty || state.recentlyAdded.isEmpty)
          const EmptyState(
            icon: Icons.library_add_outlined,
            title: AppStrings.libraryEmptyTitle,
            message: AppStrings.libraryEmptySub,
            shell: MeloraShell.mobile,
          )
        else
          _RecentlyAdded(entries: state.recentlyAdded),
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

/// "Recently added" (M:L414-425): rejilla de dos columnas.
class _RecentlyAdded extends ConsumerWidget {
  const _RecentlyAdded({required this.entries});

  final List<RecentlyAddedEntry> entries;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final List<Widget> cards = <Widget>[
      for (final RecentlyAddedEntry entry in entries)
        if (_card(context, catalog, entry) case final Widget card) card,
    ];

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
          children: cards,
        ),
      ],
    );
  }

  Widget? _card(
    BuildContext context,
    CatalogController catalog,
    RecentlyAddedEntry entry,
  ) {
    switch (entry.item.kind) {
      case LibraryItemKind.album:
      case LibraryItemKind.track:
        final String? albumId = entry.item.kind == LibraryItemKind.album
            ? entry.item.id
            : catalog.trackById(entry.item.id)?.albumId;
        final Album? album = albumId == null
            ? null
            : catalog.albumById(albumId);
        if (album == null) {
          return null;
        }
        return AlbumCard(
          title: album.title,
          subtitle: album.artistName,
          artwork: catalog.artworkOf(album.artworkId),
          size: null,
          initialsFontSize: 28,
          compactText: true,
          onTap: () => context.push(Routes.album(album.id)),
        );
      case LibraryItemKind.artist:
        final Artist? artist = catalog.artistById(entry.item.id);
        if (artist == null) {
          return null;
        }
        return ArtistCard(
          name: artist.name,
          artwork: catalog.artworkOf(artist.artworkId),
          diameter: null,
          onTap: () => context.push(Routes.artist(artist.id)),
        );
      case LibraryItemKind.playlist:
        return null;
    }
  }
}
