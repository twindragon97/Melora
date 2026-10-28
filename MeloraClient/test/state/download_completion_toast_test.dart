// M16 C4: aviso al terminar una descarga o un lote (spec §5). Se maneja el
// almacén vivo con fotos y deltas, y se registra cada toast que se muestra.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/domain/bulk.dart';
import 'package:melora_client/features/shell/mobile_toast_host.dart';
import 'package:melora_client/state/download_completion_toast.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_signed_in_session.dart';

class _FakeChannelController extends RealtimeChannelController {
  @override
  Stream<RealtimeEvent> get events => const Stream<RealtimeEvent>.empty();

  @override
  RealtimeConnectionState build() => const RealtimeStopped();
}

DownloadListRow _row(String id, {String? bulkId}) =>
    DownloadListRow.fromJson(<String, dynamic>{
      'job_id': 'job-$id',
      'track_id': id,
      'variant_key': 'default',
      'state': 'downloading',
      'row_state': 'downloading',
      'bulk_id': bulkId,
      'display_snapshot': <String, Object?>{'title': 'Song $id'},
    });

RemovedDownloadRow _available(String id) =>
    RemovedDownloadRow.fromJson(<String, dynamic>{
      'track_id': id,
      'variant_key': 'default',
      'row_state': 'available',
    });

Map<String, Object?> _bulk(
  String state, {
  int available = 0,
  int failed = 0,
  int total = 3,
}) => <String, Object?>{
  'id': 'b1',
  'source': <String, Object?>{'kind': 'playlist', 'id': 'p1'},
  'state': state,
  'item_count': total,
  'download_summary': <String, Object?>{
    'total': total,
    'available': available,
    'downloading': 0,
    'queued': 0,
    'needs_pick': 0,
    'failed': failed,
    'cancelled': 0,
  },
};

const DownloadRowsSummary _noSummary = DownloadRowsSummary();

class _Harness {
  _Harness({String? Function(BulkSource)? resolveName}) {
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        realtimeChannelControllerProvider.overrideWith(
          _FakeChannelController.new,
        ),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        if (resolveName != null)
          bulkListNameResolverProvider.overrideWithValue(resolveName),
      ],
    );
    container.listen(downloadCompletionToastsProvider, (_, _) {});
    container.listen(toastControllerProvider, (_, ToastState next) {
      if (next.message != null) {
        toasts.add(next.message!);
      }
    });
  }

  late final ProviderContainer container;
  final List<String> toasts = <String>[];
  int _version = 0;

  DownloadSyncStore get store =>
      container.read(downloadSyncStoreProvider.notifier);

  void snapshot(
    List<DownloadListRow> rows,
    List<Map<String, Object?>> bulks, {
    bool isFromChannel = false,
  }) {
    store.applySnapshot(
      version: ++_version,
      rows: rows,
      bulks: bulks,
      summary: _noSummary,
      isFromChannel: isFromChannel,
    );
  }

  void finish(
    List<String> ids, {
    List<Map<String, Object?>> bulks = const <Map<String, Object?>>[],
  }) {
    store.applyChanged(
      version: ++_version,
      upserts: const <DownloadListRow>[],
      removed: <RemovedDownloadRow>[
        for (final String id in ids) _available(id),
      ],
      bulks: bulks,
      summary: null,
    );
  }

  void changeBulks(List<Map<String, Object?>> bulks) {
    store.applyChanged(
      version: ++_version,
      upserts: const <DownloadListRow>[],
      removed: const <RemovedDownloadRow>[],
      bulks: bulks,
      summary: null,
    );
  }
}

