// Casillas de Browse de la búsqueda en reposo (M7 C2, D-151.2): solo Rock,
// Metal y Classics (la navegación a la página de género se prueba en
// genre_screen_test.dart).

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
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

/// M30 B9: el título de la baldosa va sobre el degradado de marca, así que su
/// color es `onAccent` y no el `textPrimary` que `mixTitle` lleva dentro.
Color? _tileTitleColor(WidgetTester tester) =>
    tester.widget<Text>(find.text('Rock')).style?.color;

void main() {
  tearDown(() => AppColors.activate(AppPalette.dark));

  for (final AppPalette palette in <AppPalette>[
    AppPalette.light,
    AppPalette.dark,
  ]) {
    final String name = palette == AppPalette.light ? 'claro' : 'oscuro';
    testWidgets('móvil, $name: el título de la baldosa usa onAccent', (
      tester,
    ) async {
      AppColors.activate(palette);
      await _pumpIdle(
        tester,
        size: const Size(412, 4000),
        theme: MeloraTheme.mobile(),
        screen: const SearchScreen(),
      );
      expect(_tileTitleColor(tester), palette.onAccent);
    });

    testWidgets('escritorio, $name: el título de la baldosa usa onAccent', (
      tester,
    ) async {
      AppColors.activate(palette);
      await _pumpIdle(
        tester,
        size: const Size(1440, 4000),
        theme: MeloraTheme.desktop(),
        screen: const DesktopSearchScreen(),
      );
      expect(_tileTitleColor(tester), palette.onAccent);
    });
  }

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
