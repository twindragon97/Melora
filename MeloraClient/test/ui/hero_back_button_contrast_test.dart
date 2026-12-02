// M30: el botón de volver sobre la cabecera de detalle (artista, álbum, lista)
// tenía el círculo fijo en azul noche translúcido; en claro el chevron
// (`textPrimary`, casi negro) caía sobre un círculo oscuro. Icono y fondo se
// tienen que mover juntos.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';

double _contrast(Color a, Color b) {
  final double la = a.computeLuminance();
  final double lb = b.computeLuminance();
  final double hi = la > lb ? la : lb;
  final double lo = la > lb ? lb : la;
  return (hi + 0.05) / (lo + 0.05);
}

Future<(Color, Color)> _circleAndChevron(
  WidgetTester tester,
  AppPalette palette,
) async {
  AppColors.activate(palette);
  addTearDown(() => AppColors.activate(AppPalette.dark));
  await tester.pumpWidget(
    const MaterialApp(home: Center(child: RoundBackButton(overHero: true))),
  );
  final BoxDecoration decoration =
      tester
              .widget<Container>(
                find.descendant(
                  of: find.byType(RoundBackButton),
                  matching: find.byType(Container),
                ),
              )
              .decoration!
          as BoxDecoration;
  final Color chevron = tester.widget<Icon>(find.byType(Icon)).color!;
  // El círculo es translúcido, así que se compone sobre el fondo de la app.
  //
  // Alcance exacto, porque es menor de lo que parece: en la pantalla real
  // debajo hay además el tinte del degradado de la cabecera, que esto NO
  // modela. Como el relleno es `app` al 50 % sobre `app`, aquí el resultado es
  // `app` y en la práctica se mide `textPrimary` contra `app`. Sirve igual
  // como regresión —un círculo oscuro fijo da 4,64 y no llega a 7— pero no
  // demuestra el contraste sobre el degradado. El peor caso estimado a mano
  // (tinte casi negro al 45 %) sigue dando ~9, así que el margen aguanta.
  final Color circle = Color.alphaBlend(decoration.color!, AppColors.app);
  return (circle, chevron);
}

void main() {
  testWidgets('claro: el chevron se lee sobre el círculo del hero', (
    WidgetTester tester,
  ) async {
    final (Color circle, Color chevron) = await _circleAndChevron(
      tester,
      AppPalette.light,
    );
    // Medido: 16,9 en claro y 17,9 en oscuro. Con un círculo oscuro fijo en
    // claro sale 4,64, que pasaría un umbral de 4,5: por eso 7 y no 4,5.
    expect(_contrast(circle, chevron), greaterThan(7));
  });

  testWidgets('oscuro: círculo y chevron siguen como estaban', (
    WidgetTester tester,
  ) async {
    AppColors.activate(AppPalette.dark);
    await tester.pumpWidget(
      const MaterialApp(home: Center(child: RoundBackButton(overHero: true))),
    );
    final BoxDecoration decoration =
        tester
                .widget<Container>(
                  find.descendant(
                    of: find.byType(RoundBackButton),
                    matching: find.byType(Container),
                  ),
                )
                .decoration!
            as BoxDecoration;
    expect(decoration.color, const Color(0x800A0B14));
    expect(
      _contrast(
        Color.alphaBlend(decoration.color!, AppColors.app),
        tester.widget<Icon>(find.byType(Icon)).color!,
      ),
      greaterThan(7),
    );
  });
}
