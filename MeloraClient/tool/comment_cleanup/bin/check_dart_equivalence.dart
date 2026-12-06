import 'dart:convert';
import 'dart:io';

import 'package:comment_cleanup/equivalence.dart';

const _usage =
    'Uso: dart run bin/check_dart_equivalence.dart '
    '--base <rev git> <ruta.dart> [...]\n'
    'Las rutas son relativas a la raiz del repositorio git.';

void main(List<String> args) {
  exitCode = _run(args);
}

int _run(List<String> args) {
  String? base;
  final paths = <String>[];
  for (var index = 0; index < args.length; index++) {
    if (args[index] == '--base') {
      if (index + 1 >= args.length) {
        return _usageError('falta el valor de --base');
      }
      base = args[++index];
    } else {
      paths.add(args[index]);
    }
  }
  if (base == null || paths.isEmpty) {
    return _usageError('faltan --base o rutas');
  }

  final String root;
  try {
    root = _git(Directory.current.path, [
      'rev-parse',
      '--show-toplevel',
    ]).trim();
  } on _ToolError catch (error) {
    return _usageError(error.message);
  }

  var identical = 0;
  var different = 0;
  for (final path in paths) {
    try {
      final before = _git(root, ['show', '$base:$path']);
      final file = File('$root/$path');
      if (!file.existsSync()) throw _ToolError('no existe $path');
      final after = utf8.decode(file.readAsBytesSync(), allowMalformed: true);
      final result = compareSources(before, after);
      if (result.isIdentical) {
        identical++;
        stdout.writeln('IDENTICO $path');
      } else {
        different++;
        stdout.writeln('DIFERENTE $path: ${result.difference}');
      }
    } on _ToolError catch (error) {
      stderr.writeln('ERROR $path: ${error.message}');
      return 2;
    } on Object catch (error) {
      stderr.writeln('ERROR $path: al escanear: $error');
      return 2;
    }
  }
  stdout.writeln('$identical identicos, $different diferentes');
  return different == 0 ? 0 : 1;
}

int _usageError(String message) {
  stderr.writeln('$message\n$_usage');
  return 2;
}

String _git(String workingDirectory, List<String> arguments) {
  final result = Process.runSync(
    'git',
    arguments,
    workingDirectory: workingDirectory,
    stdoutEncoding: null,
    stderrEncoding: utf8,
  );
  if (result.exitCode != 0) {
    final detail = (result.stderr as String).trim().split('\n').first;
    throw _ToolError('git ${arguments.first} fallo: $detail');
  }
  return utf8.decode(result.stdout as List<int>, allowMalformed: true);
}

class _ToolError implements Exception {
  _ToolError(this.message);
  final String message;
}
