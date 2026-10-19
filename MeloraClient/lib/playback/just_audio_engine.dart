/// Envoltorio de `just_audio.AudioPlayer` detrás de [AudioEngine]
/// (ADR-0018, M17 P7).
///
/// Un `AudioPlayer` por instancia de esta clase, reutilizado entre pistas
/// (`load` reemplaza la fuente en vez de crear un reproductor nuevo): dos
/// reproductores en paralelo competirían por el mismo dispositivo de audio,
/// y nada de M17 necesita más de una pista sonando a la vez.
library;

import 'dart:async';

import 'package:just_audio/just_audio.dart';

import 'audio_engine.dart';

class JustAudioEngine implements AudioEngine {
  JustAudioEngine() : _player = AudioPlayer() {
    _processingStateSubscription = _player.processingStateStream.listen((
      ProcessingState processingState,
    ) {
      if (processingState == ProcessingState.completed) {
        _onTrackEnded();
      }
    });
  }

  final AudioPlayer _player;
  late final StreamSubscription<ProcessingState> _processingStateSubscription;
  void Function() _onTrackEnded = _doNothing;

  static void _doNothing() {}

  /// `just_audio`'s `AudioPlayer.dispose()` no es idempotente (lanza si se
  /// llama dos veces) -- esta clase sí lo es, porque puede liberarse tanto
  /// desde `RealAudioPlayback.dispose()` (cierre de la ventana) como desde
  /// `ref.onDispose` del provider que la crea (`real_audio_playback_provider.dart`),
  /// y ambos caminos pueden darse en el mismo cierre de la app.
  bool _disposed = false;

  @override
  Future<void> load(String url) async {
    await _player.setUrl(url);
  }

  @override
  Future<void> play() => _player.play();

  @override
  Future<void> pause() => _player.pause();

  @override
  Future<void> seek(Duration position) => _player.seek(position);

  @override
  Future<void> setVolume(double volume) => _player.setVolume(volume);

  @override
  bool get playing => _player.playing;

  @override
  Duration get position => _player.position;

  @override
  void setOnTrackEnded(void Function() onTrackEnded) {
    _onTrackEnded = onTrackEnded;
  }

  @override
  Future<void> dispose() async {
    if (_disposed) {
      return;
    }
    _disposed = true;
    await _processingStateSubscription.cancel();
    await _player.dispose();
  }
}
