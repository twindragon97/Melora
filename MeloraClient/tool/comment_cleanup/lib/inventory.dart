import 'package:analyzer/dart/analysis/utilities.dart';
import 'package:analyzer/dart/ast/token.dart';

/// Dónde está escrita una coincidencia dentro del fichero.
enum Place { comentario, doc, literal, identificador }

/// Patrones de referencia interna. Cada uno se busca por separado, así que un
/// mismo texto puede contar en varios (por ejemplo `M5` en MILESTONE y en
/// HALLAZGO).
final Map<String, RegExp> referencePatterns = {
  'SECCION': RegExp(r'§\s?\d+[\w.\-]*'),
  'DECISION': RegExp(r'\bD-\d+\b'),
  'ADR': RegExp(r'\bADR-?\d{3,4}\b'),
  'DOCS': RegExp(
    r'(?:docs|\.claude)/[^\s)\]`"'
    "'"
    r'>,;]*',
  ),
  'MILESTONE': RegExp(r'\bM\d+[a-z]?\b'),
  'PIEZA': RegExp(r'\bP\d+[a-z]?(\.\d+)?\b'),
  // La primera alternativa gana, para no contar `R1-A2` como `R1` y `R1-A2`.
  'HALLAZGO': RegExp(r'\b[A-Z]{1,2}\d+-[A-Z]\d+\b|\b[RBMHFE]\d+\b'),
  'FECHA': RegExp(r'\b20\d\d-\d\d-\d\d\b'),
};

class Occurrence {
  const Occurrence({
    required this.line,
    required this.column,
    required this.pattern,
    required this.place,
    required this.text,
  });

  final int line;
  final int column;
  final String pattern;
  final Place place;
  final String text;
}

/// Busca referencias internas en [source] recorriendo su flujo de tokens y los
/// comentarios que preceden a cada token.
List<Occurrence> findReferences(String source) {
  final normalized = source.replaceAll('\r\n', '\n');
  final lineStarts = <int>[0];
  for (var index = 0; index < normalized.length; index++) {
    if (normalized.codeUnitAt(index) == 0x0A) lineStarts.add(index + 1);
  }

  final found = <Occurrence>[];
  void scan(String lexeme, int offset, Place place) {
    for (final entry in referencePatterns.entries) {
      for (final match in entry.value.allMatches(lexeme)) {
        final position = offset + match.start;
        final line = _lineOf(lineStarts, position);
        found.add(
          Occurrence(
            line: line + 1,
            column: position - lineStarts[line] + 1,
            pattern: entry.key,
            place: place,
            text: match.group(0)!,
          ),
        );
      }
    }
  }

  var token = parseString(
    content: normalized,
    throwIfDiagnostics: false,
  ).unit.beginToken;
  while (true) {
    Token? comment = token.precedingComments;
    while (comment != null) {
      final lexeme = comment.lexeme;
      final isDoc = lexeme.startsWith('///') || lexeme.startsWith('/**');
      scan(lexeme, comment.offset, isDoc ? Place.doc : Place.comentario);
      comment = comment.next;
    }
    if (token.type == TokenType.EOF) break;
    if (token.type == TokenType.STRING) {
      scan(token.lexeme, token.offset, Place.literal);
    } else if (token.type == TokenType.IDENTIFIER) {
      scan(token.lexeme, token.offset, Place.identificador);
    }
    token = token.next!;
  }
  return found;
}

/// Índice (base 0) de la línea que contiene [offset].
int _lineOf(List<int> lineStarts, int offset) {
  var low = 0;
  var high = lineStarts.length - 1;
  while (low < high) {
    final middle = (low + high + 1) ~/ 2;
    if (lineStarts[middle] <= offset) {
      low = middle;
    } else {
      high = middle - 1;
    }
  }
  return low;
}
