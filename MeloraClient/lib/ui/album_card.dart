import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_typography.dart';
import '../domain/artwork.dart';
import 'artwork_image.dart';

/// Tarjeta de portada con título y subtítulo debajo: "Recently played",
/// "Because you played…", los álbumes de un artista y la rejilla "Recently
/// added" (M:L143-151, L189-197, L370-374, L418-422).
///
/// El prototipo usa varios tamaños (126, 132 y el ancho de una rejilla) y dos
/// intensidades de texto; todo llega por parámetro con los valores del HTML
/// por defecto.
class AlbumCard extends StatelessWidget {
  const AlbumCard({
    required this.title,
    required this.subtitle,
    this.artwork,
    this.artworkId,
    this.gradientKey,
    this.initials,
    this.size = 132,
    this.initialsFontSize,
    this.ring = false,
    this.compactText = false,
    this.circle = false,
    this.icon,
    this.onTap,
    super.key,
  });

  final String title;
  final String subtitle;
  final Artwork? artwork;

  /// Carátula del servidor: si viene, se pinta desde el `ArtworkStore` y
  /// [artwork] solo aporta el degradado de reserva.
  final String? artworkId;
  final String? gradientKey;
  final String? initials;

  /// Lado de la portada. `null` ocupa todo el ancho disponible, como en la
  /// rejilla "Recently added".
  final double? size;

  final double? initialsFontSize;

  /// Aro rosa de las recomendaciones de "Because you played…" (M:L190).
  final bool ring;

  /// Texto un punto más pequeño: los álbumes de un artista y la rejilla de
  /// biblioteca usan 13 / 11,5 px en vez de 13,5 / 12.
  final bool compactText;

  /// Portada redonda: los artistas de "Recently played".
  final bool circle;

  /// Icono en lugar de las iniciales: Liked Songs en «Recently played».
  final IconData? icon;

  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final String? serverArtworkId = artworkId;
    final Widget cover = LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        final double side = size ?? constraints.maxWidth;
        return DecoratedBox(
          decoration: BoxDecoration(
            shape: circle ? BoxShape.circle : BoxShape.rectangle,
            borderRadius: circle ? null : BorderRadius.circular(16),
            boxShadow: <BoxShadow>[
              if (ring)
                const BoxShadow(color: Color(0x59FF2D87), spreadRadius: 1),
              BoxShadow(
                color: AppColors.heavyShadow,
                blurRadius: 30,
                offset: const Offset(0, 16),
                spreadRadius: -18,
              ),
            ],
          ),
          child: serverArtworkId == null
              ? ArtworkImage(
                  artwork: artwork,
                  gradientKey: gradientKey,
                  initials: initials,
                  fallbackText: title,
                  size: side,
                  radius: BorderRadius.circular(16),
                  circle: circle,
                  icon: icon,
                  initialsFontSize:
                      initialsFontSize ?? (side * 0.227).clamp(20, 32),
                )
              : ArtworkImage.server(
                  artworkId: serverArtworkId,
                  gradientKey: gradientKey ?? artwork?.placeholderGradient,
                  initials: initials ?? artwork?.placeholderInitials,
                  fallbackText: title,
                  size: side,
                  radius: BorderRadius.circular(16),
                  circle: circle,
                  icon: icon,
                  initialsFontSize:
                      initialsFontSize ?? (side * 0.227).clamp(20, 32),
                ),
        );
      },
    );

    return GestureDetector(
      onTap: onTap,
      child: SizedBox(
        width: size,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            if (size != null)
              SizedBox(width: size, height: size, child: cover)
            else
              AspectRatio(aspectRatio: 1, child: cover),
            SizedBox(height: compactText ? 8 : 9),
            Text(
              title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: compactText
                  ? AppTypography.cardTitle.copyWith(fontSize: 13)
                  : AppTypography.cardTitle,
            ),
            const SizedBox(height: 2),
            Text(
              subtitle,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: compactText
                  ? AppTypography.cardSubtitle.copyWith(fontSize: 11.5)
                  : AppTypography.cardSubtitle,
            ),
          ],
        ),
      ),
    );
  }
}
