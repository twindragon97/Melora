/// M21 C2: `lastfm_repository.dart` contra `m21-lastfm-link.md` §1.1-§1.5. Los
/// cuerpos tienen la forma literal del contrato.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/domain/lastfm.dart';

class _FixedAdapter implements HttpClientAdapter {
  _FixedAdapter(this.statusCode, this.body);

  final int statusCode;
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
    return ResponseBody.fromString(
      body == null ? '' : jsonEncode(body),
      statusCode,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }
}

const String _base = 'http://melora.test';
const String _root = '$_base/api/v1/me/integrations/lastfm';

LastFmRepository _repository(_FixedAdapter adapter) {
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  );
  dio.httpClientAdapter = adapter;
  return DioLastFmRepository(dio);
}

Map<String, dynamic> _pendingBody() => <String, dynamic>{
  'state': 'pending',
  'username': null,
  'linked_at': null,
  'pending': <String, dynamic>{
    'authorize_url': 'https://www.last.fm/api/auth/?api_key=k&token=t&cb=c',
    'expires_at': '2026-10-29T12:00:00Z',
    'callback_available': true,
  },
  'last_failure': null,
  'instance': <String, dynamic>{
    'state': 'configured',
    'missing_settings': null,
  },
  'manage_apps_url': 'https://www.last.fm/settings/applications',
};

Map<String, dynamic> _linkedBody() => <String, dynamic>{
  'state': 'linked',
  'username': 'joel',
  'linked_at': '2026-10-29T10:00:00Z',
  'pending': null,
  'last_failure': null,
  'instance': <String, dynamic>{
    'state': 'configured',
    'missing_settings': null,
  },
  'manage_apps_url': 'https://www.last.fm/settings/applications',
};

LastFmStatus _success(LastFmResult<LastFmStatus> result) =>
    (result as LastFmSuccess<LastFmStatus>).value;

LastFmErrorCode _code(LastFmResult<Object?> result) =>
    (result as LastFmFailure<Object?>).code;

