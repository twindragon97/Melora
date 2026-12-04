import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/native_licenses.dart';

void main() {
  setUp(LicenseRegistry.reset);
  tearDown(LicenseRegistry.reset);

  testWidgets('en Windows la página de licencias incluye libmpv y FFmpeg', (
    WidgetTester tester,
  ) async {
    registerNativeLicenses(platformName: 'windows');

    await tester.pumpWidget(const MaterialApp(home: LicensePage()));
    await tester.pumpAndSettle();

    expect(find.text('libmpv'), findsOneWidget);
    expect(find.text('FFmpeg'), findsOneWidget);
  });

  testWidgets('en Android la página de licencias no incluye libmpv ni FFmpeg', (
    WidgetTester tester,
  ) async {
    registerNativeLicenses(platformName: 'android');

    await tester.pumpWidget(const MaterialApp(home: LicensePage()));
    await tester.pumpAndSettle();

    expect(find.text('libmpv'), findsNothing);
    expect(find.text('FFmpeg'), findsNothing);
  });
}
