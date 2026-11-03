/// Región de Home alimentada por `homeRecommendationsProvider` (M23b C5/C6):
/// "Quick picks" y "Because you played" comparten lo que no es disposición.
///
/// Anuncia la aparición como cambio de región, la desvanece salvo con «reducir
/// movimiento» y reintenta la primera carga fallida cada vez que Home vuelve a
/// ser visible; el estado `error` de un `FutureProvider` no se rehace solo.
library;

import 'package:flutter/foundation.dart' show ValueListenable;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/mixes_repository.dart' show HomeRecommendations;
import '../../state/mixes_providers.dart';

const Duration _appearDuration = Duration(milliseconds: 250);

/// `true` si el sistema o la prueba piden no animar.
bool shouldReduceMotion(BuildContext context) =>
    MediaQuery.disableAnimationsOf(context) ||
    View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;

/// Elige de las recomendaciones lo que pinta esta región; `null` es «sin
/// sección».
typedef HomeRecommendationsSelector<T> =
    T? Function(WidgetRef ref, HomeRecommendations? recommendations);

class HomeRecommendationsRegion<T extends Object>
    extends ConsumerStatefulWidget {
  const HomeRecommendationsRegion({
    required this.name,
    required this.select,
    required this.builder,
    super.key,
  });

  /// Prefijo de las claves de prueba: `<name>Region`, `no<Name>` y `<name>`.
  final String name;
  final HomeRecommendationsSelector<T> select;
  final Widget Function(BuildContext context, T content) builder;

  @override
  ConsumerState<HomeRecommendationsRegion<T>> createState() =>
      _HomeRecommendationsRegionState<T>();
}

class _HomeRecommendationsRegionState<T extends Object>
    extends ConsumerState<HomeRecommendationsRegion<T>> {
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
      // Las regiones de Home comparten proveedor: la segunda en llegar ve la
      // recarga que acaba de lanzar la primera y no debe repetirla.
      if (!mounted) {
        return;
      }
      final AsyncValue<HomeRecommendations> state = ref.read(
        homeRecommendationsProvider,
      );
      if (state.hasError && !state.isLoading) {
        ref.invalidate(homeRecommendationsProvider);
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final T? content = widget.select(
      ref,
      ref.watch(homeRecommendationsProvider).value,
    );
    final String name = widget.name;

    return Semantics(
      key: ValueKey<String>('${name}Region'),
      container: true,
      liveRegion: true,
      child: AnimatedSwitcher(
        duration: shouldReduceMotion(context) ? Duration.zero : _appearDuration,
        child: content == null
            ? SizedBox.shrink(
                key: ValueKey<String>(
                  'no${name[0].toUpperCase()}${name.substring(1)}',
                ),
              )
            : KeyedSubtree(
                key: ValueKey<String>(name),
                child: widget.builder(context, content),
              ),
      ),
    );
  }
}
