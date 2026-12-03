import 'dart:async';
import 'dart:io';

import 'package:audio_service/audio_service.dart' hide PlaybackState;
import 'package:audio_service/audio_service.dart' as audio show PlaybackState;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/playback/media_session/media_session_bridge.dart';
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
    toggleLike: () => log.add('like'),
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
      await handler.customAction('like');
      expect(calls.log, <String>[
        'play',
        'pause',
        'next',
        'previous',
        'seek:5',
        'stop',
        'like',
      ]);
    });

    test('una acción personalizada desconocida no hace nada', () async {
      await handler.customAction('otra');
      expect(calls.log, isEmpty);
    });

    test('sin pista, play/skip/seek/like son no-op', () async {
      calls.hasTrack = false;
      await handler.play();
      await handler.pause();
      await handler.skipToNext();
      await handler.skipToPrevious();
      await handler.seek(Duration.zero);
      await handler.customAction('like');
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
      await handler.customAction('like');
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
    late List<String> likes;
    late MediaSessionBridge bridge;

    setUp(() {
      handler = MeloraAudioHandler();
      clock = DateTime(2026, 1, 1);
      items = <MediaItem?>[];
      states = <audio.PlaybackState>[];
      likes = <String>[];
      resolver = (Track _) async => null;
      handler.mediaItem.skip(1).listen(items.add);
      handler.playbackState.skip(1).listen(states.add);
      bridge = MediaSessionBridge(
        handler: handler,
        resolveArtwork: (Track t) => resolver(t),
        artworkCacheRoot: () => _cacheRoot,
        writeLike: (String id, {required bool like}) =>
            likes.add('${like ? 'like' : 'unlike'}:$id'),
        now: () => clock,
      );
    });

    Future<void> settle() => Future<void>.delayed(Duration.zero);

    test(
      'artUri: sólo file:// dentro de la caché, nunca http ni UNC',
      () async {
        final Track track = _track('t1');
        final List<Uri> attempts = <Uri>[
          Uri.parse('https://srv/artwork/x?ticket=abc'),
          Uri.parse('file://host/share/x.jpg'),
          Uri.file('/etc/passwd'),
          Uri.parse('file:///data/cache/artwork/../secret'),
        ];
        for (final Uri attempt in attempts) {
          resolver = (Track _) async => attempt;
          bridge.update(_session(null), canLike: false, liked: false);
          bridge.update(_session(track), canLike: false, liked: false);
          await settle();
        }
        expect(items.whereType<MediaItem>(), isNotEmpty);
        expect(
          items.whereType<MediaItem>().every((MediaItem i) => i.artUri == null),
          isTrue,
        );

        bridge.update(_session(null), canLike: false, liked: false);
        resolver = (Track _) async => Uri.file('$_cacheRoot/abc-large');
        bridge.update(_session(track), canLike: false, liked: false);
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
        bridge.update(_session(_track('t1')), canLike: false, liked: false);
        bridge.update(_session(_track('t2')), canLike: false, liked: false);
        slow.complete(Uri.file('$_cacheRoot/old-large'));
        await settle();
        expect(
          items.whereType<MediaItem>().every((MediaItem i) => i.artUri == null),
          isTrue,
        );
        expect(items.whereType<MediaItem>().last.id, 't2');
      },
    );

    test('playbackState no se republica en cada tick', () async {
      final Track track = _track('t1');
      bridge.update(_session(track), canLike: false, liked: false);
      await settle();
      expect(states, hasLength(1));

      for (int second = 1; second <= 5; second++) {
        clock = clock.add(const Duration(seconds: 1));
        bridge.update(
          _session(track, position: Duration(seconds: second)),
          canLike: false,
          liked: false,
        );
      }
      await settle();
      expect(states, hasLength(1), reason: 'sólo ticks: nada nuevo');

      bridge.update(
        _session(
          track,
          state: PlaybackState.paused,
          position: const Duration(seconds: 5),
        ),
        canLike: false,
        liked: false,
      );
      await settle();
      expect(states, hasLength(2), reason: 'cambió playing');
      expect(states.last.playing, isFalse);

      bridge.update(
        _session(track, position: const Duration(seconds: 90)),
        canLike: false,
        liked: false,
      );
      await settle();
      expect(states, hasLength(3), reason: 'salto > 2 s');

      bridge.update(_session(_track('t2')), canLike: false, liked: false);
      await settle();
      expect(states, hasLength(4), reason: 'cambió la pista');
    });

    test('sin pista se vacía la sesión', () async {
      bridge.update(_session(_track('t1')), canLike: false, liked: false);
      bridge.update(_session(null), canLike: false, liked: false);
      await settle();
      expect(items.last, isNull);
      expect(states.last.processingState, AudioProcessingState.idle);
    });

    test(
      'corazón: no con pista externa ni sin permiso; sigue a liked',
      () async {
        final Track track = _track('t1');
        bridge.update(_session(track), canLike: false, liked: false);
        await settle();
        expect(states.last.controls, hasLength(3));

        bridge.update(
          _session(_track('ext', variantKey: '')),
          canLike: true,
          liked: false,
        );
        await settle();
        expect(states.last.controls, hasLength(3));

        bridge.update(_session(track), canLike: true, liked: false);
        await settle();
        expect(states.last.controls, hasLength(4));
        expect(
          states.last.controls.last.customAction?.name,
          likeCustomActionName,
        );
        final String emptyIcon = states.last.controls.last.androidIcon;

        bridge.update(_session(track), canLike: true, liked: true);
        await settle();
        expect(states.last.controls.last.androidIcon, isNot(emptyIcon));
      },
    );

    test('toggleLike escribe lo contrario del estado y respeta permisos', () {
      final Track track = _track('t1');
      bridge.toggleLike();
      expect(likes, isEmpty, reason: 'sin pista');

      bridge.update(_session(track), canLike: false, liked: false);
      bridge.toggleLike();
      expect(likes, isEmpty, reason: 'sin permiso');

      bridge.update(_session(track), canLike: true, liked: false);
      bridge.toggleLike();
      bridge.update(_session(track), canLike: true, liked: true);
      bridge.toggleLike();
      expect(likes, <String>['like:t1', 'unlike:t1']);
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
