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
