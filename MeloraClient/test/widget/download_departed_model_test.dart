// M19 C7d: modelo de `departed` (`docs/specifications/m19-realtime.md` §3).
// La autoridad del almacén (d) y los dos recorridos de revisión: A1 (cambio de
// identidad de una fila externa) y la reconexión del canal tras una cancelación.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/downloads/download_row_overlay.dart';
import 'package:melora_client/features/downloads/list_header_refresh.dart';
import 'package:melora_client/features/search/external_track_item.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_signed_in_session.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/realtime_fakes.dart';

/// Canal abierto con un flujo de eventos que gobierna la prueba (el `hello`).
class _EventfulChannel extends OpenRealtimeChannel {
  static final StreamController<RealtimeEvent> controller =
      StreamController<RealtimeEvent>.broadcast();

  @override
  Stream<RealtimeEvent> get events => controller.stream;
}

DownloadListRow _row({
  String? trackId,
  String? externalVideoId,
  String rowState = 'matching',
}) => DownloadListRow.fromJson(<String, Object?>{
  'job_id': 'job-1',
  'track_id': trackId,
  'variant_key': trackId == null ? null : 'default',
  'external_video_id': externalVideoId,
  'state': rowState,
  'row_state': rowState,
});

RemovedDownloadRow _gone({
  String? trackId,
  String? externalVideoId,
  required String rowState,
}) => RemovedDownloadRow(
  trackId: trackId,
  variantKey: trackId == null ? null : 'default',
  externalVideoId: externalVideoId,
  rowState: rowState,
);

/// Una lista de una fila cuya relectura (la foto del canal) la deja en
/// [_Host.rereadTo]. Lo que la página tiene por suyo ([_Host.pageAvailability])
/// manda cuando el almacén no tiene autoridad o no sabe nada de la fila.
class _Host extends ConsumerStatefulWidget {
  const _Host({
    required this.item,
    required this.pageAvailability,
    required this.rereadTo,
    required this.history,
  });

  final TrackListItem item;
  final Availability pageAvailability;
  final Availability rereadTo;
  final List<Availability> history;

  @override
  ConsumerState<_Host> createState() => _HostState();
}

class _HostState extends ConsumerState<_Host> {
  late final ListHeaderRefresh _refresh;
  late Availability _page = widget.pageAvailability;

  @override
  void initState() {
    super.initState();
    _refresh = ListHeaderRefresh(
      ref: ref,
      source: null,
      items: () => const <TrackListItem>[],
      onRefresh: () => setState(() => _page = widget.rereadTo),
    );
  }

  @override
  void dispose() {
    _refresh.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final TrackListItem shown = watchDownloadOverlay(ref, <TrackListItem>[
      widget.item.copyWith(availability: _page),
    ]).single;
    widget.history.add(shown.availability);
    return Text(shown.availability.name);
  }
}

TrackListItem _externalItem() => externalTrackListItem(
  ExternalTrackRow.fromJson(<String, dynamic>{
    'video_id': 'vid',
    'title': 'Fuera',
    'artists': <dynamic>['AC/DC'],
    'album_title': null,
    'duration_ms': null,
    'explicit': false,
  }),
);

Future<ProviderContainer> _pump(
  WidgetTester tester, {
  required Availability pageAvailability,
  required Availability rereadTo,
  required List<Availability> history,
}) async {
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        ...quietDownloadRowsReader,
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        realtimeChannelControllerProvider.overrideWith(_EventfulChannel.new),
        downloadSyncStoreProvider.overrideWith(SnapshotReceivedStore.new),
      ],
      child: MaterialApp(
        home: _Host(
          item: _externalItem(),
          pageAvailability: pageAvailability,
          rereadTo: rereadTo,
          history: history,
        ),
      ),
    ),
  );
  return ProviderScope.containerOf(tester.element(find.byType(_Host)));
}

void _changed(
  ProviderContainer container,
  int version, {
  List<DownloadListRow> upserts = const <DownloadListRow>[],
  List<RemovedDownloadRow> removed = const <RemovedDownloadRow>[],
}) => container
    .read(downloadSyncStoreProvider.notifier)
    .applyChanged(
      version: version,
      upserts: upserts,
      removed: removed,
      bulks: const <Map<String, Object?>>[],
      summary: null,
    );

void _snapshot(
  ProviderContainer container,
  int version, {
  required bool isFromChannel,
}) => container
    .read(downloadSyncStoreProvider.notifier)
    .applySnapshot(
      version: version,
      rows: const <DownloadListRow>[],
      summary: const DownloadRowsSummary(),
      isFromChannel: isFromChannel,
    );

StoppedRealtimeChannel _channel(ProviderContainer container) =>
    container.read(realtimeChannelControllerProvider.notifier)
        as StoppedRealtimeChannel;

