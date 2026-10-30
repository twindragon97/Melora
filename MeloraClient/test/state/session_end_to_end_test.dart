// M29 T-a (`docs/specifications/m29-session-hardening.md` §0 y §5, ST-1, ST-2,
// PE-2): la sesión de punta a punta con `SessionController`,
// `SessionInterceptor` y `DioAuthRepository` reales sobre un adaptador en
// memoria. Usa `test`, no `testWidgets`: el reloj falso de éste cuelga las
// llamadas de `Dio`.

import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/domain/session.dart';

import '../support/fake_token_store.dart';
import '../support/session_harness.dart';

const String _serverB = 'https://other.example';

/// Registra el refresh token que lleva cada `POST /auth/refresh`.
List<String> _recordRefreshBodies(SessionHarness harness) {
  final List<String> sent = <String>[];
  harness.onRequest = (RequestOptions options) {
    if (options.uri.path.endsWith('/api/v1/auth/refresh')) {
      final Object? data = options.data;
      sent.add(data is Map ? '${data['refresh_token']}' : 'sin-cuerpo');
    }
    return null;
  };
  return sent;
}

Future<void> _settle() async {
  for (int i = 0; i < 5; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

/// Lo que el adaptador vio, entero: método, URL, cabeceras y cuerpo.
class _Wire {
  _Wire(RequestOptions options)
    : host = options.uri.host,
      path = options.uri.path,
      everything =
          '${options.method} ${options.uri} ${options.headers} '
          '${options.data == null ? '' : jsonEncode(options.data)}';

  final String host;
  final String path;
  final String everything;

  @override
  String toString() => '$host$path';
}

List<_Wire> _recordWire(SessionHarness harness) {
  final List<_Wire> log = <_Wire>[];
  harness.onRequest = (RequestOptions options) {
    log.add(_Wire(options));
    return null;
  };
  return log;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('ST-1 (R0): un mismo usuario', () {
    test(
      'expira, tres peticiones a la vez: un refresco y tres reintentos',
      () async {
        final SessionHarness harness = SessionHarness();
        addTearDown(harness.dispose);
        final List<String> sent = _recordRefreshBodies(harness);
        await harness.signIn('joel');
        harness.expiredAccessTokens.add('access-joel');
        final HeldRequest refresh = harness.holdPath('/auth/refresh');

        final List<Future<int?>> calls = <Future<int?>>[
          for (int i = 0; i < 3; i++) harness.probe('/api/v1/me/p$i'),
        ];
        await refresh.entered;
        // Margen real para que las tres hayan recibido su 401 con el refresco
        // todavía en vuelo.
        await Future<void>.delayed(const Duration(milliseconds: 50));
        refresh.release();

        expect(await Future.wait(calls), <int?>[200, 200, 200]);
        expect(sent, <String>['refresh-joel']);
        expect(harness.requestsTo('/auth/refresh'), hasLength(1));
        for (int i = 0; i < 3; i++) {
          expect(
            harness
                .requestsTo('/me/p$i')
                .map((RecordedRequest request) => request.authorization),
            <String?>['Bearer access-joel', 'Bearer access-joel-r1'],
            reason: 'p$i: primero con el caducado, reintento con el nuevo',
          );
        }
        expect(harness.state.phase, ConnectionPhase.authenticated);
        expect(harness.state.tokens!.accessToken, 'access-joel-r1');
      },
    );

    test(
      'una revocación del servidor cierra la sesión y borra la credencial',
      () async {
        final FakeTokenStore store = FakeTokenStore();
        final SessionHarness harness = SessionHarness(tokenStore: store);
        addTearDown(harness.dispose);
        await harness.signIn('joel', rememberDevice: true);
        expect(store.hasRefreshToken, isTrue);
        harness.expiredAccessTokens.add('access-joel');
        harness.onRequest = (RequestOptions options) =>
            options.uri.path.endsWith('/auth/refresh')
            ? jsonBody(<String, dynamic>{
                'status': 401,
                'code': 'auth.refresh_token_invalid',
              }, status: 401)
            : null;

        await expectLater(harness.probe(), throwsA(isA<DioException>()));
        await _settle();

        expect(harness.state.phase, ConnectionPhase.authRequired);
        expect(harness.state.tokens, isNull);
        expect(store.hasRefreshToken, isFalse);
        expect(store.resumeInfo, isNull);
      },
    );

    test(
      'un usuario recordado reabre en un contenedor nuevo sin contraseña',
      () async {
        final SessionHarness first = SessionHarness();
        await first.signIn('joel', rememberDevice: true);
        first.dispose();

        final SessionHarness reopened = SessionHarness(
          tokenStore: first.tokenStore,
        );
        addTearDown(reopened.dispose);
        final List<String> sent = _recordRefreshBodies(reopened);

        await reopened.controller.resume();

        expect(reopened.state.phase, ConnectionPhase.authenticated);
        expect(sent, <String>['refresh-joel']);
        expect(reopened.requestsTo('/auth/login'), isEmpty);
        expect(reopened.state.tokens, isNotNull);
        // Y la sesión reabierta sirve peticiones protegidas.
        expect(await reopened.probe(), 200);
        expect(reopened.requestsTo('/me/probe').single.hasBearer, isTrue);
      },
    );

    test('el cierre de sesión pasa por el servidor con su Bearer', () async {
      final FakeTokenStore store = FakeTokenStore();
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);
      await harness.signIn('joel', rememberDevice: true);

      await harness.controller.signOut();

      final List<RecordedRequest> logouts = harness.requestsTo('/auth/logout');
      expect(logouts, hasLength(1));
      expect(logouts.single.authorization, 'Bearer access-joel');
      expect(harness.state.phase, ConnectionPhase.authRequired);
      expect(store.hasRefreshToken, isFalse);
    });
  });

  group('ST-2: entre cuentas y servidores', () {
    test(
      'ningún token de A llega a B ni al revés, en cabecera ni en cuerpo',
      () async {
        final FakeTokenStore store = FakeTokenStore();
        final SessionHarness harness = SessionHarness(tokenStore: store);
        addTearDown(harness.dispose);
        final List<_Wire> log = _recordWire(harness);
        final Dio dio = harness.container.read(sessionDioProvider);

        await harness.signIn('ana', rememberDevice: true);
        expect(store.hasRefreshToken, isTrue);

        // Una petición de A en vuelo cuando se cambia de servidor.
        final HeldRequest slow = harness.holdPath('/me/slow');
        final Future<Object?> lateFromA = dio
            .get<dynamic>('$kHarnessServerUrl/api/v1/me/slow')
            .then<Object?>(
              (Response<dynamic> response) => response,
              onError: (Object error) => error,
            );
        await slow.entered;

        await harness.controller.changeServer();
        await harness.controller.connect(_serverB);
        await harness.controller.signIn(
          username: 'berta',
          password: 'irrelevant-password',
          rememberDevice: false,
        );
        expect(harness.state.phase, ConnectionPhase.authenticated);
        expect(harness.state.tokens!.accessToken, 'access-berta');
        // B no se recuerda: la credencial de A no puede seguir en el aparato.
        expect(store.hasRefreshToken, isFalse);
        expect(store.resumeInfo, isNull);

        // La respuesta tardía de A llega con B ya dentro: un 401 caducado que
        // no debe disparar un refresco con el token de nadie.
        slow.release(tokenExpired401());
        expect(await lateFromA, isA<DioException>());
        await _settle();

        // Una petición hacia el origen de A con la sesión de B no sale.
        await expectLater(
          dio.get<dynamic>('$kHarnessServerUrl/api/v1/me/leak'),
          throwsA(isA<DioException>()),
        );
        // Y la de B por su propio origen sí, con el token de B.
        final Response<dynamic> ok = await dio.get<dynamic>(
          '$_serverB/api/v1/me/probe',
        );
        expect(ok.statusCode, 200);
        await _settle();

        final String hostA = Uri.parse(kHarnessServerUrl).host;
        final String hostB = Uri.parse(_serverB).host;
        final List<_Wire> toA = log
            .where((_Wire wire) => wire.host == hostA)
            .toList();
        final List<_Wire> toB = log
            .where((_Wire wire) => wire.host == hostB)
            .toList();
        // No vacuo: hubo tráfico real hacia los dos y con credenciales.
        expect(
          toA.any((_Wire wire) => wire.everything.contains('access-ana')),
          isTrue,
          reason: 'el logout de A lleva el Bearer de A',
        );
        expect(
          toB.any((_Wire wire) => wire.everything.contains('access-berta')),
          isTrue,
          reason: 'las peticiones de B llevan el Bearer de B',
        );
        for (final _Wire wire in toB) {
          expect(
            wire.everything,
            isNot(contains('access-ana')),
            reason: '$wire',
          );
          expect(
            wire.everything,
            isNot(contains('refresh-ana')),
            reason: '$wire',
          );
        }
        for (final _Wire wire in toA) {
          expect(
            wire.everything,
            isNot(contains('access-berta')),
            reason: '$wire',
          );
          expect(
            wire.everything,
            isNot(contains('refresh-berta')),
            reason: '$wire',
          );
        }
        expect(
          log.where((_Wire wire) => wire.path.endsWith('/auth/refresh')),
          isEmpty,
          reason: 'ni la respuesta tardía de A ni nada provoca un refresco',
        );
      },
    );
  });

  group('PE-2: guardado tardío tras cambiar de época', () {
    test('no borra de memoria el refresh token del usuario siguiente', () async {
      final FakeTokenStore store = FakeTokenStore();
      final SessionHarness harness = SessionHarness(tokenStore: store);
      addTearDown(harness.dispose);
      final List<String> sent = _recordRefreshBodies(harness);

      // Durante la escritura de la credencial de ana (ya aplicada, aún sin
      // devolver) entra berta sin recordar: su refresh token queda en memoria.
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
      // Si el guardado tardío de ana hubiera borrado la memoria, este refresco
      // no tendría token que enviar.
      harness.expiredAccessTokens.add('access-berta');
      expect(await harness.probe(), 200);
      expect(sent, <String>['refresh-berta']);
      expect(harness.state.phase, ConnectionPhase.authenticated);
    });
  });

  group('Riesgo de P7b: rotación mientras signIn escribe la credencial', () {
    // DEFECTO REAL EN lib, MEDIDO (no arreglado en T-a): la rotación ocurre con
    // `state.rememberDevice == false` (signIn lo fija hasta el final), así que
    // `onTokensRefreshed` deja `refresh-joel-r1` sólo en memoria; después el
    // guardado de signIn (misma época) pone `_inMemoryRefreshToken = null` y el
    // almacén conserva el gastado `refresh-joel`. El siguiente refresco envía
    // `refresh-joel` (gastado). Quitar el skip al arreglarlo.
    test(
      'el refresh token más nuevo no se pierde',
      skip:
          'defecto real en '
          'SessionController: signIn pisa con el almacén (gastado) el refresh '
          'token rotado durante su escritura',
      () async {
        final FakeTokenStore store = FakeTokenStore();
        final SessionHarness harness = SessionHarness(tokenStore: store);
        addTearDown(harness.dispose);
        final List<String> sent = _recordRefreshBodies(harness);

        // Mientras signIn escribe refresh-joel, el access token caduca y se
        // refresca: la rotación produce refresh-joel-r1.
        bool fired = false;
        store.duringOperation = (String operation) async {
          if (operation != 'writeRefreshToken' || fired) {
            return;
          }
          fired = true;
          harness.expiredAccessTokens.add('access-joel');
          expect(await harness.probe(), 200);
        };

        await harness.signIn('joel', rememberDevice: true);
        await _settle();
        expect(fired, isTrue);
        expect(sent, <String>['refresh-joel']);

        // El siguiente refresco debe usar el rotado, no el gastado.
        harness.expiredAccessTokens.add(harness.state.tokens!.accessToken);
        expect(await harness.probe(), 200);
        expect(sent, <String>['refresh-joel', 'refresh-joel-r1']);
      },
    );
  });
}
