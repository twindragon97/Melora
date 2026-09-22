/// Línea de datos del hero de detalle: "10 songs · 42 min" (M:L1166, L1182).
library;

import '../../domain/track.dart';
import '../../state/catalog_controller.dart';
import '../../ui/strings/app_strings.dart';

/// Número de canciones y duración total de una lista, listos para unir con
/// " · ". La duración sale de las pistas reales, no de un número inventado.
List<String> songsAndMinutes(CatalogController catalog, List<String> trackIds) {
  int seconds = 0;
  for (final String id in trackIds) {
    final Track? track = catalog.trackById(id);
    if (track != null) {
      seconds += track.duration.inSeconds;
    }
  }
  return <String>[
    AppStrings.playlistTrackCountLabel(trackIds.length),
    if (seconds > 0) AppStrings.detailMinutes((seconds / 60).round()),
  ];
}
