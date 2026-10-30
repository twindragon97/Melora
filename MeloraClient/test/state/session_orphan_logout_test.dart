// M29 P9 (`docs/specifications/m29-session-hardening.md` §3.6, OL-1 y OL-2):
// un par de tokens recién emitido que el cliente descarta se cierra en el
// servidor con **su** access token, por el `Dio` de login, y sin tocar la
// sesión de otro usuario.

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/session.dart';

import '../support/session_harness.dart';

/// Los `logout` que salieron con cabecera `Authorization`.
List<RecordedRequest> _bearerLogouts(SessionHarness harness) => harness
    .requestsTo('/auth/logout')
    .where((RecordedRequest request) => request.hasBearer)
    .toList();

Future<void> _settle() async {
  for (int i = 0; i < 5; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

ResponseBody _serverError() => jsonBody(<String, dynamic>{}, status: 500);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('OL-1: LoginSuccess descartado', () {
    test('changeServer durante el login: logout con su token, no con el de B',
        () async {
      final SessionHarness harness = SessionHarness();
      addTearDown(harness.dispose);
      final HeldRequest login = harness.holdPath('/auth/login');

      final Future<Object?> signingInAsAna = harness.signIn('ana');
      await login.entered;
      await harness.controller.changeServer();
      await harness.signIn('berta');
      expect(harness.state.phase, ConnectionPhase.authenticated);
      login.release();
      await signingInAsAna;
      await _settle();

      final List<RecordedRequest> logouts = _bearerLogouts(harness);
      expect(logouts, hasLength(1));
      expect(logouts.single.bearerToken, 'access-ana');
      expect(logouts.single.uri.origin, kHarnessServerUrl);
      // La sesión de B sigue entera.
      expect(harness.state.phase, ConnectionPhase.authenticated);
      expect(harness.state.tokens!.accessToken, 'access-berta');
    });

    test('bootstrap fallido: logout con el token del login, no el del estado',
        () async {
      final SessionHarness harness = SessionHarness();
      addTearDown(harness.dispose);
      harness.onRequest = (RequestOptions options) =>
          options.uri.path.endsWith('/me/bootstrap') ? _serverError() : null;

      await harness.signIn('ana');
      await _settle();

      expect(harness.state.phase, ConnectionPhase.authRequired);
      final List<RecordedRequest> logouts = _bearerLogouts(harness);
      expect(logouts, hasLength(1));
      expect(logouts.single.bearerToken, 'access-ana');
    });

    test('un logout que falla no cambia nada ni lanza', () async {
      final SessionHarness harness = SessionHarness();
      addTearDown(harness.dispose);
      harness.onRequest = (RequestOptions options) =>
          options.uri.path.endsWith('/auth/logout') ||
              options.uri.path.endsWith('/me/bootstrap')
          ? _serverError()
          : null;

      await harness.signIn('ana');
      await _settle();

      expect(harness.state.phase, ConnectionPhase.authRequired);
      expect(harness.state.tokens, isNull);
      expect(_bearerLogouts(harness), hasLength(1));
    });
  });

  group('OL-2: RefreshSuccess descartado en resume', () {
    test('changeServer durante el refresco: logout con el token refrescado',
        () async {
      final SessionHarness first = SessionHarness();
      await first.signIn('ana', rememberDevice: true);
      first.dispose();

      final SessionHarness harness = SessionHarness(
        tokenStore: first.tokenStore,
      );
      addTearDown(harness.dispose);
      final HeldRequest refresh = harness.holdPath('/auth/refresh');

      final Future<void> resuming = harness.controller.resume();
      await refresh.entered;
      await harness.controller.changeServer();
      refresh.release();
      await resuming;
      await _settle();

      final List<RecordedRequest> logouts = _bearerLogouts(harness);
      expect(logouts, hasLength(1));
      // El servidor de mentira de un arnés nuevo no recuerda quién hizo login.
      expect(logouts.single.bearerToken, 'access-nobody-r1');
      expect(logouts.single.uri.origin, kHarnessServerUrl);
    });
  });
}
