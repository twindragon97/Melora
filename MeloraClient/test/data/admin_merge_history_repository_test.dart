// M24d C3: `GET .../merges` y `POST .../merges/{id}/undo` sobre las formas que
// emite el servidor (`problem_response` pone `reason` junto a `code`).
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

Future<MergeUndoResult> _undo(int status, Object? body) =>
    AdminDuplicatesRepository(
      Dio()..httpClientAdapter = _Adapter(status, body),
    ).undoMerge(baseUrl: 'http://melora.test/', mergeId: 'm1');

Map<String, dynamic> _problem(String code, [Map<String, dynamic>? extra]) =>
    <String, dynamic>{
      'type': 'about:blank',
      'title': 'Conflicto',
      'status': 409,
      'code': code,
      ...?extra,
    };

void main() {
  test('undo 200: devuelve undone_at', () async {
    final MergeUndoResult result = await _undo(200, <String, dynamic>{
      'merge_id': 'm1',
      'undone_at': '2026-11-14T10:00:00+00:00',
    });
    expect(result, isA<MergeUndone>());
    expect((result as MergeUndone).undoneAt, DateTime.utc(2026, 11, 14, 10));
  });

  for (final (String wire, MergeUndoBlock block) in <(String, MergeUndoBlock)>[
    ('later_merge', MergeUndoBlock.laterMerge),
    ('audio_changed', MergeUndoBlock.audioChanged),
    ('already_undone', MergeUndoBlock.alreadyUndone),
  ]) {
    test('undo 409 merge.undo_blocked con reason $wire', () async {
      final MergeUndoResult result = await _undo(
        409,
        _problem('merge.undo_blocked', <String, dynamic>{
          'reason': wire,
          'blocking_merge_id': null,
        }),
      );
      expect(result, isA<MergeUndoBlocked>());
      expect((result as MergeUndoBlocked).reason, block);
    });
  }

  test('undo: 404, busy, conflict y 500 son resultados distintos', () async {
    expect(await _undo(404, <String, dynamic>{}), isA<MergeUndoGone>());
    expect(await _undo(409, _problem('merge.busy')), isA<MergeUndoBusy>());
    expect(
      await _undo(409, _problem('merge.conflict')),
      isA<MergeUndoFailed>(),
    );
    expect(await _undo(500, <String, dynamic>{}), isA<MergeUndoFailed>());
  });

  test('listado: forma del servidor, cursor y filas', () async {
    final _Adapter adapter = _Adapter(200, <String, dynamic>{
      'items': <Map<String, dynamic>>[
        <String, dynamic>{
          'merge_id': 'm1',
          'kind': 'track',
          'absorbed': <String, dynamic>{
            'id': 'a',
            'title': 'A',
            'artist_name': 'X',
            'duration_ms': 1000,
            'version_type': 'original',
            'artwork': null,
            'has_audio': false,
            'is_downloading': false,
          },
          'survivor': <String, dynamic>{
            'id': 'b',
            'title': 'B',
            'artist_name': 'X',
            'duration_ms': 1000,
            'version_type': 'original',
            'artwork': null,
            'has_audio': true,
            'is_downloading': false,
          },
          'actor_display_name': 'deleted user',
          'merged_at': '2026-11-13T10:42:00+00:00',
          'reason': null,
          'undone_at': null,
          'can_undo': false,
          'undo_blocked_by': 'later_merge',
        },
      ],
      'next_cursor': '1768300000000000:abc',
    });
    final MergeHistoryPageResult result =
        await AdminDuplicatesRepository(
          Dio()..httpClientAdapter = adapter,
        ).fetchTrackMerges(
          baseUrl: 'http://melora.test/',
          cursor: '1:x',
          limit: 10,
        );

    expect(result, isA<MergeHistoryLoaded>());
    final MergeHistoryLoaded loaded = result as MergeHistoryLoaded;
    expect(loaded.nextCursor, '1768300000000000:abc');
    expect(loaded.entries.single.actorDisplayName, 'deleted user');
    expect(loaded.entries.single.blockedBy, MergeUndoBlock.laterMerge);
    expect(adapter.calls.single.queryParameters, <String, Object>{
      'kind': 'track',
      'limit': 10,
      'cursor': '1:x',
    });
  });

  Future<MergeResult> merge(int status, Object? body) =>
      AdminDuplicatesRepository(
        Dio()..httpClientAdapter = _Adapter(status, body),
      ).mergeTracks(
        baseUrl: 'http://melora.test/',
        absorbedId: 'a',
        survivorId: 'b',
      );

  test(
    'merge: 404 es notFound y 409 merge.stale es stale, no el mismo',
    () async {
      final MergeResult missing = await merge(404, <String, dynamic>{
        'code': 'not_found',
      });
      final MergeResult stale = await merge(409, _problem('merge.stale'));
      expect((missing as MergeFailed).failure, MergeFailure.notFound);
      expect((stale as MergeFailed).failure, MergeFailure.stale);
    },
  );

  test(
    'listado: 422 o cuerpo ilegible es un fallo, no una excepción',
    () async {
      final AdminDuplicatesRepository repository = AdminDuplicatesRepository(
        Dio()..httpClientAdapter = _Adapter(422, <String, dynamic>{}),
      );
      expect(
        await repository.fetchTrackMerges(baseUrl: 'http://melora.test/'),
        isA<MergeHistoryFailure>(),
      );
    },
  );
}
