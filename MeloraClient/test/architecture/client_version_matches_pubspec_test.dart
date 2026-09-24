// `kMeloraClientVersion` (`lib/data/api/client_version.dart`) viaja en
// `X-Melora-Client` y se compara contra `minimum_client_version` en el
// handshake (ADR-0011 §1). No se lee `pubspec.yaml` en tiempo de ejecución
// para evitar una dependencia nueva solo para esto, así que esta prueba es
// lo único que impide que las dos versiones se separen en silencio.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/client_version.dart';

void main() {
  test('kMeloraClientVersion coincide con la parte SemVer de pubspec.yaml', () {
    final String pubspec = File('pubspec.yaml').readAsStringSync();
    final RegExpMatch? match = RegExp(
      r'^version:\s*(\d+\.\d+\.\d+)',
      multiLine: true,
    ).firstMatch(pubspec);

    expect(
      match,
      isNotNull,
      reason:
          'No se encontró una línea `version:` con forma SemVer en '
          'pubspec.yaml',
    );
    expect(kMeloraClientVersion, match!.group(1));
  });
}
