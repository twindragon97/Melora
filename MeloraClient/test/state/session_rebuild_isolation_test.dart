// M10, re-revisión: aislamiento entre usuarios al reconstruirse los
// controladores.
//
// Cerrar sesión invalida los providers (`ref.container.invalidate`) **antes** de
// cambiar el estado de la sesión, así que el `ref.listen` de cada controlador
// no llega a ver el cambio. Invalidar no crea un `Notifier` nuevo: la instancia
// y sus campos sobreviven. Por eso estas pruebas usan la sesión real
// (`connect`/`signIn`/`signOut`) y miran lo observable del usuario B tras salir
// A, no sólo que el provider se descarte.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show ProviderListenable;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/state/followed_artists_controller.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/liked_view_sort.dart';
import 'package:melora_client/state/followed_artists_view.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/playlist_view_sort.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/saved_albums_controller.dart';
import 'package:melora_client/state/saved_albums_view.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_playlist_view_sort_store.dart';
import '../support/fake_playlists_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_token_store.dart';
import '../support/playlist_download_fakes.dart';
import '../support/playlist_rows.dart';

/// Doble con las lecturas de álbumes y artistas retenibles: una respuesta de A
/// que llega cuando ya cerró sesión.
class _GatedRepository extends FakeLibrarySavesRepository {
  _GatedRepository({super.likedEntries});

  Completer<void>? albumsGate;
  Completer<void>? artistsGate;

  @override
  Future<LibrarySavesResult<LibraryPage<SavedAlbumEntry>>> savedAlbums({
    required String baseUrl,
    String? cursor,
    int? limit,
  }) async {
    final snapshot = await super.savedAlbums(
      baseUrl: baseUrl,
      cursor: cursor,
      limit: limit,
    );
    await albumsGate?.future;
    return snapshot;
  }

  @override
  Future<LibrarySavesResult<LibraryPage<FollowedArtistEntry>>> followedArtists({
    required String baseUrl,
    String? cursor,
    int? limit,
  }) async {
    final snapshot = await super.followedArtists(
      baseUrl: baseUrl,
      cursor: cursor,
      limit: limit,
    );
    await artistsGate?.future;
    return snapshot;
  }
}

List<LikedTrackEntry> _likedEntries(int count, {Set<int> queued = const {}}) =>
    <LikedTrackEntry>[
      for (int i = 0; i < count; i++)
        LikedTrackEntry(
          addedAt: DateTime.utc(2026, 10, 18),
          row: buildPlaylistEntry(
            'liked-track-$i',
            'track-$i',
            availability: queued.contains(i)
                ? Availability.queued
                : Availability.available,
          ).row,
        ),
    ];

