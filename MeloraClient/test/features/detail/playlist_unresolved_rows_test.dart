// M20 C4 (W-C3): la playlist importada pinta sus filas sin pista en su
// posición, con su estado; no se reproducen; la marca de origen; y mover una
// fila cuenta también las filas sin pista (m20 §1.5, [DM-1]).

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/playlist_screen.dart';
import 'package:melora_client/features/playlists/reorder_playlist_item.dart';
import 'package:melora_client/state/needs_pick_controller.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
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
import '../../support/fake_library_saves_repository.dart';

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

PlaylistEntry _entry(
  String itemId,
  String trackId,
  String title,
  int position,
) => PlaylistEntry(
  itemId: itemId,
  addedAt: DateTime.utc(2026, 10, 1),
  row: _row(itemId, trackId, title, position: position),
);

UnresolvedPlaylistItem _gap(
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

class _ImportedRepository extends FakePlaylistsRepository {
  _ImportedRepository(
    this.entries,
    this.gaps, {
    this.origin,
    this.savedFromMix,
  });

  final List<PlaylistEntry> entries;
  final List<UnresolvedPlaylistItem> gaps;
  final PlaylistOrigin? origin;
  final SavedFromMix? savedFromMix;
  final List<(String, int)> moves = <(String, int)>[];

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
          origin: origin,
          savedFromMix: savedFromMix,
        ),
        totalDurationMs: entries.length * 180000,
        items: entries,
        unresolvedItems: gaps,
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
    moves.add((itemId, toIndex));
    return const PlaylistsFailure<void>(PlaylistsErrorCode.network);
  }
}

class _RecordingPick extends NeedsPickController {
  static final List<String> resolutionIds = <String>[];

  @override
  Future<void> startFromResolution(
    String resolutionId, {
    required String? trackId,
  }) async {
    resolutionIds.add(resolutionId);
  }
}

/// Un expediente de importación: sin pista, con una candidata que se acepta.
class _ImportDossierMatching implements MatchingRepository {
  @override
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  }) => throw StateError('un expediente de importación no pide identificar');

  @override
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  }) async => ResolutionReadSuccess(
    ResolutionResponse(
      id: resolutionId,
      trackId: null,
      state: 'needs_choice',
      targetTitle: 'Cuarta por elegir',
      candidates: const <MatchCandidateResponse>[
        MatchCandidateResponse(
          videoId: 'aaaaaaaaaaa',
          title: 'Cuarta (live)',
          artists: <String>['Gap Artist'],
          albumTitle: null,
          durationSeconds: 215,
          isOfficialAudio: false,
          band: MatchBand.medium,
          degradations: <String>[],
          discardReason: null,
        ),
      ],
      discarded: const <MatchCandidateResponse>[],
    ),
  );

  @override
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  }) async => const ChoiceSuccess(
    ChoiceResponse(state: 'resolved_manual', identityConfirmed: true),
  );
}

final PlaylistOrigin _spotifyOrigin = PlaylistOrigin(
  provider: 'spotify',
  url: 'https://open.spotify.com/playlist/37i9dQZF1DX?si=abc',
  importedAt: DateTime.utc(2026, 10, 29),
);

