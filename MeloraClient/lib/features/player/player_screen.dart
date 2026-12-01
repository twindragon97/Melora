/// Reproductor completo del móvil, copiado del prototipo (M:L723-760).
///
/// Anatomía: fondo teñido con el color de la portada; arriba, cerrar, "Now
/// playing" y la cola; la portada a todo el ancho; título, artista y corazón;
/// barra de progreso de 6 px con su punto brillante y los tiempos; los cinco
/// controles con el play de 72 px; y al pie "Add to playlist" y "Queue".
///
/// **En M0 no hay audio**: la posición avanza con un planificador
/// determinista. Eso deja ver el estado visual sin fingir que suena algo.
///
/// `D-37` permite enseñar la ficha técnica real del asset; el prototipo móvil
/// no la tiene en esta pantalla y se deja fuera para ser fiel al diseño. La
/// ficha técnica está en el panel del escritorio.
library;

import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/artwork.dart';
import '../../domain/track.dart';
import '../../domain/user.dart';
import '../../state/catalog_controller.dart';
import '../../state/library_saves_controller.dart';
import '../../state/playback_controller.dart' as playback_state;
import '../../state/playback_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/empty_state.dart';
import '../../ui/strings/app_strings.dart';
import '../detail/detail_scaffold.dart';

/// Tope de la portada en píxeles lógicos (D-247.3): nunca hace falta más de
/// 1200 px físicos, y los 400 lógicos mantienen intactos los móviles (el mayor
/// mide 386).
double _playerCoverCap(double devicePixelRatio) =>
    math.max(400, 1200 / devicePixelRatio);

/// 76 px como el prototipo; solo se reducen si la portada encoge por debajo
/// de sus 349 px.
double _initialsSize(double coverSize) =>
    coverSize < 349 ? coverSize * 76 / 349 : 76;

class PlayerScreen extends ConsumerWidget {
  const PlayerScreen({super.key});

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
    // servidor nunca está (D-122, mismo criterio que el mini-player móvil).
    final Track? track =
        playback.track ??
        (playback.currentTrackId == null
            ? null
            : catalog.trackById(playback.currentTrackId!));

    if (track == null) {
      return Scaffold(
        backgroundColor: AppColors.app,
        body: const SafeArea(
          child: Column(
            children: <Widget>[
              Padding(
                padding: EdgeInsets.all(22),
                child: Align(
                  alignment: Alignment.centerLeft,
                  child: _CircleButton(icon: Icons.keyboard_arrow_down_rounded),
                ),
              ),
              Expanded(
                child: EmptyState(
                  icon: Icons.music_note_outlined,
                  title: AppStrings.playerNothingPlaying,
                  shell: MeloraShell.mobile,
                ),
              ),
            ],
          ),
        ),
      );
    }

    final Artwork? artwork = catalog.artworkOf(track.artworkId);
    final Color tint = AppGradients.coverTint(artwork?.placeholderGradient);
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

