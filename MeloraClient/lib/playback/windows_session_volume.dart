/// [SessionVolume] sobre Windows Core Audio (ADR-0026): busca, entre las
/// sesiones del dispositivo de salida predeterminado, la de este proceso y
/// usa su `ISimpleAudioVolume`, que es lo que controla la fila del mezclador.
///
/// Requiere COM inicializado en el hilo de la plataforma: el runner de
/// Flutter ya lo hace en `main.cpp`. Si falla algo, se informa una vez por
/// racha de errores con `FlutterError.reportError` y se trata como "sin
/// sesión" -- nunca se lanza hacia la interfaz.
library;

import 'dart:ffi' show nullptr;

import 'package:flutter/foundation.dart';
import 'package:win32/win32.dart';

import 'locate_backoff.dart';
import 'session_volume.dart';

class WindowsSessionVolume implements SessionVolume {
  ISimpleAudioVolume? _volume;
  final LocateBackoff _backoff = LocateBackoff();
  bool _failureReported = false;

  @override
  SessionVolumeSnapshot? read() {
    return _guarded<SessionVolumeSnapshot?>(() {
      final ISimpleAudioVolume? volume = _locate();
      if (volume == null) {
        return null;
      }
      return SessionVolumeSnapshot(
        volume: volume.getMasterVolume(),
        muted: volume.getMute(),
      );
    }, null);
  }

  @override
  bool apply({required double volume, required bool muted}) {
    return _guarded<bool>(() {
      final ISimpleAudioVolume? session = _locate();
      if (session == null) {
        return false;
      }
      session.setMasterVolume(volume.clamp(0.0, 1.0), nullptr);
      session.setMute(muted, nullptr);
      return true;
    }, false);
  }

  /// La sesión cacheada puede morir (dispositivo cambiado, salida cerrada):
  /// cualquier fallo la descarta y la siguiente llamada vuelve a buscarla.
  T _guarded<T>(T Function() action, T onFailure) {
    try {
      final T result = action();
      _failureReported = false;
      return result;
    } on Object catch (error, stackTrace) {
      _releaseVolume();
      if (!_failureReported) {
        _failureReported = true;
        FlutterError.reportError(
          FlutterErrorDetails(
            exception: error,
            stack: stackTrace,
            library: 'melora session volume',
            context: ErrorDescription('al acceder al volumen de la sesión'),
          ),
        );
      }
      return onFailure;
    }
  }

  ISimpleAudioVolume? _locate() {
    final ISimpleAudioVolume? cached = _volume;
    if (cached != null) {
      return cached;
    }
    final DateTime now = DateTime.now();
    if (!_backoff.shouldAttempt(now)) {
      return null;
    }
    final ISimpleAudioVolume? found = _findSession();
    if (found == null) {
      _backoff.recordMiss(now);
    } else {
      _backoff.recordFound();
    }
    return _volume = found;
  }

  @override
  bool relocate() {
    return _guarded<bool>(() {
      final ISimpleAudioVolume? previous = _volume;
      final ISimpleAudioVolume? found = _findSession();
      if (found == null || previous == null) {
        // Sin sesión previa no hay nada que comparar: lo resuelve `_locate`.
        found?.release();
        return false;
      }
      if (found.ptr.address == previous.ptr.address) {
        found.release();
        return false;
      }
      previous.release();
      _volume = found;
      return true;
    }, false);
  }

  /// Enumera las sesiones del dispositivo predeterminado y devuelve la de este
  /// proceso (una nueva referencia), o `null`. Se asume una sola sesión por
  /// proceso: libmpv usa la sesión predeterminada (ADR-0026).
  ISimpleAudioVolume? _findSession() {
    final int ownProcessId = GetCurrentProcessId();
    final IMMDeviceEnumerator enumerator = createInstance<IMMDeviceEnumerator>(
      MMDeviceEnumerator,
    );
    IMMDevice? device;
    IAudioSessionManager2? manager;
    IAudioSessionEnumerator? sessions;
    try {
      device = enumerator.getDefaultAudioEndpoint(eRender, eMultimedia);
      manager = device?.activate<IAudioSessionManager2>(CLSCTX_ALL, null);
      sessions = manager?.getSessionEnumerator();
      if (sessions == null) {
        return null;
      }
      for (int index = 0; index < sessions.getCount(); index++) {
        final IAudioSessionControl? control = sessions.getSession(index);
        if (control == null) {
          continue;
        }
        try {
          final IAudioSessionControl2 control2 = control
              .queryInterface<IAudioSessionControl2>();
          final int processId;
          try {
            processId = control2.getProcessId();
          } finally {
            control2.release();
          }
          if (processId == ownProcessId) {
            // El `ISimpleAudioVolume` es una referencia propia: sobrevive a
            // liberar el `control` del que sale.
            return control.queryInterface<ISimpleAudioVolume>();
          }
        } finally {
          control.release();
        }
      }
      return null;
    } finally {
      sessions?.release();
      manager?.release();
      device?.release();
      enumerator.release();
    }
  }

  void _releaseVolume() {
    _volume?.release();
    _volume = null;
  }

  @override
  void dispose() => _releaseVolume();
}
