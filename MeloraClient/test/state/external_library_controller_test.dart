// M10 C18: estado cliente de la biblioteca externa (`m10-external-library.md`
// §7.5, §7.13, D-205): escritura optimista por `browse_id`, vuelta atrás con
// el aviso de siempre, fusión en una sola tarjeta y sesión.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/state/external_library_controller.dart';
import 'package:melora_client/state/followed_artists_controller.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/saved_albums_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';

ExternalFollowedArtistEntry _externalArtist(
  String browseId,
  String name, {
  String? catalogArtistId,
  DateTime? at,
}) => ExternalFollowedArtistEntry(
  followedAt: at ?? DateTime.utc(2026, 10, 1),
  artist: ExternalFollowedArtist(
    provider: 'youtube_music',
    browseId: browseId,
    name: name,
    catalogArtistId: catalogArtistId,
  ),
);

FollowedArtistEntry _catalogArtist(String id, String name, {DateTime? at}) =>
    FollowedArtistEntry(
      followedAt: at ?? DateTime.utc(2026, 9, 1),
      artist: FollowedArtist(id: id, name: name, artwork: null),
      albumCount: 1,
    );

SavedAlbumEntry _savedAlbum(String id, {DateTime? at, String? browseId}) =>
    SavedAlbumEntry(
      savedAt: at ?? DateTime.utc(2026, 10, 2),
      album: SavedAlbum(
        id: id,
        title: 'Disco $id',
        releaseDate: null,
        releaseType: 'album',
        totalTracks: null,
        artwork: null,
        primaryArtist: const LibraryArtistRef(id: 'a', name: 'A'),
        browseId: browseId,
      ),
    );

