/// Volumen de la sesión de audio de la app en el sistema operativo (ADR-0026).
///
/// En Windows es el control que muestra el mezclador de volumen: el deslizador
/// de la app y el del mezclador son la misma cosa, igual que en Spotify de
/// escritorio. En el resto de plataformas no existe (`sessionVolumeProvider`
/// es nulo) y el volumen es el del propio reproductor.
library;

/// Valor leído de la sesión: volumen de 0.0 a 1.0 y silencio.
class SessionVolumeSnapshot {
  const SessionVolumeSnapshot({required this.volume, required this.muted});

  final double volume;
  final bool muted;
}

abstract class SessionVolume {
  /// Lee la sesión, o devuelve `null` si todavía no existe (Windows la crea
  /// cuando el motor abre la salida de audio, no antes). Nunca lanza.
  SessionVolumeSnapshot? read();

  /// Aplica volumen y silencio. Devuelve `false` si todavía no hay sesión, y
  /// quien llama debe reintentarlo más tarde. Nunca lanza.
  bool apply({required double volume, required bool muted});

  /// Vuelve a buscar la sesión por si cambió el dispositivo de salida (libmpv
  /// abre una sesión nueva en el dispositivo nuevo y la anterior queda muerta).
  /// Devuelve `true` si ahora apunta a otra sesión. Nunca lanza.
  bool relocate();

  void dispose();
}
