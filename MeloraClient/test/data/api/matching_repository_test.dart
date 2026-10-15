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
///
/// Captura la `RequestOptions` de la última llamada en [lastRequest]: sin
/// esto el doble responde igual para cualquier ruta, método o cuerpo, y nunca
/// podría cazar un `baseUrl + ruta` mal construido -- que es exactamente el
/// fallo real de M13 (faltaba `/api/v1` en las rutas de descargas, y ninguna
/// prueba de esa clase lo vio porque ninguna miraba `options`).
class _FailingAdapter implements HttpClientAdapter {
  _FailingAdapter(this.statusCode, this.body);

  final int? statusCode;
  final Object? body;

  RequestOptions? lastRequest;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    lastRequest = options;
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

/// Como [_repo], pero además devuelve el adaptador para poder inspeccionar
/// [_FailingAdapter.lastRequest] tras la llamada: las pruebas de ruta/método/
/// cuerpo lo necesitan; las de traducción de respuesta (el resto de este
/// fichero) no.
({MatchingRepository repository, _FailingAdapter adapter}) _repoCapturing(
  int? statusCode,
  Object? body,
) {
  final _FailingAdapter adapter = _FailingAdapter(statusCode, body);
  final Dio dio = Dio(BaseOptions(validateStatus: (int? s) => s != null && s < 300));
  dio.httpClientAdapter = adapter;
  return (repository: DioMatchingRepository(dio), adapter: adapter);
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

  test('409 version_taken_by_other_track llega con su código y su estado', () async {
    final ChoiceResult result = await _repo(409, <String, dynamic>{
      'code': 'version_taken_by_other_track',
      'state': 'expired',
    }).choose(
      baseUrl: 'http://melora.test',
      resolutionId: 'r1',
      videoId: 'aaaaaaaaaaa',
    );
    final ChoiceFailure failure = result as ChoiceFailure;
    expect(failure.code, MatchingErrorCode.versionTakenByOtherTrack);
    expect(failure.code, isNot(MatchingErrorCode.network));
    expect(failure.state, 'expired');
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

  // El doble de arriba verifica muy bien la traducción de la respuesta y
  // nada de la petición: antes de capturar `lastRequest`, respondía igual
  // sin mirar a qué ruta, con qué método o con qué cuerpo se le llamó. Este
  // grupo es la contraparte: existe únicamente para que un `baseUrl + ruta`
  // mal construido (el fallo real de M13, commit 73320a0, en las rutas de
  // descargas) tenga aquí una prueba equivalente que lo vea rojo.
  group('la petición: ruta exacta, método y cuerpo (no derivados del repositorio)', () {
    test('requestResolution: POST /api/v1/tracks/{track_id}/resolution', () async {
      final ({MatchingRepository repository, _FailingAdapter adapter}) built =
          _repoCapturing(200, <String, dynamic>{
            'id': 'r1',
            'state': 'pending',
            'needs_your_pick': true,
          });

      await built.repository.requestResolution(
        baseUrl: 'http://melora.test',
        trackId: 'track-1',
      );

      final RequestOptions? request = built.adapter.lastRequest;
      expect(request, isNotNull);
      expect(
        request!.uri.toString(),
        'http://melora.test/api/v1/tracks/track-1/resolution',
      );
      expect(request.method, 'POST');
    });

    test('readResolution: GET /api/v1/resolutions/{resolution_id}', () async {
      final ({MatchingRepository repository, _FailingAdapter adapter}) built =
          _repoCapturing(200, <String, dynamic>{'id': 'r1', 'state': 'pending'});

      await built.repository.readResolution(
        baseUrl: 'http://melora.test',
        resolutionId: 'r1',
      );

      final RequestOptions? request = built.adapter.lastRequest;
      expect(request, isNotNull);
      expect(
        request!.uri.toString(),
        'http://melora.test/api/v1/resolutions/r1',
      );
      expect(request.method, 'GET');
    });

    test(
      'choose: POST /api/v1/resolutions/{resolution_id}/choice con el cuerpo del contrato',
      () async {
        final ({MatchingRepository repository, _FailingAdapter adapter})
        built = _repoCapturing(200, <String, dynamic>{
          'state': 'resolved_manual',
          'identity_confirmed': true,
        });

        await built.repository.choose(
          baseUrl: 'http://melora.test',
          resolutionId: 'r1',
          videoId: 'aaaaaaaaaaa',
        );

        final RequestOptions? request = built.adapter.lastRequest;
        expect(request, isNotNull);
        expect(
          request!.uri.toString(),
          'http://melora.test/api/v1/resolutions/r1/choice',
        );
        expect(request.method, 'POST');

        final Object? sentBody = request.data;
        expect(sentBody, isA<Map<String, dynamic>>());
        expect(
          (sentBody as Map<String, dynamic>)['video_id'],
          'aaaaaaaaaaa',
        );
      },
    );
  });
}
