// M9 C6: la hoja «Add to playlist» con datos reales. Fija: la acción sólo se
// ofrece si la fila la trae en `available_actions`; un 409 abre el diálogo de
// duplicado; «Add anyway» repite con `allow_duplicate: true` y «Don't add» no
// llama; «New playlist» navega con `?add=`.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/playlist_cover.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../../support/fake_auth_repository.dart';
import '../../support/fake_handshake_repository.dart';
import '../../support/fake_playlists_repository.dart';
import '../../support/fake_record_store.dart';
import '../../support/fake_token_store.dart';

TrackListItem _item(List<TrackAction> actions) {
  return trackListItemFromResponse(
    TrackListItemResponse(
      itemId: 'row-1',
      position: 1,
      track: const TrackResponse(
        id: 'track-1',
        title: 'Canción Uno',
        artists: <TrackArtistResponse>[
          TrackArtistResponse(
            artistId: 'artist-1',
            name: 'Test Artist',
            role: 'primary',
            position: 0,
          ),
        ],
        album: null,
        durationMs: 180000,
        isrc: null,
        variant: TrackVariantResponse(
          versionType: 'original',
          explicitness: 'clean',
          versionLabel: null,
          remasterYear: null,
          isOfficialAudio: true,
        ),
        variantKey: 'vk-1',
        availability: SharedTrackAvailability.metadataOnly,
        artwork: null,
      ),
      userState: const UserStateResponse(
        isLiked: false,
        inLibrary: false,
        addedAt: null,
      ),
      availability: Availability.available,
      playbackState: PlaybackState.idle,
      downloadProgress: null,
      pickRef: null,
      failure: null,
      availableActions: actions,
      assetId: null,
      measuredDurationMs: null,
    ),
  );
}

class _AddRepository extends FakePlaylistsRepository {
  _AddRepository()
    : super(
        seed: <PlaylistSummary>[
          PlaylistSummary(
            id: 'pl-1',
            name: 'Test',
            description: null,
            trackCount: 0,
            createdAt: DateTime.utc(2026, 10, 1),
            updatedAt: DateTime.utc(2026, 10, 1),
            revision: 1,
            artworkTiles: <ServerArtwork>[
              for (final String id in coverTiles)
                ServerArtwork(
                  artworkId: id,
                  state: ServerArtworkState.available,
                ),
            ],
          ),
        ],
      );

  static const List<String> coverTiles = <String>['t-a', 't-b', 't-c', 't-d'];

  /// `allowDuplicate` de cada llamada a `addItem`.
  final List<bool> addCalls = <bool>[];

  @override
  Future<PlaylistsResult<PlaylistItemAdded>> addItem({
    required String baseUrl,
    required String playlistId,
    required String trackId,
    bool allowDuplicate = false,
    int? ifMatchRevision,
  }) async {
    addCalls.add(allowDuplicate);
    if (!allowDuplicate) {
      return const PlaylistsFailure<PlaylistItemAdded>(
        PlaylistsErrorCode.trackAlreadyPresent,
      );
    }
    return const PlaylistsSuccess<PlaylistItemAdded>(
      PlaylistItemAdded(itemId: 'new-item', position: 2),
      revision: 2,
    );
  }
}

