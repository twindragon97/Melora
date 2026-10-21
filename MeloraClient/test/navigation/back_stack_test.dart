// El "atrás" de móvil tiene que devolver a donde se estaba.
//
// En móvil cada pestaña tiene su propia pila: entrar a una pantalla con `go`
// la vacía y el botón de volver acaba saltando a Home
// (`detail_scaffold.dart#_BackButton`). Estas pruebas fijan los dos caminos
// donde eso pasaba de verdad.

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
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import 'package:melora_client/data/api/playlists_repository.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/fake_playlists_repository.dart';
import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_playlist_view_sort_store.dart';
import '../support/fake_record_store.dart';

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

void main() {
  setUpAll(_loadFonts);

  Future<GoRouter> pumpMobileApp(WidgetTester tester) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(412, 915);
    addTearDown(tester.view.reset);

    final ProviderContainer container = ProviderContainer(
      overrides: [
        ...quietDownloadsSync,
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
        importSchedulerProvider.overrideWithValue((_, _) {}),
        handshakeRepositoryProvider.overrideWithValue(
          FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
        ),
        authRepositoryProvider.overrideWithValue(
          alwaysSucceedingAuthRepository(),
        ),
        // M4 paso 8: ver la misma nota en `routes_test.dart`.
        tokenStoreProvider.overrideWithValue(FakeTokenStore()),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        playlistViewSortStoreProvider.overrideWithValue(
          FakePlaylistViewSortStore(),
        ),
        likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
        savedAlbumsViewStoreProvider.overrideWithValue(
          FakeSavedAlbumsViewStore(),
        ),
        followedArtistsViewStoreProvider.overrideWithValue(
          FakeFollowedArtistsViewStore(),
        ),
        playlistsRepositoryProvider.overrideWithValue(
          FakePlaylistsRepository(),
        ),
      ],
    );
    addTearDown(container.dispose);
    // `signIn` ya no acepta sesión sin `server` conectado (B1, revisión M3).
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
    await tester.pump(const Duration(seconds: 3));
    return router;
  }

  String locationOf(GoRouter router) =>
      router.routerDelegate.currentConfiguration.uri.toString();

  testWidgets('crear una playlist deja el camino de vuelta a Biblioteca', (
    WidgetTester tester,
  ) async {
    final GoRouter router = await pumpMobileApp(tester);
    router.go(Routes.libraryPlaylists);
    await tester.pumpAndSettle();

    await tester.tap(find.text(AppStrings.playlistCreate));
    await tester.pumpAndSettle();

    // El formulario, no la pantalla de "playlist no encontrada": en móvil
    // `/playlist/new` llegó a quedar capturado por el `/playlist/:id` de otra
    // rama, que lo tomaba por una playlist llamada "new".
    expect(find.text(AppStrings.createPlaylist), findsWidgets);
    expect(find.byType(EditableText), findsWidgets);

    await tester.enterText(find.byType(EditableText).first, 'Prueba');
    await tester.pumpAndSettle();
    await tester.tap(find.text(AppStrings.createPlaylist).last);
    await tester.pumpAndSettle();

    // Se está viendo la playlist recién creada, ya no el formulario...
    expect(find.text('Prueba'), findsWidgets);
    expect(find.text(AppStrings.playlistNameLabel.toUpperCase()), findsNothing);

    // ...y volver atrás lleva al índice de playlists, no a Home.
    expect(router.routerDelegate.canPop(), isTrue);
    router.pop();
    await tester.pumpAndSettle();
    expect(find.text(AppStrings.libraryPlaylists), findsWidgets);
    expect(find.text(AppStrings.homeGreetingTitle('Joel')), findsNothing);
  });

  testWidgets('importar de Spotify se abre encima de la rama de origen', (
    WidgetTester tester,
  ) async {
    // La ruta estaba registrada en dos ramas a la vez, así que entrar desde
    // Biblioteca cambiaba de pestaña sin motivo.
    final GoRouter router = await pumpMobileApp(tester);
    router.go(Routes.libraryPlaylists);
    await tester.pumpAndSettle();

    await tester.tap(find.text(AppStrings.importSpotifyAction));
    await tester.pumpAndSettle();

    expect(find.text(AppStrings.spotifyImportTitle), findsWidgets);
    expect(router.routerDelegate.canPop(), isTrue);

    router.pop();
    await tester.pumpAndSettle();
    expect(locationOf(router), Routes.libraryPlaylists);
  });
}
