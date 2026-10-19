/// Mantiene sincronizados el volumen de la app y el de la sesión del sistema
/// operativo en los dos sentidos (ADR-0026).
///
/// - App -> sistema: [request] guarda el valor deseado y lo aplica; si la
///   sesión no existe todavía, queda pendiente y cada sondeo lo reintenta.
/// - Sistema -> app: el sondeo lee la sesión y, si la cambió el mezclador,
///   avisa con `onMixerChanged`. Windows no ofrece aquí un evento sencillo
///   (haría falta implementar `IAudioSessionEvents`, un callback COM), así que
///   se sondea.
///
/// El sondeo es de `pollInterval` (500 ms por defecto), sólo mientras esté
/// activo [resume] y la ventana se vea (la pausa la dispara el ciclo de vida;
/// ver `PlaybackController`). Con la sesión ya localizada es una llamada COM.
library;

import 'dart:async';

import 'session_volume.dart';

const Duration defaultSessionVolumePollInterval = Duration(milliseconds: 500);

/// Cada cuánto se vuelve a buscar la sesión mientras se sondea.
const Duration defaultSessionRelocateInterval = Duration(seconds: 10);

/// Margen para no tomar por un cambio del mezclador el redondeo de `float`.
const double _sameVolumeTolerance = 0.005;

class SessionVolumeSync {
  SessionVolumeSync({
    required SessionVolume session,
    required void Function(double volume, bool muted) onMixerChanged,
    Duration pollInterval = defaultSessionVolumePollInterval,
    Duration relocateInterval = defaultSessionRelocateInterval,
  }) : _session = session,
       _onMixerChanged = onMixerChanged,
       _pollInterval = pollInterval,
       _relocateEveryTicks =
           (relocateInterval.inMicroseconds ~/ pollInterval.inMicroseconds)
               .clamp(1, 1 << 30);

  final SessionVolume _session;
  final void Function(double volume, bool muted) _onMixerChanged;
  final Duration _pollInterval;
  final int _relocateEveryTicks;
  int _ticksSinceRelocate = 0;

  Timer? _timer;
  SessionVolumeSnapshot? _desired;
  bool _applyPending = false;

  bool get isPolling => _timer != null;

  /// Fija el valor que la app quiere y lo aplica ya, o cuando exista la sesión.
  void request({required double volume, required bool muted}) {
    _desired = SessionVolumeSnapshot(volume: volume, muted: muted);
    _applyPending = !_session.apply(volume: volume, muted: muted);
  }

  /// Empieza a sondear (idempotente).
  void resume() {
    if (_timer != null) {
      return;
    }
    _timer = Timer.periodic(_pollInterval, (_) => tick());
    tick();
  }

  /// Deja de sondear (idempotente). Se conserva el valor deseado.
  void pause() {
    _timer?.cancel();
    _timer = null;
  }

  /// Busca de nuevo la sesión (cambio de dispositivo). Si cambió, vuelve a
  /// imponer el valor deseado en la sesión nueva.
  void relocate() {
    _ticksSinceRelocate = 0;
    final SessionVolumeSnapshot? desired = _desired;
    if (_session.relocate() && desired != null) {
      _applyPending = !_session.apply(
        volume: desired.volume,
        muted: desired.muted,
      );
    }
  }

  /// Un sondeo. Público para poder probarlo sin esperar al temporizador.
  void tick() {
    if (++_ticksSinceRelocate >= _relocateEveryTicks) {
      relocate();
    }
    final SessionVolumeSnapshot? desired = _desired;
    if (_applyPending && desired != null) {
      _applyPending = !_session.apply(
        volume: desired.volume,
        muted: desired.muted,
      );
      return;
    }
    final SessionVolumeSnapshot? current = _session.read();
    if (current == null) {
      return;
    }
    if (desired != null &&
        (current.volume - desired.volume).abs() <= _sameVolumeTolerance &&
        current.muted == desired.muted) {
      return;
    }
    _desired = current;
    _onMixerChanged(current.volume, current.muted);
  }

  void dispose() {
    pause();
    _session.dispose();
  }
}
