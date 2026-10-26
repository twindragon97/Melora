// Segunda pieza del arreglo (2026-10-13): el Play grande de álbum/playlist
// era el defecto reportado por el owner -- cambiaba de pista (el panel
// cargaba, el botón pasaba a pausa) sin pedirle nunca al motor que cargara
// el audio, así que el reloj se quedaba en 0:00.
//
// `playList` ya resolvía la `Track` que queda como "now playing" buscándola
// por id en vez de asumir `list.items.first` (necesario con el aleatorio
// activo, que baraja la cola entera -- ver el test de más abajo). Lo único
// que faltaba era pedirle al motor que la cargara.

import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../../support/fake_real_audio_playback.dart';

/// Mismo patrón que `playback_controller_test.dart`: sesión con servidor
/// conectado, sin montar un `SessionController` real (`Dio` + interceptor).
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

TrackListItem _item(Track track) {
  return TrackListItem(
    track: track,
    artwork: Artwork(id: track.artworkId!),
    availability: Availability.available,
    playbackState: PlaybackState.idle,
    duration: track.duration,
    availableActions: const <TrackAction>[TrackAction.play],
  );
}

Track _track({required String id, String? assetId, String title = 'Song'}) {
  return Track(
    id: id,
    title: title,
    artistId: 'artist-x',
    artistName: 'Artist X',
    albumId: 'album-x',
    albumName: 'Album X',
    duration: const Duration(minutes: 3),
    artworkId: id,
    trackNumber: 1,
    isExplicit: false,
    variantKey: 'lossless',
    assetId: assetId,
  );
}

void main() {
  late ProviderContainer container;
  late FakeRealAudioPlayback fakeRealAudio;

  setUp(() {
    fakeRealAudio = FakeRealAudioPlayback();
    container = ProviderContainer(
      overrides: [
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        realAudioPlaybackProvider.overrideWithValue(fakeRealAudio),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
        // Semilla fija: el aleatorio de producción es distinto cada vez.
        shuffleRandomProvider.overrideWithValue(Random(20260916)),
      ],
    );
    addTearDown(container.dispose);
  });

  /// `playList` solo recibe un `WidgetRef`: se captura con un `Consumer`,
  /// mismo patrón que `download_button_wiring_test.dart`.
  Future<WidgetRef> pumpRef(WidgetTester tester) async {
    late WidgetRef pageRef;
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: Consumer(
            builder: (BuildContext context, WidgetRef ref, Widget? _) {
              pageRef = ref;
              return const SizedBox.shrink();
            },
          ),
        ),
      ),
    );
    return pageRef;
  }

  testWidgets(
    'con una pista real primera, pide al motor que cargue ese asset',
    (WidgetTester tester) async {
      final Track real = _track(id: 'srv-track-1', assetId: 'asset-real-1');
      final Track mock = _track(id: 'track-mock-1');
      final TrackList list = TrackList(
        id: 'album-1',
        kind: TrackListKind.album,
        title: 'Album Real',
        items: <TrackListItem>[_item(real), _item(mock)],
        summary: TrackListDownloadSummary.from(<TrackListItem>[
          _item(real),
          _item(mock),
        ]),
      );
      final WidgetRef ref = await pumpRef(tester);

      playList(ref, list);

      expect(fakeRealAudio.calls, contains('play:asset-real-1'));
      expect(
        container.read(queueControllerProvider.notifier).nowPlayingTrackId,
        'srv-track-1',
      );
    },
  );

  testWidgets('con solo pistas mock (sin assetId), no pide nada al motor', (
    WidgetTester tester,
  ) async {
    final Track mockOne = _track(id: 'track-mock-1');
    final Track mockTwo = _track(id: 'track-mock-2');
    final TrackList list = TrackList(
      id: 'album-2',
      kind: TrackListKind.album,
      title: 'Album Mock',
      items: <TrackListItem>[_item(mockOne), _item(mockTwo)],
      summary: TrackListDownloadSummary.from(<TrackListItem>[
        _item(mockOne),
        _item(mockTwo),
      ]),
    );
    final WidgetRef ref = await pumpRef(tester);

    playList(ref, list);

    expect(fakeRealAudio.calls, isEmpty);
  });

  testWidgets(
    'con el aleatorio activo, arranca el audio de la pista que de verdad '
    'queda como actual, no la primera de la lista (semilla fija: con 2 '
    'pistas el barajado las intercambia)',
    (WidgetTester tester) async {
      final Track trackA = _track(id: 'srv-track-a', assetId: 'asset-a');
      final Track trackB = _track(id: 'srv-track-b', assetId: 'asset-b');
      final TrackList list = TrackList(
        id: 'album-3',
        kind: TrackListKind.album,
        title: 'Album Shuffled',
        items: <TrackListItem>[_item(trackA), _item(trackB)],
        summary: TrackListDownloadSummary.from(<TrackListItem>[
          _item(trackA),
          _item(trackB),
        ]),
      );
      final WidgetRef ref = await pumpRef(tester);
      ref.read(playbackControllerProvider.notifier).toggleShuffle();

      playList(ref, list);

      final QueueState queueState = container.read(queueControllerProvider);
      // La semilla fija de `QueueController` intercambia las dos pistas de
      // una cola nueva con el aleatorio ya activo (a diferencia de activar
      // el interruptor a mitad de sesión, una cola nueva se baraja entera:
      // ver el docstring de `QueueController.setQueue`), así que la que
      // queda "now playing" es la segunda de `list.items`, no la primera.
      expect(queueState.trackIds.first, trackB.id);
      expect(
        container.read(queueControllerProvider.notifier).nowPlayingTrackId,
        trackB.id,
      );
      expect(fakeRealAudio.calls, contains('play:asset-b'));
      expect(
        fakeRealAudio.calls.where((String call) => call.startsWith('play:')),
        <String>['play:asset-b'],
      );
    },
  );
}
