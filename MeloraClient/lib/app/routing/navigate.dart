/// Cómo se entra a una pantalla desde otra, que no es lo mismo en los dos
/// shells.
///
/// En móvil cada pestaña tiene su propia pila (`StatefulShellRoute`): entrar
/// con `go` la vacía, y a partir de ahí el "atrás" no tiene a dónde volver y
/// acaba saltando a Home. En escritorio no hay pilas por pestaña y la barra
/// de título lleva su propio historial construido sobre la ubicación actual
/// (`desktop_history.dart#DesktopHistoryController`), así que allí `go` es
/// justo lo correcto.
library;

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../layout_resolver.dart';
import '../theme/melora_shell.dart';

/// Abre [location] encima de lo que haya, conservando el camino de vuelta.
void openScreen(BuildContext context, WidgetRef ref, String location) {
  if (ref.read(meloraShellProvider) == MeloraShell.desktop) {
    context.go(location);
    return;
  }
  context.push(location);
}

/// Abre [location] **en lugar de** la pantalla actual: para cuando esta ya no
/// tiene sentido (la playlist que se acaba de crear sustituye al formulario,
/// el índice sustituye a la playlist recién borrada).
void replaceCurrentScreen(
  BuildContext context,
  WidgetRef ref,
  String location,
) {
  if (ref.read(meloraShellProvider) == MeloraShell.desktop) {
    context.go(location);
    return;
  }
  context.pushReplacement(location);
}
