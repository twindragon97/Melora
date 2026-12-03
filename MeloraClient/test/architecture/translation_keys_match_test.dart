// ADR-0045: la clave del catálogo es la cadena inglesa de `AppCatalog.of('…')`
// y debe coincidir carácter a carácter con la de `spanishTable`. Si no, no
// falla nada: se ve el inglés, en silencio y para siempre (un `—` por un `-`,
// un `…` por tres puntos). Esta prueba recorre las fuentes y compara las dos
// listas en las dos direcciones.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/spanish.dart';

/// Una clave encontrada en el código, con su sitio para el mensaje de error.
/// La unidad es (inglés, contexto): con contexto, la clave de la tabla es
/// `inglés@@contexto` (ver `AppCatalog.contextSeparator`).
class _CodeKey {
  const _CodeKey(this.english, this.context, this.site);

  final String english;
  final String? context;
  final String site;

  String get text => context == null ? english : '$english@@$context';
}

/// Claves que se quedan en inglés a propósito y por eso no tienen entrada.
/// Los títulos de los mixes son nombres de marca (D-416); «English» es el
/// nombre del idioma en su propio idioma, como «Español».
const Set<String> _intentionallyEnglish = <String>{
  'Daily Mix {slot}',
  'Discovery Mix',
  'Deep Cuts',
  'Artist Mix',
  'Genre Mix',
  'English',
};

/// Lista cerrada de contextos permitidos (ADR-0045, adenda). Añadir un
/// contexto exige decidirlo primero en el ADR-0045: esta lista se actualiza
/// después, nunca antes, para que un contexto nuevo no entre por descuido.
const Set<String> _allowedContexts = <String>{
  'count',
  'role',
  'password',
  'column',
  'one',
  'one one',
  'one many',
  'many one',
};

final RegExp _catalogCall =RegExp(r'AppCatalog\.of\(\s*');

/// Lo que sigue al literal inglés cuando la llamada lleva contexto.
final RegExp _contextArgument = RegExp(r',\s*context:\s*');

const Map<String, String> _simpleEscapes = <String, String>{
  'n': '\n',
  't': '\t',
  'r': '\r',
  '\\': '\\',
  "'": "'",
  '"': '"',
  r'$': r'$',
};

/// Lee un literal de cadena Dart ('…' o "…", con o sin `r`) que empieza en
/// [start] y devuelve su valor y el índice siguiente. Las cadenas partidas por
/// el formateador en literales adyacentes (`'a' 'b'`) se concatenan. Devuelve
/// null si en [start] no hay un literal (p. ej. una variable).
({String value, int end})? _readLiteral(String source, int start) {
  final StringBuffer value = StringBuffer();
  int index = start;
  bool readAny = false;
  while (index < source.length) {
    bool isRaw = false;
    if (source[index] == 'r' &&
        index + 1 < source.length &&
        (source[index + 1] == "'" || source[index + 1] == '"')) {
      isRaw = true;
      index++;
    }
    if (index >= source.length ||
        (source[index] != "'" && source[index] != '"')) {
      break;
    }
    final String quote = source[index];
    index++;
    while (index < source.length && source[index] != quote) {
      if (!isRaw && source[index] == '\\' && index + 1 < source.length) {
        final String next = source[index + 1];
        value.write(_simpleEscapes[next] ?? '\\$next');
        index += 2;
      } else {
        value.write(source[index]);
        index++;
      }
    }
    index++; // la comilla de cierre
    readAny = true;
    while (index < source.length && ' \t\r\n'.contains(source[index])) {
      index++;
    }
  }
  return readAny ? (value: value.toString(), end: index) : null;
}

int _lineOf(String source, int offset) =>
    '\n'.allMatches(source.substring(0, offset)).length + 1;

List<_CodeKey> _keysInCode(List<String> nonLiteralCalls) {
  final List<_CodeKey> keys = <_CodeKey>[];
  for (final FileSystemEntity entity in Directory(
    'lib',
  ).listSync(recursive: true)) {
    if (entity is! File || !entity.path.endsWith('.dart')) {
      continue;
    }
    final String path = entity.path.replaceAll('\\', '/');
    final String source = entity.readAsStringSync();
    for (final RegExpMatch call in _catalogCall.allMatches(source)) {
      final String site = '$path:${_lineOf(source, call.start)}';
      // La definición `static String of(String english)` no casa con la
      // llamada; un comentario `[AppCatalog.of]` tampoco lleva paréntesis.
      final ({String value, int end})? literal = _readLiteral(source, call.end);
      if (literal == null) {
        nonLiteralCalls.add(site);
        continue;
      }
      // Argumento opcional `context: '…'`; si no es un literal, es no literal.
      final Match? contextArg = _contextArgument.matchAsPrefix(
        source,
        literal.end,
      );
      if (contextArg == null) {
        keys.add(_CodeKey(literal.value, null, site));
        continue;
      }
      final ({String value, int end})? context = _readLiteral(
        source,
        contextArg.end,
      );
      if (context == null) {
        nonLiteralCalls.add(site);
      } else {
        keys.add(_CodeKey(literal.value, context.value, site));
      }
    }
  }
  return keys;
}

