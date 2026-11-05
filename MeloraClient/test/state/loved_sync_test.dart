// M22b C1: bloque `loved_sync` del GET, evento `lastfm.loved_sync.changed` y
// relectura de Liked Songs (D-318, R97).

import 'dart:async';
import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/data/api/lastfm_status_response.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/lastfm_sync.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_lastfm_repository.dart';
import '../support/fake_signed_in_session.dart';

Map<String, dynamic> _linked(Object? lovedSync) => <String, dynamic>{
  'state': 'linked',
  'username': 'joel',
  'loved_sync': lovedSync,
};

Map<String, dynamic> _block({
  Object? state = 'syncing',
  Object? pausedReason,
}) => <String, dynamic>{
  'state': state,
  'paused_reason': pausedReason,
  'total': 61,
  'added': 50,
  'pending': 4,
  'needs_pick': 3,
  'not_found': 2,
  'failed': 2,
  'last_synced_at': '2026-11-04T10:00:00Z',
  'sync_now_available_at': null,
};

class _FakeChannelController extends RealtimeChannelController {
  static final StreamController<RealtimeEvent> controller =
      StreamController<RealtimeEvent>.broadcast();

  @override
  Stream<RealtimeEvent> get events => controller.stream;

  @override
  RealtimeConnectionState build() => const RealtimeOpen();
}

