// M9 C5: crear y editar playlist contra el servidor. Fija: `?add=` viaja como
// `initial_track_id`, Save manda la revisión vigente en `If-Match`, quitar uno
// de dos ítems de la misma pista deja el otro, borrar pide confirmación y un
// fallo de guardado se ve.

import 'dart:async';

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
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/playlists/playlist_editor_screen.dart';
import 'package:melora_client/state/downloads_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../../support/fake_auth_repository.dart';
import '../../support/fake_handshake_repository.dart';
import '../../support/fake_playlists_repository.dart';
import '../../support/fake_record_store.dart';
import '../../support/fake_token_store.dart';

const String _playlistId = 'pl-1';

PlaylistEntry _entry(String itemId, String trackId, String title) {
  return PlaylistEntry(
    itemId: itemId,
    addedAt: DateTime.utc(2026, 10, 1),
    row: TrackListItemResponse(
      itemId: itemId,
      position: 1,
      track: TrackResponse(
        id: trackId,
        title: title,
        artists: const <TrackArtistResponse>[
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
        variant: const TrackVariantResponse(
          versionType: 'original',
          explicitness: 'clean',
          versionLabel: null,
          remasterYear: null,
          isOfficialAudio: true,
        ),
        variantKey: 'vk-$trackId',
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
      availableActions: const <TrackAction>[TrackAction.play],
      assetId: null,
      measuredDurationMs: null,
    ),
  );
}

/// Servidor en memoria que apunta lo que recibe.
class _RecordingRepository extends FakePlaylistsRepository {
  _RecordingRepository(this.entries);

  final List<PlaylistEntry> entries;
  int revision = 3;
  bool failUpdate = false;
  String? createdInitialTrackId;
  int? updateIfMatch;
  String? updatedName;
  final List<String> removedItemIds = <String>[];
  final List<String> deletedIds = <String>[];

  PlaylistSummary _summary() => PlaylistSummary(
    id: _playlistId,
    name: 'Gym mix',
    description: null,
    trackCount: entries.length,
    createdAt: DateTime.utc(2026, 10, 1),
    updatedAt: DateTime.utc(2026, 10, 2),
    revision: revision,
  );

  @override
  Future<PlaylistsResult<List<PlaylistSummary>>> list({
    required String baseUrl,
  }) async =>
      PlaylistsSuccess<List<PlaylistSummary>>(<PlaylistSummary>[_summary()]);

  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) async => PlaylistsSuccess<PlaylistDetail>(
    PlaylistDetail(
      summary: _summary(),
      totalDurationMs: entries.length * 180000,
      items: List<PlaylistEntry>.of(entries),
    ),
    revision: revision,
  );

  @override
  Future<PlaylistsResult<PlaylistSummary>> create({
    required String baseUrl,
    required String name,
    String? description,
    String? initialTrackId,
  }) async {
    createdInitialTrackId = initialTrackId;
    return PlaylistsSuccess<PlaylistSummary>(_summary(), revision: 1);
  }

  @override
  Future<PlaylistsResult<PlaylistSummary>> update({
    required String baseUrl,
    required String playlistId,
    required int ifMatchRevision,
    String? name,
    ({String? value})? description,
  }) async {
    updateIfMatch = ifMatchRevision;
    updatedName = name;
    if (failUpdate) {
      return const PlaylistsFailure<PlaylistSummary>(
        PlaylistsErrorCode.network,
      );
    }
    revision++;
    return PlaylistsSuccess<PlaylistSummary>(_summary(), revision: revision);
  }

  @override
  Future<PlaylistsResult<void>> removeItem({
    required String baseUrl,
    required String playlistId,
    required String itemId,
    int? ifMatchRevision,
  }) async {
    removedItemIds.add(itemId);
    entries.removeWhere((PlaylistEntry e) => e.itemId == itemId);
    revision++;
    return PlaylistsSuccess<void>(null, revision: revision);
  }

  @override
  Future<PlaylistsResult<void>> delete({
    required String baseUrl,
    required String playlistId,
  }) async {
    deletedIds.add(playlistId);
    return const PlaylistsSuccess<void>(null);
  }
}

void main() {
  late ProviderContainer container;
  late _RecordingRepository repository;

  Future<void> pumpAt(
    WidgetTester tester, {
    required String location,
    required List<PlaylistEntry> entries,
  }) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(412, 915);
    addTearDown(tester.view.reset);

    repository = _RecordingRepository(entries);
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
        GoRoute(path: '/', builder: (_, _) => const Text('home-page')),
        GoRoute(
          path: '/playlist/new',
          builder: (_, GoRouterState state) => PlaylistCreateScreen(
            initialTrackId: state.uri.queryParameters['add'],
          ),
        ),
        GoRoute(
          path: '/playlist/:id',
          builder: (_, GoRouterState state) =>
              Text('playlist-${state.pathParameters['id']}'),
        ),
        GoRoute(
          path: '/playlist/:id/edit',
          builder: (_, GoRouterState state) =>
              PlaylistEditScreen(playlistId: state.pathParameters['id']!),
        ),
        GoRoute(
          path: '/library/playlists',
          builder: (_, _) => const Text('index-page'),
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
    unawaited(router.push(location));
    await tester.pumpAndSettle();
  }

  testWidgets('crear con ?add= manda initial_track_id', (
    WidgetTester tester,
  ) async {
    await pumpAt(
      tester,
      location: '/playlist/new?add=track-9',
      entries: <PlaylistEntry>[],
    );

    await tester.enterText(find.byType(EditableText).first, 'Nueva');
    await tester.pump();
    await tester.tap(find.text(AppStrings.createPlaylist).last);
    await tester.pumpAndSettle();

    expect(repository.createdInitialTrackId, 'track-9');
    expect(find.text('playlist-$_playlistId'), findsOneWidget);
  });

  testWidgets('crear sin nombre no llama al servidor', (
    WidgetTester tester,
  ) async {
    await pumpAt(tester, location: '/playlist/new', entries: <PlaylistEntry>[]);

    await tester.tap(find.text(AppStrings.createPlaylist).last);
    await tester.pumpAndSettle();

    expect(find.text(AppStrings.playlistNameRequired), findsOneWidget);
    expect(repository.createdInitialTrackId, isNull);
  });

  testWidgets('Save manda la revision vigente en If-Match', (
    WidgetTester tester,
  ) async {
    await pumpAt(
      tester,
      location: '/playlist/$_playlistId/edit',
      entries: <PlaylistEntry>[_entry('i1', 't1', 'Canción Uno')],
    );

    await tester.enterText(find.byType(EditableText).first, 'Otro nombre');
    await tester.pump();
    await tester.tap(find.text(AppStrings.save));
    await tester.pumpAndSettle();

    expect(repository.updateIfMatch, 3);
    expect(repository.updatedName, 'Otro nombre');
  });

  testWidgets('un fallo de guardado se ve', (WidgetTester tester) async {
    await pumpAt(
      tester,
      location: '/playlist/$_playlistId/edit',
      entries: <PlaylistEntry>[_entry('i1', 't1', 'Canción Uno')],
    );
    repository.failUpdate = true;

    await tester.tap(find.text(AppStrings.save));
    await tester.pumpAndSettle();

    expect(
      container.read(toastControllerProvider).message,
      AppStrings.playlistSaveFailed,
    );
  });

  testWidgets('quitar uno de dos duplicados deja el otro', (
    WidgetTester tester,
  ) async {
    await pumpAt(
      tester,
      location: '/playlist/$_playlistId/edit',
      entries: <PlaylistEntry>[
        _entry('i1', 't1', 'Canción Uno'),
        _entry('i2', 't1', 'Canción Uno'),
      ],
    );
    expect(find.text('Canción Uno'), findsNWidgets(2));

    await tester.tap(find.byIcon(Icons.close_rounded).first);
    await tester.pumpAndSettle();

    expect(repository.removedItemIds, <String>['i1']);
    expect(find.text('Canción Uno'), findsOneWidget);
    expect(find.byKey(const ValueKey<String>('i2')), findsOneWidget);
    expect(find.byKey(const ValueKey<String>('i1')), findsNothing);
  });

  testWidgets('borrar pide confirmacion antes de llamar al servidor', (
    WidgetTester tester,
  ) async {
    await pumpAt(
      tester,
      location: '/playlist/$_playlistId/edit',
      entries: <PlaylistEntry>[_entry('i1', 't1', 'Canción Uno')],
    );

    await tester.tap(find.text(AppStrings.playlistDelete));
    await tester.pumpAndSettle();

    expect(find.text(AppStrings.playlistDeleteConfirmTitle), findsOneWidget);
    expect(repository.deletedIds, isEmpty);

    await tester.tap(find.text(AppStrings.playlistDelete).last);
    await tester.pumpAndSettle();

    expect(repository.deletedIds, <String>[_playlistId]);
    expect(find.text('index-page'), findsOneWidget);
  });
}
