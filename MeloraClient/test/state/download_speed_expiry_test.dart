// M16 C1: velocidad y ETA de `download.progress` (parseo, sustitucion en la
// fila y caducidad de 5 s sin aviso, spec §1.2/§1.3).

import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/features/downloads/download_row_support.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/download_bar.dart';

import '../support/fake_signed_in_session.dart';

class _FakeChannelController extends RealtimeChannelController {
  @override
  Stream<RealtimeEvent> get events => const Stream<RealtimeEvent>.empty();

  @override
  RealtimeConnectionState build() => const RealtimeStopped();
}

DownloadProgressEvent _parse(Map<String, Object?> extra) {
  final String raw = jsonEncode(<String, Object?>{
    'v': 1,
    'type': 't',
    'data': <String, Object?>{
      'job_id': 'j1',
      'attempt': 1,
      'progress_seq': 1,
      'percent': 10,
      ...extra,
    },
  });
  return parseRealtimeEvent('download.progress', raw)! as DownloadProgressEvent;
}

DownloadListRow _downloadingRow() => DownloadListRow.fromJson(
  <String, Object?>{
    'job_id': 'j1',
    'track_id': 't1',
    'variant_key': 'default',
    'state': 'downloading',
    'row_state': 'downloading',
    'attempt': 1,
    'progress_seq': 0,
    'speed_bps': 1000.0,
    'eta_s': 99,
  }.cast<String, dynamic>(),
);

