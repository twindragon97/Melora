// M30: el icono de los estados vacío/error/restringido era blanco fijo al 55 %
// sobre un círculo con degradado translúcido; en claro desaparecía. Debe usar
// el mismo alfa sobre la tinta del tema (decisión del owner).

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/ui/state_layout.dart';

Future<Color> _iconColor(
  WidgetTester tester,
  AppPalette palette,
  Gradient gradient,
) async {
  AppColors.activate(palette);
  addTearDown(() => AppColors.activate(AppPalette.dark));
  await tester.pumpWidget(
    MaterialApp(
      home: StateLayout(
        icon: Icons.queue_music,
        title: 'Vacío',
        tileGradient: gradient,
        shell: MeloraShell.mobile,
      ),
    ),
  );
  return tester.widget<Icon>(find.byIcon(Icons.queue_music)).color!;
}

void main() {
  final Map<String, Gradient> gradients = <String, Gradient>{
    'error': StateGradients.error,
    'restricted': StateGradients.restricted,
  };

  for (final MapEntry<String, Gradient> entry in gradients.entries) {
    testWidgets('claro (${entry.key}): el icono no es blanco', (
      WidgetTester tester,
    ) async {
      final Color color = await _iconColor(
        tester,
        AppPalette.light,
        entry.value,
      );
      expect(color, isNot(const Color(0x8CFFFFFF)));
      expect(color.a, closeTo(0x8C / 255, 0.005));
      expect(color.computeLuminance(), lessThan(0.2));
    });

    testWidgets('oscuro (${entry.key}): el icono sigue en 0x8CFFFFFF', (
      WidgetTester tester,
    ) async {
      final Color color = await _iconColor(
        tester,
        AppPalette.dark,
        entry.value,
      );
      expect(color, const Color(0x8CFFFFFF));
    });
  }
}
