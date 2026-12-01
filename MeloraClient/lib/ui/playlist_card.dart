import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';
import '../app/theme/app_typography.dart';
import 'artwork_image.dart';
import 'playlist_cover.dart';

/// Presentaciones de una playlist.
enum PlaylistCardVariant {
  /// Tarjeta de 150 px con el título dentro de la portada: "Your playlists"
  /// de Home (M:L207-213).
  grid,

  /// Fila con portada de 48 px, título, subtítulo y `›`: la misma anatomía
  /// que las filas del hub de biblioteca (M:L404-411).
  listItem,
}

/// Playlist, con la portada que el prototipo le da: un degradado propio
/// (Gym con el de marca, Rock Classics con el de Metallica, Late Night con el
/// nocturno) y, en la tarjeta, el nombre escrito dentro.
///
/// `D-10` y `D-41` hacen que la portada de una playlist sea un mosaico de sus
/// primeras carátulas: con [tiles] (0, 1 o 4 ids de `artworkTiles`) la portada
/// es un [PlaylistCover]; sin ellas, el degradado de [gradientKey]. En la
/// rejilla el título y su sombreado van encima del mosaico.
class PlaylistCard extends StatelessWidget {
  const PlaylistCard({
    required this.title,
    required this.gradientKey,
    this.tiles = const <String>[],
    this.subtitle,
    this.variant = PlaylistCardVariant.grid,
    this.size = 150,
    this.onTap,
    super.key,
  });

  final String title;
  final String gradientKey;
  final List<String> tiles;
  final String? subtitle;
  final PlaylistCardVariant variant;
  final double size;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return switch (variant) {
      PlaylistCardVariant.grid => _grid(),
      PlaylistCardVariant.listItem => _listItem(),
    };
  }

  Widget _grid() {
    return GestureDetector(
      onTap: onTap,
      child: SizedBox(
        width: size,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Container(
              width: size,
              height: size,
              clipBehavior: Clip.antiAlias,
              decoration: BoxDecoration(
                gradient: AppGradients.cover(gradientKey),
                borderRadius: BorderRadius.circular(18),
                boxShadow: <BoxShadow>[
                  BoxShadow(
                    color: AppColors.heavyShadow,
                    blurRadius: 34,
                    offset: const Offset(0, 18),
                    spreadRadius: -20,
                  ),
                ],
              ),
              child: Stack(
                fit: StackFit.expand,
                children: <Widget>[
                  if (tiles.isNotEmpty)
                    PlaylistCover(
                      tiles: tiles,
                      gradientKey: gradientKey,
                      fallbackLabel: title,
                      size: size,
                      radius: BorderRadius.zero,
                      gloss: CoverGloss.none,
                      decorative: true,
                    ),
                  const DecoratedBox(
                    decoration: BoxDecoration(
                      gradient: AppGradients.playlistCardShade,
                    ),
                  ),
                  Padding(
                    padding: const EdgeInsets.all(12),
                    child: Align(
                      alignment: Alignment.bottomLeft,
                      child: Text(
                        title,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: AppTypography.mixTitle.copyWith(
                          color: AppColors.onAccent,
                          fontSize: 17,
                          letterSpacing: -0.5,
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
            if (subtitle != null) ...<Widget>[
              const SizedBox(height: 9),
              Text(
                subtitle!,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.cardSubtitle,
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _listItem() {
    return Material(
      type: MaterialType.transparency,
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(14),
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 64),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 8),
            child: Row(
              children: <Widget>[
                PlaylistCover(
                  tiles: tiles,
                  gradientKey: gradientKey,
                  fallbackLabel: title,
                  size: 48,
                  radius: BorderRadius.circular(14),
                  initialsFontSize: 15,
                  decorative: true,
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(
                        title,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: AppTypography.listTitle.copyWith(
                          fontSize: 15,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      if (subtitle != null) ...<Widget>[
                        const SizedBox(height: 3),
                        Text(subtitle!, style: AppTypography.rowSubtitle),
                      ],
                    ],
                  ),
                ),
                Icon(
                  Icons.chevron_right_rounded,
                  color: AppColors.textDisabled,
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
