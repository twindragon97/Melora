// ADR-0045, adenda «los marcadores se rellenan en UNA pasada»: una frase con
// dos o más marcadores se rellena con `AppCatalog.fill`. Encadenar
// `.replaceAll('{a}', x).replaceAll('{b}', y)` reinyecta: si `x` contiene
// `{b}`, la segunda pasada lo sustituye también (así se suplantó el registro
// de auditoría). Esta prueba recorre `lib/` y falla con fichero:línea si un
// `.replaceAll('{…}', …)` se aplica sobre el resultado de otro.
//
// Siguen permitidas las sentencias con varios `replaceAll('{` que NO se
// encadenan: las ramas de un ternario y los brazos de un `switch`.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

final RegExp _placeholderReplace = RegExp(r'''\.replaceAll\(\s*['"]\{''');
final RegExp _placeholderReplaceCallStart = RegExp(r'''^\(\s*['"]\{''');
final RegExp _identifierChar = RegExp(r'[A-Za-z0-9_$]');

/// Sustituye los comentarios por espacios (misma longitud, mismas líneas) y
/// devuelve además, para cada `)`, la posición de su `(`. Los paréntesis dentro
/// de cadenas no cuentan.
({String code, Map<int, int> closeToOpen}) _scan(String source) {
  final List<String> code = source.split('');
  final Map<int, int> closeToOpen = <int, int>{};
  final List<int> openStack = <int>[];
  int i = 0;

  void blank(int from, int to) {
    for (int k = from; k < to; k++) {
      if (code[k] != '\n') code[k] = ' ';
    }
  }

  while (i < source.length) {
    final String c = source[i];
    if (source.startsWith('//', i)) {
      int end = source.indexOf('\n', i);
      if (end < 0) end = source.length;
      blank(i, end);
      i = end;
    } else if (source.startsWith('/*', i)) {
      int end = source.indexOf('*/', i + 2);
      end = end < 0 ? source.length : end + 2;
      blank(i, end);
      i = end;
    } else if (c == "'" || c == '"') {
      final bool isRaw = i > 0 && source[i - 1] == 'r';
      final bool isTriple = source.startsWith(c * 3, i);
      final String quote = isTriple ? c * 3 : c;
      i += quote.length;
      while (i < source.length && !source.startsWith(quote, i)) {
        i += (!isRaw && source[i] == r'\') ? 2 : 1;
      }
      i += quote.length;
    } else {
      if (c == '(') {
        openStack.add(i);
      } else if (c == ')' && openStack.isNotEmpty) {
        closeToOpen[i] = openStack.removeLast();
      }
      i++;
    }
  }
  return (code: code.join(), closeToOpen: closeToOpen);
}

int _lineOf(String text, int offset) =>
    '\n'.allMatches(text.substring(0, offset)).length + 1;

/// Líneas (1-based) donde un `.replaceAll('{` se aplica sobre otro.
List<int> findChainedPlaceholderReplaces(String source) {
  final scan = _scan(source);
  final String code = scan.code;
  final List<int> lines = <int>[];

  for (final RegExpMatch match in _placeholderReplace.allMatches(code)) {
    int before = match.start - 1;
    while (before >= 0 && code[before].trim().isEmpty) {
      before--;
    }
    if (before < 0 || code[before] != ')') continue;
    final int? open = scan.closeToOpen[before];
    if (open == null) continue;

    // Forma directa: el `)` cierra un `.replaceAll('{…`.
    final String beforeOpen = code.substring(0, open).trimRight();
    final bool closesPlaceholderReplace =
        beforeOpen.endsWith('.replaceAll') &&
        _placeholderReplaceCallStart.hasMatch(code.substring(open));

    // Forma de dos pasos: el `)` cierra una agrupación `( … )` que contiene
    // un `.replaceAll('{`. Una llamada ajena `f(…)` no es una agrupación.
    final bool isGrouping =
        beforeOpen.isEmpty ||
        !_identifierChar.hasMatch(beforeOpen[beforeOpen.length - 1]);
    final bool groupingContainsPlaceholderReplace =
        isGrouping &&
        _placeholderReplace.hasMatch(code.substring(open + 1, before));

    if (closesPlaceholderReplace || groupingContainsPlaceholderReplace) {
      lines.add(_lineOf(code, match.start));
    }
  }
  return lines;
}

void main() {
  group('detector de marcadores encadenados', () {
    test('detecta la forma directa, con o sin saltos de línea', () {
      expect(
        findChainedPlaceholderReplaces(
          "final s = t.replaceAll('{a}', x).replaceAll('{b}', y);",
        ),
        <int>[1],
      );
      expect(
        findChainedPlaceholderReplaces(
          "final s = t\n    .replaceAll('{a}', x)\n    .replaceAll('{b}', y);",
        ),
        <int>[3],
      );
    });

    test('detecta la forma de dos pasos entre paréntesis', () {
      expect(
        findChainedPlaceholderReplaces(
          "final s = (t.replaceAll('{a}', x)).replaceAll('{b}', y);",
        ),
        <int>[1],
      );
    });

    test('no detecta un paréntesis dentro de una cadena ni comentarios', () {
      expect(
        findChainedPlaceholderReplaces(
          "final s = t.replaceAll('{a} (', x);\n"
          "// t.replaceAll('{a}', x).replaceAll('{b}', y)\n"
          "final u = u.replaceAll('{b}', y);",
        ),
        isEmpty,
      );
    });

    test('permite las ramas de un ternario y los brazos de un switch', () {
      expect(
        findChainedPlaceholderReplaces(
          'final s = n > 1\n'
          "    ? t.replaceAll('{days}', '\$n')\n"
          "    : t.replaceAll('{hours}', '\$h');",
        ),
        isEmpty,
      );
      expect(
        findChainedPlaceholderReplaces(
          'final s = switch (k) {\n'
          "  A() => t.replaceAll('{a}', x),\n"
          "  B() => t.replaceAll('{b}', y),\n"
          '};',
        ),
        isEmpty,
      );
    });

    test(
      'permite un replaceAll que no es de marcador tras uno de marcador',
      () {
        expect(
          findChainedPlaceholderReplaces(
            "final s = t.replaceAll('{a}', x).replaceAll('-', '_');",
          ),
          isEmpty,
        );
      },
    );
  });

  test('ningún replaceAll de marcador se aplica sobre otro en lib/', () {
    final Directory lib = Directory('lib');
    expect(lib.existsSync(), isTrue, reason: 'se ejecuta desde MeloraClient/');

    int placeholderReplaces = 0;
    final List<String> offences = <String>[];
    for (final FileSystemEntity entity in lib.listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) continue;
      final String source = entity.readAsStringSync();
      placeholderReplaces += _placeholderReplace
          .allMatches(_scan(source).code)
          .length;
      final String path = entity.path.replaceAll(r'\', '/');
      for (final int line in findChainedPlaceholderReplaces(source)) {
        offences.add('$path:$line');
      }
    }

    // No vacuidad: si el recorrido no ve los replaceAll de marcador, el
    // verde no demuestra nada.
    expect(
      placeholderReplaces,
      greaterThanOrEqualTo(10),
      reason: 'el recorrido no encontró los replaceAll(\'{ de lib/',
    );
    expect(
      offences,
      isEmpty,
      reason:
          'Marcadores encadenados (ADR-0045, adenda): rellenar con '
          'AppCatalog.fill(template, {...}) en una sola pasada.\n'
          '${offences.join('\n')}',
    );
  });
}
