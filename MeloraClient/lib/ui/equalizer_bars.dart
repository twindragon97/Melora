import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';

/// Las tres barras animadas de "reproduciendo ahora" (animación `eq`).
///
/// [isAnimating] controla la animación: en `false` las barras quedan fijas
/// en su altura mínima, para no dejar animaciones vivas corriendo cuando la
/// pista no está sonando de verdad (y para no dejar `Ticker`s vivos en los
/// tests).
class EqualizerBars extends StatefulWidget {
  const EqualizerBars({
    required this.isAnimating,
    this.color = AppColors.success,
    super.key,
  });

  final bool isAnimating;

  /// Color de las barras. Por defecto `success`, en línea con el resto de
  /// indicadores de estado "activo" de la app.
  final Color color;

  @override
  State<EqualizerBars> createState() => _EqualizerBarsState();
}

class _EqualizerBarsState extends State<EqualizerBars>
    with SingleTickerProviderStateMixin {
  late final AnimationController _controller;

  /// Desfase de cada barra (en fracción de ciclo) para que las tres no se
  /// muevan en fase.
  static const List<double> _barPhaseOffsets = <double>[0, 0.33, 0.66];

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(
      vsync: this,
      duration: AppSpacing.equalizerAnimationDuration,
    );
    if (widget.isAnimating) {
      _controller.repeat();
    }
  }

  @override
  void didUpdateWidget(covariant EqualizerBars oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.isAnimating == oldWidget.isAnimating) {
      return;
    }
    if (widget.isAnimating) {
      _controller.repeat();
    } else {
      _controller.stop();
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: _controller,
      builder: (BuildContext context, Widget? child) {
        return Row(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.end,
          children: <Widget>[
            for (int i = 0; i < _barPhaseOffsets.length; i++) ...<Widget>[
              if (i != 0) const SizedBox(width: AppSpacing.equalizerBarGap),
              _bar(_barPhaseOffsets[i]),
            ],
          ],
        );
      },
    );
  }

  Widget _bar(double phaseOffset) {
    final double wave = widget.isAnimating
        ? (math.sin((_controller.value + phaseOffset) * 2 * math.pi) + 1) / 2
        : 0;
    final double height =
        AppSpacing.equalizerBarMinHeight +
        (AppSpacing.equalizerBarMaxHeight - AppSpacing.equalizerBarMinHeight) *
            wave;

    return Container(
      width: AppSpacing.equalizerBarWidth,
      height: height,
      color: widget.color,
    );
  }
}
