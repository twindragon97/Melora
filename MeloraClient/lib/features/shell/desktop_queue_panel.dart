/// Contenido de la pestaña "Queue" del panel derecho de escritorio
/// (D:L700-757). Mismo comportamiento que la cola móvil: reordenar con el
/// asa, quitar, saltar a una pista y "Clear", que vacía lo siguiente sin
/// parar lo que suena.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../domain/artwork.dart';
import '../../domain/track.dart';
import '../../state/catalog_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/queue_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/hoverable.dart';
import '../../ui/accessible_label.dart';
import '../../ui/strings/app_strings.dart';

class DesktopQueuePanel extends ConsumerWidget {
  const DesktopQueuePanel({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final QueueState queue = ref.watch(queueControllerProvider);
    final QueueController controller = ref.read(
      queueControllerProvider.notifier,
    );
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final String? nowPlayingId = controller.nowPlayingTrackId;
    // `QueueController` lleva su propia lista de ids, independiente de
    // `PlaybackController`; solo cuando los dos coinciden en qué pista suena
    // es seguro usar la `Track` que `playback` ya trae a mano, porque una
    // pista real del servidor nunca está en el catálogo simulado de M0
    // (D-122, mismo criterio que el mini-player móvil y la cola móvil).
    final Track? nowPlaying = nowPlayingId == null
        ? null
        : (nowPlayingId == playback.currentTrackId ? playback.track : null) ??
              catalog.trackById(nowPlayingId);
    final List<String> upNext = controller.upNextTrackIds;
    final int offset = queue.currentIndex + 1;

    Widget overline(String text) => Text(
      text.toUpperCase(),
      style: AppTypography.fieldLabel.copyWith(
        fontSize: 10.5,
        letterSpacing: 1.3,
        color: AppColors.textFaint,
      ),
    );

    return CustomScrollView(
      slivers: <Widget>[
        SliverPadding(
          padding: const EdgeInsets.fromLTRB(14, 16, 14, 0),
          sliver: SliverList.list(
            children: <Widget>[
              if (nowPlaying != null) ...<Widget>[
                overline(AppStrings.queueNowPlaying),
                const SizedBox(height: 8),
                Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: AppColors.tint(AppColors.blue, 0.1),
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(
                      color: AppColors.tint(AppColors.blue, 0.24),
                    ),
                  ),
                  child: Row(
                    children: <Widget>[
                      if (catalog.artworkOf(nowPlaying.artworkId) == null)
                        ArtworkImage.server(
                          artworkId: nowPlaying.artworkId,
                          fallbackText: nowPlaying.artworkFallbackText,
                          size: 42,
                          radius: BorderRadius.circular(10),
                          gloss: CoverGloss.none,
                          nowPlaying: true,
                          isPlaying:
                              playback.playbackState == PlaybackState.playing,
                        )
                      else
                        ArtworkImage(
                          artwork: catalog.artworkOf(nowPlaying.artworkId),
                          fallbackText: nowPlaying.artworkFallbackText,
                          size: 42,
                          radius: BorderRadius.circular(10),
                          gloss: CoverGloss.none,
                          nowPlaying: true,
                          isPlaying:
                              playback.playbackState == PlaybackState.playing,
                        ),
                      const SizedBox(width: 11),
                      Expanded(
                        child: _TitleArtist(
                          title: nowPlaying.title,
                          artist: nowPlaying.artistName,
                          titleColor: AppColors.blueLight,
                          titleSize: 13,
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 18),
              ],
              Row(
                children: <Widget>[
                  Expanded(child: overline(AppStrings.queueNextUp)),
                  if (upNext.isNotEmpty)
                    Hoverable(
                      onTap: controller.clear,
                      builder: (bool hovered) => Container(
                        height: 26,
                        padding: const EdgeInsets.symmetric(horizontal: 10),
                        alignment: Alignment.center,
                        decoration: BoxDecoration(
                          color: hovered
                              ? AppColors.interactiveFillHover
                              : AppColors.ghostFill,
                          borderRadius: BorderRadius.circular(99),
                        ),
                        child: Text(
                          AppStrings.queueClear,
                          style: AppTypography.buttonSmall.copyWith(
                            fontSize: 10.5,
                            color: AppColors.textSecondary,
                          ),
                        ),
                      ),
                    ),
                ],
              ),
              const SizedBox(height: 8),
              if (upNext.isEmpty)
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 16,
                    vertical: 20,
                  ),
                  decoration: BoxDecoration(
                    color: AppColors.panelCardFill,
                    borderRadius: BorderRadius.circular(13),
                    border: Border.all(color: AppColors.panelCardBorder),
                  ),
                  child: Column(
                    children: <Widget>[
                      Text(
                        AppStrings.queueNothingNext,
                        style: AppTypography.cardTitle.copyWith(fontSize: 13),
                      ),
                      const SizedBox(height: 7),
                      Text(
                        AppStrings.queueNothingNextSub,
                        textAlign: TextAlign.center,
                        style: AppTypography.caption.copyWith(
                          fontSize: 11.5,
                          height: 1.5,
                        ),
                      ),
                    ],
                  ),
                ),
            ],
          ),
        ),
        SliverPadding(
          padding: const EdgeInsets.symmetric(horizontal: 14),
          sliver: SliverReorderableList(
            itemCount: upNext.length,
            onReorder: (int oldIndex, int newIndex) =>
                controller.reorder(oldIndex + offset, newIndex + offset),
            itemBuilder: (BuildContext context, int index) {
              // El catálogo simulado manda cuando conoce el id -- es la
              // misma fuente de la que ya salía el título antes de este
              // arreglo, y algunas filas usan un id del catálogo simulado a
              // propósito para una variante real con el mismo id (ver
              // `trackForTrackId` arriba). Solo cuando el catálogo simulado
              // no conoce el id en absoluto -- una pista real del servidor
              // con su propio id, nunca en el catálogo simulado -- se cae a
              // `trackForTrackId` para no dejar la fila en blanco
              // (D-136/desktop).
              final Track? track =
                  catalog.trackById(upNext[index]) ??
                  controller.trackForTrackId(upNext[index]);
              return _QueueRow(
                key: ValueKey<String>('${upNext[index]}-$index'),
                index: index,
                track: track,
                artwork: catalog.artworkOf(track?.artworkId),
                onPlay: () {
                  controller.jumpTo(offset + index);
                  final String? next = controller.nowPlayingTrackId;
                  if (next != null) {
                    // `track`, arriba, viene de `catalog.trackById` contra
                    // el catálogo simulado de M0, que nunca trae `assetId`:
                    // `controller.trackForTrackId` es la única fuente que sí
                    // puede conocer la pista real (alimentada por
                    // `playList`/`handleTrackAction`).
                    final Track? nextTrack = controller.trackForTrackId(next);
                    final PlaybackController playbackController = ref.read(
                      playbackControllerProvider.notifier,
                    );
                    playbackController.playTrack(
                      next,
                      track: nextTrack,
                      context: ref.read(playbackControllerProvider).playbackContext,
                    );
                    // Gesto explícito del usuario, igual que `previous()`:
                    // siempre puede pedir audio real si lo hay.
                    playbackController.startRealAudioIfAvailable(nextTrack);
                  }
                },
                onRemove: () => controller.removeAt(offset + index),
              );
            },
          ),
        ),
        if (queue.playingFromLabel != null)
          SliverPadding(
            padding: const EdgeInsets.fromLTRB(14, 18, 14, 20),
            sliver: SliverToBoxAdapter(
              child: _PlayingFrom(
                label: queue.playingFromLabel!,
                routeTarget: queue.playingFromRouteTarget,
              ),
            ),
          ),
      ],
    );
  }
}

class _QueueRow extends StatelessWidget {
  const _QueueRow({
    required this.index,
    required this.track,
    required this.artwork,
    required this.onPlay,
    required this.onRemove,
    super.key,
  });

