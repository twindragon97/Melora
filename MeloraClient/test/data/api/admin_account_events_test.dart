// M24c-4 C5d: parseo de `admin.downloads_account.changed` y
// `admin.download.progress` con la forma que emite el servidor (§4.3).
library;

import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_downloads_queue_repository.dart';
import 'package:melora_client/data/api/realtime_events.dart';

String _envelope(Map<String, Object?> data) =>
    jsonEncode(<String, Object?>{'v': 1, 'type': 't', 'data': data});

Map<String, Object?> _accountBody() => <String, Object?>{
  'account': <String, Object?>{
    'user_id': 'u-marta',
    'display_name': 'Marta',
    'username': 'marta',
  },
  'jobs': <Object?>[
    <String, Object?>{
      'job_id': 'j1',
      'track_id': 't1',
      'title': 'Thunderstruck',
      'artist': 'AC/DC',
      // Sin `url` ni `expires_at`, como lo emite el servidor.
      'artwork': <String, Object?>{
        'artwork_id': 'a1',
        'state': 'ready',
        'blurhash': 'LEHV6nWB2yk8pyo0adR*.7kCMdnj',
      },
      'state': 'downloading',
      'progress': <String, Object?>{'bytes_done': 10, 'bytes_total': null},
      'prioritised': false,
    },
  ],
  'generated_at': '2026-11-11T10:00:00.123456+00:00',
};

void main() {
  test('admin.downloads_account.changed parsea el cuerpo de la ficha', () {
    final RealtimeEvent? event = parseRealtimeEvent(
      'admin.downloads_account.changed',
      _envelope(_accountBody()),
    );

    final AdminAccountQueue queue =
        (event! as AdminDownloadsAccountChangedEvent).queue;
    expect(queue.account.userId, 'u-marta');
    expect(queue.jobs.single.jobId, 'j1');
    expect(queue.jobs.single.state, AdminAccountJobState.downloading);
    expect(queue.jobs.single.bytesTotal, isNull);
    expect(queue.jobs.single.artwork!.artworkId, 'a1');
    expect(queue.jobs.single.artwork!.urlTemplate, isNull);
  });

  test('admin.downloads_account.changed sin account se descarta', () {
    final DebugPrintCallback original = debugPrint;
    debugPrint = (String? message, {int? wrapWidth}) {};
    addTearDown(() => debugPrint = original);

    expect(
      parseRealtimeEvent(
        'admin.downloads_account.changed',
        _envelope(_accountBody()..remove('account')),
      ),
      isNull,
    );
  });

  test('admin.download.progress parsea (attempt, seq) y bytes', () {
    final RealtimeEvent? event = parseRealtimeEvent(
      'admin.download.progress',
      _envelope(<String, Object?>{
        'job_id': 'j1',
        'attempt': 2,
        'seq': 7,
        'bytes_done': 500,
        'bytes_total': 1000,
        'phase': 'downloading',
      }),
    );

    final AdminDownloadProgressEvent progress =
        event! as AdminDownloadProgressEvent;
    expect(progress.jobId, 'j1');
    expect(progress.attempt, 2);
    expect(progress.seq, 7);
    expect(progress.bytesDone, 500);
    expect(progress.bytesTotal, 1000);
    expect(progress.phase, 'downloading');
  });

  test('admin.download.progress con bytes_total null y sin seq', () {
    final RealtimeEvent? unknownTotal = parseRealtimeEvent(
      'admin.download.progress',
      _envelope(<String, Object?>{
        'job_id': 'j1',
        'attempt': 1,
        'seq': 1,
        'bytes_done': 5,
        'bytes_total': null,
        'phase': null,
      }),
    );
    expect((unknownTotal! as AdminDownloadProgressEvent).bytesTotal, isNull);

    final DebugPrintCallback original = debugPrint;
    debugPrint = (String? message, {int? wrapWidth}) {};
    addTearDown(() => debugPrint = original);
    expect(
      parseRealtimeEvent(
        'admin.download.progress',
        _envelope(<String, Object?>{
          'job_id': 'j1',
          'attempt': 1,
          'bytes_done': 5,
        }),
      ),
      isNull,
    );
  });
}
