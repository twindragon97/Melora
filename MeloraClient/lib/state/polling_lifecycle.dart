/// Cuándo se pausa un sondeo de descargas según el ciclo de vida de la app.
///
/// Una ventana de escritorio que pierde el foco (`inactive`) sigue a la vista y
/// la descarga sigue avanzando en el servidor: pausar ahí dejaba la fila en
/// «Queued» para siempre si el foco no volvía a tiempo (BUG-L, medido en el
/// registro de acceso del servidor). En escritorio sólo se pausa cuando la
/// ventana deja de verse (`hidden`, `paused`, `detached`). En móvil `inactive`
/// es transitorio y precede a `paused`, así que se mantiene el comportamiento
/// anterior: cualquier estado distinto de `resumed` pausa.
library;

import 'package:flutter/widgets.dart';

import '../app/theme/melora_shell.dart';

bool shouldPausePolling(AppLifecycleState state, MeloraShell shell) {
  switch (state) {
    case AppLifecycleState.resumed:
      return false;
    case AppLifecycleState.inactive:
      return shell == MeloraShell.mobile;
    case AppLifecycleState.hidden:
    case AppLifecycleState.paused:
    case AppLifecycleState.detached:
      return true;
  }
}

/// Aplica [shouldPausePolling]: pausa o, en `resumed`, reanuda (cada
/// controlador reanuda con un tick inmediato sólo si estaba pausado).
void applyPollingLifecycle(
  AppLifecycleState state,
  MeloraShell shell, {
  required VoidCallback pause,
  required VoidCallback resume,
}) {
  if (shouldPausePolling(state, shell)) {
    pause();
  } else if (state == AppLifecycleState.resumed) {
    resume();
  }
}
