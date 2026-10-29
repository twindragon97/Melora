/// Controlador del toast global: mensaje actual y su caducidad
/// (`m0-client-architecture.md` §6, bloque B3a).
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Duración visible de un toast antes de cerrarse solo (2,6 s, observado en
/// los dos prototipos).
///
/// Vive aquí y **solo aquí**: cuánto dura un toast es comportamiento, no un
/// token visual, así que no se declara en `app/theme/`. El widget del toast
/// lee esta constante a través del controlador, que es la dirección de
/// dependencia permitida (`features/ → state/`).
const Duration toastDuration = Duration(milliseconds: 2600);

/// Planifica el cierre automático de un toast. Se expone como provider
/// para que los tests puedan sustituirlo por un planificador sin tiempo
/// real (`ProviderContainer(overrides: [toastSchedulerProvider.overrideWithValue(...)])`)
/// en vez de depender de un `Timer` real.
typedef ToastScheduler =
    void Function(Duration delay, void Function() onElapsed);

void realToastScheduler(Duration delay, void Function() onElapsed) {
  Timer(delay, onElapsed);
}

final Provider<ToastScheduler> toastSchedulerProvider =
    Provider<ToastScheduler>((Ref ref) => realToastScheduler);

/// Un toast con acciones se queda más: hay que dar tiempo a leerlo y pulsar.
const Duration toastWithActionsDuration = Duration(seconds: 8);

/// Botón de un toast («Open playlist»). Sólo lo llevan los avisos que ofrecen
/// algo que hacer; el resto de toasts son informativos.
class ToastAction {
  const ToastAction({required this.label, required this.onPressed});

  final String label;
  final void Function() onPressed;
}

/// Estado del toast: el mensaje actual (o `null` si no hay ninguno visible) y
/// las acciones que ofrece.
class ToastState {
  const ToastState({this.message, this.actions = const <ToastAction>[]});

  final String? message;
  final List<ToastAction> actions;

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is ToastState &&
        other.message == message &&
        other.actions == actions;
  }

  @override
  int get hashCode => Object.hash(message, actions);

  @override
  String toString() => 'ToastState(message: $message)';
}

class ToastController extends Notifier<ToastState> {
  /// Se incrementa en cada `show`/`dismiss` para que un cierre programado
  /// de un toast antiguo no borre uno más reciente que lo haya
  /// reemplazado mientras esperaba.
  int _generation = 0;

  @override
  ToastState build() => const ToastState();

  void show(String message) => _present(message, const <ToastAction>[]);

  /// Un aviso con botones. Pulsar uno lo cierra (el efecto es del botón).
  void showWithActions(String message, List<ToastAction> actions) =>
      _present(message, actions);

  void _present(String message, List<ToastAction> actions) {
    _generation++;
    final int showGeneration = _generation;
    state = ToastState(message: message, actions: actions);

    final ToastScheduler schedule = ref.read(toastSchedulerProvider);
    schedule(actions.isEmpty ? toastDuration : toastWithActionsDuration, () {
      if (showGeneration == _generation) {
        dismiss();
      }
    });
  }

  void dismiss() {
    _generation++;
    state = const ToastState();
  }
}

final NotifierProvider<ToastController, ToastState> toastControllerProvider =
    NotifierProvider<ToastController, ToastState>(ToastController.new);
