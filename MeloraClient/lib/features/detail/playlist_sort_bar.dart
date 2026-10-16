/// Selector del orden de vista de una playlist (M9 C10, D-176). Lo usan las
/// dos shells: en móvil es la única vía; en escritorio, además de los clics en
/// la cabecera de la tabla, es la forma de llegar a «Date added», que la tabla
/// no tiene como columna.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../state/playlist_view_sort.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/strings/app_strings.dart';

String playlistSortKeyLabel(PlaylistViewSortKey key) => switch (key) {
  PlaylistViewSortKey.custom => AppStrings.playlistSortCustom,
  PlaylistViewSortKey.title => AppStrings.playlistSortByTitle,
  PlaylistViewSortKey.album => AppStrings.playlistSortByAlbum,
  PlaylistViewSortKey.addedAt => AppStrings.playlistSortByAddedAt,
  PlaylistViewSortKey.duration => AppStrings.playlistSortByDuration,
};

class PlaylistSortBar extends ConsumerWidget {
  const PlaylistSortBar({required this.playlistId, super.key});

  final String playlistId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaylistViewSort sort =
        ref.watch(playlistViewSortProvider)[playlistId] ??
        PlaylistViewSort.saved;
    final String arrow = sort.descending ? '↓' : '↑';
    return Align(
      alignment: Alignment.centerLeft,
      child: Semantics(
        button: true,
        label: AppStrings.playlistSortTitle,
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: () => _openSheet(context, ref, sort),
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                const Icon(
                  Icons.swap_vert_rounded,
                  size: 18,
                  color: AppColors.textSecondary,
                ),
                const SizedBox(width: 6),
                Text(
                  '${AppStrings.playlistSortLabel}: '
                  '${playlistSortKeyLabel(sort.key)} $arrow',
                  style: AppTypography.caption,
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  void _openSheet(BuildContext context, WidgetRef ref, PlaylistViewSort sort) {
    final PlaylistViewSortController controller = ref.read(
      playlistViewSortProvider.notifier,
    );
    showMeloraSheet<void>(
      context: context,
      title: AppStrings.playlistSortTitle,
      subtitle: AppStrings.playlistSortSubtitle,
      children: <Widget>[
        for (final PlaylistViewSortKey key in PlaylistViewSortKey.values)
          SheetRow(
            title: playlistSortKeyLabel(key),
            tag: key == sort.key ? '✓' : null,
            onTap: () {
              closeMeloraSheet(context);
              controller.select(playlistId, key);
            },
          ),
        SheetRow(
          title: AppStrings.playlistSortReverse,
          tag: sort.descending ? '✓' : null,
          onTap: () {
            closeMeloraSheet(context);
            controller.reverse(playlistId);
          },
        ),
      ],
    );
  }
}
