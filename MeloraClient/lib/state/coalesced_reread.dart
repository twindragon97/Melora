/// Agrupa peticiones de relectura: como mucho una en vuelo y una pendiente.
/// Una ráfaga de avisos cuesta dos lecturas, no una por aviso.
library;

import 'dart:async';

class CoalescedReread {
  CoalescedReread(this._reread);

  final Future<void> Function() _reread;
  bool _isRunning = false;
  bool _isPending = false;

  Future<void> request() async {
    if (_isRunning) {
      _isPending = true;
      return;
    }
    _isRunning = true;
    try {
      await _reread();
    } finally {
      _isRunning = false;
    }
    if (_isPending) {
      _isPending = false;
      await request();
    }
  }
}
