/// Comportamiento común de "Quick picks" en móvil y escritorio (M23b C5):
/// datos de `homeRecommendationsProvider`, región anunciada, aparición sin
/// animación con «reducir movimiento» y reintento de la primera carga fallida
/// al volver a ver Home. La disposición de las filas la pone cada shell.
library;

import 'package:flutter/foundation.dart' show ValueListenable;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../../domain/track_list.dart';
import '../../state/mixes_providers.dart';
import '../../state/server_catalog_controller.dart'
    show trackListItemFromResponse;
import '../downloads/download_row_overlay.dart' show watchDownloadOverlay;

/// Con menos de cuatro el servidor no ofrece sección (`m23b-generation.md`
/// §3.8): tres filas sueltas no son una lista de «quick picks».
const int minQuickPicks = 4;

const Duration _quickPicksAppearDuration = Duration(milliseconds: 250);

/// Dibuja la sección con las filas ya recortadas a [count] y en el orden del
/// servidor.
typedef QuickPicksBuilder =
    Widget Function(BuildContext context, List<TrackListItem> items);

/// Sin sección con menos de [minQuickPicks]. Si la primera carga falló, la
/// reintenta cada vez que Home vuelve a ser visible; el estado `error` de un
/// `FutureProvider` no se rehace solo.
class QuickPicksRegion extends ConsumerStatefulWidget {
  const QuickPicksRegion({
    required this.count,
    required this.builder,
    super.key,
  });

  /// Cuántas filas pinta esta shell (4 en móvil, 5 en escritorio).
  final int count;
  final QuickPicksBuilder builder;

  @override
  ConsumerState<QuickPicksRegion> createState() => _QuickPicksRegionState();
}

class _QuickPicksRegionState extends ConsumerState<QuickPicksRegion> {
  ValueListenable<TickerModeData>? _isVisible;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final ValueListenable<TickerModeData> next = TickerMode.getValuesNotifier(
      context,
    );
    if (next != _isVisible) {
      _isVisible?.removeListener(_retryWhenVisible);
      _isVisible = next..addListener(_retryWhenVisible);
    }
  }

  @override
  void dispose() {
    _isVisible?.removeListener(_retryWhenVisible);
    super.dispose();
  }

  void _retryWhenVisible() {
    if (!_isVisible!.value.enabled) {
      return;
    }
    // El aviso llega durante la construcción del navegador: invalidar ahí
    // marcaría para reconstruir al `ProviderScope` en plena fase de build.
    Future<void>.microtask(() {
      if (mounted && ref.read(homeRecommendationsProvider).hasError) {
        ref.invalidate(homeRecommendationsProvider);
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    final List<TrackListItemResponse> rows =
        ref.watch(homeRecommendationsProvider).value?.quickPicks ??
        const <TrackListItemResponse>[];
    final List<TrackListItem> items = rows.length < minQuickPicks
        ? const <TrackListItem>[]
        : watchDownloadOverlay(ref, <TrackListItem>[
            for (final TrackListItemResponse row in rows.take(widget.count))
              trackListItemFromResponse(row),
          ]);

    // La aparición se anuncia como cambio de región y se desvanece, salvo con
    // «reducir movimiento».
    return Semantics(
      key: const ValueKey<String>('quickPicksRegion'),
      container: true,
      liveRegion: true,
      child: AnimatedSwitcher(
        duration: reduceMotion ? Duration.zero : _quickPicksAppearDuration,
        child: items.isEmpty
            ? const SizedBox.shrink(key: ValueKey<String>('noQuickPicks'))
            : KeyedSubtree(
                key: const ValueKey<String>('quickPicks'),
                child: widget.builder(context, items),
              ),
      ),
    );
  }
}
