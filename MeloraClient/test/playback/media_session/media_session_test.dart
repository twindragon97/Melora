import 'dart:async';
import 'dart:io';

import 'package:audio_service/audio_service.dart' hide PlaybackState;
import 'package:audio_service/audio_service.dart' as audio show PlaybackState;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/playback/media_session/media_session_bridge.dart';
import 'package:melora_client/playback/media_session/media_session_init.dart';
import 'package:melora_client/playback/media_session/melora_audio_handler.dart';
import 'package:melora_client/state/playback_controller.dart';

const String _cacheRoot = '/data/cache/artwork';

Track _track(String id, {String variantKey = 'v1'}) => Track(
  id: id,
  title: 'Title $id',
  artistId: 'a',
  artistName: 'Artist',
  albumId: null,
  albumName: null,
  duration: const Duration(minutes: 3),
  artworkId: null,
  trackNumber: 1,
  isExplicit: false,
  variantKey: variantKey,
);

PlaybackSessionState _session(
  Track? track, {
  PlaybackState state = PlaybackState.playing,
  Duration position = Duration.zero,
  Duration duration = const Duration(minutes: 3),
}) => PlaybackSessionState(
  currentTrackId: track?.id,
  track: track,
  playbackState: state,
  position: position,
  duration: duration,
  shuffle: false,
  repeat: RepeatMode.off,
  volume: 1,
  muted: false,
);

class _Calls {
  final List<String> log = <String>[];
  bool hasTrack = true;

  MediaSessionTargets targets() => MediaSessionTargets(
    hasTrack: () => hasTrack,
    play: () => log.add('play'),
    pause: () => log.add('pause'),
    skipToNext: () => log.add('next'),
    skipToPrevious: () => log.add('previous'),
    seek: (Duration p) => log.add('seek:${p.inSeconds}'),
    stop: () => log.add('stop'),
  );
}

