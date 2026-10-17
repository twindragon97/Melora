// M10 C6: Liked Songs real en las dos shells. Todas las páginas, Play con el
// contexto `liked_songs`, quitar un like saca la fila, el vacío de móvil en
// escritorio también, y la vista local no cambia el orden recibido.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/playback_context.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/library/desktop_library_screen.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/liked_view_sort.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_rows.dart';

LikedTrackEntry _entry(String trackId) => LikedTrackEntry(
  addedAt: DateTime.utc(2026, 10, 18),
  row: buildPlaylistEntry(
    'liked-$trackId',
    trackId,
    availability: Availability.available,
  ).row,
);

List<LikedTrackEntry> _entries(Iterable<String> ids) => <LikedTrackEntry>[
  for (final String id in ids) _entry(id),
];

String _title(String trackId) => 'Title $trackId';

Future<ProviderContainer> _pump(
  WidgetTester tester,
  MeloraShell shell,
  FakeLibrarySavesRepository server,
) async {
  FakeSignedInSession.userId = 'user-a';
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 6000)
      : const Size(412, 6000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final Widget screen = shell == MeloraShell.desktop
      ? const DesktopLibraryScreen(tab: DesktopLibraryTab.liked)
      : const LikedSongsScreen();
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        librarySavesRepositoryProvider.overrideWithValue(server),
        likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
      ],
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        home: screen,
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return ProviderScope.containerOf(tester.element(find.byType(MaterialApp)));
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {
      testWidgets('carga todas las páginas, la primera ya pintada', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          likedEntries: _entries(<String>[
            for (int i = 0; i < 60; i++) 'track-$i',
          ]),
        );
        final ProviderContainer container = await _pump(tester, shell, server);

        expect(
          container.read(likedSongsControllerProvider).entries,
          hasLength(60),
        );
        expect(
          server.calls.where((String call) => call == 'likedTracks'),
          hasLength(2),
        );
      });

      testWidgets('tocar una fila reproduce con el contexto liked_songs', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          likedEntries: _entries(<String>['a']),
        );
        final ProviderContainer container = await _pump(tester, shell, server);

        await tester.tap(find.text(_title('a')));
        await tester.pump();

        expect(
          container.read(playbackControllerProvider).playbackContext,
          const PlaybackContext.likedSongs(),
        );
      });

      testWidgets('Play suena desde Liked Songs con ese contexto', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          likedEntries: _entries(<String>['a', 'b']),
        );
        final ProviderContainer container = await _pump(tester, shell, server);

        await tester.tap(find.text(AppStrings.albumPlay));
        await tester.pump();

        final PlaybackSessionState playback = container.read(
          playbackControllerProvider,
        );
        expect(playback.playbackContext, const PlaybackContext.likedSongs());
        expect(playback.playingFromLabel, AppStrings.playingFromLikedSongs);
      });

      testWidgets('quitar el like saca la fila; si falla, vuelve', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          likedTrackIds: <String>{'a', 'b'},
          likedEntries: _entries(<String>['a', 'b']),
        );
        final ProviderContainer container = await _pump(tester, shell, server);
        final LibrarySavesController saves = container.read(
          librarySavesControllerProvider.notifier,
        );

        await saves.unlike('a');
        await tester.pump();
        expect(find.text(_title('a')), findsNothing);
        expect(find.text(_title('b')), findsOneWidget);

        server.failWith = LibrarySavesErrorCode.network;
        await saves.unlike('b');
        await tester.pump();
        // El aviso de fallo lleva un temporizador de cierre.
        await tester.pump(const Duration(seconds: 10));
        expect(find.text(_title('b')), findsOneWidget);
      });

      testWidgets('releer Liked trae la fila que otro dispositivo volvió a dar', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          likedTrackIds: <String>{'a', 'b'},
          likedEntries: _entries(<String>['a', 'b']),
        );
        final ProviderContainer container = await _pump(tester, shell, server);

        await container
            .read(librarySavesControllerProvider.notifier)
            .unlike('a');
        await tester.pump();
        expect(find.text(_title('a')), findsNothing);

        // El servidor sigue devolviendo `a`: otro dispositivo se lo dio de
        // nuevo. Al reabrir Liked se relee y manda el servidor (D-195).
        await container.read(likedSongsControllerProvider.notifier).reload();
        await tester.pump();

        expect(find.text(_title('a')), findsOneWidget);
        expect(find.text(_title('b')), findsOneWidget);
      });

      testWidgets('sin likes pinta el vacío', (WidgetTester tester) async {
        await _pump(tester, shell, FakeLibrarySavesRepository());

        expect(find.text(AppStrings.likedSongsEmpty), findsOneWidget);
        expect(find.text(AppStrings.likedSongsEmptySub), findsOneWidget);
        expect(find.text(AppStrings.libraryDiscover), findsOneWidget);
      });
    });
  }

  group('vista local', () {
    List<TrackListItem> received() => <TrackListItem>[
      for (final String id in <String>['c', 'a', 'b'])
        trackListItemFromResponse(buildPlaylistEntry('liked-$id', id).row),
    ];

    List<String> ids(List<TrackListItem> items) => <String>[
      for (final TrackListItem item in items) item.track.id,
    ];

    test('ordenar por título no cambia la lista recibida', () {
      final List<TrackListItem> items = received();

      final List<TrackListItem> sorted = sortedLikedItems(
        items,
        const LikedViewSort(key: LikedViewSortKey.title),
      );

      expect(ids(sorted), <String>['a', 'b', 'c']);
      expect(ids(items), <String>['c', 'a', 'b']);
    });

    test('fecha de like es el orden recibido; invertida, el contrario', () {
      expect(ids(sortedLikedItems(received(), const LikedViewSort())), <String>[
        'c',
        'a',
        'b',
      ]);
      expect(
        ids(
          sortedLikedItems(received(), const LikedViewSort(descending: true)),
        ),
        <String>['b', 'a', 'c'],
      );
    });

    test(
      'el controlador de la lista no reordena lo recibido al ordenar',
      () async {
        FakeSignedInSession.userId = 'user-a';
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          likedEntries: _entries(<String>['c', 'a', 'b']),
        );
        final ProviderContainer container = ProviderContainer(
          overrides: [
            sessionControllerProvider.overrideWith(FakeSignedInSession.new),
            librarySavesRepositoryProvider.overrideWithValue(server),
            likedViewSortStoreProvider.overrideWithValue(
              FakeLikedViewSortStore(),
            ),
          ],
        );
        addTearDown(container.dispose);

        await container.read(likedSongsControllerProvider.notifier).reload();
        container
            .read(likedViewSortProvider.notifier)
            .select(LikedViewSortKey.title);

        expect(
          <String>[
            for (final LikedTrackEntry e
                in container.read(likedSongsControllerProvider).entries)
              e.row.track.id,
          ],
          <String>['c', 'a', 'b'],
        );
      },
    );

    test('la vista se recuerda al reiniciar el controlador', () async {
      FakeSignedInSession.userId = 'user-a';
      final FakeLikedViewSortStore store = FakeLikedViewSortStore();
      ProviderContainer open() {
        final ProviderContainer container = ProviderContainer(
          overrides: [
            sessionControllerProvider.overrideWith(FakeSignedInSession.new),
            likedViewSortStoreProvider.overrideWithValue(store),
          ],
        );
        addTearDown(container.dispose);
        return container;
      }

      final ProviderContainer first = open();
      first.read(likedViewSortProvider);
      await Future<void>.delayed(Duration.zero);
      first
          .read(likedViewSortProvider.notifier)
          .select(LikedViewSortKey.artist);
      first.read(likedViewSortProvider.notifier).reverse();
      await Future<void>.delayed(Duration.zero);

      final ProviderContainer second = open();
      second.read(likedViewSortProvider);
      await Future<void>.delayed(Duration.zero);
      await Future<void>.delayed(Duration.zero);

      expect(
        second.read(likedViewSortProvider),
        const LikedViewSort(key: LikedViewSortKey.artist, descending: true),
      );
    });
  });
}
