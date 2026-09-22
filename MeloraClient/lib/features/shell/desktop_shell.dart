/// Shell propio de escritorio (`m0-client-architecture.md` §9.2): barra de
/// título + sidebar 250 px + área principal + panel derecho 312 px +
/// barra de reproducción inferior siempre visible.
///
/// Windows usa su propio cromo de ventana: esta barra de título **no**
/// dibuja los semáforos de macOS del prototipo, solo el historial, la
/// búsqueda y el avatar.
library;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart' hide RepeatMode;
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/desktop_router.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/download.dart';
import '../../domain/playlist.dart';
import '../../domain/track.dart';
import '../../domain/user.dart';
import '../../state/catalog_controller.dart';
import '../../state/downloads_controller.dart';
import '../../state/library_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/queue_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/melora_toast.dart';
import '../../ui/strings/app_strings.dart';

/// Pestaña visible del panel derecho.
enum _RightPanelTab { nowPlaying, queue }

class DesktopShell extends ConsumerStatefulWidget {
  const DesktopShell({required this.location, required this.child, super.key});

  final String location;
  final Widget child;

  @override
  ConsumerState<DesktopShell> createState() => _DesktopShellState();
}

class _DesktopShellState extends ConsumerState<DesktopShell> {
  final FocusNode _searchFocusNode = FocusNode();
  final TextEditingController _searchController = TextEditingController();
  bool _rightPanelOpen = true;
  _RightPanelTab _rightPanelTab = _RightPanelTab.nowPlaying;

  @override
  void initState() {
    super.initState();
    ref.read(desktopHistoryProvider.notifier).recordLocation(widget.location);
  }

