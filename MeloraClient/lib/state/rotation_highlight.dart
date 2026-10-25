/// Filas que hay que resaltar un momento porque acaban de pasar a descargarse
/// primero (M15 U3a/U3b, D-240; guia de feedback R1/R8). La clave es el id de la
/// pista en una lista y `DownloadListRow.key` en Downloads.
///
/// En una lista el orden visible no cambia al rotar (es el del album o la
/// playlist), asi que el resaltado es la unica prueba visible de que el toque
/// funciono. Se apaga al vencer [rotationHighlightDuration] o al cambiar de
/// usuario.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'optimism_scheduler.dart';
import 'session_controller.dart';

/// Cuanto dura el resaltado. Decision propia (no la dicta Spotify ni el
/// prototipo): lo bastante para verlo sin mirar fijo, sin quedarse pegado.
const Duration rotationHighlightDuration = Duration(milliseconds: 1200);

class RotationHighlightController extends Notifier<Set<String>> {
  /// Por clave, la marca del ultimo `mark`. El planificador no puede cancelar,
  /// asi que un plazo solo apaga el resaltado si su marca sigue siendo la vigente.
  final Map<String, int> _marks = <String, int>{};
  int _lastMark = 0;

  @override
  Set<String> build() {
    // Al cambiar de usuario el estado se reconstruye vacio; los plazos que
    // quedaran vivos no encuentran su marca y no hacen nada.
    ref.watch(sessionControllerProvider.select((SessionState s) => s.user?.id));
    _marks.clear();
    return const <String>{};
  }

  /// Resalta la fila de [highlightKey]; se apaga sola.
  void mark(String highlightKey) {
    // Leer el estado primero: si hay una reconstruccion pendiente (cambio de
    // usuario), se hace ahora y no borra la marca que se pone a continuacion.
    final Set<String> current = state;
    final int mark = ++_lastMark;
    _marks[highlightKey] = mark;
    ref.read(optimismSchedulerProvider)(rotationHighlightDuration, () {
      if (_marks[highlightKey] == mark) {
        clear(highlightKey);
      }
    });
    state = <String>{...current, highlightKey};
  }

  /// Quita el resaltado ya (el servidor rechazo la rotacion).
  void clear(String highlightKey) {
    if (!ref.mounted) {
      return;
    }
    _marks.remove(highlightKey);
    if (state.contains(highlightKey)) {
      state = <String>{...state}..remove(highlightKey);
    }
  }
}

final NotifierProvider<RotationHighlightController, Set<String>>
rotationHighlightProvider =
    NotifierProvider<RotationHighlightController, Set<String>>(
      RotationHighlightController.new,
    );
