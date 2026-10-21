/// La junta que el owner encontró en la prueba de M9: pulsar Download en una
/// canción de una playlist dejaba la fila en su primer estado hasta salir y
/// volver a entrar.
///
/// Esta prueba monta las dos mitades juntas: `PlaylistScreen` con el detalle
/// cargado y la acción disparada desde la UI (`handleTrackAction`, que llega a
/// `requestRealDownload`). Lo que se afirma es lo que la pantalla muestra, no
/// el toast. Desde M19 C8a la lista no sondea: con el almacén con autoridad, el
/// `downloads.changed` del canal es lo que mueve las filas; si alguien retira
/// la superposición de la pantalla, esta prueba es la que lo nota.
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
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/features/detail/playlist_screen.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/download_store_rows.dart';
import '../support/fake_playlist_view_sort_store.dart';
import '../support/playlist_download_fakes.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/realtime_fakes.dart';

const String _playlistId = 'pl-1';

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

void main() {
  testWidgets(
    'Download en una canción de la playlist cambia sus filas sin salir y el '
    'canal las lleva hasta `available`',
    (WidgetTester tester) async {
      final PlaylistWithDuplicateServer server = PlaylistWithDuplicateServer();
      late BuildContext pageContext;
      late WidgetRef pageRef;

      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(412, 915);
      addTearDown(tester.view.reset);

      final ProviderContainer container = ProviderContainer(
        overrides: [
          ...quietDownloadRowsReader,
          realtimeChannelControllerProvider.overrideWith(
            OpenRealtimeChannel.new,
          ),
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          sessionControllerProvider.overrideWith(_AuthenticatedSession.new),
          playlistsRepositoryProvider.overrideWithValue(server),
          downloadsRepositoryProvider.overrideWithValue(_QueuedDownloads()),
          matchingRepositoryProvider.overrideWithValue(_ResolvedAutoMatching()),
          playlistViewSortStoreProvider.overrideWithValue(
            FakePlaylistViewSortStore(),
          ),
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
                return const PlaylistScreen(playlistId: _playlistId);
              },
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      channelSnapshot(container, const <DownloadListRow>[]);
      await tester.pump();

      final TrackListItem tapped = trackListItemFromResponse(
        pageRef
            .read(playlistsControllerProvider)
            .details[_playlistId]!
            .detail!
            .items
            .first
            .row,
      );
      expect(find.text(_label(Availability.notAvailable)), findsNWidgets(3));

      handleTrackAction(pageContext, pageRef, tapped, TrackAction.download);
      await tester.pumpAndSettle();
      expect(
        find.text(_label(Availability.queued)),
        findsNWidgets(2),
        reason: 'las dos filas de la misma pista cambian al momento',
      );

      server.detailReads = 0;
      channelChanged(
        container,
        version: 2,
        upserts: <DownloadListRow>[
          downloadStoreRow(tapped, DownloadRowState.downloading),
        ],
      );
      await tester.pump();
      expect(find.text(_label(Availability.downloading)), findsNWidgets(2));

      channelChanged(
        container,
        version: 3,
        availableItems: <TrackListItem>[tapped],
      );
      await tester.pump();

      // Una pista disponible no lleva etiqueta de estado: sólo queda la fila
      // de la otra pista, y el canal no ha provocado ninguna lectura propia.
      expect(find.text(_label(Availability.notAvailable)), findsOneWidget);
      expect(find.text(_label(Availability.queued)), findsNothing);
      expect(find.text(_label(Availability.downloading)), findsNothing);
      expect(server.detailReads, 0, reason: 'la playlist no hace red propia');
    },
  );
}

String _label(Availability availability) =>
    AppStrings.availabilityLabel(availability, MeloraShell.mobile);
