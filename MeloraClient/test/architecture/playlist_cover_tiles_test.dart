// M28 (W-C3): la portada de una playlist es un mosaico. El degradado de
// `coverGradientForList(id)` sigue existiendo, pero sólo como relleno del caso
// vacío de `PlaylistCover`; por eso cada llamada tiene que vivir en una lista
// de argumentos que también pase `tiles:` o `coverTiles:`. Un sitio nuevo (o
// uno existente que olvide pasarlas) volvería a pintar el degradado a secas.
//
// Límites conocidos (lee el fuente como texto): no salta cadenas ni comentarios
// al contar paréntesis, y acepta cualquier `tiles:` de la misma lista de
// argumentos aunque sea de un widget anidado.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

const String _call = 'coverGradientForList(';

/// Sitios de playlist medidos en M28, sin contar los mixes. Si la cuenta baja
/// de aquí la prueba ya no mira lo que creía mirar: un renombrado o un
/// traslado fuera de `lib/features` la dejaría en verde sin comprobar nada.
const int _minPlaylistCalls = 10;

/// Los mixes no son playlists y no tienen mosaico (spec M28 §4.3, «Fuera»):
/// su portada es el degradado del mix. Se reconocen por el argumento.
const List<String> _mixExceptions = <String>[
  'coverGradientForList(mix.id)',
];

/// Posición del `(` que abre la lista de argumentos que contiene a [from].
int _enclosingOpen(String source, int from) {
  int depth = 0;
  for (int i = from - 1; i >= 0; i--) {
    final String char = source[i];
    if (char == ')') {
      depth++;
    } else if (char == '(') {
      if (depth == 0) {
        return i;
      }
      depth--;
    }
  }
  return -1;
}

int _matchingClose(String source, int open) {
  int depth = 0;
  for (int i = open; i < source.length; i++) {
    final String char = source[i];
    if (char == '(') {
      depth++;
    } else if (char == ')') {
      depth--;
      if (depth == 0) {
        return i;
      }
    }
  }
  return source.length;
}

void main() {
  test('cada coverGradientForList de lib/features viaja con las teselas', () {
    final List<String> offences = <String>[];
    int checked = 0;
    for (final FileSystemEntity entity in Directory(
      'lib/features',
    ).listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) {
        continue;
      }
      final String source = entity.readAsStringSync();
      int index = source.indexOf(_call);
      while (index != -1) {
        final bool isMix = _mixExceptions.any(
          (String exception) => source.startsWith(exception, index),
        );
        if (!isMix) {
          checked++;
          final int open = _enclosingOpen(source, index);
          final String arguments = open == -1
              ? ''
              : source.substring(open, _matchingClose(source, open));
          if (!arguments.contains('tiles:') &&
              !arguments.contains('coverTiles:')) {
            final int line = '\n'.allMatches(source.substring(0, index)).length + 1;
            offences.add(
              '${entity.path}:$line: coverGradientForList sin tiles:/coverTiles:',
            );
          }
        }
        index = source.indexOf(_call, index + _call.length);
      }
    }
    expect(checked, greaterThanOrEqualTo(_minPlaylistCalls));
    expect(offences, isEmpty);
  });
}
