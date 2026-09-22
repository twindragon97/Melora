/// Shell móvil, copiado del prototipo (M:L692-721 y L847-852): contenido con
/// scroll, mini-player flotante, barra de navegación de cinco pestañas y toast.
///
/// `splash`, `connect` y `login` no viven dentro de este shell (son rutas fuera
/// del `StatefulShellRoute`), así que "sin navegación en las pantallas de
/// acceso" se cumple por construcción del árbol de rutas. Igual con el
/// mini-player: cuando `/player` está abierto cubre esta pantalla entera.
library;

import 'dart:ui' show ImageFilter;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../domain/artwork.dart';
import '../../domain/download.dart';
import '../../domain/track.dart';
import '../../state/catalog_controller.dart';
import '../../state/downloads_controller.dart';
import '../../state/library_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/strings/app_strings.dart';

/// Alto de la barra de navegación del prototipo, sin contar el inset inferior
/// del sistema.
const double _navHeight = 74;

class MobileShell extends ConsumerWidget {
  const MobileShell({required this.navigationShell, super.key});

  final StatefulNavigationShell navigationShell;

  /// Las cinco pestañas. Cada una se dibuja con una forma geométrica, no con un
  /// icono: el prototipo usa un contorno de 18 px con un radio distinto por
  /// pestaña (M:L1406), y la activa se rellena con degradado.
  static const List<_MobileTab> _tabs = <_MobileTab>[
    _MobileTab(AppStrings.navHome, 6),
    _MobileTab(AppStrings.navSearch, 9),
    _MobileTab(AppStrings.navLibrary, 4),
    _MobileTab(AppStrings.navDownloads, 6),
    _MobileTab(AppStrings.navProfile, 9),
  ];

  static const int _downloadsTabIndex = 3;

  /// Estados que cuentan como "descarga viva" para la insignia de Downloads:
  /// lo que el usuario tiene pendiente de terminar.
  static const Set<Availability> _activeAvailabilities = <Availability>{
    Availability.downloading,
    Availability.queued,
    Availability.matching,
  };

  int _activeDownloadsCount(WidgetRef ref) {
    final DownloadsState downloads = ref.watch(downloadsControllerProvider);
    final CatalogState catalog = ref.watch(catalogControllerProvider);
    return <String>{
      for (final DownloadRequest request in downloads.requests)
        if (_activeAvailabilities.contains(
          catalog.globalAvailability[request.trackId],
        ))
          request.trackId,
    }.length;
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    final ToastState toast = ref.watch(toastControllerProvider);
    final int downloadsBadge = _activeDownloadsCount(ref);
    final double bottomInset = MediaQuery.paddingOf(context).bottom;

    return Scaffold(
      backgroundColor: AppColors.app,
      body: Stack(
        children: <Widget>[
          Positioned.fill(child: navigationShell),
          if (playback.currentTrackId != null)
            Positioned(
              left: 10,
              right: 10,
              bottom: _navHeight + bottomInset,
              child: _MiniPlayer(playback: playback),
            ),
          Positioned(
            left: 0,
            right: 0,
            bottom: 0,
            child: _NavBar(
              tabs: _tabs,
              currentIndex: navigationShell.currentIndex,
              badgeFor: (int index) =>
                  index == _downloadsTabIndex ? downloadsBadge : 0,
              bottomInset: bottomInset,
              onSelected: (int index) => navigationShell.goBranch(
                index,
                initialLocation: index == navigationShell.currentIndex,
              ),
            ),
          ),
          if (toast.message != null)
            Positioned(
              left: 16,
              right: 16,
              bottom: 158 + bottomInset,
              child: _Toast(message: toast.message!),
            ),
        ],
      ),
    );
  }
}

class _MobileTab {
  const _MobileTab(this.label, this.shapeRadius);

  final String label;

  /// Radio de la forma de 18 px: 9 es un círculo.
  final double shapeRadius;
}