  @override
  void didUpdateWidget(covariant DesktopShell oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.location != widget.location) {
      ref.read(desktopHistoryProvider.notifier).recordLocation(widget.location);
    }
  }

  @override
  void dispose() {
    _searchFocusNode.dispose();
    _searchController.dispose();
    super.dispose();
  }

  void _goBack() {
    final String? target = ref.read(desktopHistoryProvider.notifier).back();
    if (target != null) {
      context.go(target);
    }
  }

  void _goForward() {
    final String? target = ref.read(desktopHistoryProvider.notifier).forward();
    if (target != null) {
      context.go(target);
    }
  }

  void _openRightPanel(_RightPanelTab tab) {
    setState(() {
      _rightPanelOpen = true;
      _rightPanelTab = tab;
    });
  }

  @override
  Widget build(BuildContext context) {
    final DesktopDensity density = LayoutResolver.densityOf(context);
    final DesktopHistoryState history = ref.watch(desktopHistoryProvider);
    final ToastState toast = ref.watch(toastControllerProvider);
    final bool overlayRightPanel = density != DesktopDensity.full;
    final bool compactSidebar = density == DesktopDensity.compact;

    return CallbackShortcuts(
      bindings: <ShortcutActivator, VoidCallback>{
        const SingleActivator(LogicalKeyboardKey.arrowLeft, alt: true): _goBack,
        const SingleActivator(LogicalKeyboardKey.arrowRight, alt: true):
            _goForward,
        const SingleActivator(LogicalKeyboardKey.keyK, control: true): () =>
            _searchFocusNode.requestFocus(),
      },
      child: Focus(
        autofocus: true,
        child: Listener(
          onPointerDown: (PointerDownEvent event) {
            if (event.buttons & kBackMouseButton != 0) {
              _goBack();
            } else if (event.buttons & kForwardMouseButton != 0) {
              _goForward();
            }
          },
          child: Scaffold(
            backgroundColor: AppColors.desktopChrome,
            body: Stack(
              children: <Widget>[
                Column(
                  children: <Widget>[
                    _TitleBar(
                      canGoBack: history.canGoBack,
                      canGoForward: history.canGoForward,
                      onBack: _goBack,
                      onForward: _goForward,
                      searchFocusNode: _searchFocusNode,
                      searchController: _searchController,
                    ),
                    Expanded(
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: <Widget>[
                          _Sidebar(compact: compactSidebar),
                          Expanded(child: widget.child),
                          if (_rightPanelOpen && !overlayRightPanel)
                            _RightPanel(
                              activeTab: _rightPanelTab,
                              onTabChanged: (_RightPanelTab tab) =>
                                  setState(() => _rightPanelTab = tab),
                              onCollapse: () =>
                                  setState(() => _rightPanelOpen = false),
                            ),
                        ],
                      ),
                    ),
                    _PlaybackBar(
                      rightPanelOpen: _rightPanelOpen,
                      onToggleRightPanel: () =>
                          _openRightPanel(_RightPanelTab.queue),
                    ),
                  ],
                ),
                if (_rightPanelOpen && overlayRightPanel)
                  Positioned(
                    top: AppSpacing.playbackBarHeight,
                    right: 0,
                    bottom: AppSpacing.playbackBarHeight,
                    child: _RightPanel(
                      activeTab: _rightPanelTab,
                      onTabChanged: (_RightPanelTab tab) =>
                          setState(() => _rightPanelTab = tab),
                      onCollapse: () => setState(() => _rightPanelOpen = false),
                    ),
                  ),
                if (toast.message != null)
                  MeloraToast(
                    message: toast.message!,
                    shell: MeloraShell.desktop,
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _TitleBar extends ConsumerWidget {
  const _TitleBar({
    required this.canGoBack,
    required this.canGoForward,
    required this.onBack,
    required this.onForward,
    required this.searchFocusNode,
    required this.searchController,
  });

  final bool canGoBack;
  final bool canGoForward;
  final VoidCallback onBack;
  final VoidCallback onForward;
  final FocusNode searchFocusNode;
  final TextEditingController searchController;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final int downloadsBadge = _activeDownloadsCount(ref);
    final SessionState session = ref.watch(sessionControllerProvider);

    return Container(
      height: AppSpacing.xxxl,
      color: AppColors.desktopChrome,
      padding: const EdgeInsets.symmetric(horizontal: AppSpacing.md),
      child: Row(
        children: <Widget>[
          IconButton(
            icon: const Icon(Icons.chevron_left_rounded),
            color: canGoBack ? AppColors.textPrimary : AppColors.textDisabled,
            onPressed: canGoBack ? onBack : null,
          ),
          IconButton(
            icon: const Icon(Icons.chevron_right_rounded),
            color: canGoForward
                ? AppColors.textPrimary
                : AppColors.textDisabled,
            onPressed: canGoForward ? onForward : null,
          ),
          const SizedBox(width: AppSpacing.md),
          Expanded(
            child: TextField(
              focusNode: searchFocusNode,
              controller: searchController,
              style: AppTypography.body,
              decoration: InputDecoration(
                isDense: true,
                hintText: AppStrings.searchHint,
                filled: true,
                fillColor: AppColors.surface,
                border: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
                  borderSide: BorderSide.none,
                ),
              ),
              onSubmitted: (_) => context.go(Routes.search),
            ),
          ),
          const SizedBox(width: AppSpacing.md),
          _DownloadsPill(count: downloadsBadge),
          const SizedBox(width: AppSpacing.md),
          GestureDetector(
            onTap: () => context.go(Routes.settings),
            child: ArtworkImage(
              artworkId: session.user?.avatarArtworkId,
              fallbackSeed: session.user?.id ?? 'guest',
              fallbackText: session.user?.displayName ?? '?',
              size: AppSpacing.xl,
              radius: BorderRadius.circular(AppSpacing.radiusPill),
            ),
          ),
        ],
      ),
    );
  }
}

int _activeDownloadsCount(WidgetRef ref) {
  final DownloadsState downloads = ref.watch(downloadsControllerProvider);
  final CatalogState catalog = ref.watch(catalogControllerProvider);
  const Set<Availability> active = <Availability>{
    Availability.downloading,
    Availability.queued,
    Availability.needsPick,
  };
  return downloads.requests
      .where(
        (DownloadRequest request) =>
            active.contains(catalog.globalAvailability[request.trackId]),
      )
      .length;
}

class _DownloadsPill extends StatelessWidget {
  const _DownloadsPill({required this.count});

  final int count;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: () => context.go(Routes.downloads),
      child: Container(
        padding: const EdgeInsets.symmetric(
          horizontal: AppSpacing.md,
          vertical: AppSpacing.xs,
        ),
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            const Icon(
              Icons.download_rounded,
              size: AppSpacing.lg,
              color: AppColors.textSecondary,
            ),
            if (count > 0) ...<Widget>[
              const SizedBox(width: AppSpacing.xs),
              Text('$count', style: AppTypography.statusLabel),
            ],
          ],
        ),
      ),
    );
  }
}

class _Sidebar extends ConsumerWidget {
  const _Sidebar({required this.compact});

  final bool compact;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final LibraryState library = ref.watch(libraryControllerProvider);
    final bool canSeeAdmin = session.permissions.contains(Permission.usersRead);
    final double width = compact
        ? AppSpacing.sidebarCompactWidth
        : AppSpacing.sidebarWidth;

    return Container(
      width: width,
      color: AppColors.desktopChrome,
      padding: const EdgeInsets.symmetric(vertical: AppSpacing.lg),
      child: Column(
        children: <Widget>[
          const Text(AppStrings.appName, style: AppTypography.sectionTitle),
          const SizedBox(height: AppSpacing.xl),
          _SidebarEntry(
            icon: Icons.home_rounded,
            label: AppStrings.navHome,
            compact: compact,
            onTap: () => context.go(Routes.home),
          ),
          _SidebarEntry(
            icon: Icons.search_rounded,
            label: AppStrings.navSearch,
            compact: compact,
            onTap: () => context.go(Routes.search),
          ),
          _SidebarEntry(
            icon: Icons.download_rounded,
            label: AppStrings.navDownloads,
            compact: compact,
            onTap: () => context.go(Routes.downloads),
          ),
          _SidebarEntry(
            icon: Icons.library_music_rounded,
            label: AppStrings.libraryTitle,
            compact: compact,
            onTap: () => context.go(Routes.library),
          ),
          _SidebarEntry(
            icon: Icons.settings_rounded,
            label: AppStrings.navSettings,
            compact: compact,
            onTap: () => context.go(Routes.settings),
          ),
          if (canSeeAdmin)
            _SidebarEntry(
              icon: Icons.admin_panel_settings_rounded,
              label: AppStrings.navAdmin,
              compact: compact,
              onTap: () => context.go(Routes.admin),
            ),
          const SizedBox(height: AppSpacing.lg),
          if (!compact)
            Expanded(
              child: ListView(
                padding: const EdgeInsets.symmetric(horizontal: AppSpacing.md),
                children: <Widget>[
                  for (final Playlist playlist in library.playlists)
                    ListTile(
                      dense: true,
                      title: Text(playlist.name, style: AppTypography.body),
                      onTap: () => context.go(Routes.playlist(playlist.id)),
                    ),
                  IconButton(
                    icon: const Icon(
                      Icons.add_rounded,
                      color: AppColors.textSecondary,
                    ),
                    onPressed: () => context.go(Routes.playlistNew),
                  ),
                ],
              ),
            )
          else
            const Spacer(),
          if (!compact)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: AppSpacing.md),
              child: Text(
                session.server?.serverName ?? '',
                style: AppTypography.caption,
                overflow: TextOverflow.ellipsis,
              ),
            ),
        ],
      ),
    );
  }
}

