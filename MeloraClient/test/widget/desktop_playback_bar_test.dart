// Regresión: el mismo patrón que tenía el mini-player móvil
// (`mobile_mini_player_test.dart`) antes de corregirse -- `catalog.trackById`
// contra el catálogo simulado, que nunca conoce una pista real del
// servidor -- también estaba en `DesktopPlaybackBar` y
// `DesktopNowPlayingPanel`. Ahora los dos usan `playback.track` primero, con
// el catálogo simulado solo como respaldo (D-122).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/shell/desktop_now_playing_panel.dart';
import 'package:melora_client/features/shell/desktop_playback_bar.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

/// Ancho del lienzo de prueba. **No es un número elegido a ojo**: el ejecutable
/// de Windows impone `kMinimumWindowWidth = 1000` (`windows/runner/
/// win32_window.cpp:42`), así que la barra nunca se dibuja más estrecha que
/// eso. Esta prueba se escribió primero a 900 y desbordaba 5 píxeles — un
/// ancho que la aplicación **se niega a tener**, de modo que fallaba por un
/// estado inalcanzable. Se usa el mínimo real, que además es el caso más
/// apretado que sí puede ocurrir.
const double _desktopTestWidth = 1000;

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
      home: Scaffold(body: child),
    ),
  );
}

/// El lienzo de prueba mide 800x600 por omisión -- menos que
/// `_desktopTestWidth` -- así que el `Scaffold.body` nunca llega a darle a la
/// barra los 1000 px que pide: los recorta a 800 y lo que se desborda no es
/// la barra, es el propio lienzo. Se agranda el lienzo al tamaño que la
/// ventana real sí permite, no al revés.
void _growTestSurfaceTo(WidgetTester tester, Size size) {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
}

void main() {
  group('DesktopPlaybackBar', () {
    testWidgets(
      'dibuja título y artista de una pista que el catálogo simulado no conoce',
      (WidgetTester tester) async {
        _growTestSurfaceTo(tester, const Size(_desktopTestWidth, 800));
        final ProviderContainer container = _container();
        addTearDown(container.dispose);
        container
            .read(playbackControllerProvider.notifier)
            .playTrack(_serverOnlyTrack.id, track: _serverOnlyTrack);

        await tester.pumpWidget(
          _wrap(
            container,
            SizedBox(
              width: _desktopTestWidth,
              child: DesktopPlaybackBar(
                queuePanelOpen: false,
                onToggleQueuePanel: () {},
              ),
            ),
          ),
        );

        expect(tester.takeException(), isNull);
        expect(find.text(_serverOnlyTrack.title), findsOneWidget);
        expect(find.text(_serverOnlyTrack.artistName), findsOneWidget);
      },
    );

    testWidgets('sin Track en el estado, sigue cayendo al catálogo simulado', (
      WidgetTester tester,
    ) async {
      _growTestSurfaceTo(tester, const Size(_desktopTestWidth, 800));
      final ProviderContainer container = _container();
      addTearDown(container.dispose);
      container
          .read(playbackControllerProvider.notifier)
          .playTrack('track-back-in-black');

      await tester.pumpWidget(
        _wrap(
          container,
          SizedBox(
            width: _desktopTestWidth,
            child: DesktopPlaybackBar(
              queuePanelOpen: false,
              onToggleQueuePanel: () {},
            ),
          ),
        ),
      );

      expect(tester.takeException(), isNull);
      expect(find.text('Back in Black'), findsOneWidget);
    });
  });

  group('DesktopNowPlayingPanel', () {
    testWidgets(
      'dibuja la pista que el catálogo simulado no conoce, en vez del panel vacío',
      (WidgetTester tester) async {
        final ProviderContainer container = _container();
        addTearDown(container.dispose);
        container
            .read(playbackControllerProvider.notifier)
            .playTrack(_serverOnlyTrack.id, track: _serverOnlyTrack);

        await tester.pumpWidget(
          _wrap(container, const SizedBox(width: 320, child: DesktopNowPlayingPanel())),
        );

        expect(tester.takeException(), isNull);
        expect(find.text(_serverOnlyTrack.title), findsOneWidget);
        expect(find.text(AppStrings.playerNothingPlaying), findsNothing);
      },
    );
  });
}
