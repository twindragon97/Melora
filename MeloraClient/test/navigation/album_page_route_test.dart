// Vista única de álbum: `/albums/:ref` en los dos shells (unified-album-view
// §4.1-§4.3). `:` sobrevive a go_router y una canónica distinta de la pedida
// se sustituye una sola vez, sin dejar una entrada de paso en el historial.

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
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/album/album_screen.dart' as unified;
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/features/search/desktop_search_screen.dart';
import 'package:melora_client/features/search/search_screen.dart';
import 'package:melora_client/features/shell/desktop_title_bar.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/error_state.dart';

import '../support/album_page_json.dart';
import '../support/fake_album_repository.dart';
import '../support/fake_auth_repository.dart';
import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_playlist_view_sort_store.dart';
import '../support/fake_playlists_repository.dart';
import '../support/fake_record_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_token_store.dart';
import '../support/quiet_downloads_sync.dart';

const String _ytmRef = 'ytm:MPREb_x';
const String _copyUuid = 'copy-uuid-1';
const String _serverOnlyUuid = 'server-uuid-1';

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

ExternalPageResult<AlbumPage> _page(Map<String, dynamic> json) =>
    ExternalPageSuccess<AlbumPage>(AlbumPage.fromJson(json));

FakeAlbumRepository _albums() =>
    FakeAlbumRepository(<String, ExternalPageResult<AlbumPage>>{
      _ytmRef: _page(
        albumPageJson(
          source: 'youtube_music',
          canonicalRef: _ytmRef,
          albumId: null,
          browseId: 'MPREb_x',
          title: 'Live Album',
        ),
      ),
      _copyUuid: _page(
        albumPageJson(
          source: 'copy',
          canonicalRef: _ytmRef,
          albumId: _copyUuid,
          browseId: 'MPREb_x',
          title: 'Live Album',
        ),
      ),
      _serverOnlyUuid: _page(
        albumPageJson(
          canonicalRef: _serverOnlyUuid,
          albumId: _serverOnlyUuid,
          title: 'Server Album',
          downloadSummary: downloadSummaryJson(total: 7, available: 1),
        ),
      ),
    });

