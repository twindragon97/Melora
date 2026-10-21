// M19 C8a: las listas (álbum de catálogo, playlist y Liked Songs) ya no
// sondean. Con el almacén de descargas con autoridad, un `downloads.changed`
// del canal cambia la fila y la lista no hace ninguna petición propia. Si una
// pantalla deja de observar el almacén (`watchDownloadOverlay`), su fila se
// queda en el estado que trajo la página.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/downloads_responses.dart'
    show DownloadListRow, DownloadRowState;
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/catalog/catalog_album_screen.dart';
import 'package:melora_client/features/detail/playlist_screen.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/download_store_rows.dart';
import '../support/fake_catalog_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_playlist_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';
import '../support/playlist_rows.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/realtime_fakes.dart';

String _label(Availability availability) =>
    AppStrings.availabilityLabel(availability, MeloraShell.mobile);

Future<ProviderContainer> _mount(
  WidgetTester tester,
  Widget screen,
  List<Override> overrides,
) async {
  FakeSignedInSession.userId = 'user-a';
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(412, 915);
  addTearDown(tester.view.reset);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      ...quietDownloadRowsReader,
      realtimeChannelControllerProvider.overrideWith(OpenRealtimeChannel.new),
      platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
      sessionControllerProvider.overrideWith(FakeSignedInSession.new),
      ...overrides,
    ],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(theme: MeloraTheme.mobile(), home: screen),
    ),
  );
  // Sin `pumpAndSettle`: el esqueleto de carga anima sin fin.
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  channelSnapshot(container, const <DownloadListRow>[]);
  await tester.pump();
  return container;
}

void main() {
  testWidgets('álbum de catálogo: el canal cambia la fila y no pide el álbum', (
    WidgetTester tester,
  ) async {
    int albumReads = 0;
    final AlbumDetailResponse album = buildAlbumDetailResponse(
      availability: Availability.queued,
    );
    final ProviderContainer container =
        await _mount(tester, const CatalogAlbumScreen(albumId: 'album-1'), [
          catalogRepositoryProvider.overrideWithValue(
            FakeCatalogRepository(
              getAlbumHandler:
                  ({required String baseUrl, required String albumId}) async {
                    albumReads++;
                    return AlbumDetailSuccess(album);
                  },
            ),
          ),
        ]);
    expect(albumReads, 1, reason: 'la carga inicial');
    expect(find.text(_label(Availability.queued)), findsOneWidget);

    channelChanged(
      container,
      version: 2,
      upserts: <DownloadListRow>[
        downloadStoreRow(
          trackListItemFromResponse(album.items.single),
          DownloadRowState.downloading,
        ),
      ],
    );
    await tester.pump();

    expect(find.text(_label(Availability.downloading)), findsOneWidget);
    expect(find.text(_label(Availability.queued)), findsNothing);
    expect(albumReads, 1, reason: 'el álbum no hace red propia');
  });

  testWidgets('playlist: el canal cambia la fila y no pide el detalle', (
    WidgetTester tester,
  ) async {
    final PlaylistWithDuplicateServer server = PlaylistWithDuplicateServer()
      ..availabilityOf['t1'] = Availability.queued;
    final ProviderContainer container =
        await _mount(tester, const PlaylistScreen(playlistId: 'pl-1'), [
          playlistsRepositoryProvider.overrideWithValue(server),
          playlistViewSortStoreProvider.overrideWithValue(
            FakePlaylistViewSortStore(),
          ),
        ]);
    expect(server.detailReads, 1, reason: 'la carga inicial');
    expect(find.text(_label(Availability.queued)), findsNWidgets(2));

    channelChanged(
      container,
      version: 2,
      upserts: <DownloadListRow>[
        downloadStoreRow(
          trackListItemFromResponse(buildPlaylistEntry('i1', 't1').row),
          DownloadRowState.downloading,
        ),
      ],
    );
    await tester.pump();

    expect(find.text(_label(Availability.downloading)), findsNWidgets(2));
    expect(find.text(_label(Availability.queued)), findsNothing);
    expect(server.detailReads, 1, reason: 'la playlist no hace red propia');
  });

  testWidgets('Liked: el canal cambia la fila y no pide la lista', (
    WidgetTester tester,
  ) async {
    final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
      likedTrackIds: <String>{'t1'},
      likedEntries: <LikedTrackEntry>[
        LikedTrackEntry(
          addedAt: DateTime.utc(2026, 10, 18),
          row: buildPlaylistEntry(
            'liked-t1',
            't1',
            availability: Availability.queued,
          ).row,
        ),
      ],
    );
    final ProviderContainer container = await _mount(
      tester,
      const LikedSongsScreen(),
      [
        librarySavesRepositoryProvider.overrideWithValue(server),
        likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
      ],
    );
    expect(find.text(_label(Availability.queued)), findsOneWidget);
    server.likedTracksCursors.clear();

    channelChanged(
      container,
      version: 2,
      upserts: <DownloadListRow>[
        downloadStoreRow(
          trackListItemFromResponse(
            container.read(likedSongsControllerProvider).entries.single.row,
          ),
          DownloadRowState.downloading,
        ),
      ],
    );
    await tester.pump();

    expect(find.text(_label(Availability.downloading)), findsOneWidget);
    expect(find.text(_label(Availability.queued)), findsNothing);
    expect(server.likedTracksCursors, isEmpty, reason: 'Liked no hace red');
  });
}
