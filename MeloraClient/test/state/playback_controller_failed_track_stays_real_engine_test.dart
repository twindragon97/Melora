/// D-140: cuando una pista falla y hay otra después en la cola, el
/// reproductor se queda en ella y la reintenta, también con repetir apagado.
///
/// Prueba de costura (`RealAudioPlayback` real + motor falso + tickets
/// falsos), con el patrón de
/// `playback_controller_stale_position_real_engine_test.dart`: el doble
/// simplificado de `playback_controller_test.dart` no ejercita la ruta real
/// ticket rechazado -> `onPlaybackFailed` -> `_handleRealPlaybackFailed`.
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
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';
import 'package:melora_client/state/session_controller.dart';

class _FakeAudioEngine implements AudioEngine {
  final List<double> volumes = <double>[];

  @override
  Future<void> setVolume(double volume) async {
    volumes.add(volume);
  }

  @override
  bool playing = true;

  @override
  Duration position = Duration.zero;

  @override
  void setOnTrackEnded(void Function() onTrackEnded) {}

  @override
  Future<void> load(String url) async {}

  @override
  Future<void> play() async {}

  @override
  Future<void> pause() async {}

  @override
  Future<void> seek(Duration position) async {}

  @override
  Future<void> dispose() async {}
}

/// Rechaza (sin ticket) los assets de [rejectedAssetIds] y apunta el orden
/// de todas las peticiones.
class _RejectingTicketsRepository implements MediaTicketsRepository {
  _RejectingTicketsRepository(this.rejectedAssetIds);

  final Set<String> rejectedAssetIds;
  final List<String> requestedAssetIds = <String>[];

  @override
  Future<MediaTicketsResult> requestAudioTicket({
    required String baseUrl,
    required String assetId,
    String profile = kDefaultAudioTicketProfile,
  }) async {
    requestedAssetIds.add(assetId);
    if (rejectedAssetIds.contains(assetId)) {
      return MediaTicketsSuccess(
        MediaTicketsResponse(
          tickets: const <MediaTicketResponse>[],
          unavailableAssetIds: <String>[assetId],
        ),
      );
    }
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

Track _track(String id) => Track(
  id: id,
  title: 'Title $id',
  artistId: 'artist-$id',
  artistName: 'Artist $id',
  albumId: 'album-$id',
  albumName: 'Album $id',
  duration: const Duration(minutes: 3),
  artworkId: id,
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'lossless',
  assetId: 'asset-$id',
);

void main() {
  test('D-140: con repetir apagado, el ticket rechazado de la pista A la '
      'reintenta en vez de saltar a B; al agotar el tope queda en error '
      'sobre A con la cola sin mover', () async {
    final Track trackA = _track('a');
    final Track trackB = _track('b');
    final _RejectingTicketsRepository tickets = _RejectingTicketsRepository(
      <String>{trackA.assetId!},
    );
    final RealAudioPlayback realPlayback = RealAudioPlayback(
      engine: _FakeAudioEngine(),
      ticketsRepository: tickets,
      onPlaybackFailed: () {},
      scheduler: (Duration delay, void Function() onElapsed) {},
      clock: DateTime.now,
    );
    final ProviderContainer container = ProviderContainer(
      overrides: [
        realAudioPlaybackProvider.overrideWithValue(realPlayback),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
        playbackSchedulerProvider.overrideWithValue(
          (Duration delay, void Function() onElapsed) {},
        ),
      ],
    );
    addTearDown(container.dispose);
    addTearDown(realPlayback.dispose);

    final PlaybackController controller = container.read(
      playbackControllerProvider.notifier,
    );
    PlaybackSessionState state() => container.read(playbackControllerProvider);
    int queueIndex() => container.read(queueControllerProvider).currentIndex;

    container
        .read(queueControllerProvider.notifier)
        .setQueue(
          <String>[trackA.id, trackB.id],
          startIndex: 0,
          tracksByTrackId: <String, Track>{
            trackA.id: trackA,
            trackB.id: trackB,
          },
        );
    expect(state().repeat, RepeatMode.off);

    controller.playTrack(trackA.id, track: trackA);
    controller.startRealAudioIfAvailable(trackA);
    await pumpEventQueue();

    // Los tres intentos (tope = 3) piden el asset de A, ninguno el de B.
    expect(
      tickets.requestedAssetIds,
      List<String>.filled(maxConsecutiveRealPlaybackFailures, trackA.assetId!),
    );
    expect(state().playbackState, PlaybackState.error);
    expect(state().currentTrackId, trackA.id);
    expect(queueIndex(), 0);
  });
}
