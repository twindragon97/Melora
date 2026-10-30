// M29 CF-12: tres defectos de cerrar sesión.
//  1. «Sign out everywhere» no borra nada si el servidor no confirma.
//  2. `signOut` no espera al servidor más que el tope, y una segunda llamada
//     comparte el cierre.
//  3. Los borrados del aparato corren en paralelo: con el almacén colgado salir
//     tarda un plazo, no la suma de cinco.
//
// Usa el arnés (Dio real, transporte en memoria): sólo con `test(...)`.

import 'dart:async';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_secure_storage_platform_interface/flutter_secure_storage_platform_interface.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';

import '../support/session_harness.dart';

/// Almacén cuyos borrados no terminan nunca: sólo salvan los plazos propios.
class _HangingDeletePlatform extends FlutterSecureStoragePlatform {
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
  }) => Completer<void>().future;

  @override
  Future<Map<String, String>> readAll({
    required Map<String, String> options,
  }) async => records;

  @override
  Future<void> deleteAll({required Map<String, String> options}) =>
      Completer<void>().future;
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
  });

  group('revokeAllSessions', () {
    test(
      'con el servidor caído no borra nada, sigue dentro y devuelve false',
      () async {
        harness.onRequest = (options) =>
            options.uri.path.endsWith('/sessions/revoke')
            ? jsonBody(<String, dynamic>{'ok': false}, status: 500)
            : null;

        final bool signedOut = await harness.controller.revokeAllSessions();

        expect(signedOut, isFalse);
        expect(harness.state.phase, ConnectionPhase.authenticated);
        expect(harness.state.user, isNotNull);
        expect(harness.state.tokens, isNotNull);
        expect(await remaining('user-alice'), 5);
      },
    );

    test('con el servidor conforme borra y devuelve true', () async {
      final bool signedOut = await harness.controller.revokeAllSessions();

      expect(signedOut, isTrue);
      expect(harness.state.phase, ConnectionPhase.authRequired);
      expect(await remaining('user-alice'), 0);
    });

    test('una sesión ya muerta (401) sale sin decir que falló', () async {
      harness.expiredAccessTokens.add('access-alice');
      harness.onRequest = (options) =>
          options.uri.path.endsWith('/auth/refresh')
          ? jsonBody(<String, dynamic>{
              'type': 'about:blank',
              'title': 'unauthorized',
              'status': 401,
              'detail': 'irrelevant',
              'code': 'auth.refresh_invalid',
              'request_id': 'req-harness',
            }, status: 401)
          : null;

      final bool signedOut = await harness.controller.revokeAllSessions();

      expect(harness.state.phase, ConnectionPhase.authRequired);
      expect(signedOut, isTrue);
    });
  });

  group('signOut', () {
    test('con el servidor colgado termina al tope y sale', () async {
      final HeldRequest held = harness.holdPath('/auth/logout');
      addTearDown(() => held.release());
      final Stopwatch clock = Stopwatch()..start();

      await harness.controller.signOut();

      expect(clock.elapsed, lessThan(const Duration(seconds: 4)));
      expect(clock.elapsed, greaterThanOrEqualTo(const Duration(seconds: 2)));
      expect(harness.state.phase, ConnectionPhase.authRequired);
    });

    test('una segunda pulsación comparte el cierre: un solo logout', () async {
      final Future<void> first = harness.controller.signOut();
      final Future<void> second = harness.controller.signOut();

      await Future.wait(<Future<void>>[first, second]);

      expect(harness.requestsTo('/auth/logout'), hasLength(1));
      expect(harness.state.phase, ConnectionPhase.authRequired);
    });
  });

  test(
    'con los cinco borrados colgados, salir tarda un plazo y no la suma',
    () async {
      FlutterSecureStoragePlatform.instance = _HangingDeletePlatform();
      final Stopwatch clock = Stopwatch()..start();

      await harness.controller.signOut();

      // Serie: 5 x 5 s = 25 s. En paralelo: ~5 s.
      expect(clock.elapsed, lessThan(const Duration(seconds: 12)));
      expect(harness.state.phase, ConnectionPhase.authRequired);
    },
    timeout: const Timeout(Duration(seconds: 40)),
  );
}
