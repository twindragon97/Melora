import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';

/// Ecualizador de "sonando ahora", como lo dibuja el prototipo
/// (`TrackRow.dc.html` L19-23 y M:L773-777).
///
/// Tres barras de 3 px, cada una de su color —azul, violeta y rosa— con alturas
/// de reposo 9, 15 y 7 px. Cada barra oscila en vertical entre 0,45 y 1,5 veces
/// su altura en 900 ms, con un desfase de 180 ms respecto a la anterior, que es
/// la animación `eq` del HTML.
class EqualizerBars extends StatefulWidget {
  const EqualizerBars({this.isAnimating = true, super.key});

  /// Si es `false` las barras quedan quietas. Los tests lo usan para no dejar
  /// animaciones vivas, y la app para la pista en pausa.
  final bool isAnimating;

  @override
  State<EqualizerBars> createState() => _EqualizerBarsState();
}

class _EqualizerBarsState extends State<EqualizerBars>
    with SingleTickerProviderStateMixin {
  static const Duration _period = Duration(milliseconds: 900);
  static const List<double> _heights = <double>[9, 15, 7];
  static const List<Color> _colors = <Color>[
    AppColors.blueLight,
    AppColors.violetLight,
    AppColors.pinkLight,
  ];

  /// Desfase de cada barra como fracción del periodo: 0, 180 y 360 ms.
  static const List<double> _phase = <double>[0, 0.2, 0.4];

  late final AnimationController _controller = AnimationController(
    vsync: this,
    duration: _period,
  );

  @override
  void initState() {
    super.initState();
    _sync();
  }

  @override
  void didUpdateWidget(EqualizerBars oldWidget) {
    super.didUpdateWidget(oldWidget);
    _sync();
  }

  void _sync() {
    if (widget.isAnimating && !_controller.isAnimating) {
      _controller.repeat();
    } else if (!widget.isAnimating && _controller.isAnimating) {
      _controller.stop();
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  /// `0%,100%{scaleY(.45)} 50%{scaleY(1.5)}` con curva ease-in-out.
  double _scaleAt(double t) {
    final double triangle = t < 0.5 ? t * 2 : (1 - t) * 2;
    final double eased = Curves.easeInOut.transform(triangle);
    return 0.45 + (1.5 - 0.45) * eased;
  }

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: _heights.reduce((double a, double b) => a > b ? a : b) * 1.5,
      child: AnimatedBuilder(
        animation: _controller,
        builder: (BuildContext context, Widget? child) {
          return Row(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.end,
            children: <Widget>[
              for (int i = 0; i < _heights.length; i++) ...<Widget>[
                if (i > 0) const SizedBox(width: 2.5),
                Container(
                  width: 3,
                  height:
                      _heights[i] *
                      (widget.isAnimating
                          ? _scaleAt((_controller.value + _phase[i]) % 1)
                          : 1),
                  decoration: BoxDecoration(
                    color: _colors[i],
                    borderRadius: BorderRadius.circular(2),
                  ),
                ),
              ],
            ],
          );
        },
      ),
    );
  }
}