/// Barra de navegación (M:L707-721): 74 px, degradado a opaco, línea superior
/// y desenfoque del contenido que pasa por debajo.
class _NavBar extends StatelessWidget {
  const _NavBar({
    required this.tabs,
    required this.currentIndex,
    required this.badgeFor,
    required this.bottomInset,
    required this.onSelected,
  });

  final List<_MobileTab> tabs;
  final int currentIndex;
  final int Function(int index) badgeFor;
  final double bottomInset;
  final ValueChanged<int> onSelected;

  @override
  Widget build(BuildContext context) {
    return ClipRect(
      child: BackdropFilter(
        filter: ImageFilter.blur(sigmaX: 14, sigmaY: 14),
        child: Container(
          height: _navHeight + bottomInset,
          padding: EdgeInsets.fromLTRB(6, 8, 6, bottomInset),
          decoration: const BoxDecoration(
            gradient: LinearGradient(
              begin: Alignment.topCenter,
              end: Alignment.bottomCenter,
              colors: <Color>[Color(0xBF0A0B14), AppColors.app],
              stops: <double>[0, 0.45],
            ),
            border: Border(top: BorderSide(color: Color(0x0FFFFFFF))),
          ),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              for (int i = 0; i < tabs.length; i++)
                Expanded(
                  child: _NavItem(
                    tab: tabs[i],
                    selected: i == currentIndex,
                    badge: badgeFor(i),
                    onTap: () => onSelected(i),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _NavItem extends StatelessWidget {
  const _NavItem({
    required this.tab,
    required this.selected,
    required this.badge,
    required this.onTap,
  });

  final _MobileTab tab;
  final bool selected;
  final int badge;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final Color color = selected ? AppColors.textPrimary : AppColors.textFaint;

    return Semantics(
      button: true,
      selected: selected,
      label: tab.label,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 52),
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                SizedBox(
                  width: 22,
                  height: 22,
                  child: Stack(
                    clipBehavior: Clip.none,
                    alignment: Alignment.center,
                    children: <Widget>[
                      Container(
                        width: 18,
                        height: 18,
                        decoration: BoxDecoration(
                          gradient: selected ? AppGradients.navActive : null,
                          border: Border.all(color: color, width: 2),
                          borderRadius: BorderRadius.circular(tab.shapeRadius),
                        ),
                      ),
                      if (badge > 0)
                        Positioned(
                          top: -2,
                          right: -3,
                          child: Container(
                            constraints: const BoxConstraints(minWidth: 15),
                            height: 15,
                            padding: const EdgeInsets.symmetric(horizontal: 3),
                            alignment: Alignment.center,
                            decoration: BoxDecoration(
                              gradient: AppGradients.badge,
                              borderRadius: BorderRadius.circular(99),
                            ),
                            child: Text(
                              '$badge',
                              style: AppTypography.badge.copyWith(
                                fontSize: 9,
                                letterSpacing: 0,
                                height: 1,
                              ),
                            ),
                          ),
                        ),
                    ],
                  ),
                ),
                const SizedBox(height: 5),
                Text(
                  tab.label,
                  style: AppTypography.navLabel.copyWith(color: color),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// Mini-player flotante (M:L692-705): tarjeta de 18 px de radio, portada de
/// 42 px, título y artista, corazón, botón de play con degradado y una barra
/// de progreso de 3 px al pie.
class _MiniPlayer extends ConsumerWidget {
  const _MiniPlayer({required this.playback});

  final PlaybackSessionState playback;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final String trackId = playback.currentTrackId!;
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final Track? track = catalog.trackById(trackId);
    if (track == null) {
      return const SizedBox.shrink();
    }
    final Artwork? artwork = catalog.artworkOf(track.artworkId);
    final bool isLiked = ref
        .watch(libraryControllerProvider)
        .likedTrackIds
        .contains(trackId);
    final bool isPlaying = playback.playbackState == PlaybackState.playing;
    final double progress = playback.duration.inMilliseconds == 0
        ? 0
        : playback.position.inMilliseconds / playback.duration.inMilliseconds;

    return GestureDetector(
      onTap: () => context.push(Routes.player),
      child: Container(
        clipBehavior: Clip.antiAlias,
        decoration: BoxDecoration(
          color: AppColors.surfaceRaised,
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: const Color(0x0FFFFFFF)),
          boxShadow: const <BoxShadow>[
            BoxShadow(
              color: Color(0xF2000000),
              blurRadius: 40,
              offset: Offset(0, 18),
              spreadRadius: -18,
            ),
          ],
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
              child: Row(
                children: <Widget>[
                  ArtworkImage(
                    artwork: artwork,
                    fallbackText: track.albumName,
                    size: 42,
                    radius: BorderRadius.circular(11),
                    initialsFontSize: 14,
                    gloss: CoverGloss.none,
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          track.title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: AppTypography.cardTitle.copyWith(height: 1.2),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          track.artistName,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: AppTypography.cardSubtitle,
                        ),
                      ],
                    ),
                  ),
                  _RoundButton(
                    onTap: () => ref
                        .read(libraryControllerProvider.notifier)
                        .toggleLike(trackId),
                    semanticLabel: isLiked
                        ? AppStrings.actionUnlike
                        : AppStrings.actionLike,
                    child: Icon(
                      isLiked ? Icons.favorite : Icons.favorite_border,
                      size: 20,
                      color: isLiked ? AppColors.pink : AppColors.textSecondary,
                    ),
                  ),
                  _RoundButton(
                    gradient: AppGradients.playSmall,
                    onTap: () => ref
                        .read(playbackControllerProvider.notifier)
                        .togglePlayPause(),
                    semanticLabel: AppStrings.actionPlay,
                    child: Icon(
                      isPlaying
                          ? Icons.pause_rounded
                          : Icons.play_arrow_rounded,
                      size: 22,
                      color: AppColors.textPrimary,
                    ),
                  ),
                ],
              ),
            ),
            SizedBox(
              height: 3,
              child: Stack(
                children: <Widget>[
                  const Positioned.fill(
                    child: ColoredBox(color: Color(0x14FFFFFF)),
                  ),
                  FractionallySizedBox(
                    widthFactor: progress.clamp(0.0, 1.0),
                    child: DecoratedBox(
                      decoration: BoxDecoration(
                        gradient: AppGradients.progress,
                      ),
                      child: const SizedBox.expand(),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Botón circular de 44 px del mini-player.
class _RoundButton extends StatelessWidget {
  const _RoundButton({
    required this.onTap,
    required this.child,
    required this.semanticLabel,
    this.gradient,
  });

  final VoidCallback onTap;
  final Widget child;
  final String semanticLabel;
  final Gradient? gradient;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: semanticLabel,
      child: GestureDetector(
        onTap: onTap,
        child: Container(
          width: 44,
          height: 44,
          alignment: Alignment.center,
          decoration: BoxDecoration(shape: BoxShape.circle, gradient: gradient),
          child: child,
        ),
      ),
    );
  }
}

/// Toast (M:L847-852): tarjeta con un punto de degradado y el mensaje.
class _Toast extends StatelessWidget {
  const _Toast({required this.message});

  final String message;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 13),
      decoration: BoxDecoration(
        color: AppColors.surfaceRaised,
        borderRadius: BorderRadius.circular(15),
        border: Border.all(color: const Color(0x14FFFFFF)),
        boxShadow: const <BoxShadow>[
          BoxShadow(
            color: Color(0xF2000000),
            blurRadius: 40,
            offset: Offset(0, 20),
            spreadRadius: -18,
          ),
        ],
      ),
      child: Row(
        children: <Widget>[
          Container(
            width: 8,
            height: 8,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              gradient: AppGradients.badge,
            ),
          ),
          const SizedBox(width: 11),
          Expanded(
            child: Text(
              message,
              style: AppTypography.listTitle.copyWith(
                fontSize: 13.5,
                height: 1.4,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
