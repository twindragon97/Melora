// ADR-0016 punto 2: `dio` es un detalle de `lib/data/api/`. Nadie más lo
// importa ni construye una petición con él, igual que
// `test/navigation/layout_resolver_test.dart` vigila que solo
// `LayoutResolver` consulte `Platform.`.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

void main() {
  test('regla dura: package:dio solo aparece en lib/data/api/', () {
    final List<String> offenders = <String>[];
    for (final FileSystemEntity entity in Directory(
      'lib',
    ).listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) {
        continue;
      }
      final String normalizedPath = entity.path.replaceAll('\\', '/');
      if (normalizedPath.startsWith('lib/data/api/')) {
        continue;
      }
      if (entity.readAsStringSync().contains('package:dio')) {
        offenders.add(normalizedPath);
      }
    }
    expect(offenders, isEmpty);
  });
}
