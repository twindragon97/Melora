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
///
/// Este fichero solo ensambla el chasis (título, cuerpo, panel derecho
/// flotante o en fila, barra de reproducción, toast) y el estado que
/// comparten esas piezas. Cada región vive en su propio fichero, partido por
/// responsabilidad y no por tamaño (F8, deuda de M0 §7):
/// - `desktop_title_bar.dart`
/// - `desktop_sidebar.dart`
/// - `desktop_right_panel.dart`
/// - `desktop_playback_bar.dart`
library;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/desktop_history.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../state/server_downloads_controller.dart';
import '../../state/listen_accumulator.dart';
import '../../state/listen_outbox.dart';
import '../../state/search_query_controller.dart';
import '../../state/download_completion_toast.dart';
import '../../state/toast_controller.dart';
import '../../ui/toast_actions_row.dart';
import '../downloads/live_updates_paused.dart' show DownloadsBadgeVisibility;
import 'desktop_playback_bar.dart';
import 'desktop_right_panel.dart';
import 'desktop_sidebar.dart';
import 'desktop_title_bar.dart';

/// Alto de la barra de título: 36 px de caja de búsqueda y 11 px arriba y
/// abajo (D:L29). Lo usa también `desktop_title_bar.dart`.
const double desktopTitleBarHeight = 58;

/// Pestaña visible del panel derecho. Pública porque `desktop_right_panel.dart`
/// la necesita para tipar `DesktopRightPanel.activeTab`.
enum DesktopRightPanelTab { nowPlaying, queue }

/// Descargas activas **del usuario** según el servidor (descargándose más en
/// cola, spec §5). Escucharlo mantiene vivo el sondeo de `GET /me/downloads`.
///
/// Compartida por la barra de título (`_DownloadsChip`) y el sidebar (la
/// insignia de la entrada "Downloads"), así que vive aquí en vez de
/// duplicarse en los dos ficheros.
int activeDesktopDownloadsCount(WidgetRef ref) =>
    ref.watch(serverDownloadsBadgeProvider);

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
  DesktopRightPanelTab _rightPanelTab = DesktopRightPanelTab.nowPlaying;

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
          _rightPanelOpen && _rightPanelTab == DesktopRightPanelTab.queue;
      _rightPanelOpen = !showingQueue;
      _rightPanelTab = DesktopRightPanelTab.queue;
    });
  }

  @override
  Widget build(BuildContext context) {
    final DesktopDensity density = LayoutResolver.densityOf(context);
    final DesktopHistoryState history = ref.watch(desktopHistoryProvider);
    ref.watch(listenAccumulatorProvider);
    ref.watch(listenOutboxProvider);
    final ToastState toast = ref.watch(toastControllerProvider);
    ref.watch(downloadCompletionToastsProvider);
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

    final Widget rightPanel = DesktopRightPanel(
      activeTab: _rightPanelTab,
      onTabChanged: (DesktopRightPanelTab tab) =>
          setState(() => _rightPanelTab = tab),
      onCollapse: () => setState(() => _rightPanelOpen = false),
    );

    return DownloadsBadgeVisibility(
      child: CallbackShortcuts(
        bindings: <ShortcutActivator, VoidCallback>{
          const SingleActivator(LogicalKeyboardKey.arrowLeft, alt: true):
              _goBack,
          const SingleActivator(LogicalKeyboardKey.arrowRight, alt: true):
              _goForward,
          const SingleActivator(LogicalKeyboardKey.keyK, control: true):
              _focusSearch,
        },
        child: Focus(
          autofocus: true,
          // Nota (2026-10-12): este `Focus` **no** era la causa del árbol de
          // semántica mal formado que rompía el puente de accesibilidad de
          // Windows, aunque su nodo (`actions: focus`, `flags: isFocusable`)
          // lo señalara. Se probó `includeSemantics: false` aquí y el árbol
          // salió **idéntico**, con el mismo nodo fusionado y el mismo id, así
          // que la hipótesis quedó descartada con una medición y el ajuste se
          // retiró: desactivar la semántica de un `Focus` le quitaría a un
          // lector de pantalla la anotación de «esto es enfocable» sin arreglar
          // nada. La causa real y su arreglo están más abajo, en el `body`.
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
              // `container: true` con `explicitChildNodes: true`: sin esto,
              // los textos y tooltips sueltos del título, la barra de
              // reproducción y el panel derecho (ninguno es, por sí mismo, un
              // límite de semántica) se fusionaban hacia arriba en un único
              // nodo compartido -- y ese nodo terminaba siendo el padre del
              // nodo `scopesRoute` de la página, en vez de su hermano. Un nodo
              // de control no debe parentar la ruta (D:2026-10-12, informe de
              // accesibilidad de Windows). `explicitChildNodes` obliga a cada
              // trozo de contenido a anotar su propio nodo en vez de colarse
              // en el primero que encuentre fusionable.
              //
              // **Cuál de los dos ajustes arregla, medido por mutación**: con
              // `explicitChildNodes: false` la prueba de estructura cae; con
              // `container: false` sigue verde. O sea que lo que corrige el
              // árbol es `explicitChildNodes`. `container: true` se conserva
              // porque da al cuerpo su propio nodo en vez de dejarlo sin
              // límite, pero **no** es la parte que arregla el defecto y no
              // hay que atribuirle el mérito al leer esto.
              body: Semantics(
                container: true,
                explicitChildNodes: true,
                child: Stack(
                  children: <Widget>[
                    Column(
                      children: <Widget>[
                        DesktopTitleBar(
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
                              DesktopSidebar(
                                location: widget.location,
                                compact: compactSidebar,
                              ),
                              Expanded(
                                child: ColoredBox(
                                  color: AppColors.app,
                                  child: widget.child,
                                ),
                              ),
                              if (_rightPanelOpen && !overlayRightPanel)
                                rightPanel,
                            ],
                          ),
                        ),
                        DesktopPlaybackBar(
                          queuePanelOpen:
                              _rightPanelOpen &&
                              _rightPanelTab == DesktopRightPanelTab.queue,
                          onToggleQueuePanel: _toggleQueuePanel,
                        ),
                      ],
                    ),
                    if (_rightPanelOpen && overlayRightPanel)
                      Positioned(
                        top: desktopTitleBarHeight,
                        right: 0,
                        bottom: AppSpacing.playbackBarHeight,
                        child: DecoratedBox(
                          decoration: const BoxDecoration(
                            boxShadow: <BoxShadow>[
                              BoxShadow(
                                color: AppColors.overlayShadow,
                                blurRadius: 40,
                              ),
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
                        child: Semantics(
                          liveRegion: true,
                          container: true,
                          child: Center(
                            child: _Toast(
                              message: toast.message!,
                              actions: toast.actions,
                            ),
                          ),
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// Toast de escritorio (D:L826-831).
class _Toast extends StatelessWidget {
  const _Toast({required this.message, required this.actions});

  final String message;
  final List<ToastAction> actions;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 13),
      decoration: BoxDecoration(
        color: AppColors.surfaceRaised,
        borderRadius: BorderRadius.circular(13),
        border: Border.all(color: AppColors.toastBorder),
        boxShadow: const <BoxShadow>[
          BoxShadow(
            color: AppColors.elevationShadow,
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
          if (actions.isNotEmpty) ...<Widget>[
            const SizedBox(width: 8),
            ToastActionsRow(actions: actions),
          ],
        ],
      ),
    );
  }
}
