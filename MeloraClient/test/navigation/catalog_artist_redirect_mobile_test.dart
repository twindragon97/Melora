// R1 (revisión M10 v2): `/catalog/artist/:id` vive sólo en la rama de
// Biblioteca y salta con `replace` a `/external/artist/:id`, que está
// duplicada en las cuatro ramas. Con el router móvil de verdad: de qué
// pestaña se sale, dónde se aterriza y qué hace Atrás.

import 'dart:async';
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
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/search_responses.dart' show ExternalArtistPage;
import 'package:melora_client/features/catalog/catalog_artist_screen.dart';
import 'package:melora_client/features/search/external_artist_screen.dart';
import 'package:melora_client/features/search/search_screen.dart';
import 'package:melora_client/features/shell/mobile_shell.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import 'package:melora_client/data/api/playlists_repository.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/fake_catalog_repository.dart';
import '../support/fake_external_page_repository.dart';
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

  Future<GoRouter> pumpMobileApp(
    WidgetTester tester, {
    Map<String, dynamic>? artistBody,
  }) async {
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
        catalogRepositoryProvider.overrideWithValue(
          FakeCatalogRepository(
            getArtistHandler: ({required baseUrl, required artistId}) async =>
                artistBody != null
                ? ArtistDetailSuccess(ArtistDetailResponse.fromJson(artistBody))
                : const ArtistDetailSuccess(
                    ArtistDetailResponse(
                      id: 'artist-A',
                      name: 'Test Artist',
                      albums: <AlbumSummaryResponse>[],
                      canFollowArtist: true,
                      youtubeMusicBrowseId: 'UCabc',
                      onYourServer: null,
                    ),
                  ),
          ),
        ),
        externalPageRepositoryProvider.overrideWithValue(
          FakeExternalPageRepository(
            artistResult: const ExternalPageFailure<ExternalArtistPage>(
              ExternalPageError.network,
            ),
          ),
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


  int activeTab(WidgetTester tester) => tester
      .widget<MobileShell>(find.byType(MobileShell))
      .navigationShell
      .currentIndex;

  testWidgets('artista del catálogo con canal desde Search: aterriza en la '
      'página viva y Atrás vuelve a Search', (WidgetTester tester) async {
    final GoRouter router = await pumpMobileApp(tester);
    router.go(Routes.search);
    await tester.pumpAndSettle();
    expect(find.byType(SearchScreen), findsOneWidget);
    final int searchTab = activeTab(tester);

    // Lo que hace la fila de «On your server» de Search.
    unawaited(
      GoRouter.of(
        tester.element(find.byType(SearchScreen)),
      ).push(Routes.catalogArtist('artist-A')),
    );
    for (int i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }

    expect(find.byType(ExternalArtistScreen), findsOneWidget);
    expect(find.byType(CatalogArtistScreen), findsNothing);
    final int tabAfterRedirect = activeTab(tester);

    router.pop();
    await tester.pumpAndSettle();

    expect(find.byType(SearchScreen), findsOneWidget);
    expect(find.byType(ExternalArtistScreen), findsNothing);
    expect(
      <int>[tabAfterRedirect, activeTab(tester)],
      <int>[searchTab, searchTab],
      reason: 'ni el salto ni Atrás deben cambiar de pestaña',
    );
  });

  // C10 (M24d-2): A fusionado en B. El servidor devuelve B y añade
  // `redirected_from: "A"` sólo si hay redirección (la clave falta si no).
  Future<void> openArtistA(WidgetTester tester, GoRouter router) async {
    router.go(Routes.search);
    await tester.pumpAndSettle();
    unawaited(
      GoRouter.of(
        tester.element(find.byType(SearchScreen)),
      ).push(Routes.catalogArtist('artist-A')),
    );
    for (int i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  testWidgets('artista fusionado (redirected_from == id pedido): salta a la '
      'página viva', (WidgetTester tester) async {
    final GoRouter router = await pumpMobileApp(
      tester,
      artistBody: <String, dynamic>{
        'id': 'artist-B',
        'name': 'Merged Artist',
        'albums': <Object?>[],
        'youtube_music_browse_id': 'UCabc',
        'redirected_from': 'artist-A',
      },
    );
    await openArtistA(tester, router);

    expect(find.byType(ExternalArtistScreen), findsOneWidget);
    expect(find.byType(CatalogArtistScreen), findsNothing);
  });

  testWidgets('ids distintos y sin redirected_from: no salta (el detalle es '
      'de otra ruta)', (WidgetTester tester) async {
    final GoRouter router = await pumpMobileApp(
      tester,
      artistBody: <String, dynamic>{
        'id': 'artist-B',
        'name': 'Other Artist',
        'albums': <Object?>[],
        'youtube_music_browse_id': 'UCabc',
      },
    );
    await openArtistA(tester, router);

    expect(find.byType(ExternalArtistScreen), findsNothing);
    expect(find.byType(CatalogArtistScreen), findsOneWidget);
  });
}
