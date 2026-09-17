/// Shell propio de móvil (`m0-client-architecture.md` §9.1): contenido con
/// scroll + mini-player + bottom nav de 5 pestañas.
///
/// `splash`, `connect` y `login` no viven dentro de este shell (son rutas
/// fuera del `StatefulShellRoute`), así que las reglas "sin nav en
/// autenticación" y "mini-player solo si el reproductor completo está
/// cerrado" se cumplen por construcción del árbol de rutas, no con lógica
/// adicional aquí: cuando `/player` está abierto, cubre esta pantalla por
/// completo, y cuando estamos en splash/connect/login este widget ni
/// siquiera está montado.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/download.dart';
import '../../domain/track.dart';
import '../../state/catalog_controller.dart';
import '../../state/downloads_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/equalizer_bars.dart';
import '../../ui/melora_toast.dart';
import '../../ui/strings/app_strings.dart';

class MobileShell extends ConsumerWidget {
  const MobileShell({required this.navigationShell, super.key});

  final StatefulNavigationShell navigationShell;

  static const List<_MobileTab> _tabs = <_MobileTab>[
    _MobileTab(AppStrings.navHome, Icons.home_rounded),
    _MobileTab(AppStrings.navSearch, Icons.search_rounded),
    _MobileTab(AppStrings.navLibrary, Icons.library_music_rounded),
    _MobileTab(AppStrings.navDownloads, Icons.download_rounded),
    _MobileTab(AppStrings.navProfile, Icons.person_rounded),
  ];

  static const int _downloadsTabIndex = 3;

  /// Solicitudes del usuario cuya pista global sigue en un estado activo
  /// (no terminal): lo que muestra el badge de la pestaña Downloads.
  static const Set<Availability> _activeAvailabilities = <Availability>{
    Availability.downloading,
    Availability.queued,
    Availability.needsPick,
  };

  int _activeDownloadsCount(WidgetRef ref) {
    final DownloadsState downloads = ref.watch(downloadsControllerProvider);
    final CatalogState catalog = ref.watch(catalogControllerProvider);
    return downloads.requests
        .where(
          (DownloadRequest request) => _activeAvailabilities.contains(
            catalog.globalAvailability[request.trackId],
          ),
        )
        .length;
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    final ToastState toast = ref.watch(toastControllerProvider);
    final int downloadsBadge = _activeDownloadsCount(ref);

    return Scaffold(
      backgroundColor: AppColors.app,
      body: Stack(
        children: <Widget>[
          Positioned.fill(child: navigationShell),
          if (playback.currentTrackId != null)
            Positioned(
              left: 0,
              right: 0,
              bottom: AppSpacing.bottomNavHeight,
              child: _MiniPlayer(playback: playback),
            ),
          if (toast.message != null)
            MeloraToast(message: toast.message!, shell: MeloraShell.mobile),
        ],
      ),
      bottomNavigationBar: SizedBox(
        height: AppSpacing.bottomNavHeight,
        child: ColoredBox(
          color: AppColors.surfaceRaised,
          child: Row(
            children: <Widget>[
              for (int i = 0; i < _tabs.length; i++)
                Expanded(
                  child: _MobileTabButton(
                    tab: _tabs[i],
                    selected: i == navigationShell.currentIndex,
                    badgeCount: i == _downloadsTabIndex ? downloadsBadge : 0,
                    onTap: () => navigationShell.goBranch(
                      i,
                      initialLocation: i == navigationShell.currentIndex,
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _MobileTab {
  const _MobileTab(this.label, this.icon);

  final String label;
  final IconData icon;
}

class _MobileTabButton extends StatelessWidget {
  const _MobileTabButton({
    required this.tab,
    required this.selected,
    required this.badgeCount,
    required this.onTap,
  });

  final _MobileTab tab;
  final bool selected;
  final int badgeCount;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final Color color = selected ? AppColors.textPrimary : AppColors.textMuted;

    return InkWell(
      onTap: onTap,
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: <Widget>[
          Stack(
            clipBehavior: Clip.none,
            children: <Widget>[
              Icon(tab.icon, color: color),
              if (badgeCount > 0)
                Positioned(
                  right: -AppSpacing.xs,
                  top: -AppSpacing.xs,
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: AppSpacing.xs,
                    ),
                    decoration: const BoxDecoration(
                      color: AppColors.pink,
                      shape: BoxShape.circle,
                    ),
                    child: Text(
                      '$badgeCount',
                      style: AppTypography.caption.copyWith(
                        color: AppColors.textPrimary,
                      ),
                    ),
                  ),
                ),
            ],
          ),
          Text(tab.label, style: AppTypography.caption.copyWith(color: color)),
        ],
      ),
    );
  }
}

class _MiniPlayer extends ConsumerWidget {
  const _MiniPlayer({required this.playback});

  final PlaybackSessionState playback;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Track? track = ref
        .read(catalogControllerProvider.notifier)
        .trackById(playback.currentTrackId!);
    if (track == null) {
      return const SizedBox.shrink();
    }

    final bool isPlaying = playback.playbackState == PlaybackState.playing;

    return GestureDetector(
      onTap: () => context.push(Routes.player),
      child: Container(
        height: AppSpacing.miniPlayerHeight,
        color: AppColors.surfaceRaised,
        padding: const EdgeInsets.symmetric(horizontal: AppSpacing.md),
        child: Row(
          children: <Widget>[
            ArtworkImage(
              artworkId: track.artworkId,
              fallbackSeed: track.id,
              fallbackText: track.title,
              size: AppSpacing.trackRowArtworkSize,
            ),
            const SizedBox(width: AppSpacing.sm),
            Expanded(
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    track.title,
                    style: AppTypography.rowTitle,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                  Text(
                    track.artistName,
                    style: AppTypography.rowSubtitle,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                ],
              ),
            ),
            EqualizerBars(isAnimating: isPlaying),
            const SizedBox(width: AppSpacing.sm),
            IconButton(
              icon: Icon(
                isPlaying ? Icons.pause_rounded : Icons.play_arrow_rounded,
                color: AppColors.textPrimary,
              ),
              onPressed: () =>
                  ref.read(playbackControllerProvider.notifier).togglePlayPause(),
            ),
          ],
        ),
      ),
    );
  }
}
