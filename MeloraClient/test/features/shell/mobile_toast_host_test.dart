// El toast móvil vive por encima de todas las rutas, hojas y diálogos incluidos,
// así que no puede recibir toques: taparía lo que tenga debajo (la fila Delete
// de una hoja, por ejemplo).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/features/shell/mobile_toast_host.dart';
import 'package:melora_client/state/toast_controller.dart';

void main() {
  testWidgets('un toque sobre el toast llega a lo que hay debajo', (
    WidgetTester tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(412, 915);
    addTearDown(tester.view.reset);
    int taps = 0;
    final ProviderContainer container = ProviderContainer(
      overrides: [toastSchedulerProvider.overrideWithValue((_, _) {})],
    );
    addTearDown(container.dispose);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(
          home: MobileToastHost(
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: () => taps++,
              child: const SizedBox.expand(),
            ),
          ),
        ),
      ),
    );

    container.read(toastControllerProvider.notifier).show('toast-de-prueba');
    await tester.pump();
    await tester.tap(find.text('toast-de-prueba'));

    expect(taps, 1);
  });
}
