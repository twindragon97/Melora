import 'dart:io';

import 'package:comment_cleanup/equivalence.dart';

class _Case {
  const _Case(this.name, this.before, this.after, {required this.identical});
  final String name;
  final String before;
  final String after;
  final bool identical;
}

const _cases = <_Case>[
  _Case(
    'comentario // cambiado',
    'int a = 1; // uno\n',
    'int a = 1; // otro\n',
    identical: true,
  ),
  _Case(
    'comentario // borrado',
    '// cabecera\nint a = 1;\n',
    'int a = 1;\n',
    identical: true,
  ),
  _Case(
    'doc /// cambiado',
    '/// Uno.\nint a = 1;\n',
    '/// Otro.\nint a = 1;\n',
    identical: true,
  ),
  _Case(
    'comentario en mitad de linea cambiado',
    'void f() => foo(/* x */ 1);\n',
    'void f() => foo(/* y */ 1);\n',
    identical: true,
  ),
  _Case(
    'literal de cadena cambiado',
    "const a = 'uno';\n",
    "const a = 'dos';\n",
    identical: false,
  ),
  _Case(
    'identificador cambiado',
    'int alfa = 1;\n',
    'int beta = 1;\n',
    identical: false,
  ),
  _Case(
    'ignore borrado',
    'void f() {\n  // ignore: avoid_print\n  print(1);\n}\n',
    'void f() {\n  print(1);\n}\n',
    identical: false,
  ),
  _Case(
    'ignore cambiado',
    'void f() {\n  // ignore: avoid_print\n  print(1);\n}\n',
    'void f() {\n  // ignore: otra_regla\n  print(1);\n}\n',
    identical: false,
  ),
  _Case(
    'template borrado',
    '/// {@template t}\n/// Texto.\n/// {@endtemplate}\nint a = 1;\n',
    '/// Texto.\nint a = 1;\n',
    identical: false,
  ),
  _Case(
    'nodoc borrado',
    '/// @nodoc\nint a = 1;\n',
    'int a = 1;\n',
    identical: false,
  ),
  _Case(
    'dart format off borrado',
    '// dart format off\nint a  =  1;\n// dart format on\n',
    'int a  =  1;\n',
    identical: false,
  ),
  _Case(
    'ignore intacto con otros comentarios cambiados',
    '// uno\n// ignore_for_file: type=lint\nint a = 1;\n',
    '// dos\n// ignore_for_file: type=lint\nint a = 1;\n',
    identical: true,
  ),
];

void main() {
  exitCode = _runAll() == 0 ? 0 : 1;
}

int _runAll() {
  var failures = 0;
  for (final testCase in _cases) {
    final result = compareSources(testCase.before, testCase.after);
    final ok = result.isIdentical == testCase.identical;
    if (!ok) failures++;
    final verdict = result.isIdentical
        ? 'IDENTICO'
        : 'DIFERENTE (${result.difference})';
    stdout.writeln('${ok ? 'OK  ' : 'FAIL'} ${testCase.name} -> $verdict');
  }
  failures += _gitRoundTrip();
  stdout.writeln(
    failures == 0 ? 'self_test: todo verde' : 'self_test: $failures rojas',
  );
  return failures;
}

/// Monta un repo temporal y comprueba la CLI de extremo a extremo.
int _gitRoundTrip() {
  final repo = Directory.systemTemp.createTempSync('equivalence_test');
  try {
    void git(List<String> arguments) {
      final result = Process.runSync('git', [
        '-c',
        'user.name=t',
        '-c',
        'user.email=t@t',
        ...arguments,
      ], workingDirectory: repo.path);
      if (result.exitCode != 0) {
        throw StateError('git $arguments: ${result.stderr}');
      }
    }

    git(['init', '-q']);
    File('${repo.path}/a.dart').writeAsStringSync('int a = 1; // uno\n');
    File('${repo.path}/b.dart').writeAsStringSync('int b = 1;\n');
    git(['add', '.']);
    git(['commit', '-q', '-m', 'base']);
    File('${repo.path}/a.dart').writeAsStringSync('int a = 1;\n');
    File('${repo.path}/b.dart').writeAsStringSync('int b = 2;\n');

    final script = File('bin/check_dart_equivalence.dart').absolute.path;
    final cli = Process.runSync(Platform.resolvedExecutable, [
      'run',
      script,
      '--base',
      'HEAD',
      'a.dart',
      'b.dart',
    ], workingDirectory: repo.path);
    stdout.write(cli.stdout);
    final out = cli.stdout as String;
    final ok =
        cli.exitCode == 1 &&
        out.contains('IDENTICO a.dart') &&
        out.contains('DIFERENTE b.dart') &&
        out.contains('1 identicos, 1 diferentes');
    stdout.writeln(
      '${ok ? 'OK  ' : 'FAIL'} CLI en repo temporal (exit ${cli.exitCode})',
    );
    return ok ? 0 : 1;
  } finally {
    repo.deleteSync(recursive: true);
  }
}
