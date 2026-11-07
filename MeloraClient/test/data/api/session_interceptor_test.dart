// Pruebas de `SessionInterceptor` (`docs/specifications/m4-sessions.md`
// §8.2, R-C1 a R-C8). Transporte simulado (`HttpClientAdapter` de `dio`,
// mismo patrón que `auth_repository_test.dart`): nunca abre un socket de
// verdad, así que "peticiones concurrentes" aquí son concurrencia real de
// Dart (varias peticiones en vuelo a la vez sobre el mismo `Dio`), no una
// simulación secuencial disfrazada.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/refresh_response.dart';
import 'package:melora_client/data/api/session_interceptor.dart';

/// Doble del transporte de `dio`, igual que en `auth_repository_test.dart`:
/// cada prueba decide, por petición, qué responde o qué lanza. Cuenta las
/// llamadas por ruta para poder afirmar "exactamente una" (R-C1) o "como
/// mucho un reintento" (R-C3).
class _FakeAdapter implements HttpClientAdapter {
  _FakeAdapter(this._handler);

  final FutureOr<ResponseBody> Function(RequestOptions options) _handler;

  final List<RequestOptions> requests = <RequestOptions>[];

  /// La cabecera `Authorization` **en el momento del envío**, congelada.
  ///
  /// `requests` guarda el propio `RequestOptions`, y el interceptor lo
  /// **muta** al reintentar: mirar su cabecera después de que todo termine
  /// enseña el último token, no el que viajó. Una prueba que afirmara sobre
  /// eso estaría comprobando el final de la historia creyendo comprobar el
  /// principio.
  final List<String?> authorizationHeaders = <String?>[];

  int callsTo(String pathFragment) =>
      requests.where((RequestOptions r) => r.path.contains(pathFragment)).length;

  int callsCarrying(String authorizationValue) => authorizationHeaders
      .where((String? header) => header == authorizationValue)
      .length;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    authorizationHeaders.add(options.headers['Authorization'] as String?);
    return _handler(options);
  }

  @override
  void close({bool force = false}) {}
}

ResponseBody _jsonResponse(int statusCode, Map<String, dynamic> body) {
  return ResponseBody.fromString(
    jsonEncode(body),
    statusCode,
    headers: <String, List<String>>{
      Headers.contentTypeHeader: <String>['application/problem+json'],
    },
  );
}

Map<String, dynamic> _sessionErrorBody(String code) {
  return <String, dynamic>{
    'type': 'about:blank',
    'title': 'unauthorized',
    'status': 401,
    'detail': 'irrelevant',
    'code': code,
    'request_id': 'req-test',
  };
}

Map<String, dynamic> _validRefreshBody({
  String accessToken = 'new-access-token',
  String refreshToken = 'new-refresh-token',
  String sessionId = 'session-test',
}) {
  return <String, dynamic>{
    'access_token': accessToken,
    'token_type': 'Bearer',
    'expires_in': 900,
    'refresh_token': refreshToken,
    'refresh_expires_in': 7776000,
    'session_id': sessionId,
  };
}

const String _refreshPath = '/api/v1/auth/refresh';
const String _protectedPath = '/api/v1/protected/resource';
const String _baseUrl = 'https://music.melora.io';

bool _isRefreshRequest(RequestOptions options) =>
    options.path.contains(_refreshPath);

/// Doble de `SessionAuthenticator`: registra cada llamada para que las
/// pruebas puedan afirmar sobre ellas, y guarda el estado exactamente como
/// lo haría `SessionController` (access token en memoria, refresh token
/// "persistido" en un campo también en memoria -- el almacén seguro de
/// verdad lo prueba `token_store_test.dart`, no esto).
class _FakeAuthenticator implements SessionAuthenticator {
  _FakeAuthenticator({
    String? accessToken = 'expired-access-token',
    String? refreshToken = 'valid-refresh-token',
  }) : _accessToken = accessToken,
       _refreshToken = refreshToken;

  String? _accessToken;
  String? _refreshToken;

  int onSessionEndedCalls = 0;
  int onTokensRefreshedCalls = 0;

  /// Se ejecuta al recibir un refresco correcto (CF-5): permite cambiar de
  /// época justo después de la comprobación de `_performRefresh`.
  void Function()? onRefreshedHook;
  final List<String> accessTokenHistory = <String>[];

