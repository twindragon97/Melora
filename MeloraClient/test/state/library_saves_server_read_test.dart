// D-195 entre dispositivos: un override confirmado cubre la escritura en vuelo
// y su confirmación hasta que llega una lectura del servidor enviada después de
// la última escritura de esa entidad; entonces manda el servidor. Una escritura
// pendiente, o una lectura enviada antes de ella, nunca retira el override.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/state/followed_artists_controller.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/saved_albums_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_rows.dart';

LikedTrackEntry _liked(String trackId) => LikedTrackEntry(
  addedAt: DateTime.utc(2026, 10, 18),
  row: buildPlaylistEntry('liked-$trackId', trackId).row,
);

SavedAlbumEntry _savedAlbum(String id) => SavedAlbumEntry(
  savedAt: DateTime.utc(2026, 10, 1),
  album: SavedAlbum(
    id: id,
    title: 'Album $id',
    releaseDate: null,
    releaseType: 'album',
    totalTracks: 10,
    artwork: null,
    primaryArtist: const LibraryArtistRef(id: 'ar-1', name: 'Artist'),
  ),
);

FollowedArtistEntry _followedArtist(String id) => FollowedArtistEntry(
  followedAt: DateTime.utc(2026, 10, 1),
  artist: FollowedArtist(id: id, name: 'Artist $id', artwork: null),
  albumCount: 1,
);

