// M30 A2a (ADR-0045): el ámbito raíz fija la paleta activa y, sobre todo, un
// cambio de modo REPINTA lo que ya estaba en pantalla, incluido un subárbol
// construido con `const` que ningún `InheritedWidget` avisaría.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/state/preferences_controller.dart';
import 'package:melora_client/ui/theme_scope.dart';

const Color _lightPage = Color(0xFFFF0000);
const AppPalette _testLight = AppPalette(page: _lightPage);

/// `const` y sin Riverpod: es el peor caso para el patrón.
class _Probe extends StatelessWidget {
  const _Probe();

  @override
  Widget build(BuildContext context) =>
      ColoredBox(key: const ValueKey<String>('probe'), color: AppColors.page);
}

class _FixedMode extends PreferencesController {
  @override
  Map<Preference, bool> build() => defaultPreferences;
}

Color _probeColor(WidgetTester tester) => tester
    .widget<ColoredBox>(find.byKey(const ValueKey<String>('probe')))
    .color;

Future<ProviderContainer> _pump(WidgetTester tester) async {
  addTearDown(() => AppColors.activate(AppPalette.dark));
  final ProviderContainer container = ProviderContainer(
    overrides: [preferencesControllerProvider.overrideWith(_FixedMode.new)],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        builder: (BuildContext context, Widget? navigator) =>
            ThemeScope(lightPalette: _testLight, child: navigator!),
        home: const _Probe(),
      ),
    ),
  );
  return container;
}

void _setMode(ProviderContainer container, AppThemeMode mode) {
  container.read(preferencesControllerProvider.notifier).setThemeMode(mode);
}

void main() {
  testWidgets('sin preferencia pinta como el sistema', (tester) async {
    tester.platformDispatcher.platformBrightnessTestValue = Brightness.dark;
    addTearDown(tester.platformDispatcher.clearPlatformBrightnessTestValue);
    await _pump(tester);
    expect(_probeColor(tester), AppPalette.dark.page);

    tester.platformDispatcher.platformBrightnessTestValue = Brightness.light;
    await tester.pump();
    expect(_probeColor(tester), _lightPage);
  });

  testWidgets('cambiar a claro repinta un subárbol const ya construido', (
    tester,
  ) async {
    tester.platformDispatcher.platformBrightnessTestValue = Brightness.dark;
    addTearDown(tester.platformDispatcher.clearPlatformBrightnessTestValue);
    final ProviderContainer container = await _pump(tester);
    expect(_probeColor(tester), AppPalette.dark.page);

    _setMode(container, AppThemeMode.light);
    await tester.pump();

    expect(_probeColor(tester), _lightPage);
  });

  testWidgets('volver a oscuro repinta de nuevo', (tester) async {
    final ProviderContainer container = await _pump(tester);
    _setMode(container, AppThemeMode.light);
    await tester.pump();
    _setMode(container, AppThemeMode.dark);
    await tester.pump();

    expect(_probeColor(tester), AppPalette.dark.page);
  });

  testWidgets('automático sigue al sistema y reacciona cuando cambia', (
    tester,
  ) async {
    tester.platformDispatcher.platformBrightnessTestValue = Brightness.light;
    addTearDown(tester.platformDispatcher.clearPlatformBrightnessTestValue);
    final ProviderContainer container = await _pump(tester);
    _setMode(container, AppThemeMode.system);
    await tester.pump();
    expect(_probeColor(tester), _lightPage);

    tester.platformDispatcher.platformBrightnessTestValue = Brightness.dark;
    await tester.pump();
    expect(_probeColor(tester), AppPalette.dark.page);
  });

  testWidgets('con el sistema en claro, oscuro explícito sigue siendo oscuro', (
    tester,
  ) async {
    tester.platformDispatcher.platformBrightnessTestValue = Brightness.light;
    addTearDown(tester.platformDispatcher.clearPlatformBrightnessTestValue);
    final ProviderContainer container = await _pump(tester);
    _setMode(container, AppThemeMode.dark);
    await tester.pump();

    expect(_probeColor(tester), AppPalette.dark.page);
  });

  test('la paleta clara ya no es una copia de la oscura (M30 A2b)', () {
    expect(identical(AppPalette.light, AppPalette.dark), isFalse);
    expect(AppPalette.light.brightness, Brightness.light);
    expect(AppPalette.dark.brightness, Brightness.dark);
    // Lo que de verdad hay que sostener: el fondo se aclara y el texto se
    // oscurece. Si alguien copia la oscura por descuido, esto lo caza.
    expect(AppPalette.light.page.computeLuminance(), greaterThan(0.7));
    expect(AppPalette.light.textPrimary.computeLuminance(), lessThan(0.1));
  });
}
