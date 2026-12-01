import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/features/onboarding/splash_screen.dart';

/// En Android `statusBarIconBrightness` es el brillo de los ICONOS, no del
/// fondo: sobre fondo claro van iconos oscuros (`Brightness.dark`).
Future<SystemUiOverlayStyle> _pumpSplashStyle(
  WidgetTester tester,
  AppPalette palette,
) async {
  AppColors.activate(palette);
  await tester.pumpWidget(
    const ProviderScope(child: MaterialApp(home: SplashScreen())),
  );
  final AnnotatedRegion<SystemUiOverlayStyle> region = tester.widget(
    find.descendant(
      of: find.byType(SplashScreen),
      matching: find.byType(AnnotatedRegion<SystemUiOverlayStyle>),
    ),
  );
  final SystemUiOverlayStyle style = region.value;
  // Desmonta la pantalla para cancelar el temporizador de avance.
  await tester.pumpWidget(const SizedBox());
  return style;
}

void main() {
  tearDown(() => AppColors.activate(AppPalette.dark));

  testWidgets('paleta clara: la barra de estado pide iconos oscuros', (
    WidgetTester tester,
  ) async {
    final SystemUiOverlayStyle style = await _pumpSplashStyle(
      tester,
      AppPalette.light,
    );
    expect(style.statusBarIconBrightness, Brightness.dark);
    expect(style.statusBarBrightness, Brightness.light);
  });

  testWidgets('paleta oscura: la barra de estado pide iconos claros', (
    WidgetTester tester,
  ) async {
    final SystemUiOverlayStyle style = await _pumpSplashStyle(
      tester,
      AppPalette.dark,
    );
    expect(style.statusBarIconBrightness, Brightness.light);
    expect(style.statusBarBrightness, Brightness.dark);
  });
}
