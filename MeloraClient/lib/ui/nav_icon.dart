import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';

/// Iconos de la barra de navegación móvil.
///
/// El prototipo dibuja formas geométricas de 18 px (cuadrados y círculos) y
/// marca la pestaña activa rellenándola con el degradado azul-rosa y un borde
/// blanco. Aquí las formas se sustituyen por
/// iconos que dicen qué es cada pestaña, **conservando ese mismo lenguaje**:
/// contorno de 2 px, relleno de degradado solo cuando está activa.
///
/// Se dibujan a mano en vez de usar iconos de Material para decidir qué parte
/// de cada icono se rellena y cuál es solo trazo.
enum NavGlyph {
  home,
  search,
  library,
  downloads,
  profile,
  settings,
  users,
  downloadQueue,
  auditLog,
  server,
}

class NavIcon extends StatelessWidget {
  const NavIcon({
    required this.glyph,
    required this.selected,
    this.size = 22,
    super.key,
  });

  final NavGlyph glyph;
  final bool selected;
  final double size;

  @override
  Widget build(BuildContext context) {
    return CustomPaint(
      size: Size.square(size),
      painter: NavIconPainter(
        glyph: glyph,
        selected: selected,
        strokeColor: selected ? AppColors.textPrimary : AppColors.textFaint,
      ),
    );
  }
}

/// Una pieza del icono: su trazado y si se rellena al estar activo.
typedef _Part = ({Path path, bool fillable});

///
/// El color del trazo entra como campo y se compara en [shouldRepaint]: leerlo
/// de `AppColors` dentro de [paint] dejaría el icono con la paleta anterior si
/// solo cambia el tema.
@visibleForTesting
class NavIconPainter extends CustomPainter {
  const NavIconPainter({
    required this.glyph,
    required this.selected,
    required this.strokeColor,
  });

  final NavGlyph glyph;
  final bool selected;
  final Color strokeColor;

  /// Los trazados se definen en una rejilla de 24 unidades.
  static const double _grid = 24;

  @override
  void paint(Canvas canvas, Size size) {
    final double scale = size.width / _grid;
    canvas.save();
    canvas.scale(scale);

    final Paint stroke = Paint()
      ..style = PaintingStyle.stroke
      // 2 px en pantalla, como el borde de las formas del prototipo.
      ..strokeWidth = 2 / scale
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round
      ..color = strokeColor;
    final Paint fill = Paint()
      ..style = PaintingStyle.fill
      ..shader = AppGradients.navActive.createShader(
        const Rect.fromLTWH(0, 0, _grid, _grid),
      );

    for (final _Part part in _parts(glyph)) {
      if (selected && part.fillable) {
        canvas.drawPath(part.path, fill);
      }
      canvas.drawPath(part.path, stroke);
    }
    canvas.restore();
  }

