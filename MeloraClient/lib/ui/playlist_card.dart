import 'package:flutter/material.dart';

import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import 'artwork_image.dart';

/// Variante visual de [PlaylistCard]: tarjeta de rejilla o ítem de lista
/// (sidebar de desktop).
enum PlaylistCardVariant { grid, listItem }

/// Compone el mosaico de portada por defecto de playlists y mixes sin
/// portada propia: 1 carátula ocupa el cuadro entero; 2, 3 o 4 se reparten
/// en una rejilla 2×2, rellenando en orden y dejando en el resto de
/// casillas un respaldo genérico (nunca un hueco vacío). 0 carátulas cae
/// directamente en el respaldo genérico de una sola casilla.
///
/// Se expone como función de nivel superior (no un método privado de
/// [PlaylistCard]) porque `MixCard` comparte exactamente el mismo
/// comportamiento por defecto (`m0-client-architecture.md`, bloque B4b).
Widget buildCoverMosaic({
  required List<String> coverArtworkIds,
  required double size,
  required BorderRadius radius,
  required String fallbackSeed,
  required String fallbackText,
}) {
  final List<String> ids = coverArtworkIds.take(4).toList();

  if (ids.length <= 1) {
    final String? singleId = ids.isEmpty ? null : ids.first;
    return ArtworkImage(
      artworkId: singleId,
      fallbackSeed: singleId ?? fallbackSeed,
      fallbackText: fallbackText,
      size: size,
      radius: radius,
    );
  }

  final double tileSize = size / 2;
  Widget tile(int index) {
    final String? id = index < ids.length ? ids[index] : null;
    return ArtworkImage(
      artworkId: id,
      fallbackSeed: id ?? '$fallbackSeed-$index',
      fallbackText: fallbackText,
      size: tileSize,
      radius: BorderRadius.zero,
    );
  }

  return ClipRRect(
    borderRadius: radius,
    child: SizedBox(
      width: size,
      height: size,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Row(mainAxisSize: MainAxisSize.min, children: <Widget>[tile(0), tile(1)]),
          Row(mainAxisSize: MainAxisSize.min, children: <Widget>[tile(2), tile(3)]),
        ],
      ),
    ),
  );
}

/// Tarjeta de playlist.
///
/// La variante [PlaylistCardVariant.grid] es la tarjeta cuadrada de rejilla
/// (índice de playlists, home); [PlaylistCardVariant.listItem] es la fila
/// horizontal de la lista rápida del sidebar de desktop.
class PlaylistCard extends StatelessWidget {
  const PlaylistCard({
    required this.title,
    this.subtitle,
    this.coverArtworkIds = const <String>[],
    this.variant = PlaylistCardVariant.grid,
    this.size = AppSpacing.albumCardSizeMobileDefault,
    this.radius,
    this.onTap,
    super.key,
  });

  final String title;
  final String? subtitle;

  /// Carátulas de las que se compone el mosaico por defecto cuando la
  /// playlist no tiene portada propia. Vacía si aún no hay pistas.
  final List<String> coverArtworkIds;
  final PlaylistCardVariant variant;

  /// Lado de la tarjeta en la variante [PlaylistCardVariant.grid].
  final double size;

  /// Radio de la portada en la variante de rejilla. `null` usa el radio de
  /// tarjeta de móvil.
  final BorderRadius? radius;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    if (variant == PlaylistCardVariant.listItem) {
      return _buildListItem();
    }
    return _buildGridCard();
  }

  Widget _buildListItem() {
    final Widget cover = buildCoverMosaic(
      coverArtworkIds: coverArtworkIds,
      size: AppSpacing.playlistListItemArtworkSize,
      radius: BorderRadius.circular(AppSpacing.radiusRowMobile),
      fallbackSeed: title,
      fallbackText: title,
    );

    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(AppSpacing.radiusRowMobile),
      child: SizedBox(
        height: AppSpacing.playlistListItemHeight,
        child: Row(
          children: <Widget>[
            cover,
            const SizedBox(width: AppSpacing.md),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisAlignment: MainAxisAlignment.center,
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  Text(
                    title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: AppTypography.rowTitle,
                  ),
                  if (subtitle != null)
                    Text(
                      subtitle!,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: AppTypography.rowSubtitle,
                    ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildGridCard() {
    final BorderRadius effectiveRadius =
        radius ?? BorderRadius.circular(AppSpacing.radiusCardMobileLarge);
    final Widget cover = buildCoverMosaic(
      coverArtworkIds: coverArtworkIds,
      size: size,
      radius: effectiveRadius,
      fallbackSeed: title,
      fallbackText: title,
    );

    return GestureDetector(
      onTap: onTap,
      child: SizedBox(
        width: size,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            cover,
            const SizedBox(height: AppSpacing.sm),
            Text(
              title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: AppTypography.rowTitle,
            ),
            if (subtitle != null)
              Text(
                subtitle!,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.rowSubtitle,
              ),
          ],
        ),
      ),
    );
  }
}
