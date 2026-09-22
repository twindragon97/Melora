// Regresión: la hoja se abría en el navegador de la pestaña y la barra de
// navegación del shell tapaba sus últimas filas ("Change server" en Perfil).

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/ui/melora_sheet.dart';

void main() {
  testWidgets(
    'se abre en el navegador raíz y closeMeloraSheet cierra solo la hoja',
    (WidgetTester tester) async {
      final GlobalKey<NavigatorState> tabNavigator =
          GlobalKey<NavigatorState>();
      late BuildContext pageContext;

      // Un navegador anidado bajo una barra inferior, como una pestaña del
      // shell móvil.
      await tester.pumpWidget(
        MaterialApp(
          theme: MeloraTheme.mobile(),
          home: Scaffold(
            body: Navigator(
              key: tabNavigator,
              onGenerateRoute: (_) => MaterialPageRoute<void>(
                builder: (BuildContext context) {
                  pageContext = context;
                  return const Text('PAGE');
                },
              ),
            ),
            bottomNavigationBar: const SizedBox(height: 74),
          ),
        ),
      );

      showMeloraSheet<void>(
        context: pageContext,
        title: 'Sheet title',
        children: <Widget>[
          SheetRow(
            title: 'Close me',
            onTap: () => closeMeloraSheet(pageContext),
          ),
        ],
      );
      await tester.pumpAndSettle();

      expect(find.text('Sheet title'), findsOneWidget);
      // La pestaña no recibió ninguna ruta: la hoja vive en el raíz.
      expect(tabNavigator.currentState!.canPop(), isFalse);

      await tester.tap(find.text('Close me'));
      await tester.pumpAndSettle();

      expect(find.text('Sheet title'), findsNothing);
      expect(find.text('PAGE'), findsOneWidget);
    },
  );
}
