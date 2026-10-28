// Filas de `GET /me/downloads?view=rows` (M14 S8/S8b): ids anulables,
// row_state y display_snapshot, sin romper `items` (la vista de M13).

import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_responses.dart';

Map<String, dynamic> _row(Map<String, dynamic> overrides) => <String, dynamic>{
  'job_id': 'job-1',
  'track_id': 't1',
  'variant_key': 'v1',
  'state': 'downloading',
  'phase': null,
  'bytes_done': 10,
  'bytes_total': 100,
  'percent': 10.0,
  'speed_bps': null,
  'eta_s': null,
  'failure_reason': null,
  'row_state': 'downloading',
  'resolution_id': null,
  'failure_class': null,
  'external_video_id': null,
  'display_snapshot': null,
  ...overrides,
};

DownloadListResponse _parse(List<Map<String, dynamic>> rows) =>
    DownloadListResponse.fromJson(<String, dynamic>{'items': rows});

void main() {
  _queueFieldTests();

  test('fila completa: lee todos los campos', () {
    final DownloadListRow row = _parse(<Map<String, dynamic>>[
      _row(<String, dynamic>{
        'row_state': 'failed',
        'failure_reason': 'boom',
        'failure_class': 'permanent',
        'display_snapshot': <String, dynamic>{
          'title': 'Song',
          'artists': <String>['A', 'B'],
          'duration': 215000,
          'thumbnail': null,
        },
      }),
    ]).rows.single;

    expect(row.jobId, 'job-1');
    expect(row.trackId, 't1');
    expect(row.variantKey, 'v1');
    expect(row.rowState, DownloadRowState.failed);
    expect(row.failureReason, 'boom');
    expect(row.failureClass, 'permanent');
    expect(row.percent, 10.0);
    expect(row.displaySnapshot!.title, 'Song');
    expect(row.displaySnapshot!.artists, <String>['A', 'B']);
    expect(row.displaySnapshot!.durationMs, 215000);
    expect(row.displaySnapshot!.thumbnail, isNull);
  });

  test('ids nulos: la fila se conserva en rows pero no entra en items', () {
    final DownloadListResponse response = _parse(<Map<String, dynamic>>[
      _row(<String, dynamic>{
        'job_id': null,
        'track_id': null,
        'variant_key': null,
        'row_state': 'needs_pick',
        'resolution_id': 'res-1',
        'external_video_id': 'vid',
      }),
      _row(<String, dynamic>{}),
    ]);

    expect(response.rows, hasLength(2));
    expect(response.items, hasLength(1));
    expect(response.items.single.jobId, 'job-1');
    final DownloadListRow noJob = response.rows.first;
    expect(noJob.canCancel, isFalse);
    expect(noJob.rowState, DownloadRowState.needsPick);
    expect(noJob.resolutionId, 'res-1');
    expect(noJob.externalVideoId, 'vid');
    expect(response.rows.last.canCancel, isTrue);
  });

  test('row_state ausente o desconocido es queued', () {
    final DownloadListResponse response = _parse(<Map<String, dynamic>>[
      _row(<String, dynamic>{'row_state': 'something_new'}),
      _row(<String, dynamic>{'row_state': null}),
    ]);
    expect(
      response.rows.map((DownloadListRow r) => r.rowState),
      everyElement(DownloadRowState.queued),
    );
  });

  test(
    'display_snapshot que no es objeto es null; artists raros se filtran',
    () {
      final DownloadListResponse response = _parse(<Map<String, dynamic>>[
        _row(<String, dynamic>{'display_snapshot': 'x'}),
        _row(<String, dynamic>{
          'display_snapshot': <String, dynamic>{
            'title': 'T',
            'artists': <Object?>['A', 3, null],
          },
        }),
      ]);
      expect(response.rows.first.displaySnapshot, isNull);
      expect(response.rows.last.displaySnapshot!.artists, <String>['A']);
      expect(response.rows.last.displaySnapshot!.durationMs, isNull);
    },
  );

  test('canRetry exige fallida con pista y variante', () {
    DownloadListRow parse(Map<String, dynamic> o) =>
        _parse(<Map<String, dynamic>>[_row(o)]).rows.single;
    expect(parse(<String, dynamic>{'row_state': 'failed'}).canRetry, isTrue);
    expect(parse(<String, dynamic>{}).canRetry, isFalse);
    expect(
      parse(<String, dynamic>{
        'row_state': 'failed',
        'variant_key': null,
      }).canRetry,
      isFalse,
    );
  });

  test('items que no es lista o elemento no objeto: FormatException', () {
    expect(
      () => DownloadListResponse.fromJson(<String, dynamic>{'items': 3}),
      throwsFormatException,
    );
    expect(
      () => DownloadListResponse.fromJson(<String, dynamic>{
        'items': <Object?>[1],
      }),
      throwsFormatException,
    );
  });
  test('percent no finito (1e400) se lee como ausente y uno fuera de rango se '
      'recorta a 0-100', () {
    final DownloadListResponse response = DownloadListResponse.fromJson(
      jsonDecode(
            '{"items": [{"job_id": "j", "track_id": "t", "variant_key": "v", '
            '"state": "downloading", "percent": 1e400, "speed_bps": 1e400, '
            '"row_state": "downloading"}, '
            '{"job_id": "j2", "track_id": "t2", "variant_key": "v", '
            '"state": "downloading", "percent": 250, "row_state": "downloading"}]}',
          )
          as Map<String, dynamic>,
    );

    expect(response.rows[0].percent, isNull);
    expect(response.rows[0].speedBps, isNull);
    expect(response.rows[1].percent, 100.0);
  });
}

