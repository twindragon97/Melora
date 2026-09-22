/// Marco de escritorio para las pantallas de acceso.
///
/// El prototipo de escritorio no dibuja conexión ni inicio de sesión: solo el
/// móvil (M:L58-127). En Windows se reutilizan esas mismas pantallas, con su
/// flujo y sus textos, dentro de una tarjeta centrada sobre el fondo del
/// prototipo de escritorio (D:L25: dos halos, azul arriba a la izquierda y
/// rosa arriba a la derecha).
library;

import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../../app/theme/app_colors.dart';

class DesktopOnboardingFrame extends StatelessWidget {
  const DesktopOnboardingFrame({required this.child, super.key});

  final Widget child;

  static const double _cardWidth = 440;
  static const double _cardMaxHeight = 780;

  @override
  Widget build(BuildContext context) {
    return DecoratedBox(
      decoration: const BoxDecoration(color: Color(0xFF07080F)),
      child: Stack(
        children: <Widget>[
          const Positioned.fill(
            child: DecoratedBox(
              decoration: BoxDecoration(
                gradient: RadialGradient(
                  center: Alignment(-0.76, -1.16),
                  radius: 1.1,
                  colors: <Color>[Color(0x242E7BFF), Color(0x002E7BFF)],
                ),
              ),
            ),
          ),
          const Positioned.fill(
            child: DecoratedBox(
              decoration: BoxDecoration(
                gradient: RadialGradient(
                  center: Alignment(0.84, -0.88),
                  radius: 0.9,
                  colors: <Color>[Color(0x1AFF2D87), Color(0x00FF2D87)],
                ),
              ),
            ),
          ),
          LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) {
              final double height = math.min(
                _cardMaxHeight,
                constraints.maxHeight - 48,
              );
              return Center(
                child: Container(
                  width: _cardWidth,
                  height: height,
                  clipBehavior: Clip.antiAlias,
                  decoration: BoxDecoration(
                    color: AppColors.app,
                    borderRadius: BorderRadius.circular(24),
                    border: Border.all(color: const Color(0x0FFFFFFF)),
                    boxShadow: const <BoxShadow>[
                      BoxShadow(
                        color: Color(0xF2000000),
                        blurRadius: 90,
                        offset: Offset(0, 40),
                        spreadRadius: -40,
                      ),
                    ],
                  ),
                  child: child,
                ),
              );
            },
          ),
        ],
      ),
    );
  }
}
