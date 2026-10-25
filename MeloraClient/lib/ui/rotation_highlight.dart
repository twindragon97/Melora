/// Fondo de acento que resalta una fila de lista recien rotada y se desvanece
/// (M15 U3a, D-240). Envuelve la fila de cualquiera de los dos shells.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/theme/app_colors.dart';
import '../state/rotation_highlight.dart';

/// Opacidad maxima del acento al empezar el resaltado.
const double _peakOpacity = 0.28;

class RotationHighlight extends ConsumerStatefulWidget {
  const RotationHighlight({
    required this.highlightKey,
    required this.child,
    this.borderRadius = 12,
    super.key,
  });

  /// Lo que `rotationHighlightProvider` guarda: el id de la pista en una lista
  /// y `DownloadListRow.key` en Downloads.
  final String highlightKey;
  final Widget child;
  final double borderRadius;

  @override
  ConsumerState<RotationHighlight> createState() => _RotationHighlightState();
}

class _RotationHighlightState extends ConsumerState<RotationHighlight>
    with SingleTickerProviderStateMixin {
  late final AnimationController _fade = AnimationController(
    vsync: this,
    duration: rotationHighlightDuration,
  );

  @override
  void dispose() {
    _fade.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final bool isHighlighted = ref.watch(
      rotationHighlightProvider.select(
        (Set<String> ids) => ids.contains(widget.highlightKey),
      ),
    );
    // Con movimiento reducido el color aparece y se quita sin transicion.
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    ref.listen(
      rotationHighlightProvider.select(
        (Set<String> ids) => ids.contains(widget.highlightKey),
      ),
      (bool? previous, bool next) {
        if (next && !reduceMotion) {
          _fade.value = 1;
          _fade.reverse();
        } else {
          _fade.value = 0;
        }
      },
    );
    // Siempre el mismo arbol: meter y sacar el fondo recrearia la fila.
    return AnimatedBuilder(
      animation: _fade,
      child: widget.child,
      builder: (BuildContext context, Widget? child) {
        final double strength = !isHighlighted
            ? 0
            : reduceMotion
            ? 1
            : _fade.value;
        return DecoratedBox(
          decoration: BoxDecoration(
            color: AppColors.tint(AppColors.blue, _peakOpacity * strength),
            borderRadius: BorderRadius.circular(widget.borderRadius),
          ),
          child: child,
        );
      },
    );
  }
}
