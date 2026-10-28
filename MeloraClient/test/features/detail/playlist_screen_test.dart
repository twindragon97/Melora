// M9 C4: la pantalla de playlist pinta el detalle del servidor, en las dos
// shells. Fija: filas del servidor (con un ítem duplicado, D-175), Play con
// contexto `playlist`, estado vacío, 404, y que la nota «Drag to reprioritise»
// no aparece (hasta M14).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/playback_context.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/features/detail/playlist_screen.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/playlist_cover.dart';

import '../../support/fake_auth_repository.dart';
import '../../support/quiet_downloads_sync.dart';
import '../../support/fake_handshake_repository.dart';
import '../../support/fake_playlists_repository.dart';
import '../../support/fake_playlist_view_sort_store.dart';
import '../../support/fake_record_store.dart';
import '../../support/fake_token_store.dart';
import '../../support/fake_library_saves_repository.dart';

const String _playlistId = 'pl-1';

TrackListItemResponse _row(
  String itemId,
  String trackId,
  String title, {
  Availability availability = Availability.available,
}) {
  return TrackListItemResponse(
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
    availability: availability,
    playbackState: PlaybackState.idle,
    downloadProgress: null,
    pickRef: null,
    failure: null,
    availableActions: const <TrackAction>[TrackAction.play],
    assetId: null,
    measuredDurationMs: null,
  );
}

class _DetailRepository extends FakePlaylistsRepository {
  _DetailRepository(this.entries, {this.tiles = const <String>[]});

  final List<PlaylistEntry> entries;
  final List<String> tiles;

  PlaylistSummary get _summary => PlaylistSummary(
    id: _playlistId,
    name: 'Gym mix',
    description: 'Para entrenar',
    trackCount: entries.length,
    createdAt: DateTime.utc(2026, 10, 1),
    updatedAt: DateTime.utc(2026, 10, 2),
    revision: 3,
    artworkTiles: <ServerArtwork>[
      for (final String id in tiles)
        ServerArtwork(artworkId: id, state: ServerArtworkState.available),
    ],
  );

  @override
  Future<PlaylistsResult<void>> delete({
    required String baseUrl,
    required String playlistId,
  }) async => const PlaylistsSuccess<void>(null);

  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) async {
    if (playlistId != _playlistId) {
      return const PlaylistsFailure<PlaylistDetail>(
        PlaylistsErrorCode.notFound,
      );
    }
    return PlaylistsSuccess<PlaylistDetail>(
      PlaylistDetail(
        summary: _summary,
        totalDurationMs: entries.length * 180000,
        items: entries,
      ),
      revision: 3,
    );
  }
}

PlaylistEntry _entry(
  String itemId,
  String trackId,
  String title, {
  Availability availability = Availability.available,
}) => PlaylistEntry(
  itemId: itemId,
  addedAt: DateTime.utc(2026, 10, 1),
  row: _row(itemId, trackId, title, availability: availability),
);