  @override
  String? get accessToken => _accessToken;

  @override
  Future<String?> currentRefreshToken() async => _refreshToken;

  @override
  Future<void> onTokensRefreshed(RefreshResponse tokens) async {
    onTokensRefreshedCalls++;
    _accessToken = tokens.accessToken;
    _refreshToken = tokens.refreshToken;
    accessTokenHistory.add(tokens.accessToken);
    onRefreshedHook?.call();
  }

  @override
  Future<void> onSessionEnded() async {
    onSessionEndedCalls++;
    _accessToken = null;
    _refreshToken = null;
  }

  @override
  Future<void> onAccountDisabled() => onSessionEnded();
}

/// Junta interceptor, `Dio`, adaptador falso y autenticador falso: lo mismo
/// para cada prueba, salvo lo que cada una decide que responde el
/// transporte.
class _Harness {
  factory _Harness(
    FutureOr<ResponseBody> Function(RequestOptions options) handler, {
    _FakeAuthenticator? authenticator,
    int Function()? sessionEpoch,
  }) {
    final _FakeAdapter adapter = _FakeAdapter(handler);
    final Dio dio = createMeloraDio(platformName: 'windows');
    dio.httpClientAdapter = adapter;
    final AuthRepository authRepository = DioAuthRepository(dio);
    final _FakeAuthenticator auth = authenticator ?? _FakeAuthenticator();
    dio.interceptors.add(
      SessionInterceptor(
        dio: dio,
        authenticator: auth,
        authRepository: authRepository,
        currentServerUrl: () => _baseUrl,
        sessionEpoch: sessionEpoch,
      ),
    );
    return _Harness._(dio, adapter, auth);
  }

  _Harness._(this.dio, this.adapter, this.authenticator);

  final Dio dio;
  final _FakeAdapter adapter;
  final _FakeAuthenticator authenticator;

  Future<Response<dynamic>> getProtected() =>
      dio.get<dynamic>('$_baseUrl$_protectedPath');
}

