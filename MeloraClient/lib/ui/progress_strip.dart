import 'package:flutter/material.dart';

import '../app/theme/app_gradients.dart';

/// Barra fina de progreso del mini-player (M:L703): pista translúcida a todo
/// el ancho que se le dé y relleno con degradado que crece desde la izquierda,
/// con los extremos redondeados.
class ProgressStrip extends StatelessWidget {
  const ProgressStrip({required this.fraction, this.height = 3, super.key});

  /// Entre 0 y 1; fuera de ese rango se recorta.
  final double fraction;
  final double height;

  @override
  Widget build(BuildContext context) {
    // Ancho explícito: dentro de una `Column` las restricciones son sueltas y,
    // sin él, la barra se encoge al ancho del relleno y la columna la centra.
    return SizedBox(
      width: double.infinity,
      height: height,
      child: ClipRRect(
        borderRadius: BorderRadius.circular(height),
        child: ColoredBox(
          color: const Color(0x14FFFFFF),
          child: FractionallySizedBox(
            alignment: Alignment.centerLeft,
            widthFactor: fraction.clamp(0.0, 1.0),
            child: DecoratedBox(
              decoration: BoxDecoration(gradient: AppGradients.progress),
            ),
          ),
        ),
      ),
    );
  }
}

/// Misma barra cuando aún no se conoce el total (R6): un tramo del degradado
/// que entra por la izquierda y sale por la derecha, siempre en un sentido
/// (sin saltos, como el indeterminado de Material). Con `disableAnimations` o
/// `reduceMotion` (R11) queda quieta, a media barra, y el texto de al lado es
/// lo que dice qué pasa.
class IndeterminateProgressStrip extends StatefulWidget {
  const IndeterminateProgressStrip({this.height = 6, super.key});

  final double height;

  @override
  State<IndeterminateProgressStrip> createState() =>
      _IndeterminateProgressStripState();
}

class _IndeterminateProgressStripState extends State<IndeterminateProgressStrip>
    with SingleTickerProviderStateMixin {
  static const double _segmentFraction = 0.35;
  static const double _stillFraction = 0.5;
  static const Duration _period = Duration(milliseconds: 1400);

  late final AnimationController _controller;
  bool _isRunning = false;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(vsync: this, duration: _period);
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _sync({required bool shouldRun}) {
    if (shouldRun == _isRunning) {
      return;
    }
    _isRunning = shouldRun;
    if (shouldRun) {
      _controller.repeat();
    } else {
      _controller.stop();
    }
  }

  @override
  Widget build(BuildContext context) {
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    _sync(shouldRun: !reduceMotion);

    final DecoratedBox segment = DecoratedBox(
      decoration: BoxDecoration(gradient: AppGradients.progress),
    );
    return SizedBox(
      width: double.infinity,
      height: widget.height,
      child: ClipRRect(
        borderRadius: BorderRadius.circular(widget.height),
        child: ColoredBox(
          color: const Color(0x14FFFFFF),
          child: reduceMotion
              ? FractionallySizedBox(
                  alignment: Alignment.centerLeft,
                  widthFactor: _stillFraction,
                  child: segment,
                )
              : AnimatedBuilder(
                  animation: _controller,
                  builder: (BuildContext context, Widget? child) {
                    // De -segmento a +1: entra y sale recortado por los bordes.
                    final double start =
                        -_segmentFraction +
                        _controller.value * (1 + _segmentFraction);
                    return FractionallySizedBox(
                      alignment: Alignment(
                        2 * start / (1 - _segmentFraction) - 1,
                        0,
                      ),
                      widthFactor: _segmentFraction,
                      child: child,
                    );
                  },
                  child: segment,
                ),
        ),
      ),
    );
  }
}
