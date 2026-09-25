// ADR-0016 punto 2: nadie fuera de `lib/data/api/` construye una petición
// HTTP. `lib/data/api/` es el único sitio que puede usar `dio`; fuera de
// ahí, ni `dio`, ni un `HttpClient` de `dart:io`, ni `package:http`.
//
// B2 (revisión M2): la versión anterior de esta prueba solo buscaba la
// cadena `package:dio` fichero a fichero, así que vigilaba la letra, no el
// invariante -- el mismo patrón que ya mordió dos veces en el servidor. Dos
// formas de colarse que esa versión no detectaba:
//
//   1. Un `export 'package:dio/dio.dart';` dentro de `lib/data/api/`
//      (directorio exento) deja que cualquier fichero de `lib/features/...`
//      importe ese reexport y use `Dio` sin que la cadena `package:dio`
//      aparezca fuera del directorio exento.
//   2. Un `HttpClient` de `dart:io` o un `package:http` fuera de
//      `lib/data/api/` construyen una petición sin pasar por `dio` en
//      absoluto, así que la prueba original los dejaba pasar limpiamente.
//
// Cada forma de evasión tiene aquí un caso negativo: contenido sintético que
// la incluye, para demostrar que la comprobación la detecta y no solo que el
// árbol real está limpio hoy.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Cada violación detectada, con el fichero (o el contenido sintético de una
/// prueba) donde apareció.
class _Violation {
  const _Violation(this.path, this.reason);

  final String path;
  final String reason;

  @override
  String toString() => '$path: $reason';
}

final RegExp _dioReexportPattern = RegExp('''export\\s+['"]package:dio''');
final RegExp _httpClientConstructionPattern = RegExp(r'\bHttpClient\s*\(');

const String _dioImportMarker = 'package:dio';
const String _httpPackageMarker = 'package:http';

/// `normalizedPath` ya con `/` en vez de `\`, relativo a `lib/`. Separado de
/// la lectura de disco para poder probarlo con contenido sintético (los
/// casos negativos de abajo) sin crear ficheros de verdad.
List<_Violation> _violationsIn(String normalizedPath, String content) {
  final bool isExemptApiDir = normalizedPath.startsWith('lib/data/api/');

  if (isExemptApiDir) {
    // Dentro del directorio exento, lo único que no vale es convertirlo en
    // una puerta trasera hacia el resto de la app.
    if (_dioReexportPattern.hasMatch(content)) {
      return <_Violation>[
        _Violation(normalizedPath, 'reexporta package:dio'),
      ];
    }
    return const <_Violation>[];
  }

  final List<_Violation> violations = <_Violation>[];
  if (content.contains(_dioImportMarker)) {
    violations.add(_Violation(normalizedPath, 'importa package:dio'));
  }
  if (content.contains(_httpPackageMarker)) {
    violations.add(_Violation(normalizedPath, 'importa package:http'));
  }
  if (_httpClientConstructionPattern.hasMatch(content)) {
    violations.add(
      _Violation(normalizedPath, 'construye un HttpClient de dart:io'),
    );
  }
  return violations;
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
    'regla dura: nadie fuera de lib/data/api/ construye una petición HTTP',
    () {
      expect(_scanLib(), isEmpty);
    },
  );

  group('caso negativo por forma de evasión (demuestra que se detecta)', () {
    test('reexportar package:dio desde lib/data/api/ se detecta', () {
      final List<_Violation> violations = _violationsIn(
        'lib/data/api/leaky_export.dart',
        "export 'package:dio/dio.dart';\n",
      );
      expect(violations, hasLength(1));
      expect(violations.single.reason, contains('reexporta'));
    });

    test(
      'reexportar package:dio con comillas dobles desde lib/data/api/ se '
      'detecta',
      () {
        final List<_Violation> violations = _violationsIn(
          'lib/data/api/leaky_export.dart',
          'export "package:dio/dio.dart";\n',
        );
        expect(violations, hasLength(1));
        expect(violations.single.reason, contains('reexporta'));
      },
    );

    test('importar package:dio fuera de lib/data/api/ se detecta', () {
      final List<_Violation> violations = _violationsIn(
        'lib/features/connect/connect_screen.dart',
        "import 'package:dio/dio.dart';\n",
      );
      expect(violations, hasLength(1));
      expect(violations.single.reason, contains('package:dio'));
    });

    test('importar package:http fuera de lib/data/api/ se detecta', () {
      final List<_Violation> violations = _violationsIn(
        'lib/state/session_controller.dart',
        "import 'package:http/http.dart' as http;\n",
      );
      expect(violations, hasLength(1));
      expect(violations.single.reason, contains('package:http'));
    });

    test(
      'construir un HttpClient de dart:io fuera de lib/data/api/ se detecta',
      () {
        final List<_Violation> violations = _violationsIn(
          'lib/state/session_controller.dart',
          "import 'dart:io';\n\nfinal client = HttpClient();\n",
        );
        expect(violations, hasLength(1));
        expect(violations.single.reason, contains('HttpClient'));
      },
    );

    test(
      'un HttpClient con espacio antes del paréntesis también se detecta '
      '(la regla no depende del formato exacto)',
      () {
        final List<_Violation> violations = _violationsIn(
          'lib/state/session_controller.dart',
          'final client = HttpClient ();\n',
        );
        expect(violations, hasLength(1));
      },
    );
  });

  group('sanidad: no hay falsos positivos', () {
    test('dio dentro de lib/data/api/ sin reexportarlo no viola nada', () {
      expect(
        _violationsIn(
          'lib/data/api/api_client.dart',
          "import 'package:dio/dio.dart';\n\nDio createDio() => Dio();\n",
        ),
        isEmpty,
      );
    });

    test(
      'dart:io fuera de lib/data/api/ para algo que no sea HttpClient no '
      'viola nada (LayoutResolver usa Platform.)',
      () {
        expect(
          _violationsIn(
            'lib/app/layout_resolver.dart',
            "import 'dart:io';\n\nfinal isAndroid = Platform.isAndroid;\n",
          ),
          isEmpty,
        );
      },
    );

    test('mencionar "HttpClient" en un comentario, sin construirlo, no viola nada', () {
      expect(
        _violationsIn(
          'lib/state/session_controller.dart',
          '// Este fichero nunca debe construir un HttpClient directamente.\n',
        ),
        isEmpty,
      );
    });
  });
}
