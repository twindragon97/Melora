/// BUG-L2: el sondeo de descargas no se pausa cuando una ventana de escritorio
/// pierde el foco (`inactive`), sólo cuando deja de verse. El servidor midió el
/// patrón: el sondeo se paraba al cambiar de ventana y la fila se quedaba en
/// «Queued» aunque la descarga acabara.
library;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/state/polling_lifecycle.dart';


void main() {
  group('shouldPausePolling', () {
    test('escritorio: sólo pausa cuando la ventana no se ve', () {
      expect(
        shouldPausePolling(AppLifecycleState.inactive, MeloraShell.desktop),
        isFalse,
      );
      expect(
        shouldPausePolling(AppLifecycleState.resumed, MeloraShell.desktop),
        isFalse,
      );
      for (final AppLifecycleState state in <AppLifecycleState>[
        AppLifecycleState.hidden,
        AppLifecycleState.paused,
        AppLifecycleState.detached,
      ]) {
        expect(shouldPausePolling(state, MeloraShell.desktop), isTrue);
      }
    });

    test('móvil: todo lo que no es `resumed` pausa', () {
      expect(
        shouldPausePolling(AppLifecycleState.inactive, MeloraShell.mobile),
        isTrue,
      );
      expect(
        shouldPausePolling(AppLifecycleState.resumed, MeloraShell.mobile),
        isFalse,
      );
    });
  });
}
