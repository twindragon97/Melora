import 'package:flutter/material.dart';

import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import 'artwork_image.dart';

/// Tarjeta cuadrada de álbum: carátula, título y artista.
///
/// [size] es parametrizable (126-150 px en móvil según la especificación;
/// una rejilla de desktop pasa el ancho de su propia columna).
class AlbumCard extends StatelessWidget {
  const AlbumCard({
    required this.title,
    required this.artistName,
    required this.artworkId,
    this.size = AppSpacing.albumCardSizeMobileDefault,
    this.radius,
    this.onTap,
    super.key,
  });

  final String title;
  final String artistName;
  final String? artworkId;
  final double size;

  /// Radio de la carátula. `null` usa el radio de tarjeta de móvil.
  final BorderRadius? radius;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final BorderRadius effectiveRadius =
        radius ?? BorderRadius.circular(AppSpacing.radiusCardMobileLarge);

    return GestureDetector(
      onTap: onTap,
      child: SizedBox(
        width: size,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            ArtworkImage(
              artworkId: artworkId,
              fallbackSeed: artworkId ?? title,
              fallbackText: title,
              size: size,
              radius: effectiveRadius,
            ),
            const SizedBox(height: AppSpacing.sm),
            Text(
              title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: AppTypography.rowTitle,
            ),
            Text(
              artistName,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: AppTypography.rowSubtitle,
            ),
          ],
        ),
      ),
    );
  }
}