class _SidebarEntry extends StatelessWidget {
  const _SidebarEntry({
    required this.icon,
    required this.label,
    required this.compact,
    required this.onTap,
  });

  final IconData icon;
  final String label;
  final bool compact;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    if (compact) {
      return IconButton(
        icon: Icon(icon, color: AppColors.textSecondary),
        onPressed: onTap,
        tooltip: label,
      );
    }
    return ListTile(
      dense: true,
      leading: Icon(icon, color: AppColors.textSecondary),
      title: Text(label, style: AppTypography.body),
      onTap: onTap,
    );
  }
}

class _RightPanel extends ConsumerWidget {
  const _RightPanel({
    required this.activeTab,
    required this.onTabChanged,
    required this.onCollapse,
  });

  final _RightPanelTab activeTab;
  final ValueChanged<_RightPanelTab> onTabChanged;
  final VoidCallback onCollapse;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final QueueState queue = ref.watch(queueControllerProvider);

    return Container(
      width: AppSpacing.rightPanelWidth,
      color: AppColors.surface,
      child: Column(
        children: <Widget>[
          Row(
            children: <Widget>[
              Expanded(
                child: _RightPanelTabButton(
                  label: AppStrings.queueNowPlaying,
                  selected: activeTab == _RightPanelTab.nowPlaying,
                  onTap: () => onTabChanged(_RightPanelTab.nowPlaying),
                ),
              ),
              Expanded(
                child: _RightPanelTabButton(
                  label: AppStrings.screenTitleQueue,
                  selected: activeTab == _RightPanelTab.queue,
                  onTap: () => onTabChanged(_RightPanelTab.queue),
                ),
              ),
              IconButton(
                icon: const Icon(
                  Icons.chevron_right_rounded,
                  color: AppColors.textSecondary,
                ),
                onPressed: onCollapse,
              ),
            ],
          ),
          Expanded(
            child: activeTab == _RightPanelTab.nowPlaying
                ? const _NowPlayingPanel()
                : ListView(
                    padding: const EdgeInsets.all(AppSpacing.md),
                    children: <Widget>[
                      const Text(
                        AppStrings.queueNowPlaying,
                        style: AppTypography.sectionTitle,
                      ),
                      const SizedBox(height: AppSpacing.sm),
                      const Text(
                        AppStrings.queueNextUp,
                        style: AppTypography.sectionTitle,
                      ),
                      for (final String trackId in queue.trackIds)
                        Padding(
                          padding: const EdgeInsets.symmetric(
                            vertical: AppSpacing.xs,
                          ),
                          child: Text(trackId, style: AppTypography.body),
                        ),
                    ],
                  ),
          ),
        ],
      ),
    );
  }
}