    return Scaffold(
      backgroundColor: AppColors.app,
      body: DecoratedBox(
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: <Color>[tint.withValues(alpha: 0.35), AppColors.app],
            stops: const <double>[0, 0.58],
          ),
        ),
        child: SafeArea(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(22, 10, 22, 26),
            child: Column(
              children: <Widget>[
                Row(
                  children: <Widget>[
                    const _CircleButton(
                      icon: Icons.keyboard_arrow_down_rounded,
                    ),
                    Expanded(
                      child: Text(
                        AppStrings.playerNowPlaying.toUpperCase(),
                        textAlign: TextAlign.center,
                        style: AppTypography.heroKicker.copyWith(
                          fontSize: 11,
                          color: AppColors.textMuted,
                        ),
                      ),
                    ),
                    _CircleButton(
                      icon: Icons.queue_music_rounded,
                      onTap: () => context.push(Routes.queue),
                    ),
                  ],
                ),
                const SizedBox(height: 26),
                Expanded(
                  child: Column(
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: <Widget>[
                      // Flexible: en móviles bajos la portada cede altura para que
                      // controles y botones quepan; en el resto ocupa el ancho.
                      Flexible(
                        child: LayoutBuilder(
                          builder:
                              (
                                BuildContext context,
                                BoxConstraints constraints,
                              ) {
                                final double size = math.min(
                                  math.min(
                                    constraints.maxWidth,
                                    constraints.maxHeight,
                                  ),
                                  _playerCoverCap(
                                    MediaQuery.devicePixelRatioOf(context),
                                  ),
                                );
                                return DecoratedBox(
                                  decoration: BoxDecoration(
                                    boxShadow: <BoxShadow>[
                                      BoxShadow(
                                        color: AppColors.elevationShadow,
                                        blurRadius: 70,
                                        offset: const Offset(0, 40),
                                        spreadRadius: -30,
                                      ),
                                    ],
                                  ),
                                  child: artwork == null
                                      ? ArtworkImage.server(
                                          artworkId: track.artworkId,
                                          fallbackText:
                                              track.artworkFallbackText,
                                          size: size,
                                          radius: BorderRadius.circular(26),
                                          initialsFontSize: _initialsSize(size),
                                        )
                                      : ArtworkImage(
                                          artwork: artwork,
                                          fallbackText:
                                              track.artworkFallbackText,
                                          size: size,
                                          radius: BorderRadius.circular(26),
                                          initialsFontSize: _initialsSize(size),
                                        ),
                                );
                              },
                        ),
                      ),
                      const SizedBox(height: 26),
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.end,
                        children: <Widget>[
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: <Widget>[
                                Text(
                                  track.title,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: AppTypography.heroTitle.copyWith(
                                    height: 1.2,
                                    letterSpacing: -0.8,
                                  ),
                                ),
                                const SizedBox(height: 6),
                                Text(
                                  track.artistName,
                                  style: AppTypography.lead.copyWith(
                                    fontSize: 14.5,
                                    height: 1.2,
                                  ),
                                ),
                              ],
                            ),
                          ),
                          // Pista externa (sin id de catálogo, D-188) o sin
                          // permiso: no hay corazón, y el título ocupa el
                          // ancho.
                          if (!track.isExternal &&
                              canManageLibrary) ...<Widget>[
                            const SizedBox(width: 14),
                            _CircleButton(
                              size: 48,
                              icon: isLiked
                                  ? Icons.favorite_rounded
                                  : Icons.favorite_border_rounded,
                              iconColor: isLiked
                                  ? AppColors.pinkLight
                                  : AppColors.textSecondary,
                              onTap: () {
                                final LibrarySavesController saves = ref.read(
                                  librarySavesControllerProvider.notifier,
                                );
                                unawaited(
                                  isLiked
                                      ? saves.unlike(track.id)
                                      : saves.like(track.id),
                                );
                                ref
                                    .read(toastControllerProvider.notifier)
                                    .show(
                                      isLiked
                                          ? AppStrings.favRemoved
                                          : AppStrings.favAdded,
                                    );
                              },
                            ),
                          ],
                        ],
                      ),
                      const SizedBox(height: 22),
                      _ProgressBar(playback: playback, controller: controller),
                      const SizedBox(height: 20),
                      _Transport(playback: playback, controller: controller),
                      // Distancia fija a los controles: en el prototipo los botones van
                      // al fondo (`margin-top: auto`), y en móviles más altos que su
                      // maqueta de 812 px eso abría un hueco enorme (petición del
                      // owner, 2026-09-22). El bloque entero se centra en su lugar.
                      const SizedBox(height: 32),
                      Row(
                        children: <Widget>[
                          Expanded(
                            child: _FooterButton(
                              label: AppStrings.actionAddToPlaylist,
                              onTap: () => showAddToPlaylistSheet(
                                context,
                                ref,
                                track.id,
                              ),
                            ),
                          ),
                          const SizedBox(width: 10),
                          Expanded(
                            child: _FooterButton(
                              label: AppStrings.playerQueue,
                              onTap: () => context.push(Routes.queue),
                            ),
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// Botón circular translúcido (M:L726, L739).
class _CircleButton extends StatelessWidget {
  const _CircleButton({
    required this.icon,
    this.onTap,
    this.size = 44,
    this.iconColor,
  });

  final IconData icon;

  /// Por defecto cierra el reproductor.
  final VoidCallback? onTap;
  final double size;
  /// `null` vale el texto principal de la paleta activa (ADR-0045).
  final Color? iconColor;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap:
          onTap ??
          () {
            if (context.canPop()) {
              context.pop();
            }
          },
      child: Container(
        width: size,
        height: size,
        decoration: BoxDecoration(
          color: AppColors.ghostFillStrong,
          shape: BoxShape.circle,
        ),
        child: Icon(icon, size: 22, color: iconColor ?? AppColors.textPrimary),
      ),
    );
  }
}

/// Barra de progreso (M:L741-747): pista de 6 px, relleno con degradado, punto
/// blanco con brillo rosa y los tiempos debajo. Se puede tocar o arrastrar
/// para ir a otro punto.
class _ProgressBar extends StatelessWidget {
  const _ProgressBar({required this.playback, required this.controller});

  final PlaybackSessionState playback;
  final PlaybackController controller;

  @override
  Widget build(BuildContext context) {
    final int total = playback.duration.inMilliseconds;
    final double fraction = total == 0
        ? 0
        : (playback.position.inMilliseconds / total).clamp(0.0, 1.0);

    void seekTo(double dx, double width) {
      if (total == 0 || width <= 0) {
        return;
      }
      controller.seek(
        Duration(milliseconds: (total * (dx / width).clamp(0.0, 1.0)).round()),
      );
    }

    return Column(
      children: <Widget>[
        LayoutBuilder(
          builder: (BuildContext context, BoxConstraints constraints) {
            final double width = constraints.maxWidth;
            return GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTapDown: (TapDownDetails d) =>
                  seekTo(d.localPosition.dx, width),
              onHorizontalDragUpdate: (DragUpdateDetails d) =>
                  seekTo(d.localPosition.dx, width),
              child: SizedBox(
                height: 22,
                child: Stack(
                  clipBehavior: Clip.none,
                  alignment: Alignment.centerLeft,
                  children: <Widget>[
                    Container(
                      height: 6,
                      decoration: BoxDecoration(
                        color: AppColors.veil(0x1A),
                        borderRadius: BorderRadius.circular(4),
                      ),
                    ),
                    Container(
                      width: width * fraction,
                      height: 6,
                      decoration: BoxDecoration(
                        gradient: AppGradients.progress,
                        borderRadius: BorderRadius.circular(4),
                      ),
                    ),
                    Positioned(
                      left: width * fraction - 7,
                      child: Container(
                        width: 14,
                        height: 14,
                        decoration: const BoxDecoration(
                          color: Colors.white,
                          shape: BoxShape.circle,
                          boxShadow: <BoxShadow>[
                            BoxShadow(color: Color(0xCCFF2D87), blurRadius: 14),
                          ],
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            );
          },
        ),
        const SizedBox(height: 3),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: <Widget>[
            Text(
              AppStrings.trackDurationLabel(playback.position),
              style: AppTypography.timecode,
            ),
            Text(
              AppStrings.trackDurationLabel(playback.duration),
              style: AppTypography.timecode,
            ),
          ],
        ),
      ],
    );
  }
}

/// Controles (M:L748-754): shuffle y repeat en azul cuando están activos,
/// anterior y siguiente en blanco, y el play grande con degradado.
class _Transport extends StatelessWidget {
  const _Transport({required this.playback, required this.controller});

  final PlaybackSessionState playback;
  final PlaybackController controller;

  @override
  Widget build(BuildContext context) {
    final bool isPlaying = playback.playbackState == PlaybackState.playing;
    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: <Widget>[
        _TransportIcon(
          icon: Icons.shuffle_rounded,
          size: 48,
          color: playback.shuffle ? AppColors.blueLight : AppColors.textFaint,
          label: AppStrings.albumShuffle,
          onTap: controller.toggleShuffle,
        ),
        _TransportIcon(
          icon: Icons.skip_previous_rounded,
          size: 52,
          iconSize: 30,
          color: AppColors.textPrimary,
          label: AppStrings.playerPrevious,
          onTap: controller.previous,
        ),
        Semantics(
          button: true,
          label: isPlaying ? AppStrings.playerPause : AppStrings.actionPlay,
          child: GestureDetector(
            onTap: controller.togglePlayPause,
            child: Container(
              width: 72,
              height: 72,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                gradient: AppGradients.playLarge,
                boxShadow: const <BoxShadow>[
                  BoxShadow(
                    color: Color(0xD98B3DFF),
                    blurRadius: 40,
                    offset: Offset(0, 18),
                    spreadRadius: -14,
                  ),
                ],
              ),
              child: Icon(
                isPlaying ? Icons.pause_rounded : Icons.play_arrow_rounded,
                size: 36,
                color: AppColors.textPrimary,
              ),
            ),
          ),
        ),
        _TransportIcon(
          icon: Icons.skip_next_rounded,
          size: 52,
          iconSize: 30,
          color: AppColors.textPrimary,
          label: AppStrings.playerNext,
          onTap: controller.next,
        ),
        _TransportIcon(
          icon: playback.repeat == playback_state.RepeatMode.one
              ? Icons.repeat_one_rounded
              : Icons.repeat_rounded,
          size: 48,
          color: playback.repeat == playback_state.RepeatMode.off
              ? AppColors.textFaint
              : AppColors.blueLight,
          label: AppStrings.playerRepeat,
          onTap: controller.cycleRepeat,
        ),
      ],
    );
  }
}

class _TransportIcon extends StatelessWidget {
  const _TransportIcon({
    required this.icon,
    required this.size,
    required this.color,
    required this.label,
    required this.onTap,
    this.iconSize = 22,
  });

  final IconData icon;
  final double size;
  final double iconSize;
  final Color color;
  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: label,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: SizedBox(
          width: size,
          height: size,
          child: Icon(icon, size: iconSize, color: color),
        ),
      ),
    );
  }
}

/// Botón del pie (M:L756-757): 46 px, radio 14, relleno y borde suaves.
class _FooterButton extends StatelessWidget {
  const _FooterButton({required this.label, required this.onTap});

  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        height: 46,
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: AppColors.ghostFill,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: AppColors.veil(0x17)),
        ),
        child: Text(label, style: AppTypography.button.copyWith(fontSize: 13)),
      ),
    );
  }
}
