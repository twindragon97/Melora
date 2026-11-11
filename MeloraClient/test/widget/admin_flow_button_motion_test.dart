// M24c-6 R14c: `AdminFlowButton` en vuelo no deja una rueda indeterminada
// girando con disableAnimations ni con reduceMotion (ui-feedback-guide §3).
library;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/features/admin/admin_invite_create.dart';

Widget _button({required bool disableAnimations}) {
  return MaterialApp(
    home: MediaQuery(
      data: MediaQueryData(disableAnimations: disableAnimations),
      child: Scaffold(
        body: AdminFlowButton(
          label: 'Retrying…',
          isDesktop: false,
          isBusy: true,
          onPressed: () {},
        ),
      ),
    ),
  );
}

void main() {
  testWidgets('en vuelo, sin ajustes de accesibilidad, gira', (tester) async {
    await tester.pumpWidget(_button(disableAnimations: false));
    expect(find.byType(CircularProgressIndicator), findsOneWidget);
    expect(find.text('Retrying…'), findsOneWidget);
  });

  testWidgets('con disableAnimations no hay rueda y queda el texto', (
    tester,
  ) async {
    await tester.pumpWidget(_button(disableAnimations: true));
    expect(find.byType(CircularProgressIndicator), findsNothing);
    expect(find.text('Retrying…'), findsOneWidget);
  });

  testWidgets('con reduceMotion no hay rueda y queda el texto', (tester) async {
    tester.platformDispatcher.accessibilityFeaturesTestValue =
        const FakeAccessibilityFeatures(reduceMotion: true);
    addTearDown(tester.platformDispatcher.clearAccessibilityFeaturesTestValue);
    await tester.pumpWidget(_button(disableAnimations: false));
    expect(find.byType(CircularProgressIndicator), findsNothing);
    expect(find.text('Retrying…'), findsOneWidget);
  });
}
