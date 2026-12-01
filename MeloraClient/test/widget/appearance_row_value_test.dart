// M30 B1: la fila «Appearance» de Perfil (móvil) y de Ajustes (escritorio)
// muestra el tema activo, no un «Dark» fijo.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/profile/profile_screen.dart';
import 'package:melora_client/features/settings/desktop_settings_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/preferences_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

class _MemoryStore extends PreferencesStore {
  @override
  Future<String?> read(String? userId) async => null;

  @override
  Future<void> write(String? userId, String json) async {}
}

Future<void> _expectRowFollowsMode(
  WidgetTester tester,
  MeloraShell shell,
  Widget screen,
) async {
  addTearDown(() => AppColors.activate(AppPalette.dark));
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 4000)
      : const Size(1400, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        preferencesStoreProvider.overrideWithValue(_MemoryStore()),
      ],
      child: MaterialApp(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        home: Scaffold(body: screen),
      ),
    ),
  );
  await tester.pump();
  final ProviderContainer container = ProviderScope.containerOf(
    tester.element(find.byType(MaterialApp)),
  );

  expect(find.text(AppStrings.appearanceThemeSystem), findsOneWidget);

  for (final (AppThemeMode mode, String label) in <(AppThemeMode, String)>[
    (AppThemeMode.light, AppStrings.appearanceThemeLight),
    (AppThemeMode.system, AppStrings.appearanceThemeSystem),
    (AppThemeMode.dark, AppStrings.appearanceThemeDark),
  ]) {
    container.read(preferencesControllerProvider.notifier).setThemeMode(mode);
    await tester.pump();
    expect(find.text(label), findsOneWidget, reason: 'modo $mode');
  }
}

void main() {
  testWidgets('Perfil móvil: la fila Appearance dice el tema activo', (
    WidgetTester tester,
  ) async {
    await _expectRowFollowsMode(
      tester,
      MeloraShell.mobile,
      const ProfileScreen(),
    );
  });

  testWidgets('Ajustes escritorio: la fila Appearance dice el tema activo', (
    WidgetTester tester,
  ) async {
    await _expectRowFollowsMode(
      tester,
      MeloraShell.desktop,
      const DesktopSettingsScreen(),
    );
  });
}
