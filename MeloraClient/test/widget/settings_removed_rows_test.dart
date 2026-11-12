// M24b C6a (D-358.5, D-359.2): Settings no ofrece «Download quality»,
// «Minimum quality» ni «Simultaneous downloads». El ajuste real de
// concurrencia es el de la cola de admin (M24c-3).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/features/settings/desktop_settings_screen.dart';
import 'package:melora_client/features/settings/settings_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

const List<String> _removedLabels = <String>[
  'download quality',
  'minimum quality',
  'simultaneous downloads',
];

Future<void> _pump(
  WidgetTester tester,
  Widget screen,
  MeloraShell shell,
) async {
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
}

/// Texto plano de cualquier `Text` (también `Text.rich`) o `RichText`.
bool _plainTextContains(Widget widget, String label) {
  final String? plain = switch (widget) {
    Text(:final String? data, :final InlineSpan? textSpan) =>
      data ?? textSpan?.toPlainText(),
    RichText(:final InlineSpan text) => text.toPlainText(),
    _ => null,
  };
  return (plain ?? '').toLowerCase().contains(label);
}

void _expectNoRemovedRows() {
  // Una fila vecina del mismo grupo debe pintarse: si la pantalla no pintara
  // nada, las ausencias de abajo pasarían igual.
  expect(find.text(AppStrings.settingsStreamingQuality), findsOneWidget);
  for (final String label in _removedLabels) {
    expect(
      find.byWidgetPredicate(
        (Widget widget) => _plainTextContains(widget, label),
      ),
      findsNothing,
      reason: '«$label» ya no existe',
    );
  }
}

void main() {
  testWidgets('Settings móvil no pinta las filas retiradas', (
    WidgetTester tester,
  ) async {
    await _pump(tester, const SettingsScreen(), MeloraShell.mobile);
    _expectNoRemovedRows();
  });

  testWidgets('Settings escritorio no pinta las filas retiradas', (
    WidgetTester tester,
  ) async {
    await _pump(tester, const DesktopSettingsScreen(), MeloraShell.desktop);
    _expectNoRemovedRows();
  });
}
