// M30: el selector de idioma de Ajustes → Apariencia ya se puede usar.
library;

import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/settings/settings_screen.dart';
import 'package:melora_client/state/preferences_controller.dart';
import 'package:melora_client/ui/locale_scope.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

class _MemoryStore extends PreferencesStore {
  final Map<String?, String> records = <String?, String>{};

  @override
  Future<String?> read(String? userId) async => records[userId];

  @override
  Future<void> write(String? userId, String json) async {
    records[userId] = json;
  }
}

class _Harness extends ConsumerWidget {
  const _Harness();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return MaterialApp(
      theme: MeloraTheme.mobile(),
      locale: switch (ref.watch(languageProvider)) {
        AppLanguage.system => const Locale('en'),
        AppLanguage.english => const Locale('en'),
        AppLanguage.spanish => const Locale('es'),
      },
      supportedLocales: const <Locale>[Locale('en'), Locale('es')],
      localizationsDelegates: GlobalMaterialLocalizations.delegates,
      builder: (BuildContext context, Widget? child) =>
          LocaleScope(child: child!),
      home: const Scaffold(body: SettingsSectionScreen(section: 'appearance')),
    );
  }
}

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppColors.activate(AppPalette.dark);
  });

  testWidgets(
    'elegir Español lo guarda, marca la opción y traduce lo traducido',
    (tester) async {
      final _MemoryStore store = _MemoryStore();
      final ProviderContainer container = ProviderContainer(
        overrides: [preferencesStoreProvider.overrideWithValue(store)],
      );
      addTearDown(container.dispose);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: const _Harness(),
        ),
      );
      await tester.pump();
      await tester.pump();

      expect(container.read(languageProvider), AppLanguage.system);
      expect(find.text('Language'), findsOneWidget);

      await tester.tap(find.text(AppStrings.settingsLanguageSpanish));
      await tester.pump();
      await tester.pump();

      expect(container.read(languageProvider), AppLanguage.spanish);
      expect(decodeLanguage(store.records[null]!), AppLanguage.spanish);
      // Una cadena ya traducida (la de Inicio y la de este selector) se ve en español.
      expect(AppStrings.homeRecentlyPlayed, 'Escuchado hace poco');
      expect(find.text('Idioma'), findsOneWidget);
      expect(find.text('Language'), findsNothing);
      // El aviso es una sola frase y ya no habla de traducción en curso.
      expect(
        find.text('Auto sigue el idioma de tu dispositivo.'),
        findsOneWidget,
      );
      expect(find.textContaining('traducción al español'), findsNothing);

      await tester.tap(find.text(AppStrings.settingsLanguageEnglish));
      await tester.pump();
      await tester.pump();

      expect(container.read(languageProvider), AppLanguage.english);
      expect(find.text('Language'), findsOneWidget);
    },
  );

  // Primera apertura: preferencia Automático, `locale: null` como en
  // `MeloraApp`, y el idioma del sistema fijado con
  // `platformDispatcher.localesTestValue`. Así se prueba la resolución real de
  // Flutter contra `supportedAppLocales`, no un atajo.
  Future<String> homeTextWithSystemLocale(
    WidgetTester tester,
    Locale systemLocale,
  ) async {
    tester.platformDispatcher.localesTestValue = <Locale>[systemLocale];
    addTearDown(tester.platformDispatcher.clearLocalesTestValue);
    await tester.pumpWidget(
      MaterialApp(
        supportedLocales: supportedAppLocales,
        localizationsDelegates: GlobalMaterialLocalizations.delegates,
        builder: (BuildContext context, Widget? child) =>
            LocaleScope(child: child!),
        home: Builder(
          builder: (BuildContext context) =>
              Text(AppStrings.homeRecentlyPlayed),
        ),
      ),
    );
    await tester.pump();
    return tester.widget<Text>(find.byType(Text)).data!;
  }

  const String homeInSpanish = 'Escuchado hace poco';
  const String homeInEnglish = 'Recently played';

  testWidgets('sistema en es, en Automático: español', (tester) async {
    expect(
      await homeTextWithSystemLocale(tester, const Locale('es')),
      homeInSpanish,
    );
  });

  testWidgets('sistema en es-MX, en Automático: español', (tester) async {
    expect(
      await homeTextWithSystemLocale(tester, const Locale('es', 'MX')),
      homeInSpanish,
    );
  });

  testWidgets('sistema en un idioma que no está en la lista: inglés', (
    tester,
  ) async {
    expect(
      await homeTextWithSystemLocale(tester, const Locale('fr')),
      homeInEnglish,
    );
  });

  testWidgets('sistema en de-DE: inglés', (tester) async {
    expect(
      await homeTextWithSystemLocale(tester, const Locale('de', 'DE')),
      homeInEnglish,
    );
  });

  testWidgets('sistema en inglés: inglés', (tester) async {
    expect(
      await homeTextWithSystemLocale(tester, const Locale('en', 'US')),
      homeInEnglish,
    );
  });
}
