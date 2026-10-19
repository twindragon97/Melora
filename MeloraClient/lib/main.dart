import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'app/melora_app.dart';
import 'playback/audio_engine_init.dart';
import 'state/real_audio_playback_provider.dart';

void main() {
  // Hace falta antes de `runApp` para poder registrar el backend de audio
  // de Windows (ADR-0018 §2) antes de que nada construya un `AudioPlayer`.
  WidgetsFlutterBinding.ensureInitialized();
  initializeAudioEngineForPlatform();
  runApp(
    ProviderScope(
      overrides: [
        sessionVolumeProvider.overrideWithValue(
          createSessionVolumeForPlatform(),
        ),
      ],
      child: const MeloraApp(),
    ),
  );
}
