import 'package:flutter/material.dart';

/// Barra de una descarga con el estilo de las filas (pista oscura y degradado).
///
/// Con [fraction] pinta el avance determinado. Con `null` (D-225: validando,
/// posprocesando o sin `total` medible) pinta un tramo que recorre la pista en
/// bucle, en vez de un 0 % quieto que parecería una descarga parada.
class DownloadProgressBar extends StatelessWidget {
  const DownloadProgressBar({
    required this.fraction,
    required this.height,
    required this.trackColor,
    required this.gradient,
    super.key,
  });

  /// De 0 a 1, o `null` para la barra indeterminada animada.
  final double? fraction;
  final double height;
  final Color trackColor;
  final Gradient gradient;

  @override
  Widget build(BuildContext context) {
    final double? value = fraction;
    return ClipRRect(
      borderRadius: BorderRadius.circular(3),
      child: Container(
        height: height,
        color: trackColor,
        alignment: Alignment.centerLeft,
        child: value == null
            ? _IndeterminateSegment(gradient: gradient)
            : FractionallySizedBox(
                alignment: Alignment.centerLeft,
                widthFactor: value.clamp(0.0, 1.0),
                child: DecoratedBox(
                  decoration: BoxDecoration(gradient: gradient),
                  child: const SizedBox.expand(),
                ),
              ),
      ),
    );
  }
}

class _IndeterminateSegment extends StatefulWidget {
  const _IndeterminateSegment({required this.gradient});

  final Gradient gradient;

  @override
  State<_IndeterminateSegment> createState() => _IndeterminateSegmentState();
}

class _IndeterminateSegmentState extends State<_IndeterminateSegment>
    with SingleTickerProviderStateMixin {
  static const double _segmentWidthFactor = 0.4;
  static const Duration _sweepDuration = Duration(milliseconds: 1400);

  late final AnimationController _controller = AnimationController(
    vsync: this,
    duration: _sweepDuration,
  )..repeat();

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: _controller,
      builder: (BuildContext context, Widget? child) => FractionallySizedBox(
        alignment: Alignment(-1 + 2 * _controller.value, 0),
        widthFactor: _segmentWidthFactor,
        child: child,
      ),
      child: DecoratedBox(
        decoration: BoxDecoration(
          gradient: widget.gradient,
          borderRadius: BorderRadius.circular(3),
        ),
        child: const SizedBox.expand(),
      ),
    );
  }
}
