import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/nav_icon.dart';

void main() {
  testWidgets('cada icono se pinta activo e inactivo a 22 px', (
    WidgetTester tester,
  ) async {
    for (final NavGlyph glyph in NavGlyph.values) {
      for (final bool selected in <bool>[false, true]) {
        await tester.pumpWidget(
          Center(
            child: NavIcon(glyph: glyph, selected: selected),
          ),
        );
        expect(tester.takeException(), isNull);
        expect(tester.getSize(find.byType(NavIcon)), const Size.square(22));
      }
    }
  });
}
