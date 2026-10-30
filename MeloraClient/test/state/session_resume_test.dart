// M29 P8b (`docs/specifications/m29-session-hardening.md` §3.4, RS-1, RS-3,
// RS-4): `resume` captura la época al entrar, la rama 401 comprueba la época
// tras borrar, y dos `resume` a la vez comparten un solo refresco.

import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/session_ending.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';
import '../support/session_harness.dart';

/// Almacén cuya lectura del refresh token puede esperar o fallar.
class _ReadingStore extends FakeTokenStore {
  Completer<void>? readGate;
  Object? readError;

  @override
  Future<String?> readRefreshToken() async {
    final Object? error = readError;
    if (error != null) {
      readError = null;
      throw error;
    }
    final String? token = await super.readRefreshToken();
    await readGate?.future;
    return token;
  }

  /// Lo que quien espera ya tiene en la mano: un cambio de servidor durante
  /// la espera borra el almacén, pero no eso.
  SessionResumeInfo? pinnedResumeInfo;

  @override
  Future<SessionResumeInfo?> readResumeInfo() async =>
      pinnedResumeInfo ?? await super.readResumeInfo();
}

/// Un almacén con una sesión recordada, como la deja un login con
/// «recordar este dispositivo».
Future<_ReadingStore> _storeWithRememberedSession() async {
  final _ReadingStore store = _ReadingStore();
  final SessionHarness first = SessionHarness(tokenStore: store);
  await first.signIn('ana', rememberDevice: true);
  first.dispose();
  return store;
}

void _expectNothingLeft(SessionHarness harness, FakeTokenStore store) {
  expect(harness.state.phase, ConnectionPhase.disconnected);
  expect(harness.state.tokens, isNull);
  expect(store.hasRefreshToken, isFalse);
  expect(store.resumeInfo, isNull);
  expect(store.lastServerUrl, isNull);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('RS-1: changeServer en cada espera de resume', () {
    test('durante la lectura del almacén', () async {
      final _ReadingStore store = await _storeWithRememberedSession();
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);
      store.readGate = Completer<void>();
      store.pinnedResumeInfo = store.resumeInfo;

      final Future<void> resuming = harness.controller.resume();
      await harness.controller.changeServer();
      store.readGate!.complete();
      await resuming;

      _expectNothingLeft(harness, store);
    });

    test('durante el handshake', () async {
      final _ReadingStore store = await _storeWithRememberedSession();
      final Completer<void> gate = Completer<void>();
      final SessionHarness harness = SessionHarness(
        tokenStore: store,
        handshakeHandler: (String baseUrl) async {
          await gate.future;
          return HandshakeResult.success(buildHandshakeResponse());
        },
      );
      addTearDown(harness.dispose);

      final Future<void> resuming = harness.controller.resume();
      await Future<void>.delayed(Duration.zero);
      await harness.controller.changeServer();
      gate.complete();
      await resuming;

      _expectNothingLeft(harness, store);
    });

    test('durante el refresco', () async {
      final _ReadingStore store = await _storeWithRememberedSession();
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);
      final HeldRequest refresh = harness.holdPath('/auth/refresh');

      final Future<void> resuming = harness.controller.resume();
      await refresh.entered;
      await harness.controller.changeServer();
      refresh.release();
      await resuming;

      _expectNothingLeft(harness, store);
    });

    test('durante la escritura del token nuevo', () async {
      final _ReadingStore store = await _storeWithRememberedSession();
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);
      bool fired = false;
      store.duringOperation = (String operation) async {
        if (operation == 'writeRefreshToken' && !fired) {
          fired = true;
          await harness.controller.changeServer();
        }
      };

      await harness.controller.resume();

      expect(fired, isTrue);
      _expectNothingLeft(harness, store);
    });
  });

  test('RS-3: rama 401 con changeServer durante el borrado no pisa '
      'disconnected', () async {
    final _ReadingStore store = await _storeWithRememberedSession();
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);
    harness.onRequest = (RequestOptions options) =>
        options.uri.path.endsWith('/auth/refresh') ? tokenExpired401() : null;
    SessionState? afterChangeServer;
    bool fired = false;
    store.duringOperation = (String operation) async {
      if (operation == 'clear' && !fired) {
        fired = true;
        await harness.controller.changeServer();
        afterChangeServer = harness.state;
      }
    };

    await harness.controller.resume();

    expect(fired, isTrue);
    expect(harness.state.phase, ConnectionPhase.disconnected);
    // Si resume escribiera, `copyWith` crearía un estado nuevo.
    expect(identical(harness.state, afterChangeServer), isTrue);
    expect(harness.container.read(sessionEndingProvider), isFalse);
  });

  test('RS-3 R0: un 401 normal borra y pide contraseña sin mensaje', () async {
    final _ReadingStore store = await _storeWithRememberedSession();
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);
    harness.onRequest = (RequestOptions options) =>
        options.uri.path.endsWith('/auth/refresh') ? tokenExpired401() : null;

    await harness.controller.resume();

    expect(store.hasRefreshToken, isFalse);
    expect(harness.state.phase, ConnectionPhase.authRequired);
    expect(harness.state.rememberDevice, isFalse);
    expect(harness.state.errorMessage, isNull);
    expect(harness.container.read(sessionEndingProvider), isFalse);
  });

  test('RS-4: dos resume a la vez hacen un solo refresco', () async {
    final _ReadingStore store = await _storeWithRememberedSession();
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);
    final HeldRequest refresh = harness.holdPath('/auth/refresh');

    final Future<void> first = harness.controller.resume();
    final Future<void> second = harness.controller.resume();
    await refresh.entered;
    refresh.release();
    await Future.wait(<Future<void>>[first, second]);

    expect(harness.requestsTo('/auth/refresh'), hasLength(1));
    expect(harness.state.phase, ConnectionPhase.authenticated);
  });

  test('F8-1: bootstrap fallido en resume borra tokens, conserva la '
      'credencial y changeServer no envia logout', () async {
    final _ReadingStore store = await _storeWithRememberedSession();
    final SessionHarness harness = SessionHarness(tokenStore: store);
    addTearDown(harness.dispose);
    harness.onRequest = (RequestOptions options) =>
        options.uri.path.endsWith('/me/bootstrap')
        ? jsonBody(<String, dynamic>{}, status: 500)
        : null;

    await harness.controller.resume();

    expect(harness.state.tokens, isNull);
    expect(harness.state.rememberDevice, isFalse);
    expect(harness.state.errorMessage, AppStrings.loginProfileUnavailable);
    expect(store.hasRefreshToken, isTrue);

    await harness.probe().catchError((Object _) => null);
    expect(harness.requestsTo('/me/probe').last.hasBearer, isFalse);

    await harness.controller.changeServer();
    expect(harness.requestsTo('/auth/logout'), isEmpty);
  });

  test(
    'RS-4: si resume falla a medias, el siguiente no hereda el fallo',
    () async {
      final _ReadingStore store = await _storeWithRememberedSession();
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);
      store.readError = StateError('almacén caído');

      await expectLater(harness.controller.resume(), throwsStateError);
      await harness.controller.resume();

      expect(harness.state.phase, ConnectionPhase.authenticated);
    },
  );
}
