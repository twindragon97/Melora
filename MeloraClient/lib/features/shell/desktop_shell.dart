/// Shell de escritorio, copiado del prototipo (`Melora App Desktop.dc.html`,
/// D:L26-117 y D:L665-797): barra de título, sidebar de 250 px, área
/// principal, panel derecho de 312 px y barra de reproducción.
///
/// Diferencias con el prototipo, por decisión:
/// - Windows usa su propio cromo de ventana: no se dibujan los semáforos de
///   macOS (§9.4).
/// - Sin los botones EN/ES de la barra de título: el idioma vive solo en
///   Appearance y M0 entrega solo inglés (§9.3, petición del owner del
///   2026-09-22 de no repetir ajustes).
/// - Sin la entrada "Playlist" del sidebar, que en el prototipo solo era un
///   atajo a una playlist de ejemplo.
/// - Los iconos del sidebar son los mismos que los de la barra móvil (casa,
///   lupa…), con el mismo estado activo, en lugar de cuadrados y círculos.
/// - La ficha de "Now playing" enseña la ficha técnica **real** del asset
///   (`D-37`), no tamaño ni reproducciones inventados.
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
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../domain/artwork.dart';
import '../../domain/download.dart';
import '../../domain/playlist.dart';
import '../../domain/track.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../state/catalog_controller.dart';
import '../../state/downloads_controller.dart';
import '../../state/library_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/queue_controller.dart';
import '../../state/search_query_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/hoverable.dart';
import '../../ui/nav_icon.dart';
import '../../ui/strings/app_strings.dart';
import '../onboarding/onboarding_widgets.dart' show meloraLogoAsset;
import '../profile/profile_screen.dart' show serverHost;

