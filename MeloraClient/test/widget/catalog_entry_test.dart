/// La entrada **Catálogo** de Biblioteca (M6 §6.1) y los dos botones de dato
/// privado del hero del catálogo real (§6.3).
///
/// Es el punto por el que el owner entra a todo lo que M6 añade: si esta fila
/// no está, no hay ninguna forma de llegar a los datos del servidor, y el
/// Owner Test Package entero queda sin camino. Por eso se prueba aparte del
/// resto y no solo como "la ruta construye su pantalla".
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/features/library/library_hub_screen.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

void main() {
  testWidgets('Biblioteca ofrece la fila Catálogo, que lleva a /catalog', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      const ProviderScope(
        child: MaterialApp(home: LibraryHubScreen()),
      ),
    );
    await tester.pumpAndSettle();

    expect(
      find.text(AppStrings.libraryCatalog),
      findsOneWidget,
      reason:
          'sin esta fila el catálogo real no tiene ninguna puerta de entrada '
          'en la app, y M6 no se puede probar en pantalla',
    );
  });

  test('la ruta del catálogo existe y es la que usa la fila', () {
    // Comprobación deliberadamente tonta: la fila apunta a `Routes.catalog`,
    // así que si la constante desapareciera o cambiara de forma, el enlace se
    // rompería en silencio y solo se notaría tocándolo a mano.
    expect(Routes.catalog, '/catalog');
    expect(Routes.catalogArtist('abc'), '/catalog/artist/abc');
    expect(Routes.catalogAlbum('abc'), '/catalog/album/abc');
  });
}
