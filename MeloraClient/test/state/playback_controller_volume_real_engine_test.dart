/// El volumen y el silencio de `PlaybackController` llegan al motor de audio
/// (defecto del dueño, Windows: el deslizador de volumen no hacía nada).
/// Conecta el `RealAudioPlayback` real a un `AudioEngine` falso, como las
/// demás pruebas `*_real_engine_test.dart`.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/media_tickets_repository.dart';
import 'package:melora_client/data/api/media_tickets_responses.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/playback/audio_engine.dart';
import 'package:melora_client/playback/real_audio_playback.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';
import 'package:melora_client/state/session_controller.dart';

/// Registra en un solo orden las cargas y los volúmenes, para comprobar que
/// el volumen se reaplica después de cada `load`.
class _FakeAudioEngine implements AudioEngine {
  final List<String> events = <String>[];

  @override
  bool playing = true;

  @override
  Duration position = Duration.zero;

  @override
  void setOnTrackEnded(void Function() onTrackEnded) {}

  @override
  Future<void> load(String url) async => events.add('load:$url');

  @override
  Future<void> setVolume(double volume) async => events.add('volume:$volume');

  @override
  Future<void> play() async {}

  @override
  Future<void> pause() async {}

  @override
  Future<void> seek(Duration position) async {}

  @override
  Future<void> dispose() async {}
}

class _FakeTicketsRepository implements MediaTicketsRepository {
  @override
  Future<MediaTicketsResult> requestAudioTicket({
    required String baseUrl,
    required String assetId,
    String profile = kDefaultAudioTicketProfile,
  }) async {
    return MediaTicketsSuccess(
      MediaTicketsResponse(
        tickets: <MediaTicketResponse>[
          MediaTicketResponse(
            assetId: assetId,
            profile: profile,
            ticket: 'ticket-$assetId',
            url: 'http://stream.test/$assetId',
            expiresAt: '2030-01-01T00:00:00Z',
          ),
        ],
        unavailableAssetIds: const <String>[],
      ),
    );
  }
}

class _SessionWithServer extends SessionController {
  @override
  SessionState build() {
    return const SessionState.initial().copyWith(
      server: const ServerInfo(
        serverName: 'Melora',
        url: 'http://melora.test',
        productId: 'melora',
        apiVersion: 'v1',
        minimumClientVersion: '1.0.0',
        authenticationRequired: true,
        serverVersion: '1.4.0',
        serverFeatures: <String>[],
      ),
    );
  }
}

Track _track(String name) => Track(
  id: 'track-$name',
  title: name,
  artistId: 'artist-volume',
  artistName: 'Artist Volume',
  albumId: 'album-volume',
  albumName: 'Album Volume',
  duration: const Duration(minutes: 3),
  artworkId: 'track-$name',
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'lossless',
  assetId: 'asset-$name',
);

void main() {
  late _FakeAudioEngine engine;
  late ProviderContainer container;
  late PlaybackController controller;

  setUp(() {
    engine = _FakeAudioEngine();
    final RealAudioPlayback realPlayback = RealAudioPlayback(
      engine: engine,
      ticketsRepository: _FakeTicketsRepository(),
      onPlaybackFailed: () {},
      scheduler: (Duration delay, void Function() onElapsed) {},
    );
    container = ProviderContainer(
      overrides: [
        realAudioPlaybackProvider.overrideWithValue(realPlayback),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
      ],
    );
    addTearDown(container.dispose);
    addTearDown(realPlayback.dispose);
    controller = container.read(playbackControllerProvider.notifier);
  });

  Future<void> play(Track track) async {
    controller.playTrack(track.id, track: track);
    controller.startRealAudioIfAvailable(track);
    await pumpEventQueue();
  }

  test(
    'setVolume llega al motor y el silencio lo pone a 0 y lo restaura',
    () async {
      await play(_track('a'));
      engine.events.clear();

      controller.setVolume(0.3);
      expect(engine.events, <String>['volume:0.3']);

      controller.toggleMute();
      expect(engine.events.last, 'volume:0.0');

      controller.toggleMute();
      expect(engine.events.last, 'volume:0.3');
    },
  );

  test('mover el volumen con el silencio activo no lo desactiva', () async {
    await play(_track('a'));
    controller.toggleMute();
    engine.events.clear();

    controller.setVolume(0.6);

    expect(engine.events, <String>['volume:0.0']);
    expect(container.read(playbackControllerProvider).volume, 0.6);
  });

  test('el volumen elegido antes de la primera pista real se aplica al '
      'empezarla', () async {
    controller.setVolume(0.4);
    expect(engine.events, isEmpty);

    await play(_track('a'));

    expect(engine.events.contains('volume:0.4'), isTrue);
    expect(
      engine.events.lastIndexOf('volume:0.4'),
      greaterThan(engine.events.indexOf('load:http://stream.test/asset-a')),
    );
  });

  test('el volumen se reaplica tras cargar una pista nueva', () async {
    await play(_track('a'));
    controller.setVolume(0.25);
    engine.events.clear();

    await play(_track('b'));

    final int loadIndex = engine.events.indexOf(
      'load:http://stream.test/asset-b',
    );
    expect(loadIndex, isNonNegative);
    expect(engine.events.sublist(loadIndex + 1), contains('volume:0.25'));
  });
}
