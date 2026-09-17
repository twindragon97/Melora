// Pruebas de `PrimaryButton`, `GhostButton` y `DestructiveButton`
// (bloque B4a): los cuatro estados de la especificación (normal, presionado,
// cargando, deshabilitado).

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/ui/destructive_button.dart';
import 'package:melora_client/ui/ghost_button.dart';
import 'package:melora_client/ui/primary_button.dart';

Widget _wrap(Widget child, {MeloraShell shell = MeloraShell.mobile}) {
  return MaterialApp(
    theme: shell == MeloraShell.mobile
        ? MeloraTheme.mobile()
        : MeloraTheme.desktop(),
    home: Scaffold(body: Center(child: child)),
  );
}

Widget _button(
  String kind, {
  required String label,
  required VoidCallback? onPressed,
  required MeloraShell shell,
  bool isLoading = false,
  String? disabledReason,
}) {
  switch (kind) {
    case 'ghost':
      return GhostButton(
        label: label,
        onPressed: onPressed,
        shell: shell,
        isLoading: isLoading,
        disabledReason: disabledReason,
      );
    case 'destructive':
      return DestructiveButton(
        label: label,
        onPressed: onPressed,
        shell: shell,
        isLoading: isLoading,
        disabledReason: disabledReason,
      );
    case 'primary':
    default:
      return PrimaryButton(
        label: label,
        onPressed: onPressed,
        shell: shell,
        isLoading: isLoading,
        disabledReason: disabledReason,
      );
  }
}

void main() {
  for (final String kind in <String>['primary', 'ghost', 'destructive']) {
    group(kind, () {
      testWidgets('estado normal dispara onPressed al tocarlo', (
        WidgetTester tester,
      ) async {
        bool tapped = false;
        await tester.pumpWidget(
          _wrap(
            _button(
              kind,
              label: 'Go',
              onPressed: () => tapped = true,
              shell: MeloraShell.mobile,
            ),
          ),
        );

        await tester.tap(find.text('Go'));
        await tester.pump();

        expect(tapped, isTrue);
      });

      testWidgets('estado presionado atenúa el botón mientras se mantiene', (
        WidgetTester tester,
      ) async {
        await tester.pumpWidget(
          _wrap(
            _button(
              kind,
              label: 'Go',
              onPressed: () {},
              shell: MeloraShell.mobile,
            ),
          ),
        );

        final TestGesture gesture = await tester.startGesture(
          tester.getCenter(find.text('Go')),
        );
        await tester.pump();

        final Opacity opacity = tester.widget<Opacity>(find.byType(Opacity));
        expect(opacity.opacity, AppColors.pressedOpacity);

        await gesture.up();
        await tester.pump();
      });

      testWidgets(
        'estado cargando muestra un indicador y no dispara onPressed',
        (WidgetTester tester) async {
          bool tapped = false;
          await tester.pumpWidget(
            _wrap(
              _button(
                kind,
                label: 'Go',
                onPressed: () => tapped = true,
                isLoading: true,
                shell: MeloraShell.mobile,
              ),
            ),
          );

          expect(find.byType(CircularProgressIndicator), findsOneWidget);
          expect(find.text('Go'), findsNothing);

          await tester.tap(
            find.byType(CircularProgressIndicator),
            warnIfMissed: false,
          );
          await tester.pump();

          expect(tapped, isFalse);
        },
      );

      testWidgets(
        'estado deshabilitado no dispara onPressed y muestra el motivo '
        'debajo del botón en móvil',
        (WidgetTester tester) async {
          await tester.pumpWidget(
            _wrap(
              _button(
                kind,
                label: 'Go',
                onPressed: null,
                shell: MeloraShell.mobile,
                disabledReason: 'Coming soon in a later milestone',
              ),
            ),
          );

          // `onPressed: null` es justamente la señal de "deshabilitado":
          // tocar el botón no debe lanzar ninguna excepción ni requerir un
          // callback.
          await tester.tap(find.text('Go'), warnIfMissed: false);
          await tester.pump();

          expect(find.text('Coming soon in a later milestone'), findsOneWidget);
        },
      );

      testWidgets(
        'estado deshabilitado expone el motivo como Tooltip en desktop',
        (WidgetTester tester) async {
          await tester.pumpWidget(
            _wrap(
              _button(
                kind,
                label: 'Go',
                onPressed: null,
                shell: MeloraShell.desktop,
                disabledReason: 'Coming soon in a later milestone',
              ),
              shell: MeloraShell.desktop,
            ),
          );

          expect(
            find.byTooltip('Coming soon in a later milestone'),
            findsOneWidget,
          );
        },
      );
    });
  }
}
