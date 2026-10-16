/// Reordenar un ítem de playlist desde un `onReorder` de Flutter (M9 C9, C11).
///
/// Lo comparten el editor (móvil) y la tabla de escritorio, para que la
/// traducción del índice y el aviso de fallo no puedan divergir.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/playlists_repository.dart';
import '../../state/playlists_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/strings/app_strings.dart';

/// `onReorder` da el índice de inserción **antes** de quitar el ítem; el
/// servidor espera la posición final.
int finalPositionAfterReorder(int oldIndex, int newIndex) =>
    newIndex > oldIndex ? newIndex - 1 : newIndex;

/// Mueve el ítem en [oldIndex] de [items] (orden guardado). Un fallo que no
/// sea el 409 avisa con un toast; el 409 lo avisa el escuchador de
/// `changedElsewhere` de cada pantalla.
Future<void> reorderPlaylistItem(
  WidgetRef ref, {
  required String playlistId,
  required List<PlaylistEntry> items,
  required int oldIndex,
  required int newIndex,
}) async {
  final int toIndex = finalPositionAfterReorder(oldIndex, newIndex);
  if (toIndex == oldIndex) {
    return;
  }
  final ToastController toast = ref.read(toastControllerProvider.notifier);
  final PlaylistsErrorCode? failure = await ref
      .read(playlistsControllerProvider.notifier)
      .moveItem(playlistId, items[oldIndex].itemId, toIndex);
  if (failure != null && failure != PlaylistsErrorCode.revisionConflict) {
    toast.show(AppStrings.playlistActionFailed);
  }
}
