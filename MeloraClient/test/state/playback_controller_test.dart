// Pruebas de `PlaybackController` (bloque B3b): `requestPlay` (D-09),
// avance de posición con planificador manual, `RepeatMode`, shuffle,
// volumen/mute y que cambiar de pista no reinicia la cola.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';

/// Planificador manual: en vez de un `Timer` real, guarda el callback y
/// deja que el test decida cuándo "pasa" cada segundo simulado.
class _ManualScheduler {
  void Function()? _pending;

  void schedule(Duration delay, void Function() onElapsed) {
    _pending = onElapsed;
  }

  /// Dispara el callback pendiente, si lo hay (simula que pasó un tick).
  void elapse() {
    final void Function()? callback = _pending;
    _pending = null;
    callback?.call();
  }
}

void main() {
  late ProviderContainer container;
  late _ManualScheduler scheduler;

  setUp(() {
    scheduler = _ManualScheduler();
    container = ProviderContainer(
      overrides: [
        playbackSchedulerProvider.overrideWithValue(scheduler.schedule),
      ],
    );
    addTearDown(container.dispose);
  });

  PlaybackController controller() =>
      container.read(playbackControllerProvider.notifier);

  PlaybackSessionState state() => container.read(playbackControllerProvider);

  QueueController queue() => container.read(queueControllerProvider.notifier);

  /// Dispara exactamente [seconds] ticks del planificador manual.
  void elapseSeconds(int seconds) {
    for (int i = 0; i < seconds; i++) {
      scheduler.elapse();
    }
  }

  group('requestPlay (D-09)', () {
    test('available reproduce directamente', () {
      final PlayRequestOutcome outcome = controller().requestPlay(
        'track-back-in-black',
        Availability.available,
      );

      expect(outcome, PlayRequestOutcome.playing);
      expect(state().currentTrackId, 'track-back-in-black');
      expect(state().playbackState, PlaybackState.playing);
    });

    test(
      'available con una Track explícita la guarda en el estado, sin '
      'buscarla en el catálogo simulado',
      () {
        const Track serverTrack = Track(
          id: 'server-track-not-in-mock-catalog',
          title: 'Server Only Song',
          artistId: 'artist-x',
          artistName: 'Artist X',
          albumId: 'album-x',
          albumName: 'Album X',
          duration: Duration(minutes: 3),
          artworkId: 'server-track-not-in-mock-catalog',
          isLiked: false,
          trackNumber: 1,
          isExplicit: false,
          variantKey: 'lossless',
        );

        final PlayRequestOutcome outcome = controller().requestPlay(
          serverTrack.id,
          Availability.available,
          track: serverTrack,
        );

        expect(outcome, PlayRequestOutcome.playing);
        expect(state().track, serverTrack);
        expect(state().duration, const Duration(minutes: 3));
      },
    );

    test('notAvailable no reproduce y pide confirmar descarga', () {
      final PlayRequestOutcome outcome = controller().requestPlay(
        'track-thunder',
        Availability.notAvailable,
      );

      expect(outcome, PlayRequestOutcome.confirmDownload);
      expect(state().currentTrackId, isNull);
      expect(state().playbackState, PlaybackState.idle);
    });

    test('ya descargándose para este usuario: no crea nada nuevo', () {
      final PlayRequestOutcome outcome = controller().requestPlay(
        'track-welcome',
        Availability.downloading,
      );

      expect(outcome, PlayRequestOutcome.showDownloadProgress);
      expect(state().currentTrackId, isNull);
      expect(state().playbackState, PlaybackState.idle);
    });
  });

  group('avance de posición', () {
    test('avanza 1 segundo por cada tick del planificador manual', () {
      controller().playTrack('track-back-in-black');
      expect(state().position, Duration.zero);

      scheduler.elapse();
      expect(state().position, const Duration(seconds: 1));

      scheduler.elapse();
      expect(state().position, const Duration(seconds: 2));
    });

    test('en pausa no avanza aunque se dispare el planificador', () {
      controller().playTrack('track-back-in-black');
      scheduler.elapse();
      expect(state().position, const Duration(seconds: 1));

      controller().togglePlayPause();
      scheduler.elapse();
      expect(state().position, const Duration(seconds: 1));
    });
  });

  group('RepeatMode', () {
    test('RepeatMode.one repite la misma pista al llegar al final', () {
      controller().cycleRepeat(); // off -> all
      controller().cycleRepeat(); // all -> one
      expect(state().repeat, RepeatMode.one);

      controller().playTrack('track-all-dead-all-dead');
      final Duration duration = state().duration;
      expect(duration, greaterThan(Duration.zero));

      elapseSeconds(duration.inSeconds);

      expect(state().currentTrackId, 'track-all-dead-all-dead');
      expect(state().playbackState, PlaybackState.playing);
      expect(state().position, Duration.zero);
    });

    test('RepeatMode.off para al llegar al final de la cola', () {
      queue().setQueue(<String>['track-all-dead-all-dead']);
      controller().playTrack('track-all-dead-all-dead');
      expect(state().repeat, RepeatMode.off);
      final Duration duration = state().duration;

      elapseSeconds(duration.inSeconds);

      expect(state().playbackState, PlaybackState.idle);
      expect(state().currentTrackId, isNull);
    });
  });

  group('shuffle, volumen y mute', () {
    test('toggleShuffle alterna el interruptor', () {
      expect(state().shuffle, isFalse);
      controller().toggleShuffle();
      expect(state().shuffle, isTrue);
      controller().toggleShuffle();
      expect(state().shuffle, isFalse);
    });

    test('setVolume se acota entre 0.0 y 1.0', () {
      controller().setVolume(0.4);
      expect(state().volume, 0.4);

      controller().setVolume(5.0);
      expect(state().volume, 1.0);

      controller().setVolume(-2.0);
      expect(state().volume, 0.0);
    });

    test('toggleMute alterna el interruptor', () {
      expect(state().muted, isFalse);
      controller().toggleMute();
      expect(state().muted, isTrue);
      controller().toggleMute();
      expect(state().muted, isFalse);
    });
  });

  test('cambiar de pista con playTrack no reinicia la cola', () {
    queue().setQueue(
      <String>['track-back-in-black', 'track-thunder', 'track-welcome'],
      startIndex: 1,
      fromLabel: 'Album · Back in Black',
    );
    final QueueState before = container.read(queueControllerProvider);

    controller().playTrack('track-all-dead-all-dead');

    final QueueState after = container.read(queueControllerProvider);
    expect(after.trackIds, before.trackIds);
    expect(after.currentIndex, before.currentIndex);
    expect(after.playingFromLabel, before.playingFromLabel);
    expect(state().currentTrackId, 'track-all-dead-all-dead');
  });

  group('Track en PlaybackSessionState', () {
    const Track serverTrack = Track(
      id: 'server-track-not-in-mock-catalog',
      title: 'Server Only Song',
      artistId: 'artist-x',
      artistName: 'Artist X',
      albumId: 'album-x',
      albumName: 'Album X',
      duration: Duration(minutes: 3),
      artworkId: 'server-track-not-in-mock-catalog',
      isLiked: false,
      trackNumber: 1,
      isExplicit: false,
      variantKey: 'lossless',
    );

    test(
      'playTrack con una Track que no está en el catálogo simulado la '
      'guarda igual, y la duración sale de ella, no de cero',
      () {
        controller().playTrack(serverTrack.id, track: serverTrack);

        expect(state().track, serverTrack);
        expect(state().duration, const Duration(minutes: 3));
      },
    );

    test(
      'playTrack sin Track deja el estado sin ella, pero la duración se '
      'sigue resolviendo del catálogo simulado (compatibilidad hacia atrás)',
      () {
        controller().playTrack('track-back-in-black');

        expect(state().track, isNull);
        expect(state().currentTrackId, 'track-back-in-black');
        expect(state().duration, greaterThan(Duration.zero));
      },
    );

    test('stop() limpia la Track guardada', () {
      controller().playTrack(serverTrack.id, track: serverTrack);
      expect(state().track, serverTrack);

      controller().stop();

      expect(state().track, isNull);
    });
  });

  test('una pista fuera del catálogo no programa ticks', () {
    // Duración cero: el primer tick ya cumpliría `position >= duration`, y
    // con `RepeatMode.one` eso era un bucle infinito a 1 Hz.
    controller()
      ..cycleRepeat()
      ..cycleRepeat();
    expect(state().repeat, RepeatMode.one);
    controller().playTrack('track-que-no-existe');

    expect(state().duration, Duration.zero);

    scheduler.elapse();
    scheduler.elapse();

    expect(state().position, Duration.zero);
    expect(state().currentTrackId, 'track-que-no-existe');
  });

  // D-122: `isPlayingTrackId` es la fuente local de la mitad del indicador
  // "esto está sonando" que antes salía de `TrackListItem.playbackState`
  // (la foto que manda el servidor, y que en v1 nunca refleja Play en este
  // cliente).
  group('isPlayingTrackId (D-122)', () {
    test('true solo con la pista actual y el reproductor en marcha', () {
      controller().playTrack('track-back-in-black'); // playTrack ya deja playing

      expect(state().isPlayingTrackId('track-back-in-black'), isTrue);
    });

    test('false si es otra pista, aunque el reproductor esté en marcha', () {
      controller().playTrack('track-back-in-black');

      expect(state().isPlayingTrackId('otra-pista'), isFalse);
    });

    test('false en pausa, aunque sea la pista actual', () {
      controller().playTrack('track-back-in-black'); // playing
      controller().togglePlayPause(); // paused

      expect(state().isPlayingTrackId('track-back-in-black'), isFalse);
    });

    test('false sin ninguna pista cargada', () {
      expect(state().isPlayingTrackId('track-back-in-black'), isFalse);
    });

    test('false con un trackId nulo', () {
      controller().playTrack('track-back-in-black');

      expect(state().isPlayingTrackId(null), isFalse);
    });
  });
}
