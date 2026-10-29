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
/// sea el 409 avisa con un toast; el 409 lo avisa el controlador.
///
/// [oldIndex] y [newIndex] cuentan sólo las filas con pista, pero el servidor
/// cuenta **todas** (m20 §1.5, [DM-1]): con [unresolved] el destino se traduce
/// al índice entre todas las filas, o la fila caería desplazada.
Future<void> reorderPlaylistItem(
  WidgetRef ref, {
  required String playlistId,
  required List<PlaylistEntry> items,
  required int oldIndex,
  required int newIndex,
  List<UnresolvedPlaylistItem> unresolved = const <UnresolvedPlaylistItem>[],
}) async {
  final int toIndex = finalPositionAfterReorder(oldIndex, newIndex);
  if (toIndex == oldIndex) {
    return;
  }
  await _sendMove(
    ref,
    playlistId: playlistId,
    itemId: items[oldIndex].itemId,
    toIndex: unresolved.isEmpty
        ? toIndex
        : allRowsDestination(items, unresolved, oldIndex, toIndex),
  );
}

/// Como [reorderPlaylistItem] pero con índices ya contados sobre **todas** las
/// filas ([rowItemIds], con y sin pista, en orden de posición): lo que da la
/// tabla de escritorio cuando hay filas sin resolver.
Future<void> reorderPlaylistRow(
  WidgetRef ref, {
  required String playlistId,
  required List<String> rowItemIds,
  required int oldIndex,
  required int newIndex,
}) async {
  final int toIndex = finalPositionAfterReorder(oldIndex, newIndex);
  if (toIndex == oldIndex) {
    return;
  }
  await _sendMove(
    ref,
    playlistId: playlistId,
    itemId: rowItemIds[oldIndex],
    toIndex: toIndex,
  );
}

/// Índice final entre todas las filas de la pista que se mueve de [oldIndex] a
/// [toIndex] contando sólo filas con pista: va justo antes de la pista que
/// acaba ocupando ese hueco, o al final si se queda la última.
int allRowsDestination(
  List<PlaylistEntry> items,
  List<UnresolvedPlaylistItem> unresolved,
  int oldIndex,
  int toIndex,
) {
  final List<(int, String)> allRows = <(int, String)>[
    for (final PlaylistEntry e in items) (e.row.position, e.itemId),
    for (final UnresolvedPlaylistItem u in unresolved) (u.position, u.itemId),
  ]..sort((a, b) => a.$1.compareTo(b.$1));
  final String movedId = items[oldIndex].itemId;
  final List<String> others = <String>[
    for (final (int, String) row in allRows)
      if (row.$2 != movedId) row.$2,
  ];
  final List<PlaylistEntry> trackRowsWithoutMoved = <PlaylistEntry>[
    for (final PlaylistEntry e in items)
      if (e.itemId != movedId) e,
  ];
  if (toIndex >= trackRowsWithoutMoved.length) {
    return others.length;
  }
  return others.indexOf(trackRowsWithoutMoved[toIndex].itemId);
}

Future<void> _sendMove(
  WidgetRef ref, {
  required String playlistId,
  required String itemId,
  required int toIndex,
}) async {
  final ToastController toast = ref.read(toastControllerProvider.notifier);
  final PlaylistsErrorCode? failure = await ref
      .read(playlistsControllerProvider.notifier)
      .moveItem(playlistId, itemId, toIndex);
  if (failure != null && failure != PlaylistsErrorCode.revisionConflict) {
    toast.show(AppStrings.playlistActionFailed);
  }
}
