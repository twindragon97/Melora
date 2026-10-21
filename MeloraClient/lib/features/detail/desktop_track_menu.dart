/// Menú contextual de una pista en escritorio (`D-11`): clic derecho sobre la
/// fila. El móvil usa la hoja de acciones; aquí son las mismas acciones, en el
/// mismo orden, en un menú que se abre donde está el puntero.
///
/// El prototipo de escritorio no dibuja este menú. Toma el aspecto del
/// diálogo de escritorio (D:L801): superficie oscura, borde tenue y radio 12.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../domain/playback_context.dart';
import '../../domain/track_list.dart';
import 'detail_scaffold.dart'
    show handleTrackAction, isRowLiked, trackActionLabel;

Future<void> showDesktopTrackMenu(
  BuildContext context,
  WidgetRef ref,
  TrackListItem item,
  Offset globalPosition, {
  PlaybackContext playbackContext = PlaybackContext.other,
  String? bulkId,
}) async {
  // Gemelo de la guarda de `showTrackActionSheet` (móvil, `detail_scaffold
  // .dart`): `showMenu` exige `items.isNotEmpty` (assert en depuración) y
  // una pista ya descargada recorta `availableActions` a
  // `{download, cancelDownload}` sin dejar ninguna disponible
  // (`server_catalog_controller.dart`), así que la lista vacía no es
  // exótica -- hallazgo de la revisión de M18.
  if (item.availableActions.isEmpty) {
    return;
  }
  final List<TrackAction> actions = item.actionsForLikeState(
    isLiked: isRowLiked(ref, item),
  );
  final RenderBox overlay =
      Overlay.of(context).context.findRenderObject()! as RenderBox;
  final TrackAction? chosen = await showMenu<TrackAction>(
    context: context,
    position: RelativeRect.fromRect(
      globalPosition & const Size(1, 1),
      Offset.zero & overlay.size,
    ),
    color: AppColors.surface,
    elevation: 12,
    shape: RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(12),
      side: const BorderSide(color: Color(0x17FFFFFF)),
    ),
    constraints: const BoxConstraints(minWidth: 200),
    items: <PopupMenuEntry<TrackAction>>[
      for (final TrackAction action in actions)
        PopupMenuItem<TrackAction>(
          value: action,
          height: 36,
          child: Text(
            trackActionLabel(action),
            style: AppTypography.listTitle.copyWith(
              fontSize: 13,
              color: action == TrackAction.cancelDownload
                  ? AppColors.errorLight
                  : AppColors.textPrimary,
            ),
          ),
        ),
    ],
  );
  if (chosen != null && context.mounted) {
    handleTrackAction(
      context,
      ref,
      item,
      chosen,
      playbackContext: playbackContext,
      bulkId: bulkId,
    );
  }
}
