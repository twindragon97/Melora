// Regresión D-136 (móvil): `_upNextItems` construía "Next up" con
// `CatalogController.buildTrackListItems`, que descarta en silencio
// cualquier id que no esté en el catálogo simulado de M0 -- y una pista real
// del servidor nunca lo está. La fila no se pintaba en blanco, como en el
// panel de escritorio: directamente no existía, así que tampoco se podía
// tocar. Ahora `_upNextItems` solo delega en `buildTrackListItems` lo que esa
// función sí conoce, y construye aparte la fila de lo que no, con la `Track`
// que `QueueController.trackForTrackId` ya tiene guardada.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/player/queue_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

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

Future<void> _pump(WidgetTester tester, ProviderContainer container) async {
  tester.view.physicalSize = const Size(412, 915);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(theme: MeloraTheme.mobile(), home: const QueueScreen()),
    ),
  );
  await tester.pump();
}

void main() {
  testWidgets(
    'dibuja en Next up una pista que el catálogo simulado no conoce',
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

      await _pump(tester, container);

      expect(tester.takeException(), isNull);
      expect(find.text(_serverOnlyTrack.title), findsOneWidget);
      expect(find.text(_serverOnlyTrack.artistName), findsOneWidget);
    },
  );

  testWidgets('una pista puramente mock sigue cayendo al catálogo simulado', (
    WidgetTester tester,
  ) async {
    final ProviderContainer container = _container();
    addTearDown(container.dispose);
    container
        .read(queueControllerProvider.notifier)
        .setQueue(<String>['track-thunder', 'track-back-in-black']);
    container
        .read(playbackControllerProvider.notifier)
        .playTrack('track-thunder');

    await _pump(tester, container);

    expect(tester.takeException(), isNull);
    expect(find.text('Back in Black'), findsOneWidget);
  });

  testWidgets(
    'quitar la fila siguiente a una pista real del servidor quita la pista '
    'correcta (índices alineados)',
    (WidgetTester tester) async {
      final ProviderContainer container = _container();
      addTearDown(container.dispose);
      container
          .read(queueControllerProvider.notifier)
          .setQueue(
            <String>[
              'track-thunder',
              _serverOnlyTrack.id,
              'track-back-in-black',
            ],
            tracksByTrackId: <String, Track>{
              _serverOnlyTrack.id: _serverOnlyTrack,
            },
          );
      container
          .read(playbackControllerProvider.notifier)
          .playTrack('track-thunder');

      await _pump(tester, container);
      expect(tester.takeException(), isNull);

      // Quita la fila del servidor (la primera de "Next up"), no la de
      // después: si los índices se hubieran desalineado al saltarse la fila
      // del servidor, esta "X" habría apuntado a "Back in Black".
      final Finder removeButtons = find.bySemanticsLabel('Remove');
      expect(removeButtons, findsNWidgets(2));
      await tester.tap(removeButtons.first);
      await tester.pump();

      expect(find.text(_serverOnlyTrack.title), findsNothing);
      expect(find.text('Back in Black'), findsOneWidget);
      expect(
        container.read(queueControllerProvider).trackIds,
        <String>['track-thunder', 'track-back-in-black'],
      );
    },
  );

  testWidgets(
    'quitar la fila posterior a una pista real del servidor quita la pista '
    'correcta, no la del servidor (índices alineados, par de la prueba de '
    'arriba)',
    (WidgetTester tester) async {
      final ProviderContainer container = _container();
      addTearDown(container.dispose);
      container
          .read(queueControllerProvider.notifier)
          .setQueue(
            <String>[
              'track-thunder',
              _serverOnlyTrack.id,
              'track-back-in-black',
            ],
            tracksByTrackId: <String, Track>{
              _serverOnlyTrack.id: _serverOnlyTrack,
            },
          );
      container
          .read(playbackControllerProvider.notifier)
          .playTrack('track-thunder');

      await _pump(tester, container);
      expect(tester.takeException(), isNull);

      // Esta vez quita la fila posterior a la del servidor ("Back in
      // Black"), no la del servidor: la de este caso prueba lo que su
      // nombre afirma, al revés que la de arriba.
      final Finder removeButtons = find.bySemanticsLabel('Remove');
      expect(removeButtons, findsNWidgets(2));
      await tester.tap(removeButtons.at(1));
      await tester.pump();

      expect(find.text(_serverOnlyTrack.title), findsOneWidget);
      expect(find.text('Back in Black'), findsNothing);
      expect(
        container.read(queueControllerProvider).trackIds,
        <String>['track-thunder', _serverOnlyTrack.id],
      );
    },
  );

  testWidgets(
    'pulsación larga sobre una fila de pista real del servidor no abre una '
    'hoja de acciones vacía (prioridad 3, revisión M18)',
    (WidgetTester tester) async {
      final ProviderContainer container = _container();
      addTearDown(container.dispose);
      container
          .read(queueControllerProvider.notifier)
          .setQueue(
            <String>['track-thunder', _serverOnlyTrack.id],
            tracksByTrackId: <String, Track>{
              _serverOnlyTrack.id: _serverOnlyTrack,
            },
          );
      container
          .read(playbackControllerProvider.notifier)
          .playTrack('track-thunder');

      await _pump(tester, container);
      expect(tester.takeException(), isNull);

      await tester.longPress(find.text(_serverOnlyTrack.title));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      // `_fallbackTrackListItem` fija `availableActions: const []` para una
      // pista que el catálogo simulado no conoce: sin la guarda de
      // `showTrackActionSheet`, esto abría una hoja con título y cero filas.
      // El subtítulo "artista · álbum" solo existe dentro de esa hoja, así
      // que su ausencia confirma que no se abrió.
      expect(
        find.text('${_serverOnlyTrack.artistName} · ${_serverOnlyTrack.albumName}'),
        findsNothing,
      );
    },
  );
}
