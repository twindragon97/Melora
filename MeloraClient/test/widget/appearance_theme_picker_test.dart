// M30 A2c: el selector de tema de Ajustes → Apariencia cambia el modo, lo
// guarda y se ve en el propio control.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/settings/settings_screen.dart';
import 'package:melora_client/state/preferences_controller.dart';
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

void main() {
  testWidgets('el selector cambia el modo, lo guarda y marca la opción', (
    tester,
  ) async {
    addTearDown(() => AppColors.activate(AppPalette.dark));
    final _MemoryStore store = _MemoryStore();
    final ProviderContainer container = ProviderContainer(
      overrides: [preferencesStoreProvider.overrideWithValue(store)],
    );
    addTearDown(container.dispose);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: const Scaffold(
            body: SettingsSectionScreen(section: 'appearance'),
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump();

    expect(container.read(themeModeProvider), defaultThemeMode);
    expect(find.text(AppStrings.appearanceThemeLight), findsOneWidget);
    // «Auto» también es una opción del selector de idioma; el de tema va antes.
    expect(find.text(AppStrings.appearanceThemeSystem), findsNWidgets(2));

    await tester.tap(find.text(AppStrings.appearanceThemeLight));
    await tester.pump();

    expect(container.read(themeModeProvider), AppThemeMode.light);
    expect(decodeThemeMode(store.records[null]!), AppThemeMode.light);

    await tester.tap(find.text(AppStrings.appearanceThemeSystem).first);
    await tester.pump();

    expect(container.read(themeModeProvider), AppThemeMode.system);
    expect(decodeThemeMode(store.records[null]!), AppThemeMode.system);
  });
}
