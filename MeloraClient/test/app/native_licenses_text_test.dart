import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/native_licenses.dart';

// Fichero aparte del de la página de licencias: ambos leen los mismos assets
// con rootBundle, cuya caché no se comparte bien entre el reloj de prueba y la
// E/S real, y la segunda lectura dentro del mismo fichero no termina.

/// Texto completo registrado para cada paquete, tal como lo recibe la
/// página de licencias.
Future<Map<String, String>> _registeredTextByPackage() async {
  final Map<String, StringBuffer> buffers = <String, StringBuffer>{};
  await for (final LicenseEntry entry in LicenseRegistry.licenses) {
    for (final String package in entry.packages) {
      final StringBuffer buffer = buffers.putIfAbsent(
        package,
        StringBuffer.new,
      );
      for (final LicenseParagraph paragraph in entry.paragraphs) {
        buffer.writeln(paragraph.text);
      }
    }
  }
  return buffers.map(
    (String package, StringBuffer text) =>
        MapEntry<String, String>(package, text.toString()),
  );
}

void main() {
  setUp(LicenseRegistry.reset);
  tearDown(LicenseRegistry.reset);

  testWidgets('en Windows cada paquete lleva el texto de sus licencias', (
    WidgetTester tester,
  ) async {
    registerNativeLicenses(platformName: 'windows');

    final Map<String, String> textByPackage = (await tester.runAsync(
      _registeredTextByPackage,
    ))!;
    final String libmpv = textByPackage['libmpv']!;
    final String ffmpeg = textByPackage['FFmpeg']!;

    expect(libmpv, contains('mpv v0.36.0-403-g652a1dd907'));
    expect(libmpv, contains('Version 2.1, February 1999'));
    expect(libmpv, isNot(contains('Version 3, 29 June 2007')));

    expect(ffmpeg, contains('FFmpeg n6.0'));
    expect(ffmpeg, contains('GNU LESSER GENERAL PUBLIC LICENSE'));
    expect(ffmpeg, contains('Version 3, 29 June 2007'));
    expect(ffmpeg, contains('GNU GENERAL PUBLIC LICENSE'));
    expect(ffmpeg, contains('Use with the GNU Affero General Public License'));
    expect(ffmpeg, isNot(contains('Version 2.1, February 1999')));
  });

  testWidgets('en Android no se registra ninguna licencia nativa', (
    WidgetTester tester,
  ) async {
    registerNativeLicenses(platformName: 'android');

    final Map<String, String> textByPackage = (await tester.runAsync(
      _registeredTextByPackage,
    ))!;

    expect(textByPackage, isNot(contains('libmpv')));
    expect(textByPackage, isNot(contains('FFmpeg')));
  });
}
