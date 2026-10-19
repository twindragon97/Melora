// Doble compartido de `RealAudioPlayback` (M18 P2, extraído en el arreglo de
// aislamiento entre usuarios de la auditoría de seguridad): registra qué se
// le pidió, sin tocar ningún motor de verdad. `implements` sobre la clase
// concreta basta -- solo hace falta cubrir su interfaz pública (`play`,
// `pause`, `resume`, `seek`, `position`, `stop`, `dispose`), nunca sus campos
// privados.
//
// Vive en `test/support/` porque tanto `playback_controller_test.dart` como
// `session_controller_test.dart` lo necesitan: el primero para probar las
// órdenes al motor durante una sesión, el segundo para probar que cerrar
// sesión para el motor sin construirlo de más.

import 'dart:async';

import 'package:melora_client/playback/real_audio_playback.dart';

/// [enginePosition] es la posición que el motor "de verdad" diría si se le
/// preguntara: se fija a un valor que el reloj simulado nunca daría para que
/// una prueba distinga de verdad cuál de las dos fuentes usó el controlador.
class FakeRealAudioPlayback implements RealAudioPlayback {
  final List<String> calls = <String>[];
  Duration enginePosition = Duration.zero;

  /// Lo que este doble "tiene cargado", igual que `_assetId` en el motor de
  /// verdad: lo fija [play] y lo que lo simula ([loadTrack]), lo borra
  /// [stop]. [hasLoadedTrack]/[loadedAssetId] leen de aquí -- son la
  /// autoridad que `PlaybackController._engineHasRealAudioLoaded` consulta
  /// para las órdenes al motor (pausar, reanudar, buscar, parar), no
  /// `PlaybackSessionState.track` -- esa es `_isRealTrack`, y responde una
  /// pregunta distinta (M18 bugfix 2).
  String? _loadedAssetId;

  /// Callback que `PlaybackController.build()` registró con
  /// [setOnTrackEnded]. El test lo dispara con [completeTrack] para simular
  /// que el motor de verdad terminó la pista (D-126).
  void Function()? _onTrackEnded;

  @override
  void setOnTrackEnded(void Function() onTrackEnded) {
    _onTrackEnded = onTrackEnded;
  }

  /// Volúmenes que el controlador ha pedido, en orden.
  final List<double> volumes = <double>[];

  @override
  Future<void> setVolume(double volume) async {
    volumes.add(volume);
  }

  /// Simula que el motor señaló el final de la pista cargada.
  void completeTrack() {
    _onTrackEnded?.call();
  }

  /// Callback que `PlaybackController.build()` registró con
  /// [setOnPlaybackFailed]. El test lo dispara con [failPlayback] para
  /// simular un fallo del motor (M18 revisión bugfix).
  void Function()? _onPlaybackFailed;

  @override
  void setOnPlaybackFailed(void Function() onPlaybackFailed) {
    _onPlaybackFailed = onPlaybackFailed;
  }

  /// Simula que el motor avisó de un fallo (ticket denegado, secuencia
  /// vencida, o segundo estancamiento seguido) sin olvidar él mismo la
  /// pista -- igual que el motor de verdad, que no toca `_assetId` al
  /// fallar: es `PlaybackController` quien decide llamar a [stop].
  void failPlayback() {
    _onPlaybackFailed?.call();
  }

  /// Simula, sin pasar por [play] (que en producción llama `detail_scaffold`,
  /// no `PlaybackController`), que el motor ya tiene cargada [assetId] --
  /// equivalente a que alguien ya pulsó play sobre esa pista antes de que el
  /// test ejercite el controlador.
  void loadTrack(String assetId) {
    _loadedAssetId = assetId;
  }

  @override
  Duration get position => enginePosition;

  @override
  bool get hasLoadedTrack => _loadedAssetId != null;

  @override
  String? get loadedAssetId => _loadedAssetId;

  /// Si se fija, [play] se queda a medias tras marcar [_loadedAssetId] --
  /// igual que `RealAudioPlayback.play()`, que fija su `_assetId`
  /// **síncronamente** y solo después espera el ticket por red -- hasta que
  /// el test complete esta puerta. Deja modelar en la batería la ventana que
  /// la revisión de M18 (prioridad 1) encontró entre "ya se sabe qué pista
  /// suena" y "el motor ya cargó de verdad": sin esta puerta, [play] síncrono
  /// no deja hueco para que el test intercale una orden (pausa, play de
  /// nuevo) a mitad de la carga. Mismo patrón que `loadGate` de
  /// `_FakeAudioEngine` en `real_audio_playback_test.dart`.
  Completer<void>? playGate;

