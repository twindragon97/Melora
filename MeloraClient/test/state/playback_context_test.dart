// M8 C1: el origen tipado de una reproducción (`PlaybackContext`).
//
// Se conserva al avanzar o retroceder en la cola (`next()`/`previous()`),
// y `playTrack` sin contexto lo deja en `other` (no hereda el anterior, a
// diferencia de la etiqueta de "Playing from").

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/playback_context.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';

import '../support/fake_real_audio_playback.dart';

void main() {
  late ProviderContainer container;

  setUp(() {
    container = ProviderContainer(
      overrides: [
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        realAudioPlaybackProvider.overrideWithValue(FakeRealAudioPlayback()),
      ],
    );
    addTearDown(container.dispose);
  });

  PlaybackController controller() =>
      container.read(playbackControllerProvider.notifier);
  PlaybackContext context() =>
      container.read(playbackControllerProvider).playbackContext;

  test('sin reproducir nada el contexto es other', () {
    expect(context(), PlaybackContext.other);
  });

  test('playTrack sin contexto deja other', () {
    controller().playTrack('track-a');

    expect(context(), PlaybackContext.other);
  });

  test('playTrack con contexto lo guarda, con su id', () {
    controller().playTrack(
      'track-a',
      context: const PlaybackContext.album('al-1'),
    );

    expect(context().kind, PlaybackContextKind.album);
    expect(context().id, 'al-1');
  });

  test('next() conserva el contexto de la reproducción en curso', () {
    container.read(queueControllerProvider.notifier).setQueue(<String>[
      'track-a',
      'track-b',
      'track-c',
    ]);
    controller().playTrack(
      'track-a',
      context: const PlaybackContext.genre('rock'),
    );

    controller().next();

    expect(
      container.read(playbackControllerProvider).currentTrackId,
      'track-b',
    );
    expect(context(), const PlaybackContext.genre('rock'));
  });

  test('previous() conserva el contexto', () {
    container.read(queueControllerProvider.notifier).setQueue(<String>[
      'track-a',
      'track-b',
    ]);
    controller().playTrack(
      'track-b',
      context: const PlaybackContext.artist('ar-1'),
    );
    container.read(queueControllerProvider.notifier).jumpTo(1);

    controller().previous();

    expect(context(), const PlaybackContext.artist('ar-1'));
  });

  test('un playTrack sin contexto tras next() lo pierde: other', () {
    container.read(queueControllerProvider.notifier).setQueue(<String>[
      'track-a',
      'track-b',
    ]);
    controller().playTrack('track-a', context: const PlaybackContext.search());
    controller().next();
    expect(context(), const PlaybackContext.search());

    controller().playTrack('track-a');

    expect(context(), PlaybackContext.other);
  });

  test('requestPlay pasa el contexto a la reproducción', () {
    controller().requestPlay(
      'track-a',
      Availability.available,
      context: const PlaybackContext.search(),
    );

    expect(context(), const PlaybackContext.search());
  });

  test('stop() no borra el contexto, igual que la etiqueta', () {
    controller().playTrack(
      'track-a',
      context: const PlaybackContext.album('al-1'),
    );

    controller().stop();

    expect(context(), const PlaybackContext.album('al-1'));
  });
}
