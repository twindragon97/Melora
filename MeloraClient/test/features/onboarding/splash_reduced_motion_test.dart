import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_spacing.dart';
import 'package:melora_client/features/onboarding/splash_screen.dart';

/// Monta la pantalla de arranque con `disableAnimations` en [isReduced], que es
/// lo que fuerza `ReducedMotionScope` cuando el usuario activa el interruptor.
Widget _splash({required bool isReduced}) {
  return ProviderScope(
    child: MaterialApp(
      builder: (BuildContext context, Widget? child) => MediaQuery(
        data: MediaQuery.of(context).copyWith(disableAnimations: isReduced),
        child: child!,
      ),
      home: const SplashScreen(),
    ),
  );
}

double _glowOpacity(WidgetTester tester) {
  final FadeTransition fade = tester.widget(
    find.descendant(
      of: find.byType(SplashScreen),
      matching: find.byType(FadeTransition),
    ),
  );
  return fade.opacity.value;
}

void main() {
  // El temporizador de avance dura `splashDuration`; nos quedamos por debajo
  // para no disparar `resume()` ni la navegación.
  const Duration beforeAdvance = Duration(milliseconds: 400);
  assert(beforeAdvance < AppSpacing.splashDuration);

  testWidgets('sin movimiento reducido el resplandor respira', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(_splash(isReduced: false));
    final double atStart = _glowOpacity(tester);
    await tester.pump(beforeAdvance);
    expect(_glowOpacity(tester), isNot(atStart));
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('con movimiento reducido el resplandor se queda quieto y alto', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(_splash(isReduced: true));
    expect(_glowOpacity(tester), 0.95);
    await tester.pump(beforeAdvance);
    expect(_glowOpacity(tester), 0.95);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('un cambio del ajuste con la pantalla puesta se respeta', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(_splash(isReduced: false));
    await tester.pump(beforeAdvance);

    await tester.pumpWidget(_splash(isReduced: true));
    await tester.pump();
    expect(_glowOpacity(tester), 0.95);
    await tester.pump(beforeAdvance);
    expect(_glowOpacity(tester), 0.95);

    await tester.pumpWidget(_splash(isReduced: false));
    await tester.pump();
    final double resumed = _glowOpacity(tester);
    await tester.pump(beforeAdvance);
    expect(_glowOpacity(tester), isNot(resumed));
    await tester.pumpWidget(const SizedBox());
  });
}
