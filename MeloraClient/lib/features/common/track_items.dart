/// Filas de pista con el contexto del usuario ya aplicado: su sesión y
/// permisos (proyección de privacidad, `D-83`), sus likes y lo que suena.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../domain/track_list.dart';
import '../../domain/user.dart';
import '../../state/catalog_controller.dart';
import '../../state/library_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/session_controller.dart';

/// Observa todo lo que cambia una fila, así que la pantalla se repinta cuando
/// avanza una descarga, cambia un like o empieza otra pista.
List<TrackListItem> watchTrackItems(WidgetRef ref, List<String> trackIds) {
  final SessionState session = ref.watch(sessionControllerProvider);
  final LibraryState library = ref.watch(libraryControllerProvider);
  final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
  ref.watch(catalogControllerProvider);
  return ref
      .read(catalogControllerProvider.notifier)
      .buildTrackListItems(
        trackIds: trackIds,
        viewerUserId: session.user?.id ?? '',
        viewerPermissions: session.permissions.isEmpty
            ? rolePermissions[Role.listener]!
            : session.permissions,
        likedTrackIds: library.likedTrackIds,
        nowPlayingTrackId: playback.currentTrackId,
        nowPlayingState: playback.playbackState,
      );
}
