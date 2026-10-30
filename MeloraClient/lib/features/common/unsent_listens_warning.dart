/// Aviso antes de borrar las escuchas sin enviar (M29 P12b, D-301).
///
/// Cerrar sesión, cerrarla en todas partes y cambiar de servidor borran del
/// aparato la cola de escuchas del usuario, y no se puede deshacer. Con alguna
/// pendiente se pide confirmación; sin ninguna la acción corre igual que antes.
library;

import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../state/listen_outbox.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/strings/app_strings.dart';

/// Ejecuta [action] ya, o tras confirmar si hay escuchas sin enviar.
///
/// La cuenta es síncrona y sale de la cola en memoria, sin red ni disco, para
/// que la hoja abra al instante (R1). Si la cola aún no se cargó del
/// almacén (se carga al entrar la sesión), cuenta como 0: no se avisa de lo que
/// el cliente todavía no sabe que tiene.
Future<void> runAfterUnsentListensWarning({
  required BuildContext context,
  required WidgetRef ref,
  required String title,
  required String confirmLabel,
  required Future<void> Function() action,
}) async {
  final int count = ref.read(listenOutboxProvider.notifier).pendingCount;
  if (count == 0) {
    await action();
    return;
  }
  await showMeloraSheet<void>(
    context: context,
    title: title,
    subtitle: AppStrings.unsentListensBody(count),
    cancelOnMobile: true,
    children: <Widget>[
      SheetRow(
        title: confirmLabel,
        destructive: true,
        onTap: () {
          closeMeloraSheet(context);
          unawaited(action());
        },
      ),
    ],
  );
}
