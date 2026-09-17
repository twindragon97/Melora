import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import 'artwork_image.dart';

/// Acceso rápido horizontal del sidebar/home de desktop: carátula cuadrada
/// a la izquierda y título, sobre una superficie elevada.
class QuickShortcutCard extends StatelessWidget {
  const QuickShortcutCard({
    required this.title,
    this.artworkId,
    this.onTap,
    super.key,
  });

  final String title;
  final String? artworkId;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final BorderRadius cardRadius = BorderRadius.circular(
      AppSpacing.radiusCardDesktopSmall,
    );

    return InkWell(
      onTap: onTap,
      borderRadius: cardRadius,
      child: Container(
        height: AppSpacing.quickShortcutHeight,
        decoration: BoxDecoration(
          color: AppColors.surfaceRaised,
          borderRadius: cardRadius,
        ),
        padding: const EdgeInsets.only(right: AppSpacing.md),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            ArtworkImage(
              artworkId: artworkId,
              fallbackSeed: artworkId ?? title,
              fallbackText: title,
              size: AppSpacing.quickShortcutHeight,
              radius: const BorderRadius.horizontal(
                left: Radius.circular(AppSpacing.radiusCardDesktopSmall),
              ),
            ),
            const SizedBox(width: AppSpacing.md),
            Flexible(
              child: Text(
                title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.rowTitle,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