void main() {
  group('DownloadProgressEvent', () {
    test('lee speed_bps y eta_s enteros', () {
      final DownloadProgressEvent event = _parse(<String, Object?>{
        'speed_bps': 3200000,
        'eta_s': 6,
      });
      expect(event.speedBps, 3200000);
      expect(event.etaS, 6);
    });

    test('null explicito y claves ausentes (servidor viejo) dan null', () {
      final DownloadProgressEvent withNull = _parse(<String, Object?>{
        'speed_bps': null,
        'eta_s': null,
      });
      expect(withNull.speedBps, isNull);
      expect(withNull.etaS, isNull);
      final DownloadProgressEvent absent = _parse(const <String, Object?>{});
      expect(absent.speedBps, isNull);
      expect(absent.etaS, isNull);
    });

    test('un eta_s o speed_bps que no es entero se descarta sin tirar el '
        'evento', () {
      final DownloadProgressEvent event = _parse(<String, Object?>{
        'speed_bps': 'rapido',
        'eta_s': 6.5,
      });
      expect(event.speedBps, isNull);
      expect(event.etaS, isNull);
      expect(event.percent, 10.0);
    });
  });

  group('withProgress', () {
    test('sustituye velocidad y ETA por los del evento', () {
      final DownloadListRow updated = _downloadingRow().withProgress(
        attempt: 1,
        progressSeq: 1,
        phase: 'fetching',
        bytesDone: 1,
        bytesTotal: 2,
        percent: 50,
        speedBps: 2000,
        etaS: 4,
      );
      expect(updated.speedBps, 2000.0);
      expect(updated.etaS, 4);
    });

    test('null borra los valores viejos', () {
      final DownloadListRow updated = _downloadingRow().withProgress(
        attempt: 1,
        progressSeq: 1,
        phase: 'fetching',
        bytesDone: 1,
        bytesTotal: 2,
        percent: 50,
        speedBps: null,
        etaS: null,
      );
      expect(updated.speedBps, isNull);
      expect(updated.etaS, isNull);
    });
  });

  group('caducidad de 5 s', () {
    late ProviderContainer container;

    DownloadSyncStore store() =>
        container.read(downloadSyncStoreProvider.notifier);
    DownloadListRow only() =>
        container.read(downloadSyncStoreProvider).rows.values.single;

    void progress(int seq, {int? speedBps, int? etaS}) => store().applyProgress(
      jobId: 'j1',
      attempt: 1,
      progressSeq: seq,
      phase: 'fetching',
      bytesDone: 10,
      bytesTotal: 100,
      percent: 10,
      speedBps: speedBps,
      etaS: etaS,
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
      store().applySnapshot(
        version: 1,
        rows: <DownloadListRow>[_downloadingRow()],
        summary: const DownloadRowsSummary(),
      );
    });

    testWidgets('sin aviso nuevo, a los 5 s velocidad y ETA desaparecen de la '
        'fila y del texto', (WidgetTester tester) async {
      progress(1, speedBps: 3000000, etaS: 6);
      expect(only().speedBps, 3000000.0);

      await tester.pump(
        DownloadSyncStore.speedStaleAfter - const Duration(milliseconds: 1),
      );
      expect(only().speedBps, 3000000.0, reason: 'aun no han pasado 5 s');

      await tester.pump(const Duration(milliseconds: 1));
      expect(only().speedBps, isNull);
      expect(only().etaS, isNull);
      expect(only().percent, 10.0, reason: 'bytes y porcentaje no cambian');

      await tester.pumpWidget(
        MaterialApp(
          theme: MeloraTheme.mobile(),
          home: Scaffold(
            body: DownloadBar(progress: downloadProgressOfRow(only())),
          ),
        ),
      );
      expect(find.textContaining('MB/s'), findsNothing);
      expect(find.textContaining('ETA 6s'), findsNothing);
      // D-272: parada, no desaparecida: guion en vez de silencio.
      expect(
        find.textContaining(
          '${AppStrings.downloadBarSegmentSeparator}${AppStrings.downloadBarSpeedUnknown}${AppStrings.downloadBarSegmentSeparator}',
        ),
        findsOneWidget,
      );
      expect(
        find.textContaining(AppStrings.downloadBarEtaUnknown),
        findsOneWidget,
      );
    });

    testWidgets('una fila de la foto con velocidad caduca a los 5 s sin '
        'avisos', (WidgetTester tester) async {
      // El `setUp` corre fuera del reloj falso: la foto nueva se aplica aqui.
      store().applySnapshot(
        version: 2,
        rows: <DownloadListRow>[
          DownloadListRow.fromJson(<String, dynamic>{
            'job_id': 'j1',
            'track_id': 't1',
            'variant_key': 'default',
            'state': 'downloading',
            'row_state': 'downloading',
            'attempt': 1,
            'progress_seq': 5,
            'speed_bps': 1000.0,
            'eta_s': 99,
          }),
        ],
        summary: const DownloadRowsSummary(),
      );
      expect(only().speedBps, 1000.0);
      await tester.pump(
        DownloadSyncStore.speedStaleAfter - const Duration(milliseconds: 1),
      );
      expect(only().speedBps, 1000.0);
      await tester.pump(const Duration(milliseconds: 1));
      expect(only().speedBps, isNull);
      expect(only().etaS, isNull);
    });

    testWidgets('un delta con velocidad caduca a los 5 s sin avisos', (
      WidgetTester tester,
    ) async {
      store().applyChanged(
        version: 2,
        upserts: <DownloadListRow>[
          DownloadListRow.fromJson(<String, dynamic>{
            'job_id': 'j1',
            'track_id': 't1',
            'variant_key': 'default',
            'state': 'downloading',
            'row_state': 'downloading',
            'attempt': 1,
            'progress_seq': 3,
            'speed_bps': 2000.0,
            'eta_s': 7,
          }),
        ],
        removed: const <RemovedDownloadRow>[],
        bulks: const <Map<String, Object?>>[],
        summary: null,
      );
      expect(only().speedBps, 2000.0);
      await tester.pump(DownloadSyncStore.speedStaleAfter);
      expect(only().speedBps, isNull);
    });

    testWidgets('un aviso nuevo rearma el plazo', (WidgetTester tester) async {
      progress(1, speedBps: 3000000, etaS: 6);
      await tester.pump(const Duration(seconds: 4));
      progress(2, speedBps: 1000000, etaS: 9);
      await tester.pump(const Duration(seconds: 4));
      expect(only().speedBps, 1000000.0);
      await tester.pump(const Duration(seconds: 1));
      expect(only().speedBps, isNull);
    });

    testWidgets('un aviso sin velocidad cancela el plazo y deja null', (
      WidgetTester tester,
    ) async {
      progress(1, speedBps: 3000000, etaS: 6);
      progress(2);
      expect(only().speedBps, isNull);
      await tester.pump(const Duration(seconds: 6));
      expect(only().progressSeq, 2);
    });
  });
}
