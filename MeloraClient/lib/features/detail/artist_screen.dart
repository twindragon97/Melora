/// Pantalla de artista (`m0-client-architecture.md` §9.1 #7, bloque B6c).
///
/// `D-08`: enseña la discografía completa que da la fuente de metadatos, y
/// distingue con claridad qué pistas ya están en la pool global y cuáles hay
/// que descargar — eso lo resuelve cada `TrackRow` con su estado proyectado.
///
/// `D-12`: seguir a un artista es un dato **privado por usuario**.
///
/// `D-32`: si la fuente real no da un dato de forma fiable, **no se enseña**.
/// Por eso `monthlyListeners` es nulo en el mock y aquí simplemente no se
/// pinta: no se inventa un número ni se deja un cero.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/album.dart';
import '../../domain/artist.dart';
import '../../domain/track_list.dart';
import '../../state/catalog_controller.dart';
import '../../state/library_controller.dart';
import '../../ui/album_card.dart';
import '../../ui/artist_card.dart';
import '../../ui/empty_state.dart';
import '../../ui/ghost_button.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';
import 'detail_scaffold.dart';

class ArtistScreen extends ConsumerWidget {
  const ArtistScreen({required this.artistId, super.key});

  final String artistId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final Artist? artist = catalog.artistById(artistId);

    if (artist == null) {
      return const Scaffold(
        body: Center(
          child: EmptyState(
            icon: Icons.person_outline,
            title: AppStrings.artistNotFound,
            shell: MeloraShell.mobile,
          ),
        ),
      );
    }

    final LibraryState library = ref.watch(libraryControllerProvider);
    final bool isFollowed = library.followedArtistIds.contains(artist.id);

    final TrackList list = buildDetailTrackList(
      ref,
      id: artist.id,
      kind: TrackListKind.artist,
      title: artist.name,
      // `monthlyListeners` es nulo: no hay subtítulo inventado.
      subtitle: null,
      artworkId: artist.artworkId,
      trackIds: artist.topTrackIds,
    );

    return DetailScaffold(
      list: list,
      heroActions: <Widget>[
        PlayAndShuffleButtons(list: list),
        DownloadAllButton(list: list),
        GhostButton(
          label: isFollowed
              ? AppStrings.artistUnfollow
              : AppStrings.artistFollow,
          shell: MeloraShell.mobile,
          onPressed: () => ref
              .read(libraryControllerProvider.notifier)
              .toggleFollowedArtist(artist.id),
        ),
      ],
      extraSections: <Widget>[
        _DiscographySection(artist: artist, catalog: catalog),
        _SimilarArtistsSection(artist: artist, catalog: catalog),
      ],
    );
  }
}

class _DiscographySection extends StatelessWidget {
  const _DiscographySection({required this.artist, required this.catalog});

  final Artist artist;
  final CatalogController catalog;

  @override
  Widget build(BuildContext context) {
    if (artist.albumIds.isEmpty) {
      return const SizedBox.shrink();
    }
    return Padding(
      padding: const EdgeInsets.fromLTRB(
        AppSpacing.lg,
        AppSpacing.xl,
        AppSpacing.lg,
        0,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const SectionHeader(title: AppStrings.artistDiscography),
          const SizedBox(height: AppSpacing.md),
          SizedBox(
            height: AppSpacing.albumCardSizeMobileDefault + AppSpacing.xxl,
            child: ListView.separated(
              scrollDirection: Axis.horizontal,
              itemCount: artist.albumIds.length,
              separatorBuilder: (_, _) => const SizedBox(width: AppSpacing.md),
              itemBuilder: (BuildContext context, int index) {
                final Album? album = catalog.albumById(artist.albumIds[index]);
                if (album == null) {
                  return const SizedBox.shrink();
                }
                return AlbumCard(
                  title: album.title,
                  artistName: album.artistName,
                  artworkId: album.artworkId,
                  onTap: () => context.go(Routes.album(album.id)),
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}

class _SimilarArtistsSection extends StatelessWidget {
  const _SimilarArtistsSection({required this.artist, required this.catalog});

  final Artist artist;
  final CatalogController catalog;

  @override
  Widget build(BuildContext context) {
    if (artist.similarArtistIds.isEmpty) {
      return const SizedBox.shrink();
    }
    return Padding(
      padding: const EdgeInsets.fromLTRB(
        AppSpacing.lg,
        AppSpacing.xl,
        AppSpacing.lg,
        0,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const SectionHeader(title: AppStrings.artistSimilarArtists),
          const SizedBox(height: AppSpacing.md),
          SizedBox(
            height: AppSpacing.artistCardDiameterMobile + AppSpacing.xxl,
            child: ListView.separated(
              scrollDirection: Axis.horizontal,
              itemCount: artist.similarArtistIds.length,
              separatorBuilder: (_, _) => const SizedBox(width: AppSpacing.md),
              itemBuilder: (BuildContext context, int index) {
                final Artist? similar = catalog.artistById(
                  artist.similarArtistIds[index],
                );
                if (similar == null) {
                  return const SizedBox.shrink();
                }
                return ArtistCard(
                  name: similar.name,
                  artworkId: similar.artworkId,
                  onTap: () => context.go(Routes.artist(similar.id)),
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}
