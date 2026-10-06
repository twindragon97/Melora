/// `_translate` de `matching_repository.dart` (`CR-12`).
///
/// Es la única pieza que convierte `problem+json` en decisiones de producto, y
/// no tenía ninguna prueba. El fallo concreto que pasaría inadvertido: si
/// `not_pending` cayera al cubo de red, el controlador marcaría `failed` en vez
/// de `settled`, la hoja ofrecería **reintentar** una elección ya tomada, y
/// quien la mirara no se enteraría de que decidió otro dispositivo — que es lo
/// único que cubre el hueco de `D-107` hasta M19.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/matching_repository.dart';

/// Un `Dio` que siempre falla con la respuesta dada, para poder ejercitar la
/// traducción sin servidor.
class _FailingAdapter implements HttpClientAdapter {
  _FailingAdapter(this.statusCode, this.body);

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

MatchingRepository _repo(int? statusCode, Object? body) {
  final Dio dio = Dio(BaseOptions(validateStatus: (int? s) => s != null && s < 300));
  dio.httpClientAdapter = _FailingAdapter(statusCode, body);
  return DioMatchingRepository(dio);
}

Future<MatchingErrorCode> _codeOfChoice(int? statusCode, Object? body) async {
  final ChoiceResult result = await _repo(statusCode, body).choose(
    baseUrl: 'http://melora.test',
    resolutionId: 'r1',
    videoId: 'aaaaaaaaaaa',
  );
  return (result as ChoiceFailure).code;
}

void main() {
  test('409 not_pending no es un fallo de red', () async {
    // El caso que motiva toda esta prueba: confundirlo con red haría que la
    // hoja ofreciera reintentar una elección que ya tomó otro dispositivo.
    expect(
      await _codeOfChoice(409, <String, dynamic>{
        'code': 'not_pending',
        'state': 'resolved_manual',
      }),
      MatchingErrorCode.notPending,
    );
  });

  test('422 candidate_not_offered se distingue', () async {
    expect(
      await _codeOfChoice(422, <String, dynamic>{'code': 'candidate_not_offered'}),
      MatchingErrorCode.candidateNotOffered,
    );
  });

  test('403 se reconoce aunque el cuerpo no traiga code', () async {
    // La guarda de permisos no siempre manda un `code` que este cliente
    // conozca. Si cayera en el cubo de red, la pantalla ofrecería reintentar
    // algo que nunca va a funcionar.
    expect(await _codeOfChoice(403, null), MatchingErrorCode.forbidden);
    expect(
      await _codeOfChoice(403, <String, dynamic>{'code': 'desconocido'}),
      MatchingErrorCode.forbidden,
    );
  });

  test('404 not_found', () async {
    expect(
      await _codeOfChoice(404, <String, dynamic>{'code': 'not_found'}),
      MatchingErrorCode.notFound,
    );
  });

  test('503 unavailable', () async {
    expect(
      await _codeOfChoice(503, <String, dynamic>{'code': 'unavailable'}),
      MatchingErrorCode.unavailable,
    );
  });

  test('un code que este cliente no conoce cae a red, no a un cubo inventado', () async {
    // ADR-0011 §5: evolución aditiva. Un código nuevo del servidor no puede
    // hacer que el cliente se invente una semántica.
    expect(
      await _codeOfChoice(400, <String, dynamic>{'code': 'algo.que.no.existe'}),
      MatchingErrorCode.network,
    );
  });

  test('sin respuesta es red', () async {
    expect(await _codeOfChoice(null, null), MatchingErrorCode.network);
  });

  test('429 rate_limited no se confunde con otra cosa', () async {
    // El límite por usuario que añadió F2. Hoy cae al cubo de red, que es
    // correcto —reintentar más tarde **sí** funciona— y se fija para que un
    // cambio futuro sea deliberado y no un descuido.
    expect(
      await _codeOfChoice(429, <String, dynamic>{'code': 'rate_limited'}),
      MatchingErrorCode.network,
    );
  });
}
