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

import 'dart:async';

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

/// Simula un almacén seguro que **no contesta**: ninguna operación completa
/// nunca. Es el caso real de `libsecret` abriendo un diálogo de desbloqueo
/// que nadie atiende, y el mismo síntoma que se vio en pruebas con el canal
/// de plataforma sin simular. Lanzar y colgarse son fallos distintos, y el
/// segundo es peor: una excepción se maneja, una espera infinita se propaga.
class _HangingSecureStoragePlatform extends FlutterSecureStoragePlatform {
  Future<T> _never<T>() => Completer<T>().future;

  @override
  Future<void> write({
    required String key,
    required String value,
    required Map<String, String> options,
  }) => _never<void>();

  @override
  Future<String?> read({
    required String key,
    required Map<String, String> options,
  }) => _never<String?>();

  @override
  Future<bool> containsKey({
    required String key,
    required Map<String, String> options,
  }) => _never<bool>();

  @override
  Future<void> delete({
    required String key,
    required Map<String, String> options,
  }) => _never<void>();

  @override
  Future<Map<String, String>> readAll({
    required Map<String, String> options,
  }) => _never<Map<String, String>>();

  @override
  Future<void> deleteAll({required Map<String, String> options}) =>
      _never<void>();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  _listenOutboxKeyTests();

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

  group(
    'el almacén no contesta: un plazo máximo lo convierte en "no disponible"',
    () {
      /// Corto a propósito: lo que se prueba es que **hay** plazo, no cuál.
      const Duration plazo = Duration(milliseconds: 50);

      setUp(() {
        FlutterSecureStoragePlatform.instance = _HangingSecureStoragePlatform();
      });

      tearDown(() {
        FlutterSecureStorage.setMockInitialValues(<String, String>{});
      });

      test('escribir se rinde y devuelve unavailable', () async {
        final SecureTokenStore store = SecureTokenStore(
          const FlutterSecureStorage(),
          plazo,
        );

        // Sin plazo, este `await` no termina nunca y con él se cuelga el
        // botón de login: la escritura ocurre dentro de `signIn`.
        expect(
          await store.writeRefreshToken('a-refresh-token'),
          TokenStoreWriteResult.unavailable,
        );
      });

      test('leer se rinde y devuelve null', () async {
        final SecureTokenStore store = SecureTokenStore(
          const FlutterSecureStorage(),
          plazo,
        );

        // Éste es el peor de los tres: la lectura ocurre en el arranque, así
        // que sin plazo la app no sale nunca de la pantalla de inicio.
        expect(await store.readRefreshToken(), isNull);
      });

      test('borrar se rinde sin lanzar', () async {
        final SecureTokenStore store = SecureTokenStore(
          const FlutterSecureStorage(),
          plazo,
        );

        await expectLater(store.clear(), completes);
      });

      test('escribir la información de reanudación se rinde', () async {
        final SecureTokenStore store = SecureTokenStore(
          const FlutterSecureStorage(),
          plazo,
        );

        expect(
          await store.writeResumeInfo(
            const SessionResumeInfo(
              serverUrl: 'http://localhost:8000',
              userId: 'u1',
              username: 'joel',
              displayName: 'Joel',
            ),
          ),
          TokenStoreWriteResult.unavailable,
        );
      });

      test('el identificador del aparato y la última dirección se rinden', () async {
        final SecureTokenStore store = SecureTokenStore(
          const FlutterSecureStorage(),
          plazo,
        );

        // Sin plazo, `connect()` espera `writeLastServerUrl` y el arranque
        // espera estas lecturas: la app se congela por un dato del aparato.
        expect(await store.readDeviceId(), isNull);
        expect(await store.readLastServerUrl(), isNull);
        expect(
          await store.writeDeviceId('device-1'),
          TokenStoreWriteResult.unavailable,
        );
        expect(
          await store.writeLastServerUrl('http://localhost:8000'),
          TokenStoreWriteResult.unavailable,
        );
      });

      test('leer la información de reanudación se rinde y devuelve null', () async {
        final SecureTokenStore store = SecureTokenStore(
          const FlutterSecureStorage(),
          plazo,
        );

        expect(await store.readResumeInfo(), isNull);
      });
    },
  );

  group(
    'información de reanudación (§8.4): sin ella, un refresco correcto no '
    'sabe a quién pintar',
    () {
      const SessionResumeInfo info = SessionResumeInfo(
        serverUrl: 'http://localhost:8000',
        userId: 'user-joel',
        username: 'joel',
        displayName: 'Joel',
      );

      setUp(() {
        FlutterSecureStorage.setMockInitialValues(<String, String>{});
      });

      test('escribirla y leerla hace un viaje de ida y vuelta', () async {
        final SecureTokenStore store = SecureTokenStore();

        expect(
          await store.writeResumeInfo(info),
          TokenStoreWriteResult.saved,
        );
        final SessionResumeInfo? leida = await store.readResumeInfo();
        expect(leida?.serverUrl, info.serverUrl);
        expect(leida?.userId, info.userId);
        expect(leida?.username, info.username);
        expect(leida?.displayName, info.displayName);
      });

      test('leer sin haber escrito nada devuelve null', () async {
        expect(await SecureTokenStore().readResumeInfo(), isNull);
      });

      test('un JSON corrupto devuelve null en vez de lanzar', () async {
        // Lo que hay en el almacén puede no ser lo que escribimos: una
        // versión anterior de la app, una escritura a medias, un disco con un
        // mal día. Reventar en el arranque por eso dejaría la app inservible
        // sin forma de salir.
        FlutterSecureStorage.setMockInitialValues(<String, String>{
          'melora.session_resume_info': 'esto no es json',
        });

        expect(await SecureTokenStore().readResumeInfo(), isNull);
      });

      test('un JSON válido pero incompleto se descarta', () async {
        // `isWellFormed`: sin servidor o sin usuario no hay nada que
        // reanudar, y pintar la app con huecos es peor que pedir la
        // contraseña.
        FlutterSecureStorage.setMockInitialValues(<String, String>{
          'melora.session_resume_info': '{"username": "joel"}',
        });

        expect(await SecureTokenStore().readResumeInfo(), isNull);
      });

      test('clear borra también la información de reanudación', () async {
        // ADR-0017 punto 6. Si sobreviviera al cierre de sesión, el arranque
        // siguiente intentaría reanudar una sesión que ya no existe.
        final SecureTokenStore store = SecureTokenStore();
        await store.writeRefreshToken('a-refresh-token');
        await store.writeResumeInfo(info);

        await store.clear();

        expect(await store.readRefreshToken(), isNull);
        expect(await store.readResumeInfo(), isNull);
      });
    },
  );
}

void _listenOutboxKeyTests() {
  group('clave de la cola de escuchas', () {
    test('un identificador sencillo da la clave del usuario', () {
      expect(listenOutboxKey('user-a'), 'melora.listen_outbox.user-a');
    });

    test('vacío o con caracteres raros se rechaza', () {
      for (final String bad in <String>['', 'a.b', 'a/b', 'a b', '../x']) {
        expect(() => listenOutboxKey(bad), throwsArgumentError, reason: bad);
      }
    });
  });
}
