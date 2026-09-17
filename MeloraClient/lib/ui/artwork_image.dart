import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../domain/artwork.dart';

/// Carátula de una pista, álbum, artista o playlist (`D-41`).
///
/// La imagen real es el diseño normal: siempre que exista un artwork
/// válido, es lo que se muestra. El respaldo de iniciales sobre un
/// degradado determinista es exactamente eso, un **respaldo**, y nunca debe
/// interpretarse como una decisión visual en sí misma; solo aparece cuando
/// no hay artwork, la carga falla o la referencia es inválida.
///
/// M0 no tiene red: la ruta "hay artwork" solo se resuelve si existe un
/// asset local declarado para `artworkId`. Como M0 todavía no empaqueta
/// artwork real, en la práctica esto cae siempre al respaldo, y ese es el
/// comportamiento esperado, no un fallo.
class ArtworkImage extends StatelessWidget {
  const ArtworkImage({
    required this.artworkId,
    required this.fallbackSeed,
    required this.fallbackText,
    this.size = AppSpacing.xxxl,
    this.radius,
    super.key,
  });

  /// Identificador del asset local de la carátula. `null` o vacío se trata
  /// como "no hay artwork" y va directo al respaldo.
  final String? artworkId;

  /// Id estable a partir del cual se elige el degradado de respaldo.
  /// Normalmente el mismo id de dominio (pista, álbum, artista...) que
  /// [artworkId].
  final String fallbackSeed;

  /// Texto legible del que se derivan las iniciales del respaldo.
  final String fallbackText;

  final double size;

  /// Radio de las esquinas. Si es `null`, usa un radio de fila razonable;
  /// quien pinta una tarjeta más grande debe pasar el radio de su propio
  /// contexto (móvil o desktop) desde `app/theme/`.
  final BorderRadius? radius;

  @override
  Widget build(BuildContext context) {
    final BorderRadius effectiveRadius =
        radius ?? BorderRadius.circular(AppSpacing.radiusRowMobile);
    final String? artworkId = this.artworkId;

    if (artworkId == null || artworkId.isEmpty) {
      return _fallback(effectiveRadius);
    }

    return ClipRRect(
      borderRadius: effectiveRadius,
      child: Image.asset(
        'assets/images/artwork/$artworkId.jpg',
        width: size,
        height: size,
        fit: BoxFit.cover,
        frameBuilder:
            (
              BuildContext context,
              Widget child,
              int? frame,
              bool wasSynchronouslyLoaded,
            ) {
              if (wasSynchronouslyLoaded || frame != null) {
                return child;
              }
              return _loadingPlaceholder();
            },
        errorBuilder:
            (BuildContext context, Object error, StackTrace? stackTrace) =>
                _fallback(effectiveRadius),
      ),
    );
  }

  /// Indicador discreto mientras se decodifica la imagen: mantiene el
  /// tamaño final para no dejar un hueco que salte cuando llegue el frame.
  Widget _loadingPlaceholder() {
    return Container(
      width: size,
      height: size,
      color: AppColors.surfaceSunken,
      alignment: Alignment.center,
      child: SizedBox(
        width: size * AppSpacing.artworkLoadingIndicatorSizeFactor,
        height: size * AppSpacing.artworkLoadingIndicatorSizeFactor,
        child: const CircularProgressIndicator(
          strokeWidth: AppSpacing.loadingIndicatorStrokeWidth,
          color: AppColors.textFaint,
        ),
      ),
    );
  }

  Widget _fallback(BorderRadius effectiveRadius) {
    final ArtworkFallback fallback = ArtworkFallback.derive(
      sourceId: fallbackSeed,
      text: fallbackText,
    );
    const List<LinearGradient> gradients = AppGradients.artworkFallbacks;
    final LinearGradient gradient =
        gradients[fallback.gradientIndex % gradients.length];

    return ClipRRect(
      borderRadius: effectiveRadius,
      child: Container(
        width: size,
        height: size,
        alignment: Alignment.center,
        decoration: BoxDecoration(gradient: gradient),
        child: Text(
          fallback.initials,
          style: AppTypography.rowTitle.copyWith(
            color: AppColors.textPrimary,
            fontSize: size * AppSpacing.artworkFallbackInitialsSizeFactor,
          ),
        ),
      ),
    );
  }
}
