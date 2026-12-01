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

// M30 B7: lo mismo para el negro con alfa (`Color(0xF2000000)`, `0xE6000000`):
// una sombra negra escrita a mano se ve sucia sobre fondo claro y el diseño la
// cambia por tinta azul (`--sh90`, `--sh95`). Debe salir de un token de sombra.
// No cubre `Colors.black.withValues(...)`: el único uso, la banda del shimmer,
// elige negro o blanco por luminancia del fondo y no es una sombra.
final RegExp _blackWithAlphaLiteral = RegExp(
  r'Color\(\s*0x(?![Ff][Ff])[0-9A-Fa-f]{2}000000\s*\)',
);

void main() {
  test('ningún negro con alfa Color(0xNN000000) fuera de lib/app/theme/', () {
    final List<String> offenders = <String>[];
    for (final FileSystemEntity entity in Directory(
      'lib',
    ).listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) {
        continue;
      }
      final String path = entity.path.replaceAll('\\', '/');
      if (path.startsWith('lib/app/theme/')) {
        continue;
      }
      final List<String> lines = entity.readAsLinesSync();
      for (int index = 0; index < lines.length; index++) {
        if (_blackWithAlphaLiteral.hasMatch(lines[index])) {
          offenders.add('$path:${index + 1}  ${lines[index].trim()}');
        }
      }
    }

    expect(
      offenders,
      isEmpty,
      reason:
          'Sombra negra escrita a mano: se ve sucia en el tema claro. Usa '
          'AppColors.elevationShadow, modalShadow o heavyShadow.',
    );
  });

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
