// Pruebas de `ArtworkImage` (bloque B4a): el respaldo de iniciales es
// determinista y solo se activa cuando no hay artwork.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/ui/artwork_image.dart';
import 'package:melora_client/ui/equalizer_bars.dart';

Widget _wrap(Widget child) {
  return MaterialApp(
    theme: MeloraTheme.mobile(),
    home: Scaffold(body: Center(child: child)),
  );
}

/// Degradado de fondo de la portada: la primera capa del `Stack`, antes del
/// brillo.
LinearGradient _fallbackGradient(WidgetTester tester) {
  final BoxDecoration decoration = tester
      .widgetList<DecoratedBox>(find.byType(DecoratedBox))
      .map((DecoratedBox box) => box.decoration)
      .whereType<BoxDecoration>()
      .firstWhere((BoxDecoration decoration) => decoration.gradient != null);
  return decoration.gradient! as LinearGradient;
}

void main() {
  group('ArtworkImage sin artwork', () {
    testWidgets('muestra el respaldo con las iniciales correctas', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        _wrap(
          const ArtworkImage(
            artworkId: null,
            fallbackSeed: 'artist-guns-n-roses',
            fallbackText: 'Guns Roses',
          ),
        ),
      );

      expect(find.text('GR'), findsOneWidget);
    });

    testWidgets(
      'un fallbackText de una sola palabra deriva sus iniciales de la '
      'misma forma que ArtworkFallback.derive',
      (WidgetTester tester) async {
        const String seed = 'artist-queen';
        const String text = 'Queen';

        await tester.pumpWidget(
          _wrap(
            const ArtworkImage(
              artworkId: null,
              fallbackSeed: seed,
              fallbackText: text,
            ),
          ),
        );

        final ArtworkFallback expected = ArtworkFallback.derive(
          sourceId: seed,
          text: text,
        );

        // Nota: `ArtworkFallback.derive` (domain/artwork.dart, ya fijado y
        // probado en `test/domain/artwork_fallback_test.dart`) usa las dos
        // primeras letras de una palabra única, no una sola letra. Este
        // widget solo debe reflejar fielmente ese respaldo, así que la
        // prueba verifica la coherencia con la derivación de dominio en
        // lugar de fijar un recuento de letras distinto al ya acordado.
        expect(find.text(expected.initials), findsOneWidget);
        expect(expected.initials.length, lessThanOrEqualTo(2));
      },
    );
  });

  group('ArtworkImage determinismo del degradado', () {
    testWidgets('el mismo fallbackSeed da el mismo degradado en dos '
        'construcciones distintas', (WidgetTester tester) async {
      const String seed = 'artist-ac-dc';

      await tester.pumpWidget(
        _wrap(
          const ArtworkImage(
            artworkId: null,
            fallbackSeed: seed,
            fallbackText: 'AC/DC',
          ),
        ),
      );
      final LinearGradient first = _fallbackGradient(tester);

      await tester.pumpWidget(
        _wrap(
          const ArtworkImage(
            artworkId: null,
            fallbackSeed: seed,
            fallbackText: 'AC/DC',
          ),
        ),
      );
      final LinearGradient second = _fallbackGradient(tester);

      expect(first, equals(second));
    });
  });

  testWidgets('sonando quita las iniciales y deja el ecualizador', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        const ArtworkImage(
          fallbackText: 'Back in Black',
          initials: 'BB',
          nowPlaying: true,
        ),
      ),
    );
    expect(find.text('BB'), findsNothing);
    expect(find.byType(EqualizerBars), findsOneWidget);
  });
}