void main() {
  group('R-C1: refresco único bajo varios 401 concurrentes', () {
    test(
      'cinco peticiones que reciben 401 a la vez producen exactamente un '
      'POST /auth/refresh',
      () async {
        final _Harness harness = _Harness((RequestOptions options) async {
          if (_isRefreshRequest(options)) {
            return _jsonResponse(200, _validRefreshBody());
          }
          final String? auth = options.headers['Authorization'] as String?;
          if (auth == 'Bearer new-access-token') {
            return _jsonResponse(200, <String, dynamic>{'ok': true});
          }
          return _jsonResponse(401, _sessionErrorBody('auth.token_expired'));
        });

        // Concurrencia real: las cinco arrancan en el mismo turno del event
        // loop, antes de que ninguna haya resuelto nada.
        final List<Future<Response<dynamic>>> inFlight = List.generate(
          5,
          (_) => harness.getProtected(),
        );
        final List<Response<dynamic>> results = await Future.wait(inFlight);

        expect(harness.adapter.callsTo(_refreshPath), 1);
        for (final Response<dynamic> response in results) {
          expect(response.statusCode, 200);
        }
        expect(harness.authenticator.onTokensRefreshedCalls, 1);
      },
    );
  });

  group('R-C2: cola durante el refresco', () {
    test(
      'una petición que empieza con un refresco en vuelo espera y sale con '
      'el token nuevo, sin disparar un segundo refresco',
      () async {
        final Completer<void> refreshStarted = Completer<void>();
        final Completer<void> allowRefreshToFinish = Completer<void>();

        final _Harness harness = _Harness((RequestOptions options) async {
          if (_isRefreshRequest(options)) {
            if (!refreshStarted.isCompleted) {
              refreshStarted.complete();
            }
            await allowRefreshToFinish.future;
            return _jsonResponse(200, _validRefreshBody());
          }
          final String? auth = options.headers['Authorization'] as String?;
          if (auth == 'Bearer new-access-token') {
            return _jsonResponse(200, <String, dynamic>{'ok': true});
          }
          return _jsonResponse(401, _sessionErrorBody('auth.token_expired'));
        });

        // Dispara el refresco con una primera petición que aún no se espera.
        final Future<Response<dynamic>> first = harness.getProtected();
        await refreshStarted.future;

        // Empieza mientras el refresco sigue en vuelo (`allowRefreshToFinish`
        // no se ha completado todavía): su `onRequest` debe esperar.
        final Future<Response<dynamic>> duringRefresh = harness
            .getProtected();
        // Hay que darle tiempo a llegar a su `await`: `getProtected` devuelve
        // el futuro antes de que la cadena de interceptores empiece. Sin esta
        // pausa la aserción de abajo se evaluaba antes de que la petición
        // hiciera nada, así que era cierta por construcción -- con cola y sin
        // ella. Señalado en la revisión de M4.
        await Future<void>.delayed(const Duration(milliseconds: 20));

        // Con la cola puesta, la segunda petición sigue parada esperando al
        // refresco y no ha tocado el transporte. Sin ella, ya habría salido.
        expect(harness.adapter.callsTo(_protectedPath), 1);

        allowRefreshToFinish.complete();
        final List<Response<dynamic>> results = await Future.wait(<
          Future<Response<dynamic>>
        >[first, duringRefresh]);

        expect(harness.adapter.callsTo(_refreshPath), 1);
        for (final Response<dynamic> response in results) {
          expect(response.statusCode, 200);
        }

        // Lo que R-C2 promete de verdad, y lo que las aserciones de arriba
        // **no** comprobaban: que solo una petición salió con el token
        // caducado, la que descubrió que lo estaba. Sin la cola, la segunda
        // también saldría con él, recibiría su propio `401`, se uniría al
        // mismo refresco en vuelo y reintentaría: el recuento de refrescos
        // seguiría siendo 1 y las dos respuestas seguirían siendo `200`, así
        // que la prueba pasaba igual con R-C2 desactivado. Señalado en la
        // revisión de M4.
        expect(
          harness.adapter.callsCarrying('Bearer expired-access-token'),
          1,
          reason: 'una petición esperó mal y salió con el token ya caducado',
        );
      },
    );

    test(
      'si el refresco acaba en sesión muerta, la petición en cola se rechaza '
      'sin salir a la red y sin volver a matar la sesión',
      () async {
        final Completer<void> refreshStarted = Completer<void>();
        final Completer<void> allowRefreshToFinish = Completer<void>();

        final _Harness harness = _Harness((RequestOptions options) async {
          if (_isRefreshRequest(options)) {
            if (!refreshStarted.isCompleted) {
              refreshStarted.complete();
            }
            await allowRefreshToFinish.future;
            return _jsonResponse(401, _sessionErrorBody('auth.session_revoked'));
          }
          return _jsonResponse(401, _sessionErrorBody('auth.token_expired'));
        });

        final Future<Response<dynamic>> first = harness.getProtected();
        await refreshStarted.future;
        final Future<Response<dynamic>> queued = harness.getProtected();
        // `getProtected` devuelve el futuro antes de que la cadena de
        // interceptores haya llegado a su `await`. Sin esta pausa, el refresco
        // podía terminar y limpiar el candado antes de que la petición en cola
        // llegara a mirarlo, y entonces salía a la red por un camino distinto
        // del que esta prueba quiere ejercer.
        await Future<void>.delayed(const Duration(milliseconds: 20));

        allowRefreshToFinish.complete();
        await expectLater(first, throwsA(isA<DioException>()));
        await expectLater(queued, throwsA(isA<DioException>()));

        // R-C5: "las peticiones en cola fallan con un error de dominio y no
        // se reintentan". Antes seguían adelante sin token, el servidor
        // devolvía `401 auth.token_missing` y **cada una** repetía el borrado
        // del almacén y la limpieza del estado del usuario.
        expect(
          harness.adapter.callsTo(_protectedPath),
          1,
          reason: 'la petición en cola salió a la red con la sesión ya muerta',
        );
        expect(harness.authenticator.onSessionEndedCalls, 1);
      },
    );
  });

  group('R-C3: un solo reintento por petición', () {
    test(
      'un servidor que responde 401 siempre produce un refresco, un '
      'reintento, y después un error de dominio -- sin un segundo refresco',
      () async {
        final _Harness harness = _Harness((RequestOptions options) async {
          if (_isRefreshRequest(options)) {
            return _jsonResponse(200, _validRefreshBody());
          }
          return _jsonResponse(401, _sessionErrorBody('auth.token_expired'));
        });

        await expectLater(
          harness.getProtected(),
          throwsA(isA<DioException>()),
        );

        expect(harness.adapter.callsTo(_refreshPath), 1);
        expect(harness.adapter.callsTo(_protectedPath), 2);
        expect(harness.authenticator.onSessionEndedCalls, 1);
      },
    );
  });

  group('R-C4: sin recursión sobre la propia llamada de refresco', () {
    test('un 401 en /auth/refresh no dispara otro refresco', () async {
      final _Harness harness = _Harness((RequestOptions options) async {
        if (_isRefreshRequest(options)) {
          return _jsonResponse(
            401,
            _sessionErrorBody('auth.refresh_token_invalid'),
          );
        }
        return _jsonResponse(401, _sessionErrorBody('auth.token_expired'));
      });

      await expectLater(harness.getProtected(), throwsA(isA<DioException>()));

      // Un solo intento de refresco, no uno por cada 401 que ese intento
      // provoca sobre sí mismo.
      expect(harness.adapter.callsTo(_refreshPath), 1);
      expect(harness.authenticator.onSessionEndedCalls, 1);
    });
  });

  group('R-C5: muerte de sesión', () {
    test(
      '401 auth.session_revoked en la petición original termina la sesión '
      'de inmediato, sin intentar refrescar',
      () async {
        final _Harness harness = _Harness((RequestOptions options) async {
          if (_isRefreshRequest(options)) {
            fail('no debería intentarse un refresco para session_revoked');
          }
          return _jsonResponse(401, _sessionErrorBody('auth.session_revoked'));
        });

        await expectLater(harness.getProtected(), throwsA(isA<DioException>()));

        expect(harness.adapter.callsTo(_refreshPath), 0);
        expect(harness.authenticator.onSessionEndedCalls, 1);
      },
    );

    test(
      '401 de cualquier código al refrescar también termina la sesión',
      () async {
        final _Harness harness = _Harness((RequestOptions options) async {
          if (_isRefreshRequest(options)) {
            return _jsonResponse(401, _sessionErrorBody('auth.session_revoked'));
          }
          return _jsonResponse(401, _sessionErrorBody('auth.token_expired'));
        });

        await expectLater(harness.getProtected(), throwsA(isA<DioException>()));

        expect(harness.authenticator.onSessionEndedCalls, 1);
        expect(harness.authenticator.accessToken, isNull);
      },
    );
  });

  group('R-C6: un fallo de transporte no mata la sesión', () {
    test(
      'un timeout en el refresco conserva el refresh token y no cierra la '
      'sesión; la petición original llega como inalcanzable',
      () async {
        final _Harness harness = _Harness((RequestOptions options) async {
          if (_isRefreshRequest(options)) {
            throw DioException(
              requestOptions: options,
              type: DioExceptionType.connectionTimeout,
            );
          }
          return _jsonResponse(401, _sessionErrorBody('auth.token_expired'));
        });

        DioException? thrown;
        try {
          await harness.getProtected();
        } on DioException catch (exception) {
          thrown = exception;
        }

        expect(thrown, isNotNull);
        // Sin respuesta: es exactamente lo que el resto de la app ya trata
        // como "inalcanzable" (mismo criterio que `LoginUnreachable`).
        expect(thrown!.response, isNull);
        expect(harness.authenticator.onSessionEndedCalls, 0);
        expect(
          await harness.authenticator.currentRefreshToken(),
          'valid-refresh-token',
        );
        expect(harness.authenticator.accessToken, isNotNull);
      },
    );

    test(
      'un 5xx al refrescar tampoco mata la sesión (no es un 401)',
      () async {
        final _Harness harness = _Harness((RequestOptions options) async {
          if (_isRefreshRequest(options)) {
            return _jsonResponse(503, <String, dynamic>{
              'code': 'unavailable',
            });
          }
          return _jsonResponse(401, _sessionErrorBody('auth.token_expired'));
        });

        await expectLater(harness.getProtected(), throwsA(isA<DioException>()));

        expect(harness.authenticator.onSessionEndedCalls, 0);
        expect(
          await harness.authenticator.currentRefreshToken(),
          'valid-refresh-token',
        );
      },
    );
  });

  group('R-C7: nada de credenciales en un volcado de depuración', () {
    test('RefreshResponse.toString() no expone ni el access ni el refresh '
        'token', () {
      const RefreshResponse response = RefreshResponse(
        accessToken: 'super-secret-access-token',
        tokenType: 'Bearer',
        expiresInSeconds: 900,
        refreshToken: 'super-secret-refresh-token',
        refreshExpiresInSeconds: 7776000,
        sessionId: 'session-test',
      );

      final String text = response.toString();
      expect(text, isNot(contains('super-secret-access-token')));
      expect(text, isNot(contains('super-secret-refresh-token')));
    });

    test(
      'un ciclo completo de refresco no imprime ninguno de los dos secretos '
      'en la salida de depuración',
      () async {
        final List<String> printed = <String>[];
        final _Harness harness = _Harness((RequestOptions options) async {
          if (_isRefreshRequest(options)) {
            return _jsonResponse(
              200,
              _validRefreshBody(
                accessToken: 'debug-secret-access',
                refreshToken: 'debug-secret-refresh',
              ),
            );
          }
          final String? auth = options.headers['Authorization'] as String?;
          if (auth == 'Bearer debug-secret-access') {
            return _jsonResponse(200, <String, dynamic>{'ok': true});
          }
          return _jsonResponse(401, _sessionErrorBody('auth.token_expired'));
        });

        await runZoned(
          () async {
            await harness.getProtected();
          },
          zoneSpecification: ZoneSpecification(
            print: (Zone self, ZoneDelegate parent, Zone zone, String line) =>
                printed.add(line),
          ),
        );

        for (final String line in printed) {
          expect(line, isNot(contains('debug-secret-access')));
          expect(line, isNot(contains('debug-secret-refresh')));
        }
      },
    );
  });

  group('R-C8: sin refresco proactivo', () {
    test(
      'sin ningún 401 de por medio, no se llama a /auth/refresh en '
      'absoluto',
      () async {
        final _Harness harness = _Harness((RequestOptions options) async {
          if (_isRefreshRequest(options)) {
            fail('R-C8: no debería haber refresco sin un 401 antes');
          }
          return _jsonResponse(200, <String, dynamic>{'ok': true});
        });

        final Response<dynamic> response = await harness.getProtected();

        expect(response.statusCode, 200);
        expect(harness.adapter.callsTo(_refreshPath), 0);
      },
    );
  });

  group('R-C4: el guardia de onError, con el código que sí lo distingue', () {
    test(
      'un 401 auth.token_expired en la **propia** llamada de refresco no '
      'dispara otro refresco',
      () async {
        // La prueba que ya había usaba `auth.refresh_token_invalid`, y con
        // ese código quitar el guardia de `onError` no cambia nada: cualquier
        // `401` que no sea `token_expired` va derecho a `onSessionEnded`. El
        // único código que llega a la rama de refrescar es `token_expired`,
        // así que es el único que puede demostrar que el guardia existe.
        // Sin él, cada refresco fallido dispararía otro, sin fondo.
        final _Harness harness = _Harness((RequestOptions options) async {
          return _jsonResponse(401, _sessionErrorBody('auth.token_expired'));
        });

        await expectLater(harness.getProtected(), throwsA(isA<DioException>()));

        expect(
          harness.adapter.callsTo(_refreshPath),
          1,
          reason: 'el refresco se llamó a sí mismo',
        );
      },
    );
  });

  group('un token que una rotación acaba de sustituir se refresca, no mata la sesión', () {
    test(
      'un 401 auth.token_invalid refresca una vez y reintenta, como token_expired',
      () async {
        // Lo que le pasó al owner el 2026-09-27, reproducido primero contra
        // el servidor real: si una petición ya va de camino cuando otra rota
        // la credencial, llega con un access token que **no ha caducado pero
        // ya no existe**, y el servidor responde `auth.token_invalid`.
        //
        // El interceptor lo trataba como sesión muerta: ni reintentaba ni
        // preguntaba, borraba el almacén seguro y vaciaba el estado. Desde
        // fuera se veía como "cerré una sesión y desaparecieron las dos sin
        // que se revocara ninguna".
        //
        // Desde el punto de vista del cliente, "tu token no existe" y "tu
        // token caducó" piden lo mismo: un refresco. Si el refresh token
        // tampoco vale, ese refresco devuelve 401 y **entonces** sí es una
        // sesión muerta, por el camino correcto.
        final _Harness harness = _Harness((RequestOptions options) async {
          if (_isRefreshRequest(options)) {
            return _jsonResponse(200, _validRefreshBody());
          }
          final String? auth = options.headers['Authorization'] as String?;
          if (auth == 'Bearer new-access-token') {
            return _jsonResponse(200, <String, dynamic>{'ok': true});
          }
          return _jsonResponse(401, _sessionErrorBody('auth.token_invalid'));
        });

        final Response<dynamic> response = await harness.getProtected();

        expect(response.statusCode, 200);
        expect(harness.adapter.callsTo(_refreshPath), 1);
        expect(
          harness.authenticator.onSessionEndedCalls,
          0,
          reason: 'una credencial sustituida no es una sesión muerta',
        );
      },
    );

    test(
      'si el refresco tampoco vale, entonces sí es sesión muerta',
      () async {
        // La otra mitad: refrescar ante `token_invalid` no puede convertirse
        // en una forma de no enterarse nunca de que la sesión terminó.
        final _Harness harness = _Harness((RequestOptions options) async {
          if (_isRefreshRequest(options)) {
            return _jsonResponse(401, _sessionErrorBody('auth.session_revoked'));
          }
          return _jsonResponse(401, _sessionErrorBody('auth.token_invalid'));
        });

        await expectLater(harness.getProtected(), throwsA(isA<DioException>()));

        expect(harness.adapter.callsTo(_refreshPath), 1);
        expect(harness.authenticator.onSessionEndedCalls, 1);
      },
    );

    test(
      'auth.session_revoked sigue siendo terminal: no gasta un refresco',
      () async {
        // Que el servidor diga "esta sesión está revocada" es información
        // definitiva sobre la **sesión**, no sobre el token. Refrescar ahí
        // sería pedirle al servidor que repita algo que ya ha contestado.
        final _Harness harness = _Harness((RequestOptions options) async {
          return _jsonResponse(401, _sessionErrorBody('auth.session_revoked'));
        });

        await expectLater(harness.getProtected(), throwsA(isA<DioException>()));

        expect(harness.adapter.callsTo(_refreshPath), 0);
        expect(harness.authenticator.onSessionEndedCalls, 1);
      },
    );
  });

  group('A7: 401 en flujo', () {
    Future<void> getStreamed(_Harness harness, {bool channel = false}) async {
      try {
        await harness.dio.get<ResponseBody>(
          '$_baseUrl$_protectedPath',
          options: Options(
            responseType: ResponseType.stream,
            extra: channel
                ? const <String, Object?>{unreadable401IsTransientKey: true}
                : null,
          ),
        );
      } on DioException {
        // El resultado se comprueba en el autenticador.
      }
    }

    test('un cuerpo de 401 por encima del tope no se interpreta: ni siquiera '
        'un token_expired al final provoca un refresco', () async {
      final String padding = 'p' * (kMaxErrorBodyBytes + 1);
      final _Harness harness = _Harness(
        (RequestOptions options) async => ResponseBody.fromString(
          jsonEncode(<String, Object?>{
            'pad': padding,
            'code': 'auth.token_expired',
          }),
          401,
        ),
      );

      await getStreamed(harness);

      expect(harness.adapter.callsTo(_refreshPath), 0);
      expect(harness.authenticator.onSessionEndedCalls, 1);
    });

    test('un cuerpo de 401 dentro del tope sí se interpreta', () async {
      final _Harness harness = _Harness((RequestOptions options) async {
        if (_isRefreshRequest(options)) {
          return _jsonResponse(200, _validRefreshBody());
        }
        return options.headers['Authorization'] == 'Bearer new-access-token'
            ? _jsonResponse(200, <String, dynamic>{'ok': true})
            : _jsonResponse(401, _sessionErrorBody('auth.token_expired'));
      });

      await getStreamed(harness);

      expect(harness.adapter.callsTo(_refreshPath), 1);
    });

    test('canal: un 401 con cuerpo no JSON no cierra la sesión; otra petición '
        'sí', () async {
      final _Harness harness = _Harness(
        (RequestOptions options) async =>
            ResponseBody.fromString('<html>no json</html>', 401),
      );

      await getStreamed(harness, channel: true);
      expect(harness.authenticator.onSessionEndedCalls, 0);

      await getStreamed(harness);
      expect(harness.authenticator.onSessionEndedCalls, 1);
    });

    test(
      'canal: un 401 con código session_revoked sí cierra la sesión',
      () async {
        final _Harness harness = _Harness(
          (RequestOptions options) async =>
              _jsonResponse(401, _sessionErrorBody('auth.session_revoked')),
        );

        await getStreamed(harness, channel: true);

        expect(harness.authenticator.onSessionEndedCalls, 1);
      },
    );
  });

  group(
    'CF-4: una petición de otro usuario no actúa sobre la sesión actual',
    () {
      // La petición sale con la sesión de A (época 0), A cierra sesión, entra B
      // (época 1, otro token) y sólo entonces llega el `401` de la de A.
      Future<({_Harness harness, Object? error, Response<dynamic>? response})>
      run({required String code, required bool switchUser}) async {
        int epoch = 0;
        final Completer<void> gate = Completer<void>();
        late final _Harness harness;
        harness = _Harness(
          (RequestOptions options) async {
            if (_isRefreshRequest(options)) {
              return _jsonResponse(200, _validRefreshBody());
            }
            final String? auth = options.headers['Authorization'] as String?;
            if (auth == 'Bearer user-a-token') {
              await gate.future;
              return _jsonResponse(401, _sessionErrorBody(code));
            }
            return _jsonResponse(200, <String, dynamic>{'ok': true});
          },
          authenticator: _FakeAuthenticator(accessToken: 'user-a-token'),
          sessionEpoch: () => epoch,
        );

        final Future<Response<dynamic>> pending = harness.getProtected();
        await Future<void>.delayed(const Duration(milliseconds: 20));
        if (switchUser) {
          epoch++;
          harness.authenticator._accessToken = 'user-b-token';
          harness.authenticator._refreshToken = 'user-b-refresh';
        }
        gate.complete();
        try {
          final Response<dynamic> response = await pending;
          return (harness: harness, error: null, response: response);
        } on Object catch (error) {
          return (harness: harness, error: error, response: null);
        }
      }

      for (final String code in <String>[
        'auth.token_invalid',
        'auth.token_expired',
      ]) {
        test('$code tras cambiar de usuario: ni refresca ni reintenta con el '
            'Bearer de B', () async {
          final result = await run(code: code, switchUser: true);

          expect(result.error, isA<DioException>());
          expect(result.harness.adapter.callsTo(_refreshPath), 0);
          expect(
            result.harness.adapter.callsCarrying('Bearer user-b-token'),
            0,
          );
          expect(result.harness.adapter.callsTo(_protectedPath), 1);
          expect(result.harness.authenticator.onSessionEndedCalls, 0);
        });
      }

      test(
        'session_revoked tras cambiar de usuario no cierra la sesión de B',
        () async {
          final result = await run(
            code: 'auth.session_revoked',
            switchUser: true,
          );

          expect(result.error, isA<DioException>());
          expect(result.harness.authenticator.onSessionEndedCalls, 0);
          expect(result.harness.authenticator._accessToken, 'user-b-token');
        },
      );

      test('el mismo usuario con el token rotado sigue reintentando', () async {
        final result = await run(code: 'auth.token_invalid', switchUser: false);

        expect(result.error, isNull);
        expect(result.response?.statusCode, 200);
        expect(result.harness.adapter.callsTo(_refreshPath), 1);
        expect(
          result.harness.adapter.callsCarrying('Bearer new-access-token'),
          1,
        );
      });

      test(
        'el mismo usuario con session_revoked sigue cerrando la sesión',
        () async {
          final result = await run(
            code: 'auth.session_revoked',
            switchUser: false,
          );

          expect(result.error, isA<DioException>());
          expect(result.harness.authenticator.onSessionEndedCalls, 1);
        },
      );
    },
  );

  group('CF-5: un refresco o una cola de A no actúan sobre la sesión de B', () {
    late int epoch;
    late Completer<void> refreshStarted;
    late Completer<void> releaseRefresh;
    late _Harness harness;

    /// El refresco queda parado hasta `releaseRefresh` y responde
    /// `refreshStatus`. Una petición con el Bearer de A recibe `401`; con
    /// cualquier otro, `200`.
    void build({required int refreshStatus}) {
      epoch = 0;
      refreshStarted = Completer<void>();
      releaseRefresh = Completer<void>();
      harness = _Harness(
        (RequestOptions options) async {
          if (_isRefreshRequest(options)) {
            if (!refreshStarted.isCompleted) refreshStarted.complete();
            await releaseRefresh.future;
            return refreshStatus == 200
                ? _jsonResponse(200, _validRefreshBody())
                : _jsonResponse(
                    refreshStatus,
                    _sessionErrorBody(
                      refreshStatus == 401
                          ? 'auth.session_revoked'
                          : 'server.unavailable',
                    ),
                  );
          }
          final String? auth = options.headers['Authorization'] as String?;
          if (auth == 'Bearer user-a-token') {
            return _jsonResponse(401, _sessionErrorBody('auth.token_expired'));
          }
          return _jsonResponse(200, <String, dynamic>{'ok': true});
        },
        authenticator: _FakeAuthenticator(accessToken: 'user-a-token'),
        sessionEpoch: () => epoch,
      );
    }

    void switchToB() {
      epoch++;
      harness.authenticator._accessToken = 'user-b-token';
      harness.authenticator._refreshToken = 'user-b-refresh';
    }

    Future<Object?> errorOf(Future<Response<dynamic>> request) async {
      try {
        await request;
        return null;
      } on Object catch (error) {
        return error;
      }
    }

    test('refresco de A en vuelo que termina en 200 tras el cambio: no escribe '
        'los tokens de A en la sesión de B', () async {
      build(refreshStatus: 200);
      final Future<Object?> a = errorOf(harness.getProtected());
      await refreshStarted.future;
      switchToB();
      releaseRefresh.complete();
      await a;

      expect(harness.authenticator.onTokensRefreshedCalls, 0);
      expect(harness.authenticator._accessToken, 'user-b-token');
      expect(harness.adapter.callsCarrying('Bearer new-access-token'), 0);
    });

    test('refresco de A en vuelo que termina en 401 tras el cambio: no cierra '
        'la sesión de B', () async {
      build(refreshStatus: 401);
      final Future<Object?> a = errorOf(harness.getProtected());
      await refreshStarted.future;
      switchToB();
      releaseRefresh.complete();
      await a;

      expect(harness.authenticator.onSessionEndedCalls, 0);
      expect(harness.authenticator._accessToken, 'user-b-token');
    });

    test('petición de A en cola cuando entra B: no sale con el Bearer de B', () async {
      build(refreshStatus: 503);
      final Future<Object?> first = errorOf(harness.getProtected());
      await refreshStarted.future;
      final Future<Object?> queued = errorOf(harness.getProtected());
      await Future<void>.delayed(const Duration(milliseconds: 20));
      switchToB();
      releaseRefresh.complete();

      expect(await queued, isA<DioException>());
      await first;
      expect(harness.adapter.callsCarrying('Bearer user-b-token'), 0);
    });

    test('cambio de época durante el refresco de la propia petición: no hay '
        'reintento', () async {
      build(refreshStatus: 200);
      harness.authenticator.onRefreshedHook = switchToB;
      releaseRefresh.complete();

      final Object? error = await errorOf(harness.getProtected());

      expect(error, isA<DioException>());
      expect(harness.adapter.callsTo(_protectedPath), 1);
      expect(harness.adapter.callsCarrying('Bearer new-access-token'), 0);
    });

    test('una petición de B durante un refresco de A no espera a ése', () async {
      build(refreshStatus: 200);
      final Future<Object?> a = errorOf(harness.getProtected());
      await refreshStarted.future;
      switchToB();

      final Response<dynamic> b = await harness.getProtected().timeout(
        const Duration(seconds: 5),
      );

      expect(b.statusCode, 200);
      expect(harness.adapter.callsCarrying('Bearer user-b-token'), 1);
      releaseRefresh.complete();
      await a;
    });

    test('el mismo usuario: el refresco se comparte y la cola reintenta', () async {
      build(refreshStatus: 200);
      final Future<Response<dynamic>> first = harness.getProtected();
      await refreshStarted.future;
      final Future<Response<dynamic>> queued = harness.getProtected();
      await Future<void>.delayed(const Duration(milliseconds: 20));
      releaseRefresh.complete();

      final List<Response<dynamic>> results = await Future.wait(
        <Future<Response<dynamic>>>[first, queued],
      );

      expect(results.map((Response<dynamic> r) => r.statusCode), <int?>[
        200,
        200,
      ]);
      expect(harness.adapter.callsTo(_refreshPath), 1);
      expect(harness.authenticator.onTokensRefreshedCalls, 1);
    });
  });
}
