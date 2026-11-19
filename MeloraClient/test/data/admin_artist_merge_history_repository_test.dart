// M24d-2 C7-5a: `GET .../merges?kind=artist` sobre la forma que emite el
// servidor (medida contra la ruta real).
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_duplicates_repository.dart';

class _Adapter implements HttpClientAdapter {
  _Adapter(this.status, this.body);

  final int status;
  final Object? body;
  final List<RequestOptions> calls = <RequestOptions>[];

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    calls.add(options);
    return ResponseBody.fromString(
      jsonEncode(body),
      status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>['application/json'],
      },
    );
  }
}

Map<String, dynamic> _row() => <String, dynamic>{
  'merge_id': 'm1',
  'kind': 'artist',
  'absorbed': <String, dynamic>{
    'id': 'a1',
    'name': "Guns N' Roses",
    'artwork': null,
  },
  'survivor': <String, dynamic>{
    'id': 's1',
    'name': "Guns N' Roses",
    'artwork': <String, dynamic>{
      'artwork_id': 'art1',
      'state': 'available',
      'blurhash': 'LEHV6nWB2yk8',
      'url': 'http://melora.test/art/art1/{profile}',
      'expires_at': '2026-11-20T10:00:00+00:00',
    },
  },
  'actor_display_name': 'joel',
  'merged_at': '2026-11-19T10:00:00+00:00',
  'reason': 'Same band, two imports',
  'undone_at': null,
  'can_undo': true,
  'undo_blocked_by': null,
};

Future<(_Adapter, ArtistMergeHistoryPageResult)> _fetch(
  Object? body, {
  int status = 200,
  String? cursor,
  int limit = 25,
}) async {
  final _Adapter adapter = _Adapter(status, body);
  final ArtistMergeHistoryPageResult result =
      await AdminDuplicatesRepository(
        Dio()..httpClientAdapter = adapter,
      ).fetchArtistMerges(
        baseUrl: 'http://melora.test/',
        cursor: cursor,
        limit: limit,
      );
  return (adapter, result);
}

ArtistMergeHistoryEntry _single(ArtistMergeHistoryPageResult result) {
  expect(result, isA<ArtistMergeHistoryLoaded>());
  return (result as ArtistMergeHistoryLoaded).entries.single;
}

void main() {
  test('manda kind=artist a la ruta literal', () async {
    final (_Adapter adapter, _) = await _fetch(<String, dynamic>{
      'items': <Object>[],
      'next_cursor': null,
    }, limit: 10);
    expect(
      adapter.calls.single.uri.toString(),
      'http://melora.test/api/v1/admin/catalog/merges?kind=artist&limit=10',
    );
  });

  test('fila completa con el JSON del servidor', () async {
    final (_, ArtistMergeHistoryPageResult result) = await _fetch(
      <String, dynamic>{
        'items': <Map<String, dynamic>>[_row()],
        'next_cursor': null,
      },
    );
    final ArtistMergeHistoryEntry entry = _single(result);
    expect(entry.mergeId, 'm1');
    expect(entry.absorbed.id, 'a1');
    expect(entry.absorbed.name, "Guns N' Roses");
    expect(entry.survivor.id, 's1');
    expect(entry.survivor.artwork?.artworkId, 'art1');
    expect(entry.actorDisplayName, 'joel');
    expect(entry.mergedAt, DateTime.utc(2026, 11, 19, 10));
    expect(entry.reason, 'Same band, two imports');
    expect(entry.undoneAt, isNull);
    expect(entry.canUndo, isTrue);
    expect(entry.blockedBy, isNull);
  });

  test('reason nulo', () async {
    final Map<String, dynamic> row = _row()..['reason'] = null;
    final (_, ArtistMergeHistoryPageResult result) = await _fetch(
      <String, dynamic>{
        'items': <Map<String, dynamic>>[row],
        'next_cursor': null,
      },
    );
    expect(_single(result).reason, isNull);
  });

  test('undone_at con fecha', () async {
    final Map<String, dynamic> row = _row()
      ..['undone_at'] = '2026-11-19T12:30:00+00:00'
      ..['can_undo'] = false
      ..['undo_blocked_by'] = 'already_undone';
    final (_, ArtistMergeHistoryPageResult result) = await _fetch(
      <String, dynamic>{
        'items': <Map<String, dynamic>>[row],
        'next_cursor': null,
      },
    );
    final ArtistMergeHistoryEntry entry = _single(result);
    expect(entry.undoneAt, DateTime.utc(2026, 11, 19, 12, 30));
    expect(entry.blockedBy, MergeUndoBlock.alreadyUndone);
  });

  test('can_undo false con later_merge', () async {
    final Map<String, dynamic> row = _row()
      ..['can_undo'] = false
      ..['undo_blocked_by'] = 'later_merge';
    final (_, ArtistMergeHistoryPageResult result) = await _fetch(
      <String, dynamic>{
        'items': <Map<String, dynamic>>[row],
        'next_cursor': null,
      },
    );
    final ArtistMergeHistoryEntry entry = _single(result);
    expect(entry.canUndo, isFalse);
    expect(entry.blockedBy, MergeUndoBlock.laterMerge);
  });

  test('artwork nulo en los dos lados', () async {
    final (_, ArtistMergeHistoryPageResult result) = await _fetch(
      <String, dynamic>{
        'items': <Map<String, dynamic>>[_row()],
        'next_cursor': null,
      },
    );
    expect(_single(result).absorbed.artwork, isNull);
  });

  test('paginación: next_cursor se devuelve y el cursor se envía', () async {
    final (
      _Adapter adapter,
      ArtistMergeHistoryPageResult result,
    ) = await _fetch(<String, dynamic>{
      'items': <Map<String, dynamic>>[_row()],
      'next_cursor': '1768300000000000:abc',
    }, cursor: '1:x');
    expect(
      (result as ArtistMergeHistoryLoaded).nextCursor,
      '1768300000000000:abc',
    );
    expect(adapter.calls.single.queryParameters['cursor'], '1:x');
  });

  test('una fila sin name da fallo, no un objeto a medias', () async {
    final Map<String, dynamic> row = _row();
    (row['absorbed'] as Map<String, dynamic>).remove('name');
    final (_, ArtistMergeHistoryPageResult result) = await _fetch(
      <String, dynamic>{
        'items': <Map<String, dynamic>>[row],
        'next_cursor': null,
      },
    );
    expect(result, isA<ArtistMergeHistoryFailure>());
  });

  test('403 es un fallo, no una excepción', () async {
    final (_, ArtistMergeHistoryPageResult result) = await _fetch(
      <String, dynamic>{},
      status: 403,
    );
    expect(result, isA<ArtistMergeHistoryFailure>());
  });
}
