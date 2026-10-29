// M20 CF4 (m20 §4.4): cuando una relectura convierte una fila sin pista en una
// fila con pista, se anuncia («{title} found», o un solo aviso agrupado) y la
// fila nueva se resalta en su sitio; en seco con animaciones apagadas.

import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/detail/playlist_screen.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/optimism_scheduler.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../../support/fake_auth_repository.dart';
import '../../support/fake_handshake_repository.dart';
import '../../support/fake_library_saves_repository.dart';
import '../../support/fake_playlist_view_sort_store.dart';
import '../../support/fake_playlists_repository.dart';
import '../../support/fake_record_store.dart';
import '../../support/fake_token_store.dart';
import '../../support/quiet_downloads_sync.dart';

const String _playlistId = 'pl-1';
TrackListItemResponse _row(
  String itemId,
  String trackId,
  String title, {
  required int position,
}) {
  return TrackListItemResponse(
    itemId: itemId,
    position: position,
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
  );
}

PlaylistEntry entryFor(
  String itemId,
  String trackId,
  String title,
  int position,
) => PlaylistEntry(
  itemId: itemId,
  addedAt: DateTime.utc(2026, 10, 1),
  row: _row(itemId, trackId, title, position: position),
);

UnresolvedPlaylistItem gapFor(
  String itemId,
  String title,
  int position,
  UnresolvedStatus status,
) => UnresolvedPlaylistItem(
  itemId: itemId,
  addedAt: DateTime.utc(2026, 10, 1),
  position: position,
  resolutionId: 'res-$itemId',
  status: status,
  title: title,
  artists: const <String>['Gap Artist'],
  durationMs: 215000,
);

class _MutableRepository extends FakePlaylistsRepository {
  List<PlaylistEntry> entries = <PlaylistEntry>[];
  List<UnresolvedPlaylistItem> gaps = <UnresolvedPlaylistItem>[];

  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) async {
    return PlaylistsSuccess<PlaylistDetail>(
      PlaylistDetail(
        summary: PlaylistSummary(
          id: _playlistId,
          name: 'Imported mix',
          description: null,
          trackCount: entries.length,
          createdAt: DateTime.utc(2026, 10, 1),
          updatedAt: DateTime.utc(2026, 10, 2),
          revision: 3,
          unresolvedCount: gaps.length,
        ),
        totalDurationMs: entries.length * 180000,
        items: entries,
        unresolvedItems: gaps,
      ),
      revision: 3,
    );
  }
}

class _ReduceMotion implements ui.AccessibilityFeatures {
  @override
  bool get reduceMotion => true;

  @override
  dynamic noSuchMethod(Invocation invocation) => false;
}

void main() {
  late _MutableRepository repository;
  late ProviderContainer container;
  late List<String> announcements;

  Future<void> pumpScreen(
    WidgetTester tester, {
    required MeloraShell shell,
    bool disableAnimations = false,
  }) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = shell == MeloraShell.mobile
        ? const Size(412, 915)
        : const Size(1440, 900);
    addTearDown(tester.view.reset);

    announcements = <String>[];
    tester.binding.defaultBinaryMessenger.setMockDecodedMessageHandler<dynamic>(
      SystemChannels.accessibility,
      (dynamic message) async {
        final Map<Object?, Object?> map = message as Map<Object?, Object?>;
        if (map['type'] == 'announce') {
          final Map<Object?, Object?> data =
              map['data']! as Map<Object?, Object?>;
          announcements.add(data['message']! as String);
        }
        return null;
      },
    );
    addTearDown(
      () => tester.binding.defaultBinaryMessenger
          .setMockDecodedMessageHandler<dynamic>(
            SystemChannels.accessibility,
            null,
          ),
    );

    container = ProviderContainer(
      overrides: [
        ...quietDownloadRowsReader,
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        optimismSchedulerProvider.overrideWithValue((_, _) {}),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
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
        playlistViewSortStoreProvider.overrideWithValue(
          FakePlaylistViewSortStore(),
        ),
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

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MediaQuery(
          data: MediaQueryData(disableAnimations: disableAnimations),
          child: MaterialApp(
            theme: shell == MeloraShell.mobile
                ? MeloraTheme.mobile()
                : MeloraTheme.desktop(),
            home: const Scaffold(body: PlaylistScreen(playlistId: _playlistId)),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  /// Ordena que ahora `g2`, `g3`... tengan pista y relee el detalle.
  Future<void> resolve(WidgetTester tester, List<String> ids) async {
    repository.gaps = <UnresolvedPlaylistItem>[
      for (final UnresolvedPlaylistItem gap in repository.gaps)
        if (!ids.contains(gap.itemId)) gap,
    ];
    repository.entries = <PlaylistEntry>[
      ...repository.entries,
      for (final String id in ids) entryFor(id, 't-$id', 'Found $id', 2),
    ];
    await container
        .read(playlistsControllerProvider.notifier)
        .openDetail(_playlistId);
    await tester.pump();
  }

  void seed() {
    repository = _MutableRepository()
      ..entries = <PlaylistEntry>[entryFor('i1', 't1', 'Primera', 1)]
      ..gaps = <UnresolvedPlaylistItem>[
        for (final String id in <String>['g2', 'g3', 'g4'])
          gapFor(id, 'Gap $id', 2, UnresolvedStatus.notFound),
      ];
  }

  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('primera carga: ningún anuncio', (WidgetTester tester) async {
        seed();
        await pumpScreen(tester, shell: shell, disableAnimations: true);
        await tester.pump();

        expect(announcements, isEmpty);
      });

      testWidgets('una fila resuelta: un anuncio con su título', (
        WidgetTester tester,
      ) async {
        seed();
        await pumpScreen(tester, shell: shell, disableAnimations: true);

        await resolve(tester, <String>['g2']);
        await tester.pump();

        expect(announcements, <String>['Gap g2 found']);
        expect(find.text('Found g2'), findsOneWidget);
      });

      testWidgets('tres filas a la vez: un solo anuncio agrupado', (
        WidgetTester tester,
      ) async {
        seed();
        await pumpScreen(tester, shell: shell, disableAnimations: true);

        await resolve(tester, <String>['g2', 'g3', 'g4']);
        await tester.pump();

        expect(announcements, <String>['3 songs found']);
      });
    });
  }

  testWidgets('con animaciones: la fila nueva se resalta (control positivo)', (
    WidgetTester tester,
  ) async {
    seed();
    await pumpScreen(tester, shell: MeloraShell.mobile);

    await resolve(tester, <String>['g2']);
    await tester.pump();

    expect(tester.hasRunningAnimations, isTrue);
    await tester.pumpAndSettle();
  });

  testWidgets('disableAnimations: sin animación', (WidgetTester tester) async {
    seed();
    await pumpScreen(
      tester,
      shell: MeloraShell.mobile,
      disableAnimations: true,
    );

    await resolve(tester, <String>['g2']);
    await tester.pump();

    expect(announcements, <String>['Gap g2 found']);
    expect(tester.hasRunningAnimations, isFalse);
  });

  testWidgets('reduceMotion: sin animación', (WidgetTester tester) async {
    seed();
    tester.platformDispatcher.accessibilityFeaturesTestValue = _ReduceMotion();
    addTearDown(tester.platformDispatcher.clearAccessibilityFeaturesTestValue);
    await pumpScreen(tester, shell: MeloraShell.mobile);

    await resolve(tester, <String>['g2']);
    await tester.pump();

    expect(announcements, <String>['Gap g2 found']);
    expect(tester.hasRunningAnimations, isFalse);
  });
}
