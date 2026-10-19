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
import 'session_holder.dart';
import 'session_volume.dart';

class WindowsSessionVolume implements SessionVolume {
  final SessionHolder<ISimpleAudioVolume> _holder =
      SessionHolder<ISimpleAudioVolume>();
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
    final ISimpleAudioVolume? cached = _holder.handle;
    if (cached != null) {
      return cached;
    }
    final DateTime now = DateTime.now();
    if (!_backoff.shouldAttempt(now)) {
      return null;
    }
    final LocatedSession<ISimpleAudioVolume>? found = _findSession();
    if (found == null) {
      _backoff.recordMiss(now);
      return null;
    }
    _backoff.recordFound();
    _holder.adopt(found);
    return found.handle;
  }

  /// Compara por identidad (dispositivo + instancia de sesión), no por la
  /// dirección del objeto COM, que puede cambiar en cada enumeración sin que
  /// la sesión sea otra. Si no había sesión y aparece, la adopta y devuelve
  /// `true` para que quien llama aplique el valor deseado ya.
  @override
  bool relocate() {
    return _guarded<bool>(() {
      final String? previousIdentity = _holder.identity;
      final bool changed = _holder.replaceIfDifferent(
        _findSession(),
        (ISimpleAudioVolume handle) => handle.release(),
      );
      if (changed) {
        _backoff.recordFound();
        debugPrint(
          'session volume: relocate swapped '
          '${_shortHash(previousIdentity)} -> ${_shortHash(_holder.identity)}',
        );
      }
      return changed;
    }, false);
  }

  static String _shortHash(String? identity) => identity == null
      ? 'none'
      : (identity.hashCode & 0xffff).toRadixString(16);

  /// Enumera las sesiones del dispositivo predeterminado y devuelve la de este
  /// proceso (una nueva referencia) con su identidad, o `null`. Se asume una
  /// sola sesión por proceso: libmpv usa la sesión predeterminada (ADR-0026).
  LocatedSession<ISimpleAudioVolume>? _findSession() {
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
      final String deviceId = device == null ? '' : _takeString(device.getId());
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
          String? sessionInstance;
          try {
            processId = control2.getProcessId();
            if (processId == ownProcessId) {
              sessionInstance = _takeString(
                control2.getSessionInstanceIdentifier(),
              );
            }
          } finally {
            control2.release();
          }
          if (processId == ownProcessId) {
            // El `ISimpleAudioVolume` es una referencia propia: sobrevive a
            // liberar el `control` del que sale.
            return LocatedSession<ISimpleAudioVolume>(
              handle: control.queryInterface<ISimpleAudioVolume>(),
              identity: '$deviceId|$sessionInstance',
            );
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
    _holder.clear((ISimpleAudioVolume handle) => handle.release());
  }

  @override
  void dispose() => _releaseVolume();
}

/// Copia a Dart una cadena que COM reservó con `CoTaskMemAlloc` y la libera.
String _takeString(PWSTR text) {
  try {
    return text.toDartString();
  } finally {
    CoTaskMemFree(text);
  }
}
