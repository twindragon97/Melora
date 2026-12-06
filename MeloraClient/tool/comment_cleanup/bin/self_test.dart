import 'dart:io';

import 'package:comment_cleanup/equivalence.dart';

/// Un caso espera IDENTICO, DIFERENTE o ERROR (una de las versiones no
/// parsea). Si [reason] no es nulo, debe aparecer en el motivo.
class _Case {
  const _Case(
    this.name,
    this.before,
    this.after, {
    required this.identical,
    this.isError = false,
    this.reason,
  });
  final String name;
  final String before;
  final String after;
  final bool identical;
  final bool isError;
  final String? reason;
}

const _syntaxError = 'errores de sintaxis';

const _cases = <_Case>[
  _Case(
    'cierre de llave borrado con comentario final',
    'void f() {\n  g();\n} // fin\n',
    'void f() {\n  g();\n',
    identical: false,
    isError: true,
    reason: _syntaxError,
  ),
  _Case(
    'cierre de clase borrado con comentario final',
    'class A {\n  void f() {}\n} // A\n',
    'class A {\n  void f() {}\n',
    identical: false,
    isError: true,
    reason: _syntaxError,
  ),
  _Case(
    'punto y coma borrado junto a un comentario',
    'void f() {\n  g(); // x\n  h();\n}\n',
    'void f() {\n  g() \n  h();\n}\n',
    identical: false,
    isError: true,
    reason: _syntaxError,
  ),
  _Case(
    'parentesis sin cerrar',
    'void f() {\n  g(h(1)); // x\n}\n',
    'void f() {\n  g(h(1); \n}\n',
    identical: false,
    isError: true,
    reason: _syntaxError,
  ),
  _Case(
    'corchete sin cerrar',
    'var a = [1]; // x\n',
    'var a = [1;\n',
    identical: false,
    isError: true,
    reason: _syntaxError,
  ),
  _Case(
    'comentario de bloque sin cerrar',
    'int a = 1; /* x */\n',
    'int a = 1; /* x\n',
    identical: false,
    isError: true,
    reason: _syntaxError,
  ),
  _Case(
    'version anterior invalida',
    'void f() {\n',
    'void f() {}\n',
    identical: false,
    isError: true,
    reason: 'antes',
  ),
  _Case(
    'comentario entre ignore y codigo borrado',
    '// ignore: avoid_print\n// nota\nvoid f() => print(1);\n',
    '// ignore: avoid_print\nvoid f() => print(1);\n',
    identical: false,
    reason: 'directiva 0',
  ),
  _Case(
    'comentario entre ignore y codigo anadido',
    '// ignore: avoid_print\nvoid f() => print(1);\n',
    '// ignore: avoid_print\n// nota\nvoid f() => print(1);\n',
    identical: false,
    reason: 'directiva 0',
  ),
  _Case(
    'ignore movido a otra sentencia',
    'void f() {\n  // ignore: avoid_print\n  print(1);\n  print(2);\n}\n',
    'void f() {\n  print(1);\n  // ignore: avoid_print\n  print(2);\n}\n',
    identical: false,
    reason: 'directiva 0',
  ),
  _Case(
    'ignore de final de linea a linea propia',
    'void f() {\n  print(1); // ignore: avoid_print\n  print(2);\n}\n',
    'void f() {\n  print(1);\n  // ignore: avoid_print\n  print(2);\n}\n',
    identical: false,
    reason: 'directiva 0',
  ),
  _Case(
    'ignore tras un bloque de una linea, sin codigo antes',
    'void f() {\n  print(1);\n  /* c */ // ignore: avoid_print\n  print(2);\n}\n',
    'void f() {\n  print(1); // ignore: avoid_print\n  print(2);\n}\n',
    identical: false,
    reason: 'directiva 0',
  ),
  _Case(
    'ignore tras un bloque de varias lineas, sin codigo antes',
    'void f() {\n  print(1);\n  /* c\n  */ // ignore: avoid_print\n  print(2);\n}\n',
    'void f() {\n  print(1); // ignore: avoid_print\n  print(2);\n}\n',
    identical: false,
    reason: 'directiva 0',
  ),
  _Case(
    'ignore tras un bloque en la misma linea que el codigo',
    'void f() {\n  print(1); /* c */ // ignore: avoid_print\n  print(2);\n}\n',
    'void f() {\n  print(1); // ignore: avoid_print\n  print(2);\n}\n',
    identical: true,
  ),
  _Case(
    'bloque de una linea delante del ignore frente a ignore en linea propia',
    'void f() {\n  print(1);\n  /* c */ // ignore: avoid_print\n  print(2);\n}\n',
    'void f() {\n  print(1);\n  // ignore: avoid_print\n  print(2);\n}\n',
    identical: false,
    reason: 'directiva 0',
  ),
  _Case(
    'bloque de varias lineas delante del ignore frente a linea en blanco',
    'void f() {\n  print(1);\n  /* c\n  */ // ignore: avoid_print\n  print(2);\n}\n',
    'void f() {\n  print(1);\n\n  // ignore: avoid_print\n  print(2);\n}\n',
    identical: false,
    reason: 'directiva 0',
  ),
  _Case(
    'interpolaciones contiguas no son tokens sinteticos',
    "String f(int a, int b) => '\$a\$b'; // uno\n",
    "String f(int a, int b) => '\$a\$b'; // dos\n",
    identical: true,
  ),
  _Case(
    'ignore con un comentario previo cambiado',
    '// uno\n// ignore: avoid_print\nvoid f() => print(1);\n',
    '// dos\n\n// ignore: avoid_print\nvoid f() => print(1);\n',
    identical: true,
  ),
  _Case(
    'doc /// ignore borrado',
    '/// ignore: avoid_print\nint a = 1;\n',
    'int a = 1;\n',
    identical: false,
    reason: 'directivas',
  ),
  _Case(
    'dart format width borrado',
    '// dart format width=100\nint a = 1;\n',
    'int a = 1;\n',
    identical: false,
    reason: 'directivas',
  ),
  _Case(
    'docImport borrado',
    "/// @docImport 'a.dart';\nint a = 1;\n",
    'int a = 1;\n',
    identical: false,
    reason: 'directivas',
  ),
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
    reason: 'directivas: 2 -> 0',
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
    var isIdentical = false;
    var isError = false;
    var detail = '';
    try {
      final result = compareSources(testCase.before, testCase.after);
      isIdentical = result.isIdentical;
      detail = result.difference ?? '';
    } on Object catch (error) {
      isError = true;
      detail = '$error';
    }
    final reason = testCase.reason;
    final ok =
        isIdentical == testCase.identical &&
        isError == testCase.isError &&
        (reason == null || detail.contains(reason));
    if (!ok) failures++;
    final verdict = isError
        ? 'ERROR ($detail)'
        : isIdentical
        ? 'IDENTICO'
        : 'DIFERENTE ($detail)';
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
