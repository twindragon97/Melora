import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

/// Espera antes de que aparezca el brillo (m27-artwork §3.6): una portada que
/// llega enseguida no llega a mostrarlo.
const Duration shimmerDelay = Duration(milliseconds: 300);

/// Tope de vida del brillo (WCAG 2.2.2): después el BlurHash se queda quieto.
const Duration shimmerMaxDuration = Duration(seconds: 5);

const double _bandWidthFraction = 0.28;
const double _bandTiltRadians = 20 * math.pi / 180;
const double _lightBackgroundLuminance = 0.7;
const double _lightBandAlpha = 0.25;
const double _darkBandAlpha = 0.1;

/// Reloj único de los brillos de una lista, para que todas las bandas vayan a
/// la vez y haya un solo `Ticker` por lista. Sólo corre mientras algún brillo
/// lo usa.
class ShimmerScope extends StatefulWidget {
  const ShimmerScope({required this.child, super.key});

  final Widget child;

  /// El reloj del ancestro, o `null` si no hay [ShimmerScope].
  static ShimmerClock? maybeOf(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<_ShimmerInherited>()?.clock;

  @override
  State<ShimmerScope> createState() => _ShimmerScopeState();
}

/// Lo que ve un brillo del reloj compartido.
abstract class ShimmerClock {
  /// Progreso de la pasada, de 0 a 1; vale 1 durante la pausa.
  Animation<double> get progress;

  /// Pide que el reloj corra; cada llamada se empareja con [release].
  void acquire();
  void release();
}

class _ShimmerScopeState extends State<ShimmerScope>
    with SingleTickerProviderStateMixin
    implements ShimmerClock {
  // 1200 ms de pasada y 400 ms de pausa: la pasada es los primeros 0,75.
  static const Duration _cycle = Duration(milliseconds: 1600);

  late final AnimationController _controller;
  late final Animation<double> _progress;
  int _users = 0;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(vsync: this, duration: _cycle);
    _progress = _controller.drive(CurveTween(curve: const Interval(0, 0.75)));
  }

  @override
  Animation<double> get progress => _progress;

  @override
  void acquire() {
    _users++;
    if (_users == 1) _controller.repeat();
  }

  @override
  void release() {
    _users--;
    if (_users == 0) _controller.stop();
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) =>
      _ShimmerInherited(clock: this, child: widget.child);
}

class _ShimmerInherited extends InheritedWidget {
  const _ShimmerInherited({required this.clock, required super.child});

  final ShimmerClock clock;

  @override
  bool updateShouldNotify(_ShimmerInherited oldWidget) =>
      clock != oldWidget.clock;
}

/// Brillo sobre el BlurHash de una portada que aún no ha llegado.
///
/// Aparece a los [shimmerDelay] y se apaga solo a los [shimmerMaxDuration];
/// quien lo pinta lo quita antes, en cuanto llega la portada. Sin
/// [ShimmerScope] arriba, lleva el suyo.
class ArtworkShimmer extends StatelessWidget {
  const ArtworkShimmer({required this.isLightBackground, super.key});

  /// `true` si el color medio del BlurHash es claro: la banda pasa a ser
  /// oscura para que se vea.
  final bool isLightBackground;

  /// Luminancia a partir de la cual un color medio cuenta como claro.
  static bool isLight(Color averageColor) =>
      averageColor.computeLuminance() > _lightBackgroundLuminance;

  @override
  Widget build(BuildContext context) {
    final Widget layer = _ShimmerLayer(isLightBackground: isLightBackground);
    if (ShimmerScope.maybeOf(context) != null) return layer;
    return ShimmerScope(child: layer);
  }
}

class _ShimmerLayer extends StatefulWidget {
  const _ShimmerLayer({required this.isLightBackground});

  final bool isLightBackground;

  @override
  State<_ShimmerLayer> createState() => _ShimmerLayerState();
}

class _ShimmerLayerState extends State<_ShimmerLayer> {
  Timer? _showTimer;
  Timer? _stopTimer;
  ShimmerClock? _clock;

  @override
  void initState() {
    super.initState();
    _showTimer = Timer(shimmerDelay, _start);
    _stopTimer = Timer(shimmerMaxDuration, _stop);
  }

  void _start() {
    _clock = ShimmerScope.maybeOf(context)!..acquire();
    setState(() {});
  }

  void _stop() {
    _showTimer?.cancel();
    _release();
    setState(() {});
  }

  void _release() {
    _clock?.release();
    _clock = null;
  }

  @override
  void dispose() {
    _showTimer?.cancel();
    _stopTimer?.cancel();
    _release();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final ShimmerClock? clock = _clock;
    if (clock == null) return const SizedBox.shrink();
    return ExcludeSemantics(
      child: IgnorePointer(
        child: RepaintBoundary(
          child: CustomPaint(
            key: shimmerBandKey,
            painter: ShimmerBandPainter(
              progress: clock.progress,
              isLightBackground: widget.isLightBackground,
              textDirection: Directionality.of(context),
            ),
            child: const SizedBox.expand(),
          ),
        ),
      ),
    );
  }
}

/// Clave de la banda; las pruebas la usan para localizarla.
const Key shimmerBandKey = ValueKey<String>('artwork-shimmer-band');

/// Dibuja la banda inclinada. Se repinta con el reloj, sin reconstruir nada.
class ShimmerBandPainter extends CustomPainter {
  ShimmerBandPainter({
    required this.progress,
    required this.isLightBackground,
    required this.textDirection,
  }) : super(repaint: progress);

  final Animation<double> progress;
  final bool isLightBackground;
  final TextDirection textDirection;

  Color get bandColor => isLightBackground
      ? Colors.black.withValues(alpha: _darkBandAlpha)
      : Colors.white.withValues(alpha: _lightBandAlpha);

  /// Posición del borde izquierdo de la banda para un progreso dado, en el
  /// sentido de lectura (en RTL se refleja al pintar).
  static double bandLeft(double value, Size size) {
    final double bandWidth = size.width * _bandWidthFraction;
    final double tilt = math.tan(_bandTiltRadians) * size.height;
    final double travel = size.width + bandWidth + tilt;
    return -bandWidth - tilt / 2 + travel * value;
  }

  @override
  void paint(Canvas canvas, Size size) {
    final double value = progress.value;
    if (value >= 1) return;
    final double bandWidth = size.width * _bandWidthFraction;

    canvas.save();
    if (textDirection == TextDirection.rtl) {
      canvas.translate(size.width, 0);
      canvas.scale(-1, 1);
    }
    canvas.translate(bandLeft(value, size) + bandWidth / 2, size.height / 2);
    // Inclinación a 20 grados: la parte alta de la banda va por delante.
    canvas.transform(Matrix4.skewX(-_bandTiltRadians).storage);
    final Rect band = Rect.fromCenter(
      center: Offset.zero,
      width: bandWidth,
      height: size.height * 1.2,
    );
    final Color color = bandColor;
    canvas.drawRect(
      band,
      Paint()
        ..shader = LinearGradient(
          colors: <Color>[
            color.withValues(alpha: 0),
            color,
            color.withValues(alpha: 0),
          ],
        ).createShader(band),
    );
    canvas.restore();
  }

  @override
  bool shouldRepaint(ShimmerBandPainter oldDelegate) =>
      oldDelegate.progress != progress ||
      oldDelegate.isLightBackground != isLightBackground ||
      oldDelegate.textDirection != textDirection;
}