void main() {
  late FakeLibrarySavesRepository server;
  late ProviderContainer container;

  LibrarySavesController controller() =>
      container.read(librarySavesControllerProvider.notifier);
  LibrarySavesState state() => container.read(librarySavesControllerProvider);
  String? toast() => container.read(toastControllerProvider).message;
  FakeSignedInSession session() =>
      container.read(sessionControllerProvider.notifier) as FakeSignedInSession;

  Future<void> start() async {
    FakeSignedInSession.userId = 'user-a';
    server = FakeLibrarySavesRepository();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        librarySavesRepositoryProvider.overrideWithValue(server),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
      ],
    );
    addTearDown(container.dispose);
    container.listen(librarySavesControllerProvider, (_, _) {});
    await pumpEventQueue();
    server.calls.clear();
  }

  group('escritura optimista externa', () {
    test('seguir un artista externo cambia override y contador al momento '
        'y sale bien', () async {
      await start();
      final Completer<void> gate = Completer<void>();
      server.writeGate = gate.future;

      final Future<LibrarySavesErrorCode?> write = controller()
          .followExternalArtist('UC1');

      expect(state().followedExternalArtistOverrides['UC1'], isTrue);
      expect(
        state().isFollowingExternal('UC1', rowSaysFollowed: false),
        isTrue,
      );
      expect(state().summary!.followedExternalArtists, 1);
      expect(state().followedArtistsTotal, 1);

      gate.complete();
      expect(await write, isNull);
      await pumpEventQueue();
      expect(server.calls, contains('followExternalArtist:UC1'));
      expect(toast(), isNull);
      expect(state().followedArtistsTotal, 1);
    });

    test('dejar de seguir lo quita al momento', () async {
      await start();
      server.followedExternalBrowseIds.add('UC1');
      await controller().reloadSummary();
      server.writeGate = Completer<void>().future;

      unawaited(controller().unfollowExternalArtist('UC1'));

      expect(
        state().isFollowingExternal('UC1', rowSaysFollowed: true),
        isFalse,
      );
      expect(state().summary!.followedExternalArtists, 0);
    });

    test('guardar un álbum externo es optimista y suma al total', () async {
      await start();
      server.writeGate = Completer<void>().future;

      unawaited(controller().saveExternalAlbum('MPRE1'));

      expect(state().isSavedExternal('MPRE1', rowSaysSaved: false), isTrue);
      expect(state().summary!.savedAlbums, 1);
      expect(state().savedAlbumsTotal, 1);
    });

    test('un fallo revierte sólo ese cambio y avisa con el texto de '
        'siempre', () async {
      await start();
      await controller().followExternalArtist('UC-ok');
      await pumpEventQueue();
      server.failWith = LibrarySavesErrorCode.providerRateLimited;

      final LibrarySavesErrorCode? failure = await controller()
          .followExternalArtist('UC-bad');
      await pumpEventQueue();

      expect(failure, LibrarySavesErrorCode.providerRateLimited);
      expect(state().followedExternalArtistOverrides['UC-ok'], isTrue);
      expect(
        state().followedExternalArtistOverrides.containsKey('UC-bad'),
        isFalse,
      );
      expect(toast(), AppStrings.libraryUpdateFailed);
      expect(
        AppStrings.libraryUpdateFailed,
        "Couldn't update your library. "
        'Try again.',
      );
    });

    test('un fallo al guardar un álbum lo revierte y avisa', () async {
      await start();
      server.failWith = LibrarySavesErrorCode.providerUnavailable;

      await controller().saveExternalAlbum('MPRE1');
      await pumpEventQueue();

      expect(state().savedExternalAlbumOverrides, isEmpty);
      expect(toast(), AppStrings.libraryUpdateFailed);
    });

    test('un externo y un id de catálogo con el mismo texto no se '
        'pisan', () async {
      await start();

      await controller().followArtist('X');
      await controller().followExternalArtist('X');
      await pumpEventQueue();

      expect(state().followedArtistOverrides['X'], isTrue);
      expect(state().followedExternalArtistOverrides['X'], isTrue);
    });
  });

  group('fusión de artistas (D-205)', () {
    test('un externo con pareja seguida en el catálogo es una sola tarjeta '
        'que abre la página viva', () async {
      await start();
      final List<LibraryArtistItem> items = mergeLibraryArtists(
        catalog: <FollowedArtistEntry>[
          _catalogArtist('a-1', 'Nombre del catálogo'),
        ],
        external: <ExternalFollowedArtistEntry>[
          _externalArtist(
            'UC1',
            'Nombre externo',
            catalogArtistId: 'a-1',
            at: DateTime.utc(2026, 10, 5),
          ),
        ],
        saves: state(),
      );

      expect(items, hasLength(1));
      expect(items.single.name, 'Nombre del catálogo');
      expect(items.single.opensLivePage, isTrue);
      expect(items.single.browseId, 'UC1');
      expect(items.single.followedAt, DateTime.utc(2026, 10, 5));
    });

    test('externa sin pareja y catálogo sin pareja salen cada una por su '
        'lado', () async {
      await start();
      final List<LibraryArtistItem> items = mergeLibraryArtists(
        catalog: <FollowedArtistEntry>[_catalogArtist('a-2', 'Solo catálogo')],
        external: <ExternalFollowedArtistEntry>[
          _externalArtist('UC9', 'Solo externa'),
          // Pareja resuelta, pero el catálogo ya no la sigue: sale la externa.
          _externalArtist('UC3', 'Resuelta', catalogArtistId: 'a-3'),
        ],
        saves: state(),
      );

      expect(items.map((LibraryArtistItem i) => i.name), <String>[
        'Solo externa',
        'Resuelta',
        'Solo catálogo',
      ]);
      expect(items.last.opensLivePage, isFalse);
    });

    test('dejar de seguir la tarjeta fusionada quita las dos '
        'relaciones', () async {
      await start();
      final List<FollowedArtistEntry> catalog = <FollowedArtistEntry>[
        _catalogArtist('a-1', 'Artista'),
      ];
      final List<ExternalFollowedArtistEntry> external =
          <ExternalFollowedArtistEntry>[
            _externalArtist('UC1', 'Artista', catalogArtistId: 'a-1'),
          ];
      server.writeGate = Completer<void>().future;

      unawaited(controller().unfollowExternalArtist('UC1'));

      expect(
        mergeLibraryArtists(
          catalog: catalog,
          external: external,
          saves: state(),
        ),
        isEmpty,
      );
    });

    test('dejar de seguir desde la página del catálogo también quita la '
        'tarjeta fusionada', () async {
      await start();
      server.writeGate = Completer<void>().future;

      unawaited(controller().unfollowArtist('a-1'));

      expect(
        mergeLibraryArtists(
          catalog: <FollowedArtistEntry>[_catalogArtist('a-1', 'Artista')],
          external: <ExternalFollowedArtistEntry>[
            _externalArtist('UC1', 'Artista', catalogArtistId: 'a-1'),
          ],
          saves: state(),
        ),
        isEmpty,
      );
    });

    test('si falla dejar de seguir, la tarjeta vuelve', () async {
      await start();
      server.failWith = LibrarySavesErrorCode.network;

      await controller().unfollowExternalArtist('UC1');
      await pumpEventQueue();

      expect(
        mergeLibraryArtists(
          catalog: <FollowedArtistEntry>[_catalogArtist('a-1', 'Artista')],
          external: <ExternalFollowedArtistEntry>[
            _externalArtist('UC1', 'Artista', catalogArtistId: 'a-1'),
          ],
          saves: state(),
        ),
        hasLength(1),
      );
    });

    test('dejar de seguir desde la página del catálogo quita la tarjeta '
        'externa aunque el catálogo no siguiera a ese artista', () async {
      await start();
      server.writeGate = Completer<void>().future;

      unawaited(controller().unfollowArtist('a-1'));

      expect(
        mergeLibraryArtists(
          catalog: const <FollowedArtistEntry>[],
          external: <ExternalFollowedArtistEntry>[
            _externalArtist('UC1', 'Canal', catalogArtistId: 'a-1'),
          ],
          saves: state(),
        ),
        isEmpty,
      );
    });

    test('canales externos de la misma identidad sin seguir en el catálogo '
        'son una tarjeta, la del seguido más reciente', () async {
      await start();
      final List<LibraryArtistItem> items = mergeLibraryArtists(
        catalog: const <FollowedArtistEntry>[],
        external: <ExternalFollowedArtistEntry>[
          _externalArtist(
            'UC1',
            'Antiguo',
            catalogArtistId: 'a-1',
            at: DateTime.utc(2026, 10, 1),
          ),
          _externalArtist(
            'UC2',
            'Reciente',
            catalogArtistId: 'a-1',
            at: DateTime.utc(2026, 10, 3),
          ),
          _externalArtist('UC3', 'Sin pareja A', at: DateTime.utc(2026, 9, 1)),
          _externalArtist('UC4', 'Sin pareja B', at: DateTime.utc(2026, 9, 1)),
        ],
        saves: state(),
      );

      expect(items.map((LibraryArtistItem i) => i.name), <String>[
        'Reciente',
        'Sin pareja A',
        'Sin pareja B',
      ]);
      expect(items.first.browseId, 'UC2');
      expect(items.first.followedAt, DateTime.utc(2026, 10, 3));
      expect(items.first.catalogArtistId, 'a-1');
    });

    test('con fechas iguales conserva el orden recibido', () async {
      await start();
      final DateTime same = DateTime.utc(2026, 10, 1);
      final List<LibraryArtistItem> artists = mergeLibraryArtists(
        catalog: <FollowedArtistEntry>[
          for (int i = 0; i < 100; i++) _catalogArtist('a-$i', 'N$i', at: same),
        ],
        external: const <ExternalFollowedArtistEntry>[],
        saves: state(),
      );
      expect(artists.map((LibraryArtistItem i) => i.name).toList(), <String>[
        for (int i = 0; i < 100; i++) 'N$i',
      ]);

      final List<LibraryAlbumItem> albums = mergeLibraryAlbums(
        catalog: <SavedAlbumEntry>[
          for (int i = 0; i < 100; i++) _savedAlbum('M$i', at: same),
        ],
        saves: state(),
      );
      expect(albums.map((LibraryAlbumItem i) => i.title).toList(), <String>[
        for (int i = 0; i < 100; i++) 'Disco M$i',
      ]);
    });
  });

  group('álbumes mezclados', () {
    test('las copias guardadas, la más reciente primero', () async {
      await start();
      final List<LibraryAlbumItem> items = mergeLibraryAlbums(
        catalog: <SavedAlbumEntry>[
          _savedAlbum('al-1', at: DateTime.utc(2026, 10, 1)),
          _savedAlbum('al-2', at: DateTime.utc(2026, 10, 3), browseId: 'MPRE1'),
        ],
        saves: state(),
      );

      expect(items.map((LibraryAlbumItem i) => i.title).toList(), <String>[
        'Disco al-2',
        'Disco al-1',
      ]);
      expect(items.first.browseId, 'MPRE1');
    });

    test('quitar por browseId y guardar luego por id: tras releer la copia '
        'vuelve a la lista', () async {
      await start();
      final SavedAlbumEntry copy = _savedAlbum('al-1', browseId: 'MPRE1');
      server.albumEntries = <SavedAlbumEntry>[copy];

      await controller().unsaveExternalAlbum('MPRE1');
      await controller().saveAlbum('al-1');
      await container.read(savedAlbumsControllerProvider.notifier).reload();

      expect(
        mergeLibraryAlbums(
          catalog: container.read(savedAlbumsControllerProvider).entries,
          saves: state(),
        ),
        hasLength(1),
      );
    });

    test('quitar una copia la saca de la lista al momento', () async {
      await start();
      server.writeGate = Completer<void>().future;

      unawaited(controller().unsaveAlbum('al-1'));

      expect(
        mergeLibraryAlbums(
          catalog: <SavedAlbumEntry>[_savedAlbum('al-1')],
          saves: state(),
        ),
        isEmpty,
      );
    });
  });

  group('estado de las listas mezcladas', () {
    Future<void> reloadAll() async {
      await container.read(followedArtistsControllerProvider.notifier).reload();
      await container
          .read(followedExternalArtistsControllerProvider.notifier)
          .reload();
      await container.read(savedAlbumsControllerProvider.notifier).reload();
    }

    test('si fallan los artistas externos se pinta el catálogo con el error '
        'a la vista, y los álbumes no se ven afectados', () async {
      await start();
      server.failExternalLists = true;
      await reloadAll();

      final LibraryListStatus artists = container.read(
        libraryArtistsStatusProvider,
      );
      expect(artists.hasLoaded, isTrue);
      expect(artists.error, LibrarySavesErrorCode.network);
      final LibraryListStatus albums = container.read(
        libraryAlbumsStatusProvider,
      );
      expect(albums.hasLoaded, isTrue);
      expect(albums.error, isNull);
    });

    test('si falla el catálogo, los álbumes quedan sin nada que pintar y '
        'con el error a la vista', () async {
      await start();
      server.failCatalogLists = true;
      await reloadAll();

      final LibraryListStatus albums = container.read(
        libraryAlbumsStatusProvider,
      );
      expect(albums.hasLoaded, isFalse);
      expect(albums.error, LibrarySavesErrorCode.network);
      // Los artistas siguen pintándose con lo externo.
      final LibraryListStatus artists = container.read(
        libraryArtistsStatusProvider,
      );
      expect(artists.hasLoaded, isTrue);
      expect(artists.error, LibrarySavesErrorCode.network);
    });

    test('si fallan las dos mitades de artistas no hay nada que pintar: '
        'error completo', () async {
      await start();
      server.failCatalogLists = true;
      server.failExternalLists = true;
      await reloadAll();

      final LibraryListStatus artists = container.read(
        libraryArtistsStatusProvider,
      );
      expect(artists.hasLoaded, isFalse);
      expect(artists.error, LibrarySavesErrorCode.network);
    });
  });

  group('listas externas', () {
    test('recorre todas las páginas y relee al volver', () async {
      await start();
      server.externalArtistEntries = <ExternalFollowedArtistEntry>[
        for (int i = 0; i < 60; i++) _externalArtist('UC$i', 'N$i'),
      ];

      await container
          .read(followedExternalArtistsControllerProvider.notifier)
          .reload();

      expect(
        container.read(followedExternalArtistsControllerProvider).entries,
        hasLength(60),
      );
      expect(container.read(libraryArtistsProvider), hasLength(60));
      expect(container.read(libraryAlbumsProvider), isEmpty);
      // Los providers de catálogo existen y siguen vacíos.
      expect(
        container.read(followedArtistsControllerProvider).entries,
        isEmpty,
      );
      expect(container.read(savedAlbumsControllerProvider).entries, isEmpty);
    });
  });

  group('sesión', () {
    test('al cerrar sesión se vacían los overrides externos y las '
        'listas', () async {
      await start();
      server.externalArtistEntries = <ExternalFollowedArtistEntry>[
        _externalArtist('UC1', 'N'),
      ];
      await container
          .read(followedExternalArtistsControllerProvider.notifier)
          .reload();
      await controller().followExternalArtist('UC1');
      await controller().saveExternalAlbum('MPRE1');
      await pumpEventQueue();

      session().signInAs(null);
      await pumpEventQueue();

      expect(state().followedExternalArtistOverrides, isEmpty);
      expect(state().savedExternalAlbumOverrides, isEmpty);
      expect(
        container.read(followedExternalArtistsControllerProvider).entries,
        isEmpty,
      );
    });

    test('una respuesta tardía de la sesión anterior no se aplica ni '
        'avisa', () async {
      await start();
      server.failWith = LibrarySavesErrorCode.network;
      final Completer<void> gate = Completer<void>();
      server.writeGate = gate.future;
      final Future<LibrarySavesErrorCode?> write = controller()
          .followExternalArtist('UC1');

      session().signInAs(null);
      await pumpEventQueue();
      gate.complete();
      await write;
      await pumpEventQueue();

      expect(state().followedExternalArtistOverrides, isEmpty);
      expect(toast(), isNull);
    });

    test(
      'invalidar el provider olvida la cola de escrituras externas',
      () async {
        await start();
        final Completer<void> gate = Completer<void>();
        server.writeGate = gate.future;
        final Future<LibrarySavesErrorCode?> write = controller()
            .saveExternalAlbum('MPRE1');
        await pumpEventQueue();

        container.invalidate(librarySavesControllerProvider);
        server.failWith = LibrarySavesErrorCode.network;
        gate.complete();
        await write;
        await pumpEventQueue();

        expect(state().savedExternalAlbumOverrides, isEmpty);
        expect(toast(), isNull);
      },
    );
  });
}
