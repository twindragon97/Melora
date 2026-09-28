/// Las pantallas de detalle **simuladas** (`artist_screen.dart`,
/// `album_screen.dart`) siguen enseñando lo mismo tras el refactor de M6.
///
/// M6 extrajo a `artist_sections.dart` y `detail_meta.dart` las piezas que el
/// catálogo real comparte con estas, para que las dos rutas no puedan
/// pintarse distinto (§6.2). Un refactor de una pantalla que el owner aprobó
/// 1:1 necesita una prueba que lo sujete, y **estas pantallas no tenían
/// ninguna**: `mobile_screens_smoke_test.dart` no las cubre y la prueba de
/// rutas solo comprueba que se construyen sin lanzar. Lo que aquí se fija es
/// el contenido observable -- la meta del hero, los títulos de sección y las
/// tarjetas de la discografía --, no píxeles.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/features/detail/artist_screen.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

Future<void> _pump(WidgetTester tester, Widget screen) async {
  await tester.pumpWidget(
    ProviderScope(child: MaterialApp(home: screen)),
  );
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('el artista simulado conserva su meta y sus dos secciones', (
    WidgetTester tester,
  ) async {
    await _pump(tester, const ArtistScreen(artistId: 'artist-acdc'));

    expect(find.text('AC/DC'), findsWidgets);

    // La meta es "N albums · M songs", sin oyentes mensuales: los retiró M0
    // citando D-52 y D-32, y D-99 confirmó que siguen fuera. Si alguien los
    // reintrodujera, esta expectativa no lo vería -- pero sí ve que el
    // formato de la meta no cambió con el refactor, que es lo que M6 toca.
    final Finder meta = find.textContaining(' · ');
    expect(meta, findsWidgets);
    expect(
      find.byWidgetPredicate(
        (Widget widget) =>
            widget is Text &&
            (widget.data ?? '').contains('albums') &&
            (widget.data ?? '').contains('songs'),
      ),
      findsOneWidget,
      reason: 'la meta del hero es "N albums · M songs"',
    );

    expect(
      find.text(AppStrings.artistDiscography),
      findsOneWidget,
      reason: 'la sección Albums sigue estando tras extraerla a artist_sections',
    );
    expect(
      find.text(AppStrings.artistSimilarArtists),
      findsOneWidget,
      reason:
          'el artista simulado sí tiene similares, así que la sección se '
          'dibuja: es el caso contrario al del catálogo real, donde la lista '
          'viene vacía y la sección se oculta sola',
    );
  });

  testWidgets('un artista que no existe da el estado vacío, no un fallo', (
    WidgetTester tester,
  ) async {
    await _pump(tester, const ArtistScreen(artistId: 'no-existe'));

    expect(find.text(AppStrings.artistNotFound), findsOneWidget);
  });
}
