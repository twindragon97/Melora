// Cadencias de respaldo e indicador «Live updates paused» (M19 C3a).

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/sync_fallback_policy.dart';

import '../support/fake_signed_in_session.dart';
import '../support/realtime_fakes.dart';

final DateTime _t0 = DateTime.utc(2026, 10, 21, 12);

SyncFallbackDecision _decide(
  RealtimeConnectionState channel, {
  bool hasInFlight = false,
  bool visible = true,
  bool foreground = true,
  DateTime? downSince,
  DateTime? now,
}) => decideFallback(
  channelState: channel,
  hasInFlight: hasInFlight,
  downloadsVisible: visible,
  appInForeground: foreground,
  downSince: downSince,
  now: now ?? _t0,
);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('decideFallback: cadencias', () {
    test('canal abierto: 30 s, haya o no algo en vuelo', () {
      expect(
        _decide(const RealtimeOpen()).interval,
        const Duration(seconds: 30),
      );
      expect(
        _decide(const RealtimeOpen(), hasInFlight: true).interval,
        const Duration(seconds: 30),
      );
    });

    test('sin canal y algo en vuelo: 2 s, en cualquier estado sin canal', () {
      for (final RealtimeConnectionState s in <RealtimeConnectionState>[
        const RealtimeStopped(),
        const RealtimeConnecting(),
        const RealtimeRetrying(attempt: 1, nextDelay: Duration(seconds: 1)),
        const RealtimeUnavailable(404),
        const RealtimeDisplaced(),
      ]) {
        expect(
          _decide(s, hasInFlight: true).interval,
          const Duration(seconds: 2),
          reason: '$s',
        );
      }
    });

    test('sin canal y nada en vuelo: 4 s, en cualquier estado sin canal', () {
      for (final RealtimeConnectionState s in <RealtimeConnectionState>[
        const RealtimeStopped(),
        const RealtimeConnecting(),
        const RealtimeRetrying(attempt: 1, nextDelay: Duration(seconds: 1)),
        const RealtimeUnavailable(403),
        const RealtimeDisplaced(),
      ]) {
        expect(_decide(s).interval, const Duration(seconds: 4), reason: '$s');
      }
    });

    test('descargas fuera de vista: no hay sondeo en ningún estado', () {
      expect(_decide(const RealtimeOpen(), visible: false).interval, isNull);
      expect(
        _decide(const RealtimeUnavailable(404), visible: false).interval,
        isNull,
      );
    });

    test('en segundo plano: no hay sondeo en ningún estado', () {
      expect(_decide(const RealtimeOpen(), foreground: false).interval, isNull);
      expect(
        _decide(
          const RealtimeConnecting(),
          hasInFlight: true,
          foreground: false,
        ).interval,
        isNull,
      );
    });
  });

  group('decideFallback: indicador', () {
    final DateTime justOver = _t0.add(
      const Duration(minutes: 3, milliseconds: 1),
    );

    test('más de 3 minutos caído: encendido; justo 3 minutos: apagado', () {
      expect(
        _decide(
          const RealtimeConnecting(),
          downSince: _t0,
          now: justOver,
        ).showPausedIndicator,
        isTrue,
      );
      expect(
        _decide(
          const RealtimeConnecting(),
          downSince: _t0,
          now: _t0.add(const Duration(minutes: 3)),
        ).showPausedIndicator,
        isFalse,
      );
    });

    test('Retrying y Unavailable (cualquier código) cuentan como caída', () {
      for (final RealtimeConnectionState s in <RealtimeConnectionState>[
        const RealtimeRetrying(attempt: 5, nextDelay: Duration(seconds: 30)),
        const RealtimeUnavailable(404),
        const RealtimeUnavailable(403),
      ]) {
        expect(
          _decide(s, downSince: _t0, now: justOver).showPausedIndicator,
          isTrue,
          reason: '$s',
        );
      }
    });

    test('Open se apaga aunque downSince sea antiguo', () {
      expect(
        _decide(
          const RealtimeOpen(),
          downSince: _t0,
          now: justOver,
        ).showPausedIndicator,
        isFalse,
      );
    });

    test('Displaced y Stopped no encienden el indicador', () {
      expect(
        _decide(
          const RealtimeDisplaced(),
          downSince: _t0,
          now: justOver,
        ).showPausedIndicator,
        isFalse,
      );
      expect(
        _decide(
          const RealtimeStopped(),
          downSince: _t0,
          now: justOver,
        ).showPausedIndicator,
        isFalse,
      );
    });

    test('sin downSince no hay indicador; no depende de la visibilidad', () {
      expect(
        _decide(const RealtimeConnecting(), now: justOver).showPausedIndicator,
        isFalse,
      );
      expect(
        _decide(
          const RealtimeConnecting(),
          visible: false,
          foreground: false,
          downSince: _t0,
          now: justOver,
        ).showPausedIndicator,
        isTrue,
      );
    });
  });

  group('SyncFallbackPolicy (provider)', () {
    late ManualRealtimeScheduler scheduler;
    late DateTime now;

    ProviderContainer build() {
      FakeSignedInSession.userId = 'user-a';
      scheduler = ManualRealtimeScheduler();
      now = _t0;
      final ProviderContainer container = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          realtimeChannelControllerProvider.overrideWith(_FakeChannel.new),
          realtimeSchedulerProvider.overrideWithValue(scheduler.call),
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          syncClockProvider.overrideWithValue(() => now),
        ],
      );
      addTearDown(container.dispose);
      container.listen(syncFallbackPolicyProvider, (_, _) {});
      return container;
    }

    void setChannel(ProviderContainer c, RealtimeConnectionState next) {
      (c.read(realtimeChannelControllerProvider.notifier) as _FakeChannel).set(
        next,
      );
    }

    test(
      'canal caído más de 3 minutos enciende el aviso; abrir lo apaga',
      () async {
        final ProviderContainer c = build();
        setChannel(c, const RealtimeConnecting());
        await pumpEventQueue();
        expect(c.read(syncFallbackPolicyProvider).showPausedIndicator, isFalse);

        now = _t0.add(const Duration(minutes: 3, seconds: 1));
        scheduler.fireAllPending();
        await pumpEventQueue();
        expect(c.read(syncFallbackPolicyProvider).showPausedIndicator, isTrue);

        setChannel(c, const RealtimeOpen());
        await pumpEventQueue();
        expect(c.read(syncFallbackPolicyProvider).showPausedIndicator, isFalse);
      },
    );

    test('no se enciende antes de los 3 minutos', () async {
      final ProviderContainer c = build();
      setChannel(
        c,
        const RealtimeRetrying(attempt: 1, nextDelay: Duration(seconds: 1)),
      );
      await pumpEventQueue();
      now = _t0.add(const Duration(minutes: 2, seconds: 59));
      scheduler.fireAllPending();
      await pumpEventQueue();
      expect(c.read(syncFallbackPolicyProvider).showPausedIndicator, isFalse);
    });

    test(
      'un Displaced intercalado reinicia la cuenta de los 3 minutos',
      () async {
        final ProviderContainer c = build();
        setChannel(c, const RealtimeConnecting());
        await pumpEventQueue();
        now = _t0.add(const Duration(minutes: 2));
        setChannel(c, const RealtimeDisplaced());
        await pumpEventQueue();
        now = _t0.add(const Duration(minutes: 2, seconds: 10));
        setChannel(c, const RealtimeConnecting());
        await pumpEventQueue();
        now = _t0.add(const Duration(minutes: 4));
        scheduler.fireAllPending();
        await pumpEventQueue();
        expect(c.read(syncFallbackPolicyProvider).showPausedIndicator, isFalse);
      },
    );

    test('visibilidad por contador: true,true,false sigue visible', () {
      final ProviderContainer c = build();
      final DownloadsVisibility v = c.read(downloadsVisibleProvider.notifier);
      v.setVisible(true);
      v.setVisible(true);
      v.setVisible(false);
      expect(c.read(downloadsVisibleProvider), isTrue);
    });

    test('visibilidad por contador: true,false,false no baja de cero', () {
      final ProviderContainer c = build();
      final DownloadsVisibility v = c.read(downloadsVisibleProvider.notifier);
      v.setVisible(true);
      v.setVisible(false);
      v.setVisible(false);
      expect(c.read(downloadsVisibleProvider), isFalse);
      v.setVisible(true);
      expect(c.read(downloadsVisibleProvider), isTrue);
    });

    test('intervalo: sin vista ninguno; con vista 4 s; lote activo 2 s; '
        'en segundo plano ninguno', () async {
      final ProviderContainer c = build();
      setChannel(c, const RealtimeUnavailable(404));
      await pumpEventQueue();
      expect(c.read(syncFallbackPolicyProvider).interval, isNull);

      c.read(downloadsVisibleProvider.notifier).setVisible(true);
      await pumpEventQueue();
      expect(
        c.read(syncFallbackPolicyProvider).interval,
        const Duration(seconds: 4),
      );

      c
          .read(downloadSyncStoreProvider.notifier)
          .applyChanged(
            version: 1,
            upserts: const [],
            removed: const [],
            bulks: <Map<String, Object?>>[
              <String, Object?>{'id': 'b1', 'state': 'in_progress'},
            ],
            summary: null,
          );
      await pumpEventQueue();
      expect(
        c.read(syncFallbackPolicyProvider).interval,
        const Duration(seconds: 2),
      );

      c
          .read(syncFallbackPolicyProvider.notifier)
          .onLifecycleChanged(AppLifecycleState.paused);
      await pumpEventQueue();
      expect(c.read(syncFallbackPolicyProvider).interval, isNull);
    });
  });
}

class _FakeChannel extends RealtimeChannelController {
  @override
  RealtimeConnectionState build() => const RealtimeStopped();

  void set(RealtimeConnectionState next) => state = next;
}
