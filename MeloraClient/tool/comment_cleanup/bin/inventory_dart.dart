import 'dart:convert';
import 'dart:io';

import 'package:comment_cleanup/inventory.dart';

const _samplesPerCell = 10;
const _snippetLength = 100;

final _generatedFile = RegExp(r'\.(g|freezed|mocks|gr|config)\.dart$');

Future<void> main(List<String> args) async {
  final outIndex = args.indexOf('--out');
  if (outIndex < 0 || outIndex + 1 >= args.length) {
    stderr.writeln('uso: dart run bin/inventory_dart.dart --out <carpeta>');
    exit(64);
  }
  final outDir = Directory(args[outIndex + 1])..createSync(recursive: true);

  final clientRoot = Directory.current.parent.parent.path;
  final listed = await Process.run('git', [
    'ls-files',
    '*.dart',
  ], workingDirectory: clientRoot);
  if (listed.exitCode != 0) {
    stderr.writeln('git ls-files fallo: ${listed.stderr}');
    exit(1);
  }
  final allFiles = LineSplitter.split(
    listed.stdout as String,
  ).where((path) => path.isNotEmpty).toList();

  final skipped = <String, int>{};
  final files = <String>[];
  for (final path in allFiles) {
    final reason = _skipReason(path);
    if (reason == null) {
      files.add(path);
    } else {
      skipped[reason] = (skipped[reason] ?? 0) + 1;
    }
  }

  final rows = <Map<String, Object>>[];
  for (final path in files) {
    final source = File('$clientRoot/$path').readAsStringSync();
    for (final occurrence in findReferences(source)) {
      rows.add({
        'ruta': path,
        'linea': occurrence.line,
        'columna': occurrence.column,
        'patron': occurrence.pattern,
        'lugar': occurrence.place.name,
        'texto': occurrence.text,
        '_fragmento': _fragment(source, occurrence),
      });
    }
  }

  final jsonl = StringBuffer();
  for (final row in rows) {
    final copy = Map<String, Object>.of(row)..remove('_fragmento');
    jsonl.writeln(jsonEncode(copy));
  }
  File('${outDir.path}/ocurrencias.jsonl').writeAsStringSync(jsonl.toString());
  File(
    '${outDir.path}/resumen.md',
  ).writeAsStringSync(_summary(files, skipped, rows));
  File('${outDir.path}/literales.md').writeAsStringSync(_literals(rows));
  stdout.writeln(
    'ficheros: ${files.length}, ocurrencias: ${rows.length}, salida: '
    '${outDir.path}',
  );
}

String? _skipReason(String path) {
  if (path.startsWith('third_party/')) return 'third_party';
  if (path.startsWith('tool/comment_cleanup/')) return 'tool/comment_cleanup';
  if (_generatedFile.hasMatch(path)) return 'generado (*.g/freezed/mocks)';
  if (path.startsWith('lib/l10n/')) return 'lib/l10n';
  return null;
}

String _subtree(String path) {
  final parts = path.split('/');
  if (parts[0] == 'lib') {
    if (parts.length > 3 && parts[1] == 'features') {
      return 'lib/features/${parts[2]}';
    }
    if (parts.length > 2 && (parts[1] == 'ui' || parts[1] == 'data')) {
      return 'lib/${parts[1]}';
    }
    return 'lib/ (resto)';
  }
  if (parts[0] == 'test') {
    return parts.length > 2 ? 'test/${parts[1]}' : 'test/ (raiz)';
  }
  if (parts[0] == 'integration_test') return 'integration_test';
  return 'otros';
}

String _fragment(String source, Occurrence occurrence) {
  final lines = source.replaceAll('\r\n', '\n').split('\n');
  final line = lines[occurrence.line - 1].trim();
  return _clip(line);
}

String _clip(String text) => text.length <= _snippetLength
    ? text
    : '${text.substring(0, _snippetLength)}...';

String _escapeCell(String text) => text.replaceAll('|', r'\|');

String _summary(
  List<String> files,
  Map<String, int> skipped,
  List<Map<String, Object>> rows,
) {
  final out = StringBuffer()
    ..writeln('# Inventario de referencias internas (Dart)')
    ..writeln()
    ..writeln('Ficheros analizados: ${files.length}')
    ..writeln('Ocurrencias: ${rows.length}')
    ..writeln()
    ..writeln('Excluidos:');
  if (skipped.isEmpty) {
    out.writeln('- ninguno');
  } else {
    skipped.forEach((reason, count) => out.writeln('- $reason: $count'));
  }

  final patterns = referencePatterns.keys.toList();
  final places = Place.values.map((place) => place.name).toList();
  out
    ..writeln()
    ..writeln('## Patron x lugar')
    ..writeln()
    ..writeln('| patron | ${places.join(' | ')} | total |')
    ..writeln('|---|${'---|' * (places.length + 1)}');
  for (final pattern in patterns) {
    final counts = [
      for (final place in places)
        rows.where((r) => r['patron'] == pattern && r['lugar'] == place).length,
    ];
    final total = counts.fold<int>(0, (a, b) => a + b);
    out.writeln('| $pattern | ${counts.join(' | ')} | $total |');
  }

  final bySubtree = <String, int>{};
  final filesBySubtree = <String, Set<String>>{};
  for (final row in rows) {
    if (row['lugar'] != 'comentario' && row['lugar'] != 'doc') continue;
    final subtree = _subtree(row['ruta']! as String);
    bySubtree[subtree] = (bySubtree[subtree] ?? 0) + 1;
    (filesBySubtree[subtree] ??= {}).add(row['ruta']! as String);
  }
  final ordered = bySubtree.entries.toList()
    ..sort((a, b) => b.value.compareTo(a.value));
  out
    ..writeln()
    ..writeln('## Por subarbol (comentario + doc)')
    ..writeln()
    ..writeln('| subarbol | ocurrencias | ficheros |')
    ..writeln('|---|---|---|');
  for (final entry in ordered) {
    out.writeln(
      '| ${entry.key} | ${entry.value} | ${filesBySubtree[entry.key]!.length} |',
    );
  }

  out
    ..writeln()
    ..writeln('## Muestras ($_samplesPerCell por patron y lugar)');
  for (final pattern in patterns) {
    for (final place in places) {
      final cell = rows
          .where((r) => r['patron'] == pattern && r['lugar'] == place)
          .toList();
      if (cell.isEmpty) continue;
      out
        ..writeln()
        ..writeln('### $pattern / $place (${cell.length})')
        ..writeln();
      for (final row in _spread(cell)) {
        out.writeln(
          '- `${row['ruta']}:${row['linea']}` [${_escapeCell('${row['texto']}')}] '
          '${row['_fragmento']}',
        );
      }
    }
  }
  return out.toString();
}

/// Elige hasta [_samplesPerCell] filas repartidas a lo largo de la lista.
List<Map<String, Object>> _spread(List<Map<String, Object>> cell) {
  if (cell.length <= _samplesPerCell) return cell;
  final step = cell.length / _samplesPerCell;
  return [for (var i = 0; i < _samplesPerCell; i++) cell[(i * step).floor()]];
}

String _literals(List<Map<String, Object>> rows) {
  final out = StringBuffer()
    ..writeln('# Referencias dentro de literales')
    ..writeln();
  final literals = rows.where((r) => r['lugar'] == 'literal').toList();
  out
    ..writeln('Total: ${literals.length}')
    ..writeln();
  for (final row in literals) {
    out.writeln(
      '- `${row['ruta']}:${row['linea']}:${row['columna']}` '
      '${row['patron']} [${row['texto']}] ${row['_fragmento']}',
    );
  }
  return out.toString();
}