void main() {
  late FakeLibrarySavesRepository server;
  late ProviderContainer container;
  late bool albumIsSavedOnServer;

  LibrarySavesController saves() =>
      container.read(librarySavesControllerProvider.notifier);
  LibrarySavesState savesState() => container.read(librarySavesControllerProvider);

  Future<void> start() async {
    FakeSignedInSession.userId = 'user-a';
    albumIsSavedOnServer = false;
    server = FakeLibrarySavesRepository();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        librarySavesRepositoryProvider.overrideWithValue(server),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        albumPollSchedulerProvider.overrideWithValue((_, _) {}),
        catalogRepositoryProvider.overrideWithValue(
          FakeCatalogRepository(
            getAlbumHandler:
                ({required String baseUrl, required String albumId}) async =>
                    AlbumDetailSuccess(
                      buildAlbumDetailResponse(
                        id: albumId,
                        canSaveAlbum: true,
                        isSaved: albumIsSavedOnServer,
                      ),
                    ),
          ),
        ),
      ],
    );
    addTearDown(container.dispose);
    container.listen(librarySavesControllerProvider, (_, _) {});
    await pumpEventQueue();
  }

  group('escenario (a): Liked releída en otro dispositivo', () {
    test('quito el like aquí, lo vuelven a dar fuera: manda el servidor', () async {
      await start();
      server.likedEntries = <LikedTrackEntry>[_liked('x')];

      await saves().unlike('x');
      expect(savesState().isTrackLiked('x', rowSaysLiked: true), isFalse);

      await container.read(likedSongsControllerProvider.notifier).reload();

      expect(savesState().isTrackLiked('x', rowSaysLiked: true), isTrue);
    });

    test('con la escritura en vuelo, la relectura no retira el override', () async {
      await start();
      server.likedEntries = <LikedTrackEntry>[_liked('x')];
      final Completer<void> gate = Completer<void>();
      server.writeGate = gate.future;

      final Future<LibrarySavesErrorCode?> write = saves().unlike('x');
      await container.read(likedSongsControllerProvider.notifier).reload();

      expect(savesState().isTrackLiked('x', rowSaysLiked: true), isFalse);

      gate.complete();
      await write;
      expect(savesState().isTrackLiked('x', rowSaysLiked: true), isFalse);
    });

    test('una lectura enviada antes de la escritura no retira el override', () async {
      await start();
      server.likedEntries = <LikedTrackEntry>[_liked('x')];
      final Completer<void> hold = Completer<void>();
      server.holdNextLikedRead = hold;

      final Future<void> reload = container
          .read(likedSongsControllerProvider.notifier)
          .reload();
      await pumpEventQueue();
      await saves().unlike('x');
      hold.complete();
      await reload;

      expect(savesState().isTrackLiked('x', rowSaysLiked: true), isFalse);
    });
  });

  group('escenario (b): álbum guardado en A, quitado en B', () {
    test('la página del álbum releída dice no guardado: manda el servidor', () async {
      await start();
      final ServerCatalogController catalog = container.read(
        serverCatalogControllerProvider.notifier,
      );

      await saves().saveAlbum('al-1');
      expect(savesState().savedAlbumOverrides['al-1'], isTrue);

      albumIsSavedOnServer = false;
      await catalog.loadAlbum('al-1');

      expect(savesState().savedAlbumOverrides['al-1'], isFalse);
    });

    test('el índice releído que vuelve a traer el álbum lo da por guardado', () async {
      await start();
      server.albumEntries = <SavedAlbumEntry>[_savedAlbum('al-1')];

      await saves().unsaveAlbum('al-1');
      expect(savesState().savedAlbumOverrides['al-1'], isFalse);
      await container.read(savedAlbumsControllerProvider.notifier).reload();

      expect(savesState().savedAlbumOverrides['al-1'], isTrue);
    });

    test('con el guardado en vuelo, la página releída no retira el override', () async {
      await start();
      final Completer<void> gate = Completer<void>();
      server.writeGate = gate.future;

      final Future<LibrarySavesErrorCode?> write = saves().saveAlbum('al-1');
      await container
          .read(serverCatalogControllerProvider.notifier)
          .loadAlbum('al-1');

      expect(savesState().savedAlbumOverrides['al-1'], isTrue);
      gate.complete();
      await write;
    });
  });

  test('el índice de artistas releído manda sobre el override', () async {
    await start();
    server.artistEntries = <FollowedArtistEntry>[_followedArtist('ar-1')];

    await saves().unfollowArtist('ar-1');
    expect(savesState().followedArtistOverrides['ar-1'], isFalse);
    await container.read(followedArtistsControllerProvider.notifier).reload();

    expect(savesState().followedArtistOverrides['ar-1'], isTrue);
  });

  group('orden de las lecturas', () {
    test('una lectura más vieja que llega tarde no gana a la más nueva', () async {
      await start();
      await saves().like('x');
      await pumpEventQueue();

      // Dos lecturas salen sin escrituras entre medias: mismo reloj de
      // escrituras, distinto orden de salida.
      final ServerReadTicket older = saves().beginServerRead();
      final ServerReadTicket newer = saves().beginServerRead();

      saves().adoptServerLiked(<String, bool>{'x': false}, newer);
      expect(savesState().likedOverrides['x'], isFalse);
      saves().adoptServerLiked(<String, bool>{'x': true}, older);

      expect(
        savesState().likedOverrides['x'],
        isFalse,
        reason: 'la respuesta vieja no pisa a la nueva',
      );
    });

    test('la lectura más nueva sí se adopta aunque llegue la última', () async {
      await start();
      await saves().like('x');
      await pumpEventQueue();
      final ServerReadTicket older = saves().beginServerRead();
      final ServerReadTicket newer = saves().beginServerRead();

      saves().adoptServerLiked(<String, bool>{'x': true}, older);
      saves().adoptServerLiked(<String, bool>{'x': false}, newer);

      expect(savesState().likedOverrides['x'], isFalse);
    });
  });

  group('memoria de lo confirmado', () {
    test('las filas leídas sin override no se anotan', () async {
      await start();
      server.likedEntries = <LikedTrackEntry>[
        for (int i = 0; i < 20; i++) _liked('row-$i'),
      ];

      await container.read(likedSongsControllerProvider.notifier).reload();

      expect(saves().confirmedEntryCount, 0);
    });

    test('una clave con override sí se anota, y la vuelta atrás la usa', () async {
      await start();
      await saves().like('x');
      await pumpEventQueue();
      expect(saves().confirmedEntryCount, 1);

      server.scriptedWriteOutcomes.add(LibrarySavesErrorCode.network);
      await saves().unlike('x');

      expect(savesState().likedOverrides['x'], isTrue);
    });
  });
}
