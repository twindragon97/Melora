import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/features/settings/settings_screen.dart';

/// Los títulos de grupo pueden pintarse en mayúsculas: se compara sin
/// distinguirlas.
Finder _textIgnoringCase(String text) => find.byWidgetPredicate(
  (Widget widget) =>
      widget is Text && (widget.data ?? '').toLowerCase() == text.toLowerCase(),
);

void main() {
  testWidgets('el panel de demo ya no ofrece forzar el estado de Last.fm '
      '(M21 DM-6)', (WidgetTester tester) async {
    await tester.pumpWidget(
      const ProviderScope(
        child: MaterialApp(home: Scaffold(body: DemoStatesScreen())),
      ),
    );
    await tester.pump();

    expect(_textIgnoringCase('Force Home state'), findsOneWidget);
    expect(_textIgnoringCase('Force Last.fm state'), findsNothing);
  });
}
