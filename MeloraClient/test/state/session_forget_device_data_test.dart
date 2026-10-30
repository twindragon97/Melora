// M29 P12a (D-301): cerrar sesión y cambiar de servidor, por acción del usuario,
// borran del aparato la cola de escuchas y las preferencias de vista del usuario
// actual. Una sesión terminada por el servidor no borra nada.

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_secure_storage_platform_interface/flutter_secure_storage_platform_interface.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';

import '../support/session_harness.dart';

/// Almacén en memoria cuyo `delete` falla, para probar que no impide salir.
class _DeleteFailingPlatform extends FlutterSecureStoragePlatform {
  final Map<String, String> records = <String, String>{};

  @override
  Future<void> write({
    required String key,
    required String value,
    required Map<String, String> options,
  }) async => records[key] = value;

  @override
  Future<String?> read({
    required String key,
    required Map<String, String> options,
  }) async => records[key];

  @override
  Future<bool> containsKey({
    required String key,
    required Map<String, String> options,
  }) async => records.containsKey(key);

  @override
  Future<void> delete({
    required String key,
    required Map<String, String> options,
  }) async => throw StateError('disk');

  @override
  Future<Map<String, String>> readAll({
    required Map<String, String> options,
  }) async => records;

  @override
  Future<void> deleteAll({required Map<String, String> options}) async =>
      records.clear();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late FlutterSecureStorage storage;
  late SessionHarness harness;

  final List<String Function(String)> keyBuilders = <String Function(String)>[
    listenOutboxKey,
    playlistViewSortStoreKey,
    likedViewSortStoreKey,
    savedAlbumsViewStoreKey,
    followedArtistsViewStoreKey,
  ];

  Future<void> seed(String userId) async {
    for (final String Function(String) keyOf in keyBuilders) {
      await storage.write(key: keyOf(userId), value: '[]');
    }
  }

  Future<int> remaining(String userId) async {
    int count = 0;
    for (final String Function(String) keyOf in keyBuilders) {
      if (await storage.read(key: keyOf(userId)) != null) {
        count++;
      }
    }
    return count;
  }

  setUp(() async {
    FlutterSecureStorage.setMockInitialValues(<String, String>{});
    storage = const FlutterSecureStorage();
    harness = SessionHarness();
    addTearDown(harness.dispose);
    await harness.signIn('alice');
    await seed('user-alice');
    await seed('user-bob');
  });

  test(
    'signOut borra la cola y las vistas del usuario actual, no las de otro',
    () async {
      await harness.controller.signOut();

      expect(await remaining('user-alice'), 0);
      expect(await remaining('user-bob'), 5);
    },
  );

  test('changeServer borra la cola y las vistas del usuario actual', () async {
    await harness.controller.changeServer();

    expect(await remaining('user-alice'), 0);
    expect(await remaining('user-bob'), 5);
  });

  test(
    'revokeAllSessions borra la cola y las vistas del usuario actual',
    () async {
      await harness.controller.revokeAllSessions();

      expect(await remaining('user-alice'), 0);
      expect(await remaining('user-bob'), 5);
    },
  );

  test('onSessionEnded no borra nada', () async {
    await harness.controller.onSessionEnded();

    expect(harness.state.phase, ConnectionPhase.authRequired);
    expect(await remaining('user-alice'), 5);
    expect(await remaining('user-bob'), 5);
  });

  test('R0: refrescar el token del mismo usuario no pierde su cola', () async {
    harness.expiredAccessTokens.add('access-alice');
    await harness.probe();

    expect(harness.state.phase, ConnectionPhase.authenticated);
    expect(harness.requestsTo('/auth/refresh'), isNotEmpty);
    expect(await remaining('user-alice'), 5);
  });

  test('un fallo al borrar no impide salir ni activa forgetFailed', () async {
    final _DeleteFailingPlatform failing = _DeleteFailingPlatform();
    FlutterSecureStoragePlatform.instance = failing;
    await seed('user-alice');

    await harness.controller.signOut();

    expect(harness.state.phase, ConnectionPhase.authRequired);
    expect(harness.state.user, isNull);
    expect(harness.state.forgetFailed, isFalse);
  });
}
