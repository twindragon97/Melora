/// "Quick picks" en móvil y escritorio (M23b C5): datos de
/// `homeRecommendationsProvider` con el comportamiento común de
/// [HomeRecommendationsRegion]. La disposición de las filas la pone cada shell.
library;

import 'package:flutter/material.dart';

import '../../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../../domain/track_list.dart';
import '../../state/server_catalog_controller.dart'
    show trackListItemFromResponse;
import '../downloads/download_row_overlay.dart' show watchDownloadOverlay;
import 'home_recommendations_region.dart';

/// Con menos de cuatro el servidor no ofrece sección (`m23b-generation.md`
/// §3.8): tres filas sueltas no son una lista de «quick picks».
const int minQuickPicks = 4;

/// Dibuja la sección con las filas ya recortadas a [QuickPicksRegion.count] y
/// en el orden del servidor.
typedef QuickPicksBuilder =
    Widget Function(BuildContext context, List<TrackListItem> items);

class QuickPicksRegion extends StatelessWidget {
  const QuickPicksRegion({
    required this.count,
    required this.builder,
    super.key,
  });

  /// Cuántas filas pinta esta shell (4 en móvil, 5 en escritorio).
  final int count;
  final QuickPicksBuilder builder;

  @override
  Widget build(BuildContext context) {
    return HomeRecommendationsRegion<List<TrackListItem>>(
      name: 'quickPicks',
      select: (ref, recommendations) {
        final List<TrackListItemResponse> rows =
            recommendations?.quickPicks ?? const <TrackListItemResponse>[];
        if (rows.length < minQuickPicks) {
          return null;
        }
        return watchDownloadOverlay(ref, <TrackListItem>[
          for (final TrackListItemResponse row in rows.take(count))
            trackListItemFromResponse(row),
        ]);
      },
      builder: builder,
    );
  }
}
