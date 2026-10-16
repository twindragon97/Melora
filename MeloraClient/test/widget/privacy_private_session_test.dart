// Privacy (D-171): "Private session" sustituye a "Keep listening history" y
// "Clear my history" desaparece. El interruptor gobierna el controlador local
// de sesión privada (C2).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/features/settings/settings_screen.dart';
import 'package:melora_client/state/private_session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

ProviderContainer _container() {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
    ],
  );
  addTearDown(container.dispose);
  return container;
}

Future<void> _openPrivacy(
  WidgetTester tester,
  ProviderContainer container,
) async {
  tester.view.physicalSize = const Size(412, 915);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: const SettingsSectionScreen(section: 'privacy'),
      ),
    ),
  );
  await tester.pump();
}

PrivateSessionController _session(ProviderContainer container) =>
    container.read(privateSessionControllerProvider.notifier);

void main() {
  testWidgets('no hay "Keep listening history" ni "Clear my history"', (
    WidgetTester tester,
  ) async {
    await _openPrivacy(tester, _container());

    expect(find.text('Keep listening history'), findsNothing);
    expect(find.text('Clear my history'), findsNothing);
    expect(find.text(AppStrings.privacyPrivateSession), findsOneWidget);
    expect(find.text(AppStrings.privacyPrivateSessionOffSub), findsOneWidget);
  });

  testWidgets('el interruptor activa y desactiva la sesión privada', (
    WidgetTester tester,
  ) async {
    final ProviderContainer container = _container();
    await _openPrivacy(tester, container);
    expect(_session(container).isActive, isFalse);

    await tester.tap(find.text(AppStrings.privacyPrivateSession));
    await tester.pump();
    expect(_session(container).isActive, isTrue);
    expect(find.text(AppStrings.privacyPrivateSessionOffSub), findsNothing);
    expect(find.textContaining('Ends at '), findsOneWidget);

    await tester.tap(find.text(AppStrings.privacyPrivateSession));
    await tester.pump();
    expect(_session(container).isActive, isFalse);
    expect(find.text(AppStrings.privacyPrivateSessionOffSub), findsOneWidget);
  });

  testWidgets(
    'con la sesión activa, al volver a abrir la vista sigue activada',
    (WidgetTester tester) async {
      final ProviderContainer container = _container();
      _session(container).activate();

      await _openPrivacy(tester, container);

      expect(find.textContaining('Ends at '), findsOneWidget);
      expect(find.text(AppStrings.privacyPrivateSessionOffSub), findsNothing);

      // El temporizador de 6 h no puede quedar pendiente al acabar el test.
      _session(container).deactivate();
    },
  );
}
