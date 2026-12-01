// M30 B8: un icono o texto pintado ENCIMA de un degradado de marca usa
// `onAccent`, no `textPrimary`. En oscuro valen lo mismo (se veía bien por
// casualidad); en claro `textPrimary` es casi negro sobre la baldosa de marca.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/library/library_hub_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/primary_button.dart';

import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_playlists_repository.dart';
import '../support/fake_record_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_signed_in_session.dart';

class _EmptyPlaylists extends PlaylistsController {
  @override
  PlaylistsState build() =>
      const PlaylistsState(playlists: <PlaylistSummary>[], hasLoaded: true);

  @override
  Future<void> reload() async {}
}

List<Override> _hubOverrides() => <Override>[
  platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
  sessionControllerProvider.overrideWith(FakeSignedInSession.new),
  playbackSchedulerProvider.overrideWithValue((_, _) {}),
  toastSchedulerProvider.overrideWithValue((_, _) {}),
  librarySavesRepositoryProvider.overrideWithValue(
    FakeLibrarySavesRepository(),
  ),
  likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
  savedAlbumsViewStoreProvider.overrideWithValue(FakeSavedAlbumsViewStore()),
  followedArtistsViewStoreProvider.overrideWithValue(
    FakeFollowedArtistsViewStore(),
  ),
  listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
  playlistsControllerProvider.overrideWith(_EmptyPlaylists.new),
  playlistsRepositoryProvider.overrideWithValue(FakePlaylistsRepository()),
];

Future<Color> _likedSongsIconColor(WidgetTester tester) async {
  FakeSignedInSession.userId = 'user-a';
  tester.view.physicalSize = const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(path: '/', builder: (_, _) => const LibraryHubScreen()),
    ],
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: _hubOverrides(),
      child: MaterialApp.router(
        theme: MeloraTheme.mobile(),
        routerConfig: router,
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  // La baldosa de «Liked songs» es la única fila con este icono y degradado.
  final Finder tile = find.ancestor(
    of: find.byIcon(Icons.favorite_rounded),
    matching: find.byWidgetPredicate(
      (Widget w) =>
          w is Container &&
          w.decoration is BoxDecoration &&
          (w.decoration! as BoxDecoration).gradient != null,
    ),
  );
  expect(tile, findsOneWidget);
  return tester
      .widget<Icon>(
        find.descendant(
          of: tile,
          matching: find.byIcon(Icons.favorite_rounded),
        ),
      )
      .color!;
}

Future<Color> _buttonLabelColor(WidgetTester tester) async {
  await tester.pumpWidget(
    MaterialApp(
      home: Scaffold(
        body: PrimaryButton(
          label: 'Go',
          onPressed: () {},
          shell: MeloraShell.mobile,
        ),
      ),
    ),
  );
  return tester.widget<Text>(find.text('Go')).style!.color!;
}

void main() {
  tearDown(() => AppColors.activate(AppPalette.dark));

  testWidgets('el icono de la baldosa de marca usa onAccent en claro', (
    tester,
  ) async {
    AppColors.activate(AppPalette.light);
    final Color icon = await _likedSongsIconColor(tester);

    expect(icon, AppPalette.light.onAccent);
    expect(icon, isNot(AppPalette.light.textPrimary));
  });

  testWidgets('en oscuro el icono de la baldosa vale lo de siempre', (
    tester,
  ) async {
    final Color icon = await _likedSongsIconColor(tester);

    expect(icon, AppPalette.dark.textPrimary);
  });

  testWidgets('el botón primario escribe con onAccent en claro y oscuro', (
    tester,
  ) async {
    AppColors.activate(AppPalette.light);
    expect(await _buttonLabelColor(tester), AppPalette.light.onAccent);

    AppColors.activate(AppPalette.dark);
    expect(await _buttonLabelColor(tester), AppPalette.dark.textPrimary);
  });
}
