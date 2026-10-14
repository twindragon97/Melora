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
///
/// M6 §6.2/§6.5 (D-100): este es el artista **simulado**. El del catálogo
/// real vive en `features/catalog/catalog_artist_screen.dart` y comparte con
/// este las secciones de `artist_sections.dart` y las cadenas de
/// `detail_meta.dart`, para que las dos rutas no puedan pintarse distinto.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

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
import '../../ui/empty_state.dart';
import '../../ui/strings/app_strings.dart';
import 'artist_sections.dart';
import 'detail_meta.dart';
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

    final List<Album> albums = <Album>[
      for (final String id in artist.albumIds)
        if (catalog.albumById(id) case final Album album) album,
    ];
    final List<Artist> similarArtists = <Artist>[
      for (final String id in artist.similarArtistIds)
        if (catalog.artistById(id) case final Artist other) other,
    ];

    return DetailScaffold(
      list: list,
      kicker: AppStrings.detailKindArtist,
      meta: artistHeroMeta(
        albumCount: artist.albumIds.length,
        songCount: songCount,
      ),
      coverArtwork: catalog.artworkOf(artist.artworkId),
      circleCover: true,
      rowSubtitle: (Track track) => track.albumName ?? track.artistName,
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
        DiscographySection(
          albums: albums,
          artworkFor: catalog.artworkOf,
          routeFor: Routes.album,
        ),
        SimilarArtistsSection(
          artists: similarArtists,
          artworkFor: catalog.artworkOf,
          routeFor: Routes.artist,
        ),
      ],
    );
  }
}