  final int index;
  final Track? track;
  final Artwork? artwork;
  final VoidCallback onPlay;
  final VoidCallback onRemove;

  @override
  Widget build(BuildContext context) {
    final Track? value = track;
    if (value == null) {
      return const SizedBox.shrink();
    }
    return Hoverable(
      builder: (bool hovered) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 7),
        margin: const EdgeInsets.only(bottom: 2),
        decoration: BoxDecoration(
          color: hovered ? AppColors.interactiveFillFaint : null,
          borderRadius: BorderRadius.circular(11),
        ),
        child: Row(
          children: <Widget>[
            ReorderableDragStartListener(
              index: index,
              child: const MouseRegion(
                cursor: SystemMouseCursors.grab,
                child: Icon(
                  Icons.drag_handle_rounded,
                  size: 14,
                  color: AppColors.textDisabled,
                ),
              ),
            ),
            const SizedBox(width: 9),
            Expanded(
              child: GestureDetector(
                onTap: onPlay,
                child: MouseRegion(
                  cursor: SystemMouseCursors.click,
                  child: Row(
                    children: <Widget>[
                      if (artwork == null)
                        ArtworkImage.server(
                          artworkId: value.artworkId,
                          fallbackText: value.artworkFallbackText,
                          size: 36,
                          radius: BorderRadius.circular(8),
                          initialsFontSize: 11,
                          gloss: CoverGloss.none,
                        )
                      else
                        ArtworkImage(
                          artwork: artwork,
                          fallbackText: value.artworkFallbackText,
                          size: 36,
                          radius: BorderRadius.circular(8),
                          initialsFontSize: 11,
                          gloss: CoverGloss.none,
                        ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: _TitleArtist(
                          title: value.title,
                          artist: value.artistName,
                          titleColor: AppColors.textStrong,
                          titleSize: 12.5,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
            const SizedBox(width: 9),
            Text(
              AppStrings.trackDurationLabel(value.duration),
              style: AppTypography.timecode.copyWith(
                fontSize: 11,
                color: AppColors.textFaint,
              ),
            ),
            const SizedBox(width: 9),
            AccessibleLabel(
              label: AppStrings.queueRemove,
              child: Hoverable(
                onTap: onRemove,
                builder: (bool removeHovered) => Container(
                  width: 26,
                  height: 26,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: removeHovered
                        ? AppColors.tint(AppColors.error, 0.2)
                        : AppColors.interactiveFillFaint,
                  ),
                  child: Icon(
                    Icons.close_rounded,
                    size: 12,
                    color: removeHovered
                        ? AppColors.errorLight
                        : AppColors.textMuted,
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _PlayingFrom extends StatelessWidget {
  const _PlayingFrom({required this.label, required this.routeTarget});

  final String label;
  final String? routeTarget;

  @override
  Widget build(BuildContext context) {
    final List<String> words = label
        .split(RegExp(r'\s+'))
        .where((String w) => w.isNotEmpty)
        .toList();
    final String initials = words
        .take(2)
        .map((String w) => w[0].toUpperCase())
        .join();

    return Container(
      padding: const EdgeInsets.all(11),
      decoration: BoxDecoration(
        color: AppColors.panelCardFill,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AppColors.playingFromCardBorder),
      ),
      child: Row(
        children: <Widget>[
          Container(
            width: 38,
            height: 38,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              gradient: AppGradients.queueSource,
              borderRadius: BorderRadius.circular(10),
            ),
            child: Text(
              initials,
              style: AppTypography.coverInitials.copyWith(fontSize: 11.5),
            ),
          ),
          const SizedBox(width: 11),
          Expanded(
            child: _TitleArtist(
              title: label,
              artist: AppStrings.queuePlayingFrom,
              titleColor: AppColors.textPrimary,
              titleSize: 12.5,
            ),
          ),
          if (routeTarget != null)
            Hoverable(
              onTap: () => context.go(routeTarget!),
              builder: (bool hovered) => Container(
                height: 30,
                padding: const EdgeInsets.symmetric(horizontal: 12),
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: hovered
                      ? AppColors.interactiveFillHover
                      : AppColors.ghostFillStrong,
                  borderRadius: BorderRadius.circular(99),
                ),
                child: Text(
                  AppStrings.queueOpen,
                  style: AppTypography.buttonSmall.copyWith(
                    fontSize: 11,
                    color: AppColors.textSecondary,
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }
}

class _TitleArtist extends StatelessWidget {
  const _TitleArtist({
    required this.title,
    required this.artist,
    required this.titleColor,
    required this.titleSize,
  });

  final String title;
  final String artist;
  final Color titleColor;
  final double titleSize;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Text(
          title,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: AppTypography.listTitle.copyWith(
            fontSize: titleSize,
            fontWeight: FontWeight.w700,
            color: titleColor,
          ),
        ),
        const SizedBox(height: 2),
        Text(
          artist,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: AppTypography.caption.copyWith(fontSize: 11),
        ),
      ],
    );
  }
}