void main() {
  setUp(() => FakeSignedInSession.userId = 'user-a');

  group('suelta', () {
    test('una descarga suelta que termina avisa una vez con el titulo', () {
      final _Harness h = _Harness();
      addTearDown(h.container.dispose);
      h.snapshot(<DownloadListRow>[_row('a')], const []);
      h.finish(<String>['a']);
      expect(h.toasts, <String>['On your server · Song a']);
    });

    test('la primera foto con pistas ya disponibles no avisa', () {
      final _Harness h = _Harness();
      addTearDown(h.container.dispose);
      h.snapshot(const <DownloadListRow>[], const []);
      // Una pista que ya salio y que la foto del canal no trae: no es una
      // transicion vista.
      h.finish(<String>['a']);
      expect(h.toasts, isEmpty);
    });

    test('una foto del canal (resincronizacion) no avisa', () {
      final _Harness h = _Harness();
      addTearDown(h.container.dispose);
      h.snapshot(<DownloadListRow>[_row('a')], const []);
      h.snapshot(const <DownloadListRow>[], const [], isFromChannel: true);
      expect(h.toasts, isEmpty);
    });
  });

  group('lote', () {
    test('tres pistas de un lote que termina dan un solo aviso del lote', () {
      final _Harness h = _Harness(resolveName: (_) => 'Mix');
      addTearDown(h.container.dispose);
      h.snapshot(
        <DownloadListRow>[_row('a'), _row('b'), _row('c')],
        <Map<String, Object?>>[_bulk('in_progress')],
      );
      h.finish(<String>['a']);
      h.finish(<String>['b']);
      h.finish(
        <String>['c'],
        bulks: <Map<String, Object?>>[_bulk('completed', available: 3)],
      );
      expect(h.toasts, <String>['On your server · Mix']);
    });

    test('con un fallo avisa «2 of 3»', () {
      final _Harness h = _Harness(resolveName: (_) => 'Mix');
      addTearDown(h.container.dispose);
      h.snapshot(
        <DownloadListRow>[_row('a'), _row('b'), _row('c')],
        <Map<String, Object?>>[_bulk('in_progress')],
      );
      h.finish(<String>['a']);
      h.finish(<String>['b']);
      h.changeBulks(<Map<String, Object?>>[
        _bulk('completed_with_errors', available: 2, failed: 1),
      ]);
      expect(h.toasts, <String>['2 of 3 on your server · Mix']);
    });

    test('sin nombre de lista cargado usa «n songs»', () {
      final _Harness h = _Harness(resolveName: (_) => null);
      addTearDown(h.container.dispose);
      h.snapshot(
        <DownloadListRow>[_row('a')],
        <Map<String, Object?>>[_bulk('in_progress')],
      );
      h.changeBulks(<Map<String, Object?>>[_bulk('completed', available: 3)]);
      expect(h.toasts, <String>['On your server · 3 songs']);
    });

    test('un lote cancelado no avisa', () {
      final _Harness h = _Harness(resolveName: (_) => 'Mix');
      addTearDown(h.container.dispose);
      h.snapshot(
        <DownloadListRow>[_row('a'), _row('b')],
        <Map<String, Object?>>[_bulk('in_progress')],
      );
      h.changeBulks(<Map<String, Object?>>[_bulk('cancelled')]);
      expect(h.toasts, isEmpty);
    });

    test('un lote que ya estaba terminado en la primera foto no avisa', () {
      final _Harness h = _Harness(resolveName: (_) => 'Mix');
      addTearDown(h.container.dispose);
      h.snapshot(const <DownloadListRow>[], <Map<String, Object?>>[
        _bulk('completed', available: 3),
      ]);
      h.changeBulks(<Map<String, Object?>>[_bulk('completed', available: 3)]);
      expect(h.toasts, isEmpty);
    });

    test('si terminan un lote y una suelta a la vez, gana el lote', () {
      final _Harness h = _Harness(resolveName: (_) => 'Mix');
      addTearDown(h.container.dispose);
      h.snapshot(
        <DownloadListRow>[_row('a'), _row('solo')],
        <Map<String, Object?>>[_bulk('in_progress')],
      );
      h.finish(
        <String>['a', 'solo'],
        bulks: <Map<String, Object?>>[_bulk('completed', available: 3)],
      );
      expect(h.toasts, <String>['On your server · Mix']);
    });
  });

  group('regresiones de revision', () {
    test('un lote esperando elecciones no silencia las sueltas', () {
      final _Harness h = _Harness();
      addTearDown(h.container.dispose);
      h.snapshot(
        <DownloadListRow>[_row('a')],
        <Map<String, Object?>>[_bulk('waiting_for_choices')],
      );
      h.finish(<String>['a']);
      expect(h.toasts, <String>['On your server · Song a']);
    });

    test('una pista de un lote cancelado, descargada luego suelta, avisa', () {
      final _Harness h = _Harness();
      addTearDown(h.container.dispose);
      h.snapshot(
        <DownloadListRow>[_row('a', bulkId: 'b1')],
        <Map<String, Object?>>[_bulk('in_progress')],
      );
      h.store.applyChanged(
        version: 10,
        upserts: const <DownloadListRow>[],
        removed: <RemovedDownloadRow>[
          RemovedDownloadRow.fromJson(<String, dynamic>{
            'track_id': 'a',
            'variant_key': 'default',
            'row_state': 'cancelled',
          }),
        ],
        bulks: <Map<String, Object?>>[_bulk('cancelled')],
        summary: null,
      );
      h.store.applyChanged(
        version: 11,
        upserts: <DownloadListRow>[_row('a')],
        removed: const <RemovedDownloadRow>[],
        bulks: const <Map<String, Object?>>[],
        summary: null,
      );
      h.store.applyChanged(
        version: 12,
        upserts: const <DownloadListRow>[],
        removed: <RemovedDownloadRow>[_available('a')],
        bulks: const <Map<String, Object?>>[],
        summary: null,
      );
      expect(h.toasts, <String>['On your server · Song a']);
    });
  });

  group('anuncio', () {
    testWidgets('el toast es una region viva y aparece sin animacion', (
      WidgetTester tester,
    ) async {
      final SemanticsHandle semantics = tester.ensureSemantics();
      final _Harness h = _Harness();
      addTearDown(h.container.dispose);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: h.container,
          child: const MediaQuery(
            data: MediaQueryData(
              size: Size(412, 915),
              disableAnimations: true,
              accessibleNavigation: true,
            ),
            child: MaterialApp(home: MobileToastHost(child: SizedBox.expand())),
          ),
        ),
      );
      h.snapshot(<DownloadListRow>[_row('a')], const []);
      h.finish(<String>['a']);
      // Un solo `pump` sin avanzar el reloj: ya esta a plena vista.
      await tester.pump();

      expect(find.text('On your server · Song a'), findsOneWidget);
      expect(
        find.ancestor(
          of: find.text('On your server · Song a'),
          matching: find.byWidgetPredicate(
            (Widget w) => w is Semantics && w.properties.liveRegion == true,
          ),
        ),
        findsOneWidget,
      );
      semantics.dispose();
    });
  });
}
