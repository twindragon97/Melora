// M31 P6 (ADR-0047 §9.2): al pedir la salida, la sesión multimedia del
// sistema se desmonta ANTES de liberar el motor de audio.

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/melora_app.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/playback/media_session/media_session_providers.dart';
import 'package:melora_client/playback/media_session/melora_audio_handler.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_real_audio_playback.dart';
import '../support/fake_signed_in_session.dart';
import '../support/fake_token_store.dart';

class _OrderedHandler extends MeloraAudioHandler {
  _OrderedHandler(this.events);
  final List<String> events;

  @override
  void tearDown() {
    events.add('tearDown');
    super.tearDown();
  }
}

class _OrderedEngine extends FakeRealAudioPlayback {
  _OrderedEngine(this.events);
  final List<String> events;

  @override
  Future<void> dispose() async {
    events.add('engine.dispose');
    await super.dispose();
  }
}

class _IdleSession extends FakeSignedInSession {
  // Sin usuario: la app se queda en el login y no monta la portada (que
  // lanzaría peticiones).
  @override
  SessionState build() {
    FakeSignedInSession.userId = null;
    return super.build();
  }

  @override
  Future<void> resume() async {}
}

void main() {
  testWidgets(
    'onExitRequested tears the media session down before the engine',
    (WidgetTester tester) async {
      tester.view.physicalSize = const Size(1600, 1000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final List<String> events = <String>[];
      final ProviderContainer container = ProviderContainer(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
          sessionControllerProvider.overrideWith(_IdleSession.new),
          tokenStoreProvider.overrideWithValue(FakeTokenStore()),
          mediaSessionHandlerProvider.overrideWithValue(
            _OrderedHandler(events),
          ),
          realAudioPlaybackProvider.overrideWithValue(_OrderedEngine(events)),
        ],
      );
      addTearDown(container.dispose);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: const MeloraApp(),
        ),
      );
      await tester.pump(const Duration(seconds: 3));

      await tester.binding.handleRequestAppExit();

      expect(events, <String>['tearDown', 'engine.dispose']);
    },
  );
}