  /// Aproximación a "el motor de verdad está sonando ahora mismo": la clase
  /// real no expone un booleano así (no hace falta para producción, ver
  /// `RealAudioPlayback.hasLoadedTrack` vs. "está sonando"), pero el doble sí
  /// puede modelarlo porque solo tiene que responder una pregunta de prueba.
  /// Se pone a `true` cuando [play] por fin termina de "cargar" (tras
  /// [playGate], si la hay) -- el punto en el que el motor real ya emitió su
  /// `play()` -- y a `false` con [pause]/[stop]. Sirve para que una prueba de
  /// la ventana de la prioridad 1 (M18) distinga "la pausa de verdad calló el
  /// motor" de "la pausa llegó antes de que hubiera nada que callar, y el
  /// motor se puso a sonar igual cuando la carga terminó".
  bool isAudiblyPlaying = false;

  /// Lo que [hasPlayedLongEnough] devuelve. En el motor de verdad esto sale
  /// de un reloj de pared comparado contra `minimumRealPlaybackDuration`
  /// (D-139); el doble no modela tiempo real -- la prueba fija este campo
  /// directamente antes de [failPlayback] o antes de llamar a [play] con
  /// otra pista, según qué tramo quiera simular que sí sonó de verdad.
  /// Por defecto `false`: un doble recién creado no ha hecho sonar nada,
  /// igual que `RealAudioPlayback` antes de su primer `play()`.
  @override
  bool hasPlayedLongEnough = false;

  /// Lo que [hasProgressedSignificantly] devuelve. En el motor de verdad
  /// esto refleja si algún tick del vigía vio avanzar la posición, por
  /// encima de `significantPlaybackProgress`, desde el último [play]
  /// público (M18 revisión, hallazgo alto: un reloj de pared no sirve para
  /// distinguir un fallo sin sonar de un estancamiento a mitad de pista;
  /// endurecido por el hallazgo medio de la auditoría de seguridad: ni
  /// cualquier avance de un tick a otro basta, tiene que alcanzar el
  /// umbral). El doble no modela el vigía -- la prueba fija este campo
  /// directamente, igual que [hasPlayedLongEnough], antes de [failPlayback]
  /// o antes de llamar a [play] con otra pista. Por defecto `false`: un
  /// doble recién creado no ha hecho progresar nada.
  @override
  bool hasProgressedSignificantly = false;

  @override
  Future<void> play({required String baseUrl, required String assetId}) async {
    calls.add('play:$assetId');
    _loadedAssetId = assetId;
    // Igual que `RealAudioPlayback.play()`, que fija `_playbackStartedAt =
    // null` y `_hasProgressedSignificantly = false` al principio de cada
    // intento (D-139, M18 revisión): un intento recién arrancado no ha
    // sonado ni progresado todavía. La prueba que quiera simular que sí
    // llegó a sonar fija [hasPlayedLongEnough]/[hasProgressedSignificantly]
    // en `true` después de este punto, no antes.
    hasPlayedLongEnough = false;
    hasProgressedSignificantly = false;
    final Completer<void>? gate = playGate;
    if (gate != null) {
      await gate.future;
    }
    isAudiblyPlaying = true;
  }

  @override
  Future<void> pause() async {
    calls.add('pause');
    isAudiblyPlaying = false;
  }

  @override
  Future<void> resume() async {
    calls.add('resume');
    isAudiblyPlaying = true;
  }

  /// Simula `RealAudioPlayback.restartLoadedTrack()` (defecto confirmado,
  /// revisión de hoy): rearma [hasPlayedLongEnough] como lo haría el reloj
  /// de pared real tras reemitir `play()` -- pero **no** toca
  /// [hasProgressedSignificantly], igual que el motor de verdad, porque esa
  /// pregunta sigue siendo "¿sonó lo bastante de esta pista desde que se pidió?",
  /// y repetir-una sigue siendo la misma petición.
  @override
  Future<void> restartLoadedTrack() async {
    calls.add('restart');
    hasPlayedLongEnough = false;
    isAudiblyPlaying = true;
  }

  @override
  Future<void> seek(Duration position) async {
    calls.add('seek:${position.inMilliseconds}');
  }

  @override
  Future<void> stop() async {
    calls.add('stop');
    _loadedAssetId = null;
    isAudiblyPlaying = false;
  }

  @override
  Future<void> dispose() async {
    calls.add('dispose');
  }
}
