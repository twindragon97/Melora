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
        onPlaybackFailed: () =>
            ref.read(toastControllerProvider.notifier).show(
              AppStrings.playbackFailed,
            ),
      );
    });
