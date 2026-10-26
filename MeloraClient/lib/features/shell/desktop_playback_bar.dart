/// Barra de reproducción del shell de escritorio (D:L762-797): portada y
/// título, transporte y progreso, calidad del asset, cola y volumen.
///
/// También define [DesktopLikeButton], que reutiliza `desktop_right_panel.dart`
/// para el corazón de la ficha de "Now playing".
library;

import 'dart:async';

import 'package:flutter/material.dart' hide RepeatMode;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../domain/track.dart';
import '../../domain/user.dart';
import '../../state/catalog_controller.dart';
import '../../state/library_saves_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/hoverable.dart';
import '../../ui/accessible_label.dart';
import '../../ui/strings/app_strings.dart';

class DesktopPlaybackBar extends ConsumerWidget {
  const DesktopPlaybackBar({
    required this.queuePanelOpen,
    required this.onToggleQueuePanel,
    super.key,
  });

  final bool queuePanelOpen;
  final VoidCallback onToggleQueuePanel;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    final PlaybackController controller = ref.read(
      playbackControllerProvider.notifier,
    );
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    // El estado de reproducción ya trae la pista que suena cuando quien la
    // puso a sonar la tenía a mano (`playTrack(..., track: ...)`); solo si
    // nadie se la dio se cae al catálogo simulado de M0, donde una pista del
    // servidor nunca está. Mismo criterio que el mini-player móvil.
    final Track? track =
        playback.track ??
        (playback.currentTrackId == null
            ? null
            : catalog.trackById(playback.currentTrackId!));
    final bool isPlaying = playback.playbackState == PlaybackState.playing;

