/// Espera creciente entre búsquedas de la sesión de audio que no la
/// encuentran (0.5 s, 1 s, 2 s, hasta 5 s): cada búsqueda enumera sesiones por
/// COM y, mientras mpv no ha abierto la salida, repetirla cada sondeo es
/// trabajo en balde.
library;

class LocateBackoff {
  static const Duration initialDelay = Duration(milliseconds: 500);
  static const Duration maxDelay = Duration(seconds: 5);

  Duration _delay = initialDelay;
  DateTime? _notBefore;

  bool shouldAttempt(DateTime now) {
    final DateTime? notBefore = _notBefore;
    return notBefore == null || !now.isBefore(notBefore);
  }

  void recordMiss(DateTime now) {
    _notBefore = now.add(_delay);
    final Duration doubled = _delay * 2;
    _delay = doubled > maxDelay ? maxDelay : doubled;
  }

  void recordFound() {
    _delay = initialDelay;
    _notBefore = null;
  }
}
