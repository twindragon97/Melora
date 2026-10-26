// M27 C9b: un album guardado o un artista seguido sin artwork del servidor no
// lleva un `Artwork` de maqueta construido con el id de la entidad: pinta
// iniciales por `ArtworkImage.server` con id null.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/library/desktop_library_screen.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/artwork_image.dart';

import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_signed_in_session.dart';

class _NoPlaylists extends PlaylistsController {
  @override
  PlaylistsState build() => const PlaylistsState(hasLoaded: true);

  @override
  Future<void> reload() async {}
}

Future<void> _pump(
  WidgetTester tester,
  MeloraShell shell,
  FakeLibrarySavesRepository server,
  Widget home,
) async {
  FakeSignedInSession.userId = 'user-a';
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 6000)
      : const Size(412, 6000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[GoRoute(path: '/', builder: (_, _) => home)],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        librarySavesRepositoryProvider.overrideWithValue(server),
        likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
        savedAlbumsViewStoreProvider.overrideWithValue(
          FakeSavedAlbumsViewStore(),
        ),
        followedArtistsViewStoreProvider.overrideWithValue(
          FakeFollowedArtistsViewStore(),
        ),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        playlistsControllerProvider.overrideWith(_NoPlaylists.new),
      ],
      child: MaterialApp.router(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        routerConfig: router,
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

void _expectNoMockCover(WidgetTester tester, String initials) {
  final List<ArtworkImage> covers = tester
      .widgetList<ArtworkImage>(find.byType(ArtworkImage))
      .toList();
  expect(covers, isNotEmpty);
  for (final ArtworkImage cover in covers) {
    expect(cover.artwork, isNull);
    expect(cover.artworkId, isNull);
  }
  expect(find.text(initials), findsWidgets);
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    final bool isDesktop = shell == MeloraShell.desktop;

    group(shell.name, () {
      testWidgets('album guardado sin artwork: sin Artwork de maqueta, con '
          'iniciales', (WidgetTester tester) async {
        await _pump(
          tester,
          shell,
          FakeLibrarySavesRepository(
            albumEntries: <SavedAlbumEntry>[
              SavedAlbumEntry(
                savedAt: DateTime.utc(2026, 10, 18),
                album: const SavedAlbum(
                  id: 'a2',
                  title: 'Sin Portada',
                  releaseDate: null,
                  releaseType: 'album',
                  totalTracks: null,
                  artwork: null,
                  primaryArtist: LibraryArtistRef(id: 'ar', name: 'Some'),
                ),
              ),
            ],
          ),
          isDesktop
              ? const DesktopLibraryScreen(tab: DesktopLibraryTab.albums)
              : const LibraryAlbumsScreen(),
        );

        _expectNoMockCover(tester, 'SP');
      });

      testWidgets('artista seguido sin artwork: sin Artwork de maqueta, con '
          'iniciales', (WidgetTester tester) async {
        await _pump(
          tester,
          shell,
          FakeLibrarySavesRepository(
            artistEntries: <FollowedArtistEntry>[
              FollowedArtistEntry(
                followedAt: DateTime.utc(2026, 10, 18),
                artist: const FollowedArtist(
                  id: 'c2',
                  name: 'Plain',
                  artwork: null,
                ),
                albumCount: 3,
              ),
            ],
          ),
          isDesktop
              ? const DesktopLibraryScreen(tab: DesktopLibraryTab.artists)
              : const LibraryArtistsScreen(),
        );

        _expectNoMockCover(tester, 'PL');
      });
    });
  }
}
