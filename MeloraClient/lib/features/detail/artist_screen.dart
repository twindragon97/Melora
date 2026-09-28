/// Artista (M:L1170-1178 sobre la plantilla de detalle): portada circular,
/// canciones populares con el álbum como segunda línea, carrusel de álbumes y
/// artistas similares.
///
/// Diferencias deliberadas con el prototipo:
/// - `D-52` / `D-32`: el prototipo ponía "1.4M monthly listeners". La fuente
///   real no da ese dato de forma fiable y no se inventa; la meta dice cuántos
///   álbumes y canciones hay.
/// - `D-12`: seguir a un artista entra en v1 como dato **privado**. Va como un
///   botón cuadrado más en el hero.
/// - `D-08`: la discografía es la completa que da la fuente de metadatos, y
///   cada fila dice si su pista está en el servidor o hay que descargarla.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/album.dart';
import '../../domain/artist.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../state/catalog_controller.dart';
import '../../state/library_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/album_card.dart';
import '../../ui/artist_card.dart';
import '../../ui/empty_state.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';
import '../common/desktop_page.dart';
import '../common/desktop_tiles.dart';
import '../common/page_layout.dart';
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
        backgroundColor: AppColors.app,
        body: Center(
          child: EmptyState(
            icon: Icons.person_outline,
            title: AppStrings.artistNotFound,
            shell: MeloraShell.mobile,
          ),
        ),
      );
    }

    final bool isFollowed = ref
        .watch(libraryControllerProvider)
        .followedArtistIds
        .contains(artist.id);
    final int songCount = catalog.tracksOfArtist(artist.id).length;

    final TrackList list = buildDetailTrackList(
      ref,
      id: artist.id,
      kind: TrackListKind.artist,
      title: artist.name,
      artworkId: artist.artworkId,
      trackIds: artist.topTrackIds,
    );

    return DetailScaffold(
      list: list,
      kicker: AppStrings.detailKindArtist,
      meta: <String>[
        AppStrings.artistAlbumCount(artist.albumIds.length),
        AppStrings.playlistTrackCountLabel(songCount),
      ].join(' · '),
      coverArtwork: catalog.artworkOf(artist.artworkId),
      circleCover: true,
      rowSubtitle: (Track track) => track.albumName,
      extraButtons: <Widget>[
        HeroSquareButton(
          icon: isFollowed
              ? Icons.how_to_reg_rounded
              : Icons.person_add_alt_1_outlined,
          tooltip: isFollowed
              ? AppStrings.artistFollowingState
              : AppStrings.artistFollow,
          active: isFollowed,
          onPressed: () {
            ref
                .read(libraryControllerProvider.notifier)
                .toggleFollowedArtist(artist.id);
            ref
                .read(toastControllerProvider.notifier)
                .show(
                  isFollowed
                      ? AppStrings.artistUnfollowed(artist.name)
                      : AppStrings.artistFollowed(artist.name),
                );
          },
        ),
      ],
      extraSections: <Widget>[
        _Albums(artist: artist, catalog: catalog),
        _SimilarArtists(artist: artist, catalog: catalog),
      ],
    );
  }
}

/// Carrusel "Albums" (M:L365-378): tarjetas de 126 px con el año debajo.
class _Albums extends ConsumerWidget {
  const _Albums({required this.artist, required this.catalog});

  final Artist artist;
  final CatalogController catalog;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final List<Album> albums = <Album>[
      for (final String id in artist.albumIds)
        if (catalog.albumById(id) != null) catalog.albumById(id)!,
    ];
    if (albums.isEmpty) {
      return const SizedBox.shrink();
    }
    // Escritorio (D:L510-521): rejilla de 160 px con el año debajo.
    if (ref.watch(meloraShellProvider) == MeloraShell.desktop) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          const DesktopSectionTitle(title: AppStrings.artistDiscography),
          const SizedBox(height: 14),
          DesktopGrid(
            minTileWidth: 160,
            gap: 16,
            children: <Widget>[
              for (final Album album in albums)
                DesktopAlbumTile(
                  album: album,
                  subtitle: albumYearLabel(album),
                  onTap: () => context.go(Routes.album(album.id)),
                ),
            ],
          ),
        ],
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        const Padding(
          padding: EdgeInsets.symmetric(horizontal: pageSideGap),
          child: SectionHeader(title: AppStrings.artistDiscography),
        ),
        const SizedBox(height: 13),
        Rail(
          children: <Widget>[
            for (final Album album in albums)
              AlbumCard(
                title: album.title,
                subtitle: albumYearLabel(album),
                artwork: catalog.artworkOf(album.artworkId),
                size: 126,
                initialsFontSize: 27,
                compactText: true,
                onTap: () => context.push(Routes.album(album.id)),
              ),
          ],
        ),
      ],
    );
  }
}

/// Carrusel "Similar artists" (M:L380-392): círculos de 96 px.
class _SimilarArtists extends ConsumerWidget {
  const _SimilarArtists({required this.artist, required this.catalog});

  final Artist artist;
  final CatalogController catalog;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final List<Artist> similar = <Artist>[
      for (final String id in artist.similarArtistIds)
        if (catalog.artistById(id) != null) catalog.artistById(id)!,
    ];
    if (similar.isEmpty) {
      return const SizedBox.shrink();
    }
    // Escritorio (D:L524-536): círculos de 108 px.
    if (ref.watch(meloraShellProvider) == MeloraShell.desktop) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          const DesktopSectionTitle(title: AppStrings.artistSimilarArtists),
          const SizedBox(height: 14),
          Wrap(
            spacing: 18,
            runSpacing: 18,
            children: <Widget>[
              for (final Artist other in similar)
                DesktopArtistTile(
                  name: other.name,
                  artworkId: other.artworkId,
                  onTap: () => context.go(Routes.artist(other.id)),
                ),
            ],
          ),
        ],
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        const Padding(
          padding: EdgeInsets.symmetric(horizontal: pageSideGap),
          child: SectionHeader(title: AppStrings.artistSimilarArtists),
        ),
        const SizedBox(height: 13),
        Rail(
          gap: 14,
          children: <Widget>[
            for (final Artist other in similar)
              ArtistCard(
                name: other.name,
                artwork: catalog.artworkOf(other.artworkId),
                onTap: () => context.push(Routes.artist(other.id)),
              ),
          ],
        ),
      ],
    );
  }
}
