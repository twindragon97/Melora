// M9 C10 (D-176): orden de vista local dentro de una playlist. Fija que ordenar
// cambia lo que se ve, no llama al repositorio, no toca el orden guardado (el
// editor y `moveItem` siguen con los índices guardados), se puede invertir y
// que los duplicados (D-175) conservan sus dos filas.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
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
import 'package:melora_client/features/detail/playlist_screen.dart';
import 'package:melora_client/features/playlists/playlist_editor_screen.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/playlist_view_sort.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../../support/fake_auth_repository.dart';
import '../../support/quiet_downloads_sync.dart';
import '../../support/fake_handshake_repository.dart';
import '../../support/fake_playlists_repository.dart';
import '../../support/fake_playlist_view_sort_store.dart';
import '../../support/fake_record_store.dart';
import '../../support/fake_token_store.dart';

const String _playlistId = 'pl-1';

PlaylistEntry _entry(
  String itemId,
  String trackId,
  String title, {
  required int day,
  required int durationMs,
  String? album,
}) {
  return PlaylistEntry(
    itemId: itemId,
    addedAt: DateTime.utc(2026, 10, day),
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
        album: album == null
            ? null
            : TrackAlbumRefResponse(
                albumId: 'al-$album',
                title: album,
                artwork: null,
              ),
        durationMs: durationMs,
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

/// Orden guardado: i1 Charlie, i2 Alpha, i3 Bravo, i4 Alpha (duplicado de i2).
List<PlaylistEntry> _savedEntries() => <PlaylistEntry>[
  _entry('i1', 't1', 'Charlie', day: 1, durationMs: 300000, album: 'Zeta'),
  _entry('i2', 't2', 'Alpha', day: 4, durationMs: 100000, album: 'Mu'),
  _entry('i3', 't3', 'Bravo', day: 2, durationMs: 200000, album: 'Beta'),
  _entry('i4', 't2', 'Alpha', day: 3, durationMs: 100000, album: 'Mu'),
];

class _RecordingRepository extends FakePlaylistsRepository {
  _RecordingRepository(this.entries);

  final List<PlaylistEntry> entries;
  int readCalls = 0;
  final List<({String itemId, int toIndex})> moves =
      <({String itemId, int toIndex})>[];

  @override
  Future<PlaylistsResult<List<PlaylistSummary>>> list({
    required String baseUrl,
  }) {
    readCalls++;
    return super.list(baseUrl: baseUrl);
  }

  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) async {
    readCalls++;
    return PlaylistsSuccess<PlaylistDetail>(
      PlaylistDetail(
        summary: PlaylistSummary(
          id: _playlistId,
          name: 'Gym mix',
          description: null,
          trackCount: entries.length,
          createdAt: DateTime.utc(2026, 10, 1),
          updatedAt: DateTime.utc(2026, 10, 2),
          revision: 3,
        ),
        totalDurationMs: 0,
        items: entries,
      ),
      revision: 3,
    );
  }

  @override
  Future<PlaylistsResult<void>> moveItem({
    required String baseUrl,
    required String playlistId,
    required String itemId,
    required int toIndex,
    required int ifMatchRevision,
  }) async {
    moves.add((itemId: itemId, toIndex: toIndex));
    return const PlaylistsSuccess<void>(null, revision: 4);
  }
}

void main() {
  late ProviderContainer container;
  late _RecordingRepository repository;

  Future<void> pumpScreen(
    WidgetTester tester, {
    required MeloraShell shell,
    Widget? screen,
  }) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = shell == MeloraShell.mobile
        ? const Size(412, 915)
        : const Size(1440, 900);
    addTearDown(tester.view.reset);

    repository = _RecordingRepository(_savedEntries());
    container = ProviderContainer(
      overrides: [
        ...quietDownloadRowsReader,
        platformOverrideProvider.overrideWithValue(shell),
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
        child: MaterialApp(
          theme: shell == MeloraShell.mobile
              ? MeloraTheme.mobile()
              : MeloraTheme.desktop(),
          home: Scaffold(
            body: screen ?? const PlaylistScreen(playlistId: _playlistId),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  /// Los `itemId` de las filas visibles, de arriba abajo.
  List<String> visibleOrder(WidgetTester tester) {
    final List<(double, String)> rows = <(double, String)>[
      for (final String id in <String>['i1', 'i2', 'i3', 'i4'])
        if (find.byKey(ValueKey<String>(id)).evaluate().isNotEmpty)
          (tester.getTopLeft(find.byKey(ValueKey<String>(id))).dy, id),
    ]..sort(((double, String) a, (double, String) b) => a.$1.compareTo(b.$1));
    return <String>[for (final (double, String) row in rows) row.$2];
  }

  Future<void> chooseFromSheet(WidgetTester tester, String label) async {
    await tester.tap(find.textContaining('${AppStrings.playlistSortLabel}:'));
    await tester.pumpAndSettle();
    await tester.tap(find.text(label).last);
    await tester.pumpAndSettle();
  }

  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('por título reordena la vista sin llamar al repositorio', (
        WidgetTester tester,
      ) async {
        await pumpScreen(tester, shell: shell);
        expect(visibleOrder(tester), <String>['i1', 'i2', 'i3', 'i4']);
        final int readsBefore = repository.readCalls;

        await chooseFromSheet(tester, AppStrings.playlistSortByTitle);

        // Alpha, Alpha (empate: orden guardado), Bravo, Charlie.
        expect(visibleOrder(tester), <String>['i2', 'i4', 'i3', 'i1']);
        expect(repository.readCalls, readsBefore);
        expect(repository.moves, isEmpty);
      });

      testWidgets('álbum, fecha de añadido y duración', (
        WidgetTester tester,
      ) async {
        await pumpScreen(tester, shell: shell);

        await chooseFromSheet(tester, AppStrings.playlistSortByAlbum);
        // Beta, Mu, Mu, Zeta.
        expect(visibleOrder(tester), <String>['i3', 'i2', 'i4', 'i1']);

        await chooseFromSheet(tester, AppStrings.playlistSortByAddedAt);
        // día 1, 2, 3, 4.
        expect(visibleOrder(tester), <String>['i1', 'i3', 'i4', 'i2']);

        await chooseFromSheet(tester, AppStrings.playlistSortByDuration);
        // 100 s (i2, i4), 200 s, 300 s.
        expect(visibleOrder(tester), <String>['i2', 'i4', 'i3', 'i1']);
      });

      testWidgets('invertir da el orden contrario y las dos filas duplicadas '
          'siguen', (WidgetTester tester) async {
        await pumpScreen(tester, shell: shell);

        await chooseFromSheet(tester, AppStrings.playlistSortByTitle);
        await chooseFromSheet(tester, AppStrings.playlistSortReverse);

        expect(visibleOrder(tester), <String>['i1', 'i3', 'i4', 'i2']);
        expect(find.text('Alpha'), findsNWidgets(2));
      });

      testWidgets('«Custom order» vuelve al orden guardado', (
        WidgetTester tester,
      ) async {
        await pumpScreen(tester, shell: shell);

        await chooseFromSheet(tester, AppStrings.playlistSortByTitle);
        await chooseFromSheet(tester, AppStrings.playlistSortCustom);

        expect(visibleOrder(tester), <String>['i1', 'i2', 'i3', 'i4']);
      });
    });
  }

  testWidgets('escritorio: clic en la cabecera Title ordena y otro clic '
      'invierte', (WidgetTester tester) async {
    await pumpScreen(tester, shell: MeloraShell.desktop);

    await tester.tap(find.text(AppStrings.trackTableColumnTitle.toUpperCase()));
    await tester.pumpAndSettle();
    expect(visibleOrder(tester), <String>['i2', 'i4', 'i3', 'i1']);

    await tester.tap(find.textContaining('TITLE'));
    await tester.pumpAndSettle();
    expect(visibleOrder(tester), <String>['i1', 'i3', 'i4', 'i2']);

    // «#» devuelve el orden guardado.
    await tester.tap(find.text(AppStrings.trackTableColumnIndex));
    await tester.pumpAndSettle();
    expect(visibleOrder(tester), <String>['i1', 'i2', 'i3', 'i4']);
    expect(repository.moves, isEmpty);
  });

  testWidgets('ordenar no cambia el orden guardado: un move manda el índice '
      'guardado y el editor sigue en el orden guardado', (
    WidgetTester tester,
  ) async {
    await pumpScreen(tester, shell: MeloraShell.mobile);
    await chooseFromSheet(tester, AppStrings.playlistSortByTitle);

    // El detalle del controlador (lo que ve el editor) sigue guardado.
    List<String> savedIds() => <String>[
      for (final PlaylistEntry entry
          in container
              .read(playlistsControllerProvider)
              .details[_playlistId]!
              .detail!
              .items)
        entry.itemId,
    ];
    expect(savedIds(), <String>['i1', 'i2', 'i3', 'i4']);

    await container
        .read(playlistsControllerProvider.notifier)
        .moveItem(_playlistId, 'i3', 0);
    expect(repository.moves, [(itemId: 'i3', toIndex: 0)]);
    expect(savedIds(), <String>['i3', 'i1', 'i2', 'i4']);

    // El editor pinta el orden guardado aunque la vista esté por título.
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: const PlaylistEditScreen(playlistId: _playlistId),
        ),
      ),
    );
    await tester.pumpAndSettle();
    final List<String> titles = <String>['Bravo', 'Charlie', 'Alpha']
      ..sort(
        (String a, String b) => tester
            .getTopLeft(find.text(a).first)
            .dy
            .compareTo(tester.getTopLeft(find.text(b).first).dy),
      );
    // El editor recarga del doble, que sigue sirviendo el orden guardado
    // original (Charlie, Alpha, Bravo): lo que importa es que no es el de la
    // vista por título (Alpha, Bravo, Charlie).
    expect(titles, <String>['Charlie', 'Alpha', 'Bravo']);
  });

  test('la vista ordenada no muta la lista guardada', () {
    final List<PlaylistEntry> saved = _savedEntries();
    sortedPlaylistEntries(
      saved,
      const PlaylistViewSort(key: PlaylistViewSortKey.title),
    );
    expect(
      <String>[for (final PlaylistEntry e in saved) e.itemId],
      <String>['i1', 'i2', 'i3', 'i4'],
    );
  });
}
