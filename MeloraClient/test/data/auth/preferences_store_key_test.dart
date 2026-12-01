import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';

void main() {
  group('preferencesStoreKey', () {
    test(
      'un userId que se llama "device" no coincide con la clave del aparato',
      () {
        expect(preferencesStoreKey('device'), isNot(preferencesStoreKey(null)));
      },
    );

    test('dos usuarios distintos no comparten clave', () {
      expect(preferencesStoreKey('a'), isNot(preferencesStoreKey('b')));
    });

    test('un userId no válido sigue rechazándose', () {
      expect(() => preferencesStoreKey('a.b'), throwsArgumentError);
    });
  });
}
