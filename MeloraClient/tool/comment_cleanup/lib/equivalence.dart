import 'package:analyzer/dart/analysis/utilities.dart';
import 'package:analyzer/dart/ast/token.dart';

/// Resultado de comparar dos versiones del mismo fichero Dart.
class EquivalenceResult {
  const EquivalenceResult.identical() : difference = null;
  const EquivalenceResult.different(String this.difference);

  /// Motivo breve de la diferencia, o `null` si son equivalentes.
  final String? difference;

  bool get isIdentical => difference == null;
}

/// Una de las dos versiones no es Dart sintacticamente valido. El parser se
/// recupera de los errores inventando tokens, asi que comparar sus tokens
/// daria veredictos falsos: se aborta en lugar de emitir uno.
class SourceParseError implements Exception {
  SourceParseError(this.message);
  final String message;

  @override
  String toString() => 'SourceParseError: $message';
}

final _lineDirective = RegExp(
  r'^///?\s*(ignore(_for_file)?\s*:|coverage\s*:\s*ignore|'
  r'dart\s+format\s+(off|on|width\s*=\s*\d+)|@dart\s*=)',
);
final _docDirective = RegExp(
  r'\{@(template|macro)\b[^}]*\}|\{@endtemplate\}|@nodoc\b|'
  r'@docImport\b[^\n]*',
);

/// Compara [before] y [after] ignorando comentarios, pero exigiendo que el
/// flujo de tokens y las directivas (que viven en comentarios) coincidan.
///
/// Lanza [SourceParseError] si alguna de las dos versiones tiene errores de
/// sintaxis.
EquivalenceResult compareSources(String before, String after) {
  final parsedBefore = _Parsed('antes', before);
  final parsedAfter = _Parsed('despues', after);
  final tokensBefore = parsedBefore.tokens;
  final tokensAfter = parsedAfter.tokens;

  final shared = tokensBefore.length < tokensAfter.length
      ? tokensBefore.length
      : tokensAfter.length;
  for (var index = 0; index < shared; index++) {
    final a = tokensBefore[index];
    final b = tokensAfter[index];
    if (a.type != b.type || a.lexeme != b.lexeme) {
      return EquivalenceResult.different(
        'token $index: ${_short(a.lexeme)} -> ${_short(b.lexeme)}',
      );
    }
  }
  if (tokensBefore.length != tokensAfter.length) {
    return EquivalenceResult.different(
      'distinto numero de tokens: ${tokensBefore.length} -> '
      '${tokensAfter.length}',
    );
  }

  final directivesBefore = parsedBefore.directives;
  final directivesAfter = parsedAfter.directives;
  final sharedDirectives = directivesBefore.length < directivesAfter.length
      ? directivesBefore.length
      : directivesAfter.length;
  for (var index = 0; index < sharedDirectives; index++) {
    if (directivesBefore[index] != directivesAfter[index]) {
      return EquivalenceResult.different(
        'directiva $index: ${_short(directivesBefore[index])} -> '
        '${_short(directivesAfter[index])}',
      );
    }
  }
  if (directivesBefore.length != directivesAfter.length) {
    return EquivalenceResult.different(
      'distinto numero de directivas: ${directivesBefore.length} -> '
      '${directivesAfter.length}',
    );
  }
  return const EquivalenceResult.identical();
}

/// Una version del fichero ya parseada y validada.
class _Parsed {
  _Parsed(String side, String source)
    : _text = source.replaceAll('\r\n', '\n') {
    final result = parseString(content: _text, throwIfDiagnostics: false);
    if (result.errors.isNotEmpty) {
      final first = result.errors.first;
      throw SourceParseError(
        '$side: ${result.errors.length} errores de sintaxis, el primero: '
        '${first.message} (posicion ${first.offset})',
      );
    }
    var token = result.unit.beginToken;
    while (true) {
      if (_isRecoveryToken(token)) {
        throw SourceParseError(
          '$side: token sintetico ${_short(token.lexeme)} en la posicion '
          '${token.offset}',
        );
      }
      tokens.add(token);
      if (token.type == TokenType.EOF) break;
      token = token.next!;
    }
  }

  final String _text;
  final List<Token> tokens = [];

  /// Directivas en orden de aparicion. Cada una lleva el texto normalizado,
  /// el indice del token de codigo al que precede y a que linea afecta: una
  /// directiva en linea propia afecta a la linea siguiente, una al final de
  /// una linea afecta a esa linea.
  late final List<String> directives = _collectDirectives();

  List<String> _collectDirectives() {
    final found = <String>[];
    for (var index = 0; index < tokens.length; index++) {
      Token? comment = tokens[index].precedingComments;
      while (comment != null) {
        final text = comment.lexeme;
        final place = _placement(comment, tokens[index], index);
        if (_lineDirective.hasMatch(text)) {
          found.add('${_normalize(text)} $place');
        }
        for (final match in _docDirective.allMatches(text)) {
          found.add('${_normalize(match.group(0)!)} $place');
        }
        comment = comment.next;
      }
    }
    return found;
  }

  String _placement(Token comment, Token codeToken, int index) {
    final commentLine = _lineOf(comment.offset);
    // El analyzer aplica el ignore a su propia linea si hay cualquier texto
    // delante (codigo o un comentario de bloque) y a la siguiente si no.
    final lineStart = comment.offset == 0
        ? 0
        : _text.lastIndexOf('\n', comment.offset - 1) + 1;
    final hasTextBefore = _text
        .substring(lineStart, comment.offset)
        .trim()
        .isNotEmpty;
    final affectedLine = hasTextBefore ? commentLine : commentLine + 1;
    final afterPrevious = index > 0
        ? '${affectedLine - _lineOf(tokens[index - 1].end)}'
        : 'inicio';
    final beforeNext = _lineOf(codeToken.offset) - affectedLine;
    return '[token $index, tras el codigo anterior $afterPrevious, '
        'antes del siguiente $beforeNext]';
  }

  int _lineOf(int offset) {
    var line = 0;
    for (var cursor = 0; cursor < offset; cursor++) {
      if (_text.codeUnitAt(cursor) == 0x0A) line++;
    }
    return line;
  }
}

/// El analyzer marca como sinteticos todos los tokens de longitud cero. Dos
/// de ellos son legitimos: el EOF y el tramo de cadena vacio entre dos
/// interpolaciones contiguas (`'$a$b'`).
bool _isRecoveryToken(Token token) {
  if (!token.isSynthetic) return false;
  if (token.type == TokenType.EOF) return false;
  return !(token.type == TokenType.STRING && token.lexeme.isEmpty);
}

String _normalize(String text) => text.replaceAll(RegExp(r'\s+'), ' ').trim();

String _short(String text) {
  final oneLine = text.replaceAll('\n', r'\n');
  return oneLine.length <= 40
      ? "'$oneLine'"
      : "'${oneLine.substring(0, 40)}...'";
}