void main() {
  setUp(() => FakeSignedInSession.userId = 'user-a');

  testWidgets(
    'A1: pedir external|vid, identificarse, terminar y recibir las dos fotos: '
    'nunca «Not available» y acaba available',
    (WidgetTester tester) async {
      final List<Availability> history = <Availability>[];
      final ProviderContainer container = await _pump(
        tester,
        pageAvailability: Availability.matching,
        rereadTo: Availability.available,
        history: history,
      );

      _changed(
        container,
        1,
        upserts: <DownloadListRow>[_row(externalVideoId: 'vid')],
      );
      await tester.pump();
      _changed(
        container,
        2,
        upserts: <DownloadListRow>[
          _row(trackId: 'X', externalVideoId: 'vid', rowState: 'downloading'),
        ],
        removed: <RemovedDownloadRow>[
          _gone(externalVideoId: 'vid', rowState: 'not_available'),
        ],
      );
      await tester.pump();
      expect(find.text('downloading'), findsOneWidget);

      _changed(
        container,
        3,
        removed: <RemovedDownloadRow>[
          _gone(trackId: 'X', externalVideoId: 'vid', rowState: 'available'),
        ],
      );
      await tester.pump();
      expect(find.text('available'), findsOneWidget);

      _snapshot(container, 4, isFromChannel: false);
      await tester.pump();
      expect(
        find.text('available'),
        findsOneWidget,
        reason: 'la REST conserva',
      );

      _snapshot(container, 5, isFromChannel: true);
      await tester.pump(const Duration(seconds: 1));
      await tester.pump();

      expect(history, isNot(contains(Availability.notAvailable)));
      expect(
        find.text('available'),
        findsOneWidget,
        reason: 'tras la relectura',
      );
    },
  );

  testWidgets(
    'reconexión: Retrying, Connecting y Open mantienen la autoridad; el hello '
    'tampoco la retira (C9a, A2); la foto del canal relee',
    (WidgetTester tester) async {
      final List<Availability> history = <Availability>[];
      final ProviderContainer container = await _pump(
        tester,
        pageAvailability: Availability.matching,
        rereadTo: Availability.notAvailable,
        history: history,
      );
      _changed(
        container,
        1,
        upserts: <DownloadListRow>[_row(externalVideoId: 'vid')],
      );
      _changed(
        container,
        2,
        removed: <RemovedDownloadRow>[
          _gone(externalVideoId: 'vid', rowState: 'not_available'),
        ],
      );
      await tester.pump();
      expect(find.text('notAvailable'), findsOneWidget, reason: 'cancelada');

      history.clear();
      _channel(container).set(
        const RealtimeRetrying(attempt: 1, nextDelay: Duration(seconds: 1)),
      );
      await tester.pump();
      expect(find.text('notAvailable'), findsOneWidget, reason: 'Retrying');
      _channel(container).set(const RealtimeConnecting());
      await tester.pump();
      expect(find.text('notAvailable'), findsOneWidget, reason: 'Connecting');
      _channel(container).set(const RealtimeOpen());
      await tester.pump();
      expect(find.text('notAvailable'), findsOneWidget, reason: 'Open');
      expect(history, isNot(contains(Availability.matching)));

      _EventfulChannel.controller.add(
        const RealtimeHello(
          sessionId: 's',
          heartbeatSeconds: 15,
          streamTtlSeconds: 840,
        ),
      );
      await tester.pump();
      await tester.pump();
      expect(
        find.text('notAvailable'),
        findsOneWidget,
        reason: 'el hello no retira la autoridad: la foto puede no llegar',
      );

      _snapshot(container, 3, isFromChannel: true);
      await tester.pump(const Duration(seconds: 1));
      await tester.pump();
      expect(
        find.text('notAvailable'),
        findsOneWidget,
        reason: 'tras la relectura',
      );
    },
  );

  // Modelo de C9a-A2 (regla d enmendada): la autoridad es `hasRowsSnapshot`,
  // sin esperar la foto del canal tras un `hello` ni mirar el estado del canal. Antes la mantenían Connecting/Retrying y la retiraban
  // Unavailable/Displaced/Stopped.
  group('autoridad del almacén (M19 C8a-2, d)', () {
    Future<ProviderContainer> pumpWithFailedRow(WidgetTester tester) async {
      final ProviderContainer container = await _pump(
        tester,
        pageAvailability: Availability.matching,
        rereadTo: Availability.matching,
        history: <Availability>[],
      );
      _changed(
        container,
        1,
        upserts: <DownloadListRow>[
          _row(externalVideoId: 'vid', rowState: 'failed'),
        ],
      );
      return container;
    }

    final Map<String, RealtimeConnectionState> channelStates =
        <String, RealtimeConnectionState>{
          'Connecting': const RealtimeConnecting(),
          'Retrying': const RealtimeRetrying(
            attempt: 2,
            nextDelay: Duration(seconds: 2),
          ),
          'Unavailable': const RealtimeUnavailable(404),
          'Displaced': const RealtimeDisplaced(),
          'Stopped': const RealtimeStopped(),
        };

    for (final MapEntry<String, RealtimeConnectionState> channel
        in channelStates.entries) {
      testWidgets('sin hello y con foto manda el almacén con el canal en '
          '${channel.key}', (WidgetTester tester) async {
        final ProviderContainer container = await pumpWithFailedRow(tester);
        _channel(container).set(channel.value);
        await tester.pump();
        expect(find.text('failed'), findsOneWidget);
      });
    }

    testWidgets('tras un hello el almacén sigue mandando sin esperar la foto', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = await pumpWithFailedRow(tester);
      await tester.pump();
      expect(find.text('failed'), findsOneWidget, reason: 'antes del hello');

      _EventfulChannel.controller.add(
        const RealtimeHello(
          sessionId: 's',
          heartbeatSeconds: 15,
          streamTtlSeconds: 840,
        ),
      );
      await tester.pump();
      await tester.pump();
      expect(
        find.text('failed'),
        findsOneWidget,
        reason: 'tras el hello, sin foto del canal',
      );

      container
          .read(downloadSyncStoreProvider.notifier)
          .applySnapshot(
            version: 2,
            rows: <DownloadListRow>[
              _row(externalVideoId: 'vid', rowState: 'failed'),
            ],
            summary: const DownloadRowsSummary(),
            isFromChannel: true,
          );
      await tester.pump();
      expect(
        find.text('failed'),
        findsOneWidget,
        reason: 'con la foto del canal sigue mandando el almacén',
      );
    });
  });
}