class _RightPanelTabButton extends StatelessWidget {
  const _RightPanelTabButton({
    required this.label,
    required this.selected,
    required this.onTap,
  });

  final String label;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: AppSpacing.md),
        child: Text(
          label,
          textAlign: TextAlign.center,
          style: AppTypography.statusLabel.copyWith(
            color: selected ? AppColors.textPrimary : AppColors.textMuted,
          ),
        ),
      ),
    );
  }
}

class _NowPlayingPanel extends ConsumerWidget {
  const _NowPlayingPanel();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    final String? trackId = playback.currentTrackId;
    if (trackId == null) {
      return const SizedBox.shrink();
    }
    final Track? track = ref
        .read(catalogControllerProvider.notifier)
        .trackById(trackId);
    if (track == null) {
      return const SizedBox.shrink();
    }

    return Padding(
      padding: const EdgeInsets.all(AppSpacing.md),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          ArtworkImage(
            artworkId: track.artworkId,
            fallbackSeed: track.id,
            fallbackText: track.title,
            size: AppSpacing.rightPanelWidth - AppSpacing.xl,
          ),
          const SizedBox(height: AppSpacing.md),
          Text(track.title, style: AppTypography.rowTitle),
          Text(track.artistName, style: AppTypography.rowSubtitle),
          const SizedBox(height: AppSpacing.md),
          TextButton(
            onPressed: () => context.go(Routes.artist(track.artistId)),
            child: const Text(AppStrings.nowPlayingGoToArtist),
          ),
        ],
      ),
    );
  }
}

class _PlaybackBar extends ConsumerWidget {
  const _PlaybackBar({
    required this.rightPanelOpen,
    required this.onToggleRightPanel,
  });

  final bool rightPanelOpen;
  final VoidCallback onToggleRightPanel;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    final PlaybackController controller = ref.read(
      playbackControllerProvider.notifier,
    );
    final Track? track = playback.currentTrackId == null
        ? null
        : ref
              .read(catalogControllerProvider.notifier)
              .trackById(playback.currentTrackId!);
    final bool isPlaying = playback.playbackState == PlaybackState.playing;

