// Regresión: dentro de la columna del mini-player la barra se encogía al ancho
// del relleno y quedaba centrada, creciendo del centro hacia los dos lados.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/progress_strip.dart';

void main() {
  testWidgets('ocupa todo el ancho y el relleno crece desde la izquierda', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      const Directionality(
        textDirection: TextDirection.ltr,
        child: Center(
          child: SizedBox(
            width: 400,
            // Igual que en el mini-player: una columna con alineación
            // centrada, que da restricciones sueltas en horizontal.
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[ProgressStrip(fraction: 0.25)],
            ),
          ),
        ),
      ),
    );

    final Finder strip = find.byType(ProgressStrip);
    final Finder fill = find.descendant(
      of: strip,
      matching: find.byType(DecoratedBox),
    );
    expect(tester.getSize(strip).width, 400);
    expect(tester.getTopLeft(fill).dx, tester.getTopLeft(strip).dx);
    expect(tester.getSize(fill).width, closeTo(100, 0.01));
  });
}
