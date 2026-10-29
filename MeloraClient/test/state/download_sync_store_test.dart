// Almacén de descargas (M19 C2): suelo por usuario, mapeo de `row_state`,
// `removed` y progreso fuera del suelo.

import 'dart:async';
import 'dart:collection';

import 'package:flutter/foundation.dart';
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

  Future<void> channelSnapshot(
    int version,
    List<Map<String, Object?>> rows,
  ) async {
    _FakeChannelController.controller.add(
      DownloadsSnapshotEvent(
        version: version,
        rows: rows,
        summary: const <String, Object?>{},
        bulks: const <Map<String, Object?>>[],
      ),
    );
    await pumpEventQueue();
  }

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
      expect(current().rowsFloor, 2);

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
      expect(current().summaryFloor, 12);
    });

    test('con version menor o nula (habiendo suelo) se descarta', () {
      snapshot(10, <DownloadListRow>[row()]);
      summaryAt(9, 3);
      summaryAt(null, 3);
      expect(current().summary.downloading, 0);
      expect(current().summaryFloor, 10);
    });

    test('sin suelo entra, y la version nula no lo sube', () {
      summaryAt(null, 2);
      expect(current().summary.downloading, 2);
      expect(current().summaryFloor, isNull);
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
      expect(current().rowsFloor, 10);
    });

    test('con versión igual se aplica y la mayor sube el suelo', () {
      snapshot(10, <DownloadListRow>[row()]);
      changed(10, upserts: <DownloadListRow>[row(track: 't2')]);
      expect(current().rows, hasLength(2));
      changed(12, upserts: <DownloadListRow>[row(track: 't3')]);
      expect(current().rowsFloor, 12);
    });

    test(
      'una versión ausente no sube el suelo y se descarta si ya hay uno',
      () {
        snapshot(null, <DownloadListRow>[row()]);
        expect(current().rowsFloor, isNull);
        expect(current().rows, hasLength(1));
        snapshot(5, <DownloadListRow>[row(track: 't2')]);
        snapshot(null, <DownloadListRow>[row(track: 't3')]);
        expect(current().rowsFloor, 5);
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
      expect(current().rowsFloor, 11);
    });

    test('el cambio de usuario reinicia todo, suelo incluido', () async {
      snapshot(50, <DownloadListRow>[row()]);
      final FakeSignedInSession session =
          container.read(sessionControllerProvider.notifier)
              as FakeSignedInSession;
      session.signInAs('user-b');
      await pumpEventQueue();
      expect(current().rowsFloor, isNull);
      expect(current().rows, isEmpty);
      snapshot(1, <DownloadListRow>[row(track: 't9')]);
      expect(current().rows, hasLength(1));
    });
  });

  group('suelo por faceta (M19 C4e, B1)', () {
    const List<Map<String, Object?>> noBulks = <Map<String, Object?>>[];

    test('(a) un resumen v11 no descarta un cambio de filas v10', () {
      store().applySummary(
        version: 11,
        summary: const DownloadRowsSummary(downloading: 3),
      );
      changed(10, upserts: <DownloadListRow>[row()]);
      expect(current().rows.keys, <String>[t1Key], reason: 'el upsert entra');
      expect(current().summary.downloading, 3);
      expect(current().summaryFloor, 11);
      expect(current().rowsFloor, 10);
    });

    test('(a2) el resumen de un cambio viejo no retrocede al de v11', () {
      store().applySummary(
        version: 11,
        summary: const DownloadRowsSummary(downloading: 3),
      );
      store().applyChanged(
        version: 10,
        upserts: <DownloadListRow>[row()],
        removed: const <RemovedDownloadRow>[],
        bulks: noBulks,
        summary: const DownloadRowsSummary(downloading: 1),
      );
      expect(current().rows, hasLength(1));
      expect(current().summary.downloading, 3);
    });

    test('(b) una foto de filas v11 sin lotes no descarta lotes v10', () {
      store().applySnapshot(
        version: 11,
        rows: <DownloadListRow>[row()],
        summary: const DownloadRowsSummary(),
      );
      store().applyChanged(
        version: 10,
        upserts: const <DownloadListRow>[],
        removed: const <RemovedDownloadRow>[],
        bulks: <Map<String, Object?>>[
          <String, Object?>{'id': 'b1'},
        ],
        summary: null,
      );
      expect(current().bulks, hasLength(1), reason: 'los lotes entran');
      expect(current().rows, hasLength(1));
      expect(current().rowsFloor, 11);
      expect(current().bulksFloor, 10);
    });

    test('(b2) los lotes v10 no retroceden las filas v11', () {
      store().applySnapshot(
        version: 11,
        rows: <DownloadListRow>[row()],
        summary: const DownloadRowsSummary(),
      );
      store().applyChanged(
        version: 10,
        upserts: <DownloadListRow>[row(track: 't2')],
        removed: const <RemovedDownloadRow>[],
        bulks: <Map<String, Object?>>[
          <String, Object?>{'id': 'b1'},
        ],
        summary: null,
      );
      expect(current().rows.keys, <String>[t1Key]);
      expect(current().bulks, hasLength(1));
    });

    test('(c) cada faceta descarta lo suyo por debajo y admite la igual', () {
      store().applyChanged(
        version: 10,
        upserts: <DownloadListRow>[row()],
        removed: const <RemovedDownloadRow>[],
        bulks: <Map<String, Object?>>[
          <String, Object?>{'id': 'b1'},
        ],
        summary: const DownloadRowsSummary(downloading: 1),
      );
      store().applyChanged(
        version: 9,
        upserts: <DownloadListRow>[row(track: 't2')],
        removed: const <RemovedDownloadRow>[],
        bulks: <Map<String, Object?>>[
          <String, Object?>{'id': 'b2'},
        ],
        summary: const DownloadRowsSummary(downloading: 9),
      );
      expect(current().rows, hasLength(1));
      expect(current().bulks, hasLength(1));
      expect(current().summary.downloading, 1);
      store().applyChanged(
        version: 10,
        upserts: <DownloadListRow>[row(track: 't2')],
        removed: const <RemovedDownloadRow>[],
        bulks: <Map<String, Object?>>[
          <String, Object?>{'id': 'b2'},
        ],
        summary: const DownloadRowsSummary(downloading: 2),
      );
      expect(current().rows, hasLength(2));
      expect(current().bulks, hasLength(2));
      expect(current().summary.downloading, 2);
    });

    test('applySnapshot y applySummary dicen si la faceta principal entro', () {
      store().applySnapshot(
        version: 10,
        rows: const <DownloadListRow>[],
        summary: const DownloadRowsSummary(),
      );
      expect(
        store().applySnapshot(
          version: 9,
          rows: const <DownloadListRow>[],
          summary: const DownloadRowsSummary(),
        ),
        isFalse,
      );
      expect(
        store().applySnapshot(
          version: 10,
          rows: const <DownloadListRow>[],
          summary: const DownloadRowsSummary(),
        ),
        isTrue,
      );
      expect(
        store().applySummary(version: 9, summary: const DownloadRowsSummary()),
        isFalse,
      );
    });

    test('la respuesta de un lote sube solo el suelo de lotes', () {
      store().applyActionResponse(
        version: 7,
        bulks: <Map<String, Object?>>[
          <String, Object?>{'id': 'b1'},
        ],
      );
      expect(current().bulksFloor, 7);
      expect(current().rowsFloor, isNull);
      changed(6, upserts: <DownloadListRow>[row()]);
      expect(current().rows, hasLength(1));
    });

    test(
      'rows: true sube el suelo de filas sin traer fila y descarta lo anterior',
      () {
        snapshot(9, <DownloadListRow>[row(rowState: 'matching')]);
        store().applyActionResponse(version: 11, rows: true);
        expect(current().rowsFloor, 11);
        expect(current().rows, hasLength(1), reason: 'sin fila no borra nada');
        snapshot(10, <DownloadListRow>[]);
        expect(
          current().rows,
          hasLength(1),
          reason: 'la foto vieja se descarta',
        );
        expect(current().rowsFloor, 11);
      },
    );

    test('rows: true sin version (servidor viejo) no toca nada', () {
      snapshot(9, <DownloadListRow>[row()]);
      store().applyActionResponse(version: null, rows: true);
      expect(current().rowsFloor, 9);
      expect(current().rows, hasLength(1));
    });

    test('un delta sin foto previa no marca la lista como cargada (C4k)', () {
      store().applyActionResponse(version: 10, rows: true);
      snapshot(9, <DownloadListRow>[row(track: 't1')]);
      expect(current().hasRowsSnapshot, isFalse, reason: 'foto V9 descartada');
      changed(11, upserts: <DownloadListRow>[row(track: 't2')]);
      expect(current().rows, hasLength(1));
      expect(current().hasRowsSnapshot, isFalse, reason: 'un delta no es foto');
      changed(12, removed: const <RemovedDownloadRow>[]);
      snapshot(13, <DownloadListRow>[row(track: 't3')]);
      expect(current().hasRowsSnapshot, isTrue);
      changed(14, upserts: <DownloadListRow>[row(track: 't4')]);
      expect(current().hasRowsSnapshot, isTrue, reason: 'ya cargada, sigue');
    });
  });

  group('removed', () {
    test(
      'el removed de un pick de importación (resolution_id) quita la fila viva resolution|id (M20 CF1)',
      () {
        snapshot(1, <DownloadListRow>[
          DownloadListRow.fromJson(<String, Object?>{
            'resolution_id': 'r1',
            'row_state': 'matching',
          }),
        ]);
        expect(current().rows.keys, <String>['resolution|r1']);

        changed(
          2,
          removed: <RemovedDownloadRow>[
            RemovedDownloadRow.fromJson(<String, dynamic>{
              'resolution_id': 'r1',
              'track_id': null,
              'external_video_id': null,
              'row_state': 'not_available',
            }),
          ],
        );

        expect(current().rows, isEmpty);
      },
    );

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

    test(
      'la foto REST conserva lo que salio; solo quita lo que reaparece (M19 C7d, a)',
      () {
        snapshot(1, <DownloadListRow>[row(rowState: 'downloading')]);
        changed(2, removed: const <RemovedDownloadRow>[t1Gone]);
        expect(current().departed[t1Key], 'available');

        snapshot(3, <DownloadListRow>[row(track: 't2')]);
        expect(current().departed[t1Key], 'available');

        snapshot(4, <DownloadListRow>[row()]);
        expect(current().departed, isEmpty);
        expect(current().rows[t1Key], isNotNull);
      },
    );

    test(
      'la foto del canal vacia departed aunque no traiga la fila (M19 C7d, a)',
      () async {
        snapshot(1, <DownloadListRow>[row(rowState: 'downloading')]);
        changed(2, removed: const <RemovedDownloadRow>[t1Gone]);
        expect(current().departed[t1Key], 'available');

        await channelSnapshot(3, <Map<String, Object?>>[rowJson(track: 't2')]);

        expect(current().departed, isEmpty);
        expect(current().rows.keys, <String>['track|t2|default']);
      },
    );

    test(
      'un upsert o la respuesta de una accion sobre la clave la quitan de departed (M19 C7d, a)',
      () {
        snapshot(1, <DownloadListRow>[row(rowState: 'downloading')]);
        changed(2, removed: const <RemovedDownloadRow>[t1Gone]);

        store().applyActionResponse(
          version: 3,
          rows: true,
          answeredKey: 'track|otra|default',
        );
        expect(current().departed[t1Key], 'available', reason: 'otra clave');
        store().applyActionResponse(version: 4, rows: true);
        expect(
          current().departed[t1Key],
          'available',
          reason: 'sin clave no se inventa',
        );

        store().applyActionResponse(version: 5, rows: true, answeredKey: t1Key);
        expect(current().departed, isEmpty);
      },
    );

    test(
      'un removed cuyo video_id coincide con un upsert del mismo evento es un cambio de identidad, no una salida (M19 C7d, b)',
      () {
        const RemovedDownloadRow externalGone = RemovedDownloadRow(
          trackId: null,
          variantKey: null,
          externalVideoId: 'vid',
          rowState: 'not_available',
        );
        final DownloadListRow identified = DownloadListRow.fromJson(
          <String, Object?>{
            ...rowJson(rowState: 'matching'),
            'external_video_id': 'vid',
          },
        );
        snapshot(1, <DownloadListRow>[
          DownloadListRow.fromJson(<String, Object?>{
            'external_video_id': 'vid',
            'row_state': 'matching',
          }),
        ]);

        changed(
          2,
          upserts: <DownloadListRow>[identified],
          removed: const <RemovedDownloadRow>[externalGone],
        );

        expect(current().departed, isEmpty);
        expect(current().rows.keys, <String>[t1Key]);

        changed(3, removed: const <RemovedDownloadRow>[externalGone]);
        expect(
          current().departed['external|vid'],
          'not_available',
          reason: 'sin upsert de la misma identidad sí es una salida',
        );
      },
    );

    test(
      'resyncRevision sube con la foto del canal, no con la REST ni con el progreso (M19 C7d, c)',
      () async {
        expect(current().resyncRevision, 0);
        snapshot(1, <DownloadListRow>[row(rowState: 'downloading')]);
        progress('j1', 1, 1, 10);
        changed(2, upserts: <DownloadListRow>[row(rowState: 'failed')]);
        expect(current().resyncRevision, 0);

        await channelSnapshot(3, <Map<String, Object?>>[rowJson()]);
        expect(current().resyncRevision, 1);
        await channelSnapshot(4, <Map<String, Object?>>[rowJson()]);
        expect(current().resyncRevision, 2);
      },
    );

    test(
      'el hello no toca el almacen: la autoridad es tener foto de filas, sin esperar la del canal (M19 C9a, A2)',
      () async {
        snapshot(1, <DownloadListRow>[row(rowState: 'downloading')]);
        final DownloadSyncState before = current();

        _FakeChannelController.controller.add(
          const RealtimeHello(
            sessionId: 's',
            heartbeatSeconds: 15,
            streamTtlSeconds: 840,
          ),
        );
        await pumpEventQueue();

        expect(current().hasRowsSnapshot, isTrue);
        expect(current().rows, before.rows);
        expect(current().departed, before.departed);
        expect(current().resyncRevision, before.resyncRevision);
      },
    );

    test('la clave de una fila externa usa el external_video_id', () {
      final DownloadListRow external = DownloadListRow.fromJson(
        <String, Object?>{'external_video_id': 'vid', 'row_state': 'matching'},
      );
      expect(external.key, 'external|vid');
    });
  });

  group('índice video_id -> clave (M19 C7a)', () {
    DownloadListRow identified({String rowState = 'downloading'}) =>
        DownloadListRow.fromJson(<String, Object?>{
          ...rowJson(rowState: rowState),
          'external_video_id': 'vid',
        });

    const RemovedDownloadRow externalGone = RemovedDownloadRow(
      trackId: null,
      variantKey: null,
      externalVideoId: 'vid',
      rowState: 'downloading',
    );

    test('una foto indexa las filas con pista y video_id', () {
      snapshot(1, <DownloadListRow>[identified(), row(track: 't2')]);
      expect(current().externalKeys, <String, String>{'vid': t1Key});
    });

    test('external|vid -> track|… en un delta deja el índice en la nueva '
        'clave, aunque el removed de la externa llegue después', () {
      changed(
        1,
        upserts: <DownloadListRow>[
          DownloadListRow.fromJson(<String, Object?>{
            'external_video_id': 'vid',
            'row_state': 'downloading',
          }),
        ],
      );
      expect(current().externalKeys, isEmpty);

      changed(
        2,
        upserts: <DownloadListRow>[identified()],
        removed: const <RemovedDownloadRow>[externalGone],
      );
      expect(current().externalKeys, <String, String>{'vid': t1Key});
      expect(current().rows.keys, <String>[t1Key]);

      changed(3, removed: const <RemovedDownloadRow>[externalGone]);
      expect(current().externalKeys, <String, String>{'vid': t1Key});
    });

    test('el removed de la pista con video_id indexa su clave en departed', () {
      changed(
        1,
        removed: const <RemovedDownloadRow>[
          RemovedDownloadRow(
            trackId: 't1',
            variantKey: 'default',
            externalVideoId: 'vid',
            rowState: 'available',
          ),
        ],
      );
      expect(current().externalKeys, <String, String>{'vid': t1Key});
      expect(current().departed[t1Key], 'available');
    });

    test(
      'la respuesta de la descarga externa quita también la clave identificada de departed (C9d-3b)',
      () {
        changed(
          1,
          removed: const <RemovedDownloadRow>[
            RemovedDownloadRow(
              trackId: 't1',
              variantKey: 'default',
              externalVideoId: 'vid',
              rowState: 'available',
            ),
          ],
        );
        expect(current().departed[t1Key], 'available');

        store().applyActionResponse(
          version: 2,
          rows: true,
          answeredKey: 'external|vid',
        );
        expect(current().departed.containsKey(t1Key), isFalse);
      },
    );

    test('una foto que sustituye las filas reconstruye el índice', () {
      snapshot(1, <DownloadListRow>[identified()]);
      snapshot(2, <DownloadListRow>[row(track: 't2')]);
      expect(current().externalKeys, isEmpty);
    });

    test('el progreso conserva el índice', () {
      snapshot(1, <DownloadListRow>[identified()]);
      progress('j1', 1, 5, 70);
      expect(current().externalKeys, <String, String>{'vid': t1Key});
    });

    test('el cambio de cuenta vacía el índice', () async {
      snapshot(1, <DownloadListRow>[identified()]);
      expect(current().externalKeys, isNotEmpty);
      final FakeSignedInSession session =
          container.read(sessionControllerProvider.notifier)
              as FakeSignedInSession;
      session.signInAs('user-b');
      await pumpEventQueue();
      expect(current().externalKeys, isEmpty);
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
      expect(current().rowsFloor, 100);
    });
  });

  group('la foto no hace retroceder el progreso (M19 C4f, I1)', () {
    DownloadListRow photoRow({
      String rowState = 'downloading',
      String? jobId = 'j1',
      int? attempt = 1,
      int? progressSeq,
      double? percent,
    }) => DownloadListRow.fromJson(
      rowJson(
        rowState: rowState,
        jobId: jobId,
        attempt: attempt,
        progressSeq: progressSeq,
        percent: percent,
      ),
    );

    void downloadingAt80() {
      snapshot(1, <DownloadListRow>[
        photoRow(attempt: 1, progressSeq: 0, percent: 10),
      ]);
      progress('j1', 1, 8, 80);
      expect(current().rows[t1Key]!.percent, 80);
    }

    test('una foto con seq nulo al 30 % conserva el 80 % del canal', () {
      downloadingAt80();
      snapshot(2, <DownloadListRow>[
        photoRow(attempt: 1, progressSeq: null, percent: 30),
      ]);
      expect(current().rows[t1Key]!.percent, 80);
      expect(current().rows[t1Key]!.progressSeq, 8);
    });

    test('un delta sin progreso de memoria tampoco la hace retroceder', () {
      downloadingAt80();
      changed(
        2,
        upserts: <DownloadListRow>[
          photoRow(attempt: 1, progressSeq: null, percent: 30),
        ],
      );
      expect(current().rows[t1Key]!.percent, 80);
    });

    test('una foto con seq 9 al 85 % gana', () {
      downloadingAt80();
      snapshot(2, <DownloadListRow>[
        photoRow(attempt: 1, progressSeq: 9, percent: 85),
      ]);
      expect(current().rows[t1Key]!.percent, 85);
    });

    test('un intento mayor sin seq gana la foto', () {
      downloadingAt80();
      snapshot(2, <DownloadListRow>[
        photoRow(attempt: 2, progressSeq: null, percent: 5),
      ]);
      expect(current().rows[t1Key]!.percent, 5);
      expect(current().rows[t1Key]!.attempt, 2);
    });

    test('una fila que ya no descarga gana entera', () {
      downloadingAt80();
      snapshot(2, <DownloadListRow>[
        photoRow(rowState: 'failed', progressSeq: null),
      ]);
      expect(current().rows[t1Key]!.rowState, DownloadRowState.failed);
      expect(current().rows[t1Key]!.percent, isNull);
    });

    test('otro job gana entero', () {
      downloadingAt80();
      snapshot(2, <DownloadListRow>[
        photoRow(jobId: 'j2', progressSeq: null, percent: 30),
      ]);
      expect(current().rows[t1Key]!.jobId, 'j2');
      expect(current().rows[t1Key]!.percent, 30);
    });
  });

  group('foto igual (M19 C9c-a, R14-M3)', () {
    test(
      'canal: una foto identica conserva mapas, no sube structuralRevision y si resyncRevision',
      () async {
        await channelSnapshot(1, <Map<String, Object?>>[rowJson()]);
        final DownloadSyncState before = current();
        await channelSnapshot(2, <Map<String, Object?>>[rowJson()]);
        final DownloadSyncState after = current();

        expect(identical(after.rows, before.rows), isTrue);
        expect(identical(after.externalKeys, before.externalKeys), isTrue);
        expect(identical(after.departed, before.departed), isTrue);
        expect(after.structuralRevision, before.structuralRevision);
        expect(
          after.resyncRevision,
          before.resyncRevision + 1,
          reason: 'la foto del canal siempre hace releer (R16-A1)',
        );
        expect(after.rowsFloor, 2, reason: 'el suelo sube igual');
      },
    );

    test('canal: una foto que vacia departed sube resyncRevision', () async {
      await channelSnapshot(1, <Map<String, Object?>>[rowJson()]);
      changed(2, removed: const <RemovedDownloadRow>[t1Gone]);
      expect(current().departed, isNotEmpty);
      final DownloadSyncState before = current();
      await channelSnapshot(3, <Map<String, Object?>>[]);

      expect(current().departed, isEmpty);
      expect(current().resyncRevision, before.resyncRevision + 1);
      expect(current().structuralRevision, before.structuralRevision + 1);
      expect(identical(current().departed, before.departed), isFalse);
    });

    test('canal: una foto con una fila distinta si sube', () async {
      await channelSnapshot(1, <Map<String, Object?>>[rowJson()]);
      final DownloadSyncState before = current();
      await channelSnapshot(2, <Map<String, Object?>>[
        rowJson(rowState: 'downloading'),
      ]);

      expect(identical(current().rows, before.rows), isFalse);
      expect(current().structuralRevision, before.structuralRevision + 1);
      expect(current().resyncRevision, before.resyncRevision + 1);
    });

    test('REST: una foto con el mismo contenido en otro orden corrige el orden '
        '(R16-M3)', () {
      snapshot(1, <DownloadListRow>[row(track: 'b')]);
      changed(2, upserts: <DownloadListRow>[row(track: 'a')]);
      expect(current().rows.keys.toList(), <String>[
        'track|b|default',
        'track|a|default',
      ]);
      final int structural = current().structuralRevision;
      snapshot(3, <DownloadListRow>[row(track: 'a'), row(track: 'b')]);

      expect(current().rows.keys.toList(), <String>[
        'track|a|default',
        'track|b|default',
      ]);
      expect(current().structuralRevision, structural + 1);
    });

    test('REST: una foto identica no sube nada', () {
      snapshot(1, <DownloadListRow>[row()]);
      final DownloadSyncState before = current();
      snapshot(2, <DownloadListRow>[row()]);
      final DownloadSyncState after = current();

      expect(identical(after.rows, before.rows), isTrue);
      expect(after.structuralRevision, before.structuralRevision);
      expect(after.resyncRevision, before.resyncRevision);
      expect(after.rowsFloor, 2);
    });

    test('REST: la fila downloading con progreso mas viejo en la foto conserva '
        'identidad y el progreso de memoria (B6-a, fija lo existente)', () {
      final DownloadListRow downloading = DownloadListRow.fromJson(
        rowJson(
          rowState: 'downloading',
          attempt: 1,
          progressSeq: 0,
          percent: 10,
        ),
      );
      snapshot(1, <DownloadListRow>[downloading]);
      progress('j1', 1, 8, 80);
      final DownloadSyncState before = current();
      snapshot(2, <DownloadListRow>[downloading]);

      expect(identical(current().rows, before.rows), isTrue);
      expect(current().structuralRevision, before.structuralRevision);
      expect(current().rows[t1Key]!.percent, 80);
      expect(current().rows[t1Key]!.progressSeq, 8);
    });

    test('mismas filas y lotes distintos suben structuralRevision y cambian la '
        'identidad de bulks (B6-b, fija lo existente)', () {
      snapshot(1, <DownloadListRow>[row()]);
      final DownloadSyncState before = current();
      store().applySnapshot(
        version: 2,
        rows: <DownloadListRow>[row()],
        bulks: <Map<String, Object?>>[
          <String, Object?>{'id': 'b1'},
        ],
        summary: const DownloadRowsSummary(),
      );

      expect(current().structuralRevision, before.structuralRevision + 1);
      expect(identical(current().bulks, before.bulks), isFalse);
      expect(current().bulks, hasLength(1));
    });

    test('mismas filas y solo otro resumen: el resumen entra y nada '
        'estructural sube (B6-c, R16-B4)', () {
      snapshot(1, <DownloadListRow>[row()]);
      final DownloadSyncState before = current();
      store().applySnapshot(
        version: 2,
        rows: <DownloadListRow>[row()],
        bulks: const <Map<String, Object?>>[],
        summary: const DownloadRowsSummary(downloading: 3),
      );

      expect(current().summary.downloading, 3);
      expect(current().structuralRevision, before.structuralRevision);
      expect(identical(current().rows, before.rows), isTrue);
    });
  });

  group('paused_by_you en los eventos (M15 C4b)', () {
    Future<void> channelChanged(int version, {bool? pausedByYou}) async {
      _FakeChannelController.controller.add(
        DownloadsChangedEvent(
          version: version,
          upserts: <Map<String, Object?>>[rowJson(rowState: 'queued')],
          removed: const <Map<String, Object?>>[],
          bulks: const <Map<String, Object?>>[],
          summary: const <String, Object?>{},
          pausedByYou: pausedByYou,
        ),
      );
      await pumpEventQueue();
    }

    test('un changed dentro del suelo cambia la etiqueta', () async {
      await channelChanged(5, pausedByYou: true);
      expect(current().pausedByYou, isTrue);
      await channelChanged(6, pausedByYou: false);
      expect(current().pausedByYou, isFalse);
    });

    test('un changed por debajo del suelo no la cambia', () async {
      await channelChanged(5, pausedByYou: false);
      await channelChanged(4, pausedByYou: true);
      expect(current().pausedByYou, isFalse);
    });

    test('un changed sin el campo no la toca', () async {
      await channelChanged(5, pausedByYou: true);
      await channelChanged(6);
      expect(current().pausedByYou, isTrue);
    });

    test('una foto del canal la aplica, y sin el campo no la toca', () async {
      await channelSnapshot(7, <Map<String, Object?>>[rowJson()]);
      expect(current().pausedByYou, isNull);
      _FakeChannelController.controller.add(
        DownloadsSnapshotEvent(
          version: 8,
          rows: <Map<String, Object?>>[rowJson()],
          summary: const <String, Object?>{},
          bulks: const <Map<String, Object?>>[],
          pausedByYou: true,
        ),
      );
      await pumpEventQueue();
      expect(current().pausedByYou, isTrue);
      await channelSnapshot(9, <Map<String, Object?>>[rowJson()]);
      expect(current().pausedByYou, isTrue);
    });
  });

  group('suelos de la etiqueta y de los lotes (M15 F11)', () {
    test('R4-M4: un changed que solo trae paused_by_you sube el suelo de '
        'filas, y una lectura vieja no la devuelve', () {
      store().applyChanged(
        version: 10,
        upserts: const <DownloadListRow>[],
        removed: const <RemovedDownloadRow>[],
        bulks: const <Map<String, Object?>>[],
        summary: null,
        pausedByYou: true,
      );
      expect(current().pausedByYou, isTrue);
      expect(current().rowsFloor, 10);

      store().applySnapshot(
        version: 9,
        rows: const <DownloadListRow>[],
        summary: const DownloadRowsSummary(),
        pausedByYou: false,
      );
      expect(current().pausedByYou, isTrue);
    });

    test('R4-M3: tras una rotacion v10, los lotes v9 se rechazan', () {
      store().applyActionResponse(version: 10, rows: true, touchesBulks: true);
      expect(current().bulksFloor, 10);

      store().applyChanged(
        version: 9,
        upserts: const <DownloadListRow>[],
        removed: const <RemovedDownloadRow>[],
        bulks: <Map<String, Object?>>[
          <String, Object?>{'id': 'b1'},
        ],
        summary: null,
      );
      expect(current().bulks, isEmpty);
      expect(current().bulksFloor, 10);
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
      expect(current().rowsFloor, 4);
    });

    test(
      'un evento con filas malformadas se descarta entero, sin eco',
      () async {
        final List<String?> logged = <String?>[];
        final DebugPrintCallback original = debugPrint;
        debugPrint = (String? message, {int? wrapWidth}) => logged.add(message);
        addTearDown(() => debugPrint = original);

        final StreamController<RealtimeEvent> events =
            _FakeChannelController.controller;
        events.add(
          DownloadsSnapshotEvent(
            version: 4,
            rows: <Map<String, Object?>>[rowJson(), _ThrowingMap()],
            summary: const <String, Object?>{},
            bulks: const <Map<String, Object?>>[],
          ),
        );
        events.add(
          DownloadsChangedEvent(
            version: 5,
            upserts: <Map<String, Object?>>[rowJson(track: 't2')],
            removed: <Map<String, Object?>>[_ThrowingMap()],
            bulks: const <Map<String, Object?>>[],
            summary: const <String, Object?>{},
          ),
        );
        await pumpEventQueue();

        expect(current().rows, isEmpty);
        expect(current().rowsFloor, isNull);
        expect(logged, hasLength(2));
        expect(logged.join(), isNot(contains('SECRETO')));
      },
    );
  });

  test('structuralRevision sube con filas y lotes, no con el progreso', () {
    expect(current().structuralRevision, 0);
    snapshot(1, <DownloadListRow>[row(rowState: 'downloading')]);
    final int afterSnapshot = current().structuralRevision;
    expect(afterSnapshot, greaterThan(0));

    progress('j1', 1, 1, 10);
    progress('j1', 1, 2, 20);
    expect(current().structuralRevision, afterSnapshot);

    changed(2, upserts: <DownloadListRow>[row(rowState: 'failed')]);
    expect(current().structuralRevision, afterSnapshot + 1);
  });
}

/// Un mapa cuya lectura falla, como lo haría una fila que `fromJson` no
/// supiera interpretar. El mensaje del error lleva un texto que no debe
/// aparecer en el registro.
class _ThrowingMap extends MapBase<String, Object?> {
  @override
  Object? operator [](Object? key) => throw StateError('SECRETO');

  @override
  void operator []=(String key, Object? value) {}

  @override
  void clear() {}

  @override
  Iterable<String> get keys => const <String>[];

  @override
  Object? remove(Object? key) => null;
}
