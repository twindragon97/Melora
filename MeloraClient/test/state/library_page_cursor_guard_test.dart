// Auditoría de M10: un servidor que repite el mismo `next_cursor` (o que no
// termina nunca) no puede dejar a `reload` de Liked, guardados y seguidos
// pidiendo páginas para siempre. Corta con `invalidResponse` y deja lo ya
// cargado.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/state/followed_artists_controller.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/saved_albums_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';

/// Servidor roto: toda página trae un cursor que [nextCursorFor] decide.
class _EndlessServer extends FakeLibrarySavesRepository {
  _EndlessServer(this.nextCursorFor);

  final String Function(int requestNumber) nextCursorFor;
  int requests = 0;

  LibraryPage<T> _page<T>() =>
      LibraryPage<T>(items: <T>[], nextCursor: nextCursorFor(++requests));

  @override
  Future<LibrarySavesResult<LibraryPage<LikedTrackEntry>>> likedTracks({
    required String baseUrl,
    String? cursor,
    int? limit,
  }) async => LibrarySavesSuccess(_page<LikedTrackEntry>());

  @override
  Future<LibrarySavesResult<LibraryPage<SavedAlbumEntry>>> savedAlbums({
    required String baseUrl,
    String? cursor,
    int? limit,
  }) async => LibrarySavesSuccess(_page<SavedAlbumEntry>());

  @override
  Future<LibrarySavesResult<LibraryPage<FollowedArtistEntry>>> followedArtists({
    required String baseUrl,
    String? cursor,
    int? limit,
  }) async => LibrarySavesSuccess(_page<FollowedArtistEntry>());
}

void main() {
  ProviderContainer containerWith(_EndlessServer server) {
    FakeSignedInSession.userId = 'user-a';
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        librarySavesRepositoryProvider.overrideWithValue(server),
        albumPollSchedulerProvider.overrideWithValue(
          ManualPollScheduler().call,
        ),
      ],
    );
    addTearDown(container.dispose);
    return container;
  }

  group('cursor repetido', () {
    test('Liked Songs corta tras la segunda página y deja el error', () async {
      final _EndlessServer server = _EndlessServer((_) => 'same');
      final ProviderContainer container = containerWith(server);

      await container.read(likedSongsControllerProvider.notifier).reload();

      final LikedSongsState state = container.read(
        likedSongsControllerProvider,
      );
      expect(server.requests, 2);
      expect(state.error, LibrarySavesErrorCode.invalidResponse);
      expect(state.isLoading, isFalse);
      expect(state.hasLoaded, isTrue);
    });

    test('álbumes guardados corta tras la segunda página', () async {
      final _EndlessServer server = _EndlessServer((_) => 'same');
      final ProviderContainer container = containerWith(server);

      await container.read(savedAlbumsControllerProvider.notifier).reload();

      final SavedAlbumsState state = container.read(
        savedAlbumsControllerProvider,
      );
      expect(server.requests, 2);
      expect(state.error, LibrarySavesErrorCode.invalidResponse);
      expect(state.isLoading, isFalse);
    });

    test('artistas seguidos corta tras la segunda página', () async {
      final _EndlessServer server = _EndlessServer((_) => 'same');
      final ProviderContainer container = containerWith(server);

      await container.read(followedArtistsControllerProvider.notifier).reload();

      final FollowedArtistsState state = container.read(
        followedArtistsControllerProvider,
      );
      expect(server.requests, 2);
      expect(state.error, LibrarySavesErrorCode.invalidResponse);
      expect(state.isLoading, isFalse);
    });
  });

  group('tope de páginas', () {
    test(
      'un servidor cuyo cursor siempre es nuevo se corta en el tope',
      () async {
        final _EndlessServer server = _EndlessServer((int n) => 'cursor-$n');
        final ProviderContainer container = containerWith(server);

        await container.read(likedSongsControllerProvider.notifier).reload();

        expect(server.requests, maxLibraryPages + 1);
        expect(
          container.read(likedSongsControllerProvider).error,
          LibrarySavesErrorCode.invalidResponse,
        );
      },
    );
  });
}
