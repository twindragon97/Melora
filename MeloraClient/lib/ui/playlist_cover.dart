import 'package:flutter/material.dart';

import '../app/theme/app_gradients.dart';
import 'artwork_image.dart';

/// Portada de una playlist: mosaico 2x2 con cuatro carátulas, una sola a
/// tamaño completo, o el degradado con iniciales de siempre (m28 §4.2).
///
/// Quien la use pasa los ids de `artworkTiles` (0, 1 o 4). Con otro número se
/// usa el primero: una composición intermedia no existe en el servidor.
class PlaylistCover extends StatelessWidget {
  const PlaylistCover({
    required this.tiles,
    required this.fallbackLabel,
    this.gradientKey,
    this.size = 48,
    this.radius,
    this.initialsFontSize,
    this.gloss = CoverGloss.cover,
    this.semanticLabel,
    super.key,
  });

  final List<String> tiles;

  /// Nombre de la playlist: da las iniciales del caso 0 y la etiqueta
  /// semántica.
  final String fallbackLabel;

  final String? gradientKey;
  final double size;
  final BorderRadius? radius;
  final double? initialsFontSize;
  final CoverGloss gloss;
  final String? semanticLabel;

  static const int mosaicTileCount = 4;

  @override
  Widget build(BuildContext context) {
    // R11: las dos señales, porque «Reducir movimiento» de iOS sólo llega por
    // `accessibilityFeatures`.
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    final Widget composition = KeyedSubtree(
      key: ValueKey<String>(_compositionKey()),
      child: _composition(),
    );
    return Semantics(
      label: semanticLabel ?? 'Portada de $fallbackLabel',
      image: true,
      excludeSemantics: true,
      child: SizedBox(
        width: size,
        height: size,
        child: reduceMotion
            ? composition
            : AnimatedSwitcher(
                duration: artworkFadeDuration,
                child: composition,
              ),
      ),
    );
  }

  String _compositionKey() {
    if (tiles.length == mosaicTileCount) return 'mosaic:${tiles.join('|')}';
    if (tiles.isNotEmpty) return 'single:${tiles.first}';
    return 'empty';
  }

  Widget _composition() {
    if (tiles.length == mosaicTileCount) return _mosaic();
    if (tiles.isNotEmpty) {
      return ArtworkImage.server(
        artworkId: tiles.first,
        fallbackText: fallbackLabel,
        gradientKey: gradientKey,
        size: size,
        radius: radius,
        initialsFontSize: initialsFontSize,
        gloss: gloss,
      );
    }
    return ArtworkImage(
      fallbackText: fallbackLabel,
      gradientKey: gradientKey,
      size: size,
      radius: radius,
      initialsFontSize: initialsFontSize,
      gloss: gloss,
    );
  }

  /// Un único recorte y un único brillo para el conjunto; las celdas van sin
  /// radio, sin brillo y sin iniciales (una celda vacía enseña el degradado).
  Widget _mosaic() {
    final double cellSize = size / 2;
    return ClipRRect(
      borderRadius: radius ?? BorderRadius.circular(size * 0.23),
      child: SizedBox(
        width: size,
        height: size,
        child: Stack(
          fit: StackFit.expand,
          children: <Widget>[
            Column(
              children: <Widget>[
                for (int row = 0; row < 2; row++)
                  Row(
                    children: <Widget>[
                      for (int column = 0; column < 2; column++)
                        _cell(tiles[row * 2 + column], cellSize),
                    ],
                  ),
              ],
            ),
            if (gloss != CoverGloss.none)
              IgnorePointer(
                child: DecoratedBox(
                  decoration: BoxDecoration(
                    gradient: gloss == CoverGloss.row
                        ? AppGradients.rowCoverGloss
                        : AppGradients.coverGloss,
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _cell(String artworkId, double cellSize) {
    return ArtworkImage.server(
      artworkId: artworkId,
      fallbackText: fallbackLabel,
      fallbackSeed: fallbackLabel,
      gradientKey: gradientKey,
      size: cellSize,
      radius: BorderRadius.zero,
      gloss: CoverGloss.none,
      showInitials: false,
    );
  }
}
