/// M28 C3c: los cuatro sitios de escritorio donde sale una playlist (sidebar,
/// rejilla de Library, accesos de Home y «Recently played») pintan el mosaico
/// con las teselas de la playlist.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/features/library/desktop_library_screen.dart';
import 'package:melora_client/features/shell/desktop_sidebar.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/ui/playlist_cover.dart';

import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_library_saves_repository.dart';

const List<String> _tiles = <String>['t-a', 't-b', 't-c', 't-d'];

final PlaylistSummary _playlist = PlaylistSummary(
  id: 'pl-1',
  name: 'Gym mix',
  description: null,
  trackCount: 0,
  createdAt: DateTime.utc(2026, 10, 1),
  updatedAt: DateTime.utc(2026, 10, 1),
  revision: 1,
  artworkTiles: <ServerArtwork>[
    for (final String id in _tiles)
      ServerArtwork(artworkId: id, state: ServerArtworkState.available),
  ],
);

class _SeededPlaylists extends PlaylistsController {
  @override
  PlaylistsState build() =>
      PlaylistsState(playlists: <PlaylistSummary>[_playlist], hasLoaded: true);
}

Future<void> _pump(WidgetTester tester, Widget home) async {
  tester.view.physicalSize = const Size(1400, 3000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
    playbackSchedulerProvider.overrideWithValue((_, _) {}),
    playlistsControllerProvider.overrideWith(_SeededPlaylists.new),
    librarySavesRepositoryProvider.overrideWithValue(
      FakeLibrarySavesRepository(),
    ),
    likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
    savedAlbumsViewStoreProvider.overrideWithValue(FakeSavedAlbumsViewStore()),
    followedArtistsViewStoreProvider.overrideWithValue(
      FakeFollowedArtistsViewStore(),
    ),
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp(theme: MeloraTheme.desktop(), home: home),
    ),
  );
  await tester.pump();
}

void _expectMosaic(WidgetTester tester) {
  final Finder covers = find.byType(PlaylistCover);
  expect(covers, findsOneWidget);
  expect(tester.widget<PlaylistCover>(covers).tiles, _tiles);
}

void main() {
  testWidgets('sidebar: la playlist lleva su mosaico', (tester) async {
    await _pump(
      tester,
      const Scaffold(
        body: Row(
          children: <Widget>[DesktopSidebar(location: '/', compact: false)],
        ),
      ),
    );
    _expectMosaic(tester);
  });

  testWidgets('rejilla de Library: la playlist lleva su mosaico', (
    tester,
  ) async {
    await _pump(
      tester,
      const DesktopLibraryScreen(tab: DesktopLibraryTab.playlists),
    );
    _expectMosaic(tester);
  });

  testWidgets('accesos de Home: la playlist lleva su mosaico', (tester) async {
    await _pump(tester, const Scaffold(body: DesktopHomeScreen()));
    _expectMosaic(tester);
  });
}