void main() {
  group('parser de loved_sync', () {
    test('todas las claves', () {
      final LastFmLovedSync sync = parseLastFmStatus(
        _linked(_block()),
      ).lovedSync!;
      expect(sync.state, LastFmLovedSyncState.syncing);
      expect(sync.pausedReason, isNull);
      expect(sync.total, 61);
      expect(sync.added, 50);
      expect(sync.pending, 4);
      expect(sync.needsPick, 3);
      expect(sync.notFound, 2);
      expect(sync.failed, 2);
      expect(sync.lastSyncedAt, DateTime.utc(2026, 11, 4, 10));
      expect(sync.syncNowAvailableAt, isNull);
    });

    test('los cuatro estados y las dos causas de pausa', () {
      LastFmLovedSync parse(String state, [String? reason]) =>
          parseLastFmStatus(
            _linked(_block(state: state, pausedReason: reason)),
          ).lovedSync!;
      expect(parse('importing').state, LastFmLovedSyncState.importing);
      expect(parse('up_to_date').state, LastFmLovedSyncState.upToDate);
      expect(
        parse('paused', 'lastfm_unreachable').pausedReason,
        LastFmLovedSyncPausedReason.lastFmUnreachable,
      );
      expect(
        parse('paused', 'lastfm_incomplete').pausedReason,
        LastFmLovedSyncPausedReason.lastFmIncomplete,
      );
    });

    test('null, ausente o no-mapa dan null', () {
      expect(parseLastFmStatus(_linked(null)).lovedSync, isNull);
      expect(
        parseLastFmStatus(<String, dynamic>{'state': 'linked'}).lovedSync,
        isNull,
      );
      expect(parseLastFmStatus(_linked('x')).lovedSync, isNull);
    });

    test('un recuento que no es entero >= 0 da null, sin lanzar', () {
      expect(
        parseLastFmStatus(
          _linked(<String, dynamic>{..._block(), 'failed': -1}),
        ).lovedSync,
        isNull,
      );
      expect(
        parseLastFmStatus(
          _linked(<String, dynamic>{..._block(), 'total': '61'}),
        ).lovedSync,
        isNull,
      );
    });

    test('un estado o causa desconocidos son una pausa genérica', () {
      final LastFmLovedSync unknownState = parseLastFmStatus(
        _linked(_block(state: 'cooling_down')),
      ).lovedSync!;
      expect(unknownState.state, LastFmLovedSyncState.paused);

      final LastFmLovedSync unknownReason = parseLastFmStatus(
        _linked(_block(state: 'paused', pausedReason: 'mars')),
      ).lovedSync!;
      expect(unknownReason.state, LastFmLovedSyncState.paused);
      expect(unknownReason.pausedReason, LastFmLovedSyncPausedReason.unknown);

      final LastFmLovedSync nonString = parseLastFmStatus(
        _linked(_block(state: 7, pausedReason: 3)),
      ).lovedSync!;
      expect(nonString.state, LastFmLovedSyncState.paused);
    });

    test('las fechas malformadas dan null y el resto del bloque sobrevive', () {
      final LastFmLovedSync sync = parseLastFmStatus(
        _linked(<String, dynamic>{..._block(), 'last_synced_at': 'ayer'}),
      ).lovedSync!;
      expect(sync.lastSyncedAt, isNull);
      expect(sync.total, 61);
    });
  });

  test('lastfm.loved_sync.changed se interpreta', () {
    expect(
      parseRealtimeEvent(
        'lastfm.loved_sync.changed',
        jsonEncode(<String, Object?>{
          'data': <String, Object?>{'state': 'syncing'},
        }),
      ),
      isA<LovedSyncChangedEvent>(),
    );
  });

  group('sincronización', () {
    late ProviderContainer container;
    late FakeLastFmRepository repository;
    late List<void Function()> ticks;
    late List<Duration> delays;
    late int notices;

    Future<void> emit(RealtimeEvent event) async {
      _FakeChannelController.controller.add(event);
      await pumpEventQueue();
    }

    int statusCalls() =>
        repository.calls.where((String c) => c == 'status').length;

    Future<void> fireTicks() async {
      final List<void Function()> due = List<void Function()>.of(ticks);
      ticks.clear();
      for (final void Function() tick in due) {
        tick();
      }
      await pumpEventQueue();
    }

    Future<void> start() async {
      notices = 0;
      repository.onStatus = () async => LastFmSuccess<LastFmStatus>(
        parseLastFmStatus(_linked(_block(state: 'importing'))),
      );
      container = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          realtimeChannelControllerProvider.overrideWith(
            _FakeChannelController.new,
          ),
          lastFmRepositoryProvider.overrideWithValue(repository),
          lastFmBackupSchedulerProvider.overrideWithValue((
            Duration delay,
            void Function() onElapsed,
          ) {
            delays.add(delay);
            ticks.add(onElapsed);
          }),
        ],
      );
      addTearDown(container.dispose);
      container.listen(lastFmSyncProvider, (_, _) {});
      container.listen(likedRereadNoticeProvider, (_, _) => notices++);
      await pumpEventQueue();
      repository.calls.clear();
    }

    setUp(() {
      TestWidgetsFlutterBinding.ensureInitialized();
      FakeSignedInSession.userId = 'user-a';
      repository = FakeLastFmRepository();
      ticks = <void Function()>[];
      delays = <Duration>[];
    });

    test(
      'el evento relee el GET (la tarjeta cambia) y no sólo avisa',
      () async {
        await start();
        repository.onStatus = () async => LastFmSuccess<LastFmStatus>(
          parseLastFmStatus(_linked(_block(state: 'up_to_date'))),
        );
        await emit(const LovedSyncChangedEvent());
        expect(statusCalls(), 1);
        expect(
          container.read(lastFmControllerProvider).lovedSync?.state,
          LastFmLovedSyncState.upToDate,
        );
      },
    );

    test('varios avisos seguidos relean Liked una sola vez', () async {
      await start();
      for (int i = 0; i < 5; i++) {
        await emit(const LovedSyncChangedEvent());
      }
      expect(delays, <Duration>[lovedSyncLikedRereadDelay]);
      expect(notices, 0, reason: 'aún dentro de la ventana');
      await fireTicks();
      expect(notices, 1);
      await emit(const LovedSyncChangedEvent());
      await fireTicks();
      expect(notices, 2, reason: 'una ventana nueva, otra lectura');
    });

    test(
      'account.link_changed de lastfm con estado nulo relee Liked',
      () async {
        await start();
        await emit(
          const AccountLinkChangedEvent(provider: 'lastfm', state: null),
        );
        await fireTicks();
        expect(notices, 1);
      },
    );

    test(
      'un cambio de usuario dentro de la ventana descarta el aviso',
      () async {
        await start();
        await emit(const LovedSyncChangedEvent());
        expect(ticks, hasLength(1));
        final void Function() stale = ticks.single;

        FakeSignedInSession.userId = 'user-b';
        container.invalidate(sessionControllerProvider);
        await pumpEventQueue();
        stale();
        await pumpEventQueue();

        expect(notices, 0, reason: 'el aviso era del usuario anterior');

        // El usuario nuevo abre su propia ventana y su aviso sí se publica.
        await emit(const LovedSyncChangedEvent());
        await fireTicks();
        expect(notices, 1);
      },
    );

    test('account.link_changed de otro proveedor no relee Liked', () async {
      await start();
      await emit(
        const AccountLinkChangedEvent(provider: 'spotify', state: null),
      );
      await fireTicks();
      expect(notices, 0);
    });

    test('hello no avisa a Liked: la vista ya relee por su onResync', () async {
      await start();
      await emit(
        const RealtimeHello(
          sessionId: 's',
          heartbeatSeconds: 15,
          streamTtlSeconds: 3600,
        ),
      );
      await fireTicks();
      expect(notices, 0);
      expect(ticks, isEmpty);
      expect(statusCalls(), 1, reason: 'la tarjeta de Last.fm sí se relee');
    });
  });
}
