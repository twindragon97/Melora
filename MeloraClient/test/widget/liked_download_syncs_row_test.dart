/// M10 C7: pulsar Download en una canción de Liked Songs cambia su fila sin
/// salir de la pantalla y el sondeo la lleva hasta `available`.
///
/// Monta las dos mitades juntas: `LikedSongsScreen` con la lista cargada y la
/// acción disparada desde la UI (`handleTrackAction`, que llega a
/// `requestRealDownload`). Si alguien retira la llamada a
/// `LikedSongsController.applyDownloadResult` o el `attachPolling` de la
/// pantalla, esta prueba es la que lo nota.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/playlist_download_fakes.dart';
import '../support/playlist_rows.dart';

class _ResolvedAutoMatching implements MatchingRepository {
  @override
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  }) async => const ResolutionRequestSuccess(
    ResolutionRequestResponse(
      id: null,
      state: 'resolved_auto',
      needsYourPick: false,
    ),
  );

  @override
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  }) async => const ResolutionReadFailure(MatchingErrorCode.invalidResponse);

  @override
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  }) async => const ChoiceFailure(MatchingErrorCode.invalidResponse);
}

class _QueuedDownloads implements DownloadsRepository {
  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async => const RequestDownloadSuccess(queuedDownloadResponse);

  @override
  Future<CancelDownloadResult> cancelDownload({
    required String baseUrl,
    required String jobId,
  }) async => const CancelDownloadFailure(DownloadsErrorCode.invalidResponse);

  @override
  Future<DownloadListResult> listDownloads({required String baseUrl}) async =>
      const DownloadListFailure(DownloadsErrorCode.invalidResponse);
}

class _AuthenticatedSession extends SessionController {
  @override
  SessionState build() => const SessionState(
    phase: ConnectionPhase.authenticated,
    server: ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    permissions: <Permission>{Permission.downloadsRequest},
    rememberDevice: false,
    activeSessions: <Session>[],
  );
}

LikedTrackEntry _entry(Availability availability) => LikedTrackEntry(
  addedAt: DateTime.utc(2026, 10, 18),
  row: buildPlaylistEntry('liked-t1', 't1', availability: availability).row,
);

void main() {
  testWidgets('Download en una canción de Liked cambia su fila sin salir y el '
      'sondeo la lleva hasta `available`', (WidgetTester tester) async {
    final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
      likedTrackIds: <String>{'t1'},
      likedEntries: <LikedTrackEntry>[_entry(Availability.notAvailable)],
    );
    final ManualPollScheduler scheduler = ManualPollScheduler();
    late BuildContext pageContext;
    late WidgetRef pageRef;

    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(412, 915);
    addTearDown(tester.view.reset);

    // Contenedor propio: sobrevive a quitar la pantalla, que es justo lo que
    // el último tramo necesita (si cayera con ella, el tick tardío no haría
    // red por estar muerto el controlador, no por haber soltado el sondeo).
    final ProviderContainer container = ProviderContainer(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        sessionControllerProvider.overrideWith(_AuthenticatedSession.new),
        librarySavesRepositoryProvider.overrideWithValue(server),
        likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        downloadsRepositoryProvider.overrideWithValue(_QueuedDownloads()),
        matchingRepositoryProvider.overrideWithValue(_ResolvedAutoMatching()),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        albumPollSchedulerProvider.overrideWithValue(scheduler.call),
      ],
    );
    addTearDown(container.dispose);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: Consumer(
            builder: (BuildContext context, WidgetRef ref, Widget? _) {
              pageContext = context;
              pageRef = ref;
              return const LikedSongsScreen();
            },
          ),
        ),
      ),
    );
    for (int i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }

    Availability row() => container
        .read(likedSongsControllerProvider)
        .entries
        .single
        .row
        .availability;
    expect(row(), Availability.notAvailable);
    expect(scheduler.scheduled, isEmpty);

    final TrackListItem tapped = trackListItemFromResponse(
      container.read(likedSongsControllerProvider).entries.single.row,
    );
    handleTrackAction(pageContext, pageRef, tapped, TrackAction.download);
    await tester.pumpAndSettle();

    expect(row(), Availability.queued);
    expect(scheduler.scheduled, hasLength(1), reason: 'hay una fila viva');

    server.likedEntries = <LikedTrackEntry>[_entry(Availability.available)];
    server.likedTracksCursors.clear();
    scheduler.fireLast();
    await tester.pump();
    await tester.pump();

    expect(server.likedTracksCursors, <String?>[null]);
    expect(row(), Availability.available);
    expect(
      scheduler.scheduled,
      hasLength(1),
      reason: 'sin filas vivas el sondeo se para',
    );

    // Salir de la pantalla suelta el sondeo: un tick que llegue tarde no hace
    // red.
    final LikedSongsController liked = container.read(
      likedSongsControllerProvider.notifier,
    );
    liked.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: liked.sessionGeneration,
    );
    expect(scheduler.scheduled, hasLength(2));
    await tester.pumpWidget(const SizedBox());
    server.likedTracksCursors.clear();
    scheduler.fireAll();
    await tester.pump();

    expect(server.likedTracksCursors, isEmpty);
  });
}
