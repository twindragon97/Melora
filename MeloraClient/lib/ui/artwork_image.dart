import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';
import '../app/theme/app_typography.dart';
import '../domain/artwork.dart';
import 'equalizer_bars.dart';

/// Qué brillo lleva la portada encima. El prototipo usa dos intensidades: una
/// para portadas sueltas y otra, algo más suave, para la miniatura de una fila.
enum CoverGloss { none, cover, row }

/// Portada de una pista, álbum, artista o playlist.
///
/// Reproduce el "cover tile" del prototipo: un degradado propio del artista o
/// del álbum, un brillo diagonal encima y dos iniciales en blanco. El prototipo
/// no contiene ninguna imagen, y por decisión del owner (2026-09-21) M0 dibuja
/// las portadas exactamente así. Cuando MeloraServer sirva la carátula real
/// (`D-41`), la imagen irá encima de esto y este dibujo quedará como respaldo
/// para cuando falte o esté cargando.
///
/// El degradado y las iniciales se resuelven en este orden:
/// 1. [gradientKey] e [initials], si quien pinta los pasa (playlists, mixes);
/// 2. los que trae [artwork] (`Artwork.placeholderGradient` e
///    `Artwork.placeholderInitials`), que es lo normal para pistas, álbumes y
///    artistas;
/// 3. derivados de [fallbackText], para lo que no tenga nada de lo anterior.
class ArtworkImage extends StatelessWidget {
  const ArtworkImage({
    required this.fallbackText,
    this.artwork,
    this.artworkId,
    this.fallbackSeed,
    this.gradientKey,
    this.initials,
    this.size = 48,
    this.radius,
    this.initialsFontSize,
    this.gloss = CoverGloss.cover,
    this.dimmed = false,
    this.nowPlaying = false,
    this.isPlaying = true,
    this.circle = false,
    this.icon,
    super.key,
  });

  /// Texto legible del que salen las iniciales si nadie las da.
  final String fallbackText;

  final Artwork? artwork;

  /// Id del artwork cuando quien pinta no tiene el [Artwork] completo. Solo se
  /// usa como semilla estable del degradado de respaldo.
  final String? artworkId;

  /// Semilla estable del degradado de respaldo. Por defecto, el id del
  /// artwork o el texto.
  final String? fallbackSeed;

  final String? gradientKey;
  final String? initials;
  final double size;

  /// Radio de las esquinas. Ignorado si [circle] es `true`.
  final BorderRadius? radius;

  /// Tamaño de las iniciales. Por defecto, en la proporción que usa el
  /// prototipo para cada tamaño de portada.
  final double? initialsFontSize;

  final CoverGloss gloss;

  /// Pista no disponible o fallida: la portada se apaga (`TrackRow.dc.html`).
  final bool dimmed;

  /// Pista sonando: velo oscuro y ecualizador encima de la portada.
  final bool nowPlaying;

  /// Con [nowPlaying], si suena de verdad. En pausa el ecualizador se queda
  /// quieto y vuelve a moverse al reanudar, igual que el prototipo.
  final bool isPlaying;

  /// Portada circular, como la de un artista.
  final bool circle;

  /// Icono centrado en lugar de las iniciales (la portada de Liked Songs, que
  /// no es de nadie y no tiene nombre del que sacarlas).
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    final BorderRadius borderRadius = circle
        ? BorderRadius.circular(size / 2)
        : radius ?? BorderRadius.circular(size * 0.23);

    return ClipRRect(
      borderRadius: borderRadius,
      child: SizedBox(
        width: size,
        height: size,
        child: Stack(
          fit: StackFit.expand,
          children: <Widget>[
            DecoratedBox(decoration: BoxDecoration(gradient: _gradient())),
            if (gloss != CoverGloss.none)
              DecoratedBox(
                decoration: BoxDecoration(
                  gradient: gloss == CoverGloss.row
                      ? AppGradients.rowCoverGloss
                      : AppGradients.coverGloss,
                ),
              ),
            // Sonando, el prototipo quita las iniciales y deja solo el ecualizador
            // (`TrackRow.dc.html`).
            if (!nowPlaying && icon != null)
              Center(
                child: Icon(
                  icon,
                  size: size * 0.42,
                  color: AppColors.textPrimary,
                ),
              )
            else if (!nowPlaying)
              Center(
                child: Text(
                  _initials(),
                  style: AppTypography.coverInitials.copyWith(
                    fontSize: initialsFontSize ?? _defaultInitialsSize(),
                    letterSpacing:
                        -(initialsFontSize ?? _defaultInitialsSize()) * 0.035,
                  ),
                ),
              ),
            if (dimmed) const ColoredBox(color: AppColors.coverDim),
            if (nowPlaying)
              ColoredBox(
                color: AppColors.coverNowPlaying,
                child: Align(
                  alignment: Alignment.bottomCenter,
                  child: Padding(
                    padding: EdgeInsets.only(bottom: size * 0.3),
                    child: EqualizerBars(isAnimating: isPlaying),
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }

  LinearGradient _gradient() {
    final String? key = gradientKey ?? artwork?.placeholderGradient;
    if (key != null) {
      return AppGradients.cover(key);
    }
    final ArtworkFallback fallback = ArtworkFallback.derive(
      sourceId: fallbackSeed ?? artwork?.id ?? artworkId ?? fallbackText,
      text: fallbackText,
    );
    final List<LinearGradient> palette = AppGradients.artworkFallbacks;
    return palette[fallback.gradientIndex % palette.length];
  }

  String _initials() {
    final String? explicit = initials ?? artwork?.placeholderInitials;
    if (explicit != null && explicit.isNotEmpty) {
      return explicit;
    }
    return ArtworkFallback.derive(
      sourceId: fallbackText,
      text: fallbackText,
    ).initials;
  }

  /// Proporción que usa el prototipo: 15 px sobre 48, 30 sobre 132, 36 sobre
  /// 128 en el hero, 76 en el reproductor. Queda alrededor de un cuarto del
  /// lado.
  double _defaultInitialsSize() => (size * 0.24).clamp(11, 80);
}
