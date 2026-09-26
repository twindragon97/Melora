// ADR-0017 punto 3: nadie fuera de `lib/data/auth/` toca el almacenamiento
// seguro del sistema. `lib/data/auth/` es el único directorio que puede usar
// `flutter_secure_storage`; fuera de ahí, ni el paquete ni un reexporte que
// lo cuele por otra puerta.
//
// Mismo patrón que `dio_confinement_test.dart` (B2, revisión M2): una
// comprobación que solo buscara la cadena `package:flutter_secure_storage`
// fichero a fichero vigilaría la letra, no el invariante. La forma de
// colarse que ese patrón no detectaría es un
// `export 'package:flutter_secure_storage/flutter_secure_storage.dart';`
// dentro del directorio exento, que dejaría a cualquier fichero de
// `lib/state/...` importar `FlutterSecureStorage` sin que la cadena del
// paquete apareciera fuera de `lib/data/auth/`. Tiene su caso negativo
// abajo, igual que el de `dio`.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

class _Violation {
  const _Violation(this.path, this.reason);

  final String path;
  final String reason;

  @override
  String toString() => '$path: $reason';
}

final RegExp _reexportPattern = RegExp(
  '''export\\s+['"]package:flutter_secure_storage''',
);
const String _importMarker = 'package:flutter_secure_storage';

List<_Violation> _violationsIn(String normalizedPath, String content) {
  final bool isExemptAuthDir = normalizedPath.startsWith('lib/data/auth/');

  if (isExemptAuthDir) {
    if (_reexportPattern.hasMatch(content)) {
      return <_Violation>[
        _Violation(normalizedPath, 'reexporta package:flutter_secure_storage'),
      ];
    }
    return const <_Violation>[];
  }

  if (content.contains(_importMarker)) {
    return <_Violation>[
      _Violation(normalizedPath, 'importa package:flutter_secure_storage'),
    ];
  }
  return const <_Violation>[];
}

List<_Violation> _scanLib() {
  final List<_Violation> violations = <_Violation>[];
  for (final FileSystemEntity entity in Directory(
    'lib',
  ).listSync(recursive: true)) {
    if (entity is! File || !entity.path.endsWith('.dart')) {
      continue;
    }
    final String normalizedPath = entity.path.replaceAll('\\', '/');
    violations.addAll(
      _violationsIn(normalizedPath, entity.readAsStringSync()),
    );
  }
  return violations;
}

void main() {
  test(
    'regla dura: nadie fuera de lib/data/auth/ toca el almacén seguro',
    () {
      expect(_scanLib(), isEmpty);
    },
  );

  group('caso negativo por forma de evasión (demuestra que se detecta)', () {
    test('reexportar el paquete desde lib/data/auth/ se detecta', () {
      final List<_Violation> violations = _violationsIn(
        'lib/data/auth/leaky_export.dart',
        "export 'package:flutter_secure_storage/flutter_secure_storage.dart';\n",
      );
      expect(violations, hasLength(1));
      expect(violations.single.reason, contains('reexporta'));
    });

    test('importar el paquete fuera de lib/data/auth/ se detecta', () {
      final List<_Violation> violations = _violationsIn(
        'lib/state/session_controller.dart',
        "import 'package:flutter_secure_storage/flutter_secure_storage.dart';\n",
      );
      expect(violations, hasLength(1));
      expect(
        violations.single.reason,
        contains('package:flutter_secure_storage'),
      );
    });
  });

  group('sanidad: no hay falsos positivos', () {
    test(
      'flutter_secure_storage dentro de lib/data/auth/ sin reexportarlo no '
      'viola nada',
      () {
        expect(
          _violationsIn(
            'lib/data/auth/token_store.dart',
            "import 'package:flutter_secure_storage/flutter_secure_storage.dart';\n",
          ),
          isEmpty,
        );
      },
    );

    test(
      'mencionar el paquete en un comentario fuera del directorio exento no '
      'viola nada (no es un import ni un export)',
      () {
        expect(
          _violationsIn(
            'lib/state/session_controller.dart',
            '// TokenStore usa flutter_secure_storage internamente.\n',
          ),
          isEmpty,
        );
      },
    );
  });
}
