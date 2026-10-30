// OR-1..OR-5 (M29 P4, `docs/specifications/m29-session-hardening.md` §3.1):
// el Bearer sólo sale hacia el origen del servidor de la sesión. Controlador,
// interceptor y repositorio reales sobre el arnés.

import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/server_origin.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/artwork_providers.dart';

import '../../support/session_harness.dart';

ServerArtwork _artwork(String template) => ServerArtwork(
  artworkId: 'a',
  state: ServerArtworkState.available,
  urlTemplate: template,
);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('OR-1 isSameServerOrigin', () {
    bool same(String a, String b) =>
        isSameServerOrigin(Uri.parse(a), Uri.parse(b));

    test(
      'mismo origen pese a mayúsculas, puerto por defecto, barra y ruta',
      () {
        expect(same('https://Music.Example', 'https://music.example'), isTrue);
        expect(
          same('https://music.example:443', 'https://music.example'),
          isTrue,
        );
        expect(
          same('http://music.example:80/', 'http://music.example'),
          isTrue,
        );
        expect(
          same('https://music.example/api/v1/x?y=1', 'https://music.example/'),
          isTrue,
        );
        expect(
          same('http://localhost:8080/', 'http://localhost:8080/api/v1/a'),
          isTrue,
        );
        expect(
          same('http://192.168.1.20:8080', 'http://192.168.1.20:8080/'),
          isTrue,
        );
      },
    );

    test('distinto esquema, host, puerto o usuario@host de otro servidor', () {
      expect(same('http://music.example', 'https://music.example'), isFalse);
      expect(same('https://music.example', 'https://other.example'), isFalse);
      expect(same('http://localhost:8080', 'http://localhost:8081'), isFalse);
      expect(
        same('https://music.example@evil.example', 'https://music.example'),
        isFalse,
      );
    });
  });

  group('OR-2/OR-4 interceptor', () {
    test(
      'OR-2: otro servidor no sale del adaptador y no cierra la sesión',
      () async {
        final SessionHarness harness = SessionHarness();
        addTearDown(harness.dispose);
        await harness.signIn('joel');
        final int before = harness.requests.length;
        final Dio dio = harness.container.read(sessionDioProvider);

        DioException? failure;
        try {
          await dio.get<dynamic>(
            'https://other.example/api/v1/me/probe?ticket=SECRET',
          );
        } on DioException catch (e) {
          failure = e;
        }
        expect(failure, isNotNull);
        expect(failure!.type, DioExceptionType.cancel);
        expect(failure.message, isNot(contains('SECRET')));
        expect(failure.message, isNot(contains('other.example')));
        expect(harness.requests.length, before);
        expect(harness.state.phase, ConnectionPhase.authenticated);
      },
    );

    test(
      'OR-2: el reintento tras refrescar, hacia el servidor propio, pasa',
      () async {
        final SessionHarness harness = SessionHarness();
        addTearDown(harness.dispose);
        await harness.signIn('joel');
        harness.expiredAccessTokens.add('access-joel');
        expect(await harness.probe(), 200);
        expect(
          harness.requestsTo('/me/probe').last.bearerToken,
          'access-joel-r1',
        );
      },
    );

    test('OR-4: URL malformada se rechaza, no se cuelga', () async {
      final SessionHarness harness = SessionHarness();
      addTearDown(harness.dispose);
      await harness.signIn('joel');
      final int before = harness.requests.length;
      final Dio dio = harness.container.read(sessionDioProvider);

      Object? error;
      try {
        await dio
            .get<dynamic>('https://exa mple.com:99999999/x')
            .timeout(const Duration(seconds: 5));
      } on Object catch (e) {
        error = e;
      }
      expect(error, isNotNull);
      expect(error, isNot(isA<TimeoutException>()));
      expect(harness.requests.length, before);
    });

    test(
      'OR-4: sin token sale sin Authorization, también si traía una',
      () async {
        final SessionHarness harness = SessionHarness();
        addTearDown(harness.dispose);
        await harness.connect();
        final Dio dio = harness.container.read(sessionDioProvider);

        await dio.get<dynamic>('${harness.serverUrl}/api/v1/me/probe');
        await dio.get<dynamic>(
          '${harness.serverUrl}/api/v1/me/probe',
          options: Options(
            headers: <String, dynamic>{'Authorization': 'Bearer stale'},
          ),
        );
        final List<RecordedRequest> probes = harness.requestsTo('/me/probe');
        expect(probes, hasLength(2));
        expect(probes[0].authorization, isNull);
        expect(probes[1].authorization, isNull);
      },
    );
  });

  group('OR-3 R0: el logout sale con el Bearer y el origen de la sesión', () {
    test('signOut', () async {
      final SessionHarness harness = SessionHarness();
      addTearDown(harness.dispose);
      await harness.signIn('joel');
      await harness.controller.signOut();
      final RecordedRequest logout = harness.requestsTo('/auth/logout').single;
      expect(logout.bearerToken, 'access-joel');
      expect(logout.uri.host, 'harness.example');
    });

    test('changeServer', () async {
      final SessionHarness harness = SessionHarness();
      addTearDown(harness.dispose);
      await harness.signIn('joel');
      await harness.controller.changeServer();
      final RecordedRequest logout = harness.requestsTo('/auth/logout').single;
      expect(logout.bearerToken, 'access-joel');
      expect(logout.uri.host, 'harness.example');
    });
  });

  group('OR-5 resolveArtworkUrl con la función compartida', () {
    test('relativa y absoluta del mismo servidor pasan', () {
      expect(
        resolveArtworkUrl(
          'http://localhost:8080/',
          _artwork('/api/v1/artwork/a/{profile}'),
          'p1',
        ),
        'http://localhost:8080/api/v1/artwork/a/p1',
      );
      expect(
        resolveArtworkUrl(
          'https://music.example',
          _artwork('https://music.example:443/x/{profile}'),
          'p1',
        ),
        'https://music.example/x/p1',
      );
    });

    test('otro servidor da null', () {
      expect(
        resolveArtworkUrl(
          'https://music.example',
          _artwork('https://evil.example/x/{profile}'),
          'p1',
        ),
        isNull,
      );
    });
  });
}
