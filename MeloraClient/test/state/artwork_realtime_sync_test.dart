// C7 (m27-artwork §1.10, §3.6): `artwork.changed`, relectura al reconectar y
// `429` con una sola repetición.

import 'dart:async';
import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/artwork_tickets.dart';
import 'package:melora_client/state/artwork_tickets_provider.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/state/artwork_realtime_sync.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/session_ending.dart';

import '../support/fake_signed_in_session.dart';
import '../support/realtime_fakes.dart';

class _FakeChannelController extends RealtimeChannelController {
  static final StreamController<RealtimeEvent> controller =
      StreamController<RealtimeEvent>.broadcast();

  @override
  Stream<RealtimeEvent> get events => controller.stream;

  @override
  RealtimeConnectionState build() => const RealtimeStopped();
}

class _FakeTickets implements ArtworkTicketsRepository {
  final List<List<String>> calls = <List<String>>[];
  final List<ArtworkRenewalResult> results = <ArtworkRenewalResult>[];

  @override
  Future<ArtworkRenewalResult> renew({
    required String baseUrl,
    required Iterable<String> artworkIds,
  }) async {
    calls.add(artworkIds.toList());
    return results.isEmpty
        ? const ArtworkRenewalSuccess(mergedCount: 0)
        : results.removeAt(0);
  }
}

ServerArtwork pending(String id) =>
    ServerArtwork(artworkId: id, state: ServerArtworkState.pending);

void main() {
  late ProviderContainer container;
  late _FakeTickets tickets;
  late ManualRealtimeScheduler scheduler;

  ArtworkStore store() => container.read(artworkStoreProvider.notifier);

  Future<void> emit(RealtimeEvent event) async {
    _FakeChannelController.controller.add(event);
    await pumpEventQueue();
  }

  const RealtimeHello hello = RealtimeHello(
    sessionId: 's1',
    heartbeatSeconds: 15,
    streamTtlSeconds: 840,
  );

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    tickets = _FakeTickets();
    scheduler = ManualRealtimeScheduler();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        realtimeChannelControllerProvider.overrideWith(
          _FakeChannelController.new,
        ),
        artworkTicketsRepositoryProvider.overrideWithValue(tickets),
        realtimeSchedulerProvider.overrideWithValue(scheduler.call),
      ],
    );
    addTearDown(container.dispose);
    container.listen(artworkRealtimeSyncProvider, (_, _) {});
  });

  String envelope(Object? items) => jsonEncode(<String, Object?>{
    'v': 1,
    'type': 'artwork.changed',
    'data': <String, Object?>{'items': items},
  });

  test('un evento se fusiona en el almacen', () async {
    store().merge(pending('a1'));
    await emit(
      parseRealtimeEvent(
        'artwork.changed',
        envelope(<Object?>[
          <String, Object?>{
            'artwork_id': 'a1',
            'state': 'available',
            'blurhash': 'LEHV6n',
            'url': 'http://x/{profile}?ticket=t',
            'expires_at': '2026-10-26T12:00:00Z',
          },
        ]),
      )!,
    );
    expect(store().lookup('a1')!.state, ServerArtworkState.available);
    expect(store().lookup('a1')!.blurhash, 'LEHV6n');
  });

  RealtimeEvent changedEvent() => parseRealtimeEvent(
    'artwork.changed',
    envelope(<Object?>[
      <String, Object?>{'artwork_id': 'a1', 'state': 'available'},
    ]),
  )!;

  test('CF14 (RA5-3): un artwork.changed tras reiniciar el almacen no se '
      'fusiona en el almacen nuevo', () async {
    container.invalidate(artworkStoreProvider);
    await emit(changedEvent());
    expect(store().lookup('a1'), isNull);
    expect(container.read(artworkStoreProvider), isEmpty);
  });

  test('CF14: con el cierre en curso la sincronizacion no se suscribe y el '
      'evento no se fusiona', () async {
    container.read(sessionEndingProvider.notifier).set(isEnding: true);
    container.read(artworkRealtimeSyncProvider);
    await pumpEventQueue();
    expect(_FakeChannelController.controller.hasListener, isFalse);

    await emit(changedEvent());
    expect(store().lookup('a1'), isNull);
  });

  test('un elemento mal formado se salta y el resto se fusiona', () {
    final RealtimeEvent? event = parseRealtimeEvent(
      'artwork.changed',
      envelope(<Object?>[
        42,
        <String, Object?>{'state': 'available'},
        <String, Object?>{'artwork_id': 'ok', 'state': 'unavailable'},
      ]),
    );
    expect(event, isA<ArtworkChangedEvent>());
    final List<ServerArtwork> items = (event! as ArtworkChangedEvent).items;
    expect(items.map((ServerArtwork a) => a.artworkId), <String>['ok']);
  });

  test('un tipo desconocido se sigue ignorando', () {
    expect(parseRealtimeEvent('artwork.future', envelope(<Object?>[])), isNull);
  });

  test('al reconectar se relee un lote con las pending', () async {
    store().mergeAll(<ServerArtwork>[
      pending('p1'),
      pending('p2'),
      const ServerArtwork(artworkId: 'd', state: ServerArtworkState.available),
    ]);
    await emit(hello);
    expect(tickets.calls, hasLength(1));
    expect(tickets.calls.single.toSet(), <String>{'p1', 'p2'});
  });

  test('sin pending no se renueva nada', () async {
    await emit(hello);
    expect(tickets.calls, isEmpty);
  });

  test('un 429 espera Retry-After y reintenta una sola vez', () async {
    store().merge(pending('p1'));
    tickets.results
      ..add(
        const ArtworkRenewalFailure(
          ArtworkRenewalErrorCode.rateLimited,
          retryAfter: Duration(seconds: 7),
        ),
      )
      ..add(
        const ArtworkRenewalFailure(
          ArtworkRenewalErrorCode.rateLimited,
          retryAfter: Duration(seconds: 7),
        ),
      );
    await emit(hello);
    expect(tickets.calls, hasLength(1));
    expect(scheduler.pendingCount(const Duration(seconds: 7)), 1);

    scheduler.fire(const Duration(seconds: 7));
    await pumpEventQueue();
    expect(tickets.calls, hasLength(2));
    // El segundo 429 no programa otra espera.
    expect(scheduler.pendingDelays, isEmpty);
  });
}
