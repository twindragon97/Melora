// M30 B6: un color opaco escrito a mano (`Color(0xFF…)`) fuera de
// `lib/app/theme/` no cambia con el tema claro. Las piezas anteriores fueron
// cazando blancos y luego oscuros por clases sucesivas; esta prueba cierra el
// agujero para siempre. A diferencia de `color_literals_test.dart` (línea base
// de todos los literales), aquí el tope es cero y sólo vale una excepción
// justificada y explícita.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Rutas (con `/`) que pueden llevar un literal opaco, y por qué. Vacía: ningún
/// color opaco debería escribirse fuera de la paleta.
const Set<String> _justifiedExceptions = <String>{};

final RegExp _opaqueColorLiteral = RegExp(
  r'Color\(\s*0x[Ff][Ff][0-9A-Fa-f]{6}\s*\)',
);

void main() {
  test('ningún literal Color(0xFF…) opaco fuera de lib/app/theme/', () {
    final List<String> offenders = <String>[];
    for (final FileSystemEntity entity in Directory(
      'lib',
    ).listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) {
        continue;
      }
      final String path = entity.path.replaceAll('\\', '/');
      if (path.startsWith('lib/app/theme/') ||
          _justifiedExceptions.contains(path)) {
        continue;
      }
      final List<String> lines = entity.readAsLinesSync();
      for (int index = 0; index < lines.length; index++) {
        if (_opaqueColorLiteral.hasMatch(lines[index])) {
          offenders.add('$path:${index + 1}  ${lines[index].trim()}');
        }
      }
    }

    expect(
      offenders,
      isEmpty,
      reason:
          'Color opaco escrito a mano: no cambia con el tema claro. Usa un '
          'token de AppColors (o añádelo a AppPalette con su valor claro).',
    );
  });
}
