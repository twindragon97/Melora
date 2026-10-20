/// `POST /me/downloads` de M13: traducción de las cuatro respuestas y de
/// los errores en `downloads_repository.dart`.
///
/// Mismo motivo que `matching_repository_test.dart`: es la única pieza que
/// convierte la red en un resultado tipado, y el fallo concreto que pasaría
/// inadvertido sin estas pruebas es confundir `already_in_pool` con
/// `created` -- la pantalla diría "Requested" de una pista que ya estaba,
/// que es justo el hallazgo que esta pieza cierra (M13, detail_scaffold.dart).
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';

/// Un `Dio` que siempre responde con el estado y cuerpo dados, para poder
/// ejercitar la traducción sin servidor. Mismo patrón que
/// `matching_repository_test.dart`.
///
/// Captura la `RequestOptions` de la última llamada en [lastRequest]: sin
/// esto (como estaba antes) el doble devuelve la misma respuesta fija sin
/// mirar a qué ruta, con qué método o con qué cuerpo se le llamó, así que
/// nunca podría cazar un `baseUrl + ruta` mal construido -- que es
/// exactamente el fallo real de M13 (commit 73320a0): faltaba `/api/v1` en
/// las tres rutas y ninguna prueba se dio cuenta porque ninguna miraba
/// `options`.
class _FixedAdapter implements HttpClientAdapter {
  _FixedAdapter(this.statusCode, this.body);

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

DownloadsRepository _repo(int? statusCode, Object? body) {
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  );
  dio.httpClientAdapter = _FixedAdapter(statusCode, body);
  return DioDownloadsRepository(dio);
}

/// Como [_repo], pero además devuelve el adaptador para poder inspeccionar
/// [_FixedAdapter.lastRequest] tras la llamada: las pruebas de ruta/método/
/// cuerpo lo necesitan; las que solo verifican la traducción de la
/// respuesta (la mayoría de este fichero) no.
({DownloadsRepository repository, _FixedAdapter adapter}) _repoCapturing(
  int? statusCode,
  Object? body,
) {
  final _FixedAdapter adapter = _FixedAdapter(statusCode, body);
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  );
  dio.httpClientAdapter = adapter;
  return (repository: DioDownloadsRepository(dio), adapter: adapter);
}

Future<RequestDownloadResult> _request(int? statusCode, Object? body) {
  return _repo(statusCode, body).requestDownload(
    baseUrl: 'http://melora.test',
    trackId: 'track-1',
    variantKey: 'variant-1',
    origin: explicitDownloadOrigin,
  );
}

Map<String, dynamic> _trackJson() => <String, dynamic>{
  'id': 'track-1',
  'title': 'Thunderstruck',
  'artists': <dynamic>[],
  'album': <String, dynamic>{
    'album_id': 'album-1',
    'title': 'The Razors Edge',
    'artwork': null,
  },
  'duration_ms': 292000,
  'isrc': null,
  'variant': <String, dynamic>{
    'version_type': 'original',
    'explicitness': 'explicit',
    'version_label': null,
    'remaster_year': null,
    'is_official_audio': true,
  },
  'variant_key': 'variant-1',
  'availability': 'available',
  'artwork': null,
};