void main() {
  late ProviderContainer container;

  Future<void> pumpScreen(
    WidgetTester tester, {
    required MeloraShell shell,
    required List<PlaylistEntry> entries,
    String playlistId = _playlistId,
    List<String> tiles = const <String>[],
    Widget? screen,
  }) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = shell == MeloraShell.mobile
        ? const Size(412, 915)
        : const Size(1440, 900);
    addTearDown(tester.view.reset);

    container = ProviderContainer(
      overrides: [
        ...quietDownloadRowsReader,
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        // Las filas leen el like del controlador, que al construirse pide el
        // resumen (M10 C4): sin doble usaría el Dio real.
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),

        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        importSchedulerProvider.overrideWithValue((_, _) {}),
        // Con filas en marcha la pantalla arranca el sondeo de D-161: sin esto
        // quedaría un Timer real pendiente.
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
        playlistsRepositoryProvider.overrideWithValue(
          _DetailRepository(entries, tiles: tiles),
        ),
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
            body: screen ?? PlaylistScreen(playlistId: playlistId),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('pinta las filas del servidor, con el duplicado', (
        WidgetTester tester,
      ) async {
        await pumpScreen(
          tester,
          shell: shell,
          entries: <PlaylistEntry>[
            _entry('i1', 't1', 'Canción Uno'),
            _entry('i2', 't2', 'Canción Dos'),
            _entry('i3', 't1', 'Canción Uno'),
          ],
        );

        expect(find.text('Gym mix'), findsWidgets);
        expect(find.text('Canción Uno'), findsNWidgets(2));
        expect(find.text('Canción Dos'), findsOneWidget);
        expect(find.byKey(const ValueKey<String>('i1')), findsOneWidget);
        expect(find.byKey(const ValueKey<String>('i3')), findsOneWidget);
        expect(find.textContaining('3 songs'), findsOneWidget);
        expect(find.textContaining('9 min'), findsOneWidget);
        expect(find.textContaining('Para entrenar'), findsOneWidget);
      });

      testWidgets('con 4 teselas la cabecera es un PlaylistCover 2x2', (
        WidgetTester tester,
      ) async {
        const List<String> ids = <String>['a1', 'a2', 'a3', 'a4'];
        await pumpScreen(
          tester,
          shell: shell,
          entries: <PlaylistEntry>[_entry('i1', 't1', 'Canción Uno')],
          tiles: ids,
        );

        final PlaylistCover cover = tester.widget<PlaylistCover>(
          find.byType(PlaylistCover),
        );
        expect(cover.tiles, ids);
        expect(cover.size, shell == MeloraShell.mobile ? 128 : 196);
      });

      testWidgets('sin teselas la cabecera enseña las iniciales', (
        WidgetTester tester,
      ) async {
        await pumpScreen(
          tester,
          shell: shell,
          entries: <PlaylistEntry>[_entry('i1', 't1', 'Canción Uno')],
        );

        final PlaylistCover cover = tester.widget<PlaylistCover>(
          find.byType(PlaylistCover),
        );
        expect(cover.tiles, isEmpty);
        expect(find.text('GM'), findsOneWidget);
      });

      testWidgets('un mix sigue sin PlaylistCover', (
        WidgetTester tester,
      ) async {
        await pumpScreen(
          tester,
          shell: shell,
          entries: const <PlaylistEntry>[],
          screen: const MixScreen(mixId: 'mix-daily-1'),
        );

        expect(find.text('Riff Engine'), findsWidgets);
        expect(find.byType(PlaylistCover), findsNothing);
      });

      testWidgets('Play reproduce con el contexto playlist', (
        WidgetTester tester,
      ) async {
        await pumpScreen(
          tester,
          shell: shell,
          entries: <PlaylistEntry>[_entry('i1', 't1', 'Canción Uno')],
        );

        await tester.tap(find.text(AppStrings.albumPlay));
        await tester.pump();

        final PlaybackContext played = container
            .read(playbackControllerProvider)
            .playbackContext;
        expect(played.kind, PlaybackContextKind.playlist);
        expect(played.id, _playlistId);
      });

      testWidgets('tocar una fila reproduce con el contexto playlist', (
        WidgetTester tester,
      ) async {
        await pumpScreen(
          tester,
          shell: shell,
          entries: <PlaylistEntry>[_entry('i1', 't1', 'Canción Uno')],
        );

        await tester.tap(find.text('Canción Uno'));
        await tester.pump();

        final PlaybackContext played = container
            .read(playbackControllerProvider)
            .playbackContext;
        expect(played.kind, PlaybackContextKind.playlist);
        expect(played.id, _playlistId);
      });

      testWidgets(
        'filas en Matching: la tarjeta dice «Matching…», no «Not on»',
        (WidgetTester tester) async {
          await pumpScreen(
            tester,
            shell: shell,
            entries: <PlaylistEntry>[
              _entry('i1', 't1', 'Uno', availability: Availability.matching),
              _entry('i2', 't2', 'Dos', availability: Availability.matching),
            ],
          );

          expect(find.text('2 Matching…'), findsOneWidget);
          expect(find.textContaining('Not on'), findsNothing);
        },
      );

      testWidgets('vacía: enseña el estado vacío', (WidgetTester tester) async {
        await pumpScreen(
          tester,
          shell: shell,
          entries: const <PlaylistEntry>[],
        );

        expect(find.text(AppStrings.playlistEmpty), findsOneWidget);
      });

      testWidgets('404: playlist no encontrada', (WidgetTester tester) async {
        await pumpScreen(
          tester,
          shell: shell,
          entries: const <PlaylistEntry>[],
          playlistId: 'borrada',
        );

        expect(find.text(AppStrings.playlistNotFound), findsOneWidget);
      });

      testWidgets(
        'fuera de la lista pero el servidor la devuelve: pinta el detalle',
        (WidgetTester tester) async {
          await pumpScreen(
            tester,
            shell: shell,
            entries: <PlaylistEntry>[_entry('i1', 't1', 'Canción Uno')],
          );

          expect(
            container.read(playlistsControllerProvider).playlists,
            isEmpty,
          );
          expect(find.text('Canción Uno'), findsOneWidget);
          expect(find.text(AppStrings.playlistNotFound), findsNothing);
        },
      );

      testWidgets('borrada: ya no pinta el detalle en caché', (
        WidgetTester tester,
      ) async {
        await pumpScreen(
          tester,
          shell: shell,
          entries: <PlaylistEntry>[_entry('i1', 't1', 'Canción Uno')],
        );
        expect(find.text('Canción Uno'), findsOneWidget);

        await container
            .read(playlistsControllerProvider.notifier)
            .delete(_playlistId);
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.playlistNotFound), findsOneWidget);
        expect(find.text('Canción Uno'), findsNothing);
      });

      testWidgets('con descargas en marcha no sale «Drag to reprioritise»', (
        WidgetTester tester,
      ) async {
        await pumpScreen(
          tester,
          shell: shell,
          entries: <PlaylistEntry>[
            _entry('i1', 't1', 'Canción Uno'),
            _entry(
              'i2',
              't2',
              'Canción Dos',
              availability: Availability.downloading,
            ),
          ],
        );

        // La tarjeta de estado sí está (hay una fila descargándose)...
        expect(find.byType(StateCountChip), findsWidgets);
        // ...pero sin la nota de reprioridad.
        expect(find.textContaining('Drag to reprioritise'), findsNothing);
      });
    });
  }
}