/// Alto de la barra de título: 36 px de caja de búsqueda y 11 px arriba y
/// abajo (D:L29).
const double _titleBarHeight = 58;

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

  /// Anota la ruta en el historial de escritorio después del frame: el shell
  /// se construye durante la navegación y Riverpod no permite modificar un
  /// provider mientras se construye el árbol.
  void _recordLocation(String location) {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) {
        ref.read(desktopHistoryProvider.notifier).recordLocation(location);
      }
    });
  }

  @override
  void initState() {
    super.initState();
    _recordLocation(widget.location);
    _searchController.text = ref.read(searchQueryControllerProvider);
  }

  @override
  void didUpdateWidget(covariant DesktopShell oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.location != widget.location) {
      _recordLocation(widget.location);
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

  void _focusSearch() {
    if (widget.location == Routes.search) {
      _searchFocusNode.requestFocus();
      return;
    }
    // Entrar en Búsqueda monta una página nueva, y al montarse su ámbito de
    // foco se lo lleva. Pedir el foco antes no sirve de nada —se perdía y
    // había que pulsar la caja dos veces—, así que se pide cuando la página
    // ya está en pantalla.
    context.go(Routes.search);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) {
        _searchFocusNode.requestFocus();
      }
    });
  }

  void _toggleQueuePanel() {
    setState(() {
      final bool showingQueue =
          _rightPanelOpen && _rightPanelTab == _RightPanelTab.queue;
      _rightPanelOpen = !showingQueue;
      _rightPanelTab = _RightPanelTab.queue;
    });
  }

  @override
  Widget build(BuildContext context) {
    final DesktopDensity density = LayoutResolver.densityOf(context);
    final DesktopHistoryState history = ref.watch(desktopHistoryProvider);
    final ToastState toast = ref.watch(toastControllerProvider);
    final bool overlayRightPanel = density != DesktopDensity.full;
    final bool compactSidebar = density == DesktopDensity.compact;

    // El texto de la caja sigue al controlador compartido: la pantalla de
    // búsqueda puede cambiarlo (búsquedas recientes, limpiar).
    ref.listen<String>(searchQueryControllerProvider, (_, String next) {
      if (_searchController.text != next) {
        _searchController.value = TextEditingValue(
          text: next,
          selection: TextSelection.collapsed(offset: next.length),
        );
      }
    });

    final Widget rightPanel = _RightPanel(
      activeTab: _rightPanelTab,
      onTabChanged: (_RightPanelTab tab) =>
          setState(() => _rightPanelTab = tab),
      onCollapse: () => setState(() => _rightPanelOpen = false),
    );

    return CallbackShortcuts(
      bindings: <ShortcutActivator, VoidCallback>{
        const SingleActivator(LogicalKeyboardKey.arrowLeft, alt: true): _goBack,
        const SingleActivator(LogicalKeyboardKey.arrowRight, alt: true):
            _goForward,
        const SingleActivator(LogicalKeyboardKey.keyK, control: true):
            _focusSearch,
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
            backgroundColor: AppColors.app,
            body: Stack(
              children: <Widget>[
                Column(
                  children: <Widget>[
                    _TitleBar(
                      canGoBack: history.canGoBack,
                      canGoForward: history.canGoForward,
                      onBack: _goBack,
                      onForward: _goForward,
                      isOnSearch: widget.location == Routes.search,
                      searchFocusNode: _searchFocusNode,
                      searchController: _searchController,
                      onSearchTap: _focusSearch,
                    ),
                    Expanded(
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: <Widget>[
                          _Sidebar(
                            location: widget.location,
                            compact: compactSidebar,
                          ),
                          Expanded(
                            child: ColoredBox(
                              color: AppColors.app,
                              child: widget.child,
                            ),
                          ),
                          if (_rightPanelOpen && !overlayRightPanel) rightPanel,
                        ],
                      ),
                    ),
                    _PlaybackBar(
                      queuePanelOpen:
                          _rightPanelOpen &&
                          _rightPanelTab == _RightPanelTab.queue,
                      onToggleQueuePanel: _toggleQueuePanel,
                    ),
                  ],
                ),
                if (_rightPanelOpen && overlayRightPanel)
                  Positioned(
                    top: _titleBarHeight,
                    right: 0,
                    bottom: AppSpacing.playbackBarHeight,
                    child: DecoratedBox(
                      decoration: const BoxDecoration(
                        boxShadow: <BoxShadow>[
                          BoxShadow(color: Color(0xB3000000), blurRadius: 40),
                        ],
                      ),
                      child: rightPanel,
                    ),
                  ),
                if (toast.message != null)
                  Positioned(
                    left: 0,
                    right: 0,
                    bottom: AppSpacing.playbackBarHeight + 44,
                    child: Center(child: _Toast(message: toast.message!)),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Barra de título (D:L28-58).
// ---------------------------------------------------------------------------

class _TitleBar extends ConsumerWidget {
  const _TitleBar({
    required this.canGoBack,
    required this.canGoForward,
    required this.onBack,
    required this.onForward,
    required this.isOnSearch,
    required this.searchFocusNode,
    required this.searchController,
    required this.onSearchTap,
  });

  final bool canGoBack;
  final bool canGoForward;
  final VoidCallback onBack;
  final VoidCallback onForward;
  final bool isOnSearch;
  final FocusNode searchFocusNode;
  final TextEditingController searchController;
  final VoidCallback onSearchTap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final String name = session.user?.displayName ?? '';

    return Container(
      height: _titleBarHeight,
      padding: const EdgeInsets.symmetric(horizontal: 16),
      decoration: const BoxDecoration(
        color: AppColors.desktopChrome,
        border: Border(bottom: BorderSide(color: Color(0x0DFFFFFF))),
      ),
      child: Row(
        children: <Widget>[
          _HistoryButton(
            icon: Icons.chevron_left_rounded,
            tooltip: AppStrings.desktopBack,
            onTap: canGoBack ? onBack : null,
          ),
          const SizedBox(width: 6),
          _HistoryButton(
            icon: Icons.chevron_right_rounded,
            tooltip: AppStrings.desktopForward,
            onTap: canGoForward ? onForward : null,
          ),
          const SizedBox(width: 16),
          // Expanded + Align en vez de Flexible + Spacer: con dos flex, el hueco
          // que la caja no usa de su mitad se perdía a la derecha del avatar.
          Expanded(
            child: Align(
              alignment: Alignment.centerLeft,
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 520),
                child: _SearchBox(
                  focusNode: searchFocusNode,
                  controller: searchController,
                  isActive: isOnSearch,
                  onTap: onSearchTap,
                ),
              ),
            ),
          ),
          const SizedBox(width: 16),
          _DownloadsChip(count: _activeDownloadsCount(ref)),
          const SizedBox(width: 8),
          Tooltip(
            message: AppStrings.navSettings,
            child: GestureDetector(
              onTap: () => context.go(Routes.settings),
              child: MouseRegion(
                cursor: SystemMouseCursors.click,
                child: Container(
                  width: 32,
                  height: 32,
                  alignment: Alignment.center,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    gradient: AppGradients.avatarProfile,
                  ),
                  child: Text(
                    name.isEmpty ? '' : name[0].toUpperCase(),
                    style: AppTypography.coverInitials.copyWith(fontSize: 12.5),
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _HistoryButton extends StatelessWidget {
  const _HistoryButton({
    required this.icon,
    required this.tooltip,
    required this.onTap,
  });

  final IconData icon;
  final String tooltip;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return Tooltip(
      message: tooltip,
      child: Hoverable(
        onTap: onTap,
        builder: (bool hovered) => Container(
          width: 30,
          height: 30,
          decoration: BoxDecoration(
            color: hovered && onTap != null
                ? const Color(0x1AFFFFFF)
                : const Color(0x0DFFFFFF),
            borderRadius: BorderRadius.circular(9),
          ),
          child: Icon(
            icon,
            size: 18,
            color: onTap == null
                ? const Color(0xFF4E5372)
                : AppColors.textSecondary,
          ),
        ),
      ),
    );
  }
}

/// Caja de búsqueda de la barra de título (D:L37-44): borde azul cuando se
/// está en Search, anillo azul, botón para limpiar y el atajo Ctrl K.
class _SearchBox extends ConsumerWidget {
  const _SearchBox({
    required this.focusNode,
    required this.controller,
    required this.isActive,
    required this.onTap,
  });

  final FocusNode focusNode;
  final TextEditingController controller;
  final bool isActive;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool hasText = ref.watch(searchQueryControllerProvider).isNotEmpty;

    return Container(
      height: 36,
      padding: const EdgeInsets.symmetric(horizontal: 14),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: isActive
              ? AppColors.tint(AppColors.blue, 0.45)
              : const Color(0x12FFFFFF),
        ),
      ),
      child: Row(
        children: <Widget>[
          Container(
            width: 13,
            height: 13,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              border: Border.all(color: AppColors.blueLight, width: 2),
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: TextField(
              focusNode: focusNode,
              controller: controller,
              onTap: onTap,
              onChanged: (String value) =>
                  ref.read(searchQueryControllerProvider.notifier).set(value),
              cursorColor: AppColors.blue,
              style: AppTypography.body.copyWith(
                fontSize: 13.5,
                fontWeight: FontWeight.w500,
                color: AppColors.textPrimary,
              ),
              decoration: InputDecoration(
                isCollapsed: true,
                border: InputBorder.none,
                hintText: AppStrings.desktopSearchHint,
                hintStyle: AppTypography.body.copyWith(
                  fontSize: 13.5,
                  fontWeight: FontWeight.w500,
                  color: AppColors.textFaint,
                ),
              ),
            ),
          ),
          if (hasText) ...<Widget>[
            const SizedBox(width: 8),
            Tooltip(
              message: AppStrings.desktopClearSearch,
              child: Hoverable(
                onTap: () =>
                    ref.read(searchQueryControllerProvider.notifier).clear(),
                builder: (bool hovered) => Container(
                  width: 22,
                  height: 22,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: hovered
                        ? const Color(0x24FFFFFF)
                        : const Color(0x14FFFFFF),
                  ),
                  child: const Icon(
                    Icons.close_rounded,
                    size: 12,
                    color: AppColors.textSecondary,
                  ),
                ),
              ),
            ),
          ],
          const SizedBox(width: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
            decoration: BoxDecoration(
              color: const Color(0x0FFFFFFF),
              borderRadius: BorderRadius.circular(6),
            ),
            child: Text(
              AppStrings.desktopSearchShortcut,
              style: AppTypography.badge.copyWith(
                fontSize: 10.5,
                letterSpacing: 0,
                color: AppColors.textFaint,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Descargas activas **del usuario**: las que ha pedido y siguen en curso.
int _activeDownloadsCount(WidgetRef ref) {
  final DownloadsState downloads = ref.watch(downloadsControllerProvider);
  final CatalogState catalog = ref.watch(catalogControllerProvider);
  const Set<Availability> active = <Availability>{
    Availability.downloading,
    Availability.matching,
    Availability.queued,
  };
  return <String>{
    for (final DownloadRequest request in downloads.requests)
      if (active.contains(catalog.globalAvailability[request.trackId]))
        request.trackId,
  }.length;
}

/// Píldora azul "3 · downloads" de la barra de título (D:L49-51).
class _DownloadsChip extends StatelessWidget {
  const _DownloadsChip({required this.count});

  final int count;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: () => context.go(Routes.downloads),
      builder: (bool hovered) => Container(
        height: 32,
        padding: const EdgeInsets.symmetric(horizontal: 12),
        decoration: BoxDecoration(
          color: AppColors.tint(AppColors.blue, hovered ? 0.2 : 0.12),
          borderRadius: BorderRadius.circular(99),
          border: Border.all(color: AppColors.tint(AppColors.blue, 0.28)),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Container(
              width: 6,
              height: 6,
              decoration: const BoxDecoration(
                color: AppColors.blueLight,
                shape: BoxShape.circle,
              ),
            ),
            const SizedBox(width: 8),
            Text(
              AppStrings.desktopDownloadsChip(count),
              style: AppTypography.chip.copyWith(
                fontSize: 11.5,
                fontWeight: FontWeight.w700,
                color: AppColors.blueLight,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Sidebar (D:L62-108).
// ---------------------------------------------------------------------------

/// Entradas del sidebar y la ruta raíz que las marca como activas.
const List<(NavGlyph, String, String)> _sidebarEntries =
    <(NavGlyph, String, String)>[
      (NavGlyph.home, AppStrings.navHome, Routes.home),
      (NavGlyph.search, AppStrings.navSearch, Routes.search),
      (NavGlyph.downloads, AppStrings.navDownloads, Routes.downloads),
      (NavGlyph.library, AppStrings.navLibrary, Routes.library),
      (NavGlyph.settings, AppStrings.navSettings, Routes.settings),
    ];

class _Sidebar extends ConsumerWidget {
  const _Sidebar({required this.location, required this.compact});

  final String location;
  final bool compact;

  bool _isActive(String root) =>
      location == root || location.startsWith('$root/');

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final List<Playlist> playlists = ref
        .watch(libraryControllerProvider)
        .playlists;
    final int downloads = _activeDownloadsCount(ref);

    return Container(
      width: compact ? AppSpacing.sidebarCompactWidth : AppSpacing.sidebarWidth,
      padding: EdgeInsets.symmetric(
        vertical: 18,
        horizontal: compact ? 10 : 14,
      ),
      decoration: const BoxDecoration(
        color: AppColors.desktopChrome,
        border: Border(right: BorderSide(color: Color(0x0DFFFFFF))),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Padding(
            padding: EdgeInsets.symmetric(horizontal: compact ? 8 : 6),
            child: Row(
              children: <Widget>[
                Image.asset(meloraLogoAsset, width: 34, height: 34),
                if (!compact) ...<Widget>[
                  const SizedBox(width: 10),
                  Text(
                    AppStrings.appName,
                    style: AppTypography.sheetTitle.copyWith(
                      letterSpacing: -0.6,
                    ),
                  ),
                ],
              ],
            ),
          ),
          const SizedBox(height: 18),
          for (final (NavGlyph glyph, String label, String route)
              in _sidebarEntries)
            Padding(
              padding: const EdgeInsets.only(bottom: 3),
              child: _SidebarEntry(
                glyph: glyph,
                label: label,
                active: _isActive(route),
                compact: compact,
                count: route == Routes.downloads ? downloads : 0,
                onTap: () => context.go(route),
              ),
            ),
          if (!compact) ...<Widget>[
            const SizedBox(height: 15),
            const Divider(height: 1, thickness: 1, color: Color(0x0FFFFFFF)),
            const SizedBox(height: 18),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 6),
              child: Row(
                children: <Widget>[
                  Expanded(
                    child: Text(
                      AppStrings.desktopYourPlaylists.toUpperCase(),
                      style: AppTypography.fieldLabel.copyWith(
                        fontSize: 10.5,
                        letterSpacing: 1.3,
                        color: AppColors.textFaint,
                      ),
                    ),
                  ),
                  Tooltip(
                    message: AppStrings.createPlaylist,
                    child: Hoverable(
                      onTap: () => context.go(Routes.playlistNew),
                      builder: (bool hovered) => Container(
                        width: 22,
                        height: 22,
                        decoration: BoxDecoration(
                          color: hovered
                              ? const Color(0x1AFFFFFF)
                              : const Color(0x0FFFFFFF),
                          borderRadius: BorderRadius.circular(7),
                        ),
                        child: const Icon(
                          Icons.add_rounded,
                          size: 15,
                          color: AppColors.textSecondary,
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 9),
            Expanded(
              child: ListView(
                padding: EdgeInsets.zero,
                children: <Widget>[
                  for (final Playlist playlist in playlists)
                    _SidebarPlaylist(
                      playlist: playlist,
                      active: location == Routes.playlist(playlist.id),
                    ),
                ],
              ),
            ),
            const SizedBox(height: 12),
            if (session.server != null)
              _ServerCard(host: serverHost(session.server!.url)),
          ] else
            const Spacer(),
        ],
      ),
    );
  }
}

class _SidebarEntry extends StatelessWidget {
  const _SidebarEntry({
    required this.glyph,
    required this.label,
    required this.active,
    required this.compact,
    required this.count,
    required this.onTap,
  });

  final NavGlyph glyph;
  final String label;
  final bool active;
  final bool compact;
  final int count;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final Widget badge = Container(
      constraints: const BoxConstraints(minWidth: 19),
      height: 19,
      padding: const EdgeInsets.symmetric(horizontal: 5),
      alignment: Alignment.center,
      decoration: BoxDecoration(
        gradient: AppGradients.navCount,
        borderRadius: BorderRadius.circular(99),
      ),
      child: Text(
        '$count',
        style: AppTypography.badge.copyWith(fontSize: 10, letterSpacing: 0),
      ),
    );

    return Tooltip(
      message: compact ? label : '',
      child: Hoverable(
        onTap: onTap,
        builder: (bool hovered) => Container(
          constraints: const BoxConstraints(minHeight: 40),
          padding: EdgeInsets.symmetric(horizontal: compact ? 0 : 12),
          decoration: BoxDecoration(
            color: active
                ? const Color(0x12FFFFFF)
                : hovered
                ? const Color(0x0FFFFFFF)
                : null,
            borderRadius: BorderRadius.circular(10),
          ),
          child: compact
              ? Stack(
                  clipBehavior: Clip.none,
                  alignment: Alignment.center,
                  children: <Widget>[
                    NavIcon(glyph: glyph, selected: active, size: 18),
                    if (count > 0) Positioned(top: 2, right: 6, child: badge),
                  ],
                )
              : Row(
                  children: <Widget>[
                    NavIcon(glyph: glyph, selected: active, size: 18),
                    const SizedBox(width: 11),
                    Expanded(
                      child: Text(
                        label,
                        style: AppTypography.listTitle.copyWith(
                          fontSize: 13.5,
                          color: active
                              ? AppColors.textPrimary
                              : AppColors.textMuted,
                        ),
                      ),
                    ),
                    if (count > 0) badge,
                  ],
                ),
        ),
      ),
    );
  }
}

class _SidebarPlaylist extends StatelessWidget {
  const _SidebarPlaylist({required this.playlist, required this.active});

  final Playlist playlist;
  final bool active;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: () => context.go(Routes.playlist(playlist.id)),
      builder: (bool hovered) => Container(
        constraints: const BoxConstraints(minHeight: 42),
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
        margin: const EdgeInsets.only(bottom: 2),
        decoration: BoxDecoration(
          color: active || hovered ? const Color(0x0DFFFFFF) : null,
          borderRadius: BorderRadius.circular(10),
        ),
        child: Row(
          children: <Widget>[
            ArtworkImage(
              fallbackText: playlist.name,
              gradientKey: mock_catalog.coverGradientForList(playlist.id),
              size: 30,
              radius: BorderRadius.circular(8),
              initialsFontSize: 10.5,
              gloss: CoverGloss.none,
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  Text(
                    playlist.name,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: AppTypography.listTitle.copyWith(
                      fontSize: 12.5,
                      color: const Color(0xFFE6E8F2),
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    AppStrings.playlistTrackCountLabel(
                      playlist.trackIds.length,
                    ),
                    style: AppTypography.caption.copyWith(
                      fontSize: 11,
                      color: AppColors.textFaint,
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

/// Tarjeta verde del servidor al pie del sidebar (D:L101-107).
class _ServerCard extends StatelessWidget {
  const _ServerCard({required this.host});

  final String host;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AppColors.tint(AppColors.success, 0.07),
        borderRadius: BorderRadius.circular(13),
        border: Border.all(color: AppColors.tint(AppColors.success, 0.18)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Container(
                width: 7,
                height: 7,
                decoration: const BoxDecoration(
                  color: AppColors.success,
                  shape: BoxShape.circle,
                  boxShadow: <BoxShadow>[
                    BoxShadow(color: AppColors.success, blurRadius: 9),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  host,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: AppTypography.chip.copyWith(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                    color: AppColors.success,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 7),
          Text(
            AppStrings.desktopServerSideline,
            style: AppTypography.caption.copyWith(fontSize: 11, height: 1.45),
          ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Panel derecho (D:L665-760).
// ---------------------------------------------------------------------------

class _RightPanel extends StatelessWidget {
  const _RightPanel({
    required this.activeTab,
    required this.onTabChanged,
    required this.onCollapse,
  });

  final _RightPanelTab activeTab;
  final ValueChanged<_RightPanelTab> onTabChanged;
  final VoidCallback onCollapse;

  @override
  Widget build(BuildContext context) {
    Widget tab(_RightPanelTab value, String label) => Expanded(
      child: Hoverable(
        onTap: () => onTabChanged(value),
        builder: (bool hovered) => Container(
          height: 34,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: activeTab == value
                ? const Color(0x14FFFFFF)
                : hovered
                ? const Color(0x0AFFFFFF)
                : null,
            borderRadius: BorderRadius.circular(9),
          ),
          child: Text(
            label,
            style: AppTypography.buttonSmall.copyWith(
              fontSize: 12,
              color: activeTab == value
                  ? AppColors.textPrimary
                  : AppColors.textMuted,
            ),
          ),
        ),
      ),
    );

    return Container(
      width: AppSpacing.rightPanelWidth,
      decoration: const BoxDecoration(
        color: AppColors.desktopChrome,
        border: Border(left: BorderSide(color: Color(0x0DFFFFFF))),
      ),
      child: Column(
        children: <Widget>[
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 12, 12, 0),
            child: Row(
              children: <Widget>[
                tab(_RightPanelTab.nowPlaying, AppStrings.queueNowPlaying),
                const SizedBox(width: 4),
                tab(_RightPanelTab.queue, AppStrings.playerQueue),
                const SizedBox(width: 4),
                Tooltip(
                  message: AppStrings.desktopHidePanel,
                  child: Hoverable(
                    onTap: onCollapse,
                    builder: (bool hovered) => Container(
                      width: 34,
                      height: 34,
                      decoration: BoxDecoration(
                        color: hovered
                            ? const Color(0x14FFFFFF)
                            : const Color(0x0DFFFFFF),
                        borderRadius: BorderRadius.circular(9),
                      ),
                      child: const Icon(
                        Icons.chevron_right_rounded,
                        size: 18,
                        color: AppColors.textFaint,
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),
          Expanded(
            child: activeTab == _RightPanelTab.nowPlaying
                ? const _NowPlayingPanel()
                : const _QueuePanel(),
          ),
        ],
      ),
    );
  }
}

class _NowPlayingPanel extends ConsumerWidget {
  const _NowPlayingPanel();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    ref.watch(catalogControllerProvider);
    final Track? track = playback.currentTrackId == null
        ? null
        : catalog.trackById(playback.currentTrackId!);

    if (track == null) {
      return const _PanelEmpty(message: AppStrings.playerNothingPlaying);
    }
    final Artwork? artwork = catalog.artworkOf(track.artworkId);
    final bool isLiked = ref
        .watch(libraryControllerProvider)
        .likedTrackIds
        .contains(track.id);
    final AudioFormatInfo? format = track.format;

    return ListView(
      padding: const EdgeInsets.fromLTRB(14, 16, 14, 20),
      children: <Widget>[
        LayoutBuilder(
          builder: (BuildContext context, BoxConstraints constraints) {
            return DecoratedBox(
              decoration: const BoxDecoration(
                boxShadow: <BoxShadow>[
                  BoxShadow(
                    color: Color(0xF2000000),
                    blurRadius: 50,
                    offset: Offset(0, 26),
                    spreadRadius: -26,
                  ),
                ],
              ),
              child: ArtworkImage(
                artwork: artwork,
                fallbackText: track.albumName,
                size: constraints.maxWidth,
                radius: BorderRadius.circular(16),
                initialsFontSize: 54,
              ),
            );
          },
        ),
        const SizedBox(height: 16),
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    track.title,
                    style: AppTypography.sheetTitle.copyWith(
                      fontSize: 18,
                      height: 1.2,
                    ),
                  ),
                  const SizedBox(height: 5),
                  Text(
                    track.artistName,
                    style: AppTypography.rowSubtitle.copyWith(fontSize: 13),
                  ),
                ],
              ),
            ),
            const SizedBox(width: 12),
            _LikeButton(trackId: track.id, isLiked: isLiked, size: 36),
          ],
        ),
        const SizedBox(height: 16),
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
          decoration: BoxDecoration(
            color: const Color(0x0AFFFFFF),
            borderRadius: BorderRadius.circular(13),
          ),
          child: Column(
            children: <Widget>[
              _Fact(label: AppStrings.desktopFactAlbum, value: track.albumName),
              _Fact(
                label: AppStrings.desktopFactLength,
                value: AppStrings.trackDurationLabel(track.duration),
              ),
              if (format != null) ...<Widget>[
                _Fact(
                  label: AppStrings.desktopFactFormat,
                  // El contenedor solo se añade si no es el propio códec
                  // ("MP3 · MP3").
                  value:
                      format.codec.toLowerCase() ==
                          format.container.toLowerCase()
                      ? format.codec.toUpperCase()
                      : '${format.codec.toUpperCase()} · '
                            '${format.container.toUpperCase()}',
                ),
                _Fact(
                  label: AppStrings.desktopFactQuality,
                  value:
                      '${format.bitrateKbps} kbps · '
                      '${(format.sampleRateHz / 1000).toStringAsFixed(1)} kHz',
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 16),
        Hoverable(
          onTap: () => context.go(Routes.artist(track.artistId)),
          builder: (bool hovered) => Container(
            height: 40,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: hovered
                  ? const Color(0x1AFFFFFF)
                  : const Color(0x0FFFFFFF),
              borderRadius: BorderRadius.circular(11),
              border: Border.all(color: const Color(0x1AFFFFFF)),
            ),
            child: Text(
              AppStrings.nowPlayingGoToArtist,
              style: AppTypography.buttonSmall.copyWith(
                fontSize: 12.5,
                color: const Color(0xFFE6E8F2),
              ),
            ),
          ),
        ),
      ],
    );
  }
}

class _Fact extends StatelessWidget {
  const _Fact({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4.5),
      child: Row(
        children: <Widget>[
          Text(
            label,
            style: AppTypography.caption.copyWith(
              fontSize: 11.5,
              color: AppColors.textFaint,
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Text(
              value,
              textAlign: TextAlign.right,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: AppTypography.chip.copyWith(
                fontSize: 11.5,
                fontWeight: FontWeight.w700,
                color: AppColors.textSecondary,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _PanelEmpty extends StatelessWidget {
  const _PanelEmpty({required this.message});

  final String message;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Text(
          message,
          textAlign: TextAlign.center,
          style: AppTypography.caption,
        ),
      ),
    );
  }
}

/// Cola del panel derecho (D:L700-757). Mismo comportamiento que la cola
/// móvil: reordenar con el asa, quitar, saltar a una pista y "Clear", que
/// vacía lo siguiente sin parar lo que suena.
class _QueuePanel extends ConsumerWidget {
  const _QueuePanel();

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
    final Track? nowPlaying = nowPlayingId == null
        ? null
        : catalog.trackById(nowPlayingId);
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
                      ArtworkImage(
                        artwork: catalog.artworkOf(nowPlaying.artworkId),
                        fallbackText: nowPlaying.albumName,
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
                              ? const Color(0x1AFFFFFF)
                              : const Color(0x0FFFFFFF),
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
                    color: const Color(0x08FFFFFF),
                    borderRadius: BorderRadius.circular(13),
                    border: Border.all(color: const Color(0x1FFFFFFF)),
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
              final Track? track = catalog.trackById(upNext[index]);
              return _QueueRow(
                key: ValueKey<String>('${upNext[index]}-$index'),
                index: index,
                track: track,
                artwork: catalog.artworkOf(track?.artworkId),
                onPlay: () {
                  controller.jumpTo(offset + index);
                  final String? next = controller.nowPlayingTrackId;
                  if (next != null) {
                    ref
                        .read(playbackControllerProvider.notifier)
                        .playTrack(next);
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
          color: hovered ? const Color(0x0DFFFFFF) : null,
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
                  color: Color(0xFF4E5372),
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
                      ArtworkImage(
                        artwork: artwork,
                        fallbackText: value.albumName,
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
                          titleColor: const Color(0xFFE6E8F2),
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
            Tooltip(
              message: AppStrings.queueRemove,
              child: Hoverable(
                onTap: onRemove,
                builder: (bool removeHovered) => Container(
                  width: 26,
                  height: 26,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: removeHovered
                        ? AppColors.tint(AppColors.error, 0.2)
                        : const Color(0x0DFFFFFF),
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
        color: const Color(0x08FFFFFF),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0x0FFFFFFF)),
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
                      ? const Color(0x1AFFFFFF)
                      : const Color(0x12FFFFFF),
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

// ---------------------------------------------------------------------------
// Barra de reproducción (D:L762-797).
// ---------------------------------------------------------------------------

class _PlaybackBar extends ConsumerWidget {
  const _PlaybackBar({
    required this.queuePanelOpen,
    required this.onToggleQueuePanel,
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
    final Track? track = playback.currentTrackId == null
        ? null
        : catalog.trackById(playback.currentTrackId!);
    final bool isPlaying = playback.playbackState == PlaybackState.playing;
    final bool isLiked =
        track != null &&
        ref.watch(libraryControllerProvider).likedTrackIds.contains(track.id);

    return Container(
      height: AppSpacing.playbackBarHeight,
      padding: const EdgeInsets.symmetric(horizontal: 18),
      decoration: const BoxDecoration(
        color: AppColors.desktopChrome,
        border: Border(top: BorderSide(color: Color(0x0FFFFFFF))),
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
                        ArtworkImage(
                          artwork: catalog.artworkOf(track.artworkId),
                          fallbackText: track.albumName,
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
                        _LikeButton(
                          trackId: track.id,
                          isLiked: isLiked,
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
                      color: const Color(0xFFE6E8F2),
                      onTap: controller.previous,
                    ),
                    const SizedBox(width: 8),
                    Tooltip(
                      message: isPlaying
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
                                color: Color(0xE68B3DFF),
                                blurRadius: 26,
                                offset: Offset(0, 12),
                                spreadRadius: -12,
                              ),
                            ],
                          ),
                          foregroundDecoration: hovered
                              ? const BoxDecoration(
                                  shape: BoxShape.circle,
                                  color: Color(0x1AFFFFFF),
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
                      color: const Color(0xFFE6E8F2),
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
                          color: const Color(0x0FFFFFFF),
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
                  Tooltip(
                    message: AppStrings.playerQueue,
                    child: Hoverable(
                      onTap: onToggleQueuePanel,
                      builder: (bool hovered) => Container(
                        width: 34,
                        height: 34,
                        decoration: BoxDecoration(
                          color: queuePanelOpen
                              ? AppColors.tint(AppColors.blue, 0.18)
                              : hovered
                              ? const Color(0x14FFFFFF)
                              : const Color(0x0DFFFFFF),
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
    return Tooltip(
      message: tooltip,
      child: Hoverable(
        onTap: onTap,
        builder: (bool hovered) => Container(
          width: size,
          height: size,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: hovered ? const Color(0x12FFFFFF) : null,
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
                    color: const Color(0x1AFFFFFF),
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

class _LikeButton extends ConsumerWidget {
  const _LikeButton({
    required this.trackId,
    required this.isLiked,
    required this.size,
    this.filled = true,
  });

  final String trackId;
  final bool isLiked;
  final double size;

  /// Con fondo translúcido (panel) o transparente (barra de reproducción).
  final bool filled;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Tooltip(
      message: isLiked ? AppStrings.actionUnlike : AppStrings.actionLike,
      child: Hoverable(
        onTap: () {
          ref.read(libraryControllerProvider.notifier).toggleLike(trackId);
          ref
              .read(toastControllerProvider.notifier)
              .show(isLiked ? AppStrings.favRemoved : AppStrings.favAdded);
        },
        builder: (bool hovered) => Container(
          width: size,
          height: size,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: hovered
                ? const Color(0x12FFFFFF)
                : filled
                ? const Color(0x0FFFFFFF)
                : null,
          ),
          child: Icon(
            isLiked ? Icons.favorite_rounded : Icons.favorite_border_rounded,
            size: size * 0.47,
            color: isLiked ? AppColors.pink : AppColors.textSecondary,
          ),
        ),
      ),
    );
  }
}

/// Toast de escritorio (D:L826-831).
class _Toast extends StatelessWidget {
  const _Toast({required this.message});

  final String message;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 13),
      decoration: BoxDecoration(
        color: const Color(0xFF1C1F33),
        borderRadius: BorderRadius.circular(13),
        border: Border.all(color: const Color(0x14FFFFFF)),
        boxShadow: const <BoxShadow>[
          BoxShadow(
            color: Color(0xF2000000),
            blurRadius: 44,
            offset: Offset(0, 22),
            spreadRadius: -20,
          ),
        ],
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Container(
            width: 8,
            height: 8,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              gradient: AppGradients.navCount,
            ),
          ),
          const SizedBox(width: 11),
          Text(
            message,
            style: AppTypography.body.copyWith(
              fontSize: 13,
              fontWeight: FontWeight.w600,
              color: AppColors.textPrimary,
            ),
          ),
        ],
      ),
    );
  }
}
