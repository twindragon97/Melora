// U-C1 (M20 §4.1): pegar un enlace de Spotify en Search abre la importación
// directamente con esa URL (D-30), sin tarjeta de confirmación, y en escritorio
// la pantalla no usa la shell móvil.

import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/desktop_router.dart';
import 'package:melora_client/app/routing/mobile_router.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/api/spotify_imports_repository.dart'
    show spotifyImportsRepositoryProvider;
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/spotify_import.dart';
import 'package:melora_client/features/common/desktop_page.dart';
import 'package:melora_client/features/common/page_header.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/primary_button.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_playlist_view_sort_store.dart';
import '../support/fake_playlists_repository.dart';
import '../support/fake_record_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_spotify_imports_repository.dart';
import '../support/fake_token_store.dart';
import '../support/quiet_downloads_sync.dart';

const String _link =
    'https://open.spotify.com/intl-es/playlist/37i9dQZF1DX82Gpe9CVsdC?si=abc';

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

  Future<(GoRouter, ProviderContainer)> pumpApp(
    WidgetTester tester,
    MeloraShell shell,
  ) async {
    final bool isMobile = shell == MeloraShell.mobile;
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = isMobile
        ? const Size(412, 915)
        : const Size(1440, 900);
    addTearDown(tester.view.reset);

    final ProviderContainer container = ProviderContainer(
      overrides: [
        ...quietDownloadsSync,
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
        // La vista previa nunca responde: el flujo se queda en `fetching`.
        spotifyImportsRepositoryProvider.overrideWithValue(
          FakeSpotifyImportsRepository(),
        ),
        importSchedulerProvider.overrideWithValue((_, _) {}),
        handshakeRepositoryProvider.overrideWithValue(
          FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
        ),
        authRepositoryProvider.overrideWithValue(
          alwaysSucceedingAuthRepository(),
        ),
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

    final GoRouter router = isMobile
        ? buildMobileRouter()
        : buildDesktopRouter();
    addTearDown(router.dispose);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp.router(
          theme: isMobile ? MeloraTheme.mobile() : MeloraTheme.desktop(),
          routerConfig: router,
        ),
      ),
    );
    await tester.pump(const Duration(seconds: 3));
    return (router, container);
  }

  String pathOf(GoRouter router) =>
      router.routerDelegate.currentConfiguration.uri.path;

  testWidgets('móvil: pegar un enlace en Search abre la importación con esa '
      'URL', (WidgetTester tester) async {
    final (GoRouter router, ProviderContainer container) = await pumpApp(
      tester,
      MeloraShell.mobile,
    );
    router.go(Routes.search);
    await tester.pumpAndSettle();

    await tester.enterText(find.byType(TextField).first, _link);
    // La carga indeterminada anima sin fin: no se puede esperar a que pare.
    for (int i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }

    // `push`: la ubicación del router sigue siendo la de la rama, así que se
    // mide la pantalla.
    expect(find.text(AppStrings.spotifyImportTitle), findsWidgets);
    final SpotifyImportState state = container.read(importControllerProvider);
    expect(state.url, _link);
    expect(state.phase, SpotifyImportPhase.fetching);

    // Al volver, la caja de Search no conserva el enlace.
    router.pop();
    await tester.pumpAndSettle();
    expect(pathOf(router), Routes.search);
    final TextField field = tester.widget<TextField>(
      find.byType(TextField).first,
    );
    expect(field.controller!.text, isEmpty);
  });

  testWidgets('escritorio: pegar un enlace en la barra abre la importación '
      'con esa URL y sin shell móvil', (WidgetTester tester) async {
    final (GoRouter router, ProviderContainer container) = await pumpApp(
      tester,
      MeloraShell.desktop,
    );
    router.go(Routes.search);
    await tester.pumpAndSettle();

    final Finder titleBarField = find.byWidgetPredicate(
      (Widget widget) =>
          widget is TextField &&
          widget.decoration?.hintText == AppStrings.desktopSearchHint,
    );
    await tester.enterText(titleBarField, _link);
    await tester.pump(const Duration(milliseconds: 600));

    expect(pathOf(router), Routes.importSpotify);
    final SpotifyImportState state = container.read(importControllerProvider);
    expect(state.url, _link);
    expect(state.phase, SpotifyImportPhase.fetching);

    // Página de escritorio: columna central, sin la cabecera móvil con atrás.
    expect(find.byType(DesktopColumnPage), findsOneWidget);
    expect(find.byType(PageHeader), findsNothing);
  });

  testWidgets('escritorio: el formulario de importación pinta con la shell '
      'de escritorio', (WidgetTester tester) async {
    final (GoRouter router, _) = await pumpApp(tester, MeloraShell.desktop);
    router.go(Routes.importSpotify);
    await tester.pumpAndSettle();

    final Iterable<PrimaryButton> buttons = tester.widgetList<PrimaryButton>(
      find.byType(PrimaryButton),
    );
    expect(buttons, isNotEmpty);
    for (final PrimaryButton button in buttons) {
      expect(button.shell, MeloraShell.desktop);
    }
  });
}
