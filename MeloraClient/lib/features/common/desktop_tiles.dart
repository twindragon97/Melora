/// Tiles de álbum y artista de escritorio: rejilla de álbumes de 160 px y
/// círculos de artista de 108 px (D:L514-533). Los usan Búsqueda, el detalle
/// de artista y la Biblioteca.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../domain/album.dart';
import '../../domain/artwork.dart';
import '../../state/catalog_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/hoverable.dart';

/// Artista en círculo de 108 px (D:L529-533).
class DesktopArtistTile extends ConsumerWidget {
  const DesktopArtistTile({
    required this.name,
    required this.artworkId,
    required this.onTap,
    super.key,
  });

  final String name;
  final String? artworkId;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Artwork? mockArtwork = ref
        .read(catalogControllerProvider.notifier)
        .artworkOf(artworkId);
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => SizedBox(
        width: 108,
        child: Column(
          children: <Widget>[
            Opacity(
              opacity: hovered ? 0.88 : 1,
              child: ArtworkImage.server(
                artworkId: artworkId,
                gradientKey: mockArtwork?.placeholderGradient,
                initials: mockArtwork?.placeholderInitials,
                fallbackText: name,
                size: 108,
                circle: true,
                initialsFontSize: 26,
              ),
            ),
            const SizedBox(height: 10),
            Text(
              name,
              textAlign: TextAlign.center,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: AppTypography.listTitle.copyWith(
                fontSize: 12.5,
                color: AppColors.textSecondary,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Álbum en rejilla de 160 px (D:L514-519).
class DesktopAlbumTile extends ConsumerWidget {
  const DesktopAlbumTile({
    required this.album,
    required this.onTap,
    this.subtitle,
    super.key,
  });

  final Album album;
  final VoidCallback onTap;

  /// Segunda línea; por defecto, el artista.
  final String? subtitle;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Artwork? mockArtwork = ref
        .read(catalogControllerProvider.notifier)
        .artworkOf(album.artworkId);
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) =>
                Opacity(
                  opacity: hovered ? 0.88 : 1,
                  child: ArtworkImage.server(
                    artworkId: album.artworkId,
                    gradientKey: mockArtwork?.placeholderGradient,
                    initials: mockArtwork?.placeholderInitials,
                    fallbackText: album.title,
                    size: constraints.maxWidth,
                    radius: BorderRadius.circular(13),
                    initialsFontSize: 30,
                  ),
                ),
          ),
          const SizedBox(height: 9),
          Text(
            album.title,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: AppTypography.cardTitle.copyWith(fontSize: 13),
          ),
          const SizedBox(height: 2),
          Text(
            subtitle ?? album.artistName,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: AppTypography.caption.copyWith(fontSize: 11.5),
          ),
        ],
      ),
    );
  }
}