    return Container(
      height: AppSpacing.playbackBarHeight,
      color: AppColors.surfaceRaised,
      padding: const EdgeInsets.symmetric(horizontal: AppSpacing.lg),
      child: Row(
        children: <Widget>[
          SizedBox(
            width: AppSpacing.rightPanelWidth - AppSpacing.xxl,
            child: track == null
                ? const SizedBox.shrink()
                : Row(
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
                      IconButton(
                        icon: Icon(
                          track.isLiked
                              ? Icons.favorite_rounded
                              : Icons.favorite_border_rounded,
                          color: AppColors.pink,
                        ),
                        onPressed: () {},
                      ),
                    ],
                  ),
          ),
          Expanded(
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: <Widget>[
                Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: <Widget>[
                    IconButton(
                      icon: Icon(
                        Icons.shuffle_rounded,
                        color: playback.shuffle
                            ? AppColors.blue
                            : AppColors.textSecondary,
                      ),
                      onPressed: controller.toggleShuffle,
                    ),
                    IconButton(
                      icon: const Icon(Icons.skip_previous_rounded),
                      color: AppColors.textPrimary,
                      onPressed: controller.previous,
                    ),
                    IconButton(
                      icon: Icon(
                        isPlaying
                            ? Icons.pause_circle_filled_rounded
                            : Icons.play_circle_filled_rounded,
                      ),
                      color: AppColors.textPrimary,
                      onPressed: controller.togglePlayPause,
                    ),
                    IconButton(
                      icon: const Icon(Icons.skip_next_rounded),
                      color: AppColors.textPrimary,
                      onPressed: controller.next,
                    ),
                    IconButton(
                      icon: Icon(
                        Icons.repeat_rounded,
                        color: playback.repeat == RepeatMode.off
                            ? AppColors.textSecondary
                            : AppColors.blue,
                      ),
                      onPressed: controller.cycleRepeat,
                    ),
                  ],
                ),
                _SeekBar(
                  position: playback.position,
                  duration: playback.duration,
                  onSeek: controller.seek,
                ),
              ],
            ),
          ),
          SizedBox(
            width: AppSpacing.rightPanelWidth - AppSpacing.xxl,
            child: Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: <Widget>[
                if (track?.format != null)
                  Padding(
                    padding: const EdgeInsets.only(right: AppSpacing.sm),
                    child: Text(
                      track!.format!.codec.toUpperCase(),
                      style: AppTypography.caption,
                    ),
                  ),
                IconButton(
                  icon: Icon(
                    playback.muted
                        ? Icons.volume_off_rounded
                        : Icons.volume_up_rounded,
                    color: AppColors.textSecondary,
                  ),
                  onPressed: controller.toggleMute,
                ),
                SizedBox(
                  width: AppSpacing.xxxl * 2,
                  child: Slider(
                    value: playback.muted ? 0 : playback.volume,
                    onChanged: controller.setVolume,
                  ),
                ),
                IconButton(
                  icon: Icon(
                    rightPanelOpen
                        ? Icons.menu_open_rounded
                        : Icons.menu_rounded,
                    color: AppColors.textSecondary,
                  ),
                  onPressed: rightPanelOpen ? null : onToggleRightPanel,
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _SeekBar extends StatelessWidget {
  const _SeekBar({
    required this.position,
    required this.duration,
    required this.onSeek,
  });

  final Duration position;
  final Duration duration;
  final ValueChanged<Duration> onSeek;

  @override
  Widget build(BuildContext context) {
    final double totalMs = duration.inMilliseconds.toDouble();
    final double positionMs = position.inMilliseconds.toDouble().clamp(
      0,
      totalMs <= 0 ? 1 : totalMs,
    );

    return GestureDetector(
      onTapDown: (TapDownDetails details) {
        if (totalMs <= 0) {
          return;
        }
        final RenderBox box = context.findRenderObject()! as RenderBox;
        final double ratio = (details.localPosition.dx / box.size.width).clamp(
          0,
          1,
        );
        onSeek(Duration(milliseconds: (totalMs * ratio).round()));
      },
      child: SizedBox(
        height: AppSpacing.lg,
        child: Slider(
          value: totalMs <= 0 ? 0 : positionMs,
          max: totalMs <= 0 ? 1 : totalMs,
          onChanged: totalMs <= 0
              ? null
              : (double value) => onSeek(Duration(milliseconds: value.round())),
        ),
      ),
    );
  }
}
