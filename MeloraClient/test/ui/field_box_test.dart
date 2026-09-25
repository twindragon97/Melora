// Pruebas de `FieldBox` (B4, revisión M3): cuando el `FocusNode` es del
// padre (por ejemplo, `LoginScreen._passwordFocusNode`), `FieldBox` no lo
// posee y no debe dejar rastro en él después de desmontarse.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/field_box.dart';

void main() {
  testWidgets(
    'B4 (revisión M3): un FocusNode ajeno reutilizado por un FieldBox nuevo '
    'no deja vivo el listener del FieldBox anterior ya desmontado',
    (WidgetTester tester) async {
      // Reproduce el escenario real de `LoginScreen`: el `FocusNode` es un
      // campo de la pantalla, no de `FieldBox`, así que sobrevive a que
      // `FieldBox` se desmonte y se vuelva a montar (por ejemplo, tras un
      // cambio de estado que fuerce una `Key` distinta). Un solo ciclo de
      // desmontar/montar no basta para demostrar el fallo: mientras
      // `FieldBox` se desmonta, el `Focus` interno de su `TextField` se
      // desconecta primero (y, si el nodo tenía el foco, lo notifica) con el
      // `State` de `FieldBox` todavía vivo -- así que hace falta un segundo
      // `FieldBox` que vuelva a colgar su propio listener del mismo nodo
      // para que una notificación posterior alcance también al primero, ya
      // desmontado.
      final FocusNode sharedFocusNode = FocusNode();
      addTearDown(sharedFocusNode.dispose);
      final TextEditingController controller = TextEditingController();
      addTearDown(controller.dispose);
      bool showField = true;
      int generation = 0;

      await tester.pumpWidget(
        MaterialApp(
          home: StatefulBuilder(
            builder: (BuildContext context, StateSetter setState) {
              return Scaffold(
                body: Column(
                  children: <Widget>[
                    if (showField)
                      FieldBox(
                        key: ValueKey<int>(generation),
                        controller: controller,
                        focusNode: sharedFocusNode,
                      ),
                    TextButton(
                      onPressed: () => setState(() => showField = false),
                      child: const Text('quitar'),
                    ),
                    TextButton(
                      onPressed: () => setState(() {
                        generation++;
                        showField = true;
                      }),
                      child: const Text('montar de nuevo'),
                    ),
                  ],
                ),
              );
            },
          ),
        ),
      );

      // Quita el primer `FieldBox`: su `State` se desmonta, pero el
      // `FocusNode` es del padre y sigue vivo -- y con él, el listener que
      // `initState` colgó y que `dispose` nunca quitó.
      await tester.tap(find.text('quitar'));
      await tester.pump();
      expect(find.byType(FieldBox), findsNothing);

      // Vuelve a montar un `FieldBox` distinto (`Key` distinta -> `State`
      // distinto) sobre el mismo `FocusNode`: ahora tiene dos listeners, uno
      // vivo y uno del `FieldBox` ya desmontado.
      await tester.tap(find.text('montar de nuevo'));
      await tester.pump();
      expect(find.byType(FieldBox), findsOneWidget);

      // Una notificación de foco alcanza a los dos: el listener del
      // `FieldBox` ya desmontado no debe intentar `setState` sobre él.
      sharedFocusNode.requestFocus();
      await tester.pump();

      expect(tester.takeException(), isNull);
    },
  );
}
