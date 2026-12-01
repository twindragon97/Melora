import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';
import '../app/theme/app_typography.dart';
import '../data/api/mixes_repository.dart' show MixKind, MixSummary;
import 'artwork_image.dart' show CoverGloss;
import 'playlist_cover.dart';
import 'strings/app_strings.dart';

/// Degradado de reserva de cada tipo de mix: es lo que se ve con 0 carátulas
/// y lo que asoma bajo el mosaico mientras carga.
String mixCoverGradientKey(MixKind kind) => switch (kind) {
  MixKind.daily => PlaylistCover.coverMixKey,
  MixKind.discovery => 'zep',
  MixKind.deepCuts => 'night',
  // Paleta del prototipo, sin repetir la de ninguna otra familia.
  MixKind.artist => 'puppets',
  MixKind.genre => 'thunder',
  MixKind.radio => 'queen',
};

/// Título de la tarjeta: el del servidor, o la reserva por `kind` y `slot`
/// con filas anteriores a 0051 o un servidor viejo.
String mixDisplayTitle(MixSummary mix) =>
    mix.title ?? AppStrings.mixCardTitle(mix.kind, mix.slot);

/// Tarjeta de mix de "Made for you" (M:L164-169): 212×238, radio 22 (16 en escritorio, D:L141), entera
/// de un degradado, con la insignia arriba a la izquierda y el título y la
/// descripción abajo.
///
/// Con [tiles] (0, 1 o 4 ids de carátula, D-303.9) el mosaico va debajo de la
/// capa de sombreado del diseño y el texto encima; sin ellas sólo se ve el
/// degradado.
class MixCard extends StatelessWidget {
  const MixCard({
    required this.badge,
    required this.title,
    required this.subtitle,
    required this.gradientKey,
    this.tiles = const <String>[],
    this.radius = 22,
    this.width = 212,
    this.height = 238,
    this.onTap,
    super.key,
  });

  final String badge;
  final String title;
  final String subtitle;
  final String gradientKey;
  final List<String> tiles;
  final double radius;
  final double width;
  final double height;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        width: width,
        height: height,
        clipBehavior: Clip.antiAlias,
        decoration: BoxDecoration(
          gradient: AppGradients.cover(gradientKey),
          borderRadius: BorderRadius.circular(radius),
          boxShadow: <BoxShadow>[
            BoxShadow(
              color: AppColors.elevationShadow,
              blurRadius: 44,
              offset: const Offset(0, 22),
              spreadRadius: -24,
            ),
          ],
        ),
        child: Stack(
          fit: StackFit.expand,
          children: <Widget>[
            if (tiles.isNotEmpty)
              // El mosaico es cuadrado y la tarjeta no: se centra y el
              // recorte del `Container` se lleva lo que sobra.
              OverflowBox(
                maxWidth: math.max(width, height),
                maxHeight: math.max(width, height),
                child: PlaylistCover(
                  tiles: tiles,
                  gradientKey: gradientKey,
                  fallbackLabel: title,
                  size: math.max(width, height),
                  radius: BorderRadius.zero,
                  gloss: CoverGloss.none,
                  decorative: true,
                ),
              ),
            const DecoratedBox(
              decoration: BoxDecoration(gradient: AppGradients.mixCardShade),
            ),
            Positioned(
              top: 14,
              left: 16,
              child: Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 11,
                  vertical: 5,
                ),
                decoration: BoxDecoration(
                  color: const Color(0x730A0B14),
                  borderRadius: BorderRadius.circular(99),
                ),
                child: Text(
                  badge.toUpperCase(),
                  style: AppTypography.badge.copyWith(
                    fontSize: 10.5,
                    fontWeight: FontWeight.w700,
                    color: const Color(0xEBFFFFFF),
                  ),
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                mainAxisAlignment: MainAxisAlignment.end,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    title,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: AppTypography.mixTitle.copyWith(
                      color: AppColors.onAccent,
                    ),
                  ),
                  const SizedBox(height: 7),
                  Text(
                    subtitle,
                    maxLines: 3,
                    overflow: TextOverflow.ellipsis,
                    style: AppTypography.caption.copyWith(
                      height: 1.4,
                      color: const Color(0xC7FFFFFF),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
