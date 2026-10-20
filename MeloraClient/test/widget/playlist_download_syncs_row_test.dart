/// La junta que el owner encontró en la prueba de M9: pulsar Download en una
/// canción de una playlist dejaba la fila en su primer estado hasta salir y
/// volver a entrar. El pulso inmediato y el sondeo de D-161 sólo existían para
/// la página de álbum.
///
/// Esta prueba monta las dos mitades juntas: `PlaylistScreen` con el detalle
/// cargado y la acción disparada desde la UI (`handleTrackAction`, que llega a
/// `requestRealDownload`). Lo que se afirma es el estado de las filas de la
/// playlist, no el toast: si alguien retira la llamada a
/// `PlaylistsController.applyDownloadResult` o el `setPollingTarget` de la
/// pantalla, esta prueba es la que lo nota.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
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
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_playlist_view_sort_store.dart';
import '../support/playlist_download_fakes.dart';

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
    'sondeo las lleva hasta `available`',
    (WidgetTester tester) async {
      final PlaylistWithDuplicateServer server = PlaylistWithDuplicateServer();
      final ManualPollScheduler scheduler = ManualPollScheduler();
      late BuildContext pageContext;
      late WidgetRef pageRef;

      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(412, 915);
      addTearDown(tester.view.reset);

      // Contenedor propio: sobrevive a quitar la pantalla, que es justo lo que
      // el último tramo necesita (si cayera con ella, el tick tardío no haría
      // red por estar muerto el controlador, no por haber soltado el objetivo).
      final ProviderContainer container = ProviderContainer(
        overrides: [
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
                return const PlaylistScreen(playlistId: _playlistId);
              },
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      List<Availability> rows() => <Availability>[
        for (final PlaylistEntry entry
            in pageRef
                .read(playlistsControllerProvider)
                .details[_playlistId]!
                .detail!
                .items)
          entry.row.availability,
      ];
      expect(rows(), everyElement(Availability.notAvailable));
      expect(scheduler.scheduled, isEmpty);

      final TrackListItem tapped = trackListItemFromResponse(
        pageRef
            .read(playlistsControllerProvider)
            .details[_playlistId]!
            .detail!
            .items
            .first
            .row,
      );
      handleTrackAction(pageContext, pageRef, tapped, TrackAction.download);
      await tester.pumpAndSettle();

      expect(rows(), <Availability>[
        Availability.queued,
        Availability.notAvailable,
        Availability.queued,
      ], reason: 'las dos filas de la misma pista cambian al momento');
      expect(scheduler.scheduled, hasLength(1), reason: 'hay una fila viva');

      server.availabilityOf['t1'] = Availability.available;
      server.detailReads = 0;
      scheduler.fireLast();
      await tester.pump();

      expect(server.detailReads, 1);
      expect(rows(), <Availability>[
        Availability.available,
        Availability.notAvailable,
        Availability.available,
      ]);
      expect(
        scheduler.scheduled,
        hasLength(1),
        reason: 'sin filas vivas el sondeo se para',
      );

      // Salir de la pantalla suelta el objetivo: un tick que llegue tarde no
      // hace red.
      server.availabilityOf['t1'] = Availability.queued;
      final PlaylistsController playlists = container.read(
        playlistsControllerProvider.notifier,
      );
      playlists.applyDownloadResult(
        't1',
        queuedDownloadResponse,
        sessionGeneration: playlists.sessionGeneration,
      );
      expect(scheduler.scheduled, hasLength(2));
      await tester.pumpWidget(const SizedBox());
      server.detailReads = 0;
      scheduler.fireAll();
      await tester.pump();

      expect(server.detailReads, 0);
    },
  );
}
