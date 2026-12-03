/// Arranque de `audio_service` (ADR-0047 §3). Se llama desde `main()` antes de
/// `runApp`.
library;

import 'package:audio_service/audio_service.dart';
import 'package:flutter/foundation.dart';

import 'melora_audio_handler.dart';

/// Tiempo máximo que el arranque espera a la parte nativa: si no contesta, la
/// app arranca sin controles del sistema en vez de quedarse en la splash.
const Duration mediaSessionInitTimeout = Duration(seconds: 5);

Future<MeloraAudioHandler> _initAudioService() =>
    AudioService.init<MeloraAudioHandler>(
      builder: MeloraAudioHandler.new,
      config: const AudioServiceConfig(
        androidNotificationChannelId: 'app.melora.playback',
        androidNotificationChannelName: 'Melora',
        androidNotificationIcon: 'drawable/ic_stat_melora',
        androidNotificationOngoing: false,
        androidStopForegroundOnPause: true,
      ),
    );

/// Inicializa `audio_service` y devuelve su handler. Si lanza o no contesta en
/// [timeout] (plataforma sin implementación, plugin ausente o bloqueado), la
/// app arranca igualmente con un handler sin plugin: sin controles del sistema
/// antes que no arrancar. Una inicialización que termine tarde se ignora.
/// [init] sólo se inyecta en las pruebas.
Future<MeloraAudioHandler> initializeMediaSession({
  Future<MeloraAudioHandler> Function()? init,
  Duration timeout = mediaSessionInitTimeout,
}) async {
  try {
    return await (init ?? _initAudioService)().timeout(timeout);
  } on Object catch (error, stack) {
    debugPrint(
      'MediaSession: AudioService.init falló, sin controles del '
      'sistema: $error\n$stack',
    );
    return MeloraAudioHandler();
  }
}
