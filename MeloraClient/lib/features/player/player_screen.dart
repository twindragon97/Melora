/// Reproductor completo del móvil (`m0-client-architecture.md` §9.1 #19,
/// bloque B7a).
///
/// `D-37`: la ficha técnica es **honesta**. Se muestran los datos reales del
/// asset —códec, bitrate, sample rate, canales— y si un dato no existe, no se
/// enseña. Melora no afirma que algo es FLAC o 24/96 cuando la fuente no lo
/// ofrece, y en v1 la fuente no lo ofrece.
///
/// **En M0 no hay audio real**: la posición avanza con un planificador
/// determinista. Eso permite ver el estado visual del reproductor sin fingir
/// que reproduce.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/track.dart';
import '../../state/catalog_controller.dart';
import '../../state/library_controller.dart';
import '../../state/playback_controller.dart' as playback_state;
import '../../state/playback_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/empty_state.dart';
import '../../ui/strings/app_strings.dart';

class PlayerScreen extends ConsumerWidget {
  const PlayerScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    final PlaybackController controller = ref.read(
      playbackControllerProvider.notifier,
    );
    final String? trackId = playback.currentTrackId;

    if (trackId == null) {
      return Scaffold(
        appBar: AppBar(leading: const _CloseButton()),
        body: const SafeArea(
          child: Center(
            child: EmptyState(
              icon: Icons.music_note_outlined,
              title: AppStrings.playerNothingPlaying,
              shell: MeloraShell.mobile,
            ),
          ),
        ),
      );
    }

    final Track? track = ref
        .read(catalogControllerProvider.notifier)
        .trackById(trackId);
    if (track == null) {
      return const Scaffold(body: SizedBox.shrink());
    }

    final bool isLiked = ref
        .watch(libraryControllerProvider)
        .likedTrackIds
        .contains(trackId);

    return Scaffold(
      appBar: AppBar(
        leading: const _CloseButton(),
        title: const Text(AppStrings.playerNowPlaying),
        actions: <Widget>[
          IconButton(
            icon: const Icon(Icons.queue_music),
            tooltip: AppStrings.playerQueue,
            onPressed: () => context.push(Routes.queue),
          ),
        ],
      ),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(AppSpacing.xl),
          children: <Widget>[
            Center(
              child: ArtworkImage(
                artworkId: track.artworkId,
                fallbackSeed: track.id,
                fallbackText: track.title,
                size: AppSpacing.playerArtworkSize,
              ),
            ),
            const SizedBox(height: AppSpacing.xl),
            Row(
              children: <Widget>[
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(
                        track.title,
                        style: AppTypography.screenTitle(MeloraShell.mobile),
                      ),
                      const SizedBox(height: AppSpacing.xs),
                      Text(
                        track.artistName,
                        style: AppTypography.rowSubtitle,
                      ),
                    ],
                  ),
                ),
                IconButton(
                  icon: Icon(
                    isLiked ? Icons.favorite : Icons.favorite_border,
                    color: isLiked ? AppColors.pink : AppColors.textSecondary,
                  ),
                  onPressed: () => ref
                      .read(libraryControllerProvider.notifier)
                      .toggleLike(trackId),
                ),
              ],
            ),
            const SizedBox(height: AppSpacing.lg),
            _ProgressBar(playback: playback, controller: controller),
            const SizedBox(height: AppSpacing.lg),
            _TransportControls(playback: playback, controller: controller),
            const SizedBox(height: AppSpacing.xl),
            _FormatInfo(format: track.format),
          ],
        ),
      ),
    );
  }
}

class _CloseButton extends StatelessWidget {
  const _CloseButton();

  @override
  Widget build(BuildContext context) {
    return IconButton(
      icon: const Icon(Icons.keyboard_arrow_down),
      onPressed: () => context.pop(),
    );
  }
}

class _ProgressBar extends StatelessWidget {
  const _ProgressBar({required this.playback, required this.controller});

  final PlaybackSessionState playback;
  final PlaybackController controller;

  @override
  Widget build(BuildContext context) {
    final double maxSeconds = playback.duration.inSeconds
        .toDouble()
        .clamp(1, double.infinity);
    final double value = playback.position.inSeconds
        .toDouble()
        .clamp(0, maxSeconds);

    return Column(
      children: <Widget>[
        Slider(
          value: value,
          max: maxSeconds,
          onChanged: (double seconds) =>
              controller.seek(Duration(seconds: seconds.round())),
        ),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: <Widget>[
            Text(
              AppStrings.trackDurationLabel(playback.position),
              style: AppTypography.caption,
            ),
            Text(
              AppStrings.trackDurationLabel(playback.duration),
              style: AppTypography.caption,
            ),
          ],
        ),
      ],
    );
  }
}

class _TransportControls extends StatelessWidget {
  const _TransportControls({
    required this.playback,
    required this.controller,
  });

  final PlaybackSessionState playback;
  final PlaybackController controller;

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceEvenly,
      children: <Widget>[
        IconButton(
          icon: const Icon(Icons.shuffle),
          color: playback.shuffle ? AppColors.blue : AppColors.textSecondary,
          onPressed: controller.toggleShuffle,
        ),
        IconButton(
          icon: const Icon(Icons.skip_previous),
          iconSize: AppSpacing.xxl,
          onPressed: controller.previous,
        ),
        IconButton(
          icon: Icon(
            playback.playbackState == PlaybackState.playing
                ? Icons.pause_circle_filled
                : Icons.play_circle_filled,
          ),
          iconSize: AppSpacing.playerPlayButtonSize,
          onPressed: controller.togglePlayPause,
        ),
        IconButton(
          icon: const Icon(Icons.skip_next),
          iconSize: AppSpacing.xxl,
          onPressed: controller.next,
        ),
        IconButton(
          icon: Icon(
            playback.repeat == playback_state.RepeatMode.one
                ? Icons.repeat_one
                : Icons.repeat,
          ),
          color: playback.repeat == playback_state.RepeatMode.off
              ? AppColors.textSecondary
              : AppColors.blue,
          onPressed: controller.cycleRepeat,
        ),
      ],
    );
  }
}

/// Ficha técnica real del asset (`D-37`).
///
/// Si `format` es nulo —porque la pista todavía no tiene audio— **no se
/// inventa nada**: la sección simplemente no aparece. Y cada dato individual
/// se pinta solo si existe.
class _FormatInfo extends StatelessWidget {
  const _FormatInfo({required this.format});

  final AudioFormatInfo? format;

  @override
  Widget build(BuildContext context) {
    final AudioFormatInfo? info = format;
    if (info == null) {
      return const SizedBox.shrink();
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        const Text(
          AppStrings.playerFormatInfoTitle,
          style: AppTypography.sectionTitle,
        ),
        const SizedBox(height: AppSpacing.sm),
        Text(
          AppStrings.playerFormatInfoLine(
            codec: info.codec,
            bitrateKbps: info.bitrateKbps,
            sampleRateHz: info.sampleRateHz,
            channels: info.channels,
            container: info.container,
          ),
          style: AppTypography.caption,
        ),
      ],
    );
  }
}
