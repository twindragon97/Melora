// Planificador de la ventana de agrupación de recargas (descarga externa
// completada) que se dispara a mano, sin esperar tiempo real.

class ManualRefreshScheduler {
  final List<Duration> delays = <Duration>[];
  final List<void Function()?> _pending = <void Function()?>[];

  void Function() call(Duration delay, void Function() onElapsed) {
    delays.add(delay);
    final int index = _pending.length;
    _pending.add(onElapsed);
    return () => _pending[index] = null;
  }

  /// Cumple la ventana vigente, si queda alguna sin cancelar.
  void elapse() {
    for (int i = 0; i < _pending.length; i++) {
      final void Function()? callback = _pending[i];
      _pending[i] = null;
      callback?.call();
    }
  }
}
