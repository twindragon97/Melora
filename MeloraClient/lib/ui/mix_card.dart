import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import 'playlist_card.dart' show buildCoverMosaic;
import 'strings/app_strings.dart';

/// Tarjeta de mix del sistema: mosaico de portada, insignia "Mix" y, cuando
/// viene, la atribución de Last.fm.
///
/// Usa el mismo mosaico por defecto que [PlaylistCard] cuando el mix no
/// tiene portada propia (`m0-client-architecture.md`, bloque B4b).
/// [attribution] es opcional: cuando es `null` no se reserva una línea en
/// blanco, la tarjeta simplemente no crece esa altura.
class MixCard extends StatelessWidget {
  const MixCard({
    required this.title,
    this.coverArtworkIds = const <String>[],
    this.attribution,
    this.width = AppSpacing.mixCardWidthMobile,
    this.height = AppSpacing.mixCardHeightMobile,
    this.radius,
    this.onTap,
    super.key,
  });

  final String title;
  final List<String> coverArtworkIds;

  /// Atribución obligatoria de Last.fm donde se muestran mixes y
  /// recomendaciones (`D-50`). `null` mientras no aplique.
  final String? attribution;
  final double width;
  final double height;
  final BorderRadius? radius;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final BorderRadius effectiveRadius =
        radius ?? BorderRadius.circular(AppSpacing.radiusCardMobileLarge);
    final String? attribution = this.attribution;

    return GestureDetector(
      onTap: onTap,
      // El alto es un mínimo, no un máximo: fija el tamaño de la
      // especificación cuando el contenido cabe, pero no fuerza un
      // `RenderFlex` a desbordar si el texto real (fuente del sistema
      // mientras no se empaquete Plus Jakarta Sans, ver `app_typography.dart`)
      // necesita algo más de alto que el valor nominal.
      child: ConstrainedBox(
        constraints: BoxConstraints(
          minWidth: width,
          maxWidth: width,
          minHeight: height,
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Stack(
              children: <Widget>[
                buildCoverMosaic(
                  coverArtworkIds: coverArtworkIds,
                  size: width,
                  radius: effectiveRadius,
                  fallbackSeed: title,
                  fallbackText: title,
                ),
                const Positioned(
                  top: AppSpacing.sm,
                  left: AppSpacing.sm,
                  child: _MixBadge(),
                ),
              ],
            ),
            const SizedBox(height: AppSpacing.sm),
            Text(
              title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: AppTypography.rowTitle,
            ),
            if (attribution != null) ...<Widget>[
              const SizedBox(height: AppSpacing.xs),
              Text(
                attribution,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.caption,
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _MixBadge extends StatelessWidget {
  const _MixBadge();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: AppSpacing.sm,
        vertical: AppSpacing.xs,
      ),
      decoration: BoxDecoration(
        color: AppColors.surfaceSunken,
        borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
      ),
      child: const Text(AppStrings.mixBadgeLabel, style: AppTypography.caption),
    );
  }
}
