/// Pruebas de `DioMediaTicketsRepository` (M17 P7, ADR-0011 §7.2): un lote
/// con `unavailable` y sin tickets, un `403`, un fallo de red y un cuerpo
/// inválido. Mismo patrón que `matching_repository_test.dart`: un
/// `HttpClientAdapter` falso, sin servidor real de por medio.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/media_tickets_repository.dart';
import 'package:melora_client/data/api/media_tickets_responses.dart';

/// Responde siempre con el `statusCode`/`body` dados, sin red real.
class _CannedAdapter implements HttpClientAdapter {
  _CannedAdapter(this.statusCode, this.body);

  final int? statusCode;
  final Object? body;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    if (statusCode == null) {
      throw DioException.connectionError(
        requestOptions: options,
        reason: 'sin red',
      );
    }
    return ResponseBody.fromString(
      body == null ? '' : jsonEncode(body),
      statusCode!,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }
}

MediaTicketsRepository _repo(int? statusCode, Object? body) {
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  );
  dio.httpClientAdapter = _CannedAdapter(statusCode, body);
  return DioMediaTicketsRepository(dio);
}

Future<MediaTicketsResult> _requestTicket(int? statusCode, Object? body) {
  return _repo(
    statusCode,
    body,
  ).requestAudioTicket(baseUrl: 'http://melora.test', assetId: 'asset-1');
}

void main() {
  test('200 con ticket: se parsea y se puede recuperar por assetId', () async {
    final MediaTicketsResult result = await _requestTicket(
      200,
      <String, dynamic>{
        'tickets': <Map<String, dynamic>>[
          <String, dynamic>{
            'asset_id': 'asset-1',
            'profile': 'original',
            'ticket': 'ticket-abc',
            'url': '/api/v1/media/stream?ticket=ticket-abc',
            'expires_at': '2030-01-01T00:00:00Z',
          },
        ],
        'unavailable': <Map<String, dynamic>>[],
      },
    );

    expect(result, isA<MediaTicketsSuccess>());
    final MediaTicketsResponse response =
        (result as MediaTicketsSuccess).response;
    expect(
      response.ticketFor('asset-1')?.url,
      '/api/v1/media/stream?ticket=ticket-abc',
    );
  });

  test(
    '200 con el lote parcial: unavailable sin tickets, nunca se asume tickets[0]',
    () async {
      final MediaTicketsResult result = await _requestTicket(
        200,
        <String, dynamic>{
          'tickets': <Map<String, dynamic>>[],
          'unavailable': <Map<String, dynamic>>[
            <String, dynamic>{'asset_id': 'asset-1', 'reason': 'not_found'},
          ],
        },
      );

      expect(result, isA<MediaTicketsSuccess>());
      final MediaTicketsResponse response =
          (result as MediaTicketsSuccess).response;
      expect(response.tickets, isEmpty);
      expect(response.unavailableAssetIds, <String>['asset-1']);
      expect(response.ticketFor('asset-1'), isNull);
    },
  );

  test('403: la cuenta no tiene playback.use', () async {
    final MediaTicketsResult result = await _requestTicket(
      403,
      <String, dynamic>{'code': 'forbidden'},
    );

    expect(result, isA<MediaTicketsFailure>());
    expect(
      (result as MediaTicketsFailure).code,
      MediaTicketsErrorCode.forbidden,
    );
  });

  test('sin respuesta (fallo de red) no se confunde con otro cubo', () async {
    final MediaTicketsResult result = await _requestTicket(null, null);

    expect(result, isA<MediaTicketsFailure>());
    expect((result as MediaTicketsFailure).code, MediaTicketsErrorCode.network);
  });

  test(
    'cuerpo inválido (falta tickets) no lanza, cae a invalidResponse',
    () async {
      final MediaTicketsResult result = await _requestTicket(
        200,
        <String, dynamic>{'unavailable': <Map<String, dynamic>>[]},
      );

      expect(result, isA<MediaTicketsFailure>());
      expect(
        (result as MediaTicketsFailure).code,
        MediaTicketsErrorCode.invalidResponse,
      );
    },
  );

  test('cuerpo que no es un objeto JSON cae a invalidResponse', () async {
    final MediaTicketsResult result = await _requestTicket(200, <dynamic>[
      1,
      2,
      3,
    ]);

    expect(result, isA<MediaTicketsFailure>());
    expect(
      (result as MediaTicketsFailure).code,
      MediaTicketsErrorCode.invalidResponse,
    );
  });
}
