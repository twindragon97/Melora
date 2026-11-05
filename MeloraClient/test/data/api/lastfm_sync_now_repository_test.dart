/// M22b C3: `syncLovedNow` contra `m22b-loved-sync.md` §4.2 (`202` con estado,
/// `429` con `Retry-After`, `409` de vínculo).
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/domain/lastfm.dart';

class _Adapter implements HttpClientAdapter {
  _Adapter(this.statusCode, this.body, {this.retryAfter, this.repeated});

  final int statusCode;
  final Object? body;
  final String? retryAfter;

  /// Cabecera `Retry-After` repetida: un valor por línea.
  final List<String>? repeated;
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
      jsonEncode(body),
      statusCode,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
        'retry-after':
            ?repeated ?? (retryAfter == null ? null : <String>[retryAfter!]),
      },
    );
  }
}

LastFmRepository _repository(_Adapter adapter) {
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  );
  dio.httpClientAdapter = adapter;
  return DioLastFmRepository(dio);
}

Map<String, dynamic> _linkedBody() => <String, dynamic>{
  'state': 'linked',
  'username': 'joel',
  'linked_at': '2026-10-30T10:00:00Z',
  'pending': null,
  'last_failure': null,
  'instance': <String, dynamic>{
    'state': 'configured',
    'missing_settings': null,
  },
  'manage_apps_url': 'https://www.last.fm/settings/applications',
  'loved_sync': <String, dynamic>{
    'state': 'syncing',
    'paused_reason': null,
    'total': 10,
    'added': 10,
    'pending': 0,
    'needs_pick': 0,
    'not_found': 0,
    'failed': 0,
    'last_synced_at': null,
    'sync_now_available_at': '2026-11-04T10:05:00Z',
  },
};

void main() {
  const String base = 'http://melora.test';

  test('202: POST sin cuerpo a /loved-sync y estado con loved_sync', () async {
    final _Adapter adapter = _Adapter(202, _linkedBody());
    final LastFmResult<LastFmStatus> result = await _repository(
      adapter,
    ).syncLovedNow(baseUrl: base);

    expect(adapter.lastRequest!.method, 'POST');
    expect(
      adapter.lastRequest!.uri.toString(),
      '$base/api/v1/me/integrations/lastfm/loved-sync',
    );
    final LastFmStatus status = (result as LastFmSuccess<LastFmStatus>).value;
    expect(status.lovedSync!.state, LastFmLovedSyncState.syncing);
    expect(status.lovedSync!.syncNowAvailableAt, isNotNull);
  });

  test('429 con Retry-After: rateLimited y plazo en segundos', () async {
    final LastFmResult<LastFmStatus> result = await _repository(
      _Adapter(429, <String, dynamic>{
        'code': 'rate_limited',
      }, retryAfter: '180'),
    ).syncLovedNow(baseUrl: base);

    final LastFmFailure<LastFmStatus> failure =
        result as LastFmFailure<LastFmStatus>;
    expect(failure.code, LastFmErrorCode.rateLimited);
    expect(failure.retryAfter, const Duration(seconds: 180));
  });

  test('429 sin Retry-After legible: plazo nulo', () async {
    final LastFmResult<LastFmStatus> result = await _repository(
      _Adapter(429, <String, dynamic>{
        'code': 'rate_limited',
      }, retryAfter: 'Wed, 21 Oct 2026 07:28:00 GMT'),
    ).syncLovedNow(baseUrl: base);

    final LastFmFailure<LastFmStatus> failure =
        result as LastFmFailure<LastFmStatus>;
    expect(failure.code, LastFmErrorCode.rateLimited);
    expect(failure.retryAfter, isNull);
  });

  Future<Duration?> retryAfterOf(_Adapter adapter) async {
    final LastFmResult<LastFmStatus> result = await _repository(
      adapter,
    ).syncLovedNow(baseUrl: base);
    final LastFmFailure<LastFmStatus> failure =
        result as LastFmFailure<LastFmStatus>;
    expect(failure.code, LastFmErrorCode.rateLimited);
    return failure.retryAfter;
  }

  test('429 con Retry-After repetido: no lanza y usa el primero', () async {
    final Duration? wait = await retryAfterOf(
      _Adapter(
        429,
        <String, dynamic>{'code': 'rate_limited'},
        repeated: <String>['120', '30'],
      ),
    );
    expect(wait, const Duration(seconds: 120));
  });

  test('429 con Retry-After de más de 1 h: se trata como ausente', () async {
    final Duration? atCap = await retryAfterOf(
      _Adapter(429, <String, dynamic>{
        'code': 'rate_limited',
      }, retryAfter: '3600'),
    );
    final Duration? overCap = await retryAfterOf(
      _Adapter(429, <String, dynamic>{
        'code': 'rate_limited',
      }, retryAfter: '3601'),
    );
    final Duration? huge = await retryAfterOf(
      _Adapter(429, <String, dynamic>{
        'code': 'rate_limited',
      }, retryAfter: '9999999999999999'),
    );
    expect(atCap, const Duration(hours: 1));
    expect(overCap, isNull);
    expect(huge, isNull);
  });

  test('409 lastfm_auth_error y lastfm_not_linked', () async {
    final LastFmResult<LastFmStatus> authError = await _repository(
      _Adapter(409, <String, dynamic>{'code': 'lastfm_auth_error'}),
    ).syncLovedNow(baseUrl: base);
    final LastFmResult<LastFmStatus> notLinked = await _repository(
      _Adapter(409, <String, dynamic>{'code': 'lastfm_not_linked'}),
    ).syncLovedNow(baseUrl: base);

    expect(
      (authError as LastFmFailure<LastFmStatus>).code,
      LastFmErrorCode.authError,
    );
    expect(
      (notLinked as LastFmFailure<LastFmStatus>).code,
      LastFmErrorCode.notLinked,
    );
  });
}