void main() {
  late ProviderContainer container;
  late _AddRepository repository;

  Future<void> pumpOpener(
    WidgetTester tester,
    void Function(BuildContext context, WidgetRef ref) onOpen,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(412, 915);
    addTearDown(tester.view.reset);

    repository = _AddRepository();
    container = ProviderContainer(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        importSchedulerProvider.overrideWithValue((_, _) {}),
        handshakeRepositoryProvider.overrideWithValue(
          FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
        ),
        authRepositoryProvider.overrideWithValue(
          alwaysSucceedingAuthRepository(),
        ),
        tokenStoreProvider.overrideWithValue(FakeTokenStore()),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        playlistsRepositoryProvider.overrideWithValue(repository),
      ],
    );
    addTearDown(container.dispose);
    await container
        .read(sessionControllerProvider.notifier)
        .connect('https://melora.test');
    await container
        .read(sessionControllerProvider.notifier)
        .signIn(
          username: 'joel',
          password: 'irrelevant-password',
          rememberDevice: true,
        );

    final GoRouter router = GoRouter(
      routes: <RouteBase>[
        GoRoute(
          path: '/',
          builder: (_, _) => Scaffold(
            body: Consumer(
              builder: (BuildContext context, WidgetRef ref, _) => TextButton(
                onPressed: () => onOpen(context, ref),
                child: const Text('abrir'),
              ),
            ),
          ),
        ),
        GoRoute(
          path: '/playlist/new',
          builder: (_, GoRouterState state) =>
              Text('nueva-con-${state.uri.queryParameters['add']}'),
        ),
      ],
    );
    addTearDown(router.dispose);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp.router(
          theme: MeloraTheme.mobile(),
          routerConfig: router,
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  Future<void> openAndPickPlaylist(WidgetTester tester) async {
    await tester.tap(find.text('abrir'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Test'));
    await tester.pumpAndSettle();
  }

  testWidgets('la hoja pinta el mosaico de 4 teselas de cada playlist', (
    WidgetTester tester,
  ) async {
    await pumpOpener(
      tester,
      (BuildContext context, WidgetRef ref) => showTrackActionSheet(
        context,
        ref,
        _item(const <TrackAction>[TrackAction.addToPlaylist]),
      ),
    );
    await tester.tap(find.text('abrir'));
    await tester.pumpAndSettle();
    await tester.tap(find.text(AppStrings.actionAddToPlaylist));
    await tester.pumpAndSettle();

    final Finder covers = find.byType(PlaylistCover);
    expect(covers, findsOneWidget);
    expect(
      tester.widget<PlaylistCover>(covers).tiles,
      _AddRepository.coverTiles,
    );
  });

  testWidgets('una fila sin add_to_playlist no ofrece la acción', (
    WidgetTester tester,
  ) async {
    await pumpOpener(
      tester,
      (BuildContext context, WidgetRef ref) => showTrackActionSheet(
        context,
        ref,
        _item(const <TrackAction>[TrackAction.play]),
      ),
    );

    await tester.tap(find.text('abrir'));
    await tester.pumpAndSettle();

    expect(find.text(AppStrings.actionPlay), findsOneWidget);
    expect(find.text(AppStrings.actionAddToPlaylist), findsNothing);
  });

  testWidgets('una fila con add_to_playlist sí la ofrece', (
    WidgetTester tester,
  ) async {
    await pumpOpener(
      tester,
      (BuildContext context, WidgetRef ref) => showTrackActionSheet(
        context,
        ref,
        _item(const <TrackAction>[TrackAction.play, TrackAction.addToPlaylist]),
      ),
    );

    await tester.tap(find.text('abrir'));
    await tester.pumpAndSettle();

    expect(find.text(AppStrings.actionAddToPlaylist), findsOneWidget);
  });

  testWidgets('409: «Add anyway» repite con allow_duplicate true', (
    WidgetTester tester,
  ) async {
    await pumpOpener(
      tester,
      (BuildContext context, WidgetRef ref) =>
          showAddToPlaylistSheet(context, ref, 'track-1'),
    );

    await openAndPickPlaylist(tester);
    expect(find.text(AppStrings.addToPlaylistDuplicateTitle), findsOneWidget);
    expect(repository.addCalls, <bool>[false]);

    await tester.tap(find.text(AppStrings.addToPlaylistAddAnyway));
    await tester.pumpAndSettle();

    expect(repository.addCalls, <bool>[false, true]);
    expect(
      container.read(toastControllerProvider).message,
      AppStrings.addedToPlaylist('Test'),
    );
  });

  testWidgets('409: «Don\'t add» no vuelve a llamar', (
    WidgetTester tester,
  ) async {
    await pumpOpener(
      tester,
      (BuildContext context, WidgetRef ref) =>
          showAddToPlaylistSheet(context, ref, 'track-1'),
    );

    await openAndPickPlaylist(tester);
    await tester.tap(find.text(AppStrings.addToPlaylistDontAdd));
    await tester.pumpAndSettle();

    expect(repository.addCalls, <bool>[false]);
    expect(container.read(toastControllerProvider).message, isNull);
  });

  testWidgets('«New playlist» navega con ?add= la pista', (
    WidgetTester tester,
  ) async {
    await pumpOpener(
      tester,
      (BuildContext context, WidgetRef ref) =>
          showAddToPlaylistSheet(context, ref, 'track-1'),
    );

    await tester.tap(find.text('abrir'));
    await tester.pumpAndSettle();
    await tester.tap(find.text(AppStrings.addToPlaylistCreateNew));
    await tester.pumpAndSettle();

    expect(find.text('nueva-con-track-1'), findsOneWidget);
  });
}
