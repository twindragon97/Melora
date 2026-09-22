// Regresión: la hoja se abría en el navegador de la pestaña y la barra de
// navegación del shell tapaba sus últimas filas ("Change server" en Perfil).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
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
        ProviderScope(
          overrides: [
            platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          ],
          child: MaterialApp(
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

  testWidgets('en escritorio la misma llamada abre un diálogo centrado', (
    WidgetTester tester,
  ) async {
    tester.view.physicalSize = const Size(1440, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    late BuildContext pageContext;
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
        ],
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: Builder(
            builder: (BuildContext context) {
              pageContext = context;
              return const Scaffold(body: Text('PAGE'));
            },
          ),
        ),
      ),
    );

    showMeloraSheet<void>(
      context: pageContext,
      title: 'Dialog title',
      children: <Widget>[SheetRow(title: 'Row', onTap: () {})],
    );
    await tester.pumpAndSettle();

    expect(find.byType(BottomSheet), findsNothing);
    final Rect title = tester.getRect(find.text('Dialog title'));
    // Centrado: el título cae en la mitad de la ventana, no pegado abajo.
    expect(title.center.dy, lessThan(600));
    expect(find.text('Cancel'), findsOneWidget);

    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(find.text('Dialog title'), findsNothing);
  });
}