  static List<_Part> _parts(NavGlyph glyph) {
    switch (glyph) {
      case NavGlyph.home:
        // Casa: tejado a dos aguas y cuerpo, con las esquinas redondeadas
        // por el trazo.
        return <_Part>[
          (
            path: Path()
              ..moveTo(4, 10.5)
              ..lineTo(12, 3.8)
              ..lineTo(20, 10.5)
              ..lineTo(20, 20)
              ..lineTo(4, 20)
              ..close(),
            fillable: true,
          ),
        ];
      case NavGlyph.search:
        // Lupa: la lente se rellena, el mango es solo trazo.
        return <_Part>[
          (
            path: Path()
              ..addOval(
                Rect.fromCircle(center: const Offset(10.5, 10.5), radius: 6.5),
              ),
            fillable: true,
          ),
          (
            path: Path()
              ..moveTo(15.6, 15.6)
              ..lineTo(20.5, 20.5),
            fillable: false,
          ),
        ];
      case NavGlyph.library:
        // Biblioteca: una tarjeta delante que se rellena y el borde de otra
        // asomando detrás, como una pila de discos.
        return <_Part>[
          (
            path: Path()
              ..moveTo(7.5, 7)
              ..lineTo(7.5, 5.5)
              ..arcToPoint(
                const Offset(9.5, 3.5),
                radius: const Radius.circular(2),
              )
              ..lineTo(18.5, 3.5)
              ..arcToPoint(
                const Offset(20.5, 5.5),
                radius: const Radius.circular(2),
              )
              ..lineTo(20.5, 14.5)
              ..arcToPoint(
                const Offset(18.5, 16.5),
                radius: const Radius.circular(2),
              )
              ..lineTo(17, 16.5),
            fillable: false,
          ),
          (
            path: Path()
              ..addRRect(
                RRect.fromLTRBR(
                  3.5,
                  7.5,
                  16.5,
                  20.5,
                  const Radius.circular(2.5),
                ),
              ),
            fillable: true,
          ),
        ];
      case NavGlyph.downloads:
        // Descargas: la flecha se rellena y la bandeja es solo trazo.
        return <_Part>[
          (
            path: Path()
              ..moveTo(9, 3)
              ..lineTo(15, 3)
              ..lineTo(15, 8.5)
              ..lineTo(18.5, 8.5)
              ..lineTo(12, 15.5)
              ..lineTo(5.5, 8.5)
              ..lineTo(9, 8.5)
              ..close(),
            fillable: true,
          ),
          (
            path: Path()
              ..moveTo(4, 16)
              ..lineTo(4, 20)
              ..lineTo(20, 20)
              ..lineTo(20, 16),
            fillable: false,
          ),
        ];
      case NavGlyph.profile:
        // Perfil: cabeza y hombros, los dos rellenos.
        return <_Part>[
          (
            path: Path()
              ..addOval(
                Rect.fromCircle(center: const Offset(12, 8), radius: 4.2),
              ),
            fillable: true,
          ),
          (
            path: Path()
              ..moveTo(4.5, 20.5)
              ..arcToPoint(
                const Offset(19.5, 20.5),
                radius: const Radius.circular(7.5),
              )
              ..close(),
            fillable: true,
          ),
        ];
      case NavGlyph.settings:
        // Ajustes: engranaje de ocho dientes que se rellena, con el eje como
        // trazo.
        return <_Part>[
          (path: _gear(), fillable: true),
          (
            path: Path()
              ..addOval(
                Rect.fromCircle(center: const Offset(12, 12), radius: 2.6),
              ),
            fillable: false,
          ),
        ];
      case NavGlyph.users:
        // Usuarios: una persona delante que se rellena y el contorno de otra
        // asomando detrás.
        return <_Part>[
          (
            path: Path()
              ..addOval(
                Rect.fromCircle(center: const Offset(16.5, 7.5), radius: 2.8),
              ),
            fillable: false,
          ),
          (
            path: Path()
              ..moveTo(16, 13.3)
              ..quadraticBezierTo(21.5, 13.5, 21.5, 19),
            fillable: false,
          ),
          (
            path: Path()
              ..addOval(
                Rect.fromCircle(center: const Offset(9.5, 9), radius: 3.6),
              ),
            fillable: true,
          ),
          (
            path: Path()
              ..moveTo(3, 20.5)
              ..arcToPoint(
                const Offset(16, 20.5),
                radius: const Radius.circular(6.5),
              )
              ..close(),
            fillable: true,
          ),
        ];
      case NavGlyph.downloadQueue:
        // Cola de descargas: líneas apiladas y, al lado, una flecha hacia
        // abajo que se rellena.
        return <_Part>[
          for (final double y in <double>[6, 12, 18])
            (
              path: Path()
                ..moveTo(3.5, y)
                ..lineTo(12.5, y),
              fillable: false,
            ),
          (
            path: Path()
              ..moveTo(17.5, 4.5)
              ..lineTo(20.5, 4.5)
              ..lineTo(20.5, 11)
              ..lineTo(22, 11)
              ..lineTo(19, 15.5)
              ..lineTo(16, 11)
              ..lineTo(17.5, 11)
              ..close(),
            fillable: true,
          ),
        ];
      case NavGlyph.auditLog:
        // Registro de auditoría: hoja que se rellena con renglones de solo
        // trazo.
        return <_Part>[
          (
            path: Path()
              ..addRRect(
                RRect.fromLTRBR(
                  5,
                  3.5,
                  19,
                  20.5,
                  const Radius.circular(2.5),
                ),
              ),
            fillable: true,
          ),
          for (final double y in <double>[9, 13, 17])
            (
              path: Path()
                ..moveTo(8.5, y)
                ..lineTo(15.5, y),
              fillable: false,
            ),
        ];
      case NavGlyph.server:
        // Servidor: dos bloques apilados que se rellenan, con su piloto como
        // trazo.
        return <_Part>[
          (
            path: Path()
              ..addRRect(
                RRect.fromLTRBR(
                  3.5,
                  4,
                  20.5,
                  10.5,
                  const Radius.circular(2.5),
                ),
              ),
            fillable: true,
          ),
          (
            path: Path()
              ..addRRect(
                RRect.fromLTRBR(
                  3.5,
                  13.5,
                  20.5,
                  20,
                  const Radius.circular(2.5),
                ),
              ),
            fillable: true,
          ),
          (
            path: Path()
              ..addOval(
                Rect.fromCircle(center: const Offset(7.5, 7.25), radius: 0.8),
              ),
            fillable: false,
          ),
          (
            path: Path()
              ..addOval(
                Rect.fromCircle(center: const Offset(7.5, 16.75), radius: 0.8),
              ),
            fillable: false,
          ),
        ];
    }
  }

  /// Contorno de un engranaje centrado en (12, 12): ocho dientes con la cara
  /// exterior a radio 9.5 y los valles a radio 7.
  static Path _gear() {
    const int teeth = 8;
    const double outer = 9.5;
    const double inner = 7;
    const Offset center = Offset(12, 12);
    final Path path = Path();
    for (int i = 0; i < teeth * 4; i++) {
      // Cada diente ocupa cuatro vértices: subida, cara, cara y bajada.
      final double angle = (i / (teeth * 4)) * 2 * math.pi - math.pi / 2;
      final bool onTooth = i % 4 == 1 || i % 4 == 2;
      final double radius = onTooth ? outer : inner;
      final Offset point =
          center + Offset(math.cos(angle), math.sin(angle)) * radius;
      if (i == 0) {
        path.moveTo(point.dx, point.dy);
      } else {
        path.lineTo(point.dx, point.dy);
      }
    }
    return path..close();
  }

  @override
  bool shouldRepaint(NavIconPainter oldDelegate) =>
      oldDelegate.glyph != glyph ||
      oldDelegate.selected != selected ||
      oldDelegate.strokeColor != strokeColor;
}