void main() {
  late _GatedRepository server;
  late FakeLikedViewSortStore likedViewStore;
  late FakeSavedAlbumsViewStore savedAlbumsViewStore;
  late FakeFollowedArtistsViewStore followedArtistsViewStore;
  late FakePlaylistViewSortStore playlistViewStore;
  late ProviderContainer container;
  late String currentUserId;

  Future<void> signIn(String username) => container
      .read(sessionControllerProvider.notifier)
      .signIn(
        username: username,
        password: 'irrelevant-password',
        rememberDevice: true,
      );

  setUp(() async {
    currentUserId = 'user-a';
    server = _GatedRepository(likedEntries: _likedEntries(60, queued: {55}));
    likedViewStore = FakeLikedViewSortStore();
    savedAlbumsViewStore = FakeSavedAlbumsViewStore();
    followedArtistsViewStore = FakeFollowedArtistsViewStore();
    playlistViewStore = FakePlaylistViewSortStore();
    container = ProviderContainer(
      overrides: [
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        albumPollSchedulerProvider.overrideWithValue(
          ManualPollScheduler().call,
        ),
        handshakeRepositoryProvider.overrideWithValue(
          FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
        ),
        authRepositoryProvider.overrideWithValue(
          FakeAuthRepository(
            ({
              required String baseUrl,
              required String username,
              required String password,
              required bool rememberDevice,
              String? deviceName,
              String? platform,
              String? deviceId,
            }) async => LoginSuccess(
              buildLoginResponse(userId: currentUserId, username: username),
            ),
            bootstrapHandler: ({required String baseUrl}) async =>
                BootstrapSuccess(buildBootstrapResponse(userId: currentUserId)),
          ),
        ),
        tokenStoreProvider.overrideWithValue(FakeTokenStore()),
        librarySavesRepositoryProvider.overrideWithValue(server),
        playlistsRepositoryProvider.overrideWithValue(
          FakePlaylistsRepository(),
        ),
        likedViewSortStoreProvider.overrideWithValue(likedViewStore),
        savedAlbumsViewStoreProvider.overrideWithValue(savedAlbumsViewStore),
        followedArtistsViewStoreProvider.overrideWithValue(
          followedArtistsViewStore,
        ),
        playlistViewSortStoreProvider.overrideWithValue(playlistViewStore),
      ],
    );
    addTearDown(container.dispose);
    await container
        .read(sessionControllerProvider.notifier)
        .connect('https://melora.test');
    await signIn('alice');
  });

  /// Mantiene vivo el provider, como hace la aplicación: así la invalidación
  /// reconstruye en vez de dejarlo para la siguiente lectura.
  void keepAlive(ProviderListenable<Object?> provider) {
    container.listen(provider, (_, _) {});
  }

  Future<void> signOutThenSignInAsB() async {
    await container.read(sessionControllerProvider.notifier).signOut();
    currentUserId = 'user-b';
    await signIn('bea');
  }

  test('una escritura de A que esperaba turno no se envía con la sesión de B '
      'ni le avisa de un fallo', () async {
    keepAlive(librarySavesControllerProvider);
    final LibrarySavesController saves = container.read(
      librarySavesControllerProvider.notifier,
    );
    await pumpEventQueue();
    server.calls.clear();
    final Completer<void> gate = Completer<void>();
    server.writeGate = gate.future;
    server.scriptedWriteOutcomes.addAll(<LibrarySavesErrorCode?>[
      LibrarySavesErrorCode.network,
      LibrarySavesErrorCode.network,
    ]);
    final int generationOfA = saves.sessionGeneration;

    // La primera queda retenida en el servidor; la segunda, esperando turno.
    unawaited(saves.like('t1'));
    unawaited(saves.unlike('t1'));
    await pumpEventQueue();
    expect(server.calls, <String>['likeTrack:t1']);

    await signOutThenSignInAsB();
    gate.complete();
    await pumpEventQueue();

    expect(
      server.calls,
      isNot(contains('unlikeTrack:t1')),
      reason: 'la escritura de A no sale con la sesión de B',
    );
    expect(container.read(toastControllerProvider).message, isNull);
    expect(
      container.read(librarySavesControllerProvider.notifier),
      same(saves),
      reason: 'invalidar no crea un Notifier nuevo: es la premisa',
    );
    expect(saves.sessionGeneration, greaterThan(generationOfA));
    expect(
      container.read(librarySavesControllerProvider).likedOverrides,
      isEmpty,
    );
  });

  test('A abre Liked, cierra sesión y entra B: engancharse al sondeo no '
      'lanza', () async {
    keepAlive(likedSongsControllerProvider);
    final LikedSongsController liked = container.read(
      likedSongsControllerProvider.notifier,
    );
    await liked.reload();
    expect(container.read(likedSongsControllerProvider).entries, hasLength(60));
    final int generationOfA = liked.sessionGeneration;

    await signOutThenSignInAsB();
    await pumpEventQueue();

    expect(container.read(likedSongsControllerProvider).entries, isEmpty);
    expect(liked.sessionGeneration, greaterThan(generationOfA));
    expect(liked.attachPolling, returnsNormally);
    liked.detachPolling();
  });

  test('tras cerrar sesión, la lista de álbumes de A que seguía en vuelo no '
      'se aplica', () async {
    server.albumEntries = <SavedAlbumEntry>[];
    keepAlive(savedAlbumsControllerProvider);
    final SavedAlbumsController albums = container.read(
      savedAlbumsControllerProvider.notifier,
    );
    final Completer<void> gate = server.albumsGate = Completer<void>();
    final Future<void> reloading = albums.reload();
    await pumpEventQueue();

    // La respuesta de A llega justo tras cerrar sesión, antes de que entre B.
    await container.read(sessionControllerProvider.notifier).signOut();
    // Una pantalla que la observa la reconstruye en cuanto se invalida.
    container.read(savedAlbumsControllerProvider);
    gate.complete();
    await reloading;
    await pumpEventQueue();

    final SavedAlbumsState state = container.read(
      savedAlbumsControllerProvider,
    );
    expect(state.hasLoaded, isFalse, reason: 'la respuesta de A no entra');
    expect(state.isLoading, isFalse);
  });

  test('tras cerrar sesión, la lista de artistas de A que seguía en vuelo no '
      'se aplica', () async {
    keepAlive(followedArtistsControllerProvider);
    final FollowedArtistsController artists = container.read(
      followedArtistsControllerProvider.notifier,
    );
    final Completer<void> gate = server.artistsGate = Completer<void>();
    final Future<void> reloading = artists.reload();
    await pumpEventQueue();

    await container.read(sessionControllerProvider.notifier).signOut();
    // Una pantalla que la observa la reconstruye en cuanto se invalida.
    container.read(followedArtistsControllerProvider);
    gate.complete();
    await reloading;
    await pumpEventQueue();

    final FollowedArtistsState state = container.read(
      followedArtistsControllerProvider,
    );
    expect(state.hasLoaded, isFalse, reason: 'la respuesta de A no entra');
    expect(state.isLoading, isFalse);
  });

  test('la elección de orden de B no se escribe en la clave de A', () async {
    keepAlive(likedViewSortProvider);
    container.read(likedViewSortProvider);
    await pumpEventQueue();
    container
        .read(likedViewSortProvider.notifier)
        .select(LikedViewSortKey.title);
    await pumpEventQueue();
    final String? recordOfA = likedViewStore.records['user-a'];
    expect(recordOfA, isNotNull);

    await signOutThenSignInAsB();
    // B elige antes de que termine de cargarse lo suyo.
    container
        .read(likedViewSortProvider.notifier)
        .select(LikedViewSortKey.artist);
    await pumpEventQueue();

    expect(likedViewStore.records['user-a'], recordOfA);
    expect(likedViewStore.records['user-b'], isNotNull);
  });

  test('la elección de orden de B en playlists no se escribe en la clave de '
      'A', () async {
    keepAlive(playlistViewSortProvider);
    container.read(playlistViewSortProvider);
    await pumpEventQueue();
    container
        .read(playlistViewSortProvider.notifier)
        .select('playlist-1', PlaylistViewSortKey.title);
    await pumpEventQueue();
    final String? recordOfA = playlistViewStore.records['user-a'];
    expect(recordOfA, isNotNull);

    await signOutThenSignInAsB();
    // B elige antes de que termine de cargarse lo suyo.
    container
        .read(playlistViewSortProvider.notifier)
        .select('playlist-1', PlaylistViewSortKey.duration);
    await pumpEventQueue();

    expect(playlistViewStore.records['user-a'], recordOfA);
    expect(playlistViewStore.records['user-b'], isNotNull);
  });

  test('la elección de vista de álbumes de B no se escribe en la clave de '
      'A', () async {
    keepAlive(savedAlbumsViewProvider);
    container.read(savedAlbumsViewProvider);
    await pumpEventQueue();
    container
        .read(savedAlbumsViewProvider.notifier)
        .select(SavedAlbumsView.title);
    await pumpEventQueue();
    final String? recordOfA = savedAlbumsViewStore.records['user-a'];
    expect(recordOfA, isNotNull);

    await signOutThenSignInAsB();
    container
        .read(savedAlbumsViewProvider.notifier)
        .select(SavedAlbumsView.artist);
    await pumpEventQueue();

    expect(savedAlbumsViewStore.records['user-a'], recordOfA);
    expect(savedAlbumsViewStore.records['user-b'], isNotNull);
  });

  test('la elección de vista de artistas de B no se escribe en la clave de '
      'A', () async {
    keepAlive(followedArtistsViewProvider);
    container.read(followedArtistsViewProvider);
    await pumpEventQueue();
    container
        .read(followedArtistsViewProvider.notifier)
        .select(FollowedArtistsView.name);
    await pumpEventQueue();
    final String? recordOfA = followedArtistsViewStore.records['user-a'];
    expect(recordOfA, isNotNull);

    await signOutThenSignInAsB();
    container
        .read(followedArtistsViewProvider.notifier)
        .select(FollowedArtistsView.recents);
    await pumpEventQueue();

    expect(followedArtistsViewStore.records['user-a'], recordOfA);
    expect(followedArtistsViewStore.records['user-b'], isNotNull);
  });

  test('la cola de B no hereda el aleatorio ni las pistas de A', () async {
    keepAlive(queueControllerProvider);
    final QueueController queue = container.read(
      queueControllerProvider.notifier,
    );
    queue.setQueue(
      <String>['a1', 'a2', 'a3', 'a4', 'a5'],
      tracksByTrackId: <String, Track>{
        'a1': const Track(
          id: 'a1',
          title: 'Song of A',
          artistId: 'artist-a',
          artistName: 'Artist A',
          albumId: null,
          albumName: null,
          duration: Duration(minutes: 3),
          artworkId: 'a1',
          trackNumber: 1,
          isExplicit: false,
          variantKey: 'lossless',
        ),
      },
    );
    queue.setShuffle(true);
    expect(queue.isShuffled, isTrue);
    expect(queue.trackForTrackId('a1'), isNotNull);

    await signOutThenSignInAsB();
    await pumpEventQueue();
    queue.setQueue(<String>['b1', 'b2', 'b3', 'b4', 'b5']);

    expect(queue.isShuffled, isFalse);
    expect(container.read(queueControllerProvider).trackIds, <String>[
      'b1',
      'b2',
      'b3',
      'b4',
      'b5',
    ]);
    expect(queue.trackForTrackId('a1'), isNull);
  });

  test(
    'las playlists de A no conservan la generación al cerrar sesión',
    () async {
      keepAlive(playlistsControllerProvider);
      final PlaylistsController playlists = container.read(
        playlistsControllerProvider.notifier,
      );
      await pumpEventQueue();
      final int generationOfA = playlists.sessionGeneration;

      await signOutThenSignInAsB();

      expect(playlists.sessionGeneration, greaterThan(generationOfA));
    },
  );
}
