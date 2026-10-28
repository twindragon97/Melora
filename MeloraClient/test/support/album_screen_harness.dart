// Montaje común de `AlbumScreen` para las pruebas de acciones y de pantalla:
// sesión con servidor, relojes de la app parados y un doble de guardados.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/state/external_download_controller.dart'
    show downloadTickSchedulerProvider;
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import 'fake_album_repository.dart';
import 'fake_library_saves_repository.dart';

class AlbumSessionWithServer extends SessionController {
  @override
  SessionState build() => const SessionState.initial().copyWith(
    permissions: const <Permission>{Permission.downloadsRequest},
    server: const ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
  );
}

void sizeViewFor(WidgetTester tester, MeloraShell shell) {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
}

ThemeData themeFor(MeloraShell shell) =>
    shell == MeloraShell.desktop ? MeloraTheme.desktop() : MeloraTheme.mobile();

/// Monta `AlbumScreen(albumRef:)` y devuelve el contenedor. Con [settle] deja
/// pasar el tiempo suficiente para que la página cargue: no se usa
/// `pumpAndSettle` porque el esqueleto de carga anima sin fin.
Future<ProviderContainer> pumpAlbumScreen(
  WidgetTester tester, {
  required MeloraShell shell,
  required FakeAlbumRepository albums,
  required String albumRef,
  FakeLibrarySavesRepository? saves,
  List<Override> overrides = const <Override>[],
  bool settle = true,
}) async {
  sizeViewFor(tester, shell);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        librarySavesRepositoryProvider.overrideWithValue(
          saves ?? FakeLibrarySavesRepository(),
        ),
        sessionControllerProvider.overrideWith(AlbumSessionWithServer.new),
        albumRepositoryProvider.overrideWithValue(albums),
        ...overrides,
      ],
      child: MaterialApp(
        theme: themeFor(shell),
        home: Scaffold(body: AlbumScreen(albumRef: albumRef)),
      ),
    ),
  );
  if (settle) {
    for (int i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }
  return ProviderScope.containerOf(tester.element(find.byType(AlbumScreen)));
}
