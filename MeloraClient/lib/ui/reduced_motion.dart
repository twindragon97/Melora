/// «Reduced motion»: el interruptor de Ajustes → Apariencia combinado con el
/// ajuste de accesibilidad del sistema.
///
/// Cómo se propaga: [ReducedMotionScope] se coloca una sola vez sobre el
/// navegador y, si el usuario activó el interruptor, fuerza
/// `MediaQuery.disableAnimations`. Así [isReducedMotion] solo necesita
/// `BuildContext`, y los widgets sin Riverpod (`StatelessWidget`, `State`,
/// funciones libres) no hay que convertirlos en `Consumer*`. Además lo respetan
/// los widgets del propio framework que miran `disableAnimations`.
library;

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../state/preferences_controller.dart';

/// Verdadero si lo pide el usuario (vía [ReducedMotionScope]) o el sistema.
bool isReducedMotion(BuildContext context) =>
    MediaQuery.disableAnimationsOf(context) ||
    View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;

class ReducedMotionScope extends ConsumerWidget {
  const ReducedMotionScope({required this.child, super.key});

  final Widget child;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool userWantsReducedMotion = ref.watch(
      preferencesControllerProvider.select(
        (Map<Preference, bool> preferences) =>
            preferences[Preference.reducedMotion]!,
      ),
    );
    if (!userWantsReducedMotion) return child;
    return MediaQuery(
      data: MediaQuery.of(context).copyWith(disableAnimations: true),
      child: child,
    );
  }
}
