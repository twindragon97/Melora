/// Defecto observado en el emulador: con una pista sonando por 1:12 se cae
/// la API y se toca otra pista que nunca llegó a sonar; el reproductor se
/// queda en la pista nueva con "1:12", la posición de la anterior.
///
/// Vive en la costura entre `PlaybackController._onTick` (copia
/// `RealAudioPlayback.position` al estado) y `RealAudioPlayback.position`
/// (durante la carga de la pista nueva el motor sigue con la fuente vieja y
/// responde con su posición). Por eso se usa el `RealAudioPlayback` real con
/// un motor falso, no el doble simplificado de `playback_controller_test.dart`.
library;

import 'dart:async';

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

/// Resuelve los tickets de [pendingAssetId] solo cuando el test lo decide;
/// el resto resuelve al instante.
class _GatedTicketsRepository implements MediaTicketsRepository {
  _GatedTicketsRepository(this.pendingAssetId);

  final String pendingAssetId;
  final Completer<void> gate = Completer<void>();
  bool failPending = false;

  @override
  Future<MediaTicketsResult> requestAudioTicket({
    required String baseUrl,
    required String assetId,
    String profile = kDefaultAudioTicketProfile,
  }) async {
    if (assetId == pendingAssetId) {
      await gate.future;
      if (failPending) {
        return MediaTicketsSuccess(
          MediaTicketsResponse(
            tickets: const <MediaTicketResponse>[],
            unavailableAssetIds: <String>[assetId],
          ),
        );
      }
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

class _ManualScheduler {
  void Function()? _pending;

  void schedule(Duration delay, void Function() onElapsed) {
    _pending = onElapsed;
  }

  Future<void> elapse() async {
    final void Function()? callback = _pending;
    _pending = null;
    callback?.call();
    await pumpEventQueue();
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
  test('si la pista nueva falla al cargar, el estado no se queda con la '
      'posición de la pista anterior', () async {
    final Track trackA = _track('a');
    final Track trackB = _track('b');
    final _FakeAudioEngine engine = _FakeAudioEngine();
    final _GatedTicketsRepository tickets = _GatedTicketsRepository(
      trackB.assetId!,
    );
    final _ManualScheduler watchdogScheduler = _ManualScheduler();
    final _ManualScheduler tickScheduler = _ManualScheduler();
    final RealAudioPlayback realPlayback = RealAudioPlayback(
      engine: engine,
      ticketsRepository: tickets,
      onPlaybackFailed: () {},
      scheduler: watchdogScheduler.schedule,
      clock: DateTime.now,
    );
    final ProviderContainer container = ProviderContainer(
      overrides: [
        realAudioPlaybackProvider.overrideWithValue(realPlayback),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
        playbackSchedulerProvider.overrideWithValue(tickScheduler.schedule),
      ],
    );
    addTearDown(container.dispose);
    addTearDown(realPlayback.dispose);

    final PlaybackController controller = container.read(
      playbackControllerProvider.notifier,
    );
    PlaybackSessionState state() => container.read(playbackControllerProvider);

    // 1. A suena y el motor va por 1:12; el tick lo lee (correcto: A está).
    controller.playTrack(trackA.id, track: trackA);
    controller.startRealAudioIfAvailable(trackA);
    await pumpEventQueue();
    engine.position = const Duration(seconds: 72);
    await tickScheduler.elapse();
    expect(state().position, const Duration(seconds: 72));

    // 2. B con el ticket pendiente. El motor sigue con la fuente de A.
    controller.playTrack(trackB.id, track: trackB);
    controller.startRealAudioIfAvailable(trackB);
    await pumpEventQueue();

    // 3-4. Un tick durante la ventana de carga no debe leer los 72 s de A.
    await tickScheduler.elapse();
    expect(state().currentTrackId, trackB.id);
    expect(state().position, Duration.zero);

    // 5-6. El ticket de B falla: la posición sigue en cero.
    tickets.failPending = true;
    tickets.gate.complete();
    await pumpEventQueue();
    expect(state().currentTrackId, trackB.id);
    expect(state().position, Duration.zero);
  });
}