// M15 (ADR-0028 §6): `queue_position`, `queue_wait` y `paused_by_you` son
// aditivos y nulables; lo que falta o viene null no rompe.
void _queueFieldTests() {
  test('sin los campos de cola: nulos, la fila se lee igual', () {
    final DownloadListResponse response = _parse(<Map<String, dynamic>>[
      _row(<String, dynamic>{}),
    ]);
    expect(response.rows.single.queuePosition, isNull);
    expect(response.rows.single.queueWait, isNull);
    expect(response.pausedByYou, isNull);
  });

  test('con los campos de cola: se leen, y la raíz trae paused_by_you', () {
    final DownloadListResponse response = DownloadListResponse.fromJson(
      <String, dynamic>{
        'paused_by_you': true,
        'items': <Map<String, dynamic>>[
          _row(<String, dynamic>{
            'row_state': 'queued',
            'queue_position': 3,
            'queue_wait': 'your_limit',
          }),
        ],
      },
    );
    expect(response.rows.single.queuePosition, 3);
    expect(response.rows.single.queueWait, DownloadQueueWait.yourLimit);
    expect(response.pausedByYou, isTrue);
  });

  test('queue_wait desconocido es waiting_turn; null o no texto es null', () {
    DownloadQueueWait? wait(Object? value) => _parse(<Map<String, dynamic>>[
      _row(<String, dynamic>{'queue_wait': value}),
    ]).rows.single.queueWait;

    expect(wait('algo_nuevo'), DownloadQueueWait.waitingTurn);
    expect(wait('paused_by_you'), DownloadQueueWait.pausedByYou);
    expect(wait(null), isNull);
    expect(wait(7), isNull);
  });

  test('tipos equivocados no rompen: position no entero y paused_by_you no '
      'bool se leen como ausentes', () {
    final DownloadListResponse response = DownloadListResponse.fromJson(
      <String, dynamic>{
        'paused_by_you': 'yes',
        'items': <Map<String, dynamic>>[
          _row(<String, dynamic>{'queue_position': '3'}),
        ],
      },
    );
    expect(response.rows.single.queuePosition, isNull);
    expect(response.pausedByYou, isNull);
  });

  test('reprioritizable: true, false y ausente (null) se leen tal cual', () {
    bool? read(Map<String, dynamic> overrides) => _parse(<Map<String, dynamic>>[
      _row(overrides),
    ]).rows.single.reprioritizable;

    expect(read(<String, dynamic>{'reprioritizable': true}), isTrue);
    expect(read(<String, dynamic>{'reprioritizable': false}), isFalse);
    expect(read(<String, dynamic>{}), isNull);
    expect(read(<String, dynamic>{'reprioritizable': 'yes'}), isNull);
  });

  test('bulk_id se lee por tipo, no por presencia; hasSameContentAs y '
      'withProgress lo conservan', () {
    DownloadListRow row(Object? value) => _parse(<Map<String, dynamic>>[
      _row(<String, dynamic>{'bulk_id': value}),
    ]).rows.single;

    expect(row('bulk-1').bulkId, 'bulk-1');
    expect(row(null).bulkId, isNull);
    expect(row(7).bulkId, isNull);
    expect(row('a').hasSameContentAs(row('b')), isFalse);
    expect(
      row('bulk-1')
          .withProgress(
            attempt: 1,
            progressSeq: 1,
            phase: null,
            bytesDone: null,
            bytesTotal: null,
            percent: null,
            speedBps: null,
            etaS: null,
          )
          .bulkId,
      'bulk-1',
    );
  });

  test('hasSameContentAs distingue un cambio solo de reprioritizable y '
      'withProgress lo conserva', () {
    DownloadListRow row(Object? value) => _parse(<Map<String, dynamic>>[
      _row(<String, dynamic>{'reprioritizable': value}),
    ]).rows.single;

    expect(row(true).hasSameContentAs(row(true)), isTrue);
    expect(row(true).hasSameContentAs(row(false)), isFalse);
    expect(row(null).hasSameContentAs(row(false)), isFalse);
    expect(
      row(false)
          .withProgress(
            attempt: 1,
            progressSeq: 1,
            phase: null,
            bytesDone: null,
            bytesTotal: null,
            percent: null,
            speedBps: null,
            etaS: null,
          )
          .reprioritizable,
      isFalse,
    );
  });

  test('hasSameContentAs distingue un cambio solo de queue_position o de '
      'queue_wait, y withProgress los conserva', () {
    DownloadListRow row(Map<String, dynamic> overrides) =>
        _parse(<Map<String, dynamic>>[_row(overrides)]).rows.single;

    final DownloadListRow base = row(<String, dynamic>{
      'queue_position': 2,
      'queue_wait': 'waiting_turn',
    });
    expect(
      base.hasSameContentAs(
        row(<String, dynamic>{
          'queue_position': 2,
          'queue_wait': 'waiting_turn',
        }),
      ),
      isTrue,
    );
    expect(
      base.hasSameContentAs(
        row(<String, dynamic>{
          'queue_position': 1,
          'queue_wait': 'waiting_turn',
        }),
      ),
      isFalse,
    );
    expect(
      base.hasSameContentAs(
        row(<String, dynamic>{'queue_position': 2, 'queue_wait': 'your_limit'}),
      ),
      isFalse,
    );

    final DownloadListRow progressed = base.withProgress(
      attempt: 1,
      progressSeq: 1,
      phase: null,
      bytesDone: null,
      bytesTotal: null,
      percent: null,
      speedBps: null,
      etaS: null,
    );
    expect(progressed.queuePosition, 2);
    expect(progressed.queueWait, DownloadQueueWait.waitingTurn);
  });
}