void main() {
  final List<String> nonLiteralCalls = <String>[];
  final List<_CodeKey> codeKeys = _keysInCode(nonLiteralCalls);

  test('las claves de AppCatalog.of se leen todas como literal', () {
    expect(
      nonLiteralCalls,
      isEmpty,
      reason:
          'AppCatalog.of recibe algo que no es un literal de cadena: la '
          'prueba no puede comprobar su traducción. Usa el literal inglés.',
    );
    expect(
      codeKeys,
      isNotEmpty,
      reason: 'La prueba no encontró ninguna clave.',
    );
  });

  test('todo contexto usado en lib/ y en spanishTable está en la lista cerrada', () {
    final List<String> outside = <String>[
      for (final _CodeKey key in codeKeys)
        if (key.context != null && !_allowedContexts.contains(key.context))
          '${key.site}  contexto fuera de la lista cerrada: '
              '"${key.context}" en "${key.english}"',
      for (final String key in spanishTable.keys)
        if (key.contains('@@') &&
            !_allowedContexts.contains(key.split('@@').last))
          'lib/ui/strings/spanish.dart  clave con contexto fuera de la lista '
              'cerrada: "$key"',
    ];
    expect(
      outside,
      isEmpty,
      reason:
          'Contexto no previsto en el ADR-0045 (adenda). Decide el contexto '
          'en el ADR primero y luego añádelo a _allowedContexts.',
    );
    expect(
      codeKeys.where((_CodeKey key) => key.context != null),
      isNotEmpty,
      reason: 'La prueba no encontró ningún uso con contexto en lib/.',
    );
    expect(
      spanishTable.keys.where((String key) => key.contains('@@')),
      isNotEmpty,
      reason: 'La prueba no encontró ninguna clave con contexto en spanishTable.',
    );
  });

  test('toda clave de AppCatalog.of en lib/ tiene entrada en spanishTable', () {
    final List<String> missing = <String>[
      for (final _CodeKey key in codeKeys)
        if (!spanishTable.containsKey(key.text) &&
            !_intentionallyEnglish.contains(key.text))
          '${key.site}  sin entrada en spanishTable: "${key.text}"',
    ];
    expect(
      missing,
      isEmpty,
      reason:
          'Clave inglesa sin traducción exacta en lib/ui/strings/spanish.dart. '
          'Compara carácter a carácter (guiones largos, puntos suspensivos, '
          'comas, apóstrofos).',
    );
  });

  test('la lista de claves en inglés a propósito no está obsoleta', () {
    final Set<String> usedInCode = <String>{
      for (final _CodeKey key in codeKeys) key.text,
    };
    final List<String> stale = <String>[
      for (final String key in _intentionallyEnglish)
        if (!usedInCode.contains(key))
          '"$key": ya no está en el código, quítala de _intentionallyEnglish'
        else if (spanishTable.containsKey(key))
          '"$key": ya tiene traducción, quítala de _intentionallyEnglish',
    ];
    expect(stale, isEmpty);
  });

  test('cada traducción conserva los marcadores {…} de su clave', () {
    // Marcador: cualquier cosa entre llaves, sin llaves dentro. Es amplio a
    // propósito: `{ count }` o `{cuenta}` cuentan como marcadores distintos
    // de `{count}` y se reportan, en vez de pasar por no casar con la regla.
    // Se comparan conjuntos (el español reordena) y no cuántas veces aparece:
    // `replaceAll` sustituye todas las apariciones, así que repetir un
    // marcador en el valor no pierde ni cambia información.
    final RegExp placeholder = RegExp(r'\{[^{}]*\}');
    Set<String> placeholdersOf(String text) => <String>{
      for (final RegExpMatch match in placeholder.allMatches(text))
        match.group(0)!,
    };

    final List<String> mismatches = <String>[];
    int keysWithPlaceholders = 0;
    spanishTable.forEach((String key, String value) {
      // En una clave compuesta el contexto no es parte del texto inglés.
      final Set<String> inKey = placeholdersOf(key.split('@@').first);
      final Set<String> inValue = placeholdersOf(value);
      if (inKey.isNotEmpty) {
        keysWithPlaceholders++;
      }
      final Set<String> missing = inKey.difference(inValue);
      final Set<String> extra = inValue.difference(inKey);
      if (missing.isNotEmpty || extra.isNotEmpty) {
        mismatches.add(
          'clave "$key" -> valor "$value"\n'
          '    marcadores que faltan en el valor: $missing\n'
          '    marcadores que sobran en el valor: $extra',
        );
      }
    });

    expect(
      keysWithPlaceholders,
      greaterThan(0),
      reason: 'La prueba no encontró ninguna clave con marcadores.',
    );
    expect(
      mismatches,
      isEmpty,
      reason:
          'La traducción pierde o renombra un marcador de su clave: el '
          'usuario vería el texto sin el valor. Hay que escribirlo igual '
          'que en la clave inglesa.',
    );
  });

  test('toda clave de spanishTable aparece en un AppCatalog.of de lib/', () {
    final Set<String> usedInCode = <String>{
      for (final _CodeKey key in codeKeys) key.text,
    };
    final List<String> spanishSource = File(
      'lib/ui/strings/spanish.dart',
    ).readAsLinesSync();
    final List<String> orphans = <String>[];
    for (final String key in spanishTable.keys) {
      if (usedInCode.contains(key)) {
        continue;
      }
      final String probe = key.length > 30 ? key.substring(0, 30) : key;
      final int lineIndex = spanishSource.indexWhere(
        (String line) => line.contains(probe),
      );
      final String where = lineIndex == -1
          ? 'lib/ui/strings/spanish.dart'
          : 'lib/ui/strings/spanish.dart:${lineIndex + 1}';
      orphans.add('$where  ningún AppCatalog.of la usa: "$key"');
    }
    expect(
      orphans,
      isEmpty,
      reason:
          'Entrada de spanishTable sin cadena inglesa que la use: quedó '
          'colgada al renombrar o quitar una cadena, o su clave no coincide '
          'con la del código.',
    );
  });
}