void main() {
  late ProviderContainer container;
  late _ImportedRepository repository;

  Future<void> pumpScreen(
    WidgetTester tester, {
    required MeloraShell shell,
    required List<PlaylistEntry> entries,
    required List<UnresolvedPlaylistItem> gaps,
    PlaylistOrigin? origin,
    SavedFromMix? savedFromMix,
    bool realPick = false,
  }) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = shell == MeloraShell.mobile
        ? const Size(412, 915)
        : const Size(1440, 900);
    addTearDown(tester.view.reset);
    _RecordingPick.resolutionIds.clear();
    repository = _ImportedRepository(
      entries,
      gaps,
      origin: origin,
      savedFromMix: savedFromMix,
    );

    container = ProviderContainer(
      overrides: [
        ...quietDownloadRowsReader,
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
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
        if (realPick)
          matchingRepositoryProvider.overrideWithValue(_ImportDossierMatching())
        else
          needsPickControllerProvider.overrideWith(_RecordingPick.new),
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
        // Con las animaciones apagadas «Looking for it…» no gira: un
        // indicador infinito no deja que `pumpAndSettle` termine.
        child: MediaQuery(
          data: MediaQueryData.fromView(
            tester.view,
          ).copyWith(disableAnimations: true),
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

  // Posiciones 1..5: pista, pendiente, pista, por elegir y no encontrada.
  final List<PlaylistEntry> entries = <PlaylistEntry>[
    _entry('i1', 't1', 'Primera', 1),
    _entry('i3', 't3', 'Tercera', 3),
  ];
  final List<UnresolvedPlaylistItem> gaps = <UnresolvedPlaylistItem>[
    _gap('g2', 'Segunda pendiente', 2, UnresolvedStatus.pending),
    _gap('g4', 'Cuarta por elegir', 4, UnresolvedStatus.needsPick),
    _gap('g5', 'Quinta perdida', 5, UnresolvedStatus.notFound),
  ];

  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('las filas sin pista salen en su posición con su estado', (
        WidgetTester tester,
      ) async {
        await pumpScreen(tester, shell: shell, entries: entries, gaps: gaps);

        double top(String text) => tester.getTopLeft(find.text(text)).dy;
        final List<double> ys = <double>[
          top('Primera'),
          top('Segunda pendiente'),
          top('Tercera'),
          top('Cuarta por elegir'),
          top('Quinta perdida'),
        ];
        expect(ys, orderedEquals(<double>[...ys]..sort()));
        expect(ys.toSet().length, 5);

        expect(find.text(AppStrings.unresolvedLookingForIt), findsOneWidget);
        expect(find.text(AppStrings.unresolvedNeedsPick), findsOneWidget);
        expect(find.text(AppStrings.unresolvedNotFound), findsOneWidget);
        expect(find.textContaining('Gap Artist'), findsNWidgets(3));
      });

      testWidgets('el contador dice «2 songs · 3 pending»', (
        WidgetTester tester,
      ) async {
        await pumpScreen(tester, shell: shell, entries: entries, gaps: gaps);

        expect(find.textContaining('2 songs'), findsOneWidget);
        expect(find.textContaining('3 pending'), findsOneWidget);
      });

      testWidgets('tocar una fila sin pista no reproduce nada', (
        WidgetTester tester,
      ) async {
        await pumpScreen(tester, shell: shell, entries: entries, gaps: gaps);

        await tester.tap(find.text('Segunda pendiente'));
        await tester.tap(find.text('Quinta perdida'));
        await tester.pump();

        expect(
          container.read(playbackControllerProvider).currentTrackId,
          isNull,
        );
      });

      testWidgets('«Needs your pick» abre la elección por resolution_id', (
        WidgetTester tester,
      ) async {
        await pumpScreen(tester, shell: shell, entries: entries, gaps: gaps);

        await tester.tap(find.text('Cuarta por elegir'));
        await tester.pump();

        expect(_RecordingPick.resolutionIds, <String>['res-g4']);
      });

      testWidgets('M20 CF5: elegir una versión avisa de éxito y no pide '
          'descarga', (WidgetTester tester) async {
        await pumpScreen(
          tester,
          shell: shell,
          entries: entries,
          gaps: gaps,
          realPick: true,
        );

        await tester.tap(find.text('Cuarta por elegir'));
        await tester.pumpAndSettle();
        await tester.tap(find.text('Cuarta (live)'));
        await tester.pumpAndSettle();

        expect(
          container.read(toastControllerProvider).message,
          AppStrings.needsPickChosenByServer,
        );
      });

      testWidgets('«Not found» ofrece quitarla de la playlist', (
        WidgetTester tester,
      ) async {
        await pumpScreen(tester, shell: shell, entries: entries, gaps: gaps);

        await tester.tap(find.byTooltip(AppStrings.unresolvedMenuTooltip));
        await tester.pumpAndSettle();

        expect(
          find.text(AppStrings.unresolvedRemoveFromPlaylist),
          findsOneWidget,
        );
      });

      testWidgets('muestra «Imported from Spotify» y copia el enlace limpio', (
        WidgetTester tester,
      ) async {
        String? copied;
        tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          SystemChannels.platform,
          (MethodCall call) async {
            if (call.method == 'Clipboard.setData') {
              copied =
                  (call.arguments as Map<Object?, Object?>)['text'] as String?;
            }
            return null;
          },
        );
        addTearDown(
          () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
            SystemChannels.platform,
            null,
          ),
        );
        await pumpScreen(
          tester,
          shell: shell,
          entries: entries,
          gaps: gaps,
          origin: _spotifyOrigin,
        );

        await tester.tap(find.text(AppStrings.playlistImportedFromSpotify));
        await tester.pump();

        expect(copied, 'https://open.spotify.com/playlist/37i9dQZF1DX');
      });

      testWidgets('con savedFromMix muestra «Saved from <mix>»', (
        WidgetTester tester,
      ) async {
        await pumpScreen(
          tester,
          shell: shell,
          entries: entries,
          gaps: const <UnresolvedPlaylistItem>[],
          savedFromMix: const SavedFromMix(
            kind: 'discovery',
            title: 'Discovery Mix · Nov 5',
          ),
        );

        expect(find.text('Saved from Discovery Mix · Nov 5'), findsOneWidget);
        expect(find.text(AppStrings.playlistImportedFromSpotify), findsNothing);
      });

      testWidgets('con título vacío no pinta la nota', (
        WidgetTester tester,
      ) async {
        await pumpScreen(
          tester,
          shell: shell,
          entries: entries,
          gaps: const <UnresolvedPlaylistItem>[],
          savedFromMix: const SavedFromMix(kind: 'discovery', title: '  '),
        );

        expect(find.textContaining('Saved from'), findsNothing);
      });

      testWidgets('sin origen ni filas sin pista se ve como antes', (
        WidgetTester tester,
      ) async {
        await pumpScreen(
          tester,
          shell: shell,
          entries: entries,
          gaps: const <UnresolvedPlaylistItem>[],
        );

        expect(find.text(AppStrings.playlistImportedFromSpotify), findsNothing);
        expect(find.textContaining('Saved from'), findsNothing);
        expect(find.textContaining('pending'), findsNothing);
        expect(find.textContaining('2 songs'), findsOneWidget);
        expect(find.text(AppStrings.unresolvedNotFound), findsNothing);
      });
    });
  }

  test('mover una pista cuenta también las filas sin pista', () {
    // Filas 1..5 = Primera, g2, Tercera, g4, g5. «Tercera» pasa a primera
    // pista: justo antes de «Primera», índice 0.
    expect(allRowsDestination(entries, gaps, 1, 0), 0);
    // Como última pista va tras la última fila de todas: índice 4.
    expect(allRowsDestination(entries, gaps, 0, 1), 4);
  });

  testWidgets('escritorio: arrastrar manda el índice entre todas las filas', (
    WidgetTester tester,
  ) async {
    await pumpScreen(
      tester,
      shell: MeloraShell.desktop,
      entries: entries,
      gaps: gaps,
    );

    // «Primera» (fila 0) hasta debajo de «Tercera» (fila 2): índice final 2.
    final Offset start = tester.getCenter(
      find.byKey(const ValueKey<String>('i1')),
    );
    final double targetY = tester
        .getCenter(find.byKey(const ValueKey<String>('i3')))
        .dy;
    final TestGesture gesture = await tester.startGesture(start);
    await tester.pump(const Duration(milliseconds: 50));
    for (int step = 1; step <= 10; step++) {
      await gesture.moveTo(
        Offset(start.dx, start.dy + (targetY + 20 - start.dy) * step / 10 - 8),
      );
      await tester.pump(const Duration(milliseconds: 16));
    }
    await gesture.up();
    await tester.pumpAndSettle();

    expect(repository.moves, <(String, int)>[('i1', 2)]);
  });
}
