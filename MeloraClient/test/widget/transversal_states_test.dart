// Pruebas de los cuatro estados transversales (bloque B4a): se construyen
// y muestran título, texto y CTA cuando toca.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/ui/empty_state.dart';
import 'package:melora_client/ui/error_state.dart';
import 'package:melora_client/ui/loading_state.dart';
import 'package:melora_client/ui/restricted_state.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

Widget _wrap(Widget child) {
  return MaterialApp(
    theme: MeloraTheme.mobile(),
    home: Scaffold(body: child),
  );
}

void main() {
  testWidgets('EmptyState muestra título, mensaje y CTA', (
    WidgetTester tester,
  ) async {
    bool tapped = false;
    await tester.pumpWidget(
      _wrap(
        EmptyState(
          icon: Icons.music_note,
          title: 'Nothing here yet',
          message: 'Songs you like will show up here',
          shell: MeloraShell.mobile,
          actionLabel: 'Browse',
          onActionTap: () => tapped = true,
        ),
      ),
    );

    expect(find.text('Nothing here yet'), findsOneWidget);
    expect(find.text('Songs you like will show up here'), findsOneWidget);
    expect(find.text('Browse'), findsOneWidget);

    await tester.tap(find.text('Browse'));
    await tester.pump();
    expect(tapped, isTrue);
  });

  testWidgets('EmptyState sin CTA no dibuja ningún botón', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        const EmptyState(
          icon: Icons.music_note,
          title: 'Nothing here yet',
          shell: MeloraShell.mobile,
        ),
      ),
    );

    expect(find.text('Nothing here yet'), findsOneWidget);
    expect(find.byType(GestureDetector), findsNothing);
  });

  testWidgets('ErrorState muestra título, mensaje y acción de reintentar', (
    WidgetTester tester,
  ) async {
    bool retried = false;
    await tester.pumpWidget(
      _wrap(
        ErrorState(
          icon: Icons.error_outline,
          title: 'This section could not be loaded',
          message: 'Please try again',
          shell: MeloraShell.mobile,
          onRetry: () => retried = true,
        ),
      ),
    );

    expect(find.text('This section could not be loaded'), findsOneWidget);
    expect(find.text('Please try again'), findsOneWidget);
    expect(find.text(AppStrings.retry), findsOneWidget);

    await tester.tap(find.text(AppStrings.retry));
    await tester.pump();
    expect(retried, isTrue);
  });

  testWidgets('RestrictedState muestra el texto genérico sin CTA por '
      'defecto', (WidgetTester tester) async {
    await tester.pumpWidget(
      _wrap(const RestrictedState(shell: MeloraShell.mobile)),
    );

    expect(find.text(AppStrings.restrictedStateTitle), findsOneWidget);
    expect(find.text(AppStrings.restrictedStateMessage), findsOneWidget);
  });

  testWidgets('RestrictedState admite un CTA opcional', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        const RestrictedState(
          shell: MeloraShell.mobile,
          actionLabel: 'Request access',
        ),
      ),
    );

    expect(find.text('Request access'), findsOneWidget);
  });

  testWidgets('LoadingState dibuja esqueletos y no un spinner desnudo', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(_wrap(const LoadingState(lineCount: 3)));

    // La animación del pulso se detiene explícitamente antes de terminar
    // el test: es un `repeat` infinito y `pumpAndSettle` colgaría.
    await tester.pump(const Duration(milliseconds: 100));

    expect(find.byType(CircularProgressIndicator), findsNothing);
    expect(find.byType(Opacity), findsNWidgets(3));
  });
}
