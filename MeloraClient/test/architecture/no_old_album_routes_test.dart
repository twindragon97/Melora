// Vista única de álbum: las rutas y pantallas antiguas (`/catalog/album/…`,
// `/external/album/…`, `CatalogAlbumScreen`, `ExternalAlbumScreen`) ya no
// existen. Esta guarda impide que reaparezcan en `lib/`.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

const List<String> _retired = <String>[
  '/catalog/album/',
  '/external/album/',
  'catalogAlbum(',
  // Sin el prefijo chocaría con los constructores legítimos
  // `PlaybackContext.externalAlbum(` y similares.
  'Routes.externalAlbum(',
  'CatalogAlbumScreen',
  'ExternalAlbumScreen',
];

void main() {
  test('lib/ no menciona rutas ni pantallas de álbum retiradas', () {
    final List<String> offences = <String>[];
    for (final FileSystemEntity entity in Directory(
      'lib',
    ).listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) {
        continue;
      }
      final String source = entity.readAsStringSync();
      for (final String token in _retired) {
        if (source.contains(token)) {
          offences.add('${entity.path}: $token');
        }
      }
    }
    expect(offences, isEmpty);
  });
}
