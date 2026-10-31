// M29 CF-13: restos menores de la revisión y la auditoría. Sesión de punta a
// punta con el arnés real (ver `session_harness.dart`); usa `test`, no
// `testWidgets`.

import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/routing/desktop_history.dart';
import 'package:melora_client/data/api/refresh_response.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/session_ending.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';
import '../support/session_harness.dart';

Future<void> _settle() async {
  for (int i = 0; i < 5; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

List<String?> _logoutBearers(SessionHarness harness) => harness
    .requestsTo('/auth/logout')
    .map((RecordedRequest request) => request.authorization)
    .toList();

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('1: signIn cierra su sesión huérfana en cada retorno por época', () {
    test(
      'cambio de servidor y otro usuario durante el guardado: se cierra la de '
      'ana y nunca la de berta',
      () async {
        final FakeTokenStore store = FakeTokenStore();
        final SessionHarness harness = SessionHarness(tokenStore: store);
        addTearDown(harness.dispose);

        bool fired = false;
        store.duringOperation = (String operation) async {
          if (operation != 'writeRefreshToken' || fired) {
            return;
          }
          fired = true;
          await harness.controller.changeServer();
          await harness.signIn('berta');
        };

        await harness.signIn('ana', rememberDevice: true);
        await _settle();

        expect(fired, isTrue);
        expect(harness.state.tokens!.accessToken, 'access-berta');
        final List<String?> bearers = _logoutBearers(harness);
        // Uno de `changeServer` y otro de la sesión huérfana de signIn.
        expect(
          bearers.where((String? b) => b == 'Bearer access-ana'),
          hasLength(2),
          reason: '$bearers',
        );
        expect(bearers, isNot(contains('Bearer access-berta')));
      },
    );
  });

  test('cerrar sesión vacía el historial de escritorio: el siguiente usuario '
      'no puede volver a las páginas del anterior', () async {
    final SessionHarness harness = SessionHarness();
    addTearDown(harness.dispose);
    await harness.signIn('ana');
    harness.container.read(desktopHistoryProvider.notifier)
      ..recordLocation('/a')
      ..recordLocation('/b');
    expect(harness.container.read(desktopHistoryProvider).canGoBack, isTrue);

    await harness.controller.signOut();
    await _settle();

    final DesktopHistoryState history = harness.container.read(
      desktopHistoryProvider,
    );
    expect(history.entries, isEmpty);
    expect(history.canGoBack, isFalse);
  });

  group('2: «recordar» con la credencial de otro retenida', () {
    test('avisa de que la credencial anterior sigue en el aparato', () async {
      final FakeTokenStore store = FakeTokenStore()
        ..forcedClearResult = TokenStoreClearResult.retained;
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);

      await harness.signIn('berta', rememberDevice: true);
      await _settle();

      expect(harness.state.phase, ConnectionPhase.authenticated);
      expect(
        harness.container.read(toastControllerProvider).message,
        AppStrings.accountSavedSignInNotRemoved,
      );
    });
  });

  group('3: resume y un connect pedido durante su refresco', () {
    test(
      'el connect pendiente gana y la sesión del refresco se cierra',
      () async {
        final FakeTokenStore store = FakeTokenStore(
          initialRefreshToken: 'refresh-old',
        );
        await store.writeResumeInfo(
          const SessionResumeInfo(
            serverUrl: kHarnessServerUrl,
            userId: 'user-old',
            username: 'old',
            displayName: 'old',
          ),
        );
        // El handshake del primer intento (el de `resume`) responde; el del
        // `connect` pedido después se queda esperando hasta abrir [secondGate].
        final Completer<void> secondGate = Completer<void>();
        int handshakes = 0;
        final SessionHarness harness = SessionHarness(
          tokenStore: store,
          handshakeHandler: (String baseUrl) async {
            handshakes++;
            if (handshakes > 1) {
              await secondGate.future;
            }
            return alwaysSucceedingHandshakeHandler(baseUrl);
          },
        );
        addTearDown(harness.dispose);

        final HeldRequest refresh = harness.holdPath('/auth/refresh');
        final Future<void> resuming = harness.controller.resume();
        await refresh.entered;

        // Pedido durante el refresco y todavía sin instalar su época.
        final Future<void> connecting = harness.controller.connect(
          kHarnessServerUrl,
        );
        await _settle();
        refresh.release();
        await resuming;
        await _settle();
        expect(harness.state.phase, isNot(ConnectionPhase.authenticated));
        expect(harness.state.tokens, isNull);

        secondGate.complete();
        await connecting;
        await _settle();

        expect(harness.state.phase, ConnectionPhase.authRequired);
        expect(_logoutBearers(harness), contains('Bearer access-nobody-r1'));
      },
    );

    test(
      'CF-14: un connect pedido durante la escritura del token también gana',
      () async {
        final FakeTokenStore store = FakeTokenStore(
          initialRefreshToken: 'refresh-old',
        );
        await store.writeResumeInfo(
          const SessionResumeInfo(
            serverUrl: kHarnessServerUrl,
            userId: 'user-old',
            username: 'old',
            displayName: 'old',
          ),
        );
        final Completer<void> secondGate = Completer<void>();
        int handshakes = 0;
        final SessionHarness harness = SessionHarness(
          tokenStore: store,
          handshakeHandler: (String baseUrl) async {
            handshakes++;
            if (handshakes > 1) {
              await secondGate.future;
            }
            return alwaysSucceedingHandshakeHandler(baseUrl);
          },
        );
        addTearDown(harness.dispose);

        Future<void>? connecting;
        store.duringOperation = (String operation) async {
          if (operation == 'writeRefreshToken' && connecting == null) {
            connecting = harness.controller.connect(kHarnessServerUrl);
          }
        };

        await harness.controller.resume();
        await _settle();

        expect(connecting, isNotNull);
        expect(harness.state.phase, isNot(ConnectionPhase.authenticated));
        expect(harness.state.tokens, isNull);
        expect(_logoutBearers(harness), contains('Bearer access-nobody-r1'));
        secondGate.complete();
        await connecting;
      },
    );
  });

  group('4: «Sign out everywhere» y la época (CF-14)', () {
    test('el 200 de ana no borra el almacén de berta ni la expulsa', () async {
      final FakeTokenStore store = FakeTokenStore();
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);
      await harness.signIn('ana');

      final HeldRequest revoke = harness.holdPath('/revoke');
      final Future<bool> revoking = harness.controller.revokeAllSessions();
      await revoke.entered;

      await harness.controller.changeServer();
      await harness.signIn('berta', rememberDevice: true);
      final int clearsBefore = store.clearCalls;
      revoke.release();

      expect(await revoking, isFalse);
      await _settle();
      expect(harness.state.phase, ConnectionPhase.authenticated);
      expect(harness.state.tokens!.accessToken, 'access-berta');
      expect(store.clearCalls, clearsBefore);
      expect(store.hasRefreshToken, isTrue);
    });

    test('R0: el mismo usuario sigue saliendo como siempre', () async {
      final FakeTokenStore store = FakeTokenStore();
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);
      await harness.signIn('ana', rememberDevice: true);

      expect(await harness.controller.revokeAllSessions(), isTrue);
      await _settle();

      expect(harness.state.phase, isNot(ConnectionPhase.authenticated));
      expect(store.hasRefreshToken, isFalse);
    });

    test(
      '401 de sesión muerta: borra los datos del aparato del usuario',
      () async {
        final List<String> deletedKeys = <String>[];
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
            .setMockMethodCallHandler(
              const MethodChannel(
                'plugins.it_nomads.com/flutter_secure_storage',
              ),
              (MethodCall call) async {
                if (call.method == 'delete') {
                  deletedKeys.add('${(call.arguments as Map)['key']}');
                }
                return null;
              },
            );
        addTearDown(
          () => TestDefaultBinaryMessengerBinding
              .instance
              .defaultBinaryMessenger
              .setMockMethodCallHandler(
                const MethodChannel(
                  'plugins.it_nomads.com/flutter_secure_storage',
                ),
                null,
              ),
        );
        final SessionHarness harness = SessionHarness();
        addTearDown(harness.dispose);
        await harness.signIn('ana');
        harness.onRequest = (RequestOptions options) {
          final String path = options.uri.path;
          if (path.endsWith('/revoke')) {
            return tokenExpired401();
          }
          if (path.endsWith('/auth/refresh')) {
            return jsonBody(<String, dynamic>{'status': 401}, status: 401);
          }
          return null;
        };

        expect(await harness.controller.revokeAllSessions(), isTrue);
        await _settle();

        expect(harness.state.phase, isNot(ConnectionPhase.authenticated));
        expect(
          deletedKeys.where((String key) => key.endsWith('user-ana')),
          isNotEmpty,
          reason: '$deletedKeys',
        );
      },
    );
  });

  test(
    'CF-15: un 401 de otra petición antes del 200 no impide borrar lo prometido',
    () async {
      final List<String> deletedKeys = <String>[];
      const MethodChannel channel = MethodChannel(
        'plugins.it_nomads.com/flutter_secure_storage',
      );
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (MethodCall call) async {
            if (call.method == 'delete') {
              deletedKeys.add('${(call.arguments as Map)['key']}');
            }
            return null;
          });
      addTearDown(
        () => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
            .setMockMethodCallHandler(channel, null),
      );
      final SessionHarness harness = SessionHarness();
      addTearDown(harness.dispose);
      await harness.signIn('ana');

      final HeldRequest revoke = harness.holdPath('/revoke');
      final Future<bool> revoking = harness.controller.revokeAllSessions();
      await revoke.entered;
      // Otra petición de ana recibe auth.session_revoked: sube la época.
      await harness.controller.onSessionEnded();
      revoke.release();

      expect(await revoking, isTrue);
      await _settle();
      expect(harness.state.phase, isNot(ConnectionPhase.authenticated));
      expect(
        deletedKeys.where((String key) => key.endsWith('user-ana')),
        isNotEmpty,
        reason: '$deletedKeys',
      );
    },
  );

  test('CF-17: el 200 llega mientras onSessionEnded aún borra: se borra lo '
      'prometido', () async {
    final List<String> deletedKeys = <String>[];
    const MethodChannel channel = MethodChannel(
      'plugins.it_nomads.com/flutter_secure_storage',
    );
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, (MethodCall call) async {
          if (call.method == 'delete') {
            deletedKeys.add('${(call.arguments as Map)['key']}');
          }
          return null;
        });
    addTearDown(
      () => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, null),
    );
    final FakeTokenStore store = FakeTokenStore();
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);
    await harness.signIn('ana');

    final HeldRequest revoke = harness.holdPath('/revoke');
    final Future<bool> revoking = harness.controller.revokeAllSessions();
    await revoke.entered;
    // `clear()` retenido: la fase sigue `authenticated` y la bandera alta.
    final Completer<void> clearGate = Completer<void>();
    store.duringOperation = (String operation) async {
      if (operation == 'clear') {
        await clearGate.future;
      }
    };
    final Future<void> ending = harness.controller.onSessionEnded();
    await _settle();
    expect(harness.state.phase, ConnectionPhase.authenticated);
    expect(harness.container.read(sessionEndingProvider), isTrue);

    revoke.release();
    expect(await revoking, isTrue);
    clearGate.complete();
    await ending;
    await _settle();

    expect(
      deletedKeys.where((String key) => key.endsWith('user-ana')),
      isNotEmpty,
      reason: '$deletedKeys',
    );
  });

  group('5: rotación en la ventana de cierre (CF-14)', () {
    RefreshResponse rotated() => const RefreshResponse(
      accessToken: 'access-rotated',
      tokenType: 'Bearer',
      expiresInSeconds: 900,
      refreshToken: 'refresh-rotated',
      refreshExpiresInSeconds: 7776000,
      sessionId: 'session-ana',
    );

    test('con el cierre en curso no escribe en el almacén', () async {
      final FakeTokenStore store = FakeTokenStore();
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);
      await harness.signIn('ana', rememberDevice: true);
      final int writesBefore = store.operations
          .where((String op) => op == 'writeRefreshToken')
          .length;

      harness.container
          .read(sessionEndingProvider.notifier)
          .set(isEnding: true);
      await harness.controller.onTokensRefreshed(rotated());

      expect(
        store.operations.where((String op) => op == 'writeRefreshToken'),
        hasLength(writesBefore),
      );
    });

    test(
      'CF-15: con el cierre en curso la memoria recibe el token nuevo',
      () async {
        final FakeTokenStore store = FakeTokenStore();
        final SessionHarness harness = SessionHarness(tokenStore: store);
        addTearDown(harness.dispose);
        await harness.signIn('ana', rememberDevice: true);
        final int writesBefore = store.operations
            .where((String op) => op == 'writeRefreshToken')
            .length;

        harness.container
            .read(sessionEndingProvider.notifier)
            .set(isEnding: true);
        await harness.controller.onTokensRefreshed(rotated());

        expect(
          await harness.controller.currentRefreshToken(),
          'refresh-rotated',
        );
        expect(
          store.operations.where((String op) => op == 'writeRefreshToken'),
          hasLength(writesBefore),
        );
      },
    );

    test('R0: sin cierre en curso, la rotación se guarda', () async {
      final FakeTokenStore store = FakeTokenStore();
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);
      await harness.signIn('ana', rememberDevice: true);

      await harness.controller.onTokensRefreshed(rotated());

      expect(await store.readRefreshToken(), 'refresh-rotated');
    });
  });
}
