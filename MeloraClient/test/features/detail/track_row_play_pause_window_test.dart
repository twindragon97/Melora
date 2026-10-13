// Prioridad 1, revisión M18: el arreglo de `_startRealAudioAndReconcile`
// (commit `29cf460`) cubría encadenar con next()/previous() y el Play grande
// de álbum/playlist, pero `handleTrackAction(TrackAction.play)` -- el camino
// de tocar una fila de pista: álbum, playlist, Home, búsqueda, descargas, y
// en escritorio la fila y su menú contextual -- seguía llamando a
// `playRealAudioForAsset` directamente, sin reconciliar. Pausar dentro de la
// ventana de carga (el ticket aún en vuelo) dejaba la pista sonando entera
// con el botón ya en "pausa".
//
// Mismo patrón que `playback_controller_test.dart` ("pausar durante la
// ventana de carga del encadenado...") y mismo doble con puerta
// (`FakeRealAudioPlayback.playGate`/`isAudiblyPlaying`), pero disparado desde
// `handleTrackAction`, no desde el controlador directamente -- es justo la
// costura que se había olvidado.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/state/downloads_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../../support/fake_real_audio_playback.dart';

/// Mismo patrón que `play_list_starts_real_audio_test.dart`: sesión con
/// servidor conectado, sin montar un `SessionController` real.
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

const Track _realTrack = Track(
  id: 'srv-track-1',
  title: 'Song',
  artistId: 'artist-x',
  artistName: 'Artist X',
  albumId: 'album-x',
  albumName: 'Album X',
  duration: Duration(minutes: 3),
  artworkId: 'srv-track-1',
  isLiked: false,
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'lossless',
  assetId: 'asset-real-1',
);

const TrackListItem _realItem = TrackListItem(
  track: _realTrack,
  artwork: Artwork(id: 'srv-track-1'),
  availability: Availability.available,
  playbackState: PlaybackState.idle,
  duration: Duration(minutes: 3),
  availableActions: <TrackAction>[TrackAction.play],
);

Future<(BuildContext, WidgetRef)> _pump(
  WidgetTester tester,
  ProviderContainer container,
) async {
  late BuildContext pageContext;
  late WidgetRef pageRef;
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: Consumer(
          builder: (BuildContext context, WidgetRef ref, Widget? _) {
            pageContext = context;
            pageRef = ref;
            return const Scaffold(body: Text('PAGE'));
          },
        ),
      ),
    ),
  );
  return (pageContext, pageRef);
}

void main() {
  testWidgets(
    'pausar dentro de la ventana de carga al tocar una fila de pista no '
    'deja sonando el motor (prioridad 1, revisión M18)',
    (WidgetTester tester) async {
      final FakeRealAudioPlayback fakeRealAudio = FakeRealAudioPlayback();
      final ProviderContainer container = ProviderContainer(
        overrides: [
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          toastSchedulerProvider.overrideWithValue((_, _) {}),
          downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
          realAudioPlaybackProvider.overrideWithValue(fakeRealAudio),
          sessionControllerProvider.overrideWith(_SessionWithServer.new),
        ],
      );
      addTearDown(container.dispose);
      final (BuildContext context, WidgetRef ref) = await _pump(
        tester,
        container,
      );

      // El doble se queda a medias en `play()` tras marcar `_loadedAssetId`
      // síncronamente -- igual que el motor real fija `_assetId` antes de
      // esperar el ticket por red.
      fakeRealAudio.playGate = Completer<void>();

      handleTrackAction(context, ref, _realItem, TrackAction.play);

      final PlaybackController controller = container.read(
        playbackControllerProvider.notifier,
      );
      expect(container.read(playbackControllerProvider).playbackState,
          PlaybackState.playing);
      expect(fakeRealAudio.calls, contains('play:asset-real-1'));
      fakeRealAudio.calls.clear();

      // El usuario pulsa pausa dentro de la ventana, antes de que el ticket
      // vuelva.
      controller.togglePlayPause();

      expect(
        container.read(playbackControllerProvider).playbackState,
        PlaybackState.paused,
      );
      expect(fakeRealAudio.calls, <String>['pause']);

      // Se abre la puerta: la carga termina y el motor "emite" su propio
      // `play()`. Sin la reconciliación, nadie vuelve a callarlo.
      fakeRealAudio.playGate!.complete();
      await tester.pump();

      expect(
        fakeRealAudio.isAudiblyPlaying,
        isFalse,
        reason:
            'la reconciliación debe volver a pausar el motor cuando la '
            'carga de una fila tocada directamente termina después de que '
            'el usuario ya hubiera pedido pausa',
      );
      expect(
        container.read(playbackControllerProvider).playbackState,
        PlaybackState.paused,
      );
    },
  );
}