void main() {
  group('MeloraAudioHandler', () {
    late MeloraAudioHandler handler;
    late _Calls calls;

    setUp(() {
      handler = MeloraAudioHandler();
      calls = _Calls();
      handler.attach(calls.targets());
    });

    test('onTaskRemoved sonando no para; en pausa o parado, para', () async {
      handler.playbackState.add(audio.PlaybackState(playing: true));
      await handler.onTaskRemoved();
      expect(calls.log, isEmpty);

      handler.playbackState.add(audio.PlaybackState(playing: false));
      await handler.onTaskRemoved();
      expect(calls.log, <String>['stop']);
    });

    test('cada callback llama sólo a su destino', () async {
      await handler.play();
      await handler.pause();
      await handler.skipToNext();
      await handler.skipToPrevious();
      await handler.seek(const Duration(seconds: 5));
      await handler.stop();
      expect(calls.log, <String>[
        'play',
        'pause',
        'next',
        'previous',
        'seek:5',
        'stop',
      ]);
    });

    test('ninguna acción personalizada (ni like) llama ni escribe', () async {
      handler.playbackState.add(audio.PlaybackState(playing: true));
      final audio.PlaybackState before = handler.playbackState.value;
      for (final String name in <String>['like', 'unlike', 'otra']) {
        expect(await handler.customAction(name), isNull);
        expect(
          await handler.customAction(name, <String, dynamic>{'id': 't1'}),
          isNull,
        );
      }
      expect(calls.log, isEmpty);
      expect(handler.playbackState.value, same(before));
      expect(handler.mediaItem.value, isNull);
    });

    test('sin pista, play/skip/seek son no-op', () async {
      calls.hasTrack = false;
      await handler.play();
      await handler.pause();
      await handler.skipToNext();
      await handler.skipToPrevious();
      await handler.seek(Duration.zero);
      expect(calls.log, isEmpty);
    });

    test('tras detach o tearDown todo callback es inerte', () async {
      handler.detach();
      await handler.play();
      await handler.stop();
      expect(calls.log, isEmpty);

      handler.attach(calls.targets());
      handler.tearDown();
      await handler.pause();
      await handler.skipToNext();
      await handler.stop();
      expect(calls.log, isEmpty);
      expect(handler.mediaItem.value, isNull);
      expect(
        handler.playbackState.value.processingState,
        AudioProcessingState.idle,
      );
    });

    test('seek se acota a [0, duración] (auditoría C)', () async {
      handler.mediaItem.add(
        const MediaItem(id: 'x', title: 't', duration: Duration(seconds: 100)),
      );
      await handler.seek(const Duration(seconds: -5));
      await handler.seek(const Duration(seconds: 500));
      await handler.seek(const Duration(seconds: 40));
      expect(calls.log, <String>['seek:0', 'seek:100', 'seek:40']);
    });
  });

  group('MediaSessionBridge', () {
    late MeloraAudioHandler handler;
    late DateTime clock;
    late List<MediaItem?> items;
    late List<audio.PlaybackState> states;
    late Future<Uri?> Function(Track) resolver;
    late MediaSessionBridge bridge;

    setUp(() {
      handler = MeloraAudioHandler()..attach(_Calls().targets());
      clock = DateTime(2026, 1, 1);
      items = <MediaItem?>[];
      states = <audio.PlaybackState>[];
      resolver = (Track _) async => null;
      handler.mediaItem.skip(1).listen(items.add);
      handler.playbackState.skip(1).listen(states.add);
      bridge = MediaSessionBridge(
        handler: handler,
        resolveArtwork: (Track t) => resolver(t),
        artworkCacheRoot: () => _cacheRoot,
        now: () => clock,
      );
    });

    Future<void> settle() => Future<void>.delayed(Duration.zero);

    test(
      'artUri: sólo file:// dentro del prefijo de la caché, nunca http ni UNC',
      () async {
        final Track track = _track('t1');
        final List<Uri> attempts = <Uri>[
          Uri.parse('https://srv/artwork/x?ticket=abc'),
          Uri.parse('file://host/share/x.jpg'),
          Uri.file('/etc/passwd'),
          // Uri normaliza el `..`: queda /data/cache/secret, fuera del prefijo.
          Uri.parse('file:///data/cache/artwork/../secret'),
        ];
        for (final Uri attempt in attempts) {
          resolver = (Track _) async => attempt;
          bridge.update(_session(null));
          bridge.update(_session(track));
          await settle();
        }
        expect(items.whereType<MediaItem>(), isNotEmpty);
        expect(
          items.whereType<MediaItem>().every((MediaItem i) => i.artUri == null),
          isTrue,
        );

        bridge.update(_session(null));
        resolver = (Track _) async => Uri.file('$_cacheRoot/abc-large');
        bridge.update(_session(track));
        await settle();
        final MediaItem last = items.whereType<MediaItem>().last;
        expect(last.artUri, Uri.file('$_cacheRoot/abc-large'));
        expect(last.artUri!.scheme, 'file');
        expect(last.extras, isNull);
      },
    );

    test(
      'al cambiar de pista durante la carga no se publica la vieja',
      () async {
        final Completer<Uri?> slow = Completer<Uri?>();
        resolver = (Track t) =>
            t.id == 't1' ? slow.future : Future<Uri?>.value(null);
        bridge.update(_session(_track('t1')));
        bridge.update(_session(_track('t2')));
        slow.complete(Uri.file('$_cacheRoot/old-large'));
        await settle();
        expect(
          items.whereType<MediaItem>().every((MediaItem i) => i.artUri == null),
          isTrue,
        );
        expect(items.whereType<MediaItem>().last.id, 't2');
      },
    );

    test('carátula en vuelo al desmontar: no se publica nada', () async {
      final Completer<Uri?> slow = Completer<Uri?>();
      resolver = (Track _) => slow.future;
      bridge.update(_session(_track('t1')));
      await settle();
      handler.tearDown();
      await settle();
      final int itemsAfterTearDown = items.length;
      final int statesAfterTearDown = states.length;

      slow.complete(Uri.file('$_cacheRoot/late-large'));
      await settle();

      expect(items, hasLength(itemsAfterTearDown));
      expect(states, hasLength(statesAfterTearDown));
      expect(handler.mediaItem.value, isNull);
    });

    test('tearDown deja el estado en idle y sin reproducir (H2)', () async {
      bridge.update(_session(_track('t1')));
      await settle();
      expect(handler.playbackState.value.playing, isTrue);

      handler.tearDown();

      // El vaciado nativo de audio_service depende de esta transición: su
      // `mediaItem.add(null)` no llega al lado nativo.
      expect(
        handler.playbackState.value.processingState,
        AudioProcessingState.idle,
      );
      expect(handler.playbackState.value.playing, isFalse);
    });

    test('playbackState no se republica en cada tick', () async {
      final Track track = _track('t1');
      bridge.update(_session(track));
      await settle();
      expect(states, hasLength(1));

      for (int second = 1; second <= 5; second++) {
        clock = clock.add(const Duration(seconds: 1));
        bridge.update(_session(track, position: Duration(seconds: second)));
      }
      await settle();
      expect(states, hasLength(1), reason: 'sólo ticks: nada nuevo');

      // Mismo estado (sonando) y mismo reloj: lo único que cambia es el salto.
      bridge.update(_session(track, position: const Duration(seconds: 90)));
      await settle();
      expect(states, hasLength(2), reason: 'salto > 2 s');
      expect(states.last.playing, isTrue);

      bridge.update(
        _session(
          track,
          state: PlaybackState.paused,
          position: const Duration(seconds: 90),
        ),
      );
      await settle();
      expect(states, hasLength(3), reason: 'cambió playing');
      expect(states.last.playing, isFalse);

      bridge.update(_session(_track('t2')));
      await settle();
      expect(states, hasLength(4), reason: 'cambió la pista');
    });

    test('sin pista se vacía la sesión', () async {
      bridge.update(_session(_track('t1')));
      bridge.update(_session(null));
      await settle();
      expect(items.last, isNull);
      expect(states.last.processingState, AudioProcessingState.idle);
    });

    test('controles: anterior, play/pausa, siguiente y barra; sin corazón', () async {
      bridge.update(_session(_track('t1')));
      await settle();
      expect(states.last.controls, hasLength(3));
      expect(
        states.last.controls.map((MediaControl c) => c.customAction),
        everyElement(isNull),
      );
      expect(states.last.systemActions, contains(MediaAction.seek));
    });
  });

  group('initializeMediaSession', () {
    test('si la parte nativa no contesta, usa un handler sin plugin', () async {
      final Completer<MeloraAudioHandler> never =
          Completer<MeloraAudioHandler>();
      final MeloraAudioHandler handler = await initializeMediaSession(
        init: () => never.future,
        timeout: const Duration(milliseconds: 10),
      );
      expect(handler.isAttached, isFalse);
      // Una finalización tardía no cambia nada.
      final MeloraAudioHandler lateHandler = MeloraAudioHandler();
      never.complete(lateHandler);
      await Future<void>.delayed(Duration.zero);
      expect(handler, isNot(same(lateHandler)));
    });

    test('si lanza, usa un handler sin plugin', () async {
      final MeloraAudioHandler handler = await initializeMediaSession(
        init: () => Future<MeloraAudioHandler>.error(StateError('sin plugin')),
      );
      expect(handler.isAttached, isFalse);
      // El fallback es un handler nuevo y funcional, no el de la init fallida.
      expect(handler.mediaItem.value, isNull);
      expect(
        handler.playbackState.value.processingState,
        AudioProcessingState.idle,
      );
    });

    test('si contesta a tiempo, devuelve el suyo', () async {
      final MeloraAudioHandler expected = MeloraAudioHandler();
      final MeloraAudioHandler handler = await initializeMediaSession(
        init: () async => expected,
      );
      expect(handler, same(expected));
    });
  });

  test('handler y puente no leen el motor de audio', () {
    for (final String path in <String>[
      'lib/playback/media_session/melora_audio_handler.dart',
      'lib/playback/media_session/media_session_bridge.dart',
      'lib/playback/media_session/media_session_providers.dart',
    ]) {
      final String source = File(path).readAsStringSync();
      expect(source, isNot(contains('audioEngineProvider')), reason: path);
      expect(
        source,
        isNot(contains('realAudioPlaybackProvider')),
        reason: path,
      );
    }
  });
}
