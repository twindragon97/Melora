// `lib/data/` no depende de `lib/state/`, `lib/features/` ni `lib/ui/`: la
// dependencia va de arriba abajo. Caso que la motivó: `artwork_tickets.dart` importaba
// `state/artwork_store.dart` y nada lo vigilaba.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

final RegExp _importPattern = RegExp(
  r'''^\s*(?:import|export)\s+['"]([^'"]+)['"]''',
  multiLine: true,
);

const List<String> _forbiddenFragments = <String>[
  'state/',
  'features/',
  'ui/',
];

/// Rutas prohibidas que importa [source], dadas tal como se escriben.
List<String> forbiddenDataImports(String source) => <String>[
  for (final RegExpMatch match in _importPattern.allMatches(source))
    if (_forbiddenFragments.any(match.group(1)!.contains)) match.group(1)!,
];

void main() {
  test('ningun fichero de lib/data importa state, features ni ui', () {
    final List<File> files = Directory('lib/data')
        .listSync(recursive: true)
        .whereType<File>()
        .where((File file) => file.path.endsWith('.dart'))
        .toList();
    expect(files, isNotEmpty);

    final Map<String, List<String>> violations = <String, List<String>>{};
    for (final File file in files) {
      final List<String> found = forbiddenDataImports(file.readAsStringSync());
      if (found.isNotEmpty) {
        violations[file.path] = found;
      }
    }

    expect(violations, isEmpty, reason: 'data/ no puede depender de state/');
  });

  test('el detector ve un import de state/', () {
    expect(
      forbiddenDataImports(
        "import '../../state/artwork_store.dart';\n"
        "import '../../domain/server_artwork.dart';\n",
      ),
      hasLength(1),
    );
  });
}