Future<GoRouter> _pumpApp(
  WidgetTester tester, {
  required MeloraShell shell,
  required FakeAlbumRepository albums,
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
      albumRepositoryProvider.overrideWithValue(albums),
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

String _shownRef(WidgetTester tester) => tester
    .widget<unified.AlbumScreen>(find.byType(unified.AlbumScreen))
    .albumRef;

void main() {
  setUpAll(_loadFonts);

  final Map<MeloraShell, Type> searchScreenOf = <MeloraShell, Type>{
    MeloraShell.mobile: SearchScreen,
    MeloraShell.desktop: DesktopSearchScreen,
  };

  // Escritorio navega con `go` y el historial de la barra de título, no con
  // push/pop: la sustitución de la copia debe reemplazar la entrada, no añadir
  // otra, y Adelante debe volver a la canónica.
  testWidgets('escritorio: Atrás desde la canónica de una copia vuelve a '
      'Search y Adelante a la canónica', (WidgetTester tester) async {
    final GoRouter router = await _pumpApp(
      tester,
      shell: MeloraShell.desktop,
      albums: _albums(),
    );
    router.go(Routes.search);
    await tester.pumpAndSettle();

    router.go(Routes.albumPage(_copyUuid));
    await _pumpFrames(tester);
    expect(_shownRef(tester), _ytmRef);

    final Finder titleBar = find.byType(DesktopTitleBar);
    await tester.tap(
      find.descendant(
        of: titleBar,
        matching: find.byIcon(Icons.chevron_left_rounded),
      ),
    );
    await _pumpFrames(tester);
    expect(find.byType(DesktopSearchScreen), findsOneWidget);
    expect(find.byType(unified.AlbumScreen), findsNothing);

    await tester.tap(
      find.descendant(
        of: titleBar,
        matching: find.byIcon(Icons.chevron_right_rounded),
      ),
    );
    await _pumpFrames(tester);
    expect(_shownRef(tester), _ytmRef);
  });

  for (final MeloraShell shell in searchScreenOf.keys) {
    final Type searchScreen = searchScreenOf[shell]!;
    group(shell.name, () {
      testWidgets('/albums/ytm:X llega con la ref sin codificar y no '
          'sustituye nada', (WidgetTester tester) async {
        final FakeAlbumRepository albums = _albums();
        final GoRouter router = await _pumpApp(
          tester,
          shell: shell,
          albums: albums,
        );
        router.go(Routes.search);
        await tester.pumpAndSettle();

        unawaited(router.push(Routes.albumPage(_ytmRef)));
        await _pumpFrames(tester);

        expect(_shownRef(tester), _ytmRef);
        expect(find.text('Live Album'), findsWidgets);
        expect(albums.calls, <String>[_ytmRef]);
      });

      testWidgets('el UUID de una copia se sustituye una vez por ytm:X y '
          'Atrás vuelve a Search', (WidgetTester tester) async {
        final FakeAlbumRepository albums = _albums();
        final GoRouter router = await _pumpApp(
          tester,
          shell: shell,
          albums: albums,
        );
        router.go(Routes.search);
        await tester.pumpAndSettle();

        unawaited(router.push(Routes.albumPage(_copyUuid)));
        await _pumpFrames(tester);

        expect(_shownRef(tester), _ytmRef);
        expect(albums.calls, <String>[_copyUuid, _ytmRef]);

        if (shell == MeloraShell.desktop) {
          await tester.tap(
            find.descendant(
              of: find.byType(DesktopTitleBar),
              matching: find.byIcon(Icons.chevron_left_rounded),
            ),
          );
        } else {
          router.pop();
        }
        await tester.pumpAndSettle();

        expect(find.byType(searchScreen), findsOneWidget);
        expect(find.byType(unified.AlbumScreen), findsNothing);
      });

      testWidgets('volver con la relectura fallida (rateLimited) conserva la '
          'página en vivo ya mostrada', (WidgetTester tester) async {
        final FakeAlbumRepository albums = _albums();
        final GoRouter router = await _pumpApp(
          tester,
          shell: shell,
          albums: albums,
        );
        router.go(Routes.search);
        await tester.pumpAndSettle();
        unawaited(router.push(Routes.albumPage(_ytmRef)));
        await _pumpFrames(tester);
        expect(find.text('Live Album'), findsWidgets);

        albums.pages[_ytmRef] = _page(
          albumPageJson(
            source: 'youtube_music',
            canonicalRef: _ytmRef,
            albumId: null,
            browseId: 'MPREb_x',
            externalStatus: 'rate_limited',
          )..remove('album'),
        );
        unawaited(router.push(Routes.albumPage(_serverOnlyUuid)));
        await _pumpFrames(tester);
        expect(find.text('Server Album'), findsWidgets);
        router.pop();
        await _pumpFrames(tester);

        expect(albums.calls.where((r) => r == _ytmRef), hasLength(2));
        expect(find.byType(ErrorState), findsNothing);
        expect(find.text('Live Album'), findsWidgets);
      });

      testWidgets('álbum sólo del servidor: se pinta con el resumen del '
          'servidor', (WidgetTester tester) async {
        final FakeAlbumRepository albums = _albums();
        final GoRouter router = await _pumpApp(
          tester,
          shell: shell,
          albums: albums,
        );
        router.go(Routes.search);
        await tester.pumpAndSettle();

        unawaited(router.push(Routes.albumPage(_serverOnlyUuid)));
        await _pumpFrames(tester);

        expect(find.text('Server Album'), findsWidgets);
        final DetailScaffold scaffold = tester.widget<DetailScaffold>(
          find.byType(DetailScaffold),
        );
        // La lista trae una sola fila: el 7 sólo puede venir del servidor.
        expect(scaffold.list.items, hasLength(1));
        expect(scaffold.list.summary.total, 7);
        expect(albums.calls, <String>[_serverOnlyUuid]);
      });
    });
  }
}
