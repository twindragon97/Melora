// M10, arreglo de revisión (`m10-saves.md` §2.5): cerrar sesión invalida los
// siete proveedores de likes, álbumes y artistas, sin depender de que cada uno
// se escuche a sí mismo.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/followed_artists_controller.dart';
import 'package:melora_client/state/followed_artists_view.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/liked_view_sort.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/saved_albums_controller.dart';
import 'package:melora_client/state/saved_albums_view.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_token_store.dart';

/// Los proveedores que Riverpod descarta (lo que hace `invalidate`).
base class _DisposedProviders extends ProviderObserver {
  final Set<Object> providers = <Object>{};

  @override
  void didDisposeProvider(ProviderObserverContext context) {
    providers.add(context.provider);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late ProviderContainer container;
  late _DisposedProviders disposed;

  setUp(() async {
    disposed = _DisposedProviders();
    container = ProviderContainer(
      observers: [disposed],
      overrides: [
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        handshakeRepositoryProvider.overrideWithValue(
          FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
        ),
        authRepositoryProvider.overrideWithValue(
          alwaysSucceedingAuthRepository(),
        ),
        tokenStoreProvider.overrideWithValue(FakeTokenStore()),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
        savedAlbumsViewStoreProvider.overrideWithValue(
          FakeSavedAlbumsViewStore(),
        ),
        followedArtistsViewStoreProvider.overrideWithValue(
          FakeFollowedArtistsViewStore(),
        ),
      ],
    );
    addTearDown(container.dispose);
    final SessionController session = container.read(
      sessionControllerProvider.notifier,
    );
    await session.connect('https://melora.test');
    await session.signIn(
      username: 'joel',
      password: 'irrelevant-password',
      rememberDevice: true,
    );
  });

  test('cerrar sesión invalida los siete proveedores de la biblioteca '
      'guardada', () async {
    // Se leen todos: sólo se descarta lo que existe.
    container.read(librarySavesControllerProvider);
    container.read(likedSongsControllerProvider);
    container.read(savedAlbumsControllerProvider);
    container.read(followedArtistsControllerProvider);
    container.read(likedViewSortProvider);
    container.read(savedAlbumsViewProvider);
    container.read(followedArtistsViewProvider);
    await pumpEventQueue();
    disposed.providers.clear();

    await container.read(sessionControllerProvider.notifier).signOut();
    await pumpEventQueue();

    expect(
      disposed.providers,
      containsAll(<Object>[
        librarySavesControllerProvider,
        likedSongsControllerProvider,
        savedAlbumsControllerProvider,
        followedArtistsControllerProvider,
        likedViewSortProvider,
        savedAlbumsViewProvider,
        followedArtistsViewProvider,
      ]),
    );
  });
}
