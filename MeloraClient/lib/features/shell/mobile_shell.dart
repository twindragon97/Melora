/// Shell móvil, copiado del prototipo (M:L692-721 y L847-852): contenido con
/// scroll, mini-player flotante y barra de navegación de cinco pestañas. El
/// toast ya no se pinta aquí sino en `MobileToastHost`, por encima de todas
/// las rutas (también las que se montan fuera de este shell).
///
/// `splash`, `connect` y `login` no viven dentro de este shell (son rutas fuera
/// del `StatefulShellRoute`), así que "sin navegación en las pantallas de
/// acceso" se cumple por construcción del árbol de rutas. Igual con el
/// mini-player: cuando `/player` está abierto cubre esta pantalla entera.
library;

import 'dart:async';
import 'dart:ui' show ImageFilter;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../domain/artwork.dart';
import '../../domain/track.dart';
import '../../domain/user.dart';
import '../../state/catalog_controller.dart';
import '../../state/server_downloads_controller.dart';
import '../../state/listen_accumulator.dart';
import '../../state/listen_outbox.dart';
import '../../state/library_saves_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/nav_icon.dart';
import '../../ui/progress_strip.dart';
import '../../ui/artwork_image.dart';
import '../../ui/strings/app_strings.dart';
import '../downloads/live_updates_paused.dart' show DownloadsBadgeVisibility;

/// Alto de la barra de navegación del prototipo, sin contar el inset inferior
/// del sistema.
const double _navHeight = 74;

class MobileShell extends ConsumerWidget {
  const MobileShell({required this.navigationShell, super.key});

  final StatefulNavigationShell navigationShell;

  /// Las cinco pestañas. El prototipo dibuja cada una como un contorno
  /// geométrico (M:L1406); aquí se sustituyeron por iconos reconocibles a
  /// petición del owner, conservando lo que sí comunica la selección: contorno
  /// blanco, y relleno de degradado en la pestaña activa.
  ///
  /// Getter y no `const`: la etiqueta depende del idioma activo en cada lectura.
  static List<_MobileTab> get _tabs => <_MobileTab>[
    _MobileTab(AppStrings.navHome, NavGlyph.home),
    _MobileTab(AppStrings.navSearch, NavGlyph.search),
    _MobileTab(AppStrings.navLibrary, NavGlyph.library),
    _MobileTab(AppStrings.navDownloads, NavGlyph.downloads),
    _MobileTab(AppStrings.navProfile, NavGlyph.profile),
  ];

  static const int _downloadsTabIndex = 3;

  /// Insignia de Downloads: descargándose más en cola, del servidor.
  int _activeDownloadsCount(WidgetRef ref) =>
      ref.watch(serverDownloadsBadgeProvider);

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    ref.watch(listenAccumulatorProvider);
    ref.watch(listenOutboxProvider);
    final int downloadsBadge = _activeDownloadsCount(ref);
    final double bottomInset = MediaQuery.paddingOf(context).bottom;

    return DownloadsBadgeVisibility(
      child: Scaffold(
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
          ],
        ),
      ),
    );
  }
}

class _MobileTab {
  const _MobileTab(this.label, this.glyph);

  final String label;
  final NavGlyph glyph;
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
          decoration: BoxDecoration(
            gradient: LinearGradient(
              begin: Alignment.topCenter,
              end: Alignment.bottomCenter,
              colors: <Color>[AppColors.app.withAlpha(0xBF), AppColors.app],
              stops: <double>[0, 0.45],
            ),
            border: Border(top: BorderSide(color: AppColors.veil(0x0F))),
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
                      NavIcon(glyph: tab.glyph, selected: selected),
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
    // El estado de reproducción ya trae la pista que suena cuando quien la
    // puso a sonar la tenía a mano (`playTrack(..., track: ...)`); solo si
    // nadie se la dio (llamadas antiguas, caminos de mocks) se cae al
    // catálogo simulado de M0. Antes se buscaba *solo* ahí, y una pista del
    // servidor nunca está: el mini-player desaparecía en vez de dibujarse.
    final Track? track = playback.track ?? catalog.trackById(trackId);
    if (track == null) {
      return const SizedBox.shrink();
    }
    final Artwork? artwork = catalog.artworkOf(track.artworkId);
    // Hasta que llega `contains` (o si es externa) el corazón está vacío.
    final bool isLiked =
        !track.isExternal &&
        ref.watch(
          librarySavesControllerProvider.select(
            (LibrarySavesState saves) => saves.likedOverrides[trackId] ?? false,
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
          border: Border.all(color: AppColors.veil(0x0F)),
          boxShadow: <BoxShadow>[
            BoxShadow(
              color: AppColors.elevationShadow,
              blurRadius: 40,
              offset: const Offset(0, 18),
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
                  if (artwork == null)
                    ArtworkImage.server(
                      artworkId: track.artworkId,
                      fallbackText: track.artworkFallbackText,
                      size: 42,
                      radius: BorderRadius.circular(11),
                      initialsFontSize: 14,
                      gloss: CoverGloss.none,
                    )
                  else
                    ArtworkImage(
                      artwork: artwork,
                      fallbackText: track.artworkFallbackText,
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
                  // Sin `library.manage.own`, o con una pista externa (sin id de
                  // catálogo, D-188), no hay nada que hacer: el corazón no se
                  // pinta. Inerte, el toque caía en el mini y abría el
                  // reproductor, y el lector de pantalla anunciaba un botón vacío.
                  if (!track.isExternal && canManageLibrary)
                    _RoundButton(
                      onTap: () {
                        final LibrarySavesController saves = ref.read(
                          librarySavesControllerProvider.notifier,
                        );
                        unawaited(
                          isLiked ? saves.unlike(trackId) : saves.like(trackId),
                        );
                        ref
                            .read(toastControllerProvider.notifier)
                            .show(
                              isLiked
                                  ? AppStrings.favRemoved
                                  : AppStrings.favAdded,
                            );
                      },
                      semanticLabel: isLiked
                          ? AppStrings.actionUnlike
                          : AppStrings.actionLike,
                      child: Icon(
                        isLiked ? Icons.favorite : Icons.favorite_border,
                        size: 20,
                        color: isLiked
                            ? AppColors.pinkLight
                            : AppColors.textSecondary,
                      ),
                    ),
                  _RoundButton(
                    gradient: AppGradients.playSmall,
                    onTap: () => ref
                        .read(playbackControllerProvider.notifier)
                        .togglePlayPause(),
                    semanticLabel: isPlaying
                        ? AppStrings.playerPause
                        : AppStrings.actionPlay,
                    child: Icon(
                      isPlaying
                          ? Icons.pause_rounded
                          : Icons.play_arrow_rounded,
                      size: 22,
                      color: AppColors.onAccent,
                    ),
                  ),
                ],
              ),
            ),
            // El prototipo la lleva de borde a borde; por petición del owner
            // (2026-09-22) se separa de los lados con el mismo margen que el
            // contenido y el mismo aire por debajo que por encima.
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 0, 12, 9),
              child: ProgressStrip(fraction: progress),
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
