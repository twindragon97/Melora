/// Cola de reproducción del móvil (`m0-client-architecture.md` §9.1 #20,
/// bloque B7a).
///
/// La cola se puede **reordenar arrastrando**. En el prototipo las asas eran
/// decorativas y no tenían lógica; aquí funcionan de verdad, porque un asa que
/// no arrastra es un control que aparenta hacer algo y no lo hace.
///
/// "Clear" vacía **Next up** pero no detiene lo que está sonando: son dos
/// cosas distintas y mezclarlas sorprendería al usuario.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/track.dart';
import '../../state/catalog_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/queue_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/empty_state.dart';
import '../../ui/ghost_button.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';

class QueueScreen extends ConsumerWidget {
  const QueueScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final QueueState queue = ref.watch(queueControllerProvider);
    final QueueController controller = ref.read(
      queueControllerProvider.notifier,
    );
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );

    final String? nowPlayingId = controller.nowPlayingTrackId;
    final List<String> upNext = controller.upNextTrackIds;

    return Scaffold(
      appBar: AppBar(
        title: const Text(AppStrings.playerQueue),
        actions: <Widget>[
          if (upNext.isNotEmpty)
            TextButton(
              onPressed: controller.clear,
              child: const Text(AppStrings.queueClear),
            ),
        ],
      ),
      body: SafeArea(
        child: nowPlayingId == null && upNext.isEmpty
            ? const Center(
                child: EmptyState(
                  icon: Icons.queue_music_outlined,
                  title: AppStrings.queueEmpty,
                  shell: MeloraShell.mobile,
                ),
              )
            : Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  if (nowPlayingId != null) ...<Widget>[
                    const Padding(
                      padding: EdgeInsets.fromLTRB(
                        AppSpacing.lg,
                        AppSpacing.lg,
                        AppSpacing.lg,
                        AppSpacing.sm,
                      ),
                      child: SectionHeader(title: AppStrings.queueNowPlaying),
                    ),
                    _QueueEntry(
                      track: catalog.trackById(nowPlayingId),
                      isNowPlaying: true,
                    ),
                  ],
                  Padding(
                    padding: const EdgeInsets.fromLTRB(
                      AppSpacing.lg,
                      AppSpacing.lg,
                      AppSpacing.lg,
                      AppSpacing.sm,
                    ),
                    child: SectionHeader(
                      title: AppStrings.queueNextUp,
                      subtitle: upNext.isEmpty
                          ? AppStrings.queueNothingNext
                          : null,
                    ),
                  ),
                  Expanded(
                    child: ReorderableListView.builder(
                      padding: const EdgeInsets.symmetric(
                        horizontal: AppSpacing.lg,
                      ),
                      itemCount: upNext.length,
                      onReorder: (int oldIndex, int newIndex) {
                        // Los índices de "Next up" están desplazados respecto
                        // a la cola completa: la posición 0 de Next up es la
                        // siguiente a la que suena.
                        final int offset = queue.currentIndex + 1;
                        controller.reorder(
                          oldIndex + offset,
                          newIndex + offset,
                        );
                      },
                      itemBuilder: (BuildContext context, int index) {
                        final String trackId = upNext[index];
                        return _QueueEntry(
                          key: ValueKey<String>('$trackId-$index'),
                          track: catalog.trackById(trackId),
                          isNowPlaying: false,
                          onRemove: () =>
                              controller.removeAt(queue.currentIndex + 1 + index),
                          onTap: () {
                            controller.jumpTo(queue.currentIndex + 1 + index);
                            final String? next = controller.nowPlayingTrackId;
                            if (next != null) {
                              ref
                                  .read(playbackControllerProvider.notifier)
                                  .playTrack(next);
                            }
                          },
                        );
                      },
                    ),
                  ),
                  if (queue.playingFromLabel != null)
                    _PlayingFromCard(
                      label: queue.playingFromLabel!,
                      routeTarget: queue.playingFromRouteTarget,
                    ),
                ],
              ),
      ),
    );
  }
}

class _QueueEntry extends StatelessWidget {
  const _QueueEntry({
    required this.track,
    required this.isNowPlaying,
    this.onRemove,
    this.onTap,
    super.key,
  });

  final Track? track;
  final bool isNowPlaying;
  final VoidCallback? onRemove;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final Track? value = track;
    if (value == null) {
      return const SizedBox.shrink();
    }
    return ListTile(
      contentPadding: const EdgeInsets.symmetric(horizontal: AppSpacing.lg),
      leading: ArtworkImage(
        artworkId: value.artworkId,
        fallbackSeed: value.id,
        fallbackText: value.title,
        size: AppSpacing.trackRowArtworkSize,
      ),
      title: Text(
        value.title,
        style: AppTypography.rowTitle.copyWith(
          color: isNowPlaying ? AppColors.blueLight : AppColors.textPrimary,
        ),
      ),
      subtitle: Text(value.artistName, style: AppTypography.rowSubtitle),
      trailing: onRemove == null
          ? null
          : IconButton(
              icon: const Icon(Icons.close, color: AppColors.textMuted),
              onPressed: onRemove,
            ),
      onTap: onTap,
    );
  }
}

/// Tarjeta "Playing from": de dónde salió la cola actual, con acceso directo a
/// esa lista.
class _PlayingFromCard extends StatelessWidget {
  const _PlayingFromCard({required this.label, required this.routeTarget});

  final String label;
  final String? routeTarget;

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.all(AppSpacing.lg),
      padding: const EdgeInsets.all(AppSpacing.md),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(AppSpacing.radiusCardMobileSmall),
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                const Text(
                  AppStrings.queuePlayingFrom,
                  style: AppTypography.caption,
                ),
                Text(label, style: AppTypography.rowTitle),
              ],
            ),
          ),
          if (routeTarget != null)
            GhostButton(
              label: AppStrings.queueOpen,
              shell: MeloraShell.mobile,
              onPressed: () => context.go(routeTarget!),
            ),
        ],
      ),
    );
  }
}
