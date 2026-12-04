import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/native_licenses.dart';

void main() {
  testWidgets('la página de licencias incluye libmpv y FFmpeg', (
    WidgetTester tester,
  ) async {
    registerNativeLicenses();

    await tester.pumpWidget(const MaterialApp(home: LicensePage()));
    await tester.pumpAndSettle();

    expect(find.text('libmpv'), findsOneWidget);
    expect(find.text('FFmpeg'), findsOneWidget);
  });
}
