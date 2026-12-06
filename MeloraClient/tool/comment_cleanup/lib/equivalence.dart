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

final _lineDirective = RegExp(
  r'^//(?!/)\s*(ignore(_for_file)?\s*:|coverage\s*:\s*ignore|'
  r'dart\s+format\s+(off|on)\b|@dart\s*=)',
);
final _docDirective = RegExp(r'\{@(template|macro)\b[^}]*\}|@nodoc\b');

/// Compara [before] y [after] ignorando comentarios, pero exigiendo que el
/// flujo de tokens y las directivas (que viven en comentarios) coincidan.
EquivalenceResult compareSources(String before, String after) {
  final tokensBefore = _significantTokens(before);
  final tokensAfter = _significantTokens(after);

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

  final directivesBefore = _directives(before);
  final directivesAfter = _directives(after);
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

List<Token> _significantTokens(String source) {
  final tokens = <Token>[];
  var token = _scan(source);
  while (true) {
    tokens.add(token);
    if (token.type == TokenType.EOF) break;
    token = token.next!;
  }
  return tokens;
}

/// Directivas en orden de aparicion, con el texto normalizado.
List<String> _directives(String source) {
  final directives = <String>[];
  var token = _scan(source);
  while (true) {
    Token? comment = token.precedingComments;
    while (comment != null) {
      final text = comment.lexeme;
      if (_lineDirective.hasMatch(text)) {
        directives.add(_normalize(text));
      }
      for (final match in _docDirective.allMatches(text)) {
        directives.add(_normalize(match.group(0)!));
      }
      comment = comment.next;
    }
    if (token.type == TokenType.EOF) break;
    token = token.next!;
  }
  return directives;
}

Token _scan(String source) {
  final normalized = source.replaceAll('\r\n', '\n');
  return parseString(
    content: normalized,
    throwIfDiagnostics: false,
  ).unit.beginToken;
}

String _normalize(String text) => text.replaceAll(RegExp(r'\s+'), ' ').trim();

String _short(String text) {
  final oneLine = text.replaceAll('\n', r'\n');
  return oneLine.length <= 40
      ? "'$oneLine'"
      : "'${oneLine.substring(0, 40)}...'";
}
