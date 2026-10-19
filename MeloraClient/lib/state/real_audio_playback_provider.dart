/// Cableado Riverpod de la reproducción real (M17 P7, ADR-0018).
///
/// Vive en `state/` y no en `playback/` a propósito: es el único fichero de
/// este bloque que conoce `ToastController` y `AppStrings` -- el paquete de
/// reproducción (`playback/`) no depende de `ui/`, igual que
/// `PlaybackController` tampoco importa nada de audio real (ver el
/// docstring de `playback_controller.dart`).
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/media_tickets_repository.dart';
import '../playback/audio_engine.dart';
import '../playback/just_audio_engine.dart';
import '../playback/real_audio_playback.dart';
import '../playback/session_volume.dart';
import '../ui/strings/app_strings.dart';
import 'toast_controller.dart';

/// Un único `AudioPlayer` para toda la app (`real_audio_playback.dart`
/// explica por qué uno basta para P7). Vive mientras viva el contenedor de
/// providers raíz.
final Provider<AudioEngine> audioEngineProvider = Provider<AudioEngine>((
  Ref ref,
) {
  final JustAudioEngine engine = JustAudioEngine();
  ref.onDispose(() => unawaited(engine.dispose()));
  return engine;
});

final Provider<RealAudioPlayback> realAudioPlaybackProvider =
    Provider<RealAudioPlayback>((Ref ref) {
      return RealAudioPlayback(
        engine: ref.watch(audioEngineProvider),
        ticketsRepository: ref.watch(mediaTicketsRepositoryProvider),
        onPlaybackFailed: () => ref
            .read(toastControllerProvider.notifier)
            .show(AppStrings.playbackFailed),
      );
    });

/// Pide el ticket de [assetId] sobre el servidor de la sesión activa y lo
/// reproduce.
///
/// Único sitio que junta las dos cosas que hacen falta para arrancar audio
/// real -- el `assetId` y el `baseUrl` de la sesión -- y que antes solo
/// resolvía `_playRealAudioIfAvailable` (`detail_scaffold.dart`). El
/// reintento tras un fallo (`PlaybackController.togglePlayPause` en
/// `PlaybackState.error`) necesita exactamente la misma guarda, así que
/// vive aquí en vez de copiarse: cualquier otro disparador futuro tiene ya
/// un sitio al que llamar en vez de otra copia.
/// `PlaybackController.startRealAudioIfAvailable` (encadenar la cola con
/// `next()`/`previous()`, y desde la segunda pieza del arreglo también el
/// Play grande de álbum/playlist y tocar una pista en la cola) ya es uno de
/// esos disparadores.
///
/// Toma [readBaseUrl] y [readPlayer] en vez de un `Ref` directamente: `Ref`
/// (controladores) y `WidgetRef` (widgets) declaran `read` con la misma
/// firma, pero no comparten una superclase pública con la que tipar un
/// parámetro único -- `ProviderListenable`, el tipo que haría falta para un
/// lector genérico, tampoco lo exporta `flutter_riverpod` en esta versión.
/// Recibir dos funciones en vez de un `Ref` es lo que deja que
/// `detail_scaffold.dart` (que solo tiene `WidgetRef`) y
/// `PlaybackController` (que solo tiene `Ref`) llamen a la misma guarda sin
/// copiarla.
///
/// No-op si no hay servidor conectado (sin `baseUrl` no hay a quién
/// pedirle el ticket) -- mismo criterio que ya aplicaba
/// `_playRealAudioIfAvailable`.
Future<void> playRealAudioForAsset({
  required String? Function() readBaseUrl,
  required RealAudioPlayback Function() readPlayer,
  required String assetId,
}) async {
  final String? baseUrl = readBaseUrl();
  if (baseUrl == null) {
    return;
  }
  await readPlayer().play(baseUrl: baseUrl, assetId: assetId);
}

/// Volumen de la sesión del sistema (ADR-0026). Nulo por defecto -- también en
/// pruebas --; `main.dart` lo sustituye en Windows.
final Provider<SessionVolume?> sessionVolumeProvider = Provider<SessionVolume?>(
  (Ref ref) => null,
);
