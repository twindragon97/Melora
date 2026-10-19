/// Inicialización del motor de audio por plataforma (ADR-0018 §2).
///
/// **Windows**: registra `just_audio_media_kit` (libmpv) antes de que se
/// construya el primer `AudioPlayer`. **Android no se toca aquí**: su
/// `setAndroidAudioAttributes()` no está implementado en media_kit (ADR-0018
/// §6), así que Android debe quedarse en el backend por defecto de
/// `just_audio` (ExoPlayer). Llamar a esto en cualquier otra plataforma no
/// hace nada -- `JustAudioMediaKit.ensureInitialized` ya es un no-op fuera de
/// Linux/Windows --, pero la comprobación de plataforma de fuera deja la
/// intención explícita en vez de confiar solo en ese no-op interno.
library;

import 'package:just_audio_media_kit/just_audio_media_kit.dart';

import '../app/layout_resolver.dart';

void initializeAudioEngineForPlatform() {
  // Regla dura de `layout_resolver.dart`: ningún otro fichero consulta
  // `dart:io`'s `Platform` directamente. `LayoutResolver.platformName()` ya
  // resuelve esto para la cabecera `X-Melora-Client`; se reutiliza aquí en
  // vez de volver a importar `dart:io`.
  if (LayoutResolver.platformName() == 'windows') {
    // `title` es el nombre de la ventana/proceso nativo de libmpv, que es el
    // que lista el mezclador de volumen de Windows. Debe fijarse antes de
    // crear el primer reproductor (se lee en `MediaKitPlayer`).
    JustAudioMediaKit.title = 'Melora';
    JustAudioMediaKit.ensureInitialized(windows: true, android: false);
  }
}
