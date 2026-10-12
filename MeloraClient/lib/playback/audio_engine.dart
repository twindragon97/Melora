/// Contrato mínimo que `RealAudioPlayback` necesita de un decoder real
/// (ADR-0018, M17 P7).
///
/// Separado de `just_audio` a propósito: `flutter test` no tiene detrás una
/// implementación nativa de `just_audio` (ni `just_audio_windows` ni
/// `just_audio_media_kit` registran nada en ese entorno), así que construir
/// un `AudioPlayer` de verdad en una prueba unitaria falla con
/// `MissingPluginException`. Las pruebas de `RealAudioPlayback` inyectan una
/// implementación falsa de esta interfaz; solo `JustAudioEngine`
/// (`just_audio_engine.dart`) importa `package:just_audio`.
library;

/// Decoder y transporte de un único audio a la vez. Sin cola: M18 decide si
/// hace falta más de una pista en vuelo.
abstract class AudioEngine {
  /// Carga [url] como fuente nueva. Sustituye lo que estuviera cargado antes
  /// (si lo había) sin crear un segundo reproductor.
  Future<void> load(String url);

  Future<void> play();

  Future<void> pause();

  /// Reposiciona dentro de la fuente ya cargada. Hace falta llamarlo
  /// siempre tras [load] si la posición no debe reiniciarse a cero
  /// (ADR-0018 §6: `load()` no se comporta igual en los dos motores -- este
  /// contrato no esconde esa diferencia, la hace explícita para quien
  /// orquesta).
  Future<void> seek(Duration position);

  /// Si el motor cree que está reproduciendo ahora mismo. No implica que
  /// estén llegando bytes nuevos -- un corte de red puede dejarlo en `true`
  /// mientras el búfer dura.
  bool get playing;

  /// Posición actual, de lectura síncrona.
  Duration get position;

  Future<void> dispose();
}
