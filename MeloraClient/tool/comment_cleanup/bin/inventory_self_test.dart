import 'dart:io';

import 'package:comment_cleanup/inventory.dart';

const _source = '''
// D-12 en linea
/// D-12 en doc
/* D-12 en bloque */
final a = foo(/* D-12 medio */ 1);
const b = 'D-12 literal';
const c = 'x \${y} D-12 interpolada \$z';
final D12 = 1;
final M7 = 1;
// 2026-01-02 y docs/x.md y §12.3 y ADR-0041 y P3.1 y R5-A2
''';

int _failures = 0;

void _expect(String name, Object? actual, Object? expected) {
  if (actual == expected) {
    stdout.writeln('ok   $name');
  } else {
    _failures++;
    stdout.writeln('FAIL $name: esperado $expected, obtenido $actual');
  }
}

Map<int, String> _placesByLine(String pattern) {
  final result = <int, String>{};
  for (final o in findReferences(_source)) {
    if (o.pattern == pattern) result[o.line] = o.place.name;
  }
  return result;
}

void main() {
  final decisions = _placesByLine('DECISION');
  _expect('// comentario', decisions[1], 'comentario');
  _expect('/// doc', decisions[2], 'doc');
  _expect('/* */ bloque', decisions[3], 'comentario');
  _expect('/* */ en mitad de linea', decisions[4], 'comentario');
  _expect('literal', decisions[5], 'literal');
  _expect('interpolacion (parte de cadena)', decisions[6], 'literal');
  final milestones = findReferences(
    _source,
  ).where((o) => o.pattern == 'MILESTONE').map((o) => o.place.name).toList();
  _expect('identificador M7', milestones.join(','), 'identificador');
  final last = findReferences(_source).where((o) => o.line == 9);
  _expect(
    'patrones de la ultima linea',
    (last.map((o) => o.pattern).toSet().toList()..sort()).join(','),
    'ADR,DOCS,FECHA,HALLAZGO,PIEZA,SECCION',
  );
  final column = findReferences(
    _source,
  ).firstWhere((o) => o.line == 4 && o.pattern == 'DECISION');
  _expect('columna', column.column, 18);
  if (_failures > 0) exit(1);
}