void main() {
  group('estado (§1.1)', () {
    test('GET a la ruta y parsea el cuerpo', () async {
      final _FixedAdapter adapter = _FixedAdapter(200, _linkedBody());

      final LastFmStatus status = _success(
        await _repository(adapter).status(baseUrl: '$_base/'),
      );

      expect(adapter.lastRequest!.method, 'GET');
      expect(adapter.lastRequest!.uri.toString(), _root);
      expect(status.linkState, LastFmLinkState.linked);
      expect(status.username, 'joel');
    });

    test('un cuerpo que no es un objeto es respuesta inválida', () async {
      final LastFmResult<LastFmStatus> result = await _repository(
        _FixedAdapter(200, <String>['x']),
      ).status(baseUrl: _base);
      expect(_code(result), LastFmErrorCode.invalidResponse);
    });
  });

  group('iniciar (§1.2)', () {
    test('POST /link sin cuerpo y estado pending con la URL', () async {
      final _FixedAdapter adapter = _FixedAdapter(200, _pendingBody());

      final LastFmStatus status = _success(
        await _repository(adapter).startLink(baseUrl: _base),
      );

      expect(adapter.lastRequest!.method, 'POST');
      expect(adapter.lastRequest!.uri.toString(), '$_root/link');
      expect(adapter.lastRequest!.data, isNull);
      expect(status.linkState, LastFmLinkState.pending);
      expect(
        status.pending!.authorizeUrl,
        'https://www.last.fm/api/auth/?api_key=k&token=t&cb=c',
      );
    });

    final Map<String, (int, String, LastFmErrorCode)> errors =
        <String, (int, String, LastFmErrorCode)>{
          'sin credenciales': (
            409,
            'lastfm_not_configured',
            LastFmErrorCode.notConfigured,
          ),
          'ya vinculada': (
            409,
            'lastfm_already_linked',
            LastFmErrorCode.alreadyLinked,
          ),
          'Last.fm caído': (
            502,
            'lastfm_unavailable',
            LastFmErrorCode.unavailable,
          ),
          'clave de instancia rechazada': (
            502,
            'lastfm_instance_rejected',
            LastFmErrorCode.instanceRejected,
          ),
          'límite de peticiones': (
            429,
            'rate_limited',
            LastFmErrorCode.rateLimited,
          ),
        };
    for (final MapEntry<String, (int, String, LastFmErrorCode)> entry
        in errors.entries) {
      test('${entry.key}: ${entry.value.$2}', () async {
        final LastFmResult<LastFmStatus> result = await _repository(
          _FixedAdapter(entry.value.$1, <String, dynamic>{
            'code': entry.value.$2,
          }),
        ).startLink(baseUrl: _base);
        expect(_code(result), entry.value.$3);
      });
    }
  });

  group('confirmar (§1.3)', () {
    test('POST /link/confirm: 200 con linked', () async {
      final _FixedAdapter adapter = _FixedAdapter(200, _linkedBody());

      final LastFmStatus status = _success(
        await _repository(adapter).confirmLink(baseUrl: _base),
      );

      expect(adapter.lastRequest!.method, 'POST');
      expect(adapter.lastRequest!.uri.toString(), '$_root/link/confirm');
      expect(status.linkState, LastFmLinkState.linked);
    });

    test('200 con pending (aún no autorizado) llega como pending', () async {
      final LastFmStatus status = _success(
        await _repository(
          _FixedAdapter(200, _pendingBody()),
        ).confirmLink(baseUrl: _base),
      );
      expect(status.linkState, LastFmLinkState.pending);
    });

    test('200 con not_linked y last_failure: fallo terminal', () async {
      final LastFmStatus status = _success(
        await _repository(
          _FixedAdapter(200, <String, dynamic>{
            'state': 'not_linked',
            'username': null,
            'linked_at': null,
            'pending': null,
            'last_failure': 'already_linked_elsewhere',
            'instance': <String, dynamic>{
              'state': 'configured',
              'missing_settings': null,
            },
            'manage_apps_url': 'https://www.last.fm/settings/applications',
          }),
        ).confirmLink(baseUrl: _base),
      );
      expect(status.linkState, LastFmLinkState.notLinked);
      expect(status.lastFailure, LastFmLinkFailure.alreadyLinkedElsewhere);
    });

    test('404 lastfm_no_pending', () async {
      final LastFmResult<LastFmStatus> result = await _repository(
        _FixedAdapter(404, <String, dynamic>{'code': 'lastfm_no_pending'}),
      ).confirmLink(baseUrl: _base);
      expect(_code(result), LastFmErrorCode.noPending);
    });

    test('502 lastfm_unavailable y 429 rate_limited', () async {
      expect(
        _code(
          await _repository(
            _FixedAdapter(502, <String, dynamic>{'code': 'lastfm_unavailable'}),
          ).confirmLink(baseUrl: _base),
        ),
        LastFmErrorCode.unavailable,
      );
      expect(
        _code(
          await _repository(
            _FixedAdapter(429, <String, dynamic>{'code': 'rate_limited'}),
          ).confirmLink(baseUrl: _base),
        ),
        LastFmErrorCode.rateLimited,
      );
    });
  });

  group('cancelar y desvincular (§1.4, §1.5)', () {
    test('DELETE /link/pending: 204', () async {
      final _FixedAdapter adapter = _FixedAdapter(204, null);

      final LastFmResult<void> result = await _repository(
        adapter,
      ).cancelPending(baseUrl: _base);

      expect(result, isA<LastFmSuccess<void>>());
      expect(adapter.lastRequest!.method, 'DELETE');
      expect(adapter.lastRequest!.uri.toString(), '$_root/link/pending');
    });

    test('DELETE /link: 204', () async {
      final _FixedAdapter adapter = _FixedAdapter(204, null);

      final LastFmResult<void> result = await _repository(
        adapter,
      ).unlink(baseUrl: _base);

      expect(result, isA<LastFmSuccess<void>>());
      expect(adapter.lastRequest!.method, 'DELETE');
      expect(adapter.lastRequest!.uri.toString(), '$_root/link');
    });

    test('un 5xx sin código propio es inesperado', () async {
      final LastFmResult<void> result = await _repository(
        _FixedAdapter(500, <String, dynamic>{'code': 'internal'}),
      ).unlink(baseUrl: _base);
      expect(_code(result), LastFmErrorCode.unexpected);
    });
  });

  test(
    'el código anidado en error no se lee: el servidor emite code en la raíz',
    () async {
      final LastFmResult<LastFmStatus> result = await _repository(
        _FixedAdapter(409, <String, dynamic>{
          'error': <String, dynamic>{'code': 'lastfm_already_linked'},
        }),
      ).startLink(baseUrl: _base);
      expect(_code(result), LastFmErrorCode.unexpected);
    },
  );
}
