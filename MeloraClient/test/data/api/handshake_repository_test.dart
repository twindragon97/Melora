// Pruebas de `DioHandshakeRepository`: traduce HTTP a `HandshakeResult`
// (`docs/specifications/m2-handshake.md` §2 y §3.1, ADR-0016). Usa un doble
// del transporte (`HttpClientAdapter` de `dio`, no un servidor real): cada
// caso simula directamente lo que el servidor respondería, así que ninguna
// de estas pruebas depende de que haya un servidor levantado.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/api_error.dart';
import 'package:melora_client/data/api/client_version.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_response.dart';
import 'package:melora_client/data/api/handshake_result.dart';

/// Doble del transporte de `dio`: nunca abre un socket de verdad. Cada
/// prueba decide qué responde (o qué excepción lanza) para una petición.
class _FakeAdapter implements HttpClientAdapter {
  _FakeAdapter(this._handler);

  final FutureOr<ResponseBody> Function(RequestOptions options) _handler;

  RequestOptions? lastRequest;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    lastRequest = options;
    return _handler(options);
  }

  @override
  void close({bool force = false}) {}
}

ResponseBody _jsonResponse(
  int statusCode,
  Map<String, dynamic> body, {
  Map<String, List<String>>? headers,
}) {
  return ResponseBody.fromString(
    jsonEncode(body),
    statusCode,
    headers: <String, List<String>>{
      Headers.contentTypeHeader: <String>['application/problem+json'],
      ...?headers,
    },
  );
}

Map<String, dynamic> _validHandshakeBody({
  String productId = kMeloraProductId,
  String apiVersion = 'v1',
  String minimumClientVersion = '0.1.0',
}) {
  return <String, dynamic>{
    'product_id': productId,
    'api_version': apiVersion,
    'minimum_client_version': minimumClientVersion,
    'server_name': 'El servidor de Joel',
    'authentication_required': true,
    'server_features': <String>[],
  };
}

DioHandshakeRepository _repositoryWith(_FakeAdapter adapter) {
  final Dio dio = createMeloraDio(platformName: 'windows');
  dio.httpClientAdapter = adapter;
  return DioHandshakeRepository(dio);
}

