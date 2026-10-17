// Segunda pieza del arreglo (2026-10-13): tocar una pista en "Next up"
// cambiaba de índice y llamaba a `playTrack` sin pista (`state.track` se
// quedaba sin dato) y sin pedir nunca audio real al motor -- mismo defecto
// que el Play grande y que `next()`/`previous()` ya tenían antes de su
// arreglo.
//
// `_upNextItems` construye cada fila contra el catálogo *simulado* de M0
// (`CatalogController.buildTrackListItems`), que nunca conoce el `assetId`
// de una pista real -- por eso la fila usa un id del catálogo simulado para
// poder pintarse, y es `QueueController.trackForTrackId` (alimentado aparte
// por `setQueue(tracksByTrackId: ...)`, igual que en `playList`) quien de
// verdad resuelve si esa pista es real.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/player/queue_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_real_audio_playback.dart';
import '../support/fake_library_saves_repository.dart';

/// Sin esto, `startRealAudioIfAvailable` nunca llama al motor: su guarda
/// (`playRealAudioForAsset`) es un no-op sin `baseUrl`, y sin este
/// `override` la sesión por defecto no trae servidor -- mismo patrón que
/// `test/features/detail/play_list_starts_real_audio_test.dart`.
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

Track _realTrackFor(String mockCatalogId, String assetId) {
  return Track(
    id: mockCatalogId,
    title: 'Real Variant of $mockCatalogId',
    artistId: 'artist-x',
    artistName: 'Artist X',
    albumId: 'album-x',
    albumName: 'Album X',
    duration: const Duration(minutes: 3),
    artworkId: mockCatalogId,
    trackNumber: 1,
    isExplicit: false,
    variantKey: 'lossless',
    assetId: assetId,
  );
}

ProviderContainer _container(FakeRealAudioPlayback fakeRealAudio) {
  return ProviderContainer(
    overrides: [
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      // Las filas leen el like del controlador, que al construirse pide el
      // resumen (M10 C4): sin doble usaría el Dio real.
      librarySavesRepositoryProvider.overrideWithValue(
        FakeLibrarySavesRepository(),
      ),

      realAudioPlaybackProvider.overrideWithValue(fakeRealAudio),
      sessionControllerProvider.overrideWith(_SessionWithServer.new),
    ],
  );
}

Future<void> _pump(WidgetTester tester, ProviderContainer container) async {
  tester.view.physicalSize = const Size(412, 915);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: const QueueScreen(),
      ),
    ),
  );
  await tester.pump();
}

void main() {
  testWidgets(
    'tocar una fila de Next up cuya cola conoce el assetId real pide la '
    'carga al motor',
    (WidgetTester tester) async {
      final FakeRealAudioPlayback fakeRealAudio = FakeRealAudioPlayback();
      final ProviderContainer container = _container(fakeRealAudio);
      addTearDown(container.dispose);
      final Track realBackInBlack = _realTrackFor(
        'track-back-in-black',
        'asset-tap-1',
      );
      container
          .read(queueControllerProvider.notifier)
          .setQueue(
            <String>['track-thunder', 'track-back-in-black'],
            startIndex: 0,
            tracksByTrackId: <String, Track>{
              'track-back-in-black': realBackInBlack,
            },
          );
      container
          .read(playbackControllerProvider.notifier)
          .playTrack('track-thunder');

      await _pump(tester, container);
      expect(tester.takeException(), isNull);

      await tester.tap(find.text('Back in Black'));
      await tester.pump();

      expect(fakeRealAudio.calls, contains('play:asset-tap-1'));
      expect(
        container.read(playbackControllerProvider).currentTrackId,
        'track-back-in-black',
      );
    },
  );

  testWidgets(
    'tocar una fila de Next up puramente mock no pide nada al motor',
    (WidgetTester tester) async {
      final FakeRealAudioPlayback fakeRealAudio = FakeRealAudioPlayback();
      final ProviderContainer container = _container(fakeRealAudio);
      addTearDown(container.dispose);
      container
          .read(queueControllerProvider.notifier)
          .setQueue(<String>[
            'track-thunder',
            'track-back-in-black',
          ], startIndex: 0);
      container
          .read(playbackControllerProvider.notifier)
          .playTrack('track-thunder');

      await _pump(tester, container);
      expect(tester.takeException(), isNull);

      await tester.tap(find.text('Back in Black'));
      await tester.pump();

      expect(fakeRealAudio.calls, isEmpty);
      expect(
        container.read(playbackControllerProvider).currentTrackId,
        'track-back-in-black',
      );
    },
  );
}
