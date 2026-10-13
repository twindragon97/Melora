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

  @override
  Future<void> play({required String baseUrl, required String assetId}) async {
    calls.add('play:$assetId');
    _loadedAssetId = assetId;
  }

  @override
  Future<void> pause() async {
    calls.add('pause');
  }

  @override
  Future<void> resume() async {
    calls.add('resume');
  }

  @override
  Future<void> seek(Duration position) async {
    calls.add('seek:${position.inMilliseconds}');
  }

  @override
  Future<void> stop() async {
    calls.add('stop');
    _loadedAssetId = null;
  }

  @override
  Future<void> dispose() async {
    calls.add('dispose');
  }
}
