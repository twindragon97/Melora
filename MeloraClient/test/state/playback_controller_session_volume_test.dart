/// Windows (ADR-0026): el volumen y el silencio de la app son los de la sesión
/// de audio del sistema (la fila del mezclador), con el reproductor fijo al
/// 100 %, y el cambio hecho en el mezclador llega al deslizador. Las pruebas
/// usan un doble de [SessionVolume]; el efecto real sobre el mezclador de
/// Windows no se puede probar aquí. Donde no hay sesión (Android...), el
/// volumen va al reproductor: lo cubre `playback_controller_volume_real_engine_test.dart`.
library;

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/media_tickets_repository.dart';
import 'package:melora_client/data/api/media_tickets_responses.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/playback/audio_engine.dart';
import 'package:melora_client/playback/real_audio_playback.dart';
import 'package:melora_client/playback/session_volume.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';
import 'package:melora_client/state/session_controller.dart';

class _FakeSession implements SessionVolume {
  bool exists = true;
  double volume = 1.0;
  bool muted = false;
  int reads = 0;
  int relocations = 0;
  final List<double> applied = <double>[];

  @override
  SessionVolumeSnapshot? read() {
    reads++;
    return exists ? SessionVolumeSnapshot(volume: volume, muted: muted) : null;
  }

  @override
  bool apply({required double volume, required bool muted}) {
    if (!exists) {
      return false;
    }
    applied.add(volume);
    this.volume = volume;
    this.muted = muted;
    return true;
  }

  @override
  bool relocate() {
    relocations++;
    return false;
  }

  @override
  void dispose() {}
}

class _FakeAudioEngine implements AudioEngine {
  final List<double> playerVolumes = <double>[];

  @override
  bool playing = true;

  @override
  Duration position = Duration.zero;

  @override
  void setOnTrackEnded(void Function() onTrackEnded) {}

  @override
  Future<void> setVolume(double volume) async => playerVolumes.add(volume);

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

const Track _track = Track(
  id: 'track-session',
  title: 'Session',
  artistId: 'artist-session',
  artistName: 'Artist Session',
  albumId: 'album-session',
  albumName: 'Album Session',
  duration: Duration(minutes: 3),
  artworkId: 'track-session',
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'lossless',
  assetId: 'asset-session',
);

/// Un poco más que el sondeo de 500 ms.
Future<void> _waitOnePoll() =>
    Future<void>.delayed(const Duration(milliseconds: 700));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late _FakeSession session;
  late _FakeAudioEngine engine;
  late ProviderContainer container;
  late PlaybackController controller;

  PlaybackSessionState state() => container.read(playbackControllerProvider);

  setUp(() {
    session = _FakeSession();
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
        sessionVolumeProvider.overrideWithValue(session),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
      ],
    );
    addTearDown(container.dispose);
    addTearDown(realPlayback.dispose);
    controller = container.read(playbackControllerProvider.notifier);
  });

  Future<void> play() async {
    controller.playTrack(_track.id, track: _track);
    controller.startRealAudioIfAvailable(_track);
    await pumpEventQueue();
  }

  test('con sesión del sistema, volumen y silencio van a la sesión y el '
      'reproductor no se toca', () async {
    await play();

    controller.setVolume(0.3);
    expect(session.volume, 0.3);
    expect(session.muted, isFalse);

    controller.toggleMute();
    expect(session.muted, isTrue);
    expect(session.volume, 0.3);

    controller.toggleMute();
    expect(session.muted, isFalse);

    // El reproductor se queda a su volumen por defecto (100 %).
    expect(engine.playerVolumes.where((double v) => v != 1.0), isEmpty);
  });

  test('si la sesión aún no existe, el volumen elegido se aplica cuando '
      'aparece', () async {
    session.exists = false;
    await play();

    controller.setVolume(0.4);
    expect(session.volume, 1.0); // nada aplicado todavía

    session.exists = true;
    await _waitOnePoll();

    expect(session.volume, 0.4);
  });

  test('un cambio hecho en el mezclador llega al deslizador', () async {
    await play();
    await _waitOnePoll();

    session.volume = 0.2;
    await _waitOnePoll();
    expect(state().volume, closeTo(0.2, 0.001));

    session.muted = true;
    await _waitOnePoll();
    expect(state().muted, isTrue);
  });

  test('sin haber tocado el volumen, la app adopta el que Windows ya tiene '
      'para ella', () async {
    session.volume = 0.65;

    await play();

    expect(state().volume, closeTo(0.65, 0.001));
    expect(session.volume, 0.65);
  });

  test('con la ventana oculta no se sondea, y al volver se retoma', () async {
    WidgetsBinding.instance.handleAppLifecycleStateChanged(
      AppLifecycleState.hidden,
    );
    addTearDown(
      () => WidgetsBinding.instance.handleAppLifecycleStateChanged(
        AppLifecycleState.resumed,
      ),
    );
    await play();
    await _waitOnePoll();
    expect(session.reads, 0);

    WidgetsBinding.instance.handleAppLifecycleStateChanged(
      AppLifecycleState.resumed,
    );
    await _waitOnePoll();
    expect(session.reads, greaterThan(0));
  });

  test('si la ventana se oculta con el sondeo en marcha, se para', () async {
    await play();
    await _waitOnePoll();
    expect(session.reads, greaterThan(0));

    WidgetsBinding.instance.handleAppLifecycleStateChanged(
      AppLifecycleState.hidden,
    );
    addTearDown(
      () => WidgetsBinding.instance.handleAppLifecycleStateChanged(
        AppLifecycleState.resumed,
      ),
    );
    final int readsWhenHidden = session.reads;
    await _waitOnePoll();

    expect(session.reads, readsWhenHidden);
  });

  test('al empezar una pista real se vuelve a buscar la sesión', () async {
    await play();

    expect(session.relocations, greaterThan(0));
  });

  test('tras invalidar el provider (cierre de sesión) no se impone el 1.0 '
      'inicial sobre el volumen de Windows', () async {
    await play();
    controller.setVolume(0.3);
    expect(session.volume, 0.3);
    session.applied.clear();

    container.invalidate(playbackControllerProvider);
    controller = container.read(playbackControllerProvider.notifier);
    await play();
    await _waitOnePoll();

    expect(session.applied, isEmpty);
    expect(session.volume, 0.3);
    expect(state().volume, closeTo(0.3, 0.001));
  });

  test(
    'tras invalidar el provider, la ventana oculta sigue sin sondear',
    () async {
      await play();
      container.invalidate(playbackControllerProvider);
      controller = container.read(playbackControllerProvider.notifier);
      WidgetsBinding.instance.handleAppLifecycleStateChanged(
        AppLifecycleState.hidden,
      );
      addTearDown(
        () => WidgetsBinding.instance.handleAppLifecycleStateChanged(
          AppLifecycleState.resumed,
        ),
      );
      session.reads = 0;

      await play();
      await _waitOnePoll();

      expect(session.reads, 0);
    },
  );
}
