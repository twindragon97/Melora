// Pruebas de `SecureTokenStore` (`docs/decisions/
// 0017-meloraclient-credential-storage.md`): lo que esta batería verifica es
// el contrato de `token_store.dart`, no el almacén nativo de cada sistema
// operativo (ADR-0017, consecuencias) -- probar el almacén real exige un
// dispositivo o un entorno con almacén de verdad.
//
// El camino feliz usa `FlutterSecureStorage.setMockInitialValues`, el doble
// de pruebas oficial del propio paquete. El camino de degradación (ADR-0017
// punto 4: "si el almacén seguro no está disponible, no se persiste nada")
// sustituye la plataforma por un doble que lanza en cada operación, como
// simulación de un Linux sin `libsecret`.

import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_secure_storage_platform_interface/flutter_secure_storage_platform_interface.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';

/// Simula un almacén seguro que no existe en absoluto: cualquier operación
/// lanza, como pasaría contra un backend nativo ausente (por ejemplo,
/// `libsecret` sin instalar).
class _UnavailableSecureStoragePlatform extends FlutterSecureStoragePlatform {
  @override
  Future<void> write({
    required String key,
    required String value,
    required Map<String, String> options,
  }) => throw PlatformException(code: 'unavailable');

  @override
  Future<String?> read({
    required String key,
    required Map<String, String> options,
  }) => throw PlatformException(code: 'unavailable');

  @override
  Future<bool> containsKey({
    required String key,
    required Map<String, String> options,
  }) => throw PlatformException(code: 'unavailable');

  @override
  Future<void> delete({
    required String key,
    required Map<String, String> options,
  }) => throw PlatformException(code: 'unavailable');

  @override
  Future<Map<String, String>> readAll({
    required Map<String, String> options,
  }) => throw PlatformException(code: 'unavailable');

  @override
  Future<void> deleteAll({required Map<String, String> options}) =>
      throw PlatformException(code: 'unavailable');
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('almacén disponible (doble oficial del paquete)', () {
    setUp(() {
      FlutterSecureStorage.setMockInitialValues(<String, String>{});
    });

    test('escribir y leer el refresh token hace un viaje de ida y vuelta', () async {
      final SecureTokenStore store = SecureTokenStore();

      final TokenStoreWriteResult result = await store.writeRefreshToken(
        'a-refresh-token',
      );

      expect(result, TokenStoreWriteResult.saved);
      expect(await store.readRefreshToken(), 'a-refresh-token');
    });

    test('leer sin haber escrito nada devuelve null, no lanza', () async {
      final SecureTokenStore store = SecureTokenStore();

      expect(await store.readRefreshToken(), isNull);
    });

    test('clear borra el refresh token guardado', () async {
      final SecureTokenStore store = SecureTokenStore();
      await store.writeRefreshToken('a-refresh-token');

      await store.clear();

      expect(await store.readRefreshToken(), isNull);
    });

    test('clear sin nada guardado no lanza', () async {
      final SecureTokenStore store = SecureTokenStore();

      await store.clear();

      expect(await store.readRefreshToken(), isNull);
    });

    test('escribir de nuevo reemplaza el valor anterior', () async {
      final SecureTokenStore store = SecureTokenStore();
      await store.writeRefreshToken('first-token');

      await store.writeRefreshToken('second-token');

      expect(await store.readRefreshToken(), 'second-token');
    });
  });

  group(
    'ADR-0017 punto 4: el almacén no está disponible -- no se persiste '
    'nada, y se avisa con el resultado, nunca con una excepción',
    () {
      setUp(() {
        FlutterSecureStoragePlatform.instance =
            _UnavailableSecureStoragePlatform();
      });

      tearDown(() {
        // Deja el doble oficial puesto para el resto de la batería: nada
        // fuera de este grupo debería depender de este orden, pero es
        // barato dejarlo limpio.
        FlutterSecureStorage.setMockInitialValues(<String, String>{});
      });

      test('escribir no lanza: devuelve unavailable', () async {
        final SecureTokenStore store = SecureTokenStore();

        final TokenStoreWriteResult result = await store.writeRefreshToken(
          'a-refresh-token',
        );

        expect(result, TokenStoreWriteResult.unavailable);
      });

      test('leer no lanza: devuelve null', () async {
        final SecureTokenStore store = SecureTokenStore();

        expect(await store.readRefreshToken(), isNull);
      });

      test('borrar no lanza', () async {
        final SecureTokenStore store = SecureTokenStore();

        await store.clear();
      });
    },
  );
}
