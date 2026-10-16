// El almacén de la cola de escuchas es un trozo del almacén seguro (ADR-0017):
// solo `lib/state/listen_outbox.dart` puede pedirlo. Si otro fichero de `lib/`
// lo obtuviera, tendría un camino al almacén nativo que no pasa por
// `token_store.dart` con su API restringida.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

const String _owner = 'lib/state/listen_outbox.dart';
const String _definition = 'lib/data/auth/token_store.dart';

List<String> _offenders(Map<String, String> filesByPath) => <String>[
  for (final MapEntry<String, String> file in filesByPath.entries)
    if (file.key != _owner &&
        file.key != _definition &&
        file.value.contains('listenOutboxStoreProvider'))
      file.key,
];

void main() {
  test('solo listen_outbox.dart usa el proveedor del almacén de escuchas', () {
    final Map<String, String> files = <String, String>{
      for (final FileSystemEntity entity in Directory(
        'lib',
      ).listSync(recursive: true))
        if (entity is File && entity.path.endsWith('.dart'))
          entity.path.replaceAll('\\', '/'): entity.readAsStringSync(),
    };
    expect(_offenders(files), isEmpty);
  });

  test('usarlo desde otro fichero de lib se detecta', () {
    expect(
      _offenders(<String, String>{
        'lib/state/otro.dart': 'ref.read(listenOutboxStoreProvider);',
        _owner: 'ref.read(listenOutboxStoreProvider);',
      }),
      <String>['lib/state/otro.dart'],
    );
  });
}
