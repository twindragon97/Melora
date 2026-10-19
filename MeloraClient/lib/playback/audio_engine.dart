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

  /// Arranca la reproducción de lo ya cargado.
  ///
  /// **El futuro que devuelve no completa cuando arranca el sonido.** En
  /// `just_audio` el contrato documentado dice que completa cuando la
  /// reproducción termina, se pausa o se detiene (`just_audio` 0.10.6,
  /// docstring de `AudioPlayer.play()`) -- confirmado también en la
  /// implementación: espera la respuesta de la plataforma, y ese contrato
  /// **permite** que esa respuesta no llegue hasta el final de la pista en
  /// cualquier motor, Android (ExoPlayer) incluido. Medido en emulador
  /// Android con la build anterior, eso no ocurre: `play()` resuelve pronto
  /// ahí también. Quien llame a esto **no debe esperar este futuro dentro de
  /// un límite de tiempo pensado para una operación con fin**
  /// (`RealAudioPlayback._runLoadSequence` lo emite sin esperarlo), como
  /// endurecimiento frente a lo que el contrato permite, no porque se haya
  /// observado el fallo.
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

  /// Registra [onTrackEnded] para que se llame cuando el motor termina de
  /// reproducir la fuente cargada entera (`ProcessingState.completed` en
  /// `just_audio` -- D-126: comparar posición con duración es frágil
  /// porque la duración del catálogo no coincide con la del audio real, así
  /// que esa comparación nunca se cumplía). Como mucho un suscriptor a la
  /// vez, igual que el resto de este contrato asume una sola pista en
  /// vuelo: una segunda llamada sustituye a la anterior.
  ///
  /// La documentación de `just_audio` advierte que, tras terminar, `playing`
  /// se queda en `true` -- quien use esta señal no puede apoyarse solo en
  /// [playing] para saber que el audio sigue sonando de verdad.
  void setOnTrackEnded(void Function() onTrackEnded);

  /// Volumen propio del reproductor, de 0.0 a 1.0. Independiente del volumen
  /// general del sistema operativo.
  Future<void> setVolume(double volume);

  Future<void> dispose();
}
