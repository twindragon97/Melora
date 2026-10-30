// M22 C1 (CU-1): el acumulador avisa de «Now Playing» una vez por reproduccion,
// solo con sesion no privada, usuario coincidente y Last.fm vinculado.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/listen_accumulator.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/private_session_controller.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_real_audio_playback.dart';
import '../support/fake_signed_in_session.dart';

class _FixedLastFm extends LastFmController {
  _FixedLastFm(this.linkState);

  final LastFmLinkState linkState;

  @override
  LastFmStatus build() => LastFmStatus(
    linkState: linkState,
    readiness: PersonalizationReadiness.insufficient,
  );
}

Track _track(String id) => Track(
  id: id,
  title: 'Song',
  artistId: 'artist-1',
  artistName: 'Artist',
  albumId: 'album-1',
  albumName: 'Album',
  duration: const Duration(minutes: 3),
  artworkId: id,
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'lossless',
  assetId: 'asset-$id',
);

void main() {
  late FakeRealAudioPlayback engine;
  late List<void Function()> pendingTicks;
  late List<String> announced;

  ProviderContainer build(LastFmLinkState linkState) {
    FakeSignedInSession.userId = 'user-a';
    engine = FakeRealAudioPlayback();
    pendingTicks = <void Function()>[];
    announced = <String>[];
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        playbackSchedulerProvider.overrideWithValue((_, onElapsed) {
          pendingTicks.add(onElapsed);
        }),
        realAudioPlaybackProvider.overrideWithValue(engine),
        listenSinkProvider.overrideWithValue((_) {}),
        nowPlayingSinkProvider.overrideWithValue(announced.add),
        lastFmControllerProvider.overrideWith(() => _FixedLastFm(linkState)),
        privateSessionClockProvider.overrideWithValue(
          () => DateTime.utc(2026, 10, 30),
        ),
      ],
    );
    addTearDown(container.dispose);
    container.listen(listenAccumulatorProvider, (_, _) {});
    return container;
  }

  void play(ProviderContainer container, String id) {
    engine.enginePosition = Duration.zero;
    container
        .read(playbackControllerProvider.notifier)
        .playTrack(id, track: _track(id));
  }

  test('primer playing avisa; pausar y reanudar no; otro play si', () {
    final ProviderContainer container = build(LastFmLinkState.linked);
    final PlaybackController controller = container.read(
      playbackControllerProvider.notifier,
    );

    play(container, 'track-1');
    expect(announced, <String>['track-1']);

    controller.togglePlayPause();
    controller.togglePlayPause();
    expect(announced, <String>['track-1'], reason: 'pausa y reanudar');

    play(container, 'track-1');
    expect(announced, <String>[
      'track-1',
      'track-1',
    ], reason: 'playbackId nuevo');
  });

  test('sesion privada: cero avisos', () {
    final ProviderContainer container = build(LastFmLinkState.linked);
    container.read(privateSessionControllerProvider.notifier).activate();

    play(container, 'track-1');

    expect(announced, isEmpty);
  });

  test('sin vinculo (no vinculado, desconocido, auth_error): cero avisos', () {
    for (final LastFmLinkState state in <LastFmLinkState>[
      LastFmLinkState.notLinked,
      LastFmLinkState.unknown,
      LastFmLinkState.authError,
    ]) {
      final ProviderContainer container = build(state);
      play(container, 'track-1');
      expect(announced, isEmpty, reason: '$state');
    }
  });
}
