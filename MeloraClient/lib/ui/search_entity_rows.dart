import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import 'artwork_image.dart';
import 'hoverable.dart';

/// Filas de artista y de álbum de la búsqueda (M7 C1).
///
/// El HTML no las diseña: reutilizan las medidas y tipografías de la fila de
/// pista (`TrackRow` en móvil, `TrackTableRow` en escritorio) y la portada
/// sin imagen de D-143, es decir, el degradado con iniciales de
/// [ArtworkImage]. Una sola fila por tipo sirve para resultados locales y
/// externos: solo reciben texto ya compuesto y un [onTap]; quien las usa
/// decide a dónde navega (catálogo local con `Routes.catalogArtist` /
/// `Routes.catalogAlbum`, o la página externa con su `browse_id`).

/// Fila de artista: portada circular y nombre. [subtitle] es opcional (por
/// ejemplo, la desambiguación de un artista local).
class SearchArtistRow extends StatelessWidget {
  const SearchArtistRow({
    required this.name,
    required this.shell,
    this.subtitle,
    this.artworkId,
    this.onTap,
    super.key,
  });

  final String name;
  final String? subtitle;

  /// Carátula del servidor; sin ella, las iniciales.
  final String? artworkId;
  final MeloraShell shell;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return _SearchEntityRow(
      title: name,
      subtitle: subtitle,
      artworkId: artworkId,
      shell: shell,
      circleArtwork: true,
      onTap: onTap,
    );
  }
}

/// Fila de álbum: portada cuadrada, título y [subtitle] (artistas y año, que
/// compone quien la usa porque el texto cambia entre local y externo).
class SearchAlbumRow extends StatelessWidget {
  const SearchAlbumRow({
    required this.title,
    required this.shell,
    this.subtitle,
    this.artworkId,
    this.onTap,
    super.key,
  });

  final String title;
  final String? subtitle;

  /// Carátula del servidor; sin ella, las iniciales.
  final String? artworkId;
  final MeloraShell shell;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return _SearchEntityRow(
      title: title,
      subtitle: subtitle,
      artworkId: artworkId,
      shell: shell,
      circleArtwork: false,
      onTap: onTap,
    );
  }
}

class _SearchEntityRow extends StatelessWidget {
  const _SearchEntityRow({
    required this.title,
    required this.subtitle,
    required this.artworkId,
    required this.shell,
    required this.circleArtwork,
    required this.onTap,
  });

  final String title;
  final String? subtitle;
  final String? artworkId;
  final MeloraShell shell;
  final bool circleArtwork;
  final VoidCallback? onTap;

  bool get _isDesktop => shell == MeloraShell.desktop;

  @override
  Widget build(BuildContext context) {
    return _isDesktop ? _desktop() : _mobile();
  }

  // Medidas de TrackRow: portada de 48, alto mínimo 62.
  Widget _mobile() {
    return Material(
      type: MaterialType.transparency,
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(14),
        hoverColor: AppColors.interactiveFillFaint,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 62),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 9),
            child: _content(artworkSize: 48, gap: 13, artworkRadius: 11),
          ),
        ),
      ),
    );
  }

  // Medidas de TrackTableRow: alto mínimo 58, hover y esquinas de 11.
  Widget _desktop() {
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => Container(
        constraints: const BoxConstraints(minHeight: 58),
        padding: const EdgeInsets.symmetric(horizontal: 12),
        decoration: BoxDecoration(
          color: hovered ? AppColors.interactiveFillFaint : null,
          borderRadius: BorderRadius.circular(11),
        ),
        child: _content(artworkSize: 40, gap: 14, artworkRadius: 9),
      ),
    );
  }

  Widget _content({
    required double artworkSize,
    required double gap,
    required double artworkRadius,
  }) {
    final String? secondLine = subtitle;
    final String? serverArtworkId = artworkId;
    return Row(
      children: <Widget>[
        if (serverArtworkId == null)
          ArtworkImage(
            fallbackText: title,
            size: artworkSize,
            circle: circleArtwork,
            radius: BorderRadius.circular(artworkRadius),
            initialsFontSize: artworkSize * 0.31,
            gloss: CoverGloss.row,
          )
        else
          ArtworkImage.server(
            artworkId: serverArtworkId,
            fallbackText: title,
            size: artworkSize,
            circle: circleArtwork,
            radius: BorderRadius.circular(artworkRadius),
            initialsFontSize: artworkSize * 0.31,
            gloss: CoverGloss.row,
          ),
        SizedBox(width: gap),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              Text(
                title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.rowTitle.copyWith(
                  color: AppColors.textPrimary,
                ),
              ),
              if (secondLine != null && secondLine.isNotEmpty) ...<Widget>[
                const SizedBox(height: 4),
                Text(
                  secondLine,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: AppTypography.rowSubtitle,
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }
}