    return Container(
      height: AppSpacing.playbackBarHeight,
      padding: const EdgeInsets.symmetric(horizontal: 18),
      decoration: const BoxDecoration(
        color: AppColors.desktopChrome,
        border: Border(top: BorderSide(color: AppColors.playbackBarDivider)),
      ),
      child: Row(
        children: <Widget>[
          // Columnas 1fr · 2fr · 1fr con mínimos de 220, 340 y 220 px.
          Expanded(
            child: ConstrainedBox(
              constraints: const BoxConstraints(minWidth: 220),
              child: track == null
                  ? const SizedBox.shrink()
                  : Row(
                      children: <Widget>[
                        if (catalog.artworkOf(track.artworkId) == null)
                          ArtworkImage.server(
                            artworkId: track.artworkId,
                            fallbackText: track.artworkFallbackText,
                            size: 52,
                            radius: BorderRadius.circular(11),
                            initialsFontSize: 15,
                            gloss: CoverGloss.none,
                          )
                        else
                          ArtworkImage(
                            artwork: catalog.artworkOf(track.artworkId),
                            fallbackText: track.artworkFallbackText,
                            size: 52,
                            radius: BorderRadius.circular(11),
                            initialsFontSize: 15,
                            gloss: CoverGloss.none,
                          ),
                        const SizedBox(width: 12),
                        Expanded(
                          child: Column(
                            mainAxisAlignment: MainAxisAlignment.center,
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: <Widget>[
                              Text(
                                track.title,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: AppTypography.cardTitle,
                              ),
                              const SizedBox(height: 4),
                              Text(
                                track.artistName,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: AppTypography.caption.copyWith(
                                  fontSize: 12,
                                ),
                              ),
                            ],
                          ),
                        ),
                        DesktopLikeButton(
                          track: track,
                          size: 34,
                          filled: false,
                        ),
                      ],
                    ),
            ),
          ),
          const SizedBox(width: 20),
          Expanded(
            flex: 2,
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: <Widget>[
                Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: <Widget>[
                    _BarIcon(
                      icon: Icons.shuffle_rounded,
                      tooltip: AppStrings.albumShuffle,
                      size: 34,
                      iconSize: 17,
                      color: playback.shuffle
                          ? AppColors.blueLight
                          : AppColors.textFaint,
                      onTap: controller.toggleShuffle,
                    ),
                    const SizedBox(width: 8),
                    _BarIcon(
                      icon: Icons.skip_previous_rounded,
                      tooltip: AppStrings.playerPrevious,
                      size: 36,
                      iconSize: 22,
                      color: AppColors.textStrong,
                      onTap: controller.previous,
                    ),
                    const SizedBox(width: 8),
                    AccessibleLabel(
                      label: isPlaying
                          ? AppStrings.playerPause
                          : AppStrings.actionPlay,
                      child: Hoverable(
                        onTap: track == null
                            ? null
                            : controller.togglePlayPause,
                        builder: (bool hovered) => Container(
                          width: 46,
                          height: 46,
                          decoration: BoxDecoration(
                            shape: BoxShape.circle,
                            gradient: AppGradients.ctaCyanDiagonal,
                            boxShadow: const <BoxShadow>[
                              BoxShadow(
                                color: AppColors.playButtonGlow,
                                blurRadius: 26,
                                offset: Offset(0, 12),
                                spreadRadius: -12,
                              ),
                            ],
                          ),
                          foregroundDecoration: hovered
                              ? const BoxDecoration(
                                  shape: BoxShape.circle,
                                  color: AppColors.interactiveFillHover,
                                )
                              : null,
                          child: Icon(
                            isPlaying
                                ? Icons.pause_rounded
                                : Icons.play_arrow_rounded,
                            size: 24,
                            color: Colors.white,
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    _BarIcon(
                      icon: Icons.skip_next_rounded,
                      tooltip: AppStrings.playerNext,
                      size: 36,
                      iconSize: 22,
                      color: AppColors.textStrong,
                      onTap: controller.next,
                    ),
                    const SizedBox(width: 8),
                    _BarIcon(
                      icon: playback.repeat == RepeatMode.one
                          ? Icons.repeat_one_rounded
                          : Icons.repeat_rounded,
                      tooltip: AppStrings.playerRepeat,
                      size: 34,
                      iconSize: 17,
                      color: playback.repeat == RepeatMode.off
                          ? AppColors.textFaint
                          : AppColors.blueLight,
                      onTap: controller.cycleRepeat,
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Row(
                  children: <Widget>[
                    Text(
                      AppStrings.trackDurationLabel(playback.position),
                      style: AppTypography.timecode.copyWith(fontSize: 11),
                    ),
                    const SizedBox(width: 11),
                    Expanded(
                      child: _Track(
                        fraction: playback.duration.inMilliseconds == 0
                            ? 0
                            : playback.position.inMilliseconds /
                                  playback.duration.inMilliseconds,
                        gradient: AppGradients.progressCyan,
                        onSeek: (double fraction) => controller.seek(
                          Duration(
                            milliseconds:
                                (playback.duration.inMilliseconds * fraction)
                                    .round(),
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(width: 11),
                    Text(
                      AppStrings.trackDurationLabel(playback.duration),
                      style: AppTypography.timecode.copyWith(fontSize: 11),
                    ),
                  ],
                ),
              ],
            ),
          ),
          const SizedBox(width: 20),
          Expanded(
            child: ConstrainedBox(
              constraints: const BoxConstraints(minWidth: 220),
              child: Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: <Widget>[
                  if (track?.format != null)
                    Flexible(
                      child: Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 10,
                          vertical: 5,
                        ),
                        decoration: BoxDecoration(
                          color: AppColors.ghostFill,
                          borderRadius: BorderRadius.circular(7),
                        ),
                        child: Text(
                          '${track!.format!.codec.toUpperCase()} '
                          '${track.format!.bitrateKbps}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: AppTypography.badge.copyWith(
                            fontSize: 10.5,
                            letterSpacing: 0.4,
                            color: AppColors.textMuted,
                          ),
                        ),
                      ),
                    ),
                  const SizedBox(width: 10),
                  AccessibleLabel(
                    label: AppStrings.playerQueue,
                    child: Hoverable(
                      onTap: onToggleQueuePanel,
                      builder: (bool hovered) => Container(
                        width: 34,
                        height: 34,
                        decoration: BoxDecoration(
                          color: queuePanelOpen
                              ? AppColors.tint(AppColors.blue, 0.18)
                              : hovered
                              ? AppColors.interactiveFillHighlight
                              : AppColors.interactiveFillFaint,
                          borderRadius: BorderRadius.circular(9),
                        ),
                        child: Icon(
                          Icons.queue_music_rounded,
                          size: 17,
                          color: queuePanelOpen
                              ? AppColors.blueLight
                              : AppColors.textMuted,
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(width: 10),
                  SizedBox(
                    width: 132,
                    child: Row(
                      children: <Widget>[
                        _BarIcon(
                          icon: playback.muted || playback.volume == 0
                              ? Icons.volume_off_rounded
                              : Icons.volume_up_rounded,
                          tooltip: AppStrings.desktopMute,
                          size: 30,
                          iconSize: 16,
                          color: AppColors.textMuted,
                          onTap: controller.toggleMute,
                        ),
                        const SizedBox(width: 9),
                        Expanded(
                          child: _Track(
                            fraction: playback.muted ? 0 : playback.volume,
                            color: AppColors.textSecondary,
                            onSeek: controller.setVolume,
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _BarIcon extends StatelessWidget {
  const _BarIcon({
    required this.icon,
    required this.tooltip,
    required this.size,
    required this.iconSize,
    required this.color,
    required this.onTap,
  });

  final IconData icon;
  final String tooltip;
  final double size;
  final double iconSize;
  final Color color;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return AccessibleLabel(
      label: tooltip,
      child: Hoverable(
        onTap: onTap,
        builder: (bool hovered) => Container(
          width: size,
          height: size,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: hovered ? AppColors.ghostFillStrong : null,
          ),
          child: Icon(icon, size: iconSize, color: color),
        ),
      ),
    );
  }
}

/// Pista de 5 px que se puede pulsar o arrastrar: progreso y volumen.
class _Track extends StatelessWidget {
  const _Track({
    required this.fraction,
    required this.onSeek,
    this.gradient,
    this.color,
  });

  final double fraction;
  final ValueChanged<double> onSeek;
  final Gradient? gradient;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        void seekAt(double dx) =>
            onSeek((dx / constraints.maxWidth).clamp(0.0, 1.0));
        return MouseRegion(
          cursor: SystemMouseCursors.click,
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTapDown: (TapDownDetails d) => seekAt(d.localPosition.dx),
            onHorizontalDragUpdate: (DragUpdateDetails d) =>
                seekAt(d.localPosition.dx),
            child: SizedBox(
              height: 13,
              child: Center(
                child: Container(
                  height: 5,
                  decoration: BoxDecoration(
                    color: AppColors.desktopProgressTrack,
                    borderRadius: BorderRadius.circular(4),
                  ),
                  alignment: Alignment.centerLeft,
                  child: FractionallySizedBox(
                    alignment: Alignment.centerLeft,
                    widthFactor: fraction.clamp(0.0, 1.0),
                    child: DecoratedBox(
                      decoration: BoxDecoration(
                        gradient: gradient,
                        color: gradient == null ? color : null,
                        borderRadius: BorderRadius.circular(4),
                      ),
                      child: const SizedBox.expand(),
                    ),
                  ),
                ),
              ),
            ),
          ),
        );
      },
    );
  }
}

/// Corazón de "me gusta" compartido por la barra de reproducción y la ficha
/// de "Now playing" del panel derecho (`desktop_right_panel.dart`).
class DesktopLikeButton extends ConsumerWidget {
  const DesktopLikeButton({
    required this.track,
    required this.size,
    this.filled = true,
    this.leadingGap = 0,
    super.key,
  });

  final Track track;
  final double size;

  /// Hueco a la izquierda que solo existe si el corazón se pinta: quien lo
  /// pone fuera deja un hueco muerto cuando no hay permiso o la pista es externa.
  final double leadingGap;

  /// Con fondo translúcido (panel) o transparente (barra de reproducción).
  final bool filled;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    // Hasta que llega `contains` (o si es externa) el corazón está vacío.
    final bool isLiked =
        !track.isExternal &&
        ref.watch(
          librarySavesControllerProvider.select(
            (LibrarySavesState saves) =>
                saves.likedOverrides[track.id] ?? false,
          ),
        );
    // Sin `library.manage.own` el servidor rechazaría la escritura: el corazón
    // no se pinta.
    final bool canManageLibrary = ref.watch(
      sessionControllerProvider.select(
        (SessionState session) =>
            session.permissions.contains(Permission.libraryManageOwn),
      ),
    );
    // Una pista externa no tiene id de catálogo (D-188): sin corazón.
    if (track.isExternal || !canManageLibrary) {
      return const SizedBox.shrink();
    }
    return Padding(
      padding: EdgeInsets.only(left: leadingGap),
      child: AccessibleLabel(
        label: isLiked ? AppStrings.actionUnlike : AppStrings.actionLike,
        child: Hoverable(
          onTap: () {
            final LibrarySavesController saves = ref.read(
              librarySavesControllerProvider.notifier,
            );
            unawaited(isLiked ? saves.unlike(track.id) : saves.like(track.id));
            ref
                .read(toastControllerProvider.notifier)
                .show(
                  isLiked
                      ? AppStrings.favRemovedDesktop
                      : AppStrings.favAddedDesktop,
                );
          },
          builder: (bool hovered) => Container(
            width: size,
            height: size,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: hovered
                  ? AppColors.ghostFillStrong
                  : filled
                  ? AppColors.ghostFill
                  : null,
            ),
            child: Icon(
              isLiked ? Icons.favorite_rounded : Icons.favorite_border_rounded,
              size: size * 0.47,
              color: isLiked ? AppColors.pink : AppColors.textSecondary,
            ),
          ),
        ),
      ),
    );
  }
}
