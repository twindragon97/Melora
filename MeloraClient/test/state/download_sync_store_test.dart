// Almacén de descargas (M19 C2): suelo por usuario, mapeo de `row_state`,
// `removed` y progreso fuera del suelo.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_signed_in_session.dart';

class _FakeChannelController extends RealtimeChannelController {
  static final StreamController<RealtimeEvent> controller =
      StreamController<RealtimeEvent>.broadcast();

  @override
  Stream<RealtimeEvent> get events => controller.stream;

  @override
  RealtimeConnectionState build() => const RealtimeStopped();
}

Map<String, Object?> rowJson({
  String track = 't1',
  String rowState = 'queued',
  String? jobId = 'j1',
  int? attempt = 1,
  int? progressSeq = 0,
  double? percent,
}) => <String, Object?>{
  'job_id': jobId,
  'track_id': track,
  'variant_key': 'default',
  'state': rowState,
  'row_state': rowState,
  'percent': percent,
  'attempt': attempt,
  'progress_seq': progressSeq,
};

DownloadListRow row({
  String track = 't1',
  String rowState = 'queued',
  String? jobId = 'j1',
  int? attempt = 1,
  int? progressSeq = 0,
}) => DownloadListRow.fromJson(
  rowJson(
    track: track,
    rowState: rowState,
    jobId: jobId,
    attempt: attempt,
    progressSeq: progressSeq,
  ),
);

const String t1Key = 'track|t1|default';

const RemovedDownloadRow t1Gone = RemovedDownloadRow(
  trackId: 't1',
  variantKey: 'default',
  externalVideoId: null,
  rowState: 'available',
);

