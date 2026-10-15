// Casillas de Browse de la búsqueda en reposo (M7 C2, D-151.2): solo Rock,
// Metal y Classics (la navegación a la página de género se prueba en
// genre_screen_test.dart).

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/features/search/desktop_search_screen.dart';
import 'package:melora_client/features/search/search_screen.dart';
import 'package:melora_client/state/search_controller.dart';

import '../support/search_screen_fixtures.dart';

Future<void> _pumpIdle(
  WidgetTester tester, {
  required Size size,
  required ThemeData theme,
  required Widget screen,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        searchControllerProvider.overrideWith(
          () => StubSearchController(const SearchState.initial()),
        ),
      ],
      child: MaterialApp(
        theme: theme,
        home: Scaffold(body: screen),
      ),
    ),
  );
  await tester.pump();
}

void _expectOnlyThreeTiles(WidgetTester tester) {
  expect(find.text('Rock'), findsOneWidget);
  expect(find.text('Metal'), findsOneWidget);
  expect(find.text('Classics'), findsOneWidget);
  expect(find.text('Live'), findsNothing);
  expect(find.text('Acoustic'), findsNothing);
  expect(find.text('Your mix'), findsNothing);
  expect(tester.takeException(), isNull);
}

void main() {
  testWidgets('móvil: Browse muestra solo Rock, Metal y Classics', (
    tester,
  ) async {
    await _pumpIdle(
      tester,
      size: const Size(412, 4000),
      theme: MeloraTheme.mobile(),
      screen: const SearchScreen(),
    );
    _expectOnlyThreeTiles(tester);
  });

  testWidgets('escritorio: Browse muestra solo Rock, Metal y Classics', (
    tester,
  ) async {
    await _pumpIdle(
      tester,
      size: const Size(1440, 4000),
      theme: MeloraTheme.desktop(),
      screen: const DesktopSearchScreen(),
    );
    _expectOnlyThreeTiles(tester);
  });
}
