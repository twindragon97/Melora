// Trinquete para ADR-0015 punto 6 y `.claude/rules/code-style.md`: todo color
// vive en `lib/app/theme/`, así que un literal `Color(0x…)` fuera de ahí es
// deuda. F7 (`docs/specifications/m0-visual-rework.md` §7) migró los 55 de
// `desktop_shell.dart`; quedan 108 repartidos por otros 35 ficheros que no
// entraban en el encargo — reescribirlos habría sido una refactorización
// enorme sobre pantallas ya aprobadas por el owner. Esta prueba impide que el
// número vuelva a crecer mientras se pagan esos 108 poco a poco: la línea
// base solo puede bajar, nunca subir.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Número de literales `Color(0x…)` fuera de `lib/app/theme/` el
/// 2026-09-24, al cerrar F7/F8. Solo puede bajar según se vayan migrando los
/// ficheros restantes a tokens de `AppColors`/`AppGradients`.
const int _colorLiteralBaseline = 108;

final RegExp _colorLiteralPattern = RegExp(r'Color\(0x[0-9A-Fa-f]{8}\)');

void main() {
  test('regla dura: los literales de color fuera de lib/app/theme/ no crecen '
      '(línea base $_colorLiteralBaseline)', () {
    final Map<String, int> countByFile = <String, int>{};
    for (final FileSystemEntity entity in Directory(
      'lib',
    ).listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) {
        continue;
      }
      final String normalizedPath = entity.path.replaceAll('\\', '/');
      if (normalizedPath.startsWith('lib/app/theme/')) {
        continue;
      }
      final int matches = _colorLiteralPattern
          .allMatches(entity.readAsStringSync())
          .length;
      if (matches > 0) {
        countByFile[normalizedPath] = matches;
      }
    }

    final int total = countByFile.values.fold(0, (int a, int b) => a + b);

    if (total > _colorLiteralBaseline) {
      final List<MapEntry<String, int>> offenders = countByFile.entries.toList()
        ..sort(
          (MapEntry<String, int> a, MapEntry<String, int> b) =>
              b.value.compareTo(a.value),
        );
      final String breakdown = offenders
          .map((MapEntry<String, int> e) => '  ${e.value}  ${e.key}')
          .join('\n');
      fail(
        'Hay $total literales Color(0x…) fuera de lib/app/theme/ '
        '(línea base: $_colorLiteralBaseline). Migra el exceso a '
        'lib/app/theme/app_colors.dart o app_gradients.dart.\n'
        'Recuento por fichero:\n$breakdown',
      );
    }

    expect(total, lessThanOrEqualTo(_colorLiteralBaseline));
  });
}