void main() {
  late ProviderContainer container;

  DownloadSyncStore store() =>
      container.read(downloadSyncStoreProvider.notifier);
  DownloadSyncState current() => container.read(downloadSyncStoreProvider);

  void snapshot(int? version, List<DownloadListRow> rows) =>
      store().applySnapshot(
        version: version,
        rows: rows,
        bulks: const <Map<String, Object?>>[],
        summary: const DownloadRowsSummary(),
      );

  void changed(
    int? version, {
    List<DownloadListRow> upserts = const <DownloadListRow>[],
    List<RemovedDownloadRow> removed = const <RemovedDownloadRow>[],
  }) => store().applyChanged(
    version: version,
    upserts: upserts,
    removed: removed,
    bulks: const <Map<String, Object?>>[],
    summary: null,
  );

  test(
    'una foto sin lotes (null) conserva los existentes; con lista vacia los vacia',
    () {
      store().applyChanged(
        version: 1,
        upserts: const <DownloadListRow>[],
        removed: const <RemovedDownloadRow>[],
        bulks: <Map<String, Object?>>[
          <String, Object?>{'id': 'b1'},
          <String, Object?>{'id': 'b2'},
        ],
        summary: null,
      );
      store().applySnapshot(
        version: 2,
        rows: <DownloadListRow>[row()],
        summary: const DownloadRowsSummary(),
      );
      expect(current().bulks, hasLength(2));
      expect(current().floor, 2);

      store().applySnapshot(
        version: 3,
        rows: const <DownloadListRow>[],
        bulks: const <Map<String, Object?>>[],
        summary: const DownloadRowsSummary(),
      );
      expect(current().bulks, isEmpty);
    },
  );

  void progress(String jobId, int? attempt, int? seq, double percent) =>
      store().applyProgress(
        jobId: jobId,
        attempt: attempt,
        progressSeq: seq,
        phase: 'fetching',
        bytesDone: null,
        bytesTotal: null,
        percent: percent,
      );

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        realtimeChannelControllerProvider.overrideWith(
          _FakeChannelController.new,
        ),
      ],
    );
    addTearDown(container.dispose);
    container.listen(downloadSyncStoreProvider, (_, _) {});
  });

  group('applySummary', () {
    void summaryAt(int? version, int downloading) => store().applySummary(
      version: version,
      summary: DownloadRowsSummary(downloading: downloading),
    );

    test('con version igual o mayor entra y sube el suelo', () {
      snapshot(10, <DownloadListRow>[row()]);
      summaryAt(10, 3);
      expect(current().summary.downloading, 3);
      summaryAt(12, 4);
      expect(current().summary.downloading, 4);
      expect(current().floor, 12);
    });

    test('con version menor o nula (habiendo suelo) se descarta', () {
      snapshot(10, <DownloadListRow>[row()]);
      summaryAt(9, 3);
      summaryAt(null, 3);
      expect(current().summary.downloading, 0);
      expect(current().floor, 10);
    });

    test('sin suelo entra, y la version nula no lo sube', () {
      summaryAt(null, 2);
      expect(current().summary.downloading, 2);
      expect(current().floor, isNull);
    });

    test('no toca filas ni lotes', () {
      store().applySnapshot(
        version: 10,
        rows: <DownloadListRow>[row()],
        bulks: <Map<String, Object?>>[
          <String, Object?>{'id': 'b1'},
        ],
        summary: const DownloadRowsSummary(),
      );
      summaryAt(11, 3);
      expect(current().rows.keys, <String>[t1Key]);
      expect(current().bulks, hasLength(1));
    });
  });

  group('suelo', () {
    test('una foto o un cambio por debajo del suelo se descartan', () {
      snapshot(10, <DownloadListRow>[row(rowState: 'downloading')]);
      snapshot(9, <DownloadListRow>[]);
      expect(current().rows, hasLength(1));
      changed(9, upserts: <DownloadListRow>[row(track: 't2')]);
      expect(current().rows.keys, <String>[t1Key]);
      expect(current().floor, 10);
    });

    test('con versión igual se aplica y la mayor sube el suelo', () {
      snapshot(10, <DownloadListRow>[row()]);
      changed(10, upserts: <DownloadListRow>[row(track: 't2')]);
      expect(current().rows, hasLength(2));
      changed(12, upserts: <DownloadListRow>[row(track: 't3')]);
      expect(current().floor, 12);
    });

    test(
      'una versión ausente no sube el suelo y se descarta si ya hay uno',
      () {
        snapshot(null, <DownloadListRow>[row()]);
        expect(current().floor, isNull);
        expect(current().rows, hasLength(1));
        snapshot(5, <DownloadListRow>[row(track: 't2')]);
        snapshot(null, <DownloadListRow>[row(track: 't3')]);
        expect(current().floor, 5);
        expect(current().rows.keys, <String>['track|t2|default']);
      },
    );

    test('carrera E2: foto v10 tras la respuesta de cancel v11 se ignora', () {
      snapshot(9, <DownloadListRow>[row(rowState: 'downloading')]);
      store().applyActionResponse(
        version: 11,
        removed: const <RemovedDownloadRow>[t1Gone],
      );
      expect(current().rows, isEmpty);
      snapshot(10, <DownloadListRow>[row(rowState: 'downloading')]);
      expect(current().rows, isEmpty);
      expect(current().floor, 11);
    });

    test('el cambio de usuario reinicia todo, suelo incluido', () async {
      snapshot(50, <DownloadListRow>[row()]);
      final FakeSignedInSession session =
          container.read(sessionControllerProvider.notifier)
              as FakeSignedInSession;
      session.signInAs('user-b');
      await pumpEventQueue();
      expect(current().floor, isNull);
      expect(current().rows, isEmpty);
      snapshot(1, <DownloadListRow>[row(track: 't9')]);
      expect(current().rows, hasLength(1));
    });
  });

  group('removed', () {
    test(
      'sale con el row_state final del servidor y un upsert la recupera',
      () {
        snapshot(1, <DownloadListRow>[row(rowState: 'downloading')]);
        changed(2, removed: const <RemovedDownloadRow>[t1Gone]);
        expect(current().rows, isEmpty);
        expect(current().departed[t1Key], 'available');
        changed(3, upserts: <DownloadListRow>[row()]);
        expect(current().departed, isEmpty);
        expect(current().rows[t1Key]!.rowState, DownloadRowState.queued);
      },
    );

    test('la clave de una fila externa usa el external_video_id', () {
      final DownloadListRow external = DownloadListRow.fromJson(
        <String, Object?>{'external_video_id': 'vid', 'row_state': 'matching'},
      );
      expect(external.key, 'external|vid');
    });
  });

  group('progreso', () {
    test('se ordena por (attempt, seq) y el nulo es el más bajo', () {
      snapshot(1, <DownloadListRow>[
        row(rowState: 'downloading', attempt: null, progressSeq: null),
      ]);
      progress('j1', 1, 1, 10);
      expect(current().rows[t1Key]!.percent, 10);
      progress('j1', 1, 1, 99); // igual: no es mayor
      progress('j1', 1, 0, 99); // seq menor
      progress('j1', null, 5, 99); // attempt nulo es menor
      expect(current().rows[t1Key]!.percent, 10);
      progress('j1', 1, 2, 20);
      progress('j1', 2, 0, 30); // otro intento, aunque seq baje
      expect(current().rows[t1Key]!.percent, 30);
      progress('j1', 1, 9, 99);
      expect(current().rows[t1Key]!.percent, 30);
    });

    test('se ignora en una fila que no descarga o de otro job', () {
      snapshot(1, <DownloadListRow>[
        row(),
        row(track: 't2', rowState: 'downloading', jobId: 'j2'),
      ]);
      progress('j1', 1, 5, 50);
      progress('j-otro', 1, 5, 50);
      expect(current().rows[t1Key]!.percent, isNull);
      expect(current().rows['track|t2|default']!.percent, isNull);
    });

    test('no lo frena el suelo', () {
      snapshot(100, <DownloadListRow>[row(rowState: 'downloading')]);
      progress('j1', 1, 1, 42);
      expect(current().rows[t1Key]!.percent, 42);
      expect(current().floor, 100);
    });
  });

  group('canal', () {
    test('foto, progreso y cambio viejo del canal llegan al almacén', () async {
      final StreamController<RealtimeEvent> events =
          _FakeChannelController.controller;
      events.add(
        DownloadsSnapshotEvent(
          version: 4,
          rows: <Map<String, Object?>>[rowJson(rowState: 'downloading')],
          summary: const <String, Object?>{'downloading': 1},
          bulks: const <Map<String, Object?>>[],
        ),
      );
      await pumpEventQueue();
      expect(current().summary.downloading, 1);
      events.add(
        const DownloadProgressEvent(
          jobId: 'j1',
          trackId: 't1',
          externalVideoId: null,
          variantKey: 'default',
          attempt: 1,
          progressSeq: 3,
          phase: 'fetching',
          bytesDone: 5,
          bytesTotal: 10,
          percent: 50,
        ),
      );
      events.add(
        const DownloadsChangedEvent(
          version: 3,
          upserts: <Map<String, Object?>>[],
          removed: <Map<String, Object?>>[
            <String, Object?>{
              'track_id': 't1',
              'variant_key': 'default',
              'row_state': 'available',
            },
          ],
          bulks: <Map<String, Object?>>[],
          summary: <String, Object?>{},
        ),
      );
      await pumpEventQueue();
      expect(current().rows[t1Key]!.percent, 50);
      expect(current().floor, 4);
    });
  });
}