void main() {
  group('las cuatro respuestas de éxito', () {
    test('already_in_pool trae track y no download', () async {
      final RequestDownloadResult result = await _request(200, <String, dynamic>{
        'result': 'already_in_pool',
        'track': _trackJson(),
      });
      final RequestDownloadResponse response =
          (result as RequestDownloadSuccess).response;
      expect(response.result, DownloadResult.alreadyInPool);
      expect(response.track?.id, 'track-1');
      expect(response.download, isNull);
    });

    test('joined trae el job que ya existía', () async {
      final RequestDownloadResult result = await _request(200, <String, dynamic>{
        'result': 'joined',
        'download': <String, dynamic>{
          'job_id': 'job-1',
          'track_id': 'track-1',
          'state': 'downloading',
          'bytes_done': null,
          'bytes_total': null,
          'percent': null,
          'speed_bps': null,
          'eta_s': null,
        },
      });
      final RequestDownloadResponse response =
          (result as RequestDownloadSuccess).response;
      expect(response.result, DownloadResult.joined);
      expect(response.download?.jobId, 'job-1');
      expect(response.track, isNull);
    });

    test('created trae el job nuevo', () async {
      final RequestDownloadResult result = await _request(201, <String, dynamic>{
        'result': 'created',
        'download': <String, dynamic>{
          'job_id': 'job-2',
          'track_id': 'track-1',
          'state': 'queued',
          'bytes_done': null,
          'bytes_total': null,
          'percent': null,
          'speed_bps': null,
          'eta_s': null,
        },
      });
      final RequestDownloadResponse response =
          (result as RequestDownloadSuccess).response;
      expect(response.result, DownloadResult.created);
      expect(response.download?.jobId, 'job-2');
    });

    test(
      'previous_failure_skipped no es "created": a este usuario ya le falló',
      () async {
        final RequestDownloadResult result = await _request(200, <String, dynamic>{
          'result': 'previous_failure_skipped',
          'download': <String, dynamic>{
            'job_id': 'job-3',
            'track_id': 'track-1',
            'state': 'failed',
            'bytes_done': null,
            'bytes_total': null,
            'percent': null,
            'speed_bps': null,
            'eta_s': null,
          },
        });
        final RequestDownloadResponse response =
            (result as RequestDownloadSuccess).response;
        expect(response.result, DownloadResult.previousFailureSkipped);
      },
    );

    test(
      'el track_id vigente del job puede no ser el pedido (fusión)',
      () async {
        final RequestDownloadResult result = await _request(200, <String, dynamic>{
          'result': 'joined',
          'download': <String, dynamic>{
            'job_id': 'job-1',
            'track_id': 'track-superviviente',
            'state': 'downloading',
            'bytes_done': null,
            'bytes_total': null,
            'percent': null,
            'speed_bps': null,
            'eta_s': null,
          },
        });
        final RequestDownloadResponse response =
            (result as RequestDownloadSuccess).response;
        expect(response.download?.trackId, 'track-superviviente');
      },
    );
  });

  group('D-37: percent/speed_bps/eta_s nunca se interpolan', () {
    test('un valor numérico real se respeta tal cual', () async {
      final RequestDownloadResult result = await _request(200, <String, dynamic>{
        'result': 'created',
        'download': <String, dynamic>{
          'job_id': 'job-4',
          'track_id': 'track-1',
          'state': 'downloading',
          'bytes_done': 1000,
          'bytes_total': 2000,
          'percent': 50.0,
          'speed_bps': 128000.0,
          'eta_s': 10,
        },
      });
      final DownloadInfoResponse? download =
          (result as RequestDownloadSuccess).response.download;
      expect(download?.bytesDone, 1000);
      expect(download?.percent, 50.0);
      expect(download?.etaS, 10);
    });
  });

  group('errores, por estado HTTP (sin campo "code" documentado)', () {
    test('403 -> forbidden', () async {
      final RequestDownloadResult result = await _request(403, null);
      expect(
        (result as RequestDownloadFailure).code,
        DownloadsErrorCode.forbidden,
      );
    });

    test('409 -> identityUnconfirmed', () async {
      final RequestDownloadResult result = await _request(409, null);
      expect(
        (result as RequestDownloadFailure).code,
        DownloadsErrorCode.identityUnconfirmed,
      );
    });

    test('422 -> argumentsInconsistent', () async {
      final RequestDownloadResult result = await _request(422, null);
      expect(
        (result as RequestDownloadFailure).code,
        DownloadsErrorCode.argumentsInconsistent,
      );
    });

    test('429 -> quotaExceeded', () async {
      final RequestDownloadResult result = await _request(429, null);
      expect(
        (result as RequestDownloadFailure).code,
        DownloadsErrorCode.quotaExceeded,
      );
    });

    test('sin respuesta es red', () async {
      final RequestDownloadResult result = await _request(null, null);
      expect(
        (result as RequestDownloadFailure).code,
        DownloadsErrorCode.network,
      );
    });

    test('un result desconocido es respuesta inválida, no un quinto caso', () async {
      final RequestDownloadResult result = await _request(200, <String, dynamic>{
        'result': 'algo_nuevo',
      });
      expect(
        (result as RequestDownloadFailure).code,
        DownloadsErrorCode.invalidResponse,
      );
    });
  });

  // El servidor ahora distingue, bajo el mismo 404, "la ruta no existe"
  // de "la pista no existe" -- antes el cliente los confundía en uno solo
  // (hallazgo del owner: una imagen de servidor sin la ruta le hizo buscar
  // el problema en la pista). Estas pruebas cubren los tres cuerpos que
  // un 404 de este contrato puede traer.
  group('404: route_not_found frente a not_found', () {
    test('code "api.route_not_found" -> serverRouteMissing', () async {
      final RequestDownloadResult result = await _request(404, <String, dynamic>{
        'code': 'api.route_not_found',
      });
      expect(
        (result as RequestDownloadFailure).code,
        DownloadsErrorCode.serverRouteMissing,
      );
    });

    test('code "not_found" -> notFound', () async {
      final RequestDownloadResult result = await _request(404, <String, dynamic>{
        'code': 'not_found',
      });
      expect(
        (result as RequestDownloadFailure).code,
        DownloadsErrorCode.notFound,
      );
    });

    test('sin "code" en el cuerpo (servidor anterior a este cambio) -> notFound', () async {
      final RequestDownloadResult result = await _request(404, null);
      expect(
        (result as RequestDownloadFailure).code,
        DownloadsErrorCode.notFound,
      );
    });
  });

  group('cancelar siempre es "cancelled" (D-83)', () {
    test('200 cancelled, exista o no el job', () async {
      final CancelDownloadResult result = await _repo(200, <String, dynamic>{
        'result': 'cancelled',
      }).cancelDownload(baseUrl: 'http://melora.test', jobId: 'job-1');
      expect(
        (result as CancelDownloadSuccess).response.result,
        'cancelled',
      );
    });
  });

  group('GET /me/downloads', () {
    test('parsea solo las solicitudes propias que llegan', () async {
      final DownloadListResult result = await _repo(200, <String, dynamic>{
        'items': <dynamic>[
          <String, dynamic>{
            'job_id': 'job-1',
            'track_id': 'track-1',
            'state': 'downloading',
            'bytes_done': null,
            'bytes_total': null,
            'percent': null,
            'speed_bps': null,
            'eta_s': null,
          },
        ],
      }).listDownloads(baseUrl: 'http://melora.test');
      final DownloadListResponse response =
          (result as DownloadListSuccess).response;
      expect(response.items, hasLength(1));
      expect(response.items.single.jobId, 'job-1');
    });
  });

  // El doble de arriba (`_repo`/`_FixedAdapter`) verifica muy bien la
  // traducción de la respuesta y nada de la petición: responde igual sin
  // mirar a qué ruta, con qué método o con qué cuerpo se le llamó. Este
  // grupo es la contraparte: existe únicamente para que un `baseUrl + ruta`
  // mal construido (el fallo real de M13, commit 73320a0: faltaba
  // `/api/v1` en las tres rutas) o un cuerpo con una clave mal escrita
  // (que el servidor respondería con 422, y que tampoco cazaría nadie sin
  // esto) tengan una prueba que los vea rojos.
  group('la petición: ruta exacta, método y cuerpo (no derivados del repositorio)', () {
    test('requestDownload: POST /api/v1/me/downloads con el cuerpo del contrato', () async {
      final ({DownloadsRepository repository, _FixedAdapter adapter}) built =
          _repoCapturing(201, <String, dynamic>{
            'result': 'created',
            'download': <String, dynamic>{
              'job_id': 'job-5',
              'track_id': 'track-1',
              'state': 'queued',
              'bytes_done': null,
              'bytes_total': null,
              'percent': null,
              'speed_bps': null,
              'eta_s': null,
            },
          });

      await built.repository.requestDownload(
        baseUrl: 'http://melora.test',
        trackId: 'track-1',
        variantKey: 'variant-1',
        origin: explicitDownloadOrigin,
      );

      final RequestOptions? request = built.adapter.lastRequest;
      expect(request, isNotNull);
      expect(
        request!.uri.toString(),
        'http://melora.test/api/v1/me/downloads',
      );
      expect(request.method, 'POST');

      final Object? sentBody = request.data;
      expect(sentBody, isA<Map<String, dynamic>>());
      final Map<String, dynamic> sentJson = sentBody as Map<String, dynamic>;
      expect(sentJson['track_id'], 'track-1');
      expect(sentJson['variant_key'], 'variant-1');
      expect(sentJson['origin'], explicitDownloadOrigin);
    });

    test('cancelDownload: POST /api/v1/me/downloads/{job_id}/cancel', () async {
      final ({DownloadsRepository repository, _FixedAdapter adapter}) built =
          _repoCapturing(200, <String, dynamic>{'result': 'cancelled'});

      await built.repository.cancelDownload(
        baseUrl: 'http://melora.test',
        jobId: 'job-1',
      );

      final RequestOptions? request = built.adapter.lastRequest;
      expect(request, isNotNull);
      expect(
        request!.uri.toString(),
        'http://melora.test/api/v1/me/downloads/job-1/cancel',
      );
      expect(request.method, 'POST');
    });

    test('cancelDownload codifica un job_id con "/" en la ruta (R2b-L1)', () async {
      final ({DownloadsRepository repository, _FixedAdapter adapter}) built =
          _repoCapturing(200, <String, dynamic>{'result': 'cancelled'});

      await built.repository.cancelDownload(
        baseUrl: 'http://melora.test',
        jobId: 'a/b',
      );

      expect(
        built.adapter.lastRequest!.uri.toString(),
        'http://melora.test/api/v1/me/downloads/a%2Fb/cancel',
      );
    });

    test('listDownloads: GET /api/v1/me/downloads', () async {
      final ({DownloadsRepository repository, _FixedAdapter adapter}) built =
          _repoCapturing(200, <String, dynamic>{'items': <dynamic>[]});

      await built.repository.listDownloads(baseUrl: 'http://melora.test');

      final RequestOptions? request = built.adapter.lastRequest;
      expect(request, isNotNull);
      expect(
        request!.uri.toString(),
        'http://melora.test/api/v1/me/downloads',
      );
      expect(request.method, 'GET');
    });
    test('listDownloadRows pide view=rows; listDownloads no lo manda', () async {
      final ({DownloadsRepository repository, _FixedAdapter adapter}) built =
          _repoCapturing(200, <String, dynamic>{'items': <dynamic>[]});

      await (built.repository as DownloadRowsRepository).listDownloadRows(
        baseUrl: 'http://melora.test',
      );
      expect(
        built.adapter.lastRequest!.uri.toString(),
        'http://melora.test/api/v1/me/downloads?view=rows',
      );

      await built.repository.listDownloads(baseUrl: 'http://melora.test');
      expect(built.adapter.lastRequest!.uri.queryParameters, isEmpty);
    });

    test('listDownloadSummary pide view=summary y lee los contadores', () async {
      final ({DownloadsRepository repository, _FixedAdapter adapter}) built =
          _repoCapturing(200, <String, dynamic>{
            'downloading': 2,
            'queued': 3,
            'matching': 1,
            'needs_pick': 4,
            'failed': 5,
          });

      final DownloadSummaryResult result =
          await (built.repository as DownloadRowsRepository)
              .listDownloadSummary(baseUrl: 'http://melora.test');

      expect(
        built.adapter.lastRequest!.uri.toString(),
        'http://melora.test/api/v1/me/downloads?view=summary',
      );
      final DownloadRowsSummary summary =
          (result as DownloadSummarySuccess).summary;
      expect(summary.downloading, 2);
      expect(summary.queued, 3);
      expect(summary.matching, 1);
      expect(summary.needsPick, 4);
      expect(summary.failed, 5);
      expect(summary.activeCount, 6);
    });

    test('resumen: claves ausentes o negativas cuentan 0', () {
      final DownloadRowsSummary summary = DownloadRowsSummary.fromJson(
        <String, dynamic>{'downloading': -1, 'queued': 'x'},
      );
      expect(summary.activeCount, 0);
      expect(summary.failed, 0);
    });

    test('retryFailedDownload manda on_failed: retry y requestDownload no', () async {
      final ({DownloadsRepository repository, _FixedAdapter adapter}) built =
          _repoCapturing(200, <String, dynamic>{'result': 'created'});

      await (built.repository as DownloadRetryRepository).retryFailedDownload(
        baseUrl: 'http://melora.test',
        trackId: 't1',
        variantKey: 'v1',
        origin: explicitDownloadOrigin,
      );
      expect(built.adapter.lastRequest!.data, <String, dynamic>{
        'track_id': 't1',
        'variant_key': 'v1',
        'origin': explicitDownloadOrigin,
        'on_failed': 'retry',
      });

      await built.repository.requestDownload(
        baseUrl: 'http://melora.test',
        trackId: 't1',
        variantKey: 'v1',
        origin: explicitDownloadOrigin,
      );
      expect(
        (built.adapter.lastRequest!.data as Map<String, dynamic>).containsKey(
          'on_failed',
        ),
        isFalse,
      );
    });
  });
}
