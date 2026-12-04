// Regresión: reproducir una pista que no está en el catálogo simulado de
// M0 (como cualquier pista real del servidor) dejaba el mini-player sin
// dibujarse, porque `_MiniPlayer` solo buscaba la pista ahí. `playTrack`
// ahora puede recibir la `Track` que ya tiene a mano quien llama y la
// guarda en `PlaybackSessionState`; el mini-player la usa primero y solo
// cae al catálogo simulado si nadie se la dio.

import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/mobile_router.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/quiet_downloads_sync.dart';
import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_token_store.dart';
import '../support/fake_record_store.dart';

/// Una pista que nunca está en el catálogo simulado de M0 -- igual que
/// cualquier pista que de verdad viene del servidor.
const Track _serverOnlyTrack = Track(
  id: 'server-track-not-in-mock-catalog',
  title: 'Server Only Song',
  artistId: 'server-artist-1',
  artistName: 'Server Artist',
  albumId: 'server-album-1',
  albumName: 'Server Album',
  duration: Duration(minutes: 3),
  artworkId: 'server-track-not-in-mock-catalog',
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'lossless',
);

/// Sin esto, el motor de pruebas mide el texto con su fuente cuadrada, más
/// ancha que Plus Jakarta Sans, y la barra de navegación se desborda.
Future<void> _loadFonts() async {
  final FontLoader jakarta = FontLoader('PlusJakartaSans');
  for (final FileSystemEntity file in Directory('assets/fonts').listSync()) {
    if (!file.path.endsWith('.ttf')) {
      continue;
    }
    final Uint8List bytes = File(file.path).readAsBytesSync();
    jakarta.addFont(Future<ByteData>.value(ByteData.view(bytes.buffer)));
  }
  await jakarta.load();
}

Future<ProviderContainer> _signedIn() async {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      ...quietDownloadsSync,
      platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      // El corazón del reproductor pide `contains` al cambiar de pista (M10 C3).
      librarySavesRepositoryProvider.overrideWithValue(
        FakeLibrarySavesRepository(),
      ),
      downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
      serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
      ),
      authRepositoryProvider.overrideWithValue(
        alwaysSucceedingAuthRepository(),
      ),
      tokenStoreProvider.overrideWithValue(FakeTokenStore()),
      listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
    ],
  );
  await container
      .read(sessionControllerProvider.notifier)
      .connect('https://melora.test');
  await container
      .read(sessionControllerProvider.notifier)
      .signIn(
        username: 'joel',
        password: 'irrelevant-password',
        rememberDevice: true,
      );
  return container;
}

Future<GoRouter> _pumpHome(
  WidgetTester tester,
  ProviderContainer container,
) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(412, 915);
  addTearDown(tester.view.reset);

  final GoRouter router = buildMobileRouter();
  addTearDown(router.dispose);

  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        theme: MeloraTheme.mobile(),
        routerConfig: router,
      ),
    ),
  );
  await tester.pump(const Duration(seconds: 1));
  router.go(Routes.home);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
  return router;
}

void main() {
  setUpAll(_loadFonts);

  testWidgets(
    'con una Track en el estado, el mini-player se dibuja aunque el '
    'catálogo simulado no la conozca',
    (WidgetTester tester) async {
      final ProviderContainer container = await _signedIn();
      addTearDown(container.dispose);
      await _pumpHome(tester, container);

      container
          .read(playbackControllerProvider.notifier)
          .playTrack(_serverOnlyTrack.id, track: _serverOnlyTrack);
      await tester.pump();

      expect(tester.takeException(), isNull);
      expect(find.text(_serverOnlyTrack.title), findsOneWidget);
      expect(find.text(_serverOnlyTrack.artistName), findsOneWidget);
    },
  );

  testWidgets(
    'sin Track en el estado, el mini-player sigue cayendo al catálogo '
    'simulado (compatibilidad hacia atrás)',
    (WidgetTester tester) async {
      final ProviderContainer container = await _signedIn();
      addTearDown(container.dispose);
      await _pumpHome(tester, container);

      container
          .read(playbackControllerProvider.notifier)
          .playTrack('track-back-in-black');
      await tester.pump();

      expect(tester.takeException(), isNull);
      // Puede aparecer más de una vez (la lista de la Home y el
      // mini-player): basta con que siga dibujándose, que es lo único que
      // este caso comprueba.
      expect(find.text('Back in Black'), findsWidgets);
    },
  );

  testWidgets(
    'el botón play/pausa del mini-player anuncia Pause al sonar y Play en '
    'pausa',
    (WidgetTester tester) async {
      final SemanticsHandle semantics = tester.ensureSemantics();
      final ProviderContainer container = await _signedIn();
      addTearDown(container.dispose);
      await _pumpHome(tester, container);

      container
          .read(playbackControllerProvider.notifier)
          .playTrack(_serverOnlyTrack.id, track: _serverOnlyTrack);
      await tester.pump();

      expect(
        container.read(playbackControllerProvider).playbackState,
        PlaybackState.playing,
      );
      expect(find.bySemanticsLabel(AppStrings.playerPause), findsOneWidget);

      container.read(playbackControllerProvider.notifier).togglePlayPause();
      await tester.pump();

      expect(
        container.read(playbackControllerProvider).playbackState,
        isNot(PlaybackState.playing),
      );
      expect(find.bySemanticsLabel(AppStrings.playerPause), findsNothing);
      expect(find.bySemanticsLabel(AppStrings.actionPlay), findsOneWidget);
      semantics.dispose();
    },
  );
}
