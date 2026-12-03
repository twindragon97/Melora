/// Adaptador fino entre los controles de reproducción del sistema (notificación,
/// pantalla de bloqueo, auriculares, SMTC) y [PlaybackController]
/// (ADR-0047 §2-§3).
///
/// No decide nada de la cola ni toca el motor de audio: cada callback del
/// sistema llama a un destino. Sin destinos enganchados (antes de `attach`,
/// tras `detach` o `tearDown`) todo callback es inerte, que es lo que hace
/// segura la frontera de sesión (ADR-0047 §9).
library;

import 'package:audio_service/audio_service.dart';

/// Lo que el sistema puede pedir a la app. Lo construye quien monta el puente;
/// el handler no conoce Riverpod.
class MediaSessionTargets {
  const MediaSessionTargets({
    required this.hasTrack,
    required this.play,
    required this.pause,
    required this.skipToNext,
    required this.skipToPrevious,
    required this.seek,
    required this.stop,
    required this.toggleLike,
  });

  /// Sin pista, `play`, `skip*` y `seek` son no-op (como la UI).
  final bool Function() hasTrack;
  final void Function() play;
  final void Function() pause;
  final void Function() skipToNext;
  final void Function() skipToPrevious;
  final void Function(Duration position) seek;
  final void Function() stop;
  final void Function() toggleLike;
}

/// Nombre de la acción personalizada del corazón.
const String likeCustomActionName = 'like';

class MeloraAudioHandler extends BaseAudioHandler {
  MediaSessionTargets? _targets;

  /// `true` si hay destinos enganchados.
  bool get isAttached => _targets != null;

  void attach(MediaSessionTargets targets) => _targets = targets;

  void detach() => _targets = null;

  /// Desmontaje de sesión (ADR-0047 §9): desengancha, vacía la sesión del
  /// sistema y la deja en `idle`, lo que en Android para el servicio y retira
  /// la notificación.
  void tearDown() {
    detach();
    mediaItem.add(null);
    playbackState.add(
      PlaybackState(processingState: AudioProcessingState.idle),
    );
  }

  @override
  Future<void> play() async {
    final MediaSessionTargets? targets = _targets;
    if (targets == null || !targets.hasTrack()) return;
    targets.play();
  }

  @override
  Future<void> pause() async {
    final MediaSessionTargets? targets = _targets;
    if (targets == null || !targets.hasTrack()) return;
    targets.pause();
  }

  @override
  Future<void> skipToNext() async {
    final MediaSessionTargets? targets = _targets;
    if (targets == null || !targets.hasTrack()) return;
    targets.skipToNext();
  }

  @override
  Future<void> skipToPrevious() async {
    final MediaSessionTargets? targets = _targets;
    if (targets == null || !targets.hasTrack()) return;
    targets.skipToPrevious();
  }

  @override
  Future<void> seek(Duration position) async {
    final MediaSessionTargets? targets = _targets;
    if (targets == null || !targets.hasTrack()) return;
    // El sistema puede mandar cualquier valor: se acota a [0, duración].
    final Duration? duration = mediaItem.value?.duration;
    Duration clamped = position < Duration.zero ? Duration.zero : position;
    if (duration != null && clamped > duration) clamped = duration;
    targets.seek(clamped);
  }

  /// `stop` del sistema (p. ej. descartar la notificación en pausa).
  @override
  Future<void> stop() async {
    _targets?.stop();
  }

  /// El usuario quitó la app de recientes (Android). Sonando, la música sigue
  /// (como Spotify); en pausa o parada, se detiene para no dejar el servicio
  /// ni la notificación huérfanos.
  @override
  Future<void> onTaskRemoved() async {
    if (playbackState.value.playing) return;
    await stop();
  }

  @override
  Future<dynamic> customAction(
    String name, [
    Map<String, dynamic>? extras,
  ]) async {
    if (name != likeCustomActionName) return null;
    final MediaSessionTargets? targets = _targets;
    if (targets == null || !targets.hasTrack()) return null;
    targets.toggleLike();
    return null;
  }
}
