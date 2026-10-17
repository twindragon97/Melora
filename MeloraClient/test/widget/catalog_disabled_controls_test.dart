/// Los controles de funciones que todavía no existen, en el catálogo real
/// (M6 §6.3, regla del owner del 2026-09-16: visible pero deshabilitado, sin
/// simular que funciona).
///
/// **Cada caso afirma también que el camino simulado no cambia.** El andamiaje
/// de M6 es una opción aditiva apagada por defecto, y una opción aditiva que
/// nadie comprueba en su valor por defecto es una opción que algún día deja de
/// estarlo sin que nada se queje: las pantallas de ejemplo son las que el owner
/// aprobó en M0 y no pueden cambiar de aspecto en este milestone.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/ui/track_row.dart';

Widget _wrap(Widget child) {
  return ProviderScope(child: MaterialApp(
    theme: MeloraTheme.mobile(),
    home: Scaffold(body: Center(child: child)),
  ));
}

TrackListItem _fila({
  required Availability availability,
  List<TrackAction> availableActions = const <TrackAction>[],
}) {
  const Duration duracion = Duration(minutes: 3, seconds: 20);
  const Track track = Track(
    id: 'halcyon-drift',
    title: 'Halcyon Drift',
    artistId: 'nebula-cero',
    artistName: 'Nébula Cero',
    albumId: 'glass-orbit',
    albumName: 'Glass Orbit',
    duration: duracion,
    artworkId: 'glass-orbit-art',
    trackNumber: 1,
    isExplicit: false,
    variantKey: 'variant-glass-orbit',
  );
  return TrackListItem(
    track: track,
    artwork: const Artwork(id: 'glass-orbit-art'),
    availability: availability,
    playbackState: PlaybackState.idle,
    duration: duracion,
    availableActions: availableActions,
  );
}

void main() {
  group('shouldShowDisabledDownloadScaffold', () {
    test('una fila sin audio y sin acción `download` sí lo pide', () {
      expect(
        shouldShowDisabledDownloadScaffold(
          _fila(availability: Availability.notAvailable),
        ),
        isTrue,
      );
    });

    test('una fila que **sí** trae `download` no lo pide: hay botón real', () {
      // Es la condición que hace que M13 no tenga que tocar nada aquí: en
      // cuanto el servidor empiece a emitir la acción, gana el botón que
      // funciona y el andamiaje deja de aplicarse por sí solo.
      expect(
        shouldShowDisabledDownloadScaffold(
          _fila(
            availability: Availability.notAvailable,
            availableActions: const <TrackAction>[TrackAction.download],
          ),
        ),
        isFalse,
      );
    });

    test('una pista disponible no lo pide', () {
      expect(
        shouldShowDisabledDownloadScaffold(
          _fila(availability: Availability.available),
        ),
        isFalse,
      );
    });
  });

  testWidgets('con el andamiaje activo, Download se ve y no hace nada', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        TrackRow(
          item: _fila(availability: Availability.notAvailable),
          isNowPlaying: false,
          showDisabledDownloadScaffold: true,
        ),
      ),
    );

    // Se dibuja como la píldora del diseño aprobado, con el texto de la
    // acción, no como un icono: es el mismo control que M13 habilitará.
    final String etiqueta = trackActionLabel(TrackAction.download);
    expect(find.text(etiqueta), findsOneWidget, reason: 'tiene que verse');

    // Visible **y** anunciado como deshabilitado. La semántica importa más
    // que el color: es lo que oye quien usa un lector de pantalla, y un
    // control que se anuncia operativo sin serlo es la simulación que el
    // owner prohibió el 2026-09-16.
    final Semantics semantica = tester.widget<Semantics>(
      find
          .ancestor(of: find.text(etiqueta), matching: find.byType(Semantics))
          .first,
    );
    expect(semantica.properties.button, isTrue);
    expect(semantica.properties.enabled, isFalse);
  });

  testWidgets(
    'sin el andamiaje (valor por defecto) la fila simulada no cambia',
    (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(
          TrackRow(
            item: _fila(availability: Availability.notAvailable),
            isNowPlaying: false,
          ),
        ),
      );

      expect(
        find.text(trackActionLabel(TrackAction.download)),
        findsNothing,
        reason:
            'la fila simulada oculta una acción ausente, como en M0: si '
            'apareciera aquí, el andamiaje se habría colado en las pantallas '
            'que el owner ya aprobó',
      );
    },
  );
}
