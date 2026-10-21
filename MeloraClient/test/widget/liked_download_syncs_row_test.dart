/// M10 C7: pulsar Download en una canción de Liked Songs cambia su fila sin
/// salir de la pantalla y el canal la lleva hasta `available`.
///
/// Monta las dos mitades juntas: `LikedSongsScreen` con la lista cargada y la
/// acción disparada desde la UI (`handleTrackAction`, que llega a
/// `requestRealDownload`). Desde M19 C8a la lista no sondea: con el almacén con
/// autoridad, el `downloads.changed` del canal es lo que mueve la fila. Si
/// alguien retira la superposición de la pantalla, esta prueba es la que lo
/// nota.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart'
    show DownloadListRow, DownloadRowState;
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
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/download_store_rows.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/playlist_download_fakes.dart';
import '../support/playlist_rows.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/realtime_fakes.dart';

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
      'canal la lleva hasta `available`', (WidgetTester tester) async {
    final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
      likedTrackIds: <String>{'t1'},
      likedEntries: <LikedTrackEntry>[_entry(Availability.notAvailable)],
    );
    late BuildContext pageContext;
    late WidgetRef pageRef;

    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(412, 915);
    addTearDown(tester.view.reset);

    final ProviderContainer container = ProviderContainer(
      overrides: [
        ...quietDownloadRowsReader,
        realtimeChannelControllerProvider.overrideWith(OpenRealtimeChannel.new),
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
    channelSnapshot(container, const <DownloadListRow>[]);
    await tester.pump();

    final TrackListItem tapped = trackListItemFromResponse(
      container.read(likedSongsControllerProvider).entries.single.row,
    );
    expect(find.text(_label(Availability.notAvailable)), findsOneWidget);

    handleTrackAction(pageContext, pageRef, tapped, TrackAction.download);
    await tester.pumpAndSettle();
    expect(find.text(_label(Availability.queued)), findsOneWidget);

    server.likedTracksCursors.clear();
    channelChanged(
      container,
      version: 2,
      upserts: <DownloadListRow>[
        downloadStoreRow(tapped, DownloadRowState.downloading),
      ],
    );
    await tester.pump();
    expect(find.text(_label(Availability.downloading)), findsOneWidget);

    channelChanged(
      container,
      version: 3,
      availableItems: <TrackListItem>[tapped],
    );
    await tester.pump();

    // Una pista disponible no lleva etiqueta de estado: lo que se afirma es
    // que la fila ya no dice ni «Downloading» ni «Queued».
    for (final Availability stale in <Availability>[
      Availability.queued,
      Availability.downloading,
      Availability.notAvailable,
    ]) {
      expect(find.text(_label(stale)), findsNothing, reason: stale.name);
    }
    expect(server.likedTracksCursors, isEmpty, reason: 'Liked no hace red');
  });
}

String _label(Availability availability) =>
    AppStrings.availabilityLabel(availability, MeloraShell.mobile);
