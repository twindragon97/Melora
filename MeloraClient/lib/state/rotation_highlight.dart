/// Pistas de una lista cuya fila hay que resaltar un momento porque acaban de
/// pasar a descargarse primero (M15 U3a, D-240; guia de feedback R1/R5).
///
/// En una lista el orden visible no cambia al rotar (es el del album o la
/// playlist), asi que el resaltado es la unica prueba visible de que el toque
/// funciono.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Cuanto dura el resaltado. Decision propia (no la dicta Spotify ni el
/// prototipo): lo bastante para verlo sin mirar fijo, sin quedarse pegado.
const Duration rotationHighlightDuration = Duration(milliseconds: 1200);

class RotationHighlightController extends Notifier<Set<String>> {
  final Map<String, Timer> _timers = <String, Timer>{};

  @override
  Set<String> build() {
    ref.onDispose(() {
      for (final Timer timer in _timers.values) {
        timer.cancel();
      }
      _timers.clear();
    });
    return const <String>{};
  }

  /// Resalta la fila de [trackId]; se apaga sola.
  void mark(String trackId) {
    _timers[trackId]?.cancel();
    _timers[trackId] = Timer(rotationHighlightDuration, () => clear(trackId));
    state = <String>{...state, trackId};
  }

  /// Quita el resaltado ya (el servidor rechazo la rotacion).
  void clear(String trackId) {
    if (!ref.mounted) {
      return;
    }
    _timers.remove(trackId)?.cancel();
    if (state.contains(trackId)) {
      state = <String>{...state}..remove(trackId);
    }
  }
}

final NotifierProvider<RotationHighlightController, Set<String>>
rotationHighlightProvider =
    NotifierProvider<RotationHighlightController, Set<String>>(
      RotationHighlightController.new,
    );
