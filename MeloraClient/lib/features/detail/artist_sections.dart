/// Secciones del hero de artista que comparten el artista simulado
/// (`artist_screen.dart`) y el del catálogo real
/// (`features/catalog/catalog_artist_screen.dart`, M6 §6.2): "Albums" y
/// "Similar artists". La única diferencia entre las dos rutas es de dónde
/// sale la lista ya resuelta y hacia qué ruta navega cada tarjeta -- nunca
/// cómo se dibujan, así que viven aquí una sola vez.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/album.dart';
import '../../domain/artist.dart';
import '../../domain/artwork.dart';
import '../../ui/album_card.dart';
import '../../ui/artist_card.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';
import '../common/desktop_page.dart';
import '../common/desktop_tiles.dart';
import '../common/page_layout.dart';

/// Carrusel "Albums" (M:L365-378 / D:L510-521): tarjetas de 126 px en móvil,
/// rejilla de 160 px en escritorio, año debajo en las dos.
class DiscographySection extends ConsumerWidget {
  const DiscographySection({
    required this.albums,
    this.artworkFor,
    required this.routeFor,
    super.key,
  });

  final List<Album> albums;
  /// Solo el camino simulado: aporta el degradado de reserva de la maqueta.
  final Artwork? Function(String? artworkId)? artworkFor;

  /// Ruta de un álbum, distinta en el camino simulado (`Routes.album`) y en
  /// el real (`Routes.catalogAlbum`).
  final String Function(String albumId) routeFor;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (albums.isEmpty) {
      return const SizedBox.shrink();
    }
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
                  onTap: () => context.go(routeFor(album.id)),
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
                artwork: artworkFor?.call(album.artworkId),
                artworkId: album.artworkId,
                size: 126,
                initialsFontSize: 27,
                compactText: true,
                onTap: () => context.push(routeFor(album.id)),
              ),
          ],
        ),
      ],
    );
  }
}

/// Carrusel "Similar artists" (M:L380-392 / D:L524-536): círculos de 96 px en
/// móvil, 108 px en escritorio.
///
/// El catálogo real de M6 nunca produce artistas similares (D-99: no hay
/// fuente de similitud hasta M11/M21) -- [artists] llega vacía y la sección
/// se oculta sola, igual que ya hacía en M0. No hace falta un caso especial
/// para el camino nuevo.
class SimilarArtistsSection extends ConsumerWidget {
  const SimilarArtistsSection({
    required this.artists,
    this.artworkFor,
    required this.routeFor,
    super.key,
  });

  final List<Artist> artists;
  /// Solo el camino simulado: aporta el degradado de reserva de la maqueta.
  final Artwork? Function(String? artworkId)? artworkFor;
  final String Function(String artistId) routeFor;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (artists.isEmpty) {
      return const SizedBox.shrink();
    }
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
              for (final Artist other in artists)
                DesktopArtistTile(
                  name: other.name,
                  artworkId: other.artworkId,
                  onTap: () => context.go(routeFor(other.id)),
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
            for (final Artist other in artists)
              ArtistCard(
                name: other.name,
                artwork: artworkFor?.call(other.artworkId),
                artworkId: other.artworkId,
                onTap: () => context.push(routeFor(other.id)),
              ),
          ],
        ),
      ],
    );
  }
}
