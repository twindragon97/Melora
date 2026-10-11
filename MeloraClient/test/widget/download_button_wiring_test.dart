/// El botón Download de una pista, cableado de verdad (M13).
///
/// El hallazgo que esta prueba cierra: `TrackAction.download` enseñaba
/// «Requested · título» con solo `DownloadsController.requestDownload`
/// detrás -- estado en memoria, ningún byte en la red (lo encontró el
/// owner). Estas pruebas fijan que, hoy, identificar primero y pedir de
/// verdad es el único camino, y que las cuatro respuestas del servidor no
/// producen el mismo toast.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

/// Resuelve siempre sola (`resolved_auto`), que es el camino normal
/// (`needs_pick_controller.dart`: 28 de 30 medido).
class _ResolvedAutoMatching implements MatchingRepository {
  int requests = 0;

  @override
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  }) async {
    requests++;
    return const ResolutionRequestSuccess(
      ResolutionRequestResponse(
        id: null,
        state: 'resolved_auto',
        needsYourPick: false,
      ),
    );
  }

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

/// Un repositorio de descargas falso que graba con qué se le llamó y
/// responde lo que la prueba le pida.
class _FakeDownloadsRepository implements DownloadsRepository {
  _FakeDownloadsRepository(this.result);

  final RequestDownloadResult result;
  String? lastTrackId;
  String? lastVariantKey;
  String? lastOrigin;
  int calls = 0;

  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async {
    calls++;
    lastTrackId = trackId;
    lastVariantKey = variantKey;
    lastOrigin = origin;
    return result;
  }

  @override
  Future<CancelDownloadResult> cancelDownload({
    required String baseUrl,
    required String jobId,
  }) async => const CancelDownloadFailure(DownloadsErrorCode.invalidResponse);

  @override
  Future<DownloadListResult> listDownloads({required String baseUrl}) async =>
      const DownloadListFailure(DownloadsErrorCode.invalidResponse);
}

class _SessionWithServer extends SessionController {
  @override
  SessionState build() {
    return const SessionState.initial().copyWith(
      server: const ServerInfo(
        serverName: 'Melora',
        url: 'http://melora.test',
        productId: 'melora',
        apiVersion: 'v1',
        minimumClientVersion: '1.0.0',
        authenticationRequired: true,
        serverVersion: '1.4.0',
        serverFeatures: <String>[],
      ),
    );
  }
}

TrackListItem _item() {
  const Track track = Track(
    id: 'track-1',
    title: 'Halcyon Drift',
    artistId: 'artist-1',
    artistName: 'Nebula Choir',
    albumId: 'album-1',
    albumName: 'Glass Orbit',
    duration: Duration(minutes: 3, seconds: 20),
    artworkId: 'art-1',
    isLiked: false,
    trackNumber: 1,
    isExplicit: false,
    variantKey: 'variant-xyz',
  );
  return const TrackListItem(
    track: track,
    artwork: Artwork(id: 'art-1'),
    availability: Availability.notAvailable,
    playbackState: PlaybackState.idle,
    duration: Duration(minutes: 3, seconds: 20),
    availableActions: <TrackAction>[TrackAction.download],
  );
}

Future<(BuildContext, WidgetRef)> _pump(
  WidgetTester tester, {
  required DownloadsRepository downloads,
  required MatchingRepository matching,
}) async {
  late BuildContext pageContext;
  late WidgetRef pageRef;
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        matchingRepositoryProvider.overrideWithValue(matching),
        downloadsRepositoryProvider.overrideWithValue(downloads),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
        // Sin esto, el temporizador real de 2,6 s del toast queda pendiente
        // tras `pumpAndSettle` y el framework lo reporta como fuga al
        // destruir el árbol (patrón ya usado en back_stack_test.dart y
        // compañía).
        toastSchedulerProvider.overrideWithValue((_, _) {}),
      ],
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: Consumer(
          builder: (BuildContext context, WidgetRef ref, Widget? _) {
            pageContext = context;
            pageRef = ref;
            return const Scaffold(body: Text('PAGE'));
          },
        ),
      ),
    ),
  );
  return (pageContext, pageRef);
}

