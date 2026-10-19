/// Re-localización de la sesión (cambio de dispositivo de salida) y espera
/// creciente entre búsquedas fallidas (ADR-0026).
library;

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/playback/locate_backoff.dart';
import 'package:melora_client/playback/session_volume.dart';
import 'package:melora_client/playback/session_volume_sync.dart';

class _FakeSession implements SessionVolume {
  int relocations = 0;
  bool relocationChangesSession = false;
  final List<double> applied = <double>[];

  @override
  SessionVolumeSnapshot? read() =>
      const SessionVolumeSnapshot(volume: 0.5, muted: false);

  @override
  bool apply({required double volume, required bool muted}) {
    applied.add(volume);
    return true;
  }

  @override
  bool relocate() {
    relocations++;
    return relocationChangesSession;
  }

  @override
  void dispose() {}
}

void main() {
  group('SessionVolumeSync.relocate', () {
    test('el sondeo vuelve a buscar la sesión cada intervalo, no en cada '
        'tick', () {
      final _FakeSession session = _FakeSession();
      final SessionVolumeSync sync = SessionVolumeSync(
        session: session,
        onMixerChanged: (double volume, bool muted) {},
        pollInterval: const Duration(seconds: 1),
        relocateInterval: const Duration(seconds: 3),
      );

      sync.tick();
      sync.tick();
      expect(session.relocations, 0);
      sync.tick();
      expect(session.relocations, 1);
      sync.tick();
      sync.tick();
      expect(session.relocations, 1);
      sync.tick();
      expect(session.relocations, 2);
    });

    test('si la sesión cambió, se vuelve a imponer el valor deseado en la '
        'nueva', () {
      final _FakeSession session = _FakeSession();
      final SessionVolumeSync sync = SessionVolumeSync(
        session: session,
        onMixerChanged: (double volume, bool muted) {},
      );
      sync.request(volume: 0.7, muted: false);
      session.applied.clear();

      session.relocationChangesSession = true;
      sync.relocate();

      expect(session.applied, <double>[0.7]);
    });

    test('si la sesión es la misma, no se reaplica nada', () {
      final _FakeSession session = _FakeSession();
      final SessionVolumeSync sync = SessionVolumeSync(
        session: session,
        onMixerChanged: (double volume, bool muted) {},
      );
      sync.request(volume: 0.7, muted: false);
      session.applied.clear();

      sync.relocate();

      expect(session.applied, isEmpty);
    });
  });

  group('LocateBackoff', () {
    final DateTime start = DateTime(2026);

    test('espera 0.5 s, 1 s, 2 s, y se queda en 5 s', () {
      final LocateBackoff backoff = LocateBackoff();
      DateTime now = start;
      final List<Duration> waits = <Duration>[];
      for (int miss = 0; miss < 6; miss++) {
        expect(backoff.shouldAttempt(now), isTrue);
        backoff.recordMiss(now);
        Duration wait = Duration.zero;
        while (!backoff.shouldAttempt(now.add(wait))) {
          wait += const Duration(milliseconds: 100);
        }
        waits.add(wait);
        now = now.add(wait);
      }

      expect(waits, <Duration>[
        const Duration(milliseconds: 500),
        const Duration(seconds: 1),
        const Duration(seconds: 2),
        const Duration(seconds: 4),
        const Duration(seconds: 5),
        const Duration(seconds: 5),
      ]);
    });

    test('no deja intentar antes de tiempo y se reinicia al encontrarla', () {
      final LocateBackoff backoff = LocateBackoff();
      backoff.recordMiss(start);
      expect(
        backoff.shouldAttempt(start.add(const Duration(milliseconds: 400))),
        isFalse,
      );

      backoff.recordFound();

      expect(backoff.shouldAttempt(start), isTrue);
      backoff.recordMiss(start);
      expect(
        backoff.shouldAttempt(start.add(const Duration(milliseconds: 500))),
        isTrue,
      );
    });
  });
}
