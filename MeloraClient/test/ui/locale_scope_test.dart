// M30 A2b-idioma (ADR-0045): el ámbito raíz fija el idioma activo, sigue al del
// sistema, admite uno forzado y, sobre todo, un cambio REPINTA lo ya construido,
// incluido un subárbol `const` que ningún `InheritedWidget` avisaría.

import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/locale_scope.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

/// `const` y sin Riverpod: es el peor caso para el patrón.
class _Probe extends StatelessWidget {
  const _Probe();

  @override
  Widget build(BuildContext context) =>
      Text(AppStrings.settingsLanguage, key: const ValueKey<String>('probe'));
}

String _probeText(WidgetTester tester) =>
    tester.widget<Text>(find.byKey(const ValueKey<String>('probe'))).data!;

Future<void> _pump(WidgetTester tester, {Locale? locale}) {
  addTearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(const <String, String>{});
  });
  // Mientras el español sea el inglés no se vería ningún cambio.
  AppCatalog.replaceSpanish(const <String, String>{'Language': 'Idioma'});
  return tester.pumpWidget(
    MaterialApp(
      locale: locale,
      supportedLocales: supportedAppLocales,
      localizationsDelegates: GlobalMaterialLocalizations.delegates,
      builder: (BuildContext context, Widget? navigator) =>
          LocaleScope(child: navigator!),
      home: const _Probe(),
    ),
  );
}

void main() {
  testWidgets('en inglés pinta el texto inglés', (tester) async {
    await _pump(tester, locale: const Locale('en'));

    expect(_probeText(tester), 'Language');
  });

  testWidgets('un idioma forzado a español pinta español', (tester) async {
    await _pump(tester, locale: const Locale('es'));

    expect(_probeText(tester), 'Idioma');
  });

  testWidgets('sin idioma forzado sigue al del sistema', (tester) async {
    tester.platformDispatcher.localesTestValue = const <Locale>[Locale('es')];
    addTearDown(tester.platformDispatcher.clearLocalesTestValue);
    await _pump(tester);

    expect(_probeText(tester), 'Idioma');
  });

  testWidgets('un idioma del sistema desconocido cae al inglés', (
    tester,
  ) async {
    tester.platformDispatcher.localesTestValue = const <Locale>[Locale('fr')];
    addTearDown(tester.platformDispatcher.clearLocalesTestValue);
    await _pump(tester);

    expect(_probeText(tester), 'Language');
  });

  testWidgets('cambiar de idioma repinta un subárbol const ya construido', (
    tester,
  ) async {
    await _pump(tester, locale: const Locale('en'));
    expect(_probeText(tester), 'Language');

    await _pump(tester, locale: const Locale('es'));
    await tester.pump();

    expect(_probeText(tester), 'Idioma');
  });
}
