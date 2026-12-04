import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'app/melora_app.dart';
import 'app/native_licenses.dart';
import 'playback/audio_engine_init.dart';
import 'playback/media_session/media_session_init.dart';
import 'playback/media_session/media_session_providers.dart';
import 'playback/media_session/melora_audio_handler.dart';
import 'state/real_audio_playback_provider.dart';

Future<void> main() async {
  // Hace falta antes de `runApp` para poder registrar el backend de audio
  // de Windows (ADR-0018 §2) antes de que nada construya un `AudioPlayer`.
  WidgetsFlutterBinding.ensureInitialized();
  registerNativeLicenses();
  initializeAudioEngineForPlatform();
  final MeloraAudioHandler mediaSessionHandler = await initializeMediaSession();
  runApp(
    ProviderScope(
      overrides: [
        mediaSessionHandlerProvider.overrideWithValue(mediaSessionHandler),
        sessionVolumeProvider.overrideWithValue(
          createSessionVolumeForPlatform(),
        ),
      ],
      child: const MeloraApp(),
    ),
  );
}
