// Regresión: el mismo patrón que tenía `DesktopPlaybackBar` y
// `DesktopNowPlayingPanel` antes de D-122 -- `catalog.trackById` contra el
// catálogo simulado, que nunca conoce una pista real del servidor -- seguía
// en `DesktopQueuePanel` para la pista "sonando ahora": el barrido de D-122
// cubrió el mini-player móvil y los dos widgets de escritorio de la barra,
// pero no este panel. Ahora usa `playback.track` primero (solo cuando
// coincide con el id que la cola dice que suena), con el catálogo simulado
// como respaldo.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/shell/desktop_queue_panel.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

/// Una pista que nunca está en el catálogo simulado de M0 -- igual que
/// cualquier pista que de verdad viene del servidor.
const Track _serverOnlyTrack = Track(
  id: 'server-track-not-in-mock-catalog',
  title: 'Server Only Song',
  artistId: 'server-artist-1',
  artistName: 'Server Artist',
  albumId: 'server-album-1',
  albumName: 'Server Album',
  duration: Duration(minutes: 3),
  artworkId: 'server-track-not-in-mock-catalog',
  isLiked: false,
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'lossless',
);

ProviderContainer _container() {
  return ProviderContainer(
    overrides: [
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
    ],
  );
}

Widget _wrap(ProviderContainer container, Widget child) {
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp(
      theme: MeloraTheme.desktop(),
      home: Scaffold(body: SizedBox(width: 320, height: 700, child: child)),
    ),
  );
}

void main() {
  group('DesktopQueuePanel', () {
    testWidgets(
      'dibuja la pista "now playing" que el catálogo simulado no conoce',
      (WidgetTester tester) async {
        final ProviderContainer container = _container();
        addTearDown(container.dispose);
        container
            .read(queueControllerProvider.notifier)
            .setQueue(<String>[_serverOnlyTrack.id], fromLabel: 'Server');
        container
            .read(playbackControllerProvider.notifier)
            .playTrack(_serverOnlyTrack.id, track: _serverOnlyTrack);

        await tester.pumpWidget(_wrap(container, const DesktopQueuePanel()));

        expect(tester.takeException(), isNull);
        expect(find.text(_serverOnlyTrack.title), findsOneWidget);
        expect(find.text(_serverOnlyTrack.artistName), findsOneWidget);
      },
    );

    testWidgets('sin Track en el estado, sigue cayendo al catálogo simulado', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = _container();
      addTearDown(container.dispose);
      container
          .read(queueControllerProvider.notifier)
          .setQueue(<String>['track-back-in-black'], fromLabel: 'Rock');
      container
          .read(playbackControllerProvider.notifier)
          .playTrack('track-back-in-black');

      await tester.pumpWidget(_wrap(container, const DesktopQueuePanel()));

      expect(tester.takeException(), isNull);
      expect(find.text('Back in Black'), findsOneWidget);
    });

    testWidgets(
      'sin pista cargada, no revienta y no enseña una tarjeta vacía',
      (WidgetTester tester) async {
        final ProviderContainer container = _container();
        addTearDown(container.dispose);

        await tester.pumpWidget(_wrap(container, const DesktopQueuePanel()));

        expect(tester.takeException(), isNull);
        expect(find.text(AppStrings.queueNowPlaying.toUpperCase()), findsNothing);
      },
    );

    testWidgets(
      'dibuja en NEXT UP una pista que el catálogo simulado no conoce',
      (WidgetTester tester) async {
        final ProviderContainer container = _container();
        addTearDown(container.dispose);
        container
            .read(queueControllerProvider.notifier)
            .setQueue(
              <String>['track-back-in-black', _serverOnlyTrack.id],
              fromLabel: 'Server',
              tracksByTrackId: <String, Track>{
                _serverOnlyTrack.id: _serverOnlyTrack,
              },
            );
        container
            .read(playbackControllerProvider.notifier)
            .playTrack('track-back-in-black');

        await tester.pumpWidget(_wrap(container, const DesktopQueuePanel()));

        expect(tester.takeException(), isNull);
        expect(find.text(_serverOnlyTrack.title), findsOneWidget);
        expect(find.text(_serverOnlyTrack.artistName), findsOneWidget);
        // "Clear" sigue visible: Next up no está vacío de verdad, solo se
        // pintaba en blanco antes de este arreglo.
        expect(find.text(AppStrings.queueClear), findsOneWidget);
      },
    );
  });
}
