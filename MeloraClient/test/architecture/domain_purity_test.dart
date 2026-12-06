// `lib/domain/` es Dart puro: no importa HTTP, estado, interfaz ni Flutter.
// Caso que la motivó: `track_list.dart` importaba `data/api/bulk_downloads_
// repository.dart` solo por `BulkSource`, y con ello arrastraba `dio` y
// Riverpod al dominio. Nada más vigilaba la regla.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

final RegExp _importPattern = RegExp(
  r'''^\s*(?:import|export)\s+['"]([^'"]+)['"]''',
  multiLine: true,
);

const List<String> _forbiddenFragments = <String>[
  'data/',
  'state/',
  'features/',
  'ui/',
  'package:dio',
  'package:flutter_riverpod',
  'package:flutter/',
];

/// Rutas prohibidas que importa [source], dadas tal como se escriben.
List<String> forbiddenImports(String source) => <String>[
  for (final RegExpMatch match in _importPattern.allMatches(source))
    if (_forbiddenFragments.any(match.group(1)!.contains)) match.group(1)!,
];

void main() {
  test('ningun fichero de lib/domain importa data, state, features, ui, '
      'dio, riverpod ni flutter', () {
    final List<File> files = Directory('lib/domain')
        .listSync(recursive: true)
        .whereType<File>()
        .where((File file) => file.path.endsWith('.dart'))
        .toList();
    expect(files, isNotEmpty);

    final Map<String, List<String>> violations = <String, List<String>>{};
    for (final File file in files) {
      final List<String> found = forbiddenImports(file.readAsStringSync());
      if (found.isNotEmpty) {
        violations[file.path] = found;
      }
    }

    expect(violations, isEmpty, reason: 'domain/ debe ser Dart puro');
  });

  test('el detector ve un import de data/ y uno de dio', () {
    expect(
      forbiddenImports(
        "import '../data/api/bulk_downloads_repository.dart' show BulkSource;\n"
        "import 'package:dio/dio.dart';\n"
        "import 'track.dart';\n",
      ),
      hasLength(2),
    );
  });
}
