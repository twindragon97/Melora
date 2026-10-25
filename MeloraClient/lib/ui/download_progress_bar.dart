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
    with SingleTickerProviderStateMixin, WidgetsBindingObserver {
  /// Un trayecto (ida o vuelta). El tramo va y vuelve, así que nunca salta.
  static const Duration _sweepDuration = Duration(milliseconds: 1100);

  /// Posición del tramo parado: centrado, para que se vea y no parezca vacía.
  static const double _stillPosition = 0.5;

  late final AnimationController _controller = AnimationController(
    vsync: this,
    duration: _sweepDuration,
  );

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _syncAnimation();
  }

  // «Reducir movimiento» de iOS sólo llega por AccessibilityFeatures (R11),
  // y no provoca un rebuild por MediaQuery.disableAnimationsOf.
  @override
  void didChangeAccessibilityFeatures() => _syncAnimation();

  void _syncAnimation() {
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    if (reduceMotion) {
      _controller.stop();
      _controller.value = _stillPosition;
    } else if (!_controller.isAnimating) {
      _controller.repeat(reverse: true);
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    // Sólo repinta: el tamaño no cambia por fotograma.
    return SizedBox.expand(
      child: CustomPaint(
        painter: _SegmentPainter(
          progress: _controller,
          gradient: widget.gradient,
        ),
      ),
    );
  }
}

class _SegmentPainter extends CustomPainter {
  _SegmentPainter({required this.progress, required this.gradient})
    : super(repaint: progress);

  static const double _segmentWidthFactor = 0.4;

  final Animation<double> progress;
  final Gradient gradient;

  /// Hueco del tramo en la pista; el suavizado frena el tramo en los bordes.
  @visibleForTesting
  Rect segmentRect(Size size) {
    final double segmentWidth = size.width * _segmentWidthFactor;
    final double left =
        (size.width - segmentWidth) *
        Curves.easeInOut.transform(progress.value);
    return Rect.fromLTWH(left, 0, segmentWidth, size.height);
  }

  @override
  void paint(Canvas canvas, Size size) {
    final Rect rect = segmentRect(size);
    canvas.drawRRect(
      RRect.fromRectAndRadius(rect, const Radius.circular(3)),
      Paint()..shader = gradient.createShader(rect),
    );
  }

  @override
  bool shouldRepaint(_SegmentPainter oldDelegate) =>
      oldDelegate.gradient != gradient || oldDelegate.progress != progress;
}
