/// Piezas de texto y de sección que comparten las pantallas de detalle
/// simuladas (`artist_screen.dart`, `album_screen.dart`) y las del catálogo
/// real (`features/catalog/`, M6 §6.2). Viven aquí y no copiadas dos veces
/// para que las dos rutas no puedan divergir visualmente -- 1:1 con el
/// diseño aprobado es requisito (`.claude/rules/flutter-client.md`).
library;

import '../../domain/album.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../state/catalog_controller.dart';
import '../../ui/strings/app_strings.dart';

/// "N songs · M min" a partir de un recuento y una duración total ya
/// resueltos. Sin segundos, el segmento de minutos desaparece en vez de
/// escribir "0 min".
List<String> songsAndMinutesLabel({
  required int trackCount,
  required int totalSeconds,
}) {
  return <String>[
    AppStrings.playlistTrackCountLabel(trackCount),
    if (totalSeconds > 0) AppStrings.detailMinutes((totalSeconds / 60).round()),
  ];
}

/// Versión del catálogo simulado: resuelve la duración de cada pista a mano
/// en [catalog], porque el mock solo guarda ids en la lista.
List<String> songsAndMinutes(CatalogController catalog, List<String> trackIds) {
  int seconds = 0;
  for (final String id in trackIds) {
    final Track? track = catalog.trackById(id);
    if (track != null) {
      seconds += track.duration.inSeconds;
    }
  }
  return songsAndMinutesLabel(
    trackCount: trackIds.length,
    totalSeconds: seconds,
  );
}

/// Versión del catálogo real: cada `TrackListItem` ya trae su duración
/// (`ServerCatalogController` la copia del `track` del servidor), así que no
/// hace falta resolver nada.
List<String> songsAndMinutesFromItems(List<TrackListItem> items) {
  int seconds = 0;
  for (final TrackListItem item in items) {
    seconds += item.duration?.inSeconds ?? 0;
  }
  return songsAndMinutesLabel(trackCount: items.length, totalSeconds: seconds);
}

/// Meta del hero de artista: "N albums · M songs" (M:L1178).
String artistHeroMeta({required int albumCount, required int songCount}) {
  return <String>[
    AppStrings.artistAlbumCount(albumCount),
    AppStrings.playlistTrackCountLabel(songCount),
  ].join(' · ');
}

/// Meta del hero de álbum: "Artist · Year? · N songs · M min" (M:L1166).
/// Sin año conocido el segmento desaparece, en vez de escribir un cero que
/// se lee como si fuera una fecha (D-32).
String albumHeroMeta({
  required String artistName,
  int? year,
  required List<String> songsAndMinutesSegments,
}) {
  return <String>[
    artistName,
    if (year != null) '$year',
    ...songsAndMinutesSegments,
  ].join(' · ');
}

/// Rótulo del hero para el tipo de álbum (M:L931 `albumOf`).
String albumKindKicker(AlbumKind kind) => switch (kind) {
  AlbumKind.album => AppStrings.albumKindAlbum,
  AlbumKind.single => AppStrings.albumKindSingle,
  AlbumKind.ep => AppStrings.albumKindEp,
};
