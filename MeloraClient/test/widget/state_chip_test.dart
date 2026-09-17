// Pruebas de `StateChip` (bloque B4a): color y texto salen siempre del
// tema y de `AppStrings`, con las divergencias móvil/desktop correctas.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/ui/state_chip.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

Widget _wrap(Widget child) {
  return MaterialApp(
    theme: MeloraTheme.mobile(),
    home: Scaffold(body: Center(child: child)),
  );
}

Color _textColorOf(WidgetTester tester, String label) {
  final Text text = tester.widget<Text>(find.text(label));
  return text.style!.color!;
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    for (final Availability availability in Availability.values) {
      testWidgets(
        'Availability.$availability en ${shell.name} muestra el texto y '
        'el color esperados',
        (WidgetTester tester) async {
          await tester.pumpWidget(
            _wrap(StateChip(availability: availability, shell: shell)),
          );

          final String expectedLabel = AppStrings.availabilityLabel(
            availability,
            shell,
          );
          final Color expectedColor = AppColors.colorForAvailability(
            availability,
          );

          expect(find.text(expectedLabel), findsOneWidget);
          expect(_textColorOf(tester, expectedLabel), expectedColor);
        },
      );
    }
  }

  group('divergencias móvil/desktop de texto', () {
    testWidgets('available: "On your server" en móvil, "On server" en '
        'desktop', (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(
          const StateChip(
            availability: Availability.available,
            shell: MeloraShell.mobile,
          ),
        ),
      );
      expect(find.text('On your server'), findsOneWidget);

      await tester.pumpWidget(
        _wrap(
          const StateChip(
            availability: Availability.available,
            shell: MeloraShell.desktop,
          ),
        ),
      );
      expect(find.text('On server'), findsOneWidget);
    });

    testWidgets('notAvailable: "Not on your server" en móvil, "Not on '
        'server" en desktop', (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(
          const StateChip(
            availability: Availability.notAvailable,
            shell: MeloraShell.mobile,
          ),
        ),
      );
      expect(find.text('Not on your server'), findsOneWidget);

      await tester.pumpWidget(
        _wrap(
          const StateChip(
            availability: Availability.notAvailable,
            shell: MeloraShell.desktop,
          ),
        ),
      );
      expect(find.text('Not on server'), findsOneWidget);
    });
  });
}
