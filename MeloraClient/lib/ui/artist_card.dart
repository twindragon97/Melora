import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_typography.dart';
import '../domain/artwork.dart';
import 'artwork_image.dart';

/// Artista en círculo con su nombre debajo: "Similar artists" y el índice de
/// artistas seguidos (M:L385-388).
class ArtistCard extends StatelessWidget {
  const ArtistCard({
    required this.name,
    this.artwork,
    this.artworkId,
    this.diameter = 96,
    this.subtitle,
    this.onTap,
    super.key,
  });

  final String name;

  /// Segunda línea bajo el nombre (en los artistas seguidos, «N albums»).
  final String? subtitle;
  final Artwork? artwork;

  /// Carátula del servidor: si viene, se pinta desde el `ArtworkStore` y
  /// [artwork] solo aporta el degradado de reserva.
  final String? artworkId;

  /// Diámetro del círculo. `null` ocupa el ancho disponible.
  final double? diameter;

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
            LayoutBuilder(
              builder: (BuildContext context, BoxConstraints constraints) {
                final double side = diameter ?? constraints.maxWidth;
                final String? serverArtworkId = artworkId;
                if (serverArtworkId != null) {
                  return ArtworkImage.server(
                    artworkId: serverArtworkId,
                    gradientKey: artwork?.placeholderGradient,
                    initials: artwork?.placeholderInitials,
                    fallbackText: name,
                    size: side,
                    circle: true,
                    gloss: CoverGloss.none,
                    initialsFontSize: (side * 0.24).clamp(18, 30),
                  );
                }
                return ArtworkImage(
                  artwork: artwork,
                  fallbackText: name,
                  size: side,
                  circle: true,
                  gloss: CoverGloss.none,
                  initialsFontSize: (side * 0.24).clamp(18, 30),
                );
              },
            ),
            const SizedBox(height: 9),
            Text(
              name,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              textAlign: TextAlign.center,
              style: AppTypography.chip.copyWith(
                color: AppColors.textSecondary,
              ),
            ),
            if (subtitle != null) ...<Widget>[
              const SizedBox(height: 2),
              Text(
                subtitle!,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                textAlign: TextAlign.center,
                style: AppTypography.caption,
              ),
            ],
          ],
        ),
      ),
    );
  }
}
