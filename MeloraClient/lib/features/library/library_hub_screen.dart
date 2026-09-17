/// Hub de biblioteca del móvil (`m0-client-architecture.md` §9.1 #9,
/// bloque B6d).
///
/// `D-03`: "Your library" es **exclusivamente** la biblioteca privada del
/// usuario. Los contadores que se ven aquí son suyos: cuántas canciones le
/// gustan, cuántas playlists tiene, cuántos álbumes ha guardado. **No** son los
/// de la instancia — el "186 albums" del prototipo es una estadística de
/// servidor y vive en Administración, no aquí.
///
/// `D-18`: cada fila abre un **índice propio** (playlists, álbumes, artistas),
/// no un único elemento de ejemplo como hacía el prototipo.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/album.dart';
import '../../domain/artist.dart';
import '../../domain/library.dart';
import '../../state/catalog_controller.dart';
import '../../state/library_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/album_card.dart';
import '../../ui/artist_card.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/loading_state.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';

class LibraryHubScreen extends ConsumerWidget {
  const LibraryHubScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SectionLoadState loadState = ref
        .watch(uiFlagsControllerProvider)
        .libraryState;

    if (loadState == SectionLoadState.loading) {
      return const Scaffold(
        body: SafeArea(
          child: Padding(
            padding: EdgeInsets.all(AppSpacing.lg),
            child: LoadingState(lineCount: 7),
          ),
        ),
      );
    }
    if (loadState == SectionLoadState.error) {
      return Scaffold(
        body: SafeArea(
          child: Center(
            child: ErrorState(
              icon: Icons.cloud_off,
              title: AppStrings.homeLoadError,
              shell: MeloraShell.mobile,
              onRetry: () {},
            ),
          ),
        ),
      );
    }

    final LibraryController library = ref.watch(
      libraryControllerProvider.notifier,
    );
    final LibraryState state = ref.watch(libraryControllerProvider);
    final bool isEmpty = loadState == SectionLoadState.empty;

    return Scaffold(
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(
            AppSpacing.lg,
            AppSpacing.lg,
            AppSpacing.lg,
            AppSpacing.xxxl,
          ),
          children: <Widget>[
            const SectionHeader(
              title: AppStrings.libraryTitle,
              isPrivateToUser: true,
            ),
            const SizedBox(height: AppSpacing.lg),
            _LibraryRow(
              icon: Icons.favorite,
              label: AppStrings.libraryLikedSongs,
              count: isEmpty ? 0 : library.likedTrackCount,
              route: Routes.libraryLiked,
            ),
            _LibraryRow(
              icon: Icons.history,
              label: AppStrings.libraryHistory,
              count: isEmpty ? 0 : state.history.length,
              route: Routes.libraryHistory,
            ),
            _LibraryRow(
              icon: Icons.queue_music,
              label: AppStrings.libraryPlaylists,
              count: isEmpty ? 0 : library.playlistCount,
              route: Routes.libraryPlaylists,
            ),
            _LibraryRow(
              icon: Icons.album,
              label: AppStrings.libraryAlbums,
              count: isEmpty ? 0 : library.savedAlbumCount,
              route: Routes.libraryAlbums,
            ),
            _LibraryRow(
              icon: Icons.person,
              label: AppStrings.libraryArtists,
              count: isEmpty ? 0 : library.followedArtistCount,
              route: Routes.libraryArtists,
            ),
            const SizedBox(height: AppSpacing.xl),
            if (!isEmpty) _RecentlyAddedGrid(entries: state.recentlyAdded),
          ],
        ),
      ),
    );
  }
}

class _LibraryRow extends StatelessWidget {
  const _LibraryRow({
    required this.icon,
    required this.label,
    required this.count,
    required this.route,
  });

  final IconData icon;
  final String label;
  final int count;
  final String route;

  @override
  Widget build(BuildContext context) {
    return ListTile(
      contentPadding: EdgeInsets.zero,
      leading: Icon(icon, color: AppColors.textSecondary),
      title: Text(label, style: AppTypography.rowTitle),
      trailing: Text('$count', style: AppTypography.rowSubtitle),
      onTap: () => context.go(route),
    );
  }
}

/// `D-47`: "Recently added" son los elementos que **este usuario** añadió hace
/// poco a **su** biblioteca. Nunca lo último descargado por otros en la
/// instancia: esa sección no existe en Melora.
class _RecentlyAddedGrid extends ConsumerWidget {
  const _RecentlyAddedGrid({required this.entries});

  final List<RecentlyAddedEntry> entries;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (entries.isEmpty) {
      return const SizedBox.shrink();
    }
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        const SectionHeader(
          title: AppStrings.libraryRecentlyAdded,
          isPrivateToUser: true,
        ),
        const SizedBox(height: AppSpacing.md),
        Wrap(
          spacing: AppSpacing.md,
          runSpacing: AppSpacing.md,
          children: <Widget>[
            for (final RecentlyAddedEntry entry in entries)
              _recentlyAddedCard(context, catalog, entry),
          ],
        ),
      ],
    );
  }

  Widget _recentlyAddedCard(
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
        final Album? album = albumId == null ? null : catalog.albumById(albumId);
        if (album == null) {
          return const SizedBox.shrink();
        }
        return AlbumCard(
          title: album.title,
          artistName: album.artistName,
          artworkId: album.artworkId,
          onTap: () => context.go(Routes.album(album.id)),
        );
      case LibraryItemKind.artist:
        final Artist? artist = catalog.artistById(entry.item.id);
        if (artist == null) {
          return const SizedBox.shrink();
        }
        return ArtistCard(
          name: artist.name,
          artworkId: artist.artworkId,
          onTap: () => context.go(Routes.artist(artist.id)),
        );
      case LibraryItemKind.playlist:
        return const SizedBox.shrink();
    }
  }
}

/// Estado vacío compartido por los índices de biblioteca.
class LibraryEmptyState extends StatelessWidget {
  const LibraryEmptyState({
    required this.icon,
    required this.title,
    super.key,
  });

  final IconData icon;
  final String title;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: EmptyState(
        icon: icon,
        title: title,
        shell: MeloraShell.mobile,
        actionLabel: AppStrings.navSearch,
        onActionTap: () => context.go(Routes.search),
      ),
    );
  }
}
