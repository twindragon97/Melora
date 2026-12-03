/// Arranque de `audio_service` (ADR-0047 §3). Se llama desde `main()` antes de
/// `runApp`.
library;

import 'package:audio_service/audio_service.dart';
import 'package:flutter/foundation.dart';

import 'melora_audio_handler.dart';

/// Inicializa `audio_service` y devuelve su handler. Si lanza (plataforma sin
/// implementación, plugin ausente), la app arranca igualmente con un handler
/// sin plugin: sin controles del sistema antes que no arrancar.
Future<MeloraAudioHandler> initializeMediaSession() async {
  try {
    return await AudioService.init<MeloraAudioHandler>(
      builder: MeloraAudioHandler.new,
      config: const AudioServiceConfig(
        androidNotificationChannelId: 'app.melora.playback',
        androidNotificationChannelName: 'Melora',
        androidNotificationIcon: 'drawable/ic_stat_melora',
        androidNotificationOngoing: false,
        androidStopForegroundOnPause: true,
      ),
    );
  } on Object catch (error, stack) {
    debugPrint(
      'MediaSession: AudioService.init falló, sin controles del '
      'sistema: $error\n$stack',
    );
    return MeloraAudioHandler();
  }
}