void main() {
  testWidgets(
    'created: identifica primero y luego pide de verdad, con variant_key',
    (WidgetTester tester) async {
      final _ResolvedAutoMatching matching = _ResolvedAutoMatching();
      final _FakeDownloadsRepository downloads = _FakeDownloadsRepository(
        const RequestDownloadSuccess(
          RequestDownloadResponse(
            result: DownloadResult.created,
            download: DownloadInfoResponse(
              jobId: 'job-1',
              trackId: 'track-1',
              state: 'queued',
              bytesDone: null,
              bytesTotal: null,
              percent: null,
              speedBps: null,
              etaS: null,
            ),
          ),
        ),
      );
      final (BuildContext context, WidgetRef ref) = await _pump(
        tester,
        downloads: downloads,
        matching: matching,
      );

      handleTrackAction(context, ref, _item(), TrackAction.download);
      await tester.pumpAndSettle();

      expect(matching.requests, 1, reason: 'identifica antes de pedir');
      expect(downloads.calls, 1);
      expect(downloads.lastTrackId, 'track-1');
      expect(downloads.lastVariantKey, 'variant-xyz');
      expect(downloads.lastOrigin, explicitDownloadOrigin);
      expect(
        ref.read(toastControllerProvider).message,
        AppStrings.downloadRequestedFor('Halcyon Drift'),
      );
    },
  );

  testWidgets('already_in_pool: no es "Requested", la pista ya estaba', (
    WidgetTester tester,
  ) async {
    final _FakeDownloadsRepository downloads = _FakeDownloadsRepository(
      const RequestDownloadSuccess(
        RequestDownloadResponse(
          result: DownloadResult.alreadyInPool,
          track: null,
        ),
      ),
    );
    final (BuildContext context, WidgetRef ref) = await _pump(
      tester,
      downloads: downloads,
      matching: _ResolvedAutoMatching(),
    );

    handleTrackAction(context, ref, _item(), TrackAction.download);
    await tester.pumpAndSettle();

    final String? message = ref.read(toastControllerProvider).message;
    expect(message, AppStrings.downloadAlreadyOnServer('Halcyon Drift'));
    expect(message, isNot(contains('Requested')));
  });

  testWidgets(
    'joined: ya había una descarga en marcha, no una nueva solicitud',
    (WidgetTester tester) async {
      final _FakeDownloadsRepository downloads = _FakeDownloadsRepository(
        const RequestDownloadSuccess(
          RequestDownloadResponse(
            result: DownloadResult.joined,
            download: DownloadInfoResponse(
              jobId: 'job-1',
              trackId: 'track-1',
              state: 'downloading',
              bytesDone: null,
              bytesTotal: null,
              percent: null,
              speedBps: null,
              etaS: null,
            ),
          ),
        ),
      );
      final (BuildContext context, WidgetRef ref) = await _pump(
        tester,
        downloads: downloads,
        matching: _ResolvedAutoMatching(),
      );

      handleTrackAction(context, ref, _item(), TrackAction.download);
      await tester.pumpAndSettle();

      expect(
        ref.read(toastControllerProvider).message,
        AppStrings.downloadAlreadyInProgress,
      );
    },
  );

  testWidgets(
    'previous_failure_skipped: dice que falló antes y cómo reintentar',
    (WidgetTester tester) async {
      final _FakeDownloadsRepository downloads = _FakeDownloadsRepository(
        const RequestDownloadSuccess(
          RequestDownloadResponse(
            result: DownloadResult.previousFailureSkipped,
            download: DownloadInfoResponse(
              jobId: 'job-1',
              trackId: 'track-1',
              state: 'failed',
              bytesDone: null,
              bytesTotal: null,
              percent: null,
              speedBps: null,
              etaS: null,
            ),
          ),
        ),
      );
      final (BuildContext context, WidgetRef ref) = await _pump(
        tester,
        downloads: downloads,
        matching: _ResolvedAutoMatching(),
      );

      handleTrackAction(context, ref, _item(), TrackAction.download);
      await tester.pumpAndSettle();

      expect(
        ref.read(toastControllerProvider).message,
        AppStrings.downloadPreviousFailureSkipped('Halcyon Drift'),
      );
    },
  );

  testWidgets(
    '409 del servidor (identidad sin confirmar) no dice "Requested"',
    (WidgetTester tester) async {
      final _FakeDownloadsRepository downloads = _FakeDownloadsRepository(
        const RequestDownloadFailure(DownloadsErrorCode.identityUnconfirmed),
      );
      final (BuildContext context, WidgetRef ref) = await _pump(
        tester,
        downloads: downloads,
        matching: _ResolvedAutoMatching(),
      );

      handleTrackAction(context, ref, _item(), TrackAction.download);
      await tester.pumpAndSettle();

      expect(
        ref.read(toastControllerProvider).message,
        AppStrings.downloadIdentityNotConfirmed,
      );
    },
  );
}
