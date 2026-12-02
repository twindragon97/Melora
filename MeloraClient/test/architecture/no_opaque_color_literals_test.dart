// M30 B6: un color opaco escrito a mano (`Color(0xFF…)`) fuera de
// `lib/app/theme/` no cambia con el tema claro. Las piezas anteriores fueron
// cazando blancos y luego oscuros por clases sucesivas; esta prueba cierra el
// agujero para siempre. A diferencia de `color_literals_test.dart` (línea base
// de todos los literales), aquí el tope es cero y sólo vale una excepción
// justificada y explícita.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';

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

// M30 B8: lo mismo para el blanco translúcido (`Color(0x1AFFFFFF)`). Sobre una
// superficie del tema es una veladura y debe salir de `AppColors.veil(alpha)`,
// que es tinta oscura en el tema claro; un blanco fijo al 10 % sobre un fondo
// claro es casi invisible. Un arreglo anterior dejó un color fijo en una
// cabecera sin que ninguna prueba lo viera, porque no era opaco ni negro puro.
final RegExp _whiteWithAlphaLiteral = RegExp(
  r'Color\(\s*0x(?![Ff][Ff])[0-9A-Fa-f]{2}[Ff]{6}\s*\)',
);

/// Ruta -> número de blancos translúcidos fijos permitidos, y por qué. Se cuenta
/// por fichero y no por línea para que añadir código encima no rompa la prueba;
/// añadir un blanco nuevo en esos ficheros sí la rompe.
const Map<String, int> _justifiedTranslucentWhites = <String, int>{
  // Texto y velo del reflejo sobre la portada de un álbum: fijos en los dos temas.
  'lib/ui/mix_card.dart': 2,
  // Velo de hover sobre un CTA con degradado de marca (ctaCyan) y texto blanco.
  'lib/features/detail/detail_desktop.dart': 1,
  'lib/features/home/desktop_home_screen.dart': 2,
  'lib/features/downloads/desktop_downloads_screen.dart': 2,
  // Velo de hover sobre un degradado de portada (genre tile) con texto blanco.
  'lib/features/search/desktop_search_screen.dart': 1,
  // Velo de hover sobre píldoras de acción de color saturado (degradado de
  // marca, error o violeta) con texto blanco.
  'lib/ui/track_table_row.dart': 1,
};

void main() {
  test('veil(0x1A) en el tema oscuro es exactamente 0x1AFFFFFF', () {
    AppColors.activate(AppPalette.dark);
    expect(AppColors.veil(0x1A).toARGB32(), 0x1AFFFFFF);
  });

  test('blancos translúcidos fijos sólo donde hay degradado o portada debajo', () {
    final Map<String, List<String>> found = <String, List<String>>{};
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
        if (_whiteWithAlphaLiteral.hasMatch(lines[index])) {
          found
              .putIfAbsent(path, () => <String>[])
              .add('$path:${index + 1}  ${lines[index].trim()}');
        }
      }
    }

    final List<String> offenders = <String>[];
    found.forEach((String path, List<String> sites) {
      if (sites.length != (_justifiedTranslucentWhites[path] ?? 0)) {
        offenders.addAll(sites);
      }
    });
    for (final MapEntry<String, int> entry
        in _justifiedTranslucentWhites.entries) {
      if (!found.containsKey(entry.key)) {
        offenders.add('${entry.key}: excepción obsoleta, ya no hay literales');
      }
    }

    expect(
      offenders,
      isEmpty,
      reason:
          'Blanco translúcido escrito a mano: sobre una superficie del tema '
          'usa AppColors.veil(alpha). Sólo es válido fijo sobre portadas o '
          'degradados de marca (lista _justifiedTranslucentWhites).',
    );
  });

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
