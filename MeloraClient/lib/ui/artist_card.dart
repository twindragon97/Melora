import 'package:flutter/material.dart';

import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import 'artwork_image.dart';

/// Tarjeta circular de artista: carátula redonda y nombre.
///
/// [diameter] es 96 px en móvil (valor por defecto) y 108 px en desktop
/// (`AppSpacing.artistCardDiameterDesktop`), según la especificación.
class ArtistCard extends StatelessWidget {
  const ArtistCard({
    required this.name,
    required this.artworkId,
    this.diameter = AppSpacing.artistCardDiameterMobile,
    this.onTap,
    super.key,
  });

  final String name;
  final String? artworkId;
  final double diameter;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: SizedBox(
        width: diameter,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            ArtworkImage(
              artworkId: artworkId,
              fallbackSeed: artworkId ?? name,
              fallbackText: name,
              size: diameter,
              radius: BorderRadius.circular(diameter / 2),
            ),
            const SizedBox(height: AppSpacing.sm),
            Text(
              name,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              textAlign: TextAlign.center,
              style: AppTypography.rowTitle,
            ),
          ],
        ),
      ),
    );
  }
}
