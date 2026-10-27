// D-261: una copia guardada de un álbum de YouTube Music tiene una sola
// página, la externa. `/catalog/album/:id` salta con `replace` cuando el
// detalle trae `browse_id`, en los dos shells; sin él, la pantalla del
// catálogo se queda.

import 'dart:async';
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
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/api/search_responses.dart'
    show ExternalAlbumPage;
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/catalog/catalog_album_screen.dart';
import 'package:melora_client/features/search/desktop_search_screen.dart';
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/features/search/search_screen.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_catalog_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_playlist_view_sort_store.dart';
import '../support/fake_playlists_repository.dart';
import '../support/fake_record_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_token_store.dart';
import '../support/quiet_downloads_sync.dart';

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

Future<GoRouter> _pumpApp(
  WidgetTester tester, {
  required MeloraShell shell,
}) async {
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
      playlistsRepositoryProvider.overrideWithValue(FakePlaylistsRepository()),
      catalogRepositoryProvider.overrideWithValue(
        FakeCatalogRepository(
          getAlbumHandler: ({required baseUrl, required albumId}) async =>
              AlbumDetailSuccess(
                buildAlbumDetailResponse(
                  id: albumId,
                  browseId: albumId == 'copy-1' ? 'MPREb_copy' : null,
                ),
              ),
        ),
      ),
      externalPageRepositoryProvider.overrideWithValue(
        FakeExternalPageRepository(
          albumResult: const ExternalPageFailure<ExternalAlbumPage>(
            ExternalPageError.network,
          ),
        ),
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

  final GoRouter router = isMobile ? buildMobileRouter() : buildDesktopRouter();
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
  return router;
}

Future<void> _pumpFrames(WidgetTester tester) async {
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

void main() {
  setUpAll(_loadFonts);

  final Map<MeloraShell, Type> searchScreenOf = <MeloraShell, Type>{
    MeloraShell.mobile: SearchScreen,
    MeloraShell.desktop: DesktopSearchScreen,
  };

  // Escritorio navega con `go` y el historial de la barra de título, no con
  // push/pop: la redirección debe sustituir la entrada, no añadir otra.
  testWidgets('escritorio: Atrás desde la página externa de una copia vuelve '
      'a Search y Adelante a la externa', (WidgetTester tester) async {
    final GoRouter router = await _pumpApp(
      tester,
      shell: MeloraShell.desktop,
    );
    router.go(Routes.search);
    await tester.pumpAndSettle();

    router.go(Routes.catalogAlbum('copy-1'));
    await _pumpFrames(tester);
    expect(find.byType(ExternalAlbumScreen), findsOneWidget);

    await tester.tap(find.byIcon(Icons.chevron_left_rounded).first);
    await _pumpFrames(tester);
    expect(find.byType(DesktopSearchScreen), findsOneWidget);
    expect(find.byType(ExternalAlbumScreen), findsNothing);
    expect(find.byType(CatalogAlbumScreen), findsNothing);

    await tester.tap(find.byIcon(Icons.chevron_right_rounded).first);
    await _pumpFrames(tester);
    expect(find.byType(ExternalAlbumScreen), findsOneWidget);
    expect(find.byType(CatalogAlbumScreen), findsNothing);
  });

  for (final MeloraShell shell in searchScreenOf.keys) {
    final Type searchScreen = searchScreenOf[shell]!;
    group(shell.name, () {
      testWidgets('copia guardada: aterriza en la página externa y Atrás '
          'vuelve a Search', (WidgetTester tester) async {
        final GoRouter router = await _pumpApp(tester, shell: shell);
        router.go(Routes.search);
        await tester.pumpAndSettle();
        expect(find.byType(searchScreen), findsOneWidget);

        unawaited(router.push(Routes.catalogAlbum('copy-1')));
        await _pumpFrames(tester);

        expect(find.byType(ExternalAlbumScreen), findsOneWidget);
        expect(find.byType(CatalogAlbumScreen), findsNothing);
        router.pop();
        await tester.pumpAndSettle();

        expect(find.byType(searchScreen), findsOneWidget);
        expect(find.byType(ExternalAlbumScreen), findsNothing);
        expect(find.byType(CatalogAlbumScreen), findsNothing);
      });

      testWidgets('álbum que no es copia: se queda en el catálogo', (
        WidgetTester tester,
      ) async {
        final GoRouter router = await _pumpApp(tester, shell: shell);
        router.go(Routes.search);
        await tester.pumpAndSettle();

        unawaited(router.push(Routes.catalogAlbum('plain-1')));
        await _pumpFrames(tester);

        expect(find.byType(CatalogAlbumScreen), findsOneWidget);
        expect(find.byType(ExternalAlbumScreen), findsNothing);
      });
    });
  }
}