void main() {
  group('tabla de m2-handshake.md §3.2', () {
    test('200 correcto: éxito con los campos del contrato', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, _validHandshakeBody()),
      );
      final HandshakeResult result = await _repositoryWith(
        adapter,
      ).fetchHandshake('https://music.melora.io');

      expect(result.isSuccess, isTrue);
      expect(result.response!.productId, kMeloraProductId);
      expect(result.response!.apiVersion, 'v1');
      expect(result.response!.minimumClientVersion, '0.1.0');
      expect(result.response!.serverName, 'El servidor de Joel');
      expect(result.response!.authenticationRequired, isTrue);
    });

    test(
      '200 pero product_id distinto: éxito igualmente (no decide aquí)',
      () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(200, _validHandshakeBody(productId: 'spotify')),
        );
        final HandshakeResult result = await _repositoryWith(
          adapter,
        ).fetchHandshake('https://music.melora.io');

        // Traducir HTTP a resultado es esta capa; decidir la fase a partir de
        // `productId` es `SessionController` (ADR-0016 punto 3).
        expect(result.isSuccess, isTrue);
        expect(result.response!.productId, 'spotify');
      },
    );

    test(
      '200 con minimum_client_version por encima de la del cliente',
      () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(
            200,
            _validHandshakeBody(minimumClientVersion: '99.0.0'),
          ),
        );
        final HandshakeResult result = await _repositoryWith(
          adapter,
        ).fetchHandshake('https://music.melora.io');

        expect(result.isSuccess, isTrue);
        expect(result.response!.minimumClientVersion, '99.0.0');
      },
    );

    test('200 con api_version que el cliente no soporta', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, _validHandshakeBody(apiVersion: 'v2')),
      );
      final HandshakeResult result = await _repositoryWith(
        adapter,
      ).fetchHandshake('https://music.melora.io');

      expect(result.isSuccess, isTrue);
      expect(result.response!.apiVersion, 'v2');
    });

    test('426 client.too_old: fallo con ese code', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(426, <String, dynamic>{
          'type': 'about:blank',
          'title': 'Cliente desactualizado',
          'status': 426,
          'detail': 'Actualiza el cliente.',
          'code': 'client.too_old',
          'request_id': 'req-1',
          'minimum_client_version': '5.0.0',
        }),
      );
      final HandshakeResult result = await _repositoryWith(
        adapter,
      ).fetchHandshake('https://music.melora.io');

      expect(result.isSuccess, isFalse);
      expect(result.error!.code, 'client.too_old');
      expect(result.error!.status, 426);
    });

    test('429 rate_limited: fallo con ese code', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(429, <String, dynamic>{
          'type': 'about:blank',
          'title': 'Demasiadas peticiones',
          'status': 429,
          'detail': 'Inténtalo en un momento.',
          'code': 'rate_limited',
          'request_id': 'req-2',
        }),
      );
      final HandshakeResult result = await _repositoryWith(
        adapter,
      ).fetchHandshake('https://music.melora.io');

      expect(result.isSuccess, isFalse);
      expect(result.error!.code, 'rate_limited');
      expect(result.error!.status, 429);
    });

    test(
      '5xx sin problem+json interpretable: fallo genérico con el status',
      () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => ResponseBody.fromString(
            'internal server error',
            500,
            headers: <String, List<String>>{
              Headers.contentTypeHeader: <String>['text/plain'],
            },
          ),
        );
        final HandshakeResult result = await _repositoryWith(
          adapter,
        ).fetchHandshake('https://music.melora.io');

        expect(result.isSuccess, isFalse);
        expect(result.error!.code, kApiErrorCodeNetwork);
        expect(result.error!.status, 500);
      },
    );

    test('sin conexión: fallo de red sin status', () async {
      final _FakeAdapter adapter = _FakeAdapter((RequestOptions options) {
        throw DioException.connectionError(
          requestOptions: options,
          reason: 'Failed host lookup',
        );
      });
      final HandshakeResult result = await _repositoryWith(
        adapter,
      ).fetchHandshake('https://unreachable.example.com');

      expect(result.isSuccess, isFalse);
      expect(result.error!.code, kApiErrorCodeNetwork);
      expect(result.error!.status, isNull);
    });

    test('tiempo de espera agotado: fallo de red sin status', () async {
      final _FakeAdapter adapter = _FakeAdapter((RequestOptions options) {
        throw DioException(
          requestOptions: options,
          type: DioExceptionType.connectionTimeout,
        );
      });
      final HandshakeResult result = await _repositoryWith(
        adapter,
      ).fetchHandshake('https://music.melora.io');

      expect(result.isSuccess, isFalse);
      expect(result.error!.code, kApiErrorCodeNetwork);
      expect(result.error!.status, isNull);
    });
  });

  test('el cuerpo no es un handshake: fallo con invalid_response', () async {
    final _FakeAdapter adapter = _FakeAdapter(
      (_) => ResponseBody.fromString(
        '"just a string, not an object"',
        200,
        headers: <String, List<String>>{
          Headers.contentTypeHeader: <String>['application/json'],
        },
      ),
    );
    final HandshakeResult result = await _repositoryWith(
      adapter,
    ).fetchHandshake('https://music.melora.io');

    expect(result.isSuccess, isFalse);
    expect(result.error!.code, kApiErrorCodeInvalidResponse);
  });

  test(
    'un handshake con campos desconocidos de más se parsea sin fallar',
    () async {
      final Map<String, dynamic> body = _validHandshakeBody()
        ..addAll(<String, dynamic>{
          'a_field_from_the_future': 42,
          'server_features': <String>[
            'invitations.preview',
            'a_brand_new_flag',
          ],
          'nested_unknown': <String, dynamic>{'x': 1},
        });
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, body),
      );

      final HandshakeResult result = await _repositoryWith(
        adapter,
      ).fetchHandshake('https://music.melora.io');

      expect(result.isSuccess, isTrue);
      expect(result.response!.productId, kMeloraProductId);
      expect(result.response!.serverFeatures, <String>[
        'invitations.preview',
        'a_brand_new_flag',
      ]);
    },
  );

  group(
    'B1 (revisión M2): un campo conocido con el tipo equivocado no lanza',
    () {
      // Reproducido con `HandshakeResponse.fromJson({'product_id': 123, ...})`
      // -> `type 'int' is not a subtype of type 'String?' in type cast`.
      // `json['x'] as String? ?? ''` lanza sobre un valor no nulo de otro
      // tipo; no cae al valor por defecto. Sin la comprobación de tipo (`is`),
      // esta excepción escapaba de `fromJson`, y como `fetchHandshake` solo
      // capturaba `DioException`, dejaba a `SessionController.connect`
      // colgado en `checking` para siempre (ver también
      // `test/state/session_controller_test.dart`).
      test('product_id numérico cae a cadena vacía', () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) =>
              _jsonResponse(200, _validHandshakeBody()..['product_id'] = 123),
        );
        final HandshakeResult result = await _repositoryWith(
          adapter,
        ).fetchHandshake('https://music.melora.io');

        expect(result.isSuccess, isTrue);
        expect(result.response!.productId, '');
      });

      test('api_version numérico cae a cadena vacía', () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(200, _validHandshakeBody()..['api_version'] = 1),
        );
        final HandshakeResult result = await _repositoryWith(
          adapter,
        ).fetchHandshake('https://music.melora.io');

        expect(result.isSuccess, isTrue);
        expect(result.response!.apiVersion, '');
      });

      test('minimum_client_version numérico cae a cadena vacía', () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(
            200,
            _validHandshakeBody()..['minimum_client_version'] = 1.5,
          ),
        );
        final HandshakeResult result = await _repositoryWith(
          adapter,
        ).fetchHandshake('https://music.melora.io');

        expect(result.isSuccess, isTrue);
        expect(result.response!.minimumClientVersion, '');
      });

      test('server_name numérico cae a cadena vacía', () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(200, _validHandshakeBody()..['server_name'] = 7),
        );
        final HandshakeResult result = await _repositoryWith(
          adapter,
        ).fetchHandshake('https://music.melora.io');

        expect(result.isSuccess, isTrue);
        expect(result.response!.serverName, '');
      });

      test('authentication_required como texto cae a true', () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(
            200,
            _validHandshakeBody()..['authentication_required'] = 'yes',
          ),
        );
        final HandshakeResult result = await _repositoryWith(
          adapter,
        ).fetchHandshake('https://music.melora.io');

        expect(result.isSuccess, isTrue);
        expect(result.response!.authenticationRequired, isTrue);
      });

      test('server_features que no es una lista cae a lista vacía', () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _jsonResponse(
            200,
            _validHandshakeBody()..['server_features'] = 'not-a-list',
          ),
        );
        final HandshakeResult result = await _repositoryWith(
          adapter,
        ).fetchHandshake('https://music.melora.io');

        expect(result.isSuccess, isTrue);
        expect(result.response!.serverFeatures, <String>[]);
      });

      test(
        'problem+json con detail numérico: fallo con detail descartado, no una excepción',
        () async {
          final _FakeAdapter adapter = _FakeAdapter(
            (_) => _jsonResponse(426, <String, dynamic>{
              'type': 'about:blank',
              'title': 'Cliente desactualizado',
              'status': 426,
              'detail': 12345,
              'code': 'client.too_old',
              'request_id': 'req-3',
            }),
          );
          final HandshakeResult result = await _repositoryWith(
            adapter,
          ).fetchHandshake('https://music.melora.io');

          expect(result.isSuccess, isFalse);
          expect(result.error!.code, 'client.too_old');
          expect(result.error!.status, 426);
          expect(result.error!.detail, isNull);
        },
      );
    },
  );

  test(
    'X-Melora-Client viaja en la petición con el formato de ADR-0011 §1',
    () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, _validHandshakeBody()),
      );
      await _repositoryWith(adapter).fetchHandshake('https://music.melora.io');

      final String? header = adapter.lastRequest?.headers['X-Melora-Client']
          ?.toString();
      expect(header, isNotNull);
      expect(header, matches(RegExp(r'^melora-flutter/\S+ \([^)]*\)$')));
      expect(header, 'melora-flutter/$kMeloraClientVersion (windows)');
    },
  );

  // M13 §9: mismo agujero que en `auth_repository_test.dart` -- el doble
  // capturaba la petición pero ninguna prueba afirmaba la ruta completa. La
  // ruta de abajo es la del servidor (`routes/server.py`), no una lectura de
  // este repositorio.
  test('fetchHandshake: GET /api/v1/server', () async {
    final _FakeAdapter adapter = _FakeAdapter(
      (_) => _jsonResponse(200, _validHandshakeBody()),
    );
    await _repositoryWith(adapter).fetchHandshake('https://music.melora.io');

    final RequestOptions? request = adapter.lastRequest;
    expect(request, isNotNull);
    expect(request!.method, 'GET');
    expect(request.uri.toString(), 'https://music.melora.io/api/v1/server');
  });
}
