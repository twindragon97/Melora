// M8 C3: el acumulador mide tiempo sonado de verdad y emite una escucha una
// sola vez, al terminar la reproducción que cualificó (D-167), salvo
// reproducciones marcadas privadas.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/playback_context.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/state/listen_accumulator.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/private_session_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_real_audio_playback.dart';
import '../support/fake_signed_in_session.dart';

Track _track(
  Duration duration, {
  String? assetId = 'asset-1',
  String id = 'track-1',
}) => Track(
  id: id,
  title: 'Song',
  artistId: 'artist-1',
  artistName: 'Artist',
  albumId: 'album-1',
  albumName: 'Album',
  duration: duration,
  artworkId: id,
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'lossless',
  assetId: assetId,
);

void main() {
  late ProviderContainer container;
  late FakeRealAudioPlayback engine;
  late List<void Function()> pendingTicks;
  late List<CompletedListen> listens;
  late DateTime now;
  late int listenCount;

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    listenCount = 0;
    engine = FakeRealAudioPlayback();
    pendingTicks = <void Function()>[];
    listens = <CompletedListen>[];
    now = DateTime.utc(2026, 10, 16, 12);
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        playbackSchedulerProvider.overrideWithValue((_, onElapsed) {
          pendingTicks.add(onElapsed);
        }),
        realAudioPlaybackProvider.overrideWithValue(engine),
        listenSinkProvider.overrideWithValue(listens.add),
        listenClockProvider.overrideWithValue(() => now),
        listenIdGeneratorProvider.overrideWithValue(
          () => 'id-${++listenCount}',
        ),
        privateSessionClockProvider.overrideWithValue(() => now),
      ],
    );
    addTearDown(container.dispose);
    container.listen(listenAccumulatorProvider, (_, _) {});
  });

  PlaybackController controller() =>
      container.read(playbackControllerProvider.notifier);

  void play(Track track, {PlaybackContext context = PlaybackContext.other}) {
    engine.enginePosition = Duration.zero;
    controller().playTrack(track.id, track: track, context: context);
  }

  /// Termina la reproducción en curso: es cuando se emite la escucha.
  void finish() => controller().stop();

  /// Dispara el tick pendiente con el motor en [position].
  void tickAt(Duration position) {
    engine.enginePosition = position;
    pendingTicks.removeLast()();
  }

  /// Ticks de 1 s desde [from] hasta [to], ambos incluidos.
  void tickSeconds(int from, int to) {
    for (int s = from; s <= to; s++) {
      tickAt(Duration(seconds: s));
    }
  }

  test('emite una vez con la forma completa al llegar a la mitad', () {
    play(
      _track(const Duration(minutes: 3)),
      context: const PlaybackContext.album('al-1'),
    );

    tickSeconds(1, 89);
    expect(listens, isEmpty);
    tickSeconds(90, 91);
    expect(listens, isEmpty, reason: 'retenida hasta que termine');
    finish();
    expect(listens, hasLength(1), reason: 'una sola escucha por reproduccion');

    final CompletedListen listen = listens.single;
    expect(listen.trackId, 'track-1');
    expect(listen.playedMs, 90000);
    expect(listen.durationMs, 180000);
    expect(listen.startedAt, DateTime.utc(2026, 10, 16, 12));
    expect(listen.context, const PlaybackContext.album('al-1'));
    expect(listen.clientListenId, 'id-1');
  });

  test('seek adelante no suma', () {
    play(_track(const Duration(minutes: 3)));

    tickSeconds(1, 1);
    controller().seek(const Duration(seconds: 120));
    tickSeconds(121, 122);

    expect(listens, isEmpty, reason: 'sonaron 3 s, no 120');
  });

  test('pausa no suma', () {
    play(_track(const Duration(seconds: 40)));

    tickSeconds(1, 10);
    controller().togglePlayPause();
    // El reloj de pared seguiria corriendo, pero en pausa no hay ticks.
    expect(pendingTicks.length, 1, reason: 'solo queda el tick viejo');
    pendingTicks.clear();
    controller().togglePlayPause();
    tickSeconds(11, 19);
    expect(listens, isEmpty, reason: '19 s < 20 s');
    tickSeconds(20, 20);
    finish();
    expect(listens, hasLength(1));
    expect(listens.single.playedMs, 20000);
  });

  test('repetir-una cuenta dos escuchas', () {
    controller().cycleRepeat();
    controller().cycleRepeat();
    expect(container.read(playbackControllerProvider).repeat, RepeatMode.one);
    play(_track(const Duration(seconds: 40)));

    tickSeconds(1, 20);
    engine.completeTrack();
    tickSeconds(1, 20);
    finish();

    expect(listens, hasLength(2));
    expect(listens[0].clientListenId, isNot(listens[1].clientListenId));
  });

  test('frontera de 30 s: 30000 ms no cuenta, 30001 ms si', () {
    play(_track(const Duration(milliseconds: 30000)));
    tickSeconds(1, 30);
    expect(listens, isEmpty);

    // Duración impar: mitad entera = 30001 ~/ 2 = 15000, igual que el servidor.
    play(_track(const Duration(milliseconds: 30001)));
    tickSeconds(1, 14);
    tickAt(const Duration(milliseconds: 14999));
    finish();
    expect(listens, isEmpty, reason: '14999 ms < 15000');

    play(_track(const Duration(milliseconds: 30001)));
    tickSeconds(1, 14);
    tickAt(const Duration(milliseconds: 15000));
    finish();
    expect(listens, hasLength(1), reason: '15000 ms = 30001 ~/ 2 cualifica');
    expect(listens.single.playedMs, 15000);
  });

  test('frontera de la mitad: 89 s no, 90 s exactos de 180 s si', () {
    play(_track(const Duration(minutes: 3)));
    tickSeconds(1, 89);
    expect(listens, isEmpty);
    tickSeconds(90, 90);
    finish();
    expect(listens, hasLength(1));
  });

  test('pista larga: tope de 240 s', () {
    play(_track(const Duration(minutes: 20)));
    tickSeconds(1, 239);
    expect(listens, isEmpty);
    tickSeconds(240, 240);
    finish();
    expect(listens, hasLength(1));
  });

  test('saltar antes de cualificar no emite', () {
    play(_track(const Duration(minutes: 3)));
    tickSeconds(1, 10);
    play(_track(const Duration(minutes: 3)));
    tickSeconds(1, 1);

    expect(listens, isEmpty);
  });

  group('sesion privada', () {
    PrivateSessionController privateSession() =>
        container.read(privateSessionControllerProvider.notifier);

    test('activa desde el principio: no emite', () {
      privateSession().activate();
      play(_track(const Duration(seconds: 40)));
      tickSeconds(1, 25);
      expect(listens, isEmpty);
    });

    test('activarla a mitad: no emite', () {
      play(_track(const Duration(seconds: 40)));
      tickSeconds(1, 10);
      privateSession().activate();
      tickSeconds(11, 25);
      expect(listens, isEmpty);
    });

    test('desactivarla antes de cualificar: sigue sin emitir', () {
      play(_track(const Duration(seconds: 40)));
      tickSeconds(1, 10);
      privateSession().activate();
      privateSession().deactivate();
      tickSeconds(11, 25);
      expect(listens, isEmpty);
    });

    test('la reproduccion siguiente, ya fuera de la privada, si emite', () {
      privateSession().activate();
      play(_track(const Duration(seconds: 40)));
      privateSession().deactivate();
      play(_track(const Duration(seconds: 40)));
      tickSeconds(1, 20);
      finish();
      expect(listens, hasLength(1));
    });
  });

  test('activar la privada tras cualificar y antes del final: no emite', () {
    play(_track(const Duration(seconds: 40)));
    tickSeconds(1, 25);
    container.read(privateSessionControllerProvider.notifier).activate();
    finish();
    expect(listens, isEmpty);
  });

  test('sin privada: emite al cambiar de pista, no antes', () {
    play(_track(const Duration(seconds: 40)));
    tickSeconds(1, 25);
    expect(listens, isEmpty);
    play(_track(const Duration(seconds: 40)));
    expect(listens, hasLength(1));
    expect(listens.single.playedMs, 20000, reason: 'ms fijados al cualificar');
  });

  test('cerrar sesion descarta la escucha de A y B no hereda nada', () {
    play(_track(const Duration(seconds: 40)));
    tickSeconds(1, 25);
    final FakeSignedInSession session =
        container.read(sessionControllerProvider.notifier)
            as FakeSignedInSession;

    // Lo que hace SessionController al salir: sesion fuera y reproductor
    // invalidado (playbackId vuelve a 0).
    session.signInAs(null);
    container.invalidate(playbackControllerProvider);
    session.signInAs('user-b');

    expect(container.read(playbackControllerProvider).playbackId, 0);
    play(_track(const Duration(seconds: 40), id: 'track-b'));
    tickSeconds(1, 25);
    finish();

    expect(listens, hasLength(1), reason: 'solo la de B');
    expect(listens.single.trackId, 'track-b');
    expect(listens.single.clientListenId, isNot('id-1'));
  });

  test('una pista de la cola manual suena con contexto other', () {
    final Track first = _track(const Duration(seconds: 40));
    const Track manual = Track(
      id: 'track-2',
      title: 'Manual',
      artistId: 'artist-1',
      artistName: 'Artist',
      albumId: 'album-1',
      albumName: 'Album',
      duration: Duration(seconds: 40),
      artworkId: 'track-2',
      trackNumber: 2,
      isExplicit: false,
      variantKey: 'lossless',
      assetId: 'asset-2',
    );
    final QueueController queue = container.read(
      queueControllerProvider.notifier,
    );
    queue.setQueue(<String>[first.id], tracksByTrackId: {first.id: first});
    queue.addToQueue(manual.id, track: manual);
    play(first, context: const PlaybackContext.album('al-1'));

    engine.enginePosition = Duration.zero;
    controller().next();
    tickSeconds(1, 25);
    finish();

    expect(
      container.read(playbackControllerProvider).playbackContext,
      PlaybackContext.other,
    );
    expect(listens.single.trackId, 'track-2');
    expect(listens.single.context, PlaybackContext.other);
  });

  test('la ultima pista termina sola sin siguiente: emite una vez', () {
    play(_track(const Duration(seconds: 40)));
    tickSeconds(1, 25);
    expect(listens, isEmpty);

    engine.completeTrack();

    expect(listens, hasLength(1));
    expect(listens.single.trackId, 'track-1');
    expect(listens.single.playedMs, 20000);
    finish();
    expect(listens, hasLength(1), reason: 'no se emite dos veces');
  });

  test('el mock de M0 no emite', () {
    play(_track(const Duration(seconds: 40), assetId: null));
    // Reloj simulado de M0: cada tick suma 1 s.
    for (int s = 1; s <= 25; s++) {
      pendingTicks.removeLast()();
    }

    expect(listens, isEmpty);
  });
}
