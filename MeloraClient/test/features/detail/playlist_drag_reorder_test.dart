// M9 C11 (D-183): arrastrar filas de la tabla de playlist en escritorio. Fija
// que soltar llama a `moveItem` con el `itemId` y la posición final (0-based)
// correctos, que el orden visible cambia, que con una vista que no es el orden
// guardado el arrastre no hace nada, y que un fallo devuelve el orden y avisa.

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
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/playlist_view_sort.dart';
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
        durationMs: 100000,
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

class _MoveRepository extends FakePlaylistsRepository {
  _MoveRepository({required this.moveResult});

  final PlaylistsResult<void> moveResult;
  final List<({String itemId, int toIndex, int ifMatch})> moves =
      <({String itemId, int toIndex, int ifMatch})>[];

  // El servidor aplica el movimiento: al vaciarse la fila el controlador relee
  // el detalle y debe encontrar el orden nuevo.
  final List<String> _order = <String>['i1', 'i2', 'i3', 'i4'];
  static const Map<String, (String, String)> _rows = <String, (String, String)>{
    'i1': ('t1', 'Charlie'),
    'i2': ('t2', 'Alpha'),
    'i3': ('t3', 'Bravo'),
    'i4': ('t2', 'Alpha'),
  };

  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) async => PlaylistsSuccess<PlaylistDetail>(
    PlaylistDetail(
      summary: PlaylistSummary(
        id: _playlistId,
        name: 'Gym mix',
        description: null,
        trackCount: 4,
        createdAt: DateTime.utc(2026, 10, 1),
        updatedAt: DateTime.utc(2026, 10, 2),
        revision: 3,
      ),
      totalDurationMs: 0,
      items: <PlaylistEntry>[
        for (final String id in _order) _entry(id, _rows[id]!.$1, _rows[id]!.$2),
      ],
    ),
    revision: 3,
  );

  @override
  Future<PlaylistsResult<void>> moveItem({
    required String baseUrl,
    required String playlistId,
    required String itemId,
    required int toIndex,
    required int ifMatchRevision,
  }) async {
    moves.add((itemId: itemId, toIndex: toIndex, ifMatch: ifMatchRevision));
    if (moveResult is PlaylistsSuccess<void>) {
      _order
        ..remove(itemId)
        ..insert(toIndex, itemId);
    }
    return moveResult;
  }
}

void main() {
  late ProviderContainer container;
  late _MoveRepository repository;

  Future<void> pumpDesktop(
    WidgetTester tester, {
    PlaylistsResult<void> moveResult = const PlaylistsSuccess<void>(
      null,
      revision: 4,
    ),
  }) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(1440, 900);
    addTearDown(tester.view.reset);

    repository = _MoveRepository(moveResult: moveResult);
    container = ProviderContainer(
      overrides: [
        ...quietDownloadRowsReader,
        platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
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
          theme: MeloraTheme.desktop(),
          home: const Scaffold(body: PlaylistScreen(playlistId: _playlistId)),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  List<String> visibleOrder(WidgetTester tester) {
    final List<(double, String)> rows = <(double, String)>[
      for (final String id in <String>['i1', 'i2', 'i3', 'i4'])
        if (find.byKey(ValueKey<String>(id)).evaluate().isNotEmpty)
          (tester.getTopLeft(find.byKey(ValueKey<String>(id))).dy, id),
    ]..sort(((double, String) a, (double, String) b) => a.$1.compareTo(b.$1));
    return <String>[for (final (double, String) row in rows) row.$2];
  }

  /// Arrastra la fila [from] hasta la altura de la fila [to] (por `itemId`).
  Future<void> dragRow(
    WidgetTester tester,
    String from,
    String to, {
    double extra = 0,
  }) async {
    final Offset start = tester.getCenter(find.byKey(ValueKey<String>(from)));
    final double targetY = tester
        .getCenter(find.byKey(ValueKey<String>(to)))
        .dy;
    final TestGesture gesture = await tester.startGesture(start);
    await tester.pump(const Duration(milliseconds: 50));
    for (int step = 1; step <= 10; step++) {
      await gesture.moveTo(
        Offset(
          start.dx,
          start.dy + (targetY + extra - start.dy) * step / 10 - 8,
        ),
      );
      await tester.pump(const Duration(milliseconds: 16));
    }
    await gesture.up();
    await tester.pumpAndSettle();
  }

  testWidgets('arrastrar la fila 3 a la posición 1 llama a moveItem con su '
      'itemId y toIndex 0, y el orden visible cambia', (
    WidgetTester tester,
  ) async {
    await pumpDesktop(tester);
    expect(visibleOrder(tester), <String>['i1', 'i2', 'i3', 'i4']);

    await dragRow(tester, 'i3', 'i1');

    expect(repository.moves, [(itemId: 'i3', toIndex: 0, ifMatch: 3)]);
    expect(visibleOrder(tester), <String>['i3', 'i1', 'i2', 'i4']);
  });

  testWidgets('arrastrar la fila 1 hasta debajo de la 3 manda toIndex 2 '
      '(posición final, no índice de inserción)', (WidgetTester tester) async {
    await pumpDesktop(tester);

    await dragRow(tester, 'i1', 'i3', extra: 20);

    expect(repository.moves, [(itemId: 'i1', toIndex: 2, ifMatch: 3)]);
    expect(visibleOrder(tester), <String>['i2', 'i3', 'i1', 'i4']);
  });

  testWidgets('con la vista por título el arrastre no hace nada', (
    WidgetTester tester,
  ) async {
    await pumpDesktop(tester);
    container
        .read(playlistViewSortProvider.notifier)
        .select(_playlistId, PlaylistViewSortKey.title);
    await tester.pumpAndSettle();
    final List<String> before = visibleOrder(tester);

    await dragRow(tester, before[2], before[0]);

    expect(repository.moves, isEmpty);
    expect(visibleOrder(tester), before);
  });

  testWidgets('si el repositorio falla el orden vuelve y sale el toast', (
    WidgetTester tester,
  ) async {
    await pumpDesktop(
      tester,
      moveResult: const PlaylistsFailure<void>(PlaylistsErrorCode.network),
    );

    await dragRow(tester, 'i3', 'i1');

    expect(repository.moves, hasLength(1));
    expect(visibleOrder(tester), <String>['i1', 'i2', 'i3', 'i4']);
    expect(
      container.read(toastControllerProvider).message,
      AppStrings.playlistActionFailed,
    );
  });
}
